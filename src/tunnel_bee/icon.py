"""The Tunnel Bee icon, drawn with QPainter so no image file has to be shipped."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

YELLOW = QColor("#FFC53D")
BLACK = QColor("#1F1A17")
WING = QColor(200, 230, 255, 210)

# Status dot colors, also used by the window
STATUS_COLORS = {
    "connected": QColor("#2EA043"),
    "connecting": QColor("#D29922"),
    "reconnecting": QColor("#D29922"),
    "error": QColor("#DA3633"),
    "disconnected": QColor("#8B949E"),
}


def bee_pixmap(size: int = 256, status: str | None = None) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256.0, size / 256.0)
    outline = QPen(BLACK, 10, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    # wings
    p.setPen(QPen(BLACK, 8))
    p.setBrush(WING)
    p.drawEllipse(QRectF(70, 22, 70, 92))
    p.drawEllipse(QRectF(128, 30, 64, 84))

    # stinger
    p.setPen(outline)
    p.setBrush(BLACK)
    sting = QPainterPath(QPointF(214, 150))
    sting.lineTo(246, 160)
    sting.lineTo(212, 176)
    sting.closeSubpath()
    p.drawPath(sting)

    # body + stripes (clipped to the body)
    body = QRectF(52, 92, 172, 132)
    body_path = QPainterPath()
    body_path.addEllipse(body)
    p.setPen(Qt.NoPen)
    p.setBrush(YELLOW)
    p.drawPath(body_path)
    p.save()
    p.setClipPath(body_path)
    p.setBrush(BLACK)
    for x in (100, 144, 188):
        p.drawRect(QRectF(x, 80, 22, 160))
    p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(outline)
    p.drawPath(body_path)

    # head
    p.setBrush(BLACK)
    p.drawEllipse(QRectF(14, 118, 70, 70))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("white"))
    p.drawEllipse(QRectF(34, 136, 16, 16))

    # status dot (tray)
    if status and status in STATUS_COLORS:
        p.setPen(QPen(QColor("white"), 10))
        p.setBrush(QBrush(STATUS_COLORS[status]))
        p.drawEllipse(QRectF(168, 168, 80, 80))
    p.end()
    return pm


def bee_icon(status: str | None = None) -> QIcon:
    icon = QIcon()
    for s in (16, 22, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(bee_pixmap(s, status))
    return icon
