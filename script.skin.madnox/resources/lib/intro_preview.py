import time

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib.texts import S, T, toast

# --- CONSTANTS ---
PROP_RUNNING = "Madnox.IntroPreview.Running"
PROP_SHOW_PLAYER = "ShowIntroPreview"
PROP_TOKEN = "Madnox.IntroPreview.Token"  # the newest preview run; an older run's late-start watch stops when it changes
CONTROL_ID = 541
LATE_START_TICKS = 150  # 15 s in 0.1 s steps: how long a sent PlayMedia can still start (slow share, sleeping NAS)

class IntroPlayer:
    def __init__(self):
        self.player = xbmc.Player()
        self.playback_started = False
        self.video_path = None

    def run_player(self):
        # --- STABILITY CHECK & DELAY ---
        # Wait for 1.5 seconds. If focus is lost during this time, abort.
        # video_path is intentionally resolved AFTER this delay so Kodi's
        # infolabel engine has time to warm up on first hover — reading it in
        # __init__ can return empty/stale on the very first call in a session.
        for _ in range(15):
            if not xbmc.getCondVisibility(f'Control.HasFocus({CONTROL_ID})') or xbmc.Monitor().abortRequested():
                return
            xbmc.sleep(200)

        # Resolve path here, after the stability window has passed.
        self.video_path = xbmc.getInfoLabel('Skin.String(IntroVideoSelectStartupValue)')

        # If no path is set or it's 'none', do nothing.
        if not self.video_path or self.video_path.lower() == 'none':
            return

        # If focus was held, proceed. Check if file exists.
        if not xbmcvfs.exists(self.video_path):
            xbmc.log(f"IntroPreview: Video file not found at path: {self.video_path}", xbmc.LOGWARNING)
            toast(S(31474), T(32472), 3000, error=True)
            return

        # Show the video player window and set our flag.
        self.playback_started = True
        home = xbmcgui.Window(10000)
        # This run now owns any late start. Set here, not in run(): a run that stops at the focus check above must
        # leave an older run's late-start watch going (kodi-review 2026-12-17).
        home.setProperty(PROP_TOKEN, repr(time.time()))
        home.setProperty(PROP_SHOW_PLAYER, "true")
        xbmc.sleep(500) # Wait for skin animation.

        # --- CORRECTED PLAYBACK COMMAND ---
        # Use PlayMedia with the background flag '1' to target the <videowindow> control.
        xbmc.executebuiltin(f'PlayMedia("{self.video_path}",1,noresume)')
        # A share or slow drive can take seconds to start: wait up to 15 s, but stop waiting as soon as the user
        # leaves the row. playback_started stays True, so cleanup() clears the preview and stops the video, also a late one.
        mon = xbmc.Monitor()
        for _ in range(LATE_START_TICKS):
            if (self.player.isPlayingVideo() or mon.waitForAbort(0.1)
                    or not xbmc.getCondVisibility(f'Control.HasFocus({CONTROL_ID})')):
                break

        if self.player.isPlayingVideo():
            xbmc.executebuiltin('PlayerControl(Mute)')
        else:
            xbmc.log(f"IntroPreview: player did not start for {self.video_path}", xbmc.LOGDEBUG)
            return

        # Loop to keep script alive while video plays in the preview window.
        while self.player.isPlayingVideo() and xbmc.getCondVisibility(f'Control.HasFocus({CONTROL_ID})') and not xbmc.Monitor().abortRequested():
            xbmc.sleep(100)

    def cleanup(self):
        # Only perform cleanup if playback was actually initiated.
        home = xbmcgui.Window(10000)
        token = home.getProperty(PROP_TOKEN)
        # Always clear the master running flag first, so the next preview can start while this one watches below.
        home.clearProperty(PROP_RUNNING)
        if not self.playback_started:
            return
        home.clearProperty(PROP_SHOW_PLAYER)
        mon = xbmc.Monitor()
        name = self.video_path.replace('\\', '/').rsplit('/', 1)[-1]
        # The PlayMedia already sent can still start after the user left the row: watch for it up to 15 s and stop
        # it then. Ends early when a newer preview takes over (its own token) or another video is playing.
        for _ in range(LATE_START_TICKS):
            if home.getProperty(PROP_TOKEN) != token:
                return
            if self.player.isPlayingVideo():
                try:
                    playing = self.player.getPlayingFile()
                except RuntimeError:
                    playing = ''
                if not playing or playing.replace('\\', '/').endswith(name):
                    self.player.stop()
                    mon.waitForAbort(0.5)  # delay to prevent add-on conflicts
                return
            if mon.waitForAbort(0.1):
                return

def run(params=None):
    # --- SINGLETON CHECK ---
    if xbmcgui.Window(10000).getProperty(PROP_RUNNING) == "true":
        return
    xbmcgui.Window(10000).setProperty(PROP_RUNNING, "true")

    player_instance = IntroPlayer()
    try:
        player_instance.run_player()
    except Exception as e:
        xbmc.log(f"IntroPreview Script Unhandled Exception: {str(e)}", xbmc.LOGERROR)
    finally:
        # Ensures cleanup is always called to prevent leftover processes.
        player_instance.cleanup()