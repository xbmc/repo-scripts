import json
import random
import time

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import settings_search

# Surprise me / Fits tonight (2026-11-06, handoff open item 13 #3). action=surprise_me
# Picks one random movie or TV show (next unwatched episode) from the library, filtered by
# what / genre / unwatched only / "ends by" (a clock time, or "under N minutes").
# Filters page = script-madnox-libraryhealth.xml picker (rows + action button "Pick for me").
# Result card  = script-madnox-surpriseme.xml (buttons Play 11, Another 12, Info 13, Filters 14, Close 7).
# Filters live in Skin.String(SurpriseMe.*); first open shows the filters, later opens go straight to a pick.
# Read-only: nothing in the library changes. Test aid: cmd=dry logs 5 picks with the saved filters.

TAG = '[surprise_me]'
S = settings_search.S
settings_search.FALLBACK.update({
    32224: 'Surprise me', 32225: 'What', 32226: 'Genre', 32227: 'Only unwatched', 32228: 'Ends by',
    32229: 'Pick for me', 32230: 'Movies', 32231: 'TV shows', 32232: 'Movies and TV shows', 32233: 'Any',
    32234: 'Off', 32235: 'On', 32236: 'Play', 32237: 'Another', 32238: 'Info', 32239: 'Filters',
    32240: 'Ends at %s', 32241: 'Nothing matches these filters.',
    32242: 'Nothing fits %s. The shortest match is %s (%s). Show it anyway?', 32243: 'Under %d min',
    32244: 'Next: S%02dE%02d %s', 32245: '%s left', 32246: 'Random movie or show from your library. Pick what, genre, unwatched only and the time it must end by, then Pick for me.',
    32247: 'Select to change', 32251: 'Unwatched', 32248: 'Ends after %s', 32249: 'by %s', 32250: 'Runtime unknown',
})
KEYS = ('What', 'Genre', 'Unwatched', 'EndsBy')
DEFAULTS = {'What': 'movies', 'Genre': '', 'Unwatched': 'true', 'EndsBy': ''}
WHAT = (('movies', 32230), ('tvshows', 32231), ('both', 32232))
ENDS = ('', '22:00', '23:00', '00:00', '01:00', 'm60', 'm90', 'm120')
ACTION_BACK = (9, 10, 92)


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def rpc(method, params=None):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result') or {}
    except Exception as e:  # noqa: BLE001
        log('%s failed: %s' % (method, e))
        return {}


def get_filters():
    f = {}
    for k in KEYS:
        v = xbmc.getInfoLabel('Skin.String(SurpriseMe.%s)' % k)
        f[k] = v if v or k == 'Genre' or k == 'EndsBy' else DEFAULTS[k]
    if not xbmc.getInfoLabel('Skin.String(SurpriseMe.What)'):
        f['_new'] = True
    return f


def _set(key, val):
    # quoted so commas / brackets in titles survive the builtin parser
    xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (key, val.replace('"', "'")))


def summary(f):
    # plain-English filters for the Home info line (InfoLine "surpriseme", Includes_Home.xml InfoLineVar)
    bits = [dict((k, S(s)) for k, s in WHAT).get(f['What'], S(32230))]
    if f['Genre']:
        bits.append(f['Genre'])
    if f['Unwatched'] == 'true':
        bits.append(S(32251))
    if f['EndsBy']:
        bits.append('%s %s' % (S(32228), ends_label(f['EndsBy'])))
    return ' · '.join(bits)


def save_filters(f):
    for k in KEYS:
        xbmc.executebuiltin('Skin.SetString(SurpriseMe.%s,%s)' % (k, f[k]))
    _set('SurpriseMe.Summary', summary(f))


# ---------- time ----------

def _fmt_clock(ts):
    t = time.localtime(ts)
    now_lbl = xbmc.getInfoLabel('System.Time').upper()
    if 'AM' in now_lbl or 'PM' in now_lbl or 'xx' in xbmc.getRegion('time'):
        return time.strftime('%I:%M %p', t).lstrip('0')
    return time.strftime('%H:%M', t)


def _fmt_len(sec):
    m = int(round(sec / 60.0))
    return '%d h %02d m' % (m // 60, m % 60) if m >= 60 else '%d min' % m


def limit_seconds(ends, now=None):
    """Seconds available from now, or None when 'Ends by' is off."""
    if not ends:
        return None
    now = now or time.time()
    if ends.startswith('m'):
        return int(ends[1:]) * 60
    hh, mm = (int(x) for x in ends.split(':'))
    t = time.localtime(now)
    target = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, mm, 0, 0, 0, -1))
    if target <= now:
        if now - target < 6 * 3600:
            return 0  # passed a little while ago (23:00 at 23:15): nothing fits, the shortest match is offered
        target += 86400  # 01:00 picked at 22:00 = tomorrow
    return int(target - now)


def ends_label(ends):
    if not ends:
        return S(32234)
    if ends.startswith('m'):
        return S(32243) % int(ends[1:])
    hh, mm = (int(x) for x in ends.split(':'))
    t = time.localtime()
    return _fmt_clock(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, mm, 0, 0, 0, -1)))


# ---------- library ----------

def _remaining(i):
    run = int(i.get('runtime') or 0)
    pos = int((i.get('resume') or {}).get('position') or 0)
    return max(run - pos, 0) if run else 0


def movies(f):
    props = ['title', 'year', 'runtime', 'genre', 'playcount', 'resume', 'art', 'plot', 'file', 'rating']
    res = rpc('VideoLibrary.GetMovies', {'properties': props}).get('movies') or []
    from resources.lib import kids_mode
    kids = kids_mode.allowed_ids('movie')
    if kids is not None:
        res = [m for m in res if m.get('movieid') in kids]
    out = []
    for m in res:
        if f['Genre'] and f['Genre'] not in (m.get('genre') or []):
            continue
        if f['Unwatched'] == 'true' and m.get('playcount'):
            continue
        m['_type'] = 'movie'
        out.append(m)
    return out


def shows(f):
    props = ['title', 'year', 'genre', 'watchedepisodes', 'episode', 'art', 'plot', 'rating']
    res = rpc('VideoLibrary.GetTVShows', {'properties': props}).get('tvshows') or []
    from resources.lib import kids_mode
    kids = kids_mode.allowed_ids('tvshow')
    if kids is not None:
        res = [s for s in res if s.get('tvshowid') in kids]
    out = []
    for s in res:
        if f['Genre'] and f['Genre'] not in (s.get('genre') or []):
            continue
        if f['Unwatched'] == 'true' and not (s.get('episode', 0) > s.get('watchedepisodes', 0)):
            continue
        s['_type'] = 'tvshow'
        out.append(s)
    return out


def next_episode(show, unwatched_only):
    props = ['title', 'season', 'episode', 'runtime', 'playcount', 'resume', 'art', 'plot', 'file', 'firstaired']
    eps = rpc('VideoLibrary.GetEpisodes', {'tvshowid': show['tvshowid'], 'properties': props,
                                           'sort': {'method': 'episode', 'order': 'ascending'}}).get('episodes') or []
    eps = sorted((e for e in eps if e.get('season')), key=lambda e: (e['season'], e['episode']))
    for e in eps:
        if (e.get('resume') or {}).get('position'):
            return e
    for e in eps:
        if not e.get('playcount'):
            return e
    if eps and not unwatched_only:
        return random.choice(eps)
    return None


def candidates(f):
    pool = []
    if f['What'] in ('movies', 'both'):
        pool += movies(f)
    if f['What'] in ('tvshows', 'both'):
        pool += shows(f)
    random.shuffle(pool)
    return pool


def resolve(c, f):
    """Movie -> itself; show -> pick dict with its next episode. None if a show has nothing to play."""
    if c['_type'] == 'movie':
        return c
    ep = next_episode(c, f['Unwatched'] == 'true')
    if not ep:
        return None
    ep['_type'] = 'episode'
    ep['_show'] = c
    return ep


def choose(f, seen):
    """Returns (pick, fallback): pick fits the filters; fallback = shortest match when nothing fits the time."""
    limit = limit_seconds(f['EndsBy'])
    shortest = None
    for c in candidates(f):
        key = (c['_type'], c.get('movieid') or c.get('tvshowid'))
        if key in seen:
            continue
        p = resolve(c, f)
        if not p:
            continue
        left = _remaining(p)
        if limit is None or (left and left <= limit):
            seen.add(key)
            return p, None
        if left and (shortest is None or left < _remaining(shortest[1])):
            shortest = (key, p)
    if shortest:
        return None, shortest
    return None, None


# ---------- UI ----------

class Card(xbmcgui.WindowXMLDialog):
    # script-madnox-surpriseme.xml: 11 Play, 12 Another, 13 Info, 14 Filters, 7 Close
    def __init__(self, *args, **kwargs):
        self.props = kwargs.pop('props')
        self.result = None
        super().__init__(*args, **kwargs)

    def onInit(self):
        for k, v in self.props.items():
            self.setProperty(k, v)
        self.getControl(1).setLabel(self.props.get('Heading', ''))
        self.setFocusId(11)

    def onClick(self, cid):
        self.result = {11: 'play', 12: 'another', 13: 'info', 14: 'filters'}.get(cid)
        self.close()

    def onAction(self, action):
        if action.getId() in ACTION_BACK:
            self.close()


def _path():
    return xbmcaddon.Addon('script.skin.madnox').getAddonInfo('path')


def card_props(p, f):
    show = p.get('_show')
    art = (show or p).get('art') or {}
    now = time.time()
    left = _remaining(p)
    if p['_type'] == 'movie':
        title = '%s (%s)' % (p['title'], p['year']) if p.get('year') else p['title']
        genres = p.get('genre') or []
        sub = ''
    else:
        title = show['title']
        genres = show.get('genre') or []
        sub = S(32244) % (p['season'], p['episode'], p.get('title', ''))
    run = int(p.get('runtime') or 0)
    bits = [_fmt_len(run) if run else S(32250)]
    if (p.get('resume') or {}).get('position') and left:
        bits.append(S(32245) % _fmt_len(left))
    bits.append(', '.join(genres[:3]))
    ends = ''
    warn = ''
    if left:
        end_ts = now + left
        ends = S(32240) % _fmt_clock(end_ts)
        limit = limit_seconds(f['EndsBy'], now)
        if limit is not None and left > limit:
            warn = S(32248) % ends_label(f['EndsBy'])
    return {'Title': title, 'Sub': sub, 'Details': '  ·  '.join(b for b in bits if b), 'Ends': ends, 'Warn': warn,
            'Plot': p.get('plot') or (show or {}).get('plot', ''),
            'Poster': art.get('poster') or art.get('tvshow.poster') or art.get('thumb', ''),
            'Fanart': art.get('fanart') or art.get('tvshow.fanart', ''),
            'Logo': art.get('clearlogo') or art.get('tvshow.clearlogo', ''),
            'Heading': S(32224), 'LblPlay': S(32236), 'LblAnother': S(32237), 'LblInfo': S(32238),
            'LblFilters': S(32239)}


def show_card(p, f):
    w = Card('script-madnox-surpriseme.xml', _path(), 'Default', '1080i', props=card_props(p, f))
    w.doModal()
    res = w.result
    del w
    return res


def play(p):
    item = {'movieid': p['movieid']} if p['_type'] == 'movie' else {'episodeid': p['episodeid']}
    log('play %s' % item)
    rpc('Player.Open', {'item': item, 'options': {'resume': True}})


def info(p):
    li = xbmcgui.ListItem(p.get('title', ''))
    tag = li.getVideoInfoTag()
    kind = p['_type']
    tag.setDbId(p['movieid'] if kind == 'movie' else p['episodeid'])
    tag.setMediaType(kind)
    tag.setTitle(p.get('title', ''))
    li.setArt(p.get('art') or {})
    li.setPath(p.get('file', ''))
    xbmcgui.Dialog().info(li)


def _genres(what):
    types = ['movie', 'tvshow'] if what == 'both' else ['movie' if what == 'movies' else 'tvshow']
    names = set()
    for t in types:
        for g in rpc('VideoLibrary.GetGenres', {'type': t}).get('genres') or []:
            names.add(g.get('label') or g.get('title', ''))
    return sorted(n for n in names if n)


def edit_filters(f):
    """Filters page. True = Pick for me, False = closed."""
    from resources.lib import library_health
    pos = 0
    while True:
        rows = [(32225, dict((k, S(s)) for k, s in WHAT).get(f['What'], S(32230))),
                (32226, f['Genre'] or S(32233)),
                (32227, S(32235) if f['Unwatched'] == 'true' else S(32234)),
                (32228, ends_label(f['EndsBy']))]
        items = []
        for sid, val in rows:
            li = xbmcgui.ListItem(S(sid))
            li.setLabel2(val)
            li.setProperty('hint', S(32246) if sid == 32225 else S(32247))
            items.append(li)
        res = library_health.pick(S(32224), items, S(32229), S(32246), pos)
        if res is None:
            return False
        if res == 'action':
            save_filters(f)
            return True
        pos = res
        d = xbmcgui.Dialog()
        if res == 0:
            i = d.select(S(32225), [S(s) for k, s in WHAT])
            if i >= 0:
                f['What'] = WHAT[i][0]
                f['Genre'] = ''
        elif res == 1:
            names = _genres(f['What'])
            i = d.select(S(32226), [S(32233)] + names)
            if i >= 0:
                f['Genre'] = '' if i == 0 else names[i - 1]
        elif res == 2:
            f['Unwatched'] = 'false' if f['Unwatched'] == 'true' else 'true'
        elif res == 3:
            i = d.select(S(32228), [ends_label(e) for e in ENDS])
            if i >= 0:
                f['EndsBy'] = ENDS[i]


def show(start_with_filters=False):
    f = get_filters()
    if (start_with_filters or f.pop('_new', False)) and not edit_filters(f):
        return
    if not f.get('_new'):
        _set('SurpriseMe.Summary', summary(f))
    seen = set()
    while True:
        pick, fallback = choose(f, seen)
        if not pick and fallback:
            key, p = fallback
            end = S(32240) % _fmt_clock(time.time() + _remaining(p))
            name = p['title'] if p['_type'] == 'movie' else p['_show']['title']
            if xbmcgui.Dialog().yesno(S(32224), S(32242) % (S(32249) % ends_label(f['EndsBy']), name, end),
                                      defaultbutton=xbmcgui.DLG_YESNO_YES_BTN):
                seen.add(key)
                pick = p
        if not pick:
            if not seen or not fallback:
                xbmcgui.Dialog().notification(S(32224), S(32241), xbmcgui.NOTIFICATION_INFO, 3000)
            if not edit_filters(f):
                return
            seen = set()
            continue
        log('pick %s "%s" filters=%s' % (pick['_type'], pick.get('title'), f))
        last = card_props(pick, f)['Title']
        if len(last) > 40:  # keeps the Home info line inside the top bar (Classic + ChromeModern capsule)
            last = last[:39].rstrip() + '…'
        _set('SurpriseMe.Last', last)
        res = show_card(pick, f)
        if res == 'play':
            play(pick)
            return
        if res == 'info':
            info(pick)
            # back from Info: show the same pick again
            while True:
                res = show_card(pick, f)
                if res != 'info':
                    break
                info(pick)
            if res == 'play':
                play(pick)
                return
        if res == 'filters':
            if not edit_filters(f):
                return
            seen = set()
            continue
        if res is None:
            return
        # 'another' -> loop


def run(params=None):
    params = params or {}
    if params.get('cmd') == 'dry':
        f = get_filters()
        f.pop('_new', None)
        seen = set()
        for n in range(5):
            p, fb = choose(f, seen)
            if not p:
                log('DRY %d: none (fallback %s)' % (n, fb and fb[1].get('title')))
                break
            pr = card_props(p, f)
            log('DRY %d: %s | %s | %s | %s %s' % (n, pr['Title'], pr['Sub'], pr['Details'], pr['Ends'], pr['Warn']))
        return
    show(params.get('cmd') == 'filters')
