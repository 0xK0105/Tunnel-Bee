"""Tunnel Bee desktop app (PySide6): main window + system tray icon."""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import signal
import sys
import threading

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .config import LOG_FILE, Config
from .engine import CONNECTED, CONNECTING, DISCONNECTED, ERROR, RECONNECTING, Engine, Snapshot
from .icon import STATUS_COLORS, bee_icon, bee_pixmap
from .ssh import config_host_aliases

log = logging.getLogger("tunnel_bee")

APP_NAME = "Tunnel Bee"
COLUMNS = ["Forward", "Remote port", "Listening on", "Process", "Local address", "Status"]
MAX_TRAY_PORTS = 20


class _Prompt:
    """A question asked by the engine thread and answered on the GUI thread."""

    def __init__(self, kind: str, args: tuple):
        self.kind = kind
        self.args = args
        self.result = None
        self.done = threading.Event()


class _Bridge(QObject):
    changed = Signal()
    prompt = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self, config: Config, start_host: str | None, autoconnect: bool):
        super().__init__()
        self.config = config
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(bee_icon())
        self.resize(820, 480)
        self._quitting = False
        self._last_tray_sig = None
        self._snapshot = Snapshot()

        self.bridge = _Bridge()
        self.bridge.changed.connect(self._refresh, Qt.QueuedConnection)
        self.bridge.prompt.connect(self._answer_prompt, Qt.QueuedConnection)

        self.engine = Engine(
            ask_hostkey=lambda h, t, fp: self._ask("hostkey", (h, t, fp)),
            ask_secret=lambda kind, text: self._ask("secret", (kind, text)),
            on_change=self.bridge.changed.emit,
            default_excluded=config["excluded_ports"],
            poll_interval=float(config["poll_interval"]),
        )
        self.engine.set_auto(config["auto_forward"])
        self.engine.start()

        self._build_ui()
        self._build_tray()
        self._populate_hosts()

        host = start_host or config["last_host"]
        if host:
            self.host_box.setCurrentText(host)
        if host and autoconnect:
            QTimer.singleShot(0, self._connect)

        # active-connection counters change without engine notifications
        self._timer = QTimer(self, interval=2000, timeout=self._refresh)
        self._timer.start()
        self._refresh()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        row = QHBoxLayout()
        self.host_box = QComboBox(editable=True)
        self.host_box.setMinimumWidth(320)
        self.host_box.lineEdit().setPlaceholderText("user@server, user@server:2222 or a ~/.ssh/config alias")
        self.host_box.lineEdit().returnPressed.connect(self._connect)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setDefault(True)
        self.connect_btn.clicked.connect(self._toggle_connection)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Scan the server for listening ports now")
        self.refresh_btn.clicked.connect(self.engine.refresh)
        row.addWidget(QLabel("Server:"))
        row.addWidget(self.host_box, 1)
        row.addWidget(self.connect_btn)
        row.addWidget(self.refresh_btn)
        root.addLayout(row)

        status_row = QHBoxLayout()
        self.status_dot = QLabel("●")
        self.status_text = QLabel()
        self.status_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_text.setWordWrap(True)
        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.status_text, 1)
        self.auto_box = QCheckBox("Forward new ports automatically")
        self.auto_box.setChecked(self.config["auto_forward"])
        self.auto_box.toggled.connect(self._set_auto)
        status_row.addWidget(self.auto_box)
        root.addLayout(status_row)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        for i in range(len(COLUMNS)):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open_row(r))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        root.addWidget(self.table, 1)

        hint = QLabel("Double-click a forwarded port to open it in your browser · right-click for more")
        hint.setStyleSheet("color: gray;")
        root.addWidget(hint)
        self.setCentralWidget(central)

        quit_action = QAction("Quit", self, shortcut=QKeySequence.Quit, triggered=self.quit)
        self.addAction(quit_action)
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(quit_action)
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("Open log file", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(LOG_FILE)))
        help_menu.addAction("About Tunnel Bee", self._about)

    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.info("No system tray available; window-only mode")
            return
        self.tray = QSystemTrayIcon(bee_icon(DISCONNECTED), self)
        self.tray.setToolTip(APP_NAME)
        self.tray_menu = QMenu()
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _populate_hosts(self) -> None:
        current = self.host_box.currentText()
        names = list(self.config["recent_hosts"])
        for alias in config_host_aliases():
            if alias not in names:
                names.append(alias)
        self.host_box.blockSignals(True)
        self.host_box.clear()
        self.host_box.addItems(names)
        self.host_box.setCurrentText(current)
        self.host_box.blockSignals(False)

    # ------------------------------------------------------------ actions
    def _toggle_connection(self) -> None:
        if self._snapshot.status in (DISCONNECTED, ERROR):
            self._connect()
        else:
            self.engine.disconnect()

    def _connect(self) -> None:
        host = self.host_box.currentText().strip()
        if not host:
            self.host_box.setFocus()
            return
        enabled, disabled = self.config.port_rules(host)
        self.config.remember_host(host)
        self.config.save()
        self._populate_hosts()
        self.engine.connect(host, enabled, disabled)

    def _set_auto(self, value: bool) -> None:
        self.engine.set_auto(value)
        self.config["auto_forward"] = value
        self.config.save()

    def _set_forwarded(self, port: int, on: bool) -> None:
        self.engine.set_forwarded(port, on)
        host = self._snapshot.host
        if host:
            enabled, disabled = self.engine.port_rules()
            self.config.set_port_rules(host, enabled, disabled)
            self.config.save()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        port = item.data(Qt.UserRole)
        self._set_forwarded(port, item.checkState() == Qt.Checked)

    def _port_at(self, row: int):
        item = self.table.item(row, 0)
        if not item:
            return None
        port = item.data(Qt.UserRole)
        return next((p for p in self._snapshot.ports if p.port == port), None)

    def _open_row(self, row: int, scheme: str = "http") -> None:
        pv = self._port_at(row)
        if pv and pv.forwarded:
            QDesktopServices.openUrl(QUrl(f"{scheme}://localhost:{pv.local_port}/"))

    def _table_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        pv = self._port_at(row)
        if not pv:
            return
        menu = QMenu(self)
        if pv.forwarded:
            menu.addAction(f"Open http://localhost:{pv.local_port}", lambda: self._open_row(row))
            menu.addAction(f"Open https://localhost:{pv.local_port}", lambda: self._open_row(row, "https"))
            menu.addAction(
                f"Copy localhost:{pv.local_port}",
                lambda: QGuiApplication.clipboard().setText(f"localhost:{pv.local_port}"),
            )
            menu.addSeparator()
            menu.addAction("Stop forwarding", lambda: self._set_forwarded(pv.port, False))
        else:
            menu.addAction("Forward this port", lambda: self._set_forwarded(pv.port, True))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "About Tunnel Bee",
            f"<b>Tunnel Bee {__version__}</b><br>"
            "Forward every port of an SSH server to localhost, automatically.<br><br>"
            '<a href="https://github.com/0xK0105/Tunnel-Bee">github.com/0xK0105/Tunnel-Bee</a>',
        )

    # -------------------------------------------------------------- prompts
    def _ask(self, kind: str, args: tuple):
        """Called from the engine thread; blocks until the GUI thread answers."""
        req = _Prompt(kind, args)
        self.bridge.prompt.emit(req)
        while not req.done.wait(0.5):
            if self._quitting:
                return None
        return req.result

    def _answer_prompt(self, req: _Prompt) -> None:
        try:
            self._show_window()
            if req.kind == "hostkey":
                host, key_type, fp = req.args
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Question)
                box.setWindowTitle("Unknown host key")
                box.setText(f"The authenticity of <b>{host}</b> can't be established.")
                box.setInformativeText(
                    f"{key_type} key fingerprint:\n{fp}\n\n"
                    "Check it matches the server, then trust it?\n"
                    "(It will be saved to ~/.ssh/known_hosts.)"
                )
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                box.setDefaultButton(QMessageBox.No)
                req.result = box.exec() == QMessageBox.Yes
            elif req.kind == "secret":
                _kind, text = req.args
                value, ok = QInputDialog.getText(self, APP_NAME, text, QLineEdit.Password)
                req.result = value if ok else None
        finally:
            req.done.set()

    # -------------------------------------------------------------- refresh
    def _refresh(self) -> None:
        snap = self.engine.snapshot()
        self._snapshot = snap

        color = STATUS_COLORS.get(snap.status, QColor("gray")).name()
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 16px;")
        target = snap.host_label or snap.host or ""
        text = {
            DISCONNECTED: "Not connected",
            CONNECTING: f"Connecting to {target}…",
            RECONNECTING: f"Connection lost — reconnecting to {target}…",
            CONNECTED: f"Connected to {target} — {snap.forwarded_count} port(s) forwarded",
            ERROR: f"Error: {snap.error}",
        }.get(snap.status, snap.status)
        if snap.status == RECONNECTING and snap.error:
            text += f" ({snap.error})"
        self.status_text.setText(text)
        self.connect_btn.setText("Connect" if snap.status in (DISCONNECTED, ERROR) else "Disconnect")
        self.refresh_btn.setEnabled(snap.status == CONNECTED)

        self._fill_table(snap)
        self._update_tray(snap)

    def _fill_table(self, snap: Snapshot) -> None:
        selected = self._port_at(self.table.currentRow())
        selected_port = selected.port if selected else None
        self.table.blockSignals(True)
        self.table.setRowCount(len(snap.ports))
        bold = QFont()
        bold.setBold(True)
        for row, pv in enumerate(snap.ports):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            check.setCheckState(Qt.Checked if pv.wanted else Qt.Unchecked)
            check.setData(Qt.UserRole, pv.port)
            self.table.setItem(row, 0, check)

            port_item = QTableWidgetItem(str(pv.port))
            port_item.setFont(bold)
            self.table.setItem(row, 1, port_item)
            self.table.setItem(row, 2, QTableWidgetItem(pv.addresses))
            self.table.setItem(row, 3, QTableWidgetItem(pv.processes or "—"))

            local = QTableWidgetItem(f"localhost:{pv.local_port}" if pv.forwarded else "")
            if pv.forwarded and pv.local_port != pv.port:
                local.setToolTip(f"Port {pv.port} is busy or privileged on this machine, remapped to {pv.local_port}")
                local.setText(local.text() + "  (remapped)")
            self.table.setItem(row, 4, local)

            if pv.forwarded and pv.error:
                status, color = f"⚠ {pv.error}", "#D29922"
            elif pv.forwarded:
                conns = f" · {pv.active_connections} open" if pv.active_connections else ""
                status, color = f"● forwarded{conns}", "#2EA043"
            elif pv.wanted and pv.error:
                status, color = f"⚠ {pv.error}", "#DA3633"
            elif pv.wanted:
                status, color = "starting…", "#8B949E"
            else:
                status, color = "—", "#8B949E"
            status_item = QTableWidgetItem(status)
            status_item.setForeground(QColor(color))
            status_item.setToolTip(pv.error or "")
            self.table.setItem(row, 5, status_item)

            if pv.port == selected_port:
                self.table.selectRow(row)
        self.table.blockSignals(False)

    def _update_tray(self, snap: Snapshot) -> None:
        if not self.tray:
            return
        sig = (snap.status, snap.error, snap.host_label, tuple((p.port, p.local_port) for p in snap.ports if p.forwarded))
        if sig == self._last_tray_sig:
            return
        self._last_tray_sig = sig
        self.tray.setIcon(bee_icon(snap.status))
        self.tray.setToolTip(f"{APP_NAME} — {self.status_text.text()}")

        m = self.tray_menu
        m.clear()
        head = m.addAction(self.status_text.text())
        head.setEnabled(False)
        m.addAction("Show window", self._show_window)
        forwarded = [p for p in snap.ports if p.forwarded]
        if forwarded:
            m.addSeparator()
            for pv in forwarded[:MAX_TRAY_PORTS]:
                label = f"{pv.port} → localhost:{pv.local_port}"
                if pv.processes:
                    label += f"   ({pv.processes})"
                m.addAction(label, lambda lp=pv.local_port: QDesktopServices.openUrl(QUrl(f"http://localhost:{lp}/")))
            if len(forwarded) > MAX_TRAY_PORTS:
                more = m.addAction(f"… and {len(forwarded) - MAX_TRAY_PORTS} more")
                more.setEnabled(False)
        m.addSeparator()
        if snap.status in (DISCONNECTED, ERROR):
            m.addAction("Connect", self._connect)
        else:
            m.addAction("Disconnect", self.engine.disconnect)
        m.addAction("Quit", self.quit)

    # ---------------------------------------------------------- window/tray
    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) and sys.platform != "darwin":
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if self._quitting or not self.tray:
            event.accept()
            self.quit()
            return
        event.ignore()
        self.hide()
        if not self.config["tray_hint_shown"]:
            self.tray.showMessage(APP_NAME, "Still running in the tray — your ports stay forwarded.", bee_icon(), 4000)
            self.config["tray_hint_shown"] = True
            self.config.save()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._timer.stop()
        if self.tray:
            self.tray.hide()
        self.engine.shutdown()
        self.config.save()
        QApplication.quit()


class _MacReopenFilter(QObject):
    """macOS: clicking the Dock icon re-opens the hidden window."""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.window = window

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.ApplicationActivate and not self.window.isVisible() and not self.window._quitting:
            self.window._show_window()
        return False


def _setup_logging(debug: bool) -> None:
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    ]
    if sys.stderr is not None:  # None in windowed PyInstaller builds on Windows
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    if not debug:
        logging.getLogger("paramiko").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tunnel-bee", description="Forward every port of an SSH server to localhost.")
    parser.add_argument("host", nargs="?", help="server to connect to (user@host[:port] or ~/.ssh/config alias)")
    parser.add_argument("--no-connect", action="store_true", help="don't connect automatically on launch")
    parser.add_argument("--minimized", action="store_true", help="start hidden in the system tray")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    _setup_logging(args.debug)
    log.info("Tunnel Bee %s starting on %s", __version__, sys.platform)

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName("tunnel-bee")
    app.setWindowIcon(bee_icon())
    app.setQuitOnLastWindowClosed(False)
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C in a terminal

    config = Config()
    autoconnect = not args.no_connect and (bool(args.host) or config["connect_on_launch"])
    window = MainWindow(config, args.host, autoconnect)
    if sys.platform == "darwin":
        window._reopen_filter = _MacReopenFilter(window)  # keep a reference
        app.installEventFilter(window._reopen_filter)
    if not (args.minimized and window.tray):
        window.show()
    app.aboutToQuit.connect(window.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
