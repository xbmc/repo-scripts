import json
import os
import xml.etree.ElementTree as ET

import xbmcvfs


SENSITIVE_PARTS = (
    'access_token', 'refresh_token', 'id_token', 'oauth', 'authorization',
    'password', 'passwd', 'secret', 'credential', 'cookie', 'api_key', 'apikey',
    'trakt_token', 'tmdb_user_token', 'tvdb_token',
)
SENSITIVE_FILES = {
    'tokens.json', 'tokens.txt', 'auth.json', 'credentials.json', 'oauth.json',
    'cookies.json', 'google_drive.dat',
}


def _sensitive(setting_id):
    value = (setting_id or '').lower().replace('-', '_')
    return any(part in value for part in SENSITIVE_PARTS)


def clear_settings_file(path):
    try:
        tree = ET.parse(path)
        changed = 0
        for node in tree.getroot().iter('setting'):
            if not _sensitive(node.get('id')):
                continue
            if node.get('value'):
                node.set('value', '')
                changed += 1
            if node.text:
                node.text = ''
                changed += 1
        if changed:
            tree.write(path, encoding='utf-8', xml_declaration=True)
        return changed
    except (OSError, ET.ParseError):
        return 0


def _scrub_json(value):
    changed = 0
    if isinstance(value, dict):
        for key in list(value.keys()):
            if _sensitive(key):
                value[key] = ''
                changed += 1
            else:
                changed += _scrub_json(value[key])
    elif isinstance(value, list):
        for item in value:
            changed += _scrub_json(item)
    return changed


def clear_restored_credentials(profile_root=None):
    return clear_restored_credentials_report(profile_root)['cleared']


def clear_restored_credentials_report(profile_root=None):
    root = profile_root or xbmcvfs.translatePath('special://profile/addon_data')
    cleared = 0
    unknown = []
    if not os.path.isdir(root):
        return {'cleared': 0, 'unknown': [], 'clean': True}
    for folder, _, files in os.walk(root):
        for filename in files:
            path = os.path.join(folder, filename)
            lower = filename.lower()
            if lower == 'settings.xml':
                cleared += clear_settings_file(path)
            elif lower in SENSITIVE_FILES:
                try:
                    os.remove(path)
                    cleared += 1
                except OSError:
                    pass
            elif lower.endswith('.json'):
                try:
                    with open(path, 'r', encoding='utf-8') as source:
                        document = json.load(source)
                    changed = _scrub_json(document)
                    if changed:
                        with open(path, 'w', encoding='utf-8') as target:
                            json.dump(document, target, ensure_ascii=False, separators=(',', ':'))
                        cleared += changed
                except (OSError, ValueError, TypeError):
                    pass
            elif lower.endswith(('.db', '.sqlite', '.sqlite3')):
                # Opaque stores cannot be proven free of credentials. They are never modified
                # blindly; the installer must clear or explicitly accept each add-on first.
                unknown.append(os.path.relpath(path, root).replace('\\', '/'))
    return {'cleared': cleared, 'unknown': sorted(unknown), 'clean': not unknown}
