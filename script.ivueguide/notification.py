# -*- coding: utf-8 -*-
#
#      Copyright (C) 2012 Tommy Winther
#      http://tommy.winther.nu
#
#      Modified for FTV Guide (09/2014 onwards)
#      by Thomas Geppert [bluezed] - bluezed.apps@gmail.com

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
import os
import xbmc
import xbmcgui
import xbmcaddon
import source as src
import ivue_dialog

from utils import local_strings as strings

ADDONID = 'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)
HOME = ADDON.getAddonInfo('path')


class Notification(object):
    def __init__(self, database, addonPath):
        """
        @param database: source.Database
        """
        self.database = database
        self.addonPath = addonPath
        self.icon = os.path.join(self.addonPath, 'icon.png')

    def createAlarmClockName(self, programTitle, startTime):
        return 'tvguide-%s-%s' % (programTitle, startTime)

    def scheduleNotifications(self):
        xbmc.log("[script.ivueguide] Scheduling notifications")
        for channelId, channelTitle, programTitle, startTime in self.database.getNotifications():
            self._scheduleNotification(channelId, channelTitle, programTitle, startTime)

    def _scheduleNotification(self, channelId, channelTitle, programTitle, startTime):
        t = startTime - datetime.datetime.now()
        timeToNotification = ((t.days * 86400) + t.seconds) / 60
        if timeToNotification < 0:
            return

        name = self.createAlarmClockName(programTitle, startTime)

        # Alarm 1: 5-minute warning toast (now uses ivue_dialog.py instead of Kodi's built-in Notification)
        if timeToNotification >= 5:
            description = strings(30200, channelTitle)
            notify_path = os.path.join(HOME, 'ivue_dialog.py')
            notify_args = '%s,%s,%s' % (
                programTitle.replace(',', ' '),
                description.replace(',', ' '),
                self.icon
            )
            xbmc.executebuiltin(
                'AlarmClock(%s-5mins,RunScript(%s,%s),%d,True)' %
                (name, notify_path, notify_args, timeToNotification - 5)
            )

        # Alarm 2: "Starting now" Yes/No prompt (unchanged — runs plannerplay.py)
        path = os.path.join(HOME, 'plannerplay.py')
        description = strings(30201, channelTitle)

        value  =       programTitle
        value += ',' + str(channelTitle)
        value += ',' + str(channelId)
        value += ',' + description

        xbmc.executebuiltin('AlarmClock(%s-now,RunScript(%s,%s),%d,True)' %
                            (name, path, value, timeToNotification))


    def _unscheduleNotification(self, programTitle, startTime):
        name = self.createAlarmClockName(programTitle, startTime)
        xbmc.executebuiltin('CancelAlarm(%s-5mins,True)' % name)
        xbmc.executebuiltin('CancelAlarm(%s-now,True)' % name)

    def addNotification(self, program):
        self.database.addNotification(program)
        self._scheduleNotification(program.channel.id, program.channel.title, program.title, program.startDate)

    def removeNotification(self, program):
        self.database.removeNotification(program)
        self._unscheduleNotification(program.title, program.startDate)


if __name__ == '__main__':
    database = src.Database()

    def onNotificationsCleared():
        ivue_dialog.ok(strings(30108), strings(30105))

    def onInitialized(success):
        if success:
            database.clearAllNotifications()
            database.close(onNotificationsCleared)
        else:
            database.close()

    database.initialize(onInitialized)
