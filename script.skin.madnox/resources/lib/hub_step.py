import xbmc

from resources.lib import lane
from resources.lib.gui_labels import info

# item 13 hub TODO a: the < > arrows beside the hub title move to the previous / next Home menu item that opens as
# a hub, without going back to Home.
#
# The hub window (1136) holds a hidden copy of the main menu (list 9130, content skinshortcuts-mainmenu). We walk it
# from the current hub item, skip the items that would not open as a hub (the same rules as $EXP[HubOpenFocused] in
# Includes_Hub.xml), then set the Home hub properties for the new item; the hub rows and pills follow them live.
#
# Property names differ per Skin Shortcuts generation: v3 (Piers) keys the hub on "name", v2 (Omega) on
# "submenuVisibility" (see the mainmenu defaults in menus.xml / the globaloverrides in overrides.xml).

MENU = 9130


def _prop(i, name):
    return info('Container({}).ListItemAbsolute({}).Property({})'.format(MENU, i, name))


def _opens_as_hub(i, hub_on):
    wtype = _prop(i, 'widgetType.1')
    mode = _prop(i, 'hubMode')
    if not _prop(i, 'widgetPath.1') or wtype.startswith(('weatherinfo', 'sysinfo')) or wtype == 'system':
        return False
    if 'favouritesbrowser' in _prop(i, 'path') or mode == 'never':
        return False
    return hub_on or mode == 'always'


def focus_slot():
    """Hub TODO b: opened from a Home grid tile - focus that tile's row. Only the hub item's rows are visible, so the
    visible list with id 1700<slot><n> is the one (v3 n = menu index, v2 n = mainmenu id)."""
    home = 'Window(Home).Property(HubFocusSlot)'
    slot = info(home)
    xbmc.executebuiltin('ClearProperty(HubFocusSlot,home)')
    if not slot.isdigit():
        return
    for _ in range(20):  # the window may still be laying out
        for n in range(1, 61):
            rid = '1700{}{}'.format(slot, n)
            if xbmc.getCondVisibility('Control.IsVisible({})'.format(rid)):
                xbmc.executebuiltin('SetFocus({})'.format(rid))
                return
        xbmc.sleep(50)


def run(params):
    if params.get('dir') == 'slot':
        focus_slot()
        return
    step = -1 if params.get('dir') == 'prev' else 1
    v3 = lane.is_v3()
    key, action, background = ('name', 'action', 'backgroundPath') if v3 else ('submenuVisibility', 'path', 'background')
    try:
        count = int(info('Container({}).NumItems'.format(MENU)) or 0)
    except ValueError:
        count = 0
    if count < 2:
        return
    current = info('Window(Home).Property(HubItem)')
    start = next((i for i in range(count) if _prop(i, key) == current), 0)
    hub_on = xbmc.getCondVisibility('Skin.HasSetting(HubMenus)')
    for n in range(1, count):
        i = (start + step * n) % count
        if not _opens_as_hub(i, hub_on):
            continue
        item = 'Container({}).ListItemAbsolute({})'.format(MENU, i)
        props = {
            'HubItem': _prop(i, key),
            'HubLabel': info(item + '.Label'),
            'HubIcon': info(item + '.Icon'),
            'HubAction': _prop(i, action),
            'HubBackground': _prop(i, background),
        }
        for name, value in props.items():
            xbmc.executebuiltin('SetProperty({},"{}",home)'.format(name, value.replace('"', '\\"')))
        # Back from the hub: Home focuses this item, not the one the hub was first opened from
        # (Home.xml onload; 9130 and Home's 9000 share the mainmenu content, so the index matches)
        xbmc.executebuiltin('SetProperty(HubReturnIndex,{},home)'.format(i))
        # fresh header for the new hub: first focused row is the top row again
        xbmc.executebuiltin('ClearProperty(HubTopRow)')
        xbmc.executebuiltin('ClearProperty(HubCompact)')
        return
