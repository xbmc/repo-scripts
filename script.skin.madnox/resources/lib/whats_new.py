"""What's new after an update (roadmap item 18, 2026-10-18).

    action=whatsnew     (Home.xml onload, once per Kodi session via AlarmClock)

Compares the installed skin version with Skin.String(Madnox.WhatsNewSeen). When they differ, the newest release
block of the skin's addon.xml <news> is shown in the text viewer window 1131. A fresh install (setup wizard still
pending) only records the version. Off switch: Skin.HasSetting(WhatsNewDisabled) (Skin settings > Furniture, 539).
"""
import re

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

HOME = xbmcgui.Window(10000)
SEEN = 'Madnox.WhatsNewSeen'


def _log(msg):
    xbmc.log(f'[Madnox WhatsNew] {msg}', xbmc.LOGINFO)


def _changelog_lines(skin_path):
    """Lines of the skin's changelog.txt in the <news> line format, or None when it can't be read.

    changelog.txt holds the full notes ("v.22.40.00 - title", "-text", "-* Section *-", "** Group **");
    addon.xml <news> holds only a short summary (Kodi's add-on checker allows 1500 characters, 2026-12-10).
    """
    try:
        with open(xbmcvfs.translatePath(skin_path + 'changelog.txt'), encoding='utf-8') as f:
            raw = f.read()
    except OSError:
        return None
    out = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if re.match(r'^v\.\d', s):
            out.append('v' + s[2:])
        elif s.startswith('**'):
            out.append(s)
        elif re.match(r'^-\*.*\*-$', s):
            out.append('- * ' + s[2:-2].strip() + ' *')
        elif s.startswith('-'):
            out.append('- ' + s[1:])
        else:
            out.append(s)
    return out or None


def _latest_news(skin_path):
    """Return the newest release block of changelog.txt (fallback: addon.xml <news>) as viewer text."""
    lines = _changelog_lines(skin_path)
    if lines is None:
        try:
            with open(xbmcvfs.translatePath(skin_path + 'addon.xml'), encoding='utf-8') as f:
                xml = f.read()
        except OSError:
            return ''
        m = re.search(r'<news>(.*?)</news>', xml, re.S)
        if not m:
            return ''
        lines = [ln.strip() for ln in m.group(1).strip().splitlines() if ln.strip()]
    block = []
    for ln in lines:
        if re.match(r'^v\d', ln) and block:
            break
        block.append(ln)
    if not block:
        return ''
    items = [('•  ' + ln[2:]) if ln.startswith('- ') else ln for ln in block[1:]]
    text = '\n'.join(['[B]' + block[0] + '[/B]', ''] + items)
    return text.replace('&gt;', '>').replace('&lt;', '<').replace('&quot;', '"').replace('&amp;', '&')


def run(params=None):
    HOME.setProperty('MadnoxWhatsNewChecked', 'true')
    skin = xbmcaddon.Addon('skin.madnox')
    version = skin.getAddonInfo('version')
    if xbmc.getInfoLabel(f'Skin.String({SEEN})') == version:
        return
    xbmc.executebuiltin(f'Skin.SetString({SEEN},{version})')
    if xbmc.getCondVisibility('Skin.HasSetting(WhatsNewDisabled)'):
        return
    if xbmc.getCondVisibility('!Skin.HasSetting(Madnox.SetupDone) + !Skin.HasSetting(Madnox.StyleChosen)'):
        _log(f'fresh install, {version} recorded without showing')
        return
    text = _latest_news(skin.getAddonInfo('path').rstrip('/\\') + '/')
    if not text:
        return
    HOME.setProperty('TextViewer_Header', f'Madnox {version}')
    HOME.setProperty('TextViewer_Text', text)
    _log(f'showing news for {version}')
    xbmc.executebuiltin('ActivateWindow(1131)')
