# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Application icon shared with the iOS AppIcon asset."""

from __future__ import annotations

import os
from typing import Protocol

from PySide6.QtGui import QIcon


class _IconTarget(Protocol):
    def setWindowIcon(self, icon: QIcon) -> None: ...


_ICON_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "assets", "scenescape-handheld.png")
)


def app_icon() -> QIcon:
    """!Return the Scenescape Handheld window / launcher icon."""
    return QIcon(_ICON_PATH) if os.path.isfile(_ICON_PATH) else QIcon()


def apply_app_icon(target: _IconTarget) -> None:
    """!Set the shared app icon on a QApplication or top-level window."""
    icon = app_icon()
    if not icon.isNull():
        target.setWindowIcon(icon)
