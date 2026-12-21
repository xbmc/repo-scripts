import hashlib
import io
import json
import os
import time
from urllib.parse import unquote

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib import settings_search

# Spoiler guard (2026-11-08, handoff item 13 #7). Mock-up: madnox_spoiler_guard_mock.html
#   Skin string SpoilerGuard: empty = Off, blur, hide. Bools SpoilerShowPlots/Titles/Ratings (unset = hidden).
#   For every unwatched, not-started episode this writes custom episode art:
#     mxspoil   = a real Gaussian-blurred copy of its thumb (PIL), cached in addon_data/.../spoiler/<md5>.jpg
#     mxspnext  = set only on the first unwatched episode of each show ("Up next" ribbon in the skin)
#   Watched / started episodes get both keys removed. Only CHANGED episodes are written.
#   action=spoiler_cycle : settings row Off -> Blur -> Hide -> Off (scan on enable, clear on Off)
#   action=spoiler_scan  : full pass now (with progress)
#   action=spoiler_watch : background loop (Home.xml onload): rescans after a playcount change or a library add
#   action=spoiler_reveal: info dialog "Show anyway" for the focused episode (window property, nothing stored)

TAG = '[spoiler_guard]'
KEYS = ('mxspoil', 'mxspnext')
NEXT_ART = 'special://skin/media/spoiler/next.png'
BLUR_SIZE = 480
BLUR_RADIUS = 14
S = settings_search.S
settings_search.FALLBACK.update({32382: 'Spoiler guard', 32391: 'Guarding episodes...', 32392: '%d episodes guarded',
                                 32393: 'Spoiler guard removed'})
HOME = xbmcgui.Window(10000)
ICON = 'special://skin/resources/icon.png'


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def rpc(method, params=None):
    r = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}})))
    return r.get('result') or {}


def mode():
    return xbmc.getInfoLabel('Skin.String(SpoilerGuard)')


def out_dir():
    d = xbmcvfs.translatePath('special://profile/addon_data/script.skin.madnox/spoiler/')
    if not os.path.isdir(d):
        os.makedirs(d)
    return d


def episodes():
    res = rpc('VideoLibrary.GetEpisodes', {'properties': ['tvshowid', 'season', 'episode', 'playcount', 'resume', 'art']})
    return res.get('episodes') or []


def unwrap(url):
    if url.startswith('image://'):
        url = unquote(url[8:])
        if url.endswith('/'):
            url = url[:-1]
    return url


def read_image(url):
    """bytes of an episode thumb: Kodi's own thumbnail cache first, then the original file/URL."""
    try:
        cached = xbmc.getCacheThumbName(url)
        for ext in ('.jpg', '.png'):
            p = xbmcvfs.translatePath('special://thumbnails/%s/%s' % (cached[0], cached[:-4] + ext))
            if os.path.isfile(p):
                with open(p, 'rb') as f:
                    return f.read()
    except Exception:
        pass
    src = unwrap(url)
    try:
        f = xbmcvfs.File(src)
        data = f.readBytes()
        f.close()
        return bytes(data) if data else None
    except Exception:
        return None


FAILED = set()  # images PIL could not decode: saved, skipped until the guard is switched on again / a manual scan
MISSED = set()  # images that could not be read this run (network not up, NAS asleep): retried next run, never saved


def failed_path():
    return os.path.join(out_dir(), 'failed.json')


def forget_failed():
    FAILED.clear()
    try:
        os.remove(failed_path())
    except OSError:
        pass


def load_failed():
    try:
        with open(failed_path(), encoding='utf-8') as f:
            FAILED.update(json.load(f))
    except Exception:
        pass


def save_failed():
    try:
        with open(failed_path(), 'w', encoding='utf-8') as f:
            json.dump(sorted(FAILED), f)
    except Exception:
        pass


def blurred(thumb):
    """special:// path of the blurred copy (made once per source thumb), or '' if it cannot be made."""
    if thumb in FAILED or thumb in MISSED:
        return ''
    name = '%s-%d.jpg' % (hashlib.md5(thumb.encode('utf-8')).hexdigest(), BLUR_RADIUS)
    dest = os.path.join(out_dir(), name)
    special = 'special://profile/addon_data/script.skin.madnox/spoiler/' + name
    if os.path.isfile(dest):
        return special
    data = read_image(thumb)
    if not data:
        MISSED.add(thumb)  # a read failure can be passing: try again next run
        return ''
    try:
        from PIL import Image, ImageFilter, ImageEnhance
        img = Image.open(io.BytesIO(data))
        img.thumbnail((BLUR_SIZE, BLUR_SIZE))
        img = img.convert('RGB').filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
        img = ImageEnhance.Brightness(img).enhance(0.8)
        img.save(dest, 'JPEG', quality=80)
        return special
    except Exception as exc:
        log('blur failed %s: %s' % (thumb, exc))
        FAILED.add(thumb)
        return ''


def guarded(ep):
    return not ep.get('playcount') and not (ep.get('resume') or {}).get('position')


def plan(eps, want_blur):
    """episodeid -> {key: value or None} for the episodes whose art must change"""
    first = {}
    for ep in eps:
        if not ep.get('playcount'):  # "Up next" = first episode not fully watched (a started one counts)
            k = (ep.get('season') or 0, ep.get('episode') or 0)
            cur = first.get(ep['tvshowid'])
            if ep.get('season') and (cur is None or k < cur[0]):
                first[ep['tvshowid']] = (k, ep['episodeid'])
    nexts = set(v[1] for v in first.values())
    changes = {}
    for ep in eps:
        art = ep.get('art') or {}
        want = {}
        if guarded(ep) and want_blur:
            thumb = art.get('thumb')
            have = art.get('mxspoil')
            if have and xbmcvfs.exists(unwrap(have)):
                want['mxspoil'] = unwrap(have)
            else:
                want['mxspoil'] = blurred(thumb) if thumb else ''
            want['mxspnext'] = NEXT_ART if ep['episodeid'] in nexts else ''
        diff = {}
        for k in KEYS:
            new = want.get(k) or None
            old = unwrap(art[k]) if art.get(k) else None
            if (new or None) != (old or None):
                diff[k] = new
        if diff:
            changes[ep['episodeid']] = diff
    return changes


def write(changes, progress=None):
    HOME.setProperty('SpoilerWriting', '1')
    try:
        n = len(changes)
        for i, (eid, art) in enumerate(changes.items()):
            rpc('VideoLibrary.SetEpisodeDetails', {'episodeid': eid, 'art': art})
            if progress and i % 20 == 0:
                progress.update(int(100 * i / max(n, 1)))
    finally:
        HOME.setProperty('SpoilerWriteDone', str(time.time()))
        HOME.clearProperty('SpoilerWriting')


def scan(show_progress=False, allow_clear=False):
    on = bool(mode())
    if not on and not allow_clear:
        # only the settings row (Off) may clear: during a skin reload Skin.String can read empty for a moment,
        # which once wiped and rewrote ~3000 episodes (and reloaded the open list each time)
        return
    dlg = None
    if show_progress:
        dlg = xbmcgui.DialogProgressBG()
        dlg.create(S(32382), S(32391))
    try:
        t0 = time.time()
        MISSED.clear()  # every pass retries images that could not be read last time
        load_failed()
        eps = episodes()
        changes = plan(eps, on)
        save_failed()
        if changes:
            write(changes, dlg)
        log('scan: %d episodes, %d changed, %.1f s' % (len(eps), len(changes), time.time() - t0))
        if on and show_progress:
            count = sum(1 for e in eps if guarded(e))
            xbmcgui.Dialog().notification(S(32382), S(32392) % count, ICON, 3000, False)
        elif not on and show_progress:
            xbmcgui.Dialog().notification(S(32382), S(32393), ICON, 3000, False)
    finally:
        if dlg:
            dlg.close()


class Watch(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.dirty = 0

    def onNotification(self, sender, method, data):
        if method != 'VideoLibrary.OnUpdate' or HOME.getProperty('SpoilerWriting'):
            return
        try:
            d = json.loads(data)
        except Exception:
            return
        if 'playcount' in d or d.get('added') or (d.get('item') or {}).get('type') == 'episode' and 'art' not in d:
            if time.time() - float(HOME.getProperty('SpoilerWriteDone') or 0) > 3:
                self.dirty = time.time()

    def onScanFinished(self, library):
        if library == 'video':
            self.dirty = time.time()


def watch():
    beat = HOME.getProperty('SpoilerBeat')
    if beat and time.time() - float(beat) < 25:
        return
    token = str(time.time())
    HOME.setProperty('SpoilerLoop', token)
    HOME.setProperty('SpoilerBeat', str(time.time()))
    mon = Watch()
    log('watch started')
    mon.dirty = time.time() - 10
    while not mon.abortRequested():
        HOME.setProperty('SpoilerBeat', str(time.time()))
        if mon.waitForAbort(2) or HOME.getProperty('SpoilerLoop') != token or not mode():
            break
        # playback updates resume + playcount in bursts: wait until quiet for 4 s
        # writing art makes Kodi reload an open library list (focus jumps to item 1), so wait until no
        # video list is on screen and nothing is playing
        if mon.dirty and time.time() - mon.dirty > 4 and not xbmc.getCondVisibility(
                'Player.HasVideo | Window.IsVisible(videos) | Window.IsVisible(DialogVideoInfo.xml)'):
            mon.dirty = 0
            scan()
    HOME.clearProperty('SpoilerBeat')
    log('watch stopped')


def cycle():
    cur = mode()
    nxt = {'': 'blur', 'blur': 'hide'}.get(cur, '')
    if nxt:
        xbmc.executebuiltin('Skin.SetString(SpoilerGuard,%s)' % nxt)
    else:
        xbmc.executebuiltin('Skin.Reset(SpoilerGuard)')
    xbmc.sleep(300)
    if cur == '':
        HOME.clearProperty('SpoilerBeat')
        forget_failed()  # switching the guard on retries every image
        scan(show_progress=True)
        xbmc.executebuiltin('AlarmClock(MadnoxSpoiler,RunScript(script.skin.madnox,action=spoiler_watch),00:00:01,silent)')
    elif not nxt:
        HOME.setProperty('SpoilerLoop', 'off')
        scan(show_progress=True, allow_clear=True)


def reveal():
    eid = xbmc.getInfoLabel('ListItem.DBID')
    if eid:
        HOME.setProperty('SpoilerReveal', eid)


def run(params):
    action = params.get('action')
    if action == 'spoiler_cycle':
        cycle()
    elif action == 'spoiler_scan':
        forget_failed()  # a manual scan retries every image
        scan(show_progress=True, allow_clear=params.get('clear') == '1')
    elif action == 'spoiler_watch':
        if mode():
            watch()
    elif action == 'spoiler_reveal':
        reveal()
