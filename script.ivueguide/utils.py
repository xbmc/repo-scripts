#      Copyright (C) 2015 Justin Mills
#      
#
#  This Program is free software; you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 2, or (at your option)
#  any later version.
#
#  This Program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this Program; see the file LICENSE.txt.  If not, write to
#  the Free Software Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.
#  http://www.gnu.org/copyleft/gpl.html
#
import sys, os, xbmcvfs
try:import urllib.request as urlrequest
except: import urllib2 as urlrequest
try:import urllib
except:pass
import xbmc, xbmcgui, xbmcaddon, xbmcplugin ,re, base64
import datetime
import time
import shutil
import ivue_dialog

addonID = 'script.ivueguide'
addon = xbmcaddon.Addon(addonID)
execute = xbmc.executebuiltin
HOME = addon.getAddonInfo('path')
RESOURCES = os.path.join(HOME, 'resources')
mapkeyxml = os.path.join(HOME, RESOURCES, 'Default')
translatePath = xbmcvfs.translatePath
logoPath = translatePath('special://profile/addon_data/'+addonID+'/logos')
fullPath = translatePath('special://profile/addon_data/'+addonID)

ACTION_LEFT = 1
ACTION_RIGHT = 2
ACTION_UP = 3
ACTION_DOWN = 4
ACTION_SELECT_ITEM = 7
ACTION_PARENT_DIR = 9
ACTION_PREVIOUS_MENU = 10
ACTION_MOUSE_SELECT = 100
ACTION_MOUSE_MOVE = 107

ACTION_GESTURE_BEGIN = 501
ACTION_GESTURE_ZOOM = 502
ACTION_GESTURE_PAN = 504
ACTION_GESTURE_ABORT = 505
ACTION_GESTURE_END = 599

KEY_BUTTON_X =  258
KEY_NAV_BACK = 92
KEY_CONTEXT_MENU = 117
KEY_HOME = 159
KEY_ESC = 61467




def local_strings(id, replacements = None):
    string = addon.getLocalizedString(id)
    if replacements is not None:
        return string % replacements
    else:
        return string

def notify(addonId, message, timeShown=5000):
    addon = xbmcaddon.Addon(addonId)
    xbmc.executebuiltin('Notification(%s, %s, %d, %s)' % (addon.getAddonInfo('name'), message, timeShown, addon.getAddonInfo('icon')))
   
def getKodiVersion():
	return int(xbmc.getInfoLabel("System.BuildVersion").split(".")[0])

def idle():
    if getKodiVersion() >= 18:
        return execute('Dialog.Close(busydialognocancel)')
    else:
        return execute('Dialog.Close(busydialog)')

def busy():
    if getKodiVersion() >= 18:
        return execute('ActivateWindow(busydialognocancel)')
    else:
        return execute('ActivateWindow(busydialog)')

def calculateTime(dt):
    return time.mktime(dt.timetuple())

def percent(start_time, end_time):
    total = calculateTime(end_time) - calculateTime(start_time)
    current_time = datetime.datetime.now()
    current = calculateTime(current_time) - calculateTime(start_time)
    percentagefloat = (100.0 * current) / total
    return int(round(percentagefloat))
	
def formatDate(timestamp, longdate=False, day=False):
    if timestamp and day == True:
        today = datetime.datetime.today()
        tomorrow = today + datetime.timedelta(days=1)
        yesterday = today - datetime.timedelta(days=1)
        if today.date() == timestamp.date():
            return 'Today'
        elif tomorrow.date() == timestamp.date():
            return 'Tomorrow'
        elif yesterday.date() == timestamp.date():
            return 'Yesterday'
        else:
            return timestamp.strftime("%A")
    elif timestamp and day == False:
        if longdate == True:
            today = datetime.datetime.today()
            tomorrow = today + datetime.timedelta(days=1)
            yesterday = today - datetime.timedelta(days=1)
            restofdate = timestamp.strftime("%d %B")
            if today.date() == timestamp.date():
                day = 'Today ' + restofdate
                return day
            elif tomorrow.date() == timestamp.date():
                day = 'Tomorrow ' + restofdate
                return day
            elif yesterday.date() == timestamp.date():
                day = 'Yesterday ' + restofdate
                return day
            else:
                return timestamp.strftime("%A %d %B")

        else:
            today = datetime.datetime.today()
            tomorrow = today + datetime.timedelta(days=1)
            yesterday = today - datetime.timedelta(days=1)
            if today.date() == timestamp.date():
                day = 'Today'
                return day
            elif tomorrow.date() == timestamp.date():
                day = 'Tomorrow'
                return day
            elif yesterday.date() == timestamp.date():
                day = 'Yesterday'
                return day
            else:
                return timestamp.strftime("%a %d %b")
    else:
        return ''

def Log_Viewer():
    log_path = translatePath('special://logpath')
    
    xbmc_log_path = os.path.join(log_path, 'kodi.log')
    if os.path.exists(xbmc_log_path)==True: Text_Boxes('Kodi Log', xbmc_log_path)
    
    
def Text_Boxes(heading, anounce):
    try:
        with open(anounce, 'r', encoding='utf-8-sig', errors='replace') as f:
            lines = f.readlines()
        formatted = []
        for line in lines:
            clean = line.rstrip('\r\n').replace('[', '(').replace(']', ')')
            low = clean.lower()
            if ' error ' in low or 'traceback' in low or 'exception' in low:
                formatted.append('[COLOR FFFF5555]%s[/COLOR]' % clean)
            elif ' warning ' in low:
                formatted.append('[COLOR FFFEA800]%s[/COLOR]' % clean)
            else:
                formatted.append(clean)
        text = '\n'.join(formatted)
    except Exception:
        text = str(anounce)

    ivue_dialog.textbox(heading, text)
  
  
class ActionGrabber(xbmcgui.WindowXMLDialog):
    TIMEOUT = 6

    LABELS = {
        'cat_keymap': 'Channels Category Key',
        'pcategory_keymap': 'Programme Category Key',
        'search_keymap': 'Program Search Key',
        'iplayer_keymap': 'BBC iPlayer Key',
        'itv_keymap': 'ITV Player Key',
        'catchup_keymap': 'Catch Up TV Key',
    }

    def __new__(cls, type):
        file_name = 'keymap.xml'
        return super(ActionGrabber, cls).__new__(cls, file_name, HOME, "Default")

    def __init__(self, type):
        super(ActionGrabber, self).__init__()
        self.type = type
        self.key = None

    def onInit(self):
        title = self.LABELS.get(self.type, 'Keymap Setup')
        self.getControl(1).setLabel('[B]%s[/B]' % title)
        self.getControl(402).setText(
            '[B]Press the remote key you want to assign\nto this shortcut.[/B]'
        )

    def onAction(self, action):
        code = action.getId()

        if code in [ACTION_PARENT_DIR, KEY_NAV_BACK, ACTION_PREVIOUS_MENU, KEY_BUTTON_X, KEY_CONTEXT_MENU, KEY_HOME, KEY_ESC] or action.getButtonCode() == KEY_ESC:
            self.key = addon.getSetting(self.type)
            self.close()

        elif code != 0 and code not in [ACTION_LEFT, ACTION_RIGHT, ACTION_UP, ACTION_DOWN, ACTION_SELECT_ITEM, ACTION_MOUSE_SELECT, ACTION_MOUSE_MOVE, ACTION_GESTURE_BEGIN, ACTION_GESTURE_END, ACTION_GESTURE_PAN, ACTION_GESTURE_ABORT]:
            self.key = str(code)
            self.close()

    @staticmethod
    def get_action(type):
        _dialog = ActionGrabber(type)
        _dialog.doModal()
        key = _dialog.key
        if key and key != addon.getSetting(type):
            ivue_dialog.ok(local_strings(30107), local_strings(30111))
            addon.setSetting(type, key)
        del _dialog


def SoftReset(silent=None):
    clearFiles = ["addons.ini"]
    keepFiles = ["settings.xml"]
    for root, dirs, files in os.walk(fullPath, topdown=True):
        dirs[:] = [d for d in dirs if d not in ['skins']]
        for name in files:
            if name.endswith(".xml") and name not in keepFiles:
                try:
                    os.remove(os.path.join(root, name))
                except Exception:
                    ivue_dialog.ok(local_strings(30107), local_strings(30112, "guide.xml"))
            elif name in clearFiles:
                try:
                    os.remove(os.path.join(root, name))
                except Exception:
                    ivue_dialog.ok(local_strings(30107), local_strings(30112, "Addons.ini"))
    if not silent:
        ivue_dialog.ok(local_strings(30107), local_strings(30005))


def HardReset():
    try:
        shutil.rmtree(fullPath, ignore_errors=True, onerror=None)
        if not os.path.exists(fullPath):
            ivue_dialog.ok(local_strings(30107), local_strings(30006))
        else:
            ivue_dialog.ok(local_strings(30107), local_strings(30109))
    except Exception:
        ivue_dialog.ok(local_strings(30107), local_strings(30109))


def purgeDB():
    try:
        os.remove(os.path.join(fullPath, 'master.db'))
        if not os.path.exists(os.path.join(fullPath, 'master.db')):
            ivue_dialog.ok(local_strings(30107), local_strings(30007))
    except Exception:
        ivue_dialog.ok(local_strings(30107), local_strings(30112, "database"))


def WipeLogos():
    try:
        shutil.rmtree(logoPath, ignore_errors=True, onerror=None)
        if not os.path.exists(logoPath):
            SoftReset(silent=True)
            ivue_dialog.ok(local_strings(30107), local_strings(30007))
    except Exception:
        ivue_dialog.ok(local_strings(30107), local_strings(30110))


if __name__ == '__main__':
    prnum = sys.argv[1] if len(sys.argv) > 1 else ""

    if prnum == 'soft':
        SoftReset()

    elif prnum == 'hard':
        HardReset()

    elif prnum == 'purge':
        purgeDB()

    elif prnum == 'logos':
        WipeLogos()

    elif prnum == 'Categories':
        ActionGrabber.get_action('cat_keymap')

    elif prnum == 'pCategories':
        ActionGrabber.get_action('pcategory_keymap')

    elif prnum == 'Search':
        ActionGrabber.get_action('search_keymap')

    elif prnum == 'iPlayer':
        ActionGrabber.get_action('iplayer_keymap')

    elif prnum == 'itv':
        ActionGrabber.get_action('itv_keymap')

    elif prnum == 'Catchup':
        ActionGrabber.get_action('catchup_keymap')

