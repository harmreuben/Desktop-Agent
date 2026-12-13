"""Line icons drawn in code (no image files): crisp at any screen scale and tinted to the theme."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _path(name: str) -> QPainterPath:  # noqa: C901 - one small drawing per icon
    p = QPainterPath()
    if name == "home":
        p.moveTo(3, 11)
        p.lineTo(12, 4)
        p.lineTo(21, 11)
        p.moveTo(5.5, 9.5)
        p.lineTo(5.5, 20)
        p.lineTo(18.5, 20)
        p.lineTo(18.5, 9.5)
        p.addRoundedRect(QRectF(10, 14, 4, 6), 1, 1)
    elif name == "grid":
        for x, y in ((4, 4), (13.5, 4), (4, 13.5), (13.5, 13.5)):
            p.addRoundedRect(QRectF(x, y, 6.5, 6.5), 1.8, 1.8)
    elif name == "chat":
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 12), 3.5, 3.5)
        p.moveTo(8, 16.5)
        p.lineTo(7, 20.5)
        p.lineTo(12, 16.5)
    elif name == "monitor":
        p.addRoundedRect(QRectF(3, 4.5, 18, 12), 2, 2)
        p.moveTo(9, 20)
        p.lineTo(15, 20)
        p.moveTo(12, 16.5)
        p.lineTo(12, 20)
    elif name == "list":
        for y in (6.5, 12, 17.5):
            p.addEllipse(QPointF(5, y), 1.1, 1.1)
            p.moveTo(9, y)
            p.lineTo(20, y)
    elif name == "shield":
        p.moveTo(12, 3.5)
        p.lineTo(19.5, 6.5)
        p.cubicTo(19.5, 13, 16.5, 18, 12, 20.5)
        p.cubicTo(7.5, 18, 4.5, 13, 4.5, 6.5)
        p.closeSubpath()
        p.moveTo(8.8, 12)
        p.lineTo(11.2, 14.4)
        p.lineTo(15.4, 9.8)
    elif name == "clock":
        p.addEllipse(QPointF(12, 12), 8.5, 8.5)
        p.moveTo(12, 7.5)
        p.lineTo(12, 12)
        p.lineTo(15.2, 14)
    elif name == "memory":
        p.addRoundedRect(QRectF(5, 3.5, 14, 17), 2.5, 2.5)
        for y in (8, 12, 16):
            p.moveTo(8.5, y)
            p.lineTo(15.5, y)
    elif name == "gauge":
        p.arcMoveTo(QRectF(3.5, 5, 17, 17), 200)
        p.arcTo(QRectF(3.5, 5, 17, 17), 200, -220)
        p.moveTo(12, 13.5)
        p.lineTo(16, 9.5)
        p.addEllipse(QPointF(12, 13.5), 1.2, 1.2)
    elif name == "send":
        p.moveTo(3.5, 11)
        p.lineTo(20.5, 4)
        p.lineTo(14.5, 20)
        p.lineTo(11, 13)
        p.closeSubpath()
        p.moveTo(11, 13)
        p.lineTo(20.5, 4)
    elif name == "gear":
        p.addEllipse(QPointF(12, 12), 3, 3)
        for i in range(8):
            a = math.radians(i * 45)
            p.moveTo(12 + 6 * math.cos(a), 12 + 6 * math.sin(a))
            p.lineTo(12 + 8.6 * math.cos(a), 12 + 8.6 * math.sin(a))
        p.addEllipse(QPointF(12, 12), 6, 6)
    elif name == "code":
        p.moveTo(8.5, 7)
        p.lineTo(3.5, 12)
        p.lineTo(8.5, 17)
        p.moveTo(15.5, 7)
        p.lineTo(20.5, 12)
        p.lineTo(15.5, 17)
        p.moveTo(13.5, 5)
        p.lineTo(10.5, 19)
    elif name == "table":
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 15), 2, 2)
        p.moveTo(3.5, 9.5)
        p.lineTo(20.5, 9.5)
        p.moveTo(3.5, 14.5)
        p.lineTo(20.5, 14.5)
        p.moveTo(9.5, 4.5)
        p.lineTo(9.5, 19.5)
    elif name == "window":
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.5, 2.5)
        p.moveTo(3.5, 9)
        p.lineTo(20.5, 9)
        p.addEllipse(QPointF(6.5, 6.8), 0.6, 0.6)
        p.addEllipse(QPointF(8.8, 6.8), 0.6, 0.6)
    elif name == "layers":
        p.moveTo(12, 4)
        p.lineTo(20.5, 8.5)
        p.lineTo(12, 13)
        p.lineTo(3.5, 8.5)
        p.closeSubpath()
        p.moveTo(3.5, 12.5)
        p.lineTo(12, 17)
        p.lineTo(20.5, 12.5)
        p.moveTo(3.5, 16)
        p.lineTo(12, 20.5)
        p.lineTo(20.5, 16)
    elif name == "search":
        p.addEllipse(QPointF(10.5, 10.5), 6, 6)
        p.moveTo(15, 15)
        p.lineTo(20.5, 20.5)
    elif name == "map":
        p.moveTo(3.5, 6)
        p.lineTo(9, 4)
        p.lineTo(15, 6)
        p.lineTo(20.5, 4)
        p.lineTo(20.5, 18)
        p.lineTo(15, 20)
        p.lineTo(9, 18)
        p.lineTo(3.5, 20)
        p.closeSubpath()
        p.moveTo(9, 4)
        p.lineTo(9, 18)
        p.moveTo(15, 6)
        p.lineTo(15, 20)
    elif name == "globe":
        p.addEllipse(QPointF(12, 12), 8.5, 8.5)
        p.addEllipse(QRectF(8.2, 3.5, 7.6, 17))
        p.moveTo(3.5, 12)
        p.lineTo(20.5, 12)
    elif name == "cursor":
        p.moveTo(5, 4)
        p.lineTo(18.5, 11)
        p.lineTo(12.5, 12.5)
        p.lineTo(10, 18.5)
        p.closeSubpath()
        p.moveTo(12.5, 12.5)
        p.lineTo(18, 18)
    elif name == "spark":
        p.moveTo(12, 3)
        p.cubicTo(12.8, 8.5, 15.5, 11.2, 21, 12)
        p.cubicTo(15.5, 12.8, 12.8, 15.5, 12, 21)
        p.cubicTo(11.2, 15.5, 8.5, 12.8, 3, 12)
        p.cubicTo(8.5, 11.2, 11.2, 8.5, 12, 3)
    elif name == "play":
        p.moveTo(8, 5)
        p.lineTo(19, 12)
        p.lineTo(8, 19)
        p.closeSubpath()
    elif name == "pause":
        p.addRoundedRect(QRectF(7, 5, 3.4, 14), 1, 1)
        p.addRoundedRect(QRectF(13.6, 5, 3.4, 14), 1, 1)
    elif name == "stop":
        p.addRoundedRect(QRectF(6, 6, 12, 12), 2.5, 2.5)
    elif name == "check":
        p.addEllipse(QPointF(12, 12), 8.5, 8.5)
        p.moveTo(8.3, 12.2)
        p.lineTo(10.9, 14.8)
        p.lineTo(15.9, 9.4)
    return p


FILLED = {"play", "stop"}


def pixmap(name: str, color: str, size: int = 18, ratio: float = 2.0, width: float = 1.7) -> QPixmap:
    pix = QPixmap(int(size * ratio), int(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 24, size / 24)
    pen = QPen(QColor(color), width * 24 / size * (size / 20), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    if name in FILLED:
        painter.setBrush(QColor(color))
    painter.drawPath(_path(name))
    painter.end()
    return pix


def icon(name: str, color: str, selected: str | None = None, size: int = 18) -> QIcon:
    """An icon in ``color``; with ``selected``, a second colour for the selected/active state."""
    result = QIcon()
    result.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal)
    if selected:
        result.addPixmap(pixmap(name, selected, size), QIcon.Mode.Selected)
        result.addPixmap(pixmap(name, selected, size), QIcon.Mode.Active)
    return result


def brand_mark(size: int = 34, start: str = "#7c8cff", end: str = "#b07cff") -> QPixmap:
    """DeskAgent's mark: a rounded square with a soft gradient and a cursor."""
    from PySide6.QtGui import QLinearGradient

    ratio = 2.0
    pix = QPixmap(int(size * ratio), int(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0, QColor(start))
    gradient.setColorAt(1, QColor(end))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.28, size * 0.28)
    painter.scale(size / 24, size / 24)
    painter.setPen(QPen(QColor("#ffffff"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(QColor("#ffffff"))
    cursor = QPainterPath()
    cursor.moveTo(8, 6.5)
    cursor.lineTo(17, 11.3)
    cursor.lineTo(13, 12.4)
    cursor.lineTo(11.2, 16.6)
    cursor.closeSubpath()
    painter.drawPath(cursor)
    painter.end()
    return pix
