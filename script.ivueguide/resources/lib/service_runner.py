# -*- coding: utf-8 -*-
"""Background service startup for iVue TV Guide."""

import os

import notification
import source
import xbmc
import xbmcaddon
import xbmcvfs


def run():
    addon_id = xbmcaddon.Addon().getAddonInfo("id")
    addon = xbmcaddon.Addon(addon_id)
    translate_path = xbmcvfs.translatePath

    class Service(object):
        def __init__(self):
            self.database = source.Database()
            self.database.initialize(self.on_init)

        def on_init(self, success):
            if success:
                self.database.updateChannelAndProgramListCaches(
                    self.on_caches_updated
                )
            else:
                self.database.close()

        def on_caches_updated(self):
            if addon.getSetting("notifications.enabled") == "true":
                notifier = notification.Notification(
                    self.database, addon.getAddonInfo("path")
                )
                notifier.scheduleNotifications()

            self.database.close(None)

    skin = addon.getSetting("skin")
    skin_path = translate_path(
        os.path.join("special://home", "addons", addon_id, "resources", "skins")
    )
    if skin not in os.listdir(skin_path):
        addon.setSetting("skin", "Default")

    try:
        if addon.getSetting("cache.data.on.xbmc.startup") == "true":
            Service()
    except source.SourceNotConfiguredException:
        pass
    except Exception as exc:
        xbmc.log(
            "[script.ivueguide] Uncaught exception in service: {}".format(str(exc)),
            xbmc.LOGDEBUG,
        )

    if str(addon.getSetting("autostart")) == "true":
        xbmc.executebuiltin("RunAddon(" + addon_id + ")")
