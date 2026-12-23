"""The scan's art decisions for one slot, shared with the Choose image
picker so its "MetaMender's pick" marker is the image a scan would pick:
whether the slot may be touched, whether the English last resort applies,
and the pick itself.

Logging:
    Logger: none (pure functions)
"""
from __future__ import annotations

import urllib.parse
from typing import Any, Callable, NamedTuple, Optional, Union

from resources.lib.engine.art import (
    ENGLISH_SOURCE_SUFFIX,
    WEB_FANART,
    WEB_TMDB,
    Poster,
    PosterPick,
    art_gate,
    classify,
    is_placeholder_art,
    pick_art,
    season_tie_break,
)
from resources.lib.engine.chain import TRANSIENT, Transient
from resources.lib.engine.protect import fingerprint, may_write
from resources.lib.engine.scanctx import kodi_form
from resources.lib.providers.languages import tmdb_language

# The slot is protected (an NFO item, or a fill-only field in a folder
# without a language) and holds a value that is not MetaMender's own.
GATE_PROTECTED = "protected"

# The TMDB images list each art type both sites offer is picked from.
TMDB_IMAGES = {
    "poster": "posters", "keyart": "posters", "fanart": "backdrops", "clearlogo": "logos",
}
# fanart.tv has no key art type: key art is a poster without text, as in
# Kodi's own fanart.tv mapping.
FANART_KEYS = {"keyart": "poster"}

# Sizes TMDB's image configuration lists for each image kind, small enough
# for a list tile.
_TMDB_TILE_SIZES = {"poster": "w342", "keyart": "w342", "fanart": "w300", "clearlogo": "w185"}


class SlotInputs(NamedTuple):
    """What the pick for one art slot depends on besides the candidates.

    ``art_source`` is the library's ("tmdb" or "fanart"); ``fallback_lang``
    is "" for none; ``current`` is Kodi's value ("" when its local file no
    longer exists); ``english`` allows the English last resort
    (english_allowed); ``tie_break`` orders a season's fanart.tv posters
    with equal likes (season_tie_break_for).
    """
    field: str
    art_source: str
    folder_lang: str
    fallback_lang: str
    current: str
    english: bool
    tie_break: Optional[Callable[[Poster], int]] = None


def image_language(kodi_lang: str) -> str:
    """The bare ISO 639-1 code TMDB and fanart.tv tag images with."""
    return tmdb_language(kodi_lang).split("-")[0]


def slot_languages(slot: SlotInputs) -> tuple[str, Optional[str]]:
    """The image language codes a slot is picked in: the folder's, and the
    fallback's (None when there is none)."""
    fallback = image_language(slot.fallback_lang) if slot.fallback_lang.strip() else None
    return image_language(slot.folder_lang), fallback


def written_fp_for(keep_entry: dict[str, Any], fs: dict[str, Any]) -> Optional[str]:
    """The fingerprint of the value MetaMender last wrote to a field:
    field_keep's written_fp first, which outlives Reset tracker, else
    field_status's written_value."""
    return keep_entry.get("written_fp") or fs.get("written_value")


def english_allowed(
    field: str,
    item: dict[str, Any],
    fs: dict[str, Any],
    keep_entry: dict[str, Any],
    missing: set[str],
) -> bool:
    """Whether the English last resort may fill this art slot: it holds no
    art worth keeping (empty, a placeholder, a local file that no longer
    exists), or Kodi still holds MetaMender's own English pick, which may
    then move to a better English image or give way to a higher step.
    English never replaces any other existing art, an image the user chose
    included (its source carries art.USER_SOURCE_SUFFIX)."""
    if field in missing:
        return True
    current = kodi_form(item.get(field) or "")
    if is_placeholder_art(current):
        return True
    if not str(fs.get("source") or "").endswith(ENGLISH_SOURCE_SUFFIX):
        return False
    written_fp = written_fp_for(keep_entry, fs)
    return written_fp is not None and fingerprint(current) == written_fp


def protected_refused(current: str, written_fp: Optional[str], missing: bool) -> bool:
    """Whether a protected slot refuses a write (protect.may_write): it is
    neither empty, a placeholder, nor MetaMender's own. A local file that no
    longer exists (``missing``) counts as empty."""
    return not may_write(True, "" if missing else current, written_fp)


def slot_verdict(
    field: str,
    current: str,
    first_fp: Optional[str],
    written_fp: Optional[str],
    missing: bool,
    protected: bool,
) -> Optional[str]:
    """None when the scan may pick for this art slot, otherwise why not:
    art.art_gate's verdict, else GATE_PROTECTED for a ``protected`` slot
    that refuses the write. ``current`` is Kodi's value in kodi_form."""
    verdict = art_gate(field, current, fingerprint(current), first_fp, written_fp, missing)
    if verdict is not None:
        return verdict
    if protected and protected_refused(current, written_fp, missing):
        return GATE_PROTECTED
    return None


def tmdb_candidates(field: str, tmdb_record: Any) -> list[Poster]:
    """The candidates a TMDB record (an answer or None, never TRANSIENT)
    offers for an art type; none for a fanart.tv-only type."""
    images = TMDB_IMAGES.get(field)
    return ((tmdb_record or {}).get(images) or []) if images else []


def choose_art(
    slot: SlotInputs,
    tmdb_record: Optional[Union[dict[str, Any], Transient]],
    fanart: Callable[[], Any],
) -> Optional[Union[PosterPick, Transient]]:
    """The scan's pick for one art slot (art.PosterPick), None when there is
    no candidate, or TRANSIENT when TMDB or fanart.tv did not answer and the
    pick could change once it does.

    ``fanart`` returns the slot's fanart.tv candidates or TRANSIENT, and is
    called only when the pick needs it (art.pick_art).
    """
    if tmdb_record is TRANSIENT:
        return TRANSIENT
    lang, fallback = slot_languages(slot)
    return pick_art(
        slot.field, tmdb_candidates(slot.field, tmdb_record), fanart,
        slot.art_source, lang, fallback, slot.current, slot.english,
        tie_break=slot.tie_break,
    )


def fanart_slot_images(
    answer: Any, field: str, media_type: str, season: Optional[int],
) -> list[Poster]:
    """The candidates one art slot has in fanart.tv's whole answer (None
    when it had nothing): a movie's or set's by Kodi art key, a season's
    from its show's season posters, any other item's from its show's art.
    ``media_type`` is a MediaType name. The scan and the picker both read
    the answer here, so the picker lists the scan's own candidates."""
    answer = answer or {}
    key = FANART_KEYS.get(field, field)
    if media_type in ("movie", "set"):
        return list(answer.get(key) or [])
    if media_type == "season":
        return list((answer.get("seasons") or {}).get(season) or [])
    return list((answer.get("show") or {}).get(key) or [])


def season_tie_break_for(
    answer: Optional[dict[str, Any]], season: int, show_seasons: list[int],
) -> Callable[[Poster], int]:
    """The tie-break for one season's fanart.tv posters, from the show's
    fanart.tv answer: its reference is every poster of the show's other
    library seasons (``show_seasons``)."""
    seasons = (answer or {}).get("seasons") or {}
    return season_tie_break([seasons.get(n, []) for n in show_seasons if n != season])


def tile_url(poster: Poster, field: str) -> str:
    """A small rendition of a candidate for a list tile, on the same host:
    TMDB's original size replaced by one its image configuration lists for
    the art type, fanart.tv's image under /preview/ in place of /fanart/.
    Any other URL is returned unchanged."""
    url = poster.url
    parsed = urllib.parse.urlparse(url)
    parts = parsed.path.split("/")
    kind = classify(url)
    if kind == WEB_TMDB:
        size = _TMDB_TILE_SIZES.get(field)
        # ["", "t", "p", "original", "<file path>"...]
        if size and len(parts) > 4 and parts[1:4] == ["t", "p", "original"]:
            parts[3] = size
            return urllib.parse.urlunparse(parsed._replace(path="/".join(parts)))
    elif kind == WEB_FANART and len(parts) > 2 and parts[1] == "fanart":
        parts[1] = "preview"
        return urllib.parse.urlunparse(parsed._replace(path="/".join(parts)))
    return url
