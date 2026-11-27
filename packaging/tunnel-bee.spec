# PyInstaller spec — one file for macOS (.app), Windows (.exe) and Linux (folder).
# Build with:  pyinstaller packaging/tunnel-bee.spec --noconfirm
import os
import sys

HERE = os.path.abspath(SPECPATH)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
from tunnel_bee import __version__  # noqa: E402

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
ICON = os.path.join(HERE, "icons", "tunnel-bee." + ("ico" if IS_WIN else "icns" if IS_MAC else "png"))

a = Analysis(
    [os.path.join(HERE, "launcher.py")],
    pathex=[os.path.join(ROOT, "src")],
    excludes=["tkinter", "unittest", "pydoc", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if IS_WIN:
    # single self-contained TunnelBee.exe
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="TunnelBee", icon=ICON, console=False, upx=False,
    )
else:
    exe = EXE(
        pyz, a.scripts, [], exclude_binaries=True,
        name="tunnel-bee", icon=ICON, console=False, upx=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, name="tunnel-bee", upx=False)
    if IS_MAC:
        app = BUNDLE(
            coll,
            name="Tunnel Bee.app",
            icon=ICON,
            bundle_identifier="io.github.0xk0105.tunnelbee",
            version=__version__,
            info_plist={
                "CFBundleName": "Tunnel Bee",
                "CFBundleDisplayName": "Tunnel Bee",
                "CFBundleShortVersionString": __version__,
                "NSHighResolutionCapable": True,
                "LSMinimumSystemVersion": "11.0",
                "NSHumanReadableCopyright": "MIT License",
            },
        )
