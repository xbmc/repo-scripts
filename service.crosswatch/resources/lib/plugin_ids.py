# SPDX-License-Identifier: GPL-2.0-only
"""The show's ids a plugin publishes for the episode it plays.

An episode outside Kodi's library has no show row to read ids from, and plugins commonly put
the show's ids on the episode itself, where they read as the episode's own. Many also set a
property on the home window, documented on the Trakt add-on's wiki for scrobblers: a JSON
object of ids, which for an episode are the show's.

Nothing ties the property to what is playing. A plugin may set it just after playback starts,
and nobody has to clear it, so it can still describe an earlier item. judge() decides whose
ids they are: confirmed when the item carries one of them too, otherwise believed only when
the value is not left over from an earlier playback, or from a video that never started.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

IDS_PROPERTY = "script.trakt.ids"

_MAX_RAW_LENGTH = 4096
# CrossWatch cuts an id here, which would turn a longer one into a different id.
_MAX_ID_LENGTH = 64
_IMDB = re.compile(r"tt[0-9]+")
_NUMBER = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class Judged:
    ids: dict[str, str] = field(default_factory=dict)
    # The item carries one of these ids itself, so its own ids are the show's as well.
    confirmed: bool = False


def _imdb(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    return text if len(text) <= _MAX_ID_LENGTH and _IMDB.fullmatch(text) else ""


def _number(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return ""
    if isinstance(value, str):
        text = value.strip()
    else:
        text = str(value)
    if len(text) > _MAX_ID_LENGTH or not _NUMBER.fullmatch(text):
        return ""
    return text.lstrip("0")


def parse(raw: str) -> dict[str, str]:
    """The usable ids in the property's value; empty for anything else."""
    if not raw or len(raw) > _MAX_RAW_LENGTH:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    ids = {"tmdb": _number(data.get("tmdb")), "imdb": _imdb(data.get("imdb")), "tvdb": _number(data.get("tvdb"))}
    return {name: value for name, value in ids.items() if value}


def _carries_imdb(ids: dict[str, str], own: dict[str, Any]) -> bool:
    # Under any key: Kodi files the id of a plugin that uses the older imdbnumber field under
    # "unknown". An IMDb id is recognisable there, a bare number is not.
    return "imdb" in ids and any(_imdb(value) == ids["imdb"] for value in own.values())


def _carries_number(ids: dict[str, str], own: dict[str, Any]) -> bool:
    """A shared TMDb or TVDb number. Those number shows and episodes separately, so one match
    can be chance; an IMDb id that differs says it is."""
    if "imdb" in ids and _imdb(own.get("imdb")):
        return False
    return any(_number(own.get(name)) == ids[name] for name in ("tmdb", "tvdb") if name in ids)


class PublishedIds:
    def __init__(self, raw_at_start: str) -> None:
        # Whatever is there when the service starts belongs to something played before it.
        self._seen = raw_at_start
        self._seen_title: str | None = None

    def judge(self, raw: str, title: str | None, uniqueid: Any) -> Judged:
        """Whose ids these are. Changes nothing: a value refused once stays refused."""
        ids = parse(raw)
        if not ids:
            return Judged()
        own = {str(k).strip().lower(): v for k, v in uniqueid.items()} if isinstance(uniqueid, dict) else {}
        if _carries_imdb(ids, own):
            return Judged(ids, confirmed=True)
        carries_number = _carries_number(ids, own)
        if raw == self._seen:
            other_show = bool(title and self._seen_title and title != self._seen_title)
            # The next episode of a show publishes the same value again. Without a title there
            # is nothing to tell that from a leftover.
            same_show = bool(title and title == self._seen_title)
            if other_show or not (same_show or carries_number):
                return Judged()
        return Judged(ids, confirmed=carries_number)

    def commit(self, raw: str, title: str | None) -> None:
        """Record a value the next playback has not published: one a playback left behind, or,
        without a title, one whose video never started. An unchanged value keeps the title it
        came with: what played over it did not publish it."""
        if raw != self._seen:
            self._seen = raw
            self._seen_title = title
