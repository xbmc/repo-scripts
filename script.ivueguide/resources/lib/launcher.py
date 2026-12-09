# -*- coding: utf-8 -*-
"""Launch the iVue TV Guide window."""

import os
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs


def run():
    addon_id = xbmcaddon.Addon().getAddonInfo("id")
    addon = xbmcaddon.Addon(addon_id)
    translate_path = xbmcvfs.translatePath

    skin = addon.getSetting("skin")
    skin_path = translate_path(
        os.path.join("special://home", "addons", addon_id, "resources", "skins")
    )
    if skin not in os.listdir(skin_path):
        addon.setSetting("skin", "Default")

    save_path = translate_path(
        os.path.join("special://profile", "addon_data", addon_id)
    )
    ini_file = translate_path(
        os.path.join("special://profile", "addon_data", addon_id, "addons.ini")
    )
    ivue_ini = (
        "https://raw.githubusercontent.com/totaltec2014/ivue4/refs/heads/main/"
        "script.ivueguide/addons.ini"
    )

    dialog = xbmcgui.Dialog()

    if not os.path.exists(save_path):
        os.makedirs(save_path)

    try:
        request = urllib.request.Request(
            ivue_ini, headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read()

        with xbmcvfs.File(ini_file, "wb") as file_handle:
            file_handle.write(data)
    except Exception as exc:
        xbmc.log(
            "Download failed for addons.ini: {}".format(str(exc)),
            xbmc.LOGERROR,
        )

    try:
        import gui

        window = gui.TVGuide()
        window.doModal()
        del window
    except Exception as exc:
        dialog.ok(addon_id, str(exc))
