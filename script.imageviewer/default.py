import hashlib
import os
import sys
import threading
import time
import re
import xbmc
import xbmcgui
import xbmcaddon
import xbmcvfs


ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_PATH = ADDON.getAddonInfo("path")
WINDOW_XML = "script.imageviewer.xml"
FALLBACK_TARGET_SIZE = (3840, 2160)
MAX_CACHE_BYTES = 512 * 1024 * 1024
CACHE_VERSION = "v5"
PRUNE_INTERVAL_WRITES = 8
STALE_TMP_SECONDS = 3600
SLIDESHOW_SECONDS = 10.0

if ADDON_PATH not in sys.path:
    sys.path.insert(0, ADDON_PATH)

import fits
import imageproc


FITS_EXTENSIONS = {".fit", ".fts", ".fits"}
PILLOW_MANAGED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
SUPPORTED_EXTENSIONS = FITS_EXTENSIONS | PILLOW_MANAGED_EXTENSIONS | {".gif"}

ACTION_LEFT = getattr(xbmcgui, "ACTION_MOVE_LEFT", 1)
ACTION_RIGHT = getattr(xbmcgui, "ACTION_MOVE_RIGHT", 2)
ACTION_PREV_PICTURE = getattr(xbmcgui, "ACTION_PREV_PICTURE", 29)
ACTION_NEXT_PICTURE = getattr(xbmcgui, "ACTION_NEXT_PICTURE", 28)
ACTION_PREVIOUS_MENU = getattr(xbmcgui, "ACTION_PREVIOUS_MENU", 10)
ACTION_NAV_BACK = getattr(xbmcgui, "ACTION_NAV_BACK", 92)
ACTION_BACKSPACE = getattr(xbmcgui, "ACTION_BACKSPACE", 110)

_CACHE_LOCK = threading.Lock()
_WRITES_SINCE_PRUNE = 0
_CANCEL_ERRORS = (imageproc.CancelledError, fits.CancelledError)


def log(message, level=xbmc.LOGINFO):
    message = re.sub(r"://[^/]*@", "://***@", message)
    xbmc.log("%s: %s" % (ADDON_ID, message), level)


def inhibit_screensaver():
    try:
        xbmc.executebuiltin("InhibitScreensaver(true)")
        return True
    except Exception as exc:
        log("Unable to inhibit screensaver: %s" % exc, xbmc.LOGWARNING)
        return False


def release_screensaver():
    try:
        xbmc.executebuiltin("InhibitScreensaver(false)")
    except Exception:
        pass


def is_fits(path):
    return os.path.splitext(path)[1].lower() in FITS_EXTENSIONS


def translate_path(path):
    try:
        return xbmcvfs.translatePath(path)
    except AttributeError:
        pass
    try:
        return xbmcvfs.translatePath(path)
    except AttributeError:
        pass
    if path.startswith("special://profile"):
        suffix = path[len("special://profile"):]
        for base in [
            "/data/user/0/org.xbmc.kodi/files/.kodi",
            "/data/data/org.xbmc.kodi/files/.kodi",
            "/storage/emulated/0/Android/data/org.xbmc.kodi/files/.kodi",
        ]:
            candidate = base + suffix
            try:
                os.makedirs(os.path.dirname(candidate), exist_ok=True)
                return candidate
            except Exception:
                continue
        return "/data/data/org.xbmc.kodi/files/.kodi" + suffix
    return path.replace("special://", "")


def ensure_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        try:
            xbmcvfs.mkdir(path)
        except Exception:
            pass


def profile_subdir(name):
    directory = translate_path(ADDON.getAddonInfo("profile").rstrip("/") + "/" + name)
    ensure_dir(directory)
    return directory


def fits_cache_directory():
    return profile_subdir("fit_cache")


def image_cache_directory():
    return profile_subdir("image_cache")


def temp_directory():
    return profile_subdir("tmp")


def detect_target_size():
    """Return Kodi's active display/GUI bounding box (width, height) with no 4K cap."""
    try:
        w = int(xbmc.getInfoLabel("System.ScreenWidth") or 0)
        h = int(xbmc.getInfoLabel("System.ScreenHeight") or 0)
        if w > 0 and h > 0:
            return max(720, w), max(480, h)
    except Exception:
        pass
    return FALLBACK_TARGET_SIZE


def detect_max_dimension():
    return max(detect_target_size())


def file_stat_signature(path):
    """Return (size, mtime) using xbmcvfs.Stat methods (or os.stat locally)."""
    if os.path.isfile(path):
        try:
            st = os.stat(path)
            return st.st_size, int(st.st_mtime)
        except OSError:
            pass
    try:
        st = xbmcvfs.stat(path)
        size = st.st_size() if callable(getattr(st, "st_size", None)) else getattr(st, "st_size", "")
        mtime = st.st_mtime() if callable(getattr(st, "st_mtime", None)) else getattr(st, "st_mtime", "")
        return size, mtime
    except Exception:
        return "", ""


def _target_key(target_size):
    if isinstance(target_size, (tuple, list)):
        return "%dx%d" % (int(target_size[0]), int(target_size[1]))
    dim = int(target_size)
    return "%dx%d" % (dim, dim)


def cache_digest(path, target_size):
    size, mtime = file_stat_signature(path)
    key = "%s|%s|%s|%s|%s" % (CACHE_VERSION, path, size, mtime, _target_key(target_size))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _find_cached_file(cache_dir, digest, exts=(".jpg", ".png")):
    base = os.path.join(cache_dir, digest)
    for candidate_ext in exts:
        candidate = base + candidate_ext
        if os.path.exists(candidate):
            return candidate
    return None


def find_existing_cache(path, target_size, digest=None):
    """Return an existing cached file path on disk without opening the source."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".gif":
        return path
    if ext in FITS_EXTENSIONS:
        d = digest if digest is not None else cache_digest(path, target_size)
        return _find_cached_file(fits_cache_directory(), d, (".jpg", ".png"))
    if ext == ".png" or (ext in PILLOW_MANAGED_EXTENSIONS and imageproc.has_pillow()):
        d = digest if digest is not None else cache_digest(path, target_size)
        return _find_cached_file(image_cache_directory(), d, (".jpg", ".png"))
    return path


def cleanup_temp_dir(max_age_seconds=STALE_TMP_SECONDS):
    tmp_dir = temp_directory()
    now = time.time()
    try:
        for name in os.listdir(tmp_dir):
            full_path = os.path.join(tmp_dir, name)
            try:
                if os.path.isfile(full_path) and (now - os.path.getmtime(full_path)) > max_age_seconds:
                    os.remove(full_path)
            except OSError:
                pass
    except OSError:
        pass


def clear_caches():
    """Remove all cached FITS renders, prepared images, and temporary files."""
    removed_count = 0
    freed_bytes = 0
    for directory in (fits_cache_directory(), image_cache_directory(), temp_directory()):
        try:
            for name in os.listdir(directory):
                full_path = os.path.join(directory, name)
                if not os.path.isfile(full_path):
                    continue
                try:
                    size = os.path.getsize(full_path)
                    os.remove(full_path)
                    removed_count += 1
                    freed_bytes += size
                except OSError as exc:
                    log("Unable to remove cache file %s: %s" % (full_path, exc), xbmc.LOGWARNING)
        except OSError:
            continue
    return removed_count, freed_bytes


def handle_clear_cache():
    dialog = xbmcgui.Dialog()
    if not dialog.yesno("Image Viewer", "Clear all cached images and temporary files?"):
        return
    removed_count, freed_bytes = clear_caches()
    if removed_count == 0:
        log("Cache clear requested: cache was already empty")
        dialog.notification("Image Viewer", "Cache is already empty.", xbmcgui.NOTIFICATION_INFO, 3000)
        return
    freed_mb = freed_bytes / (1024.0 * 1024.0)
    message = "Cleared %d cached file(s) (%.1f MB)." % (removed_count, freed_mb)
    log(message)
    dialog.notification("Image Viewer", message, xbmcgui.NOTIFICATION_INFO, 4000)


def prune_caches(max_bytes=MAX_CACHE_BYTES):
    entries = []
    total_bytes = 0
    now = time.time()
    for cache_dir in (fits_cache_directory(), image_cache_directory()):
        try:
            for name in os.listdir(cache_dir):
                full_path = os.path.join(cache_dir, name)
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue
                if not os.path.isfile(full_path):
                    continue
                if name.endswith(".tmp"):
                    if (now - st.st_mtime) > STALE_TMP_SECONDS:
                        try:
                            os.remove(full_path)
                        except OSError:
                            pass
                    continue
                entries.append((st.st_mtime, st.st_size, full_path))
                total_bytes += st.st_size
        except OSError:
            continue

    if total_bytes <= max_bytes:
        return

    entries.sort(key=lambda item: item[0])
    for _, size, full_path in entries:
        if total_bytes <= max_bytes:
            break
        try:
            os.remove(full_path)
            total_bytes -= size
        except OSError:
            pass


def _note_cache_write():
    global _WRITES_SINCE_PRUNE
    should_prune = False
    with _CACHE_LOCK:
        _WRITES_SINCE_PRUNE += 1
        if _WRITES_SINCE_PRUNE >= PRUNE_INTERVAL_WRITES:
            _WRITES_SINCE_PRUNE = 0
            should_prune = True
    if should_prune:
        prune_caches()


def _safe_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def cached_fits_png(
    fits_path,
    max_dimension=FALLBACK_TARGET_SIZE,
    cancel_event=None,
    progress_callback=None,
    digest=None,
):
    cache_dir = fits_cache_directory()
    d = digest if digest is not None else cache_digest(fits_path, max_dimension)
    existing = _find_cached_file(cache_dir, d, (".jpg", ".png"))
    if existing is not None:
        return existing

    # Prefer JPEG when Pillow is available (5-15x smaller & faster for noisy astro renders).
    use_jpeg = imageproc.has_pillow()
    output_ext = ".jpg" if use_jpeg else ".png"
    output_format = "jpeg" if use_jpeg else "png"
    cached_path = os.path.join(cache_dir, d + output_ext)
    temp_path = cached_path + ".tmp"
    try:
        fits.render_fits(
            fits_path,
            temp_path,
            max_dimension=max_dimension,
            temp_dir=temp_directory(),
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            output_format=output_format,
        )
        os.replace(temp_path, cached_path)
        _note_cache_write()
        return cached_path
    except Exception:
        _safe_remove(temp_path)
        raise


def prepared_image_path(
    path,
    max_dimension=FALLBACK_TARGET_SIZE,
    cancel_event=None,
    progress_callback=None,
    digest=None,
):
    ext = os.path.splitext(path)[1].lower()
    is_png = ext == ".png"
    d = digest if digest is not None else cache_digest(path, max_dimension)
    cache_dir = image_cache_directory()
    existing = _find_cached_file(cache_dir, d, (".jpg", ".png"))
    if existing is not None:
        return existing

    base = os.path.join(cache_dir, d)
    tmp_dir = temp_directory()

    if imageproc.has_pillow():
        try:
            result = imageproc.prepare_with_pillow(
                path,
                base,
                max_dimension=max_dimension,
                temp_dir=tmp_dir,
                is_png=is_png,
                cancel_event=cancel_event,
                progress_callback=progress_callback,
            )
            if result is None:
                return path
            _note_cache_write()
            return result
        except _CANCEL_ERRORS:
            raise
        except Exception as exc:
            log("Pillow failed for %s: %s" % (path, exc), xbmc.LOGWARNING)
            if not is_png:
                return path

    if not is_png:
        return path

    # Pure-Python PNG fallback.
    info = imageproc.png_info(path)
    if info is None or info["interlace"] != 0:
        return path

    box = imageproc.normalize_target_box(max_dimension)
    within_bounds = box is None or (info["width"] <= box[0] and info["height"] <= box[1])
    if (
        info["bit_depth"] == 8
        and info["color_type"] in (0, 2, 6)
        and within_bounds
    ):
        return path

    cached_path = base + ".png"
    temp_path = cached_path + ".tmp"
    log(
        "Preparing %s (%dx%d, %d-bit)"
        % (path, info["width"], info["height"], info["bit_depth"])
    )
    try:
        imageproc.prepare_png(
            path,
            temp_path,
            max_dimension=max_dimension,
            info=info,
            temp_dir=tmp_dir,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
        os.replace(temp_path, cached_path)
        _note_cache_write()
        return cached_path
    except _CANCEL_ERRORS:
        _safe_remove(temp_path)
        raise
    except Exception as exc:
        log("Unable to prepare %s: %s" % (path, exc), xbmc.LOGWARNING)
        _safe_remove(temp_path)
        return path


def display_path_for(
    path,
    max_dimension=FALLBACK_TARGET_SIZE,
    cancel_event=None,
    progress_callback=None,
    digest=None,
):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".gif":
        return path
    if ext in FITS_EXTENSIONS:
        return cached_fits_png(
            path,
            max_dimension=max_dimension,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            digest=digest,
        )
    if ext == ".png" or (ext in PILLOW_MANAGED_EXTENSIONS and imageproc.has_pillow()):
        return prepared_image_path(
            path,
            max_dimension=max_dimension,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
            digest=digest,
        )
    return path


def join_path(base, name):
    return base.rstrip("/") + "/" + name


def is_valid_utf8(name):
    try:
        name.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def image_filename(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def is_directory(path):
    return xbmcvfs.exists(path.rstrip("/") + "/")


def list_images(folder):
    images = []
    seen = set()
    monitor = xbmc.Monitor()
    progress = xbmcgui.DialogProgress()
    progress.create("Image Viewer", "Searching for images...")

    def stopped():
        return monitor.abortRequested() or progress.iscanceled()

    def walk(path):
        if stopped():
            return
        if os.path.isdir(path):
            real = os.path.realpath(path)
            if real in seen:
                return
            seen.add(real)
        try:
            dirs, files = xbmcvfs.listdir(path)
        except Exception as exc:
            log("Unable to list %s: %s" % (path, exc), xbmc.LOGWARNING)
            return

        for name in files:
            if not is_valid_utf8(name):
                continue
            if os.path.splitext(name)[1].lower() in SUPPORTED_EXTENSIONS:
                images.append(join_path(path, name))

        for name in dirs:
            if not is_valid_utf8(name):
                continue
            walk(join_path(path, name))

    try:
        walk(folder)
        if stopped():
            return None
    finally:
        progress.close()
    images.sort(key=lambda path: path.lower())
    return images


def choose_source():
    options = ["Choose a folder", "Choose an image"]
    choice = xbmcgui.Dialog().select("Image Viewer", options)
    if choice == -1:
        return None

    if choice == 0:
        return xbmcgui.Dialog().browse(
            0, "Choose a folder of images", "", "", False, False
        )

    return xbmcgui.Dialog().browse(
        1,
        "Choose an image",
        "",
        ".jpg|.jpeg|.png|.gif|.webp|.bmp|.tif|.tiff|.fit|.fts|.fits",
        False,
        False,
    )


CURRENT_IMAGES = []


class _AbortEvent(object):
    """Wraps a threading.Event so Kodi's abortRequested() cancels work too."""

    def __init__(self, event, monitor):
        self._event = event
        self._monitor = monitor

    def is_set(self):
        return self._event.is_set() or self._monitor.abortRequested()

    def set(self):
        self._event.set()


class ImageWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs):
        self.images = CURRENT_IMAGES
        self.index = 0
        self.target_size = FALLBACK_TARGET_SIZE
        self.image_control = None
        self.label_control = None

        self._monitor = xbmc.Monitor()
        self._lock = threading.Condition()
        self._stop = False
        self._generation = 0
        self._requested = None
        self._prefetch = None
        self._active_cancel = None
        self._active_is_prefetch = False
        self._nav_direction = 1
        self._resolved_cache = {}
        self._slideshow_reset = threading.Event()
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._slideshow = threading.Thread(target=self._slideshow_loop, daemon=True)

    def _slideshow_loop(self):
        while not self._monitor.abortRequested():
            with self._lock:
                if self._stop:
                    break
            deadline = time.monotonic() + SLIDESHOW_SECONDS
            reset = False
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if self._slideshow_reset.wait(min(remaining, 1.0)):
                    self._slideshow_reset.clear()
                    with self._lock:
                        if self._stop:
                            return
                    reset = True
                    break
                with self._lock:
                    if self._stop:
                        return
                if self._monitor.abortRequested():
                    return
            if reset:
                continue
            with self._lock:
                if self._stop:
                    break
            if self._monitor.abortRequested():
                break
            if len(self.images) <= 1:
                continue
            with self._lock:
                if self._requested is not None or (
                    self._active_cancel is not None and not self._active_is_prefetch
                ):
                    continue
            try:
                self.show_next()
            except Exception:
                pass

    def onInit(self):
        self.image_control = self.getControl(1)
        self.label_control = self.getControl(2)
        self.target_size = detect_target_size()
        res_label = xbmc.getInfoLabel("System.ScreenResolution") or "unknown"
        log(
            "Display target size: %dx%d (ScreenResolution: %s, Pillow: %s, NumPy: %s)"
            % (
                self.target_size[0],
                self.target_size[1],
                res_label,
                "yes" if imageproc.has_pillow() else "no",
                "yes" if getattr(fits, "np", None) is not None else "no",
            )
        )
        if not self._worker.is_alive():
            self._worker.start()
        if not self._slideshow.is_alive():
            self._slideshow.start()
        self.show_image()

    def _set_image_control(self, path):
        try:
            self.image_control.setImage(path, False)
        except TypeError:
            self.image_control.setImage(path)

    def _set_label(self, filename, index, suffix=""):
        text = "%s  (%d/%d)%s" % (filename, index + 1, len(self.images), suffix)
        self.label_control.setLabel(text)

    def _apply_image(self, src_path, display_path, index):
        log("Displaying %s -> %s" % (src_path, display_path))
        self._set_image_control(display_path)
        filename = image_filename(src_path)
        self._set_label(filename, index)
        self._slideshow_reset.set()

    def _prefetch_target(self, current_index):
        if len(self.images) <= 1:
            return None
        next_index = (current_index + self._nav_direction) % len(self.images)
        next_path = self.images[next_index]
        cache_key = (next_path, self.target_size)
        with self._lock:
            if cache_key in self._resolved_cache:
                return None
        return (next_index, next_path, None)

    def _schedule_prefetch(self, current_index):
        target = self._prefetch_target(current_index)
        if target is None:
            return
        with self._lock:
            self._prefetch = target
            self._lock.notify()

    def _worker_loop(self):
        while True:
            with self._lock:
                while not self._stop and not self._monitor.abortRequested() and self._requested is None and self._prefetch is None:
                    self._lock.wait(timeout=1.0)
                if self._stop or self._monitor.abortRequested():
                    return

                if self._requested is not None:
                    task_kind = "request"
                    generation, index, path, digest = self._requested
                    self._requested = None
                else:
                    task_kind = "prefetch"
                    generation = None
                    index, path, digest = self._prefetch
                    self._prefetch = None

                cancel_event = _AbortEvent(threading.Event(), self._monitor)
                self._active_cancel = cancel_event
                self._active_is_prefetch = task_kind == "prefetch"
                target_size = self.target_size
                cache_key = (path, target_size)
                cached = self._resolved_cache.get(cache_key)
                if cached is not None and not os.path.exists(cached):
                    del self._resolved_cache[cache_key]
                    cached = None

            # Perform all I/O and decoding outside self._lock so navigation and
            # cancellation remain instant on the UI thread.
            filename = image_filename(path)
            display_path = cached
            failed = False

            def _progress(pct):
                with self._lock:
                    still_current = not self._stop and generation == self._generation
                if still_current:
                    try:
                        self._set_label(filename, index, "  -  Loading %d%%" % pct)
                    except Exception:
                        pass

            try:
                if display_path is None:
                    t0 = time.time()
                    log("Worker starting %s: %s" % (task_kind, path))
                    display_path = display_path_for(
                        path,
                        max_dimension=target_size,
                        cancel_event=cancel_event,
                        progress_callback=_progress if task_kind == "request" else None,
                        digest=digest,
                    )
                    log("Worker finished %s in %.2fs: %s -> %s" % (task_kind, time.time() - t0, path, display_path))
                    with self._lock:
                        self._resolved_cache[cache_key] = display_path
            except _CANCEL_ERRORS:
                log("Worker cancelled %s: %s" % (task_kind, path))
                continue
            except Exception as exc:
                failed = True
                log("Unable to display %s: %s" % (path, exc), xbmc.LOGERROR)
            finally:
                with self._lock:
                    if self._active_cancel is cancel_event:
                        self._active_cancel = None
                        self._active_is_prefetch = False

            if task_kind == "request":
                with self._lock:
                    still_current = not self._stop and generation == self._generation
                if still_current:
                    if failed or display_path is None:
                        self._set_label(filename, index, "  -  Unable to display")
                    else:
                        self._apply_image(path, display_path, index)
                        self._schedule_prefetch(index)

    def show_image(self):
        if not self.images:
            return False

        index = self.index
        path = self.images[index]
        target_size = self.target_size
        cache_key = (path, target_size)

        with self._lock:
            self._generation += 1
            generation = self._generation
            if self._active_cancel is not None:
                self._active_cancel.set()
            self._requested = None
            cached = self._resolved_cache.get(cache_key)
            if cached is not None and not os.path.exists(cached):
                del self._resolved_cache[cache_key]
                cached = None

        digest = None
        if cached is None:
            ext = os.path.splitext(path)[1].lower()
            if ext != ".gif" and (
                ext in FITS_EXTENSIONS
                or ext == ".png"
                or (ext in PILLOW_MANAGED_EXTENSIONS and imageproc.has_pillow())
            ):
                digest = cache_digest(path, target_size)
            cached = find_existing_cache(path, target_size, digest=digest)
            if cached is not None:
                with self._lock:
                    self._resolved_cache[cache_key] = cached

        if cached is not None and not os.path.exists(cached):
            with self._lock:
                self._resolved_cache.pop(cache_key, None)
            cached = None

        if cached is not None:
            self._apply_image(path, cached, index)
            self._schedule_prefetch(index)
            return True

        filename = image_filename(path)
        self._set_label(filename, index, "  -  Loading...")
        prefetch_target = self._prefetch_target(index)
        with self._lock:
            self._requested = (generation, index, path, digest)
            if prefetch_target is not None:
                self._prefetch = prefetch_target
            self._lock.notify()
        return True

    def request_stop(self):
        with self._lock:
            self._stop = True
            self._requested = None
            self._prefetch = None
            if self._active_cancel is not None:
                self._active_cancel.set()
            self._lock.notify_all()
        self._slideshow_reset.set()

    def stop_worker(self):
        self.request_stop()
        # Wait once during teardown (outside onAction) so the UI thread isn't
        # blocked twice. Kodi 21 still waits for live Python threads on exit.
        self._worker.join(timeout=10.0)
        self._slideshow.join(timeout=10.0)

    def show_next(self):
        if not self.images:
            return
        self._nav_direction = 1
        self._slideshow_reset.set()
        self.index = (self.index + 1) % len(self.images)
        self.show_image()

    def show_previous(self):
        if not self.images:
            return
        self._nav_direction = -1
        self._slideshow_reset.set()
        self.index = (self.index - 1) % len(self.images)
        self.show_image()

    def onAction(self, action):
        action_id = action.getId()

        if action_id in (ACTION_LEFT, ACTION_PREV_PICTURE):
            self.show_previous()
        elif action_id in (ACTION_RIGHT, ACTION_NEXT_PICTURE):
            self.show_next()
        elif action_id in (
            ACTION_PREVIOUS_MENU,
            ACTION_NAV_BACK,
            ACTION_BACKSPACE,
        ):
            self.request_stop()
            self.close()


def main():
    inhibited = inhibit_screensaver()
    try:
        source = choose_source()
        if not source:
            return

        if not is_valid_utf8(source):
            xbmcgui.Dialog().ok("Image Viewer", "The selected item name is not valid UTF-8.")
            return

        images = list_images(source) if is_directory(source) else [source]
        if images is None:
            return
        if not images:
            xbmcgui.Dialog().ok("Image Viewer", "No supported images were found.")
            return

        global CURRENT_IMAGES

        cleanup_temp_dir()
        log("Showing %d image(s) from %s" % (len(images), source))
        CURRENT_IMAGES = images
        window = ImageWindow(WINDOW_XML, ADDON_PATH, "Default", "1080p")
        try:
            window.doModal()
        finally:
            window.stop_worker()
            del window
    finally:
        if inhibited:
            release_screensaver()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].strip().lower() == "clear_cache":
        handle_clear_cache()
    else:
        main()
