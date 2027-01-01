    # -*- coding: utf-8 -*-
#
#      Copyright (C) 2013 Tommy Winther
#      http://tommy.winther.nu
#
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

import os
import threading
import datetime
import calendar
import time
from xml.etree import ElementTree
import re
import sys
import grabber
import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import sqlite3
import utils
import ivue_dialog
from utils import local_strings as strings


ADDONID = 'script.ivueguide'
ADDON = xbmcaddon.Addon(ADDONID)
SETTINGS_TO_CHECK = ['source', 'xmltv.type', 'xmltv.file', 'xmltv.url', 'sub.xmltv.url', 'xmltv.logo.folder']
translatePath = xbmcvfs.translatePath
path_to_settings = translatePath('special://profile/addon_data/'+ADDONID)


PY2 = sys.version_info[0] == 2
PY3 = sys.version_info[0] == 3

RE_SEASON_EPISODE_TEXT = re.compile(r"Season\s(\d+).*?Episode\s+(\d+).*", re.I | re.U)
RE_SXXEXX = re.compile(r"S([0-9]+)E([0-9]+)", re.I | re.U)
RE_PREFIX_CLEAN = re.compile(r'^(?:UK|USA/CA|USA|CA|INT|ENT|NZ|AU)\s*:\s*')

class Channel(object):
    def __init__(self, id, title, logo=None, streamUrl=None, visible=True, weight=-1):
        self.id = id
        self.title = title
        self.logo = logo
        self.streamUrl = streamUrl
        self.visible = visible
        self.weight = weight

    def isPlayable(self):
        return hasattr(self, 'streamUrl') and self.streamUrl

    def __eq__(self, other):
        return self.id == other.id

    def __repr__(self):
        return 'Channel(id=%s, title=%s, logo=%s, streamUrl=%s)' \
               % (self.id, self.title, self.logo, self.streamUrl)


class Program(object):
    def __init__(self, channel, title, startDate, endDate, description, categories, imageLarge=None, imageSmall=None,
                 notificationScheduled=None, season=None, episode=None, is_movie=None, date=None, language="en"):
        """

        @param channel:
        @type channel: source.Channel
        @param title:
        @param startDate:
        @param endDate:
        @param description:
        @param imageLarge:
        @param imageSmall:
        """
        self.channel = channel
        self.title = title
        self.startDate = startDate
        self.endDate = endDate
        self.description = description
        self.categories = categories
        self.imageLarge = imageLarge
        self.imageSmall = imageSmall
        self.notificationScheduled = notificationScheduled
        self.season = season
        self.episode = episode
        self.is_movie = is_movie
        self.date = date
        self.language = language

    def __repr__(self):
        return 'Program(channel=%s, title=%s, startDate=%s, endDate=%s, description=%s, categories=%s, imageLarge=%s, ' \
               'imageSmall=%s, episode=%s, season=%s, is_movie=%s, date=%s)' % (self.channel, self.title, self.startDate,
                                                                       self.endDate, self.description, self.categories, self.imageLarge,
                                                                       self.imageSmall, self.season, self.episode,
                                                                       self.is_movie, self.date)


class SourceException(Exception):
    pass


class SourceUpdateCanceledException(SourceException):
    pass


class SourceNotConfiguredException(SourceException):
    pass


class DatabaseSchemaException(sqlite3.DatabaseError):
    pass


class Database(object):
    SOURCE_DB = 'master.db'
    CHANNELS_PER_PAGE = 8

    def __init__(self):
        self.conn = None
        self.eventQueue = list()
        self.event = threading.Event()
        self.eventResults = dict()
        self._closing = False
        self._monitor = xbmc.Monitor()

        self.source = instantiateSource()

        self.updateInProgress = False
        self.updateFailed = False
        self.alreadyTriedUnlinking = False
        self.channelList = list()
        self._globalChannelList = None
        self.category = "All Channels"
        self.osdcategory = None

        profilePath = translatePath(ADDON.getAddonInfo('profile'))
        if not os.path.exists(profilePath):
            os.makedirs(profilePath)
        self.databasePath = os.path.join(profilePath, Database.SOURCE_DB)

        self.thread = threading.Thread(name='Database Event Loop', target=self.eventLoop, daemon=True)
        self.thread.start()

    def setCategory(self, category):
        self.category = category
        self.channelList = None

    def getCategory(self):
        return self.category

    def eventLoop(self):
        while not self._closing and not self._monitor.abortRequested():
            if not self.eventQueue:
                self.event.wait(0.25)
            self.event.clear()

            while self.eventQueue:
                event = self.eventQueue.pop(0)
                command = event[0]
                callback = event[1]
                done_evt = event[2]
                args = event[3:]

                if self._closing or self._monitor.abortRequested():
                    if command == self._close:
                        self._close()
                        if callback:
                            callback()
                    if done_evt is not None:
                        done_evt.set()
                    continue

                try:
                    result = command(*args)
                    if done_evt is not None:
                        event.append(result)
                        done_evt.set()
                    else:
                        self.eventResults[command.__name__] = result

                    if callback:
                        if self._initialize == command:
                            threading.Thread(name='Database callback', target=callback, args=[result], daemon=True).start()
                        else:
                            threading.Thread(name='Database callback', target=callback, daemon=True).start()

                    if self._close == command:
                        del self.eventQueue[:]
                        return

                except Exception as e:
                    xbmc.log('[script.ivueguide] Database eventLoop error: %s' % e, xbmc.LOGERROR)
                    if done_evt is not None:
                        event.append(None)
                        done_evt.set()

        # Ensure DB connection closes cleanly if loop exits due to Kodi abort
        del self.eventQueue[:]
        self._close()

    def _invokeAndBlockForResult(self, method, *args):
        if self._closing or self._monitor.abortRequested():
            return None

        done_evt = threading.Event()
        event = [method, None, done_evt]
        event.extend(args)
        self.eventQueue.append(event)
        self.event.set()

        while not done_evt.is_set():
            if self._closing or self._monitor.abortRequested():
                return None
            done_evt.wait(0.1)

        return event[-1] if len(event) > 3 + len(args) else None

    def initialize(self, callback, cancel_requested_callback=None):
        if self._closing or self._monitor.abortRequested():
            return
        self.eventQueue.append([self._initialize, callback, None, cancel_requested_callback])
        self.event.set()

    def _initialize(self, cancel_requested_callback):
        sqlite3.register_adapter(datetime.datetime, self.adapt_datetime)
        sqlite3.register_converter('timestamp', self.convert_datetime)

        self.alreadyTriedUnlinking = False

        while not self._closing and not self._monitor.abortRequested():
            if cancel_requested_callback is not None and cancel_requested_callback():
                break

            try:
                self.conn = sqlite3.connect(self.databasePath, detect_types=sqlite3.PARSE_DECLTYPES)
                self.conn.execute('PRAGMA foreign_keys = ON')
                self.conn.execute('PRAGMA journal_mode = WAL')
                self.conn.execute('PRAGMA synchronous = NORMAL')
                self.conn.row_factory = sqlite3.Row

                c = self.conn.cursor()
                c.execute('CREATE TABLE IF NOT EXISTS database_lock_check(id TEXT PRIMARY KEY)')
                c.execute('DROP TABLE database_lock_check')
                c.close()
                self._createTables()
                self.settingsChanged = self._wasSettingsChanged(ADDON)
                break

            except sqlite3.OperationalError:
                if cancel_requested_callback is None:
                    xbmc.log('[script.ivueguide] Database is locked, bailing out...', xbmc.LOGDEBUG)
                    break
                else:
                    xbmc.log('[script.ivueguide] Database is locked, retrying...', xbmc.LOGDEBUG)
                    self._monitor.waitForAbort(0.25)

            except sqlite3.DatabaseError:
                self.conn = None
                if self.alreadyTriedUnlinking:
                    xbmc.log('[script.ivueguide] Database is broken and unlink() failed', xbmc.LOGDEBUG)
                    break
                else:
                    try:
                        os.unlink(self.databasePath)
                    except OSError:
                        pass
                    self.alreadyTriedUnlinking = True
                    ivue_dialog.ok(ADDON.getAddonInfo('name'), strings(30157) + ', ' + strings(30158) + ', ' + strings(30159))

        return self.conn is not None

    def close(self, callback=None):
        self._closing = True
        self.eventQueue.append([self._close, None, None])
        self.event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2.0)
        if callback:
            callback()

    def _close(self):
        if self.conn:
            try:
                self.conn.rollback()
            except sqlite3.OperationalError:
                pass
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None


    def _wasSettingsChanged(self, addon):
        settingsChanged = False
        noRows = True
        count = 0

        c = self.conn.cursor()
        c.execute('SELECT * FROM settings')
        for row in c:
            noRows = False
            key = row['key']
            if SETTINGS_TO_CHECK.count(key):
                count += 1
                if row['value'] != addon.getSetting(key):
                    settingsChanged = True

        if count != len(SETTINGS_TO_CHECK):
            settingsChanged = True
        
        if settingsChanged or noRows:
            for key in SETTINGS_TO_CHECK:
                value = addon.getSetting(key)
                c.execute('INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)', [key, value])
                if not c.rowcount:
                    c.execute('UPDATE settings SET value=? WHERE key=?', [value, key])
            self.conn.commit()

        c.close()
        return settingsChanged

    def _isCacheExpired(self, date):
        if self.settingsChanged:
            return True

        # check if channel data is up-to-date in database
        try:
            c = self.conn.cursor()
            c.execute('SELECT channels_updated FROM sources WHERE id=?', [self.source.KEY])
            row = c.fetchone()
            if not row:
                return True
            channelsLastUpdated = row['channels_updated']
            c.close()
        except TypeError:
            return True

        # check if program data is up-to-date in database
        dateStr = date.strftime('%Y-%m-%d')
        c = self.conn.cursor()
        c.execute('SELECT programs_updated FROM updates WHERE source=? AND date=?', [self.source.KEY, dateStr])
        row = c.fetchone()
        if row:
            programsLastUpdated = row['programs_updated']
        else:
            programsLastUpdated = datetime.datetime.fromtimestamp(0)
        c.close()

        return self.source.isUpdated(channelsLastUpdated, programsLastUpdated)


    def updateChannelAndProgramListCaches(self, callback, date=datetime.datetime.now(), progress_callback=None,
                                          clearExistingProgramList=True):
        self.eventQueue.append(
            [self._updateChannelAndProgramListCaches, callback, None, date, progress_callback, clearExistingProgramList])
        self.event.set()

    def _updateChannelAndProgramListCaches(self, date, progress_callback, clearExistingProgramList):
        # todo workaround service.py 'forgets' the adapter and convert set in _initialize.. wtf?!
        sqlite3.register_adapter(datetime.datetime, self.adapt_datetime)
        sqlite3.register_converter('timestamp', self.convert_datetime)

        if isinstance(self.source, XMLTVSource) and not self.source.checkedOnStartup:
            self.source.checkedOnStartup = True
            self.source.didDownload = False
            is_reminder_launch = bool(xbmcgui.Window(10000).getProperty('ivue.reminder.play'))
            if is_reminder_launch and os.path.exists(self.source.xmltvFile):
                xbmc.log('[script.ivueguide] Skipping XMLTV download for instant reminder playback', xbmc.LOGDEBUG)
            else:
                self.source.xmltvFile = self.source.updateLocalFile('freeview.xml', self.source.addon, progress_callback=progress_callback)

        if not self._isCacheExpired(date) and not self.source.needReset:
            return
        else:
            # if the xmltv data needs to be loaded the database
            # should be reset to avoid ghosting!
            self.updateInProgress = True
            c = self.conn.cursor()
            c.execute("DELETE FROM updates")
            c.execute("UPDATE sources SET channels_updated=0")
            self.conn.commit()
            c.close()
            self.source.needReset = False

        self.updateInProgress = True
        self.updateFailed = False
        dateStr = date.strftime('%Y-%m-%d')
        c = self.conn.cursor()
        try:
            xbmc.log('[script.ivueguide] Updating caches...', xbmc.LOGDEBUG)
            if progress_callback:
                progress_callback(0)

            if self.settingsChanged:
                c.execute('DELETE FROM programs WHERE source=?', [self.source.KEY])
                c.execute("DELETE FROM updates WHERE source=?", [self.source.KEY])
            self.settingsChanged = False  # only want to update once due to changed settings

            if clearExistingProgramList:
                c.execute("DELETE FROM updates WHERE source=?",
                          [self.source.KEY])  # cascades and deletes associated programs records
            else:
                c.execute("DELETE FROM updates WHERE source=? AND date=?",
                          [self.source.KEY, dateStr])  # cascades and deletes associated programs records

            # programs updated
            c.execute("INSERT INTO updates(source, date, programs_updated) VALUES(?, ?, ?)",
                      [self.source.KEY, dateStr, datetime.datetime.now()])
            updatesId = c.lastrowid

            imported = imported_channels = imported_programs = 0
            seen_channel_ids = set()
            program_batch = []
            insert_prog_sql = (
                'INSERT INTO programs(channel, title, start_date, end_date, description, categories, '
                'image_large, image_small, season, episode, is_movie, date, language, source, updates_id) '
                'VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            )

            for item in self.source.getDataFromExternal(date, progress_callback):
                imported += 1

                if isinstance(item, Channel):
                    imported_channels += 1
                    channel = item
                    seen_channel_ids.add(channel.id)
                    c.execute(
                        'INSERT OR IGNORE INTO channels(id, title, logo, stream_url, visible, weight, source) VALUES(?, ?, ?, ?, ?, (CASE ? WHEN -1 THEN (SELECT COALESCE(MAX(weight)+1, 0) FROM channels WHERE source=?) ELSE ? END), ?)',
                        [channel.id, channel.title, channel.logo, channel.streamUrl, channel.visible, channel.weight,
                         self.source.KEY, channel.weight, self.source.KEY])
                    if not c.rowcount:
                        c.execute(
                            'UPDATE channels SET title=?, logo=?, stream_url=?, visible=(CASE ? WHEN -1 THEN visible ELSE ? END), weight=(CASE ? WHEN -1 THEN weight ELSE ? END) WHERE id=? AND source=?',
                            [channel.title, channel.logo, channel.streamUrl, channel.weight, channel.visible,
                             channel.weight, channel.weight, channel.id, self.source.KEY])

                elif isinstance(item, Program):
                    imported_programs += 1
                    program = item
                    if isinstance(program.channel, Channel):
                        channel = program.channel.id
                    else:
                        channel = program.channel

                    program_batch.append((
                        channel, program.title, program.startDate, program.endDate, program.description, program.categories,
                        program.imageLarge, program.imageSmall, program.season, program.episode, program.is_movie,
                        program.date, program.language, self.source.KEY, updatesId
                    ))

                    if len(program_batch) >= 2000:
                        try:
                            c.executemany(insert_prog_sql, program_batch)
                        except sqlite3.InterfaceError:
                            for row in program_batch:
                                try:
                                    c.execute(insert_prog_sql, row)
                                except sqlite3.InterfaceError:
                                    pass
                        program_batch = []
                        self.conn.commit()

            if program_batch:
                try:
                    c.executemany(insert_prog_sql, program_batch)
                except sqlite3.InterfaceError:
                    for row in program_batch:
                        try:
                            c.execute(insert_prog_sql, row)
                        except sqlite3.InterfaceError:
                            pass

            if imported_channels == 0:
                self.updateFailed = True
            else:
                # Channel-only XMLTV is valid when the EPG service is down.
                # Keep the channel list so the guide can display its existing
                # per-channel "no information available" placeholder.
                placeholders = ','.join(['?'] * len(seen_channel_ids))
                c.execute(
                    'DELETE FROM channels WHERE source=? AND id NOT IN (%s) '
                    'AND id NOT IN (SELECT channel FROM notifications '
                    'WHERE source=? AND start_date>=?)' % placeholders,
                    [self.source.KEY] + list(seen_channel_ids)
                    + [self.source.KEY, datetime.datetime.now()]
                )
                self.channelList = None
                self._globalChannelList = None

                # Only prune reminders when fresh programme data was imported.
                # An empty/failed EPG grab must not erase the user's reminders.
                if imported_programs > 0:
                    c.execute(
                        'DELETE FROM notifications WHERE source=? AND start_date<? AND NOT EXISTS ('
                        'SELECT 1 FROM programs p WHERE p.channel = notifications.channel '
                        'AND p.title = notifications.program_title '
                        'AND p.start_date = notifications.start_date '
                        'AND p.source = notifications.source)',
                        [self.source.KEY, datetime.datetime.now()]
                    )

            # channels updated
            c.execute("UPDATE sources SET channels_updated=? WHERE id=?", [datetime.datetime.now(), self.source.KEY])

            self.conn.commit()

        except Exception as e:
            # force source update on next load
            c.execute('UPDATE sources SET channels_updated=? WHERE id=?', [0, self.source.KEY])
            c.execute("DELETE FROM updates WHERE source=?",
                      [self.source.KEY])  # cascades and deletes associated programs records
            self.conn.commit()
            self.updateFailed = True
        finally:
            self.updateInProgress = False
            c.close()

            

    def getEPGView(self, channelStart, date=datetime.datetime.now(), progress_callback=None,
                   clearExistingProgramList=True,category=None):
        result = self._invokeAndBlockForResult(self._getEPGView, channelStart, date, progress_callback,
                                               clearExistingProgramList,category)

        if self.updateFailed:
            raise SourceException('No channels or programs imported')

        return result

    def _getEPGView(self, channelStart, date, progress_callback, clearExistingProgramList,category):
        
        self._updateChannelAndProgramListCaches(date, progress_callback, clearExistingProgramList)
        self.category = category
        if category and category != "All Channels":
            self.catchan = grabber.categoryChannels(self.category)
            
            get = False
        else:
            get = True
        
        channels = self._getChannelList(onlyVisible=True, all=get)
        
        if channelStart < 0:
            if len(channels) > 0:
                channelStart = ((len(channels) - 1) // Database.CHANNELS_PER_PAGE) * Database.CHANNELS_PER_PAGE
            else:
                channelStart = 0
        elif channelStart > len(channels) - 1:
            channelStart = 0
        channelEnd = channelStart + Database.CHANNELS_PER_PAGE
        channelsOnPage = channels[channelStart: channelEnd]

        programs = self._getProgramList(channelsOnPage, date)

        return [channelStart, channelsOnPage, programs]


    def programSearch(self, search):
        return self._invokeAndBlockForResult(self._programSearch, search)

    def _programSearch(self, search):
        programList = []
        now = datetime.datetime.now()
        startTime = now - datetime.timedelta(hours= 3)
        endTime = now + datetime.timedelta(days=7)
        c = self.conn.cursor()
        channelList = self._getChannelList(True, all=True)
        search = "%%%s%%" % search
        for channel in channelList:

            try: c.execute('SELECT p.*, (SELECT 1 FROM notifications n WHERE n.channel=p.channel AND n.program_title=p.title AND n.source=p.source AND n.start_date=p.start_date) AS notification_scheduled FROM programs p WHERE p.channel=? AND p.source=? AND p.start_date>=? AND p.end_date<=? AND (p.title LIKE ?)',
                      [channel.id, self.source.KEY, startTime, endTime, search])
            except: return
            for row in c:
                program = Program(channel, title=row['title'], startDate=row['start_date'], endDate=row['end_date'],
                              description=row['description'], categories=row['categories'],
                              imageLarge=row['image_large'], imageSmall=row['image_small'], notificationScheduled=row['notification_scheduled'])
                programList.append(program)
        c.close()
        return programList
        
    def programCategoriesOptions(self):
        return self._invokeAndBlockForResult(self._programCategoriesOptions)

    def _programCategoriesOptions(self):
        now = datetime.datetime.now()
        startTime = now - datetime.timedelta(days= 7)
        endTime = now + datetime.timedelta(days=7)
        progcats = set()
        c = self.conn.cursor()
        channelList = self._getChannelList(True, all=True)
        for channel in channelList:

            try: c.execute('SELECT p.*, (SELECT 1 FROM notifications n WHERE n.channel=p.channel AND n.program_title=p.title AND n.source=p.source AND n.start_date=p.start_date) AS notification_scheduled FROM programs p WHERE p.channel=? AND p.source=? AND p.start_date>=? AND p.end_date<=?',
                      [channel.id, self.source.KEY, startTime, endTime])
            except: return
            for row in c:
                try: cats = row['categories'].split(', ')
                except: cats = [row['categories']]
                for cat in cats:
                   if cat:
                        progcats.add(cat)
        c.close()
        return progcats
        
        
    def programCategories(self, search):
        return self._invokeAndBlockForResult(self._programCategories, search)

    def _programCategories(self, search):
        programList = []
        now = datetime.datetime.now()
        startTime = now - datetime.timedelta(hours= 3)
        endTime = now + datetime.timedelta(days=7)
        c = self.conn.cursor()
        channelList = self._getChannelList(True, all=True)
        search = "%%, %s, %%" % search
        for channel in channelList:

            try: c.execute('SELECT p.*, (SELECT 1 FROM notifications n WHERE n.channel=p.channel AND n.program_title=p.title AND n.source=p.source AND n.start_date=p.start_date) AS notification_scheduled FROM programs p WHERE p.channel=? AND p.source=? AND p.end_date>=? AND ((\', \' || p.categories || \', \') LIKE ?)', 
                      [channel.id, self.source.KEY, now, search])
            except: return
            for row in c:
                program = Program(channel, title=row['title'], startDate=row['start_date'], endDate=row['end_date'],
                              description=row['description'], categories=row['categories'],
                              imageLarge=row['image_large'], imageSmall=row['image_small'], notificationScheduled=row['notification_scheduled'])
                programList.append(program)
        c.close()
        return programList


    def onNowEpg(self, category):
        return self._invokeAndBlockForResult(self._onNowEpg, category)

    def _onNowEpg(self, category):
        self.osdcategory = category
        
        programList = []
        now = datetime.datetime.now()
        channels = self._getChannelList(True, all=False, osdCat=True)
        if self.osdcategory == 'All Channels':
            channelIds = [c.id for c in channels]
        else:
            catchan = grabber.currentcatini().options(self.osdcategory)
            channelIds = [c.id for c in channels if c.title in catchan]
        channelMap = dict()
        for cc in channels:
            if cc.id:
                channelMap[cc.id] = cc

        c = self.conn.cursor()
        c.execute(
            'SELECT DISTINCT p.*' +
            'FROM programs p, channels c WHERE p.channel IN (\'' + ('\',\''.join(channelIds)) + '\') AND p.channel=c.id AND p.source=? AND p.end_date >= ? AND p.start_date <= ?' +
            'ORDER BY c.weight',
            [self.source.KEY, now, now])

        for row in c:
            notification_scheduled = ''
            program = Program(channelMap[row['channel']], title=row['title'], startDate=row['start_date'], endDate=row['end_date'],
                              description=row['description'], categories=row['categories'],
                              imageLarge=row['image_large'], imageSmall=row['image_small'],
                              notificationScheduled=notification_scheduled)
            programList.append(program)
        c.close()
        return programList

    def getChannel(self, idx):
        channels = self.getChannelList()
        if idx > len(channels) - 1:
            idx = 0
        return channels[idx]


    def getNextChannel(self, currentChannel):
        channels = self.getChannelList()
        idx = channels.index(currentChannel)
        idx += 1
        if idx > len(channels) - 1:
            idx = 0
        return channels[idx]

    def getPreviousChannel(self, currentChannel):
        channels = self.getChannelList()
        idx = channels.index(currentChannel)
        idx -= 1
        if idx < 0:
            idx = len(channels) - 1
        return channels[idx]


    def getGlobalChannelList(self):
        if not self._globalChannelList:
            self._globalChannelList = self._invokeAndBlockForResult(self._getChannelList, True, True)
        return self._globalChannelList or []

    def getChannelList(self, onlyVisible=True, all=True, notVisible=False, osdCat=False):
        if not self.channelList or not onlyVisible:
            result = self._invokeAndBlockForResult(self._getChannelList, onlyVisible, all, notVisible, osdCat)

            if not onlyVisible:
                return result

            self.channelList = result
        return self.channelList



    def _getChannelList(self, onlyVisible, all=True, notVisible=False, osdCat=False):
    	
        c = self.conn.cursor()
        channelList = list()
        if notVisible == True:
            c.execute('SELECT * FROM channels WHERE source=? AND visible=? ORDER BY weight', [self.source.KEY, False])
        elif onlyVisible:
            c.execute('SELECT * FROM channels WHERE source=? AND visible=? ORDER BY weight', [self.source.KEY, True])
        else:
            c.execute('SELECT * FROM channels WHERE source=? ORDER BY weight', [self.source.KEY])
        for row in c:
            channel = Channel(row['id'], row['title'], row['logo'], row['stream_url'], row['visible'], row['weight'])
            if all == False and self.category != 'All Channels':
                if self.catchan:
                    if channel.title.lower() in self.catchan:
                        channelList.append(channel)
            else:
                channelList.append(channel)       
        
        c.close()
        self.catchan = None
                
        return channelList



    def getCurrentProgram(self, channel):
        return self._invokeAndBlockForResult(self._getCurrentProgram, channel)

    def _getCurrentProgram(self, channel):
        """
        Return the current programme without relying on sqlite's global
        TIMESTAMP converter. Other Kodi add-ons can replace that converter.
        """
        program = None
        now = datetime.datetime.now()
        # Bind a plain numeric epoch explicitly. Do not rely on sqlite3's
        # process-wide datetime adapter, which other Kodi add-ons can replace.
        now_timestamp = self.adapt_datetime(now)
        xbmc.log("[script.ivueguide] OSD PROGRAM QUERY channel=%r id=%r source=%r now=%r epoch=%r" %
                 (getattr(channel, 'title', None), getattr(channel, 'id', None), self.source.KEY, now, now_timestamp), xbmc.LOGWARNING)
        c = self.conn.cursor()

        # The database stores these TIMESTAMP-affinity values as epoch numbers.
        # Cast both sides of the comparison to avoid global adapters/converters.
        c.execute('''SELECT channel, title,
                           CAST(start_date AS INTEGER) AS start_date,
                           CAST(end_date AS INTEGER) AS end_date,
                           description, categories, image_large, image_small,
                           season, episode, is_movie, date, language
                    FROM programs
                    WHERE channel=? AND source=?
                      AND CAST(start_date AS INTEGER) <= ?
                      AND CAST(end_date AS INTEGER) >= ?''',
                  [channel.id, self.source.KEY, now_timestamp, now_timestamp])
        row = c.fetchone()
        if row:
            start_date = self.convert_datetime(row['start_date'])
            end_date = self.convert_datetime(row['end_date'])
            program = Program(channel, row['title'], start_date, end_date, row['description'], row['categories'],
                              row['image_large'], row['image_small'], None, row['season'], row['episode'],
                              row['is_movie'], row['date'], row['language'])
            xbmc.log("[script.ivueguide] OSD PROGRAM MATCH id=%r title=%r start=%r end=%r" %
                     (channel.id, row['title'], start_date, end_date), xbmc.LOGWARNING)
        else:
            xbmc.log("[script.ivueguide] OSD PROGRAM NO MATCH id=%r source=%r" %
                     (channel.id, self.source.KEY), xbmc.LOGWARNING)
        c.close()

        return program


    def getNextProgram(self, channel):
        return self._invokeAndBlockForResult(self._getNextProgram, channel)

    def _getNextProgram(self, program):
        try:
            nextProgram = None
            c = self.conn.cursor()
            c.execute(
                'SELECT * FROM programs WHERE channel=? AND source=? AND start_date >= ? ORDER BY start_date ASC LIMIT 1',
                [program.channel.id, self.source.KEY, program.endDate])
            row = c.fetchone()
            if row:
                nextProgram = Program(program.channel, row['title'], row['start_date'], row['end_date'], row['description'], row['categories'],
                                      row['image_large'], row['image_small'], None, row['season'], row['episode'],
                                      row['is_movie'], row['date'], row['language'])
            c.close()

            return nextProgram

        except:
            return

    def getPreviousProgram(self, channel):
        return self._invokeAndBlockForResult(self._getPreviousProgram, channel)

    def _getPreviousProgram(self, program):
        try:
            previousProgram = None
            c = self.conn.cursor()
            c.execute(
                'SELECT * FROM programs WHERE channel=? AND source=? AND end_date <= ? ORDER BY start_date DESC LIMIT 1',
                [program.channel.id, self.source.KEY, program.startDate])
            row = c.fetchone()
            if row:
                previousProgram = Program(program.channel, row['title'], row['start_date'], row['end_date'], row['description'], row['categories'],
                                      row['image_large'], row['image_small'], None, row['season'], row['episode'],
                                      row['is_movie'], row['date'], row['language'])
            c.close()

            return previousProgram

        except:
            return


    def _getProgramList(self, channels, startTime):
        """
        @param channels:
        @type channels: list of source.Channel
        @param startTime:
        @type startTime: datetime.datetime
        @return:
        """
        endTime = startTime + datetime.timedelta(hours=2)
        programList = list()

        channelMap = dict()
        for c in channels:
            if c.id:
                channelMap[c.id] = c

        if not channels:
            return []

        c = self.conn.cursor()
        c.execute(
            'SELECT p.*, (SELECT 1 FROM notifications n WHERE n.channel=p.channel AND n.program_title=p.title AND n.source=p.source AND n.start_date=p.start_date) AS notification_scheduled FROM programs p WHERE p.channel IN (\'' + (
                '\',\''.join(channelMap.keys())) + '\') AND p.source=? AND p.end_date > ? AND p.start_date < ?',
            [self.source.KEY, startTime, endTime])
        for row in c:
            program = Program(channelMap[row['channel']], row['title'], row['start_date'], row['end_date'],
                              row['description'], row['categories'], row['image_large'], row['image_small'], row['notification_scheduled'],
                              row['season'], row['episode'], row['is_movie'], row['date'], row['language'])
            programList.append(program)
        c.close()

        return programList

    def _isProgramListCacheExpired(self, date=datetime.datetime.now()):
        # check if data is up-to-date in database
        dateStr = date.strftime('%Y-%m-%d')
        c = self.conn.cursor()
        c.execute('SELECT programs_updated FROM updates WHERE source=? AND date=?', [self.source.KEY, dateStr])
        row = c.fetchone()
        today = datetime.datetime.now()
        expired = row is None or row['programs_updated'].day != today.day
        c.close()
        return expired

    _EPOCH = datetime.datetime(1970, 1, 1)

    @staticmethod
    def adapt_datetime(ts):
        return (ts - Database._EPOCH).total_seconds()

    @staticmethod
    def convert_datetime(ts):
        try:
            return Database._EPOCH + datetime.timedelta(seconds=float(ts))
        except (ValueError, TypeError):
            return None

    def _createTables(self):
        c = self.conn.cursor()

        try:
            c.execute('SELECT major, minor, patch FROM version')
            (major, minor, patch) = c.fetchone()
            version = [major, minor, patch]
        except sqlite3.OperationalError:
            version = [0, 0, 0]

        try:
            if version < [1, 3, 0]:
                c.execute('CREATE TABLE IF NOT EXISTS custom_stream_url(channel TEXT, stream_url TEXT)')
                c.execute('CREATE TABLE version (major INTEGER, minor INTEGER, patch INTEGER)')
                c.execute('INSERT INTO version(major, minor, patch) VALUES(1, 3, 0)')
                # For caching data
                c.execute('CREATE TABLE sources(id TEXT PRIMARY KEY, channels_updated TIMESTAMP)')
                c.execute(
                    'CREATE TABLE updates(id INTEGER PRIMARY KEY, source TEXT, date TEXT, programs_updated TIMESTAMP)')
                c.execute(
                    'CREATE TABLE channels(id TEXT, title TEXT, logo TEXT, stream_url TEXT, source TEXT, visible BOOLEAN, weight INTEGER, PRIMARY KEY (id, source), FOREIGN KEY(source) REFERENCES sources(id) ON DELETE CASCADE)')
                c.execute(
                    'CREATE TABLE programs(channel TEXT, title TEXT, start_date TIMESTAMP, end_date TIMESTAMP, description TEXT, image_large TEXT, image_small TEXT, source TEXT, updates_id INTEGER, FOREIGN KEY(channel, source) REFERENCES channels(id, source) ON DELETE CASCADE, FOREIGN KEY(updates_id) REFERENCES updates(id) ON DELETE CASCADE)')
                c.execute('CREATE INDEX program_list_idx ON programs(source, channel, start_date, end_date)')
                c.execute('CREATE INDEX start_date_idx ON programs(start_date)')
                c.execute('CREATE INDEX end_date_idx ON programs(end_date)')
                # For active setting
                c.execute('CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)')
                # For notifications
                c.execute(
                    "CREATE TABLE notifications(channel TEXT, program_title TEXT, source TEXT, FOREIGN KEY(channel, source) REFERENCES channels(id, source) ON DELETE CASCADE)")
            if version < [1, 3, 1]:
                # Recreate tables with FOREIGN KEYS as DEFERRABLE INITIALLY DEFERRED
                c.execute('UPDATE version SET major=1, minor=3, patch=1')
                c.execute('DROP TABLE channels')
                c.execute('DROP TABLE programs')
                c.execute(
                    'CREATE TABLE channels(id TEXT, title TEXT, logo TEXT, stream_url TEXT, source TEXT, visible BOOLEAN, weight INTEGER, PRIMARY KEY (id, source), FOREIGN KEY(source) REFERENCES sources(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)')
                c.execute(
                    'CREATE TABLE programs(channel TEXT, title TEXT, start_date TIMESTAMP, end_date TIMESTAMP, description TEXT, image_large TEXT, image_small TEXT, source TEXT, updates_id INTEGER, FOREIGN KEY(channel, source) REFERENCES channels(id, source) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED, FOREIGN KEY(updates_id) REFERENCES updates(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)')
                c.execute('CREATE INDEX program_list_idx ON programs(source, channel, start_date, end_date)')
                c.execute('CREATE INDEX start_date_idx ON programs(start_date)')
                c.execute('CREATE INDEX end_date_idx ON programs(end_date)')
            if version < [1, 3, 5]:
                # Recreate tables with date and ratings
                c.execute('UPDATE version SET major=1, minor=3, patch=5')
                c.execute('DROP TABLE programs')
                c.execute(
                    "CREATE TABLE programs(channel TEXT, title TEXT, start_date TIMESTAMP, end_date TIMESTAMP, description TEXT, categories TEXT, image_large TEXT, image_small TEXT, season TEXT, episode TEXT, is_movie TEXT, date TEXT, language TEXT, source TEXT, updates_id INTEGER, FOREIGN KEY(channel, source) REFERENCES channels(id, source) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED, FOREIGN KEY(updates_id) REFERENCES updates(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)")
                c.execute('DROP TABLE notifications')
                c.execute(
                    "CREATE TABLE notifications(channel TEXT, channel_title TEXT, program_title TEXT, start_date TIMESTAMP, source TEXT, FOREIGN KEY(channel, source) REFERENCES channels(id, source) ON DELETE CASCADE)")
                c.execute('CREATE INDEX program_list_idx ON programs(source, channel, start_date, end_date)')
                c.execute('CREATE INDEX start_date_idx ON programs(start_date)')
                c.execute('CREATE INDEX end_date_idx ON programs(end_date)')
            c.execute('CREATE INDEX IF NOT EXISTS channels_source_vis_weight_idx ON channels(source, visible, weight)')
            c.execute('CREATE INDEX IF NOT EXISTS notifications_lookup_idx ON notifications(source, channel, program_title, start_date)')
            
            # make sure we have a record in sources for this Source
            c.execute("INSERT OR IGNORE INTO sources(id, channels_updated) VALUES(?, ?)", [self.source.KEY, 0])

            self.conn.commit()
            c.close()

        except sqlite3.OperationalError as ex:
            raise DatabaseSchemaException(ex)

    def addNotification(self, program):
        self._invokeAndBlockForResult(self._addNotification, program)
        # no result, but block until operation is done

    def _addNotification(self, program):
        """
        @type program: source.program
        """
        c = self.conn.cursor()
        c.execute("INSERT INTO notifications(channel, channel_title, program_title, start_date, source) VALUES(?, ?, ?, ?, ?)",
                  [program.channel.id, program.channel.title, program.title, program.startDate, self.source.KEY])
        self.conn.commit()
        c.close()

    def removeNotification(self, program):
        self._invokeAndBlockForResult(self._removeNotification, program)
        # no result, but block until operation is done

    def _removeNotification(self, program):
        """
        @type program: source.program
        """
        c = self.conn.cursor()
        c.execute("DELETE FROM notifications WHERE channel=? AND program_title=? AND start_date=? AND source=?",
                  [program.channel.id, program.title, program.startDate, self.source.KEY])
        self.conn.commit()
        c.close()

    def showNotifications(self, channel, startDate):
        profilePath = translatePath(ADDON.getAddonInfo('profile'))
        dbPath = os.path.join(profilePath, Database.SOURCE_DB)
        conn = None
        try:
            conn = sqlite3.connect(dbPath, detect_types=sqlite3.PARSE_DECLTYPES)
            c = conn.cursor()
            c.execute("SELECT channel_title FROM notifications WHERE channel=? AND start_date=?", [channel.id, startDate])
            stream_url = c.fetchone()
            c.close()
            return stream_url[0] if stream_url else None
        finally:
            if conn:
                conn.close()
                
    def getAllNotificationRows(self):
        return self._invokeAndBlockForResult(self._getAllNotificationRows)

    def _getAllNotificationRows(self):
        c = self.conn.cursor()
        c.execute('SELECT program_title, start_date FROM notifications WHERE source=?', [self.source.KEY])
        rows = c.fetchall()
        c.close()
        return rows

    def getNotifications(self, daysLimit=7):
        return self._invokeAndBlockForResult(self._getNotifications, daysLimit)

    def _getNotifications(self, daysLimit):
        start = datetime.datetime.now()
        end = start + datetime.timedelta(days=daysLimit)
        c = self.conn.cursor()
        c.execute(
            "SELECT DISTINCT c.id, c.title, p.title, p.start_date "
            "FROM notifications n, channels c, programs p "
            "WHERE n.channel = c.id AND p.channel = c.id "
            "AND n.program_title = p.title AND n.start_date = p.start_date "
            "AND n.source=? AND p.start_date >= ? AND p.end_date <= ?",
            [self.source.KEY, start, end])
        programs = c.fetchall()
        c.close()

        return programs


    def showReminders(self, daysLimit=7):
        return self._invokeAndBlockForResult(self._showReminders, daysLimit)

    def _showReminders(self, daysLimit):
        programList = list()
        c = self.conn.cursor()
        c.execute(
            "SELECT DISTINCT c.id, c.title as channeltitle,c.logo,c.stream_url,c.visible,c.weight, p.* FROM notifications n, channels c, programs p WHERE n.channel = c.id AND p.channel = c.id AND n.program_title = p.title AND n.source=? AND n.start_date = p.start_date",
            [self.source.KEY])
        for row in c:
            channel = Channel(row["id"], row["channeltitle"], row["logo"], row["stream_url"], row["visible"], row["weight"])
            program = Program(channel, title=row['title'], startDate=row['start_date'], endDate=row['end_date'],
                            description=row['description'],categories=row['categories'],imageLarge=row["image_large"],
                            imageSmall=row["image_small"],language=row["language"],
                            notificationScheduled=1)
            programList.append(program)
        c.close()
        return programList


    def isNotificationRequiredForProgram(self, program):
        return self._invokeAndBlockForResult(self._isNotificationRequiredForProgram, program)

    def _isNotificationRequiredForProgram(self, program):
        """
        @type program: source.program
        """
        c = self.conn.cursor()
        c.execute("SELECT 1 FROM notifications WHERE channel=? AND program_title=? AND start_date=? AND source=?",
                  [program.channel.id, program.title, program.startDate, self.source.KEY])
        result = c.fetchone()
        c.close()

        return result

    def clearAllNotifications(self):
        self._invokeAndBlockForResult(self._clearAllNotifications)
        # no result, but block until operation is done

    def _clearAllNotifications(self):
        c = self.conn.cursor()
        c.execute('DELETE FROM notifications')
        self.conn.commit()
        c.close()


class Source(object):
    def getDataFromExternal(self, date, progress_callback=None):
        """
        Retrieve data from external as a list or iterable. Data may contain both Channel and Program objects.
        The source may choose to ignore the date parameter and return all data available.

        @param date: the date to retrieve the data for
        @param progress_callback:
        @return:
        """
        return None

    def isUpdated(self, channelsLastUpdated, programsLastUpdated):
        today = datetime.datetime.now()
        if channelsLastUpdated is None or channelsLastUpdated.day != today.day:
            return True

        if programsLastUpdated is None or programsLastUpdated.day != today.day:
            return True
        return False

class XMLTVSource(Source):
    PLUGIN_DATA = translatePath(os.path.join('special://profile', 'addon_data', ADDONID))
    KEY = 'xmltv'

    def __init__(self, addon):
        self.conn = None
        self.addon = addon
        self.needReset = False
        self.fetchError = False
        self.didDownload = False
        self.checkedOnStartup = False
        LOGO_URL = addon.getSetting('logospath')

        if not os.path.exists(XMLTVSource.PLUGIN_DATA):
            os.makedirs(XMLTVSource.PLUGIN_DATA)

        self.logoFolder = LOGO_URL
        self.xmltvFile = os.path.join(XMLTVSource.PLUGIN_DATA, 'freeview.xml')

    def updateLocalFile(self, name, addon, progress_callback=None):
        fetcher = FileFetcher(name, addon)
        path = os.path.join(XMLTVSource.PLUGIN_DATA, name)
        retVal = fetcher.fetchFile(progress_callback=progress_callback)
        if retVal == fetcher.FETCH_OK:
            self.needReset = True
            self.didDownload = True
        elif retVal == fetcher.FETCH_ERROR:
            ivue_dialog.ok(strings(30130), strings(30131)+', '+strings(30132))
        return path

    def getDataFromExternal(self, date, progress_callback=None):
        if not self.xmltvFile or not xbmcvfs.exists(self.xmltvFile): raise SourceNotConfiguredException()
        
        f = FileWrapper(self.xmltvFile)
        context = ElementTree.iterparse(f, events=("start", "end"))
        size = f.size

        return self.parseXMLTV(context, f, size, self.logoFolder, progress_callback)

    def isUpdated(self, channelsLastUpdated, programLastUpdate):
        if channelsLastUpdated is None or not xbmcvfs.exists(self.xmltvFile):
            return True

        stat = xbmcvfs.Stat(self.xmltvFile)
        fileUpdated = datetime.datetime.fromtimestamp(stat.st_mtime())
        return fileUpdated > channelsLastUpdated

    def parseXMLTVDate(self, origDateString):
        if not origDateString or origDateString.find(' ') == -1:
            return None

        # XMLTV timestamps include their source timezone offset. Convert that
        # timestamp to UTC first, then let the system timezone convert the
        # actual programme date to local time (including the correct DST rule).
        dateParts = origDateString.split()
        if len(dateParts) != 2:
            return None

        dateString, offset = dateParts
        try:
            t = datetime.datetime(
                int(dateString[0:4]), int(dateString[4:6]), int(dateString[6:8]),
                int(dateString[8:10]), int(dateString[10:12]), int(dateString[12:14])
            )

            if len(offset) == 5 and offset[0] in ('+', '-'):
                offHrs = int(offset[1:3])
                offMins = int(offset[3:5])
                td = datetime.timedelta(hours=offHrs, minutes=offMins)
                if offset[0] == '+':
                    t -= td
                else:
                    t += td

            # timegm treats the naive datetime as UTC; fromtimestamp then
            # applies the local timezone offset for this specific date.
            return datetime.datetime.fromtimestamp(calendar.timegm(t.timetuple()))
        except (ValueError, TypeError, OverflowError):
            return None

    def searchXml(self, item, start, end):
            try: r = re.search("(?i)" + start + "([\S\s]+?)" + end, item).group(1)
            except: r = ''
            return r

    def parseXMLTV(self, context, f, size, logoFolder, progress_callback):
        event, root = next(context)
        elements_parsed = 0
        visible = True        
        weight = -1

        category_count = {}
        logo_cache = {}
        for event, elem in context:
            
            if event == "end":
                result = None
                if elem.tag == "programme":
                    channel = elem.get("channel").replace("'", "")  # Make ID safe to use as ' can cause crashes!
                    date_tag = elem.findtext("date")
                    description = elem.findtext("desc")
                    category = elem.findall("category")
                    iconElement = elem.find("icon")
                    icon = None
                    date = None
                    if iconElement is not None:
                        icon = iconElement.get("src")
                    try: description = description.split('. [')[0]
                    except: pass
  
                    if not description:
                        description = strings(30000)
                    if date_tag is not None:
                        date = date_tag
                    season = None
                    episode = None
                    is_movie = None
                    if elem.findtext('title') is not None:
                        language = elem.find("title").get("lang")
                    else:
                        language = ""
                    category_list = []
                    for c in category:
                        txt = c.text
                        if txt:
                            if txt in category_count:
                                category_count[txt] = category_count[txt] + 1
                            else:
                                category_count[txt] = 1
                            category_list.append(txt)
                            
                    categories = ', '.join(category_list)
                    episode_num = elem.findtext("episode-num")

                    for genre in category:
                        if genre.text and ("movie" in genre.text.lower() or channel.lower().find("sky movies") != -1 \
                                or "film" in genre.text.lower()):
                            is_movie = "Movie"
                            break

                    if episode_num is not None and is_movie is None:
                        #episode_num = unicode.encode(unicode(episode_num), 'ascii','ignore')
                        if str.find(episode_num, ".") != -1:
                            splitted = str.split(episode_num, ".")
                            if splitted[0] != "":
                                try:
                                    season = int(splitted[0]) + 1
                                    is_movie = None
                                    if str.find(splitted[1], "/") != -1:
                                        episode = int(splitted[1].split("/")[0]) + 1
                                    elif splitted[1] != "":
                                        episode = int(splitted[1]) + 1
                                except:
                                    episode = ""
                                    season = ""

                        elif str.find(episode_num.lower(), "season") != -1 and episode_num != "Season ,Episode ":
                            match = RE_SEASON_EPISODE_TEXT.search(episode_num)
                            if match:
                                season = int(match.group(1))
                                episode = int(match.group(2))
                        else:
                            match = RE_SXXEXX.search(episode_num)
                            if match:
                                season = int(match.group(1))
                                episode = int(match.group(2))

                    result = Program(channel, elem.findtext('title').replace('&amp;','&'), self.parseXMLTVDate(elem.get('start')),
                                     self.parseXMLTVDate(elem.get('stop')), description.replace('&amp;','&'), categories, imageSmall=icon,
                                     season = season, episode = episode, is_movie = is_movie, date = date, language= language)

                elif elem.tag == "channel":
                    
                    cid = elem.get("id").replace("'", "")  # Make ID safe to use as ' can cause crashes!

                    weight += 1
                    curweight = weight
                    title = RE_PREFIX_CLEAN.sub('', elem.findtext("display-name") or "")
                    logotitle = title.split(' - ')[0].replace('(', '').replace(')', '')
                    logo = None
                    if logoFolder:
                        if logotitle in logo_cache:
                            logo = logo_cache[logotitle]
                        else:
                            for variant in (logotitle, logotitle.title(), logotitle.upper(), logotitle.lower()):
                                candidate = os.path.join(logoFolder, variant + '.png')
                                if xbmcvfs.exists(candidate):
                                    logo = candidate
                                    break
                            logo_cache[logotitle] = logo
                        if logo is None:
                            iconElement = elem.find("icon")
                            if iconElement is not None:
                                logo = iconElement.get("src")
                    else:
                        iconElement = elem.find("icon")
                        if iconElement is not None:
                            logo = iconElement.get("src")
                        else:
                            logo = os.path.join(logoFolder, title + '.png')
                    
                    streamUrl = None                                             
                    result = Channel(cid, title, logo, streamUrl, visible, curweight)

                if result:
                    elements_parsed += 1
                    if progress_callback and elements_parsed % 100 == 0:
                        raw_pct = min(100.0, (100.0 / max(1, size)) * f.tell())
                        pct = (50.0 + raw_pct * 0.5) if self.didDownload else raw_pct
                        if not progress_callback(pct):
                            raise SourceUpdateCanceledException()
                    yield result

            root.clear()
        f.close()
        if self.conn:
            self.conn.close()



class FileWrapper(object):
    def __init__(self, filename):
        self.vfsfile = xbmcvfs.File(filename)
        self.size = self.vfsfile.size()
        self.bytesRead = 0

    def close(self):
        self.vfsfile.close()

    def read(self, byteCount):
        if PY2:
            data = self.vfsfile.read(byteCount)
        else:
            data = self.vfsfile.readBytes(byteCount)
        if data:
            self.bytesRead += len(data)
        return data

    def tell(self):
        return self.bytesRead

        
class FileFetcher(object):
    INTERVAL_ALWAYS = 0
    INTERVAL_12 = 1
    INTERVAL_24 = 2
    INTERVAL_48 = 3
    INTERVAL_72 = 4
    INTERVAL_96 = 5
    INTERVAL_120 = 6
    INTERVAL_144 = 7

    FETCH_ERROR = -1
    FETCH_NOT_NEEDED = 0
    FETCH_OK = 1
    
    basePath = translatePath(os.path.join('special://profile', 'addon_data', ADDONID))
    filePath = ''
    fileUrl = ''
    addon = None
    fileName = ''
    def __init__(self, fileName, addon):


        self.fileName = fileName
        self.addon = addon
        self.filePath = os.path.join(self.basePath, fileName)
            
        if not os.path.exists(self.basePath):
            os.makedirs(self.basePath)

    def fetchFile(self, progress_callback=None):
        retVal = self.FETCH_NOT_NEEDED
        fetch = False
        if not os.path.exists(self.filePath):
            fetch = True
        else:
            interval = int(self.addon.getSetting('xmltv.interval'))
            if interval != self.INTERVAL_ALWAYS:
                modTime = datetime.datetime.fromtimestamp(os.path.getmtime(self.filePath))
                td = datetime.datetime.now() - modTime
                diff = (td.microseconds + (td.seconds + td.days * 24 * 3600) * 10 ** 6) / 10 ** 6
                if ((interval == self.INTERVAL_12 and diff >= 43200) or
                        (interval == self.INTERVAL_24 and diff >= 86400) or
                        (interval == self.INTERVAL_48 and diff >= 172800) or
                        (interval == self.INTERVAL_72 and diff >= 259200) or
                        (interval == self.INTERVAL_96 and diff >= 345600) or
                        (interval == self.INTERVAL_120 and diff >= 432000) or
                        (interval == self.INTERVAL_144 and diff >= 518400)):
                    fetch = True
            else:
                fetch = True

        if fetch:
            try:
                _up = {}
                try:
                    _up = grabber.update_uk_listings(auto=True, progress_callback=progress_callback)
                except Exception:
                    _up = True
                if isinstance(_up, dict) and _up:
                    result = grabber.xml_config(channel_list=_up, progress_callback=progress_callback)
                    if result in ('Fetch OK', 'Fetch Partial'):
                        if result == 'Fetch Partial':
                            xbmc.log(
                                '[script.ivueguide] EPG programme data unavailable; opening guide with channel list only.',
                                xbmc.LOGWARNING
                            )
                        return self.FETCH_OK
                    return self.FETCH_ERROR
                else:
                    return self.FETCH_ERROR

            except Exception as e:
                ivue_dialog.notify(ADDONID, str(e))
                return self.FETCH_ERROR
        return retVal


def instantiateSource():
    return XMLTVSource(ADDON)

