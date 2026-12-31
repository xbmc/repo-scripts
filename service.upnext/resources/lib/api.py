# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)

from xbmc import PLAYLIST_VIDEO, PLAYLIST_MUSIC, PlayList
from utils import (binge_mode, episode_summary, event, get_int, get_setting_bool, get_setting_int, jsonrpc, localize,
                   log as ulog, wait_for_abort)


# Binge mode moves on this many seconds into the end credits when the setting is 0
BINGE_CREDITS_DELAY = 10

# How far before the popup's time a rewound video must be for the popup to close and return later (seconds)
REWIND_MARGIN = 5

# Episode details shown in the popup
EPISODE_PROPERTIES = ['art', 'dateadded', 'episode', 'file', 'firstaired', 'lastplayed',
                      'playcount', 'plot', 'rating', 'resume', 'runtime', 'season',
                      'showtitle', 'streamdetails', 'title', 'tvshowid', 'writer']


def credits_autoplay_deadline(data, play_time, total_time):
    """Return an opt-in playback deadline only when a credits offset is known."""
    delay = get_setting_int('autoPlayCreditsTime')
    if delay <= 0 and binge_mode():
        delay = BINGE_CREDITS_DELAY
    if delay <= 0:
        return None
    if data.get('current_movie'):
        # A movie's credits always run, also when a playlist has something next
        return None
    try:
        offset = float(data.get('notification_offset'))
    except (TypeError, ValueError):
        return None
    if not 0 < offset < total_time:
        return None
    # An earlier notification_time may show the prompt before the credits.
    # A late prompt still gives the viewer the full configured response time.
    return min(total_time, max(play_time, offset) + delay)


def seconds(value):
    """Return a time an add-on sent in whole seconds, or None when it isn't a number"""
    try:
        return int(float(value))
    except (OverflowError, TypeError, ValueError):
        return None


def names_video(data, details):
    """Whether the current video in an add-on's data is the one with these details (show, season, episode, title),
    as Kodi knows them. False also when too little is known to tell"""
    video = data.get('current_episode') or data.get('current_movie')
    if not details or not isinstance(video, dict):
        return False
    show, season, episode, title = details

    def compare(ours, theirs):
        """Whether two texts are the same, or None when one is missing"""
        ours, theirs = (str(text or '').strip().casefold() for text in (ours, theirs))
        return ours == theirs if ours and theirs else None

    same_show, same_title = compare(video.get('showtitle'), show), compare(video.get('title'), title)
    if same_show is False:
        return False
    numbers = get_int(video, 'season'), get_int(video, 'episode')
    if all(isinstance(number, int) and number >= 0 for number in numbers + (season, episode)):
        return numbers == (season, episode) and bool(same_show or same_title)
    return bool(same_title)


def is_later_season(current, upcoming):
    """Whether the next episode's season comes after the current one's. Specials (season 0) and missing
    numbers never count, as they can sit anywhere between the regular episodes"""
    current, upcoming = get_int(current), get_int(upcoming)
    return isinstance(current, int) and isinstance(upcoming, int) and 0 < current < upcoming


def last_regular_season(episodes, current_episode_id):
    """Return the season of the playing episode in the show's episode list or, for a special, of the
    last regular episode before it. None when there is none"""
    season = None
    for episode in episodes:
        if get_int(episode, 'season') != 0:
            season = episode.get('season')
        if episode.get('episodeid') == current_episode_id:
            return season
    return None


def get_watched_state(episodeid):
    """Return (play count, resume position) of a library episode, or None if it isn't in the library"""
    result = jsonrpc(method='VideoLibrary.GetEpisodeDetails', params={
        'episodeid': episodeid, 'properties': ['playcount', 'resume'],
    })
    details = (result.get('result') or {}).get('episodedetails')
    if not details:
        return None
    return details.get('playcount') or 0, (details.get('resume') or {}).get('position') or 0


def playing_episode_id():
    """Return the library ID of the playing episode, or None if no library episode is playing"""
    players = jsonrpc(method='Player.GetActivePlayers').get('result') or []
    video = [player.get('playerid') for player in players if player.get('type') == 'video']
    if not video:
        return None
    item = (jsonrpc(method='Player.GetItem', params={'playerid': video[0]}).get('result') or {}).get('item') or {}
    return item.get('id') if item.get('type') == 'episode' else None


def playlist_position():
    """Return the playing video's position in its playlist: -1 when Kodi didn't play it from one (an
    add-on opened it with Player.Open, for example), None when there is no answer"""
    playerid = Api._get_playerid(playerid_cache=[None])  # pylint: disable=protected-access
    if playerid is None:
        return None
    result = jsonrpc(method='Player.GetProperties', params={'playerid': playerid, 'properties': ['position']})
    return get_int(result.get('result'), 'position', None)


def play_queued_item():
    """Open the item Up Next queued, the playlist's last, directly"""
    playlistid = Api.get_playlistid()
    if playlistid < 0:
        playlistid = Api.PLAYER_PLAYLIST['video']
    result = jsonrpc(method='Playlist.GetItems', params={'playlistid': playlistid})
    items = (result.get('result') or {}).get('items') or []
    if not items:
        return False
    jsonrpc(method='Player.Open', params={'item': {'playlistid': playlistid, 'position': len(items) - 1}})
    return True


def playlist_item(position):
    """Return the video playlist's item at a 0-based position as Kodi lists it, or None"""
    result = jsonrpc(method='Playlist.GetItems', params={
        'playlistid': Api.get_playlistid(),
        'limits': {'start': position, 'end': position + 1},
        'properties': EPISODE_PROPERTIES,
    })
    items = (result.get('result') or {}).get('items')
    return items[0] if items else None


def playlist_item_as_episode(item):
    """Return a copy of a playlist item with what the popup needs, for items without video details"""
    item = dict(item)
    title = item.get('title') or item.get('label') or ''
    # Kodi labels a URL that was queued without a list item with the whole URL, which can hold a password
    item['title'] = localize(30049) if '://' in title else title
    item['episodeid'] = get_int(item, 'id')
    item['tvshowid'] = get_int(item, 'tvshowid')
    # If missing season/episode, change to empty string to avoid episode
    # formatting issues ("S-1E-1") in UpNext popup
    if get_int(item, 'season') == -1:
        item['season'] = ''
    if get_int(item, 'episode') == -1:
        item['episode'] = ''
    # Its ID is Kodi's, which can't be compared with an add-on's ID for the playing episode
    item['from_playlist'] = True
    return item


def mark_watched(episodeid, playcount):
    """Set a library episode's play count and clear its resume point"""
    jsonrpc(method='VideoLibrary.SetEpisodeDetails', params={
        'episodeid': episodeid, 'playcount': playcount, 'resume': {'position': 0, 'total': 0},
    })


class Api:
    """Main API class"""
    _shared_state = {}

    PLAYER_PLAYLIST = {
        'video': PLAYLIST_VIDEO,  # 1
        'audio': PLAYLIST_MUSIC   # 0
    }

    def __init__(self):
        """Constructor for Api class"""
        self.__dict__ = self._shared_state
        self.data = {}
        self.encoding = 'base64'

    def log(self, msg, level=2):
        """Log wrapper"""
        ulog(msg, name=self.__class__.__name__, level=level)

    def has_addon_data(self):
        return self.data

    def reset_addon_data(self):
        self.data = {}

    def addon_data_received(self, data, encoding='base64'):
        self.log('Received add-on data with %s' % ', '.join(sorted(data)), 2)
        for key in ('notification_time', 'notification_offset'):
            if data.get(key) and seconds(data.get(key)) is None:
                self.log('Ignoring the add-on\'s %s, as it is not a number of seconds' % key, 1)
        self.data = data
        self.encoding = encoding

    @staticmethod
    def play_kodi_item(episode):
        jsonrpc(method='Player.Open', id=0, params={'item': {'episodeid': episode.get('episodeid')}})

    @staticmethod
    def _get_playerid(playerid_cache=[None]):  # pylint: disable=dangerous-default-value
        """Function to get active player playerid"""

        # We don't need to actually get playerid everytime, cache and reuse instead
        if playerid_cache[0] is not None:
            return playerid_cache[0]

        # Sometimes Kodi gets confused and uses a music playlist for video content,
        # so get the first active player instead, default to video player.
        result = jsonrpc(method='Player.GetActivePlayers')
        result = [
            player for player in result.get('result', [{}])
            if player.get('type', 'video') in Api.PLAYER_PLAYLIST
        ]

        playerid = get_int(result[0], 'playerid') if result else -1

        if playerid == -1:
            return None

        playerid_cache[0] = playerid
        return playerid

    @staticmethod
    def get_playlistid(playlistid_cache=[None]):  # pylint: disable=dangerous-default-value
        """Function to get playlistid of active player"""

        # We don't need to actually get playlistid everytime, cache and reuse instead
        if playlistid_cache[0] is not None:
            return playlistid_cache[0]

        result = jsonrpc(
            method='Player.GetProperties',
            params={
                'playerid': Api._get_playerid(playerid_cache=[None]),
                'properties': ['playlistid'],
            }
        )
        result = get_int(
            result.get('result', {}), 'playlistid', Api.PLAYER_PLAYLIST['video']
        )

        return result

    def queue_next_item(self, episode):
        next_item = {}
        if not self.data:
            next_item.update(episodeid=episode.get('episodeid'))
        elif self.data.get('play_url'):
            next_item.update(file=self.data.get('play_url'))

        if next_item:
            jsonrpc(
                method='Playlist.Add',
                id=0,
                params={
                    'playlistid': Api.get_playlistid(),
                    'item': next_item
                }
            )

        return bool(next_item)

    @staticmethod
    def dequeue_next_item():
        """Remove the next item Up Next queued from the video playlist, where other items can come before it"""
        playlistid = Api.get_playlistid()
        playlist = PlayList(playlistid)
        position = playlist.getposition()
        # Kodi plays the item after the playing one. A video that doesn't play from the playlist has no
        # position in it: there the queued item is the last one
        position = position + 1 if position >= 0 else playlist.size() - 1
        if position >= 0:
            jsonrpc(method='Playlist.Remove', id=0, params={'playlistid': playlistid, 'position': position})
        return False

    @staticmethod
    def reset_queue():
        """Remove previously played item from video playlist"""
        jsonrpc(
            method='Playlist.Remove',
            id=0,
            params={
                'playlistid': Api.get_playlistid(),
                'position': 0
            }
        )

    def play_addon_item(self):
        if self.data.get('play_url'):
            self.log('Playing the next episode directly, with the add-on\'s play_url', 2)
            jsonrpc(method='Player.Open', params={'item': {'file': self.data.get('play_url')}})
        else:
            self.log('Sending the add-on its %s play_info to play the next episode' % self.encoding, 2)
            event(message=self.data.get('id'), data=self.data.get('play_info'), sender='upnextprovider', encoding=self.encoding)

    def handle_addon_lookup_of_next_episode(self):
        if not self.data:
            return None
        self.log('handle_addon_lookup_of_next_episode episode returning %s' % episode_summary(self.data.get('next_episode')), 2)
        return self.data.get('next_episode')

    def handle_addon_lookup_of_current_episode(self):
        if not self.data:
            return None
        self.log('handle_addon_lookup_of_current episode returning %s' % episode_summary(self.data.get('current_episode')), 2)
        return self.data.get('current_episode')

    def is_before_popup(self, play_time, total_time, data=None):
        """Whether a rewound video is back before the time its popup opens"""
        return total_time - play_time > self.notification_time(total_time=total_time, data=data) + REWIND_MARGIN

    def notification_time(self, total_time=None, data=None):
        """Return how long before the end the popup opens, with the playing video's add-on data or the given data"""
        data = self.data if data is None else data
        # Alway use metadata, when available
        notification_time = seconds(data.get('notification_time'))
        if notification_time:
            return notification_time

        # Some consumers send the offset when the credits start (e.g. Netflix)
        notification_offset = seconds(data.get('notification_offset'))
        if total_time and notification_offset:
            return total_time - notification_offset

        # Use a customized notification time, when configured
        if total_time and get_setting_bool('customAutoPlayTime'):
            if total_time > 60 * 60:
                return get_setting_int('autoPlayTimeXL')
            if total_time > 40 * 60:
                return get_setting_int('autoPlayTimeL')
            if total_time > 20 * 60:
                return get_setting_int('autoPlayTimeM')
            if total_time > 10 * 60:
                return get_setting_int('autoPlayTimeS')
            return get_setting_int('autoPlayTimeXS')

        # Use one global default, regardless of episode length
        return get_setting_int('autoPlaySeasonTime')

    def get_now_playing(self):
        # The player can take a moment to become active, but don't wait forever
        for _ in range(10):
            result = jsonrpc(method='Player.GetActivePlayers')
            if result.get('result'):
                break
            if wait_for_abort(0.1):
                return None
        else:
            self.log('No active player found', 1)
            return None
        self.log('Got active player %s' % result, 2)

        playerid = result.get('result')[0].get('playerid')

        # Get details of the playing media
        self.log('Getting details of now playing media', 2)
        result = jsonrpc(method='Player.GetItem', params={
            'playerid': playerid,
            'properties': ['episode', 'genre', 'playcount', 'plotoutline', 'season', 'showtitle', 'tvshowid'],
        })
        # Not its label, which can be the whole URL
        item = (result.get('result') or {}).get('item') or {}
        self.log('Got details of now playing media: %s %s' % (item.get('type'), item.get('id')), 2)
        return result

    def handle_kodi_lookup_of_episode(self, tvshowid, current_file, include_watched, current_episode_id):
        # Only fetch what's needed to choose, then the full details of the chosen episode
        result = jsonrpc(method='VideoLibrary.GetEpisodes', params={
            'tvshowid': tvshowid,
            'properties': ['episode', 'file', 'playcount', 'season'],
            'sort': {'method': 'episode'},
        })

        if not result.get('result'):
            return None

        self.log('Got %d episodes of the show' % len(result.get('result', {}).get('episodes', [])), 2)

        # Find the next unwatched and the newest added episodes
        episode = self.find_next_episode(result, current_file, include_watched, current_episode_id)
        if not episode:
            return None
        season = last_regular_season(result['result'].get('episodes', []), current_episode_id)
        if is_later_season(season, episode.get('season')) and get_setting_bool('stopAtSeasonEnd'):
            self.log('The next episode starts another season, stopping at the end of season %s' % season, 2)
            return None
        return self.get_episode_details(episode.get('episodeid'))

    @staticmethod
    def get_episode_details(episodeid):
        result = jsonrpc(method='VideoLibrary.GetEpisodeDetails', params={
            'episodeid': episodeid,
            'properties': EPISODE_PROPERTIES,
        })
        return result.get('result', {}).get('episodedetails')

    @staticmethod
    def showtitle_to_id(title):
        result = jsonrpc(method='VideoLibrary.GetTVShows', id='libTvShows', params={'properties': ['title']})

        for tvshow in result.get('result', {}).get('tvshows', []):
            if tvshow.get('label') == title:
                return tvshow.get('tvshowid')
        return '-1'

    @staticmethod
    def get_episode_id(showid, show_season, show_episode):
        show_season = int(show_season)
        show_episode = int(show_episode)
        result = jsonrpc(method='VideoLibrary.GetEpisodes', params={
            'properties': ['episode', 'season'],
            'tvshowid': int(showid),
            'season': show_season,
        })

        episodeid = 0
        for episode in result.get('result', {}).get('episodes', []):
            if episode.get('episodeid') and episode.get('season') == show_season and episode.get('episode') == show_episode:
                episodeid = episode.get('episodeid')

        return episodeid

    def find_next_episode(self, result, current_file, include_watched, current_episode_id):
        found_match = False
        current_library_file = current_file
        episodes = result.get('result', {}).get('episodes', [])
        for episode in episodes:
            # Find position of current episode
            episode_library_file = episode.get('file')
            if current_episode_id == episode.get('episodeid'):
                found_match = True
                current_library_file = episode_library_file
                continue
            # Check if it may be a multi-part episode
            if episode_library_file in (current_file, current_library_file):
                continue
            # Skip already watched episodes?
            if not include_watched and episode.get('playcount') > 0:
                continue
            if found_match:
                return episode

        # No next episode found
        self.log('No next episode found', 1)
        return None
