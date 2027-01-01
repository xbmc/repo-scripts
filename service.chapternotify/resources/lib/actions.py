# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""Script actions run from the trigger key and the settings buttons.

The "show" action runs on every key press, so this module imports nothing
of the add-on's own at module level: "show" only signals the running
service through a Home window property, and the service does the work on
its next tick.
"""

import time

import xbmc
import xbmcgui

TRIGGER_PROPERTY = "chapternotify.trigger"
_EXAMPLE_SECONDS = 4.0


def main(argv):
    action = argv[1] if len(argv) > 1 else ""
    if action == "show":
        xbmcgui.Window(10000).setProperty(TRIGGER_PROPERTY, str(int(time.time() * 1000)))
    elif action == "remove_keymap":
        _remove_keymap()
    elif action == "test_overlay":
        _test_overlay()


def _notify(string_id, icon):
    import xbmcaddon
    addon = xbmcaddon.Addon()
    xbmcgui.Dialog().notification(
        addon.getAddonInfo("name"), addon.getLocalizedString(string_id), icon, 3000)


def _remove_keymap():
    from resources.lib import keymap, log
    log.init()
    if not keymap.is_installed():
        _notify(32202, xbmcgui.NOTIFICATION_INFO)
    elif keymap.remove():
        _notify(32200, xbmcgui.NOTIFICATION_INFO)
    else:
        _notify(32201, xbmcgui.NOTIFICATION_ERROR)


class _TestDialog(xbmcgui.WindowDialog):
    """Holds the example, because without a video there is no video window to draw in."""

    closed = False

    def onAction(self, action):
        self.closed = True


def _examples():
    """A track as CrateDigger writes it, and a chapter of a movie."""
    from resources.lib.chapters import parse_chapter_name
    track = parse_chapter_name("FISHER & AR/CO - Ocean [CATCH & RELEASE]")
    movie = parse_chapter_name("The Escape")
    return ({**track, "name": track["raw"], "number": "5", "total": "24"},
            {**movie, "name": movie["raw"], "number": "12", "total": "24"})


def _test_overlay():
    from resources.lib import log
    from resources.lib.drawing import HIDE_SECONDS
    from resources.lib.overlay import create_chapter_overlay
    log.init()

    monitor = xbmc.Monitor()
    dialog = _TestDialog()
    dialog.show()
    try:
        for example in _examples():
            drawing = create_chapter_overlay(example, dialog)
            left = _EXAMPLE_SECONDS
            while left > 0 and not dialog.closed and not monitor.waitForAbort(0.1):
                left -= 0.1
            drawing.hide()
            if left <= 0:
                monitor.waitForAbort(HIDE_SECONDS)
            drawing.remove()
            if left > 0:
                break
    finally:
        dialog.close()
