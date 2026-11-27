"""The Tunnel Bee engine: keeps an SSH connection alive, watches remote ports and
reconciles local forwards. Qt-free and thread-safe; the GUI only calls the
public methods and reads :meth:`Engine.snapshot`.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

import paramiko

from . import ssh
from .discovery import DISCOVERY_COMMAND, RemotePort, parse_discovery_output
from .forwarding import Forward, bind_first_free, candidate_local_ports

log = logging.getLogger(__name__)

DISCONNECTED = "disconnected"
CONNECTING = "connecting"
CONNECTED = "connected"
RECONNECTING = "reconnecting"
ERROR = "error"

_BACKOFF = [2, 5, 10, 20, 30]
_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}


@dataclass
class PortView:
    port: int
    addresses: str
    processes: str
    target: str
    wanted: bool
    local_port: Optional[int] = None
    error: Optional[str] = None
    active_connections: int = 0

    @property
    def forwarded(self) -> bool:
        return self.local_port is not None


@dataclass
class Snapshot:
    status: str = DISCONNECTED
    host: Optional[str] = None
    host_label: Optional[str] = None
    error: Optional[str] = None
    auto: bool = True
    ports: list[PortView] = field(default_factory=list)

    @property
    def forwarded_count(self) -> int:
        return sum(1 for p in self.ports if p.forwarded)


class Engine:
    def __init__(
        self,
        ask_hostkey: Optional[ssh.HostKeyCallback] = None,
        ask_secret: Optional[ssh.SecretCallback] = None,
        on_change: Optional[Callable[[], None]] = None,
        default_excluded: Iterable[int] = (22,),
        poll_interval: float = 3.0,
    ):
        self.ask_hostkey = ask_hostkey
        self.ask_secret = ask_secret
        self.on_change = on_change
        self.default_excluded = set(default_excluded)
        self.poll_interval = poll_interval

        self._lock = threading.RLock()
        self._wake: "queue.Queue[None]" = queue.Queue()
        self._stopping = threading.Event()

        # desired state (written by API calls)
        self._host: Optional[str] = None
        self._want_connected = False
        self._reset = False
        self._auto = True
        self._enabled: set[int] = set()
        self._disabled: set[int] = set()

        # actual state (written by the worker)
        self._conn: Optional[ssh.Connection] = None
        self._status = DISCONNECTED
        self._error: Optional[str] = None
        self._ports: dict[int, RemotePort] = {}
        self._forwards: dict[int, Forward] = {}
        self._failures: dict[int, str] = {}
        self._last_local: dict[int, int] = {}
        self._secrets: dict = {}
        self._attempt = 0
        self._next_retry = 0.0

        self._thread = threading.Thread(target=self._run, name="tunnel-bee-engine", daemon=True)

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        self._thread.start()

    def connect(self, host: str, enabled: Iterable[int] = (), disabled: Iterable[int] = ()) -> None:
        with self._lock:
            if host != self._host:
                self._secrets.clear()
                self._last_local.clear()
            self._host = host.strip()
            self._enabled = set(enabled)
            self._disabled = set(disabled)
            self._want_connected = True
            self._reset = True
            self._attempt = 0
            self._next_retry = 0.0
        self._poke()

    def disconnect(self) -> None:
        with self._lock:
            self._want_connected = False
            self._status, self._error = DISCONNECTED, None
        self._poke()
        self._notify()

    def set_auto(self, value: bool) -> None:
        with self._lock:
            self._auto = bool(value)
        self._poke()

    def set_forwarded(self, port: int, on: bool) -> None:
        with self._lock:
            if on:
                self._enabled.add(port)
                self._disabled.discard(port)
            else:
                self._disabled.add(port)
                self._enabled.discard(port)
        self._poke()

    def refresh(self) -> None:
        self._poke()

    def port_rules(self) -> tuple[set[int], set[int]]:
        with self._lock:
            return set(self._enabled), set(self._disabled)

    def snapshot(self) -> Snapshot:
        with self._lock:
            views = []
            for port in sorted(self._ports):
                rp = self._ports[port]
                fwd = self._forwards.get(port)
                err = self._failures.get(port) or (fwd.last_error if fwd else None)
                views.append(
                    PortView(
                        port=port,
                        addresses=rp.addresses_display,
                        processes=rp.processes_display,
                        target=rp.target,
                        wanted=self._wanted(port),
                        local_port=fwd.local_port if fwd else None,
                        error=err,
                        active_connections=fwd.active if fwd else 0,
                    )
                )
            return Snapshot(
                status=self._status,
                host=self._host,
                host_label=self._conn.spec.label if self._conn else None,
                error=self._error,
                auto=self._auto,
                ports=views,
            )

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        self._poke()
        if self._thread.is_alive():
            self._thread.join(timeout)
        self._teardown()

    # ------------------------------------------------------------- internals
    def _poke(self) -> None:
        self._wake.put(None)

    def _notify(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                log.exception("on_change callback failed")

    def _set_status(self, status: str, error: Optional[str] = None) -> None:
        with self._lock:
            changed = (status, error) != (self._status, self._error)
            self._status, self._error = status, error
        if changed:
            self._notify()

    def _wanted(self, port: int) -> bool:
        if port in self._disabled:
            return False
        if port in self._enabled:
            return True
        return self._auto and port not in self.default_excluded

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                self._wake.get(timeout=self.poll_interval)
            except queue.Empty:
                pass
            while not self._wake.empty():  # coalesce bursts of pokes
                self._wake.get_nowait()
            if self._stopping.is_set():
                break
            try:
                self._tick()
            except Exception as exc:  # never let the worker die
                log.exception("Engine tick failed")
                self._set_status(ERROR, ssh.describe_error(exc))

    def _teardown(self) -> None:
        with self._lock:
            forwards, self._forwards = list(self._forwards.values()), {}
            conn, self._conn = self._conn, None
            self._ports = {}
            self._failures = {}
        for f in forwards:
            f.close()
        if conn:
            conn.close()

    def _tick(self) -> None:
        with self._lock:
            want, host, reset = self._want_connected, self._host, self._reset
            self._reset = False

        if reset or not want:
            if self._conn or self._forwards:
                self._teardown()
                self._notify()
        if not want or not host:
            if self._status != ERROR:  # keep the last error visible until the user acts
                self._set_status(DISCONNECTED)
            return

        if not (self._conn and self._conn.is_alive()):
            lost = self._conn is not None
            if lost:
                log.info("Connection to %s lost", host)
                self._teardown()
                self._notify()
            if time.monotonic() < self._next_retry:
                return
            self._set_status(RECONNECTING if (lost or self._attempt) else CONNECTING, self._error if self._attempt else None)
            try:
                conn = ssh.connect(host, self.ask_hostkey, self.ask_secret, self._secrets)
            except (ssh.UserCancelled, paramiko.BadHostKeyException, paramiko.AuthenticationException) as exc:
                # Retrying would not help: stop and let the user act.
                with self._lock:
                    self._want_connected = False
                self._set_status(ERROR, ssh.describe_error(exc))
                return
            except Exception as exc:
                delay = _BACKOFF[min(self._attempt, len(_BACKOFF) - 1)]
                self._attempt += 1
                self._next_retry = time.monotonic() + delay
                log.info("Connect to %s failed (%s), retry in %ss", host, exc, delay)
                self._set_status(ERROR, f"{ssh.describe_error(exc)} — retrying in {delay}s")
                return
            with self._lock:
                if not self._want_connected or self._host != host:
                    conn.close()
                    return
                self._conn = conn
                self._attempt = 0
            log.info("Connected to %s", conn.spec.label)
            self._set_status(CONNECTED)

        self._discover_and_reconcile()

    def _discover_and_reconcile(self) -> None:
        conn = self._conn
        try:
            ports = parse_discovery_output(conn.run(DISCOVERY_COMMAND))
        except Exception as exc:
            log.info("Port discovery failed: %s", exc)
            return  # the next tick will notice a dead connection

        changed = False
        with self._lock:
            if conn.spec.hostname in _LOOPBACK_NAMES:
                # Server is this machine: don't re-forward our own listeners (feedback loop).
                own = {f.local_port for f in self._forwards.values()}
                ports = {p: rp for p, rp in ports.items() if p not in own}
            if set(ports) != set(self._ports) or any(
                ports[p].addresses != self._ports[p].addresses or ports[p].processes != self._ports[p].processes
                for p in ports if p in self._ports
            ):
                changed = True
            self._ports = ports

            # Remove forwards that are no longer wanted or whose port vanished / moved.
            for port in list(self._forwards):
                fwd = self._forwards[port]
                if port not in ports or not self._wanted(port) or fwd.target != ports[port].target:
                    fwd.close()
                    del self._forwards[port]
                    changed = True

            for port in list(self._failures):
                if port not in ports or not self._wanted(port):
                    del self._failures[port]
                    changed = True

            # Add missing forwards.
            for port, rp in ports.items():
                if port in self._forwards or not self._wanted(port):
                    continue
                try:
                    listener = bind_first_free(candidate_local_ports(port, self._last_local.get(port)))
                except OSError as exc:
                    if self._failures.get(port) != str(exc):
                        self._failures[port] = str(exc)
                        changed = True
                    continue
                fwd = Forward(conn.transport, rp.target, port, listener)
                self._forwards[port] = fwd
                self._last_local[port] = fwd.local_port
                self._failures.pop(port, None)
                changed = True
                log.info("Forwarding localhost:%s -> %s:%s", fwd.local_port, rp.target, port)

        if changed:
            self._notify()
