"""
Webhook Runner - Simple webhook management with direct Keymap Editor integration
"""
import sys
import os
import json
import re
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
ADDON_DATA = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
WEBHOOKS_FILE = os.path.join(ADDON_DATA, 'webhooks.json')
EVENTS_FILE = os.path.join(ADDON_DATA, 'events.json')

# Events the background service can fire webhooks on. Order = menu order.
# Keep this list in sync with SUPPORTED_EVENTS in resources/lib/service.py.
EVENT_NAMES = [
    # Playback
    ('playback_open',           'Playback opening'),
    ('playback_start',          'Playback started'),
    ('playback_stop',           'Playback stopped'),
    ('playback_pause',          'Playback paused'),
    ('playback_resume',         'Playback resumed'),
    ('playback_seek',           'Playback seek'),
    ('playback_seek_chapter',   'Playback seek chapter'),
    ('playback_speed_changed',  'Playback speed changed'),
    ('playback_av_change',      'Playback stream changed'),
    ('playback_queue_next',     'Next item queued'),
    ('playback_error',          'Playback error'),
    ('player_property_changed', 'Player property changed'),
    # Playlist
    ('playlist_add',            'Playlist item added'),
    ('playlist_remove',         'Playlist item removed'),
    ('playlist_clear',          'Playlist cleared'),
    # Screensaver / display power
    ('screensaver_on',          'Screensaver activated'),
    ('screensaver_off',         'Screensaver deactivated'),
    ('dpms_on',                 'Display sleep activated'),
    ('dpms_off',                'Display sleep deactivated'),
    # System / power
    ('system_sleep',            'System sleep'),
    ('system_wake',             'System wake'),
    ('system_quit',             'System quitting'),
    ('system_restart',          'System restart'),
    ('system_low_battery',      'Low battery'),
    ('kodi_start',              'Kodi started'),
    ('kodi_stop',               'Kodi stopping'),
    # Library
    ('library_scan_start',      'Library scan started'),
    ('library_scan_finish',     'Library scan finished'),
    ('library_clean_start',     'Library clean started'),
    ('library_clean_finish',    'Library clean finished'),
    ('database_scan_start',     'Database scan started'),
    ('database_updated',        'Database updated'),
    ('video_library_update',    'Video library updated'),
    ('video_library_remove',    'Video library item removed'),
    ('video_library_export',    'Video library exported'),
    ('video_library_refresh',   'Video library refreshed'),
    ('audio_library_update',    'Audio library updated'),
    ('audio_library_remove',    'Audio library item removed'),
    ('audio_library_export',    'Audio library exported'),
    # Input / application
    ('input_requested',         'Input requested'),
    ('input_finished',          'Input finished'),
    ('volume_changed',          'Volume changed'),
    # Misc
    ('settings_changed',        'Settings changed'),
]

# Keymap Editor's file
KEYMAPS_DIR = xbmcvfs.translatePath('special://userdata/keymaps/')
GEN_XML_FILE = os.path.join(KEYMAPS_DIR, 'gen.xml')

# The button-mapping feature writes/deletes the shared Kodi keymap file
# (special://userdata/keymaps/gen.xml), which lives outside this addon's
# profile folder. Kodi repo policy requires explicit user opt-in before an
# addon touches files elsewhere, so we ask once and remember the answer.
# (Event triggers do NOT need this - they only use events.json in profile.)
KEYMAP_CONSENT_FILE = os.path.join(ADDON_DATA, 'keymap_consent')


def L(string_id):
    """Shorthand for a localized string from resources/language/*/strings.po."""
    return ADDON.getLocalizedString(string_id)


def has_keymap_consent():
    return os.path.exists(KEYMAP_CONSENT_FILE)


def ensure_keymap_consent():
    """Ask the user (once) to allow writing the shared Kodi keymap file.

    Returns True if allowed. The consent is remembered in the addon profile
    so the prompt only appears the first time a button mapping is created.
    """
    if has_keymap_consent():
        return True
    allowed = xbmcgui.Dialog().yesno(
        L(32004),  # "Keymap Permission"
        L(32005),  # explanation of what will be written and where
        yeslabel=L(32006), nolabel=L(32007))
    if not allowed:
        return False
    ensure_data_dir()
    try:
        with open(KEYMAP_CONSENT_FILE, 'w', encoding='utf-8') as f:
            f.write('1')
    except Exception:
        pass
    # Clean up any leftover keymap files from older versions now that we're
    # permitted to touch the keymaps directory.
    for old_file in ['webhook_runner.xml', 'zzz_webhook_runner.xml']:
        old_path = os.path.join(KEYMAPS_DIR, old_file)
        if os.path.exists(old_path):
            try:
                os.remove(old_path)
            except Exception:
                pass
    return True

# Action ID to key name (for auto-detect)
ACTION_TO_KEY = {
    1: 'up', 2: 'down', 3: 'left', 4: 'right',
    7: 'select', 9: 'back', 10: 'back', 92: 'back',
    11: 'info', 117: 'contextmenu',
    58: 'zero', 59: 'one', 60: 'two', 61: 'three', 62: 'four',
    63: 'five', 64: 'six', 65: 'seven', 66: 'eight', 67: 'nine',
    68: 'play', 69: 'pause', 70: 'stop',
    77: 'fastforward', 78: 'rewind', 87: 'playpause',
    88: 'volumeplus', 89: 'volumeminus', 91: 'mute',
    122: 'red', 123: 'green', 124: 'yellow', 125: 'blue',
    180: 'channelup', 181: 'channeldown',
    186: 'pageup', 187: 'pagedown',
    175: 'guide', 190: 'menu', 216: 'homepage',
}


def ensure_data_dir():
    if not os.path.exists(ADDON_DATA):
        os.makedirs(ADDON_DATA)


def show_notification(title, message, ms=2000):
    if ADDON.getSettingBool("show_notifications"):
        xbmc.executebuiltin(f'Notification({title},{message},{ms})')


# ============================================================================
# WEBHOOK STORAGE
# ============================================================================

def load_webhooks():
    ensure_data_dir()
    if os.path.exists(WEBHOOKS_FILE):
        try:
            with open(WEBHOOKS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            pass
    return {}


def save_webhooks(webhooks):
    ensure_data_dir()
    try:
        with open(WEBHOOKS_FILE, 'w', encoding='utf-8') as f:
            json.dump(webhooks, f, indent=2)
        return True
    except:
        return False


def get_webhook(webhook_id):
    return load_webhooks().get(str(webhook_id))


def get_all_webhooks():
    webhooks = load_webhooks()
    result = []
    for wh_id, wh_data in webhooks.items():
        result.append({
            'id': wh_id,
            'name': wh_data.get('name', f'Webhook {wh_id}'),
            'url': wh_data.get('url', ''),
            'enabled': wh_data.get('enabled', True),
            'button': wh_data.get('button'),
            'button_type': wh_data.get('button_type', 'remote')
        })
    result.sort(key=lambda x: int(x['id']) if x['id'].isdigit() else x['id'])
    return result


def get_next_id():
    webhooks = load_webhooks()
    if not webhooks:
        return "1"
    max_id = 0
    for wh_id in webhooks.keys():
        try:
            if int(wh_id) > max_id:
                max_id = int(wh_id)
        except:
            pass
    return str(max_id + 1)


def add_webhook(name, url):
    webhooks = load_webhooks()
    new_id = get_next_id()
    webhooks[new_id] = {'name': name, 'url': url, 'enabled': True, 'button': None, 'button_type': 'remote'}
    save_webhooks(webhooks)
    return new_id


def update_webhook(webhook_id, **kwargs):
    webhooks = load_webhooks()
    wh_id = str(webhook_id)
    if wh_id not in webhooks:
        return False
    for key, value in kwargs.items():
        webhooks[wh_id][key] = value
    return save_webhooks(webhooks)


def delete_webhook(webhook_id):
    webhooks = load_webhooks()
    wh_id = str(webhook_id)
    if wh_id in webhooks:
        del webhooks[wh_id]
        save_webhooks(webhooks)
        # Remove every mapping of this id: ids can be reused by a newer
        # webhook, which a leftover mapping would then fire.
        unmap_webhook(wh_id, everywhere=True)
        return True
    return False


# ============================================================================
# KEYMAP (gen.xml)
# ============================================================================
# gen.xml is Keymap Editor's file and is shared with the user's own mappings.
# Rules: never reformat it (only add/remove our own elements), never write it
# if it could not be parsed, and only ever touch elements whose action is
# exactly this webhook's RunScript(...).

class KeymapError(Exception):
    """gen.xml exists but could not be read; it must not be overwritten."""


_ACTION_RE = re.compile(
    r'^\s*RunScript\(\s*' + re.escape(ADDON_ID) + r'\s*,\s*([^)]*?)\s*\)\s*$',
    re.IGNORECASE)


def webhook_action(webhook_id):
    return f'RunScript({ADDON_ID},{webhook_id})'


def mapped_webhook_id(text):
    """Webhook id a keymap action runs, or None if it is not one of ours."""
    m = _ACTION_RE.match(text or '')
    if not m:
        return None
    arg = m.group(1)
    return arg.split('=', 1)[1].strip() if '=' in arg else arg


def is_raw_code(button):
    return bool(button) and button.isdigit() and int(button) > 1000


def _is_element(elem):
    # Comments/processing instructions have a non-string tag.
    return isinstance(elem.tag, str)


def ensure_keymaps_dir():
    if not os.path.exists(KEYMAPS_DIR):
        os.makedirs(KEYMAPS_DIR)


def load_gen_xml():
    """Parse gen.xml. Raises KeymapError if the file exists but is unreadable,
    so callers never save an empty keymap over the user's mappings."""
    if not os.path.exists(GEN_XML_FILE) or os.path.getsize(GEN_XML_FILE) == 0:
        return ET.Element('keymap')
    try:
        try:
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        except TypeError:  # Python < 3.8: comments cannot be kept
            parser = ET.XMLParser()
        root = ET.parse(GEN_XML_FILE, parser=parser).getroot()
    except Exception as e:
        raise KeymapError(f'{GEN_XML_FILE}: {e}')
    if root.tag != 'keymap':
        raise KeymapError(f'{GEN_XML_FILE}: root element is <{root.tag}>, not <keymap>')
    return root


def save_gen_xml(root):
    """Write gen.xml as-is (no reformatting), atomically."""
    ensure_keymaps_dir()
    xml_string = ET.tostring(root, encoding='unicode')
    ET.fromstring(xml_string)  # never write something we cannot read back
    if not xml_string.endswith('\n'):
        xml_string += '\n'
    tmp_file = GEN_XML_FILE + '.tmp'
    with open(tmp_file, 'w', encoding='utf-8') as f:
        f.write(xml_string)
    os.replace(tmp_file, GEN_XML_FILE)
    xbmc.executebuiltin('Action(reloadkeymaps)')


def _keymap_error(err):
    xbmc.log(f"[Webhook Runner] Keymap not changed: {err}", xbmc.LOGERROR)
    xbmcgui.Dialog().ok(
        'Keymap Error',
        'The keymap file (keymaps/gen.xml) could not be read, so it was left '
        'unchanged to protect your existing button mappings.\n\n'
        'Fix or remove it (e.g. with Keymap Editor), then try again.')


def _append_child(parent, tag):
    """Append a child, copying the sibling indentation if there is any."""
    siblings = list(parent)
    elem = ET.SubElement(parent, tag)
    if siblings:
        last = siblings[-1]
        gap = siblings[-2].tail if len(siblings) > 1 else parent.text
        elem.tail = last.tail
        last.tail = gap
    return elem


def _remove_child(parent, child):
    """Remove a child, keeping the surrounding indentation intact."""
    siblings = list(parent)
    idx = siblings.index(child)
    if idx == len(siblings) - 1:
        if idx > 0:
            siblings[idx - 1].tail = child.tail
        elif child.tail is not None and not child.tail.strip():
            parent.text = child.tail
    parent.remove(child)


def _slot_parent(root, button, button_type, create):
    """The global/<device> section a button is written to (raw codes are
    always <key id="..."> under global/keyboard)."""
    device = 'keyboard' if is_raw_code(button) else button_type
    global_elem = root.find('global')
    if global_elem is None:
        if not create:
            return None
        global_elem = _append_child(root, 'global')
    device_elem = global_elem.find(device)
    if device_elem is None and create:
        device_elem = _append_child(global_elem, device)
    return device_elem


def _slot_matches(elem, button, longpress):
    if not _is_element(elem):
        return False
    if is_raw_code(button):
        if elem.tag != 'key' or elem.get('id') != button:
            return False
    elif elem.tag != button:
        return False
    mod = elem.get('mod')
    return mod == 'longpress' if longpress else not mod


def _remove_webhook_elements(root, webhook_id, keep=None, everywhere=False):
    """Remove every element whose action is exactly this webhook's action.
    Only the <global> section unless everywhere=True."""
    scope = root if everywhere else root.find('global')
    if scope is None:
        return 0
    removed = 0
    for parent in list(scope.iter()):
        for child in list(parent):
            if child is keep or not _is_element(child):
                continue
            if mapped_webhook_id(child.text) == str(webhook_id):
                _remove_child(parent, child)
                removed += 1
    return removed


def describe_button(button, longpress=False):
    return f"{button}{' (long press)' if longpress else ''}"


def map_button(webhook_id, button, button_type, longpress=False):
    """Map a button to a webhook (replacing this webhook's previous button).
    Returns True only if gen.xml now holds the mapping."""
    dialog = xbmcgui.Dialog()
    # Writing gen.xml is outside our profile - requires explicit user opt-in.
    if not ensure_keymap_consent():
        dialog.notification('Not mapped', 'Keymap permission was not given',
                            xbmcgui.NOTIFICATION_WARNING, 3000)
        return False
    try:
        root = load_gen_xml()
    except KeymapError as e:
        _keymap_error(e)
        return False

    parent = _slot_parent(root, button, button_type, create=True)
    existing = next((e for e in parent if _slot_matches(e, button, longpress)), None)
    if existing is not None and mapped_webhook_id(existing.text) != str(webhook_id):
        if not dialog.yesno('Button Already Mapped',
                            f'{describe_button(button, longpress)} is already mapped to:\n'
                            f'{(existing.text or "").strip()}\n\n'
                            f'Replace it with this webhook?'):
            return False
        _remove_child(parent, existing)
        existing = None

    # One button per webhook: drop this webhook's other mappings.
    _remove_webhook_elements(root, webhook_id, keep=existing)

    if existing is None:
        if is_raw_code(button):
            existing = _append_child(parent, 'key')
            existing.set('id', button)
        else:
            existing = _append_child(parent, button)
        if longpress:
            existing.set('mod', 'longpress')
    existing.text = webhook_action(webhook_id)

    try:
        save_gen_xml(root)
    except Exception as e:
        xbmc.log(f"[Webhook Runner] Could not write gen.xml: {e}", xbmc.LOGERROR)
        dialog.notification('Not mapped', str(e)[:40], xbmcgui.NOTIFICATION_ERROR, 4000)
        return False
    xbmc.log(f"[Webhook Runner] Mapped: {describe_button(button, longpress)} -> webhook {webhook_id}", xbmc.LOGINFO)
    return True


def unmap_webhook(webhook_id, everywhere=False):
    """Remove this webhook's button mapping(s). Returns False if gen.xml could
    not be read/written. everywhere=True also cleans window sections (used on
    delete, since ids can be reused by a later webhook)."""
    if not os.path.exists(GEN_XML_FILE):
        return True
    try:
        root = load_gen_xml()
    except KeymapError as e:
        _keymap_error(e)
        return False
    if not _remove_webhook_elements(root, webhook_id, everywhere=everywhere):
        return True
    try:
        save_gen_xml(root)
    except Exception as e:
        xbmc.log(f"[Webhook Runner] Could not write gen.xml: {e}", xbmc.LOGERROR)
        return False
    xbmc.log(f"[Webhook Runner] Removed mapping for webhook {webhook_id}", xbmc.LOGINFO)
    return True


def get_keymap_mappings():
    """Get our webhook mappings from gen.xml's <global> section (where
    map_button writes them)."""
    mappings = {}
    try:
        root = load_gen_xml()
    except KeymapError:
        return mappings
    global_elem = root.find('global')
    if global_elem is None:
        return mappings
    for device_elem in global_elem:
        if not _is_element(device_elem):
            continue
        for btn in device_elem:
            if not _is_element(btn):
                continue
            wh_id = mapped_webhook_id(btn.text)
            if wh_id is None or wh_id in mappings:
                continue
            button = btn.get('id') if btn.tag == 'key' and btn.get('id') else btn.tag
            mappings[wh_id] = {
                'button': button,
                'button_type': device_elem.tag,
                'longpress': btn.get('mod') == 'longpress',
            }
    return mappings


# ============================================================================
# WEBHOOK EXECUTION
# ============================================================================

def send_webhook(url, name="Webhook"):
    try:
        xbmc.log(f"[Webhook Runner] Sending: {name}", xbmc.LOGINFO)
        data = urllib.parse.urlencode({}).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=10):
            show_notification("Webhook Sent", name)
            return True
    except Exception as e:
        xbmc.log(f"[Webhook Runner] Error: {e}", xbmc.LOGERROR)
        show_notification("Error", str(e)[:30], 4000)
        return False


def run_webhook(webhook_id):
    webhook = get_webhook(webhook_id)
    if not webhook:
        show_notification("Error", f"Webhook {webhook_id} not found")
        return
    if not webhook.get('enabled', True):
        show_notification("Error", "Webhook disabled")
        return
    if not webhook.get('url'):
        show_notification("Error", "No URL")
        return
    send_webhook(webhook['url'], webhook.get('name', f'Webhook {webhook_id}'))


# ============================================================================
# EVENT TRIGGERS
# ============================================================================

def load_event_map():
    ensure_data_dir()
    if os.path.exists(EVENTS_FILE):
        try:
            with open(EVENTS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f) or {}
        except:
            pass
    return {}


def save_event_map(mapping):
    ensure_data_dir()
    try:
        with open(EVENTS_FILE, 'w', encoding='utf-8') as f:
            json.dump(mapping, f, indent=2)
        return True
    except:
        return False


def show_event_triggers_menu():
    dialog = xbmcgui.Dialog()
    while True:
        mapping = load_event_map()
        webhooks = {wh['id']: wh for wh in get_all_webhooks()}

        items = []
        for event_key, label in EVENT_NAMES:
            wh_id = mapping.get(event_key)
            wh_name = webhooks.get(wh_id, {}).get('name') if wh_id else None
            if wh_name:
                items.append(f"{label} → [COLOR cyan]{wh_name}[/COLOR]")
            else:
                items.append(f"{label} → [COLOR grey](none)[/COLOR]")
        items.append('Back')

        choice = dialog.select('Event Triggers', items)
        if choice < 0 or choice == len(items) - 1:
            return

        event_key, event_label = EVENT_NAMES[choice]
        wh_list = get_all_webhooks()
        if not wh_list:
            dialog.ok('Event Triggers', 'Add a webhook first.')
            continue

        options = ['(none)'] + [wh['name'] for wh in wh_list]
        pick = dialog.select(f'Webhook for "{event_label}"', options)
        if pick < 0:
            continue
        if pick == 0:
            mapping.pop(event_key, None)
        else:
            mapping[event_key] = wh_list[pick - 1]['id']
        save_event_map(mapping)


# ============================================================================
# KEY CAPTURE
# ============================================================================

class KeyCaptureWindow(xbmcgui.WindowDialog):
    def __init__(self):
        super().__init__()
        self.key = None
        self.key_type = 'remote'
        self.action_id = None
        self.cancelled = False
    
    def onAction(self, action):
        self.action_id = action.getId()
        self.button_code = action.getButtonCode()  # Get raw button code
        
        if self.action_id in [92, 10, 9]:
            self.cancelled = True
            self.close()
            return
        
        # Always use raw button code if available (overrides any standard action mapping)
        if self.button_code and self.button_code > 1000:
            self.key = str(self.button_code)  # Use raw code as key name
        elif self.action_id in ACTION_TO_KEY:
            self.key = ACTION_TO_KEY[self.action_id]
        else:
            self.key = None  # Unknown - user will type it
        
        self.close()


def capture_button():
    """Capture button and show action ID, let user type name."""
    dialog = xbmcgui.Dialog()
    dialog.notification('Capture', 'Press a button... (Back=cancel)', xbmcgui.NOTIFICATION_INFO, 5000)
    xbmc.sleep(500)
    
    win = KeyCaptureWindow()
    win.doModal()
    
    if win.cancelled:
        del win
        return None, None, False
    
    action_id = win.action_id
    detected_key = win.key
    del win
    
    # Show what was detected and let user confirm or type
    if detected_key:
        # Check if it's a raw button code
        is_raw_code = detected_key.isdigit() and len(detected_key) >= 5
        
        if is_raw_code:
            # For raw codes, automatically use them without asking
            longpress = dialog.yesno('Long Press', 'Should this be triggered on long press?')
            return detected_key, 'keyboard', longpress
        else:
            # For standard keys, show confirmation
            result = dialog.yesno('Button Detected',
                f'Detected: [B]{detected_key}[/B]\n'
                f'Action ID: {action_id}\n\n'
                f'Use this name?',
                yeslabel='Yes', nolabel='Type Different Name')
            
            if result:
                # Ask for device type
                type_choice = dialog.select('Button Type', ['Remote', 'Keyboard'])
                if type_choice < 0:
                    return None, None, False
                longpress = dialog.yesno('Long Press', 'Should this be triggered on long press?')
                return detected_key, 'remote' if type_choice == 0 else 'keyboard', longpress
    
    # User needs to type the name
    key_name = dialog.input(f'Enter button name\n\nAction ID was: {action_id}')
    if not key_name:
        return None, None, False
    
    key_name = key_name.lower().strip()
    
    # Ask for device type
    type_choice = dialog.select('Button Type', ['Remote', 'Keyboard'])
    if type_choice < 0:
        return None, None, False
    
    longpress = dialog.yesno('Long Press', 'Should this be triggered on long press?')
    return key_name, 'remote' if type_choice == 0 else 'keyboard', longpress


def select_button():
    """Let user capture or type a button name."""
    dialog = xbmcgui.Dialog()
    
    options = [
        'Press button to detect',
        'Type button name',
        'Cancel'
    ]
    
    choice = dialog.select('Select Button', options)
    
    if choice == 0:
        return capture_button()
    
    elif choice == 1:
        key = dialog.input('Enter button name (e.g. red, volumeplus, f1)')
        if not key:
            return None, None
        key = key.lower().strip()
        
        type_choice = dialog.select('Button Type', ['Remote', 'Keyboard'])
        if type_choice < 0:
            return None, None
            
        # Ask if this should be a long press
        longpress = dialog.yesno('Long Press', 'Should this be triggered on long press?')
        
        return key, 'remote' if type_choice == 0 else 'keyboard', longpress
    
    return None, None, False


# ============================================================================
# UI
# ============================================================================

def show_main_menu():
    dialog = xbmcgui.Dialog()
    
    while True:
        webhooks = get_all_webhooks()
        keymap = get_keymap_mappings()
        
        # Update with keymap data
        # gen.xml is the source of truth for which button runs a webhook.
        for wh in webhooks:
            m = keymap.get(wh['id'])
            wh['button'] = describe_button(m['button'], m['longpress']) if m else None
        
        items = []
        for wh in webhooks:
            status = "[COLOR green]●[/COLOR]" if wh['enabled'] else "[COLOR red]○[/COLOR]"
            if wh.get('button'):
                items.append(f"{status} {wh['name']} → [COLOR cyan]{wh['button']}[/COLOR]")
            else:
                items.append(f"{status} {wh['name']}")
        
        items.append('─' * 30)
        items.append('[COLOR lime]+ Add Webhook[/COLOR]')
        items.append('[COLOR yellow]Run Webhook[/COLOR]')
        items.append('[COLOR orange]Event Triggers[/COLOR]')
        items.append('Exit')

        choice = dialog.select('Webhook Runner', items)

        if choice < 0 or 'Exit' in items[choice]:
            return

        if items[choice].startswith('─'):
            continue
        elif 'Add Webhook' in items[choice]:
            add_webhook_dialog()
        elif 'Run Webhook' in items[choice]:
            run_webhook_dialog()
        elif 'Event Triggers' in items[choice]:
            show_event_triggers_menu()
        elif choice < len(webhooks):
            edit_webhook_dialog(webhooks[choice]['id'])


def add_webhook_dialog():
    dialog = xbmcgui.Dialog()
    
    name = dialog.input('Webhook Name')
    if not name:
        return

    prefix = ADDON.getSetting('default_url_prefix') or 'http://'
    url = dialog.input('Webhook URL', defaultt=prefix)
    if not url or url == prefix:
        return
    
    new_id = add_webhook(name, url)
    
    if dialog.yesno('Created', f'Webhook "{name}" created.\n\nMap a button to it now?'):
        result = select_button()
        if result:
            if len(result) == 2:
                button, button_type = result
                longpress = False
            else:
                button, button_type, longpress = result
                
            if button and map_button(new_id, button, button_type, longpress):
                update_webhook(new_id, button=button, button_type=button_type)
                dialog.notification('Mapped', f'{name} → {describe_button(button, longpress)}',
                                    xbmcgui.NOTIFICATION_INFO, 2000)


def edit_webhook_dialog(webhook_id):
    dialog = xbmcgui.Dialog()
    
    while True:
        wh = get_webhook(webhook_id)
        if not wh:
            return
        
        keymap = get_keymap_mappings()
        mapping = keymap.get(str(webhook_id))
        
        name = wh.get('name', '')
        url = wh.get('url', '')
        enabled = wh.get('enabled', True)
        button = describe_button(mapping['button'], mapping['longpress']) if mapping else None

        url_short = url if len(url) <= 35 else url[:35] + '...'
        
        items = [
            f"Name: {name}",
            f"URL: {url_short}",
            f"Enabled: {'Yes' if enabled else 'No'}",
            f"Button: {button or '(none)'}",
            '─' * 30,
            '[COLOR lime]Test[/COLOR]',
            '[COLOR yellow]Map Button[/COLOR]',
        ]
        
        if button:
            items.append('[COLOR orange]Remove Button[/COLOR]')
        
        items.append('[COLOR red]Delete Webhook[/COLOR]')
        items.append('Back')
        
        choice = dialog.select(f'Edit: {name}', items)
        
        if choice < 0 or 'Back' in items[choice]:
            return
        
        selected = items[choice]
        
        if selected.startswith('─'):
            continue
        
        elif selected.startswith('Name:'):
            new_name = dialog.input('Name', defaultt=name)
            if new_name:
                update_webhook(webhook_id, name=new_name)
        
        elif selected.startswith('URL:'):
            new_url = dialog.input('URL', defaultt=url)
            if new_url:
                update_webhook(webhook_id, url=new_url)
        
        elif selected.startswith('Enabled:'):
            update_webhook(webhook_id, enabled=not enabled)
        
        elif selected.startswith('Button:') or 'Map Button' in selected:
            result = select_button()
            if result:
                if len(result) == 2:
                    new_button, new_type = result
                    longpress = False
                else:
                    new_button, new_type, longpress = result
                    
                # map_button replaces this webhook's previous button itself,
                # so remapping to the same button keeps it mapped.
                if new_button and map_button(webhook_id, new_button, new_type, longpress):
                    update_webhook(webhook_id, button=new_button, button_type=new_type)
                    dialog.notification('Mapped', f'{name} → {describe_button(new_button, longpress)}',
                                        xbmcgui.NOTIFICATION_INFO, 2000)

        elif 'Remove Button' in selected:
            if button and unmap_webhook(webhook_id):
                update_webhook(webhook_id, button=None)
                dialog.notification('Removed', 'Button removed', xbmcgui.NOTIFICATION_INFO, 2000)

        elif 'Test' in selected:
            run_webhook(webhook_id)

        elif 'Delete' in selected:
            if dialog.yesno('Delete', f'Delete "{name}"?'):
                delete_webhook(webhook_id)
                return


def run_webhook_dialog():
    dialog = xbmcgui.Dialog()
    webhooks = [wh for wh in get_all_webhooks() if wh['enabled']]
    
    if not webhooks:
        dialog.ok('Run', 'No enabled webhooks.')
        return
    
    items = [wh['name'] for wh in webhooks]
    choice = dialog.select('Run Webhook', items)
    
    if choice >= 0:
        run_webhook(webhooks[choice]['id'])


# ============================================================================
# MAIN
# ============================================================================

def main():
    xbmc.log(f"[Webhook Runner] Started: {sys.argv}", xbmc.LOGINFO)
    
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        webhook_id = arg.split('=')[1] if '=' in arg else arg
        if webhook_id:
            run_webhook(webhook_id)
            return
    
    show_main_menu()


if __name__ == "__main__":
    main()
