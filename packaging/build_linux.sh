#!/usr/bin/env bash
# Build a Linux bundle (.tar.gz) and a Debian/Ubuntu package (.deb).
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
VERSION="$("$PY" -c 'import sys; sys.path.insert(0, "src"); import tunnel_bee; print(tunnel_bee.__version__)')"
ARCH_DEB="$(dpkg --print-architecture 2>/dev/null || echo amd64)"

rm -rf build dist .venv-build
"$PY" -m venv .venv-build
source .venv-build/bin/activate
python -m pip install -q --upgrade pip
python -m pip install -q . pyinstaller

pyinstaller packaging/tunnel-bee.spec --noconfirm --distpath dist --workpath build
tar -C dist -czf "dist/TunnelBee-${VERSION}-linux-$(uname -m).tar.gz" tunnel-bee

# --- .deb ---
PKG="build/deb/tunnel-bee_${VERSION}_${ARCH_DEB}"
rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" \
         "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/256x256/apps"
cp -R dist/tunnel-bee "$PKG/opt/tunnel-bee"
ln -s /opt/tunnel-bee/tunnel-bee "$PKG/usr/bin/tunnel-bee"
cp packaging/linux/tunnel-bee.desktop "$PKG/usr/share/applications/"
cp packaging/icons/tunnel-bee-256.png "$PKG/usr/share/icons/hicolor/256x256/apps/tunnel-bee.png"
SIZE="$(du -sk "$PKG" | cut -f1)"
cat > "$PKG/DEBIAN/control" <<CTRL
Package: tunnel-bee
Version: ${VERSION}
Section: net
Priority: optional
Architecture: ${ARCH_DEB}
Installed-Size: ${SIZE}
Depends: libxcb-cursor0, libxkbcommon-x11-0, libegl1, libgl1, libfontconfig1, libdbus-1-3
Suggests: gnome-shell-extension-appindicator
Maintainer: Tunnel Bee contributors <https://github.com/0xK0105/Tunnel-Bee>
Homepage: https://github.com/0xK0105/Tunnel-Bee
Description: Forward every port of an SSH server to localhost
 Tunnel Bee connects to an SSH server, detects every listening TCP port
 and forwards it to localhost automatically, with a tray icon and a window.
CTRL
dpkg-deb --root-owner-group --build "$PKG" "dist/tunnel-bee_${VERSION}_${ARCH_DEB}.deb"
echo "Built dist/tunnel-bee_${VERSION}_${ARCH_DEB}.deb"
