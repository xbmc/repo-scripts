# -*- coding: utf-8 -*-
"""Moon phase for the Weather window - computed locally, no feed or API key.

Illumination uses Meeus (Astronomical Algorithms ch. 47/48, low precision): about 1% off the
published values. Sets Home window properties MadnoxMoon.Illum ("62%"), .Phase (name),
.Icon (resource icon name), .Detail ("62% - Full Nov 24"), .Waxing ("true"/"").
Run: RunScript(script.skin.madnox,action=moon_phase)
"""
import math
import time
from datetime import datetime, timedelta, timezone

PHASES = [  # (string id, icon, English fallback)
    (32431, 'new-moon', 'New Moon'),
    (32432, 'waxing-crescent', 'Waxing Crescent'),
    (32433, 'first-quarter', 'First Quarter'),
    (32434, 'waxing-gibbous', 'Waxing Gibbous'),
    (32435, 'full-moon', 'Full Moon'),
    (32436, 'waning-gibbous', 'Waning Gibbous'),
    (32437, 'third-quarter', 'Last Quarter'),
    (32438, 'waning-crescent', 'Waning Crescent'),
]
NEXT_FULL = (32439, 'Full {0}')
NEXT_NEW = (32440, 'New {0}')


def _jd(dt):
    return dt.timestamp() / 86400.0 + 2440587.5


def phase_angle(dt):
    """Moon phase angle i in degrees (0 = full, 180 = new)."""
    T = (_jd(dt) - 2451545.0) / 36525.0
    r = math.radians
    D = r((297.8501921 + 445267.1114034 * T) % 360)
    M = r((357.5291092 + 35999.0502909 * T) % 360)
    Mp = r((134.9633964 + 477198.8675055 * T) % 360)
    i = (180 - math.degrees(D) - 6.289 * math.sin(Mp) + 2.100 * math.sin(M)
         - 1.274 * math.sin(2 * D - Mp) - 0.658 * math.sin(2 * D)
         - 0.214 * math.sin(2 * Mp) - 0.110 * math.sin(D))
    return i % 360


def illumination(dt):
    return (1 + math.cos(math.radians(phase_angle(dt)))) / 2


def _next_extreme(dt, want_full):
    """Next full (illum max) or new (illum min) moon after dt, to the hour."""
    prev = illumination(dt)
    rising = illumination(dt + timedelta(hours=1)) > prev
    t = dt
    for _ in range(24 * 31):
        t2 = t + timedelta(hours=1)
        cur = illumination(t2)
        now_rising = cur > prev
        if rising and not now_rising and want_full:
            return t
        if not rising and now_rising and not want_full:
            return t
        rising, prev, t = now_rising, cur, t2
    return None


def compute(now=None):
    now = now or datetime.now(timezone.utc)
    k = illumination(now)
    waxing = illumination(now + timedelta(hours=6)) > k
    pct_exact = round(k * 100, 1)
    pct = int(round(k * 100))
    # Like almanac.com / moongiant: New, Full and the Quarters are named only on the day the
    # event happens (noon - 12 h .. noon + 12 h); every other day is a crescent or a gibbous.
    idx = None
    day = [illumination(now + timedelta(hours=h)) for h in range(-12, 13)]
    for a, b, c in zip(day, day[1:], day[2:]):
        if b >= a and b >= c and b > 0.9:
            idx = 4
        elif b <= a and b <= c and b < 0.1:
            idx = 0
    if idx is None:
        for a, b in zip(day, day[1:]):
            if (a - 0.5) * (b - 0.5) <= 0:
                idx = 2 if b > a else 6
    if idx is None:
        if k < 0.5:
            idx = 1 if waxing else 7
        else:
            idx = 3 if waxing else 5
    nxt = _next_extreme(now, want_full=waxing)
    return {'pct': pct, 'pct1': pct_exact, 'idx': idx, 'waxing': waxing, 'next': nxt}


def local_noon():
    """Today's local noon as a UTC datetime - the moment almanac.com / moongiant quote for the day."""
    noon = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    return datetime.fromtimestamp(time.mktime(noon.timetuple()), timezone.utc)


def _text(sid, fallback):
    try:
        import xbmcaddon
        return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(sid) or fallback
    except Exception:
        return fallback


def run():
    """Set the properties, then stay alive while Weather is open and refresh when the date changes."""
    import xbmc
    import xbmcgui
    win = xbmcgui.Window(10000)
    if win.getProperty('MadnoxMoon.Running'):
        return  # one watcher only (the window can be reopened while the old one winds down)
    win.setProperty('MadnoxMoon.Running', 'true')
    try:
        monitor = xbmc.Monitor()
        shown = None
        while True:
            today = datetime.now().date()
            if today != shown:
                _publish(xbmc, win)
                shown = today
            if monitor.waitForAbort(30) or not xbmc.getCondVisibility('Window.IsActive(weather)'):
                break
    finally:
        win.clearProperty('MadnoxMoon.Running')


def _publish(xbmc, win, prefix='MadnoxMoon.'):
    for key, value in describe(xbmc).items():
        win.setProperty(prefix + key, value)


def describe(xbmc):
    """Today's moon as display strings: Phase, Icon, Illum, Detail, Waxing.
    Shared with screensaver.madnox (it keeps a copy of this file - keep them identical)."""
    res = compute(local_noon())
    sid, icon, name = PHASES[res['idx']]
    illum = '%.1f%%' % res['pct1']
    detail = illum
    if res['next'] is not None:
        local = datetime.fromtimestamp(res['next'].timestamp())
        try:
            # month/day order follows the region's short date (%m/%d/%Y in the US, %d/%m/%Y in the UK)
            fmt = xbmc.getRegion('dateshort').lower()
            mi, di = fmt.find('m'), fmt.find('d')
            day_first = di != -1 and mi != -1 and di < mi
            short = str(local.day) + local.strftime(' %b') if day_first else local.strftime('%b ') + str(local.day)
        except Exception:
            short = local.strftime('%b ') + str(local.day)
        sid2, fb2 = NEXT_FULL if res['waxing'] else NEXT_NEW
        detail += ' · ' +_text(sid2, fb2).replace('{0}', short)
    return {'Illum': illum, 'Phase': _text(sid, name), 'Icon': icon, 'Detail': detail,
            'Waxing': 'true' if res['waxing'] else ''}


if __name__ == '__main__':
    r = compute()
    print(r['pct'], PHASES[r['idx']][2], r['next'])
