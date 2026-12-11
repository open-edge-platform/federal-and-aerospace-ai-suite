# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Shared "Powered by Intel" watermark used on the main view and startup splash."""

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

_LOGO_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "assets", "intel-logo.svg")
_LOGO_WIDTH = 72
_LOGO_SUPERSAMPLE = (
    4  # render at higher resolution then downscale, to avoid blurring fine strokes (e.g. the "n")
)
_MARGIN = 12


def _render_logo_pixmap(width: int) -> QPixmap:
    """!Rasterize the logo directly from its vector data at a supersampled size."""
    renderer = QSvgRenderer(_LOGO_PATH)
    if not renderer.isValid():
        return QPixmap()
    view_box = renderer.viewBoxF()
    aspect = (view_box.width() / view_box.height()) if view_box.height() else (388.2 / 150.6)
    render_width = width * _LOGO_SUPERSAMPLE
    render_height = round(render_width / aspect)
    pixmap = QPixmap(render_width, render_height)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # Without an explicit target rect, QSvgRenderer draws at native viewBox
    # units, clipping anything past the pixmap's edge instead of scaling to fit.
    renderer.render(painter, QRectF(0, 0, render_width, render_height))
    painter.end()
    pixmap.setDevicePixelRatio(_LOGO_SUPERSAMPLE)
    return pixmap


def build_watermark(parent: QWidget) -> QWidget:
    """!Build a small non-interactive "Powered by Intel" watermark widget."""
    watermark = QWidget(parent)
    watermark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    watermark.setStyleSheet("background: transparent;")
    layout = QVBoxLayout(watermark)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(1)

    powered_by = QLabel("Powered by", watermark)
    powered_by.setAlignment(Qt.AlignmentFlag.AlignLeft)
    powered_by.setStyleSheet(
        "color: rgba(255, 255, 255, 190); font-size: 9px; background: transparent;"
    )
    layout.addWidget(powered_by)

    logo = QLabel(watermark)
    logo.setAlignment(Qt.AlignmentFlag.AlignLeft)
    pixmap = _render_logo_pixmap(_LOGO_WIDTH)
    if not pixmap.isNull():
        logo.setPixmap(pixmap)
    layout.addWidget(logo)

    watermark.adjustSize()
    return watermark


def position_watermark(watermark: QWidget, container: QWidget, corner: str = "lower-right") -> None:
    """!Move the watermark to the given corner of its container, with a fixed margin."""
    if watermark is None or container is None:
        return
    x = (
        _MARGIN
        if corner.endswith("left")
        else max(_MARGIN, container.width() - watermark.width() - _MARGIN)
    )
    y = (
        _MARGIN
        if corner.startswith("upper")
        else max(_MARGIN, container.height() - watermark.height() - _MARGIN)
    )
    watermark.move(x, y)
    watermark.raise_()
