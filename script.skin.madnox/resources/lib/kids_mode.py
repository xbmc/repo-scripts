"""Kids mode (item 13 #9, 2026-11-09).

Skin bool KidsMode. While on: the Home menu shows only Movies / TV shows (/ Music), Home shows two kids rows,
Videos library paths are redirected to two generated smart playlists filtered by rating, and settings / add-ons /
files screens ask for a PIN. The PIN is stored as a salted hash in addon_data/script.skin.madnox/kids.json
(delete that file if the PIN is forgotten).

Skin strings: KidsFilmMax (g / empty=pg / 12 / 15), KidsTvMax (tvy / tvy7 / empty=tvg / tvpg), KidsUnrated (empty =
hidden, show), KidsMenu (empty = with music, nomusic).
"""
import hashlib
import json
import os
import re
from xml.sax.saxutils import escape

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib import settings_search

S = settings_search.S
settings_search.FALLBACK.update({
    32397: 'Kids mode', 32398: 'On', 32400: 'Highest film rating', 32401: 'Highest TV rating',
    32402: 'Unrated items', 32403: 'Hidden', 32404: 'Shown', 32405: 'Change PIN',
    32406: 'Choose a 4-digit PIN for Kids mode', 32407: 'Enter the PIN again', 32408: "The PINs don't match",
    32409: 'Enter the Kids mode PIN', 32410: 'Wrong PIN', 32411: 'PIN changed', 32413: 'Menu items allowed',
    32416: 'Kids mode is on', 32417: 'Enter the current PIN',
})
TAG = '[madnox.kids]'
DATA = xbmcvfs.translatePath('special://profile/addon_data/script.skin.madnox/')
PIN_FILE = os.path.join(DATA, 'kids.json')
PL_DIR = 'special://profile/playlists/video/'
PL_MOVIES = PL_DIR + 'madnox_kids_movies.xsp'
PL_TV = PL_DIR + 'madnox_kids_tvshows.xsp'

# One ladder per kind. Film level: 0 U/G, 1 PG, 2 12/PG-13, 3 15/R, 4 18/NC-17.
# TV level: 0 TV-Y, 1 TV-Y7, 2 TV-G, 3 TV-PG, 4 TV-14, 5 TV-MA.
FILM_MAX = {'g': 0, '': 1, '12': 2, '15': 3}
TV_MAX = {'tvy': 0, 'tvy7': 1, '': 2, 'tvpg': 3}
FILM_CYCLE = ['g', '', '12', '15']
TV_CYCLE = ['tvy', 'tvy7', '', 'tvpg']
FILM_NAMES = {'g': 'U / G', '': 'PG', '12': '12 / PG-13', '15': '15 / R'}
TV_NAMES = {'tvy': 'TV-Y', 'tvy7': 'TV-Y7', '': 'TV-G', 'tvpg': 'TV-PG'}

TV_TOKENS = [('TV-Y7', 1), ('TV-Y', 0), ('TV-G', 2), ('TV-PG', 3), ('TV-14', 4), ('TV-MA', 5)]
FILM_TOKENS = [('NC-17', 4), ('PG-13', 2), ('12A', 2), ('12', 2), ('15', 3), ('18', 4), ('R18', 4),
               ('PG', 1), ('G', 0), ('U', 0), ('R', 3)]
TV_TO_FILM = {0: 0, 1: 1, 2: 0, 3: 1, 4: 2, 5: 3}
FILM_TO_TV = {0: 2, 1: 3, 2: 4, 3: 5, 4: 5}


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def rpc(method, params=None):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
    return json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result', {})


def skin(name):
    return xbmc.getInfoLabel('Skin.String(%s)' % name)


def is_on():
    return xbmc.getCondVisibility('Skin.HasSetting(KidsMode)')


def parse(rating):
    """Return (kind, level) for a Kodi mpaa string, or None when unrated / unknown."""
    r = rating.upper()
    r = re.sub(r'RATED\s*', '', r)
    parts = [p.split(':')[-1].strip() for p in r.split('/')]
    for p in parts:
        # first word only: 'R FOR VIOLENCE' (full MPAA text) is R; 'NOT RATED' / 'UNRATED' stay unrated
        head = (p.split() or [''])[0]
        for tok, lvl in TV_TOKENS:
            if head == tok:
                return 'tv', lvl
        for tok, lvl in FILM_TOKENS:
            if head == tok:
                return 'film', lvl
    return None


def allowed(rating, kind, unrated):
    p = parse(rating)
    if p is None:
        return unrated
    rkind, lvl = p
    if kind == 'film':
        lvl = TV_TO_FILM[lvl] if rkind == 'tv' else lvl
        return lvl <= FILM_MAX.get(skin('KidsFilmMax'), 1)
    lvl = FILM_TO_TV[lvl] if rkind == 'film' else lvl
    return lvl <= TV_MAX.get(skin('KidsTvMax'), 2)


def write_xsp(path, ptype, name, values, order='sorttitle', direction='ascending'):
    rules = ''.join('<value>%s</value>' % escape(v) for v in values if v)
    blank = '' in values
    if not rules and not blank:
        rules = '<value>madnox-none</value>'   # nothing allowed -> empty list, never the whole library
    body = '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<smartplaylist type="%s">\n' \
           '    <name>%s</name>\n    <match>one</match>\n' % (ptype, escape(name))
    if rules:
        body += '    <rule field="mpaarating" operator="is">%s</rule>\n' % rules
    if blank:
        body += '    <rule field="mpaarating" operator="is"><value></value></rule>\n'
    body += '    <order direction="%s">%s</order>\n</smartplaylist>\n' % (direction, order)
    if xbmcvfs.exists(path) and _read(path) == body:
        return False   # unchanged: don't touch the file (Kodi would reload lists showing it)
    f = xbmcvfs.File(path, 'w')
    f.write(body)
    f.close()
    return True


def refresh():
    """Library scan finished / Home loaded while Kids mode is on. The playlists are rule based, so new films with
    a rating already in the list show up by themselves; this only adds rating values the library didn't have
    before (or drops ones that are gone). Writes nothing when nothing changed."""
    if is_on():
        build(rows=False)
        restore_rows()


def build(rows=True):
    """Write both smart playlists from the ratings actually in the library."""
    xbmcvfs.mkdirs(PL_DIR)
    unrated = skin('KidsUnrated') == 'show'
    out = {}
    for method, key, kind, path, ptype, label in (
            ('VideoLibrary.GetMovies', 'movies', 'film', PL_MOVIES, 'movies', xbmc.getLocalizedString(342)),
            ('VideoLibrary.GetTVShows', 'tvshows', 'tv', PL_TV, 'tvshows', xbmc.getLocalizedString(20343))):
        items = rpc(method, {'properties': ['mpaa']}).get(key, [])
        values = sorted({i.get('mpaa', '') for i in items})
        ok = [v for v in values if allowed(v, kind, unrated)]
        changed = write_xsp(path, ptype, label, ok)
        out[key] = sum(1 for i in items if i.get('mpaa', '') in ok)
        # "recently added" flavour for the Home rows
        changed = write_xsp(path.replace('.xsp', '_recent.xsp'), ptype, label, ok,
                            order='dateadded', direction='descending') or changed
        out[key + '_changed'] = changed
    log('playlists checked: %s' % out)
    if not rows:
        return out
    try:
        write_rows()
    except Exception as e:  # rows are a nicety; never block turning Kids mode on
        log('rows not written: %s' % e)
    return out


# ---------------------------------------------------------------- Home rows
ROWS_FILE = 'special://skin/16x9/Includes_KidsRows.xml'
SRC_FILE = 'special://skin/16x9/script-skinshortcuts-includes.xml'
KIDS_IDS = {'movies': ('kidsmovies', '81', PL_MOVIES), 'tvshows': ('kidstvshows', '82', PL_TV)}


def _read(path):
    f = xbmcvfs.File(path)
    t = f.read()
    f.close()
    return t


def write_rows():
    """Clone the first Home widget row of the user's Movies and TV shows menu items (same style) onto the kids
    'recently added' playlists. Skin Shortcuts 3 keys its rows on the item name, so the clones get the kids names
    and their own control ids (1600<slot><81|82>). Rewritten on every turn-on, so it follows the user's own styles."""
    src = _read(SRC_FILE)
    menu = src[src.index('<include name="skinshortcuts-mainmenu">'):]
    menu = menu[:menu.index('</include>')]
    v3 = '<property name="name">' in menu   # Skin Shortcuts 3 (Piers) vs 2 (Omega)
    keyprop = 'name' if v3 else 'labelID'
    visprop = 'name' if v3 else 'submenuVisibility'
    w1 = src.index('<include name="skinshortcuts-template-widget1">')
    w2 = src.find('<include name="skinshortcuts-template-widget2', w1)
    w1 = src[w1:w2 if w2 > 0 else len(src)]
    rows, props = [], {}
    for name, (kname, kid, pl) in KIDS_IDS.items():
        recent = pl.replace('.xsp', '_recent.xsp')
        item = re.search(r'<item id="\d+">(?:(?!</item>).)*?<property name="%s">%s</property>.*?</item>' % (keyprop, name), menu, re.S)
        vis = '<visible>String.IsEqual(Container(9000).ListItem.Property(%s),%s)</visible>' % (visprop, name)
        props[kname] = ''
        if not item or vis not in w1:
            continue
        item = item.group(0)
        src_id = re.search(r'<property name="id">(?:\$NUMBER\[)?(\d+)', item).group(1)
        lines = []
        for k, v in re.findall(r'<property name="(widget[A-Za-z]*\.1)">([^<]*)</property>', item):
            if k == 'widgetPath.1':
                v = escape(recent)
            elif k == 'widgetSource.1':
                v = 'library'
            lines.append('\t\t<property name="%s">%s</property>' % (k, v))
        props[kname] = '\n'.join(lines)
        i = w1.index(vis)
        g = w1.rindex('\n\t\t<control type="group">', 0, i)
        nxt = w1.find('\n\t\t<control type="group">', i)
        seg = w1[g:nxt if nxt > 0 else len(w1)]
        seg = re.sub(r'(\s*</include>)+\s*$', '', seg)
        seg = seg.replace(vis, '<visible>String.IsEqual(Container(9000).ListItem.Property(%s),%s)</visible>' % (visprop, kname))
        if v3:   # ids 1600<slot><item>
            seg = re.sub(r'(1600(?:\d{1,2}|\$INFO\[Window\(Home\)\.Property\(WidgetActiveSlotNum\)\]))%s\b' % src_id,
                         lambda m: m.group(1) + kid, seg)
        else:    # ids 1600<item><slot>
            seg = re.sub(r'\b1600%s(\d)\b' % src_id, lambda m: '1600' + kid + m.group(1), seg)
        seg = re.sub(r'(<content[^>]*>)[^<]*(xsp|://[^<]*)(</content>)', lambda m: m.group(1) + escape(recent) + m.group(3), seg)
        rows.append(seg)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!-- GENERATED by script.skin.madnox kids_mode.write_rows() when Kids mode turns on. Do not edit. -->',
           '<includes>', '\t<include name="KidsWidgetRows">'] + rows + ['\t</include>']
    for kname in ('kidsmovies', 'kidstvshows'):
        out += ['\t<include name="KidsRowProps_%s">' % kname, props.get(kname, ''), '\t</include>']
    out.append('</includes>\n')
    text = '\n'.join(out)
    f = xbmcvfs.File(ROWS_FILE, 'w')
    f.write(text)
    f.close()
    _stamp_rows(text)
    log('Home rows written: %d' % len(rows))


# The rows file has to live in the skin folder (Kodi only loads includes from there), so a skin update
# puts the shipped copy back. We keep a fingerprint of what we last wrote in userdata and rebuild the
# rows whenever the file on disk no longer matches it.
ROWS_STAMP = os.path.join(DATA, 'kids_rows.json')


def _md5(text):
    return hashlib.md5(text.encode('utf-8')).hexdigest()


def _stamp_rows(text):
    try:
        xbmcvfs.mkdirs(DATA)
        with open(ROWS_STAMP, 'w', encoding='utf-8') as f:
            json.dump({'md5': _md5(text)}, f)
    except Exception as e:
        log('rows stamp not saved: %s' % e)


def rows_current():
    try:
        with open(ROWS_STAMP, encoding='utf-8') as f:
            want = json.load(f).get('md5')
        return bool(want) and _md5(_read(ROWS_FILE)) == want
    except Exception:
        return False


def restore_rows():
    """Kids mode is on but the rows file isn't ours any more (skin updated): rebuild it and reload once."""
    if rows_current():
        return False
    try:
        write_rows()
    except Exception as e:
        log('rows not restored: %s' % e)
        return False
    log('rows restored after skin change')
    xbmc.executebuiltin('ReloadSkin()')
    return True



def allowed_ids(kind):
    """While Kids mode is on: the movie / tvshow ids in the kids playlist (Surprise me uses it). None when off."""
    if not is_on():
        return None
    path = PL_MOVIES if kind == 'movie' else PL_TV
    res = rpc('Files.GetDirectory', {'directory': path, 'media': 'video'}).get('files') or []
    return {f.get('id') for f in res if f.get('id')}

# ---------------------------------------------------------------- PIN
def _hash(pin, salt):
    return hashlib.sha256((salt + pin).encode()).hexdigest()


def has_pin():
    return os.path.isfile(PIN_FILE)


def ask(heading):
    return xbmcgui.Dialog().numeric(0, heading, '', True)


def check_pin(heading=None):
    if not has_pin():
        return True
    pin = ask(heading or S(32409))
    if not pin:
        return False
    with open(PIN_FILE, encoding='utf-8') as f:
        d = json.load(f)
    if _hash(pin, d['salt']) == d['hash']:
        return True
    xbmcgui.Dialog().notification(S(32397), S(32410), xbmcgui.NOTIFICATION_WARNING, 2500)
    return False


def set_pin():
    a = ask(S(32406))
    if not a or len(a) != 4:
        return False
    b = ask(S(32407))
    if a != b:
        xbmcgui.Dialog().ok(S(32397), S(32408))
        return False
    xbmcvfs.mkdirs(DATA)
    salt = os.urandom(8).hex()
    with open(PIN_FILE, 'w', encoding='utf-8') as f:
        json.dump({'salt': salt, 'hash': _hash(a, salt)}, f)
    return True


# ---------------------------------------------------------------- actions
def toggle():
    if is_on():
        if not check_pin():
            return
        # SetBool false, not Skin.Reset: once anything has read Skin.String(KidsMode), Kodi keeps an empty STRING
        # setting of the same name and Skin.Reset(KidsMode) resets that one, leaving the bool on (2026-11-10).
        xbmc.executebuiltin('Skin.SetBool(KidsMode,false)')
        xbmc.executebuiltin('ClearProperty(KidsUnlock,home)')
        # back to the main-menu item you were on before Kids mode (Home.xml onload reads KidsMenuFocus)
        pos = skin('KidsPrevMenuPos')
        if pos.isdigit():
            xbmc.executebuiltin('SetProperty(KidsMenuFocus,%s,home)' % pos)
        log('off')
    else:
        if not has_pin() and not set_pin():
            return
        build()
        # remember the normal main-menu position (0-based) and land on the first kids item (Movies)
        cur = xbmc.getInfoLabel('Container(9000).CurrentItem')
        if cur.isdigit() and int(cur) > 0:
            xbmc.executebuiltin('Skin.SetString(KidsPrevMenuPos,%d)' % (int(cur) - 1))
        xbmc.executebuiltin('SetProperty(KidsMenuFocus,0,home)')
        # stay unlocked on the screen we turned it on from; the lock starts at Home
        xbmc.executebuiltin('SetProperty(KidsUnlock,1,home)')
        xbmc.executebuiltin('Skin.SetBool(KidsMode)')
        log('on')
    xbmc.executebuiltin('ReloadSkin()')


def cycle(key):
    cur = skin(key)
    if key == 'KidsFilmMax':
        seq = FILM_CYCLE
    elif key == 'KidsTvMax':
        seq = TV_CYCLE
    elif key == 'KidsUnrated':
        seq = ['', 'show']
    elif key == 'KidsLimit':
        seq = LIMIT_CYCLE
    else:
        seq = ['', 'nomusic']
    nxt = seq[(seq.index(cur) + 1) % len(seq)] if cur in seq else seq[0]
    if nxt:
        xbmc.executebuiltin('Skin.SetString(%s,%s)' % (key, nxt))
    else:
        xbmc.executebuiltin('Skin.Reset(%s)' % key)
    xbmc.sleep(100)
    if is_on():
        build()


def change_pin():
    if has_pin() and not check_pin(S(32417)):
        return
    if set_pin():
        xbmcgui.Dialog().notification(S(32397), S(32411), xbmcgui.NOTIFICATION_INFO, 2000)


def gate(close=''):
    """A blocked screen opened while Kids mode is on: PIN unlocks until Home, anything else goes Home.
    close=<window>: only close that pop-up on a wrong PIN (info dialog > Settings stays on the info dialog)."""
    if check_pin():
        xbmc.executebuiltin('SetProperty(KidsUnlock,1,home)')
    elif close:
        xbmc.executebuiltin('Dialog.Close(%s,true)' % close)
    else:
        xbmc.executebuiltin('Dialog.Close(all,true)')
        xbmc.executebuiltin('ActivateWindow(home)')


def redirect(params):
    path = params.get('path', '')
    target = PL_TV if 'tvshows' in path else PL_MOVIES
    log('redirect %s -> %s' % (path, target))
    xbmc.executebuiltin('Container.Update(%s,replace)' % target)


# ---------------------------------------------------------------- daily time limit
# Skin string KidsLimit = minutes per day (empty = no limit). Video playback time is counted while Kids mode is
# on (paused time doesn't count) in addon_data kids_time.json {"day": "YYYY-MM-DD", "seconds": n, "extra": n}.
# One watcher loop runs at a time (Home property KidsTimerBeat = heartbeat); it ends when Kids mode goes off.
TIME_FILE = os.path.join(DATA, 'kids_time.json')
LIMIT_CYCLE = ['', '60', '90', '120', '180']
TICK = 15
WARN_AT = 5 * 60
EXTEND = 30 * 60
settings_search.FALLBACK.update({
    32421: 'Daily time limit', 32422: '%s left today', 32423: "Time's up for today",
    32424: 'Kids mode time limit reached. A parent can add 30 minutes with the PIN.', 32425: 'Add 30 minutes',
    32426: 'Watching time while Kids mode is on. When it runs out, playback stops until tomorrow (a parent can add 30 minutes with the PIN).',
})


def _today():
    import time
    return time.strftime('%Y-%m-%d')


def load_time():
    try:
        with open(TIME_FILE, encoding='utf-8') as f:
            d = json.load(f)
    except Exception:
        d = {}
    if d.get('day') != _today():
        d = {'day': _today(), 'seconds': 0, 'extra': 0}
    return d


def save_time(d):
    try:
        xbmcvfs.mkdirs(DATA)
        with open(TIME_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f)
    except Exception as e:
        log('time not saved: %s' % e)


def limit_seconds(d):
    try:
        m = int(skin('KidsLimit') or 0)
    except ValueError:
        m = 0
    return m * 60 + d.get('extra', 0) if m else 0


def _fmt(sec):
    sec = max(0, int(sec))
    h, m = divmod(sec // 60, 60)
    return ('%d h %02d min' % (h, m)) if h else ('%d min' % m)


def publish(d):
    lim = limit_seconds(d)
    if lim:
        xbmc.executebuiltin('SetProperty(KidsTimeLeft,%s,home)' % (S(32422) % _fmt(lim - d['seconds'])))
    else:
        xbmc.executebuiltin('ClearProperty(KidsTimeLeft,home)')


def times_up():
    xbmc.executebuiltin('PlayerControl(Stop)')
    xbmc.sleep(500)
    if xbmcgui.Dialog().yesno(S(32423), S(32424), nolabel=xbmc.getLocalizedString(15067), yeslabel=S(32425)):
        if check_pin():
            d = load_time()
            d['extra'] = d.get('extra', 0) + EXTEND
            save_time(d)
            publish(d)
            log('time extended to %s' % _fmt(limit_seconds(d)))


def watch():
    """Count playback time while Kids mode is on and a limit is set."""
    import time
    home = xbmcgui.Window(10000)
    beat = home.getProperty('KidsTimerBeat')
    if beat and time.time() - float(beat or 0) < TICK * 3:
        return   # another watcher is alive
    mon = xbmc.Monitor()
    warned = False
    log('time watcher started')
    while not mon.abortRequested() and is_on():
        home.setProperty('KidsTimerBeat', str(time.time()))
        d = load_time()
        lim = limit_seconds(d)
        playing = xbmc.getCondVisibility('Player.HasVideo + !Player.Paused')
        if lim and playing:
            d['seconds'] += TICK
            save_time(d)
            left = lim - d['seconds']
            if 0 < left <= WARN_AT and not warned:
                warned = True
                xbmcgui.Dialog().notification(S(32397), S(32422) % _fmt(left), xbmcgui.NOTIFICATION_INFO, 6000)
            if left <= 0:
                times_up()
                warned = False
        elif lim and xbmc.getCondVisibility('Player.HasVideo') and d['seconds'] >= lim:
            times_up()
        publish(d)
        if mon.waitForAbort(TICK):
            break
    home.clearProperty('KidsTimerBeat')
    home.clearProperty('KidsTimeLeft')
    log('time watcher ended')


def run(params):
    action = params.get('action')
    if action == 'kids_watch':
        watch()
    elif action == 'kids_toggle':
        toggle()
    elif action == 'kids_cycle':
        cycle(params.get('key', 'KidsFilmMax'))
    elif action == 'kids_pin':
        change_pin()
    elif action == 'kids_gate':
        gate(params.get('close', ''))
    elif action == 'kids_redirect':
        redirect(params)
    elif action == 'kids_build':
        build()
    elif action == 'kids_refresh':
        refresh()
