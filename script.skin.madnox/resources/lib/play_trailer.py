import xbmc

from resources.lib.gui_labels import info, labels
from resources.lib.texts import S, T, toast

ITEM_KEY = ('ListItem.DBID', 'ListItem.Title', 'ListItem.Year')


class TrailerPlayer(xbmc.Player):
    """Knows at once when the trailer started, failed or was stopped (no fixed waits)."""

    def __init__(self):
        super().__init__()
        self.started = False
        self.failed = False

    def onAVStarted(self):
        self.started = True

    def onPlayBackError(self):
        self.failed = True

    def onPlayBackStopped(self):
        if not self.started:
            self.failed = True


def run(params):
    # 1. Try to get path from the parameters passed
    trailer_path = params.get('path', '').strip('"')

    # 2. FALLBACK: If path is empty, try to get it directly from Kodi
    if not trailer_path:
        trailer_path = info('ListItem.Trailer')

    # 3. If still empty, the movie actually has no trailer assigned
    if not trailer_path:
        xbmc.log("[play_trailer] No trailer found for this item.", xbmc.LOGWARNING)
        toast(S(20410), T(32471))
        return

    # The film whose info screen comes back afterwards: only reopened on that same item. DBID + title + year, so
    # items outside the library (TMDb Helper widgets, search: no DBID) come back too.
    before = labels(*ITEM_KEY)

    xbmc.executebuiltin("Dialog.Close(MovieInformation)")
    # Player().play, not the PlayMedia builtin: a comma in the path ("Good, the Bad ...") cut it there
    player = TrailerPlayer()
    player.play(trailer_path)

    monitor = xbmc.Monitor()
    # Wait for the trailer to start (a plugin trailer or a cold network start can take many seconds); a failed
    # start ends the wait at once and leaves the user where they are.
    for _ in range(60):  # up to 30 s
        if player.started or player.failed:
            break
        if monitor.waitForAbort(0.5):
            return
    if not player.started:
        xbmc.log("[play_trailer] trailer did not start: %s" % trailer_path, xbmc.LOGDEBUG)
        return
    while player.isPlayingVideo():
        if monitor.waitForAbort(0.5):
            return
    if monitor.waitForAbort(0.5):
        return
    if before['ListItem.Title'] and labels(*ITEM_KEY) == before:
        xbmc.executebuiltin("Action(Info)")
