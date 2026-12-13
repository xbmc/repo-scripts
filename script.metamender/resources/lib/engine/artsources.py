"""Candidates for one art field during a scan: the episode thumb from TMDB
or TheTVDB, and every other art type (movie, show, season or movie set
poster, fanart, clear logo, key art and the fanart.tv-only types) picked
from TMDB's and fanart.tv's images.

Whether the slot may be touched at all is decided before any fetch
(artpick.slot_verdict in run_scan); this module gathers the candidates and
lets artpick.choose_art, which the Choose image picker shares, answer what
the image should be.

Logs under the 'scan' logger; the events are listed in engine/scan.py.
"""
from __future__ import annotations

from typing import Any, Callable

from resources.lib.constants import FANART_API_KEY
from resources.lib.engine.art import (
    ENGLISH_SOURCE_SUFFIX,
    TEXTLESS_SOURCE_SUFFIX,
    Poster,
    is_placeholder_art,
)
from resources.lib.engine.artpick import (
    SlotInputs,
    choose_art,
    fanart_slot_images,
    season_tie_break_for,
)
from resources.lib.engine.chain import TRANSIENT, FieldOutcome
from resources.lib.engine.fetch import _Primary
from resources.lib.engine.ids import _Ids
from resources.lib.engine.scanctx import _call_provider, _ScanCtx
from resources.lib.engine.text import _TextSources
from resources.lib.providers import fanart

_TRANSIENT_OUTCOME = FieldOutcome(transient=True, value=None, from_fallback=False)
_ANSWERED_EMPTY = FieldOutcome(transient=False, value=None, from_fallback=False)


def _fanart_answer(
    ctx: _ScanCtx, key: tuple[str, str], fetch: Callable[[], Any], identity: str,
) -> Any:
    """fanart.tv's answer through the per-scan cache, or TRANSIENT.

    A disabled fanart.tv, tripped or with its keys rejected, is not an
    answer: a poster whose pick needs it waits with its clock untouched,
    as text fields do while TheTVDB is out. A pick TMDB settles on its own
    never asks (art.pick_art is lazy).
    """
    if key in ctx.fanart_cache:
        return ctx.fanart_cache[key]
    if ctx.breaker.is_disabled("fanart"):
        return TRANSIENT
    answer = _call_provider("fanart", fetch, ctx, identity)
    if answer is not TRANSIENT:
        ctx.fanart_cache[key] = answer
    return answer


def fanart_request(
    media_type: str, tmdb_id: str | None, imdb_id: str | None, tvdb_id: str | None,
    client_key: str,
) -> tuple[tuple[str, str], Callable[[], Any]] | None:
    """(cache key, request) for an item's fanart.tv answer, or None when it
    has no id to ask with. fanart.tv serves a movie set's art on the movies
    endpoint, under the collection's TMDB id (``tmdb_id``), and a season's
    posters in its show's answer, so one show request covers all its
    seasons. The scan and the Choose image picker (artfetch) both ask this
    way."""
    if media_type == "set":
        if not tmdb_id:
            return None
        return ("collection", str(tmdb_id)), lambda: fanart.fetch_movie_art(
            tmdb_id, None, FANART_API_KEY, client_key)
    if media_type == "movie":
        if not (tmdb_id or imdb_id):
            return None
        return ("movie", str(tmdb_id or imdb_id)), lambda: fanart.fetch_movie_art(
            tmdb_id, imdb_id, FANART_API_KEY, client_key)
    if media_type not in ("tvshow", "season") or not tvdb_id:
        return None
    return ("tv", str(tvdb_id)), lambda: fanart.fetch_show_art(
        tvdb_id, FANART_API_KEY, client_key)


def _fanart_images(
    ctx: _ScanCtx, item: dict[str, Any], primary: _Primary, ids: _Ids, identity: str,
    field: str,
) -> Any:
    """The item's fanart.tv images for an art field ([] when it has none or
    no id to ask with), or TRANSIENT. One answer per item serves all its art
    types."""
    media_type = ctx.media_type.name
    season = int(item.get("season", 0) or 0) if media_type == "season" else None
    if media_type not in ("set", "movie") and ids.tvdb_transient:
        return TRANSIENT
    request = fanart_request(media_type, primary.tmdb_id, primary.imdb_id, ids.tvdb,
                             ctx.fanart_client_key)
    if request is None:
        return []
    # The whole answer is cached: a show's carries its other art and its
    # season posters too.
    answer = _fanart_answer(ctx, request[0], request[1], identity)
    if answer is TRANSIENT:
        return TRANSIENT
    return fanart_slot_images(answer, field, media_type, season)


def _resolve_thumb(
    primary: _Primary, sources: _TextSources, folder_lang: str,
) -> tuple[FieldOutcome, str | None]:
    """The TMDB still, else TheTVDB's episode image. Neither is a fallback:
    language does not apply to a still. A link that is itself a placeholder
    (TheTVDB's empty banner path) counts as no image, so it never replaces
    a frame grab."""
    if primary.tmdb is TRANSIENT:
        return _TRANSIENT_OUTCOME, None
    still = (primary.tmdb or {}).get("thumb") or ""
    if not is_placeholder_art(still):
        return FieldOutcome(transient=False, value=still, from_fallback=False), "tmdb"
    image = sources.tvdb("image", folder_lang)
    if image is TRANSIENT:
        return _TRANSIENT_OUTCOME, None
    if image and not is_placeholder_art(image):
        return FieldOutcome(transient=False, value=image, from_fallback=False), "tvdb"
    return _ANSWERED_EMPTY, None


def _season_tie_break(
    ctx: _ScanCtx, item: dict[str, Any], ids: _Ids,
) -> Callable[[Poster], int] | None:
    """The tie-break for a season's fanart.tv posters, or None for any other
    type. Its reference is every fanart.tv poster of the show's other library
    seasons. It is first used after the cached show answer was fetched, which
    is when the reference can be read."""
    if ctx.media_type.name != "season":
        return None
    season = int(item.get("season", 0) or 0)
    cached: list[Callable[[Poster], int]] = []

    def tie_break(poster: Poster) -> int:
        if not cached:
            cached.append(season_tie_break_for(
                ctx.fanart_cache.get(("tv", str(ids.tvdb))), season,
                item.get("show_seasons") or [],
            ))
        return cached[0](poster)
    return tie_break


def resolve_art(
    ctx: _ScanCtx,
    sources: _TextSources,
    primary: _Primary,
    ids: _Ids,
    identity: str,
    field: str,
    folder_lang: str,
    fallback_lang: str,
    current: str,
    english: bool,
) -> tuple[FieldOutcome, str | None]:
    """The field's outcome and the provider of its value (a textless
    pick's with art.TEXTLESS_SOURCE_SUFFIX, an English last-resort pick's
    with art.ENGLISH_SOURCE_SUFFIX).

    ``current`` is the art the pick compares with ("" when its local file
    no longer exists); ``english`` allows the English last resort.

    Every art type needs TMDB's answer, whatever the art source: TMDB's
    images are a candidate tier of the types both sites offer, so without
    them the pick could be wrong, and a movie's fanart.tv lookup may rest on
    the id TMDB settles. No candidate is an answer with no value, which keeps
    the current art.
    """
    if field == "thumb":
        return _resolve_thumb(primary, sources, folder_lang)
    slot = SlotInputs(
        field, ctx.art_source, folder_lang, fallback_lang, current, english,
        _season_tie_break(ctx, sources.item, ids),
    )
    pick = choose_art(
        slot, primary.tmdb,
        lambda: _fanart_images(ctx, sources.item, primary, ids, identity, field),
    )
    if pick is TRANSIENT:
        return _TRANSIENT_OUTCOME, None
    if pick is None:
        return _ANSWERED_EMPTY, None
    outcome = FieldOutcome(transient=False, value=pick.url, from_fallback=pick.from_fallback)
    if pick.textless:
        return outcome, pick.provider + TEXTLESS_SOURCE_SUFFIX
    if pick.english:
        return outcome, pick.provider + ENGLISH_SOURCE_SUFFIX
    return outcome, pick.provider
