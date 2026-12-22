"""Madnox Ambient screensaver (roadmap item 9, 2026-10-18).

Kodi starts this add-on as the screensaver and calls Monitor.onScreensaverDeactivated on any input. The window
is screensaver-madnox.xml: the active skin's own copy when it has one (skin.madnox/16x9), otherwise the fallback
in resources/skins/default. Window properties (Window.Property(...) in the XML):
    Fanart.A / Fanart.B   two image slots; the hidden one is preloaded, then Slot flips (cross-fade)
    Slot                  "A" or "B"
    Title / Logo / Info / Tagline / Chip  .A / .B   featured-film card per slot (item 9b)
"""
import datetime
import json
import random
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui

BATCH = 60
DRIFT_EVERY = 180  # seconds between card shifts (burn-in protection, item 9d)
UNWATCHED = {'field': 'playcount', 'operator': 'is', 'value': '0'}


def _settings():
    """Add-on settings (resources/settings.xml) as a plain dict."""
    a = xbmcaddon.Addon()
    s = a.getSettings()
    cfg = {k: s.getInt(k) for k in ('source', 'interval', 'night_start', 'night_end', 'night_when', 'night_look')}
    cfg.update({k: s.getBool(k) for k in ('show_featured', 'show_clock', 'show_weather', 'show_nowplaying',
                                                 'show_nextaired', 'drift', 'night_dim', 'night_badge')})
    cfg['unwatched'], cfg['resume'], cfg['watched'] = (a.getLocalizedString(32001), a.getLocalizedString(32002),
                                                       a.getLocalizedString(32004))
    del a, s
    cfg['interval'] = max(6, cfg['interval'] or 12)
    return cfg


def _is_night(start, end, hour):
    return start <= hour < end if start < end else (hour >= start or hour < end)


NIGHT_LOOKS = ('bedside', 'calm', 'lights')


def _clock_minutes(text):
    """'6:39 AM' / '18:39' -> minutes after midnight, or None."""
    text = (text or '').strip().upper()
    for fmt in ('%I:%M %p', '%I:%M%p', '%H:%M'):
        try:
            t = time.strptime(text, fmt)
            return t.tm_hour * 60 + t.tm_min
        except ValueError:
            continue
    return None


def _night_state(cfg):
    """(is_night, until_text). Sunset to sunrise from the weather (night_when 0), else the fixed hours."""
    now = time.localtime()
    mins = now.tm_hour * 60 + now.tm_min
    if cfg['night_when'] == 0:
        rise_txt = xbmc.getInfoLabel('Window(Weather).Property(Today.Sunrise)')
        rise, sset = _clock_minutes(rise_txt), _clock_minutes(xbmc.getInfoLabel('Window(Weather).Property(Today.Sunset)'))
        if rise is not None and sset is not None:
            return (mins >= sset or mins < rise), rise_txt
    start, end = cfg['night_start'], cfg['night_end']
    # the end hour in the region's clock format ("7:00 AM" / "07:00"), seconds dropped
    until = time.strftime(xbmc.getRegion('time').replace(':%S', ''), (2000, 1, 1, end, 0, 0, 0, 1, -1))
    if until.startswith('0'):  # one zero only, so midnight stays "0:00"
        until = until[1:]
    return _is_night(start, end, now.tm_hour), until


def _log(msg, level=xbmc.LOGDEBUG):
    xbmc.log(f'[Madnox Ambient] {msg}', level)


def _rpc(method, params):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result', {})
    except ValueError:
        return {}


FIELDS = ('Fanart', 'Title', 'Logo', 'Info', 'Rating', 'Tagline', 'Chip', 'Kicker', 'Step')
SPECIAL_EVERY = 4  # one "Continue watching" / "On this day" slide in every 4 (when there are any)
STEPS = 20         # progress bar steps (Step 0-20 -> 21 fixed-width images in the window)


def _text(sid, fallback):
    """Madnox strings (resource.images.madnox.strings), English if it is not installed."""
    try:
        return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(sid) or fallback
    except Exception:
        return fallback


def _runtime(seconds):
    m = int(seconds or 0) // 60
    return f'{m // 60}h {m % 60:02d}m' if m >= 60 else (f'{m}m' if m else '')


def _info(year, genres, runtime):
    """The rating is its own property (Rating) so the window can draw a star image before it: the star
    character is missing from Omega's font and showed as a box."""
    parts = [str(year) if year else '', ' / '.join((genres or [])[:2]), _runtime(runtime)]
    return '  •  '.join(p for p in parts if p)


def _library_art(cfg):
    """Random movies and/or TV shows that have fanart: list of dicts keyed like FIELDS.
    source: 0 movies + TV, 1 movies, 2 TV, 3 unwatched only (both).
    Chip (featured-film card, item 9b): "Continue watching" (resume point / show in progress), "Unwatched" or "Watched"."""
    unwatched, resume, watched_chip, source = cfg['unwatched'], cfg['resume'], cfg['watched'], cfg['source']
    items = []
    sort = {'method': 'random'}
    limits = {'start': 0, 'end': BATCH}
    props = ['art', 'title', 'year', 'genre', 'runtime', 'rating', 'tagline', 'playcount', 'resume']
    query = {'properties': props, 'sort': sort, 'limits': limits}
    if source == 3:
        query['filter'] = UNWATCHED
    res = _rpc('VideoLibrary.GetMovies', query) if source != 2 else {}
    for m in res.get('movies', []):
        art = m.get('art', {})
        if not art.get('fanart'):
            continue
        if (m.get('resume') or {}).get('position'):
            chip = resume
        else:
            chip = watched_chip if m.get('playcount') else unwatched
        items.append({'Fanart': art['fanart'], 'Logo': art.get('clearlogo', ''), 'Title': m.get('title', ''),
                      'Info': _info(m.get('year'), m.get('genre'), m.get('runtime')),
                      'Rating': f"{m['rating']:.1f}" if m.get('rating') else '',
                      'Tagline': m.get('tagline', ''), 'Chip': chip})
    props = ['art', 'title', 'year', 'genre', 'rating', 'episode', 'watchedepisodes']
    query = {'properties': props, 'sort': sort, 'limits': limits}
    if source == 3:
        query['filter'] = UNWATCHED
    res = _rpc('VideoLibrary.GetTVShows', query) if source != 1 else {}
    for t in res.get('tvshows', []):
        art = t.get('art', {})
        if not art.get('fanart'):
            continue
        watched, total = t.get('watchedepisodes', 0), t.get('episode', 0)
        chip = unwatched if not watched else (resume if watched < total else watched_chip)
        items.append({'Fanart': art['fanart'], 'Logo': art.get('clearlogo', ''), 'Title': t.get('title', ''),
                      'Info': _info(t.get('year'), t.get('genre'), 0),
                      'Rating': f"{t['rating']:.1f}" if t.get('rating') else '',
                      'Tagline': '', 'Chip': chip})
    random.shuffle(items)
    specials = _continue_items(cfg) + _on_this_day(cfg)
    random.shuffle(specials)
    if not specials:
        return items
    mixed = []
    for i, item in enumerate(items):
        if i % SPECIAL_EVERY == SPECIAL_EVERY - 1:
            mixed.append(specials[(i // SPECIAL_EVERY) % len(specials)])
        mixed.append(item)
    return mixed


def _left(position, total):
    """'42 min left' and the progress step (0-STEPS) for a resume point."""
    pos, tot = float(position or 0), float(total or 0)
    if tot <= 0:
        return '', '0'
    mins = max(1, int(round((tot - pos) / 60)))
    return _text(32441, '{0} min left').replace('{0}', str(mins)), str(int(round(STEPS * pos / tot)))


def _continue_items(cfg):
    """Films and episodes that are partly watched (item 3): resume point, time left and a progress bar."""
    out, src = [], cfg['source']
    resume, inprog = cfg['resume'], {'field': 'inprogress', 'operator': 'true', 'value': ''}
    if src != 2:
        res = _rpc('VideoLibrary.GetMovies', {'properties': ['art', 'title', 'year', 'genre', 'runtime', 'resume'],
                                              'filter': inprog, 'limits': {'start': 0, 'end': 20}})
        for m in res.get('movies', []):
            art, r = m.get('art', {}), m.get('resume') or {}
            if not art.get('fanart') or not r.get('position'):
                continue
            left, step = _left(r.get('position'), r.get('total'))
            out.append({'Fanart': art['fanart'], 'Logo': art.get('clearlogo', ''), 'Title': m.get('title', ''),
                        'Info': _info(m.get('year'), m.get('genre'), m.get('runtime')), 'Rating': '',
                        'Tagline': left, 'Chip': resume, 'Kicker': '', 'Step': step})
    if src != 1:
        res = _rpc('VideoLibrary.GetEpisodes', {'properties': ['art', 'title', 'showtitle', 'season', 'episode', 'resume'],
                                                'filter': inprog, 'limits': {'start': 0, 'end': 20}})
        for e in res.get('episodes', []):
            art, r = e.get('art', {}), e.get('resume') or {}
            fanart = art.get('tvshow.fanart') or art.get('fanart')
            if not fanart or not r.get('position'):
                continue
            left, step = _left(r.get('position'), r.get('total'))
            out.append({'Fanart': fanart, 'Logo': art.get('tvshow.clearlogo', ''), 'Title': e.get('showtitle', ''),
                        'Info': 'S%02dE%02d  •  %s' % (e.get('season', 0), e.get('episode', 0), e.get('title', '')),
                        'Rating': '', 'Tagline': left, 'Chip': resume, 'Kicker': '', 'Step': step})
    return out


def _on_this_day(cfg):
    """Films released on today's date in an earlier year (item 4): 'Released 40 years ago today'."""
    if cfg['source'] == 2:
        return []
    today = time.localtime()
    md = '-%02d-%02d' % (today.tm_mon, today.tm_mday)
    query = {'properties': ['premiered']}
    if cfg['source'] == 3:  # unwatched only
        query['filter'] = UNWATCHED
    res = _rpc('VideoLibrary.GetMovies', query)
    ids = [m['movieid'] for m in res.get('movies', [])
           if (m.get('premiered') or '').endswith(md) and (m.get('premiered') or '')[:4].isdigit()
           and int(m['premiered'][:4]) < today.tm_year]
    out = []
    for movieid in ids[:12]:
        m = _rpc('VideoLibrary.GetMovieDetails', {'movieid': movieid, 'properties': [
            'art', 'title', 'year', 'genre', 'runtime', 'rating', 'tagline', 'playcount', 'premiered']}).get('moviedetails', {})
        art = m.get('art', {})
        if not art.get('fanart'):
            continue
        years = today.tm_year - int(m['premiered'][:4])
        kicker = _text(32443, 'Released one year ago today') if years == 1 else \
            _text(32442, 'Released {0} years ago today').replace('{0}', str(years))
        out.append({'Fanart': art['fanart'], 'Logo': art.get('clearlogo', ''), 'Title': m.get('title', ''),
                    'Info': _info(m.get('year'), m.get('genre'), m.get('runtime')),
                    'Rating': f"{m['rating']:.1f}" if m.get('rating') else '', 'Tagline': m.get('tagline', ''),
                    'Chip': cfg['watched'] if m.get('playcount') else cfg['unwatched'], 'Kicker': kicker, 'Step': ''})
    return out


NEXT_AIRED = ('plugin://plugin.video.themoviedb.helper/?info=library_nextaired&startdate=0&type=episode'
              '&days=14&widget=True')


def _next_aired():
    """Next 3 new episodes of shows in the library (item 6), from TMDb Helper's calendar.
    Returns [(day, show, SxxEyy), ...]; empty when TMDb Helper is missing or has nothing."""
    if not xbmc.getCondVisibility('System.HasAddon(plugin.video.themoviedb.helper)'):
        return []
    # TMDb Helper 5.x crashes building this list on Kodi 22 (None/int properties), so v6+ only (2026-12-09)
    if xbmc.getInfoLabel('System.AddonVersion(plugin.video.themoviedb.helper)').startswith('5.'):
        return []
    res = _rpc('Files.GetDirectory', {'directory': NEXT_AIRED, 'media': 'video',
                                      'properties': ['premiered', 'showtitle', 'season', 'episode'],
                                      'limits': {'start': 0, 'end': 3}})
    today = datetime.date.today()
    rows = []
    for f in res.get('files', []):
        try:
            day = datetime.date.fromisoformat((f.get('premiered') or '')[:10])
        except ValueError:
            continue
        diff = (day - today).days
        if diff < 0:
            continue
        name = _text(32445, 'Today') if diff == 0 else _text(32446, 'Tomorrow') if diff == 1 else \
            xbmc.getLocalizedString(11 + day.weekday())
        rows.append((name, f.get('showtitle') or '', 'S%02dE%02d' % (f.get('season', 0), f.get('episode', 0))))
    return rows


class Monitor(xbmc.Monitor):
    def __init__(self, on_stop):
        super().__init__()
        self._on_stop = on_stop

    def onScreensaverDeactivated(self):
        self._on_stop()


class AmbientWindow(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stopped = threading.Event()

    def onInit(self):
        self.cfg = _settings()
        for key, prop in (('show_featured', 'Hide.Featured'), ('show_clock', 'Hide.Clock'),
                          ('show_weather', 'Hide.Weather'), ('show_nowplaying', 'Hide.NowPlaying'),
                          ('show_nextaired', 'Hide.NextAired')):
            self.setProperty(prop, '' if self.cfg[key] else 'true')
        threading.Thread(target=self._slideshow, daemon=True).start()
        threading.Thread(target=self._care, daemon=True).start()

    def _moon(self):
        """Moon card: Moon.Phase / Icon / Illum / Detail (moon_phase.py, a copy of script.skin.madnox's)."""
        try:
            from resources.lib import moon_phase
            for key, value in moon_phase.describe(xbmc).items():
                self.setProperty('Moon.' + key, value)
        except Exception as exc:  # the card just stays hidden
            _log(f'moon phase failed: {exc}', xbmc.LOGWARNING)

    def _aired(self):
        """New episodes card: Aired.N.Day / Show / Ep (N = 1-3), Aired.Count."""
        try:
            rows = _next_aired()
        except Exception as exc:
            _log(f'next aired failed: {exc}', xbmc.LOGWARNING)
            rows = []
        for n in range(1, 4):
            day, show, ep = rows[n - 1] if n <= len(rows) else ('', '', '')
            self.setProperty(f'Aired.{n}.Day', day)
            self.setProperty(f'Aired.{n}.Show', show)
            self.setProperty(f'Aired.{n}.Ep', ep)
        self.setProperty('Aired.Count', str(len(rows)) if rows else '')

    def _care(self):
        """Burn-in drift (Drift 0-3 every 3 min), Night mode (Night = bedside/calm/lights, NightUntil) and the moon card
        (refreshed when the date changes)."""
        step, ticks = 0, 0
        moon_day = None
        while True:
            if time.strftime('%Y-%m-%d') != moon_day:
                moon_day = time.strftime('%Y-%m-%d')
                self._moon()
            if self.cfg['show_nextaired'] and ticks % 360 == 0:  # every hour (ticks are 10 s)
                self._aired()
            night, until = _night_state(self.cfg) if self.cfg['night_dim'] else (False, '')
            look = NIGHT_LOOKS[self.cfg['night_look']] if 0 <= self.cfg['night_look'] < 3 else NIGHT_LOOKS[0]
            self.setProperty('Night', look if night else '')
            badge = (_text(32447, 'Night mode') + ' · ' + _text(32448, 'until {0}').replace('{0}', until)) if until                 else _text(32447, 'Night mode')
            self.setProperty('NightBadge', badge if night and self.cfg['night_badge'] else '')
            if self.cfg['drift'] and ticks and ticks % (DRIFT_EVERY // 10) == 0:
                step = (step + 1) % 4
                self.setProperty('Drift', str(step))
            ticks += 1
            if self.stopped.wait(10):
                break

    def onAction(self, action):
        self.stop()

    def stop(self):
        self.stopped.set()
        self.close()

    def _slideshow(self):
        items = _library_art(self.cfg)
        if not items:
            _log('no fanart in the library')
            return
        _log(f'{len(items)} images')
        # The hidden slot is filled 3 s after each flip (once its fade-out is over), so the next fanart and
        # clearlogo get almost the whole interval to load: art on a slow network share (smb) needs it.
        settle = 3
        slot, i = 'A', 0
        self._fill('A', items[0])
        self.setProperty('Slot', 'A')
        self._fill('B', items[1 % len(items)])
        while not self.stopped.wait(self.cfg['interval']):
            i = (i + 1) % len(items)
            slot = 'B' if slot == 'A' else 'A'
            self.setProperty('Slot', slot)
            if self.stopped.wait(settle):
                break
            self._fill('B' if slot == 'A' else 'A', items[(i + 1) % len(items)])

    def _fill(self, slot, item):
        for f in FIELDS:
            self.setProperty(f'{f}.{slot}', item.get(f, ''))
        _log(f"slot {slot}: {item.get('Title')} | logo {'yes' if item.get('Logo') else 'no'}")  # never the address: it can hold a share login


def run():
    path = xbmcaddon.Addon().getAddonInfo('path')
    win = AmbientWindow('screensaver-madnox.xml', path, 'default', '1080i')
    monitor = Monitor(win.stop)

    # Kodi stops a screensaver script by setting its abort flag (and kills it after 5 s), so close the
    # window as soon as that happens; onScreensaverDeactivated alone is not enough.
    def watch():
        while not win.stopped.is_set():
            if monitor.waitForAbort(0.2):
                win.stop()
                break

    threading.Thread(target=watch, daemon=True).start()
    win.doModal()
    win.stopped.set()
