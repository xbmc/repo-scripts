# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""The route for a skin that draws the notification itself.

The names here are an interface for skins that are not ours: they are not
removed and do not change their meaning within one interface number.
"""
from typing import Dict, Optional

import xbmc
import xbmcgui

INTERFACE = 1

# Set by the skin, to its own id.
DRAWN_BY_SKIN = "ChapterNotify.DrawnBySkin"

_PREFIX = "ChapterNotify."
# What a skin finds with that prefix. Interface is there while the service
# runs, Show while there is a notification. The others keep their last value.
NAMES = ("Interface", "Show", "Position", "Layout", "Track", "Artist", "Label", "Raw",
         "Animation", "ShowBackground", "Accent", "AccentGlow", "Background",
         "SlideFrom", "Number", "Total", "Name", "ShowNumber")


def skin_draws() -> bool:
    """Whether the active skin draws the notification.

    Compared with the skin of this moment: Kodi keeps the property when the
    user goes on to another skin.
    """
    return _home().getProperty(DRAWN_BY_SKIN) == xbmc.getSkinDir()


def announce() -> None:
    """The service runs. Also clears what an earlier run left behind."""
    withdraw()
    _home().setProperty(_PREFIX + "Interface", str(INTERFACE))


def withdraw() -> None:
    for name in NAMES:
        _home().clearProperty(_PREFIX + name)


class SkinDrawing:
    """One notification that the skin draws. Used like a Drawing."""

    def __init__(self, values: Dict[str, str]) -> None:
        self._values = values

    # The one the skin shows now: a late removal of an older one must not hide it.
    _shown: Optional["SkinDrawing"] = None

    def show(self) -> None:
        for name, value in self._values.items():
            # Kodi crashes on a lone surrogate.
            _home().setProperty(_PREFIX + name, value.encode("utf-8", "replace").decode("utf-8"))
        # Last, so that the skin never shows it half filled.
        _home().setProperty(_PREFIX + "Show", "1")
        SkinDrawing._shown = self

    def hide(self) -> None:
        """The other names stay, because the skin still shows them during its animation."""
        if SkinDrawing._shown is self:
            _home().clearProperty(_PREFIX + "Show")
            SkinDrawing._shown = None

    def remove(self) -> None:
        self.hide()


def _home():
    return xbmcgui.Window(10000)
