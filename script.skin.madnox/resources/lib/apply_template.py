import xbmc
import os
from xml.etree import ElementTree

from resources.lib.texts import T, toast

SCRIPT_NAME = "[Madnox Template]"
TEMPLATE_FILENAME = 'settings_template.xml'

# Omega run-state flags and add-on-owned keys a factory reset must keep (lowercase prefixes). Omega's own list:
# skinshortcuts- = Skin Shortcuts 2 menu keys. These flags are NOT in Omega's template, so a reset never rewrites them.
KEEP_ON_RESET = ('madnox.devmode', 'madnox.setupdone', 'madnox.stylechosen', 'madnox_v2menus_checked',
                 'madnox_widgets_initialized', 'madnox.settings.initialized', 'madnox.extrasinstalled', 'madnox.reposetup',
                 'madnox_backgrounds_migrated', 'madnox.whatsnewseen', 'wikipediaisinstalled',
                 'tmdbhelper.', 'skinshortcuts-', 'tip.', 'kids')

def _reset_unlisted(template_ids):
    import xbmcvfs
    path = xbmcvfs.translatePath('special://profile/addon_data/skin.madnox/settings.xml')
    if not os.path.exists(path):
        return
    try:
        current = [s.get('id') for s in ElementTree.parse(path).getroot().findall('setting')]
    except Exception as e:
        xbmc.log(f"{SCRIPT_NAME} Could not read current settings: {e}", level=xbmc.LOGWARNING)
        return
    count = 0
    for sid in set(current):
        low = (sid or '').lower()
        if not low or low in template_ids or low.startswith(KEEP_ON_RESET):
            continue
        xbmc.executebuiltin(f'Skin.Reset({sid})')
        count += 1
    xbmc.log(f"{SCRIPT_NAME} Reset {count} settings not in the template.", level=xbmc.LOGINFO)

def run(params=None):
    xbmc.log(f"{SCRIPT_NAME} Apply Template Script: INITIALIZING.", level=xbmc.LOGINFO)

    # Check if this is the automatic first-run or a manual user reset
    is_first_run = not xbmc.getCondVisibility('Skin.HasSetting(Madnox.Settings.Initialized)')

    try:
        template_file_path = os.path.join(os.path.dirname(__file__), TEMPLATE_FILENAME)
        
        if not os.path.exists(template_file_path):
            xbmc.log(f"{SCRIPT_NAME} FATAL ERROR: Template file not found.", level=xbmc.LOGERROR)
            return
        
        tree = ElementTree.parse(template_file_path)
        root = tree.getroot()
        settings_list = root.findall('setting')

        if not is_first_run and not (params and params.get('reload') == '0'):
            # Manual factory reset: clear every setting the template doesn't list, so the reset is one stroke
            _reset_unlisted({(s.get('id') or '').lower() for s in settings_list})

        for i, setting in enumerate(settings_list):
            setting_id = setting.get('id')
            setting_type = setting.get('type')
            setting_value = setting.text if setting.text is not None else ''

            if not setting_id or not setting_type:
                continue

            builtin_command = ''
            if setting_type == 'bool':
                builtin_command = f'Skin.SetBool({setting_id},{setting_value})'
            elif setting_type == 'string':
                builtin_command = f'Skin.SetString({setting_id},{setting_value})'
            elif setting_type == 'integer':
                builtin_command = f'Skin.SetInteger({setting_id},{setting_value})'
            
            if builtin_command:
                xbmc.executebuiltin(builtin_command)

    except Exception as e:
        xbmc.log(f"{SCRIPT_NAME} Error: {e}", level=xbmc.LOGERROR)
        return

    # --- FINAL ACTIONS ---
    if params and params.get('reload') == '0':
        # Setup wizard (setup_wizard.py): it does the single reload itself once every choice is applied
        xbmc.executebuiltin('Skin.SetBool(Madnox.Settings.Initialized)')
        return
    if is_first_run:
        # First Run: Set flag and reload silently
        xbmc.executebuiltin('Skin.SetBool(Madnox.Settings.Initialized)')
        xbmc.log(f"{SCRIPT_NAME} First run detected. Reloading skin.", level=xbmc.LOGINFO)
        xbmc.executebuiltin('ReloadSkin()')
    else:
        # Manual Reset: Close user dialogs, reload, and notify success. Initialized stays set (the template no longer
        # writes it false), so the next start is not treated as a first run
        xbmc.executebuiltin('Skin.SetBool(Madnox.Settings.Initialized)')
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        xbmc.executebuiltin('Dialog.Close(1107)')
        xbmc.executebuiltin('ReloadSkin()')

        monitor = xbmc.Monitor()
        if not monitor.waitForAbort(3.5):
            toast("Madnox", T(32475), 7000)