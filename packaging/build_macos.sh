#!/usr/bin/env bash
# Build "Tunnel Bee.app" and a drag-to-Applications .dmg on macOS.
#   ./packaging/build_macos.sh          (uses python3.12 if available, else python3)
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-$(command -v python3.12 || command -v python3)}"
VERSION="$("$PY" -c 'import sys; sys.path.insert(0, "src"); import tunnel_bee; print(tunnel_bee.__version__)')"
ARCH="$(uname -m)"

rm -rf build dist .venv-build
"$PY" -m venv .venv-build
source .venv-build/bin/activate
python -m pip install -q --upgrade pip
python -m pip install -q . pyinstaller

pyinstaller packaging/tunnel-bee.spec --noconfirm --distpath dist --workpath build

APP="dist/Tunnel Bee.app"
# Ad-hoc signature (required on Apple Silicon). Not notarized: see README.
codesign --force --deep --sign - "$APP"

STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="dist/TunnelBee-${VERSION}-macOS-${ARCH}.dmg"
hdiutil create -volname "Tunnel Bee" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
echo "Built $DMG"
