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
import xbmcgui
import source as src
from notification import Notification
from strings import *
import os
import sys
import re
import streaming
import utils
import json
try:import urllib.request as urlrequest
except: import urllib2 as urlrequest
import base64
import grabber
from xml.etree import ElementTree
translatePath = xbmcvfs.translatePath
import requests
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


ADDONID =  'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)
HOME = ADDON.getAddonInfo('path')
ICON = os.path.join(HOME, 'icon.png')
ICON = translatePath(ICON)
PROFILE = translatePath(ADDON.getAddonInfo('profile'))
RESOURCES = os.path.join(HOME, 'resources')
SKIN = ADDON.getSetting('skin')
S_ADDON = os.path.join(HOME, 'resources', 'skins', SKIN, '720p', 'script-tvguide-streamcustom.xml')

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


#Karls changes end


# Below here needed for player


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
        self.isClosing = False
        self.controlAndProgramList = list()
        self.ignoreMissingControlIds = list()
        self.channelIdx = 0
        self.focusPoint = Point()
        self.epgView = EPGView()
        self.streamingService = streaming.StreamsService(ADDON)
        self.player = xbmc.Player()
        self.database = None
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

        self.viewStartDate = datetime.datetime.today()
        self.viewStartDate -= \
            datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                               seconds=self.viewStartDate.second)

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
            if self.player.isPlaying():
                if ADDON.getSetting('stop-stream') == "true":
                    self.player.stop()
            if self.database:
                self.database.close(super(TVGuide, self).close)

            else:
                if self.player.isPlaying():
                    if ADDON.getSetting('stop-stream') == "true":
                        self.player.stop()
                super(TVGuide, self).close()          

    def onInit(self):
        self._hideControl(self.C_MAIN_MOUSE_CONTROLS, self.C_MAIN_OSD)
        self._showControl(self.C_MAIN_EPG, self.C_MAIN_LOADING)
        progressControl = self.getControl(self.C_MAIN_LOADING_PROGRESS)
        if progressControl:
            progressControl.setPercent(1)
        self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                             strings(BACKGROUND_UPDATE_IN_PROGRESS))
        self.setFocusId(self.C_MAIN_LOADING_CANCEL)

        control = self.getControl(self.C_MAIN_EPG_VIEW_MARKER)
        if control:
            (left, top) = control.getPosition()
            self.focusPoint.x = left

            self.epgView.left = left
            self.epgView.top = top
            self.epgView.right = left + control.getWidth()
            self.epgView.bottom = top + control.getHeight()
            self.epgView.width = control.getWidth()
            self.epgView.cellHeight = control.getHeight() \
                / CHANNELS_PER_PAGE
            self.focusPoint.y = top

        if self.database:
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
        else:
            try:
                self.database = src.Database()
            except src.SourceNotConfiguredException:
                self.onSourceNotConfigured()
                self.close()
                return
            self.database.setCategory(self.category)
            if self.category == '':
                self.setControlLabel(self.C_MAIN_CAT_LABEL, 'All Channels')
            else:
                self.setControlLabel(self.C_MAIN_CAT_LABEL, '%s' % self.category)
            self.database.initialize(self.onSourceInitialized,
                    self.isSourceInitializationCancelled)

        self.updateTimebar()
        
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
            if self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.osdProgram = program
                self.play(program)

        elif action.getId() in [ACTION_GESTURE_SWIPE_RIGHT, REMOTE_1, REMOTE_2, REMOTE_3, REMOTE_4, REMOTE_5, REMOTE_6, REMOTE_7, REMOTE_8, REMOTE_9]:
            self.playByNumOSD(action.getId())

        elif not self.osdEnabled:
            pass  # skip the rest of the actions

        elif action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK, ACTION_PREVIOUS_MENU,KEY_BUTTON_X, ACTION_STOP]:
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
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= \
                datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                                   seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)

        elif action.getId() == REMOTE_0:
            if self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.osdProgram = program
                self.play(program)

        elif action.getId() in [REMOTE_1, REMOTE_2, REMOTE_3, REMOTE_4, REMOTE_5, REMOTE_6, REMOTE_7, REMOTE_8, REMOTE_9]:
            self.playByNumOSD(action.getId())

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
            if controlInFocus in [elem.control for elem in self.controlAndProgramList]:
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
            
        if action.getId() == CUSTOM_CATS:
            self._showCatMenu(cats='Channels')
            
        elif action.getId() == CUSTOM_PCATS:
            self._showCatMenu(cats='Programme')
            self._showCatMenu(cats='Programme')
            
        elif action.getId() == CUSTOM_SEARCH:
            self.searchProg(search=True)
            
        elif action.getId() == CUSTOM_IPLAYER:
            xbmc.executebuiltin('RunAddon(plugin.video.iplayerwww)')
            
        elif action.getId() == CUSTOM_ITV:
            xbmc.executebuiltin('RunAddon(plugin.video.viwx)')
            
        elif action.getId() == CUSTOM_CATCHUP:
            xbmc.executebuiltin('RunAddon(plugin.video.catchuptvandmore)')
            

        elif action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK]:
            self._skinexitMenu(programInfo)

        # catch the ESC key
        elif action.getId() == ACTION_PREVIOUS_MENU and action.getButtonCode() == KEY_ESC:
            self.close()
            return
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
            if self.lastPlayed:
                channel = self.lastPlayed
                program = self.database.getCurrentProgram(channel)
                self.play(program)
        else:
            xbmc.log('[script.mivueguide] Unhandled ActionId: '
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
        playChannel = True
        if demand == True:
            if program.startDate and program.endDate:
                if program.startDate > datetime.datetime.now():
                    playChannel = False
                    if program.notificationScheduled:
                        yes_pressed=utils.dialog.yesno('[COLOR ffff7e14][B]IVUE REMINDER[/B][/COLOR]', 'Remove reminder for [COLOR ffff7e14]'+program.title+'[/COLOR]  '+formatTime(program.startDate),nolabel='Play',yeslabel='Remove')

                        if yes_pressed == 1:
                            xbmc.executebuiltin('Notification(%s, removed from planner, %s)' % (program.title, ICON))
                            self.notification.removeNotification(program)
                            if not xbmc.Player().isPlaying():
                                self.onRedrawEPG(self.channelIdx, self.viewStartDate)
                        elif yes_pressed == 0:
                            playChannel = True
                        else:
                            return
                    else:
                        yes_pressed=utils.dialog.yesno('[COLOR ffff7e14][B]IVUE REMINDER[/B][/COLOR]', 'Would you like to set a reminder for [COLOR ffff7e14]'+program.title+'[/COLOR]  '+formatTime(program.startDate),nolabel='Play',yeslabel='Set')

                        if yes_pressed == 1:
                            xbmc.executebuiltin('Notification(%s, added to planner, %s)' % (program.title, ICON))
                            self.notification.addNotification(program)
                            if not xbmc.Player().isPlaying():
                                self.onRedrawEPG(self.channelIdx, self.viewStartDate)
                        elif yes_pressed == 0:
                            playChannel = True
                        else:
                            return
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
                self.playChannel(program.channel, stream, program)


    def playByNum(self, num):
        default = int(num) - 58
        validInput = self.database.getChannelList(onlyVisible=True,all=True)
        chanNum = utils.dialog.numeric(0,"Channel Number", str(default))

        if chanNum:
            if int(chanNum) -1 < int(len(validInput)) and int(chanNum) !=0:
                getNum = int(chanNum) -1
                for chan in range(0,1200,8):
                    if int(chanNum ) == chan and chan !=0:
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*7
                        getNum = int(chanNum) -8
                    if int(chanNum ) == (chan +1):
                        self.focusPoint.y = self.epgView.top
                        getNum = int(chanNum) -1
                    elif int(chanNum ) == (chan +2):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*1
                        getNum = int(chanNum) -2
                    elif int(chanNum) == (chan +3):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*2
                        getNum = int(chanNum) -3
                    elif int(chanNum) == (chan +4):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*3
                        getNum = int(chanNum) -4
                    elif int(chanNum) == (chan +5):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*4
                        getNum = int(chanNum) -5
                    elif int(chanNum) == (chan +6):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*5
                        getNum = int(chanNum) -6
                    elif int(chanNum) == (chan +7):
                        self.focusPoint.y = self.epgView.top + self.epgView.cellHeight*6
                        getNum = int(chanNum) -7

                self.onRedrawEPG(getNum, self.viewStartDate)
                try:
                    controlInFocus = self.getFocus()
                except:
                    controlInFocus = None
                program = self._getProgramFromControl(controlInFocus)
                if program is not None:
                    self.play(program, demand=False)
            else:
                xbmc.executebuiltin('Notification([B]%s[/B], invalid channel, %s)' % (chanNum,ICON))


    def playByNumOSD(self, num):
        default = int(num) - 58
        validInput = self.database.getChannelList(onlyVisible=True,all=True)
        chanNum = utils.dialog.numeric(0,"Channel Number", str(default))

        if chanNum:
            if int(chanNum) -1 < int(len(validInput)) and int(chanNum) !=0:
                self.osdChannel = self.database.getChannel(int(chanNum) -1)
                self.osdProgram = self.database.getCurrentProgram(self.osdChannel)
                self._showOsd()
                self.osdActive = True

                if self.osdProgram is not None:
                    self.play(self.osdProgram, demand=False)
            else:
                xbmc.executebuiltin('Notification([B]%s[/B], invalid channel, %s)' % (chanNum,ICON))


    def _showContextMenu(self, program):
        self.set_playing()
        self._hideControl(self.C_MAIN_MOUSE_CONTROLS)
        d = PopupMenu(self.database, program,
                      not program.notificationScheduled)
        d.doModal()
        buttonClicked = d.buttonClicked
        action = d.action
        del d

        if action == KEY_NAV_BACK:
            self.focus_lastchan()

        elif buttonClicked == 30011:
            xbmc.executebuiltin('RunAddon(plugin.video.iplayerwww)')

        elif buttonClicked == 30012:
            xbmc.executebuiltin('RunAddon(plugin.video.viwx)')

        elif buttonClicked == 30013:
            xbmc.executebuiltin('RunAddon(plugin.video.catchuptvandmore)')



    def set_removeReminders(self, program):
        title = 'REMINDER SET'
        title2 = 'REMINDER REMOVED'
        if program.notificationScheduled:
            xbmc.executebuiltin('Notification(%s, removed from planner, %s)' % (program.title, ICON))
            self.notification.removeNotification(program)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return program
        else:
            xbmc.executebuiltin('Notification(%s, added to planner, %s)' % (program.title, ICON))
            self.notification.addNotification(program)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            return program
                        

    def _skinexitMenu(self, program):
        d = ExitDialog()
        d.doModal()
        action = d.action
        buttonClicked = d.buttonClicked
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
        for x in range(0, 1):
           Day = today + datetime.timedelta(days=x)
           now = Day.strftime(" %d %B ")
        for x in range(0, 2):
           Day = today + datetime.timedelta(days=x)
           one = Day.strftime("Tomorrow %d %B %Y")
        for x in range(0, 3):
           Day = today + datetime.timedelta(days=x)
           two = Day.strftime("%A %d %B %Y")

        resp = utils.dialog.select('[COLOR fffea800]iVue Schedule[/COLOR]', ['Today (%s)' % (now), '%s' % (one), '%s' % (two)])
        if resp <0:
            self._skinexitMenu(program)            

        if resp == 0:
            ADDON.setSetting('day','0')
            self._showHourMenu('Today %s' % (now), program) 
        if resp == 1:
            ADDON.setSetting('day','1')
            self._showHourMenu(one, program)
        if resp == 2:
            ADDON.setSetting('day','2')
            self._showHourMenu(two, program)

    def _showHourMenu(self, title, program):
        Times = []
        today = datetime.datetime.today().strftime(" %d %B ")
        for i in range(00, 24):
            if title == 'Today %s' %(today):
                now = int(time.strftime("%H")) + 2
                if i>now: 
                    if i<10:
                        conv = str('0%s:00') % (i)
                        Times.append(conv)
                    if i>10:
                        conv = str('%s:00') % (i)
                        Times.append(conv)  
            else:              
                if i<10:
                    conv = str('0%s:00') % (i)
                    Times.append(conv)
                if i>10:
                    conv = str('%s:00') % (i)
                    Times.append(conv)

        resp = utils.dialog.select('[COLOR fffea800]%s[/COLOR]' % title, Times) 
        now = datetime.datetime.now()
        if resp <0:
            self._showSchMenu(program)
        else:
            selected = Times[resp]
            selected = re.sub(r':00', '', selected)
            self.viewStartDate = now.replace(hour=int(selected), minute=0, second=0, microsecond=0) + datetime.timedelta(days=int(ADDON.getSetting('day')))
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)

    def _showToolsMenu(self, program):

        if xbmc.getCondVisibility('system.platform.android'):
            from resources import xbmccodecs

            resp = utils.dialog.select('[COLOR fffea800]iVue Tools[/COLOR]', ['iVue Creator', 'View Kodi Log', 'Purge Database', 'Soft Reset', 'Hard Reset', xbmccodecs.media, xbmccodecs.surfacemedia]) 
        else:
            resp = utils.dialog.select('[COLOR fffea800]iVue Tools[/COLOR]', ['iVue Creator', 'View Kodi Log', 'Purge Database', 'Soft Reset', 'Hard Reset'])

        if resp <0:
            self._skinexitMenu(program)            
        if resp == 0:
            xbmc.executebuiltin('RunAddon(plugin.video.IVUEcreator)')        
        if resp == 1:
            utils.Log_Viewer()  
        if resp == 2:
            self.close()
            utils.purgeDB()
        if resp == 3:
            self.close()
            utils.SoftReset()
        if resp == 4:
            self.close()
            utils.HardReset()
        if resp == 5:
            xbmccodecs.setCodec()
            self.close()
        if resp == 6:
            xbmccodecs.setSurfaceCodec()
            self.close()

    def _showCatMenu(self, cats=None):
    	
        if cats == 'Programme':
            self.categories = self.database.programCategoriesOptions() 
        else:
            self.categories = grabber.currentcategories() 
    
        
        d = CatMenu(self.database, self.category, self.categories, cats)
        d.doModal()
        buttonClicked = d.buttonClicked
        
        if cats == 'Programme':
            if buttonClicked == 7004:
                pcat = d.category
                del d
                self.searchProg(categories=pcat)
                
        else:
            self.category = d.category
            ADDON.setSetting('category',self.category)        
            self.setControlLabel(self.C_MAIN_CAT_LABEL, '%s' % self.category)
            self.database.setCategory(self.category)
            self.categories = d.categories
            del d

            if buttonClicked == 7004:
                control = self.getControl(self.C_MAIN_EPG_VIEW_MARKER)
            
                if control:
                    (left, top) = control.getPosition()
                    self.focusPoint.y = top
                else:
                    self.focusPoint.y = 0
                self.onRedrawEPG(0, self.viewStartDate)
        	
            else:
                control = self.getControl(self.C_MAIN_EPG_VIEW_MARKER)
            
                if control:
                    (left, top) = control.getPosition()
                    self.focusPoint.y = top
                else:
                    self.focusPoint.y = 0
                self.onRedrawEPG(0, self.viewStartDate)


    def searchOptions(self):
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
        actions = ["New Search", "Remove Search"] + searches
        action = utils.dialog.select("Program Search: %s" % title, actions)
        if action == -1:
            return
        elif action == 0:
            pass
        elif action == 1:
            which = utils.dialog.select("Remove Search",searches)
            if which == -1:
                return
            else:
                del searches[which]
                f = utils.xbmcvfs.File(file_name,"wb")
                f.write('\n'.join(searches))
                f.close()
                return
        else:
            title = searches[action-2]
            if title:
                return title
        search = utils.dialog.input("Program Search",title)
        if not search:
            return
        searches = list(set([search] + searches))
        f = utils.xbmcvfs.File(file_name,"wb")
        f.write('\n'.join(searches))
        f.close()
        return search

    def searchProg(self, search=False, categories=False, reminders=False):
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
            
        d = ProgramListDialog(title, r, programList, True)
        d.doModal()
        index = d.index
        action = d.action
        buttonClicked = d.buttonClicked
        
        if buttonClicked == 1003:
            self.searchProg(search=True)
            
        elif buttonClicked == 1004:
            self.close()
            
        elif buttonClicked == 1006:
            yes=utils.dialog.yesno("iVue Planner", 'You are about to delete all saved programs Are you sure?', nolabel='No', yeslabel='Yes');
            if yes:	
                self.database.clearAllNotifications()
                self.onRedrawEPG(self.channelIdx, self.viewStartDate)
                utils.dialog.ok("Planner Cleared", 'Your planner has been wiped Clean')
            else: 
                self.searchProg(reminders=True)
            
        elif buttonClicked == 1009:
            self._showCatMenu(cats='Programme')

            
        elif action == CUSTOM_CATS:
            self._showCatMenu(cats='Channels')
            
        elif action == CUSTOM_PCATS:
            self._showCatMenu(cats='Programme')
            
        elif action == CUSTOM_SEARCH:
            self.searchProg(search=True)
            
        elif action == CUSTOM_IPLAYER:
            xbmc.executebuiltin('RunAddon(plugin.video.iplayerwww)')
            
        elif buttonClicked == CUSTOM_ITV:
            xbmc.executebuiltin('RunAddon(plugin.video.viwx)')
            
        elif action == CUSTOM_CATCHUP:
            xbmc.executebuiltin('RunAddon(plugin.video.catchuptvandmore)')
            
        elif action == KEY_CONTEXT_MENU:
            if index > -1:
                self.set_removeReminders(programList[index])
                if search:
                    self.searchProg(search=search)
                elif categories:
                    self.searchProg(categories=categories)
                elif reminders:
                    self.searchProg(reminders=True)
        else:
            if index > -1:
                self.play(programList[index])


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
            self.setControlLabel(self.C_MAIN_TIME, '')
        
        if program.description:
            description = program.description.replace('&amp;','&')
        else:
            description = 'Sorry there is no program information available at the moment'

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
           
           
        if program.imageSmall is not None:
            if not program.imageSmall == '':
                self.setControlImage(self.C_MAIN_IMAGE, program.imageSmall)
            else:
                self.setControlImage(self.C_MAIN_IMAGE, 'tvguide-logo-epg.png')
        else:
            self.setControlImage(self.C_MAIN_IMAGE, 'tvguide-logo-epg.png')


        if not self.osdEnabled and self.player.isPlaying():
            self.player.stop()

    def _left(self, currentFocus):
        control = self._findControlOnLeft(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control is None:
            self.viewStartDate -= datetime.timedelta(hours=2)
            self.focusPoint.x = self.epgView.right
            self.onRedrawEPG(self.channelIdx, self.viewStartDate, focusFunction=self._findControlOnLeft)

    def _right(self, currentFocus):
        control = self._findControlOnRight(currentFocus)
        if control != None:
            self.setFocus(control)
        elif control == None:
            self.viewStartDate += datetime.timedelta(hours=2)
            self.focusPoint.x = self.epgView.left
            self.onRedrawEPG(self.channelIdx, self.viewStartDate, focusFunction=self._findControlOnRight)

    def _up(self, currentFocus):
        currentFocus.x = self.focusPoint.x
        control = self._findControlAbove(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control is None:
            self.focusPoint.y = self.epgView.bottom
            self.onRedrawEPG(self.channelIdx - CHANNELS_PER_PAGE,
                             self.viewStartDate,
                             focusFunction=self._findControlAbove)

    def _down(self, currentFocus):
        currentFocus.x = self.focusPoint.x
        control = self._findControlBelow(currentFocus)
        if control is not None:
            self.setFocus(control)
        elif control is None:
            self.focusPoint.y = self.epgView.top
            self.onRedrawEPG(self.channelIdx + CHANNELS_PER_PAGE,
                             self.viewStartDate,
                             focusFunction=self._findControlBelow)

    def _nextDay(self):
        self.viewStartDate += datetime.timedelta(days=1)
        self.onRedrawEPG(self.channelIdx, self.viewStartDate)

    def _previousDay(self):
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
        self.playChannel(channel, program)

    def _channelDown(self):
        channel = self.database.getPreviousChannel(self.currentChannel)
        program = self.database.getCurrentProgram(channel)
        self.playChannel(channel, program)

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
        if self.osdProgram is not None:

            if self.osdProgram.startDate or self.osdProgram.endDate:
                self.setControlLabel(self.C_MAIN_OSD_TIME, '[B]%s - %s[/B]' % (
                    formatTime(self.osdProgram.startDate), formatTime(self.osdProgram.endDate)))
                    
                if self.osdProgram.endDate - (datetime.datetime.now() - self.osdProgram.startDate) > self.osdProgram.startDate and self.osdProgram.startDate < datetime.datetime.now() :

                    self.setControlLabel(self.C_MAIN_OSD_DURATION, format_remaining_time(self.osdProgram.endDate))
                    if progresspercent:
                        progress = utils.percent(self.osdProgram.startDate,self.osdProgram.endDate)
                        progresspercent.setPercent(progress)
                        
                        
                elif self.osdProgram.endDate < datetime.datetime.now() :
                    if progresspercent:
                        progresspercent.setPercent(100)
                    self.setControlLabel(self.C_MAIN_OSD_DURATION, 'Finished')

                
                else:
                    
                    progresspercent.setPercent(0)
                    self.setControlLabel(self.C_MAIN_OSD_DURATION, '  ')

            else:
                self.setControlLabel(self.C_MAIN_OSD_TIME, '')
            if datecode:
                self.setControlLabel(self.C_MAIN_OSD_DATE, utils.formatDate(self.osdProgram.startDate, True, False))
            self.setControlLabel(self.C_MAIN_OSD_TITLE, '[B]%s[/B]' % self.osdProgram.title.replace(' (?)', '').replace('&amp;','&'))
            self.setControlText(self.C_MAIN_OSD_DESCRIPTION, self.osdProgram.description.replace('&amp;','&'))
            self.setControlLabel(self.C_MAIN_OSD_CHANNEL_TITLE, '[B]%s[/B]' %self.osdChannel.title)
            if self.osdProgram.channel.logo is not None:
                self.setControlImage(self.C_MAIN_OSD_CHANNEL_LOGO, self.osdProgram.channel.logo)
            else:
                self.setControlImage(self.C_MAIN_OSD_CHANNEL_LOGO, '')


            try:
                if self.osdProgram.imageSmall is not None:
                    if not self.osdProgram.imageSmall == '':
                        self.setControlImage(self.C_MAIN_OSD_PROGIMAGE, self.osdProgram.imageSmall)
                    else:
                        self.setControlImage(self.C_MAIN_OSD_PROGIMAGE, 'tvguide-logo-epg.png')
                else:
                    self.setControlImage(self.C_MAIN_OSD_PROGIMAGE, 'tvguide-logo-epg.png')
            except:
                pass
            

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
        self.mode = MODE_EPG
        self._showControl(self.C_MAIN_EPG)
        self.updateTimebar(scheduleTimer=False)

        # show Loading screen

        self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                             strings(CALCULATING_REMAINING_TIME))
        self._showControl(self.C_MAIN_LOADING)
        self.setFocusId(self.C_MAIN_LOADING_CANCEL)

        # remove existing controls

        self._clearEpg()
        
        try:
            self.channelIdx, channels, programs = self.database.getEPGView(channelStart, startTime, self.onSourceProgressUpdate, clearExistingProgramList=False, category=self.category)
        except src.SourceException:
            self.onEPGLoadError()
            return
        self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                             'clear')
        channelsWithoutPrograms = list(channels)
        # date and time row
        self.setControlLabel(self.C_MAIN_DATE, utils.formatDate(self.viewStartDate, False, False))
        self.setControlLabel(self.C_MAIN_DATE_LONG, utils.formatDate(self.viewStartDate, True, False))
        for col in range(1, 5):
            self.setControlLabel(4000 + col, formatTime(startTime))
            try:
                timeFormat = formatTime(startTime).replace(':','')
                try:
                    timesplit = timeFormat.split(' ')[1]
                except:
                    timesplit = timeFormat
                if 'PM' in timesplit:
                    timeOld = timeFormat.replace(' PM','').replace('1200','0000').replace('1230','0030')
                    timeFormat = int(timeOld)
                    timeFormat += 1200
                else:
                    if 'AM' in timesplit:
                        timeFormat = timeFormat.replace(' AM','').replace('1200','0000').replace('1230','0030')
                self.setControlImage(40000 + col, translatePath(os.path.join(HOME, 'resources', 'skins', SKIN, 'media', 'times', str(timeFormat)+'.png')))
            except:
                pass
            startTime += HALF_HOUR

        if programs is None:
            self.onEPGLoadError()
            return

        showLogo = ADDON.getSetting('logos.enabled') == 'true'
        for idx in range(0, CHANNELS_PER_PAGE):
            if idx >= len(channels):
                self.setControlImage(4110 + idx, ' ')
                self.setControlLabel(4010 + idx, ' ')
                self.setControlLabel(40100 + idx, ' ')
            else:
                channelStart += 1
                channel = channels[idx]

                try:
                    chanList = self.database.getChannelList()
                    chanidx = chanList.index(channel)
                    chanidx += 1
                except:
                    chanidx = ''



                if ADDON.getSetting('channel.num')=='true' and chanidx !='':
                    self.setControlLabel(4010 + idx, str(channel.title))
                    try:
                        chanNum = self.getControl(40100 + idx)
                        if self.getControl(40100 + idx).isVisible():
                            self.setControlLabel(40100 + idx, str(chanidx))
                            self.setControlLabel(4010 + idx, str(channel.title))
                        else:
                            self.setControlLabel(4010 + idx, '%s. %s' % (chanidx, channel.title))
                    except:
                        self.setControlLabel(4010 + idx, '%s. %s' % (chanidx,channel.title))
                else:
                    self.setControlLabel(4010 + idx, channel.title)

                if channel.logo is not None and showLogo == True:
                    self.setControlImage(4110 + idx, channel.logo)
                else:
                    self.setControlImage(4110 + idx, ' ')


        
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

                if cellWidth < 25:
                    title = ''
                else:
                    title = program.title.replace(' (?)', '').replace('&amp;','&')

                control = xbmcgui.ControlButton(
                    int(cellStart),
                    int(self.epgView.top + self.epgView.cellHeight * idx),
                    int(cellWidth) - 3,
                    int(self.epgView.cellHeight) - 2,
                    title,
                    font=programme_font,
                    noFocusTexture=noFocusTexture,
                    focusTexture=focusTexture
                )

                self.controlAndProgramList.append(ControlAndProgram(control, program))

        for channel in channelsWithoutPrograms:
            idx = channels.index(channel)

            control = xbmcgui.ControlButton(
                int(self.epgView.left),
                int(self.epgView.top + self.epgView.cellHeight * idx),
                int((self.epgView.right - self.epgView.left)) - 3,
                int(self.epgView.cellHeight) - 2,
                strings(NO_PROGRAM_INFO),
                font=programme_font,
                noFocusTexture='tvguide-program-grey.png',
                focusTexture='tvguide-program-grey-focus.png'
            )

            program = src.Program(channel,
                                  strings(NO_PROGRAM_INFO), None,
                                  None, None, None)
            self.controlAndProgramList.append(ControlAndProgram(control,
                    program))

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
        try:
            self.removeControls(controls)
        except RuntimeError:
            for elem in self.controlAndProgramList:
                try:
                    self.removeControl(elem.control)
                except RuntimeError:
                    pass  # happens if we try to remove a control that doesn't exist
        del self.controlAndProgramList[:]

    def onEPGLoadError(self):
        self.redrawingEPG = False
        self._hideControl(self.C_MAIN_LOADING)
        utils.dialog.ok(strings(LOAD_ERROR_TITLE), strings(LOAD_ERROR_LINE1)+', '+strings(LOAD_ERROR_LINE2))
        self.close()

    def onSourceNotConfigured(self):
        self.redrawingEPG = False
        self._hideControl(self.C_MAIN_LOADING)
        utils.dialog.ok(strings(LOAD_ERROR_TITLE), strings(LOAD_ERROR_LINE1)+', '+strings(CONFIGURATION_ERROR_LINE2))
        self.close()

    def isSourceInitializationCancelled(self):
        return xbmc.Monitor().abortRequested() or self.isClosing

    def onSourceInitialized(self, success):
        if success:
            self.notification = Notification(self.database,
                    ADDON.getAddonInfo('path'))
            self.onRedrawEPG(0, self.viewStartDate)
        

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
                        strings(CALCULATING_REMAINING_TIME))
            else:
                delta = datetime.datetime.now() - self.progressStartTime
                secondsLeft = int(delta.seconds) \
                    / float(percentageComplete) * (100.0
                        - percentageComplete)
                if secondsLeft > 30:
                    secondsLeft -= secondsLeft % 10
                self.setControlLabel(self.C_MAIN_LOADING_TIME_LEFT,
                        strings(TIME_LEFT) % secondsLeft)

        return not xbmc.Monitor().abortRequested() and not self.isClosing

    def focus_lastchan(self):
        f = open(self.lastchan_file, 'r')
        chan_data = {}
        data = f.read()
        if len(data) > 0:
            try:chan_data = json.loads(data)
            except: chan_data = []
        f.close()

        if 'idx' in chan_data:
            self.channelIdx = chan_data['idx']

        if 'posy' in chan_data:
            self.focusPoint.y = chan_data['posy']

        self.viewStartDate = datetime.datetime.now()
        self.viewStartDate -= \
            datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                               seconds=self.viewStartDate.second)
        self.onRedrawEPG(self.channelIdx, self.viewStartDate)
        self.updateTimebar(scheduleTimer=True)

    def set_playing(self):
        f = open(self.lastchan_file, 'w+')
        chan = {'posy': self.focusPoint.y, 'idx': self.channelIdx}
        f.write(json.dumps(chan))
        f.close()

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

            if point.x < x and point.y == y:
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
        if control and label:
            control.setLabel(label)

    def setControlText(self, controlId, text):
        control = self.getControl(controlId)
        if control:
            control.setText(text)

    def updateTimebar(self, scheduleTimer=True):

        # move timebar to current time

        timeDelta = datetime.datetime.today() - self.viewStartDate
        control = self.getControl(self.C_MAIN_TIMEBAR)
        if control:
            (x, y) = control.getPosition()
            try:

                # Sometimes raises:
                # exceptions.RuntimeError: Unknown exception thrown from the call "setVisible"

                control.setVisible(timeDelta.days == 0)
            except:
                pass
            control.setPosition(int(self._secondsToXposition(timeDelta.seconds)),
                                y)

        if not self.player.isPlaying() and timeDelta.seconds > 1800 and timeDelta.seconds < 7200:
            self.viewStartDate = datetime.datetime.today()
            self.viewStartDate -= \
                datetime.timedelta(minutes=self.viewStartDate.minute % 30,
                                   seconds=self.viewStartDate.second)
            self.onRedrawEPG(self.channelIdx, self.viewStartDate)
            self.updateTimebar(scheduleTimer=True)

        elif scheduleTimer and not xbmc.Monitor().abortRequested() \
            and not self.isClosing:
            threading.Timer(1, self.updateTimebar).start()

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
       
        if action.getId() in [ACTION_PARENT_DIR, KEY_NAV_BACK, KEY_ESC]: 	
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
        ):

        return super(ProgramListDialog, cls).__new__(cls,
                'script-tvguide-programlist.xml',
                HOME, SKIN)

    def __init__(
        self,
        title,
        header,
        program,
        sort_time=False,
        ):

        super(ProgramListDialog, self).__init__()
        self.title = title
        self.program = program
        self.header = header
        self.index = -1
        self.action = None
        self.buttonClicked = None
        self.sort_time = sort_time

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

        items = list()
        index = 0
        item = xbmcgui.ListItem()

        for program in self.program:

            label = program.title.replace(' (?)', '')
            se_label = ""

            label = label + se_label
            name = ""
            icon = program.channel.logo
            item = xbmcgui.ListItem(label, name)
            item.setArt({'icon': icon})

            item.setProperty('index', str(index))
            index = index + 1

            item.setProperty('Categories', program.categories)
            item.setProperty('Plot', program.description)
            item.setProperty('startDate', str(time.mktime(program.startDate.timetuple())))
            item.setProperty('Header', self.header)

            start = program.startDate
            end = program.endDate
            duration = end - start
            now = datetime.datetime.now()

            if now > start:
                when = datetime.timedelta(-1)
                elapsed = now - start
            else:
                when = start - now
                elapsed = datetime.timedelta(0)
                
            day = utils.formatDate(start, True, False)
            start_str = start.strftime("%H:%M")
                
            
            time_range = "%s - %s" % (formatTime(start), formatTime(end))
            #item.setProperty('StartTime', time_range)
            #item.setProperty('Day', day)

            if start <= now < end:
                # Live: "14:30 - 15:00 - 21 mins left"
                item.setProperty('DescDay', ' %s' % (format_remaining_time(end)))
                item.setProperty('When', time_range)
            elif end <= now:
                # Ended: "13:00 - 14:30 - Ended"
                item.setProperty('DescDay', ' Finished')
                item.setProperty('When', day)
            else:
                # Upcoming: "Today 06 December - 17:15 - 18:15" / "Tomorrow 07 December - ..." / "Tuesday 08 December - ..."
                item.setProperty('When', day)            
                item.setProperty('DescDay',  '%s' % (time_range))
                
            item.setProperty('StartTime',start_str)
            item.setProperty('Day', day)

            duration_str = "%d mins" % (duration.seconds / 60)
            item.setProperty('Duration', duration_str)

            if elapsed.seconds > 0:
                progress = 100.0 * float(timedelta_total_seconds(elapsed)) / float(duration.seconds+0.001)
                progress = str(int(progress))
            else:
                progress = "0"

            if progress and (int(progress) < 100):
                item.setProperty('Completed', progress)

            if program.notificationScheduled:
                item.setProperty('Remind', 'search_planner.png')

                #
            if program.imageSmall is not None:
                if not program.imageSmall == '':
                    program_image = program.imageSmall
                else:
                    program_image = 'tvguide-logo-epg.png'
            else:
                program_image = 'tvguide-logo-epg.png'

            item.setProperty('ProgramImage', program_image)
            items.append(item)

        if self.sort_time == True:
            items = sorted(items, key=lambda x: x.getProperty('startDate'))

        listControl = self.getControl(1002)
        listControl.addItems(items)

        if not self.program:
            item.setProperty('Plot', 'NO PROGRAMS FOUND')
            items.append(item)
            listControl.addItems(items)

        self.setFocusId(1002)

    def onAction(self, action):
        if action.getId() in [KEY_CONTEXT_MENU]:
            listControl = self.getControl(1002)
            self.id = self.getFocusId(1002)
            item = listControl.getSelectedItem()
            if item:
                self.index = int(item.getProperty('index'))
            else:
                self.index = -1

            self.close()
            self.action = KEY_CONTEXT_MENU

        elif action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK]:
            self.index = -1
            self.close()   
            
        elif action.getId() in [CUSTOM_CATS,CUSTOM_PCATS,CUSTOM_SEARCH,CUSTOM_IPLAYER,CUSTOM_ITV,CUSTOM_CATCHUP]:
            self.index = -1
            self.close()   
            self.action = action.getId()

    def onClick(self, controlId):
        if controlId == 1002:
            listControl = self.getControl(1002)
            self.id = self.getFocusId(1002)
            item = listControl.getSelectedItem()
            if item:
                self.index = int(item.getProperty('index'))
            else:
                self.index = -1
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
        if action.getId() in [ACTION_PARENT_DIR, ACTION_PREVIOUS_MENU, KEY_NAV_BACK]:
            self.close()

    def onClick(self, controlId):
        self.buttonClicked = controlId
        self.close()        

    def onFocus(self, controlId):
        pass


