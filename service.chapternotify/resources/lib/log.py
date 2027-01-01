# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
import xbmc
import xbmcaddon

ADDON_ID = "service.chapternotify"
PREFIX = "[ChapterNotify]"

_debug_enabled = False


def init():
    """Initialize logging from addon settings."""
    global _debug_enabled
    try:
        addon = xbmcaddon.Addon(ADDON_ID)
        _debug_enabled = addon.getSetting("debug") == "true"
    except RuntimeError:
        _debug_enabled = False


def info(message, **kwargs):
    """Log at INFO level (always visible in Kodi log)."""
    _log(message, xbmc.LOGINFO, **kwargs)


def debug(message, **kwargs):
    """Log at DEBUG level when debug disabled, INFO when debug enabled."""
    if _debug_enabled:
        _log(message, xbmc.LOGINFO, **kwargs)
    else:
        _log(message, xbmc.LOGDEBUG, **kwargs)


def warning(message, **kwargs):
    """Log at WARNING level (always visible)."""
    _log(message, xbmc.LOGWARNING, **kwargs)


def error(message, **kwargs):
    """Log at ERROR level (always visible)."""
    _log(message, xbmc.LOGERROR, **kwargs)


def scheme(address):
    """Only the kind of an address, for the log: the rest can hold a login or a token.

    Hiding "user:password@" is not enough: a bluray:// address holds it
    encoded, and a stream can have a token in its query.
    """
    return address.partition("://")[0] if "://" in address else "local"


def _log(message, level, **kwargs):
    """Format and write a log line."""
    if kwargs:
        pairs = ", ".join("{}={}".format(k, v) for k, v in kwargs.items())
        line = "{} {} | {}".format(PREFIX, message, pairs)
    else:
        line = "{} {}".format(PREFIX, message)
    # Paths and info labels can carry lone surrogates for bytes that are not
    # valid UTF-8, and xbmc.log crashes Kodi on those.
    xbmc.log(line.encode("utf-8", "replace").decode("utf-8"), level)
