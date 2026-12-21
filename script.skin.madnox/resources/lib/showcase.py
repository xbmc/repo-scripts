import re
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

# Roadmap item 15: Showcase / demo mode. A one-click tour of the Modern screens, for screenshots and the forum.
#
# 1. Remember every Modern switch (the names in $EXP[ModernAnyOn], Includes_ViewsModern.xml), turn them all on and
#    reload the skin (Home Spotlight only builds on load).
# 2. Visit each screen for STEP seconds. The caption pill (dialog 1137, Custom_1137_Showcase.xml) names the screen;
#    Right = next screen now, Back = stop. Kodi treats Back on a dialog as "close it", so the dialog's own onback is
#    not reliable: the caption closing (by anyone but us) is the stop signal.
# 3. Put the exact switches back, reload, return to the window the tour was started from (Skin settings).

STEP = 6.0
CAPTION = 1137
HOME = 'Window(Home).Property({})'


def _modern_settings():
    path = xbmcvfs.translatePath('special://skin/16x9/Includes_ViewsModern.xml')
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
        expr = re.search(r'<expression name="ModernAnyOn">(.*?)</expression>', text, re.S).group(1)
        return re.findall(r'Skin\.HasSetting\(([^)]+)\)', expr)
    except Exception as e:  # never leave the tour half-configured: no list = no changes
        xbmc.log('[showcase] cannot read ModernAnyOn: {}'.format(e), xbmc.LOGERROR)
        return []


def _prop(name):
    return xbmc.getInfoLabel(HOME.format(name))


def _clear():
    for p in ('ShowcaseNext', 'ShowcaseStop', 'ShowcaseCaption', 'ShowcaseStep'):
        xbmc.executebuiltin('ClearProperty({},home)'.format(p))


def _wait(monitor, seconds):
    """True = keep going, False = stop. Right cuts the wait short."""
    end = seconds
    shown = False
    while end > 0:
        if monitor.abortRequested() or _prop('ShowcaseStop'):
            return False
        visible = xbmc.getCondVisibility('Window.IsVisible({})'.format(CAPTION))
        if visible:
            shown = True
        elif shown or end < seconds - 1.5:  # it was up (or never came up): Back closed it = stop
            return False
        if _prop('ShowcaseNext'):
            xbmc.executebuiltin('ClearProperty(ShowcaseNext,home)')
            return True
        monitor.waitForAbort(0.1)
        end -= 0.1
    return True


def _caption(text, n, total):
    xbmc.executebuiltin('SetProperty(ShowcaseCaption,"{}",home)'.format(text))
    xbmc.executebuiltin('SetProperty(ShowcaseStep,{} / {},home)'.format(n, total))
    # always (re)open: right after Dialog.Close the old one can still report visible while it animates out
    xbmc.executebuiltin('ActivateWindow({})'.format(CAPTION))


def _hub_target():
    """The first Home menu item that opens as a hub, or None (the hub screen is skipped)."""
    if not xbmc.getCondVisibility('Skin.HasSetting(HubMenus)'):
        return None
    return {'HubItem': 'movies', 'HubLabel': xbmc.getLocalizedString(342)}


def _screens():
    S = []
    S.append((31841, ['ActivateWindow(home)']))
    hub = _hub_target()
    if hub:
        S.append((31842, ['SetProperty({},"{}",home)'.format(k, v) for k, v in hub.items()] + ['ActivateWindow(1136)']))
    S.append((31843, ['ActivateWindow(videos,videodb://movies/titles/,return)']))
    S.append((31844, ['Action(Info)']))
    S.append((31845, ['Dialog.Close(all)', 'ActivateWindow(videos,videodb://tvshows/titles/,return)']))
    S.append((31846, ['ActivateWindow(music,musicdb://artists/,return)']))
    if xbmc.getInfoLabel('Weather.Temperature'):  # an empty weather window is no showcase
        S.append((31847, ['ActivateWindow(weather)']))
    S.append((31848, ['ActivateWindow(skinsettings)']))
    S.append((31849, ['ActivateWindow(settings)']))
    return S


def run(params):
    # Kids mode (item 13 #9): the tour turns on every Modern switch and opens the Hub on the full Movies item,
    # which would show adult titles. Refuse while Kids mode is on (strings 32397 "Kids mode", 32416 "Kids mode is on").
    if xbmc.getCondVisibility('Skin.HasSetting(KidsMode)'):
        s = xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString
        xbmcgui.Dialog().notification(s(32397), s(32416), xbmcgui.NOTIFICATION_INFO, 3000)
        return
    monitor = xbmc.Monitor()
    names = _modern_settings()
    if not names:
        return
    saved = {n: xbmc.getCondVisibility('Skin.HasSetting({})'.format(n)) for n in names}
    origin = xbmcgui.getCurrentWindowId()  # Skin settings, where the Start showcase button is
    _clear()
    try:
        for n in names:
            xbmc.executebuiltin('Skin.SetBool({})'.format(n))
        xbmc.executebuiltin('Dialog.Close(all,true)')
        xbmc.executebuiltin('ActivateWindow(home)')
        xbmc.executebuiltin('ReloadSkin()')
        monitor.waitForAbort(2)
        screens = _screens()
        for i, (label, actions) in enumerate(screens, 1):
            if i == 1:  # Home is already up after the reload: show the pill at once so it does not look like a drop back
                _caption(xbmc.getLocalizedString(label), i, len(screens))
                if not _wait(monitor, STEP):
                    break
                continue
            # the caption is a modal dialog: Kodi will not change windows under it, so close it for the switch
            xbmc.executebuiltin('Dialog.Close({},true)'.format(CAPTION))
            monitor.waitForAbort(0.3)
            for a in actions:
                xbmc.executebuiltin(a)
                monitor.waitForAbort(0.6)
            monitor.waitForAbort(1.5)  # let the window animations finish before the caption (screenshots)
            _caption(xbmc.getLocalizedString(label), i, len(screens))
            if not _wait(monitor, STEP):
                break
    finally:
        xbmc.executebuiltin('Dialog.Close({},true)'.format(CAPTION))
        xbmc.executebuiltin('Dialog.Close(all,true)')
        for n, on in saved.items():
            xbmc.executebuiltin('Skin.SetBool({})'.format(n) if on else 'Skin.Reset({})'.format(n))
        _clear()
        xbmc.executebuiltin('ActivateWindow(home)')
        if origin and origin != 10000:
            xbmc.executebuiltin('ActivateWindow({})'.format(origin))
        xbmc.executebuiltin('ReloadSkin()')
