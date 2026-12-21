"""
Import from another skin (item 16): RunScript(script.skin.madnox,action=skin_import)

Each supported skin has a map in resources/imports/<skin id>.json:
  {"format": "madnox-import", "skin": "skin.arctic.fuse.3", "name": "Arctic Fuse 3",
   "map": [{"from": "<their setting>", "to": "<Madnox setting>", "type": "bool|color", "invert": false}]}

Their settings are read from special://profile/addon_data/<skin id>/settings.xml (or a file the user browses to).
Only values that would change something are shown; the user confirms, the Presets auto-backup is saved, the
values are applied with Skin.SetBool / Reset / SetString and the skin reloads once.
"""
import json
import re
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib import preset_manager

IMPORTS_DIR = 'special://home/addons/script.skin.madnox/resources/imports/'
HEX8 = re.compile(r'[0-9A-Fa-f]{8}')


def _s(sid):
    return xbmc.getLocalizedString(sid)


def _log(msg, level=xbmc.LOGINFO):
    xbmc.log(f'[Madnox Import] {msg}', level)


def _read_text(path):
    f = xbmcvfs.File(path)
    try:
        return f.read()
    finally:
        f.close()


def _list_maps():
    """[(name, skin id, map entries)] sorted by name."""
    maps = []
    if not xbmcvfs.exists(IMPORTS_DIR):
        return maps
    for f in xbmcvfs.listdir(IMPORTS_DIR)[1]:
        if not f.lower().endswith('.json'):
            continue
        try:
            data = json.loads(_read_text(IMPORTS_DIR + f))
        except ValueError:
            _log(f'bad map file {f}', xbmc.LOGERROR)
            continue
        if data.get('format') == 'madnox-import' and isinstance(data.get('map'), list):
            maps.append((data.get('name', data['skin']), data['skin'], data['map']))
    return sorted(maps, key=lambda m: m[0].lower())


def _settings_path(skin_id):
    return f'special://profile/addon_data/{skin_id}/settings.xml'


def _read_settings(path):
    """{lower-case id: value} from a Kodi skin settings.xml, or None."""
    try:
        root = ET.fromstring(_read_text(path))
    except ET.ParseError:
        return None
    return {s.get('id', '').lower(): (s.text or '').strip() for s in root.iter('setting')}


def _current(entry):
    if entry['type'] == 'bool':
        return 'true' if xbmc.getCondVisibility(f"Skin.HasSetting({entry['to']})") else 'false'
    return xbmc.getInfoLabel(f"Skin.String({entry['to']})").upper()


def _changes(entries, theirs):
    """[(entry, new value, old value)] for every mapped value that differs from Madnox's."""
    out = []
    for e in entries:
        value = theirs.get(e['from'].lower(), '')
        if not value:
            continue
        if e['type'] == 'bool':
            if value not in ('true', 'false'):
                continue
            if e.get('invert'):
                value = 'false' if value == 'true' else 'true'
        elif e['type'] == 'color':
            if not HEX8.fullmatch(value):
                continue
            value = value.upper()
        else:
            continue
        old = _current(e)
        if old != value:
            out.append((e, value, old))
    return out


def _apply(changes):
    for e, value, _old in changes:
        sid = e['to']
        if e['type'] == 'bool':
            xbmc.executebuiltin(f'Skin.SetBool({sid})' if value == 'true' else f'Skin.Reset({sid})')
        else:
            xbmc.executebuiltin(f'Skin.SetString({sid},{value})')


def available():
    """Names of the supported skins whose saved settings are in this Kodi (setup wizard Import step)."""
    return [name for name, skin, _m in _list_maps() if xbmcvfs.exists(_settings_path(skin))]


def run(params=None):
    params = params or {}
    maps = _list_maps()
    if not maps:
        return
    found = [xbmcvfs.exists(_settings_path(skin)) for _n, skin, _m in maps]
    items = [xbmcgui.ListItem(name, _s(31852) if ok else _s(31853)) for (name, _s_id, _m), ok in zip(maps, found)]
    idx = xbmcgui.Dialog().select(_s(31851), items, useDetails=True)
    if idx < 0:
        return
    name, skin, entries = maps[idx]
    path = _settings_path(skin)
    if not found[idx]:
        path = xbmcgui.Dialog().browse(1, _s(31854) % name, 'files', '.xml')
        if not path:
            return
    theirs = _read_settings(path)
    if theirs is None:
        xbmcgui.Dialog().ok(_s(31851), _s(31855) % name)
        return
    changes = _changes(entries, theirs)
    if not changes:
        xbmcgui.Dialog().ok(_s(31851), _s(31855) % name)
        return
    # One checklist: every change ticked, untick to skip, OK applies, Cancel stops
    lines = [xbmcgui.ListItem(f"{e.get('label') or e['to']}:  {old or '-'}  ->  {new}") for e, new, old in changes]
    picked = xbmcgui.Dialog().multiselect(f'{_s(31851)}: {name}', lines, preselect=list(range(len(lines))))
    if not picked:
        return
    changes = [changes[i] for i in picked]
    if params.get('backup') != '0':  # the wizard passes 0 when its Look step already saved the backup
        preset_manager._auto_backup()
    _apply(changes)
    _log(f'imported {len(changes)} settings from {skin} ({path})')
    xbmcgui.Dialog().notification(_s(31851), name, xbmcgui.NOTIFICATION_INFO)
    if params.get('reload') == '0':
        return  # the setup wizard reloads once at the end
    xbmc.sleep(1000)
    xbmc.executebuiltin('ReloadSkin()')
