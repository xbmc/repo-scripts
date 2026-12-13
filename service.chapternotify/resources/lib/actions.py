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


def _test_overlay():
    from resources.lib import log
    from resources.lib.chapters import parse_chapter_name
    from resources.lib.overlay import create_chapter_overlay
    log.init()

    overlay = create_chapter_overlay(parse_chapter_name("FISHER & AR/CO - Ocean [CATCH & RELEASE]"))
    xbmc.Monitor().waitForAbort(6)
    try:
        overlay.close()
    except RuntimeError:
        pass
