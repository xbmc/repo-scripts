# SPDX-License-Identifier: GPL-2.0-only
"""The connection and library sync lines in the add-on settings.

Stored settings the add-on writes, so the settings screen shows them without a network call
or a database read. They are the only settings it writes; the service puts them back when
Kodi's add-on info screen saves an old copy over them (connection.py). The instance name and
the address appear on the screen only, never in Kodi's shared log.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from resources.lib.config import KEY_STATUS, KEY_SYNC_STATE
from resources.lib.constants import (
    STATUS_NOT_PAIRED,
    STATUS_PAIRED,
    SYNC_LINE_ID_CHANGED,
    SYNC_LINE_NOT_SET_UP,
    SYNC_LINE_ON,
    SYNC_LINE_OTHER_DEVICE,
    SYNC_LINE_STOPPED,
)
from resources.lib.kodi import KodiApi
from resources.lib.sync.files import StartedFile


def fill(template: str, *values: str) -> str:
    """Each %s in turn, so a translation that needs two placeholders keeps them in order."""
    for value in values:
        template = template.replace("%s", value, 1)
    return template


def address_of(url: str) -> str:
    """Scheme and host of an endpoint, without credentials, for showing to the household."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = parts.netloc.rsplit("@", 1)[-1]
    return f"{parts.scheme}://{host}" if parts.scheme and host else url


def paired(kodi: KodiApi, instance: str, url: str) -> str:
    return fill(kodi.localised(STATUS_PAIRED), instance, address_of(url))


def not_paired(kodi: KodiApi) -> str:
    return kodi.localised(STATUS_NOT_PAIRED)


def write(kodi: KodiApi, text: str) -> bool:
    """Only when it changes: every write wakes the service's settings reload."""
    if kodi.setting(KEY_STATUS) == text:
        return False
    kodi.set_setting(KEY_STATUS, text)
    return True


def sync_line(kodi: KodiApi, started: StartedFile | None, connection: str, device_id: str) -> str:
    """Library sync on this device as the started file says, in the words of the settings."""
    if started is None or started.connection != connection:
        return kodi.localised(SYNC_LINE_NOT_SET_UP)
    if started.stopped or (started.paused and started.paused_reason == "turned_off"):
        return kodi.localised(SYNC_LINE_STOPPED)
    if started.paused and started.paused_reason == "not_sync_device":
        return kodi.localised(SYNC_LINE_OTHER_DEVICE)
    if started.bound_device and started.bound_device != device_id:
        return kodi.localised(SYNC_LINE_ID_CHANGED)
    return kodi.localised(SYNC_LINE_ON)


def write_sync(kodi: KodiApi, text: str) -> bool:
    """Only when it changes: every write wakes the service's settings reload."""
    if kodi.setting(KEY_SYNC_STATE) == text:
        return False
    kodi.set_setting(KEY_SYNC_STATE, text)
    return True
