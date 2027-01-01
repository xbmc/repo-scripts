#-*- coding: utf-8 -
#      Modified for FTV Guide (09/2014 onwards)
#      by Thomas Geppert [bluezed] - bluezed.apps@gmail.com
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

import datetime
import threading
import time
import xbmc, xbmcvfs
import xbmcgui, xbmcaddon
import source as src
import os
import sys
import re
import streaming
import utils
import json
import grabber
import requests
from concurrent.futures import ThreadPoolExecutor
from utils import local_strings as strings
from notification import Notification as notifyPlanner
import ivue_dialog


_IMG_SESSION = requests.Session()
_VALID_IMG_CACHE = {}


DEBUG = False
MODE_EPG = 'EPG'
MODE_TV = 'TV'
MODE_OSD = 'OSD'

ACTION_LEFT = 1
ACTION_RIGHT = 2
ACTION_UP = 3
ACTION_DOWN = 4
ACTION_PAGE_UP = 5
ACTION_PAGE_DOWN = 6
ACTION_SELECT_ITEM = 7
ACTION_PARENT_DIR = 9
ACTION_PREVIOUS_MENU = 10
ACTION_SHOW_INFO = 11
ACTION_NEXT_ITEM = 14
ACTION_PREV_ITEM = 15
ACTION_PLAY = 68
ACTION_STOP = 13

ACTION_MOUSE_LEFT_CLICK = 100
ACTION_MOUSE_RIGHT_CLICK = 101
ACTION_MOUSE_MIDDLE_CLICK = 102
ACTION_MOUSE_DOUBLE_CLICK = 103
ACTION_MOUSE_WHEEL_UP = 104
ACTION_MOUSE_WHEEL_DOWN = 105
ACTION_MOUSE_MOVE = 107
ACTION_MOUSE_LONG_CLICK = 108

ACTION_GESTURE_BEGIN = 501
ACTION_GESTURE_ZOOM = 502
ACTION_GESTURE_PAN = 504
ACTION_GESTURE_ABORT = 505
ACTION_GESTURE_END = 599

ACTION_GESTURE_SWIPE_DOWN = 541
ACTION_GESTURE_SWIPE_DOWN_TEN = 550
ACTION_GESTURE_SWIPE_LEFT = 511
ACTION_GESTURE_SWIPE_LEFT_TEN = 520
ACTION_GESTURE_SWIPE_RIGHT = 521
ACTION_GESTURE_SWIPE_RIGHT_TEN = 530
ACTION_GESTURE_SWIPE_UP = 531
ACTION_GESTURE_SWIPE_UP_TEN = 540

REMOTE_0 = 58
REMOTE_1 = 59
REMOTE_2 = 60
REMOTE_3 = 61
REMOTE_4 = 62
REMOTE_5 = 63
REMOTE_6 = 64
REMOTE_7 = 65
REMOTE_8 = 66
REMOTE_9 = 67

KEY_BUTTON_X =  258
KEY_NAV_BACK = 92
KEY_CONTEXT_MENU = 117
KEY_HOME = 159
KEY_ESC = 61467

CHANNELS_PER_PAGE = 8

HALF_HOUR = datetime.timedelta(minutes=30)

translatePath = xbmcvfs.translatePath

ADDONID =  'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)
HOME = ADDON.getAddonInfo('path')
ICON = os.path.join(HOME, 'icon.png')
ICON = translatePath(ICON)
PROFILE = translatePath(ADDON.getAddonInfo('profile'))
RESOURCES = os.path.join(HOME, 'resources')
SKIN = ADDON.getSetting('skin')


streams = streaming.StreamsService(ADDON)



CUSTOM_CATS = int(str(ADDON.getSetting('cat_keymap')))
CUSTOM_PCATS = int(str(ADDON.getSetting('pcategory_keymap')))
CUSTOM_IPLAYER = int(str(ADDON.getSetting('iplayer_keymap')))
CUSTOM_ITV = int(str(ADDON.getSetting('itv_keymap')))
CUSTOM_CATCHUP = int(str(ADDON.getSetting('catchup_keymap')))
CUSTOM_SEARCH = int(str(ADDON.getSetting('search_keymap')))





def timedelta_total_seconds(timedelta):
    return (
        timedelta.microseconds + 0.0 +
        (timedelta.seconds + timedelta.days * 24 * 3600) * 10 ** 6) / 10 ** 6

def format_remaining_time(end_date):
    remaining_seconds = int(timedelta_total_seconds(end_date - datetime.datetime.now()))
    if remaining_seconds <= 0:
        return "Finished"
    if remaining_seconds < 60:
        unit = "sec" if remaining_seconds == 1 else "secs"
        return "%d %s Remaining" % (remaining_seconds, unit)

    total_minutes = (remaining_seconds + 59) // 60
    hours, minutes = divmod(total_minutes, 60)

    if hours > 0:
        hr_unit = "hr" if hours == 1 else "hrs"
        if minutes == 0:
            return "%d %s left" % (hours, hr_unit)
        min_unit = "min" if minutes == 1 else "mins"
        return "%d %s %d %s Remaining" % (hours, hr_unit, minutes, min_unit)

    min_unit = "min" if minutes == 1 else "mins"
    return "%d %s Remaining" % (minutes, min_unit)
    
def formatTime(timestamp, converthour=None):
        if timestamp:
            format = xbmc.getRegion('time').replace(':%S', ''
                    ).replace('%H%H', '%H')
            return timestamp.strftime(format)
        else:
            return ''

def _resolveProgramImageUrl(raw_urls, fallback='tvguide-logo-epg.png'):
    if not raw_urls:
        return fallback
    if raw_urls in _VALID_IMG_CACHE:
        return _VALID_IMG_CACHE[raw_urls]

    urls = [u for u in raw_urls.split('|') if u]
    if len(urls) == 1 and not urls[0].startswith('http'):
        _VALID_IMG_CACHE[raw_urls] = urls[0]
        return urls[0]

    def _probe(u):
        try:
            r = _IMG_SESSION.head(u, timeout=0.8, allow_redirects=True)
            if r.status_code == 405:
                r.close()
                r = _IMG_SESSION.get(u, timeout=0.8, stream=True)
            ok = (r.status_code == 200)
            r.close()
            return u if ok else None
        except Exception:
            return None

    widescreen = [u for u in urls if '/16-9/' in u]
    covers = [u for u in urls if '/16-9/' not in u]

    chosen = None
    for group in (widescreen, covers):
        if not group:
            continue
        with ThreadPoolExecutor(max_workers=min(2, len(group))) as ex:
            results = list(ex.map(_probe, group))
        chosen = next((u for u in results if u), None)
        if chosen:
            break

    if not chosen:
        chosen = fallback

    _VALID_IMG_CACHE[raw_urls] = chosen
    return chosen


def check_addon(stream_url):
    if not stream_url or not stream_url.startswith("plugin://"):
        return True

    addon_id = stream_url.split("plugin://", 1)[1].split("/", 1)[0]
    if not addon_id or xbmc.getCondVisibility("System.HasAddon(%s)" % addon_id):
        return True

    xbmc.executebuiltin("InstallAddon(%s)" % addon_id)
    monitor = xbmc.Monitor()
    for _ in range(40):
        if monitor.waitForAbort(0.5):
            return False
        if xbmc.getCondVisibility("System.HasAddon(%s)" % addon_id):
            return True
    return False




def launch_addon(addon_id):
    """Open an add-on shortcut without blocking the guide during installation."""
    if xbmc.getCondVisibility("System.HasAddon(%s)" % addon_id):
        xbmc.executebuiltin("RunAddon(%s)" % addon_id)
        return

    # Start Kodi's installer on the UI thread, but wait for installation in
    # the background so the guide remains responsive.
    xbmc.executebuiltin("InstallAddon(%s)" % addon_id)

    def _wait_for_install():
        monitor = xbmc.Monitor()
        for _ in range(40):
            if monitor.waitForAbort(0.5):
                return
            if xbmc.getCondVisibility("System.HasAddon(%s)" % addon_id):
                xbmc.executebuiltin("RunAddon(%s)" % addon_id)
                return

    threading.Thread(target=_wait_for_install, daemon=True).start()


def debug(s):
    if DEBUG:
        xbmc.log(str(s), xbmc.LOGDEBUG)


class Point(object):

    def __init__(self):
        self.x = self.y = 0

    def __repr__(self):
        return 'Point(x=%d, y=%d)' % (self.x, self.y)


class EPGView(object):

    def __init__(self):
        self.top = self.left = self.right = self.bottom = self.width = \
            self.cellHeight = 0


class ControlAndProgram(object):

    def __init__(self, control, program):
        self.control = control
        self.program = program

C_MAIN_PLUGIN_ICON = 6007
C_MAIN_PLUGIN_NAME = 6008




class TVGuide(xbmcgui.WindowXML):
    C_MAIN_PROGRESS = 3996
    C_MAIN_DURATION = 3998
    C_MAIN_DATE_LONG = 3999
    C_MAIN_DATE = 4000
    C_MAIN_TITLE = 4020
    C_MAIN_TIME = 4021
    C_MAIN_DESCRIPTION = 4022
    C_MAIN_IMAGE = 4023
    C_MAIN_LOGO = 4024
    C_MAIN_CHANTITLE = 4025
    C_MAIN_GENRES = 4026
    C_MAIN_TIMEBAR = 4100
    C_MAIN_LOADING = 4200
    C_MAIN_LOADING_PROGRESS = 4201
    C_MAIN_LOADING_TIME_LEFT = 4202
    C_MAIN_LOADING_CANCEL = 4203
    C_MAIN_MOUSE_CONTROLS = 4300
    C_MAIN_MOUSE_HOME = 4301
    C_MAIN_MOUSE_LEFT = 4302
    C_MAIN_MOUSE_UP = 4303
    C_MAIN_MOUSE_DOWN = 4304
    C_MAIN_MOUSE_RIGHT = 4305
    C_MAIN_MOUSE_EXIT = 4306
    C_MAIN_MOUSE_CATS = 4307
    C_MAIN_BACKGROUND = 4600
    C_MAIN_EPG = 5000
    C_MAIN_EPG_VIEW_MARKER = 5001
    C_MAIN_OSD = 6000
    C_MAIN_OSD_TITLE = 6001
    C_MAIN_OSD_TIME = 6002
    C_MAIN_OSD_DESCRIPTION = 6003
    C_MAIN_OSD_CHANNEL_LOGO = 6004
    C_MAIN_OSD_CHANNEL_TITLE = 6005    
    C_MAIN_OSD_PROGRESS = 6013
    C_MAIN_OSD_DURATION = 6015
    C_MAIN_OSD_PROGIMAGE = 6016
    C_MAIN_OSD_NOW = 6020
    C_MAIN_OSD_DATE = 6023
    C_MAIN_CAT_LABEL = 6006
    


    def __new__(cls):
        return super(TVGuide, cls).__new__(cls,
                'script-tvguide-main.xml', HOME,
                SKIN)

    def __init__(self):

        super(TVGuide, self).__init__()
        self.notification = None
        self.redrawingEPG = False
        self._timebarTimer = None
        self._activeDialog = None
        self._exitMenuOpen = False
        self._numBuffer = ''
        self._numTimer = None
        self._manualScroll = False
        self.isClosing = False
        self._everystartGrabDone = False
        self.controlAndProgramList = list()
        self.ignoreMissingControlIds = list()
        self.channelIdx = 0
        self.focusPoint = Point()
        self.epgView = EPGView()
        self.streamingService = streaming.StreamsService(ADDON)
        self.player = xbmc.Player()
        self.mode = MODE_EPG
        self.currentChannel = None
        self.category = ADDON.getSetting('category')
        self.osdCategory = self.category
        self.lastchan_file = translatePath(os.path.join(ADDON.getAddonInfo('profile'), 'lastchannel'))
        self.lastPlayed = None

        self.osdEnabled = ADDON.getSetting('enable.osd') == 'true' \
            and ADDON.getSetting('alternative.playback') != 'true'
        self.alternativePlayback = \
            ADDON.getSetting('alternative.playback') == 'true'
        self.osdChannel = None
        self.osdProgram = None
        self._osdLogoPath = None

        self.viewStartDate = datetime.datetime.today()
        self.viewStartDate -= \
            datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                               seconds=self.viewStartDate.second)

        self.database = None        
        if not self._needsFreshGrab():
            try:
                self.database = src.Database()
                self.database.setCategory(self.category)
                self.database.initialize(self.onSourceInitialized, self.isSourceInitializationCancelled)
            except Exception:
                self.database = None


    def getControl(self, controlId):
        try:
            return super(TVGuide, self).getControl(controlId)
        except:
            if controlId in self.ignoreMissingControlIds:
                return None
            #if not self.isClosing:
                #self.close()
            return None
            
    def close(self):
        if not self.isClosing:
            self.isClosing = True
            xbmcgui.Window(10000).clearProperty('ivue.guide.running')
            xbmcgui.Window(10000).clearProperty('ivue.everystart.grab.done')
            if self._timebarTimer:
                self._timebarTimer.cancel()
                self._timebarTimer = None
            if self._numTimer:
                self._numTimer.cancel()
                self._numTimer = None

            if self._activeDialog is not None:
                try:
                    self._activeDialog.close()
                except Exception:
                    pass
                self._activeDialog = None

            try:
                ivue_dialog._clear_toast()
            except Exception:
                pass

            try:
                _IMG_SESSION.close()
            except Exception:
                pass

            if self.player.isPlaying():
                if ADDON.getSetting('stop-stream') == "true":
                    self.player.stop()

            if self.database:
                self.database.close(super(TVGuide, self).close)
            else:
                super(TVGuide, self).close()


    def _needsFreshGrab(self):
        if self._everystartGrabDone:
            return False
        xml_path = os.path.join(PROFILE, 'freeview.xml')
        db_path = os.path.join(PROFILE, 'master.db')
        if not os.path.exists(xml_path) or not os.path.exists(db_path):
            return True
        try:
            interval = int(ADDON.getSetting('xmltv.interval') or 0)
        except Exception:
            interval = 0
        if interval == 0:
            return True
        intervals = {1: 43200, 2: 86400, 3: 172800, 4: 259200, 5: 345600, 6: 432000, 7: 518400}
        max_age = intervals.get(interval, 0)
        age = time.time() - os.path.getmtime(xml_path)
        return age >= max_age
        
    def _warmCache(self):
        def _worker():
            if xbmc.Monitor().waitForAbort(0.4) or self.isClosing or not self.database:
                return
            try:
                channels = self.database.getChannelList()
                for ch in channels[:24]:
                    if self.isClosing:
                        break
                    if ch.logo:
                        _ = xbmcvfs.exists(ch.logo)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

        
    def _drawTimeHeader(self, startTime):
        self.setControlLabel(self.C_MAIN_DATE, utils.formatDate(self.viewStartDate, False, False))
        self.setControlLabel(self.C_MAIN_DATE_LONG, utils.formatDate(self.viewStartDate, True, False))
        t_cur = startTime
        for col in range(1, 5):
            self.setControlLabel(4000 + col, formatTime(t_cur))
            try:
                timeFormat = formatTime(t_cur).replace(':', '')
                timesplit = timeFormat.split(' ')[1] if ' ' in timeFormat else timeFormat
                if 'PM' in timesplit:
                    timeOld = timeFormat.replace(' PM', '').replace('1200', '0000').replace('1230', '0030')
                    timeFormat = int(timeOld) + 1200
                elif 'AM' in timesplit:
                    timeFormat = timeFormat.replace(' AM', '').replace('1200', '0000').replace('1230', '0030')
                self.setControlImage(40000 + col, translatePath(os.path.join(HOME, 'resources', 'skins', SKIN, 'media', 'times', str(timeFormat) + '.png')))
            except Exception:
                pass
            t_cur += HALF_HOUR

    def onInit(self):
        xbmcgui.Window(10000).setProperty('ivue.guide.running', 'true')
        needs_grab = self._needsFreshGrab()
        self._everystartGrabDone = True
        if needs_grab:
            self._hideControl(self.C_MAIN_MOUSE_CONTROLS, self.C_MAIN_OSD)
            self._showControl(self.C_MAIN_EPG, self.C_MAIN_LOADING)
            progressControl = self.getControl(self.C_MAIN_LOADING_PROGRESS)
            if progressControl:
                progressControl.setPercent(1)
            self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT, strings(30004))
            self.setFocusId(self.C_MAIN_LOADING_CANCEL)
        else:
            self._hideControl(self.C_MAIN_MOUSE_CONTROLS, self.C_MAIN_OSD, self.C_MAIN_LOADING)
            self._showControl(self.C_MAIN_EPG)

        if self.category == '':
            self.setControlLabel(self.C_MAIN_CAT_LABEL, 'All Channels')
        else:
            self.setControlLabel(self.C_MAIN_CAT_LABEL, '%s' % self.category)

        control = self.getControl(self.C_MAIN_EPG_VIEW_MARKER)
        if control:
            (left, top) = control.getPosition()
            self.focusPoint.x = left
            self.epgView.left = left
            self.epgView.top = top
            self.epgView.right = left + control.getWidth()
            self.epgView.bottom = top + control.getHeight()
            self.epgView.width = control.getWidth()
            self.epgView.cellHeight = control.getHeight() / CHANNELS_PER_PAGE
            self.focusPoint.y = top

        self._drawTimeHeader(self.viewStartDate)
        if self.database and self.database.conn and not self.controlAndProgramList:
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            self.updateTimebar()
        elif self.database is None:
            try:
                self.database = src.Database()
            except src.SourceNotConfiguredException:
                self.onSourceNotConfigured()
                self.close()
                return
            self.database.setCategory(self.category)
            self.database.initialize(self.onSourceInitialized, self.isSourceInitializationCancelled)



        
    def onAction(self, action):
        debug('Mode is: %s' % self.mode)

        if self.mode == MODE_TV:
            self.onActionTVMode(action)
        elif self.mode == MODE_OSD:
            self.onActionOSDMode(action)
        elif self.mode == MODE_EPG:
            self.onActionEPGMode(action)

    def onActionTVMode(self, action):

        if action.getId() == ACTION_PAGE_UP:
            self._channelUp()

        elif action.getId() == ACTION_PAGE_DOWN:
            self._channelDown()

        elif action.getId() in [ACTION_GESTURE_SWIPE_UP, REMOTE_0]:
            if action.getId() == REMOTE_0 and self._numBuffer:
                self.playByNum(action.getId())
            elif self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.osdProgram = program
                self.play(program)

        elif action.getId() in [ACTION_GESTURE_SWIPE_RIGHT, REMOTE_1, REMOTE_2, REMOTE_3, REMOTE_4, REMOTE_5, REMOTE_6, REMOTE_7, REMOTE_8, REMOTE_9]:
            self.playByNum(action.getId())


        elif not self.osdEnabled:
            pass  # skip the rest of the actions
            
        elif action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK, ACTION_PREVIOUS_MENU, KEY_BUTTON_X, ACTION_STOP]:
            self._manualScroll = False
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= \
                datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                                   seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)

        elif action.getId() in [ACTION_SHOW_INFO, ACTION_UP, ACTION_DOWN, ACTION_MOUSE_WHEEL_UP, ACTION_MOUSE_WHEEL_DOWN,ACTION_GESTURE_SWIPE_DOWN]:
            self.osdChannel = self.currentChannel
            self.osdProgram = self.database.getCurrentProgram(self.osdChannel)
            self._showOsd()


    def onActionOSDMode(self, action):

        if action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK, ACTION_PREVIOUS_MENU, ACTION_SHOW_INFO, ACTION_MOUSE_RIGHT_CLICK]:
            self._hideOsd()

        elif action.getId() in [KEY_BUTTON_X, ACTION_STOP]:
            self._hideOsd()
            self._manualScroll = False
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= \
                datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                                   seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)

        elif action.getId() == REMOTE_0:
            if self._numBuffer:
                self.playByNum(action.getId())
            elif self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.osdProgram = program
                self.play(program)

        elif action.getId() in [REMOTE_1, REMOTE_2, REMOTE_3, REMOTE_4, REMOTE_5, REMOTE_6, REMOTE_7, REMOTE_8, REMOTE_9]:
            self.playByNum(action.getId())

        elif action.getId() in [ACTION_SELECT_ITEM, ACTION_PLAY, ACTION_MOUSE_LEFT_CLICK]:
            if self.play(self.osdProgram):
                self._hideOsd()
                
        elif action.getId() == ACTION_PAGE_UP:
            self._channelUp()
            self._hideOsd()
            
        elif action.getId() == ACTION_PAGE_DOWN:
            self._channelDown()
            self._hideOsd()
            
        elif action.getId() in [ACTION_LEFT, ACTION_GESTURE_SWIPE_RIGHT]:
            previousProgram = self.database.getPreviousProgram(self.osdProgram)
            if previousProgram:
                self.osdProgram = previousProgram
                self._showOsd()
            self.osdActive = True
                
        elif action.getId() in [ACTION_RIGHT, ACTION_GESTURE_SWIPE_LEFT]:
            nextProgram = self.database.getNextProgram(self.osdProgram)
            if nextProgram:
                self.osdProgram = nextProgram
                self._showOsd()
            self.osdActive = True

        elif action.getId() in [ACTION_UP, ACTION_MOUSE_WHEEL_UP, ACTION_GESTURE_SWIPE_UP]:           
            self.osdChannel = self.database.getPreviousChannel(self.osdChannel)
            self.osdProgram = self.database.getCurrentProgram(self.osdChannel)
            self._showOsd()
            self.osdActive = True

        elif action.getId() in [ACTION_DOWN, ACTION_MOUSE_WHEEL_DOWN, ACTION_GESTURE_SWIPE_DOWN]:
            self.osdChannel = self.database.getNextChannel(self.osdChannel)
            self.osdProgram = self.database.getCurrentProgram(self.osdChannel)
            self._showOsd()
            self.osdActive = True
            
    def onActionEPGMode(self, action):
        controlInFocus = None
        currentFocus = self.focusPoint
        try:
            controlInFocus = self.getFocus()
            focus_id = controlInFocus.getId() if controlInFocus else None
            if focus_id and any(elem.control.getId() == focus_id for elem in self.controlAndProgramList):
                (left, top) = controlInFocus.getPosition()
                currentFocus = Point()
                currentFocus.x = left + (controlInFocus.getWidth() / 2)
                currentFocus.y = top + (controlInFocus.getHeight() / 2)
        except Exception:
            control = self._findControlAt(self.focusPoint)
            if control is None and len(self.controlAndProgramList) > 0:
                control = self.controlAndProgramList[0].control
            if control is not None:
                self.setFocus(control)
                return
        program = self._getProgramFromControl(controlInFocus)
        programInfo = ''
        if program is not None:
            programInfo = program
            
        if action.getId() != 0 and action.getId() == CUSTOM_CATS:
            self._showCatMenu(cats='Channels')
            
        elif action.getId() != 0 and action.getId() == CUSTOM_PCATS:
            self._showCatMenu(cats='Programme')
            
        elif action.getId() != 0 and action.getId() == CUSTOM_SEARCH:
            self.searchProg(search=True)
            
        elif action.getId() != 0 and action.getId() == CUSTOM_IPLAYER:
            launch_addon('plugin.video.iplayerwww')
            
        elif action.getId() != 0 and action.getId() == CUSTOM_ITV:
            launch_addon('plugin.video.viwx')
            
        elif action.getId() != 0 and action.getId() == CUSTOM_CATCHUP:
            launch_addon('plugin.video.catchuptvandmore')
            
        elif action.getId() == KEY_ESC or action.getButtonCode() == KEY_ESC:
            self.close()
            return

        elif action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK]:
            if not xbmcgui.Window(10000).getProperty('ivue.reminder.play'):
                self._skinexitMenu(programInfo)
            
        elif action.getId() == ACTION_MOUSE_MOVE:
            self._showControl(self.C_MAIN_MOUSE_CONTROLS)
            return

        elif action.getId() == KEY_CONTEXT_MENU:
            if self.player.isPlaying():
                self._hideEpg()

        if action.getId() == ACTION_LEFT:
            self._left(currentFocus)
        elif action.getId() == ACTION_RIGHT:
            self._right(currentFocus)
        elif action.getId() == ACTION_UP:
            self._up(currentFocus)
        elif action.getId() == ACTION_DOWN:
            self._down(currentFocus)
        elif action.getId() == ACTION_NEXT_ITEM:
            self._nextDay()
        elif action.getId() == ACTION_PREV_ITEM:
            self._previousDay()
        elif action.getId() == ACTION_PAGE_UP:
            self._moveUp(CHANNELS_PER_PAGE)
        elif action.getId() == ACTION_PAGE_DOWN:
            self._moveDown(CHANNELS_PER_PAGE)
        elif action.getId() == ACTION_MOUSE_WHEEL_UP:
            self._moveUp(scrollEvent=True)
        elif action.getId() == ACTION_MOUSE_WHEEL_DOWN:
            self._moveDown(scrollEvent=True)
        elif action.getId() == KEY_HOME:
            self._manualScroll = False
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                                                     seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)


        elif action.getId() in [KEY_CONTEXT_MENU, ACTION_PREVIOUS_MENU] and controlInFocus is not None:
            program = self._getProgramFromControl(controlInFocus)
            if program is not None:
                self._showContextMenu(program)

        elif action.getId() in [ACTION_GESTURE_SWIPE_DOWN, REMOTE_1, REMOTE_2, REMOTE_3, REMOTE_4, REMOTE_5, REMOTE_6, REMOTE_7, REMOTE_8, REMOTE_9]:
            self.playByNum(action.getId())

        elif action.getId() == REMOTE_0:
            if self._numBuffer:
                self.playByNum(action.getId())
            elif self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.play(program)

        else:
            xbmc.log('[script.ivueguide] Unhandled ActionId: '
                     + str(action.getId()), xbmc.LOGDEBUG)

    def onClick(self, controlId):
        if controlId in [self.C_MAIN_LOADING_CANCEL, self.C_MAIN_MOUSE_EXIT]:
            self.close()
            return

        if self.isClosing:
            return

        if controlId == self.C_MAIN_MOUSE_CATS:
            self._showCatMenu(cats='Channels')

        elif controlId == self.C_MAIN_MOUSE_HOME:
            self._manualScroll = False
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= datetime.timedelta(minutes=self.viewStartDate.minute % 30, seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return

        elif controlId == self.C_MAIN_MOUSE_LEFT:
            self.viewStartDate -= datetime.timedelta(hours=2)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return
        elif controlId == self.C_MAIN_MOUSE_UP:
            self._moveUp(count=CHANNELS_PER_PAGE)
            return
        elif controlId == self.C_MAIN_MOUSE_DOWN:
            self._moveDown(count=CHANNELS_PER_PAGE)
            return
        elif controlId == self.C_MAIN_MOUSE_RIGHT:
            self.viewStartDate += datetime.timedelta(hours=2)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return
        else:
            program = self._getProgramFromControl(self.getControl(controlId))
            self.play(program)

    def play(self,program, demand=True):
        stream = ''
        if program is None:
            return
        playChannel = False
        if demand == True:
            if program.startDate and program.endDate:
                if program.startDate > datetime.datetime.now():
                    if program.notificationScheduled:
                        yes_pressed=ivue_dialog.yesno("[COLOR ffff7e14][B]Reminder Currently Set[/B][/COLOR]", 'Would you like to Remove reminder for\n[COLOR ffff7e14]'+program.title+'[/COLOR]  '+formatTime(program.startDate),nolabel='Play',yeslabel='Remove',default_yes=False)

                        if yes_pressed == 1:
                            ivue_dialog.notify(program.title, 'Removed from planner')
                            self.notification.removeNotification(program)
                            if not xbmc.Player().isPlaying():
                                self.onRedrawEPG(self.channelIdx, self.viewStartDate)
                        elif yes_pressed == 0:
                            playChannel = True
                        else:
                            return
                    else:
                        yes_pressed=ivue_dialog.yesno("[COLOR ffff7e14][B]Programme Hasn't Started Yet[/B][/COLOR]", 'Would you like to set a reminder for\n[COLOR ffff7e14]'+program.title+'[/COLOR]  '+formatTime(program.startDate),nolabel='Play',yeslabel='Set',default_yes=False)

                        if yes_pressed == 1:
                            ivue_dialog.notify(program.title, 'Added to planner')
                            self.notification.addNotification(program)
                            if not xbmc.Player().isPlaying():
                                self.onRedrawEPG(self.channelIdx, self.viewStartDate)
                        elif yes_pressed == 0:
                            playChannel = True
                        else:
                            return
                else:
                    try:self.notification.removeNotification(program)
                    except:pass
                    playChannel = True
            else:
                playChannel = True 
        if playChannel:
            result = self.streamingService.detectStream(program.channel)
            
            if not result:
                self._showContextMenu(program)
                
            
            else:
                for (id, label, url) in result:
                    if label.lower() == program.channel.title.lower():
                        stream = url
                        break
                if not check_addon(stream):
                    return
                self.playChannel(program.channel, stream, program)


    def _tuneChannelNumber(self, chanNum, osd_mode=False):
        if not chanNum:
            return
        globalList = self.database.getGlobalChannelList()
        idx = int(chanNum) - 1
        if 0 <= idx < len(globalList):
            if osd_mode:
                self.osdChannel = globalList[idx]
                self.osdProgram = self.database.getCurrentProgram(self.osdChannel)
                self._showOsd()
                self.osdActive = True
                if self.osdProgram is not None:
                    self.play(self.osdProgram, demand=False)
                return

            target_channel = globalList[idx]
            catList = self.database.getChannelList()
            if target_channel in catList:
                local_idx = catList.index(target_channel)
            else:
                self.category = 'All Channels'
                ADDON.setSetting('category', 'All Channels')
                self.setControlLabel(self.C_MAIN_CAT_LABEL, 'All Channels')
                self.database.setCategory('All Channels')
                local_idx = idx

            page_start = (local_idx // CHANNELS_PER_PAGE) * CHANNELS_PER_PAGE
            row_offset = local_idx % CHANNELS_PER_PAGE
            self.focusPoint.y = self.epgView.top + self.epgView.cellHeight * row_offset

            self.onRedrawEPG(page_start, self.viewStartDate)
            try:
                controlInFocus = self.getFocus()
            except Exception:
                controlInFocus = None
            program = self._getProgramFromControl(controlInFocus)
            if program is not None:
                self.play(program, demand=False)
        else:
            ivue_dialog.notify(chanNum, 'Invalid channel')

    def _bufferDirectDigit(self, digit, osd_mode=False):
        if self._numTimer:
            self._numTimer.cancel()
            self._numTimer = None

        if len(self._numBuffer) < 4:
            self._numBuffer += str(digit)

        ivue_dialog.notify('Channel', '[B]%s[/B]' % self._numBuffer, time=1600)

        def _commit():
            code = self._numBuffer
            self._numBuffer = ''
            self._numTimer = None
            try:
                ivue_dialog._clear_toast()
            except Exception:
                pass
            if not self.isClosing:
                self._tuneChannelNumber(code, osd_mode=osd_mode)

        self._numTimer = threading.Timer(1.4, _commit)
        self._numTimer.daemon = True
        self._numTimer.start()

    def playByNum(self, num):
        digit = int(num) - 58
        osd_mode = (self.mode != MODE_EPG)
        if ADDON.getSettings().getBool('direct.channel.input'):
            self._bufferDirectDigit(digit, osd_mode=osd_mode)
            return

        chanNum = ivue_dialog.numeric(0, "Channel Number", str(digit))
        if chanNum:
            self._tuneChannelNumber(chanNum, osd_mode=osd_mode)


    def _showContextMenu(self, program):
        if self._activeDialog is not None or self.isClosing:
            return
        self.set_playing()
        self._hideControl(self.C_MAIN_MOUSE_CONTROLS)
        d = PopupMenu(self.database, program, not program.notificationScheduled)
        self._activeDialog = d
        try:
            d.doModal()
            buttonClicked = d.buttonClicked
        finally:
            self._activeDialog = None
            del d

        if buttonClicked == 30011:
            launch_addon('plugin.video.iplayerwww')

        elif buttonClicked == 30012:
            launch_addon('plugin.video.viwx')

        elif buttonClicked == 30013:
            launch_addon('plugin.video.catchuptvandmore')



    def set_removeReminders(self, program):
        if program.notificationScheduled:
            ivue_dialog.notify(program.title, 'Removed from planner')
            self.notification.removeNotification(program)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return program
        else:
            ivue_dialog.notify(program.title, 'Added to planner')
            self.notification.addNotification(program)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return program
                        

    def _skinexitMenu(self, program):
        if self._exitMenuOpen or self.isClosing:
            return
        self._exitMenuOpen = True
        d = ExitDialog()
        self._activeDialog = d
        try:
            d.doModal()
            buttonClicked = d.buttonClicked
        finally:
            self._activeDialog = None
            self._exitMenuOpen = False
            del d

        if self.isClosing:
            return

        if buttonClicked == 2000:
            self.close()
        elif buttonClicked == 2001:
            self._showCatMenu(cats='Channels')
        elif buttonClicked == 2002:
            self.searchProg(search=True)
        elif buttonClicked == 2003:
            self.searchProg(reminders=True)
        elif buttonClicked == 2004:
            self._showSchMenu(program)
        elif buttonClicked == 2005:
            self._showCatMenu(cats='Programme')
        elif buttonClicked == 2006:
            self._showToolsMenu(program)
        elif buttonClicked == 2007:
            self.player.stop()


    def _showSchMenu(self, program):
        today = datetime.datetime.today()
        try:
            limit = max(1, int(ADDON.getSetting('limit') or 3))
        except Exception:
            limit = 3

        xml_path = os.path.join(PROFILE, 'freeview.xml')
        if os.path.exists(xml_path):
            grab_date = datetime.datetime.fromtimestamp(os.path.getmtime(xml_path)).date()
            days_elapsed = max(0, (today.date() - grab_date).days)
            remaining_days = max(1, limit - days_elapsed)
        else:
            remaining_days = limit

        day_labels = []
        for offset in range(remaining_days):
            day_dt = today + datetime.timedelta(days=offset)
            if offset == 0:
                day_labels.append('Today (%s)' % day_dt.strftime('%d %B'))
            elif offset == 1:
                day_labels.append(day_dt.strftime('Tomorrow %d %B %Y'))
            else:
                day_labels.append(day_dt.strftime('%A %d %B %Y'))

        resp = ivue_dialog.select('[COLOR ffff7e14]iVue Schedule[/COLOR]', day_labels)
        if resp < 0:
            self._skinexitMenu(program)
            return

        ADDON.setSetting('day', str(resp))
        self._showHourMenu(day_labels[resp], program, day_offset=resp)

    def _showHourMenu(self, title, program, day_offset=None):
        if day_offset is None:
            try:
                day_offset = int(ADDON.getSetting('day') or 0)
            except Exception:
                day_offset = 0

        Times = []
        current_hour = datetime.datetime.now().hour
        for i in range(24):
            if day_offset == 0 and i <= current_hour:
                continue
            Times.append('%02d:00' % i)

        if not Times:
            Times.append('23:00')

        resp = ivue_dialog.select('[COLOR ffff7e14]%s[/COLOR]' % title, Times)
        now = datetime.datetime.now()
        if resp < 0:
            self._showSchMenu(program)
        else:
            self._manualScroll = True
            selected_hour = int(Times[resp].split(':')[0])
            self.viewStartDate = now.replace(hour=selected_hour, minute=0, second=0, microsecond=0) + datetime.timedelta(days=day_offset)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)


    def _showToolsMenu(self, program):

        if xbmc.getCondVisibility('system.platform.android'):
            from resources import xbmccodecs

            resp = ivue_dialog.select('[COLOR ffff7e14]Tools Menu[/COLOR]', ['View Kodi Log', 'Purge Database', 'Soft Reset', 'Hard Reset', xbmccodecs.media, xbmccodecs.surfacemedia]) 
        else:
            resp = ivue_dialog.select('[COLOR ffff7e14]Tools Menu[/COLOR]', ['View Kodi Log', 'Purge Database', 'Soft Reset', 'Hard Reset'])

        if resp <0:
            self._skinexitMenu(program)
        if resp == 0:
            utils.Log_Viewer()  
        if resp == 1:
            self.close()
            utils.purgeDB()
        if resp == 2:
            self.close()
            utils.SoftReset()
        if resp == 3:
            self.close()
            utils.HardReset()
        if resp == 4:
            xbmccodecs.setCodec()
            self.close()
        if resp == 5:
            xbmccodecs.setSurfaceCodec()
            self.close()

    def _showCatMenu(self, cats=None):
        if self._activeDialog is not None or self.isClosing:
            return

        if cats == 'Programme':
            self.categories = self.database.programCategoriesOptions()
        else:
            self.categories = grabber.currentcategories()

        d = CatMenu(self.database, self.category, self.categories, cats)
        self._activeDialog = d
        try:
            d.doModal()
            buttonClicked = d.buttonClicked
            selected_cat = d.category
            all_cats = d.categories
        finally:
            self._activeDialog = None
            del d

        if self.isClosing:
            return

        if cats == 'Programme':
            if buttonClicked == 7004:
                self.searchProg(categories=selected_cat)
        else:
            self.category = selected_cat
            ADDON.setSetting('category', self.category)
            self.setControlLabel(self.C_MAIN_CAT_LABEL, '%s' % self.category)
            self.database.setCategory(self.category)
            self.categories = all_cats

            if buttonClicked == 7004:
                control = self.getControl(self.C_MAIN_EPG_VIEW_MARKER)
                if control:
                    (left, top) = control.getPosition()
                    self.focusPoint.y = top
                else:
                    self.focusPoint.y = 0
                self.onRedrawEPG(0, self.viewStartDate)



    def searchOptions(self, manual=False):
        title = '?'
        try:
            controlInFocus = self.getFocus()
            if controlInFocus:
                program = self._getProgramFromControl(controlInFocus)
                if program:
                    title = program.title
        except:
            title = ''
        file_name = "special://profile/addon_data/"+ADDONID+"/title_search.list"
        f = utils.xbmcvfs.File(file_name,"rb")
        searches = sorted(f.read().splitlines())
        f.close()
        actions = ["New Search"] + searches + ["Remove Searches"]
        action = ivue_dialog.select("Programme Search", actions)
        if action == (len(actions) -1):
            which = ivue_dialog.select("Remove Searches",searches)
            if which == -1:
                self.searchOptions(manual=True)
            else:
                del searches[which]
                f = utils.xbmcvfs.File(file_name,"wb")
                f.write('\n'.join(searches))
                f.close()
                self.searchOptions(manual=True)
        elif action == -1:
            return
        elif action == 0:
            search = ivue_dialog.text_input("Programme Search",title)
            if not search:
                return
            searches = list(set([search] + searches))
            f = utils.xbmcvfs.File(file_name,"wb")
            f.write('\n'.join(searches))
            f.close()
            if manual:
                self.searchProg(search=search)
            else:
                return search 
        
        else:
            title = searches[action-1]
            if title:
                if manual:
                    self.searchProg(search=title)
                else:
                    return title
        

    def searchProg(self, search=False, categories=False, reminders=False):
        if self._activeDialog is not None or self.isClosing:
            return

        if search:
            if str(search).lower() == 'true':
                search = self.searchOptions()
                if not search:
                    return
            programList = self.database.programSearch(search)
            title = "Search"
            r = search
        elif categories:
            programList = self.database.programCategories(categories)
            title = "ProgrammeCats"
            r = categories
        elif reminders:
            programList = self.database.showReminders(5)
            title = "Planner"
            r = 'Reminders'

        if len(programList) == 0:
            t = 'Reminders Set' if r == 'Reminders' else 'Programmes'
            ivue_dialog.notify(title, message=strings(30152, t), icon=ICON)
            return

        d = ProgramListDialog(title, r, programList, True, guide=self)
        self._activeDialog = d
        try:
            d.doModal()
            index = d.index
            action = d.action
            buttonClicked = d.buttonClicked
        finally:
            self._activeDialog = None
            del d
        
        if buttonClicked == 1003:
            self.searchProg(search=True)
            
        elif buttonClicked == 1004:
            self.close()
            
            
        elif buttonClicked == 1009:
            self._showCatMenu(cats='Programme')
            
        elif action == CUSTOM_CATS:
            self._showCatMenu(cats='Channels')
            
        elif action == CUSTOM_PCATS:
            self._showCatMenu(cats='Programme')
            
        elif action == CUSTOM_SEARCH:
            self.searchProg(search=True)
            
        elif action == CUSTOM_IPLAYER:
            launch_addon('plugin.video.iplayerwww')
            
        elif action == CUSTOM_ITV:
            launch_addon('plugin.video.viwx')
            
        elif action == CUSTOM_CATCHUP:
            launch_addon('plugin.video.catchuptvandmore')
            
        else:
            if index > -1:
                self.play(programList[index], demand=False)


    def setFocusId(self, controlId):
        control = self.getControl(controlId)
        if control:
            self.setFocus(control)

    def setFocus(self, control):
        debug('setFocus %d' % control.getId())
        if control in [elem.control for elem in self.controlAndProgramList]:
            debug('Focus before %s' % self.focusPoint)
            (left, top) = control.getPosition()
            if left > self.focusPoint.x or left + control.getWidth() < self.focusPoint.x:
                self.focusPoint.x = left
            self.focusPoint.y = top + (control.getHeight() / 2)
            debug('New focus at %s' % self.focusPoint)

        super(TVGuide, self).setFocus(control)
        
    def _setProgramImageAsync(self, controlId, raw_urls, fallback='tvguide-logo-epg.png'):
        if not raw_urls:
            self.setControlImage(controlId, fallback)
            return

        if raw_urls in _VALID_IMG_CACHE:
            self.setControlImage(controlId, _VALID_IMG_CACHE[raw_urls])
            return

        req_token = object()
        setattr(self, f'_img_req_{controlId}', req_token)

        def _worker():
            # Wait briefly so rapid scrolling skips intermediate cells
            time.sleep(0.18)
            if getattr(self, f'_img_req_{controlId}', None) is not req_token or self.isClosing:
                return
            chosen = _resolveProgramImageUrl(raw_urls, fallback)
            if getattr(self, f'_img_req_{controlId}', None) is req_token and not self.isClosing:
                self.setControlImage(controlId, chosen)

        threading.Thread(target=_worker, daemon=True).start()


    def _prefetchPageImages(self, programs):
        unique_raw = {p.imageSmall for p in programs if getattr(p, 'imageSmall', None) and p.imageSmall not in _VALID_IMG_CACHE}
        if not unique_raw:
            return

        def _bg():
            for raw in unique_raw:
                if self.isClosing:
                    break
                _resolveProgramImageUrl(raw)

        threading.Thread(target=_bg, daemon=True).start()


    def onFocus(self, controlId):
        try:
            controlInFocus = self.getControl(controlId)
        except Exception:
            return
        duration_str = ""

        program = self._getProgramFromControl(controlInFocus)
        if program is None:
            return

        self.setControlLabel(self.C_MAIN_TITLE, '[B]%s[/B]' % program.title.replace(' (?)', '').replace('&amp;','&'))
        progresspercent = self.getControl(self.C_MAIN_PROGRESS)
        if program.startDate or program.endDate:
            self.setControlLabel(self.C_MAIN_TIME,
                                 '[B]%s - %s[/B]' % (formatTime(program.startDate), formatTime(program.endDate)))

            if program.endDate - (datetime.datetime.now() - program.startDate) > program.startDate and program.startDate < datetime.datetime.now() :
                self.setControlLabel(self.C_MAIN_DURATION, format_remaining_time(program.endDate))

                #if progresspercent:
                progress = utils.percent(program.startDate,program.endDate)
                progresspercent.setPercent(progress)
                
            elif program.endDate < datetime.datetime.now() :
                progresspercent.setPercent(100)
                self.setControlLabel(self.C_MAIN_DURATION, 'Finished')
            else:
                progresspercent.setPercent(0)
                self.setControlLabel(self.C_MAIN_DURATION, '  ')
        else:
            progresspercent.setPercent(0)
            self.setControlLabel(self.C_MAIN_TIME, '')
            self.setControlLabel(self.C_MAIN_DURATION, '  ')
        
        if program.description:
            description = program.description.replace('&amp;','&')
        else:
            description = strings(30127)

        self.setControlText(self.C_MAIN_DESCRIPTION, description)

        if program.channel.logo is not None:
            self.setControlImage(self.C_MAIN_LOGO, program.channel.logo)
        else:
            self.setControlImage(self.C_MAIN_LOGO, '')

        try:
            self.setControlLabel(self.C_MAIN_CHANTITLE, '[B]%s[/B]' %program.channel.title)
        except:
            pass
        
        if program.categories is not None:
            self.setControlLabel(self.C_MAIN_GENRES,program.categories)
        else:
            self.setControlLabel(self.C_MAIN_GENRES, '')
           
           
        self._setProgramImageAsync(self.C_MAIN_IMAGE, program.imageSmall)


        if not self.osdEnabled and self.player.isPlaying():
            self.player.stop()

    def _left(self, currentFocus):
        control = self._findControlOnLeft(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control is None:
            self._manualScroll = True
            self.viewStartDate -= datetime.timedelta(hours=2)
            self.focusPoint.x = self.epgView.right
            self.onRedrawEPG(self.channelIdx, self.viewStartDate, focusFunction=self._findControlOnLeft)


    def _right(self, currentFocus):
        control = self._findControlOnRight(currentFocus)
        if control is not None:
            self.setFocus(control)
        else:
            self._manualScroll = True
            self.viewStartDate += datetime.timedelta(hours=2)
            self.focusPoint.x = self.epgView.left
            self.onRedrawEPG(self.channelIdx, self.viewStartDate, focusFunction=self._findControlOnRight)


    def _up(self, currentFocus):
        currentFocus.x = self.focusPoint.x
        control = self._findControlAbove(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control == None:
            self.focusPoint.y = self.epgView.bottom
            self.onRedrawEPG(self.channelIdx - CHANNELS_PER_PAGE,
                             self.viewStartDate,
                             focusFunction=self._findControlAbove)

    def _down(self, currentFocus):
        currentFocus.x = self.focusPoint.x
        control = self._findControlBelow(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control == None:
            self.focusPoint.y = self.epgView.top
            self.onRedrawEPG(self.channelIdx + CHANNELS_PER_PAGE,
                             self.viewStartDate,
                             focusFunction=self._findControlBelow)

    def _nextDay(self):
        self._manualScroll = True
        self.viewStartDate += datetime.timedelta(days=1)
        self.onRedrawEPG(self.channelIdx, self.viewStartDate)

    def _previousDay(self):
        self._manualScroll = True
        self.viewStartDate -= datetime.timedelta(days=1)
        self.onRedrawEPG(self.channelIdx, self.viewStartDate)


    def _moveUp(self, count=1, scrollEvent=False):
        if scrollEvent:
            self.onRedrawEPG(self.channelIdx - count, self.viewStartDate)
        else:
            self.focusPoint.y = self.epgView.bottom
            self.onRedrawEPG(self.channelIdx - count, self.viewStartDate, focusFunction=self._findControlAbove)

    def _moveDown(self, count=1, scrollEvent=False):
        if scrollEvent:
            self.onRedrawEPG(self.channelIdx + count, self.viewStartDate)
        else:
            self.focusPoint.y = self.epgView.top
            self.onRedrawEPG(self.channelIdx + count, self.viewStartDate, focusFunction=self._findControlBelow)

    def _channelUp(self):
        channel = self.database.getNextChannel(self.currentChannel)
        program = self.database.getCurrentProgram(channel)
        self.currentChannel = channel
        self.osdProgram = self.database.getCurrentProgram(self.currentChannel)


    def _channelDown(self):
        channel = self.database.getPreviousChannel(self.currentChannel)
        program = self.database.getCurrentProgram(channel)
        self.currentChannel = channel
        self.osdProgram = self.database.getCurrentProgram(self.currentChannel)

    def playChannel(self, channel, url, program=None):
        if self.currentChannel:
            if self.lastPlayed:
                if not channel == self.currentChannel:
                    self.lastPlayed = self.currentChannel
            else:
                self.lastPlayed = self.currentChannel
        self.currentChannel = channel
        
        if url:
            try:
                stream = str(url).split('plugin://')[1].split('/')[0]
            except:
                stream = str(url).split('://')[0]
            self.set_playing()
           # pvr

            if url.isdigit():
                command = \
                    '{"jsonrpc": "2.0", "id":"1", "method": "Player.Open","params":{"item":{"channelid":%s}}}' \
                    % url
                xbmc.executeJSONRPC(command)
                return

            if url[0:9] == 'plugin://':
                if self.alternativePlayback:
                    xbmc.executebuiltin('RunPlugin(%s)' % url)
                elif self.osdEnabled:
                    self.player.play(item=url, windowed=True)
                else:
                    xbmc.executebuiltin('PlayMedia(%s)' % url)
            else:
                self.player.play(item=url, windowed=True)

            self._hideEpg()
            threading.Timer(1, self.waitForPlayBackStopped).start()

        self.osdProgram = self.database.getCurrentProgram(self.currentChannel)

        return url is not None

    def waitForPlayBackStopped(self):
        time.sleep(0.5)

        self._showOsd()
        self.osdActive = False

        countdown = int(ADDON.getSetting('osd.timer'))
        monitor = xbmc.Monitor()
        while countdown:
            if monitor.waitForAbort(1):
                return
            countdown = countdown - 1
        if self.player.isPlaying():
            if self.mode == MODE_OSD and not self.osdActive:
                self._hideOsd()
            return

        if not self.osdActive:
            self._hideOsd()
        self.onPlayBackStopped()

    def _showOsd(self):
        if not self.osdEnabled:
            return
        if self.mode != MODE_OSD:
            self.osdChannel = self.currentChannel

        progresspercent = self.getControl(self.C_MAIN_OSD_PROGRESS)
        datecode = self.getControl(self.C_MAIN_OSD_DATE)

        # Always refresh the channel identity, even when programme data is
        # unavailable. A missing programme must not leave the previous
        # channel's information visible in the OSD.
        if self.osdChannel is not None:
            self.setControlLabel(
                self.C_MAIN_OSD_CHANNEL_TITLE,
                '[B]%s[/B]' % self.osdChannel.title)
            logo = self.osdChannel.logo or ''
        else:
            logo = ''

        # Clear the previous channel logo before loading a different one.
        # Kodi can take a moment to load the new texture, otherwise the old
        # channel logo may remain visible during rapid OSD channel changes.
        if logo != self._osdLogoPath:
            self.setControlImage(self.C_MAIN_OSD_CHANNEL_LOGO, '')
            self._osdLogoPath = logo
            if logo:
                self.setControlImage(self.C_MAIN_OSD_CHANNEL_LOGO, logo)

        if self.osdProgram is not None:
            if self.osdProgram.startDate or self.osdProgram.endDate:
                self.setControlLabel(
                    self.C_MAIN_OSD_TIME,
                    '[B]%s - %s[/B]' % (
                        formatTime(self.osdProgram.startDate),
                        formatTime(self.osdProgram.endDate)))

                if (self.osdProgram.endDate -
                        (datetime.datetime.now() - self.osdProgram.startDate) >
                        self.osdProgram.startDate and
                        self.osdProgram.startDate < datetime.datetime.now()):
                    self.setControlLabel(
                        self.C_MAIN_OSD_DURATION,
                        format_remaining_time(self.osdProgram.endDate))
                    if progresspercent:
                        progress = utils.percent(
                            self.osdProgram.startDate,
                            self.osdProgram.endDate)
                        progresspercent.setPercent(progress)
                elif self.osdProgram.endDate < datetime.datetime.now():
                    if progresspercent:
                        progresspercent.setPercent(100)
                    self.setControlLabel(self.C_MAIN_OSD_DURATION, 'Finished')
                else:
                    if progresspercent:
                        progresspercent.setPercent(0)
                    self.setControlLabel(self.C_MAIN_OSD_DURATION, '  ')
            else:
                self.setControlLabel(self.C_MAIN_OSD_TIME, '')
                self.setControlLabel(self.C_MAIN_OSD_DURATION, '  ')
                if progresspercent:
                    progresspercent.setPercent(0)

            if datecode:
                self.setControlLabel(
                    self.C_MAIN_OSD_DATE,
                    utils.formatDate(self.osdProgram.startDate, True, False))
            self.setControlLabel(
                self.C_MAIN_OSD_TITLE,
                '[B]%s[/B]' % self.osdProgram.title.replace(' (?)', '').replace('&amp;', '&'))
            description = self.osdProgram.description or ''
            self.setControlText(
                self.C_MAIN_OSD_DESCRIPTION,
                description.replace('&amp;', '&'))
            self._setProgramImageAsync(
                self.C_MAIN_OSD_PROGIMAGE, self.osdProgram.imageSmall)
        else:
            # Clear stale programme details while retaining the selected
            # channel name and logo above.
            self.setControlLabel(self.C_MAIN_OSD_TIME, '')
            self.setControlLabel(self.C_MAIN_OSD_DURATION, '  ')
            self.setControlLabel(self.C_MAIN_OSD_TITLE, 'Programme information unavailable')
            self.setControlText(self.C_MAIN_OSD_DESCRIPTION, '')
            if datecode:
                self.setControlLabel(self.C_MAIN_OSD_DATE, '')
            if progresspercent:
                progresspercent.setPercent(0)
            self.setControlImage(self.C_MAIN_OSD_PROGIMAGE, '')

        self.mode = MODE_OSD
        self._showControl(self.C_MAIN_OSD)

    def _hideOsd(self):
        self.mode = MODE_TV
        self._hideControl(self.C_MAIN_OSD)

    def _hideEpg(self):
        self._hideControl(self.C_MAIN_EPG)
        self.mode = MODE_TV
        self._clearEpg()

    def onRedrawEPG(self, channelStart, startTime, focusFunction=None):
        if self.redrawingEPG or (self.database is not None and self.database.updateInProgress) or self.isClosing:
            debug('onRedrawEPG - already redrawing')
            return   # ignore redraw request while redrawing
        debug('onRedrawEPG')

        self.redrawingEPG = True
        now_slot = datetime.datetime.today()
        now_slot -= datetime.timedelta(minutes=now_slot.minute % 30, seconds=now_slot.second, microseconds=now_slot.microsecond)
        lag_secs = (now_slot - self.viewStartDate).total_seconds()
        if 0 <= lag_secs <= 1800:
            self.viewStartDate = now_slot
            startTime = now_slot
            self._manualScroll = False
        else:
            self._manualScroll = abs(lag_secs) >= 60


        self.mode = MODE_EPG
        self._showControl(self.C_MAIN_EPG)
        self.updateTimebar(scheduleTimer=False)

        # show Loading screen
        self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                             strings(30002))
        if self.database.updateInProgress:
            self._showControl(self.C_MAIN_LOADING)
            self.setFocusId(self.C_MAIN_LOADING_CANCEL)


        # remove existing controls
        self._clearEpg()

        try:
            self.channelIdx, channels, programs = self.database.getEPGView(channelStart, startTime, self.onSourceProgressUpdate, clearExistingProgramList=False, category=self.category)
        except src.SourceException as e:
            self.onEPGLoadError()
            return
        self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                             'Enjoy :)')
        channelsWithoutPrograms = list(channels)
        # date and time row
        self.setControlLabel(self.C_MAIN_DATE, utils.formatDate(self.viewStartDate, False, False))
        self.setControlLabel(self.C_MAIN_DATE_LONG, utils.formatDate(self.viewStartDate, True, False))
        for col in range(1, 5):
            self.setControlLabel(4000 + col, formatTime(startTime))
            try:
                timeFormat = formatTime(startTime).replace(':', '')
                try:
                    timesplit = timeFormat.split(' ')[1]
                except:
                    timesplit = timeFormat
                if 'PM' in timesplit:
                    timeOld = timeFormat.replace(' PM', '').replace('1200', '0000').replace('1230', '0030')
                    timeFormat = int(timeOld)
                    timeFormat += 1200
                else:
                    if 'AM' in timesplit:
                        timeFormat = timeFormat.replace(' AM', '').replace('1200', '0000').replace('1230', '0030')
                self.setControlImage(40000 + col, translatePath(os.path.join(HOME, 'resources', 'skins', SKIN, 'media', 'times', str(timeFormat) + '.png')))
            except:
                pass
            startTime += HALF_HOUR

        if programs is None:
            self.onEPGLoadError()
            return

        showLogo = ADDON.getSetting('logos.enabled') == 'true'
        try:
            chanList = self.database.getGlobalChannelList()
        except Exception:
            chanList = []
        for idx in range(0, CHANNELS_PER_PAGE):
            if idx >= len(channels):
                self.setControlImage(4110 + idx, ' ')
                self.setControlLabel(4010 + idx, ' ')
                self.setControlLabel(40100 + idx, ' ')
            else:
                channelStart += 1
                channel = channels[idx]

                try:
                    chanidx = chanList.index(channel)
                    chanidx += 1
                except:
                    chanidx = ''

                if ADDON.getSetting('channel.num') == 'true' and chanidx != '':
                    self.setControlLabel(4010 + idx, str(channel.title))
                    try:
                        if self.getControl(40100 + idx).isVisible():
                            self.setControlLabel(40100 + idx, str(chanidx))
                            self.setControlLabel(4010 + idx, str(channel.title))
                        else:
                            self.setControlLabel(4010 + idx, '%s. %s' % (chanidx, channel.title))
                    except:
                        self.setControlLabel(4010 + idx, '%s. %s' % (chanidx, channel.title))
                else:
                    self.setControlLabel(4010 + idx, channel.title)

                if channel.logo is not None and showLogo == True:
                    self.setControlImage(4110 + idx, channel.logo)
                else:
                    self.setControlImage(4110 + idx, ' ')

        timebar = self.getControl(self.C_MAIN_TIMEBAR)
        if timebar:
            visible_rows = min(len(channels), CHANNELS_PER_PAGE)
            timebar.setHeight(int(visible_rows * self.epgView.cellHeight) if visible_rows > 0 else 0)

        programme_font = ADDON.getSettings().getString("grid_font") or "font13"

        for program in programs:
            idx = channels.index(program.channel)
            if program.channel in channelsWithoutPrograms:
                channelsWithoutPrograms.remove(program.channel)

            startDelta = program.startDate - self.viewStartDate
            stopDelta = program.endDate - self.viewStartDate

            cellStart = self._secondsToXposition(startDelta.seconds)
            if startDelta.days < 0:
                cellStart = self.epgView.left
            cellWidth = self._secondsToXposition(stopDelta.seconds) - cellStart
            if cellStart + cellWidth > self.epgView.right:
                cellWidth = self.epgView.right - cellStart

            if cellWidth > 1:
                if program.notificationScheduled:
                    noFocusTexture = 'tvguide-program-red.png'
                    focusTexture = 'tvguide-program-red-focus.png'
                else:
                    noFocusTexture = 'tvguide-program-grey.png'
                    focusTexture = 'tvguide-program-grey-focus.png'

                clean_title = program.title.replace(' (?)', '').replace('&amp;', '&')
                btn_w = int(cellWidth) - 3
                title = '' if btn_w < 30 else clean_title

                control = xbmcgui.ControlButton(
                    int(cellStart),
                    int(self.epgView.top + self.epgView.cellHeight * idx),
                    btn_w,
                    int(self.epgView.cellHeight) - 2,
                    title,
                    font=programme_font,
                    noFocusTexture=noFocusTexture,
                    focusTexture=focusTexture,
                    textOffsetX=6
                )

                self.controlAndProgramList.append(ControlAndProgram(control, program))

        for channel in channelsWithoutPrograms:
            idx = channels.index(channel)
            no_info = strings(30019)

            control = xbmcgui.ControlButton(
                int(self.epgView.left),
                int(self.epgView.top + self.epgView.cellHeight * idx),
                int((self.epgView.right - self.epgView.left)) - 3,
                int(self.epgView.cellHeight) - 2,
                no_info,
                font=programme_font,
                noFocusTexture='tvguide-program-grey.png',
                focusTexture='tvguide-program-grey-focus.png'
            )

            program = src.Program(channel, no_info, None, None, None, None)
            self.controlAndProgramList.append(ControlAndProgram(control, program))


        # add program controls
        if focusFunction is None:
            focusFunction = self._findControlAt
        focusControl = focusFunction(self.focusPoint)
        controls = [elem.control for elem in self.controlAndProgramList]
        self.addControls(controls)
        if focusControl is not None:
            debug('onRedrawEPG - setFocus %d' % focusControl.getId())
            self.setFocus(focusControl)

        self.ignoreMissingControlIds.extend([elem.control.getId()
                for elem in self.controlAndProgramList])

        if focusControl is None and len(self.controlAndProgramList) > 0:
            self.setFocus(self.controlAndProgramList[0].control)
        self._hideControl(self.C_MAIN_LOADING)
        self.redrawingEPG = False


    def _clearEpg(self):
        controls = [elem.control for elem in self.controlAndProgramList]
        old_ids = {c.getId() for c in controls}
        if old_ids:
            self.ignoreMissingControlIds = [cid for cid in self.ignoreMissingControlIds if cid not in old_ids]
        try:
            self.removeControls(controls)
        except RuntimeError:
            for elem in self.controlAndProgramList:
                try:
                    self.removeControl(elem.control)
                except RuntimeError:
                    pass
        del self.controlAndProgramList[:]


    def onEPGLoadError(self):
        self.redrawingEPG = False
        self._hideControl(self.C_MAIN_LOADING)
        ivue_dialog.ok(strings(30150), strings(30151))
        self.close()

    def onSourceNotConfigured(self):
        self.redrawingEPG = False
        self._hideControl(self.C_MAIN_LOADING)
        ivue_dialog.ok(strings(30150), strings(30151))
        self.close()

    def isSourceInitializationCancelled(self):
        return xbmc.Monitor().abortRequested() or self.isClosing

    def onSourceInitialized(self, success):
        if success:
            self.notification = notifyPlanner(self.database, ADDON.getAddonInfo('path'))
            self.notification.scheduleNotifications()
            if self.epgView.width > 0 and not self.controlAndProgramList:
                self.onRedrawEPG(0, self.viewStartDate)
            self.updateTimebar()
            self._checkReminderPlayback()
            self._warmCache()

        

    def onSourceProgressUpdate(self, percentageComplete, statusText=None):
        control = self.getControl(self.C_MAIN_LOADING_PROGRESS)
        if not hasattr(self, 'progressStartTime') or percentageComplete < 1:
            self.progressStartTime = datetime.datetime.now()

        if percentageComplete < 1:
            if control:
                control.setPercent(1)
            self.progressPreviousPercentage = percentageComplete
            if statusText:
                self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT, statusText)
        elif percentageComplete != getattr(self, 'progressPreviousPercentage', -1) or statusText:
            if control:
                control.setPercent(percentageComplete)
            self.progressPreviousPercentage = percentageComplete

            if statusText:
                self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT, statusText)
            elif percentageComplete < 20:
                self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                        strings(30002))
            else:
                delta = datetime.datetime.now() - self.progressStartTime
                secondsLeft = int(delta.seconds) \
                    / float(percentageComplete) * (100.0
                        - percentageComplete)
                if secondsLeft > 30:
                    secondsLeft -= secondsLeft % 10
                self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                        strings(30003) % secondsLeft)

        return not xbmc.Monitor().abortRequested() and not self.isClosing

    def focus_lastchan(self):
        chan_data = {}
        if os.path.exists(self.lastchan_file):
            try:
                with open(self.lastchan_file, 'r') as f:
                    data = f.read()
                if data:
                    chan_data = json.loads(data)
            except Exception:
                chan_data = {}

        if isinstance(chan_data, dict):
            if 'idx' in chan_data:
                self.channelIdx = chan_data['idx']
            if 'posy' in chan_data:
                self.focusPoint.y = chan_data['posy']

        self._manualScroll = False
        self.viewStartDate = datetime.datetime.today()
        self.viewStartDate -= \
            datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                               seconds=self.viewStartDate.second)
        self.onRedrawEPG(self.channelIdx, self.viewStartDate)
        self.updateTimebar(scheduleTimer=True)


    def set_playing(self):
        chan = {'posy': self.focusPoint.y, 'idx': self.channelIdx}
        with open(self.lastchan_file, 'w') as f:
            f.write(json.dumps(chan))

    def onPlayBackStopped(self):
        if not self.player.isPlaying() and not self.isClosing:
            self._hideControl(self.C_MAIN_OSD)
            self.focus_lastchan()

    def _secondsToXposition(self, seconds):
        return self.epgView.left + seconds * self.epgView.width / 7200

    def _findControlOnRight(self, point):
        distanceToNearest = 10000
        nearestControl = None
        
        
        for elem in self.controlAndProgramList:
            control = elem.control
            (left, top) = control.getPosition()
            x = left #+ control.getWidth() / 2
            y = top + control.getHeight() / 2

            if point.x <= x and point.y == y:
                distance = abs(point.x - x)
                if distance < distanceToNearest:
                    distanceToNearest = distance
                    nearestControl = control

        return nearestControl

    def _findControlOnLeft(self, point):
        distanceToNearest = 10000
        nearestControl = None

        for elem in self.controlAndProgramList:
            control = elem.control
            (left, top) = control.getPosition()
            x = left + control.getWidth() / 2
            y = top + control.getHeight() / 2

            if point.x > x and point.y == y:
                distance = abs(point.x - x)
                if distance < distanceToNearest:
                    distanceToNearest = distance
                    nearestControl = control

        return nearestControl

    def _findControlBelow(self, point):
        nearestControl = None

        for elem in self.controlAndProgramList:
            control = elem.control
            (leftEdge, top) = control.getPosition()
            y = top + control.getHeight() / 2

            if point.y < y:
                rightEdge = leftEdge + control.getWidth()
                if leftEdge <= point.x < rightEdge and (nearestControl
                        is None or nearestControl.getPosition()[1]
                        > top):
                    nearestControl = control

        return nearestControl

    def _findControlAbove(self, point):
        nearestControl = None
        for elem in self.controlAndProgramList:
            control = elem.control
            (leftEdge, top) = control.getPosition()
            y = top + control.getHeight() / 2

            if point.y > y:
                rightEdge = leftEdge + control.getWidth()
                if leftEdge <= point.x < rightEdge and (nearestControl
                        is None or nearestControl.getPosition()[1]
                        < top):
                    nearestControl = control

        return nearestControl

    def _findControlAt(self, point):
        for elem in self.controlAndProgramList:
            control = elem.control
            (left, top) = control.getPosition()
            bottom = top + control.getHeight()
            right = left + control.getWidth()

            if left <= point.x <= right and top <= point.y <= bottom:
                return control

        return None

    def _getProgramFromControl(self, control):
        for elem in self.controlAndProgramList:
            if control:
                if elem.control.getId() == control.getId():
                    return elem.program
        return None

    def _hideControl(self, *controlIds):
        """
........Visibility is inverted in skin
........"""

        for controlId in controlIds:
            control = self.getControl(controlId)
            if control:
                control.setVisible(True)

    def _showControl(self, *controlIds):
        """
........Visibility is inverted in skin
........"""

        for controlId in controlIds:
            control = self.getControl(controlId)
            if control:
                control.setVisible(False)


    def setControlImage(self, controlId, image):
        control = self.getControl(controlId)
        if control:
            control.setImage(image)

    def setControlLabel(self, controlId, label):
        control = self.getControl(controlId)
        if control is not None:
            control.setLabel('' if label is None else str(label))

    def setControlText(self, controlId, text):
        control = self.getControl(controlId)
        if control:
            control.setText(text)
            
    def _checkReminderPlayback(self):
        win = xbmcgui.Window(10000)
        raw = win.getProperty('ivue.reminder.play')
        if not raw or not self.database:
            return
        win.clearProperty('ivue.reminder.play')
        try:
            data = json.loads(raw)
        except Exception:
            return

        target_id = data.get('channelId', '')
        target_title = data.get('channelTitle', '').lower()

        channels = self.database.getChannelList(onlyVisible=False, all=True)
        matched_channel = next(
            (c for c in channels if c.id == target_id or c.title.lower() == target_title),
            None
        )
        if not matched_channel:
            return

        program = self.database.getCurrentProgram(matched_channel)
        result = self.streamingService.detectStream(matched_channel)
        stream = ''
        if result:
            for (_, label, url) in result:
                if label.lower() == matched_channel.title.lower():
                    stream = url
                    break
        if stream:
            if not check_addon(stream):
                return
            self.playChannel(matched_channel, stream, program)
        elif program:
            self._showContextMenu(program)

    def updateTimebar(self, scheduleTimer=True):
        if scheduleTimer and self._timebarTimer:
            self._timebarTimer.cancel()
            self._timebarTimer = None

        if not self.isClosing:
            self._checkReminderPlayback()
        timeDelta = datetime.datetime.today() - self.viewStartDate
        control = self.getControl(self.C_MAIN_TIMEBAR)
        if control:
            (x, y) = control.getPosition()
            try:
                control.setVisible(timeDelta.days == 0)
            except Exception:
                pass
            control.setPosition(int(self._secondsToXposition(timeDelta.seconds)), y)

        if not self._manualScroll and not self.player.isPlaying() and timeDelta.days == 0 and 1800 < timeDelta.seconds < 7200:
            focused_prog = None
            try:
                cur_ctrl = self.getFocus()
                focused_prog = self._getProgramFromControl(cur_ctrl)
            except Exception:
                focused_prog = None

            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= datetime.timedelta(
                minutes=self.viewStartDate.minute % 30,
                seconds=self.viewStartDate.second,
            )

            def _keep_program_focus(point):
                if focused_prog and getattr(focused_prog, 'channel', None) and getattr(focused_prog, 'startDate', None):
                    for elem in self.controlAndProgramList:
                        p = elem.program
                        if (
                            getattr(p, 'channel', None)
                            and p.channel.id == focused_prog.channel.id
                            and p.startDate == focused_prog.startDate
                        ):
                            return elem.control
                return self._findControlAt(point)

            self.onRedrawEPG(self.channelIdx, self.viewStartDate, focusFunction=_keep_program_focus)
            self.updateTimebar(scheduleTimer=True)



        elif scheduleTimer and not xbmc.Monitor().abortRequested() and not self.isClosing:
            self._timebarTimer = threading.Timer(1, self.updateTimebar)
            self._timebarTimer.daemon = True
            self._timebarTimer.start()


class PopupMenu(xbmcgui.WindowXMLDialog):

    def __new__(
        cls,
        database,
        program,
        showRemind,
        ):

        return super(PopupMenu, cls).__new__(cls,
                'script-tvguide-menu.xml', HOME, SKIN)

    def __init__(
        self,
        database,
        program,
        showRemind,
        ):

        super(PopupMenu, self).__init__()
        self.buttonClicked = None
        self.action = None

    def onInit(self):

        self.getControl(31011).setLabel('BBC iplayer')
        self.getControl(31012).setLabel('ITV player')
        self.getControl(31013).setLabel('Catch up TV')

        self.getControl(32011).setImage('special://home/addons/script.ivueguide/resources/png/bbc icon.png')
        self.getControl(32012).setImage('special://home/addons/script.ivueguide/resources/png/itv icon.png')
        self.getControl(32013).setImage('special://home/addons/script.ivueguide/resources/png/catchup.png')
        

    def onAction(self, action):
        if action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK, KEY_CONTEXT_MENU]:
            self.action = KEY_NAV_BACK
            self.close()
            return

    def onClick(self, controlId):
        self.buttonClicked = controlId
        self.close()


    def onFocus(self, controlId):
        pass

class CatMenu(xbmcgui.WindowXMLDialog):

    def __new__(
        cls,
        database,
        category,
        categories,
        cat_type,
        ):

        return super(CatMenu, cls).__new__(cls,
                'script-tvguide-categories.xml', HOME, SKIN)

    def __init__(
        self,
        database,
        category,
        categories, 
        cat_type,
        ):

        super(CatMenu, self).__init__()
        self.cat_type = cat_type
        self.database = database
        self.buttonClicked = None
        self.category = category
        self.selected_category = category
        self.categories = categories 
        

    def onInit(self):

        items = list()
        categories = sorted(self.categories)
        if self.cat_type == 'Channels':
            categories = ["All Channels"] + categories
        
        for label in categories:
            item = xbmcgui.ListItem(label)

            items.append(item)
        listControl = self.getControl(7004)
        listControl.addItems(items)
        if self.selected_category and self.selected_category in categories:
            index = categories.index(self.selected_category)
            listControl.selectItem(index)

    def onAction(self, action):
       
        if action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK, KEY_ESC] or action.getButtonCode() == KEY_ESC: 	
            self.close()
                

    def onClick(self, controlId):
        if controlId == 7004:
            cList = self.getControl(7004)
            item = cList.getSelectedItem()
            if item:
                self.selected_category = item.getLabel()
                self.category = self.selected_category
            self.buttonClicked = controlId
            self.close()
                    
        else:
            self.buttonClicked = controlId
            self.close()

    def onFocus(self, controlId):
        pass
        
        
class ProgramListDialog(xbmcgui.WindowXMLDialog):

    def __new__(
        cls,
        title,
        header,
        program,
        sort_time=False,
        guide=None,
    ):
        return super(ProgramListDialog, cls).__new__(
            cls,
            'script-tvguide-programlist.xml',
            HOME,
            SKIN,
        )

    def __init__(
        self,
        title,
        header,
        program,
        sort_time=False,
        guide=None,
    ):
        super(ProgramListDialog, self).__init__()
        self.title = title
        self.program = program
        self.header = header
        self.index = -1
        self.action = None
        self.buttonClicked = None
        self.sort_time = sort_time
        self.guide = guide

    def _populateList(self, keep_pos=0):
        listControl = self.getControl(1002)
        listControl.reset()

        items = list()
        index = 0
        for program in self.program:
            try:
                imgurls = [u for u in program.imageSmall.split('|') if u]
            except Exception:
                imgurls = []
            imgurl = program.imageSmall if len(imgurls) == 0 else imgurls[0]

            label = program.title.replace(' (?)', '')
            icon = program.channel.logo
            item = xbmcgui.ListItem(label, "")
            item.setArt({'icon': icon})
            item.setProperty('index', str(index))
            index += 1

            item.setProperty('Categories', program.categories)
            item.setProperty('Plot', program.description)
            item.setProperty('startDate', str(time.mktime(program.startDate.timetuple())))
            item.setProperty('Header', self.header)

            start = program.startDate
            end = program.endDate
            duration = end - start
            now = datetime.datetime.now()

            if now > start:
                elapsed = now - start
            else:
                elapsed = datetime.timedelta(0)

            day = utils.formatDate(start, True, False)
            start_str = start.strftime("%H:%M")
            time_range = "%s - %s" % (formatTime(start), formatTime(end))

            if start <= now < end:
                item.setProperty('DescDay', ' %s' % (format_remaining_time(end)))
                item.setProperty('When', time_range)
            elif end <= now:
                item.setProperty('DescDay', ' Finished')
                item.setProperty('When', day)
            else:
                item.setProperty('When', day)
                item.setProperty('DescDay', '%s' % (time_range))

            item.setProperty('StartTime', start_str)
            item.setProperty('Day', day)

            duration_str = "%d mins" % (duration.seconds / 60)
            item.setProperty('Duration', duration_str)

            if elapsed.seconds > 0:
                progress = str(int(100.0 * float(timedelta_total_seconds(elapsed)) / float(duration.seconds + 0.001)))
            else:
                progress = "0"

            if progress and (int(progress) < 100):
                item.setProperty('Completed', progress)

            if program.notificationScheduled:
                item.setProperty('Remind', 'search_planner.png')

            item.setProperty('ProgramImage', imgurl)
            items.append(item)

        if self.sort_time:
            items = sorted(items, key=lambda x: x.getProperty('startDate'))

        if not items:
            empty_item = xbmcgui.ListItem()
            empty_item.setProperty('Plot', 'NO PROGRAMS FOUND')
            items.append(empty_item)

        listControl.addItems(items)
        if 0 <= keep_pos < len(items):
            listControl.selectItem(keep_pos)

    def onInit(self):
        imageControl = self.getControl(1007)
        plannerControl = self.getControl(1006)

        if self.title == 'Search':
            plannerControl.setLabel('Search')
            imageControl.setImage('search.png')
        elif self.title == 'ProgrammeCats':
            plannerControl.setLabel('ProgrammeCats')
            imageControl.setImage('search.png')
        elif self.title == 'Planner':
            plannerControl.setLabel('Clear All')
            imageControl.setImage('planner.png')

        self._populateList()
        self.setFocusId(1002)

    def onAction(self, action):
        if action.getId() in [KEY_CONTEXT_MENU]:
            if self.title == 'Planner':
                yes = ivue_dialog.yesno(
                    "iVue Planner",
                    "You are about to delete all saved programs.\nAre you sure?",
                    nolabel="No",
                    yeslabel="Yes",
                    default_yes=False,
                )
                if yes is True:
                    if self.guide:
                        if self.guide.notification:
                            self.guide.notification.clearAllNotifications()
                        else:
                            self.guide.database.clearAllNotifications()
                        if not xbmc.Player().isPlaying():
                            self.guide.onRedrawEPG(self.guide.channelIdx, self.guide.viewStartDate)
                    ivue_dialog.notify("Planner Cleared", "Your planner has been wiped clean", icon=ICON)
                    self.index = -1
                    self.close()
                return

            listControl = self.getControl(1002)
            self.id = self.getFocusId()
            item = listControl.getSelectedItem()
            if item:
                self.index = int(item.getProperty('index'))
            else:
                self.index = -1

            self.close()
            self.action = KEY_CONTEXT_MENU

        elif action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK, KEY_ESC] or action.getButtonCode() == KEY_ESC:
            self.index = -1
            self.close()

        elif action.getId() != 0 and action.getId() in [CUSTOM_CATS, CUSTOM_PCATS, CUSTOM_SEARCH, CUSTOM_IPLAYER, CUSTOM_ITV, CUSTOM_CATCHUP]:
            self.index = -1
            self.close()
            self.action = action.getId()


    def onClick(self, controlId):
        if controlId == 1002:
            listControl = self.getControl(1002)
            self.id = self.getFocusId()
            pos = listControl.getSelectedPosition()
            item = listControl.getSelectedItem()
            if not item:
                self.index = -1
                self.close()
                return

            idx = int(item.getProperty('index'))
            prog = self.program[idx]

            if self.guide and prog.startDate and prog.startDate > datetime.datetime.now():
                if prog.notificationScheduled:
                    yes_pressed = ivue_dialog.yesno(
                        "[COLOR ffff7e14][B]Reminder Currently Set[/B][/COLOR]",
                        'Would you like to Remove reminder for\n[COLOR ffff7e14]' + prog.title + '[/COLOR]  ' + formatTime(prog.startDate),
                        nolabel='Play',
                        yeslabel='Remove',
                        default_yes=False,
                    )
                    if yes_pressed == 1:
                        ivue_dialog.notify(prog.title, 'Removed from planner')
                        self.guide.notification.removeNotification(prog)
                        prog.notificationScheduled = None
                        if self.title == 'Planner':
                            del self.program[idx]
                        self._populateList(keep_pos=min(pos, max(0, len(self.program) - 1)))
                        if not xbmc.Player().isPlaying():
                            self.guide.onRedrawEPG(self.guide.channelIdx, self.guide.viewStartDate)
                        return
                    elif yes_pressed == 0:
                        self.index = idx
                        self.close()
                        return
                    else:
                        return
                else:
                    yes_pressed = ivue_dialog.yesno(
                        "[COLOR ffff7e14][B]Programme Hasn't Started Yet[/B][/COLOR]",
                        'Would you like to set a reminder for\n[COLOR ffff7e14]' + prog.title + '[/COLOR]  ' + formatTime(prog.startDate),
                        nolabel='Play',
                        yeslabel='Set',
                        default_yes=False,
                    )
                    if yes_pressed == 1:
                        ivue_dialog.notify(prog.title, 'Added to planner')
                        self.guide.notification.addNotification(prog)
                        prog.notificationScheduled = 1
                        self._populateList(keep_pos=pos)
                        if not xbmc.Player().isPlaying():
                            self.guide.onRedrawEPG(self.guide.channelIdx, self.guide.viewStartDate)
                        return
                    elif yes_pressed == 0:
                        self.index = idx
                        self.close()
                        return
                    else:
                        return

            self.index = idx
            self.close()
        else:
            self.index = -1
            self.buttonClicked = controlId
            self.close()

    def onFocus(self, controlId):
        pass

    def close(self):
        super(ProgramListDialog, self).close()



class ExitDialog(xbmcgui.WindowXMLDialog):

    def __new__(cls):

        return super(ExitDialog, cls).__new__(cls,
                'script-tvguide-exitmenu.xml',
                HOME, SKIN)

    def __init__(self):
        super(ExitDialog, self).__init__()

    def onInit(self):
        self.action = None
        self.buttonClicked = None
        exitControl = self.getControl(2000)

    def onAction(self, action):
        if action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK, KEY_ESC] or action.getButtonCode() == KEY_ESC:
            self.close()


    def onClick(self, controlId):
        self.buttonClicked = controlId
        self.close()        

    def onFocus(self, controlId):
        pass


