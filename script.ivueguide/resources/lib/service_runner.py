# -*- coding: utf-8 -*-
"""Background service startup for iVue TV Guide."""

import os
import sys
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = "script.ivueguide"


def run():
    addon = xbmcaddon.Addon(ADDON_ID)
    addon_path = addon.getAddonInfo("path")
    if addon_path not in sys.path:
        sys.path.insert(0, addon_path)

    translate_path = xbmcvfs.translatePath
    skin = addon.getSetting("skin")
    skin_path = translate_path(
        os.path.join("special://home", "addons", ADDON_ID, "resources", "skins")
    )
    try:
        if skin not in os.listdir(skin_path):
            addon.setSetting("skin", "Default")
    except Exception:
        pass

    if str(addon.getSetting("autostart")).lower() == "true":
        import gui
        win = xbmcgui.Window(10000)
        if win.getProperty("ivue.guide.running") != "true":
            monitor = xbmc.Monitor()
            while not monitor.abortRequested() and xbmcgui.getCurrentWindowId() not in (10000, 10025):
                if monitor.waitForAbort(0.05):
                    break
            if not monitor.abortRequested() and win.getProperty("ivue.guide.running") != "true":
                w = gui.TVGuide()
                w.doModal()
                del w
        return

    import notification
    import source

    class Service(object):
        def __init__(self):
            self.database = source.Database()
            self.database.initialize(self.on_init)

        def on_init(self, success):
            if success:
                notifier = notification.Notification(
                    self.database, addon_path
                )
                notifier.scheduleNotifications()
            self.database.close(None)

    try:
        if addon.getSetting("notifications.enabled") == "true":
            Service()
    except source.SourceNotConfiguredException:
        pass
    except Exception as exc:
        xbmc.log(
            f"[{ADDON_ID}] Uncaught exception in service: {exc}",
            xbmc.LOGDEBUG,
        )
