"""SSH connection handling on top of Paramiko.

Reads ``~/.ssh/config`` (HostName, User, Port, IdentityFile, ProxyCommand,
ProxyJump), uses the SSH agent and default keys, verifies host keys against
``~/.ssh/known_hosts`` and asks the user (through callbacks) to confirm new
host keys or to type a password / key passphrase.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

import paramiko

log = logging.getLogger(__name__)

SSH_DIR = os.path.join(os.path.expanduser("~"), ".ssh")
SSH_CONFIG = os.path.join(SSH_DIR, "config")
KNOWN_HOSTS = os.path.join(SSH_DIR, "known_hosts")

# ask_hostkey(host, key_type, fingerprint) -> accept?
HostKeyCallback = Callable[[str, str, str], bool]
# ask_secret(kind, prompt) -> secret or None if the user cancelled. kind: "password" | "passphrase"
SecretCallback = Callable[[str, str], Optional[str]]


class UserCancelled(Exception):
    """The user dismissed a password / host key prompt."""


@dataclass
class HostSpec:
    alias: str
    hostname: str
    port: int = 22
    username: str = ""
    key_filenames: list[str] = field(default_factory=list)
    proxy_command: Optional[str] = None
    proxy_jump: Optional[str] = None

    @property
    def label(self) -> str:
        port = f":{self.port}" if self.port != 22 else ""
        return f"{self.username}@{self.hostname}{port}"


def parse_target(spec: str) -> tuple[Optional[str], str, Optional[int]]:
    """Split ``user@host:port`` / ``user@[v6]:port`` / ``alias`` into parts."""
    spec = spec.strip()
    user = None
    if "@" in spec:
        user, spec = spec.rsplit("@", 1)
    m = re.fullmatch(r"\[(.+)\](?::(\d+))?", spec)
    if m:
        return user, m.group(1), int(m.group(2)) if m.group(2) else None
    if spec.count(":") == 1:
        host, port = spec.split(":")
        if port.isdigit():
            return user, host, int(port)
    return user, spec, None


def load_ssh_config(path: str = SSH_CONFIG) -> paramiko.SSHConfig:
    if os.path.isfile(path):
        try:
            return paramiko.SSHConfig.from_path(path)
        except Exception as exc:  # malformed config must not crash the app
            log.warning("Could not parse %s: %s", path, exc)
    return paramiko.SSHConfig()


def config_host_aliases(path: str = SSH_CONFIG) -> list[str]:
    """Concrete ``Host`` entries of ~/.ssh/config (no wildcards), for autocompletion."""
    try:
        names = load_ssh_config(path).get_hostnames()
    except Exception:
        return []
    return sorted(n for n in names if not any(c in n for c in "*?!"))


def resolve(spec: str, config: Optional[paramiko.SSHConfig] = None) -> HostSpec:
    user, host, port = parse_target(spec)
    config = config or load_ssh_config()
    try:
        opts = config.lookup(host)
    except Exception as exc:  # e.g. unsupported "Match exec"
        log.warning("ssh_config lookup failed for %s: %s", host, exc)
        opts = {"hostname": host}

    keys = [os.path.expanduser(k) for k in opts.get("identityfile", [])]
    proxy_jump = opts.get("proxyjump")
    if proxy_jump and proxy_jump.lower() == "none":
        proxy_jump = None
    proxy_command = opts.get("proxycommand")
    if proxy_command and proxy_command.lower() == "none":
        proxy_command = None

    return HostSpec(
        alias=host,
        hostname=opts.get("hostname", host),
        port=port or int(opts.get("port", 22)),
        username=user or opts.get("user") or getpass.getuser(),
        key_filenames=[k for k in keys if os.path.isfile(k)],
        proxy_command=proxy_command,
        proxy_jump=proxy_jump,
    )


def fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def _append_known_host(entry: str, key: paramiko.PKey) -> None:
    """Append (never rewrite) a line to ~/.ssh/known_hosts."""
    try:
        os.makedirs(SSH_DIR, mode=0o700, exist_ok=True)
        with open(KNOWN_HOSTS, "a", encoding="utf-8") as fh:
            fh.write(f"{entry} {key.get_name()} {key.get_base64()}\n")
    except OSError as exc:
        log.warning("Could not save host key to %s: %s", KNOWN_HOSTS, exc)


class _AskPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, ask: Optional[HostKeyCallback]):
        self.ask = ask

    def missing_host_key(self, client, hostname, key):
        fp = fingerprint(key)
        if self.ask is None or not self.ask(hostname, key.get_name(), fp):
            raise UserCancelled(f"Host key for {hostname} was not accepted")
        client.get_host_keys().add(hostname, key.get_name(), key)
        _append_known_host(hostname, key)


class Connection:
    """An authenticated SSH connection (plus any ProxyJump hops)."""

    def __init__(self, client: paramiko.SSHClient, hops: list[paramiko.SSHClient], spec: HostSpec):
        self.client = client
        self.hops = hops
        self.spec = spec

    @property
    def transport(self) -> paramiko.Transport:
        return self.client.get_transport()

    def is_alive(self) -> bool:
        t = self.client.get_transport()
        return bool(t and t.is_active())

    def run(self, command: str, timeout: float = 15) -> str:
        _, stdout, _ = self.client.exec_command(command, timeout=timeout)
        return stdout.read().decode("utf-8", "replace")

    def close(self) -> None:
        for c in [self.client, *reversed(self.hops)]:
            try:
                c.close()
            except Exception:
                pass


def _connect_one(
    spec: HostSpec,
    sock_factory: Callable[[], object],
    ask_hostkey: Optional[HostKeyCallback],
    ask_secret: Optional[SecretCallback],
    secrets: dict,
) -> paramiko.SSHClient:
    cache_key = spec.label
    password = secrets.get(("password", cache_key))
    passphrase = secrets.get(("passphrase", cache_key))

    for _ in range(4):
        client = paramiko.SSHClient()
        try:
            client.load_system_host_keys()
        except Exception as exc:
            log.warning("Could not load known_hosts: %s", exc)
        client.set_missing_host_key_policy(_AskPolicy(ask_hostkey))
        try:
            client.connect(
                spec.hostname,
                port=spec.port,
                username=spec.username,
                password=password,
                passphrase=passphrase,
                key_filename=spec.key_filenames or None,
                allow_agent=True,
                look_for_keys=True,
                sock=sock_factory(),
                timeout=10,
                banner_timeout=15,
                auth_timeout=20,
            )
        except paramiko.PasswordRequiredException:
            client.close()
            if ask_secret is None:
                raise
            passphrase = ask_secret("passphrase", f"Passphrase for your SSH key ({spec.label})")
            if passphrase is None:
                raise UserCancelled("Passphrase prompt cancelled")
            continue
        except paramiko.AuthenticationException:
            client.close()
            if ask_secret is None:
                raise
            password = ask_secret("password", f"Password for {spec.label}")
            if password is None:
                raise UserCancelled("Password prompt cancelled")
            continue
        except Exception:
            client.close()
            raise

        client.get_transport().set_keepalive(15)
        if password:
            secrets[("password", cache_key)] = password
        if passphrase:
            secrets[("passphrase", cache_key)] = passphrase
        return client

    raise paramiko.AuthenticationException(f"Authentication failed for {spec.label}")


def connect(
    target: str,
    ask_hostkey: Optional[HostKeyCallback] = None,
    ask_secret: Optional[SecretCallback] = None,
    secrets: Optional[dict] = None,
) -> Connection:
    """Open an SSH connection to ``target`` (alias, ``user@host`` or ``user@host:port``)."""
    secrets = secrets if secrets is not None else {}
    config = load_ssh_config()
    spec = resolve(target, config)
    hops: list[paramiko.SSHClient] = []

    try:
        if spec.proxy_jump:
            prev: Optional[paramiko.SSHClient] = None
            for hop_name in spec.proxy_jump.split(","):
                hop = resolve(hop_name.strip(), config)
                hop.proxy_jump = None  # avoid loops; chain is explicit
                sock_factory = _channel_factory(prev, hop) if prev else _proxy_command_factory(hop)
                prev = _connect_one(hop, sock_factory, ask_hostkey, ask_secret, secrets)
                hops.append(prev)
            sock_factory = _channel_factory(prev, spec)
        else:
            sock_factory = _proxy_command_factory(spec)

        client = _connect_one(spec, sock_factory, ask_hostkey, ask_secret, secrets)
    except Exception:
        for h in hops:
            h.close()
        raise
    return Connection(client, hops, spec)


def _channel_factory(via: paramiko.SSHClient, dest: HostSpec):
    def make():
        return via.get_transport().open_channel(
            "direct-tcpip", (dest.hostname, dest.port), ("127.0.0.1", 0), timeout=10
        )
    return make


def _proxy_command_factory(spec: HostSpec):
    if not spec.proxy_command:
        return lambda: None
    cmd = (
        spec.proxy_command.replace("%h", spec.hostname)
        .replace("%p", str(spec.port))
        .replace("%r", spec.username)
    )
    return lambda: paramiko.ProxyCommand(cmd)


def describe_error(exc: BaseException) -> str:
    """Human-friendly message for connection errors."""
    import socket

    if isinstance(exc, UserCancelled):
        return str(exc)
    if isinstance(exc, paramiko.BadHostKeyException):
        return (
            f"HOST KEY MISMATCH for {exc.hostname}! Someone may be intercepting the connection, "
            f"or the server was reinstalled. Check ~/.ssh/known_hosts."
        )
    if isinstance(exc, paramiko.AuthenticationException):
        return "Authentication failed (no accepted key / wrong password)"
    if isinstance(exc, socket.gaierror):
        return "Unknown host (DNS lookup failed)"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "Connection timed out"
    if isinstance(exc, ConnectionRefusedError):
        return "Connection refused"
    if isinstance(exc, paramiko.ssh_exception.NoValidConnectionsError):
        return "Could not connect (host unreachable or port closed)"
    return f"{type(exc).__name__}: {exc}"
