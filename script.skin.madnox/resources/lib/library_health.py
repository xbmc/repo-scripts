import json
import os
import re
import time
from urllib.parse import unquote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import settings_search

# Library health page (2026-11-06, handoff open item 13 #2). action=library_health
# Read-only: scans the video library over JSON-RPC and lists problems per category:
#   missing poster / fanart / clear logo (movies, TV shows), stale paths (file outside every video source,
#   or artwork on a drive that is not there: the October X: set-art case), duplicates (same IMDb/TMDb id,
#   else same title + year), unmatched (no online id at all), movies with no trailer.
# Select a category -> list of items -> Select an item opens its info dialog. Nothing is changed.

TAG = '[library_health]'
ART_KEYS = {32172: ('poster',), 32173: ('fanart',), 32174: ('clearlogo',),
            32175: ('poster',), 32176: ('fanart',), 32177: ('clearlogo',)}
S = settings_search.S
settings_search.FALLBACK.update({
    32169: 'Library health', 32170: 'Checking the library...', 32171: 'No problems found',
    32172: 'Movies missing a poster', 32173: 'Movies missing fanart', 32174: 'Movies missing a clear logo',
    32175: 'TV shows missing a poster', 32176: 'TV shows missing fanart', 32177: 'TV shows missing a clear logo',
    32178: 'Stale paths', 32179: 'Duplicates', 32180: 'Not matched online', 32181: 'Movies with no trailer',
    32182: '%d items', 32183: 'Scan the video library for missing artwork and trailers, stale paths, duplicates and more. Picks up art and trailers already on disk and repairs links; every fix asks first.',
    32184: 'Library folder not reachable right now', 32192: 'Files not found', 32185: 'Artwork on a drive that is not connected',
    32187: 'File on disk (%s): refresh the item to pick it up',
    32188: 'Pick up %d artwork files from disk', 32189: 'Add %d artwork files that are already on disk to the library? Nothing else changes.',
    32193: 'Repair stale artwork links', 32194: 'Re-point %d links to files found on the NAS and remove %d links to files that no longer exist? Nothing else changes.',
    32195: '%d artwork links repaired', 32196: 'Finds the files where your art lives now; removes links that lead nowhere',
    32190: '%d artwork files picked up', 32191: 'Files are there, the library does not know them yet',
    32197: 'This artwork type is not in the library. If the file is on disk, use Pick up art on the right; otherwise add it (StreamWeaver). Select opens the item.',
    32198: 'Kodi cannot reach this folder right now (away from home, or the NAS is asleep). Nothing to fix when you are on the other network.',
    32199: 'The library points to a file that is gone, usually a renamed folder. Update the library or remove the item. Select opens it.',
    32200: 'Artwork linked to a drive letter that is not connected. Use Repair links on the right.',
    32201: 'The same film or show is in the library twice (same online id, or same title and year). Remove the copy you do not want.',
    32202: 'No IMDb / TMDb id, so ratings, Where to watch and TMDb extras cannot load. Refresh the item and pick the right match.',
    32203: 'No trailer in the library. If a -trailer file is next to the movie now, use Add local on the right; otherwise add one or rescrape.',
    32204: 'Writes the artwork files found on disk into the library. Asks first; nothing else changes.',
    32205: 'Pick up art (%d)', 32206: 'Repair links',
    32214: 'Trailer on disk (%s): pick it up with the button on the right', 32215: 'Add local (%d)',
    32216: 'Add %d trailer files that are already on disk to the library? Nothing else changes.',
    32368: 'Movie sets with no TMDb collection', 32369: 'TMDb does not group these films into a collection: usually an old hand-made set (Media Companion days). Select a set to open or ungroup it; the films stay in your library.',
    32370: 'Ungroup all (%d)', 32371: 'Remove %d movie sets? The films stay in the library; only the grouping goes.',
    32372: '%d sets removed', 32373: 'Ungroup this set', 32374: 'Open set', 32375: '%d films',
    32376: 'Removes these sets. The films stay in your library. Asks first.',
    32217: '%d trailers picked up', 32218: 'Writes the trailer files found next to the movies into the library. Asks first; nothing else changes.',
})
HINTS = {32172: 32197, 32173: 32197, 32174: 32197, 32175: 32197, 32176: 32197, 32177: 32197,
         32192: 32199, 32178: 32200, 32368: 32369, 32179: 32201, 32180: 32202, 32181: 32203}


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def rpc(method, params=None):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result') or {}
    except Exception as e:  # noqa: BLE001
        log('%s failed: %s' % (method, e))
        return {}


def _norm(p):
    p = (p or '').replace('\\', '/').lower()
    if p.startswith('stack://'):
        p = p[8:].split(' , ')[0]
    return p


def _art_path(url):
    # image://<urlencoded path>/  ->  path
    if url.startswith('image://'):
        url = unquote(url[8:].rstrip('/'))
    return url


DRIVES = {}
BS = chr(92)  # backslash
FOUND = {}  # id(item) + key -> (item, key, path): art files on disk that the DB does not know
TRAILERS = {}  # id(movie) -> (movie, path): trailer files on disk that the DB does not know
VIDEO_EXT = ('.mkv', '.mp4', '.avi', '.mov', '.m4v', '.webm', '.ts', '.wmv', '.mpg')


def _missing_drive(url):
    p = _art_path(url or '')
    m = re.match(r'^([a-zA-Z]):[\\/]', p)
    if not m:
        return False
    d = m.group(1).upper()
    if d not in DRIVES:
        DRIVES[d] = os.path.exists(d + ':\\')
    return not DRIVES[d]


def _on_disk(i, key):
    # Kodi only knows art from the last scan: a file added later (StreamWeaver, by hand) is on disk but not in the DB.
    f = i.get('file') or ''
    if not f or f.startswith(('plugin://', 'stack://')):
        return ''
    sep = '/' if '/' in f else '\\'
    if i['_type'] == 'tvshow':
        folder = f if f.endswith(sep) else f + sep
        names = [key]
    else:
        folder, name = f.rsplit(sep, 1)
        folder += sep
        names = [name.rsplit('.', 1)[0] + '-' + key, key]
    for n in names:
        for ext in ('.png', '.jpg'):
            if xbmcvfs.exists(folder + n + ext):
                FOUND[(id(i), key)] = (i, key, folder + n + ext)
                return S(32187) % (n + ext)
    return ''


def _trailer_on_disk(i):
    # Kodi's local trailer names: <movie file name>-trailer.<ext>, or movie-trailer.<ext> (one movie per folder).
    # One folder listing per movie (cheap over smb/nfs on a Fire TV), not an exists() per name and extension.
    f = i.get('file') or ''
    if not f or f.startswith(('plugin://', 'stack://')):
        return ''
    sep = '/' if '/' in f else BS
    folder, name = f.rsplit(sep, 1)
    folder += sep
    try:
        files = xbmcvfs.listdir(folder)[1]
    except Exception:  # noqa: BLE001
        return ''
    want = (name.rsplit('.', 1)[0] + '-trailer').lower(), 'movie-trailer'
    for n in files:
        stem, dot, ext = n.rpartition('.')
        if dot and stem.lower() in want and ('.' + ext.lower()) in VIDEO_EXT:
            TRAILERS[id(i)] = (i, folder + n)
            return S(32214) % n
    return ''


def scan():
    FOUND.clear()
    TRAILERS.clear()
    movies = rpc('VideoLibrary.GetMovies', {'properties': ['title', 'year', 'file', 'art', 'trailer', 'uniqueid', 'imdbnumber', 'setid']}).get('movies', [])
    shows = rpc('VideoLibrary.GetTVShows', {'properties': ['title', 'year', 'file', 'art', 'uniqueid', 'imdbnumber']}).get('tvshows', [])
    sets = rpc('VideoLibrary.GetMovieSets', {'properties': ['title', 'art']}).get('sets', [])
    sources = [_norm(s.get('file')) for s in rpc('Files.GetSources', {'media': 'video'}).get('sources', [])]
    sources = [s if s.endswith('/') else s + '/' for s in sources if s]

    for m in movies:
        m['_type'] = 'movie'
    for s in shows:
        s['_type'] = 'tvshow'
    for s in sets:
        s['_type'] = 'set'

    cats = []

    def art_cat(sid, items, key):
        cats.append((sid, [(i, _on_disk(i, key)) for i in items if not (i.get('art') or {}).get(key)]))

    art_cat(32172, movies, 'poster')
    art_cat(32173, movies, 'fanart')
    art_cat(32174, movies, 'clearlogo')
    art_cat(32175, shows, 'poster')
    art_cat(32176, shows, 'fanart')
    art_cat(32177, shows, 'clearlogo')

    # Live check (2026-11-06): the same library is used at home (nfs://NAS) and away (smb://TP-Share), so matching
    # sources.xml means nothing. Test each library root once; unreachable root = one row, else check every file.
    roots, stale, gone = {}, [], []
    for i in movies + shows:
        f = i.get('file') or ''
        if not f or f.startswith('plugin://'):
            continue
        f = f[8:].split(' , ')[0] if f.startswith('stack://') else f
        n = f.replace(BS, '/')
        d = n if n.endswith('/') else n.rsplit('/', 1)[0] + '/'  # the item's folder, never the file itself
        parts = d.rstrip('/').split('/')
        root = '/'.join(parts[:6] if '://' in d else parts[:2]) + '/'
        roots.setdefault(root, []).append((i, f))
    t0 = time.time()
    for root, rows in sorted(roots.items()):
        if not xbmcvfs.exists(root):
            cats.append(('%s: %s' % (S(32184), root), [(i, f) for i, f in rows]))
            continue
        for i, f in rows:
            if not xbmcvfs.exists(f if i['_type'] == 'movie' else (f if f.endswith(('/', BS)) else f + '/')):
                gone.append((i, f))
    log('live path check %.1f s, %d roots, not found: %s' % (time.time() - t0, len(roots), [f for i, f in gone[:20]]))
    cats.append((32192, gone))
    for i in movies + shows + sets:
        if any(_missing_drive(v) for v in (i.get('art') or {}).values()):
            stale.append((i, S(32185)))
    cats.append((32178, stale))

    dupes, groups = [], {}
    for kind, items in (('movie', movies), ('tvshow', shows)):
        for i in items:
            uid = i.get('uniqueid') or {}
            key = uid.get('imdb') or uid.get('tmdb') or uid.get('tvdb') or i.get('imdbnumber')
            key = ('id', key) if key else ('t', i.get('title', '').lower(), i.get('year'))
            groups.setdefault((kind,) + key, []).append(i)
    for g in groups.values():
        if len(g) > 1:
            dupes.extend((i, i.get('file', '')) for i in g)
    cats.append((32179, dupes))

    cats.append((32180, [(i, '') for i in movies + shows if not (i.get('uniqueid') or i.get('imdbnumber'))]))
    cats.append((32181, [(i, _trailer_on_disk(i)) for i in movies if not i.get('trailer')]))
    # Collection completion (item 13 #8) records sets TMDb Helper could not match; only known after a completion scan
    try:
        from resources.lib import collection_completion
        unmatched = set(collection_completion.load_cache().get('_unmatched') or [])
    except Exception:
        unmatched = set()
    counts = {}
    for m in movies:
        if m.get('setid'):
            counts[m['setid']] = counts.get(m['setid'], 0) + 1
    cats.append((32368, [(s, S(32375) % counts.get(s['setid'], 0)) for s in sets if s['setid'] in unmatched]))
    log('scanned %d movies, %d shows, %d sets; sources %s; %s' % (len(movies), len(shows), len(sets), sources,
                                                      ', '.join('%s=%d' % (c, len(r)) for c, r in cats)))
    return cats


def _item(i, detail):
    title = i.get('title') or i.get('label', '')
    if i.get('year'):
        title = '%s (%s)' % (title, i['year'])
    li = xbmcgui.ListItem(title)
    li.setLabel2(detail or i.get('file', ''))
    art = i.get('art') or {}
    li.setArt({'icon': art.get('poster') or art.get('thumb') or 'DefaultVideo.png'})
    return li


def open_item(i):
    kind, dbid = i['_type'], i.get(i['_type'] + 'id' if i['_type'] != 'set' else 'setid')
    if kind == 'set':
        xbmc.executebuiltin('ActivateWindow(Videos,videodb://movies/sets/%d/,return)' % dbid)
        return
    li = xbmcgui.ListItem(i.get('title', ''))
    tag = li.getVideoInfoTag()
    tag.setDbId(dbid)
    tag.setMediaType(kind)
    tag.setTitle(i.get('title', ''))
    li.setArt(i.get('art') or {})
    li.setPath(i.get('file', ''))
    xbmcgui.Dialog().info(li)


def ungroup(sets):
    """Removes movie sets: every film leaves the set, Kodi drops the empty set. Films stay in the library."""
    if not sets or not xbmcgui.Dialog().yesno(S(32169), S(32371) % len(sets), defaultbutton=xbmcgui.DLG_YESNO_NO_BTN):
        return False
    for s in sets:
        for m in rpc('VideoLibrary.GetMovies', {'filter': {'field': 'set', 'operator': 'is', 'value': s.get('title') or s.get('label')},
                                                 'properties': ['setid']}).get('movies', []):
            if m.get('setid') == s['setid']:
                rpc('VideoLibrary.SetMovieDetails', {'movieid': m['movieid'], 'set': ''})
        log('ungrouped set %s "%s"' % (s['setid'], s.get('title') or s.get('label')))
    xbmcgui.Dialog().notification(S(32169), S(32372) % len(sets), xbmcgui.NOTIFICATION_INFO)
    return True


def pick_up(found):
    # Write the on-disk art paths into the video DB (no rescrape, nothing else touched). Asks first, No focused.
    if not found or not xbmcgui.Dialog().yesno(S(32169), S(32189) % len(found), defaultbutton=xbmcgui.DLG_YESNO_NO_BTN):
        return False
    done = 0
    for i, key, path in found:
        if i['_type'] == 'movie':
            res = rpc('VideoLibrary.SetMovieDetails', {'movieid': i['movieid'], 'art': {key: path}})
        else:
            res = rpc('VideoLibrary.SetTVShowDetails', {'tvshowid': i['tvshowid'], 'art': {key: path}})
        if res == 'OK':
            done += 1
        else:
            log('pick up failed: %s %s %s' % (i.get('title'), key, res))
    log('picked up %d of %d art files' % (done, len(found)))
    xbmcgui.Dialog().notification(S(32169), S(32190) % done, time=4000)
    return True


def pick_up_trailers(found):
    # Write the on-disk trailer paths into the video DB (no rescrape, nothing else touched). Asks first, No focused.
    if not found or not xbmcgui.Dialog().yesno(S(32169), S(32216) % len(found), defaultbutton=xbmcgui.DLG_YESNO_NO_BTN):
        return False
    done = 0
    for i, path in found:
        res = rpc('VideoLibrary.SetMovieDetails', {'movieid': i['movieid'], 'trailer': path})
        if res == 'OK':
            done += 1
        else:
            log('trailer pick up failed: %s %s' % (i.get('title'), res))
    log('picked up %d of %d trailers' % (done, len(found)))
    xbmcgui.Dialog().notification(S(32169), S(32217) % done, time=4000)
    return True


def _sets_folder():
    res = rpc('Settings.GetSettingValue', {'setting': 'videolibrary.moviesetsfolder'})
    v = res.get('value') or ''
    return v if not v or v.endswith(('/', BS)) else v + '/'


def _dir_of(path):
    cut = max(path.rfind('/'), path.rfind(BS))
    return path[:cut + 1] if cut >= 0 else ''


def repair_plan(stale):
    # For each dead art link (drive letter not connected): look for the same file name in the item's live art folder
    # (another art key of the same item that still works), then the Movie sets folder (sets) or the item's own folder.
    # Found -> re-point; not found -> remove the dead link. Movies' "set.*" keys follow their set, so only sets are written.
    sets_root = _sets_folder()
    plan, seen = [], set()
    for i, d in stale:
        art = i.get('art') or {}
        for key, url in art.items():
            if not _missing_drive(url) or (i['_type'] != 'set' and key.startswith(('set.', 'tvshow.', 'season.'))):
                continue
            if (i['_type'], id(i), key) in seen:
                continue
            seen.add((i['_type'], id(i), key))
            old = _art_path(url)
            name = old[_dir_of(old).__len__():]
            dirs = [_dir_of(_art_path(v)) for k, v in art.items() if v and not _missing_drive(v) and _dir_of(_art_path(v))]
            if i['_type'] == 'set' and sets_root:
                dirs.append(sets_root + (i.get('title') or '') + '/')
            elif i.get('file'):
                dirs.append(_dir_of(i['file']))
            new = None
            for folder in dict.fromkeys(dirs):
                if not _missing_drive(folder + 'x') and xbmcvfs.exists(folder + name):
                    new = folder + name
                    break
            plan.append((i, key, old, new))
    return plan


def repair(stale):
    xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
    try:
        plan = repair_plan(stale)
    finally:
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
    fix = sum(1 for p in plan if p[3])
    drop = len(plan) - fix
    log('repair plan: %d re-point, %d remove; e.g. %s' % (fix, drop, [(p[0].get('title'), p[1], p[3]) for p in plan if p[3]][:3]))
    if not plan or not xbmcgui.Dialog().yesno(S(32169), S(32194) % (fix, drop), defaultbutton=xbmcgui.DLG_YESNO_NO_BTN):
        return False
    method = {'set': ('VideoLibrary.SetMovieSetDetails', 'setid'), 'movie': ('VideoLibrary.SetMovieDetails', 'movieid'),
              'tvshow': ('VideoLibrary.SetTVShowDetails', 'tvshowid')}
    done = 0
    for i, key, old, new in plan:
        m, idk = method[i['_type']]
        res = rpc(m, {idk: i[idk], 'art': {key: new}})
        if res == 'OK':
            done += 1
        else:
            log('repair failed: %s %s %s' % (i.get('title'), key, res))
        log('repair %s "%s" %s: %s -> %s' % (i['_type'], i.get('title'), key, old, new or '(removed)'))
    xbmcgui.Dialog().notification(S(32169), S(32195) % done, time=4000)
    return True


def _scan_busy():
    xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
    try:
        return scan()
    finally:
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')


ACTION_BACK = (9, 10, 92)  # parent dir, previous menu, nav back


class Picker(xbmcgui.WindowXMLDialog):
    # script-madnox-libraryhealth.xml (in the skin): list 6, Cancel 7, action button 5, hint line.
    # result: None = closed, 'action' = button 5, int = row picked
    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop('heading')
        self.items = kwargs.pop('items')
        self.action_label = kwargs.pop('action_label', '')
        self.action_hint = kwargs.pop('action_hint', '')
        self.pos = kwargs.pop('pos', 0)
        self.result = None
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.setProperty('ActionLabel', self.action_label)
        self.setProperty('ActionHint', self.action_hint)
        self.getControl(1).setLabel(self.heading)
        lst = self.getControl(6)
        lst.reset()
        lst.addItems(self.items)
        if self.pos:
            lst.selectItem(self.pos)
        self.setFocusId(6)

    def onClick(self, cid):
        if cid == 6:
            self.result = self.getControl(6).getSelectedPosition()
        elif cid == 5:
            self.result = 'action'
        self.close()

    def onAction(self, action):
        if action.getId() in ACTION_BACK:
            self.close()


def pick(heading, items, action_label='', action_hint='', pos=0):
    w = Picker('script-madnox-libraryhealth.xml', xbmcaddon.Addon('script.skin.madnox').getAddonInfo('path'), 'Default', '1080i',
               heading=heading, items=items, action_label=action_label, action_hint=action_hint, pos=pos)
    w.doModal()
    res = w.result
    del w
    return res


def _hint(sid):
    return S(HINTS[sid]) if sid in HINTS else S(32198)


def show():
    cats = _scan_busy()
    while True:
        rows = [(sid, r) for sid, r in cats if r]
        if not rows:
            xbmcgui.Dialog().ok(S(32169), S(32171))
            return
        items = []
        for sid, r in rows:
            li = xbmcgui.ListItem(S(sid) if isinstance(sid, int) else sid)
            li.setLabel2(S(32182) % len(r))
            li.setProperty('hint', _hint(sid))
            items.append(li)
        found = list(FOUND.values())
        res = pick(S(32169), items, S(32205) % len(found) if found else '', S(32204))
        if res is None:
            return
        if res == 'action':
            if pick_up(found):
                cats = _scan_busy()
            continue
        sid, r = rows[res]
        while True:
            here = [FOUND[k] for k in FOUND if any(k[0] == id(i) for i, d in r) and k[1] in ART_KEYS.get(sid, ())]
            subitems = []
            for i, d in r:
                li = _item(i, d)
                li.setProperty('hint', _hint(sid))
                subitems.append(li)
            trailers = list(TRAILERS.values()) if sid == 32181 else []
            if here:
                label, hint = S(32205) % len(here), S(32204)
            elif trailers:
                label, hint = S(32215) % len(trailers), S(32218)
            elif sid == 32178:
                label, hint = S(32206), S(32196)
            elif sid == 32368:
                label, hint = S(32370) % len(r), S(32376)
            else:
                label, hint = '', ''
            res = pick('%s (%d)' % (S(sid) if isinstance(sid, int) else sid, len(r)), subitems, label, hint)
            if res is None:
                break
            if res == 'action':
                if sid == 32368:
                    done = ungroup([i for i, d in r])
                elif here:
                    done = pick_up(here)
                else:
                    done = pick_up_trailers(trailers) if trailers else repair(r)
                if done:
                    cats = _scan_busy()
                    break
                continue
            if sid == 32368:
                choice = xbmcgui.Dialog().contextmenu([S(32374), S(32373)])
                if choice == 1:
                    if ungroup([r[res][0]]):
                        cats = _scan_busy()
                        break
                    continue
                if choice < 0:
                    continue
            open_item(r[res][0])
            if r[res][0].get('_type') == 'set':
                return  # leave the health page so the list does not reopen over the set


def run(params=None):
    params = params or {}
    if params.get('cmd') == 'repair_dry':
        # Test aid: log the stale-art repair plan, write nothing
        stale = dict((c, r) for c, r in scan()).get(32178, [])
        plan = repair_plan(stale)
        log('DRY repair plan: %d re-point, %d remove' % (sum(1 for p in plan if p[3]), sum(1 for p in plan if not p[3])))
        for i, key, old, new in plan:
            log('DRY %s "%s" %s: %s -> %s' % (i['_type'], i.get('title'), key, old, new or '(removed)'))
        return
    show()
