# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)

from xbmc import PlayList
from api import Api, is_later_season, playlist_item, playlist_item_as_episode
from player import UpNextPlayer
from state import State
from utils import episode_summary, get_int, get_setting_bool, log as ulog


def _number(item, key):
    """Return an item's season or episode number, or None when it has none"""
    value = get_int(item, key)
    return value if isinstance(value, int) and value >= 0 else None


def _text(item, key):
    """Return an item's title or show title for comparing, or None when it has none"""
    value = item.get(key)
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


def same_episode(item, episode, play_url=None):
    """Return whether a playlist item, as Kodi lists it, is the add-on's next episode, or None when
    nothing tells: the same file as the add-on's play URL, else the same season and episode (and show,
    when both have one), else the same title. Different files with nothing else to compare differ."""
    if play_url and item.get('file') == play_url:
        return True
    numbers = (_number(item, 'season'), _number(item, 'episode'))
    episode_numbers = (_number(episode, 'season'), _number(episode, 'episode'))
    if None not in numbers + episode_numbers:
        shows = (_text(item, 'showtitle'), _text(episode, 'showtitle'))
        return numbers == episode_numbers and (None in shows or shows[0] == shows[1])
    titles = (_text(item, 'title'), _text(episode, 'title'))
    if None not in titles:
        return titles[0] == titles[1]
    if play_url and item.get('file'):
        return False
    return None


def item_key(item):
    """Return what identifies a playlist item, to notice when the playlist's next item changes"""
    return None if item is None else (item.get('file'), item.get('id'), item.get('label'))


class PlayItem:
    _shared_state = {}
    playlist_next_key = None  # the playlist's next item when it was last read

    def __init__(self):
        self.__dict__ = self._shared_state
        self.api = Api()
        self.player = UpNextPlayer()
        self.state = State()

    def log(self, msg, level=2):
        ulog(msg, name=self.__class__.__name__, level=level)

    def get_playlist_position(self):
        """Function to get current playlist playback position"""

        playlist = PlayList(self.api.get_playlistid(playlistid_cache=[None]))
        position = playlist.getposition()
        # A playlist with only one element has no next item and PlayList().getposition() starts counting from zero
        if playlist.size() > 1 and position < (playlist.size() - 1):
            # Return 1 based index value
            return position + 1
        return False

    def get_next(self):
        """Get next episode to play, based on current video source"""

        episode = None
        source = None
        position = self.get_playlist_position()
        has_addon_data = self.api.has_addon_data()

        # Next video from addon data
        if has_addon_data:
            episode = self.api.handle_addon_lookup_of_next_episode()
            current_episode = self.api.handle_addon_lookup_of_current_episode() or {}
            self.state.current_episode_id = current_episode.get('episodeid')
            if self.state.current_tv_show_id != current_episode.get('tvshowid'):
                self.log('Change in TV show ID: last: %s / current: %s' % (self.state.current_tv_show_id, current_episode.get('tvshowid')), 2)
                self.state.current_tv_show_id = current_episode.get('tvshowid')
                self.state.played_in_a_row = 1
            if position:
                # Kodi plays its playlist's next item, which the user may have changed since the
                # add-on sent its data, so show the add-on's episode only when it is that item
                episode = self.playlist_episode(position, episode)
                source = 'playlist'
            else:
                source = 'addon'
                if (is_later_season(current_episode.get('season'), (episode or {}).get('season'))
                        and get_setting_bool('stopAtSeasonEnd')):
                    self.log('The add-on\'s next episode starts another season, stopping at the end of this one', 2)
                    episode = None

        # Next video from non-addon playlist
        elif position:
            episode = self.playlist_episode(position)
            source = 'playlist'

        # Next video from Kodi library
        else:
            current_file = self.player.get_last_file()
            # Get the active player
            result = self.api.get_now_playing()
            if not self.handle_now_playing_result(result):
                self.log('Could not identify the playing episode in the library', 1)
                return None, 'library'
            # Get the next episode from Kodi
            episode = self.api.handle_kodi_lookup_of_episode(
                self.state.tv_show_id, current_file, self.state.include_watched, self.state.current_episode_id
            )
            source = 'library'

        return episode, source

    def playlist_episode(self, position, addon_episode=None):
        """Return the episode to show for the playlist's next item, at the playing item's one-based position"""
        item = playlist_item(position)
        if item is None:
            self.log('Error: no next item found in playlist', 1)
            self.playlist_next_key = None
            return addon_episode
        return self._episode_for_playlist_item(item, addon_episode)

    def updated_playlist_episode(self):
        """Return the episode to show when the playlist's next item changed since it was last read, else None"""
        position = self.get_playlist_position()
        item = playlist_item(position) if position else None
        if item is None or item_key(item) == self.playlist_next_key:
            return None
        self.log('The playlist\'s next item changed while the popup was open', 2)
        return self._episode_for_playlist_item(item, self.api.handle_addon_lookup_of_next_episode())

    def _episode_for_playlist_item(self, item, addon_episode):
        """The add-on's next episode when it is the playlist item (it has more details), else the item"""
        self.playlist_next_key = item_key(item)
        play_url = (self.api.has_addon_data() or {}).get('play_url')
        if addon_episode and same_episode(item, addon_episode, play_url) is not False:
            return addon_episode
        episode = playlist_item_as_episode(item)
        if addon_episode:
            self.log('The playlist plays %r next, not the add-on\'s next episode %r: showing the playlist item'
                     % (episode.get('title'), addon_episode.get('title')), 2)
        self.log('Next item in playlist: %s' % episode_summary(episode), 2)
        return episode

    def handle_now_playing_result(self, result):
        """Store the playing episode's show and episode IDs. Returns False when it isn't a known library episode"""
        if not result or not result.get('result'):
            return False

        item = result.get('result').get('item') or {}
        if item.get('type') != 'episode':
            return False

        self.state.tv_show_id = get_int(item, 'tvshowid')
        if self.state.tv_show_id == -1:
            current_show_title = item.get('showtitle')
            self.state.tv_show_id = get_int(self.api.showtitle_to_id(title=current_show_title))
            self.log('Fetched missing tvshowid %s' % self.state.tv_show_id, 2)
            if self.state.tv_show_id == -1:
                return False

        current_episode_number = item.get('episode')
        current_season_id = item.get('season')
        # Get current episodeid
        current_episode_id = self.api.get_episode_id(
            showid=str(self.state.tv_show_id),
            show_episode=current_episode_number,
            show_season=current_season_id,
        )
        self.state.current_episode_id = current_episode_id
        if self.state.current_tv_show_id != self.state.tv_show_id:
            self.log('Change in TV show ID: last: %s / current: %s' % (self.state.current_tv_show_id, self.state.tv_show_id), 2)
            self.state.current_tv_show_id = self.state.tv_show_id
            self.state.played_in_a_row = 1
        return True
