import time
import xbmc
import xbmcgui

from resources.lib.gui_labels import info

# Moves focus off the ".." (parent folder) item in the media windows.
#
# 1. Entering a folder: Kodi lands on item 0 when it has no remembered selection, and with
#    "Show parent folder items" on that is the ".." tile, so the view looks unfocused until
#    you move. The first time a new Container.FolderPath settles with ".." selected, this does
#    SetFocus(<view>,1,absolute). If Kodi restored any other item (going back up a level) it is
#    left alone. ".." is always pinned first whatever the sort order, so index 1 is the first
#    real item. (Not Control.Move: it does nothing / jumps oddly on the wall panels.)
# 2. Switching views in the same folder: Kodi carries the selection over (or sometimes drops it
#    to ".."). On a remote you walk the wall row to reach the side menu, so the carried item is
#    just wherever you stopped, often far down the new view. So when focus returns to the new
#    view, it starts at the first real item, like entering a folder. Focus is never pulled out of
#    the side menu or a dialog while you are still in it.
#
# It never fights you: once the moment has passed, choosing ".." yourself is left alone.
#
# One watcher per window: the newest RunScript takes over, older loops see the token
# change and exit (no mutex left stuck if Kodi kills the script).

POLL = 0.1
SETTLE_TIMEOUT = 2.0
# Entering a folder that uses a different saved view makes Kodi swap views as it loads, and the
# swap can re-select ".." just after we moved off it. Keep re-checking briefly after a move.
GUARD_TIME = 1.0
MAX_MOVES = 4
# How long after a view switch we wait for focus to come back to the list (you may still be
# browsing the side menu).
RESTORE_TIMEOUT = 20.0


# Skin view container ids (Views 50-69 and the 5xx packs). Only the active view is visible.
VIEW_IDS = list(range(50, 100)) + list(range(500, 600))


def _active_view(hint):
    # The focused control is the view almost always, but Kodi can report no focus at all
    # (window opened behind another app), so fall back to whichever view is visible.
    focused = info("System.CurrentControlId")
    if focused.isdigit() and int(focused) in VIEW_IDS:
        return int(focused)
    if hint and xbmc.getCondVisibility(f"Control.IsVisible({hint})"):
        return hint
    for view_id in VIEW_IDS:
        if xbmc.getCondVisibility(f"Control.IsVisible({view_id})"):
            return view_id
    return None


def _on_parent(view_id):
    return xbmc.getCondVisibility(
        f"Container({view_id}).ListItem.IsParentFolder + Integer.IsGreater(Container({view_id}).NumItems,0)"
    )


def run(params):
    window_id = params.get("window_id", "videos")
    prop = f"SkipParentItem.Token.{window_id}"
    token = str(time.time())
    home = xbmcgui.Window(10000)
    home.setProperty(prop, token)  # synchronous: the SetProperty builtin is queued, so the loop could read the old token

    monitor = xbmc.Monitor()
    last_path = None
    pending_since = None
    invisible_count = 0
    view_id = None
    guard_until = 0.0
    moves = 0
    last_mode = None
    view_switched = False
    restore_until = 0.0

    while not monitor.abortRequested():
        if home.getProperty(prop) != token:
            return

        # Same flicker debounce as process_ratings: visibility drops briefly during navigation.
        if not xbmc.getCondVisibility(f"Window.IsVisible({window_id})"):
            invisible_count += 1
            if invisible_count >= 10:
                break
            if monitor.waitForAbort(POLL):
                break
            continue
        invisible_count = 0

        path = info("Container.FolderPath")
        mode = info("Container.Viewmode")
        if path != last_path:
            last_path = path
            last_mode = mode
            pending_since = time.time()
            guard_until = 0.0
            moves = 0
            view_switched = False

        if pending_since is not None:
            loading = xbmc.getCondVisibility("Window.IsActive(busydialog) | Window.IsActive(busydialognocancel)")
            view_id = None if loading else _active_view(view_id)
            ready = view_id is not None and xbmc.getCondVisibility(
                f"Integer.IsGreater(Container({view_id}).NumItems,0)"
            )
            if loading:
                pending_since = time.time()  # big libraries: don't time out while Kodi is still fetching
            elif ready:
                if _on_parent(view_id):
                    xbmc.executebuiltin(f"SetFocus({view_id},1,absolute)")
                    moves = 1
                    guard_until = time.time() + GUARD_TIME
                pending_since = None
                last_mode = mode
            elif time.time() - pending_since > SETTLE_TIMEOUT:
                pending_since = None
                last_mode = mode

        elif guard_until and time.time() < guard_until and moves < MAX_MOVES:
            view_id = _active_view(view_id)
            if view_id is not None and _on_parent(view_id):
                xbmc.executebuiltin(f"SetFocus({view_id},1,absolute)")
                moves += 1
                guard_until = time.time() + GUARD_TIME

        else:
            guard_until = 0.0
            if mode != last_mode:
                # View switched in the same folder: wait for focus to come back to the list.
                last_mode = mode
                view_switched = True
                restore_until = time.time() + RESTORE_TIMEOUT
            elif view_switched:
                view_id = _active_view(view_id)
                if time.time() > restore_until:
                    view_switched = False
                elif view_id is not None and xbmc.getCondVisibility(f"Control.HasFocus({view_id})"):
                    # Focus is back on the list: start at the first real item. The guard then skips
                    # ".." again if Kodi resets to it a beat later.
                    if xbmc.getCondVisibility(f"Integer.IsGreater(Container({view_id}).NumItems,0)"):
                        # item 1 only when slot 0 is ".." (lists without it start at item 0)
                        first = 1 if xbmc.getCondVisibility(
                            f"Container({view_id}).ListItemAbsolute(0).IsParentFolder") else 0
                        xbmc.executebuiltin(f"SetFocus({view_id},{first},absolute)")
                    moves = 1
                    guard_until = time.time() + GUARD_TIME
                    view_switched = False

        if monitor.waitForAbort(POLL):
            break

    if home.getProperty(prop) == token:
        home.clearProperty(prop)
