# SPDX-License-Identifier: GPL-2.0-only
"""Every setting, read in one place, as one immutable value.

The webhook URL and token come from connection.json (resources/lib/connection.py), not from
settings.xml. The token travels only in the X-CrossWatch-Token header, so the credential
never exists inside a URL that a logging path, a proxy log or an error message could reach.
"""

from __future__ import annotations

from dataclasses import dataclass

from resources.lib import connection
from resources.lib.constants import DEFAULT_INDEX_TTL_SECONDS, DEFAULT_PROGRESS_INTERVAL_SECONDS
from resources.lib.kodi import KodiApi
from resources.lib.sync.settings import SharedRule, SyncSettings

KEY_STATUS = "connection_status"
KEY_DEVICE_ID = "device_id"
KEY_PROGRESS_INTERVAL = "progress_interval_seconds"
KEY_MOVIE_PROMPTS = "movie_prompts"
KEY_SKIP_PKC = "skip_pkc"
KEY_INDEX_TTL = "index_ttl_minutes"
KEY_DEBUG = "debug_logging"
KEY_RATING_ASK = "rating_ask"
KEY_RATING_WHEN = "rating_when"
KEY_RATING_SHARED = "rating_shared"
KEY_RATING_START = "rating_start"
KEY_RATING_WRITE_LIBRARY = "rating_write_library"
# The old library sync switch, read once to fill in a 1.1.5 started file (sync/files.py
# fill_stopped); never shown.
KEY_SYNC_ENABLED = "sync_enabled"
KEY_SYNC_STATE = "sync_state"
KEY_SYNC_SEND_REMOVALS = "sync_send_removals"
KEY_SYNC_SHARED_RULE = "sync_shared_rule"

# The "Ask for a rating" choice, by its position in settings.xml: Off, Films, Episodes, both.
_RATING_KINDS = {1: frozenset({"movie"}), 2: frozenset({"episode"}), 3: frozenset({"movie", "episode"})}
# The shared-item rule, by its position in settings.xml.
_SHARED_RULES: dict[int, SharedRule] = {0: "everyone", 1: "anyone"}


@dataclass(frozen=True)
class Settings:
    webhook_base_url: str = ""
    webhook_token: str = ""
    device_id: str = ""
    device_name: str = ""
    progress_interval_seconds: int = DEFAULT_PROGRESS_INTERVAL_SECONDS
    movie_prompts: bool = True
    skip_pkc: bool = True
    index_ttl_seconds: int = DEFAULT_INDEX_TTL_SECONDS
    debug_logging: bool = False
    rating_kinds: frozenset[str] = frozenset()
    rating_at_end: bool = False
    rating_shared: bool = False
    # The score the rating window starts on; 0 starts on Skip.
    rating_start: int = 0
    rating_write_library: bool = False
    sync_settings: SyncSettings = SyncSettings()

    def webhook_url(self) -> str | None:
        """The endpoint, never carrying the token. None until both halves are set."""
        if not self.webhook_base_url or not self.webhook_token:
            return None
        return self.webhook_base_url.rstrip("/")


def _int(kodi: KodiApi, key: str, fallback: int) -> int:
    try:
        return kodi.setting_int(key) or fallback
    except Exception:
        return fallback


def _bool(kodi: KodiApi, key: str, fallback: bool) -> bool:
    try:
        raw = kodi.setting(key)
        return fallback if raw == "" else kodi.setting_bool(key)
    except Exception:
        return fallback


def read_settings(kodi: KodiApi) -> Settings:
    ttl_minutes = _int(kodi, KEY_INDEX_TTL, DEFAULT_INDEX_TTL_SECONDS // 60)
    current = connection.current(kodi)
    return Settings(
        webhook_base_url=current.url,
        webhook_token=current.token,
        device_id=kodi.setting(KEY_DEVICE_ID).strip(),
        device_name=kodi.info_label("System.FriendlyName"),
        progress_interval_seconds=_int(kodi, KEY_PROGRESS_INTERVAL, DEFAULT_PROGRESS_INTERVAL_SECONDS),
        movie_prompts=_bool(kodi, KEY_MOVIE_PROMPTS, True),
        skip_pkc=_bool(kodi, KEY_SKIP_PKC, True),
        index_ttl_seconds=ttl_minutes * 60,
        debug_logging=_bool(kodi, KEY_DEBUG, False),
        rating_kinds=_RATING_KINDS.get(_int(kodi, KEY_RATING_ASK, 0), frozenset()),
        rating_at_end=_int(kodi, KEY_RATING_WHEN, 0) == 1,
        rating_shared=_bool(kodi, KEY_RATING_SHARED, False),
        rating_start=min(max(_int(kodi, KEY_RATING_START, 0), 0), 10),
        rating_write_library=_bool(kodi, KEY_RATING_WRITE_LIBRARY, False),
        sync_settings=SyncSettings(
            send_removals=_bool(kodi, KEY_SYNC_SEND_REMOVALS, False),
            shared_rule=_SHARED_RULES.get(_int(kodi, KEY_SYNC_SHARED_RULE, 0), "everyone"),
        ),
    )
