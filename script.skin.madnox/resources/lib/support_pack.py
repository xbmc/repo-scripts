import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import json
import os
import platform
import sys
import time
import zipfile

# Support pack (open item 13 #4, 2026-11-06): one zip for a forum post.
#   kodi.log + kodi.old.log, the skin's settings.xml, add-on list with versions, Kodi/system info.
#   The user picks the save folder; the zip is built in special://temp, then copied (works for smb:// too).
# Nothing personal is added beyond what the logs and skin settings already hold.

SKIN_ID = 'skin.madnox'


def S(string_id):
    # strings added while Kodi is up are '' until a restart (see maintenance.S)
    return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id) or FALLBACK.get(string_id, '')


FALLBACK = {
    32207: 'Support pack',
    32209: 'Choose where to save the support pack',
    32210: 'Support pack saved:[CR]%s',
    32211: 'Could not save the support pack.',
    32212: 'Building the support pack...',
    32213: 'Save the support pack here?[CR]%s',
}


def rpc(method, params=None):
    req = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params:
        req['params'] = params
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(req))).get('result') or {}
    except Exception:
        return {}


def system_info():
    app = rpc('Application.GetProperties', {'properties': ['version', 'name']})
    ver = app.get('version', {})
    skin_ver = ''
    try:
        skin_ver = xbmcaddon.Addon(SKIN_ID).getAddonInfo('version')
    except Exception:
        pass
    labels = [
        ('Kodi build', 'System.BuildVersion'), ('Build date', 'System.BuildDate'),
        ('Screen', 'System.ScreenResolution'), ('Language', 'System.Language'),
        ('Skin', 'Skin.CurrentTheme'), ('Skin colours', 'Skin.CurrentColourTheme'),
        ('Font', 'Skin.Font'), ('Uptime', 'System.Uptime'),
    ]
    out = ['Madnox support pack', 'Created: ' + time.strftime('%Y-%m-%d %H:%M:%S'), '',
           'Kodi: %s %s.%s %s' % (app.get('name', 'Kodi'), ver.get('major', '?'), ver.get('minor', '?'), ver.get('tag', '')),
           'Madnox skin: ' + skin_ver,
           'Active skin: ' + xbmc.getSkinDir(),
           'Platform: %s %s (%s)' % (platform.system(), platform.release(), platform.machine()),
           'Python: ' + sys.version.split()[0]]
    for name, info in labels:
        out.append('%s: %s' % (name, xbmc.getInfoLabel(info)))
    for cond in ('System.Platform.Windows', 'System.Platform.Linux', 'System.Platform.Android',
                 'System.Platform.OSX', 'System.Platform.IOS', 'System.Platform.TVOS', 'System.Platform.Webos'):
        if xbmc.getCondVisibility(cond):
            out.append('Kodi platform: ' + cond.split('.')[-1])
    return '\n'.join(out) + '\n'


def addon_list():
    res = rpc('Addons.GetAddons', {'properties': ['name', 'version', 'enabled', 'author']})
    rows = sorted(res.get('addons', []), key=lambda a: a.get('addonid', ''))
    out = ['%-50s %-14s %-8s %s' % ('Add-on id', 'Version', 'Enabled', 'Name'), '-' * 100]
    for a in rows:
        out.append('%-50s %-14s %-8s %s' % (a.get('addonid', ''), a.get('version', ''),
                                            'yes' if a.get('enabled') else 'no', a.get('name', '')))
    out.append('')
    out.append('%d add-ons' % len(rows))
    return '\n'.join(out) + '\n'


def build(zip_path):
    logdir = xbmcvfs.translatePath('special://logpath/')
    skin_settings = xbmcvfs.translatePath('special://profile/addon_data/%s/settings.xml' % SKIN_ID)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('system.txt', system_info())
        z.writestr('addons.txt', addon_list())
        for name in ('kodi.log', 'kodi.old.log'):
            p = os.path.join(logdir, name)
            if os.path.isfile(p):
                z.write(p, name)
        if os.path.isfile(skin_settings):
            # Kodi writes this file on exit, not on every change: a setting changed this session may not be in it yet
            z.write(skin_settings, 'skin.madnox_settings.xml')


STATE = 'special://profile/addon_data/script.skin.madnox/support_pack.json'


def last_folder():
    try:
        with open(xbmcvfs.translatePath(STATE), 'r', encoding='utf-8') as f:
            folder = json.load(f).get('folder', '')
        return folder if folder and xbmcvfs.exists(folder) else ''
    except Exception:
        return ''


def save_folder(folder):
    # only after a successful save, so a bad folder is never remembered
    try:
        path = xbmcvfs.translatePath(STATE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'folder': folder}, f)
    except Exception:
        pass


def run(params=None):
    dialog = xbmcgui.Dialog()
    folder = dialog.browse(3, S(32209), 'files', '', False, True, last_folder())
    # Kodi's browse returns the default path on Cancel, so a remembered folder looks like a pick:
    # always confirm before writing anything
    if not folder or not dialog.yesno(S(32207), S(32213) % folder):
        return
    # Kodi major version in the name (v20 Nexus / v21 Omega / v22 Piers ...) so packs from both lanes can share a folder
    major = rpc('Application.GetProperties', {'properties': ['version']}).get('version', {}).get('major')
    if not major:
        major = xbmc.getInfoLabel('System.BuildVersion').split('.')[0].strip() or 'x'
    name = 'madnox_support_v%s_%s.zip' % (major, time.strftime('%Y%m%d_%H%M%S'))
    tmp = xbmcvfs.translatePath('special://temp/' + name)
    progress = xbmcgui.DialogProgress()
    progress.create(S(32207), S(32212))
    ok = False
    try:
        build(tmp)
        progress.update(80)
        dest = folder if folder.endswith(('/', '\\')) else folder + '/'
        dest += name
        ok = xbmcvfs.copy(tmp, dest)
    except Exception as e:
        xbmc.log('[script.skin.madnox] support pack failed: %s' % e, xbmc.LOGERROR)
    finally:
        progress.close()
        try:
            os.remove(tmp)
        except OSError:
            pass
    if ok:
        save_folder(folder)
        dialog.ok(S(32207), S(32210) % dest)
    else:
        dialog.ok(S(32207), S(32211))
