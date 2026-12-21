import time

import xbmc
import xbmcaddon
import xbmcgui

# Auto Dim (open item 13 #6, 2026-11-07). action=auto_dim
# Brighter by day, dimmer + warmer by evening/night. The skin never changes style: window 1139 (Custom_1139_AutoDim.xml)
# draws a black layer (Window(Home).Property(MadnoxDim) = 5..50, step 5) and an amber layer (MadnoxWarm = 1..3) over the
# menus, never over playing video. Settings live in Skin.HasSetting(AutoDim) + Skin strings AutoDim.<Period>.Time/Dim/Warm
# and AutoDim.Fade; the *L strings are display labels for the Style page.
# cmd=check   (Home onload) apply the level now; starts one light loop (60 s) while Auto Dim is on, stops when it is off
# cmd=set key=Day.Time|Day.Dim|Day.Warm|...|Fade   edit one value, then apply
# cmd=preview show Day, Evening, Night for 3 s each, then back to now
# cmd=off     clear the overlay (used by the switch)

TAG = '[auto_dim]'
HOME = xbmcgui.Window(10000)
PERIODS = ('Day', 'Evening', 'Night')
DEFAULTS = {'Day': ('07:00', 0, 0), 'Evening': ('18:00', 15, 1), 'Night': ('22:00', 35, 2)}
DIMS = (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50)
WARMS = (0, 1, 2, 3)
FADES = (0, 15, 30, 60)
LOOP_SECONDS = 60
ICON = 'weather/moon/full-moon.png'

FALLBACK = {
    32270: 'Auto Dim', 32271: 'Day', 32272: 'Evening', 32273: 'Night', 32274: 'starts at', 32275: 'dim',
    32276: 'warm tint', 32277: 'Transition', 32278: 'Instant', 32279: 'Fade over %d min', 32280: 'Low',
    32281: 'Medium', 32282: 'High', 32283: 'Off', 32284: 'Preview', 32285: 'Now', 32286: '%s: %s dim, warm %s',
    32287: 'Start time',
}
PERIOD_STR = {'Day': 32271, 'Evening': 32272, 'Night': 32273}


def S(string_id):
    try:
        text = xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id)
    except Exception:
        text = ''
    return text or FALLBACK.get(string_id, '')


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def sget(key):
    return xbmc.getInfoLabel('Skin.String(AutoDim.%s)' % key)


def sset(key, value):
    # quoted: labels hold commas
    xbmc.executebuiltin('Skin.SetString(AutoDim.%s,"%s")' % (key, str(value).replace('"', "'")))


def is_on():
    return xbmc.getCondVisibility('Skin.HasSetting(AutoDim)')


def to_int(text, default):
    try:
        return int(text)
    except (TypeError, ValueError):
        return default


def minutes(hhmm, default):
    try:
        h, m = hhmm.strip().split(':')
        return (int(h) % 24) * 60 + int(m) % 60
    except Exception:
        return minutes(default, '00:00') if default != hhmm else 0


def load():
    cfg = {}
    for p in PERIODS:
        t, d, w = DEFAULTS[p]
        tt = sget(p + '.Time') or t
        cfg[p] = {'t': minutes(tt, t), 'time': tt,
                  'd': to_int(sget(p + '.Dim'), d) if sget(p + '.Dim') != '' else d,
                  'w': to_int(sget(p + '.Warm'), w) if sget(p + '.Warm') != '' else w}
    fade = sget('Fade')
    cfg['fade'] = to_int(fade, 30) if fade != '' else 30
    return cfg


def warm_name(w):
    return S((32283, 32280, 32281, 32282)[max(0, min(3, w))])


def dim_name(d):
    return '%d %%' % d if d else S(32283)


def write_labels(cfg):
    """Fill the display strings the Style page shows as label2 (and the stored values on first use)."""
    for p in PERIODS:
        c = cfg[p]
        hhmm = '%02d:%02d' % (c['t'] // 60, c['t'] % 60)
        if sget(p + '.Time') != hhmm:
            sset(p + '.Time', hhmm)
        if sget(p + '.Dim') != str(c['d']):
            sset(p + '.Dim', c['d'])
        if sget(p + '.Warm') != str(c['w']):
            sset(p + '.Warm', c['w'])
        sset(p + '.DimL', dim_name(c['d']))
        sset(p + '.WarmL', warm_name(c['w']))
    if sget('Fade') != str(cfg['fade']):
        sset('Fade', cfg['fade'])
    sset('FadeL', S(32279) % cfg['fade'] if cfg['fade'] else S(32278))


def level_at(cfg, m):
    """(period name, dim %, warm 0..3) at minute-of-day m; fades from the previous period over cfg['fade'] minutes."""
    order = sorted(PERIODS, key=lambda p: cfg[p]['t'])
    cur = order[-1]
    for p in order:
        if cfg[p]['t'] <= m:
            cur = p
    prev = order[(order.index(cur) - 1) % len(order)]
    since = (m - cfg[cur]['t']) % 1440
    f = min(1.0, since / float(cfg['fade'])) if cfg['fade'] else 1.0
    d = cfg[prev]['d'] + (cfg[cur]['d'] - cfg[prev]['d']) * f
    w = cfg[prev]['w'] + (cfg[cur]['w'] - cfg[prev]['w']) * f
    return cur, d, w


def show(d, w):
    d5 = int(round(d / 5.0)) * 5
    d5 = max(0, min(50, d5))
    wi = max(0, min(3, int(round(w))))
    if d5:
        HOME.setProperty('MadnoxDim', str(d5))
    else:
        HOME.clearProperty('MadnoxDim')
    if wi:
        HOME.setProperty('MadnoxWarm', str(wi))
    else:
        HOME.clearProperty('MadnoxWarm')
    return d5, wi


def now_text(name, d5, wi):
    if not d5 and not wi:
        return '%s: %s' % (S(PERIOD_STR[name]), S(32283))
    return S(32286) % (S(PERIOD_STR[name]), dim_name(d5), warm_name(wi))


def clear():
    HOME.clearProperty('AutoDimPeriod')
    HOME.clearProperty('MadnoxDim')
    HOME.clearProperty('MadnoxWarm')
    sset('NowL', '')


def now_minutes():
    t = time.localtime()
    return t.tm_hour * 60 + t.tm_min


def apply_now(cfg=None):
    if not is_on():
        clear()
        return False
    cfg = cfg or load()
    name, d, w = level_at(cfg, now_minutes())
    d5, wi = show(d, w)
    text = now_text(name, d5, wi)
    sset('NowL', text)
    # tell the user when a period starts (and when Auto Dim first takes effect this Kodi run)
    if HOME.getProperty('AutoDimPeriod') != name:
        HOME.setProperty('AutoDimPeriod', name)
        toast(text)
    return True


def toast(text):
    xbmcgui.Dialog().notification(S(32270), text, ICON, 4000, False)


def loop():
    """One light loop per Kodi run: re-applies every minute while Auto Dim is on. Heartbeat guards duplicates."""
    beat = HOME.getProperty('AutoDimBeat')
    if beat and time.time() - float(beat or 0) < LOOP_SECONDS * 2.5:
        return
    token = str(time.time())
    HOME.setProperty('AutoDimLoop', token)
    monitor = xbmc.Monitor()
    log('loop started')
    while not monitor.abortRequested():
        HOME.setProperty('AutoDimBeat', str(time.time()))
        if not apply_now():
            break
        if monitor.waitForAbort(LOOP_SECONDS) or HOME.getProperty('AutoDimLoop') != token:
            break
    HOME.clearProperty('AutoDimBeat')
    log('loop stopped')


def edit(key):
    cfg = load()
    if key == 'Fade':
        cfg['fade'] = FADES[(FADES.index(cfg['fade']) + 1) % len(FADES)] if cfg['fade'] in FADES else 30
    else:
        try:
            period, what = key.split('.')
        except ValueError:
            return
        if period not in PERIODS:
            return
        c = cfg[period]
        if what == 'Time':
            default = '%02d:%02d' % (c['t'] // 60, c['t'] % 60)
            got = xbmcgui.Dialog().numeric(2, '%s - %s' % (S(PERIOD_STR[period]), S(32287)), default)
            if not got:
                return
            c['t'] = minutes(got, default)
        elif what == 'Dim':
            c['d'] = DIMS[(DIMS.index(c['d']) + 1) % len(DIMS)] if c['d'] in DIMS else 0
        elif what == 'Warm':
            c['w'] = WARMS[(c['w'] + 1) % len(WARMS)] if c['w'] in WARMS else 0
    write_labels(cfg)
    apply_now(cfg)


def preview():
    cfg = load()
    monitor = xbmc.Monitor()
    for p in PERIODS:
        c = cfg[p]
        d5, wi = show(c['d'], c['w'])
        sset('NowL', '%s > %s' % (S(32284), now_text(p, d5, wi)))
        xbmcgui.Dialog().notification(S(32270), now_text(p, d5, wi), ICON, 2800, False)
        if monitor.waitForAbort(3):
            return
    HOME.clearProperty('AutoDimPeriod')
    if not apply_now(cfg):
        clear()


def run(params):
    cmd = params.get('cmd', 'check')
    if cmd == 'off':
        clear()
        return
    if cmd == 'set':
        edit(params.get('key', ''))
    elif cmd == 'preview':
        preview()
        return
    else:
        write_labels(load())
    if apply_now():
        loop()
