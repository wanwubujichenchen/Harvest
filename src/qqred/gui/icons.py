"""程序图标：用 QPainter 画一个红包，避免额外二进制资源。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QPixmap


def _pixmap(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    margin = size * 0.08
    body = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(QColor("#d92b2b")))
    painter.drawRoundedRect(body, size * 0.12, size * 0.12)
    flap = QRectF(body.left(), body.top(), body.width(), body.height() * 0.34)
    painter.setBrush(QBrush(QColor("#f04a4a")))
    painter.drawRoundedRect(flap, size * 0.12, size * 0.12)
    painter.setBrush(QBrush(QColor("#ffd24a")))
    coin = QRectF(
        body.center().x() - size * 0.13,
        body.center().y() - size * 0.02,
        size * 0.26,
        size * 0.26,
    )
    painter.drawEllipse(coin)
    painter.setPen(QPen(QColor("#b8860b"), max(1.0, size * 0.015)))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(coin)
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(_pixmap(size))
    return icon
