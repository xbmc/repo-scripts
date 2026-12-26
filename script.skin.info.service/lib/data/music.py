"""Music artist ID resolution and online artist, track and album data, cached per provider."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Final, List, Optional, Tuple

import xbmc

from lib.data.database.music import (
    SOURCE_AUDIODB,
    SOURCE_LISTENBRAINZ,
    SOURCE_MUSICBRAINZ,
    SOURCE_WIKIPEDIA,
    audiodb_text_field,
    cache_album,
    cache_artist,
    cache_artist_list,
    cache_track,
    get_best_artist_bio,
    get_cached_album,
    get_cached_artist,
    get_cached_artist_list,
    get_cached_track,
    strip_reissue,
)
from lib.data.pvr import normalize
from lib.kodi.client import log
from lib.kodi.formatters import format_number
from lib.kodi.settings import KodiSettings
from lib.kodi.utilities import MULTI_VALUE_SEP, join_multi

_LIST_SIZE: Final = 10
_TRACK_PROPS: Final = ('Wiki', 'Tags', 'Listeners', 'Playcount')
_ALBUM_PROPS: Final = ('Wiki', 'Tags', 'Label', 'Year')
_YEAR = re.compile(r'[12]\d{3}')


def resolve_artist_mbids(artist_name: str, *, mbids: Optional[List[str]] = None,
                         album: Optional[str] = None, track: Optional[str] = None,
                         abort_flag=None) -> Tuple[List[str], Optional[dict]]:
    """Resolve artist MBIDs by album, track, then name; a name match returns AudioDB's record."""
    if mbids:
        return mbids, None

    primary_name = artist_name.split(MULTI_VALUE_SEP)[0].strip()
    if not primary_name:
        return [], None

    from lib.data.api.audiodb import get_audiodb
    audiodb = get_audiodb()

    if album:
        if abort_flag and abort_flag.is_requested():
            return [], None
        try:
            result = audiodb.search_album(primary_name, strip_reissue(album), abort_flag)
            if result:
                mbid = result.get('strMusicBrainzArtistID', '')
                if mbid:
                    return [mbid], None
        except Exception as e:
            log("Service", f"AudioDB album search error: {e}", xbmc.LOGDEBUG)

    if track:
        if abort_flag and abort_flag.is_requested():
            return [], None
        try:
            result = audiodb.search_track(primary_name, track, abort_flag)
            if result:
                mbid = result.get('strMusicBrainzArtistID', '')
                if mbid:
                    return [mbid], None
        except Exception as e:
            log("Service", f"AudioDB track search error: {e}", xbmc.LOGDEBUG)

    if abort_flag and abort_flag.is_requested():
        return [], None
    try:
        artist_data = audiodb.search_artist(primary_name, abort_flag)
        if artist_data:
            mbid = artist_data.get('strMusicBrainzID', '')
            if mbid:
                return [mbid], artist_data
    except Exception as e:
        log("Service", f"AudioDB artist search error: {e}", xbmc.LOGDEBUG)

    return [], None


def read_cached_fanart(mbids: List[str]) -> List[str]:
    """Read cached fanart URLs for artist MBIDs from Fanart.tv, AudioDB's only when it has none."""
    from lib.data.database import cache as db_cache

    seen: set = set()
    urls: List[str] = []

    for mbid in mbids:
        cached = db_cache.get_cached_artwork('artist', mbid, 'fanarttv', 'fanart')
        if cached:
            for art in cached:
                url = art.get('url', '')
                if url and url not in seen:
                    seen.add(url)
                    urls.append(url)

    if urls:
        return urls

    for mbid in mbids:
        cached = db_cache.get_cached_artwork('artist', mbid, 'theaudiodb', 'fanart')
        if cached:
            for art in cached:
                url = art.get('url', '')
                if url and url not in seen:
                    seen.add(url)
                    urls.append(url)

    return urls


def read_cached_artist_art(mbids: List[str]) -> Dict[str, str]:
    """Read cached thumb, clearlogo and banner URLs for artist MBIDs, Fanart.tv's first."""
    from lib.data.database import cache as db_cache

    result: Dict[str, str] = {}

    for art_type in ('thumb', 'clearlogo', 'banner'):
        for mbid in mbids:
            for source in ('fanarttv', 'theaudiodb'):
                cached = db_cache.get_cached_artwork('artist', mbid, source, art_type)
                if cached:
                    url = cached[0].get('url', '')
                    if url:
                        result[art_type] = url
                        break
            if art_type in result:
                break

    return result


def _cache_artist_art(mbid: str, source: str, art: Dict[str, List[dict]], ttl_hours: int) -> None:
    """Cache one provider's art for an artist, leaving out Fanart.tv's nested album art."""
    from lib.data.database import cache as db_cache

    for art_type, artworks in art.items():
        if art_type != 'albums' and artworks:
            db_cache.cache_artwork('artist', mbid, source, art_type, artworks, None, ttl_hours)


def fetch_and_cache_artist_artwork(
    mbids: List[str],
    abort_flag,
    cached_artist_data: Optional[dict] = None,
) -> Optional[dict]:
    """Fetch and cache artist art from Fanart.tv and AudioDB; returns AudioDB's artist record."""
    from lib.data.api.fanarttv import ApiFanarttv
    from lib.data.api.audiodb import get_audiodb
    from lib.data.database import cache as db_cache

    ttl_hours = db_cache.get_fanarttv_cache_ttl_hours()
    fanart_api = ApiFanarttv()
    audiodb = get_audiodb()
    artist_data = cached_artist_data

    for mbid in mbids:
        if abort_flag and abort_flag.is_requested():
            return artist_data

        marker = db_cache.get_cached_artwork(
            'artist', mbid, 'system', '_full_fetch_complete'
        )
        if marker is not None:
            continue

        complete = True
        try:
            _cache_artist_art(mbid, 'fanarttv', fanart_api.get_artist_artwork(mbid, abort_flag),
                              ttl_hours)
        except Exception as e:
            complete = False
            log("Service", f"Fanart.tv artist fetch error for {mbid}: {e}", xbmc.LOGWARNING)

        try:
            tadb_artist = get_cached_artist(SOURCE_AUDIODB, mbid=mbid)
            if not tadb_artist:
                tadb_artist = audiodb.get_artist(mbid, abort_flag)
                if tadb_artist:
                    tadb_name = tadb_artist.get('strArtist', '')
                    cache_artist(SOURCE_AUDIODB, tadb_artist, mbid=mbid, name=tadb_name)

            if tadb_artist:
                if not artist_data:
                    artist_data = tadb_artist
                _cache_artist_art(mbid, 'theaudiodb',
                                  audiodb.get_artist_artwork_from_data(tadb_artist), ttl_hours)
        except Exception as e:
            complete = False
            log("Service", f"TheAudioDB artist fetch error for {mbid}: {e}", xbmc.LOGWARNING)

        if complete:
            db_cache.cache_artwork(
                'artist', mbid, 'system', '_full_fetch_complete',
                [{'marker': 'complete'}], None, ttl_hours
            )

    return artist_data


class MusicOnlineResult:
    """Result container for fetch_artist_online_data."""
    __slots__ = ('bio', 'fanart_urls', 'artist_art', 'mbid')

    def __init__(
        self,
        bio: str,
        fanart_urls: List[str],
        artist_art: Dict[str, str],
        mbid: str,
    ):
        self.bio = bio
        self.fanart_urls = fanart_urls
        self.artist_art = artist_art
        self.mbid = mbid


def _fetch_source(label: str, fetch, *, skip: bool = False) -> Optional[dict]:
    """Run one provider call: {} when the provider has nothing, None when skipped or failed."""
    if skip:
        return None
    try:
        return fetch() or {}
    except Exception as e:
        log("Service", f"{label} fetch error: {e}", xbmc.LOGDEBUG)
        return None


def _as_summary(text: Optional[str]) -> Optional[dict]:
    """Wikipedia answers with bare text, the cache stores dicts."""
    return {'summary': text} if text else None


def _fetch_and_cache_artist_metadata(
    mbid: str,
    name: str,
    *,
    abort_flag=None,
) -> str:
    """Fetch and cache AudioDB's artist record unless one is cached; returns its bio."""
    from lib.data.api.audiodb import get_audiodb

    if get_cached_artist(SOURCE_AUDIODB, mbid=mbid) is None:
        audiodb_data = _fetch_source("AudioDB artist metadata",
                                     lambda: get_audiodb().get_artist(mbid, abort_flag))
        if audiodb_data is not None:
            cache_artist(SOURCE_AUDIODB, audiodb_data, mbid=mbid, name=name)

    return get_best_artist_bio(mbid=mbid, name=name)


def fetch_artist_online_data(
    artist_name: str,
    *,
    mbids: Optional[List[str]] = None,
    album: Optional[str] = None,
    track: Optional[str] = None,
    abort_flag=None,
) -> Optional[MusicOnlineResult]:
    """Fetch an artist's bio and artwork once its MBIDs resolve; None on abort or no MBID."""
    resolved_mbids, artist_data = resolve_artist_mbids(
        artist_name, mbids=mbids, album=album, track=track, abort_flag=abort_flag
    )

    if abort_flag and abort_flag.is_requested():
        return None

    if not resolved_mbids:
        return None

    primary_mbid = resolved_mbids[0]
    primary_name = artist_name.split(MULTI_VALUE_SEP)[0].strip()

    if artist_data:
        cache_artist(SOURCE_AUDIODB, artist_data, mbid=primary_mbid, name=primary_name)
    else:
        # an MBID-only cached entry gains its name key
        existing = get_cached_artist(SOURCE_AUDIODB, mbid=primary_mbid)
        if existing:
            cache_artist(SOURCE_AUDIODB, existing, mbid=primary_mbid, name=primary_name)

    fanart_urls = read_cached_fanart(resolved_mbids)

    if not fanart_urls:
        artist_data = fetch_and_cache_artist_artwork(
            resolved_mbids, abort_flag, artist_data
        )
        if abort_flag and abort_flag.is_requested():
            return None
        fanart_urls = read_cached_fanart(resolved_mbids)

    bio = get_best_artist_bio(mbid=primary_mbid, name=primary_name)
    if not bio:
        bio = _fetch_and_cache_artist_metadata(
            primary_mbid, primary_name, abort_flag=abort_flag
        )

    artist_art = read_cached_artist_art(resolved_mbids)

    return MusicOnlineResult(bio=bio, fanart_urls=fanart_urls, artist_art=artist_art,
                             mbid=primary_mbid)


def _fetch_play_counts(artist: str, track: str, audiodb: Optional[dict], abort_flag) -> None:
    """Fetch and cache a track's play counts unless cached or AudioDB has no recording id."""
    recording = (audiodb or {}).get('strMusicBrainzID')
    if not recording or get_cached_track(SOURCE_LISTENBRAINZ, artist, track) is not None:
        return
    from lib.data.api.listenbrainz import get_listenbrainz
    counts = _fetch_source(
        "ListenBrainz play counts",
        lambda: get_listenbrainz().get_recording_popularity(recording, abort_flag))
    if counts is not None:
        cache_track(SOURCE_LISTENBRAINZ, counts, artist, track)


def fetch_track_online_data(
    artist: str,
    track: str,
    *,
    abort_flag=None,
) -> Optional[dict]:
    """Fetch and cache track metadata from Wikipedia and AudioDB, and ListenBrainz play counts."""
    if not artist or not track:
        return None

    lang = KodiSettings.online_metadata_language()
    cached_wiki = get_cached_track(SOURCE_WIKIPEDIA, artist, track, lang=lang)
    cached_audiodb = get_cached_track(SOURCE_AUDIODB, artist, track)
    if cached_wiki is not None and cached_audiodb is not None:
        _fetch_play_counts(artist, track, cached_audiodb, abort_flag)
        return cached_wiki or cached_audiodb or None

    from lib.data.api.audiodb import get_audiodb
    from lib.data.api.wikipedia import ApiWikipedia

    with ThreadPoolExecutor(max_workers=2) as executor:
        wiki_future = executor.submit(
            _fetch_source, "Wikipedia track",
            lambda: _as_summary(ApiWikipedia().get_track_summary(artist, track, lang=lang,
                                                                 abort_flag=abort_flag)),
            skip=cached_wiki is not None)
        audiodb_future = executor.submit(
            _fetch_source, "AudioDB track",
            lambda: get_audiodb().search_track(artist, track, abort_flag),
            skip=cached_audiodb is not None)
        wiki_data = wiki_future.result()
        audiodb_data = audiodb_future.result()

    if wiki_data is not None:
        cache_track(SOURCE_WIKIPEDIA, wiki_data, artist, track, lang=lang)
    if audiodb_data is not None:
        cache_track(SOURCE_AUDIODB, audiodb_data, artist, track)
    _fetch_play_counts(artist, track, cached_audiodb or audiodb_data, abort_flag)

    return cached_wiki or wiki_data or cached_audiodb or audiodb_data or None


def fetch_album_online_data(
    artist: str,
    album: str,
    *,
    mbid: str = '',
    abort_flag=None,
) -> Optional[dict]:
    """Fetch and cache album metadata from Wikipedia and AudioDB."""
    if not artist or not album:
        return None

    album = strip_reissue(album)
    lang = KodiSettings.online_metadata_language()
    cached_wiki = get_cached_album(SOURCE_WIKIPEDIA, artist=artist, album=album, lang=lang)
    cached_audiodb = get_cached_album(SOURCE_AUDIODB, artist=artist, album=album, mbid=mbid)
    if cached_wiki is not None and cached_audiodb is not None:
        return cached_wiki or cached_audiodb or None

    from lib.data.api.audiodb import get_audiodb
    from lib.data.api.wikipedia import ApiWikipedia

    with ThreadPoolExecutor(max_workers=2) as executor:
        wiki_future = executor.submit(
            _fetch_source, "Wikipedia album",
            lambda: _as_summary(ApiWikipedia().get_album_summary(artist, album, lang=lang,
                                                                 abort_flag=abort_flag)),
            skip=cached_wiki is not None)
        audiodb_future = executor.submit(
            _fetch_source, "AudioDB album",
            lambda: (get_audiodb().get_album(mbid, abort_flag) if mbid
                     else get_audiodb().search_album(artist, album, abort_flag)),
            skip=cached_audiodb is not None)
        wiki_data = wiki_future.result()
        audiodb_data = audiodb_future.result()

    if wiki_data is not None:
        cache_album(SOURCE_WIKIPEDIA, wiki_data, artist=artist, album=album, lang=lang)
    if audiodb_data is not None:
        cache_album(SOURCE_AUDIODB, audiodb_data, artist=artist, album=album, mbid=mbid)

    return cached_wiki or wiki_data or cached_audiodb or audiodb_data or None


def _description(wikipedia: Optional[dict], audiodb: Optional[dict]) -> str:
    """Track or album description, Wikipedia's before AudioDB's; '' when neither has one."""
    summary = (wikipedia or {}).get('summary')
    if summary or not audiodb:
        return summary or ''
    return (audiodb.get(audiodb_text_field('strDescription'))
            or audiodb.get('strDescriptionEN') or '')


def _tags(audiodb: Optional[dict]) -> str:
    """AudioDB's genre, style, mood and theme as one multi-value string, each once."""
    values = [(audiodb or {}).get(key) for key in ('strGenre', 'strStyle', 'strMood', 'strTheme')]
    # AudioDB fills an unset field with dots
    return join_multi(list(dict.fromkeys(v for v in values if v and v.strip('. '))))


def extract_track_properties(artist: str, track: str) -> Dict[str, str]:
    """Extract displayable properties from cached track data."""
    lang = KodiSettings.online_metadata_language()
    audiodb = get_cached_track(SOURCE_AUDIODB, artist, track)
    counts = get_cached_track(SOURCE_LISTENBRAINZ, artist, track) or {}
    props = {
        'Wiki': _description(get_cached_track(SOURCE_WIKIPEDIA, artist, track, lang=lang), audiodb),
        'Tags': _tags(audiodb),
        'Listeners': format_number(counts.get('total_user_count')),
        'Playcount': format_number(counts.get('total_listen_count')),
    }
    return {name: value for name, value in props.items() if value}


def _find_artist_mbid(name: str) -> str:
    """Find artist MBID in library, else at AudioDB, caching its record; '' if neither has it."""
    from lib.data.api.audiodb import get_audiodb
    from lib.kodi.library import library_artist_mbid

    mbid = library_artist_mbid(name)
    if mbid:
        return mbid
    record = get_cached_artist(SOURCE_AUDIODB, name=name)
    if record is None:
        record = get_audiodb().search_artist(name) or {}
        cache_artist(SOURCE_AUDIODB, record, mbid=record.get('strMusicBrainzID') or '', name=name)
    return record.get('strMusicBrainzID') or ''


def _get_similar_artists(mbid: str) -> Optional[dict]:
    """Get an artist's similar-artist block from cache, else from ListenBrainz, caching it."""
    from lib.data.api.listenbrainz import get_listenbrainz

    similar = get_cached_artist_list('similar', SOURCE_LISTENBRAINZ, mbid)
    if similar is None:
        similar = get_listenbrainz().get_similar_artists(mbid)
        if similar is not None:
            cache_artist_list('similar', SOURCE_LISTENBRAINZ, mbid, similar,
                              bool(_similar_names(similar)))
    return similar


def get_similar_artist_names(artist_name: str) -> List[str]:
    """Get similar artist names, closest first; empty when a provider can't be reached."""
    primary_name = artist_name.split(MULTI_VALUE_SEP)[0].strip()
    if not primary_name:
        return []
    try:
        mbid = _find_artist_mbid(primary_name)
        return _similar_names(_get_similar_artists(mbid)) if mbid else []
    except Exception as e:
        log("Service", f"Similar artists fetch error for {primary_name}: {e}", xbmc.LOGWARNING)
        return []


def extract_album_properties(artist: str, album: str, *, mbid: str = '',
                             artist_mbid: str = '') -> Dict[str, str]:
    """Extract displayable properties from cached album data."""
    props: Dict[str, str] = {}

    album = strip_reissue(album)
    lang = KodiSettings.online_metadata_language()
    audiodb_data = get_cached_album(SOURCE_AUDIODB, artist=artist, album=album, mbid=mbid)
    wiki = _description(
        get_cached_album(SOURCE_WIKIPEDIA, artist=artist, album=album, lang=lang), audiodb_data)
    if wiki:
        props['Wiki'] = wiki

    tags = _tags(audiodb_data)
    if tags:
        props['Tags'] = tags

    if isinstance(audiodb_data, dict):
        label = audiodb_data.get('strLabel') or ''
        if label:
            props['Label'] = label

    year = _album_year(album, artist_mbid, audiodb_data)
    if year:
        props['Year'] = year

    return props


def _dated_albums(data: Optional[dict]) -> List[Tuple[str, str]]:
    """Release date and title of albums in a MusicBrainz search, oldest first, undated as 9999."""
    groups = data.get('release-groups') if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return []
    return sorted((g.get('first-release-date') or '9999', g['title'])
                  for g in groups if isinstance(g, dict) and g.get('title'))


def _newest_album_titles(data: Optional[dict]) -> List[str]:
    """Studio album titles from a MusicBrainz search, newest ten in release order, undated last."""
    return [title for _, title in _dated_albums(data)[-_LIST_SIZE:]]


def _release_year(date: Optional[str]) -> str:
    """Year of a release date; '' when it has none."""
    match = _YEAR.match(date or '')
    return match.group() if match else ''


def _album_year(album: str, artist_mbid: str, audiodb: Optional[dict]) -> str:
    """Year of an album's first release, MusicBrainz's before AudioDB's; '' when neither has it."""
    name = normalize(album)
    studio = get_cached_artist_list('discography', SOURCE_MUSICBRAINZ, artist_mbid)
    years = [_release_year(date) for date, title in _dated_albums(studio)
             if name and normalize(title) == name]
    return (years[0] if years else '') or _release_year((audiodb or {}).get('intYearReleased'))


def _similar_names(data: Optional[dict]) -> List[str]:
    """Artist names from a ListenBrainz similar-artist block, closest first."""
    artists = data.get('artists') if isinstance(data, dict) else None
    if not isinstance(artists, list):
        return []
    return [a['name'] for a in artists if isinstance(a, dict) and a.get('name')]


def fetch_artist_lists(mbid: str, *, abort_flag=None) -> Tuple[List[str], List[str]]:
    """Fetch and cache an artist's newest studio albums and similar artists, ten of each at most."""
    albums = get_cached_artist_list('discography', SOURCE_MUSICBRAINZ, mbid)
    similar = get_cached_artist_list('similar', SOURCE_LISTENBRAINZ, mbid)
    if albums is None or similar is None:
        from lib.data.api.listenbrainz import get_listenbrainz
        from lib.data.api.musicbrainz import get_musicbrainz

        with ThreadPoolExecutor(max_workers=2) as executor:
            albums_future = executor.submit(
                _fetch_source, "MusicBrainz albums",
                lambda: get_musicbrainz().get_studio_albums(mbid, abort_flag),
                skip=albums is not None)
            similar_future = executor.submit(
                _fetch_source, "ListenBrainz similar artists",
                lambda: get_listenbrainz().get_similar_artists(mbid, abort_flag),
                skip=similar is not None)
            fetched_albums = albums_future.result()
            fetched_similar = similar_future.result()

        if abort_flag and abort_flag.is_requested():
            return [], []
        if fetched_albums is not None:
            albums = fetched_albums
            cache_artist_list('discography', SOURCE_MUSICBRAINZ, mbid, albums,
                              bool(_newest_album_titles(albums)))
        if fetched_similar is not None:
            similar = fetched_similar
            cache_artist_list('similar', SOURCE_LISTENBRAINZ, mbid, similar,
                              bool(_similar_names(similar)))

    return _newest_album_titles(albums), _similar_names(similar)[:_LIST_SIZE]


def fill_artist_lists(props: Dict[str, Optional[str]], prefix: str, albums: List[str],
                      similar: List[str]) -> None:
    """Fill the Artist.Discography.N.Name and .Similar.N.Name properties, blanking unused slots."""
    for group, names in (('Discography', albums), ('Similar', similar)):
        for i in range(_LIST_SIZE):
            props[f"{prefix}Artist.{group}.{i + 1}.Name"] = names[i] if i < len(names) else ""


def fill_artist_online_props(
    props: Dict[str, Optional[str]],
    prefix: str,
    result: MusicOnlineResult,
    *,
    name: Optional[str] = None,
) -> None:
    """Fill {prefix}Artist.* from a resolved result; pass name to add .Name."""
    ap = f"{prefix}Artist."
    if name is not None:
        props[f"{ap}Name"] = name
    props[f"{ap}Bio"] = result.bio or ""
    props[f"{ap}FanArt.Count"] = str(len(result.fanart_urls))
    props[f"{ap}FanArt"] = result.fanart_urls[0] if result.fanart_urls else ""
    for art_type in ('thumb', 'clearlogo', 'banner'):
        key = art_type[0].upper() + art_type[1:]
        props[f"{ap}{key}"] = result.artist_art.get(art_type, '')


def fill_track_online_props(
    props: Dict[str, Optional[str]],
    prefix: str,
    artist: str,
    track: str,
    *,
    abort_flag=None,
) -> None:
    """Fetch track data, fill the Track.* properties, blanking what isn't found."""
    fetch_track_online_data(artist, track, abort_flag=abort_flag)
    found = extract_track_properties(artist, track)
    for name in _TRACK_PROPS:
        props[f"{prefix}Track.{name}"] = found.get(name, "")


def fill_album_online_props(
    props: Dict[str, Optional[str]],
    prefix: str,
    artist: str,
    album: str,
    *,
    artist_mbid: str = '',
    abort_flag=None,
) -> None:
    """Fetch album data, fill the Album.* properties, blanking what isn't found."""
    fetch_album_online_data(artist, album, abort_flag=abort_flag)
    found = extract_album_properties(artist, album, artist_mbid=artist_mbid)
    for name in _ALBUM_PROPS:
        props[f"{prefix}Album.{name}"] = found.get(name, "")
