# SPDX-License-Identifier: GPL-3.0-or-later
"""Shows today's name days once when Kodi starts, if the user has switched it on."""
import datetime

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import namedays


def main():
    addon = xbmcaddon.Addon()
    if not addon.getSettings().getBool('notify'):
        return
    names = namedays.names_on(namedays.load(), datetime.date.today())
    # Give the home screen a moment to appear, but stop at once when Kodi is closing.
    if names and not xbmc.Monitor().waitForAbort(5):
        icon = addon.getAddonInfo('icon')
        xbmcgui.Dialog().notification(addon.getLocalizedString(32009), ', '.join(names), icon, 8000)
