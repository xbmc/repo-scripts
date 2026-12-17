import json
import os
import time
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib import settings_search, skin_settings
from resources.lib.apply_template import KEEP_ON_RESET, TEMPLATE_FILENAME

# Settings history + undo (2026-11-05, handoff open item 13a). action=settings_history
#   cmd=capture   diff live skin settings vs the last snapshot, store one change set (from window unload/onload)
#   (no cmd)      the history list: change sets newest first, undo one / undo a set / go to the setting,
#                 "Different from default" (vs settings_template.xml), clear history
# Kodi does not write skin settings.xml on change, so values are read live (Skin.HasSetting / Skin.String).

HOME = xbmcgui.Window(10000)
LOCK = 'SettingsHistory.Busy'
MAX_SETS = 200
STORE = 'special://profile/addon_data/script.skin.madnox/settings_history.json'
RELOAD_HINTS = ('modern', 'chrome', 'mainmenu', 'font', 'look', 'theme')
TAG = '[settings_history]'

S = settings_search.S
settings_search.FALLBACK.update({
    32149: 'Settings history', 32150: 'Different from default (%d)', 32151: 'Undo this change',
    32152: 'Undo all %d changes', 32153: 'Go to this setting', 32154: 'Reset to default', 32155: 'Clear history',
    32156: 'No changes recorded yet', 32157: '%d settings changed', 32158: '(empty)', 32159: 'Undone',
    32160: 'Some of these settings need a skin reload. Reload now?', 32161: 'Everything matches the default settings',
    32162: 'Today', 32163: 'Yesterday', 32164: 'Clear the whole settings history?', 32166: 'Undo', 32167: 'Go to', 32168: 'Reset', 32139: 'On', 32140: 'Off',
})


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


# ---- keys, values, names ------------------------------------------------------------------------------------

def _template():
    """id (lower) -> (type, default value) from settings_template.xml."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), TEMPLATE_FILENAME)
    out = {}
    try:
        for s in ET.parse(path).getroot().iter('setting'):
            if s.get('id'):
                out[s.get('id').lower()] = (s.get('type') or 'string', (s.text or '').strip())
    except Exception as e:
        log('template unreadable: %s' % e)
    return out


def _tracked(template, index):
    keys = {k: t for k, (t, _v) in template.items()}
    for e in index:
        for k in e.get('keys', ()):
            keys.setdefault(k, None)  # type unknown: decided by reading both ways
    return {k: t for k, t in keys.items() if not k.startswith(KEEP_ON_RESET)}


def _read(key, kind):
    if kind == 'bool':
        return 'true' if xbmc.getCondVisibility('Skin.HasSetting(%s)' % key) else 'false'
    if kind == 'string':
        return xbmc.getInfoLabel('Skin.String(%s)' % key)
    text = xbmc.getInfoLabel('Skin.String(%s)' % key)  # unknown type: a string wins, else the bool
    if text:
        return text
    return 'true' if xbmc.getCondVisibility('Skin.HasSetting(%s)' % key) else 'false'


def _kind(value, known):
    return known or ('bool' if value in ('true', 'false') else 'string')


def snapshot(tracked):
    return {k: _read(k, t) for k, t in tracked.items()}


def _names(index):
    """key -> best index entry (a control whose onclick changes that key)."""
    out = {}
    for e in index:
        for k in e.get('keys', ()):
            if k not in out or (len(e.get('keys', ())) < len(out[k].get('keys', ()))):
                out[k] = e
    return out


def show_value(v, kind, invert=False):
    if kind == 'bool':
        return S(32139) if (v == 'true') != invert else S(32140)
    return v if v else S(32158)


# ---- store --------------------------------------------------------------------------------------------------

def _load():
    path = xbmcvfs.translatePath(STORE)
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {'snapshot': None, 'sets': []}


def _save(data):
    path = xbmcvfs.translatePath(STORE)
    folder = os.path.dirname(path)
    if not xbmcvfs.exists(folder + os.sep):
        xbmcvfs.mkdirs(folder)
    data['sets'] = data['sets'][-MAX_SETS:]
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


# ---- capture ------------------------------------------------------------------------------------------------

def capture(source='', index=None, template=None):
    if HOME.getProperty(LOCK):
        return  # another capture is running; the next one picks the change up, nothing is lost
    HOME.setProperty(LOCK, '1')
    try:
        index = index if index is not None else settings_search.build_index()
        template = template if template is not None else _template()
        tracked = _tracked(template, index)
        now = snapshot(tracked)
        data = _load()
        old = data.get('snapshot')
        if old:
            changes = []
            for k, v in now.items():
                if k in old and old[k] != v:
                    changes.append({'key': k, 'old': old[k], 'new': v, 'type': _kind(v, tracked[k])})
            if changes:
                data['sets'].append({'time': int(time.time()), 'source': source, 'changes': changes})
                log('%d change(s) from %s: %s' % (len(changes), source or '?',
                                                  ', '.join(c['key'] for c in changes[:10])))
        data['snapshot'] = now
        _save(data)
    finally:
        HOME.clearProperty(LOCK)


# ---- undo ---------------------------------------------------------------------------------------------------

def _apply(key, value, kind):
    if kind == 'bool':
        xbmc.executebuiltin('Skin.SetBool(%s)' % key if value == 'true' else 'Skin.Reset(%s)' % key)
    elif value:
        xbmc.executebuiltin('Skin.SetString(%s,%s)' % (key, skin_settings._esc(value)))  # quoted: a comma would cut it
    else:
        xbmc.executebuiltin('Skin.Reset(%s)' % key)


def undo(changes, index, template):
    for c in changes:
        _apply(c['key'], c['old'], c['type'])
    xbmc.sleep(200)
    capture('undo', index, template)  # the undo itself is logged as a change set, so it can be undone too
    xbmcgui.Dialog().notification(S(32149), S(32159), xbmcgui.NOTIFICATION_INFO, 2000)
    if any(h in c['key'] for c in changes for h in RELOAD_HINTS) and xbmcgui.Dialog().yesno(S(32149), S(32160)):
        xbmc.executebuiltin('ReloadSkin()')
        return True
    return False


# ---- UI -----------------------------------------------------------------------------------------------------

def _when(ts):
    t = time.localtime(ts)
    today = time.localtime()
    hm = time.strftime('%H:%M', t)
    if t[:3] == today[:3]:
        return '%s %s' % (S(32162), hm)
    if t[:3] == time.localtime(time.time() - 86400)[:3]:
        return '%s %s' % (S(32163), hm)
    return time.strftime('%d %b %H:%M', t)


def _label(c, names):
    e = names.get(c['key'])
    name = e['label'] if e else c['key']
    inv = bool(e) and c['key'] in e.get('invert', ())  # show the switch as the user sees it
    return '%s:  %s  >  %s' % (name, show_value(c['old'], c['type'], inv), show_value(c['new'], c['type'], inv)), e


def _confirm(c, e, detail, yes_label, index, template):
    """Dialog naming exactly what will change, with a pill per action. Returns True when the chain should close."""
    name = e['label'] if e else c['key']
    msg = '[B]%s[/B][CR]%s' % (name, detail) + ('[CR][COLOR grey]%s[/COLOR]' % e['page'] if e else '')
    if e:
        # yesnocustom: 1 = yes, 2 = custom, 0 = no, -1 = back
        pick = xbmcgui.Dialog().yesnocustom(S(32149), msg, S(32167), nolabel=xbmc.getLocalizedString(222),
                                            yeslabel=yes_label)
    else:
        pick = 1 if xbmcgui.Dialog().yesno(S(32149), msg, nolabel=xbmc.getLocalizedString(222),
                                           yeslabel=yes_label) else 0
    if pick == 1:
        return undo([c], index, template) or True
    if pick == 2:
        settings_search.jump(e, settings_search.is_visible(e))
        return True
    return False


def _confirm_change(c, names, when, index, template):
    text, e = _label(c, names)
    inv = bool(e) and c['key'] in e.get('invert', ())
    detail = '%s  >  %s    [COLOR grey]%s[/COLOR]' % (show_value(c['old'], c['type'], inv),
                                                    show_value(c['new'], c['type'], inv), when)
    return _confirm(c, e, detail, S(32166), index, template)


def _confirm_set(cs, names, index, template):
    lines = []
    for c in cs['changes'][:8]:
        lines.append(_label(c, names)[0])
    if len(cs['changes']) > 8:
        lines.append('...')
    msg = '[B]%s[/B]  [COLOR grey]%s[/COLOR][CR]%s' % (S(32157) % len(cs['changes']), _when(cs['time']),
                                                        '[CR]'.join(lines))
    if xbmcgui.Dialog().yesno(S(32149), msg, nolabel=xbmc.getLocalizedString(222),
                              yeslabel=S(32166)):
        return undo(cs['changes'], index, template) or True
    return False


def _open_set(cs, names, index, template):
    items = [xbmcgui.ListItem('[B]%s[/B]' % (S(32152) % len(cs['changes'])))]
    for c in cs['changes']:
        text, e = _label(c, names)
        li = xbmcgui.ListItem(text)
        li.setLabel2(e['page'] if e else c['key'])
        items.append(li)
    while True:
        pick = xbmcgui.Dialog().select('%s - %s' % (_when(cs['time']), S(32157) % len(cs['changes'])), items,
                                       useDetails=True)
        if pick < 0:
            return False
        if pick == 0:
            if _confirm_set(cs, names, index, template):
                return True
        elif _confirm_change(cs['changes'][pick - 1], names, _when(cs['time']), index, template):
            return True


def _defaults(names, index, template):
    tracked = _tracked(template, index)
    diffs = []
    for k, (kind, default) in sorted(template.items()):
        if k not in tracked:
            continue
        live = _read(k, kind)
        if kind == 'bool':
            default = 'true' if default.lower() == 'true' else 'false'
        if live != default:
            diffs.append({'key': k, 'old': default, 'new': live, 'type': kind})
    return diffs


def _show_defaults(diffs, names, index, template):
    if not diffs:
        xbmcgui.Dialog().ok(S(32149), S(32161))
        return False
    # named settings first: those are the ones a user can recognise
    diffs.sort(key=lambda c: (c['key'] not in names, (names[c['key']]['page'] if c['key'] in names else c['key'])))
    items = []
    for c in diffs:
        e = names.get(c['key'])
        # settings with no control of their own (internal values, timers) are listed after the named ones, greyed
        inv = bool(e) and c['key'] in e.get('invert', ())
        text = '%s:  %s' % (e['label'] if e else c['key'], show_value(c['new'], c['type'], inv))
        li = xbmcgui.ListItem(text if e else '[COLOR grey]%s[/COLOR]' % text)
        li.setLabel2('%s  -  %s: %s' % (e['page'] if e else c['key'], S(32154), show_value(c['old'], c['type'], inv)))
        items.append(li)
    pick = xbmcgui.Dialog().select(S(32150) % len(diffs), items, useDetails=True)
    if pick < 0:
        return False
    c, e = diffs[pick], names.get(diffs[pick]['key'])
    inv = bool(e) and c['key'] in e.get('invert', ())
    detail = '%s  >  %s    [COLOR grey]%s[/COLOR]' % (show_value(c['new'], c['type'], inv),
                                                    show_value(c['old'], c['type'], inv), S(32154))
    return _confirm(c, e, detail, S(32168), index, template)


def show():
    index = settings_search.build_index()
    template = _template()
    capture('history', index, template)  # catch anything changed since the last window closed
    names = _names(index)
    data = _load()
    sets = list(reversed(data['sets']))
    diffs = _defaults(names, index, template)
    items, rows = [], []
    li = xbmcgui.ListItem(S(32150) % len(diffs))
    li.setLabel2(S(32154))
    items.append(li); rows.append(('defaults', None))
    for cs in sets:
        if len(cs['changes']) == 1:
            text, e = _label(cs['changes'][0], names)
            li = xbmcgui.ListItem(text)
            li.setLabel2('%s  -  %s' % (_when(cs['time']), e['page'] if e else cs['changes'][0]['key']))
        else:
            li = xbmcgui.ListItem(S(32157) % len(cs['changes']))
            first = [(names[c['key']]['label'] if c['key'] in names else c['key']) for c in cs['changes'][:3]]
            li.setLabel2('%s  -  %s%s' % (_when(cs['time']), ', '.join(first), '...' if len(cs['changes']) > 3 else ''))
        items.append(li); rows.append(('set', cs))
    if sets:
        items.append(xbmcgui.ListItem(S(32155))); rows.append(('clear', None))
    else:
        li = xbmcgui.ListItem(S(32156))
        items.append(li); rows.append(('none', None))
    pick = xbmcgui.Dialog().select(S(32149), items, useDetails=True)
    if pick < 0:
        return
    kind, cs = rows[pick]
    if kind == 'defaults':
        _show_defaults(diffs, names, index, template)
    elif kind == 'set':
        if len(cs['changes']) == 1:
            _confirm_change(cs['changes'][0], names, _when(cs['time']), index, template)
        else:
            _open_set(cs, names, index, template)
    elif kind == 'clear' and xbmcgui.Dialog().yesno(S(32149), S(32164)):
        data['sets'] = []
        _save(data)


def run(params=None):
    params = params or {}
    if params.get('cmd') == 'capture':
        capture(params.get('source', ''))
    else:
        show()
