"""Which Kodi lane is this? One script.skin.madnox codebase serves both:
Omega (Kodi 21, script.skinshortcuts 2.x) and Piers (Kodi 22, script.skinshortcuts 3.x).
The v3-only actions (v2->v3 menu migration, default widget deployment, widget checks/labels) must never
run against skinshortcuts 2.x: they write v3 files that would corrupt an Omega menu setup."""
import xbmc
import xbmcaddon

# migrate_v2 / deploy_default_widgets / check_widgets moved to Madnox Tools 2026-12-16 (its own lane.py blocks them)
V3_ONLY_ACTIONS = {"widget_label_prompt"}


def skinshortcuts_major():
    try:
        return int(xbmcaddon.Addon("script.skinshortcuts").getAddonInfo("version").split(".")[0])
    except Exception:
        return 0


def is_v3():
    return skinshortcuts_major() >= 3


def skinshortcuts_buildxml():
    """The forced menu rebuild built-in for the installed skinshortcuts generation."""
    if is_v3():
        return 'RunScript(script.skinshortcuts,type=buildxml&force=true)'
    return 'RunScript(script.skinshortcuts,type=buildxml&mainmenuID=9000&group=mainmenu|shortcuts)'


def blocked(action):
    """True (and logged) when a v3-only action is called on a skinshortcuts 2.x install."""
    if action in V3_ONLY_ACTIONS and not is_v3():
        xbmc.log("script.skin.madnox: '{}' skipped: needs script.skinshortcuts 3.x (found {})".format(
            action, skinshortcuts_major() or "none"), xbmc.LOGINFO)
        return True
    return False
