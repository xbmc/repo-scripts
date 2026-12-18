# -*- coding: utf-8 -*-
"""Launch the iVue TV Guide window."""

import os
import urllib.request
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs
import ivue_dialog


def run():
    addon_id = xbmcaddon.Addon().getAddonInfo("id")
    addon = xbmcaddon.Addon(addon_id)
    translate_path = xbmcvfs.translatePath
    skin = addon.getSetting("skin")
    skin_path = translate_path(
        os.path.join("special://home", "addons", addon_id, "resources", "skins")
    )
    
    if skin not in os.listdir(skin_path):
        skin = "Default"
        addon.setSetting("skin", skin)

    if not addon.getSettingBool("disclaimer_accepted"):
        accepted = ivue_dialog.yesno(
            "Disclaimer",
            "This add-on will download guide and configuration files\nfrom external sources.\n\nDo you wish to continue?",
            nolabel="Decline",
            yeslabel="Accept",
            default_yes=False,
        )
        if accepted is not True:
            return
        addon.setSettingBool("disclaimer_accepted", True)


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
