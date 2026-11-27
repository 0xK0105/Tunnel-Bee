"""Render the app icon to packaging/icons/ (PNG, ICO for Windows, ICNS for macOS).

    pip install PySide6-Essentials pillow
    python packaging/make_icons.py
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from PIL import Image  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from tunnel_bee.icon import bee_pixmap  # noqa: E402

out = os.path.join(HERE, "icons")
os.makedirs(out, exist_ok=True)
app = QGuiApplication([])

png = os.path.join(out, "tunnel-bee.png")
bee_pixmap(1024).save(png)
img = Image.open(png)
img.save(os.path.join(out, "tunnel-bee.ico"), sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
img.save(os.path.join(out, "tunnel-bee.icns"))
img.resize((256, 256), Image.LANCZOS).save(os.path.join(out, "tunnel-bee-256.png"))
print("icons written to", out)
