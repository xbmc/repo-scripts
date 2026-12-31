# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)

from copy import deepcopy
from time import monotonic
from traceback import format_exc
from xbmc import Monitor
from api import Api, names_video
from playbackmanager import PlaybackManager
from player import UpNextPlayer, VIDEO_CHECK_DELAY
from skip import Skipper
from utils import clear_property, decode_json, get_property, get_setting_bool, get_setting_int, log as ulog, reload_settings


# How long to wait for a new file's own timing before accepting what Kodi reports (seconds)
STALE_TIMING_WAIT = 10

# Add-on data that arrived at most this long before a video replaced another is for the new one, unless the
# video it names tells (seconds)
EARLY_DATA = 5


class UpNextMonitor(Monitor):
    """Service monitor for Kodi"""
    _timing = None  # (file, total time, play time) last seen while tracking
    _stale_waits = 0
    _handled_without_data = None  # file marked as handled before any add-on data arrived
    _last_seen = None  # (file, when it was last seen playing, its details)
    _replaced = None  # (the replaced video's details, whether the add-on data is old, when to decide without new details)
    _data_received = 0  # when the add-on data arrived
    _closed_popup = None  # what a popup that was closed early needs to return after rewinding

    def __init__(self):
        """Constructor for Monitor"""
        super().__init__()
        self.player = UpNextPlayer()
        self.api = Api()
        self.playback_manager = PlaybackManager()
        self.skipper = Skipper(self.player)
        self._sleep_state = None
        self._wake_retries = 0
        self._playback_state = None
        self._waiting_for = None

    def log(self, msg, level=1):
        """Log wrapper"""
        ulog(msg, name=self.__class__.__name__, level=level)

    def run(self):  # pylint: disable=too-many-branches
        """Main service loop"""
        self.log('Service started', 0)

        while not self.abortRequested():
            # check every 1 sec
            if self.waitForAbort(1):
                # Abort was requested while waiting. We should exit
                break

            self.restore_after_wake()
            self.playback_manager.check_previous_watched()
            self.playback_manager.resume_next_episode()
            settled = self.player.check_started_video()
            self.return_popup_after_rewind()
            if not self.player.is_tracking():
                self._waiting_for = None
                self.skipper.reset()
                timer = getattr(self.player.state, 'watch_timer', None)
                if timer:
                    timer.suspend()
                continue

            if bool(get_property('PseudoTVRunning') == 'True'):
                self.player.disable_tracking()
                self.playback_manager.demo.hide()
                continue

            if get_setting_bool('disableNextUp'):
                # Next Up is disabled
                self.player.disable_tracking()
                self.playback_manager.demo.hide()
                continue

            if self.player.isExternalPlayer():
                self.log('Up Next tracking stopped, external player detected', 2)
                self.player.disable_tracking()
                self.playback_manager.demo.hide()
                continue

            last_file = self.player.get_last_file()
            current_file = self.player.playing_file()
            if not current_file:
                self.wait_for_player('a playing file')
                continue

            if (current_file.startswith((
                    'bluray://', 'dvd://', 'udf://', 'iso9660://', 'cdda://'))
                    or current_file.endswith((
                        '.bdmv', '.iso', '.ifo'))):
                self.log('Up Next tracking stopped, Blu-ray/DVD/CD playing', 2)
                self.player.disable_tracking()
                self.playback_manager.demo.hide()
                continue

            data_is_ours = self.see_playing_file(current_file)
            self.remember_playback(current_file)
            if last_file and last_file == current_file:
                # Already processed this playback before
                continue

            try:
                total_time = self.player.getTotalTime()
            except RuntimeError:
                self.wait_for_player('player.getTotalTime()')
                continue

            if total_time == 0:
                self.wait_for_player('playback duration')
                continue

            try:
                play_time = self.player.getTime()
            except RuntimeError:
                self.wait_for_player('player.getTime()')
                continue

            timer = getattr(self.player.state, 'watch_timer', None)
            if timer:
                timer.observe(current_file, play_time, self.player.state.pause)
                if not self.player.state.pause:
                    enabled = get_setting_bool('bedtimeEnabled')
                    timer.mark_bedtime(enabled, (get_setting_int('bedtimeHour') or 0) if enabled else 0,
                                       (get_setting_int('bedtimeMinute') or 0) if enabled else 0)

            if self.stale_timing(current_file, total_time, play_time):
                self.wait_for_player("the new file's own position and duration")
                continue

            self._waiting_for = None
            try:
                self.skipper.update(self.api.data if data_is_ours else {}, play_time)
            except Exception:  # pylint: disable=broad-exception-caught
                # A bad skip_segments payload must not stop the service or the popup
                self.log('Skip button failed:\n%s' % format_exc(), 0)
            if not settled or not data_is_ours:
                # The video only just started: too early to trust its times, or the add-on data, for the popup
                continue
            notification_time = self.api.notification_time(total_time=total_time)
            if total_time - play_time > notification_time:
                # Media hasn't reach notification time yet, waiting a bit longer...
                continue

            self.player.set_last_file(current_file)
            had_addon_data = bool(self.api.data)
            self.log('Show notification as episode (of length %d secs) ends in %d secs' % (total_time, notification_time), 2)
            # The popup holds this loop until it closes, so the Skip button
            # could no longer follow playback: close it first.
            self.skipper.hide()
            try:
                replaced = self.playback_manager.launch_up_next()
            except Exception:  # pylint: disable=broad-exception-caught
                # One bad episode or add-on payload must not stop the service for the rest of the session
                self.log('Up Next failed for the playing video:\n%s' % format_exc(), 0)
                clear_property('service.upnext.dialog')
                # Nothing plays next now, so this video's end has to clear its state and add-on data
                self.player.state.playing_next = False
                replaced = False
            # Only an attempt that showed nothing because the add-on data hadn't arrived yet gets retried
            self._handled_without_data = None if had_addon_data or self.playback_manager.popup_shown else current_file
            if replaced:
                # Another file replaced this episode while the popup was open, keep tracking it
                self.log('Playback was replaced while the popup was open, tracking continues', 2)
            else:
                self.log('Up Next style autoplay succeeded', 2)
                self.player.disable_tracking()
                self.remember_closed_popup(current_file)
            self.remember_playback()

        self.log('Service stopped', 0)

    def see_playing_file(self, filename):
        """Forget the previous video's add-on data when a video replaced it, as Kodi sends no stop or end then.
        Returns False while it is too early to tell which of the two videos the data is for"""
        details = self.player.video_details()
        if self._last_seen and self._last_seen[0] != filename:
            _, last_time, previous = self._last_seen
            self._replaced = previous, self._data_received < last_time - EARLY_DATA, monotonic() + VIDEO_CHECK_DELAY
        self._last_seen = (filename, monotonic(), details)
        if not self._replaced:
            return True
        previous, is_old, decide_at = self._replaced
        if self.api.has_addon_data():
            has_details = bool(details and any(details[::3]))
            is_for_previous = not names_video(self.api.data, details) and (is_old or names_video(self.api.data, previous))
            # Kodi can still have the previous video's details, or none yet
            if monotonic() < decide_at and (details == previous if has_details else is_for_previous):
                return False
            if is_for_previous:
                self.log('Another video plays, forgetting the add-on data of the previous one', 2)
                self.api.reset_addon_data()
        self._replaced = None
        return True

    def stale_timing(self, current_file, total_time, play_time):
        """Whether Kodi still reports the previous file's position and duration for a new file.

        Right after another file starts (e.g. an add-on calling Player.play), Kodi can report the
        new file while its position and duration are still the previous file's, near the end."""
        if self._timing:
            filename, previous_total, previous_time = self._timing
            if filename != current_file and total_time == previous_total and play_time >= previous_time:
                self._stale_waits += 1
                if self._stale_waits <= STALE_TIMING_WAIT:
                    return True
                # A different file of exactly the same length, resumed further in: accept it
        self._stale_waits = 0
        self._timing = (current_file, total_time, play_time)
        return False

    def forget_file_handled_without_data(self):
        """Give the playing file another look when it was handled before its add-on data arrived"""
        playing_file = self.player.playing_file()
        if not playing_file:
            return
        if playing_file == self._handled_without_data == self.player.get_last_file():
            self.log('Add-on data arrived after the video was handled without it, checking it again', 2)
            self.player.set_last_file(None)
        self._handled_without_data = None

    def remember_closed_popup(self, filename):
        """Keep what the popup needs to return, when it was closed with Back or by rewinding the video"""
        if self.playback_manager.return_count is None:
            return
        self._closed_popup = {'filename': filename, 'data': self.api.data, 'encoding': self.api.encoding,
                              'played_in_a_row': self.playback_manager.return_count}
        self.api.reset_addon_data()  # it must not apply to another video

    def return_popup_after_rewind(self):
        """Track a video again when it went back to before its popup, so that the popup returns near the end"""
        closed = self._closed_popup
        if not closed:
            return
        if self.player.playing_file() != closed['filename']:
            self._closed_popup = None
            return
        try:
            play_time, total_time = self.player.getTime(), self.player.getTotalTime()
        except RuntimeError:
            self._closed_popup = None
            return
        new_data = self.api.has_addon_data()  # sent again since the popup closed
        if not self.api.is_before_popup(play_time, total_time, data=new_data or closed['data']):
            return
        self.log('The video went back to before the popup, which returns near the end', 2)
        self._closed_popup = None
        if closed['data'] and not new_data:
            self.api.addon_data_received(closed['data'], encoding=closed['encoding'])
        self.player.state.played_in_a_row = closed['played_in_a_row']
        self.player.set_last_file(None)
        self.player.enable_tracking()

    def wait_for_player(self, reason):
        if self._waiting_for != reason:
            self.log('Up Next waiting for %s' % reason, 2)
            self.playback_manager.demo.hide()
            self._waiting_for = reason

    def clear_sleep_state(self):
        self._sleep_state = None
        self._wake_retries = 0

    def remember_playback(self, filename=None):
        filename = filename or self.player.playing_file()
        if not filename:
            return
        if (not self._playback_state
                or self._playback_state['filename'] != filename
                or self._playback_state['data'] != self.api.data
                or self._playback_state['encoding'] != self.api.encoding):
            self._playback_state = {'filename': filename, 'data': deepcopy(self.api.data), 'encoding': self.api.encoding}
        self._playback_state.update(last_file=self.player.get_last_file(), tracking=self.player.is_tracking(),
                                    played_in_a_row=self.player.state.played_in_a_row,
                                    current_tv_show_id=self.player.state.current_tv_show_id)
        self._playback_state['watch_timer'] = getattr(self.player.state, 'watch_timer', None)

    def remember_for_sleep(self):
        # The queued sleep callback may run after the native player has stopped.
        # System.OnSleep must precede Player.OnStop, which otherwise discards the
        # snapshot so ordinary stops cannot restore stale playback metadata.
        self.clear_sleep_state()
        self._sleep_state = deepcopy(self._playback_state)

    def restore_after_wake(self):
        if not self._sleep_state:
            return
        if not self._wake_retries:
            return
        self._wake_retries -= 1
        filename = self.player.playing_file()
        try:
            ready = bool(filename) and self.player.getTotalTime() > 0
        except RuntimeError:
            ready = False
            filename = None
        if filename and filename != self._sleep_state['filename']:
            self.clear_sleep_state()
            return
        if not ready:
            if not self._wake_retries:
                self.clear_sleep_state()
            return
        saved = self._sleep_state
        if saved['data'] and not self.api.has_addon_data():
            self.api.addon_data_received(saved['data'], encoding=saved['encoding'])
        self.player.state.played_in_a_row = saved['played_in_a_row']
        self.player.state.current_tv_show_id = saved['current_tv_show_id']
        if saved.get('watch_timer') is not None:
            self.player.state.watch_timer = saved['watch_timer']
            self.player.state.watch_timer.suspend()
        self.player.set_last_file(saved['last_file'])
        if saved['tracking'] or saved['data']:
            self.player.enable_tracking()
        self.clear_sleep_state()
        self.log('Restored playback tracking after wake', 2)

    def onSettingsChanged(self):  # pylint: disable=invalid-name
        """Pick up changed settings on the next read"""
        reload_settings()

    def onNotification(self, sender, method, data):  # pylint: disable=invalid-name
        """Notification event handler for accepting data from add-ons"""
        if method == 'System.OnSleep':
            self.remember_for_sleep()
            return
        if method == 'System.OnWake':
            self.playback_manager.request_popup_wake()
            self._wake_retries = 30 if self._sleep_state else 0
            return
        if method == 'Player.OnStop':
            self._waiting_for = None
            self._closed_popup = None  # playing the same file again isn't rewinding
            self.skipper.reset()
            if not self._sleep_state:
                self._playback_state = None
            return
        if not method.endswith('upnext_data'):  # Method looks like Other.upnext_data
            return

        decoded_data, encoding = decode_json(data)
        if decoded_data is None:
            self.log('Received data from sender %s is not JSON' % sender, 2)
            return

        self.clear_sleep_state()
        self._playback_state = None
        self._waiting_for = None
        self.skipper.reset()
        self.playback_manager.handle_demo()
        decoded_data.update(id='%s_play_action' % sender.replace('.SIGNAL', ''))
        self.api.addon_data_received(decoded_data, encoding=encoding)
        self._data_received = monotonic()
        self._replaced = None
        self.forget_file_handled_without_data()
        self.player.enable_tracking()
        self.player.reset_queue()
        self.remember_playback()
