<p align="center">
  <img src="packaging/icons/tunnel-bee-256.png" width="128" alt="Tunnel Bee">
</p>

<h1 align="center">Tunnel Bee</h1>

<p align="center">
  <b>Forward every port of an SSH server to <code>localhost</code> — automatically.</b><br>
  No more <code>ssh -L 8080:localhost:8080 -L 3000:localhost:3000 …</code>
</p>

---

Tunnel Bee connects to a Linux server over SSH, **detects every listening TCP port**
and **forwards each one to the same port on your machine**. Start a dev server on the
box, and a few seconds later `http://localhost:<port>` just works on your laptop.
It's the "auto port forwarding" of VS Code Remote-SSH, as a small standalone app.

Runs on **macOS, Windows and Linux** (tested with GNOME), from the tray / menu bar.

## Features

- 🔍 **Auto-discovery** of listening ports (`ss`, with a `/proc/net/tcp` fallback — nothing to install on the server)
- 🔁 **Live**: new ports are forwarded within ~3 s, closed ports are released
- ☑️ **Per-port toggle**, remembered per server (port 22 is skipped by default)
- 🔀 **Smart local ports**: if a port is busy or privileged on your machine (e.g. `80`, or AirPlay on `5000`), it's remapped to `port + 10000`
- 🔌 **Auto-reconnect** after Wi-Fi changes / sleep, keeping the same local ports
- 🔑 Uses your **`~/.ssh/config`** (`HostName`, `User`, `Port`, `IdentityFile`, `ProxyJump`, `ProxyCommand`), your **SSH agent** and default keys; asks for a password / key passphrase when needed
- 🛡️ Host keys verified against **`~/.ssh/known_hosts`**; unknown keys are shown with their fingerprint before being trusted
- 🐝 Tray icon with status, one-click "open in browser" for every forwarded port

Services that listen only on `127.0.0.1` on the server are reachable too — that's
the whole point: everything is tunnelled through SSH, nothing is exposed.

## Install

Grab the latest build from the [Releases](https://github.com/0xK0105/Tunnel-Bee/releases) page.

| OS | File | Notes |
|---|---|---|
| macOS (Apple Silicon) | `TunnelBee-x.y.z-macOS-arm64.dmg` | Drag *Tunnel Bee* to *Applications*. The app isn't notarized yet: the first time, **right-click → Open** (or `xattr -dr com.apple.quarantine "/Applications/Tunnel Bee.app"`). |
| Windows 10/11 | `TunnelBee-x.y.z-windows-x64.exe` | Portable, no install. SmartScreen may warn ("More info → Run anyway"). |
| Debian / Ubuntu | `tunnel-bee_x.y.z_amd64.deb` | `sudo apt install ./tunnel-bee_*.deb` |
| Other Linux | `TunnelBee-x.y.z-linux-x86_64.tar.gz` | Extract and run `tunnel-bee/tunnel-bee`. |

> **GNOME users:** GNOME hides tray icons unless the
> [AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/)
> is enabled (`sudo apt install gnome-shell-extension-appindicator`, then log out/in).
> Without it, Tunnel Bee still works from its window.

### From source

```bash
git clone https://github.com/0xK0105/Tunnel-Bee.git && cd Tunnel-Bee
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install .
tunnel-bee                       # or: tunnel-bee user@server
```

## Usage

1. Type a server — `user@host`, `user@host:2222` or an alias from `~/.ssh/config` — and press **Connect**.
2. Every listening port shows up in the list and is forwarded to `localhost`.
3. Untick a port to stop forwarding it; double-click a row to open it in the browser.

Closing the window keeps Tunnel Bee running in the tray. Command line options:

```
tunnel-bee [HOST] [--no-connect] [--minimized] [--debug]
```

### Requirements on the server

- Linux with `ss` (iproute2) — or any Linux at all thanks to the `/proc/net/tcp` fallback
- `AllowTcpForwarding yes` in `sshd_config` (the OpenSSH default)

Process names are shown only for processes owned by your SSH user (that's how `ss -p` works without root).

### Configuration

Settings live in a JSON file:

- macOS: `~/Library/Application Support/Tunnel Bee/config.json`
- Windows: `%APPDATA%\Tunnel Bee\config.json`
- Linux: `~/.config/tunnel-bee/config.json`

Useful keys: `excluded_ports` (default `[22]`), `poll_interval` (seconds, default `3`),
`auto_forward`, `connect_on_launch`. A log file (`tunnel-bee.log`) sits next to it.

## How it works

```
 your machine                                    server
┌───────────────────────┐   one SSH connection  ┌───────────────────────────┐
│ localhost:3000 ◄──────┼───────────────────────┼──► 127.0.0.1:3000 (node)   │
│ localhost:5432 ◄──────┼─── direct-tcpip ──────┼──► [::1]:5432 (postgres)   │
│ localhost:10080 ◄─────┼─── channels ──────────┼──► 0.0.0.0:80 (nginx)      │
└───────────────────────┘                       └───────────────────────────┘
        ▲                                                   │
        └──── every 3 s: `ss -Hltnp` → diff → add/remove ───┘
```

Tunnel Bee is written in Python with [Paramiko](https://www.paramiko.org/) (SSH, so the same
code runs on Windows where OpenSSH has no connection multiplexing) and
[PySide6](https://doc.qt.io/qtforpython-6/) (UI). Local listeners bind to `127.0.0.1` only.

## Building

Each platform builds on itself (PyInstaller doesn't cross-compile):

```bash
./packaging/build_macos.sh                                         # → dist/*.dmg
./packaging/build_linux.sh                                         # → dist/*.deb + *.tar.gz
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1   # → dist\*.exe
```

GitHub Actions builds all three on every push; pushing a `v*` tag publishes a release.

```bash
pip install -e ".[dev]" && pytest     # tests
python packaging/make_icons.py        # regenerate icons (needs pillow)
```

## Roadmap

- [ ] Choose the local port by hand for a given remote port
- [ ] Several servers at once
- [ ] Notarized macOS build, signed Windows build
- [ ] French translation

## License

[MIT](LICENSE)
