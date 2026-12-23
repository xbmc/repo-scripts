"""Service side of the item details window: open it for a library item,
and restore or unlock a field from it.

Logging:
    Logger: 'details'
    Key events:
        - details.open_invalid (WARNING): Details asked for an unsupported
          type or a bad id
        - details.open_notfound (WARNING): The item is not in the library
        - details.locked (INFO): Restore, Keep, Unlock or Choose image
          skipped, a scan is running
        - details.restored / details.restore_changed / details.restore_failed
          (cause=lock: the lock could not be saved; cause=kodi: Kodi refused)
        - details.restore_gone (INFO): The local file a pick replaced is
          gone, nothing restored
        - details.decorate_failed (WARNING): A show's newest episode date
          could not be read; its age counts from its first air date
        - details.identity_changed (INFO): Keep or Unlock wrote nothing, a
          scan moved the item's row to another key since the window opened
        - details.entry_changed (INFO): Restore, Keep or Unlock wrote
          nothing, the rows may no longer be the item's own or Kodi did not
          answer about the item
        - details.unlocked (INFO): only once the unlock is committed
        - details.error (ERROR): Reading the item or a window action raised
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from resources.lib.data import kodi
from resources.lib.data.identity import compute_identity
from resources.lib.data.libraries import LibraryConfig, load_libraries, resolve_country
from resources.lib.data.localart import MISSING, local_art_state
from resources.lib.data.media_types import (
    EPISODE,
    MOVIE,
    SEASON,
    SET,
    TVSHOW,
    MediaType,
)
from resources.lib.data.presets import load_preset
from resources.lib.data.tracker import REASON_LOCKED, TrackerDB
from resources.lib.engine.art import (
    ART_FIELDS,
    LOCAL,
    USER_SOURCE_SUFFIX,
    classify,
    unwrap,
)
from resources.lib.engine.scan import candidate_fields, item_fields
from resources.lib.engine.scanctx import holds_written_value
from resources.lib.engine.sets import (
    LEFT_DUPLICATE,
    LEFT_OFF,
    LEFT_SHARED,
    SetPlan,
    describe_set,
    user_moved,
)
from resources.lib.engine.showkeys import ShowContext, context_for, load_show_contexts
from resources.lib.service import actions
from resources.lib.service.actions import _init_logging
from resources.lib.service.daemon import (
    _get_db_path,
    _get_sources_config_path,
    _load_settings,
)
from resources.lib.service.lock import acquire_scan_lock, release_scan_lock
from resources.lib.ui.setup_window import language_name
from resources.lib.utils import KodiQueryError, get_logger, lang, notify

if TYPE_CHECKING:
    from resources.lib.ui.details_model import DetailRow

log = get_logger('details')

_DBTYPE_TO_MEDIA_TYPE = {
    "movie": MOVIE, "episode": EPISODE, "tvshow": TVSHOW, "season": SEASON, "set": SET,
}
# Certifications are scanned for movies and shows only (scan._cert_config).
_CERT_TYPES = frozenset({"movie", "tvshow"})

# The rating slots are rebuilt from several providers on every scan, so a
# single kept value is neither meaningful to restore nor stable to lock.
RESTORABLE_EXCLUDED = frozenset({"rating", "votes", "ratings"})

RESTORED = "restored"
KEPT = "kept"
CHANGED = "changed"
NOT_RESTORABLE = "not_restorable"
LOCK_FAILED = "lock_failed"
FAILED = "failed"
ORIGINAL_GONE = "original_gone"


def can_restore(
    field: str, current: Any, fs: dict[str, Any], keep: dict[str, Any]
) -> bool:
    """An original is kept and Kodi still holds MetaMender's own value.

    ``keep`` is the item's get_keep() map; scanctx.holds_written_value
    decides whether the value is MetaMender's own. A local art file kept by
    a scan is one that no longer exists (a scan never replaces an existing
    one), so putting its path back would only break the art again. A pick
    does replace existing local files, so a slot the user picked for may
    restore its local original; restore_field checks the file is still
    there, as checking a share while rows are built would stall the window.
    """
    if field in RESTORABLE_EXCLUDED:
        return False
    entry = keep.get(field) or {}
    if not entry.get("has_original"):
        return False
    local_original = (field in ART_FIELDS
                      and classify(unwrap(str(entry.get("original") or ""))) == LOCAL)
    if local_original and not str(fs.get("source") or "").endswith(USER_SOURCE_SUFFIX):
        return False
    return holds_written_value(field, current, fs, entry)


def restore_field(
    tracker: TrackerDB, media_type: MediaType, kodi_id: int, identity: str, field: str
) -> str:
    """Lock the field, then write the kept original back to Kodi.

    Kodi is re-read first: the window may have been open while the user or a
    scraper changed the value, and overwriting that would lose it. The lock
    is committed before Kodi is written, so a value Kodi now holds is never
    unprotected; a lock that cannot be saved writes nothing. Returns
    RESTORED, NOT_RESTORABLE (a rating field, nothing written), CHANGED
    (nothing written), LOCK_FAILED (nothing written), FAILED (Kodi refused
    the write; the lock is put back as it was), ORIGINAL_GONE (the local
    file a pick replaced no longer exists; nothing written). Provenance is
    left alone: the field now holds the original, not a value MetaMender
    wrote. A restored show title moves no episode row: episodes are keyed
    on their show's ids, and a show with none is followed by the next
    scan (TrackerDB.adopt_episode_key).
    """
    if field in RESTORABLE_EXCLUDED:
        return NOT_RESTORABLE
    keep = tracker.get_keep(media_type.name, identity)
    fs = tracker.get_field_status_map(media_type.name, identity).get(field, {})
    item = kodi.get_item_by_id(media_type, kodi_id) or {}
    if not can_restore(field, item.get(field), fs, keep):
        log.info(
            "Restore refused, value is no longer MetaMender's",
            event="details.restore_changed", identity=identity,
            media_type=media_type.name, field=field,
        )
        return CHANGED
    original = keep[field]["original"]
    if field in ART_FIELDS and _local_original_gone(media_type, item, original):
        log.info(
            "Restore refused, the original image file is gone",
            event="details.restore_gone", identity=identity,
            media_type=media_type.name, field=field,
        )
        return ORIGINAL_GONE
    was_locked = bool(keep[field].get("locked"))
    if not _save_lock(tracker, media_type, identity, field, True):
        log.warning(
            "The lock could not be saved, nothing restored",
            event="details.restore_failed", identity=identity,
            media_type=media_type.name, field=field, cause="lock",
        )
        return LOCK_FAILED
    current_title = str(item.get("title") or "")
    if not kodi.update_item(kodi_id, media_type, current_title, **{field: original}):
        log.warning(
            "Kodi refused the restore",
            event="details.restore_failed", identity=identity,
            media_type=media_type.name, field=field, cause="kodi",
        )
        if not was_locked:
            _save_lock(tracker, media_type, identity, field, False)
        return FAILED
    tracker.record_field_reason(media_type.name, identity, field, REASON_LOCKED)
    _commit_reason(tracker, media_type, identity, field)
    log.info(
        "Original restored and field locked",
        event="details.restored", identity=identity,
        media_type=media_type.name, field=field,
    )
    return RESTORED


def _local_original_gone(media_type: MediaType, item: dict[str, Any], original: Any) -> bool:
    """The kept original is a local file that is provably gone. A share that
    cannot be read does not count: the file may well come back with it. A
    set has no video of its own, so only the art's folder is asked (as
    scan._check_local_art)."""
    path = unwrap(str(original or ""))
    if classify(path) != LOCAL:
        return False
    media_path = "" if media_type is SET else str(item.get("file") or "")
    return local_art_state(path, media_path) == MISSING


def _commit_reason(
    tracker: TrackerDB, media_type: MediaType, identity: str, field: str
) -> None:
    """Commit the "locked" reason after a restore. A failure is logged and
    swallowed: the lock is saved and Kodi holds the original, so the user is
    told what happened to those, not a database error."""
    try:
        tracker.commit()
    except sqlite3.Error:
        log.exception("Failed to record the locked reason", event="details.error",
                      identity=identity, media_type=media_type.name, field=field)


def _save_lock(
    tracker: TrackerDB, media_type: MediaType, identity: str, field: str, locked: bool
) -> bool:
    """Set the lock flag and commit it; False, with nothing kept, when either
    failed."""
    try:
        if tracker.set_locked(media_type.name, identity, field, locked):
            tracker.commit()
            return True
    except sqlite3.Error:
        log.exception("Failed to save the lock", event="details.error",
                      identity=identity, media_type=media_type.name, field=field)
    tracker.rollback()
    return False


def keep_field(
    tracker: TrackerDB, media_type: MediaType, identity: str, field: str
) -> str:
    """Lock the field as Kodi holds it now, so MetaMender leaves it alone
    (Keep this value): the way to keep a hand edit, which has no original to
    restore. Kodi is not written. Returns KEPT, NOT_RESTORABLE (a rating
    field, nothing saved) or LOCK_FAILED (nothing saved). The "locked"
    reason is recorded with the lock, so an unlock later shows the field as
    due again."""
    if field in RESTORABLE_EXCLUDED:
        return NOT_RESTORABLE
    try:
        saved = tracker.set_locked(media_type.name, identity, field, True)
        if saved:
            # A reason that cannot be recorded (the tracker logs it) costs
            # only the displayed reason; the lock is what matters.
            tracker.record_field_reason(media_type.name, identity, field, REASON_LOCKED)
            tracker.commit()
    except sqlite3.Error:
        log.exception("Failed to save the lock", event="details.error",
                      identity=identity, media_type=media_type.name, field=field)
        saved = False
    if not saved:
        tracker.rollback()
        log.warning(
            "The lock could not be saved, field not kept",
            event="details.keep_failed", identity=identity,
            media_type=media_type.name, field=field,
        )
        return LOCK_FAILED
    log.info(
        "Field kept as it is and locked",
        event="details.kept", identity=identity,
        media_type=media_type.name, field=field,
    )
    return KEPT


def unlock_field(
    tracker: TrackerDB, media_type: MediaType, identity: str, field: str
) -> bool:
    """Let MetaMender update the field again from the next scan on; the kept
    original stays. The field may be settled, and a lock flag alone would
    leave it settled forever, so it is made due at the next scan. False when
    the tracker could not save it; the field then stays locked."""
    try:
        # Art locked for "changed outside MetaMender" would otherwise be
        # judged against the old first-seen URL and lock again, hence the
        # first-seen forget.
        saved = (tracker.set_locked(media_type.name, identity, field, False)
                 and tracker.forget_field_fingerprint(media_type.name, identity, field)
                 and tracker.forget_first_fp(media_type.name, identity, field))
        if saved:
            tracker.commit()
    except sqlite3.Error:
        log.exception("Failed to save the unlock", event="details.error",
                      identity=identity, media_type=media_type.name, field=field)
        saved = False
    if not saved:
        tracker.rollback()
        return False
    log.info(
        "Field unlocked",
        event="details.unlocked", identity=identity,
        media_type=media_type.name, field=field,
    )
    return True


@dataclass
class DetailsView:
    """What the window shows: the item, the header's short line, the rows."""

    heading: str
    sub: str
    rows: list[DetailRow]


def _decorate(
    tracker: TrackerDB, media_type: MediaType, item: dict[str, Any],
    show_contexts: dict[int, ShowContext], with_age: bool = True,
) -> None:
    """Give the item what the scan puts on it before computing its identity
    and age: an episode its ``show_key`` from its show's context (none when
    Kodi does not list the show, so it has no identity), a show its newest
    episode date (``age_date``). A failed show context read raises
    KodiQueryError: no other key is the scan's. A failed newest-episode
    read leaves the show's age to its first air date, as in the scan.
    Without ``with_age`` the show's date is not asked for: a key never
    depends on it."""
    if media_type is EPISODE:
        context = context_for(tracker, show_contexts, int(item.get("tvshowid") or -1))
        if context is None:
            item.pop("show_key", None)
        else:
            item["show_key"] = context.show_key
    elif media_type is TVSHOW and with_age:
        tvshowid = int(item.get("tvshowid") or -1)
        if tvshowid < 0:
            return
        try:
            newest = kodi.newest_episode_dates(tvshowid).get(tvshowid)
        except KodiQueryError:
            log.warning("Newest episode date unavailable, the show ages from its first air date",
                        event="details.decorate_failed", tvshowid=tvshowid)
            return
        if newest:
            item["age_date"] = newest


def _holder_identity(
    tracker: TrackerDB, media_type: MediaType, other: dict[str, Any],
    show_contexts: dict[int, ShowContext],
) -> str | None:
    """The identity the row's recorded Kodi entry computes, given its show's
    ids as the scan's _cached_lookup gives them; None when its show cannot
    be read or Kodi does not list it, which counts as Kodi not answering."""
    if media_type not in (SEASON, EPISODE):
        return compute_identity(other, media_type)
    try:
        context = context_for(tracker, show_contexts, int(other.get("tvshowid") or -1))
    except KodiQueryError:
        return None
    if context is None:
        return None
    if media_type is SEASON:
        other["show_tmdb_id"] = context.tmdb or None
    else:
        other["show_key"] = context.show_key
    return compute_identity(other, media_type)


# Whose the rows _read_identity found are: the item's own; the other Kodi
# entry's for the same file; or not known, because Kodi did not answer about
# the entry the row records (the scan leaves the item unchecked then).
ENTRY_OWN = ""
ENTRY_SECOND = "second"
ENTRY_UNDECIDED = "undecided"
# What each window, press and picker tells when the rows may not be the
# item's own, by whose they are: another Kodi entry for the same file holds
# them, or Kodi could not say. A state not listed here reads as the latter.
ENTRY_MESSAGES = {ENTRY_SECOND: 32789, ENTRY_UNDECIDED: 32825}


def _read_identity(
    tracker: TrackerDB, media_type: MediaType, item: dict[str, Any], kodi_id: int,
    show_contexts: dict[int, ShowContext], with_age: bool = True,
) -> tuple[str, str, str]:
    """(the key the item's rows are under now, the key the scan uses, whose
    the rows are: ENTRY_OWN, ENTRY_SECOND or ENTRY_UNDECIDED), found the way
    scan._resolve_identity finds them but without its
    writes: opening the window must change nothing, so a row the next scan
    would adopt is read under its current identity. The two keys differ only
    for such a row. An episode's row is found as adopt_episode_key would
    move it, without the full-scan exception or the replaced-file fallback,
    which need the scan's listing.

    The item is decorated first (_decorate), so its key and age are the
    scan's; a caller that shows no age passes ``with_age=False``.
    ``show_contexts`` holds the shows already read and takes any the
    holder's needs. The row's recorded Kodi id is asked about with
    lookup_item: a gone entry (a re-add) is an expected answer, not a
    warning. When Kodi does not answer about the holder, or the holder's
    show cannot be read or is not listed, the row is read under its current
    key as ENTRY_UNDECIDED, without actions: the scan leaves the item
    unchecked then, and neither decides nor writes anything."""
    _decorate(tracker, media_type, item, show_contexts, with_age)
    identity = compute_identity(item, media_type)
    if not identity:
        # A season of a show with no TMDB id, an episode of a show Kodi does
        # not list: the scan skips it, so it has no row.
        return "", "", ENTRY_OWN
    file_path = item.get("file", "")
    own = "{}|{}".format(identity, file_path)
    if media_type is EPISODE:
        adoptable = tracker.adoptable_episode_key(own, kodi_id, file_path)
        if adoptable is not None:
            return adoptable, own, ENTRY_OWN
    row = tracker.get_item(media_type.name, own)
    row_identity = own
    if row is None:
        # An id written back to Kodi changes the identity the item computes;
        # the row stays under the old one until the next scan adopts it.
        # Restore and Unlock on the old identity are carried along by that
        # adoption.
        if media_type is EPISODE:
            adoptable = tracker.adoptable_episode_key(identity, kodi_id, file_path)
        else:
            adoptable = tracker.adoptable_identity(media_type.name, identity, kodi_id)
        if adoptable is not None:
            return adoptable, identity, ENTRY_OWN
        row = tracker.get_item(media_type.name, identity)
        row_identity = identity
    holder = row.get("kodi_id") if row else None
    if holder is None or holder == kodi_id:
        return row_identity, row_identity, ENTRY_OWN
    status, other = kodi.lookup_item(media_type, holder)
    if status == kodi.ITEM_FAILED:
        return row_identity, row_identity, ENTRY_UNDECIDED
    other_identity = (_holder_identity(tracker, media_type, other, show_contexts)
                      if other is not None else "")
    if other_identity is None:
        return row_identity, row_identity, ENTRY_UNDECIDED
    if other is not None and other_identity == identity:
        if other.get("file") == file_path:
            return row_identity, row_identity, ENTRY_SECOND
        return own, own, ENTRY_OWN
    return row_identity, row_identity, ENTRY_OWN


def _enrich_season(tracker: TrackerDB, item: dict[str, Any]) -> dict[int, ShowContext]:
    """Give a season what Kodi does not: its show's folder (which places it in
    a library) and TMDB and TheTVDB ids, from its show's context as the scan
    lists seasons (kodi.get_seasons_for_scan). Returns the contexts read, for
    _read_identity. Raises KodiQueryError when Kodi cannot answer."""
    show_id = int(item.get("tvshowid") or -1)
    contexts = load_show_contexts(tracker, [show_id])
    context = contexts.get(show_id)
    show = kodi.get_item_by_id(TVSHOW, show_id)
    item["file"] = str((show or {}).get("file") or "")
    item["show_tmdb_id"] = (context.tmdb or None) if context is not None else None
    item["show_tvdb_id"] = (context.tvdb or None) if context is not None else None
    return contexts


def _load_libraries() -> LibraryConfig:
    """The library configuration, empty when none is saved."""
    return load_libraries(_get_sources_config_path()) or LibraryConfig()


def _enrich_set(
    tracker: TrackerDB, libraries: LibraryConfig, item: dict[str, Any], setid: int,
) -> tuple[str, str] | None:
    """Give a set what Kodi does not, from the set planning as the next scan
    would make it (sets.describe_set): the member file whose library it
    follows, its age, its collection, its member files (its NFO state is
    theirs), why it is left alone and the movies MetaMender moved into it.
    Returns (the key its rows are under, the key the scan uses), the second
    "" for a set the scan leaves alone; None when Kodi no longer has the
    set."""
    plan = describe_set(setid, libraries, tracker)
    if plan is None:
        return None
    item.update(
        file=plan.file, premiered=plan.premiered, collection_id=plan.collection_id,
        member_files=plan.member_files, set_reason=plan.reason,
        set_unasked=plan.unasked,
        set_reason_name=_set_reason_name(plan, libraries),
        set_moves=_moves_into(tracker, setid),
    )
    if plan.reason is None and plan.collection_id:
        identity = compute_identity(item, SET)
        return identity, identity
    # Left alone now, a set keeps the history of its time as the managed
    # set (originals, locks), under the row that records it.
    return tracker.identities_by_kodi_id(SET.name).get(setid, ""), ""


def _set_reason_name(plan: SetPlan, libraries: LibraryConfig) -> str:
    """What the left-alone reason names: the library without the Movie sets
    tick, or the set a duplicate merges into or a shared set shares with."""
    if plan.reason == LEFT_OFF:
        lib = libraries.for_file(plan.file)
        return lib.label if lib is not None else ""
    if plan.reason in (LEFT_DUPLICATE, LEFT_SHARED) and plan.managed_setid is not None:
        other = kodi.get_item_by_id(SET, plan.managed_setid)
        return str((other or {}).get("title") or "")
    return ""


def _moves_into(tracker: TrackerDB, setid: int) -> list[dict[str, Any]]:
    """The movies MetaMender moved into the set, named as Kodi names them
    now (by their tracker key when Kodi no longer has that movie)."""
    moves = []
    for move in tracker.moves_into(setid):
        movie = kodi.get_item_by_id(MOVIE, int(move.get("kodi_id") or 0)) or {}
        moves.append({"title": str(movie.get("title") or move["identity"]),
                      "from_name": move.get("from_name"), "moved_on": move.get("moved_on")})
    return moves


def _add_set_move(tracker: TrackerDB, item: dict[str, Any], movieid: int) -> None:
    """Put a movie's set move on the item (``set_move``) for its Ids row:
    moved by MetaMender, or since put in another set by the user (``readded``
    when Kodi has since re-added the movie, so the move is no longer
    MetaMender's to judge). Kodi is
    asked about the movie's set only when a move is recorded."""
    move = tracker.get_set_move(compute_identity(item, MOVIE))
    if move is None:
        return
    setid = kodi.get_movie_setid(movieid)
    if setid is None:
        return
    if user_moved(move, movieid, setid):
        if setid:
            other = kodi.get_item_by_id(SET, setid)
            item["set_move"] = {
                "user": True, "set": str((other or {}).get("title") or ""),
                "readded": bool(move.get("locked")) and int(move.get("kodi_id") or 0) != movieid,
            }
    elif int(move.get("kodi_id") or 0) == movieid:
        item["set_move"] = {"user": False, "from_name": move.get("from_name"),
                            "moved_on": move.get("moved_on")}


def certifications_on(media_type: MediaType, enabled_fields: frozenset[str]) -> bool:
    """Certifications are switched on for this media type."""
    return "mpaa" in enabled_fields and media_type.name in _CERT_TYPES


def cert_country_usable(cert_country: str | None) -> bool:
    """The configured country has a usable preset, as scan._cert_config
    requires. Not logged: the scan reports an unusable preset, and the
    window asks on every view."""
    return bool(cert_country) and load_preset(str(cert_country), report=False) is not None


def managed_fields(
    media_type: MediaType, enabled_fields: frozenset[str], cert_usable: bool,
    identity: str,
) -> list[str]:
    """The fields a scan manages for this item under the current settings.
    ``identity`` is the key the scan uses (after adopting a row);
    ``cert_usable`` is cert_country_usable() for the configured country."""
    fields = candidate_fields(media_type, enabled_fields)
    if certifications_on(media_type, enabled_fields) and cert_usable:
        fields = sorted(set(fields) | {"mpaa"})
    return item_fields(fields, media_type, identity)


def _shown_fields(
    media_type: MediaType, managed: list[str], fs_map: dict[str, dict[str, Any]],
    keep: dict[str, dict[str, Any]],
) -> list[str]:
    """The managed fields, and a field the user locked or just unlocked
    though the scan no longer manages it, so its lock stays in reach."""
    known = media_type.backfill_fields | ({"mpaa"} if media_type.name in _CERT_TYPES
                                          else set())
    held = {f for f, e in keep.items() if e.get("locked")}
    held |= {f for f, fs in fs_map.items() if fs.get("last_reason") == REASON_LOCKED}
    return sorted(set(managed) | ((held & known) - RESTORABLE_EXCLUDED))


def _heading(media_type: MediaType, item: dict[str, Any]) -> str:
    if media_type.name == "season":
        return lang(32733).format(item.get("showtitle", ""), item.get("season", 0))
    if media_type.name == "episode":
        return lang(32585).format(
            item.get("showtitle", ""), item.get("season", 0), item.get("episode", 0)
        )
    return str(item.get("title") or "")


# DetailsSession._save_lock's outcomes.
_LOCK_SAVED = "saved"
_LOCK_FAILED = "failed"
_ROW_MOVED = "moved"
# Restore, Keep or Unlock found at the press that the rows may not be the
# item's own: another Kodi entry for the same file holds them, or Kodi did
# not answer about the item or the entry the row records. Each is told as
# the window's Ids entry and Choose image tell it.
_SECOND_ENTRY = ENTRY_SECOND
_UNDECIDED_ENTRY = ENTRY_UNDECIDED


class DetailsSession:
    """One item in the details window: reads it for each view and runs the
    window's buttons. ``identity`` is the tracker key of the last load, and
    ``tracked`` whether an items row was under it then."""

    def __init__(self, dbtype: str, media_type: MediaType, kodi_id: int) -> None:
        self.dbtype = dbtype
        self.media_type = media_type
        self.kodi_id = kodi_id
        self.identity = ""
        self.tracked = False

    def load(self) -> DetailsView | None:
        """Read the item from Kodi and the tracker; None when it is gone.
        Reads only."""
        # details_model imports this module (can_restore), so it is imported
        # here rather than at the top.
        from resources.lib.ui.details_model import build_rows, header_line

        item = kodi.get_item_by_id(self.media_type, self.kodi_id)
        if not item:
            return None
        settings = _load_settings()
        ui_language = settings["ui_language"]
        libraries = _load_libraries()
        show_contexts: dict[int, ShowContext] = {}
        tracker = TrackerDB(_get_db_path())
        try:
            if self.media_type is SEASON:
                show_contexts = _enrich_season(tracker, item)
            if self.media_type is SET:
                keys = _enrich_set(tracker, libraries, item, self.kodi_id)
                if keys is None:
                    return None
                identity, scan_identity = keys
                entry = ENTRY_OWN
            else:
                identity, scan_identity, entry = _read_identity(
                    tracker, self.media_type, item, self.kodi_id, show_contexts)
            if self.media_type is MOVIE:
                _add_set_move(tracker, item, self.kodi_id)
            item_row = tracker.get_item(self.media_type.name, identity)
            fs_map = tracker.get_field_status_map(self.media_type.name, identity)
            keep = tracker.get_keep(self.media_type.name, identity)
        finally:
            tracker.close()
        self.identity = identity
        self.tracked = item_row is not None
        file_path = item.get("file", "")
        lib = libraries.for_file(file_path)
        # The item's library settings as the scan uses them. A library that
        # is not included still shows its fields: what MetaMender wrote
        # there can be restored. An item in no library has none.
        code = ""
        enabled: frozenset[str] = frozenset()
        cert_country = None
        if lib is not None:
            code = libraries.folder_settings(file_path, lib)[1]
            enabled = lib.fields()
            cert_country = resolve_country(lib, ui_language)
        folder = language_name(code) if code else ""
        text_language = folder or language_name(ui_language)
        cert_usable = cert_country_usable(cert_country)
        # A season with no identity (its show has no TMDB id) and a set left
        # alone are never scanned.
        managed = managed_fields(self.media_type, enabled, cert_usable, scan_identity) \
            if scan_identity else []
        shown = _shown_fields(self.media_type, managed, fs_map, keep)
        if "runtime" in shown:
            # The item's runtime is the library's value; Kodi shows the
            # file's length over it (kodi.file_runtime).
            item["file_runtime"] = kodi.file_runtime(self.media_type, self.kodi_id)
        rows = build_rows(
            self.media_type, item, item_row, fs_map, keep, date.today().isoformat(),
            language=text_language,
            fields=shown,
            managed=managed,
            cert_country_missing=certifications_on(self.media_type, enabled) and not cert_usable,
            threshold_days=settings["stale_threshold_days"],
            entry=entry,
        )
        return DetailsView(
            _heading(self.media_type, item), header_line(item_row, fs_map, folder), rows
        )

    def reload(self) -> DetailsView | None:
        """load(), with a missing item or a failed read told to the user and
        logged here; None then, and the window has nothing to show."""
        try:
            view = self.load()
        except Exception:
            log.exception("Reading the item's details failed", event="details.error",
                          media_type=self.media_type.name, item_id=self.kodi_id)
            notify(lang(32592))  # Could not read this item's details
            return None
        if view is None:
            log.warning("Details could not find the item", event="details.open_notfound",
                        media_type=self.media_type.name, item_id=self.kodi_id)
            notify(lang(32345))  # Item not found
        return view

    def update_now(self) -> None:
        """The context menu's Update now: one movie, episode or set, or a show's
        refresh with its own progress window. It takes the scan lock and
        reports the result itself."""
        actions.update_now(self.dbtype, str(self.kodi_id))

    def run_action(self, row: DetailRow, action: str) -> None:
        """One of the row's buttons: restore the original, keep the value as
        it is, or unlock the field, each under the scan lock. A running scan
        writes the tracker for long stretches, so the press says so at once
        rather than waiting on the database. Each first asks Kodi whose the
        rows are now (_press_check), as Choose image does before it saves:
        rows that may be another entry's are left alone."""
        from resources.lib.ui.details_model import (
            ACTION_KEEP,
            ACTION_RESTORE,
            ACTION_UNLOCK,
        )

        if action not in (ACTION_RESTORE, ACTION_UNLOCK, ACTION_KEEP):
            return
        if not acquire_scan_lock():
            log.info("A scan is already running, skipping the action",
                     event="details.locked", action=action, field=row.key)
            notify(lang(32344))  # A scan is already running
            return
        if action in (ACTION_KEEP, ACTION_UNLOCK):
            self._lock_action(row, action == ACTION_KEEP)
            return
        tracker = None
        result = FAILED
        try:
            tracker = TrackerDB(_get_db_path())
            refusal = self._press_check(tracker)
            if refusal == _ROW_MOVED:
                # Told as restore_field tells a stale key.
                result = CHANGED
            elif refusal is not None:
                result = refusal
            else:
                result = restore_field(
                    tracker, self.media_type, self.kodi_id, self.identity, row.key
                )
        except Exception:
            log.exception("Restore failed", event="details.error", field=row.key)
        finally:
            release_scan_lock()
            if tracker is not None:
                tracker.close()
        if result in ENTRY_MESSAGES:
            self._refuse_not_own(row, result)
        elif result == CHANGED:
            # Also what a stale identity gives (a scan adopted the row while
            # the window was open); the reload that follows finds it again.
            notify(lang(32590))  # Nothing was restored: the item changed
        elif result == NOT_RESTORABLE:
            notify(lang(32606))  # This field has no original to restore
        elif result == ORIGINAL_GONE:
            notify(lang(32820))  # The original image file is gone
        elif result == LOCK_FAILED:
            notify(lang(32595))  # Could not lock the field, nothing restored
        elif result == FAILED:
            notify(lang(32591))  # Kodi did not accept the restore

    def _lock_action(self, row: DetailRow, keep: bool) -> None:
        """Keep this value (``keep``) or Unlock, and tell the user when
        nothing was saved; the caller holds the scan lock, which
        _save_lock releases."""
        outcome = self._save_lock(row.key, keep)
        if outcome == _ROW_MOVED:
            log.info("The item's row moved since the window opened, nothing saved",
                     event="details.identity_changed", identity=self.identity,
                     media_type=self.media_type.name, field=row.key)
            notify(lang(32821))  # Nothing was saved: the item changed
        elif outcome in ENTRY_MESSAGES:
            self._refuse_not_own(row, outcome)
        elif outcome == _LOCK_FAILED:
            # Could not save the lock, so the field is not kept / Could not unlock
            notify(lang(32627 if keep else 32596))

    def _save_lock(self, field: str, keep: bool) -> str:
        """Lock (``keep``) or unlock the field and release the scan lock:
        _LOCK_SAVED, _LOCK_FAILED (an error is logged here), or with nothing
        written _ROW_MOVED, _SECOND_ENTRY or _UNDECIDED_ENTRY. A scan may
        have moved the row the window read to another key since, or the
        item's rows may now be found under another key: a lock written under
        the old key would sit where no row is and no scan reads, or on a
        row that is not the item's, so nothing is written and the reload
        that follows reads the rows under their new key. A window that read
        no row keeps the scan's key, which Keep locks under."""
        tracker = None
        try:
            tracker = TrackerDB(_get_db_path())
            if self.tracked and tracker.get_item(self.media_type.name, self.identity) is None:
                return _ROW_MOVED
            refusal = self._press_check(tracker)
            if refusal is not None:
                return refusal
            if keep:
                done = keep_field(tracker, self.media_type, self.identity, field) == KEPT
            else:
                done = unlock_field(tracker, self.media_type, self.identity, field)
            return _LOCK_SAVED if done else _LOCK_FAILED
        except Exception:
            log.exception("Keep failed" if keep else "Unlock failed",
                          event="details.error", field=field)
            return _LOCK_FAILED
        finally:
            release_scan_lock()
            if tracker is not None:
                tracker.close()

    def _press_check(self, tracker: TrackerDB) -> str | None:
        """None when the rows the window read are still the item's own, as
        Kodi answers at the press and found the way load finds them; else
        why not: _UNDECIDED_ENTRY when Kodi does not answer about the item
        or the entry the row records, _SECOND_ENTRY when another entry for
        the same file now holds the row, _ROW_MOVED when the item's rows
        are now under another key. A set's rows are always its own. An item
        Kodi says is gone passes; the reload that follows says it is
        gone."""
        if self.media_type is SET:
            return None
        status, item = kodi.lookup_item(self.media_type, self.kodi_id)
        if status == kodi.ITEM_FAILED:
            return _UNDECIDED_ENTRY
        if item is None:
            return None
        show_contexts: dict[int, ShowContext] = {}
        try:
            if self.media_type is SEASON:
                show_contexts = _enrich_season(tracker, item)
            key, _scan_key, entry = _read_identity(
                tracker, self.media_type, item, self.kodi_id, show_contexts,
                with_age=False)
        except KodiQueryError:
            return _UNDECIDED_ENTRY
        if entry == ENTRY_SECOND:
            return _SECOND_ENTRY
        if entry != ENTRY_OWN:
            return _UNDECIDED_ENTRY
        return _ROW_MOVED if key != self.identity else None

    def _refuse_not_own(self, row: DetailRow, refusal: str) -> None:
        log.info("The rows may no longer be the item's own, nothing saved",
                 event="details.entry_changed", identity=self.identity,
                 media_type=self.media_type.name, field=row.key, cause=refusal)
        notify(lang(ENTRY_MESSAGES[refusal]))

    def choose_image(self, row: DetailRow) -> None:
        """The row's Choose image button: fetch the slot's candidates, show
        the picker and write the chosen image. It takes the scan lock and
        reports the result itself."""
        # artchoice imports this module (identity and set planning).
        from resources.lib.service import artchoice

        artchoice.choose_image(self, row)


def open_details(dbtype: str, dbid: str) -> None:
    """Open the details window for a library item (context menu "MetaMender:
    Details"). Opening writes nothing; only the window's buttons do.

    Args:
        dbtype: Kodi ListItem.DBTYPE ("movie", "tvshow", "season", "episode"
            or "set").
        dbid: Kodi database ID as a string (from $INFO[ListItem.DBID]).
    """
    from resources.lib.ui.details_window import show_details_window

    _init_logging()
    media_type = _DBTYPE_TO_MEDIA_TYPE.get(dbtype)
    if media_type is None:
        log.warning("Details asked for an unsupported type",
                    event="details.open_invalid", dbtype=dbtype)
        notify(lang(32342))  # Cannot update this item type
        return
    try:
        kodi_id = int(dbid)
    except (TypeError, ValueError):
        log.warning("Details asked with an invalid id",
                    event="details.open_invalid", dbid=str(dbid))
        notify(lang(32343))  # Invalid item
        return
    session = DetailsSession(dbtype, media_type, kodi_id)
    view = session.reload()
    if view is None:
        return
    show_details_window(session, view)
