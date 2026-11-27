"""Local port forwarding (the equivalent of ``ssh -L``) over a Paramiko transport."""

from __future__ import annotations

import logging
import os
import socket
import threading
from typing import Iterable, Iterator, Optional

import paramiko

log = logging.getLogger(__name__)

BIND_ADDRESS = "127.0.0.1"
REMAP_OFFSET = 10000
_BUFSIZE = 64 * 1024


def candidate_local_ports(remote_port: int, preferred: Optional[int] = None) -> Iterator[int]:
    """Local ports to try, in order: previous mapping, same port, then remote+10000 upwards."""
    seen = set()
    first = [preferred] if preferred else []
    base = remote_port + REMAP_OFFSET
    if base > 65535:
        base = 20000 + remote_port % 10000
    for p in [*first, remote_port, *range(base, min(base + 500, 65536))]:
        if p and p not in seen:
            seen.add(p)
            yield p


def make_listener(port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((BIND_ADDRESS, port))
        s.listen(128)
    except OSError:
        s.close()
        raise
    return s


def bind_first_free(candidates: Iterable[int]) -> socket.socket:
    last: Optional[OSError] = None
    for port in candidates:
        try:
            return make_listener(port)
        except OSError as exc:  # in use, or privileged port on Linux/macOS
            last = exc
    raise OSError(f"No free local port found ({last})")


class Forward:
    """Listens on 127.0.0.1:<local_port> and tunnels each connection to target:remote_port."""

    def __init__(self, transport: paramiko.Transport, target: str, remote_port: int, listener: socket.socket):
        self.transport = transport
        self.target = target
        self.remote_port = remote_port
        self.listener = listener
        self.local_port: int = listener.getsockname()[1]
        self.last_error: Optional[str] = None
        self.connections = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._open: set = set()
        self._thread = threading.Thread(
            target=self._accept_loop, name=f"fwd-{remote_port}", daemon=True
        )
        self._thread.start()

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        self._stop.set()
        try:
            self.listener.shutdown(socket.SHUT_RDWR)  # wakes a blocked accept() on Linux
        except OSError:
            pass
        try:
            self.listener.close()
        except OSError:
            pass
        if threading.current_thread() is not self._thread:
            self._thread.join(1.0)  # make sure the port is really released
        with self._lock:
            items, self._open = list(self._open), set()
        for obj in items:
            try:
                obj.close()
            except Exception:
                pass

    @property
    def active(self) -> int:
        with self._lock:
            return len(self._open) // 2

    # -- internals ---------------------------------------------------------
    def _accept_loop(self) -> None:
        self.listener.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, addr = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(None)
            threading.Thread(target=self._handle, args=(conn, addr), daemon=True).start()

    def _handle(self, conn: socket.socket, addr) -> None:
        try:
            chan = self.transport.open_channel(
                "direct-tcpip", (self.target, self.remote_port), addr, timeout=10
            )
        except Exception as exc:
            self.last_error = f"Server refused tunnel: {exc}"
            log.info("Port %s: %s", self.remote_port, self.last_error)
            conn.close()
            return
        if chan is None:
            conn.close()
            return
        self.last_error = None
        self.connections += 1
        with self._lock:
            self._open.update((conn, chan))
        try:
            _bridge(conn, chan)
        finally:
            with self._lock:
                self._open.discard(conn)
                self._open.discard(chan)
            for obj in (chan, conn):
                try:
                    obj.close()
                except Exception:
                    pass


def _bridge(sock: socket.socket, chan: paramiko.Channel) -> None:
    def upstream():
        try:
            while True:
                data = sock.recv(_BUFSIZE)
                if not data:
                    break
                chan.sendall(data)
        except Exception:
            pass
        finally:
            try:
                chan.shutdown_write()
            except Exception:
                pass

    t = threading.Thread(target=upstream, daemon=True)
    t.start()
    try:
        while True:
            data = chan.recv(_BUFSIZE)
            if not data:
                break
            sock.sendall(data)
    except Exception:
        pass
    finally:
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
    t.join()
