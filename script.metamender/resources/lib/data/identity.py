"""Stable tracker identity for library items.

Kodi reassigns its internal DB IDs on library rebuild, so the tracker cannot
key on kodi_id. External IDs (tmdb/imdb from uniqueid) are stable across
rebuilds and are preferred. Movies/shows without an external ID fall back to
"title (year)". Episodes are keyed on their show's best id (the scan puts it on the item as
show_key, e.g. "tmdb:1") plus S/E numbers, so two shows sharing a title stay
apart. Seasons have no id of their own and are keyed on their show's TMDB id,
which the scan puts on the item.
Movie sets are keyed on their TMDB collection (engine/sets.py), one managed
set per collection whatever Kodi's setid.

Logging:
    None (pure function).
"""
from __future__ import annotations

from typing import Any, Dict

from resources.lib.data.media_types import MediaType


def compute_identity(item: Dict[str, Any], media_type: MediaType) -> str:
    """Return a stable tracker key for a Kodi library item.

    Movies/shows: "tmdb:<id>", else "imdb:<id>", else "title (year)" or "title".
    Episodes: "{show_key}/S{season:02d}E{episode:02d}", or "" when the show
    has no key: such an episode has no identity and is skipped.
    Seasons: "tmdb:{show_tmdb_id}/S{season:02d}", or "" when the show has
    no TMDB id: such a season has no identity and is skipped.
    Sets: "collection:{collection_id}", or "" without a collection.
    """
    if media_type.name == "set":
        collection = item.get("collection_id")
        return "collection:{}".format(collection) if collection else ""
    if media_type.name == "season":
        show = item.get("show_tmdb_id")
        if not show:
            return ""
        return "tmdb:{show}/S{season:02d}".format(
            show=show, season=int(item.get("season", 0) or 0),
        )
    if media_type.name == "episode":
        show_key = item.get("show_key")
        if not show_key:
            return ""
        return "{show_key}/S{season:02d}E{episode:02d}".format(
            show_key=show_key,
            season=int(item.get("season", 0) or 0),
            episode=int(item.get("episode", 0) or 0),
        )

    uid = item.get("uniqueid") or {}
    tmdb = uid.get("tmdb") or uid.get("themoviedb")
    if tmdb:
        return "tmdb:{}".format(tmdb)
    imdb = uid.get("imdb")
    if imdb:
        return "imdb:{}".format(imdb)

    # No external ID: fall back to "title (year)". The year is derived from the
    # date field the scan already requests (premiered/firstaired); Kodi does not
    # return a `year` property unless explicitly asked, and the scan does not ask.
    title = item.get("title", "")
    date_value = item.get(media_type.date_field) or ""
    year = date_value[:4]
    if len(year) == 4 and year.isdigit():
        return "{} ({})".format(title, year)
    return title
