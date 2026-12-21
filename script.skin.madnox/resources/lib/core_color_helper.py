import xbmc
import xbmcgui
import json
import time
import threading

window = xbmcgui.Window(10000)

DEFAULT_COLORS = {
    'subtitles.colorpick': 'FFFFFFFF', 'subtitles.bordercolorpick': 'FF000000',
    'subtitles.shadowcolor': 'FF000000', 'subtitles.bgcolorpick': 'FF000000'
}
color_keys = {
    'Applied_Color_GUISettings.Text': 'subtitles.colorpick',
    'Applied_Color_GUISettings.Border': 'subtitles.bordercolorpick',
    'Applied_Color_GUISettings.Shadow': 'subtitles.shadowcolor',
    'Applied_Color_GUISettings.Background': 'subtitles.bgcolorpick'
}
# Kodi's own labels for the four settings (same strings as Kodi's subtitle settings page)
setting_labels = {
    'subtitles.colorpick': 737, 'subtitles.bordercolorpick': 39160,
    'subtitles.shadowcolor': 39171, 'subtitles.bgcolorpick': 745
}


def rpc_get(setting):
    req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue', 'params': {'setting': setting}}
    resp = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
    return resp.get('result', {}).get('value', '')


def rpc_set(setting, value):
    req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.SetSettingValue', 'params': {'setting': setting, 'value': value}}
    xbmc.executeJSONRPC(json.dumps(req))


def get_focused_color_hex():
    return xbmc.getInfoLabel('Container(6).ListItem.Label2').upper()


def clickable_settings():
    # Only settings Kodi's subtitle page lets you click right now (same dependencies as system/settings/settings.xml),
    # which removes most "same colour" ambiguity: with the default background type only Text and Border are clickable.
    try:
        bgtype = int(window.getProperty('SubtitleBgType') or 0)
    except ValueError:
        bgtype = 0
    ids = ['subtitles.colorpick']
    if bgtype != 2:
        ids.append('subtitles.bordercolorpick')
    if bgtype in (1, 2):
        ids.append('subtitles.shadowcolor')
    if bgtype in (2, 3):
        ids.append('subtitles.bgcolorpick')
    return ids


def set_dialog_title_from_context():
    focused_hex = get_focused_color_hex()
    by_setting = {v: k for k, v in color_keys.items()}
    candidates = clickable_settings()
    matches = [s for s in candidates if focused_hex and window.getProperty(by_setting[s]).upper() == focused_hex]
    if not matches:
        matches = candidates
    labels = " / ".join(xbmc.getLocalizedString(setting_labels[s]) for s in matches)
    window.setProperty("MyPickerTitle", f"{xbmc.getLocalizedString(287)}: {labels}")
    window.setProperty("ActiveAppliedColor", window.getProperty(by_setting[matches[0]]))
    # ActiveSettingID is only set when we know for sure; Reset asks otherwise
    window.setProperty("ActiveSettingID", matches[0] if len(matches) == 1 else "")
    window.setProperty("ActiveSettingIDs", ",".join(matches))


def run_title_logic_in_background():
    time.sleep(0.2)
    set_dialog_title_from_context()


def get_and_store_colors():
    for prop, setting in color_keys.items():
        window.setProperty(prop, str(rpc_get(setting)).upper())
    window.setProperty('SubtitleBgType', str(rpc_get('subtitles.backgroundtype') or 0))


def reset_to_default():
    setting_id = window.getProperty("ActiveSettingID")
    if not setting_id:
        ids = [s for s in window.getProperty("ActiveSettingIDs").split(",") if s in DEFAULT_COLORS]
        if not ids:
            return
        choice = xbmcgui.Dialog().select(xbmc.getLocalizedString(571), [xbmc.getLocalizedString(setting_labels[s]) for s in ids])
        if choice < 0:
            return
        setting_id = ids[choice]
    if setting_id in DEFAULT_COLORS:
        rpc_set(setting_id, DEFAULT_COLORS[setting_id])


def apply_stored_colors():
    for prop, setting in color_keys.items():
        value = window.getProperty(prop)
        if value:
            rpc_set(setting, value)

# --- MODULE ENTRY POINT ---
def run(params=None):
    if params is None: params = {}

    # Use .get and default to empty string to prevent crashes
    action = params.get('mode', '').lower()

    if action == 'set':
        apply_stored_colors()
    elif action == 'read':
        # Skin Settings > Colours > Subtitles rows: current values for the swatches
        get_and_store_colors()
    elif action == 'reset':
        reset_to_default()
        get_and_store_colors()
        set_dialog_title_from_context()
        xbmc.executebuiltin('Container.Refresh')
    else:
        # Initial load logic
        window.setProperty("DialogTitle", " ")
        get_and_store_colors()
        threading.Thread(target=run_title_logic_in_background).start()
