# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
import time
from typing import List, Optional, Tuple
from urllib.parse import unquote

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import keymap, log
from resources.lib.actions import TRIGGER_PROPERTY
from resources.lib.chapters import (
    get_current_chapter,
    is_nameless,
    numbered_name,
    parse_chapter_name,
    read_mkv_chapter_tags,
)
from resources.lib.drawing import HIDE_SECONDS, ControlsGone
from resources.lib.overlay import Notification, create_chapter_overlay
from resources.lib.request import Request, claim, looks_allowed

MODE_AUTO = 0
MODE_MANUAL = 1
MODE_BOTH = 2

STALE_THRESHOLD_MS = 3000

# After a jump Kodi starts a little before the time that was asked for, and
# that can be in the previous chapter. How far past the time the position has
# to be, and how long to wait for it.
_START_MARGIN = 0.5
_START_SECONDS = 5.0

# Two quick starts: the event of the first one can already find the request of
# the second. A request claimed this shortly before a start still counts for it.
_CLAIM_SECONDS = 5.0


class ChapterPlayer(xbmc.Player):
    """Monitors playback and shows chapter notifications for configured paths."""

    def __init__(self):
        super().__init__()
        self._active = False
        self._current_chapter = -1
        self._playing_file = None
        self._overlay: Optional[Notification] = None
        self._overlay_show_time = 0.0
        # A notification whose animation out is running, and when that began.
        self._leaving: Optional[Notification] = None
        self._leaving_since = 0.0
        # Hidden, but still to be removed from the video window.
        self._hidden: List[Notification] = []
        # What could not be drawn yet, and the moment it is too late for it.
        self._waiting: Optional[dict] = None
        self._waiting_until = 0.0
        self._playback_over = False
        # What another add-on asked for the video that plays.
        self._request: Optional[Request] = None
        # The last claim: the request, its file and when. And the one that a
        # start shortly after it may use.
        self._claimed: Optional[Tuple[Request, str, float]] = None
        self._carried: Optional[Tuple[Request, str]] = None
        # The time in the video to wait for, and until when.
        self._start: Optional[float] = None
        self._start_until = 0.0
        self._duration = 5
        self._trigger_mode = MODE_AUTO
        self._trigger_key = keymap.DEFAULT_KEY
        self._last_trigger_ts = 0
        self._mkv_chapters = {}   # filepath -> {chapter_num: name}
        self._load_trigger_settings()
        # Clear any stale trigger property from a previous session
        try:
            xbmcgui.Window(10000).clearProperty(TRIGGER_PROPERTY)
        except Exception:
            pass
        keymap.sync()

    def _load_trigger_settings(self):
        addon = xbmcaddon.Addon()
        self._trigger_mode = keymap.parse_mode(addon.getSetting("trigger_mode"))
        self._trigger_key = keymap.normalize_key(addon.getSetting("trigger_key"))
        self._load_duration(addon)

    def _load_duration(self, addon):
        try:
            self._duration = int(addon.getSetting("duration") or "5")
        except ValueError:
            self._duration = 5

    def reload_settings(self):
        """Re-read settings and reconcile keymap state. Called by ChapterMonitor
        when the user changes any addon setting."""
        old_mode = self._trigger_mode
        old_key = self._trigger_key
        self._load_trigger_settings()
        # Refresh debug log level in case the user toggled it
        log.init()
        if (self._trigger_mode != old_mode) or (self._trigger_key != old_key):
            log.info("Trigger settings changed",
                     event="settings.trigger.change",
                     mode=self._trigger_mode, key=self._trigger_key)
            keymap.sync()

    def get_tick_interval_ms(self):
        """Adaptive tick interval: 250ms in Manual/Both for responsive button trigger,
        and after a jump to name the track soon; 1000ms otherwise to minimize wakeups."""
        if self._trigger_mode in (MODE_MANUAL, MODE_BOTH) or self._start is not None:
            return 250
        return 1000

    def onPlayBackStarted(self):
        """A video is being opened: what was known about the previous one is over.

        Kodi does not always report the end of a video that another one
        replaces, and names the chapters of the new one before onAVStarted.
        """
        self._deactivate()
        self._carried = None
        if self._claimed is not None and time.monotonic() - self._claimed[2] < _CLAIM_SECONDS:
            self._carried = self._claimed[:2]
        self._claimed = None

    def onAVStarted(self):
        self._deactivate()
        try:
            filepath = self.getPlayingFile()
        except RuntimeError:
            return

        log.debug("Playback started", event="playback.start", file=log.scheme(filepath))

        self._request = self._claim(filepath)
        if self._request is None and not self._is_monitored(filepath):
            log.debug("Path not monitored", event="playback.skip")
            return

        if self._request is None:
            log.info("Path matched, monitoring chapters", event="playback.match", file=log.scheme(filepath))
        elif self._request.start is not None and self._request.automatic is not False:
            self._start = self._request.start + _START_MARGIN
            self._start_until = time.monotonic() + _START_SECONDS

        self._load_duration(xbmcaddon.Addon())
        self._current_chapter = -1
        self._playing_file = filepath
        self._active = True

    def _claim(self, filepath) -> Optional[Request]:
        carried, self._carried = self._carried, None
        request = claim(filepath)
        if request is not None:
            self._claimed = (request, filepath, time.monotonic())
        elif carried is not None and carried[1] == filepath:
            request = carried[0]
        return request

    def onPlayBackStopped(self):
        if self._active:
            log.debug("Playback stopped", event="playback.stopped")
        self._deactivate()

    def onPlayBackEnded(self):
        if self._active:
            log.debug("Playback ended", event="playback.ended")
        self._deactivate()

    def cleanup(self):
        """The service ends, so there is no next tick.

        The controls stay behind, hidden: removing them waits for Kodi's own
        thread, and that can be the one that waits for this service to end.
        """
        self._deactivate()
        if self._overlay is not None:
            self._overlay.hide()

    def tick(self):
        """Called from the main service loop on an adaptive interval."""
        # 1. Take away what is over (regardless of mode)
        now = time.monotonic()
        if self._hidden and self._is_fullscreen():
            self._remove_hidden()
        if self._playback_over:
            self._playback_over = False
            self._waiting = None
            self._remove_overlay()
        if self._leaving is not None and now - self._leaving_since >= HIDE_SECONDS:
            self._take_away(self._leaving)
            self._leaving = None
        if self._overlay is not None and now - self._overlay_show_time >= self._display_seconds():
            self._overlay.hide()
            self._leaving, self._leaving_since = self._overlay, now
            self._overlay = None
        if self._waiting is not None:
            self._draw_waiting()

        # 2. Handle manual trigger if Manual or Both mode
        if self._trigger_mode in (MODE_MANUAL, MODE_BOTH):
            self._handle_manual_trigger()

        # 3. Auto chapter detection: only in a monitored video
        if self._active and self._shows_by_itself() and self._start_reached():
            self._poll_chapter_change()

    def _shows_by_itself(self):
        if self._request is not None and self._request.automatic is not None:
            return self._request.automatic
        return self._trigger_mode in (MODE_AUTO, MODE_BOTH)

    def _display_seconds(self):
        if self._request is not None and self._request.duration is not None:
            return self._request.duration
        return self._duration

    def _start_reached(self):
        if self._start is None:
            return True
        if time.monotonic() < self._start_until:
            try:
                if self.getTime() < self._start:
                    return False
            except RuntimeError:
                return False
        self._start = None
        return True

    def _poll_chapter_change(self):
        """Existing auto chapter-change detection, extracted from tick()."""
        chapter_info = get_current_chapter()
        if chapter_info is None:
            return

        chapter_num = chapter_info["chapter"]
        if chapter_num != self._current_chapter:
            self._current_chapter = chapter_num
            parsed = self._parse(chapter_info, self._playing_file)
            log.info("Chapter changed",
                     event="chapter.change",
                     chapter=chapter_num,
                     total=chapter_info["count"],
                     name=parsed["raw"])
            self._show_overlay(parsed)

    def _parse(self, chapter_info, filepath):
        """The texts for a chapter, read in the way that was chosen for this video."""
        chapter, count, own = chapter_info["chapter"], chapter_info["count"], chapter_info["name"]
        split = not self._names_as_written(filepath)
        # The details that CrateDigger writes are about music.
        name = self._resolve_chapter_name(chapter, filepath, own) if split else own
        parsed = parse_chapter_name(name, split)
        if not parsed["artist"] and is_nameless(parsed["raw"], chapter, count):
            parsed["raw"] = numbered_name(chapter)
            own = ""
        else:
            own = parse_chapter_name(own, split=False)["raw"]
            if is_nameless(own, chapter, count):
                own = parsed["raw"]
        return {**parsed, "name": own, "number": str(chapter), "total": str(count)}

    def _names_as_written(self, filepath):
        if self._request is not None and self._request.names is not None:
            return self._request.names == "as_written"
        folder = self._folder_of(filepath or "") or "_other"
        return xbmcaddon.Addon().getSetting("names" + folder) == "1"

    def _is_monitored(self, filepath):
        return self._folder_of(filepath) is not None or xbmcaddon.Addon().getSetting("all_videos") == "true"

    @staticmethod
    def _folder_of(filepath) -> Optional[str]:
        """The number of the folder in the settings that a video is in.

        A folder can be inside another one: the closest one counts.
        """
        # Kodi puts the address of a Blu-ray, encoded, inside another one:
        # bluray://<folder>/BDMV/..., with udf://<image>/ in it for an image.
        while filepath.startswith(("bluray://", "udf://")):
            filepath = unquote(filepath.partition("://")[2].partition("/")[0])
        addon = xbmcaddon.Addon()
        found, longest = None, 0
        for number in ("1", "2", "3"):
            path = addon.getSetting("path" + number)
            log.debug("Checking path setting", event="path.check", key="path" + number, configured=log.scheme(path))
            if len(path) > longest and filepath.startswith(path):
                log.debug("Path matched", event="path.match", key="path" + number)
                found, longest = number, len(path)
        return found

    def _resolve_chapter_name(self, chapter_num, filepath, fallback):
        """Return the best available chapter name for chapter_num.

        Queries the per-file cache (populated by read_mkv_chapter_tags) using
        two strategies in order:
          1. Integer key lookup: chapter index from UID matching (fast path).
          2. String key lookup: TITLE-based fallback using the Kodi InfoLabel
             value (fallback). CrateDig writes the track title as both the
             chapter name and the TITLE SimpleTag, so they always match even
             when TagChapterUID values do not line up with the Chapters UIDs.
        """
        if filepath:
            if filepath not in self._mkv_chapters:
                names = read_mkv_chapter_tags(filepath)
                self._mkv_chapters[filepath] = names
                # Count integer keys (UID-matched) vs string keys (title fallback)
                by_uid = sum(1 for k in names if isinstance(k, int))
                by_title = sum(1 for k in names if isinstance(k, str))
                log.info("MKV chapters loaded",
                         event="mkv.chapters.loaded",
                         by_uid=by_uid, by_title=by_title)
            cache = self._mkv_chapters.get(filepath, {})
            mkv_name = (fallback and cache.get(fallback)) or cache.get(chapter_num)
            if mkv_name:
                return mkv_name
        return fallback

    def _deactivate(self):
        self._active = False
        self._current_chapter = -1
        self._playing_file = None
        self._request = None
        self._start = None
        # Kodi calls this for an event of the player. Windows are changed in
        # tick() only, so that there is one order of drawing and removing.
        self._playback_over = True

    def _show_overlay(self, parsed):
        """Replace what is on screen by the notification for this chapter."""
        self._remove_overlay()
        self._waiting = parsed
        self._waiting_until = time.monotonic() + self._display_seconds()
        self._draw_waiting()

    def _draw_waiting(self):
        """Draw what waits, or leave it for the next tick.

        It waits while the video is not fullscreen: nobody would see it, and
        Kodi deletes the controls when it loads the window.
        """
        now = time.monotonic()
        if now >= self._waiting_until:
            self._waiting = None
            return
        if not self._is_fullscreen():
            return
        # Before the new one: when Kodi has loaded the window again, the new
        # controls get the numbers of the old ones, and removing the old ones
        # afterwards would delete controls that Kodi has already freed.
        self._remove_hidden()
        try:
            self._overlay = create_chapter_overlay(self._waiting, request=self._request)
            self._overlay_show_time = time.monotonic()
        except ControlsGone as e:
            log.debug("Skin reloaded while drawing, trying again",
                      event="overlay.retry", error=str(e))
            return
        except Exception as e:
            if (self._request is not None and self._request.look is not None
                    and looks_allowed(xbmcaddon.Addon())):
                log.warning("Look of the add-on cannot be drawn, using ours",
                            event="overlay.look", addon=self._request.addon, error=str(e))
                self._request = self._request._replace(look=None)
                return
            log.error("Failed to show overlay",
                      event="overlay.error", error=str(e))
        self._waiting = None

    def _remove_overlay(self):
        """Take what is on screen away at once, without an animation."""
        if self._leaving is not None:
            self._take_away(self._leaving)
        if self._overlay is not None:
            if not self._is_fullscreen():
                self._overlay.hide()
            self._take_away(self._overlay)
        self._leaving = self._overlay = None

    def _remove_hidden(self):
        hidden, self._hidden = self._hidden, []
        for drawing in hidden:
            drawing.remove()

    def _take_away(self, drawing: Notification):
        """Remove a drawing, or keep it for later while the video is not fullscreen.

        Kodi leaves the video before it reloads the skin, and crashes when it
        deletes the controls between the request to remove them and the removal.
        """
        if self._is_fullscreen():
            drawing.remove()
        else:
            self._hidden.append(drawing)

    @staticmethod
    def _is_fullscreen():
        return xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")

    def _handle_manual_trigger(self):
        """Read the trigger property; if fresh and unseen, call _on_manual_trigger.

        Idempotent: ignores duplicate or stale timestamps. Always clears the
        property after reading a non-empty value, so it never lingers.
        """
        win = xbmcgui.Window(10000)
        raw = win.getProperty(TRIGGER_PROPERTY)
        if not raw:
            return

        try:
            ts_ms = int(raw)
        except ValueError:
            log.debug("Manual trigger: garbage value",
                      event="manual.trigger.garbage", raw=raw)
            win.clearProperty(TRIGGER_PROPERTY)
            return

        if ts_ms == self._last_trigger_ts:
            return

        now_ms = int(time.time() * 1000)
        if now_ms - ts_ms > STALE_THRESHOLD_MS:
            log.debug("Manual trigger: stale",
                      event="manual.trigger.stale",
                      age_ms=(now_ms - ts_ms))
            self._last_trigger_ts = ts_ms
            win.clearProperty(TRIGGER_PROPERTY)
            return

        log.debug("Manual trigger: received",
                  event="manual.trigger.received", ts_ms=ts_ms)
        self._last_trigger_ts = ts_ms
        win.clearProperty(TRIGGER_PROPERTY)
        self._on_manual_trigger()

    def _on_manual_trigger(self):
        """Show a fresh overlay on every press.

        Always removes any existing overlay (instantly, no animation) and
        shows a fresh one. This guarantees visible feedback on every press:
        the user sees the overlay re-appear with its open animation, so they
        always know their input was received.

        Why not just refresh the timer? Refresh leaves the existing overlay
        on screen unchanged, which the user perceives as "nothing happened".
        Why not toggle? Toggle dismisses on the second press, which feels
        like the button is broken when the user expected to see the overlay.

        Bypasses the monitored-path filter so the user can summon chapter
        info on any media that has chapters.
        """
        chapter_info = get_current_chapter()
        if chapter_info is None:
            log.debug("Manual trigger: no chapter info available",
                      event="manual.noinfo")
            return

        filepath = xbmc.getInfoLabel("Player.FilenameAndPath") or self._playing_file or None
        parsed = self._parse(chapter_info, filepath)
        log.debug("Manual trigger: resolved name",
                  event="manual.resolved",
                  name=parsed["raw"], artist=parsed["artist"])
        log.info("Manual trigger: showing overlay",
                 event="manual.show",
                 chapter=chapter_info["chapter"])
        self._show_overlay(parsed)
        # Sync _current_chapter so Auto-mode (in Both) does not immediately
        # re-show the same chapter on the next tick.
        self._current_chapter = chapter_info["chapter"]


class ChapterMonitor(xbmc.Monitor):
    """Monitor subclass that forwards onSettingsChanged to the player."""

    def __init__(self, player):
        super().__init__()
        self._player = player

    def onSettingsChanged(self):
        log.debug("Settings changed", event="settings.changed")
        self._player.reload_settings()
