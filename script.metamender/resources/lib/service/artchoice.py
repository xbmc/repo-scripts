"""The Choose image button of the Details window: the slot's candidates are
fetched and shown in the picker, and the image the user chose goes to Kodi
with the slot hard-locked, so no later scan replaces it.

Opening the picker writes nothing: the slot's scan inputs are read the way
the scan reads them, without the scan's bookkeeping (first-seen
fingerprints, local art checks). The scan lock is taken only around the
write, never while the picker is open.

All of the pick's bookkeeping (the item's row when no scan made one yet,
lock, kept original, written fingerprint, written value and source, reason)
is one transaction committed before Kodi is written, so Kodi never holds a
pick the tracker does not protect; when Kodi refuses, every column is put
back as it was and a row the pick made goes again, so a fingerprint of an
image Kodi never took cannot make MetaMender's own earlier write look
foreign to the next scan. A pick never moves the maturity clock.

Logging:
    Logger: 'details'
    Key events:
        - details.pick_open (INFO): Choose image was pressed on a row
        - details.locked (INFO): Choose image refused, a scan is running
        - details.pick (INFO): The chosen image was written and locked
        - details.pick_no_identity (INFO): The item has no tracker key;
          nothing written
        - details.pick_changed (INFO): The slot's image or the item's
          identity changed since the picker opened; nothing written
        - details.pick_not_usable (WARNING): The chosen URL is not on TMDB's
          or fanart.tv's image host; nothing written
        - details.pick_save_failed (WARNING, ERROR when the commit raised):
          The bookkeeping could not be saved; nothing written
        - details.pick_refused (WARNING): Kodi refused the image; the
          bookkeeping is put back
        - details.error (ERROR): Putting the bookkeeping back failed; the
          slot stays locked; or Choose image raised
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import TYPE_CHECKING, Any, Callable, NamedTuple, Optional, Union

import xbmc
import xbmcgui

from resources.lib.data import kodi
from resources.lib.data.libraries import ART_SOURCE_FANART
from resources.lib.data.localart import MISSING, local_art_state
from resources.lib.data.media_types import SEASON, SET, MediaType
from resources.lib.data.nfo import NFO, UNREACHABLE
from resources.lib.data.tracker import REASON_LOCKED, SlotState, TrackerDB
from resources.lib.engine.art import (
    LOCAL,
    USER_SOURCE_SUFFIX,
    WEB_FANART,
    WEB_TMDB,
    classify,
    image_key,
    unwrap,
)
from resources.lib.engine.artpick import (
    SlotInputs,
    english_allowed,
    season_tie_break_for,
    slot_verdict,
    written_fp_for,
)
from resources.lib.engine.protect import fingerprint
from resources.lib.engine.scan import (
    candidate_fields,
    folder_language_rules,
    image_languages,
    item_kodi_ids,
    item_nfo_state,
    item_title,
)
from resources.lib.engine.scanctx import kodi_form
from resources.lib.engine.showkeys import ShowContext
from resources.lib.providers.languages import tmdb_language
from resources.lib.service import details
from resources.lib.service.artfetch import (
    SITE_NONE,
    Candidates,
    PickIds,
    SiteAnswer,
    can_ask,
    fetch_candidates,
    pick_ids,
)
from resources.lib.service.lock import acquire_scan_lock, release_scan_lock
from resources.lib.ui.artpicker_model import PickerInputs, build_picker
from resources.lib.ui.artpicker_window import show_picker_window
from resources.lib.ui.field_labels import FIELD_LABELS
from resources.lib.ui.setup_window import language_name
from resources.lib.utils import KodiQueryError, get_logger, lang, notify

if TYPE_CHECKING:
    from resources.lib.ui.details_model import DetailRow

log = get_logger('details')

PICKED = "picked"
CANCELLED = "cancelled"
SCAN_RUNNING = "scan_running"
# The slot's image or the item's identity changed since the picker opened.
CHANGED = "changed"
# The item has no tracker key (a season of a show without a TMDB id, an
# episode of a show Kodi does not list, a set left alone with no history
# row): a lock would be a row every such item shares.
NO_IDENTITY = "no_identity"
# The chosen URL is not on TMDB's or fanart.tv's image host.
NOT_USABLE = "not_usable"
# The bookkeeping could not be saved; Kodi was not written.
SAVE_FAILED = "save_failed"
# Kodi refused the image; the bookkeeping was put back.
KODI_REFUSED = "kodi_refused"


class Opened(NamedTuple):
    """The slot as the picker opened on it. ``identity`` and
    ``scan_identity`` are Details' two keys for the item (_read_identity);
    ``kodi_value`` is Kodi's value for the slot then."""

    media_type: MediaType
    kodi_id: int
    field: str
    identity: str
    scan_identity: str
    kodi_value: str
    title: str


def _image(value: Any) -> str:
    """What identifies the image a slot holds, whatever TMDB size Kodi
    stored it at."""
    return image_key(unwrap(kodi_form(value or "")))


def _reread_keys(
    tracker: TrackerDB, opened: Opened, item: dict[str, Any]
) -> Optional[tuple[str, str]]:
    """The item's two keys found again the way DetailsSession.load finds
    them; None when the set is gone or the rows may not be the item's: a
    second Kodi entry whose rows belong to the other entry, or Kodi could
    not say whose they are (Details offers no pick there)."""
    if opened.media_type is SET:
        return details._enrich_set(tracker, details._load_libraries(), item, opened.kodi_id)
    show_contexts: dict[int, ShowContext] = {}
    if opened.media_type is SEASON:
        show_contexts = details._enrich_season(tracker, item)
    identity, scan_identity, entry = details._read_identity(
        tracker, opened.media_type, item, opened.kodi_id, show_contexts, with_age=False)
    if entry != details.ENTRY_OWN:
        return None
    return identity, scan_identity


def _is_ours(opened: Opened, item: dict[str, Any], current: Any, ours: Optional[str]) -> bool:
    """The slot holds MetaMender's own last write, so the original from
    before it stays. A local file that no longer exists never counts:
    MetaMender never writes a local path, so a matching fingerprint is only
    the record of an earlier refill that found nothing (as
    scan._keep_originals)."""
    if fingerprint(current) != ours:
        return False
    path = unwrap(current)
    if classify(path) != LOCAL:
        return True
    media_path = "" if opened.media_type is SET else str(item.get("file") or "")
    return local_art_state(path, media_path) != MISSING


def _save_pick(
    tracker: TrackerDB, opened: Opened, saved: SlotState, item: dict[str, Any],
    current: Any, fp: str, provider: str,
) -> bool:
    """Lock the slot and record the pick as MetaMender's written value, in
    one commit; False, with nothing kept, when any of it failed.

    The image being replaced is kept as the original by the scan's rule
    (scan._keep_originals): unless it is MetaMender's own last write, whose
    original from before that write stays.

    An item no scan has tracked gets its items row here, or the pick's
    source would have nowhere to go: Details would not name the pick nor
    offer to restore a local original. The row holds only the title and the
    ids Kodi gives, as the scan stores them, and no Kodi id: a library
    update scan selects items by an unknown Kodi id, and the row must still
    be taken up as a new item's. It is stamped as seen today, so orphan
    pruning removes it, lock included, when the item leaves Kodi before a
    scan meets it."""
    mt, ident, field = opened.media_type.name, opened.identity, opened.field
    ours = written_fp_for(saved.keep or {}, saved.status or {})
    tmdb_id, imdb_id, tvdb_id, _untyped = item_kodi_ids(item, opened.media_type)
    try:
        ok = (
            (saved.tracked or (
                tracker.upsert_item(
                    mt, ident, title=item_title(item, opened.media_type),
                    tmdb_id=tmdb_id, imdb_id=imdb_id, tvdb_id=tvdb_id) != -1
                and tracker.update_last_seen(mt, ident, date.today().isoformat())))
            and tracker.set_locked(mt, ident, field, True)
            and (_is_ours(opened, item, current, ours)
                 or tracker.keep_original(mt, ident, field, current))
            and tracker.set_written_fp(mt, ident, field, fp)
            and tracker.record_pick(mt, ident, field, fp, provider + USER_SOURCE_SUFFIX)
            and tracker.record_field_reason(mt, ident, field, REASON_LOCKED)
        )
        if ok:
            tracker.commit()
            return True
        # The failing setter logged its own error.
        log.warning("The pick could not be saved, nothing written",
                    event="details.pick_save_failed", identity=ident,
                    media_type=mt, field=field)
    except sqlite3.Error:
        log.exception("The pick could not be saved, nothing written",
                      event="details.pick_save_failed", identity=ident,
                      media_type=mt, field=field)
    tracker.rollback()
    return False


def _put_back(tracker: TrackerDB, opened: Opened, saved: SlotState) -> None:
    """Undo a saved pick Kodi refused. When that fails the slot stays
    locked, so no scan acts on it until the user unlocks it."""
    mt, ident, field = opened.media_type.name, opened.identity, opened.field
    try:
        if tracker.write_back_slot(mt, ident, field, saved):
            tracker.commit()
            return
        log.error("Failed to put the slot back after a refused pick",
                  event="details.error", identity=ident, media_type=mt, field=field)
    except sqlite3.Error:
        log.exception("Failed to put the slot back after a refused pick",
                      event="details.error", identity=ident, media_type=mt, field=field)
    tracker.rollback()


def write_pick(tracker: TrackerDB, opened: Opened, url: str, provider: str) -> str:
    """Write the chosen image to Kodi and hard-lock the slot. The caller
    holds the scan lock.

    Kodi is re-read first: the picker may have been open while a scraper,
    the user or a scan changed the image or the item's identity, and the
    original kept is the image Kodi holds now. Returns PICKED, NOT_USABLE,
    NO_IDENTITY, CHANGED or SAVE_FAILED (each with nothing written), or
    KODI_REFUSED (the bookkeeping put back as before the pick)."""
    mt, field = opened.media_type, opened.field
    if classify(url) not in (WEB_TMDB, WEB_FANART):
        log.warning("The chosen image is not on a known image host",
                    event="details.pick_not_usable", identity=opened.identity,
                    media_type=mt.name, field=field, url=url)
        return NOT_USABLE
    if not opened.identity:
        log.info("Pick refused, the item has no tracker key",
                 event="details.pick_no_identity", media_type=mt.name,
                 item_id=opened.kodi_id, field=field)
        return NO_IDENTITY
    item = kodi.get_item_by_id(mt, opened.kodi_id, art=True) or {}
    keys = _reread_keys(tracker, opened, item) if item else None
    if (keys != (opened.identity, opened.scan_identity)
            or _image(item.get(field)) != _image(opened.kodi_value)):
        log.info("Pick refused, the image or the item changed since the picker opened",
                 event="details.pick_changed", identity=opened.identity,
                 media_type=mt.name, field=field)
        return CHANGED
    saved = tracker.read_slot(mt.name, opened.identity, field)
    current = kodi_form(item.get(field) or "")
    fp = fingerprint(kodi_form(url))
    if not _save_pick(tracker, opened, saved, item, current, fp, provider):
        return SAVE_FAILED
    if kodi.update_item(opened.kodi_id, mt, opened.title, **{field: url}):
        log.info("Chosen image written and locked", event="details.pick",
                 identity=opened.identity, media_type=mt.name, field=field,
                 provider=provider)
        return PICKED
    log.warning("Kodi refused the chosen image", event="details.pick_refused",
                identity=opened.identity, media_type=mt.name, field=field)
    _put_back(tracker, opened, saved)
    return KODI_REFUSED


# What the user is told for each outcome; PICKED and CANCELLED need no word.
_OUTCOME_MESSAGES = {
    SCAN_RUNNING: 32344,  # A scan is already running
    CHANGED: 32798,
    NOT_USABLE: 32801,
    SAVE_FAILED: 32799,
    KODI_REFUSED: 32800,
    NO_IDENTITY: 32819,
}
# Told for an unexpected error anywhere in Choose image.
_FAILED_MESSAGE = 32818
_LOOKING_UP = 32797
_ITEM_NOT_FOUND = 32345


class _Slot(NamedTuple):
    """One slot as the picker opens on it: what it writes against
    (``opened``), what the sites are asked with, and the scan's inputs for
    the "MetaMender's pick" marker."""

    opened: Opened
    # The item as the picker's heading names it (Details' own heading).
    title: str
    ids: PickIds
    no_ids: bool
    slot: SlotInputs
    locked: bool
    verdict: Optional[str]
    nfo_unknown: bool
    unmanaged: bool
    image_languages: tuple[str, ...]
    tmdb_language: str
    api_key: str
    fanart_client_key: str
    show_seasons: list[int]


class _Refusal(NamedTuple):
    outcome: str
    message: int


def _show_seasons(item: dict[str, Any]) -> list[int]:
    """A season's show's library season numbers, the reference of the
    fanart.tv season poster tie-break, as the scan reads them; [] when Kodi
    does not answer."""
    try:
        seasons = kodi.get_seasons_for_scan({}, tvshowid=int(item.get("tvshowid") or -1))
    except KodiQueryError:
        return []
    number = item.get("season")
    for season in seasons:
        if season.get("season") == number:
            return list(season.get("show_seasons") or [])
    return []


def _gather(media_type: MediaType, kodi_id: int, field: str) -> Union[_Slot, _Refusal]:
    """Read the slot the way the scan reads it, writing nothing; a refusal
    when the item is gone or has no tracker key to lock the slot under."""
    item = kodi.get_item_by_id(media_type, kodi_id, art=True)
    if not item:
        return _Refusal(CHANGED, _ITEM_NOT_FOUND)
    settings = details._load_settings()
    libraries = details._load_libraries()
    tracker = TrackerDB(details._get_db_path())
    try:
        show_contexts: dict[int, ShowContext] = {}
        if media_type is SEASON:
            show_contexts = details._enrich_season(tracker, item)
        if media_type is SET:
            keys = details._enrich_set(tracker, libraries, item, kodi_id)
            if keys is None:
                return _Refusal(CHANGED, _ITEM_NOT_FOUND)
            identity, scan_identity = keys
        else:
            identity, scan_identity, entry = details._read_identity(
                tracker, media_type, item, kodi_id, show_contexts, with_age=False)
            if entry != details.ENTRY_OWN:
                return _Refusal(NO_IDENTITY, details.ENTRY_MESSAGES.get(
                    entry, details.ENTRY_MESSAGES[details.ENTRY_UNDECIDED]))
        if not identity:
            return _Refusal(NO_IDENTITY, _OUTCOME_MESSAGES[NO_IDENTITY])
        tracked = tracker.get_item(media_type.name, identity)
        keep_entry = tracker.get_keep(media_type.name, identity).get(field) or {}
        fs = tracker.get_field_status_map(media_type.name, identity).get(field) or {}
        first_fp = tracker.get_first_fp(media_type.name, identity, field)
    finally:
        tracker.close()

    # The library's settings as the scan applies them (scan.run_scan): a
    # folder without a language is looked up in Kodi's, and then its art
    # with text only fills an empty slot.
    file_path = str(item.get("file") or "")
    lib = libraries.for_file(file_path)
    folder_language, fallback_lang, art_source = "", "", "tmdb"
    # No scan picks for the slot: the item is in no included library or
    # folder, the art type is not ticked, or it is a set the scan leaves
    # alone (scan.run_scan's gates and candidate_fields).
    unmanaged = lib is None or (media_type is SET and not scan_identity)
    if lib is not None:
        included_here, folder_language, fallback_lang = libraries.folder_settings(
            file_path, lib)
        fallback_lang = fallback_lang.strip()
        art_source = "fanart" if lib.art_source == ART_SOURCE_FANART else "tmdb"
        unmanaged = (unmanaged or not (lib.included and included_here)
                     or field not in candidate_fields(media_type, lib.fields()))
    language, fill_only = folder_language_rules(folder_language, str(settings["ui_language"]))

    raw = str(item.get(field) or "")
    current = kodi_form(raw)
    path = unwrap(current)
    missing: set[str] = set()
    if classify(path) == LOCAL:
        media_path = "" if media_type is SET else file_path
        if local_art_state(path, media_path) == MISSING:
            missing.add(field)
    state = item_nfo_state(media_type, item)
    protected = field in fill_only or state == NFO
    verdict = slot_verdict(field, current, first_fp, written_fp_for(keep_entry, fs),
                           field in missing, protected)
    slot = SlotInputs(field, art_source, language, fallback_lang,
                      "" if field in missing else raw,
                      english_allowed(field, item, fs, keep_entry, missing))
    ids = pick_ids(media_type, item, tracked)
    title = str(item.get("title") or "")
    return _Slot(
        opened=Opened(media_type, kodi_id, field, identity, scan_identity, raw, title),
        title=details._heading(media_type, item),
        ids=ids,
        no_ids=not can_ask(media_type, ids, field),
        slot=slot,
        locked=bool(keep_entry.get("locked")),
        verdict=verdict,
        nfo_unknown=state == UNREACHABLE,
        unmanaged=unmanaged,
        image_languages=image_languages(language, fallback_lang),
        tmdb_language=tmdb_language(language),
        api_key=str(settings.get("tmdb_api_key") or ""),
        fanart_client_key=str(settings.get("fanart_client_key") or ""),
        show_seasons=_show_seasons(item) if media_type is SEASON else [],
    )


def _fetch(target: _Slot, should_stop: Callable[[], bool]) -> Candidates:
    """Both sites' candidates; none asked when neither has an id."""
    if target.no_ids:
        none = SiteAnswer(SITE_NONE, None)
        return Candidates(none, none, False)
    return fetch_candidates(
        target.opened.media_type, target.ids, target.opened.field,
        target.image_languages, target.tmdb_language, target.api_key,
        target.fanart_client_key, should_stop,
    )


def _read_and_fetch(
    media_type: MediaType, kodi_id: int, field: str,
) -> tuple[Union[_Slot, _Refusal], Optional[Candidates]]:
    """The slot and its candidates behind one progress dialog, which is up
    from the first share access (NFO, local art) on; Back and Kodi shutting
    down cancel it. Candidates are None when refused or cancelled before
    the fetch."""
    monitor = xbmc.Monitor()
    dialog = xbmcgui.DialogProgress()
    dialog.create(lang(FIELD_LABELS.get(field, 0)) or field, lang(_LOOKING_UP))

    def should_stop() -> bool:
        return bool(dialog.iscanceled() or monitor.abortRequested())

    try:
        target = _gather(media_type, kodi_id, field)
        if isinstance(target, _Refusal) or should_stop():
            return target, None
        return target, _fetch(target, should_stop)
    finally:
        dialog.close()


def _write(target: _Slot, url: str, provider: str) -> str:
    """write_pick under the scan lock, taken again now: a scan may have
    started while the picker was open. The lock is released and the tracker
    closed whatever write_pick raises (its rollback can raise too)."""
    if not acquire_scan_lock():
        log.info("A scan is already running, skipping the action",
                 event="details.locked", action="choose", field=target.opened.field)
        return SCAN_RUNNING
    tracker = None
    try:
        tracker = TrackerDB(details._get_db_path())
        return write_pick(tracker, target.opened, url, provider)
    finally:
        try:
            release_scan_lock()
        finally:
            if tracker is not None:
                tracker.close()


def _choose(media_type: MediaType, kodi_id: int, field: str) -> str:
    """choose_image's flow; every outcome but an exception is told here."""
    # A running scan writes the tracker for long stretches: the press says
    # so at once rather than after the fetch and the user's choice.
    if not acquire_scan_lock():
        log.info("A scan is already running, skipping the action",
                 event="details.locked", action="choose", field=field)
        notify(lang(_OUTCOME_MESSAGES[SCAN_RUNNING]))
        return SCAN_RUNNING
    release_scan_lock()
    target, candidates = _read_and_fetch(media_type, kodi_id, field)
    if isinstance(target, _Refusal):
        notify(lang(target.message))
        return target.outcome
    if candidates is None or candidates.cancelled:
        return CANCELLED
    slot = target.slot
    season = target.ids.season
    if media_type is SEASON and season is not None:
        slot = slot._replace(tie_break=season_tie_break_for(
            candidates.fanart.record, season, target.show_seasons))
    view = build_picker(PickerInputs(
        field=field, title=target.title, slot=slot, candidates=candidates,
        kodi_value=target.opened.kodi_value, locked=target.locked, verdict=target.verdict,
        nfo_unknown=target.nfo_unknown, media_type=media_type.name, no_ids=target.no_ids,
        season=season, unmanaged=target.unmanaged,
    ), lang, language_name)
    if isinstance(view, int):
        notify(lang(view))
        return CANCELLED
    row = show_picker_window(view)
    if row is None:
        return CANCELLED
    outcome = _write(target, row.url, row.provider)
    message = _OUTCOME_MESSAGES.get(outcome)
    if message is not None:
        notify(lang(message))
    return outcome


def choose_image(session: details.DetailsSession, row: DetailRow) -> str:
    """The Choose image button on an art row: refuse at once while a scan
    runs, read the slot, fetch its candidates, show the picker, and write
    the chosen image under the scan lock. The outcome is told to the user
    here and returned: PICKED, CANCELLED (Back during the fetch, a message
    instead of the window, or Close) or one of write_pick's refusals. An
    error anywhere is logged and told as SAVE_FAILED."""
    field = row.key
    log.info("Choose image opened", event="details.pick_open", field=field,
             media_type=session.media_type.name)
    try:
        outcome = _choose(session.media_type, session.kodi_id, field)
    except Exception:
        log.exception("Choose image failed", event="details.error", field=field)
        notify(lang(_FAILED_MESSAGE))
        return SAVE_FAILED
    return outcome
