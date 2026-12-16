import xbmc
import xbmcgui
import xbmcaddon
import sys
import json
import ivue_dialog
from utils import local_strings as strings

ADDONID = 'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)

program = sys.argv[1] if len(sys.argv) > 1 else ''
channelTitle = sys.argv[2] if len(sys.argv) > 2 else ''
channelId = sys.argv[3] if len(sys.argv) > 3 else ''
description = sys.argv[4] if len(sys.argv) > 4 else ''

programTitle = '[COLOR orange][B]%s[/B][/COLOR]' % program.replace(' (?)', '')


def askUser():
    yes = ivue_dialog.yesno(
        strings(30107),
        strings(30126, (programTitle, description)),
        nolabel=strings(30124),
        yeslabel=strings(30125)
    )

    if yes is True:
        win = xbmcgui.Window(10000)
        payload = json.dumps({
            'channelId': channelId,
            'channelTitle': channelTitle,
            'programTitle': program
        })
        win.setProperty('ivue.reminder.play', payload)

        if win.getProperty('ivue.guide.running') == 'true':
            attempts = 0
            while not xbmc.getCondVisibility('Window.IsActive(script-tvguide-main.xml)') and attempts < 6:
                xbmc.executebuiltin('Action(Back)')
                xbmc.sleep(200)
                attempts += 1
        else:
            xbmc.executebuiltin('RunScript(%s)' % ADDONID)



if __name__ == '__main__':
    askUser()
