"""Per-show context: the key an episode's identity names its show by, and
the show's TMDB and TheTVDB ids, from one merge of what Kodi lists and what
the tracker recorded, so a key and the fetches for that show never use
different ids.

Logging:
    None. Every function is pure except ``load_show_contexts`` and
    ``context_for``, which only read Kodi and the tracker.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any, NamedTuple, Optional

from resources.lib.data import kodi
from resources.lib.data.identity import compute_identity
from resources.lib.data.media_types import TVSHOW
from resources.lib.data.tracker import TrackerDB

# Highest priority first. "themoviedb" is Kodi's other spelling of TMDB.
_KEY_ORDER = ("tmdb", "tvdb", "imdb", "tvmaze")
_NOT_AN_ID = frozenset({"", "0", "None"})


class ShowContext(NamedTuple):
    """A show's key plus its TMDB and TheTVDB ids ('' when it has none)."""

    show_key: str
    tmdb: str
    tvdb: str


def _clean(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text in _NOT_AN_ID else text


def _merged_ids(uniqueid: dict[str, Any], recorded: dict[str, str]) -> dict[str, str]:
    """Kodi's ids, with ``recorded`` filling a missing type. Kodi's untyped
    ``unknown`` uniqueid is not read: it counts as TheTVDB only once the
    tracker has verified and recorded it as the show's ``tvdb``."""
    ids = {
        "tmdb": _clean(uniqueid.get("tmdb")) or _clean(uniqueid.get("themoviedb")),
        "tvdb": _clean(uniqueid.get("tvdb")),
        "imdb": _clean(uniqueid.get("imdb")),
        "tvmaze": _clean(uniqueid.get("tvmaze")),
    }
    return {kind: value or _clean(recorded.get(kind)) for kind, value in ids.items()}


def _key_from(ids: dict[str, str], title: str, premiered: str) -> str:
    for kind in _KEY_ORDER:
        if ids[kind]:
            return "{}:{}".format(kind, ids[kind])
    year = premiered[:4]
    if len(year) == 4 and year.isdigit():
        return "{} ({})".format(title, year)
    return title


def show_key(uniqueid: dict[str, Any], recorded: dict[str, str],
             title: str, premiered: str) -> str:
    """The show's best id as ``kind:id`` (TMDB, TheTVDB, IMDb, TVmaze), else
    ``title (year)``, else the bare title."""
    return _key_from(_merged_ids(uniqueid, recorded), title, premiered)


def _is_this_show(entry: dict[str, str], show: dict[str, Any], today: str) -> bool:
    """Whether a recorded row is the show Kodi lists under its id: it
    computes the same identity, or this cycle's show pass stamped it today."""
    item = {"uniqueid": show.get("uniqueid") or {},
            "title": show.get("title") or "",
            TVSHOW.date_field: show.get("premiered") or ""}
    if entry.get("identity") == compute_identity(item, TVSHOW):
        return True
    return entry.get("last_seen", "")[:10] == today[:10]


def show_contexts(shows: dict[int, dict[str, Any]],
                  recorded: dict[int, dict[str, str]],
                  today: str) -> dict[int, ShowContext]:
    """A context for every show in ``shows`` (``get_show_ids``' shape).
    ``recorded`` (the tracker's ``get_show_ids_by_kodi_id``) fills a missing
    id type only from a row that is the same show; ``today`` is ``YYYY-MM-DD``."""
    contexts: dict[int, ShowContext] = {}
    for tvshowid, show in shows.items():
        entry = recorded.get(tvshowid)
        lent = entry if entry is not None and _is_this_show(entry, show, today) else {}
        ids = _merged_ids(show.get("uniqueid") or {}, lent)
        contexts[tvshowid] = ShowContext(
            _key_from(ids, show.get("title") or "", show.get("premiered") or ""),
            ids["tmdb"], ids["tvdb"],
        )
    return contexts


def load_show_contexts(tracker: TrackerDB,
                       tvshowids: Optional[Iterable[int]] = None) -> dict[int, ShowContext]:
    """Contexts for every show Kodi lists (one query), or for the given shows
    (one query per distinct id; a show Kodi does not list is absent).
    Raises KodiQueryError when Kodi cannot answer."""
    if tvshowids is None:
        shows = kodi.get_show_ids()
    else:
        shows = {}
        for tvshowid in dict.fromkeys(tvshowids):
            shows.update(kodi.get_show_ids(tvshowid))
    return show_contexts(shows, tracker.get_show_ids_by_kodi_id(),
                         date.today().isoformat())


def context_for(tracker: TrackerDB, contexts: dict[int, ShowContext],
                tvshowid: int) -> Optional[ShowContext]:
    """The show's context, loaded into ``contexts`` when not held so a pass
    asks Kodi once per show. None when Kodi does not list the show; raises
    KodiQueryError when Kodi cannot answer."""
    if tvshowid not in contexts:
        contexts.update(load_show_contexts(tracker, [tvshowid]))
    return contexts.get(tvshowid)


def tmdb_by_show(contexts: dict[int, ShowContext]) -> dict[int, str]:
    """Show TMDB ids, for the shows that have one."""
    return {k: c.tmdb for k, c in contexts.items() if c.tmdb}


def tvdb_by_show(contexts: dict[int, ShowContext]) -> dict[int, str]:
    """Show TheTVDB ids, for the shows that have one."""
    return {k: c.tvdb for k, c in contexts.items() if c.tvdb}
