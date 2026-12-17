import xbmcaddon
import xbmcgui
import xbmc
import sys

from resources.lib.texts import S, T

ADDON_ID = 'plugin.video.themoviedb.helper' # Your critical plugin ID
SKIN_ADDON_ID = 'skin.madnox'              # Your skin's addon ID

# When TMDb Helper auto-updates at startup Kodi disables it for a few seconds while it reinstalls,
# so a single check at boot sees it "missing". Wait this long for it to come back before warning.
GRACE_SECONDS = 90
RUNNING_PROP = 'Madnox.TMDbCheckRunning'
SKIP_PROP = 'Madnox.TMDbSkip'

def get_skin_addon():
    """Returns the xbmcaddon.Addon object for the current skin."""
    try:
        return xbmcaddon.Addon(SKIN_ADDON_ID)
    except RuntimeError as e:
        xbmc.log(f"[tmdb_validation] ERROR: Skin addon '{SKIN_ADDON_ID}' not found or other runtime error: {e}", xbmc.LOGERROR)
        return None
    except Exception as e:
        xbmc.log(f"[tmdb_validation] ERROR: Unexpected error getting skin addon '{SKIN_ADDON_ID}': {e}", xbmc.LOGERROR)
        return None

def is_addon_enabled(addon_id):
    """Checks if a specific Kodi addon is currently installed and enabled."""
    try:
        return xbmc.getCondVisibility(f"System.AddonIsEnabled({addon_id})")
    except Exception as e:
        xbmc.log(f"[tmdb_validation] Error checking addon '{addon_id}' status with getCondVisibility: {e}", xbmc.LOGERROR)
        return False

def wait_for_addon(addon_id, seconds):
    """Polls once a second until the addon is enabled. False on timeout or Kodi shutting down."""
    monitor = xbmc.Monitor()
    for _ in range(seconds):
        if is_addon_enabled(addon_id):
            return True
        if monitor.waitForAbort(1):
            return False
    return is_addon_enabled(addon_id)

def show_critical_plugin_dialog(grace=GRACE_SECONDS):
    """
    Waits out an in-progress TMDb Helper update, then, only if it is still not enabled,
    displays a modal dialog offering to retry (wait again) or exit Kodi.
    """
    skin_addon = get_skin_addon()
    if not skin_addon:
        xbmc.log("[tmdb_validation] Cannot proceed without skin addon settings (skin addon not found). Exiting.", xbmc.LOGWARNING)
        return

    # Home.xml re-fires the check on every Home load; only one waiter at a time
    home = xbmcgui.Window(10000)
    # The user chose "Continue without it" (or Back) this session: never ask again until Kodi restarts
    if home.getProperty(SKIP_PROP) or home.getProperty(RUNNING_PROP):
        return
    home.setProperty(RUNNING_PROP, 'true')
    try:
        addon_name = "The MovieDB Helper"
        dialog = xbmcgui.Dialog()
        while not wait_for_addon(ADDON_ID, grace):
            grace = GRACE_SECONDS
            if xbmc.Monitor().abortRequested():
                return
            xbmc.log(f"[tmdb_validation] Critical plugin '{ADDON_ID}' still NOT enabled. Showing dialog.", xbmc.LOGWARNING)

            # Three buttons (kodi-review 2026-12-16): Exit only on its own button; Back (-1) or Continue (0) skips the
            # question for this session, Retry (2) waits again
            choice = dialog.yesnocustom(T(32474), T(32473, addon_name), T(32477), nolabel=T(32618), yeslabel=S(13012))
            if choice == 1:
                xbmc.log("[tmdb_validation] User chose 'Exit Kodi'. Quitting Kodi.", xbmc.LOGDEBUG)
                xbmc.executebuiltin("Quit()")
                sys.exit(0)
            if choice != 2:
                xbmc.log("[tmdb_validation] User chose to continue without it this session.", xbmc.LOGDEBUG)
                home.setProperty(SKIP_PROP, 'true')
                return
            xbmc.log("[tmdb_validation] User chose 'Retry'. Waiting again.", xbmc.LOGDEBUG)
        xbmc.log(f"[tmdb_validation] Critical plugin '{ADDON_ID}' is ENABLED. No further action needed.", xbmc.LOGDEBUG)
    finally:
        home.clearProperty(RUNNING_PROP)

# --- WIDGET GATE ---
# Custom_1103_Startup sets Home property Madnox.TMDbWait before Home loads. The widget templates put it in front of
# every TMDb Helper widget path, so while it is set those widgets point at a dead path and Kodi never asks for the
# add-on ("Add-on required ... download?") during a startup auto-update. This clears it once TMDb Helper has been
# enabled for STABLE_SECONDS, and for WATCH_SECONDS after boot closes it again if an update knocks the add-on out.
WAIT_PROP = 'Madnox.TMDbWait'
WAIT_VALUE = 'madnox-wait/'
STABLE_SECONDS = 1.0
WATCH_SECONDS = 60
POLL = 0.2

def run_gate():
    home = xbmcgui.Window(10000)
    monitor = xbmc.Monitor()
    home.setProperty(RUNNING_PROP, 'true')
    ever_enabled = False
    try:
        stable = 0.0
        waited = 0.0
        # Phase 1: wait for the add-on to be up (or give up after the usual grace period)
        while waited < GRACE_SECONDS:
            if is_addon_enabled(ADDON_ID):
                stable += POLL
                if stable >= STABLE_SECONDS:
                    ever_enabled = True
                    break
            else:
                stable = 0.0
            if monitor.waitForAbort(POLL):
                return
            waited += POLL
        if ever_enabled:
            home.clearProperty(WAIT_PROP)
            xbmc.log(f"[tmdb_validation] Widget gate opened after {waited:.1f}s", xbmc.LOGINFO)
            # Phase 2: an auto-update can still start after the gate opened; close it while the add-on is out
            while waited < WATCH_SECONDS:
                if monitor.waitForAbort(POLL):
                    return
                waited += POLL
                enabled = is_addon_enabled(ADDON_ID)
                if not enabled and not home.getProperty(WAIT_PROP):
                    home.setProperty(WAIT_PROP, WAIT_VALUE)
                    stable = 0.0
                    xbmc.log("[tmdb_validation] TMDb Helper went away (update?), widget gate closed", xbmc.LOGINFO)
                elif enabled and home.getProperty(WAIT_PROP):
                    stable += POLL
                    if stable >= STABLE_SECONDS:
                        home.clearProperty(WAIT_PROP)
                        xbmc.log("[tmdb_validation] TMDb Helper back, widget gate reopened", xbmc.LOGINFO)
    finally:
        home.clearProperty(RUNNING_PROP)
        # Never leave the widgets dead: the dialog below handles the really-missing case
        home.clearProperty(WAIT_PROP)
    if not ever_enabled and not monitor.abortRequested():
        show_critical_plugin_dialog(grace=0)

# --- MODULE ENTRY POINT ---
def run(params=None):
    show_critical_plugin_dialog()
