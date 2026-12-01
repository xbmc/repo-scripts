# -*- coding: utf-8 -*-
"""
  Copyright (C) 2017-2020 enen92
  Copyright (C) 2026-2026 guss77
  This file is part of kaster

  SPDX-License-Identifier: GPL-2.0-or-later
  See LICENSE for more information.
"""
import xbmc
import os
import json
import time
import requests
import re
from urllib.parse import urlsplit
import xbmcgui
import xbmcaddon
import xbmcvfs
from . import kodiutils
from random import randint, shuffle
from .screensaverutils import ScreenSaverUtils

PATH = xbmcaddon.Addon().getAddonInfo("path")

IMAGE_FILE = os.path.join(PATH, "resources", "images", "chromecast.json")
CHROMECAST_AMBIENT_URL = "https://raw.githubusercontent.com/guss77/chromecast-ambient-scapper/refs/heads/main/chromecast.json"

# Setting holding user-supplied online image lists (a Kodi list[string] of
# URLs); each list is merged into the image list.
ADDITIONAL_LISTS_SETTING = "additional-image-lists"

# Online photo sources selected in settings; Unsplash is opt-in.
GOOGLE_PHOTOS_SETTING = "online-google-photos"
CHROMECAST_AMBIENT_SETTING = "online-chromecast-ambient"
UNSPLASH_SETTING = "online-unsplash"
UNSPLASH_API_KEY_SETTING = "unsplash-api-key"

# Unsplash public API: random landscape photos, fetched only when enabled.
UNSPLASH_API_URL = "https://api.unsplash.com/photos/random"
UNSPLASH_PHOTOS_PER_REQUEST = 30
UNSPLASH_IMAGE_WIDTH = 1920

# Stop probing online images after repeated network failures, so an unreachable
# network cannot stall the slideshow once per picture.
ONLINE_CHECK_MAX_FAILURES = 10

# How long online images stay disabled before the loop gives them another
# chance: the network may have recovered without a Kodi restart.
ONLINE_DISABLE_RECHECK_INTERVAL = 15 * 60

# How long the "no photo sources" message stays up between attempts to load
# images, so a transient failure can recover without restarting the screensaver.
NO_IMAGES_RETRY_INTERVAL = 60


class Kaster(xbmcgui.WindowXMLDialog):

    class ExitMonitor(xbmc.Monitor):

        def __init__(self, exit_callback):
            self.exit_callback = exit_callback

        def onScreensaverDeactivated(self):
            try:
                self.exit_callback()
            except AttributeError:
                xbmc.log(
                    msg="exit_callback method not yet available",
                    level=xbmc.LOGWARNING
                )


    def __init__(self, *args, **kwargs):
        self.exit_monitor = None
        self.images = []
        self.online_check_failures = 0
        self.online_checks_disabled = False
        self.online_disabled_at = 0.0
        self.no_sources_shown = False
        self.set_property()
        self.utils = ScreenSaverUtils()

    def onInit(self):
        self._isactive = True
        # Register screensaver deactivate callback function
        self.exit_monitor = self.ExitMonitor(self.exit)
        # Init controls
        self.backgroud = self.getControl(32500)
        self.metadata_line2 = self.getControl(32503)
        self.metadata_line3 = self.getControl(32504)
        self.no_sources_label = self.getControl(32505)

        # Start the image display loop; it loads images on its first pass.
        if self.exit_monitor:
            while self._isactive and not self.exit_monitor.abortRequested():
                # Online images were disabled earlier; give them another
                # chance after the interval, so a network blip does not need a
                # Kodi restart to recover.
                if (self.online_checks_disabled and
                        time.time() - self.online_disabled_at >=
                        ONLINE_DISABLE_RECHECK_INTERVAL):
                    self.online_checks_disabled = False
                    self.get_images()
                if not self.images:  # on start, or if sources were exhausted
                    self.get_images()
                    if not self.images:  # all sources either failed or are disabled
                        self._show_no_sources()
                        self._wait(NO_IMAGES_RETRY_INTERVAL)
                        if (not self._isactive or
                                self.exit_monitor.abortRequested()):
                            break
                        continue

                self._hide_no_sources()
                rand_index = randint(0, len(self.images) - 1)

                # if it is an online image....
                if "private" not in self.images[rand_index]:
                    if self.online_check_failures < ONLINE_CHECK_MAX_FAILURES:
                        image_url = self.images[rand_index]["url"]
                        failure = None
                        try:
                            # Follow redirects (some image URLs 302 to the
                            # actual image); without this the check reports the
                            # redirect status itself.
                            req = requests.head(
                                url=image_url, timeout=10, allow_redirects=True)
                        except requests.exceptions.RequestException as error:
                            req = None
                            failure = "%s: %s" % (type(error).__name__, error)
                        if req is not None and req.status_code == 429:
                            # Too many requests, not a broken picture: the
                            # server is reachable and only asks us to slow
                            # down. Back off, keep the picture for a later
                            # attempt and do not count this as a failure.
                            self.online_check_failures = 0
                            self.exit_monitor.waitForAbort(5)
                            continue
                        if req is None or req.status_code != 200:
                            # Drop an unreachable or broken picture instead of
                            # retrying it forever, which would prevent the list
                            # from draining and the local pictures from loading.
                            del self.images[rand_index]
                            self.online_check_failures += 1
                            if failure is None:
                                failure = "HTTP %s" % req.status_code
                            remaining = (ONLINE_CHECK_MAX_FAILURES -
                                         self.online_check_failures)
                            if remaining:
                                kodiutils.log(
                                    "online image check failed for %s (%s); "
                                    "%d strike(s) left" % (image_url, failure,
                                                           remaining),
                                    xbmc.LOGDEBUG)
                            else:
                                kodiutils.log(
                                    "online image check failed for %s (%s); "
                                    "disabling online images"
                                    % (image_url, failure),
                                    xbmc.LOGDEBUG)
                            if self.online_check_failures >= ONLINE_CHECK_MAX_FAILURES:
                                # The network looks unreachable. Stop using
                                # online pictures for now; the loop re-enables
                                # them after ONLINE_DISABLE_RECHECK_INTERVAL.
                                self.online_checks_disabled = True
                                self.online_disabled_at = time.time()
                                self.images = [image for image in self.images
                                               if "private" in image]
                            continue
                        self.online_check_failures = 0

                    # photo metadata
                    if "location" in list(self.images[rand_index].keys()) and "photographer" in list(self.images[rand_index].keys()):
                        self.metadata_line2.setLabel(self.images[rand_index]["location"])
                        self.metadata_line3.setLabel("%s %s" % (kodiutils.get_string(32001),
                                                                self.utils.remove_unknown_author(self.images[rand_index]["photographer"])))
                    elif "location" in list(self.images[rand_index].keys()) and "photographer" not in list(self.images[rand_index].keys()):
                        self.metadata_line2.setLabel(self.images[rand_index]["location"])
                        self.metadata_line3.setLabel("")
                    elif "location" not in list(self.images[rand_index].keys()) and "photographer" in list(self.images[rand_index].keys()):
                        self.metadata_line2.setLabel("%s %s" % (kodiutils.get_string(32001),
                                                                self.utils.remove_unknown_author(self.images[rand_index]["photographer"])))
                        self.metadata_line3.setLabel("")
                    else:
                        self.metadata_line2.setLabel("")
                        self.metadata_line3.setLabel("")
                else:
                    # Logic for user owned photos - custom information and
                    # photographer credits read from the image metadata
                    self.set_user_picture_info(self.images[rand_index])
                # Insert photo
                self.backgroud.setImage(self.images[rand_index]["url"])
                # Pop image and wait
                del self.images[rand_index]
                # Sleep for the configured time; deactivation interrupts the
                # wait promptly.
                self._wait(kodiutils.get_setting_as_int("wait-time-before-changing-image"))
                if not self._isactive or self.exit_monitor.abortRequested():
                    break

    def set_user_picture_info(self, image):
        """Show a local photo's caption and photographer on the info lines."""
        line1 = image.get("line1", "")
        line2 = image.get("line2", "")
        if "photographer" in image:
            photo_by = "%s %s" % (kodiutils.get_string(32001),
                                  image["photographer"])
            # Use the same layout as the online photos: the credit moves to
            # line two when line one already holds a caption.
            if line1:
                line2 = photo_by
            else:
                line1 = photo_by
        self.metadata_line2.setLabel(line1)
        self.metadata_line3.setLabel(line2)

    def _show_no_sources(self):
        """Show the 'no photo sources configured' message over a black screen."""
        if self.no_sources_shown:
            return
        self.no_sources_label.setLabel(kodiutils.get_string(32029))
        self.setProperty("no-photo-sources", "true")
        self.no_sources_shown = True

    def _hide_no_sources(self):
        """Restore the normal slideshow once images are available again."""
        if not self.no_sources_shown:
            return
        self.clearProperty("no-photo-sources")
        self.no_sources_shown = False

    def _wait(self, seconds):
        """Wait in one-second slices so deactivation is handled promptly.

        The monitor's abort event only signals a script abort, not screensaver
        deactivation, so a single long waitForAbort() could delay the exit.
        """
        end = time.time() + seconds
        while self._isactive and not self.exit_monitor.abortRequested():
            left = end - time.time()
            if left <= 0:
                break
            self.exit_monitor.waitForAbort(min(left, 1))

    def get_images(self, override=False):
        self.online_check_failures = 0
        self.images = []
        mode = kodiutils.get_setting_as_int("screensaver-mode")
        if not self.online_checks_disabled and (mode == 0 or mode == 2 or override):
            self._merge_online_images()
        # Check if we have images to append
        if mode == 1 or (mode == 2 and not override):
            if kodiutils.get_setting("my-pictures-folder") and xbmcvfs.exists(kodiutils.translate_path(kodiutils.get_setting("my-pictures-folder"))):
                for image in self.utils.get_own_pictures(kodiutils.get_setting("my-pictures-folder")):
                    self.images.append(image)
            else:
                if not override:  # do not go into recursion loop
                    return self.get_images(override=True)
        shuffle(self.images)
        return

    def _merge_online_images(self):
        """Merge the enabled online photo sources into the image list."""
        if kodiutils.get_setting_as_bool(GOOGLE_PHOTOS_SETTING):
            self._load_bundled_images()
        if kodiutils.get_setting_as_bool(CHROMECAST_AMBIENT_SETTING):
            self._merge_ambient_images()
        if kodiutils.get_setting_as_bool(UNSPLASH_SETTING):
            self._merge_unsplash_images()
        self._merge_additional_images()

    def _load_bundled_images(self):
        """Load the bundled Google Photos image list."""
        try:
            with open(IMAGE_FILE, "r") as f:
                images = f.read()
        except:
            with open(IMAGE_FILE, "r", encoding="utf-8") as f:
                images = f.read()
        self.images.extend(json.loads(images))

    def _merge_ambient_images(self):
        """Merge the Chromecast Ambient Home Page image list (scrapped by guss77)
        into the list loaded from disk.
        """
        self._load_online_image_list(CHROMECAST_AMBIENT_URL)

    def _merge_additional_images(self):
        """Merge the user's custom online image lists into the image list.

        The URLs come from the `additional-image-lists` setting (as many as
        the user wants). Each list URL that returns a valid JSON array has its
        entries with a "url" that is not already in the list appended to it.
        A list that cannot be correctly loaded is skipped, as well as any
        invalid or duplicate list entries.
        """
        for url in self._additional_image_list_urls():
            self._load_online_image_list(url)

    def _load_online_image_list(self, url):
        """Load a kaster compatible image list from an online source."""
        existing = {e.get("url") for e in self.images if isinstance(e, dict)}
        try:
            response = requests.get(url, timeout=10)
        except requests.exceptions.RequestException as error:
            kodiutils.log("Failed to load online image list %s (%s: %s)"
                % (url, type(error).__name__, error), xbmc.LOGWARNING)
            return
        if response.status_code != 200:
            kodiutils.log("Failed to load online image list %s (bad response: %d %s)"
                % (url, response.status_code, response.reason), xbmc.LOGWARNING)
            return
        try:
            entries = response.json()
        except ValueError:
            kodiutils.log("Failed to load online image list %s (invalid JSON)"
                % (url), xbmc.LOGWARNING)
            return
        if not isinstance(entries, list):
            kodiutils.log("Failed to load online image list %s (not a JSON array)"
                % (url), xbmc.LOGWARNING)
            return
        for entry in entries:
            if not (isinstance(entry, dict) and entry.get("url") and _is_http_url(entry.get("url"))):
                kodiutils.log("Failed to load image from %s (missing or invalid URL: %s)"
                    % (url, entry), xbmc.LOGDEBUG)
                continue
            if entry["url"] not in existing:
                self.images.append(entry)
                existing.add(entry["url"])

    def _merge_unsplash_images(self):
        """Merge random landscape photos from Unsplash, if a key is configured.
        """
        api_key = kodiutils.get_setting(UNSPLASH_API_KEY_SETTING)
        if not api_key:
            kodiutils.log("Unsplash is enabled but no API key is configured",
                          xbmc.LOGDEBUG)
            return
        try:
            response = requests.get(
                UNSPLASH_API_URL,
                params={
                    "count": UNSPLASH_PHOTOS_PER_REQUEST,
                    "orientation": "landscape",
                },
                headers={
                    "Accept-Version": "v1",
                    "Authorization": "Client-ID %s" % api_key,
                },
                timeout=10)
        except requests.exceptions.RequestException as error:
            kodiutils.log("Failed to load Unsplash images (%s: %s)"
                % (type(error).__name__, error), xbmc.LOGWARNING)
            return
        if response.status_code != 200:
            kodiutils.log("Failed to load Unsplash images (bad response: %d %s)"
                % (response.status_code, response.reason), xbmc.LOGWARNING)
            return
        try:
            entries = response.json()
        except ValueError:
            kodiutils.log("Failed to load Unsplash images (invalid JSON)",
                          xbmc.LOGWARNING)
            return
        if not isinstance(entries, list):
            entries = [entries]
        existing = {e.get("url") for e in self.images if isinstance(e, dict)}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            urls = entry.get("urls")
            user = entry.get("user")
            if not isinstance(urls, dict) or not isinstance(user, dict):
                continue
            url = urls.get("raw")
            if not url or not _is_http_url(url):
                continue
            # Keep the ixid parameter and ask Unsplash's CDN for a TV-sized
            # version of the photo instead of the full-resolution original.
            separator = "&" if "?" in url else "?"
            url = "%s%sw=%d&q=85&fm=jpg" % (url, separator,
                                            UNSPLASH_IMAGE_WIDTH)
            if url in existing:
                continue
            image = {
                "url": url,
                "photographer": "%s on Unsplash" % (user.get("name") or
                                                    "Unknown"),
            }
            location = entry.get("location")
            if isinstance(location, dict) and location.get("name"):
                image["location"] = location["name"]
            self.images.append(image)
            existing.add(url)

    def _additional_image_list_urls(self):
        """URLs of additional online image lists from settings."""
        try:
            return _parse_url_list(kodiutils.ADDON.getSetting(ADDITIONAL_LISTS_SETTING))
        except Exception:
            return []

    def set_property(self):
        # Kodi does not yet allow scripts to ship font definitions
        skin = xbmc.getSkinDir()
        if "estuary" in skin:
            self.setProperty("clockfont", "fontclock")
        elif "zephyr" in skin:
            self.setProperty("clockfont", "fontzephyr")
        elif "eminence" in skin:
            self.setProperty("clockfont", "fonteminence")
        elif "aura" in skin:
            self.setProperty("clockfont", "fontaura")
        elif "box" in skin:
            self.setProperty("clockfont", "box")
        else:
            self.setProperty("clockfont", "fontmainmenu")
        # Set skin properties as settings
        for setting in ["hide-clock-info", "hide-kodi-logo", "hide-weather-info", "hide-pic-info", "hide-overlay", "show-blackbackground"]:
            self.setProperty(setting, kodiutils.get_setting(setting))
        # Set animations
        if kodiutils.get_setting_as_int("animation") == 1:
            self.setProperty("animation","panzoom")
        return


    def exit(self):
        self._isactive = False
        # Delete the monitor from memory so we can gracefully remove
        # the screensaver window from memory too
        if self.exit_monitor:
            del self.exit_monitor
        # Finally call close so doModal returns
        self.close()


def _parse_url_list(raw):
    """Split a list-of-strings setting value into individual URLs.

    The resulting list would have schema-less URLs normalized to https://,
    duplicates removed and obviously bad URLs stripped.
    """
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):  # shouldn't be a thing, but whatevs
        items = [str(v).strip() for v in raw]
    elif isinstance(raw, str):
        items = [item for item in re.split(r'\s*\|\s*', raw.strip()) if item]
    else:
        return []
    return list(dict.fromkeys(
        url
        for item in items
        if item
        and _is_http_url(
            # Add https:// to entries that don't already start with http(s)://
            url := item if re.match(r"^https?://", item, re.IGNORECASE) else f"https://{item}"
        )
    ))

def _is_http_url(url):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return False
    try:
        parsed = urlsplit(url)
        parsed.port  # raises ValueError on a malformed or out-of-range port
        host = parsed.hostname
    except ValueError:
        return False
    return parsed.scheme.lower() in ("http", "https") and bool(host)
