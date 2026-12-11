# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!User-facing notices from non-UI code.

``user_notice`` shows a toast in the session view.  Only WARNING+ log lines
reach the UI on their own, so state changes the user must act on (floor tap
result, map merged, map saved) call this explicitly rather than relying on
``log.info``.  Without a registered sink (tests, headless) notices are logged.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)

TONES = ("info", "success", "warning", "error")

_sink: Callable[[str, str], None] | None = None
_lock = threading.Lock()


def set_sink(fn: Callable[[str, str], None] | None) -> None:
    """!Install the UI delivery callback (thread-safe to call from any thread)."""
    global _sink
    with _lock:
        _sink = fn


def user_notice(text: str, tone: str = "info") -> None:
    """!Show ``text`` to the user as a toast; tone is info|success|warning|error."""
    msg = str(text or "").strip()
    if not msg:
        return
    if tone not in TONES:
        tone = "info"
    with _lock:
        sink = _sink
    log.info("notice[%s]: %s", tone, msg)
    if sink is None:
        return
    try:
        sink(msg, tone)
    except Exception:
        log.debug("user_notice sink failed", exc_info=True)
