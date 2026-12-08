"""Shows the lyrics automatically, as CU LRC Lyrics' "Display lyrics
automatically" does: while Kodi's full-screen music player (the
visualisation window, 12006) is showing, Lyrics View opens when it is
opened and again for each new song, unless it is already open. Closed
lyrics come back with the next song, not for the same one."""

import xbmc
import xbmcaddon

MODULE_ID = "script.module.lyricsview"
PLAYER = "Window.IsVisible(12006) + Player.HasAudio"
LYRICS_OPEN = "Window.IsVisible(script-lyricsview.xml)"


def enabled():
    try:
        return xbmcaddon.Addon(MODULE_ID).getSettingBool("auto_open")
    except Exception:
        return False


def song():
    return (xbmc.getInfoLabel("Player.FilenameAndPath"), xbmc.getInfoLabel("MusicPlayer.Title"),
            xbmc.getInfoLabel("MusicPlayer.Artist"))


def main():
    monitor = xbmc.Monitor()
    shown_for = None     # the song the lyrics were last opened for, in this visit to the player
    while not monitor.waitForAbort(0.5):
        if not xbmc.getCondVisibility(PLAYER):
            shown_for = None
            continue
        if not enabled() or xbmc.getCondVisibility(LYRICS_OPEN):
            # Open already: it follows song changes itself.
            shown_for = song() if xbmc.getCondVisibility(LYRICS_OPEN) else shown_for
            continue
        current = song()
        if current == shown_for:
            continue
        # Let the player settle on the song before the lyrics load.
        if monitor.waitForAbort(1):
            break
        if song() != current or not xbmc.getCondVisibility(PLAYER):
            continue
        shown_for = current
        xbmc.log("[%s] Showing lyrics automatically: %s - %s" % (MODULE_ID, current[2], current[1]), xbmc.LOGINFO)
        xbmc.executebuiltin("RunScript(%s,auto)" % MODULE_ID)


if __name__ == "__main__":
    main()
