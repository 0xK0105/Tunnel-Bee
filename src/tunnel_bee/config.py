"""Persistent settings stored as JSON in the platform's usual config folder."""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

log = logging.getLogger(__name__)

MAX_RECENT = 10


def config_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
        return os.path.join(base, "Tunnel Bee")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Tunnel Bee")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "tunnel-bee")


CONFIG_FILE = os.path.join(config_dir(), "config.json")
LOG_FILE = os.path.join(config_dir(), "tunnel-bee.log")

DEFAULTS: dict[str, Any] = {
    "last_host": "",
    "recent_hosts": [],
    "auto_forward": True,
    "connect_on_launch": True,
    "excluded_ports": [22],
    "poll_interval": 3.0,
    "hosts": {},  # host -> {"enabled": [...], "disabled": [...]}
    "tray_hint_shown": False,
}


class Config:
    def __init__(self, path: str = CONFIG_FILE):
        self.path = path
        self.data: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                self.data.update(stored)
        except FileNotFoundError:
            pass
        except Exception as exc:
            log.warning("Ignoring unreadable config %s: %s", self.path, exc)

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("Could not save config: %s", exc)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    # -- helpers -----------------------------------------------------------
    def remember_host(self, host: str) -> None:
        recent = [h for h in self.data["recent_hosts"] if h != host]
        self.data["recent_hosts"] = [host, *recent][:MAX_RECENT]
        self.data["last_host"] = host

    def port_rules(self, host: str) -> tuple[list[int], list[int]]:
        rules = self.data["hosts"].get(host, {})
        return list(rules.get("enabled", [])), list(rules.get("disabled", []))

    def set_port_rules(self, host: str, enabled, disabled) -> None:
        self.data["hosts"][host] = {"enabled": sorted(enabled), "disabled": sorted(disabled)}
