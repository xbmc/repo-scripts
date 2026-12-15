"""Glue between the Sendspin client and Kodi's player / GUI."""

import json
import logging
import os
import queue
import socket
import threading
import time
import urllib.parse
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from sendspin import __version__
from sendspin.audio import AudioPipeline, WavStreamServer
from sendspin.client import MODE_AUTO, MODE_LEGACY, MODE_SECURE, Listener, SendspinClient
from sendspin.clock import ClockSync, now_us
from sendspin.discovery import discover, reachable
from sendspin.identity import Identity

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ICON = ADDON.getAddonInfo("icon")
log = logging.getLogger("sendspin.kodi")


class KodiLogHandler(logging.Handler):
    """Route Python logging into kodi.log."""

    def __init__(self, debug):
        super().__init__()
        self.debug = debug

    def emit(self, record):
        if record.levelno >= logging.ERROR:
            level = xbmc.LOGERROR
        elif self.debug:
            level = xbmc.LOGINFO  # opt-in via the add-on's debug setting, no global debug mode needed
        else:
            level = xbmc.LOGDEBUG
        xbmc.log("[%s] %s: %s" % (ADDON_ID, record.name, self.format(record)), level)


def setup_logging(debug):
    root = logging.getLogger("sendspin")
    root.handlers[:] = [KodiLogHandler(debug)]
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.propagate = False


def _setting_str(key):
    try:
        return ADDON.getSettingString(key).strip()
    except Exception:  # noqa: BLE001 - very old Kodi
        return (ADDON.getSetting(key) or "").strip()


def _setting_bool(key, default):
    try:
        return ADDON.getSettingBool(key)
    except Exception:  # noqa: BLE001
        return default


def _setting_int(key, default):
    try:
        return ADDON.getSettingInt(key)
    except Exception:  # noqa: BLE001
        return default


class StartLead:
    """Release lead learned per device, so Kodi starts in sync and needs no mid-song fix (issue #1).

    Kodi starts our stream once it has a fixed amount buffered, so its start-up error is roughly
    (its buffer + start-up time) - lead. Releasing audio that much later on the next new stream
    cancels the error. Only ever lowers the lead (the server was told the configured lead)."""

    def __init__(self, base_ms):
        self.base_ms = int(base_ms)
        self.offset_ms = 0.0  # <= 0: how much less lead this device needs
        self._path = None
        try:
            profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
            os.makedirs(profile, exist_ok=True)
            self._path = os.path.join(profile, "sync_state.json")
            with open(self._path) as f:
                data = json.load(f)
            self.offset_ms = float(data.get("lead_offset_ms", {}).get(str(self.base_ms), 0.0))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        self.offset_ms = max(-2500.0, min(0.0, self.offset_ms))

    @property
    def lead_us(self):
        return int((self.base_ms + self.offset_ms) * 1000)

    def learn(self, error_ms):
        """``error_ms``: first settled Kodi error of a new stream (+ late, - early)."""
        step = error_ms if abs(error_ms) > 250 else error_ms / 2  # small residuals are partly noise
        new = max(-2500.0, min(0.0, self.offset_ms + step))
        if abs(new - self.offset_ms) < 1:
            return
        self.offset_ms = new
        log.info("sync: next streams start with a %d ms lead (configured %d ms)",
                 self.base_ms + new, self.base_ms)
        if not self._path:
            return
        try:
            tmp = self._path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"lead_offset_ms": {str(self.base_ms): new}}, f)
            os.replace(tmp, self._path)
        except OSError as e:
            log.debug("could not save sync state: %s", e)


def profile_dir():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    os.makedirs(profile, exist_ok=True)
    return profile


def identity():
    """Keypair (the encrypted wire's client id) and pairings, in the add-on profile folder."""
    return Identity(profile_dir())


CONNECTION_MODES = {0: MODE_AUTO, 1: MODE_SECURE, 2: MODE_LEGACY}


def client_id():
    """Stable per-installation id for the legacy wire, stored in the add-on profile folder."""
    path = os.path.join(profile_dir(), "client_id")
    try:
        with open(path) as f:
            cid = f.read().strip()
            if cid:
                return cid
    except OSError:
        pass
    cid = "kodi-" + uuid.uuid4().hex[:12]
    with open(path, "w") as f:
        f.write(cid)
    return cid


def device_name():
    name = _setting_str("player_name")
    if name:
        return name
    friendly = xbmc.getInfoLabel("System.FriendlyName")
    if friendly and "System.FriendlyName" not in friendly:
        return friendly
    return "Kodi (%s)" % socket.gethostname()


def show_token():
    """Settings button: show the pairing token (also saved to a file, easier to copy than off a TV)."""
    ident = identity()
    path = os.path.join(ident.folder, "pairing_token.txt")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # a credential: owner only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(ident.token + "\n")
    xbmcgui.Dialog().textviewer(L(30211), L(30212) % (ident.token, path))


def forget_pairings():
    """Settings button: forget every pairing with a server."""
    if xbmcgui.Dialog().yesno(ADDON.getAddonInfo("name"), L(30213)):
        identity().forget_all()
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), L(30214), ICON, 4000, False)


SETTINGS_ACTIONS = {"show_token": show_token, "forget_pairings": forget_pairings}


def L(string_id):
    return ADDON.getLocalizedString(string_id)


def notify(message, ms=4000):
    if _setting_bool("notifications", True):
        # sound=False: never make a noise, even for toasts
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message, ICON, ms, False)


class SendspinPlayer(xbmc.Player):
    """Kodi player that knows which item is ours and reports user actions."""

    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge

    def onPlayBackPaused(self):  # noqa: N802
        if self.bridge.is_our_item():
            self.bridge.on_kodi_paused()

    def onPlayBackResumed(self):  # noqa: N802
        if self.bridge.is_our_item():
            self.bridge.on_kodi_resumed()

    def onAVStarted(self):  # noqa: N802 - audio is really playing now
        if self.bridge.is_our_item():
            self.bridge.on_kodi_started()

    def onPlayBackStopped(self):  # noqa: N802
        self.bridge.on_kodi_stopped()

    def onPlayBackEnded(self):  # noqa: N802
        self.bridge.on_kodi_ended()

    def onPlayBackError(self):  # noqa: N802
        self.bridge.on_kodi_ended()


class Bridge(Listener):
    """Owns pipeline + HTTP server + Sendspin client and drives Kodi."""

    SKIP_DEDUP_S = 2.0  # Kodi's probe + open of one sentinel arrive well within this

    def __init__(self):
        self.clock = ClockSync()
        self.pipeline = AudioPipeline(
            self.clock,
            lead_ms=_setting_int("lead_ms", 3000),
            static_delay_ms=_setting_int("static_delay_ms", 0),
        )
        timeline = None
        if os.environ.get("SENDSPIN_TIMELINE"):  # sync measurement (dev only), into special://temp
            timeline = os.path.join(xbmcvfs.translatePath("special://temp"), "sendspin_timeline")
        self.http = WavStreamServer(self.pipeline, timeline_dir=timeline)
        self.player = SendspinPlayer(self)
        self.client = None
        self.url_prefix = None
        self.ctl_prefix = None
        self._current_url = None
        self._expect_stop = False
        self._lock = threading.Lock()
        self.metadata = {}
        self._restarts = []
        self._output_running = False
        self._last_skip_path = None
        self._last_skip_at = 0.0
        self._last_play_call = 0.0
        self._user_paused = False  # paused from Kodi (remote): keep Kodi paused through MA's stream end
        self._now_playing_pending = False
        self._skip_gen = None  # generation of the last skip forwarded from Kodi's Next/Previous
        self._skip_at = 0.0  # when it was forwarded
        self._failing_gen = None  # generation Kodi ended unexpectedly (we restarted it)
        self._refusals = 0  # in a row, reset on connect
        self._told_refused = False
        self._sync_gen, self._sync_since, self._sync_samples, self._sync_last = None, 0.0, [], 0.0
        self._sync_first = True
        self.start_lead = StartLead(self.pipeline.base_lead_us // 1000)
        self.pipeline.next_lead_us = self.start_lead.lead_us if _setting_bool("auto_sync", True) else None
        self._queue = queue.Queue()
        self._worker_thread = threading.Thread(target=self._worker, name="sendspin-kodi", daemon=True)

    # -- lifecycle ---------------------------------------------------------
    def start(self, server_url):
        self._worker_thread.start()
        self.http.set_control_callback(self.on_remote_skip)
        self.http.start()
        self.url_prefix = "http://127.0.0.1:%d/stream/" % self.http.port
        self.ctl_prefix = "http://127.0.0.1:%d/ctl/" % self.http.port  # Next/Previous sentinels
        ident = identity()
        mode = CONNECTION_MODES.get(_setting_int("connection", 0), MODE_AUTO)
        self.client = SendspinClient(
            server_url, client_id(), device_name(), self.pipeline, self,
            version=__version__, product="Kodi %s" % xbmc.getInfoLabel("System.BuildVersion").split(" ")[0],
            identity=ident, mode=mode, unpaired_access=_setting_bool("unpaired_access", True),
        )
        from sendspin import crypto as _crypto  # noqa: PLC0415
        log.info("crypto: %s", _crypto.BACKEND)
        log.info("starting: name=%r id=%s legacy id=%s mode=%s url=%s http=%s", self.client.name,
                 ident.client_id, self.client.client_id, mode, server_url, self.url_prefix)
        self.client.start()

    def stop(self):
        if self.client:
            self.client.stop()
        self._stop_kodi_player()
        self._queue.put(None)
        self.http.stop()

    # -- helpers -----------------------------------------------------------
    def is_our_item(self):
        try:
            return self.player.isPlaying() and self.player.getPlayingFile().startswith(self.url_prefix or "\x00")
        except RuntimeError:
            return False

    def other_media_playing(self):
        try:
            if not self.player.isPlaying() or self.is_our_item():
                return False
            # Kodi on one of our Next/Previous sentinels is ours too, not other media.
            return not self.player.getPlayingFile().startswith(self.ctl_prefix or "\x00")
        except RuntimeError:
            return False

    def _listitem(self, url):
        md = self.metadata
        title = md.get("title") or L(30203)
        li = xbmcgui.ListItem(label=title, path=url, offscreen=True)
        li.setMimeType("audio/wav")
        li.setContentLookup(False)
        tag = li.getMusicInfoTag()
        tag.setTitle(title)
        if md.get("artist"):
            tag.setArtist(md["artist"])
        if md.get("album"):
            tag.setAlbum(md["album"])
        if md.get("album_artist"):
            tag.setAlbumArtist(md["album_artist"])
        if md.get("year"):
            tag.setYear(int(md["year"]))
        if md.get("track"):
            tag.setTrack(int(md["track"]))
        progress = md.get("progress") or {}
        if progress.get("track_duration"):
            tag.setDuration(int(progress["track_duration"] // 1000))
        art = md.get("artwork_url")
        if art:
            li.setArt({"thumb": art, "icon": art, "fanart": art, "album.thumb": art})
        tag.setComment(L(30204) % (self.client.server_name if self.client else L(30203)))
        return li

    @staticmethod
    def _sentinel(action, url):
        label = L(30205) if action == "next" else L(30206)
        li = xbmcgui.ListItem(label=label, path=url, offscreen=True)
        li.setMimeType("audio/wav")
        li.setContentLookup(False)
        li.getMusicInfoTag().setTitle(label)
        return li

    def on_remote_skip(self, action, path=None):
        """HTTP thread: Kodi opened a sentinel -> skip in MA; MA then restarts our stream."""
        with self._lock:
            # Kodi opens a playlist item twice (probe + open) within a moment: one press = one skip
            now = time.monotonic()
            if path is not None and path == self._last_skip_path and now - self._last_skip_at < self.SKIP_DEDUP_S:
                return
            self._last_skip_path, self._last_skip_at = path, now
            # Kodi also moves to a sentinel by itself when it cannot play our stream (no audio
            # device, decoder error). Then we restart the same stream and Kodi fails again: never
            # let that loop turn into a string of skips in MA.
            gen = self.pipeline.generation
            if gen == self._skip_gen and gen == self._failing_gen:
                log.warning("ignoring Kodi %s: Kodi keeps failing to play the stream, not a button press",
                            action)
                return
            self._skip_gen = gen
            self._skip_at = now
        log.info("Kodi %s button -> Music Assistant", action)
        with self._lock:
            self._expect_stop = True
            self._last_play_call = time.monotonic()  # Kodi will stop/err on the sentinel: not a user stop
        if self.client:
            self.client.send_controller(action)

    def _play_generation(self, generation):
        if _setting_bool("yield_to_video", True) and self.other_media_playing():
            log.info("Kodi is busy with other media - not taking over playback")
            return
        url = self.http.url(generation)
        # Kodi's play()/stop() block while PAPlayer closes the previous stream; closing it
        # needs our Python HTTP thread, so never call them while a reader is still open.
        if not self.http.broadcaster.wait_readers_closed(3.0):
            log.warning("previous stream still has readers - starting anyway")
        if self.pipeline.generation != generation or not self.pipeline.active:
            log.info("generation %d is stale - not starting Kodi", generation)
            return
        if _setting_bool("yield_to_video", True) and self.other_media_playing():
            log.info("other media started while waiting - not taking over playback")
            return
        with self._lock:
            self._current_url = url
            self._user_paused = False
            self._expect_stop = True  # play() stops the previous item first
            self._last_play_call = time.monotonic()
        log.info("Kodi play %s", url)
        if _setting_bool("remote_skip", True):
            # [previous-sentinel, live stream, next-sentinel]: Kodi's Next/Previous buttons
            # move to a sentinel, whose URL tells us to skip in Music Assistant.
            playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
            playlist.clear()
            for action, item_url in (("previous", self.http.control_url("previous", generation)),
                                     (None, url),
                                     ("next", self.http.control_url("next", generation))):
                li = self._listitem(url) if action is None else self._sentinel(action, item_url)
                playlist.add(item_url, li)
            self.player.play(playlist, startpos=1)
        else:
            self.player.play(url, self._listitem(url))
        self._output_running = True
        self._now_playing_pending = True  # opened from onAVStarted: Kodi refuses before audio starts

    NOW_PLAYING_NEVER, NOW_PLAYING_HOME, NOW_PLAYING_ALWAYS = 0, 1, 2

    def _show_now_playing(self):
        """Open Kodi's music Now Playing screen (with its on-screen controls) when music starts."""
        mode = _setting_int("now_playing", self.NOW_PLAYING_HOME)
        log.debug("now playing: mode=%s window=%s", mode, xbmcgui.getCurrentWindowId())
        if mode == self.NOW_PLAYING_NEVER:
            return
        try:
            if xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)") or \
                    xbmc.getCondVisibility("Window.IsActive(visualisation)"):
                return
            if mode == self.NOW_PLAYING_HOME and xbmcgui.getCurrentWindowId() != 10000:  # Home
                return
            xbmc.executebuiltin("ActivateWindow(visualisation)")
        except RuntimeError:
            pass

    def _stop_kodi_player(self):
        try:
            playing = self.player.isPlaying()
            current = self.player.getPlayingFile() if playing else ""
        except RuntimeError:
            playing, current = False, ""
        ours = current.startswith(self.url_prefix or "\x00")
        # Kodi reports an empty file while its HTTP reader is reconnecting - still ours.
        if playing and (ours or (current == "" and self._current_url)):
            log.info("stopping Kodi playback (%s)", current or "reconnecting")
            with self._lock:
                self._expect_stop = True
            self.player.stop()

    # -- Sendspin events (client thread) ------------------------------------
    # Never call Kodi from the client thread: Player.play() blocks while Kodi opens
    # our HTTP stream, which would stall the WebSocket reader and make the server
    # drop the connection. Events are queued to the Kodi worker thread instead.
    def output_running(self):
        return self._output_running

    def on_connected(self, server_name):
        self._refusals = 0
        self._post(notify, L(30200) % server_name)
        if self.client is None or getattr(self.client, "_legacy_wire", True):
            return
        profile = profile_dir()
        if getattr(self.client, "_psk_category", None) == "lt":
            # paired: the copy of the pairing token (a credential) isn't needed any more
            try:
                os.remove(os.path.join(profile, "pairing_token.txt"))
            except OSError:
                pass
        # Upgraded from the legacy wire: Music Assistant lists the encrypted player as a new
        # device (its id is now the public key). Say so once, whatever the notification setting.
        flag = os.path.join(profile, "secure_notice_shown")
        if os.path.exists(os.path.join(profile, "client_id")) and not os.path.exists(flag):
            try:
                open(flag, "w").close()
            except OSError:
                return
            self._post(lambda: xbmcgui.Dialog().notification(
                ADDON.getAddonInfo("name"), L(30215), ICON, 15000, False))

    def on_refused(self, reason, legacy):
        # In Automatic mode one refusal is expected (the client then tries the other wire).
        self._refusals += 1
        automatic = self.client is not None and self.client.mode == MODE_AUTO
        if self._told_refused or (automatic and self._refusals < 2):
            return
        self._told_refused = True
        self._post(notify, L(30209) if legacy else L(30210) % reason, 10000)

    def on_paired(self, server_name):
        self._post(notify, L(30207) % server_name)

    def on_unpaired(self, server_name):
        self._post(notify, L(30208) % server_name)

    def on_disconnected(self):
        self._post(self._stop_kodi_player)

    def on_stream_start(self, fmt, generation, continuous=False):
        if continuous:
            log.info("continuing Kodi playback across stream start (generation %d)", generation)
            self._post(self._refresh_infotag)
        else:
            self._post(self._play_generation, generation)

    def on_stream_clear(self, generation):
        pass  # same Kodi stream continues; queued audio was dropped by the pipeline

    def on_stream_end(self):
        # The HTTP stream is closed by the pump, so Kodi reaches end-of-stream and stops on
        # its own. Only fall back to Player.stop() once all readers are gone (no deadlock).
        def _end():
            with self._lock:
                if self._user_paused:
                    # paused with Kodi's remote: stay paused (controls stay on screen) so the
                    # remote's Play can resume; MA ends the stream on pause.
                    log.info("paused from Kodi - keeping Kodi paused until Play")
                    return
                self._current_url = None
                self._expect_stop = True
            if self.http.broadcaster.wait_readers_closed(5.0):
                time.sleep(0.5)
            if self.pipeline.active:
                return  # a new stream already started
            self._stop_kodi_player()
        self._post(_end)

    def on_metadata(self, metadata):
        self.metadata = metadata
        self._post(self._refresh_infotag)

    def on_volume(self, volume, muted):
        log.info("volume=%s muted=%s", volume, muted)

    # -- Kodi worker -------------------------------------------------------------
    def _post(self, fn, *args):
        self._queue.put((fn, args))

    def _worker(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            fn, args = item
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                log.exception("Kodi worker error in %s", getattr(fn, "__name__", fn))

    def _refresh_infotag(self):
        if self.is_our_item():
            try:
                self.player.updateInfoTag(self._listitem(self.player.getPlayingFile()))
            except (RuntimeError, AttributeError) as exc:  # updateInfoTag needs Kodi 20+
                log.debug("updateInfoTag failed: %s", exc)

    # -- Kodi events ----------------------------------------------------------
    def user_action(self, command):
        if self.client:
            self.client.send_controller(command)

    def on_kodi_started(self):
        if self._now_playing_pending:
            self._now_playing_pending = False
            self._show_now_playing()

    def on_kodi_paused(self):
        with self._lock:
            self._user_paused = True
        self.user_action("pause")

    def on_kodi_resumed(self):
        # Paused from Kodi: MA ended the stream, so ask it to play again. Its new stream's
        # play() replaces the paused item. (Don't stop() it first: Kodi queues stop() and it
        # would land after that play() and cancel the new stream.)
        with self._lock:
            self._user_paused = False
        self.user_action("play")

    def _stop_is_ours(self):
        log.debug("stop check: expect_stop=%s since_play=%.1fs", self._expect_stop,
                  time.monotonic() - self._last_play_call)
        with self._lock:
            expected = self._expect_stop or (time.monotonic() - self._last_play_call) < 4.0
            self._expect_stop = False
        return expected

    def on_kodi_stopped(self):
        with self._lock:
            self._user_paused = False
        expected = self._stop_is_ours()
        was_running = self._output_running
        self._output_running = False
        with self._lock:
            ours = self._current_url is not None
        log.debug("Kodi stopped: expected=%s was_running=%s ours=%s active=%s", expected, was_running,
                  ours, self.pipeline.active)
        if ours and was_running and not expected and self.pipeline.active:
            log.info("user stopped playback in Kodi - asking Music Assistant to stop")
            self.user_action("stop")
            with self._lock:
                self._current_url = None

    SKIP_SETTLE_S = 10.0  # after a forwarded skip, Kodi leaving our stream is expected

    def on_kodi_ended(self):
        """Kodi hit end-of-stream / an error on our live stream: restart, don't stop MA."""
        self._stop_is_ours()
        if time.monotonic() - self._skip_at < self.SKIP_SETTLE_S:
            # Kodi moved on to a Next/Previous sentinel: MA is about to start the next track.
            # Restarting the old stream here replaced the sentinel and cost a full restart.
            log.debug("Kodi left our stream for a skip sentinel - not restarting")
            self._output_running = False
            return
        self._output_running = False
        with self._lock:
            ours = self._current_url is not None
        if not (ours and self.pipeline.active):
            return
        now = time.monotonic()
        self._restarts = [t for t in self._restarts if now - t < 60] + [now]
        if len(self._restarts) > 5:
            log.error("Kodi keeps ending the stream - giving up until the next stream")
            return
        self._failing_gen = self.pipeline.generation
        log.warning("Kodi ended our live stream unexpectedly - restarting playback")
        threading.Timer(0.5, self._post, args=(self._play_generation, self.pipeline.generation)).start()

    def output_error_ms(self):
        """How late (ms, +) Kodi's output is vs the Sendspin timeline, from Player.getTime()."""
        b = self.http.broadcaster
        if not b.reader_starts or self.pipeline.fmt is None:
            return None
        try:
            pos_s = self.player.getTime()
        except RuntimeError:
            return None
        now = now_us()
        fmt = self.pipeline.fmt
        offset = b.reader_starts[-1] + fmt.bytes_for_us(int(pos_s * 1_000_000))
        intended = b.play_time_of(offset)
        if intended is None:
            return None
        return (now - intended) / 1000.0

    SYNC_SETTLE_S = 3.0  # let Kodi's player settle after (re)starting
    SYNC_THRESHOLD_MS = 35.0  # Player.getTime() jitters by about ±10-15 ms
    SYNC_INTERVAL_S = 5.0
    SYNC_MAX_SPREAD_MS = 150.0  # ignore a window whose readings disagree by more than this

    def _auto_sync(self):
        """Measure Kodi's output vs the Sendspin timeline and nudge it into place."""
        if not _setting_bool("auto_sync", True):
            return
        gen = self.pipeline.generation
        now = time.monotonic()
        if self._sync_gen != gen:
            self._sync_gen, self._sync_since, self._sync_samples, self._sync_last = gen, now, [], 0.0
            self._sync_first = True
            return
        if self.pipeline.adjust_pending:  # a correction is still waiting for a quiet moment
            self._sync_since, self._sync_samples = now, []
            return
        if now - self._sync_since < self.SYNC_SETTLE_S:
            return
        err = self.output_error_ms()
        if err is None:
            return
        self._sync_samples = (self._sync_samples + [err])[-5:]
        log.debug("sync: Kodi output is %+.0f ms vs timeline", err)
        if len(self._sync_samples) < 5 or now - self._sync_last < self.SYNC_INTERVAL_S:
            return
        ordered = sorted(self._sync_samples)
        if ordered[-1] - ordered[0] > self.SYNC_MAX_SPREAD_MS or not self.pipeline.active:
            return  # readings still moving (Kodi starting, stream ending): don't act on them
        median = ordered[2]
        if self._sync_first:
            self._sync_first = False
            self.start_lead.learn(median)  # used from the next new stream on
            self.pipeline.next_lead_us = self.start_lead.lead_us
        if abs(median) >= self.SYNC_THRESHOLD_MS:
            self.pipeline.adjust_output(int(median * 1000))
            self._sync_last = now
            self._sync_samples = []
            self._sync_since = now  # wait for Kodi to settle again before re-measuring

    @property
    def connected(self):
        return bool(self.client and self.client.connected)

    def tick(self):
        """Called ~1/s from the service loop."""
        if self.client is None:
            return
        ours = self.is_our_item()
        if ours:
            self._auto_sync()
            with self._lock:
                # our item is up and settled: from now on a stop is the user's
                if time.monotonic() - self._last_play_call > 4.0:
                    self._expect_stop = False
        self._output_running = ours
        busy = _setting_bool("yield_to_video", True) and self.other_media_playing()
        self.client.set_available(not busy)


def normalise_server_url(text):
    """'host', 'host:port', 'host/path' or a full ws:// URL -> ws://host:port/path."""
    text = text.strip()
    if "://" not in text:
        text = "ws://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host = parts.hostname
        port = parts.port or 8927
    except ValueError:  # e.g. "ws://[::1" or a port that is not a number
        return None
    if not host:
        return None
    if ":" in host:
        host = "[%s]" % host  # IPv6 literal
    path = parts.path if parts.path not in ("", "/") else "/sendspin"
    return "ws://%s:%d%s" % (host, port, path)


def resolve_server_url():
    url = _setting_str("server_url")
    if url:
        return normalise_server_url(url)
    try:
        servers = discover()
    except Exception:  # noqa: BLE001 - discovery must never stop the service
        log.exception("discovery failed")
        servers = []
    if servers:
        log.info("discovered %s", servers)
        for server in servers:
            if reachable(server):
                return server["url"]
            log.info("skipping unreachable %s", server["url"])
    return None
