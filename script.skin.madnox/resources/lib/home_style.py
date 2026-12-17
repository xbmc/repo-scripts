import os

import xbmc
import xbmcgui
import xbmcvfs

# Home style = one 3-way choice (2026-10-22): Classic, Spotlight (MainMenuModern) or Hub Home (MainMenuHub, which
# overrides the other two in Home.xml). Used by the Style page button and the setup wizard, so both set the bools
# the same way.
#
#   action=home_style                 pick from a list (current one preselected), apply, reload
#   action=home_style&value=N         apply N directly (1 Classic, 2 Spotlight, 3 Hub)

CLASSIC, SPOTLIGHT, HUB = 1, 2, 3
LABELS = {CLASSIC: 31670, SPOTLIGHT: 31530, HUB: 31858}


def has_hub():
    """Hub Home only exists in lanes that ship Includes_HomeHub.xml (not Omega yet)."""
    return os.path.isfile(xbmcvfs.translatePath('special://skin/16x9/Includes_HomeHub.xml'))


def current():
    if has_hub() and xbmc.getCondVisibility('Skin.HasSetting(MainMenuHub)'):
        return HUB
    return SPOTLIGHT if xbmc.getCondVisibility('Skin.HasSetting(MainMenuModern)') else CLASSIC


def apply(style, reload=True):
    style = int(style)
    xbmc.executebuiltin('Skin.SetBool(MainMenuModern)' if style == SPOTLIGHT else 'Skin.Reset(MainMenuModern)')
    if has_hub():
        xbmc.executebuiltin('Skin.SetBool(MainMenuHub)' if style == HUB else 'Skin.Reset(MainMenuHub)')
    xbmc.executebuiltin('ClearProperty(VertSubOpen,Home)')
    xbmc.log('[home_style] set {}'.format(style), xbmc.LOGINFO)
    if reload:
        xbmc.executebuiltin('ReloadSkin()')


def run(params=None):
    params = params or {}
    if params.get('value'):
        apply(params['value'])
        return
    styles = [CLASSIC, SPOTLIGHT] + ([HUB] if has_hub() else [])
    cur = current()
    pick = xbmcgui.Dialog().select(xbmc.getLocalizedString(31712), [xbmc.getLocalizedString(LABELS[s]) for s in styles],
                                   preselect=styles.index(cur))
    if pick >= 0 and styles[pick] != cur:
        apply(styles[pick])
