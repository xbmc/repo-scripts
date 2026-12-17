import xbmc
import json

from resources.lib.gui_labels import info

def json_call(method, **params):
    query = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1})
    response = xbmc.executeJSONRPC(query)
    return json.loads(response) # Added json.loads() so it matches your other scripts

def playall():
    playlistid = 1  # Video playlist
    container_id = 1090

    # Clear the playlist
    json_call("Playlist.Clear", playlistid=playlistid)

    # SAFEGUARD: Ensure it doesn't crash if the container is empty/loading
    num_items_str = info(f"Container({container_id}).NumItems")
    num_items = int(num_items_str) if num_items_str.isdigit() else 0

    if num_items == 0:
        xbmc.log("[play_all_music_videos] Container is empty or not loaded yet. Aborting.", xbmc.LOGWARNING)
        return

    added = 0
    for i in range(num_items):
        dbid = info(f"Container({container_id}).ListItemAbsolute({i}).DBID")
        url = info(f"Container({container_id}).ListItemAbsolute({i}).Filenameandpath")

        if dbid.isdigit():
            r = json_call("Playlist.Add", playlistid=playlistid, item={"musicvideoid": int(dbid)})
        elif url:
            r = json_call("Playlist.Add", playlistid=playlistid, item={"file": url})
        else:
            continue
        if r.get("result") == "OK":
            added += 1

    # Kodi has no Playlist(n).File(m) label, so decide from the adds themselves
    if added:
        json_call("Player.Open", item={"playlistid": playlistid, "position": 0}, options={"shuffled": False})
        if xbmc.Monitor().waitForAbort(0.5):
            return
        xbmc.executebuiltin("Dialog.Close(all,true)") # Instantly kills all open dialogs without animation
        xbmc.executebuiltin("ActivateWindow(fullscreenvideo)") # Forces the video engine to the absolute top layer

# --- MODULE ENTRY POINT ---
def run(params=None):
    playall()