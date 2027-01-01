import xbmc
import xbmcgui
import xbmcaddon
import sys
import json
import ivue_dialog
import urllib.parse
from utils import local_strings as strings

ADDONID = 'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)


raw_arg = sys.argv[1] if len(sys.argv) > 1 else ''
try:
    data = json.loads(urllib.parse.unquote(raw_arg))
    programTitle = data['programTitle']
    channelTitle = data['channelTitle']
    channelId = data['channelId']
    description = data['description']
except Exception:
    programTitle = sys.argv[1] if len(sys.argv) > 1 else ''
    channelTitle = sys.argv[2] if len(sys.argv) > 2 else ''
    channelId = sys.argv[3] if len(sys.argv) > 3 else ''
    description = sys.argv[4] if len(sys.argv) > 4 else ''


def askUser():
    yes = ivue_dialog.yesno(
        strings(30107),
        "[COLOR ffff7e14][B]%s[/B][/COLOR]\n%s" % (programTitle, description),
        nolabel=strings(30124),
        yeslabel=strings(30125)
    )

    if yes is True:
        win = xbmcgui.Window(10000)
        payload = json.dumps({
            'channelId': channelId,
            'channelTitle': channelTitle,
            'programTitle': programTitle
        })
        win.setProperty('ivue.reminder.play', payload)

        if win.getProperty('ivue.guide.running') == 'true':
            monitor = xbmc.Monitor()
            attempts = 0
            while not xbmc.getCondVisibility('Window.IsActive(script-tvguide-main.xml)') and attempts < 6:
                xbmc.executebuiltin('Action(Back)')
                if monitor.waitForAbort(0.2):
                    break
                attempts += 1
        else:
            xbmc.executebuiltin('RunScript(%s)' % ADDONID)


if __name__ == '__main__':
    askUser()
