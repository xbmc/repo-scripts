"""Search window (Custom_1112) online rows: build the source URLs for the current term (roadmap item 4b, 2026-10-17).

    action=search_prepare     (Custom_1112_Search.xml onload)

TMDb Helper returns without closing the directory when a search has no results; a list pointed at such a URL makes
Kodi pop "Choose action / Play with ...". So each online source is checked first (Files.GetDirectory, which also
warms TMDb Helper's cache) and its URL is published in Window(Home).Property(Madnox.Search.<key>) only when it has
results. Rows read their <content> from those properties; an empty property = no request, no row. The term is
URL-encoded here, so spaces and & are safe.
"""
import json
import threading
import time
from urllib.parse import quote_plus

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import url_values

HOME = xbmcgui.Window(10000)
PROP = 'Madnox.Search.'
TMDB = 'plugin://plugin.video.themoviedb.helper/?info=search&tmdb_type={}&query={}&widget=true'
SOURCES = {
    'movie': ('plugin.video.themoviedb.helper', lambda q: TMDB.format('movie', q)),
    'tv': ('plugin.video.themoviedb.helper', lambda q: TMDB.format('tv', q)),
    'person': ('plugin.video.themoviedb.helper', lambda q: TMDB.format('person', q)),
    'youtube': ('plugin.video.youtube', lambda q: f'plugin://plugin.video.youtube/kodion/search/query/?q={q}'),
}


def _log(msg, level=xbmc.LOGINFO):
    xbmc.log(f'[Madnox Search] {msg}', level)


def _youtube_allowed():
    """The YouTube row reads YouTube's own API key setting, so the user is asked once first (kodi-review 2026-12-16).
    Skin bools SearchYouTube (yes) / SearchYouTubeAsked; a Skin settings reset asks again."""
    if xbmc.getCondVisibility('Skin.HasSetting(SearchYouTube)'):
        return True
    if xbmc.getCondVisibility('Skin.HasSetting(SearchYouTubeAsked)'):
        return False
    xbmc.executebuiltin('Skin.SetBool(SearchYouTubeAsked)')
    text = xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(32619)
    if xbmcgui.Dialog().yesno('YouTube', text):
        xbmc.executebuiltin('Skin.SetBool(SearchYouTube)')
        return True
    return False


def _youtube_has_key():
    """YouTube without the user's own API key pops a 'key requirement' dialog on every search (seen in Omega
    2026-10-18), so the row is only probed when a key is set (add-on setting or api_keys.json). Read-only."""
    try:
        if xbmcaddon.Addon('plugin.video.youtube').getSetting('youtube.api.key').strip():
            return True
    except RuntimeError:
        return False
    path = xbmcvfs.translatePath('special://profile/addon_data/plugin.video.youtube/api_keys.json')
    try:
        with open(path, encoding='utf-8') as f:
            return bool(json.load(f).get('keys', {}).get('user', {}).get('api_key', '').strip())
    except (OSError, ValueError, AttributeError):
        return False


def _has_results(url):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetDirectory', 'params': {'directory': url, 'media': 'video'}}
    try:
        res = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        return bool(res.get('result', {}).get('files'))
    except ValueError:
        return False


RECENT = 'SearchRecent{}'   # 4d: SearchRecent1 = current term, 2-6 = the 5 chips
RECENT_SLOTS = 6


def _set_skin_string(name, value):
    if value:
        value = value.replace('\\', '\\\\').replace('"', '\\"')
        xbmc.executebuiltin(f'Skin.SetString({name},"{value}")', True)
    else:
        xbmc.executebuiltin(f'Skin.Reset({name})', True)


def _remember(term):
    """Move term to the front of the recent list (case-insensitive dedupe)."""
    terms = [xbmc.getInfoLabel(f'Skin.String({RECENT.format(i)})') for i in range(1, RECENT_SLOTS + 1)]
    terms = [term] + [t for t in terms if t and t.lower() != term.lower()]
    for i in range(RECENT_SLOTS):
        _set_skin_string(RECENT.format(i + 1), terms[i] if i < len(terms) else '')


LOADING = PROP + 'Loading'
LOADING_MIN = 2.0  # seconds: time for the library rows to start loading the new filter


def run(params=None):
    params = params or {}
    if params.get('clear_recent'):
        for i in range(2, RECENT_SLOTS + 1):
            _set_skin_string(RECENT.format(i), '')
        return
    # The result rows hide at 0 items, and a hidden list stops updating (Kodi): with the term published after the
    # window opens, a row that loaded the "pending" filter would stay hidden for good. Madnox.Search.Loading keeps
    # every row visible while a search is prepared, so each one loads the new filter (Includes.xml, 2026-12-16).
    HOME.setProperty(LOADING, 'true')
    started = time.monotonic()
    try:
        _run(params)
    finally:
        left = LOADING_MIN - (time.monotonic() - started)
        if left > 0:
            xbmc.Monitor().waitForAbort(left)
        HOME.clearProperty(LOADING)


def _run(params):
    slot = params.get('recent', '')
    if slot.isdigit():
        _set_skin_string('SearchTerm', xbmc.getInfoLabel(f'Skin.String({RECENT.format(slot)})'))
    term = xbmc.getInfoLabel('Skin.String(SearchTerm)').strip()
    if term:
        # first, so the library rows (Madnox.Xsp.SearchTerm in their xsp filters) can load at once
        url_values.publish('SearchTerm', term)
        _remember(term)
    else:
        url_values.clear('SearchTerm')
    for key in SOURCES:
        HOME.clearProperty(PROP + key)
    if not term:
        # term cleared from the Modern pill's keyboard (4c fix 2026-10-18): close the empty window
        HOME.clearProperty(PROP + 'Term')
        if xbmc.getCondVisibility('Window.IsActive(1112)'):
            xbmc.executebuiltin('Action(Close)')
        return
    encoded = quote_plus(term)
    HOME.setProperty(PROP + 'Term', term)
    # asked here, before the threads, so the one-time question is a normal modal dialog
    youtube_ok = (xbmc.getCondVisibility('System.AddonIsEnabled(plugin.video.youtube)') and _youtube_allowed()
                  and _youtube_has_key())

    def check(key, addon, build):
        if not xbmc.getCondVisibility(f'System.AddonIsEnabled({addon})'):
            return
        if key == 'youtube' and not youtube_ok:
            _log('youtube: skipped (not allowed or no API key set)', xbmc.LOGDEBUG)
            return
        url = build(encoded)
        found = _has_results(url)
        # a newer search started meanwhile: don't publish a stale URL
        if found and HOME.getProperty(PROP + 'Term') == term:
            HOME.setProperty(PROP + key, url)
        # never the search term itself: users post kodi.log publicly (kodi-review 2026-12-16)
        _log(f'{key}: {"results" if found else "none"}', xbmc.LOGDEBUG)

    threads = [threading.Thread(target=check, args=(k, a, b)) for k, (a, b) in SOURCES.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
