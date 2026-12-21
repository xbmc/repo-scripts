import json
import os
import time
from urllib.parse import quote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import settings_search

# Collection completion (2026-11-07, handoff item 13 #8). Mock-up: madnox_collection_completion_mock.html
#   action=collection_scan   : for every movie set, ask TMDb Helper for the TMDb collection, count owned vs released
#                              parts, and store the result as custom art on the set (read per poster by the skin):
#                              mxcco owned, mxcct total released, mxccp percent (step 10), mxccd "1" when complete,
#                              mxccm missing titles. Cache: addon_data/script.skin.madnox/collections.json
#   action=collection_clear  : removes those art keys again (setting switched Off)
#   action=collection_cycle  : settings row Off / Incomplete only / All (scan on enable, clear on Off)
#   action=collection_open   : entering a set folder: if it has missing films, swap to the plugin listing (C1)
# Plugin listing (plugin.py, mode=set&setid=N): owned films as real library items + missing/unreleased films
# as TMDb Helper items (dimmed by the skin's TMDbNotInLibrary expression), in release order.

TAG = '[collection_completion]'
TMDB = 'plugin://plugin.video.themoviedb.helper/'
KEYS = ('mxcco', 'mxcct', 'mxccp', 'mxccd', 'mxccm')
S = settings_search.S
settings_search.FALLBACK.update({
    32357: 'Collection completion', 32363: 'Checking collections...', 32364: '%d collections checked',
    32365: 'Needs TMDb Helper', 32367: 'Collection completion removed',
})


def rpc(method, params=None):
    r = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}})))
    return r.get('result') or {}


def cache_path():
    d = xbmcvfs.translatePath('special://profile/addon_data/script.skin.madnox/')
    if not os.path.isdir(d):
        os.makedirs(d)
    return os.path.join(d, 'collections.json')


def load_cache():
    try:
        with open(cache_path(), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def library_movies():
    """tmdb id -> movieid, and setid -> [tmdb ids]"""
    res = rpc('VideoLibrary.GetMovies', {'properties': ['uniqueid', 'setid']})
    by_tmdb, by_set = {}, {}
    for m in res.get('movies', []):
        t = (m.get('uniqueid') or {}).get('tmdb')
        if not t:
            continue
        by_tmdb[str(t)] = m['movieid']
        if m.get('setid'):
            by_set.setdefault(m['setid'], []).append(str(t))
    return by_tmdb, by_set


def library_untagged():
    """setid -> {(title, year)} of the set's films that have no TMDb id (matched to collection parts by name)."""
    res = rpc('VideoLibrary.GetMovies', {'properties': ['uniqueid', 'setid', 'title', 'year']})
    out = {}
    for m in res.get('movies', []):
        if m.get('setid') and not (m.get('uniqueid') or {}).get('tmdb'):
            out.setdefault(m['setid'], set()).add(((m.get('title') or '').lower(), str(m.get('year') or '')))
    return out


def _owned_part(p, by_tmdb, untagged):
    return p['tmdb_id'] in by_tmdb or ((p.get('title') or '').lower(), str(p.get('year') or '')) in untagged


def collection_parts(tmdb_id):
    """TMDb Helper details for one movie -> (collection id, [parts], answered) via its set.N.* properties.
    answered is False when TMDb Helper gave nothing back (not reachable, network), True when it knows the film."""
    path = TMDB + '?info=details&tmdb_type=movie&tmdb_id=%s' % tmdb_id
    res = rpc('Files.GetDirectory', {'directory': path, 'media': 'video', 'properties': ['customproperties']})
    files = res.get('files') or []
    if not files:
        return None, [], False
    p = files[0].get('customproperties') or {}
    cid = p.get('set.tmdb_id')
    if not cid:
        return None, [], True
    parts, i = [], 1
    while p.get('set.%d.tmdb_id' % i):
        parts.append({'tmdb_id': p['set.%d.tmdb_id' % i], 'title': p.get('set.%d.title' % i, ''),
                      'premiered': p.get('set.%d.premiered' % i, ''), 'year': p.get('set.%d.year' % i, '')})
        i += 1
    parts.sort(key=lambda x: x['premiered'] or '9999')
    return cid, parts, True


def scan(params):
    if not xbmc.getCondVisibility('System.AddonIsEnabled(plugin.video.themoviedb.helper)'):
        xbmcgui.Dialog().notification(S(32357), S(32365), xbmcgui.NOTIFICATION_WARNING)
        return
    today = time.strftime('%Y-%m-%d')
    by_tmdb, by_set = library_movies()
    untagged_by_set = library_untagged()
    sets = rpc('VideoLibrary.GetMovieSets', {'properties': ['art']}).get('sets', [])
    bar = xbmcgui.DialogProgressBG()
    bar.create(S(32357), S(32363))
    old = load_cache()  # a set whose lookup fails this time keeps its earlier result
    cache, done, unmatched, writes = {}, 0, [], []
    changed = []
    try:
        for n, s in enumerate(sets):
            if xbmc.Monitor().abortRequested():
                return  # Kodi is closing: keep the saved results instead of a partial pass
            bar.update(int(n * 100 / max(1, len(sets))), S(32357), s['label'])
            ids = by_set.get(s['setid']) or []
            cid, parts, answered = None, [], False
            for t in ids[:2]:  # first movie normally answers; second as a fallback
                cid, parts, ok = collection_parts(t)
                answered = answered or ok
                if cid:
                    break
            if not cid or not parts:
                if not answered and str(s['setid']) in old:
                    # lookup failed (TMDb Helper / network): keep the earlier result + art
                    cache[str(s['setid'])] = old[str(s['setid'])]
                    done += 1
                    continue
                writes.append((s, {k: None for k in KEYS}))
                if answered:
                    # only a set TMDb Helper knows the films of, but puts in no collection, goes to Library health
                    # ("no TMDb collection", offered to ungroup); films without a TMDb id or a failed lookup prove nothing
                    unmatched.append(s['setid'])
                continue
            untagged = untagged_by_set.get(s['setid']) or set()
            released = [p for p in parts if p['premiered'] and p['premiered'] <= today]
            owned = [p for p in parts if _owned_part(p, by_tmdb, untagged)]
            total = len({p['tmdb_id'] for p in released} | {p['tmdb_id'] for p in owned})
            missing = [p for p in released if not _owned_part(p, by_tmdb, untagged)]
            if not total:
                writes.append((s, {k: None for k in KEYS}))
                continue
            pct = int(round(len(owned) * 10.0 / total)) * 10
            art = {'mxcco': str(len(owned)), 'mxcct': str(total), 'mxccp': str(pct),
                   'mxccd': '1' if len(owned) >= total else None,
                   'mxccm': ', '.join(p['title'] for p in missing) or None}
            writes.append((s, art))
            cache[str(s['setid'])] = {'collection': cid, 'parts': parts, 'owned': len(owned), 'total': total}
            done += 1
        # Write only sets whose values changed, after the whole pass: every SetMovieSetDetails makes Kodi reload
        # an open Sets wall, so writing all 325 each run made the posters flash (2026-11-07 fix).
        changed = [(s, art) for s, art in writes if _differs(s.get('art') or {}, art)]
        for n, (s, art) in enumerate(changed):
            bar.update(int(n * 100 / max(1, len(changed))), S(32357), s['label'])
            rpc('VideoLibrary.SetMovieSetDetails', {'setid': s['setid'], 'art': art})
    finally:
        bar.close()
    xbmc.log('%s %d sets changed' % (TAG, len(changed)), xbmc.LOGINFO)
    cache['_unmatched'] = unmatched  # read by Library health (sets with no TMDb collection)
    with open(cache_path(), 'w', encoding='utf-8') as f:
        json.dump(cache, f)
    xbmc.log('%s %d of %d sets matched' % (TAG, done, len(sets)), xbmc.LOGINFO)
    if params.get('silent') != 'true':
        xbmcgui.Dialog().notification(S(32357), S(32364) % done, xbmcgui.NOTIFICATION_INFO)
    if changed:
        xbmc.executebuiltin('Container.Refresh')


def _differs(current, wanted):
    """current = set art from JSON-RPC (custom values come back as image://<url-encoded>/)."""
    from urllib.parse import unquote
    for k, v in wanted.items():
        have = current.get(k)
        if have and have.startswith('image://'):
            have = unquote(have[8:].rstrip('/'))
        if (have or None) != v:
            return True
    return False


def clear_set(setid):
    rpc('VideoLibrary.SetMovieSetDetails', {'setid': setid, 'art': {k: None for k in KEYS}})


def clear(params):
    for s in rpc('VideoLibrary.GetMovieSets', {'properties': ['art']}).get('sets', []):
        if any(k in (s.get('art') or {}) for k in KEYS):
            clear_set(s['setid'])
    try:
        os.remove(cache_path())
    except OSError:
        pass
    xbmcgui.Dialog().notification(S(32357), S(32367), xbmcgui.NOTIFICATION_INFO)
    xbmc.executebuiltin('Container.Refresh')


def open_set(params):
    """Timer hook: the Videos window just entered videodb://movies/sets/<id>/."""
    path = params.get('path', '')
    try:
        setid = int(path.split('videodb://movies/sets/')[1].split('/')[0])
    except (IndexError, ValueError):
        return
    entry = load_cache().get(str(setid))
    if not entry or len(entry['parts']) <= entry['owned']:
        return
    # Container.Update(...,replace) wipes the history (Back would leave Videos), so push normally and, when Back
    # from the plugin listing lands on the plain set folder again, step straight back to the Sets wall.
    home = xbmcgui.Window(10000)
    last = home.getProperty('madnox.cc.open').split('|')
    away = home.getProperty(CC_AWAY) == home.getProperty('madnox.cc.open')
    if len(last) == 2 and last[0] == str(setid) and not away:  # the loop below clears the mark when its time is up
        home.clearProperty('madnox.cc.open')
        xbmc.executebuiltin('Action(ParentDir)')
        return
    mark = '%d|%d' % (setid, time.time())
    home.clearProperty(CC_AWAY)
    home.setProperty('madnox.cc.open', mark)
    xbmc.executebuiltin('Container.Update(plugin://script.skin.madnox/?mode=set&setid=%d)' % setid)
    _forget_when_left(home, setid, mark)


CC_AWAY = 'madnox.cc.away'


def _forget_when_left(home, setid, mark):
    """While the user is away from this set's listing (Home, Settings, another folder), flag the mark as away, so
    opening the same set again shows the set instead of bouncing to the Sets wall (kodi-review 2026-12-16). Coming back
    to the listing (Back from a detour) clears the flag, so Back from the list still steps to the Sets wall
    (kodi-review 2026-12-17)."""
    from resources.lib.gui_labels import info
    mon = xbmc.Monitor()
    set_path = 'videodb://movies/sets/%d/' % setid
    idle = 0
    while idle < 7200 and not mon.waitForAbort(0.5):  # 1 h at 0.5 s; playback does not count (kodi-review 2026-12-18)
        if home.getProperty('madnox.cc.open') != mark:
            return  # Back already used the mark (open_set cleared it)
        if xbmc.getCondVisibility('Window.IsActive(fullscreenvideo)'):
            continue  # playing a film from the listing is not leaving it
        idle += 1
        path = info('Container.FolderPath') if xbmc.getCondVisibility('Window.IsActive(Videos)') else 'away'
        if path.startswith('plugin://script.skin.madnox/') and ('setid=%d' % setid) in path:
            home.clearProperty(CC_AWAY)  # on the listing, also after coming back to it
        elif path and not path.startswith(set_path):
            home.setProperty(CC_AWAY, mark)  # elsewhere: opening this set again must not bounce
    if home.getProperty('madnox.cc.open') == mark:
        home.clearProperty('madnox.cc.open')
        home.clearProperty(CC_AWAY)


def cycle(params):
    """Skin settings row 563: Off -> Incomplete sets only -> All sets -> Off."""
    cur = xbmc.getInfoLabel('Skin.String(CollectionCompletion)')
    nxt = {'': 'incomplete', 'incomplete': 'all'}.get(cur, '')
    xbmc.executebuiltin('Skin.SetString(CollectionCompletion,%s)' % nxt if nxt else 'Skin.Reset(CollectionCompletion)')
    if nxt == 'incomplete':
        scan(params)
    elif not nxt:
        clear(params)


def run(params):
    action = params.get('action')
    if action == 'collection_cycle':
        cycle(params)
    if action == 'collection_scan':
        scan(params)
    elif action == 'collection_clear':
        clear(params)
    elif action == 'collection_open':
        open_set(params)


# ---------------------------------------------------------------- plugin listing
MOVIE_PROPS = ['title', 'year', 'file', 'art', 'playcount', 'resume', 'rating', 'plot', 'runtime', 'genre',
               'premiered', 'uniqueid', 'mpaa', 'tagline', 'studio', 'director', 'lastplayed', 'votes', 'dateadded']


def list_set(handle, setid):
    import xbmcplugin
    entry = load_cache().get(str(setid)) or {}
    by_tmdb, _ = library_movies()
    today = time.strftime('%Y-%m-%d')
    details = rpc('VideoLibrary.GetMovieSetDetails',
                  {'setid': setid, 'movies': {'properties': MOVIE_PROPS}}).get('setdetails', {})
    name = details.get('label', '')
    tmdb_items = {}
    if entry.get('collection'):
        res = rpc('Files.GetDirectory', {'directory': TMDB + '?info=collection&tmdb_type=collection&tmdb_id=%s' % entry['collection'],
                                         'media': 'video', 'properties': ['title', 'year', 'art', 'plot', 'rating', 'premiered', 'genre', 'runtime']})
        for f in res.get('files') or []:
            t = f.get('file', '').split('tmdb_id=')[-1]
            tmdb_items[t] = f
    # The set's own films always show (also ones the TMDb collection does not list, or with no TMDb id);
    # TMDb parts add only what none of them match.
    owned = details.get('movies') or []
    have = {str((m.get('uniqueid') or {}).get('tmdb')) for m in owned}
    names = {((m.get('title') or '').lower(), str(m.get('year') or '')) for m in owned}
    rows = [(m.get('premiered') or '9999', owned_item(m)) for m in owned]
    for p in entry.get('parts', []):
        if p['tmdb_id'] in have or ((p.get('title') or '').lower(), str(p.get('year') or '')) in names:
            continue
        mid = by_tmdb.get(p['tmdb_id'])  # owned, but filed outside this set
        m = rpc('VideoLibrary.GetMovieDetails', {'movieid': mid, 'properties': MOVIE_PROPS}).get('moviedetails') if mid else None
        if m:
            rows.append((m.get('premiered') or '9999', owned_item(m)))
        else:
            rows.append((p.get('premiered') or '9999', missing_item(p, tmdb_items.get(p['tmdb_id'], {}), today)))
    rows.sort(key=lambda r: r[0])
    items = [(li, False) for _, li in rows]
    for li, folder in items:
        xbmcplugin.addDirectoryItem(handle, li.getPath(), li, folder)
    xbmcplugin.setContent(handle, 'movies')
    xbmcplugin.setPluginCategory(handle, name)
    xbmcplugin.addSortMethod(handle, xbmcplugin.SORT_METHOD_UNSORTED)
    xbmcplugin.endOfDirectory(handle, cacheToDisc=False)


def owned_item(m):
    li = xbmcgui.ListItem(m['title'], path=m['file'], offscreen=True)
    tag = li.getVideoInfoTag()
    tag.setDbId(m['movieid'])
    tag.setMediaType('movie')
    tag.setTitle(m['title'])
    tag.setYear(int(m.get('year') or 0))
    tag.setPlot(m.get('plot', ''))
    tag.setTagLine(m.get('tagline', ''))
    tag.setGenres(m.get('genre') or [])
    tag.setStudios(m.get('studio') or [])
    tag.setDirectors(m.get('director') or [])
    tag.setMpaa(m.get('mpaa', ''))
    tag.setPremiered(m.get('premiered', ''))
    tag.setDuration(int(m.get('runtime') or 0))
    tag.setRating(float(m.get('rating') or 0), int(m.get('votes') or 0) if str(m.get('votes', '0')).isdigit() else 0)
    tag.setPlaycount(int(m.get('playcount') or 0))
    tag.setUniqueIDs(m.get('uniqueid') or {}, 'tmdb')
    r = m.get('resume') or {}
    if r.get('position'):
        tag.setResumePoint(r['position'], r.get('total') or 0)
    li.setArt({k: v for k, v in (m.get('art') or {}).items() if not k.startswith('mxcc')})
    li.setProperty('IsPlayable', 'true')
    return li


def missing_item(p, f, today):
    path = TMDB + '?info=play&tmdb_type=movie&tmdb_id=%s' % p['tmdb_id']
    li = xbmcgui.ListItem(p['title'], path=path, offscreen=True)
    tag = li.getVideoInfoTag()
    tag.setMediaType('movie')
    tag.setTitle(p['title'])
    if p.get('year'):
        tag.setYear(int(p['year']))
    tag.setPremiered(p.get('premiered', ''))
    tag.setPlot(f.get('plot', ''))
    tag.setGenres(f.get('genre') or [])
    tag.setDuration(int(f.get('runtime') or 0))
    tag.setUniqueIDs({'tmdb': p['tmdb_id']}, 'tmdb')
    if f.get('rating'):
        tag.setRating(float(f['rating']))
    art = {k: v for k, v in (f.get('art') or {}).items()}
    li.setArt(art)
    li.setProperty('IsPlayable', 'true')
    li.setProperty('madnox.missing', 'true')
    if not p.get('premiered') or p['premiered'] > today:
        li.setProperty('madnox.coming', p.get('year') or '?')
    return li
