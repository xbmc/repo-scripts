import json
import xbmc
import time

from resources.lib.gui_labels import info

# Video info dialog: while a related list (Next Up, Sets, Director, Writer, Similar) has focus, the header
# shows the FOCUSED item (Container.ListItem.*), so its ratings must too. Plain ListItem.* and the
# TMDbHelper.ListItem.* window properties both stay on the dialog's main item. Seasons (1050) and the
# cast panel (50) keep the main item's ratings. Same rule as $EXP[InfoListRatings] in Includes_InfoDialogs.xml.
LIST_FOCUS = ("Window.IsActive(movieinformation) + ControlGroup(9001).HasFocus"
              " + !Control.HasFocus(50) + !Control.HasFocus(1050)")


# Ratings the chips can show for a focused list item -> Home property InfoDialog.List.<name>.
# The library stores RT critics either as % fresh (tomatometerallcritics) or average score (tomatometeravgcritics).
LIST_RATINGS = {
    'tvdb': ('tvdb',),
    'tomatometerallcritics': ('tomatometerallcritics', 'tomatometeravgcritics'),
    'tomatometerallaudience': ('tomatometerallaudience',),
    'metacritic': ('metacritic',),
    'trakt': ('trakt',),
    'letterboxd': ('letterboxd',),
}


def _library_ratings():
    """All named ratings of the focused list item, from the video library (lists built by
    script.skinvariables / TMDb Helper carry only one rating on the item itself). {} if not a library item."""
    dbid = info("Container.ListItem.DBID")
    kind = info("Container.ListItem.DBType").lower()
    method = {'movie': ('VideoLibrary.GetMovieDetails', 'movieid', 'moviedetails'),
              'tvshow': ('VideoLibrary.GetTVShowDetails', 'tvshowid', 'tvshowdetails'),
              'episode': ('VideoLibrary.GetEpisodeDetails', 'episodeid', 'episodedetails')}.get(kind)
    if not dbid.isdigit() or not method or int(dbid) <= 0:
        return {}
    props = ['ratings', 'top250'] if kind == 'movie' else ['ratings']   # Kodi keeps Top 250 for movies only
    req = {'jsonrpc': '2.0', 'id': 1, 'method': method[0],
           'params': {method[1]: int(dbid), 'properties': props}}
    try:
        res = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
        details = res.get('result', {}).get(method[2], {}) or {}
        found = details.get('ratings', {}) or {}
        out = {k: v.get('rating') for k, v in found.items() if v.get('rating')}
        if details.get('top250'):
            out['_top250'] = details['top250']
        return out
    except Exception:
        return {}


def _item_key():
    """Identity of whatever the ratings should describe right now (main item or focused list item)."""
    if xbmc.getCondVisibility(LIST_FOCUS):
        return "list|%s|%s|%s|%s" % (info("System.CurrentControlID"),
                                     info("Container.ListItem.DBID"),
                                     info("Container.ListItem.Label"),
                                     info("Container.ListItem.Year"))
    return "main|%s|%s" % (info("ListItem.DBID"), info("ListItem.Label"))


def calculate_and_set_ratings(params):
    # 1. Get Output Property Names from Params
    out_tmdb = params.get("output_tmdb", "InfoDialog.TMDb.Percent")
    out_imdb = params.get("output_imdb", "InfoDialog.IMDb.Percent")
    out_user = params.get("output_user", "InfoDialog.User.Formatted")
    out_pct  = params.get("output_user_percent", "InfoDialog.User.Percent")
    out_f5   = params.get("output_file_5star", "InfoDialog.User.File5Star")
    out_f10  = params.get("output_file_10star", "InfoDialog.User.File10Star")
    out_prec = params.get("output_file_precision", "InfoDialog.User.FilePrecision")
    out_star = params.get("output_star", "InfoDialog.User.StarValue")
    out_ready = params.get("output_ready", "InfoDialog.Ratings.Ready")

    # --- NEW: Check skin setting for display preference ---
    # True  = Show as Number (e.g., 8.5)
    # False = Show as Percentage (e.g., 85)
    use_numbers = xbmc.getCondVisibility("Skin.HasSetting(RatingsAsNumbers)")

    # 2. Bio/Person Protection
    if xbmc.getCondVisibility("String.IsEqual(ListItem.DBTYPE,person) | String.IsEqual(ListItem.DBTYPE,actor) | String.IsEqual(ListItem.Property(item.type),person)"):
        return

    # Source: the focused related-list item in the video info dialog, else the main item.
    # On a list item the TMDbHelper.ListItem.* properties describe the MAIN item, so they are not used.
    on_list = xbmc.getCondVisibility(LIST_FOCUS)
    li = "Container.ListItem" if on_list else "ListItem"

    def helper(name):
        return "" if on_list else info(f'Window(Home).Property(TMDbHelper.ListItem.{name})')

    def scaled(raw):
        v = float(raw)
        return f"{v:.1f}" if use_numbers else str(int(round(v * 10)))

    # Work out every output first; a value the current item does not have becomes "" (cleared), so the
    # previous item's number never lingers.
    want = {p: "" for p in (out_tmdb, out_imdb, out_user, out_pct, out_f5, out_f10, out_prec, out_star)}
    for name in LIST_RATINGS:
        want[f'InfoDialog.List.{name}'] = ""

    # Focused list item: every named rating the library has for it (falls back to what the item carries).
    lib = _library_ratings() if on_list else {}

    def named(name):
        v = lib.get(name)
        if v:
            return f"{float(v):.1f}"
        return info(f'{li}.Rating({name})') if on_list else ""

    want['InfoDialog.List.top250'] = ""
    if on_list:
        top = lib.get('_top250') or info(f'{li}.Top250')
        if str(top) not in ('', '0'):
            want['InfoDialog.List.top250'] = str(top)
        for out, sources in LIST_RATINGS.items():
            for src in sources:
                val = named(src)
                if val:
                    want[f'InfoDialog.List.{out}'] = val
                    break

    # Rotten Tomatoes icons for the list item. The library stores scores out of 10 (8.1) or as a percent (81);
    # the skin's own icon rules only understand percent, so the script picks the icon here.
    want['InfoDialog.List.rtcritics.icon'] = ""
    want['InfoDialog.List.rtaudience.icon'] = ""

    def pct(raw):
        try:
            v = float(raw)
        except ValueError:
            return None
        return v * 10 if v <= 10 else v

    p = pct(want['InfoDialog.List.tomatometerallcritics']) if want['InfoDialog.List.tomatometerallcritics'] else None
    if p is not None:
        want['InfoDialog.List.rtcritics.icon'] = ('flags/ratings/certified.png' if p >= 75 else
                                                  'flags/ratings/fresh.png' if p >= 60 else 'flags/ratings/rotten.png')
    p = pct(want['InfoDialog.List.tomatometerallaudience']) if want['InfoDialog.List.tomatometerallaudience'] else None
    if p is not None:
        want['InfoDialog.List.rtaudience.icon'] = 'flags/ratings/popcorn.png' if p >= 60 else 'flags/ratings/popcorn2.png'

    # --- 3. TMDb ---
    tmdb = (info(f'{li}.Property(TMDb_Rating)') or helper('TMDb_Rating')
            or named('themoviedb') or info(f'{li}.Rating(themoviedb)'))
    # Library lists built by script.skinvariables (Director, Writer) carry only Kodi's default rating
    # (the scraper's, TMDb for this library); the stars already use it, so the TMDb chip does too.
    if not tmdb and on_list:
        tmdb = info(f'{li}.Rating')
    try:
        if tmdb: want[out_tmdb] = scaled(tmdb)
    except ValueError: pass

    # --- 4. IMDb ---
    imdb = helper('IMDb_Rating') or named('imdb') or info(f'{li}.Rating(imdb)')
    try:
        if imdb: want[out_imdb] = scaled(imdb)
    except ValueError: pass

    # --- 5. User/Star Ratings ---
    user = (info(f'{li}.Property(TMDb_Rating)') or helper('TMDb_Rating')
            or info(f'{li}.Rating(themoviedb)') or info(f'{li}.Rating'))
    try:
        if user:
            n = float(user)
            want[out_user] = f"{round(n, 1):.1f}"
            want[out_pct] = scaled(n)
            want[out_f5] = f"rating{int(round(n / 2.0))}"
            want[out_f10] = str(int(round(n)))
            want[out_prec] = f"{round(n, 1):.1f}"
            want[out_star] = str(int(round(n / 2.0)))
    except ValueError: pass

    # Nothing changed and the row is already shown: leave it alone (no hide/redraw flicker).
    current = {p: info(f'Window(Home).Property({p})') for p in want}
    if current == want and info(f'Window(Home).Property({out_ready})') == 'true':
        return

    # CLEAR the ready flag first — this hides the grouplist; setting it again last forces a fresh layout pass
    xbmc.executebuiltin(f"ClearProperty({out_ready},Home)")
    for prop, val in want.items():
        if val:
            xbmc.executebuiltin(f"SetProperty({prop},{val},Home)")
        else:
            xbmc.executebuiltin(f"ClearProperty({prop},Home)")
    xbmc.executebuiltin(f"SetProperty({out_ready},true,Home)")


def run(params):
    mode = params.get("mode", "calculate")
    monitor = xbmc.Monitor()

    if mode == 'dialog':
        # --- VIDEO INFO DIALOG WATCHER ---
        # Recalculates whenever the item the ratings describe changes: entering/leaving a related list,
        # or moving along one. Recalculates twice more after a change, as list items fill in late.
        # Ends when the dialog closes. Its own lock, so the library HUD monitor is not affected.
        lock = 'RatingDialogWatcher'
        if info(f'Window(Home).Property({lock})') == 'true':
            return
        xbmc.executebuiltin(f'SetProperty({lock},true,Home)')
        last_key, settle, gone = None, 0, 0
        try:
            while not monitor.abortRequested():
                if not xbmc.getCondVisibility("Window.IsVisible(movieinformation)"):
                    gone += 1
                    if gone >= 3:
                        break
                else:
                    gone = 0
                    key = _item_key()
                    if key != last_key:
                        last_key, settle = key, 3
                    if settle > 0:
                        calculate_and_set_ratings(params)
                        settle -= 1
                if monitor.waitForAbort(0.35):
                    break
        finally:
            xbmc.executebuiltin(f'ClearProperty({lock},Home)')
        return

    if mode == 'monitor':
        # --- HUD MODE (Real-time polling) ---
        window_id = params.get("window_id", "98")
        
        # MUTEX LOCK: Ensure only one monitor loop runs at a time
        if info('Window(Home).Property(RatingScriptIsRunning)') == 'true':
            return
        xbmc.executebuiltin('SetProperty(RatingScriptIsRunning,true,Home)')
        
        last_dbid = None
        invisible_count = 0
        
        try:
            while not monitor.abortRequested():
                # DEBOUNCE VISIBILITY: Kodi's window engine causes visibility to flicker to 'False' 
                # for a split second during window navigation. We wait 3 loops (~1.3s) before actually dying.
                if not xbmc.getCondVisibility(f"Window.IsVisible({window_id})"):
                    invisible_count += 1
                    if invisible_count >= 3:
                        break
                else:
                    invisible_count = 0

                curr_dbid = info("ListItem.DBID")
                
                if curr_dbid and curr_dbid != last_dbid:
                    calculate_and_set_ratings(params)
                    last_dbid = curr_dbid
                
                if monitor.waitForAbort(0.45):
                    break
        finally:
            xbmc.executebuiltin('ClearProperty(RatingScriptIsRunning,Home)')
            # Backup: Force clear the scriptdialog property from Window 10000 to keep the HUD clean upon true exit
            xbmc.executebuiltin('ClearProperty(scriptdialog,10000)')
            
    else:
        # ONE-SHOT MODE
        exec_id = str(time.time())
        xbmc.executebuiltin(f"SetProperty(RatingExecID,{exec_id},Home)")

        # Use a shorter debounce on fresh open (properties are empty),
        # longer on return-from-person path (properties were previously populated)
        # so ListItem has time to restore to movie context.
        out_ready = params.get("output_ready", "InfoDialog.Ratings.Ready")
        is_return_trip = info(f"Window(Home).Property({out_ready})") == 'true'
        debounce = 0.65 if is_return_trip else 0.15

        if not monitor.waitForAbort(debounce):

            current_id = info("Window(Home).Property(RatingExecID)")
            if current_id != exec_id:
                return

            # Retry loop: if ListItem is still in person context,
            # wait a bit longer for Kodi to restore the movie ListItem
            max_retries = 4
            for attempt in range(max_retries):
                is_person = xbmc.getCondVisibility(
                    "String.IsEqual(ListItem.DBTYPE,person) | "
                    "String.IsEqual(ListItem.DBTYPE,actor) | "
                    "String.IsEqual(ListItem.Property(item.type),person)"
                )
                if not is_person:
                    break
                if attempt < max_retries - 1:
                    if monitor.waitForAbort(0.3):
                        return
                else:
                    return  # Genuinely in person context, do nothing

            calculate_and_set_ratings(params)