import json

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

# Pinned settings (open item 13 #5 'Favourite settings', 2026-11-07; shown to users as Pinned). action=favourites
# Settings search lets you star a setting; the stars show on the side blade (Home > Favourite settings) and on
# Skin settings > Favourites. The list lives in addon_data/script.skin.madnox/favourites.json (survives a settings
# reset); the skin only sees a mirror in Skin strings Fav.N.Label / Fav.N.Value (N = 1..8, only the first <limit>
# are mirrored) plus FavLimit. cmd=refresh re-mirrors (run before the blade / tab opens), cmd=use slot=N, cmd=edit,
# cmd=limit.

PATH = 'special://profile/addon_data/script.skin.madnox/favourites.json'
MAX = 8
TAG = '[favourites]'

FALLBACK = {
    32252: 'Pinned settings',
    32253: 'Edit entries',
    32254: 'Pin limit',
    32255: 'Nothing pinned yet. Open Search settings (Up from the category list), pick a setting and choose Pin this setting.',
    32256: 'Go to setting',
    32257: 'Pin this setting',
    32258: 'Unpin this setting',
    32259: 'All %d pins are in use. Raise the pin limit in Skin settings > Pinned.',
    32260: 'Pinned',
    32261: 'Unpinned',
    32262: 'On',
    32263: 'Off',
    32264: 'Move up',
    32265: 'How many settings stay pinned, 1 to 8. A lower number hides the extra ones, it does not unpin them.',
    32266: 'Settings you pinned from Settings search. Select flips a switch right here, or jumps to the setting. Edit entries removes or reorders them.',
    32267: 'Nothing pinned yet',
    32268: 'Manage list',
    32269: 'Pinned',
}


def S(string_id):
    try:
        text = xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id)
    except Exception:
        text = ''
    return text or FALLBACK.get(string_id, '')


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def _esc(value):
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def load():
    if not xbmcvfs.exists(PATH):
        return []
    try:
        f = xbmcvfs.File(PATH)
        try:
            data = json.loads(f.read() or '[]')
        finally:
            f.close()
        return [d for d in data if isinstance(d, dict) and 'id' in d and 'group' in d]
    except Exception as e:
        log('cannot read favourites: %s' % e)
        return []


def save(items):
    folder = xbmcvfs.translatePath('special://profile/addon_data/script.skin.madnox/')
    if not xbmcvfs.exists(folder):
        xbmcvfs.mkdirs(folder)
    f = xbmcvfs.File(PATH, 'w')
    try:
        f.write(json.dumps(items, indent=1, ensure_ascii=False))
    finally:
        f.close()


def limit():
    value = xbmc.getInfoLabel('Skin.String(FavLimit)')
    return min(MAX, max(1, int(value))) if value.isdigit() else MAX


def fav_key(e):
    return (int(e['group']), int(e['id']), e.get('page', ''))


def find(items, e):
    for i, f in enumerate(items):
        if fav_key(f) == fav_key(e):
            return i
    return -1


def _value(f):
    if not f.get('toggle'):
        return ''
    on = bool(xbmc.getCondVisibility('Skin.HasSetting(%s)' % f['toggle']))
    if f.get('invert'):
        on = not on
    return S(32262 if on else 32263)


def _set(name, value):
    xbmc.executebuiltin('Skin.SetString(%s,%s)' % (name, _esc(value)) if value else 'Skin.Reset(%s)' % name)


def sync(items=None):
    """Mirror the first <limit> favourites into the skin strings the blade and the tab read."""
    items = load() if items is None else items
    lim = limit()
    if not xbmc.getInfoLabel('Skin.String(FavLimit)'):
        xbmc.executebuiltin('Skin.SetString(FavLimit,%d)' % lim)
    for n in range(1, MAX + 1):
        f = items[n - 1] if n <= lim and n <= len(items) else None
        _set('Fav.%d.Label' % n, f['label'] if f else '')
        _set('Fav.%d.Value' % n, _value(f) if f else '')


def entry_to_fav(e):
    return {'group': e['group'], 'id': e['id'], 'page': e.get('page', ''), 'label': e['label'],
            'toggle': e.get('toggle', ''), 'invert': bool(e.get('toggle') and e.get('invert'))}


def is_favourite(e):
    return find(load(), e) >= 0


def menu(e):
    """Search result picked: Go to setting / Add or Remove favourite. True = go to the setting."""
    items = load()
    idx = find(items, e)
    toggle_label = S(32258) if idx >= 0 else S(32257)
    pick = xbmcgui.Dialog().select(e['label'], [S(32256), toggle_label])
    if pick == 0:
        return True
    if pick == 1:
        if idx >= 0:
            del items[idx]
            note = S(32261)
        elif len(items) >= limit():
            xbmcgui.Dialog().notification(S(32252), S(32259) % limit(), xbmcgui.NOTIFICATION_INFO, 4000)
            return False
        else:
            items.append(entry_to_fav(e))
            note = S(32260)
        save(items)
        sync(items)
        xbmcgui.Dialog().notification(S(32252), '%s: %s' % (note, e['label']), xbmcgui.NOTIFICATION_INFO, 2500)
    return False


def use(slot):
    items = load()[:limit()]
    if not 0 < slot <= len(items):
        return
    f = items[slot - 1]
    if f.get('toggle'):
        xbmc.executebuiltin('Skin.ToggleSetting(%s)' % f['toggle'])
        xbmc.sleep(150)
        sync()
        return
    from resources.lib import settings_search as ss
    entries = ss.build_index()
    match = [e for e in entries if fav_key(e) == fav_key(f)] or [e for e in entries if e['label'] == f['label']]
    if not match:
        xbmcgui.Dialog().notification(S(32252), f['label'], xbmcgui.NOTIFICATION_WARNING, 3000)
        return
    xbmc.executebuiltin('Dialog.Close(1115,true)')
    xbmc.sleep(300)
    ss.jump(match[0], ss.is_visible(match[0]))


def edit():
    """Pick a favourite -> Move up / Remove. Loops until cancelled."""
    last = 0
    while True:
        items = load()
        if not items:
            return
        shown = [xbmcgui.ListItem(f['label'], f.get('page', '')) for f in items]
        pick = xbmcgui.Dialog().select(S(32253), shown, useDetails=True, preselect=min(last, len(items) - 1))
        if pick < 0:
            return
        last = pick
        actions = ([S(32264)] if pick > 0 else []) + [S(32258)]
        act = xbmcgui.Dialog().select(items[pick]['label'], actions)
        if act < 0:
            continue
        if pick > 0 and act == 0:
            items[pick - 1], items[pick] = items[pick], items[pick - 1]
            last = pick - 1
        else:
            del items[pick]
        save(items)
        sync(items)


def set_limit():
    options = [str(n) for n in range(1, MAX + 1)]
    pick = xbmcgui.Dialog().select(S(32254), options, preselect=limit() - 1)
    if pick >= 0:
        xbmc.executebuiltin('Skin.SetString(FavLimit,%d)' % (pick + 1))
        xbmc.sleep(150)
        sync()


def run(params=None):
    params = params or {}
    cmd = params.get('cmd', 'refresh')
    if cmd == 'refresh':
        sync()
    elif cmd == 'use':
        use(int(params.get('slot', '0') or 0))
    elif cmd == 'edit':
        edit()
    elif cmd == 'limit':
        set_limit()
