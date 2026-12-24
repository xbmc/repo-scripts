# SPDX-License-Identifier: GPL-2.0-only
"""The connection to CrossWatch, kept in connection.json rather than in settings.xml.

Kodi's add-on info screen (Add-ons > My add-ons > the add-on) loads its own copy of the
settings the first time Configure opens there, and never reloads it: GUIDialogAddonInfo
holds one add-on object, and CAddonMgr::ReloadSettings refreshes only the first running
Python instance. Opening Configure again from that screen and pressing OK saves that copy
over everything the scripts and the service wrote since. A pairing kept in settings.xml was
wiped that way, so Pair, Link, Unpair and the manual setup write this file instead. The
service watches the file's signature on its tick, so a change needs no settings event.

The two old settings, webhook_base_url and webhook_token, are read once: the service moves
them here on its first start with this file absent, and clears them. From then on the file
alone counts, so an old copy of the settings saved over them changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from resources.lib import paths
from resources.lib.kodi import KodiApi
from resources.lib.log import get_logger
from resources.lib.storage import _read_json, _write_json, file_lock

_log = get_logger("config")

FILE_VERSION = 1
LEGACY_URL = "webhook_base_url"
LEGACY_TOKEN = "webhook_token"


@dataclass(frozen=True)
class Connection:
    """The endpoint and its token, both empty when not paired."""

    url: str = ""
    token: str = ""


def split_token(url: str) -> tuple[str, str]:
    """A pasted manual-setup URL as the plain endpoint and the token from its query.

    CrossWatch's manual option offers the full URL with ?token=, and the contract has the
    add-on accept that pasted whole. Other query parameters are kept. An empty token means
    there was none to take.
    """
    try:
        parts = urlsplit(url)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return url, ""
    if "@" in parts.query:
        # A login whose password holds "?": what follows is not a query, and cutting it there
        # would store a mangled address. A real token holds no "@".
        return url, ""
    tokens = [value.strip() for key, value in pairs if key == "token"]
    if not tokens:
        return url, ""
    rest = urlencode([(key, value) for key, value in pairs if key != "token"])
    return urlunsplit(parts._replace(query=rest)), tokens[-1]


def read_connection(path: str) -> Connection | None:
    """None when there is no usable file yet, so the old settings still count."""
    raw = _read_json(path, None)
    if not isinstance(raw, dict) or raw.get("version") != FILE_VERSION:
        return None
    url, token = raw.get("url"), raw.get("token")
    if not isinstance(url, str) or not isinstance(token, str):
        return None
    return Connection(url=url.strip(), token=token.strip())


def write_connection(path: str, connection: Connection) -> bool:
    with file_lock(path):
        return _write_json(path, {"version": FILE_VERSION, "url": connection.url, "token": connection.token})


def legacy_connection(kodi: KodiApi) -> Connection:
    """The connection as the settings held it before this file, a pasted ?token= included."""
    url, pasted = split_token(kodi.setting(LEGACY_URL).strip())
    # A token pasted with the URL is the newer of the two: the user put it there last.
    return Connection(url=url, token=pasted or kodi.setting(LEGACY_TOKEN).strip())


def current(kodi: KodiApi) -> Connection:
    stored = read_connection(paths.connection_path(kodi))
    return stored if stored is not None else legacy_connection(kodi)


def migrate(kodi: KodiApi) -> bool:
    """Move the old settings into the file, once. True when it moved them."""
    path = paths.connection_path(kodi)
    if read_connection(path) is not None:
        return False
    if not write_connection(path, legacy_connection(kodi)):
        return False
    # The token must not linger in settings.xml once the file holds it.
    for key in (LEGACY_TOKEN, LEGACY_URL):
        if kodi.setting(key):
            kodi.set_setting(key, "")
    _log.info("config.connection_moved")
    return True
