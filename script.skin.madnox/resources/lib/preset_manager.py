"""Madnox Preset Manager (window Custom_1132_PresetManager.xml).

Presets are single JSON files in addon_data/script.skin.madnox/presets/:
    {"format": "madnox-preset", "version": 1, "name": ..., "created": "YYYY-MM-DD HH:MM",
     "skin_version": ..., "settings": {id: [type, value], ...},
     "menus": {"lane": "v3" | "v2", "files": {name: text}}}   <- optional (step 3b)
"menus" holds this skin's Skin Shortcuts menu/widget files. Since 2026-12-16 the helper never reads or writes
Skin Shortcuts' files (the Kodi repository asked, xbmc/repo-scripts#3034): Madnox Tools (script.madnox.tools,
KittmasterRepo only) adds them to a saved preset and writes them back on load (its menus.py), when it is
enabled. Without Tools, presets hold and restore skin settings only; a preset's "menus" key is kept as it is.
Before every load the current setup (settings, + menus with Tools) is saved as AUTO_BACKUP (one file, overwritten).

Looks (step 3d) are shipped partial presets in resources/looks/*.json, offered on Skin settings > Style
(action=looks -> run_looks()):
    {"format": "madnox-look", "order": n, "name": <string id>, "description": <string id>, "settings": {...}}
Applying one only sets its listed keys (nothing else is reset, menus are never touched).
File name: <SafeName>_YYYY-MM-DD_HH-MM.json (no ':' so it is valid on Windows, Linux and Android).

Loading applies each setting with Skin.SetBool / SetString / Reset (skin_settings.apply_settings) and reloads
the skin once. Copying settings.xml over the live file is unreliable: Kodi keeps skin settings in memory and
saves them over the copy.

Legacy: plain skin settings.xml copies (*.xml, the pre-2026-10-17 format) are still listed, loaded and
imported; an import is converted to the new format. All file access goes through xbmcvfs so the same code
works on every platform and on network/USB paths picked in the browse dialog.
"""
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import lane, skin_settings

SKIN_SETTINGS = 'special://profile/addon_data/skin.madnox/settings.xml'
PRESETS_DIR = 'special://profile/addon_data/script.skin.madnox/presets/'
FORMAT = 'madnox-preset'
VERSION = 1
BAD_CHARS = '\\/:*?"<>|'
STAMP_RE = r'_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}$'
AUTO_BACKUP = 'Auto-backup before last load.json'
# A copy of the preset being loaded, for Madnox Tools to read its menus from: the auto-backup written before the
# load may be the very file being loaded
PENDING_MENUS = 'special://profile/addon_data/script.skin.madnox/menus_pending.json'
TOOLS = 'script.madnox.tools'
LOOKS_DIR = 'special://home/addons/script.skin.madnox/resources/looks/'


def _s(sid):
    """Skin string (31000-31999 live in skin.madnox's strings.po)."""
    return xbmc.getLocalizedString(sid)


def _log(msg, level=xbmc.LOGINFO):
    xbmc.log(f'[Madnox Presets] {msg}', level)


def _join(folder, name):
    """Join a folder returned by Kodi (any platform/protocol) and a file name."""
    if folder.endswith(('/', '\\')):
        return folder + name
    return folder + ('\\' if '\\' in folder and '/' not in folder else '/') + name


def _read_text(path):
    f = xbmcvfs.File(path)
    try:
        return f.read()
    finally:
        f.close()


def _write_text(path, text):
    f = xbmcvfs.File(path, 'w')
    try:
        return bool(f.write(text))
    finally:
        f.close()


def _safe_name(text):
    name = ''.join(c for c in text if c not in BAD_CHARS and c.isprintable()).strip().strip('.')
    return name[:60] or 'Madnox'


def _stamp():
    return datetime.now().strftime('%Y-%m-%d_%H-%M')


def _settings_from_xml(text):
    """{id: [type, value]} from settings.xml text; None if it is not a skin settings file."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    if root.tag != 'settings':
        return None
    out = {}
    for s in root.findall('setting'):
        sid = s.get('id')
        if sid:
            out[sid] = [s.get('type', 'bool'), s.text or '']
    return out


def _parse_preset(text):
    """(name, created, settings, menus) from new JSON or legacy XML text; None when unreadable."""
    text = text.lstrip('﻿')
    if text.lstrip().startswith('{'):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if data.get('format') != FORMAT or not isinstance(data.get('settings'), dict):
            return None
        # menus are only carried along here; Madnox Tools checks the file names before it writes any of them
        menus = data.get('menus') if isinstance(data.get('menus'), dict) else None
        return data.get('name', ''), data.get('created', ''), data['settings'], menus
    settings = _settings_from_xml(text)
    return ('', '', settings, None) if settings else None


def _current_settings():
    return _settings_from_xml(_read_text(SKIN_SETTINGS)) or {}


def _lane():
    return 'v3' if lane.is_v3() else 'v2'


def _tools():
    """Madnox Tools handles the menu files (System.AddonIsEnabled: HasAddon is true for a disabled add-on too)."""
    return xbmc.getCondVisibility(f'System.AddonIsEnabled({TOOLS})')


def _tools_menus(cmd, path):
    """Madnox Tools: attach the current menus to the preset at path, or restore them from it. Waits until done."""
    xbmcgui.Window(10000).setProperty('Madnox.Tools.PresetFile', path)
    xbmc.executebuiltin(f'RunScript({TOOLS},action=menus,cmd={cmd})', True)


def _preset_data(name, settings, created=None, menus=None):
    try:
        skin_version = xbmcaddon.Addon('skin.madnox').getAddonInfo('version')
    except RuntimeError:
        skin_version = ''
    return {'format': FORMAT, 'version': VERSION, 'name': name,
            'created': created or datetime.now().strftime('%Y-%m-%d %H:%M'),
            'skin_version': skin_version, 'settings': settings, **({'menus': menus} if menus else {})}


def _list_looks():
    """[(order, name, description, settings)] for the shipped Looks."""
    looks = []
    if not xbmcvfs.exists(LOOKS_DIR):
        return looks
    for f in xbmcvfs.listdir(LOOKS_DIR)[1]:
        if not f.lower().endswith('.json'):
            continue
        try:
            data = json.loads(_read_text(LOOKS_DIR + f))
        except ValueError:
            _log(f'bad look file {f}', xbmc.LOGERROR)
            continue
        if data.get('format') == 'madnox-look' and isinstance(data.get('settings'), dict):
            looks.append((data.get('order', 99), _s(data['name']), _s(data['description']), data['settings']))
    return sorted(looks, key=lambda l: l[0])


def _apply_partial(settings):
    """Set only the given keys (a Look); everything else is left alone."""
    for sid, (stype, value) in settings.items():
        if stype == 'bool':
            xbmc.executebuiltin(f'Skin.SetBool({sid})' if value == 'true' else f'Skin.Reset({sid})')
        elif value == '':
            xbmc.executebuiltin(f'Skin.Reset({sid})')
        else:
            xbmc.executebuiltin(f'Skin.SetString({sid},{skin_settings._esc(value)})')


def _list_files():
    if not xbmcvfs.exists(PRESETS_DIR):
        return []
    _dirs, files = xbmcvfs.listdir(PRESETS_DIR)
    return [f for f in files if f.lower().endswith(('.json', '.xml'))]


def _auto_backup():
    """Safety net before any load or Look: the current setup (settings, + menus with Madnox Tools), overwriting
    the previous one."""
    current = _current_settings()
    if current:
        xbmcvfs.mkdirs(PRESETS_DIR)  # the folder may not exist yet if Manage Presets was never opened
        if not _write_text(PRESETS_DIR + AUTO_BACKUP, json.dumps(_preset_data(_s(31776), current), indent=1)):
            xbmc.log('[script.skin.madnox] preset auto-backup could not be written', xbmc.LOGWARNING)
        elif _tools():
            _tools_menus('attach', PRESETS_DIR + AUTO_BACKUP)


class PresetManagerUI(xbmcgui.WindowXMLDialog):
    def onInit(self):
        xbmcvfs.mkdirs(PRESETS_DIR)
        self.preset_list_control = self.getControl(900)
        self.populate_list()

    def populate_list(self):
        self.preset_list_control.reset()
        use_12_hour = xbmc.getCondVisibility('Skin.HasSetting(Madnox.Presets.Use12Hour)')
        rows = []
        for file in _list_files():
            stem = file.rsplit('.', 1)[0]
            match = re.search(r'^(.*)_(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2})$', stem)
            name, date_part, time_part = match.groups() if match else (stem, '', '')
            if file.lower().endswith('.json'):
                parsed = _parse_preset(_read_text(PRESETS_DIR + file))
                if parsed and parsed[0]:
                    name = parsed[0]
                if parsed and not date_part and re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$', parsed[1] or ''):
                    date_part, time_part = parsed[1][:10], parsed[1][11:].replace(':', '-')
            if date_part:
                if use_12_hour:
                    shown = datetime.strptime(time_part, '%H-%M').strftime('%I:%M %p').lstrip('0')
                else:
                    shown = time_part.replace('-', ':')
                label2 = f'{date_part} • {shown}'
            else:
                label2 = _s(31795)
            rows.append((date_part + time_part, file, name, label2))
        rows.sort(reverse=True)  # newest first
        for _key, file, name, label2 in rows:
            item = xbmcgui.ListItem(name)
            item.setLabel2(label2)
            item.setProperty('full_filename', file)
            self.preset_list_control.addItem(item)

    def get_selected_filename(self):
        item = self.preset_list_control.getSelectedItem()
        return item.getProperty('full_filename') if item else None

    def onClick(self, controlId):
        if controlId == 9001:
            self.close()
        elif controlId == 9002:
            self.create_preset()
        elif controlId == 9003:
            self.import_preset()
        elif controlId == 9004:
            self.export_preset()
        elif controlId == 9005:
            self.delete_all_presets()
        elif controlId == 9006:  # AM/PM toggle
            xbmc.executebuiltin('Skin.ToggleSetting(Madnox.Presets.Use12Hour)')
            xbmc.sleep(100)
            self.populate_list()
        elif controlId == 9104:
            self.load_selected()
        elif controlId == 9105:
            self.rename_selected()
        elif controlId == 9106:
            self.delete_selected()

    def onAction(self, action):
        if action.getId() in [9, 10, 92, 216]:
            self.close()

    # ==========================================
    # ACTION LOGIC
    # ==========================================

    def _save_current(self, folder, name):
        """Write the current setup as a preset into folder; returns the file name or None."""
        settings = _current_settings()
        if not settings:
            _log('could not read the current skin settings', xbmc.LOGERROR)
            return None
        # menus (Madnox Tools only): asked first, added by Tools once the settings are written
        menus = _tools() and xbmcgui.Dialog().yesno(_s(31769), _s(31770), nolabel=_s(31771), yeslabel=_s(31772))
        filename = f'{_safe_name(name)}_{_stamp()}.json'
        path = _join(folder, filename)
        if xbmcvfs.exists(path) and not xbmcgui.Dialog().yesno(_s(31769), _s(31794) % filename):
            return None
        if not _write_text(path, json.dumps(_preset_data(name, settings), indent=1)):
            return None
        if menus:
            _tools_menus('attach', path)
        _log(f"saved {len(settings)} settings{' + menus' if menus else ''} to {path}")
        return filename

    def create_preset(self):
        keyboard = xbmc.Keyboard('', _s(31777))
        keyboard.doModal()
        if not keyboard.isConfirmed():
            return
        name = keyboard.getText().strip() or 'Madnox'
        if self._save_current(PRESETS_DIR, name):
            xbmcgui.Dialog().notification(_s(31769), _s(31778), xbmcgui.NOTIFICATION_INFO)
            self.populate_list()
        else:
            xbmcgui.Dialog().notification(_s(31769), _s(31779), xbmcgui.NOTIFICATION_ERROR)

    def import_preset(self):
        path = xbmcgui.Dialog().browse(1, _s(31780), 'files', '.json|.xml')
        if not path or path.endswith(('/', '\\')):
            return
        parsed = _parse_preset(_read_text(path))
        if not parsed:
            xbmcgui.Dialog().ok(_s(31796), _s(31781))
            return
        name, created, settings, menus = parsed
        if not name:
            base = re.split(r'[\\/]', path)[-1].rsplit('.', 1)[0]
            name = re.sub(STAMP_RE, '', base) or 'Imported'
        filename = f'{_safe_name(name)}_{_stamp()}.json'
        if _write_text(PRESETS_DIR + filename, json.dumps(_preset_data(name, settings, created, menus), indent=1)):
            xbmcgui.Dialog().notification(_s(31796), _s(31782), xbmcgui.NOTIFICATION_INFO)
            self.populate_list()
        else:
            xbmcgui.Dialog().notification(_s(31796), _s(31783), xbmcgui.NOTIFICATION_ERROR)

    def export_preset(self):
        folder = xbmcgui.Dialog().browse(3, _s(31784), 'files')
        if not folder:
            return
        if self._save_current(folder, 'Madnox_Export'):
            xbmcgui.Dialog().notification(_s(31797), _s(31785), xbmcgui.NOTIFICATION_INFO)
        else:
            xbmcgui.Dialog().notification(_s(31797), _s(31786), xbmcgui.NOTIFICATION_ERROR)

    def delete_all_presets(self):
        if self.preset_list_control.size() == 0:
            return
        if xbmcgui.Dialog().yesno(_s(31769), _s(31787), autoclose=5000):
            for f in _list_files():
                xbmcvfs.delete(PRESETS_DIR + f)
            self.populate_list()
            xbmcgui.Dialog().notification(_s(31769), _s(31788), xbmcgui.NOTIFICATION_INFO)

    def load_selected(self):
        filename = self.get_selected_filename()
        if not filename:
            return
        parsed = _parse_preset(_read_text(PRESETS_DIR + filename))
        if not parsed or not parsed[2]:
            xbmcgui.Dialog().notification(_s(31769), _s(31789), xbmcgui.NOTIFICATION_ERROR)
            return
        label = self.preset_list_control.getSelectedItem().getLabel()
        if not xbmcgui.Dialog().yesno(_s(31769), _s(31790) % label, autoclose=5000):
            return
        # Menus need Madnox Tools; without it the preset's settings load and its menus are left out
        menus = parsed[3] if _tools() else None
        if menus and menus.get('lane') != _lane():
            xbmcgui.Dialog().ok(_s(31769), _s(31775))
            menus = None
        elif menus and not xbmcgui.Dialog().yesno(_s(31769), _s(31773), nolabel=_s(31771), yeslabel=_s(31774)):
            menus = None
        if menus:
            # Tools reads them from a copy: the auto-backup below may overwrite the very file being loaded
            _write_text(PENDING_MENUS, _read_text(PRESETS_DIR + filename))
        _auto_backup()
        # Applied by run() once the window is destroyed: ReloadSkin from inside a Python window's
        # callback (window still alive) crashed Kodi (2026-10-17)
        self.pending_load = (filename, {k: (v[0], v[1]) for k, v in parsed[2].items()}, menus, False)
        self.close()

    def rename_selected(self):
        filename = self.get_selected_filename()
        if not filename:
            return
        keyboard = xbmc.Keyboard(self.preset_list_control.getSelectedItem().getLabel(), _s(31792))
        keyboard.doModal()
        if not keyboard.isConfirmed() or not keyboard.getText().strip():
            return
        new_name = keyboard.getText().strip()
        parsed = _parse_preset(_read_text(PRESETS_DIR + filename))
        if not parsed:
            return
        stamp = re.search(STAMP_RE, filename.rsplit('.', 1)[0])
        new_filename = _safe_name(new_name) + (stamp.group(0) if stamp else '') + '.json'
        if new_filename.lower() == filename.lower():
            new_filename = filename  # capitals only: same file on Windows/macOS, so never write-then-delete it
        # Always rewritten in the new format; keeps the original created time when there is one
        if _write_text(PRESETS_DIR + new_filename, json.dumps(_preset_data(new_name, parsed[2], parsed[1], parsed[3]), indent=1)):
            if new_filename != filename:
                xbmcvfs.delete(PRESETS_DIR + filename)
            self.populate_list()

    def delete_selected(self):
        filename = self.get_selected_filename()
        if not filename:
            return
        label = self.preset_list_control.getSelectedItem().getLabel()
        if xbmcgui.Dialog().yesno(_s(31769), _s(31793) % label):
            xbmcvfs.delete(PRESETS_DIR + filename)
            self.populate_list()


# ==========================================
# ENTRY POINT
# ==========================================
def run():
    try:
        skin_path = xbmcaddon.Addon('skin.madnox').getAddonInfo('path')
        ui = PresetManagerUI('Custom_1132_PresetManager.xml', skin_path, 'default', '1080i')
        ui.doModal()
        pending = getattr(ui, 'pending_load', None)
        del ui
    except Exception as e:
        xbmc.log(f'Madnox PresetManager Error: Failed to load WindowXML - {e}', xbmc.LOGERROR)
        xbmcgui.Dialog().notification(_s(31769), _s(31798), xbmcgui.NOTIFICATION_ERROR)
        return
    if pending:
        filename, settings, menus, partial = pending
        if partial:
            _apply_partial(settings)
            _log(f'applied {filename}: {len(settings)} settings')
        else:
            reset = skin_settings.apply_settings(settings)
            _log(f'loaded {filename}: {len(settings)} settings applied, {reset} newer ones reset')
        xbmcgui.Dialog().notification(_s(31769), _s(31791), xbmcgui.NOTIFICATION_INFO)
        if menus and _tools():
            _tools_menus('restore', PENDING_MENUS)  # Madnox Tools writes them back and starts the menu rebuild
            xbmcvfs.delete(PENDING_MENUS)
            xbmc.sleep(3000)
        else:
            xbmc.sleep(1000)
        xbmc.executebuiltin('ReloadSkin()')


USER_LOOKS_DIR = 'special://profile/addon_data/script.skin.madnox/looks/'


def _t(string_id):
    """Text from the resource.images.madnox.strings add-on (ids 32000-32999)."""
    return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id)


def _look_keys():
    """{key: type} = every key a shipped Look controls; a saved/imported Look may only use these."""
    keys = {}
    for _o, _n, _d, settings in _list_looks():
        for k, v in settings.items():
            keys.setdefault(k, v[0])
    return keys


def _clean_look(settings):
    """Keep only known style keys with valid [type, value] pairs; {} when nothing usable."""
    known = _look_keys()
    out = {}
    if isinstance(settings, dict):
        for k, v in settings.items():
            if k in known and isinstance(v, list) and len(v) == 2 and isinstance(v[1], str):
                out[k] = [known[k], v[1]]
    return out


def _list_user_looks():
    """[(filename, name, created, settings)] for the Looks saved or imported by the user."""
    found = []
    if not xbmcvfs.exists(USER_LOOKS_DIR):
        return found
    for f in sorted(xbmcvfs.listdir(USER_LOOKS_DIR)[1]):
        if not f.lower().endswith('.json'):
            continue
        try:
            data = json.loads(_read_text(USER_LOOKS_DIR + f).lstrip('﻿'))
        except ValueError:
            continue
        settings = _clean_look(data.get('settings')) if data.get('format') == 'madnox-look' else {}
        if settings:
            found.append((f, str(data.get('name') or f[:-5]), str(data.get('created', '')), settings))
    return found


def _live_value(key, stype):
    """The skin setting as Kodi holds it right now ('true'/'false' for bools)."""
    if stype == 'bool':
        return 'true' if xbmc.getCondVisibility(f'Skin.HasSetting({key})') else 'false'
    return xbmc.getInfoLabel(f'Skin.String({key})')


def _look_matches(settings, live):
    """True when every key the Look lists has that value right now (missing bool = false, missing string = '')."""
    for key, (stype, value) in settings.items():
        want = value if stype != 'bool' else ('true' if value == 'true' else 'false')
        if live.get(key) != want:
            return False
    return True


def _active_look(shipped, mine):
    """('shipped' | 'user', index) of the Look that matches the live settings, or (None, None) = Mixed.
    A matching Madnox Look wins (the one listing the most keys: Classic lists fewer than the others), so a
    saved copy of Modern still shows as Modern; your own Looks are checked only when none matches.
    Includes_SettingsModern.xml StyleLookStateVar uses the same rule for the shipped Looks (gen_look_state_var.py)."""
    live = {key: _live_value(key, stype) for key, stype in _look_keys().items()}
    best, best_n = (None, None), -1
    for n, look in enumerate(shipped):
        if len(look[3]) > best_n and _look_matches(look[3], live):
            best, best_n = ('shipped', n), len(look[3])
    for n, look in enumerate(mine if best_n < 0 else []):
        if len(look[3]) > best_n and _look_matches(look[3], live):
            best, best_n = ('user', n), len(look[3])
    return best


def _look_data(name, settings, created=None):
    return {'format': 'madnox-look', 'version': 1, 'name': name,
            'created': created or datetime.now().strftime('%Y-%m-%d %H:%M'), 'settings': settings}


def _save_look():
    keyboard = xbmc.Keyboard('', _t(32293))
    keyboard.doModal()
    if not keyboard.isConfirmed() or not keyboard.getText().strip():
        return
    name = keyboard.getText().strip()
    # live values, not settings.xml: Kodi writes that file late, so right after a change it is stale
    settings = {key: [stype, _live_value(key, stype)] for key, stype in _look_keys().items()}
    xbmcvfs.mkdirs(USER_LOOKS_DIR)
    filename = f'{_safe_name(name)}_{_stamp()}.json'
    if _write_text(USER_LOOKS_DIR + filename, json.dumps(_look_data(name, settings), indent=1)):
        if xbmcgui.Dialog().yesno(_s(31799), _t(32306) % name):
            _share_look(name, settings)
        return filename
    else:
        xbmcgui.Dialog().notification(_s(31799), _t(32301), xbmcgui.NOTIFICATION_ERROR)


def _share_look(name, settings):
    """Write a copy of the Look into a folder the user picks."""
    folder = xbmcgui.Dialog().browse(3, _t(32304), 'files')
    if folder:
        ok = _write_text(_join(folder, f'{_safe_name(name)}.json'), json.dumps(_look_data(name, settings), indent=1))
        xbmcgui.Dialog().notification(_s(31799), _t(32300) if ok else _t(32301),
                                      xbmcgui.NOTIFICATION_INFO if ok else xbmcgui.NOTIFICATION_ERROR)


def _import_look():
    # starts in the Looks folder (addon_data/script.skin.madnox/looks); Cancel returns that folder -> ignored below
    xbmcvfs.mkdirs(USER_LOOKS_DIR)
    path = xbmcgui.Dialog().browse(1, _t(32305), 'files', '.json', False, False, xbmcvfs.translatePath(USER_LOOKS_DIR))
    if not path or path.endswith(('/', '\\')):
        return
    try:
        data = json.loads(_read_text(path).lstrip('﻿'))
    except ValueError:
        data = {}
    settings = _clean_look(data.get('settings')) if isinstance(data, dict) and data.get('format') == 'madnox-look' else {}
    if not settings:
        xbmcgui.Dialog().ok(_s(31799), _t(32296))
        return
    raw_name = data.get('name')
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else re.split(r'[\\/]', path)[-1].rsplit('.', 1)[0]
    xbmcvfs.mkdirs(USER_LOOKS_DIR)
    filename = f'{_safe_name(name)}_{_stamp()}.json'
    if _write_text(USER_LOOKS_DIR + filename, json.dumps(_look_data(name, settings), indent=1)):
        xbmcgui.Dialog().notification(_s(31799), _t(32295), xbmcgui.NOTIFICATION_INFO)
        return filename
    else:
        xbmcgui.Dialog().notification(_s(31799), _t(32301), xbmcgui.NOTIFICATION_ERROR)


class LookManagerUI(xbmcgui.WindowXMLDialog):
    """Skin settings > Style > Looks (window Custom_1140_LookManager.xml).
    List 900 = Madnox Looks, list 901 = your Looks. The right column reads window properties (Sel.*) that
    refresh() sets from the last focused list, so they stay put while the buttons have focus; the footer reads
    ActiveLook. A row click only selects; Apply (9104) is the only control that changes the skin."""

    def onInit(self):
        self.pending_look = None
        self.last_list = 900
        self.populate_list()

    def populate_list(self, select_file=None):
        self.shipped = _list_looks()
        self.mine = _list_user_looks()
        kind, idx = _active_look(self.shipped, self.mine)
        self.active = (kind, idx)
        if kind == 'shipped':
            active_name = self.shipped[idx][1]
        elif kind == 'user':
            active_name = self.mine[idx][1]
        else:
            active_name = _s(31717)  # Mixed: switches changed by hand
        self.setProperty('ActiveLook', _t(32312) % active_name)
        madnox, yours = self.getControl(900), self.getControl(901)
        madnox.reset()
        yours.reset()
        for n, (_order, name, _desc, _settings) in enumerate(self.shipped):
            item = xbmcgui.ListItem(name)
            item.setProperty('kind', 'settings')
            item.setProperty('active', '1' if self.active == ('shipped', n) else '')
            madnox.addItem(item)
        pos = None
        for n, (filename, name, created, _settings) in enumerate(self.mine):
            item = xbmcgui.ListItem(name, _t(32303) % created)
            item.setProperty('kind', 'files')
            item.setProperty('active', '1' if self.active == ('user', n) else '')
            yours.addItem(item)
            if filename == select_file:
                pos = n
        if pos is not None:
            yours.selectItem(pos)
            self.last_list = 901
        elif not self.mine:
            self.last_list = 900
        self.refresh()

    def _selected(self):
        """('shipped' | 'user', index, entry) for the selected row of the last focused list."""
        if self.last_list == 901 and self.mine:
            idx = self.getControl(901).getSelectedPosition()
            if 0 <= idx < len(self.mine):
                return 'user', idx, self.mine[idx]
        idx = self.getControl(900).getSelectedPosition()
        if 0 <= idx < len(self.shipped):
            return 'shipped', idx, self.shipped[idx]
        return None, None, None

    def refresh(self):
        if not hasattr(self, 'shipped'):  # focus/action events can arrive before onInit has filled the lists
            return
        kind, idx, entry = self._selected()
        if not kind:
            for prop in ('Sel.Name', 'Sel.Desc', 'Sel.Kind', 'Sel.Active'):
                self.clearProperty(prop)
            return
        self.setProperty('Sel.Name', entry[1])
        self.setProperty('Sel.Desc', entry[2] if kind == 'shipped' else _t(32303) % entry[2])
        self.setProperty('Sel.Kind', kind)
        self.setProperty('Sel.List', str(self.last_list))
        self.setProperty('Sel.Active', '1' if self.active == (kind, idx) else '')

    def onFocus(self, controlId):
        if controlId in (900, 901):
            self.last_list = controlId
        self.refresh()

    def onClick(self, controlId):
        if controlId == 9001:
            self.close()
        elif controlId == 9002:
            self.populate_list(_save_look())
        elif controlId == 9003:
            self.populate_list(_import_look())
        elif controlId in (900, 901):
            self.last_list = controlId
            self.refresh()
            # a row click only picks the Look; Apply does the change. On the active Look there is nothing
            # to apply: your own Looks go to Share, a Madnox Look keeps focus on the list.
            if not self.getProperty('Sel.Active'):
                self.setFocusId(9104)
            elif controlId == 901:
                self.setFocusId(9105)
        elif controlId == 9104:
            self.apply_selected()
        elif controlId in (9105, 9106, 9107):
            kind, _idx, entry = self._selected()
            if kind != 'user':
                return
            filename, name, created, settings = entry
            if controlId == 9105:
                _share_look(name, settings)
            elif controlId == 9106:
                keyboard = xbmc.Keyboard(name, _t(32293))
                keyboard.doModal()
                new_name = keyboard.getText().strip() if keyboard.isConfirmed() else ''
                if new_name and new_name != name:
                    _write_text(USER_LOOKS_DIR + filename,
                                json.dumps(_look_data(new_name, settings, created), indent=1))
                    self.populate_list(filename)
            elif xbmcgui.Dialog().yesno(_s(31799), _t(32302) % name):
                xbmcvfs.delete(USER_LOOKS_DIR + filename)
                self.populate_list()
                self.setFocusId(901 if self.mine else 900)

    def apply_selected(self):
        kind, _idx, entry = self._selected()
        if not kind or self.getProperty('Sel.Active'):
            return
        name, settings = (entry[1], entry[3])
        if xbmcgui.Dialog().yesno(_s(31799), _s(31808) % name):
            # applied by run_looks() after the window is gone (no skin changes from a window callback)
            self.pending_look = (name, settings)
            self.close()

    def onAction(self, action):
        if action.getId() in [9, 10, 92, 216]:
            self.close()
            return
        self.refresh()  # moving inside a list changes the selected row without a focus change


def run_looks():
    """Open the Look Manager; apply the chosen Look (its keys only, after the auto-backup) once it closes."""
    try:
        skin_path = xbmcaddon.Addon('skin.madnox').getAddonInfo('path')
        ui = LookManagerUI('Custom_1140_LookManager.xml', skin_path, 'default', '1080i')
        ui.doModal()
        pending = getattr(ui, 'pending_look', None)
        del ui
    except Exception as e:
        _log(f'Look Manager failed to open: {e}', xbmc.LOGERROR)
        return
    if pending:
        name, settings = pending
        _auto_backup()
        _apply_partial({k: (v[0], v[1]) for k, v in settings.items()})
        _log(f'applied look {name}: {len(settings)} settings')
        xbmcgui.Dialog().notification(_s(31799), name, xbmcgui.NOTIFICATION_INFO)
        xbmc.sleep(1000)
        # Modern/Classic layouts are load-time <include condition=...>: without a reload the open
        # screens keep the old positions (e.g. the settings description sat on the help card)
        xbmc.executebuiltin('ReloadSkin()')
