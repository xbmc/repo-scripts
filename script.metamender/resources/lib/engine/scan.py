"""
Scan orchestrator for MetaMender.

Coordinates a single scan cycle: queries Kodi, decides per field what is due,
calls providers, writes results, and updates the tracker.

Text fields come from TMDB and TheTVDB (TVDB): title and plot run through a
per-field provider chain (engine/chain.py) that ends in fallback-language
steps; every other text field has one TMDB step. Ratings come from TMDB and
the IMDb ratings store. Each field gets its own verdict: a field is transient
(no write, no clock advance) only when a provider in its own chain, or its
own ID prerequisite, was transient.

Logging:
    Logger: 'scan'
    Key events:
        - scan.start (INFO): Scan cycle starting for a media type
        - scan.complete (INFO): Scan cycle finished with stats, the
          providers disabled this cycle, and counts of the per-item DEBUG
          outcomes (unknown ids accepted, episodes found by TVDB id)
        - scan.season_no_show_id (DEBUG): A season skipped because its
          show has no TMDB id (yet), so it has no identity
        - scan.skip (DEBUG): Item skipped (not due, no candidates;
          reason="excluded": its library or subfolder is not included;
          reason="unmatched": its file is in no library; reason="unreachable":
          the media could not be found, so NFO state is unknown;
          reason="gone": the media is missing from a folder that lists other
          entries;
          reason="no_fields": its library has nothing switched on;
          reason="no_ids": no id a provider can be asked with, none found;
          reason="providers_down": every provider its library needs is
          disabled while another library's still work; scan.complete
          counts these)
        - scan.fields_disabled (DEBUG): An item's fields its library no
          longer manages lost their fingerprint, so they are checked again
          once switched back on
        - scan.transient (DEBUG): An episode's TMDB path waits because its
          show's ids are not resolved yet (reason="show_unresolved")
        - scan.protected (DEBUG): An answered value was not written because
          the item is NFO-managed and the field holds a value metamender did
          not write
        - scan.abort (INFO): Scan interrupted by Kodi shutdown
        - scan.stopped (INFO): A progress callback stopped the pass (the
          user pressed Stop in the refresh window)
        - scan.processing (DEBUG): Starting to process a single item
        - scan.updated (INFO): Item metadata written to Kodi
        - scan.breaker (WARNING): A provider tripped, or every provider the
          enabled fields need is down so the pass stops (scope="all")
        - scan.tvdb_auth (ERROR), scan.fanart_auth (WARNING): TheTVDB or
          fanart.tv rejected the add-on's credentials; that provider is
          disabled for the cycle, the scan continues
        - scan.art_gated (DEBUG): An art field is left alone before any fetch
          (verdict: local, other, changed; see artpick.slot_verdict)
        - scan.local_art (DEBUG): A local art file was checked; state is
          exists, missing or unreachable (data/localart.py)
        - scan.imdb_lookup_failed (ERROR): The IMDb ratings store raised
          unexpectedly; the rating is transient for that item. Logged with
          the traceback once per scan, at DEBUG after that
        - scan.unknown_id_accepted (DEBUG): An `unknown`-type uniqueid was
          verified as the item's TVDB id; `reason` says how (name_match,
          accepted_by_episodes, in_series_list)
        - scan.unknown_id_rejected (INFO): An `unknown`-type uniqueid names a
          different TVDB series, or an episode outside the show's TVDB list;
          `reason` says which (name_mismatch, year_mismatch, ...)
        - scan.unknown_id_episodes (DEBUG): A show whose TVDB names match but
          whose year does not, checked against its own episode ids
        - scan.number_match (DEBUG): An episode without ids of its own was
          matched by season and episode number (engine/numbermatch.py)
        - scan.number_match_rejected (INFO; DEBUG when the site has no such
          number): a site's episode with that number failed the title/date
          check, with both titles and dates
        - scan.number_match_conflict (INFO): TMDB's own TVDB id for the
          matched episode differs from TheTVDB's number match; neither used
        - scan.language_unmapped (WARNING): A folder or fallback language code
          has no TheTVDB language, so TVDB is not asked for it; once per code
          per scan
        - scan.episode_no_show (DEBUG): An episode skipped because Kodi did
          not list its show, so it has no show key and no identity
        - scan.holder_show_failed (DEBUG): The show of an episode a tracker
          row records could not be read; the item is left unchecked
        - scan.decorate_failed (WARNING): Kodi's newest episode dates could
          not be read; the pass's shows count their age from their first
          air date
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

import xbmc
import xbmcgui

from resources.lib.constants import (
    BROWSE_IDLE_SECONDS,
    DEFAULT_REFETCH_SCHEDULE,
    FALLBACK_RECHECKS,
    KODI_HOME_WINDOW_ID,
    LOCAL_ART_RECHECK_DAYS,
    STOP_SCAN_PROPERTY,
    UPDATE_NOW_IDLE_SECONDS,
    VIDEO_NAV_WINDOW,
    parse_refetch_schedule,
)
from resources.lib.data import kodi
from resources.lib.data.identity import compute_identity
from resources.lib.data.kodi import (
    ITEM_FAILED,
    ITEM_FOUND,
    ITEM_GONE,
    get_item_by_id,
    lookup_item,
)
from resources.lib.data.libraries import (
    TITLE_LANGUAGE,
    TITLE_ORIGINAL,
    Library,
    LibraryConfig,
    scan_settings,
)
from resources.lib.data.localart import EXISTS, MISSING, local_art_state
from resources.lib.data.media_types import EPISODE, SEASON, SET, TVSHOW, MediaType
from resources.lib.data.nfo import NFO, UNREACHABLE, _split, media_gone, nfo_state
from resources.lib.data.presets import load_preset
from resources.lib.data.setfolder import SetFolders
from resources.lib.data.sources import kodi_ui_language
from resources.lib.data.tracker import (
    REASON_CHANGED_OUTSIDE,
    REASON_FILL_ONLY,
    REASON_FROM_FILE,
    REASON_LOCAL_ART,
    REASON_LOCKED,
    REASON_NFO,
    REASON_NOTHING,
    REASON_OTHER_ART,
    REASON_SET_FOLDER,
    REASON_UNCHANGED,
    REASON_UNCHECKED,
    REASON_UPDATED,
    TrackerDB,
)
from resources.lib.engine.art import (
    ART_FIELDS,
    ENGLISH,
    FANART_ONLY_FIELDS,
    GATE_CHANGED,
    GATE_LOCAL,
    LOCAL,
    TEXT_ART_FIELDS,
    TMDB_ART_FIELDS,
    classify,
    name_gate,
    unwrap,
)
from resources.lib.engine.artpick import (
    english_allowed,
    image_language,
    protected_refused,
    slot_verdict,
    written_fp_for,
)
from resources.lib.engine.artsources import resolve_art
from resources.lib.engine.breaker import CircuitBreaker
from resources.lib.engine.certchain import (
    DERIVED,
    NONE,
    NOT_ASKED,
    REAL,
    UNAVAILABLE,
    CertAnswer,
    CertQuery,
    SiteGate,
    resolve_certification,
)
from resources.lib.engine.certification import (
    BLANK,
    FOREIGN,
    OWN,
    PLACEHOLDER,
    classify_current,
    format_mpaa,
    parse_mpaa,
    sanitize_prefix,
)
from resources.lib.engine.chain import TRANSIENT, FieldOutcome
from resources.lib.engine.fetch import (
    _fetch_episode,
    _fetch_movie_or_show,
    _fetch_season,
    _fetch_set,
    _Primary,
)
from resources.lib.engine.ids import (
    _finish_lookups,
    _Ids,
    _lookup_allowed,
    _premiered_year,
    _resolve_ids,
)
from resources.lib.engine.maturity import (
    FETCH_NOW,
    FINAL,
    apply_fallback_recheck,
    apply_running_show,
    apply_settle_capture,
    compute_next_due,
    decide_certification,
    decide_field,
    fallback_recheck_due,
)
from resources.lib.engine.protect import fingerprint, is_blank, may_write
from resources.lib.engine.resolve import (
    FOLLOW_SCRAPER,
    slot_fingerprint,
)
from resources.lib.engine.scanctx import (
    _CHAIN_FIELDS,
    _KODI_TO_TMDB,
    _TMDB_TO_KODI,
    FALLBACK_TVDB_FIRST,
    LANGUAGE_FIELDS,
    RATING_FIELDS,
    TEXT_FOLLOW_SCRAPER,
    _CertConfig,
    _Pacer,
    _ScanCtx,
    extract_ids,
    kodi_form,
)
from resources.lib.engine.sets import prepare_sets, set_nfo_state
from resources.lib.engine.showkeys import (
    ShowContext,
    context_for,
    load_show_contexts,
    tmdb_by_show,
    tvdb_by_show,
)
from resources.lib.engine.text import (
    _resolve_ratings,
    _text_chain,
    _TextSources,
)
from resources.lib.providers.languages import tmdb_language
from resources.lib.utils import (
    KodiQueryError,
    get_logger,
    is_empty,
)

log = get_logger('scan')


def settings_fingerprint(
    field: str,
    settings: dict[str, Any],
    folder_language: str,
    media_type: str,
    fallback_language: str = "",
) -> str:
    """The settings a field's answer depends on, as a stable string.

    A field whose stored fingerprint differs is re-checked as if never
    sampled, so the inputs are exactly what changes the answer: rating_source
    for ratings; for title and plot the folder's language and fallback
    language ("" when it has none), plus the provider and fallback orders on
    shows and episodes (movies and movie sets ask TMDB only), plus the
    library's title mode for a show's or movie's title (a set's name has no
    title mode); an episode thumb depends on no setting;
    art both sites offer on the art source, the folder language and the
    fallback language, except key art, which has no text and so depends on
    the art source alone; fanart.tv-only art on the two languages; for every
    other field, one TMDB step, the folder language.
    """
    if field in RATING_FIELDS:
        inputs: dict[str, Any] = {
            "rating_source": settings.get("rating_source", FOLLOW_SCRAPER),
        }
    elif field == "mpaa":
        # The certification depends on the configured system and sources,
        # not on the folder language.
        inputs = {
            "country": settings.get("cert_country"),
            "prefix": settings.get("cert_prefix_override"),
            "sites": sorted(settings.get("cert_sites") or ()),
            "replace_foreign": bool(settings.get("cert_replace_foreign", True)),
            "not_found": settings.get("cert_not_found"),
        }
    elif field in _CHAIN_FIELDS:
        inputs = {
            "folder_language": folder_language,
            "fallback_language": fallback_language.strip(),
        }
        if media_type not in ("movie", "set"):
            inputs["text_source_order"] = settings.get("text_source_order", TEXT_FOLLOW_SCRAPER)
            inputs["fallback_order"] = settings.get("fallback_order", FALLBACK_TVDB_FIRST)
        # Only another mode is recorded: titles kept in the library's
        # language keep the fingerprint they were sampled under.
        title_mode = settings.get("title_mode", TITLE_LANGUAGE)
        if (field == "title" and media_type not in ("episode", "set")
                and title_mode != TITLE_LANGUAGE):
            inputs["title_mode"] = title_mode
    elif field == "thumb":
        inputs = {}
    elif field == "keyart":
        inputs = {"art_source": settings.get("art_source", "tmdb")}
    elif field in TMDB_ART_FIELDS:
        inputs = {
            "art_source": settings.get("art_source", "tmdb"),
            "folder_language": folder_language,
            "fallback_language": fallback_language.strip(),
        }
    elif field in FANART_ONLY_FIELDS:
        inputs = {
            "folder_language": folder_language,
            "fallback_language": fallback_language.strip(),
        }
    else:
        inputs = {"folder_language": folder_language}
    return json.dumps(inputs, sort_keys=True)


def _make_stats() -> dict[str, Any]:
    """Return a fresh stats dict."""
    return {
        "processed": 0,
        "skipped": 0,
        "updated": 0,
        "errors": 0,
        # Items skipped because their media could not be reached, and answered
        # field values not written because an NFO supplied the field.
        "unreachable": 0,
        # Items skipped because their media is gone from a readable folder.
        "gone": 0,
        "protected": 0,
        # Items skipped because their library, or the subfolder they are in,
        # is not included; and items whose file is in no library.
        "excluded": 0,
        "unmatched": 0,
        # Second Kodi entries for a file whose other entry holds the row.
        "duplicate": 0,
        # Items with no id a provider could be asked with, and none found:
        # Update now says there is nothing to look up.
        "no_ids": 0,
        # Fields left unchecked because a provider failed transiently, plus
        # items skipped while an id lookup, or Kodi's answer about the item a
        # tracker row records, was missing: Update now tells "could not
        # check" from "nothing changed" by it.
        "transient": 0,
        "fields": {},
        # True when the pass stopped before reaching the end of the library
        # (shutdown, or every provider disabled). The caller must not treat
        # such a pass as a completed cycle.
        "aborted": False,
        # True when a progress callback stopped the pass (the user pressed
        # Stop); unlike "aborted" this is not a failure.
        "stopped": False,
        # True when TheTVDB has rejected the add-on's credentials this cycle
        # (in this pass or an earlier one sharing the breaker), so the caller
        # can tell the user TVDB text is paused.
        "tvdb_auth_failed": False,
        "tmdb_answered": False,
        "tvdb_answered": False,
        # fanart.tv rejected the key this cycle / gave a real answer; the
        # art that needs it waits, so the caller tells the user.
        "fanart_auth_failed": False,
        "fanart_answered": False,
        # Movies the set pass moved out of a duplicate set (engine/sets.py).
        "moved": 0,
        # Movies in no set the set pass added to their collection's set, and
        # the sets it created for that.
        "joined": 0,
        "sets_created": 0,
    }


def _full_date(value: Any) -> bool:
    try:
        date.fromisoformat(str(value or ""))
    except ValueError:
        return False
    return True


def age_date(item: dict[str, Any], media_type: MediaType) -> str:
    """The date a field's age counts from: a show's newest episode date
    (``age_date``) when it has a full one, else the item's own release date.
    ``premiered`` itself is never replaced: it is a field metamender
    compares and writes."""
    newest = item.get("age_date")
    if _full_date(newest):
        return str(newest)
    return str(item.get(media_type.date_field) or "")


def running_show(
    item: dict[str, Any], media_type: MediaType, age: int | None, threshold: int
) -> bool:
    """A show still airing, young by its newest episode (``age`` from
    content_age_days): a field it was left without a next sample date is
    due again (maturity.apply_running_show)."""
    return (media_type is TVSHOW and _full_date(item.get("age_date"))
            and age is not None and age < threshold)


def content_age_days(
    item: dict[str, Any], media_type: MediaType, today: str
) -> int | None:
    """Age of the content in days from age_date(), or None if unknown.

    Uses a release date (premiered/firstaired, a show's newest episode),
    never dateadded. Returns None
    when the date is missing or not a full ISO date; a future date gives a
    negative age.
    """
    raw = age_date(item, media_type)
    if not raw or len(raw) < 10:
        return None
    try:
        return (date.fromisoformat(today) - date.fromisoformat(raw[:10])).days
    except ValueError:
        return None


def item_title(item: dict[str, Any], media_type: MediaType) -> str:
    """Build the display title for an item (logging/UI, not the tracker key).

    The tracker key is produced separately by compute_identity. Movies and TV
    shows use the title directly; episodes use "ShowTitle S01E02" format and
    seasons "ShowTitle S01".
    """
    if media_type is SEASON:
        return "{showtitle} S{season:02d}".format(
            showtitle=item.get("showtitle", ""), season=item.get("season", 0),
        )
    if media_type.name == "episode":
        return "{showtitle} S{season:02d}E{episode:02d}".format(
            showtitle=item.get("showtitle", ""),
            season=item.get("season", 0),
            episode=item.get("episode", 0),
        )
    return item.get("title", "")


def item_kodi_ids(
    item: dict[str, Any], media_type: MediaType,
) -> tuple[str | None, str | None, str | None, str | None]:
    """(tmdb, imdb, tvdb, untyped) ids as Kodi gives them: a season has its
    show's, a set its collection's TMDB id."""
    if media_type is SEASON:
        return item.get("show_tmdb_id"), None, item.get("show_tvdb_id"), None
    if media_type is SET:
        return item.get("collection_id"), None, None, None
    return extract_ids(item)


def _extract_fields(
    provider_data: dict[str, Any],
    gap_fields: list[str],
) -> dict[str, Any]:
    """Provider values for the requested fields, in the form Kodi stores.

    Skips "mpaa" (Phase 8) and the named-slot rating/votes (handled by
    build_ratings). Values are put in Kodi's stored form (kodi_form), then
    empty ones are dropped, runtime is converted
    minutes -> seconds, and firstaired is kept only as a full ISO date (bare
    years are dropped). Title and plot arrive from the provider chain, which
    never yields a placeholder title, so no placeholder check is needed here.

    The result is what would be written, so it is also what the write's
    provenance fingerprint is taken of. Whether a value is written at all is
    _plan_writes' decision.
    """
    fields: dict[str, Any] = {}

    for tmdb_key, kodi_key in _TMDB_TO_KODI.items():
        if kodi_key not in gap_fields:
            continue

        # Rating and votes are written via the named-slot ratings map
        # (see build_ratings + the scan write path), never as flat fields.
        if kodi_key in ("rating", "votes"):
            continue

        value = kodi_form(provider_data.get(tmdb_key))

        # Skip empty provider values
        if value is None:
            continue
        if isinstance(value, str) and value == "":
            continue
        if isinstance(value, list) and len(value) == 0:
            continue
        if isinstance(value, (int, float)) and value == 0:
            continue

        # Runtime: providers return minutes; Kodi stores seconds
        if kodi_key == "runtime":
            if not isinstance(value, (int, float)):
                continue
            value = int(value) * 60

        # firstaired: only write a full ISO date; skip bare-year values
        if kodi_key == "firstaired" and not (
            isinstance(value, str) and len(value) == 10
            and value[4] == "-" and value[7] == "-"
        ):
            continue

        fields[kodi_key] = value

    return fields


def _plan_writes(
    values: dict[str, Any],
    item: dict[str, Any],
    nfo_managed: bool,
    fs_map: dict[str, dict[str, Any]],
    identity: str,
    fill_only: frozenset[str] = frozenset(),
    written_fps: dict[str, str] | None = None,
    missing: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], set[str]]:
    """Split extracted values into (fields to write, fields Kodi already holds).

    Under the maturity model a non-final field is refreshed overwrite-on-diff:
    a differing value overwrites the current one, an identical value is never
    rewritten. On an NFO-managed item, and for a field in ``fill_only``,
    may_write decides with the field's stored provenance; a field it forbids
    is in neither result, so it gets no write and no source. ``written_fps``
    holds field_keep's written_fp of every non-rating field that has one,
    which outlives Reset tracker: a field whose current value still matches
    it is MetaMender's own, so it stays writable on an NFO item. An art
    field in ``missing`` holds a local file that no longer exists, which
    may_write takes as blank.
    """
    to_write: dict[str, Any] = {}
    held: set[str] = set()
    for f, value in values.items():
        current = item.get(f)
        if current is not None and current == value:
            held.add(f)
            continue
        protected = nfo_managed or f in fill_only
        written = (written_fps or {}).get(f) or fs_map.get(f, {}).get("written_value")
        if not may_write(protected, "" if f in missing else current, written):
            log.debug(
                "Field protected, value left as it is",
                event="scan.protected", identity=identity, field=f,
            )
            continue
        to_write[f] = value
    return to_write, held


def _parse_slots(raw: Any) -> dict[str, str]:
    """A rating row's JSON provenance; anything unreadable owns nothing."""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    if isinstance(parsed, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()
    ):
        return parsed
    return {}


def _owned_slots(
    fs_map: dict[str, dict[str, Any]],
    current_ratings: dict[str, Any],
) -> dict[str, str]:
    """Rating slots metamender wrote, from the JSON provenance on the rating
    and votes rows.

    The rows can disagree: only the due rating fields are recorded, so a row
    whose field is final or disabled keeps older JSON. Per slot, the
    fingerprint that matches the slot Kodi holds now wins, since that is the
    write that put it there; otherwise the rating row's. Unreadable JSON owns
    nothing, which protects every slot it would have named.
    """
    rows = [_parse_slots(fs_map.get(f, {}).get("written_value")) for f in ("rating", "votes")]
    owned: dict[str, str] = {}
    for slot in set(rows[0]) | set(rows[1]):
        claims = [r[slot] for r in rows if slot in r]
        entry = current_ratings.get(slot)
        held = slot_fingerprint(entry) if isinstance(entry, dict) else None
        owned[slot] = held if held in claims else claims[0]
    return owned


def blanked(item: dict[str, Any], field: str, fs: dict[str, Any]) -> bool:
    """Kodi holds an empty or placeholder value where metamender last wrote
    something else: a Kodi refresh or rescrape wiped the fill.

    A FINAL field is otherwise never looked at again, so the gap would stay.
    A field metamender never wrote (no provenance) is not "wiped", and one
    whose recorded value is the blank itself (metamender cleared it, or a
    refill found nothing) does not trigger again. Ratings are a slot map, not
    one value, and Kodi's refresh rewrites them rather than blanking them.
    """
    if field in RATING_FIELDS:
        return False
    written = fs.get("written_value")
    current = kodi_form(item.get(field))
    return written is not None and is_blank(current) and fingerprint(current) != written


def _reopened_fallbacks(
    item: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    rebaseline: set[str],
) -> set[str]:
    """Chain fields whose current value metamender filled from the fallback
    language and that are re-checked under changed settings.

    The chain is fill-only, so without this a value filled from an old
    fallback language would never give way to the new one. Only a value
    Kodi still holds exactly as written is reopened; one the user edited
    stays fill-only.
    """
    reopened: set[str] = set()
    for f in rebaseline & _CHAIN_FIELDS:
        fs = fs_map.get(f) or {}
        written = fs.get("written_value")
        if (
            fs.get("from_fallback") and written is not None
            and fingerprint(kodi_form(item.get(f))) == written
        ):
            reopened.add(f)
    return reopened


def _resolve_fields(
    ctx: _ScanCtx,
    item: dict[str, Any],
    identity: str,
    primary: _Primary,
    ids: _Ids,
    folder_lang: str,
    fallback_lang: str,
    fields: list[str],
    reopened: set[str],
    english: set[str],
    missing: set[str],
) -> tuple[dict[str, FieldOutcome], dict[str, Any], dict[str, str | None]]:
    """Per-field verdicts for the non-rating fields.

    A field in ``reopened`` runs its chain as if empty, so a fallback step may
    replace its current value (see _reopened_fallbacks). An art field in
    ``english`` may take the English last resort (artpick.english_allowed); one in
    ``missing`` (its local file no longer exists) is picked as if empty.

    Returns (outcomes keyed by Kodi field, provider values keyed by TMDB key
    for _extract_fields, winning provider per Kodi field).
    """
    outcomes: dict[str, FieldOutcome] = {}
    values: dict[str, Any] = {}
    providers: dict[str, str | None] = {}
    text = _TextSources(ctx, item, identity, primary, ids, fallback_lang)
    tmdb_transient = primary.tmdb is TRANSIENT
    tmdb_data = {} if tmdb_transient or not primary.tmdb else primary.tmdb

    for f in fields:
        if f in RATING_FIELDS or f == "mpaa":
            # Ratings and certifications have their own producers.
            continue
        key = _KODI_TO_TMDB.get(f, f)
        if f == "title" and ctx.media_type is SET:
            # The collection's name, picked from its translations by
            # _fetch_set; the library's title mode does not apply.
            value = None if tmdb_transient else tmdb_data.get("title") or None
            outcome = FieldOutcome(
                transient=tmdb_transient, value=value,
                from_fallback=bool(value and tmdb_data.get("title_from_fallback")),
            )
            provider = None if value is None else "tmdb"
        elif (f == "title" and ctx.media_type.name != "episode"
                and ctx.title_mode == TITLE_ORIGINAL):
            # The original title is the same whatever language was asked for,
            # so it needs no language chain and no fallback.
            value = None if tmdb_transient else tmdb_data.get("original_title") or None
            outcome = FieldOutcome(transient=tmdb_transient, value=value, from_fallback=False)
            provider = None if value is None else "tmdb"
        elif f in _CHAIN_FIELDS:
            current = None if f in reopened else item.get(f)
            outcome, provider = _text_chain(ctx, text, f, folder_lang, fallback_lang, current)
        elif f in ART_FIELDS:
            current_art = "" if f in missing else str(item.get(f) or "")
            outcome, provider = resolve_art(
                ctx, text, primary, ids, identity, f, folder_lang, fallback_lang,
                current_art, f in english,
            )
        else:
            value = None if tmdb_transient else tmdb_data.get(key)
            outcome = FieldOutcome(transient=tmdb_transient, value=value, from_fallback=False)
            provider = None if is_empty(value) else "tmdb"
        outcomes[f] = outcome
        providers[f] = provider
        if outcome.value is not None:
            values[key] = outcome.value
    return outcomes, values, providers


def _write_fields(
    ctx: _ScanCtx,
    kodi_id: Any,
    title: str,
    identity: str,
    fields_to_write: dict[str, Any],
    stats: dict[str, Any],
) -> set:
    """Write fields to Kodi and count stats. Returns the set of fields written
    this pass (empty if the write failed or there was nothing to write).

    Field facts (fetch_count, next_retry, source, vote_count) are recorded by the
    caller via tracker.record_field_fetch, not here.
    """
    ratings_written = "ratings" in fields_to_write
    write_succeeded = False

    if fields_to_write:
        write_succeeded = kodi.update_item(kodi_id, ctx.media_type, title, **fields_to_write)
        if write_succeeded:
            stats["updated"] += 1
            for field_name in fields_to_write:
                stats["fields"][field_name] = stats["fields"].get(field_name, 0) + 1
            log.info(
                "Item updated",
                event="scan.updated", title=title, identity=identity,
                media_type=ctx.media_type.name,
                fields_written=list(fields_to_write.keys()),
            )
        else:
            stats["errors"] += 1

    written: set[str] = set()
    if write_succeeded:
        written = set(fields_to_write.keys())
        if ratings_written:
            written.update({"rating", "votes"})
            written.discard("ratings")
    return written


def _field_reason(
    f: str,
    written: set[str],
    held: set[str],
    extracted: dict[str, Any],
    nfo_managed: bool,
    item: dict[str, Any],
    cert_kept: bool,
) -> str:
    """Why an answered field is as it is after this scan, as the scan acted.

    A value _plan_writes dropped was protected by the NFO or by the folder's
    fill-only rule. A certification the chain left in Kodi (an NFO's, or a
    foreign one while replacing is off) reaches no plan: it is the NFO's on
    an NFO item, otherwise Kodi's value kept as it is. Ratings are a slot
    map that never reaches the plan either: nothing written means Kodi's
    slots stand, or there were none to write.
    """
    if f in written:
        return REASON_UPDATED
    if f in held:
        return REASON_UNCHANGED
    if f in extracted:
        return REASON_NFO if nfo_managed else REASON_FILL_ONLY
    if f == "mpaa" and cert_kept:
        return REASON_NFO if nfo_managed else REASON_UNCHANGED
    # build_ratings returns no map both when Kodi's slots already hold the
    # answer and when there was nothing to write, so slots in Kodi are read
    # as "unchanged" and none as "nothing".
    if f in RATING_FIELDS and item.get("ratings"):
        return REASON_UNCHANGED
    return REASON_NOTHING


def folder_language_rules(
    folder_language: str, ui_language: str,
) -> tuple[str, frozenset[str]]:
    """(the language an item is fetched in, the fields that only fill an
    empty slot there). A folder without a configured language is fetched in
    Kodi's interface language, a guess, so its text and its art with text
    only fill empty fields. Key art has no text, so it is not held back.
    The Choose image picker reads a slot by the same rule."""
    if folder_language:
        return folder_language, frozenset()
    return ui_language, LANGUAGE_FIELDS.union(TEXT_ART_FIELDS)


def item_nfo_state(media_type: MediaType, item: dict[str, Any]) -> str:
    """The item's NFO state (data.nfo). A season has no NFO of its own: its
    show's tvshow.nfo governs it, ``file`` being the show's folder. Nor has
    a set: it is NFO-managed when all its ``member_files`` are. The Choose
    image picker reads a slot's protection by the same rule."""
    if media_type is SET:
        return set_nfo_state(tuple(item.get("member_files") or ()))
    kind = "tvshow" if media_type is SEASON else media_type.name
    return nfo_state(kind, str(item.get("file") or ""))


def image_languages(language: str, fallback_lang: str) -> tuple[str, ...]:
    """The languages to ask images in: the folder's, then its fallback when
    different, then English for the last resort (textless ones always come
    along)."""
    codes = [image_language(language)]
    if fallback_lang.strip():
        codes.append(image_language(fallback_lang))
    codes.append(ENGLISH)
    return tuple(dict.fromkeys(codes))


def _art_reason(
    tracker: TrackerDB, media_type: str, identity: str, field: str,
    fs_map: dict[str, dict[str, Any]], reason: str,
) -> None:
    """Record why an art field is left alone, unless already recorded: a
    gated field is met again on every scan."""
    if (fs_map.get(field) or {}).get("last_reason") != reason:
        tracker.record_field_reason(media_type, identity, field, reason)


def _gate_art(
    tracker: TrackerDB,
    media_type: str,
    identity: str,
    item: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    decisions: dict[str, str],
    missing: set[str],
    keep: dict[str, dict[str, Any]],
    set_folders: SetFolders,
) -> None:
    """Take the art fields MetaMender may not touch out of ``decisions``
    (artpick.slot_verdict) before anything is fetched, and record why. A field in
    ``missing`` holds a local file that no longer exists, fair game.

    The URL Kodi holds at MetaMender's first look is stored as first seen,
    so a poster changed since, and not by MetaMender, is recognised as the
    user's choice and locked for good. A gated field is never sampled, so
    it does not settle into FINAL and is met here on every scan. A FINAL
    field is not looked at: nothing would be fetched for it anyway.

    A movie set's name follows the same first-seen / last-written rule
    (art.name_gate); its name at first look is also a known name of the
    collection, so a set Kodi makes under it later counts as a duplicate.
    """
    gated = [f for f in sorted(ART_FIELDS & decisions.keys()) if decisions[f] != FINAL]
    name = media_type == SET.name and decisions.get("title", FINAL) != FINAL
    if not gated and not name:
        return
    if name:
        _gate_set_name(tracker, identity, item, fs_map, decisions, keep, set_folders)
    for f in gated:
        current = kodi_form(item.get(f) or "")
        current_fp = fingerprint(current)
        first_fp = tracker.get_first_fp(media_type, identity, f)
        if first_fp is None:
            tracker.set_first_fp(media_type, identity, f, current_fp)
        written_fp = written_fp_for(keep.get(f) or {}, fs_map.get(f) or {})
        verdict = slot_verdict(f, current, first_fp, written_fp, f in missing, protected=False)
        if verdict is None:
            continue
        del decisions[f]
        if verdict == GATE_CHANGED:
            tracker.set_locked(media_type, identity, f, True)
            reason = REASON_CHANGED_OUTSIDE
        else:
            reason = REASON_LOCAL_ART if verdict == GATE_LOCAL else REASON_OTHER_ART
        _art_reason(tracker, media_type, identity, f, fs_map, reason)
        log.debug(
            "Art left as it is", event="scan.art_gated", identity=identity,
            field=f, verdict=verdict,
        )


def _gate_set_name(
    tracker: TrackerDB,
    identity: str,
    item: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    decisions: dict[str, str],
    keep: dict[str, dict[str, Any]],
    set_folders: SetFolders,
) -> None:
    """_gate_art's rule for a movie set's name: a name changed outside
    MetaMender since its first look is the user's, locked for good. A name
    that has a subfolder in the movie set information folder is kept too,
    but not locked: the set follows TMDB again once the folder is gone."""
    current = kodi_form(item.get("title") or "")
    current_fp = fingerprint(current)
    first_fp = tracker.get_first_fp(SET.name, identity, "title")
    if first_fp is None:
        tracker.set_first_fp(SET.name, identity, "title", current_fp)
        tracker.add_set_names(identity, [current])
    written_fp = written_fp_for(keep.get("title") or {}, fs_map.get("title") or {})
    if name_gate(current_fp, first_fp, written_fp) is None:
        if current and set_folders.first([current]) == current:
            del decisions["title"]
            _art_reason(tracker, SET.name, identity, "title", fs_map, REASON_SET_FOLDER)
            log.debug("Set name left as it is", event="scan.art_gated",
                      identity=identity, field="title", verdict=REASON_SET_FOLDER)
        return
    del decisions["title"]
    tracker.set_locked(SET.name, identity, "title", True)
    _art_reason(tracker, SET.name, identity, "title", fs_map, REASON_CHANGED_OUTSIDE)
    log.debug("Set name left as it is", event="scan.art_gated", identity=identity,
              field="title", verdict=GATE_CHANGED)


def _rebaseline_art(
    tracker: TrackerDB, media_type: str, identity: str, item: dict[str, Any],
) -> None:
    """Take the art Kodi holds now as first seen in every slot the user did
    not lock. After a Kodi re-add the slots hold the scraper's art, which
    _gate_art would otherwise take for a change made outside MetaMender and
    lock for good. Only the slots the listing carries: without the art map
    there is nothing to compare against."""
    locked = tracker.locked_fields(media_type, identity)
    for f in sorted((ART_FIELDS & item.keys()) - locked):
        tracker.set_first_fp(media_type, identity, f, fingerprint(kodi_form(item.get(f) or "")))


def _readd_due(
    item: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    decisions: dict[str, str],
    keep: dict[str, dict[str, Any]],
) -> set[str]:
    """The fields of a re-added item whose value MetaMender wrote and Kodi
    no longer holds: its scraper put its own value there. MetaMender's own
    is recognised by field_keep's written_fp first, which outlives Reset
    tracker, else field_status's written_value. Rating and votes hold a map
    of per-slot fingerprints: they are due when a slot MetaMender wrote
    differs; a slot it never wrote does not count. A field MetaMender never
    wrote, and one already due (its schedule, changed settings), is left to
    its own decision. ``decisions`` holds only fields the user did not
    lock."""
    ratings = item.get("ratings") or {}
    ratings_differ: bool | None = None
    due: set[str] = set()
    for f, decision in decisions.items():
        if decision == FETCH_NOW:
            continue
        fs = fs_map.get(f) or {}
        if f in RATING_FIELDS:
            if ratings_differ is None:
                ratings_differ = any(
                    (slot_fingerprint(ratings[slot]) if isinstance(ratings.get(slot), dict)
                     else None) != fp
                    for slot, fp in _owned_slots(fs_map, ratings).items()
                )
            differs = ratings_differ and bool(_parse_slots(fs.get("written_value")))
        else:
            written = written_fp_for(keep.get(f) or {}, fs)
            current = kodi_form(item.get(f) or "") if f in ART_FIELDS else kodi_form(item.get(f))
            differs = written is not None and fingerprint(current) != written
        if differs:
            due.add(f)
    return due


def _drop_protected_art(
    tracker: TrackerDB,
    media_type: str,
    identity: str,
    item: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    decisions: dict[str, str],
    protected: frozenset[str],
    reason: str,
    missing: set[str],
    keep: dict[str, dict[str, Any]],
) -> None:
    """Take out the ``protected`` art fields (all of them on an NFO item,
    the fill-only ones in a folder without a language) that _plan_writes
    would refuse to write (protect.may_write: neither empty nor a
    placeholder, nor MetaMender's own), so no request is made for them.
    MetaMender's own is recognised as _gate_art does, by field_keep's
    written_fp first, which outlives Reset tracker. A local file that no
    longer exists (``missing``) counts as empty."""
    fields = [f for f in sorted(ART_FIELDS & protected & decisions.keys())
              if decisions[f] != FINAL]
    for f in fields:
        current = kodi_form(item.get(f) or "")
        written_fp = written_fp_for(keep.get(f) or {}, fs_map.get(f) or {})
        if not protected_refused(current, written_fp, f in missing):
            continue
        del decisions[f]
        _art_reason(tracker, media_type, identity, f, fs_map, reason)


def _keep_originals(
    tracker: TrackerDB,
    media_type: str,
    identity: str,
    item: dict[str, Any],
    written: set[str],
    fields_to_write: dict[str, Any],
    fs_map: dict[str, dict[str, Any]],
    missing: set[str],
    keep: dict[str, dict[str, Any]],
) -> None:
    """Keep the value each written field held before this scan replaced it,
    unless that value was metamender's own (its fingerprint is the one
    metamender last wrote: field_keep's written_fp, which survives Reset
    tracker, else field_status's written_value): then the kept original,
    from before metamender's first write, stays. A scraper's or user's
    value since then replaces it. A field filled from empty keeps "" or []
    by the written value's type, so Restore can clear it. Rating slots get
    no original: the scraper's slots stay beside metamender's. A local file
    that no longer exists (``missing``) is always kept: MetaMender never
    writes a local path, so a matching fingerprint is only the record of an
    earlier refill that found nothing."""
    fields = sorted(written - RATING_FIELDS)
    for f in fields:
        current = kodi_form(item.get(f))
        ours = written_fp_for(keep.get(f) or {}, fs_map.get(f) or {})
        if f not in missing and fingerprint(current) == ours:
            continue
        if current is None:
            current = [] if isinstance(fields_to_write.get(f), list) else ""
        tracker.keep_original(media_type, identity, f, current)


def _checked_recently(check: tuple[str, str] | None, path_fp: str, today: str) -> bool:
    """The slot's file was found under this same path within
    LOCAL_ART_RECHECK_DAYS."""
    if check is None or check[0] != path_fp:
        return False
    try:
        age = date.fromisoformat(today) - date.fromisoformat(check[1])
    except (TypeError, ValueError):
        return False
    return age.days < LOCAL_ART_RECHECK_DAYS


def _check_local_art(
    tracker: TrackerDB,
    media_type: str,
    identity: str,
    item: dict[str, Any],
    fields: list[str],
    check_now: bool,
    today: str,
    missing_folders: set[str],
) -> tuple[set[str], set[str]]:
    """Check the local art files of ``fields`` (the ticked, unlocked ones)
    and return (missing, unreachable).

    A file found to exist is checked again LOCAL_ART_RECHECK_DAYS later under
    the same path; ``check_now`` (Update now, a manual scan) ignores that,
    as does a file in one of ``missing_folders`` (the pass's folders in
    which a file was found missing, added to here): files deleted in bulk
    are all seen in one scan instead of over a week. Missing and
    unreachable answers are not remembered, so they are asked again next
    scan. Web links are never checked. None of this touches a
    field's clock: a file on disk is not a provider answer.

    A set has no video of its own (its ``file`` only stands for its library),
    so its art is judged by the art's folder alone.
    """
    missing: set[str] = set()
    unreachable: set[str] = set()
    media_path = "" if media_type == SET.name else str(item.get("file") or "")
    for f in sorted(ART_FIELDS.intersection(fields)):
        current = kodi_form(item.get(f) or "")
        path = unwrap(current)
        if classify(path) != LOCAL:
            continue
        path_fp = fingerprint(current)
        folder = _split(path)[0]
        if not check_now and folder not in missing_folders and _checked_recently(
                tracker.get_art_check(media_type, identity, f), path_fp, today):
            continue
        state = local_art_state(path, media_path)
        log.debug("Local art checked", event="scan.local_art", state=state, field=f,
                  identity=identity)
        if state == EXISTS:
            tracker.set_art_check(media_type, identity, f, path_fp, today)
        elif state == MISSING:
            missing.add(f)
            missing_folders.add(folder)
        else:
            unreachable.add(f)
    return missing, unreachable


def _yield_to_playback(ctx: _ScanCtx, monitor: Any, processed: int) -> None:
    """Pause the scan while a video is playing, resume when it stops."""
    if monitor is None or not xbmc.getCondVisibility("Player.HasVideo"):
        return
    log.info(
        "Scan paused, video playing",
        event="scan.pause", media_type=ctx.media_type.name, processed=processed,
    )
    while (xbmc.getCondVisibility("Player.HasVideo")
           and not monitor.abortRequested()):
        if monitor.waitForAbort(10):
            break
    if not monitor.abortRequested():
        log.info(
            "Scan resumed, playback stopped",
            event="scan.resume", media_type=ctx.media_type.name,
        )


def _stop_requested() -> bool:
    """The user chose Stop scan (service/stopscan.py sets the property)."""
    return xbmcgui.Window(KODI_HOME_WINDOW_ID).getProperty(STOP_SCAN_PROPERTY) == "1"


def _browsing(idle_seconds: int) -> bool:
    # The idle time comes first: it is lock-free, while getCurrentWindowId
    # takes Kodi's graphics lock and so waits out a list reload.
    return (xbmc.getGlobalIdleTime() < idle_seconds
            and xbmcgui.getCurrentWindowId() == VIDEO_NAV_WINDOW)


def _hold_while_browsing(media_type: MediaType, monitor: Any,
                         idle_seconds: int = BROWSE_IDLE_SECONDS) -> None:
    """Hold the next Kodi write while the user is browsing the video library.

    Kodi reloads the active window's list after every JSON-RPC library write,
    so writing while the Videos window is in use keeps the list the user is
    looking at reloading. The hold ends when the user has been idle for
    ``idle_seconds``, leaves the Videos window, or Kodi quits. A background
    scan waits BROWSE_IDLE_SECONDS; Update now only UPDATE_NOW_IDLE_SECONDS,
    long enough for the next key press to reach its progress window.
    """
    if monitor is None or not _browsing(idle_seconds):
        return
    started = time.monotonic()
    while (_browsing(idle_seconds) and not monitor.abortRequested()
           and not _stop_requested()):
        if monitor.waitForAbort(2):
            break
    log.debug(
        "Write held while browsing",
        event="scan.browse_hold", media_type=media_type.name,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _set_pass_stop(
    monitor: Any, reset: bool, stats: dict[str, Any],
) -> Callable[[], bool]:
    """The check sets.prepare_sets runs between TMDB lookups: True on
    shutdown or Stop scan (recorded in ``stats`` as the scan loop does).
    Update now (``reset``) ignores Stop scan. A lookup writes nothing to the
    library, so it does not hold while the user browses."""
    def stop() -> bool:
        if monitor is not None and monitor.abortRequested():
            log.info("Scan interrupted by shutdown", event="scan.abort",
                     media_type=SET.name, processed=0)
            stats["aborted"] = True
            return True
        if not reset and _stop_requested():
            log.info("Scan stopped by the user", event="scan.stopped",
                     media_type=SET.name, processed=0)
            stats["stopped"] = True
            stats["aborted"] = True
            return True
        return False
    return stop


def _before_set_move(
    monitor: Any, reset: bool, stats: dict[str, Any],
) -> Callable[[], bool]:
    """The check sets.prepare_sets runs before moving a movie between sets
    or into one: False on shutdown or Stop scan (_set_pass_stop), otherwise
    it holds while the user browses the video library. A move rewrites the
    library like any scan write. Update now (``reset``) holds only while
    keys are pressed."""
    stop = _set_pass_stop(monitor, reset, stats)

    def check() -> bool:
        # The hold ends on shutdown and on Stop scan too, so both are
        # checked after it.
        _hold_while_browsing(
            SET, monitor, UPDATE_NOW_IDLE_SECONDS if reset else BROWSE_IDLE_SECONDS)
        return not stop()
    return check


def _cert_config(
    media_type: MediaType,
    enabled_fields: frozenset[str],
    settings: dict[str, Any],
    breaker: CircuitBreaker,
    monitor: Any,
    gate: SiteGate | None,
) -> _CertConfig | None:
    """A library's certification settings, or None when certifications are
    off for it. A configured country without a usable preset turns them off
    for the library's items with one ERROR, rather than writing ratings from
    a wrong system."""
    if "mpaa" not in enabled_fields or media_type.name not in ("movie", "tvshow"):
        return None
    country = settings.get("cert_country")
    preset = load_preset(country) if country else None
    if preset is None:
        log.error(
            "Certifications skipped: no country preset applies",
            event="scan.cert_unavailable", country=country, media_type=media_type.name,
        )
        return None
    override = settings.get("cert_prefix_override")
    prefix = preset.prefix if override is None else sanitize_prefix(override, preset.prefix)
    return _CertConfig(
        preset=preset,
        prefix=prefix,
        replace_foreign=bool(settings.get("cert_replace_foreign", True)),
        not_found=settings.get("cert_not_found") or None,
        gate=gate or SiteGate(frozenset(settings.get("cert_sites") or ()), breaker, monitor),
    )


def _resolve_cert(
    cfg: _CertConfig,
    item: dict[str, Any],
    identity: str,
    primary: _Primary,
    ids: _Ids,
    fs: dict[str, Any],
    keep_entry: dict[str, Any],
    media_type: str,
    due: bool,
    recheck: bool,
    nfo_managed: bool,
) -> tuple[CertAnswer, str | None]:
    """The certification answer for the item and the value to plan, if any.

    An NFO's certification, which may not be replaced, costs no lookups. A
    rating already in the configured system is kept (only its prefix is
    normalized); a foreign one is kept when replacing is off; otherwise the
    chain runs, with the sites only when the field itself is due. The
    not-found value fills an empty field on the last of the monthly rechecks,
    never a rating, and metamender's own placeholder follows the not-found
    setting when that changes.
    """
    preset = cfg.preset
    current = str(item.get("mpaa") or "")
    written = written_fp_for(keep_entry, fs)
    ours = written is not None and fingerprint(kodi_form(current)) == written
    placeholder = ours and fs.get("source") == "fallback"
    # A derived rating metamender wrote is in the configured system too, but
    # it is not the item's own: it stays on its monthly rechecks.
    ours_derived = ours and bool(fs.get("from_fallback"))
    state = classify_current(current, preset.valid, cfg.prefix, preset.country, placeholder,
                             canonical=preset.canonical)
    if nfo_managed and not may_write(True, current, written):
        answer, value = CertAnswer(REAL, None, "kodi"), None
    elif state == OWN and not ours_derived:
        bare = preset.canonical(_own_bare(current, cfg.prefix))
        answer, value = CertAnswer(REAL, bare, "kodi"), format_mpaa(bare, cfg.prefix)
    elif state == FOREIGN and not cfg.replace_foreign:
        answer, value = CertAnswer(REAL, None, "kodi"), None
    else:
        tmdb = primary.tmdb
        certs = TRANSIENT if tmdb is TRANSIENT else ((tmdb or {}).get("certifications") or {})
        query = CertQuery(
            title=str(item.get("title") or ""),
            original_title=str(item.get("originaltitle") or ""),
            year=_premiered_year(item),
            media_type=media_type,
            imdb_id=ids.imdb,
            tmdb_certs=certs,
        )
        answer = resolve_certification(query, preset, cfg.gate if due else None)
        value = format_mpaa(answer.rating, cfg.prefix) if answer.rating else None
        if answer.kind == NONE and state == PLACEHOLDER:
            # Reached through a settings change: the placeholder becomes the
            # current not-found value, or goes when that is switched off.
            if cfg.not_found:
                answer, value = CertAnswer(REAL, cfg.not_found, "fallback"), cfg.not_found
            else:
                value = ""
        elif (answer.kind == NONE and state == BLANK and cfg.not_found and recheck
                and int(fs.get("fallback_checks") or 0) >= FALLBACK_RECHECKS - 1):
            answer, value = CertAnswer(REAL, cfg.not_found, "fallback"), cfg.not_found
    log.debug(
        "Certification resolved", event="scan.cert", identity=identity,
        kind=answer.kind, source=answer.source, rating=answer.rating,
    )
    return answer, value


def _own_bare(current: str, prefix: str) -> str:
    """The bare rating of a value already in the configured system."""
    custom = prefix.strip()
    stripped = current.strip()
    if custom and stripped.lower().startswith(custom.lower()):
        return stripped[len(custom):].strip()
    return parse_mpaa(current)[1]


def candidate_fields(media_type: MediaType, enabled_fields: frozenset[str]) -> list[str]:
    """Fields this pass manages: enabled, backfilled for the media type, and
    known to the providers. An episode's title is enabled as "title", a show's
    or movie's as "main_title", since they have separate toggles. A set's
    name and plot come with the Movie sets tick alone, its art with that tick
    and the art's own."""
    if media_type is SET:
        if "movie_set" not in enabled_fields:
            return []
        return sorted({"plot", "title"} | (enabled_fields & SET.backfill_fields & ART_FIELDS))
    fields = (
        {_TMDB_TO_KODI.get(k, k) for k in _TMDB_TO_KODI}
        & enabled_fields & media_type.backfill_fields
    )
    if media_type.name != "episode":
        fields.discard("title")
        if "main_title" in enabled_fields and "title" in media_type.backfill_fields:
            fields.add("title")
    return sorted(fields)


def item_fields(candidates: list[str], media_type: MediaType, identity: str) -> list[str]:
    """The pass's fields for one item. A show or movie keyed on its title
    ("title (year)", no tmdb or imdb id) does not get its title managed: a
    new title would make it a new tracker item. A set's identity is its
    collection, which a new name does not change."""
    if media_type.name in ("episode", "set") or identity.startswith(("tmdb:", "imdb:")):
        return candidates
    return [f for f in candidates if f != "title"]


def _needed_providers(media_type: MediaType, candidates: list[str]) -> list[str]:
    """Providers the pass can still make progress with. TMDB always; TVDB
    when a show or episode text field it supplies is managed. The IMDb store
    has no breaker, so it never stops a pass. A movie set's text comes from
    TMDB alone."""
    needed = ["tmdb"]
    if media_type.name not in ("movie", "set") and _CHAIN_FIELDS & set(candidates):
        needed.append("tvdb")
    return needed


@dataclass(frozen=True)
class Resolved:
    """The tracker row an item uses, and what the row's recorded Kodi id
    said about it."""

    identity: str
    # The row's recorded Kodi id when Kodi re-added this item: that id is
    # gone, or names another item, so this item took the row over.
    readded_from: int | None = None
    # Another Kodi entry for the same file keeps the row; this one is
    # skipped without touching it.
    duplicate_of: int | None = None
    # Kodi did not answer about the recorded id, so whether this is a re-add
    # is unknown; the item waits for a scan that can tell.
    unchecked: bool = False


def _twin_entries(
    items: list[dict[str, Any]], media_type: MediaType,
) -> dict[tuple[str, str], list[int]]:
    """The Kodi ids of the listed entries that share an identity and a file
    (Kodi holds the file twice), by (identity, file). A file listed once is
    left out."""
    by_key: dict[tuple[str, str], list[int]] = {}
    for item in items:
        file_path = item.get("file") or ""
        identity = compute_identity(item, media_type) if file_path else ""
        if identity:
            by_key.setdefault((identity, file_path), []).append(
                item.get(media_type.kodi_id_field, 0))
    return {key: ids for key, ids in by_key.items() if len(ids) > 1}


def _shared_identities(items: list[dict[str, Any]], media_type: MediaType) -> frozenset[str]:
    """The identities that listed entries with more than one distinct file
    compute: such an identity is a genuine duplicate, whose ``|<file>`` rows
    stay duplicates (TrackerDB.adopt_episode_key's ``sole``)."""
    files: dict[str, set[str]] = {}
    for item in items:
        identity = compute_identity(item, media_type)
        if identity:
            files.setdefault(identity, set()).add(str(item.get("file") or ""))
    return frozenset(identity for identity, paths in files.items() if len(paths) > 1)


@dataclass(frozen=True)
class _EpisodeKeys:
    """What a pass's listing tells the episode-key rename. ``listed`` is the
    Kodi ids of a full pass's listing, None on a targeted or library-event
    pass, which sees only some entries; ``shared`` is _shared_identities of
    a full pass."""

    listed: frozenset[int] | None = None
    shared: frozenset[str] = frozenset()

    def sole(self, identity: str) -> bool:
        """Whether no other listed entry with another file computes
        ``identity``; only a full pass can tell."""
        return self.listed is not None and identity not in self.shared


def _old_episode_keys(item: dict[str, Any], show_contexts: dict[int, ShowContext]) -> list[str]:
    """Plain keys the episode had before its show key: ``"<showtitle> SxxEyy"``,
    and the same numbers under the show's TheTVDB key when its key is TMDB's
    (a show that gained a TMDB id)."""
    numbers = "S{:02d}E{:02d}".format(int(item.get("season", 0) or 0),
                                      int(item.get("episode", 0) or 0))
    keys = []
    showtitle = str(item.get("showtitle") or "")
    if showtitle:
        keys.append("{} {}".format(showtitle, numbers))
    context = show_contexts.get(int(item.get("tvshowid") or -1))
    if context is not None and context.show_key.startswith("tmdb:") and context.tvdb:
        keys.append("tvdb:{}/{}".format(context.tvdb, numbers))
    return keys


def _adopt_replaced_file(
    tracker: TrackerDB, item: dict[str, Any], identity: str, kodi_id: Any,
    show_contexts: dict[int, ShowContext],
    cache: dict[int, tuple[str, dict[str, Any] | None]], episode_keys: _EpisodeKeys,
) -> bool:
    """Move the old plain row of an episode whose file was replaced before
    its first scan under its show key to ``identity``. With a new Kodi id the
    row's id must be known to be gone (absent from a full pass's listing, or
    answered gone by Kodi), and the scan then hands the row on as a re-add.
    A row under this item's own Kodi id is the same entry, whose file Kodi
    changed in place: a reused id would carry another show's key, which
    _old_episode_keys never produces. Returns True when Kodi did not answer,
    so the item is left unchecked."""
    orphan = tracker.episode_key_orphan(_old_episode_keys(item, show_contexts))
    if orphan is None:
        return False
    old_identity, old_kodi_id = orphan
    if old_kodi_id is not None and old_kodi_id != kodi_id:
        if episode_keys.listed is not None:
            if old_kodi_id in episode_keys.listed:
                return False
            # Absent from the full listing: the re-add check below needs
            # no call to know it.
            cache.setdefault(old_kodi_id, (ITEM_GONE, None))
        else:
            status, _other = _cached_lookup(tracker, EPISODE, old_kodi_id, show_contexts, cache)
            if status == ITEM_FAILED:
                return True
            if status != ITEM_GONE:
                return False
    tracker.adopt_episode_key(identity, kodi_id, str(item.get("file") or ""),
                              old_identity=old_identity)
    return False


class _NewestEpisodes:
    """Each show's newest episode date in Kodi for a TVSHOW pass, read when
    the first show needs it: one listing of every show's on a listed pass,
    one query per show on a targeted one. A failed read is logged once and
    not retried in the pass; the shows then have no date."""

    def __init__(self, whole_library: bool) -> None:
        self._whole_library = whole_library
        self._dates: dict[int, str] = {}
        self._asked: set[int | None] = set()
        self._failed = False

    def date_for(self, tvshowid: int) -> str | None:
        """The show's newest episode date, None when it has none or Kodi
        could not answer."""
        key = None if self._whole_library else tvshowid
        if not self._failed and key not in self._asked:
            self._asked.add(key)
            try:
                self._dates.update(kodi.newest_episode_dates(key))
            except KodiQueryError:
                # kodi logged the failed query; the pass goes on.
                self._failed = True
                log.warning(
                    "Newest episode dates unavailable, shows age from their first air date",
                    event="scan.decorate_failed", tvshowid=key,
                )
        return self._dates.get(tvshowid)


def _resolve_identity(
    tracker: TrackerDB, media_type: MediaType, item: dict[str, Any], kodi_id: Any,
    show_contexts: dict[int, ShowContext], cache: dict[int, tuple[str, dict[str, Any] | None]],
    twins: dict[tuple[str, str], list[int]] | None = None,
    episode_keys: _EpisodeKeys | None = None,
) -> Resolved:
    """The tracker row for this Kodi item: its ``<identity>|<file>`` row when
    it has one, else compute_identity's.

    Two items can compute one identity, such as two files of a movie that
    both carry its tmdb id. Sharing a row would let the first mark it
    processed for the cycle and the second never be scanned, so the item
    that does not hold the plain row gets ``<identity>|<file>``, and keeps
    it. The holder of either row is the item whose Kodi id the row records;
    when that is not this item, Kodi is asked about it:

    - It computes this identity for this same file: Kodi lists the file
      twice. The recorded entry keeps the row and this one is a duplicate.
      ``twins`` (the scan's listing, _twin_entries) answers that without a
      call, and decides who takes over when the recorded id is gone: the
      lowest listed id, whatever order the listing comes in.
    - It computes this identity for another file: a second copy, which gets
      ``<identity>|<file>`` (scan.duplicate_identity).
    - It is gone, or names another item: Kodi re-added this item (a file
      upgrade, a refresh, a rebuilt library). This item takes the row over
      and the answer carries the recorded id as ``readded_from``.
    - The query failed: nothing is known, so the answer is ``unchecked``
      and the scan leaves the item and the row alone until it can tell.

    An episode's row first moves to its key under the show key when it is
    still under an older one (TrackerDB.adopt_episode_key, with
    ``episode_keys`` telling a full pass's listing), the own ``|<file>``
    key before the plain one.

    Answers are kept in ``cache`` by Kodi id for the scan, so a holder many
    items point at is asked about once. Kodi gives a season or an episode
    no show ids, so the holder gets them from its show's context in
    ``show_contexts``, as the listing did for this item; a season holder has
    no file either, so it is never taken for a second entry of the same file.
    """
    identity = compute_identity(item, media_type)
    file_path = item.get("file", "")
    own = "{}|{}".format(identity, file_path)
    keys = episode_keys or _EpisodeKeys()
    if media_type is EPISODE:
        sole = keys.sole(identity)
        tracker.adopt_episode_key(own, kodi_id, file_path, sole)
        tracker.adopt_episode_key(identity, kodi_id, file_path, sole)
    row_identity = own
    row = tracker.get_item(media_type.name, own)
    if row is None:
        if media_type is not EPISODE:
            # An id written back to Kodi (_enrich_imdb_id) changes the
            # identity the item computes; keep its tracker row under the new one.
            tracker.adopt_identity(media_type.name, identity, kodi_id)
        row_identity = identity
        row = tracker.get_item(media_type.name, identity)
        if row is None and media_type is EPISODE:
            if _adopt_replaced_file(tracker, item, identity, kodi_id,
                                    show_contexts, cache, keys):
                return Resolved(identity, unchecked=True)
            row = tracker.get_item(media_type.name, identity)
    recorded = row.get("kodi_id") if row else None
    if recorded is None or recorded == kodi_id:
        return Resolved(row_identity)
    listed_twins = (twins or {}).get((identity, file_path), [])
    if recorded in listed_twins:
        return Resolved(row_identity, duplicate_of=recorded)

    status, other = _cached_lookup(tracker, media_type, recorded, show_contexts, cache)
    if status == ITEM_FAILED:
        return Resolved(row_identity, unchecked=True)
    other_identity = compute_identity(other, media_type) if other else ""
    if status == ITEM_FOUND and not other_identity:
        # A season whose show's TMDB id this scan does not have: nothing to
        # compare, so the row is used as before.
        return Resolved(row_identity)
    if other is not None and other_identity == identity:
        if other.get("file") == file_path:
            return Resolved(row_identity, duplicate_of=recorded)
        if row_identity == own:
            # The recorded entry holds another file of this identity, or a
            # file Kodi does not report (a season): this file's row is its own.
            return _lowest_twin(Resolved(own), kodi_id, listed_twins)
        log.debug(
            "Duplicate identity, item tracked under its file",
            event="scan.duplicate_identity", identity=identity,
            kodi_id=kodi_id, holder=recorded,
        )
        return _lowest_twin(Resolved(own), kodi_id, listed_twins)
    return _lowest_twin(Resolved(row_identity, readded_from=recorded), kodi_id, listed_twins)


def _lowest_twin(resolved: Resolved, kodi_id: Any, listed_twins: list[int]) -> Resolved:
    """``resolved`` for the lowest listed entry of a file Kodi holds twice;
    for the others, a duplicate of that entry, which takes the row when the
    scan reaches it."""
    lowest = min(listed_twins, default=kodi_id)
    if lowest != kodi_id:
        return Resolved(resolved.identity, duplicate_of=lowest)
    return resolved


def _cached_lookup(
    tracker: TrackerDB, media_type: MediaType, kodi_id: int,
    show_contexts: dict[int, ShowContext],
    cache: dict[int, tuple[str, dict[str, Any] | None]],
) -> tuple[str, dict[str, Any] | None]:
    """lookup_item's answer for ``kodi_id``, asked once per scan. A holder
    season or episode gets its show's TMDB id or key from its own show's
    context, loaded into ``show_contexts`` when the pass does not hold it
    (another Kodi show with the same best id must compare equal); when that
    show cannot be read, the answer is ITEM_FAILED, as for a failed lookup."""
    if kodi_id not in cache:
        status, other = lookup_item(media_type, kodi_id)
        if other is not None and media_type in (SEASON, EPISODE):
            try:
                context = context_for(tracker, show_contexts, int(other.get("tvshowid") or -1))
            except KodiQueryError:
                log.debug("Holder's show could not be read",
                          event="scan.holder_show_failed", kodi_id=kodi_id,
                          media_type=media_type.name, tvshowid=other.get("tvshowid"))
                context = None
            if context is None:
                status, other = ITEM_FAILED, None
            elif media_type is SEASON:
                other["show_tmdb_id"] = context.tmdb or None
            else:
                other["show_key"] = context.show_key
        cache[kodi_id] = (status, other)
    return cache[kodi_id]


def _stamp_excluded(
    tracker: TrackerDB, media_type: MediaType, item: dict[str, Any],
    episode_keys: _EpisodeKeys | None = None,
) -> None:
    """Stamp today's last_seen on the row of an item in an excluded library
    without resolving its identity: its ``<identity>|<file>`` row when it has
    one, else the identity it computes. A season of a show without a TMDB id,
    or an episode of a show without a context, has no identity and no row.
    An episode's row first moves to its key under the show key, as in
    _resolve_identity (``episode_keys`` likewise), so orphan pruning does not take
    the row stamped under an older key; Kodi is not asked, so the
    replaced-file fallback is not tried."""
    identity = compute_identity(item, media_type)
    if not identity:
        return
    file_path = item.get("file", "")
    own = "{}|{}".format(identity, file_path)
    if media_type is EPISODE:
        sole = (episode_keys or _EpisodeKeys()).sole(identity)
        kodi_id = item.get(media_type.kodi_id_field)
        tracker.adopt_episode_key(own, kodi_id, file_path, sole)
        tracker.adopt_episode_key(identity, kodi_id, file_path, sole)
    if tracker.get_item(media_type.name, own) is not None:
        identity = own
    tracker.update_last_seen(media_type.name, identity, date.today().isoformat())


def scans_seasons(libraries: LibraryConfig) -> bool:
    """Whether an included library manages a season field (the poster). The
    callers skip the season pass otherwise, and with it the season listing."""
    return any(
        lib.included and candidate_fields(SEASON, lib.fields())
        for lib in libraries.libraries
    )


def scans_sets(libraries: LibraryConfig) -> bool:
    """Whether an included library has Movie sets ticked. The callers skip
    the set pass otherwise, and with it the set and member listings."""
    return any(
        lib.included and candidate_fields(SET, lib.fields())
        for lib in libraries.libraries
    )


def manages_art(media_type: MediaType, libraries: LibraryConfig) -> bool:
    """Whether an included library manages an art field of the media type.
    Only then does the pass's listing ask Kodi for the art map, which is
    the bulk of a large episode listing."""
    return any(
        lib.included and ART_FIELDS & set(candidate_fields(media_type, lib.fields()))
        for lib in libraries.libraries
    )


def _season_items(
    ctx: _ScanCtx, new_only: bool, libraries: LibraryConfig, stats: dict[str, Any],
) -> list[dict[str, Any]]:
    """The library's seasons with their show's folder and ids
    (kodi.get_seasons_for_scan, with the pass's show maps); with
    ``new_only`` those whose Kodi id the tracker does not know yet.

    With ``new_only`` a season whose show folder is in a library or
    subfolder that is not included is counted as excluded in ``stats`` and
    dropped here, as _new_items does for the other types: it never gets a
    tracker row, so every library-event scan lists it as new again, and
    the item loop would stamp its last_seen one write at a time. The next
    full scan stamps it."""
    items = kodi.get_seasons_for_scan(ctx.show_id_map, show_tvdb_map=ctx.show_tvdb_map)
    if not new_only:
        return items
    known = ctx.tracker.known_kodi_ids(SEASON.name)
    fresh: list[dict[str, Any]] = []
    excluded = 0
    for item in items:
        if item.get(SEASON.kodi_id_field) in known:
            continue
        file_path = str(item.get("file") or "")
        if (libraries.for_file(file_path) is not None
                and libraries.included_for(file_path) is None):
            excluded += 1
            continue
        fresh.append(item)
    stats["skipped"] += excluded
    stats["excluded"] += excluded
    log.info(
        "New library items selected", event="scan.new_items",
        media_type=SEASON.name, listed=len(items), new=len(fresh),
        excluded=excluded,
    )
    return fresh


def _entry_key(listed_item: dict[str, Any], media_type: MediaType) -> tuple[str, str] | None:
    """What makes two listed entries one item to the item loop: the file and
    the tracker identity (an episode's numbers, a movie's or show's TMDB or
    IMDb id). None when the listing cannot tell: no file, or a movie or show
    without either id, whose identity needs its title and date."""
    file_path = str(listed_item.get("file") or "")
    if not file_path:
        return None
    if media_type.name == "episode":
        if listed_item.get("season") is None or listed_item.get("episode") is None:
            return None
        return file_path, "S{}E{}".format(listed_item["season"], listed_item["episode"])
    uid = listed_item.get("uniqueid") or {}
    if not (uid.get("tmdb") or uid.get("themoviedb") or uid.get("imdb")):
        return None
    return file_path, compute_identity(listed_item, media_type)


def _new_items(
    tracker: TrackerDB, media_type: MediaType, art: bool,
    libraries: LibraryConfig, stats: dict[str, Any],
) -> list[dict[str, Any]]:
    """The library's items whose Kodi id the tracker does not know yet, with
    full details (the art map only with ``art``). An id listed but gone by
    the details call is skipped.

    An item whose library or subfolder is not included is counted as
    excluded in ``stats`` here, before its details call: it never gets a
    tracker row, so every library-event scan would fetch it again. Items
    dropped here get their last_seen from the next full scan. An item in no
    library is fetched and counted by the item loop, as on a full scan.

    A second entry Kodi lists for the file and identity of a known, still
    listed id is skipped as ``duplicate`` before its details call too (after
    the exclusion check, in the item loop's order): the item loop would skip
    it anyway, so fetching it on every library update is waste. The
    episodes of a multi-episode file share the file but not the numbers, and
    a movie scraped twice under different ids is two items, so both are
    still fetched; so is a re-added item, whose old id is no longer listed."""
    known = tracker.known_kodi_ids(media_type.name)
    listed = kodi.get_all_items(media_type, ids_only=True)
    id_field = media_type.kodi_id_field
    kept_by_entry: dict[tuple[str, str], Any] = {}
    for it in listed:
        key = _entry_key(it, media_type)
        if key is not None and it.get(id_field) in known:
            kept_by_entry[key] = it.get(id_field)
    fresh: list[Any] = []
    excluded = 0
    for listed_item in listed:
        kodi_id = listed_item.get(id_field)
        if kodi_id in known:
            continue
        file_path = listed_item.get("file") or ""
        if (libraries.for_file(file_path) is not None
                and libraries.included_for(file_path) is None):
            excluded += 1
            continue
        key = _entry_key(listed_item, media_type)
        if key is not None and key in kept_by_entry:
            log.debug(
                "Second Kodi entry for a tracked file, skipped",
                event="scan.duplicate_file", kodi_id=kodi_id,
                kept_kodi_id=kept_by_entry[key],
            )
            stats["skipped"] += 1
            stats["duplicate"] += 1
            continue
        fresh.append(kodi_id)
    stats["skipped"] += excluded
    stats["excluded"] += excluded
    items = [d for d in (get_item_by_id(media_type, i, art=art) for i in fresh) if d]
    log.info(
        "New library items selected", event="scan.new_items",
        media_type=media_type.name, listed=len(listed), new=len(items),
        excluded=excluded,
    )
    return items


@dataclass(frozen=True)
class _LibraryPass:
    """One library's share of a pass: its ctx, its settings as the engine
    reads them, the fields it manages and the providers those need."""

    ctx: _ScanCtx
    settings: dict[str, Any]
    candidates: list[str]
    needed: list[str]


def _library_pass(
    base: _ScanCtx,
    lib: Library,
    settings: dict[str, Any],
    ui_language: str,
    monitor: Any,
    gate: SiteGate,
) -> _LibraryPass:
    """The ctx and fields for the items of ``lib``, derived from the pass's
    base ctx so caches, pacing and the breaker stay shared."""
    lib_settings = scan_settings(lib, settings, ui_language)
    fields = lib.fields()
    ctx = replace(
        base,
        enabled_fields=fields,
        rating_pref=lib_settings["rating_source"],
        text_order=lib_settings["text_source_order"],
        fallback_order=lib_settings["fallback_order"],
        cert=_cert_config(base.media_type, fields, lib_settings, base.breaker, monitor, gate),
        title_mode=lib.title_mode,
        art_source=lib_settings["art_source"],
    )
    candidates = candidate_fields(base.media_type, fields)
    if ctx.cert is not None:
        candidates = sorted(set(candidates) | {"mpaa"})
    return _LibraryPass(ctx, lib_settings, candidates,
                        _needed_providers(base.media_type, candidates))


def _pass_providers(
    media_type: MediaType,
    libraries: LibraryConfig,
    items: list[dict[str, Any]],
    reset: bool,
) -> list[str]:
    """Providers the pass as a whole can still make progress with: those of
    every library with items to scan (included, or any on Update now) and
    fields switched on. The pass stops only when all of them are down."""
    seen: dict[str, Library] = {}
    for item in items:
        lib = libraries.for_file(item.get("file", ""))
        if lib is not None and (lib.included or reset):
            seen[lib.path] = lib
    needed: set[str] = set()
    for lib in seen.values():
        candidates = candidate_fields(media_type, lib.fields())
        if candidates or "mpaa" in lib.fields():
            needed.update(_needed_providers(media_type, candidates))
    return sorted(needed)


def run_scan(
    media_type: MediaType,
    tracker: TrackerDB,
    libraries: LibraryConfig,
    tmdb_api_key: str,
    settings: dict[str, Any],
    monitor: Any = None,
    items: list[dict[str, Any]] | None = None,
    breaker: CircuitBreaker | None = None,
    reset: bool = False,
    new_only: bool = False,
    cert_gate: SiteGate | None = None,
    progress: Callable[[int, dict[str, Any], dict[str, Any]], bool] | None = None,
    fanart_cache: dict[tuple[str, str], Any] | None = None,
    show_cache: dict[str, Any] | None = None,
    only_set: int | None = None,
) -> dict[str, int]:
    """Run a single scan cycle for one media type.

    Queries Kodi for all items (or uses a pre-built list), computes a per-field
    maturity decision for each, fetches metadata when any field is due,
    refreshes non-final fields overwrite-on-diff, and records the per-field
    sampling facts in the tracker.

    Args:
        media_type: MOVIE, TVSHOW, SEASON or EPISODE. A season is scanned
            in its show's library, with its show's ids (identity
            ``tmdb:<show>/Snn``) and its show's tvshow.nfo; its content age
            is its TMDB air date, kept in the tracker once fetched. A movie
            set is scanned in the library most of its movies are in, keyed
            on its TMDB collection (``collection:<id>``); its NFO state is
            its movies', its content age its newest movie's
            (engine/sets.py).
        tracker: Open TrackerDB instance.
        libraries: The libraries. Each item is scanned with the fields and
            options of the library its file is in (an episode by its own
            file); an item in no library is skipped (stats["unmatched"]).
        tmdb_api_key: TMDB API key.
        settings: The general settings: stale_threshold_days, rate_limit,
            cert_sites, optionally refetch_schedule, plus imdb_ready
            (whether the IMDb ratings store is loaded this cycle; an IMDb
            rating is transient while it is False), ui_language (Kodi's
            interface language; read from Kodi when absent) and optionally
            check_local_art_now (the manual scan: check every local art
            file now instead of weekly; Update now always does).
        monitor: xbmc.Monitor instance (has abortRequested()), or
            None for tests.
        items: Pre-built list of Kodi items to process. When provided,
            skips the Kodi library query. Useful for targeted scans
            (single item, folder, season) and testing. A season or episode
            pass reads its shows' contexts (engine/showkeys.py: an episode's
            show key, the show ids its fetches use) for every show Kodi
            lists, or only for the shows of these items; a TVSHOW pass reads
            the shows' newest episode dates (``age_date``) the same way.
            A failed read of the contexts raises KodiQueryError before any
            item is processed, as a failed listing does.
        breaker: Shared CircuitBreaker for this scan cycle. The daemon
            creates one per cycle and passes the same instance into each
            media-type pass so a provider that fails repeatedly stays
            disabled across passes. When None, a fresh per-call breaker
            is created (single-pass / test convenience).
        reset: The "Update now" path. When True every candidate field is
            treated as due regardless of recorded maturity, the inclusion
            gate (library and subfolder) and the playback yield are skipped
            (so the action always runs; the caller decides whether it may),
            and a field with history keeps its clock: only what was written
            is recorded (record_manual_check). A field without history gets
            a normal first sample.
        new_only: Library-event scan: process only the items whose Kodi id
            the tracker does not hold for this type. Kodi's dateadded is the
            file's date, not when the item entered the library, so it cannot
            pick out new items. A re-scraped item gets a new Kodi id and is
            included.
        progress: Called before each item with its index, the item and the
            live stats dict. Returning False stops the pass before that item
            (stats["stopped"]); an item is never stopped half-way.
        fanart_cache, show_cache: fanart.tv answers and TMDB show records
            already fetched. A caller running several passes in one cycle
            passes the same dicts to each, like ``breaker``, so the show
            pass and the season pass ask once per show (fanart.tv's terms
            allow one call per show). A fresh dict each when None.
        only_set: Update now on a movie set: the set pass merges and scans
            only the collection of this Kodi setid (sets.prepare_sets).

    Returns:
        Stats dict with processed, skipped, updated, errors, excluded,
        unmatched and per-field counts.
    """
    scan_start = time.perf_counter()
    stats = _make_stats()
    if breaker is None:
        breaker = CircuitBreaker()
    raw_schedule = settings.get("refetch_schedule")
    if isinstance(raw_schedule, str):
        schedule = parse_refetch_schedule(raw_schedule)
    elif raw_schedule:
        schedule = tuple(raw_schedule)
    else:
        schedule = DEFAULT_REFETCH_SCHEDULE
    ui_language = str(settings.get("ui_language") or kodi_ui_language())
    # One gate for every library: its request cap and memo are per cycle.
    gate = cert_gate or SiteGate(frozenset(settings.get("cert_sites") or ()), breaker, monitor)
    # Built on a library's first item, so a library the pass never meets
    # costs nothing (and logs no certification error).
    passes: dict[str, _LibraryPass] = {}

    log.info(
        "Scan starting",
        event="scan.start",
        media_type=media_type.name,
        reset=reset,
    )

    # A stop requested before this pass (the previous pass ended on it, or it
    # arrived between passes) ends it before Kodi is asked for its item list,
    # which on a large library takes seconds. Update now ignores the stop.
    if not reset and _stop_requested():
        log.info(
            "Scan stopped by the user",
            event="scan.stopped",
            media_type=media_type.name,
            processed=0,
        )
        stats["stopped"] = True
        stats["aborted"] = True
        return stats

    # One merge of Kodi's show listing and the tracker's recorded ids gives
    # an episode its show key and the season and episode fetches their show
    # ids. Without it keys would not match the rows and fetches would have
    # no show ids, so a failed read leaves run_scan (KodiQueryError) as a
    # failed listing does, and the caller retries the pass.
    show_contexts: dict[int, ShowContext] = {}
    if media_type in (SEASON, EPISODE):
        show_contexts = load_show_contexts(
            tracker,
            None if items is None
            else [int(it["tvshowid"]) for it in items if it.get("tvshowid") is not None],
        )
    # Only a full pass sees every entry: what is missing from its listing is
    # gone, and an identity no other file computes is not a duplicate.
    full_pass = items is None and not new_only
    listed_pass = items is None
    shared = _ScanCtx(
        media_type=media_type,
        tracker=tracker,
        breaker=breaker,
        pacer=_Pacer(settings.get("rate_limit", 0.25)),
        tmdb_api_key=tmdb_api_key,
        enabled_fields=frozenset(),
        show_id_map=tmdb_by_show(show_contexts),
        show_tvdb_map=tvdb_by_show(show_contexts),
        checked_shows=(
            tracker.get_checked_show_ids()
            if media_type.name == "episode" else frozenset()
        ),
        season_cache={},
        tvdb_cache={},
        logged_once=set(),
        counts={"unknown_ids_accepted": 0, "episodes_found_by_tvdb": 0},
        schedule=schedule,
        rating_pref=FOLLOW_SCRAPER,
        text_order=TEXT_FOLLOW_SCRAPER,
        fallback_order=FALLBACK_TVDB_FIRST,
        imdb_ready=bool(settings.get("imdb_ready", False)),
        reset=reset,
        tracked_shows=(
            tracker.get_tracked_show_ids()
            if media_type.name == "episode" else frozenset()
        ),
        fanart_client_key=str(settings.get("fanart_client_key") or ""),
        fanart_cache={} if fanart_cache is None else fanart_cache,
        show_cache={} if show_cache is None else show_cache,
        set_folders=SetFolders(kodi.movie_set_folder() if media_type is SET else ""),
        show_contexts=show_contexts,
    )
    if items is None and media_type is SEASON:
        items = _season_items(shared, new_only, libraries, stats)
    elif items is None and media_type is SET:
        items = prepare_sets(shared, libraries, new_only, only_set, stats,
                             _before_set_move(monitor, reset, stats),
                             _set_pass_stop(monitor, reset, stats))
    elif items is None:
        art = manages_art(media_type, libraries)
        items = (
            _new_items(tracker, media_type, art, libraries, stats) if new_only
            else kodi.get_all_items(media_type, art=art)
        )
    episode_keys = _EpisodeKeys()
    if media_type is EPISODE:
        for item in items:
            context = show_contexts.get(int(item.get("tvshowid") or -1))
            if context is None:
                item.pop("show_key", None)
            else:
                item["show_key"] = context.show_key
        if full_pass:
            episode_keys = _EpisodeKeys(
                frozenset(int(it[EPISODE.kodi_id_field]) for it in items
                          if it.get(EPISODE.kodi_id_field) is not None),
                _shared_identities(items, EPISODE),
            )
    newest_episodes = _NewestEpisodes(whole_library=listed_pass)
    needed = _pass_providers(media_type, libraries, items, reset)
    # Kodi's answers about the Kodi ids tracker rows record, for this pass.
    holder_answers: dict[int, tuple[str, dict[str, Any] | None]] = {}
    twins = _twin_entries(items, media_type) if media_type is not SET else {}

    for index, item in enumerate(items):
        # Check for Kodi shutdown
        if monitor is not None and monitor.abortRequested():
            log.info(
                "Scan interrupted by shutdown",
                event="scan.abort",
                media_type=media_type.name,
                processed=stats["processed"],
            )
            stats["aborted"] = True
            break

        # Stop scan from the context menu: the pass ends before this item and,
        # like a shutdown, leaves the cycle open so the next scan resumes here.
        # Update now (reset) is the user's own action and ignores it.
        if not reset and _stop_requested():
            log.info(
                "Scan stopped by the user",
                event="scan.stopped",
                media_type=media_type.name,
                processed=stats["processed"],
            )
            stats["stopped"] = True
            stats["aborted"] = True
            break

        if progress is not None and not progress(index, item, stats):
            log.info(
                "Scan stopped by the user",
                event="scan.stopped",
                media_type=media_type.name,
                processed=stats["processed"],
            )
            stats["stopped"] = True
            break

        # Yield: pause while video is playing. The reset path (Update now)
        # skips this so a manual single-item action does not silently block.
        if not reset:
            _yield_to_playback(shared, monitor, stats["processed"])

        title = item_title(item, media_type)
        file_path = item.get("file", "")
        # An item in no library has no settings to scan it with, on Update
        # now too; it is not tracked, so it leaves no trace.
        lib = libraries.for_file(file_path)
        if lib is None:
            log.debug(
                "Skipping item in no library",
                event="scan.skip", reason="unmatched", title=title,
                media_type=media_type.name, file_path=file_path,
            )
            stats["skipped"] += 1
            stats["unmatched"] += 1
            continue
        included_here, folder_language, fallback_lang = libraries.folder_settings(
            file_path, lib)
        fallback_lang = fallback_lang.strip()

        # A library or subfolder that is not included is skipped, but its
        # items count as present, so orphan pruning keeps their history for
        # when it is included again. The gate comes before the season's
        # show-id check and before the identity is resolved, which can ask
        # Kodi about another item holding the row; an excluded item costs no
        # Kodi call. Update now bypasses the gate: whether it may run there
        # is the caller's call.
        if not reset and not (lib.included and included_here):
            log.debug(
                "Skipping item outside the included libraries",
                event="scan.skip", reason="excluded", title=title,
                media_type=media_type.name, library=lib.path,
            )
            _stamp_excluded(tracker, media_type, item, episode_keys)
            stats["skipped"] += 1
            stats["excluded"] += 1
            continue

        # A season is keyed on its show's TMDB id, so without one it has no
        # identity; it is picked up once its show is resolved. An episode is
        # keyed on its show's key, which a show Kodi did not list has not:
        # a key from its showtitle would be read as another item's row.
        if media_type in (SEASON, EPISODE) and not compute_identity(item, media_type):
            if media_type is SEASON:
                log.debug(
                    "Skipping season of a show without a TMDB id",
                    event="scan.season_no_show_id", title=title,
                    tvshowid=item.get("tvshowid"),
                )
            else:
                log.debug(
                    "Skipping episode of a show without a context",
                    event="scan.episode_no_show", title=title,
                    tvshowid=item.get("tvshowid"),
                )
            stats["skipped"] += 1
            continue

        kodi_id = item.get(media_type.kodi_id_field, 0)
        # One managed set per collection: its row follows whichever Kodi
        # set prepare_sets chose. ``resolved.readded_from`` stays on hand for
        # the item's decisions below.
        resolved = (
            Resolved(compute_identity(item, media_type)) if media_type is SET
            else _resolve_identity(tracker, media_type, item, kodi_id,
                                   show_contexts, holder_answers, twins, episode_keys)
        )
        # MetaMender does not merge or remove a second Kodi entry for a file:
        # that is the user's library. It is left alone and the row stays with
        # the entry that holds it.
        if resolved.duplicate_of is not None:
            log.debug(
                "Second Kodi entry for a tracked file, skipped",
                event="scan.duplicate_file", identity=resolved.identity,
                kodi_id=kodi_id, kept_kodi_id=resolved.duplicate_of,
            )
            stats["skipped"] += 1
            stats["duplicate"] += 1
            continue
        # Taking the row now could hide a re-add (its values would not come
        # back) or hand a duplicate the row; the next scan asks again.
        if resolved.unchecked:
            log.debug(
                "Kodi did not answer about the row's recorded item, skipped",
                event="scan.skip", reason="holder_unchecked", title=title,
                identity=resolved.identity, kodi_id=kodi_id,
            )
            stats["skipped"] += 1
            stats["transient"] += 1
            continue
        identity = resolved.identity
        # Read once: nothing below writes a written_fp or an original before
        # the helpers that compare against them have run.
        keep = tracker.get_keep(media_type.name, identity)
        if media_type is SEASON and not item.get(media_type.date_field):
            # Kodi has no date on a season: its TMDB air date, once a fetch
            # found it, is kept as the row's premiered.
            known = tracker.get_item(media_type.name, identity) or {}
            item[media_type.date_field] = known.get("premiered") or ""

        # Resume: skip items already processed in this cycle. The reset path
        # (Update now) bypasses this so a just-scanned item can still be
        # corrected on demand. So does a library-event scan: its items are new
        # under their Kodi id, and a re-added item's row can already be marked
        # in the open full cycle although Kodi holds none of its values now.
        if not reset and not new_only:
            pre_tracker = tracker.get_item(media_type.name, identity)
            if pre_tracker and pre_tracker.get("cycle_processed"):
                stats["skipped"] += 1
                continue

        lib_pass = passes.get(lib.path)
        if lib_pass is None:
            lib_pass = _library_pass(shared, lib, settings, ui_language, monitor, gate)
            passes[lib.path] = lib_pass
        ctx = lib_pass.ctx
        candidates = lib_pass.candidates

        # A library with nothing switched on has nothing to fetch: no id
        # lookups, no new tracker row. A row it already has stays present
        # for orphan pruning and drops the fingerprints of its old fields.
        if not candidates:
            log.debug(
                "Skipping item in a library with no fields",
                event="scan.skip", reason="no_fields", title=title,
                media_type=media_type.name, library=lib.path,
            )
            tracker.forget_item_fields(media_type.name, identity, candidates)
            tracker.update_last_seen(media_type.name, identity, date.today().isoformat())
            stats["skipped"] += 1
            continue

        if media_type is TVSHOW:
            # The show's age counts from its newest episode in the library;
            # without one, from its own first air date.
            newest = newest_episodes.date_for(int(item.get("tvshowid") or -1))
            if newest:
                item["age_date"] = newest

        language, fill_only = folder_language_rules(folder_language, ui_language)
        if fill_only and "language_unconfigured" not in ctx.logged_once:
            ctx.logged_once.add("language_unconfigured")
            log.info(
                "Folder without a configured language: text fills empty fields only",
                event="scan.language_unconfigured", language=language,
                media_type=media_type.name, source_path=file_path,
            )

        kodi_ids = item_kodi_ids(item, media_type)
        # An episode without ids of its own can still be matched by its
        # number under the show (engine/numbermatch.py).
        if not any(kodi_ids) and media_type.name != "episode":
            log.debug(
                "Skipping item without external IDs",
                event="scan.skip", reason="no_ids",
                title=title,
            )
            stats["skipped"] += 1
            stats["no_ids"] += 1
            continue
        tmdb_id, imdb_id, tvdb_id, _unknown = kodi_ids

        # Sync to tracker. None ids are not written, so ids found by earlier
        # scans survive and are read back below.
        tracker.upsert_item(
            media_type.name,
            identity,
            title=title,
            kodi_id=kodi_id,
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            tvdb_id=tvdb_id,
            source_path=item.get("file", ""),
            premiered=item.get(media_type.date_field, ""),
            date_added=item.get("dateadded", ""),
        )
        tracker.update_last_seen(media_type.name, identity, date.today().isoformat())
        forgotten = tracker.forget_item_fields(media_type.name, identity, candidates)
        if forgotten:
            log.debug("Disabled fields will be checked again when enabled",
                      event="scan.fields_disabled", media_type=media_type.name,
                      identity=identity, rows=forgotten)
        stored = tracker.get_item(media_type.name, identity) or {}

        # --- Per-field maturity decisions (see maturity.decide_field) ---
        today = date.today().isoformat()
        age = content_age_days(item, media_type, today)
        fs_map = tracker.get_field_status_map(media_type.name, identity)
        threshold = settings.get("stale_threshold_days", 365)
        running = running_show(item, media_type, age, threshold)

        fields = item_fields(candidates, media_type, identity)
        # A locked field is the user's: never fetched, written or sampled,
        # on Update now and after a settings change too. Its reason is
        # recorded each scan it would have been considered, except art the
        # scan itself locked: "changed outside MetaMender" says more.
        locked = (tracker.locked_fields(media_type.name, identity) - RATING_FIELDS) & set(fields)
        if locked:
            fields = [f for f in fields if f not in locked]
            for f in sorted(locked):
                if (fs_map.get(f) or {}).get("last_reason") != REASON_CHANGED_OUTSIDE:
                    tracker.record_field_reason(media_type.name, identity, f, REASON_LOCKED)
        # A field sampled under other settings (or before fingerprints were
        # stored) is re-checked as if never sampled, and re-baselined once it
        # answers. A transient keeps the old fingerprint, so it stays due.
        fps = {
            f: settings_fingerprint(f, lib_pass.settings, language, media_type.name,
                                    fallback_lang)
            for f in fields
        }
        rebaseline = {
            f for f in fields
            if reset or (f in fs_map and fs_map[f].get("settings_fp") != fps[f])
        }

        decisions: dict[str, str] = {}
        # Fields due only because a fallback value holds back FINAL: their
        # sample is a monthly recheck and spends one of FALLBACK_RECHECKS.
        rechecks: set[str] = set()
        # FINAL fields fetched once more because Kodi lost metamender's value.
        refills: set[str] = set()
        for f in fields:
            if f in rebaseline:
                # Update now, or changed settings: due regardless of the
                # recorded maturity, so the clock re-baselines.
                decisions[f] = FETCH_NOW
                continue
            fs = fs_map.get(f, {})
            if f == "mpaa":
                # Certifications do not age: see decide_certification.
                count = int(fs.get("fetch_count") or 0)
                decisions[f] = decide_certification(
                    count, bool(fs.get("from_fallback")),
                    int(fs.get("fallback_checks") or 0), fs.get("next_retry"), today,
                )
                if decisions[f] == FETCH_NOW and count and fs.get("from_fallback"):
                    rechecks.add(f)
                elif decisions[f] == FINAL and blanked(item, f, fs):
                    decisions[f] = FETCH_NOW
                    refills.add(f)
                continue
            base = apply_settle_capture(
                decide_field(
                    age,
                    int(fs.get("fetch_count") or 0),
                    fs.get("next_retry"),
                    today,
                    threshold,
                ),
                age, fs.get("fetched_at"), today, threshold,
            )
            decisions[f] = apply_running_show(
                apply_fallback_recheck(
                    base,
                    bool(fs.get("from_fallback")),
                    int(fs.get("fallback_checks") or 0),
                    fs.get("next_retry"),
                    today,
                ),
                running,
                fs.get("next_retry"),
            )
            if base == FINAL and decisions[f] == FETCH_NOW:
                rechecks.add(f)
            elif decisions[f] == FINAL and blanked(item, f, fs):
                decisions[f] = FETCH_NOW
                refills.add(f)

        # Kodi re-added the item (a file upgrade, or Refresh) with its
        # scraper's values. Its art is first seen again, so it is not locked
        # as the user's, and every value MetaMender wrote that the scraper
        # replaced is written back in this scan, subject to the usual rules
        # (an NFO's value stays). Such a rewrite is not a sample of the
        # item's ageing: it is recorded like Update now's check.
        readd_refills: set[str] = set()
        if resolved.readded_from is not None:
            _rebaseline_art(tracker, media_type.name, identity, item)
            readd_refills = _readd_due(item, fs_map, decisions, keep)
            for f in readd_refills:
                decisions[f] = FETCH_NOW
            log.info(
                "Kodi re-added the item",
                event="scan.readded", identity=identity,
                old_kodi_id=resolved.readded_from, kodi_id=kodi_id,
                fields_due=sorted(readd_refills),
            )

        # A local art file that no longer exists is fair game like a broken
        # link; one due now whose share does not answer waits, untouched
        # and unsampled (a field not due has nothing to wait for and goes
        # through the art gate like any other). A FINAL field gets one refill
        # for a missing file, like a blanked one; a refill that found nothing
        # recorded the dead path as written, so that field is not checked (or
        # fetched) again.
        art_check = [
            f for f in fields if f in ART_FIELDS and not (
                decisions[f] == FINAL
                and (fs_map.get(f) or {}).get("written_value")
                == fingerprint(kodi_form(item.get(f) or ""))
            )
        ]
        missing, unreachable = _check_local_art(
            tracker, media_type.name, identity, item, art_check,
            reset or bool(settings.get("check_local_art_now")), today,
            ctx.missing_art_folders,
        )
        for f in sorted(missing):
            if decisions[f] == FINAL:
                decisions[f] = FETCH_NOW
                refills.add(f)
        for f in sorted(unreachable):
            if decisions[f] == FETCH_NOW:
                del decisions[f]
                stats["transient"] += 1
                _art_reason(tracker, media_type.name, identity, f, fs_map, REASON_UNCHECKED)

        _gate_art(tracker, media_type.name, identity, item, fs_map, decisions, missing,
                  keep, ctx.set_folders)
        _drop_protected_art(tracker, media_type.name, identity, item, fs_map, decisions,
                            fill_only, REASON_FILL_ONLY, missing, keep)
        due = any(d == FETCH_NOW for d in decisions.values())

        # NFO detection touches the share, so it runs once, and only for an
        # item with a field to process. Unreachable media (a sleeping or
        # offline share) says nothing about the NFO: the item is left exactly
        # as it is, ids_checked and cycle flag included, and retried later.
        nfo_managed = False
        if due:
            state = item_nfo_state(media_type, item)
            if (state == UNREACHABLE and media_type is not SET
                    and media_gone(item.get("file", ""),
                                   root=libraries.root_for(item.get("file", "")),
                                   verdicts=ctx.gone_folders)):
                # The parent folder lists other entries, so this item was
                # deleted or moved, not stranded behind an offline share.
                log.debug(
                    "Media folder gone, skipping item",
                    event="scan.skip", reason="gone", title=title,
                    identity=identity, media_type=media_type.name,
                )
                stats["skipped"] += 1
                stats["gone"] += 1
                continue
            if state == UNREACHABLE:
                log.debug(
                    "Media unreachable, skipping item",
                    event="scan.skip", reason="unreachable", title=title,
                    identity=identity, media_type=media_type.name,
                )
                stats["skipped"] += 1
                stats["unreachable"] += 1
                continue
            nfo_managed = state == NFO
            if nfo_managed:
                _drop_protected_art(tracker, media_type.name, identity, item, fs_map,
                                    decisions, ART_FIELDS, REASON_NFO, missing, keep)
                due = any(d == FETCH_NOW for d in decisions.values())

        # Fetched only because of the re-add: the fields not yet due are
        # sampled along, and are no more a sample of the item's ageing than
        # the rewrite is.
        if readd_refills and not any(
                d == FETCH_NOW for f, d in decisions.items() if f not in readd_refills):
            readd_refills.update(f for f, d in decisions.items() if d != FINAL)

        ids = _resolve_ids(
            ctx, item, identity, kodi_ids, stored, language,
            _lookup_allowed(
                stored.get("ids_checked"), today, due, media_type.name == "tvshow",
                reset,
            ),
        )

        # Nothing is due this scan: mark processed and move on without a fetch.
        if not due:
            _finish_lookups(ctx, identity, ids, today)
            tracker.mark_cycle_processed(media_type.name, identity)
            stats["skipped"] += 1
            continue

        # Only an unverified (rejected, or not yet answered) unknown id: no
        # provider can be asked, and no field is sampled.
        if not ids.any():
            log.debug(
                "Item has no usable ID, skipping",
                event="scan.skip", reason="no_ids", title=title,
                media_type=media_type.name, tvdb_transient=ids.tvdb_transient,
            )
            _finish_lookups(ctx, identity, ids, today)
            tracker.mark_cycle_processed(media_type.name, identity)
            stats["skipped"] += 1
            if ids.tvdb_transient or ids.tmdb_transient:
                stats["transient"] += 1
            else:
                stats["no_ids"] += 1
            continue

        log.debug(
            "Processing item",
            event="scan.processing",
            title=title,
            identity=identity,
            media_type=media_type.name,
            tmdb_id=ids.tmdb,
            tvdb_id=ids.tvdb,
            decisions=decisions,
            rebaseline=sorted(rebaseline),
            refills=sorted(refills),
            readd_refills=sorted(readd_refills),
        )

        if breaker.all_disabled(needed):
            log.warning(
                "Every provider the enabled fields need is disabled, stopping scan",
                event="scan.breaker", scope="all", providers=needed,
                media_type=media_type.name, processed=stats["processed"],
            )
            stats["aborted"] = True
            break
        # Another library of the pass can still make progress: this item
        # waits for its providers, with nothing recorded.
        if breaker.all_disabled(lib_pass.needed):
            log.debug(
                "Providers of this library are disabled, skipping item",
                event="scan.skip", reason="providers_down", title=title,
                media_type=media_type.name, providers=lib_pass.needed,
            )
            stats["skipped"] += 1
            stats["transient"] += 1
            continue

        # Non-final fields are refreshed (overwrite-on-diff); final ones are not.
        nonfinal = [f for f, d in decisions.items() if d != FINAL]
        if TMDB_ART_FIELDS.intersection(nonfinal):
            # The primary fetch brings TMDB's posters, backdrops and logos
            # along; fanart.tv-only art does not need them.
            ctx = replace(ctx, image_languages=image_languages(language, fallback_lang))
        tmdb_lang = tmdb_language(language)
        fetch_primary = {
            "episode": _fetch_episode, "season": _fetch_season,
        }.get(media_type.name, _fetch_movie_or_show)
        if media_type is SET:
            primary = _fetch_set(ctx, item, kodi_id, title, identity, ids, tmdb_lang,
                                 fallback_lang)
        else:
            primary = fetch_primary(ctx, item, kodi_id, title, identity, ids, tmdb_lang)
        if media_type is SEASON:
            # The fetch may have found the season's first air date.
            age = content_age_days(item, media_type, today)

        reopened = _reopened_fallbacks(item, fs_map, rebaseline)
        art_due = sorted(ART_FIELDS.intersection(nonfinal))
        english = {
            f for f in art_due
            if english_allowed(f, item, fs_map.get(f) or {}, keep.get(f) or {}, missing)
        }
        outcomes, values, providers = _resolve_fields(
            ctx, item, identity, primary, ids, language, fallback_lang, nonfinal,
            reopened, english, missing,
        )
        cert_value: str | None = None
        cert_kept = False
        if "mpaa" in nonfinal and ctx.cert is not None:
            cert_answer, cert_value = _resolve_cert(
                ctx.cert, item, identity, primary, ids, fs_map.get("mpaa", {}),
                keep.get("mpaa") or {},
                media_type.name, decisions["mpaa"] == FETCH_NOW, "mpaa" in rechecks,
                nfo_managed,
            )
            # Not asked (sites not due, TMDB without an answer) and
            # unavailable both leave the field's clock alone.
            outcomes["mpaa"] = FieldOutcome(
                transient=cert_answer.kind in (UNAVAILABLE, NOT_ASKED),
                value=cert_value,
                from_fallback=cert_answer.kind in (DERIVED, NONE),
            )
            providers["mpaa"] = cert_answer.source
            cert_kept = cert_answer.kind == REAL and cert_answer.source == "kodi"
        answered = [f for f in nonfinal if f in outcomes and not outcomes[f].transient]
        extracted = _extract_fields(values, answered)
        if cert_value is not None and "mpaa" in answered:
            extracted["mpaa"] = cert_value
        # A reopened fallback value whose chain now has nothing (the folder's
        # fallback was removed, or the new one has no text either) is cleared:
        # it was only ever there because of the old setting. Only a value Kodi
        # still holds exactly as metamender wrote it is reopened, so a user's
        # edit is never cleared.
        for f in reopened:
            if f in answered and outcomes[f].value is None:
                extracted[f] = ""
        fields_to_write, held = _plan_writes(
            extracted, item, nfo_managed, fs_map, identity, fill_only,
            {f: k["written_fp"] for f, k in keep.items()
             if f not in RATING_FIELDS and k.get("written_fp")},
            frozenset(missing),
        )
        stats["protected"] += len(extracted) - len(fields_to_write) - len(held)
        # Kodi shows a video file's own length over the library's runtime, so
        # a runtime written there would never be seen. The listing carries
        # the library's value only, so the file is looked up before a write.
        from_file: set[str] = set()
        if "runtime" in fields_to_write and kodi.file_runtime(media_type, kodi_id):
            del fields_to_write["runtime"]
            from_file.add("runtime")
            log.debug("Runtime left to the video file's length",
                      event="scan.runtime_from_file", identity=identity)

        ratings_source: str | None = None
        ratings_votes: int | None = None
        owned_slots = _owned_slots(fs_map, item.get("ratings") or {})
        slot_fps: dict[str, str] = {}
        rating_due = [f for f in nonfinal if f in RATING_FIELDS]
        if rating_due:
            (transient, new_ratings, ratings_source, ratings_votes,
             slot_fps) = _resolve_ratings(
                ctx, item, primary, identity, nfo_managed, owned_slots,
            )
            rating_outcome = FieldOutcome(
                transient=transient, value=None, from_fallback=False,
            )
            for f in rating_due:
                outcomes[f] = rating_outcome
            if new_ratings is not None:
                fields_to_write["ratings"] = new_ratings

        # Update now is the user's own request, so it only holds while keys
        # are being pressed.
        if fields_to_write:
            _hold_while_browsing(
                media_type, monitor,
                UPDATE_NOW_IDLE_SECONDS if reset else BROWSE_IDLE_SECONDS)
        written = _write_fields(
            ctx, kodi_id, title, identity, fields_to_write, stats,
        )
        if media_type is SET and "title" in written:
            # Kodi's scraper may still file a movie under this name later.
            tracker.add_set_names(identity, [str(fields_to_write["title"])])
        _keep_originals(
            tracker, media_type.name, identity, item, written, fields_to_write, fs_map,
            missing, keep,
        )

        # A field whose write was attempted and rejected by Kodi was NOT filled,
        # so its clock must not advance: otherwise aged content reaches FINAL on
        # the next scan and is never written again. Fields with nothing to write
        # (provider answered, value empty or unchanged) are a clean sample and
        # do advance.
        attempted = set(fields_to_write)
        if "ratings" in attempted:
            attempted.discard("ratings")
            attempted.update(RATING_FIELDS)
        write_failed = attempted - written

        # Provenance: the fingerprint of each value as written to Kodi. Rating
        # rows hold the per-slot fingerprints as JSON, merged over the slots
        # owned before so a slot not rewritten this scan stays owned.
        provenance: dict[str, str] = {
            f: fingerprint(fields_to_write[f])
            for f in written if f in fields_to_write
        }
        # A refill the provider answered but could not fill records the blank
        # as the field's value, so the same blank does not trigger it again.
        # One it could not answer (transient) records nothing: the field is
        # retried, and a fingerprint of the dead path would end that.
        for f in refills - written:
            if f in outcomes and outcomes[f].transient:
                continue
            provenance[f] = fingerprint(kodi_form(item.get(f)))
        # The same fingerprints in field_keep, which Reset tracker keeps, so
        # _keep_originals still knows metamender's own value after a reset.
        for f, fp in provenance.items():
            if f not in RATING_FIELDS:
                tracker.set_written_fp(media_type.name, identity, f, fp)
        if slot_fps and RATING_FIELDS & written:
            merged = dict(owned_slots)
            merged.update(slot_fps)
            for f in RATING_FIELDS & written:
                provenance[f] = json.dumps(merged, sort_keys=True)

        # Advance a field's clock ONLY when its own providers answered; a
        # transient field is retried next scan instead of being wrongly
        # sampled/finalized. A protected field is answered and advances.
        # Changed settings re-baseline it. Update now, and the rewrite after
        # a re-add, leave the clock of a field with history alone and record
        # only what was written: neither is a sample of the item's ageing.
        premiered = age_date(item, media_type)
        repeat_last = media_type is TVSHOW and age is not None and age < threshold
        for f in nonfinal:
            outcome = outcomes[f]
            if outcome.transient:
                stats["transient"] += 1
                tracker.record_field_reason(media_type.name, identity, f, REASON_UNCHECKED)
                continue
            if f in write_failed:
                continue
            fs = fs_map.get(f, {})
            new_count = 1 if f in rebaseline else int(fs.get("fetch_count") or 0) + 1
            next_due = compute_next_due(
                new_count, ctx.schedule, premiered, threshold, today,
                repeat_last=repeat_last,
            )
            if f in RATING_FIELDS:
                # Rating/votes are sourced from the named-slot ratings map;
                # record the chosen slot and its votes for staleness.
                source = ratings_source
                vote_count = ratings_votes
                from_fallback: bool | None = None
            else:
                # Source describes the value Kodi now holds, so it is recorded
                # only when the answer is in Kodi (written now, or already
                # equal); a dropped or protected answer keeps the old one. The
                # fallback flag follows a write, and a folder-language answer
                # equal to Kodi's value clears it: the value no longer depends
                # on the fallback language.
                source = providers.get(f) if f in written or f in held else None
                vote_count = None
                if f in written or f == "mpaa":
                    # A certification's flag is its answer's kind (derived or
                    # none is rechecked), whether or not anything was written.
                    from_fallback = outcome.from_fallback
                elif f in held and not outcome.from_fallback:
                    from_fallback = False
                else:
                    from_fallback = None
            stays_fallback = (
                from_fallback if from_fallback is not None
                else bool(fs.get("from_fallback"))
            )
            if stays_fallback:
                # Past the stability age the schedule no longer applies, so
                # the recheck is a month out; younger content keeps an
                # earlier schedule date.
                # A certification is rechecked monthly at any age.
                mature = f == "mpaa" or (age is not None and age >= threshold)
                next_due = fallback_recheck_due(None if mature else next_due, today)
            reason = REASON_FROM_FILE if f in from_file else _field_reason(
                f, written, held, extracted, nfo_managed, item, cert_kept,
            )
            if (reset or f in readd_refills) and int(fs.get("fetch_count") or 0) > 0:
                tracker.record_manual_check(
                    media_type.name, identity, f, settings_fp=fps[f],
                    written_value=provenance.get(f), source=source,
                    vote_count=vote_count, from_fallback=from_fallback,
                    reason=reason,
                )
            elif f in rebaseline:
                tracker.reset_field_clock(
                    media_type.name, identity, f,
                    next_retry=next_due, settings_fp=fps[f],
                    written_value=provenance.get(f), source=source,
                    vote_count=vote_count, from_fallback=from_fallback,
                    reason=reason,
                )
            else:
                tracker.record_field_fetch(
                    media_type.name, identity, f,
                    next_retry=next_due, settings_fp=fps[f],
                    written_value=provenance.get(f), source=source,
                    vote_count=vote_count, from_fallback=from_fallback,
                    fallback_recheck=f in rechecks, reason=reason,
                )
        _finish_lookups(ctx, identity, ids, today)
        tracker.commit()

        tracker.mark_cycle_processed(media_type.name, identity)
        stats["processed"] += 1

    # The last items' last_seen stamps, when they were skipped as excluded.
    tracker.commit()
    stats["tvdb_auth_failed"] = "tvdb" in breaker.auth_rejected()
    stats["tmdb_answered"] = breaker.answered("tmdb")
    stats["tvdb_answered"] = breaker.answered("tvdb")
    stats["fanart_auth_failed"] = "fanart" in breaker.auth_rejected()
    stats["fanart_answered"] = breaker.answered("fanart")
    log.info(
        "Scan complete",
        event="scan.complete",
        media_type=media_type.name,
        reset=reset,
        processed=stats["processed"],
        skipped=stats["skipped"],
        updated=stats["updated"],
        errors=stats["errors"],
        unreachable=stats["unreachable"],
        gone=stats["gone"],
        protected=stats["protected"],
        excluded=stats["excluded"],
        unmatched=stats["unmatched"],
        duplicate=stats["duplicate"],
        no_ids=stats["no_ids"],
        unknown_ids_accepted=shared.counts["unknown_ids_accepted"],
        episodes_found_by_tvdb=shared.counts["episodes_found_by_tvdb"],
        disabled=breaker.disabled(),
        duration_ms=int((time.perf_counter() - scan_start) * 1000),
    )

    return stats
