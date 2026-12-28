# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)
"""The next movie in the playing movie's set, from Kodi's library"""

from utils import get_int, jsonrpc, localize

# Movie details shown in the popup
MOVIE_PROPERTIES = ['art', 'file', 'mpaa', 'playcount', 'plot', 'premiered', 'rating', 'resume', 'runtime', 'title', 'year']


def _library_id(item, key):
    value = get_int(item, key)
    return value if isinstance(value, int) and value > 0 else None


def playing_movie_id(data, now_playing):
    """Return the playing movie's library ID, or None when it isn't a library movie. An add-on can name
    the movie in its data (current_movie); now_playing() asks Kodi."""
    data = data or {}
    if data.get('next_episode'):
        return None
    if data.get('current_movie'):
        return _library_id(data.get('current_movie'), 'movieid')
    item = ((now_playing() or {}).get('result') or {}).get('item') or {}
    return _library_id(item, 'id') if item.get('type') == 'movie' else None


def _release_date(movie):
    """Sort by the full date when known, else by the year; movies without either come last"""
    return movie.get('premiered') or str(movie.get('year') or '9999')


def next_movie_in_set(movieid, include_watched):
    """Return what the popup needs for the movie after this one in its set, or None when there is none"""
    movie = _movie_details(movieid, ['setid'])
    setid = _library_id(movie, 'setid')
    if setid is None:
        return None
    result = jsonrpc(method='VideoLibrary.GetMovieSetDetails', params={
        'setid': setid, 'movies': {'properties': ['playcount', 'premiered', 'year']},
    })
    details = (result.get('result') or {}).get('setdetails') or {}
    movies = sorted(details.get('movies') or [], key=_release_date)
    position = next((index for index, item in enumerate(movies) if item.get('movieid') == movieid), None)
    if position is None:
        return None
    for number, item in enumerate(movies[position + 1:], start=position + 2):
        if include_watched or not item.get('playcount'):
            chosen = _movie_details(item.get('movieid'), MOVIE_PROPERTIES)
            return _popup_item(chosen, details.get('label') or '', number, len(movies)) if chosen else None
    return None


def _movie_details(movieid, properties):
    result = jsonrpc(method='VideoLibrary.GetMovieDetails', params={'movieid': movieid, 'properties': properties})
    return (result.get('result') or {}).get('moviedetails')


def _popup_item(movie, set_name, number, total):
    """Return the movie with the popup's fields. The set stands in for the show, so skins that only
    know the episode properties have something sensible too."""
    art = movie.get('art') or {}
    runtime = movie.get('runtime') or 0
    hours, minutes = divmod(runtime // 60, 60)
    facts = [
        str(movie.get('year') or ''),
        '%dh %dm' % (hours, minutes) if hours else '%dm' % minutes if minutes else '',
        movie.get('mpaa') or '',
        localize(30059).format(number, total),
    ]
    return dict(
        movie, type='movie', season='', episode='', showtitle=set_name, firstaired=str(movie.get('year') or ''),
        # A movie's own thumbnail is usually its poster, which doesn't fit the popup's wide picture
        art=dict(art, thumb=art.get('landscape') or art.get('fanart') or art.get('thumb') or ''),
        movieset=set_name or movie.get('title') or '', moviefacts='  ·  '.join(fact for fact in facts if fact),
    )


def play_movie(movie, resume):
    """Play a library movie, from its resume point if it has one and resume is set"""
    position = (movie.get('resume') or {}).get('position') or 0
    jsonrpc(method='Player.Open', params={
        'item': {'movieid': movie.get('movieid')}, 'options': {'resume': bool(resume and position > 0)},
    })
