# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""The background service: starts the player and monitor, then ticks until Kodi exits."""

import shutil

import xbmc
import xbmcvfs

# Copies of a window file, one set per skin, that versions up to 0.8.4 made.
_OLD_COPIES = "special://profile/addon_data/service.chapternotify/skingen"


def main():
    try:
        from resources.lib import log
        log.init()
        log.info("Service starting", event="service.start")

        from resources.lib.drawing import clear_drawn
        clear_drawn()
        from resources.lib import skin
        skin.announce()
        shutil.rmtree(xbmcvfs.translatePath(_OLD_COPIES), ignore_errors=True)

        from resources.lib.player import ChapterMonitor, ChapterPlayer
        player = ChapterPlayer()
        monitor = ChapterMonitor(player)
        log.info("Service started", event="service.ready")
    except Exception as e:
        xbmc.log("[ChapterNotify] Failed to start: {}".format(e), xbmc.LOGERROR)
        import traceback
        xbmc.log("[ChapterNotify] {}".format(traceback.format_exc()), xbmc.LOGERROR)
        # Stay alive until Kodi exits: a service that returns early is
        # restarted by Kodi, and would fail the same way in a loop.
        fallback = xbmc.Monitor()
        while not fallback.abortRequested():
            if fallback.waitForAbort(10):
                break
        return

    while not monitor.abortRequested():
        player.tick()
        interval_s = player.get_tick_interval_ms() / 1000.0
        if monitor.waitForAbort(interval_s):
            break

    player.cleanup()
    clear_drawn()
    skin.withdraw()
    log.info("Service stopped", event="service.stop")
