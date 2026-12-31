# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)

from time import monotonic
from xbmc import getCondVisibility, Player, PlayList
from api import Api
from state import State
from utils import get_setting_bool

# Times the viewer stopped playback. It lives here rather than on UpNextPlayer because Kodi 22 doesn't
# allow assigning class attributes of an xbmc.Player subclass.
_STOP_COUNT = [0]

# How long Kodi may take to know what a started video is and to report its own times (seconds)
VIDEO_CHECK_DELAY = 5


def stop_count():
    """Return how many times the viewer has stopped playback"""
    return _STOP_COUNT[0]


class UpNextPlayer(Player):
    """Service class for playback monitoring"""
    last_file = None
    track = False

    def __init__(self):
        self.api = Api()
        self.state = State()
        Player.__init__(self)

    def set_last_file(self, filename):
        self.state.last_file = filename

    def get_last_file(self):
        return self.state.last_file

    def is_tracking(self):
        return self.state.track

    def disable_tracking(self):
        self.state.track = False

    def enable_tracking(self):
        self.state.track = True

    def playing_file(self):
        """Return the playing file, or None when nothing plays or Kodi doesn't name the file yet"""
        # Kodi logs an error each time it is asked for the file while nothing plays
        if not self.isPlaying():
            return None
        try:
            return self.getPlayingFile() or None
        except RuntimeError:
            return None  # playback ended between the two calls

    def video_details(self):
        """Return the playing video's show, season, episode and title as Kodi knows them, or None"""
        if not self.isPlayingVideo():  # Kodi logs an error when asked for a video's details without one
            return None
        try:
            tag = self.getVideoInfoTag()
            return tag.getTVShowTitle(), tag.getSeason(), tag.getEpisode(), tag.getTitle()
        except RuntimeError:
            return None

    def reset_queue(self):
        if self.state.queued:
            self.api.reset_queue()
            self.state.queued = False

    def is_trackable(self):
        """Return True for a library episode, for a movie when the next one in its set is offered, or for
        any video with a next item in a playlist Up Next follows"""
        if getCondVisibility('videoplayer.content(episodes)'):
            return True
        if get_setting_bool('nextMovieInSet') and getCondVisibility('videoplayer.content(movies)'):
            return True
        # Non-library videos (files played from a folder, "Play from here") only have a playlist to go on
        if not get_setting_bool('enablePlaylist') or not self.isPlayingVideo():
            return False
        playlist = PlayList(self.api.get_playlistid(playlistid_cache=[None]))
        return 0 <= playlist.getposition() < playlist.size() - 1

    def _forget_other_file(self):
        """Forget the last handled file once a different one plays, so that going back to it shows its popup
        again. Kodi sends no stop or end when a video replaces another"""
        # The same file is kept: this can arrive after its popup, when add-on data started the tracking
        try:
            if self.getPlayingFile() != self.state.last_file:
                self.state.last_file = None
        except RuntimeError:
            pass  # playback is already over

    def _video_started(self):
        # Don't wait here: Kodi runs this callback on the service's own thread, so the service loop, and
        # with it the Skip button, would stand still
        self.state.check_video_at = monotonic() + VIDEO_CHECK_DELAY

    def check_started_video(self):
        """Follow a video that started if Up Next has something to offer for it, once Kodi has had the time
        to know what it is. Returns False while it is too early for that, and for a popup"""
        if self.state.check_video_at is None:
            return True
        if monotonic() < self.state.check_video_at:
            return False
        self.state.check_video_at = None
        if self.is_trackable():
            self.state.track = True
        return True

    if callable(getattr(Player, 'onAVStarted', None)):
        def onAVStarted(self):  # pylint: disable=invalid-name
            """Will be called when Kodi has a video or audiostream"""
            self._forget_other_file()
            self._video_started()

        def onPlayBackStarted(self):  # pylint: disable=invalid-name
            """Will be called when kodi starts playing a file"""
            self.reset_queue()
    else:
        def onPlayBackStarted(self):  # pylint: disable=invalid-name
            """Will be called when kodi starts playing a file"""
            self.reset_queue()
            self._forget_other_file()
            self._video_started()

    def onPlayBackPaused(self):  # pylint: disable=invalid-name
        self.state.pause = True

    def onPlayBackResumed(self):  # pylint: disable=invalid-name
        self.state.pause = False
        if self.api.has_addon_data() or self.is_trackable():
            self.enable_tracking()

    def onPlayBackStopped(self):  # pylint: disable=invalid-name
        """Will be called when user stops playing a file"""
        _STOP_COUNT[0] += 1
        self.reset_queue()
        self.api.reset_addon_data()
        self.state = State()  # Reset state

    def onPlayBackEnded(self):  # pylint: disable=invalid-name
        """Will be called when Kodi has ended playing a file"""
        self.reset_queue()
        # Only reset state if not playing the next episode
        if not self.state.playing_next:
            self.api.reset_addon_data()
            self.state = State()  # Reset state

    def onPlayBackError(self):  # pylint: disable=invalid-name
        """Will be called when when playback stops due to an error"""
        self.reset_queue()
        self.api.reset_addon_data()
        self.state = State()  # Reset state
