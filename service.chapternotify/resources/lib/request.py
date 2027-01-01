# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""What another add-on asks for a video that it starts.

It writes one JSON object to a property of the Home window just before it
starts the video. It is outside input, so nothing in it may raise here: a
request without what is required is ignored, and a wrong value counts as absent.
"""
import json
import re
import time
from typing import Any, List, NamedTuple, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import log
from resources.lib.log import ADDON_ID
from resources.lib.look import Look, LookError, load_look

REQUEST_PROPERTY = "ChapterNotify.Request"
INTERFACE = 1

# A slow share can take long to open, and a box without a clock battery can
# jump in time, so it counts in both directions.
_FRESH_SECONDS = 180

POSITIONS = ("bottom_center", "bottom_left", "bottom_right", "top_center", "top_left", "top_right")
NAMES = ("artist_track", "as_written")
# The limits of the setting.
_SHORTEST, _LONGEST = 3, 15

_ADDON_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")

# A drive or a Windows network folder, which Kodi writes with backslashes.
_WINDOWS = re.compile(r"(?P<host>[a-z]:|[\\/]{2}[^\\/]*)(?P<path>.*)", re.IGNORECASE | re.DOTALL)
# The login ends at the last "@" before the first slash of the path.
_URL = re.compile(r"(?P<scheme>[^/:]+://)(?:[^/]*@)?(?P<host>[^/]*)(?P<path>.*)", re.DOTALL)


class Request(NamedTuple):
    """None stands for: the same as Chapter Notify."""
    addon: str
    start: Optional[float] = None
    automatic: Optional[bool] = None
    position: Optional[str] = None
    duration: Optional[float] = None
    show_label: Optional[bool] = None
    look: Optional[Look] = None
    names: Optional[str] = None


def looks_allowed(addon) -> bool:
    """Whether the user lets other add-ons bring their own look."""
    return addon.getSetting("allow_looks") == "true"


def claim(playing: str) -> Optional[Request]:
    """Take the request for the video that plays, if there is one.

    A fresh one for another video stays: a video that was already opening can
    start just before the one that was asked for.
    """
    home = xbmcgui.Window(10000)
    raw = home.getProperty(REQUEST_PROPERTY)
    if not raw:
        return None
    data: Any = None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as error:
        fault = "no valid JSON: %s" % error
    else:
        fault = _fault(data)
    if fault:
        home.clearProperty(REQUEST_PROPERTY)
        log.warning("Request ignored", event="request.invalid", reason=fault)
        return None

    age = time.time() - data["time"]
    if abs(age) > _FRESH_SECONDS:
        home.clearProperty(REQUEST_PROPERTY)
        log.info("Request too old", event="request.old", addon=data["addon"], age_s=round(age))
        return None
    if not same_address(data["file"], playing):
        log.debug("Request is for another video", event="request.other",
                  addon=data["addon"], file=log.scheme(data["file"]), playing=log.scheme(playing))
        return None
    home.clearProperty(REQUEST_PROPERTY)
    return _read(data)


def same_address(one: str, other: str) -> bool:
    """Whether two addresses mean the same file: the login does not count, nor the case of the host."""
    return _comparable(one) == _comparable(other)


def _comparable(address: str) -> str:
    windows = _WINDOWS.match(address)
    if windows:
        return windows["host"].replace("\\", "/").lower() + windows["path"].replace("\\", "/")
    url = _URL.match(address)
    if url:
        return (url["scheme"] + url["host"]).lower() + url["path"]
    return address


def _fault(data: Any) -> str:
    """What is wrong with the required fields; empty when nothing is."""
    if not isinstance(data, dict):
        return "no object"
    if isinstance(data.get("interface"), bool) or data.get("interface") != INTERFACE:
        return "interface is not %d" % INTERFACE
    for name in ("addon", "file"):
        if not isinstance(data.get(name), str) or not data[name]:
            return "%s is missing or no text" % name
    if not _is_number(data.get("time")):
        return "time is missing or no number"
    return ""


def _read(data: dict) -> Request:
    faults: List[str] = []

    def value(name: str, right) -> Any:
        given = data.get(name)
        if given is None or right(given):
            return given
        faults.append(name)
        return None

    request = Request(
        addon=data["addon"],
        start=value("start", lambda given: _is_number(given) and given >= 0),
        automatic=value("automatic", lambda given: isinstance(given, bool)),
        position=value("position", lambda given: isinstance(given, str) and given in POSITIONS),
        duration=value("duration", lambda given: _is_number(given) and _SHORTEST <= given <= _LONGEST),
        show_label=value("show_label", lambda given: isinstance(given, bool)),
        names=value("names", lambda given: isinstance(given, str) and given in NAMES),
    )
    if data.get("look") is not None and not looks_allowed(xbmcaddon.Addon(ADDON_ID)):
        # Checked before anything is read from the folder of the add-on.
        log.info("Look of the add-on not used, the user does not allow it",
                 event="look.not_allowed", addon=request.addon)
    elif data.get("look") is not None:
        try:
            request = request._replace(look=_look(data["look"], data["addon"]))
        except LookError as error:
            faults.append("look (%s)" % error)
    if faults:
        log.warning("Request has wrong values, ours are used for those", event="request.values",
                    addon=request.addon, wrong="; ".join(faults))
    log.info("Request claimed", event="request.claimed", addon=request.addon, look=request.look is not None)
    return request


def _look(data: Any, addon_id: str) -> Look:
    if not isinstance(data, dict):
        raise LookError("no object")
    folder = data.get("folder")
    if not isinstance(folder, str) or not folder:
        raise LookError("folder is missing or no text")
    colors = data.get("colors")
    if colors is not None and not isinstance(colors, dict):
        raise LookError("colors is no object")
    return load_look(folder, colors, _folders_of(addon_id))


def _folders_of(addon_id: str) -> Tuple[str, ...]:
    """The folders that belong to an add-on: its own, and the one for its data."""
    # Kodi crashes on a lone surrogate, so the name is checked first.
    if not _ADDON_ID.match(addon_id):
        raise LookError("addon is no id of an add-on")
    try:
        addon = xbmcaddon.Addon(addon_id)
    except RuntimeError as error:
        raise LookError("the add-on is not installed") from error
    if not _requires_us(addon_id):
        raise LookError("the add-on does not require %s in its addon.xml" % ADDON_ID)
    return addon.getAddonInfo("path"), addon.getAddonInfo("profile")


def _requires_us(addon_id: str) -> bool:
    """Whether an add-on requires Chapter Notify in its addon.xml.

    Kodi's rules for add-ons allow reading the files of one that does without
    asking the user first. An optional import does not count.
    """
    answer = xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "Addons.GetAddonDetails",
        "params": {"addonid": addon_id, "properties": ["dependencies"]}}))
    try:
        dependencies = json.loads(answer)["result"]["addon"]["dependencies"]
        return any(isinstance(entry, dict) and entry.get("addonid") == ADDON_ID and entry.get("optional") is False
                   for entry in dependencies)
    except (ValueError, KeyError, TypeError):
        return False


def _is_number(value: Any) -> bool:
    # Compared rather than converted: a whole number in JSON can be too large
    # for a float. NaN fails every comparison.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and -1e12 < value < 1e12
