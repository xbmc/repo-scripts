"""
SQLite tracker for backfill state.

Tracks which items have been processed, which fields were filled,
retry scheduling, and scan cycle state.

Logging:
    Logger: 'tracker'
    Key events:
        - tracker.upsert (DEBUG): Item created or updated
        - tracker.attempt (DEBUG): Retry attempt recorded
        - tracker.exhausted (INFO): Item marked as exhausted
        - tracker.field_update (DEBUG): Field status changed
        - tracker.episode_key_adopted (DEBUG): An episode's row moved to its
          new key
        - tracker.episode_key_unmatched (DEBUG): Several rows could be the
          episode's old row and none was moved
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any, NamedTuple, Optional

from resources.lib.constants import SCHEMA_VERSION
from resources.lib.utils import get_logger

log = get_logger('tracker')

# scan_state key holding "0" while a cycle is open and "1" once it finished.
# A missing value means no cycle has ever been opened, which begin_cycle treats
# as "not interrupted" so the first run starts fresh.
_CYCLE_COMPLETE_KEY = "cycle_complete"

# The season and episode numbers at the end of an episode key's base (the
# identity before any "|<file>").
_EPISODE_NUMBERS = re.compile(r"S(\d{2,})E(\d{2,})$")
# An episode key and the "|<file>" a duplicate entry adds. The key ends in
# its SxxEyy, so the first "|" after it starts the file: a "|" in a show
# title or a file path is part of that title or path.
_EPISODE_KEY = re.compile(r"^(.*?S\d{2,}E\d{2,})(?:\|(.*))?$", re.DOTALL)


def _split_episode_key(identity: str) -> tuple[str, str | None]:
    """(the plain episode key, the file of a duplicate's "|<file>" key or
    None). A key without an SxxEyy is returned whole."""
    match = _EPISODE_KEY.match(identity)
    if match is None:
        return identity, None
    return match.group(1), match.group(2)

# The two candidate reads of the episode-key rename. Two queries rather than
# one OR of both conditions: an OR cannot use the indexes they each need.
_CANDIDATES_BY_FILE_SQL = (
    "SELECT * FROM items WHERE media_type = 'episode' AND source_path = ?")
_CANDIDATES_BY_KODI_ID_SQL = (
    "SELECT * FROM items WHERE media_type = 'episode' AND kodi_id = ? "
    "AND COALESCE(source_path, '') = ''")

# Why a field last ended up as it did, stored in field_status.last_reason and
# shown in the item details window.
REASON_UPDATED = "updated"      # a provider value replaced Kodi's
REASON_UNCHANGED = "unchanged"  # checked, Kodi already held the provider value
REASON_NFO = "nfo"              # Kodi's value came from an NFO and was kept
REASON_FILL_ONLY = "fill_only"  # Kodi had a value and the field only fills gaps
REASON_NOTHING = "nothing"      # the provider had nothing to offer
REASON_UNCHECKED = "unchecked"  # not answered yet (transient failure, never reached)
REASON_LOCKED = "locked"        # the user locked the field
REASON_LOCAL_ART = "local_art"  # the art is a local file, never replaced
REASON_OTHER_ART = "other_art"  # the art came from a scraper or the user, not MetaMender
REASON_CHANGED_OUTSIDE = "changed_outside"  # the art changed outside MetaMender; locked
REASON_SET_FOLDER = "set_folder"  # a movie set information folder holds the set's name; kept
REASON_FROM_FILE = "from_file"  # Kodi shows the video file's own length as the runtime

_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_type TEXT NOT NULL,
    identity TEXT NOT NULL,
    title TEXT NOT NULL,
    kodi_id INTEGER,
    tmdb_id TEXT,
    imdb_id TEXT,
    tvdb_id TEXT,
    source_path TEXT,
    premiered TEXT,
    date_added TEXT,
    last_scanned TEXT,
    last_seen TEXT,
    next_retry TEXT,
    attempt_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    cycle_processed INTEGER DEFAULT 0,
    ids_checked TEXT,
    -- TMDB season of an episode whose TMDB id came from /find; TMDB can
    -- number seasons differently from Kodi.
    tmdb_season INTEGER,
    -- An episode without a usable id of its own, matched by season and
    -- episode number: the title and date it had when first seen unmatched
    -- (the scraper's, which a match is always checked against), and whether
    -- its ids came from such a match. See engine/numbermatch.py.
    orig_title TEXT,
    orig_aired TEXT,
    number_matched INTEGER DEFAULT 0,
    -- JSON describing how an episode was matched by number (engine/numbermatch.py).
    match_note TEXT,
    UNIQUE(media_type, identity)
);

CREATE TABLE IF NOT EXISTS field_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id),
    field TEXT NOT NULL,
    source TEXT,
    vote_count INTEGER,
    fetch_count INTEGER DEFAULT 0,
    next_retry TEXT,
    fetched_at TEXT,
    written_value TEXT,
    from_fallback INTEGER DEFAULT 0,
    fallback_checks INTEGER DEFAULT 0,
    settings_fp TEXT,
    -- One of the REASON_* values; never read by the maturity clock.
    last_reason TEXT,
    UNIQUE(item_id, field)
);

-- Keyed on the item's identity rather than its items row: the user's locks
-- and the values MetaMender replaced outlive the Reset tracker action, which
-- empties field_status. original is json.dumps of the Kodi value.
CREATE TABLE IF NOT EXISTS field_keep (
    media_type TEXT NOT NULL,
    identity TEXT NOT NULL,
    field TEXT NOT NULL,
    original TEXT,
    has_original INTEGER DEFAULT 0,
    locked INTEGER DEFAULT 0,
    -- Fingerprint of the value metamender last wrote, as field_status's
    -- written_value, but surviving clear_field_status: it tells whether
    -- Kodi still holds metamender's own value after a tracker reset.
    written_fp TEXT,
    PRIMARY KEY (media_type, identity, field)
);

-- The fingerprint of the art URL MetaMender first saw in a slot. A poster
-- whose URL is neither this nor MetaMender's own write was changed by the
-- user or another tool (engine/art.art_gate). Like field_keep it outlives
-- Reset tracker, and a table of its own reaches existing databases through
-- CREATE TABLE IF NOT EXISTS without a schema bump.
CREATE TABLE IF NOT EXISTS art_seen (
    media_type TEXT NOT NULL,
    identity TEXT NOT NULL,
    field TEXT NOT NULL,
    first_fp TEXT,
    PRIMARY KEY (media_type, identity, field)
);

-- The last time a local art file was found to exist, keyed on the slot and
-- the fingerprint of the path it held then (data/localart.py). A file that
-- exists is checked again LOCAL_ART_RECHECK_DAYS later, not every scan.
CREATE TABLE IF NOT EXISTS art_checks (
    media_type TEXT NOT NULL,
    identity TEXT NOT NULL,
    field TEXT NOT NULL,
    path_fp TEXT,
    checked_on TEXT,
    PRIMARY KEY (media_type, identity, field)
);

-- The TMDB collection of a movie, keyed on its TMDB id: "" when TMDB
-- answered that it belongs to none. Shared by every Kodi copy of the movie
-- and never pruned: the set pass asks TMDB only for a movie missing here.
CREATE TABLE IF NOT EXISTS movie_collections (
    tmdb_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL,
    checked_on TEXT
);

-- Every name a managed set's collection is known by (lowercased): TMDB's
-- names, the Kodi name at first look and every name MetaMender wrote. A
-- second Kodi set with one of these names is a duplicate (engine/sets.py).
CREATE TABLE IF NOT EXISTS set_names (
    identity TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (identity, name)
);

-- Names of a collection learned only from merging a set that carried
-- them (a scraper's name TMDB no longer lists, or a set the user made of
-- the collection's movies). Like set_names they make a set a duplicate,
-- but never the set a collection is managed in: that set is renamed to
-- TMDB's name, and a user's set must never be. A table of its own, since
-- a column on set_names would need a schema bump, which drops every table.
CREATE TABLE IF NOT EXISTS set_merged_names (
    identity TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (identity, name)
);

-- The last time MetaMender moved a movie (keyed on the movie's identity)
-- out of a duplicate set. locked marks a move the user undid by hand, so
-- the movie is never moved again.
CREATE TABLE IF NOT EXISTS set_moves (
    identity TEXT PRIMARY KEY,
    kodi_id INTEGER,
    from_name TEXT,
    to_setid INTEGER,
    moved_on TEXT,
    locked INTEGER DEFAULT 0
);

-- The managed set each movie (keyed on its identity) was last seen in by
-- the set pass, with its Kodi movieid then. A movie seen in a set and
-- later in no set under the same movieid was taken out by the user: locked
-- marks that, so the movie never joins a set again.
CREATE TABLE IF NOT EXISTS set_seen (
    identity TEXT PRIMARY KEY,
    kodi_id INTEGER,
    setid INTEGER,
    seen_on TEXT,
    locked INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS scan_state (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_next_retry ON items(next_retry);
CREATE INDEX IF NOT EXISTS idx_items_cycle ON items(cycle_processed);
CREATE INDEX IF NOT EXISTS idx_items_last_seen ON items(last_seen);
CREATE INDEX IF NOT EXISTS idx_items_source_path ON items(media_type, source_path);
CREATE INDEX IF NOT EXISTS idx_items_kodi_id ON items(media_type, kodi_id);
CREATE INDEX IF NOT EXISTS idx_field_status ON field_status(item_id, field);
"""

# Columns that callers can set via upsert_item kwargs
_UPSERT_KWARGS = frozenset((
    "kodi_id", "tmdb_id", "imdb_id", "tvdb_id",
    "source_path", "premiered", "date_added", "ids_checked",
    "tmdb_season", "orig_title", "orig_aired", "number_matched", "match_note",
))

_ID_KWARGS = frozenset(("tmdb_id", "imdb_id", "tvdb_id"))

# Tables keyed on (media_type, identity) rather than the items row: pruned
# and re-keyed together with it.
_IDENTITY_TABLES = ("field_keep", "art_seen", "art_checks")

# Tables keyed on the identity alone, which belong to one media type: pruned
# with that type's items.
_TYPE_TABLES = {"set": ("set_names", "set_merged_names"),
                "movie": ("set_moves", "set_seen")}


def _same_id(a: Any, b: Any) -> bool:
    """Whether two Kodi ids are the same, whatever their types."""
    return a is not None and b is not None and str(a) == str(b)


class SlotState(NamedTuple):
    """One art slot's bookkeeping as read by `TrackerDB.read_slot`.
    `keep` is the `get_keep` entry (None without a field_keep row); `status`
    holds written_value, source and last_reason (None without a field_status
    row or for an untracked item); `tracked` is whether the item had an
    items row."""

    keep: Optional[dict[str, Any]]
    status: Optional[dict[str, Any]]
    tracked: bool = True


class TrackerDB:
    """SQLite-backed tracker for backfill item state."""

    def __init__(self, db_path: str) -> None:
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """Create tables/indexes if missing and reconcile the schema version.

        Fresh database: create everything and stamp SCHEMA_VERSION. Existing
        database with an OLDER schema: drop and recreate every table (the
        tracker only caches per-field progress, so it is rebuilt by the next
        scan) and re-stamp. A database from a NEWER
        addon (stored > SCHEMA_VERSION) is left as-is with a warning rather than
        silently re-stamped, so a forward-incompatible open is at least visible.
        """
        # CREATE TABLE IF NOT EXISTS is safe on fresh and existing DBs, and
        # guarantees scan_state exists so the version marker can be read.
        self._conn.executescript(_SCHEMA_SQL)

        row = self._conn.execute(
            "SELECT value FROM scan_state WHERE key='schema_version'"
        ).fetchone()
        stored = int(row["value"]) if row and str(row["value"]).isdigit() else None

        if stored is not None and stored > SCHEMA_VERSION:
            log.warning(
                "Tracker database is from a newer addon version; "
                "operating without migrating",
                event="tracker.schema_newer",
                stored=stored,
                supported=SCHEMA_VERSION,
            )
            return

        if stored is not None and stored < SCHEMA_VERSION:
            # CREATE TABLE IF NOT EXISTS cannot add columns to the old tables,
            # so they are dropped and rebuilt rather than altered.
            log.warning(
                "Tracker schema is older than supported; recreating tables",
                event="tracker.schema_reset",
                from_version=stored,
                to_version=SCHEMA_VERSION,
            )
            self._conn.executescript(
                "DROP TABLE IF EXISTS field_status;"
                "DROP TABLE IF EXISTS items;"
                "DROP TABLE IF EXISTS scan_state;"
            )
            self._conn.executescript(_SCHEMA_SQL)

        # A current stamp is not rewritten: the write would wait for the lock
        # a running scan holds across its provider calls, and opening the
        # details window must not write at all.
        if stored == SCHEMA_VERSION:
            return
        self._conn.execute(
            "INSERT OR REPLACE INTO scan_state (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self._conn.commit()

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()

    # ------------------------------------------------------------------
    # Item CRUD
    # ------------------------------------------------------------------

    def upsert_item(
        self, media_type: str, identity: str, title: str | None = None, **kwargs: Any
    ) -> int:
        """Insert or update an item keyed on (media_type, identity).

        `title` is display-only. When omitted it defaults to `identity` on
        insert and is left unchanged on update. Other supplied kwargs update
        their columns; unmentioned columns keep their existing values.

        Returns the row id of the inserted or updated item.
        """
        # A missing ID is "not known here", never "clear it": discovered IDs
        # (resolved by search or enrichment) must survive a later scan whose
        # Kodi uniqueid lacks them.
        cols = {
            k: v for k, v in kwargs.items()
            if k in _UPSERT_KWARGS and not (k in _ID_KWARGS and v is None)
        }

        set_parts = []
        for col in _UPSERT_KWARGS:
            if col in cols:
                set_parts.append("{col} = excluded.{col}".format(col=col))
            else:
                set_parts.append("{col} = items.{col}".format(col=col))
        # title: update only when explicitly provided, else keep existing
        if title is not None:
            set_parts.append("title = excluded.title")
        else:
            set_parts.append("title = items.title")

        insert_cols = ["media_type", "identity", "title"] + list(cols.keys())
        placeholders = ", ".join(["?"] * len(insert_cols))
        values = [media_type, identity, title if title is not None else identity] + list(cols.values())

        sql = (
            "INSERT INTO items ({cols}) VALUES ({placeholders}) "
            "ON CONFLICT(media_type, identity) DO UPDATE SET {sets}"
        ).format(
            cols=", ".join(insert_cols),
            placeholders=placeholders,
            sets=", ".join(set_parts),
        )

        try:
            cursor = self._conn.execute(sql, values)
        except sqlite3.Error:
            log.exception(
                "Failed to upsert item",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
            )
            return -1

        log.debug("Item upserted", event="tracker.upsert", media_type=media_type, identity=identity)
        return cursor.lastrowid  # type: ignore[return-value]

    def get_item(self, media_type: str, identity: str) -> dict[str, Any] | None:
        """Get an item by (media_type, identity), or None if not found."""
        cursor = self._conn.execute(
            "SELECT * FROM items WHERE media_type = ? AND identity = ?",
            (media_type, identity),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(row)

    def adoptable_identity(
        self, media_type: str, identity: str, kodi_id: Any
    ) -> str | None:
        """The identity of the row adopt_identity would rename to
        ``identity``, without renaming it; None when it would rename none.
        Episodes are renamed by adopt_episode_key: their keys name the
        show's id, not the episode's."""
        prefix, _, ext_id = identity.partition(":")
        column = {"tmdb": "tmdb_id", "imdb": "imdb_id"}.get(prefix)
        if media_type == "episode" or column is None or not ext_id or kodi_id is None:
            return None
        if self._get_item_id(media_type, identity) is not None:
            return None
        rows = self._conn.execute(
            "SELECT identity FROM items WHERE media_type = ? AND kodi_id = ? "
            "AND {} = ?".format(column),
            (media_type, kodi_id, ext_id),
        ).fetchall()
        if len(rows) != 1:
            return None
        return str(rows[0]["identity"])

    def adopt_identity(
        self, media_type: str, identity: str, kodi_id: Any
    ) -> str | None:
        """Rename this Kodi item's row to ``identity`` when that identity is
        new because the item gained the external id it names.

        An item keyed on "title (year)" or "imdb:<id>" becomes "imdb:<id>" or
        "tmdb:<id>" once that id is in Kodi's uniqueid, for instance after
        metamender wrote back an IMDb id it found. Without the rename the next
        scan starts a fresh row and the old one, with its fetch clocks and
        provenance, is orphaned. The row is adopted only when it belongs to
        the same Kodi item and already carries the id, so another item that
        resolved to the same id keeps its own row. Returns the old identity,
        or None when nothing was renamed.
        """
        old = self.adoptable_identity(media_type, identity, kodi_id)
        if old is None:
            return None
        try:
            self._conn.execute(
                "UPDATE items SET identity = ? WHERE media_type = ? AND identity = ?",
                (identity, media_type, old),
            )
            self._move_keep(media_type, old, identity)
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to adopt identity", event="tracker.error",
                media_type=media_type, identity=identity, old_identity=old,
            )
            return None
        log.info(
            "Item identity adopted", event="tracker.identity_adopted",
            media_type=media_type, identity=identity, old_identity=old,
        )
        return old

    def adoptable_episode_key(
        self, identity: str, kodi_id: Any, file_path: str, sole: bool = False
    ) -> str | None:
        """The identity of the episode row adopt_episode_key would move to
        ``identity`` (without moving it), or None when it would move none."""
        if self._get_item_id("episode", identity) is not None:
            return None
        plain, own_file = _split_episode_key(identity)
        own = own_file is not None
        plain_row = self.get_item("episode", plain) if own else None
        if plain_row is not None and plain_row["source_path"] == file_path:
            return None
        # This file's own duplicate row under the new key is this episode's
        # row already; only an old key's "|<file>" row converts to plain.
        if (not own and file_path
                and self._get_item_id("episode", identity + "|" + file_path) is not None):
            return None
        match = _EPISODE_NUMBERS.search(plain)
        if match is None:
            return None
        numbers = (int(match.group(1)), int(match.group(2)))
        candidates = self._episode_key_candidates(numbers, kodi_id, file_path)
        plain_taken_by_other = (
            plain_row is not None and bool(plain_row["source_path"])
            and plain_row["source_path"] != file_path
        )
        kept = []
        for row in candidates:
            _, old_file = _split_episode_key(str(row["identity"]))
            if old_file is not None:
                # A duplicate row of this file: kept as a duplicate, unless a
                # full scan saw no other file with this key and the plain key
                # is free, when the show key has removed the collision.
                if old_file != file_path:
                    continue
                if own and sole and plain_row is None:
                    continue
                if not own and not sole:
                    continue
            elif own and not plain_taken_by_other:
                continue
            kept.append(row)
        if not kept:
            return None
        if len(kept) > 1:
            same_kodi = [r for r in kept if _same_id(r["kodi_id"], kodi_id)]
            if same_kodi:
                kept = same_kodi
            newest = max(r["last_seen"] or "" for r in kept)
            kept = [r for r in kept if (r["last_seen"] or "") == newest]
        if len(kept) != 1:
            log.debug(
                "Several rows could be this episode's, none moved",
                event="tracker.episode_key_unmatched", identity=identity,
                candidates=len(kept),
            )
            return None
        return str(kept[0]["identity"])

    def adopt_episode_key(
        self, identity: str, kodi_id: Any, file_path: str, sole: bool = False,
        old_identity: str | None = None,
    ) -> str | None:
        """Move this episode's row to its new key ``identity`` (plain, or
        "<key>|<file>" for a duplicate) with its locks, originals and art
        history, and commit. Returns the old identity, or None when nothing
        moved.

        Old rows were keyed "<show title> SxxEyy"; a show title MetaMender
        translated, or a show that gained a better id, also changes the key.
        The row's field_status rows follow its id, so its maturity clocks are
        untouched. ``sole`` is true only on a full scan that saw no other
        listed entry with another file computing the same plain key.
        ``old_identity`` names a row the caller verified is this episode's
        (a file replaced before its first scan under the new key); it is
        moved when the target has no row.
        """
        try:
            if old_identity is None:
                old = self.adoptable_episode_key(identity, kodi_id, file_path, sole)
            elif (self._get_item_id("episode", identity) is None
                  and self._get_item_id("episode", old_identity) is not None):
                old = old_identity
            else:
                old = None
        except sqlite3.Error:
            log.exception("Failed to look up an episode's old row",
                          event="tracker.error", identity=identity)
            return None
        if old is None:
            return None
        try:
            # With no transaction pending, the savepoint opens one and its
            # RELEASE commits the move; with one pending, the move joins it
            # and the commit below writes both. ROLLBACK TO undoes only the
            # move either way.
            self._conn.execute("SAVEPOINT episode_key")
            self._conn.execute(
                "UPDATE items SET identity = ? WHERE media_type = 'episode' "
                "AND identity = ?",
                (identity, old),
            )
            self._move_keep("episode", old, identity)
            self._conn.execute("RELEASE episode_key")
        except sqlite3.Error:
            log.exception("Failed to move an episode row to its new key",
                          event="tracker.error", identity=identity, old_identity=old)
            self._undo_savepoint("episode_key")
            return None
        try:
            self._conn.commit()
        except sqlite3.Error:
            # The move is complete and stays pending with the caller's
            # transaction, which its next commit writes.
            log.warning("Episode key move not committed yet, left for the next commit",
                        event="tracker.error", identity=identity, old_identity=old)
        log.debug("Episode row moved to its new key", event="tracker.episode_key_adopted",
                  identity=identity, old_identity=old)
        return old

    def _episode_key_candidates(
        self, numbers: tuple[int, int], kodi_id: Any, file_path: str
    ) -> list[dict[str, Any]]:
        """Episode rows that may be this episode's under an older key: rows of
        this file, and rows without a file under this Kodi id (a Kodi id
        alone is not enough, as Kodi reuses ids after a library rebuild).
        Rows whose key does not end in this episode's numbers are left out."""
        rows: dict[int, dict[str, Any]] = {}
        if file_path:
            for row in self._conn.execute(_CANDIDATES_BY_FILE_SQL, (file_path,)):
                rows[row["id"]] = dict(row)
        if kodi_id is not None:
            for row in self._conn.execute(_CANDIDATES_BY_KODI_ID_SQL, (kodi_id,)):
                rows[row["id"]] = dict(row)
        suffix = "S{:02d}E{:02d}".format(*numbers)
        result = []
        for row in rows.values():
            base = _split_episode_key(str(row["identity"]))[0]
            if base.endswith((" " + suffix, "/" + suffix)):
                result.append(row)
        return result

    def episode_key_orphan(
        self, old_identities: Sequence[str]
    ) -> tuple[str, Any] | None:
        """(identity, kodi_id) of the one episode row whose identity is one of
        ``old_identities``; None when there is none or more than one."""
        found = {}
        for old in old_identities:
            row = self.get_item("episode", old)
            if row is not None:
                found[old] = row["kodi_id"]
        if len(found) != 1:
            return None
        return next(iter(found.items()))

    def _undo_savepoint(self, name: str) -> None:
        """Drop a failed multi-statement change by rolling back to its
        savepoint ``name``, which keeps the caller's pending writes. When that
        fails, the whole transaction is rolled back, those writes included,
        so a later commit cannot write half the change. Should even that
        fail, it is logged and the connection's state is unknown."""
        try:
            self._conn.execute("ROLLBACK TO {}".format(name))
            self._conn.execute("RELEASE {}".format(name))
            return
        except sqlite3.Error:
            log.exception("Failed to roll back to a savepoint, rolling back "
                          "the whole transaction", event="tracker.error",
                          savepoint=name)
        try:
            self._conn.rollback()
        except sqlite3.Error:
            log.exception("Failed to roll back a partial change",
                          event="tracker.error", savepoint=name)

    def known_kodi_ids(self, media_type: str) -> set[int]:
        """Kodi ids of the tracked items of this type, as last scanned."""
        rows = self._conn.execute(
            "SELECT kodi_id FROM items WHERE media_type = ? AND kodi_id IS NOT NULL",
            (media_type,),
        )
        return {int(r["kodi_id"]) for r in rows}

    def identities_by_kodi_id(self, media_type: str) -> dict[int, str]:
        """Kodi id -> identity of the tracked items of this type, as last
        scanned."""
        rows = self._conn.execute(
            "SELECT kodi_id, identity FROM items WHERE media_type = ? "
            "AND kodi_id IS NOT NULL",
            (media_type,),
        )
        return {int(r["kodi_id"]): str(r["identity"]) for r in rows}

    def update_item_status(
        self, media_type: str, identity: str, status: str
    ) -> None:
        """Update the status column for an item."""
        try:
            self._conn.execute(
                "UPDATE items SET status = ? WHERE media_type = ? AND identity = ?",
                (status, media_type, identity),
            )
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to update item status",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
                status=status,
            )
            return

        log.debug(
            "Item status updated",
            media_type=media_type,
            identity=identity,
            status=status,
        )

    def update_last_seen(self, media_type: str, identity: str, today: str) -> bool:
        """Record that this item was present in the Kodi library on `today`.
        False when the write failed."""
        try:
            self._conn.execute(
                "UPDATE items SET last_seen = ? WHERE media_type = ? AND identity = ?",
                (today, media_type, identity),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to update last_seen",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
            )
            return False
        return True

    def prune_orphans(self, media_type: str, cutoff: str) -> int:
        """Delete items of this type whose last_seen is older than `cutoff`.

        Items with a NULL last_seen are kept (never confirmed present yet).
        A row Choose image made is stamped when the pick is saved, so it
        goes like any other once its item has left Kodi.
        Associated field_status, field_keep, art_seen and art_checks rows are
        deleted too, and a set's names or a movie's set move and set sighting.
        `cutoff` is an ISO date string (callers pass today minus the
        retention window). Returns the number of items removed.
        """
        try:
            doomed = self._conn.execute(
                "SELECT id, identity FROM items WHERE media_type = ? "
                "AND last_seen IS NOT NULL AND last_seen < ?",
                (media_type, cutoff),
            ).fetchall()
            ids = [r["id"] for r in doomed]
            if not ids:
                return 0
            for table in _IDENTITY_TABLES:
                self._conn.executemany(
                    "DELETE FROM {} WHERE media_type = ? AND identity = ?".format(table),
                    [(media_type, r["identity"]) for r in doomed],
                )
            for table in _TYPE_TABLES.get(media_type, ()):
                self._conn.executemany(
                    "DELETE FROM {} WHERE identity = ?".format(table),
                    [(r["identity"],) for r in doomed],
                )
            placeholders = ", ".join(["?"] * len(ids))
            self._conn.execute(
                "DELETE FROM field_status WHERE item_id IN ({})".format(placeholders), ids
            )
            self._conn.execute(
                "DELETE FROM items WHERE id IN ({})".format(placeholders), ids
            )
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to prune orphans", event="tracker.error", media_type=media_type
            )
            return 0

        log.info(
            "Pruned orphaned items", event="tracker.prune",
            media_type=media_type, removed=len(ids),
        )
        return len(ids)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _move_keep(self, media_type: str, old: str, new: str) -> None:
        """Re-key an item's field_keep, art_seen and art_checks rows with its
        items row (no commit), and its type's own table: a movie's set move
        must follow it, or a move the user undid would be forgotten and the
        movie moved again."""
        # A row already at ``new`` is a stray of an item that left; the
        # moved rows belong to the item now at that identity, so they win.
        for table in _IDENTITY_TABLES:
            self._conn.execute(
                "UPDATE OR REPLACE {} SET identity = ? "
                "WHERE media_type = ? AND identity = ?".format(table),
                (new, media_type, old),
            )
        for table in _TYPE_TABLES.get(media_type, ()):
            self._conn.execute(
                "UPDATE OR REPLACE {} SET identity = ? WHERE identity = ?".format(table),
                (new, old),
            )

    def _get_item_id(self, media_type: str, identity: str) -> int | None:
        """Look up the row id for an item by (media_type, identity)."""
        cursor = self._conn.execute(
            "SELECT id FROM items WHERE media_type = ? AND identity = ?",
            (media_type, identity),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return row["id"]  # type: ignore[no-any-return]

    # ------------------------------------------------------------------
    # Field status (Task 2.3)
    # ------------------------------------------------------------------

    def get_field_status(
        self, media_type: str, identity: str, field: str
    ) -> dict[str, Any] | None:
        """Get a single field_status row, or None if not found."""
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            log.debug(
                "Item not found for field status query",
                media_type=media_type,
                identity=identity,
                field=field,
            )
            return None

        cursor = self._conn.execute(
            "SELECT * FROM field_status WHERE item_id = ? AND field = ?",
            (item_id, field),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(row)

    def get_field_status_map(
        self, media_type: str, identity: str
    ) -> dict[str, dict[str, Any]]:
        """Return {field: row_dict} for all field_status rows of an item."""
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            return {}
        cursor = self._conn.execute(
            "SELECT * FROM field_status WHERE item_id = ?", (item_id,)
        )
        return {row["field"]: dict(row) for row in cursor.fetchall()}

    def record_field_fetch(
        self,
        media_type: str,
        identity: str,
        field: str,
        next_retry: str | None,
        source: str | None = None,
        vote_count: int | None = None,
        written_value: str | None = None,
        from_fallback: bool | None = None,
        settings_fp: str | None = None,
        fallback_recheck: bool = False,
        reason: str | None = None,
    ) -> None:
        """Record a successful sample: bump fetch_count, stamp fetched_at, set the
        next due date and (optionally) provenance.

        COALESCE keeps the prior source, vote_count, written_value and
        from_fallback when the new call passes None. settings_fp is always
        overwritten so it names the settings the latest answer was fetched
        under. fallback_checks counts the monthly rechecks of a
        fallback-sourced value: a sample with ``fallback_recheck`` (one that
        replaced a FINAL verdict) of a row still flagged from_fallback adds
        one; any other sample, such as young content on its refetch schedule,
        leaves the count, so a dense schedule cannot spend the rechecks early.
        The first fallback write starts at 0, and from_fallback=False clears
        both the flag and the counter.
        """
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            return
        today = date.today().isoformat()
        fallback = None if from_fallback is None else int(from_fallback)
        try:
            self._conn.execute(
                "INSERT INTO field_status "
                "(item_id, field, fetch_count, fetched_at, next_retry, source, "
                "vote_count, written_value, from_fallback, fallback_checks, settings_fp, "
                "last_reason) "
                "VALUES (:item_id, :field, 1, :today, :next_retry, :source, "
                ":vote_count, :written_value, COALESCE(:fallback, 0), 0, :settings_fp, "
                ":reason) "
                "ON CONFLICT(item_id, field) DO UPDATE SET "
                "fetch_count = field_status.fetch_count + 1, "
                "fetched_at = excluded.fetched_at, "
                "next_retry = excluded.next_retry, "
                "source = COALESCE(excluded.source, field_status.source), "
                "vote_count = COALESCE(excluded.vote_count, field_status.vote_count), "
                "written_value = COALESCE(excluded.written_value, field_status.written_value), "
                "fallback_checks = CASE "
                "WHEN :fallback = 0 THEN 0 "
                "WHEN field_status.from_fallback = 1 AND :recheck = 1 "
                "THEN field_status.fallback_checks + 1 "
                "WHEN field_status.from_fallback = 1 THEN field_status.fallback_checks "
                "ELSE 0 END, "
                "from_fallback = COALESCE(:fallback, field_status.from_fallback), "
                "settings_fp = excluded.settings_fp, "
                "last_reason = COALESCE(excluded.last_reason, field_status.last_reason)",
                {
                    "item_id": item_id, "field": field, "today": today,
                    "next_retry": next_retry, "source": source,
                    "vote_count": vote_count, "written_value": written_value,
                    "fallback": fallback, "settings_fp": settings_fp,
                    "recheck": int(fallback_recheck), "reason": reason,
                },
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record field fetch",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
                field=field,
            )

    def record_manual_check(
        self,
        media_type: str,
        identity: str,
        field: str,
        settings_fp: str | None,
        written_value: str | None = None,
        source: str | None = None,
        vote_count: int | None = None,
        from_fallback: bool | None = None,
        reason: str | None = None,
    ) -> None:
        """Record what an Update now check left in Kodi without touching the
        field's schedule: fetch_count, next_retry and fetched_at stay as they
        were, since a manual refresh is not a sample of the item's ageing.
        None keeps the stored value, as in record_field_fetch; settings_fp is
        always overwritten. A value newly from the fallback language starts
        its recheck count at 0, as a first fallback write does."""
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            return
        fallback = None if from_fallback is None else int(from_fallback)
        try:
            self._conn.execute(
                "UPDATE field_status SET "
                "source = COALESCE(:source, source), "
                "vote_count = COALESCE(:vote_count, vote_count), "
                "written_value = COALESCE(:written_value, written_value), "
                "fallback_checks = CASE "
                "WHEN :fallback = 0 THEN 0 "
                "WHEN :fallback = 1 AND from_fallback = 0 THEN 0 "
                "ELSE fallback_checks END, "
                "from_fallback = COALESCE(:fallback, from_fallback), "
                "settings_fp = :settings_fp, "
                "last_reason = COALESCE(:reason, last_reason) "
                "WHERE item_id = :item_id AND field = :field",
                {
                    "item_id": item_id, "field": field, "source": source,
                    "vote_count": vote_count, "written_value": written_value,
                    "fallback": fallback, "settings_fp": settings_fp,
                    "reason": reason,
                },
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record manual check",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
                field=field,
            )

    def reset_field_clock(
        self,
        media_type: str,
        identity: str,
        field: str,
        next_retry: str | None,
        settings_fp: str | None = None,
        written_value: str | None = None,
        source: str | None = None,
        vote_count: int | None = None,
        from_fallback: bool | None = None,
        reason: str | None = None,
    ) -> None:
        """Re-baseline a field to its first sample ('Update now', or a change
        in the settings the field depends on).

        Stores the supplied next_retry date so young content is re-sampled on
        the normal schedule after a manual update, rather than being skipped
        forever because NULL next_retry is treated as "not due" by decide_field.
        settings_fp is stored as given so the re-baselined row matches the
        settings in force. fallback_checks restarts at 0: a fallback value gets
        its full run of re-checks again. source, vote_count, written_value and
        from_fallback describe what the sample left in Kodi; None keeps the
        stored value, as in record_field_fetch.
        """
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            return
        today = date.today().isoformat()
        fallback = None if from_fallback is None else int(from_fallback)
        try:
            self._conn.execute(
                "INSERT INTO field_status "
                "(item_id, field, fetch_count, fetched_at, next_retry, settings_fp, "
                "written_value, source, vote_count, from_fallback, fallback_checks, "
                "last_reason) "
                "VALUES (:item_id, :field, 1, :today, :next_retry, :settings_fp, "
                ":written_value, :source, :vote_count, COALESCE(:fallback, 0), 0, "
                ":reason) "
                "ON CONFLICT(item_id, field) DO UPDATE SET "
                "fetch_count = 1, fetched_at = excluded.fetched_at, "
                "next_retry = excluded.next_retry, settings_fp = excluded.settings_fp, "
                "written_value = COALESCE(excluded.written_value, field_status.written_value), "
                "source = COALESCE(excluded.source, field_status.source), "
                "vote_count = COALESCE(excluded.vote_count, field_status.vote_count), "
                "from_fallback = COALESCE(:fallback, field_status.from_fallback), "
                "fallback_checks = 0, "
                "last_reason = COALESCE(excluded.last_reason, field_status.last_reason)",
                {
                    "item_id": item_id, "field": field, "today": today,
                    "next_retry": next_retry, "settings_fp": settings_fp,
                    "written_value": written_value, "source": source,
                    "vote_count": vote_count, "fallback": fallback,
                    "reason": reason,
                },
            )
        except sqlite3.Error:
            log.exception(
                "Failed to reset field clock",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
                field=field,
            )

    def record_field_reason(
        self, media_type: str, identity: str, field: str, reason: str
    ) -> bool:
        """Record only why a field is as it is, for a field that was not
        sampled (a transient failure, a locked field). The row is created
        with fetch_count 0 when missing; no clock, date or provenance changes,
        so the maturity model sees no fetch that did not happen. True on
        success and for an untracked item; False when the write failed."""
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            return True
        try:
            self._conn.execute(
                "INSERT INTO field_status (item_id, field, fetch_count, last_reason) "
                "VALUES (?, ?, 0, ?) "
                "ON CONFLICT(item_id, field) DO UPDATE SET last_reason = excluded.last_reason",
                (item_id, field, reason),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record field reason", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    def record_pick(
        self, media_type: str, identity: str, field: str,
        written_value: str, source: str,
    ) -> bool:
        """Record the art the user picked: only written_value and source of
        the field's row change (created with fetch_count 0 when missing), so
        the maturity clock does not move. No commit. False when the item has
        no row (the source would be lost and Details could not tell the pick
        from a scan's write) or the write failed."""
        item_id = self._get_item_id(media_type, identity)
        if item_id is None:
            log.error("No item row to record the pick on", event="tracker.error",
                      media_type=media_type, identity=identity, field=field)
            return False
        try:
            self._conn.execute(
                "INSERT INTO field_status (item_id, field, fetch_count, "
                "written_value, source) VALUES (?, ?, 0, ?, ?) "
                "ON CONFLICT(item_id, field) DO UPDATE SET "
                "written_value = excluded.written_value, "
                "source = excluded.source",
                (item_id, field, written_value, source),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record pick", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    # ------------------------------------------------------------------
    # Kept originals and locks (survive clear_field_status)
    # ------------------------------------------------------------------

    def keep_original(
        self, media_type: str, identity: str, field: str, value: Any
    ) -> bool:
        """Remember the Kodi value MetaMender is about to replace. The value
        is stored as JSON so a list stays a list and "" stays "". A lock on
        the field is kept. False when the write failed."""
        try:
            self._conn.execute(
                "INSERT INTO field_keep (media_type, identity, field, original, "
                "has_original) VALUES (?, ?, ?, ?, 1) "
                "ON CONFLICT(media_type, identity, field) DO UPDATE SET "
                "original = excluded.original, has_original = 1",
                (media_type, identity, field, json.dumps(value)),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to keep original", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    def set_locked(
        self, media_type: str, identity: str, field: str, locked: bool
    ) -> bool:
        """Lock or unlock a field (no commit); a kept original is left alone.
        False when the write failed: a lock the caller believes is set but
        is not lets the next scan overwrite the field."""
        try:
            self._conn.execute(
                "INSERT INTO field_keep (media_type, identity, field, locked) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(media_type, identity, field) DO UPDATE SET "
                "locked = excluded.locked",
                (media_type, identity, field, int(locked)),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to set lock", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    def set_written_fp(
        self, media_type: str, identity: str, field: str, written_fp: str
    ) -> bool:
        """Record the fingerprint of the value metamender wrote; a kept
        original and a lock are left alone. False when the write failed."""
        try:
            self._conn.execute(
                "INSERT INTO field_keep (media_type, identity, field, written_fp) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(media_type, identity, field) DO UPDATE SET "
                "written_fp = excluded.written_fp",
                (media_type, identity, field, written_fp),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record written fingerprint", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    def read_slot(self, media_type: str, identity: str, field: str) -> SlotState:
        """Snapshot a field's keep and status bookkeeping for `write_back_slot`."""
        keep = self.get_keep(media_type, identity).get(field)
        item_id = self._get_item_id(media_type, identity)
        status: Optional[dict[str, Any]] = None
        if item_id is not None:
            row = self._conn.execute(
                "SELECT written_value, source, last_reason FROM field_status "
                "WHERE item_id = ? AND field = ?",
                (item_id, field),
            ).fetchone()
            if row is not None:
                status = {k: row[k] for k in ("written_value", "source", "last_reason")}
        return SlotState(keep, status, item_id is not None)

    def write_back_slot(
        self, media_type: str, identity: str, field: str, saved: SlotState
    ) -> bool:
        """Restore a field's keep and status bookkeeping to a `read_slot`
        snapshot, undoing a pick whose Kodi write was refused. No commit.
        A field_status row the pick created stays at fetch_count 0 with the
        three columns cleared; an items row it created goes, with its
        field_status rows, so the next scan meets a new item. False when a
        write failed."""
        try:
            if saved.keep is None:
                self._conn.execute(
                    "DELETE FROM field_keep WHERE media_type = ? AND identity = ? "
                    "AND field = ?",
                    (media_type, identity, field),
                )
            else:
                # keep_original always stores json.dumps output, so encoding
                # the decoded value again reproduces the stored text.
                original = (
                    json.dumps(saved.keep["original"])
                    if saved.keep["has_original"] else None
                )
                self._conn.execute(
                    "INSERT INTO field_keep (media_type, identity, field, locked, "
                    "has_original, original, written_fp) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(media_type, identity, field) DO UPDATE SET "
                    "locked = excluded.locked, has_original = excluded.has_original, "
                    "original = excluded.original, written_fp = excluded.written_fp",
                    (
                        media_type, identity, field,
                        int(saved.keep["locked"]), int(saved.keep["has_original"]),
                        original, saved.keep["written_fp"],
                    ),
                )
            item_id = self._get_item_id(media_type, identity)
            if item_id is not None and not saved.tracked:
                self._conn.execute("DELETE FROM field_status WHERE item_id = ?", (item_id,))
                self._conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            elif item_id is not None:
                status = saved.status or {}
                self._conn.execute(
                    "UPDATE field_status SET written_value = ?, source = ?, "
                    "last_reason = ? WHERE item_id = ? AND field = ?",
                    (
                        status.get("written_value"), status.get("source"),
                        status.get("last_reason"), item_id, field,
                    ),
                )
        except sqlite3.Error:
            log.exception(
                "Failed to write back slot", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    def get_keep(self, media_type: str, identity: str) -> dict[str, dict[str, Any]]:
        """field -> {"original": decoded value, "has_original", "locked",
        "written_fp"}."""
        rows = self._conn.execute(
            "SELECT field, original, has_original, locked, written_fp FROM field_keep "
            "WHERE media_type = ? AND identity = ?",
            (media_type, identity),
        ).fetchall()
        return {
            r["field"]: {
                "original": (
                    json.loads(r["original"]) if r["has_original"] else None
                ),
                "has_original": bool(r["has_original"]),
                "locked": bool(r["locked"]),
                "written_fp": r["written_fp"],
            }
            for r in rows
        }

    def locked_fields(self, media_type: str, identity: str) -> frozenset[str]:
        """The fields the user locked on this item."""
        return frozenset(
            r["field"] for r in self._conn.execute(
                "SELECT field FROM field_keep "
                "WHERE media_type = ? AND identity = ? AND locked = 1",
                (media_type, identity),
            )
        )

    # ------------------------------------------------------------------
    # First-seen art (survives clear_field_status)
    # ------------------------------------------------------------------

    def get_first_fp(self, media_type: str, identity: str, field: str) -> str | None:
        """Fingerprint of the art URL first seen in this slot, or None when
        MetaMender has not looked at it yet."""
        row = self._conn.execute(
            "SELECT first_fp FROM art_seen WHERE media_type = ? AND identity = ? "
            "AND field = ?",
            (media_type, identity, field),
        ).fetchone()
        return None if row is None else row["first_fp"]

    def set_first_fp(
        self, media_type: str, identity: str, field: str, first_fp: str
    ) -> None:
        """Record the fingerprint of the art URL first seen in a slot (no
        commit)."""
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO art_seen (media_type, identity, field, first_fp) "
                "VALUES (?, ?, ?, ?)",
                (media_type, identity, field, first_fp),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record first-seen art", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )

    def forget_first_fp(self, media_type: str, identity: str, field: str) -> bool:
        """Forget the first-seen art of a slot (no commit), so the next scan
        takes the URL it finds as first seen. False when the write failed;
        a slot with no row counts as forgotten."""
        try:
            self._conn.execute(
                "DELETE FROM art_seen WHERE media_type = ? AND identity = ? AND field = ?",
                (media_type, identity, field),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to forget first-seen art", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )
            return False
        return True

    # ------------------------------------------------------------------
    # Local art existence checks
    # ------------------------------------------------------------------

    def get_art_check(
        self, media_type: str, identity: str, field: str
    ) -> tuple[str, str] | None:
        """(path fingerprint, ISO date) of the last check that found the
        slot's local file, or None when there is none."""
        row = self._conn.execute(
            "SELECT path_fp, checked_on FROM art_checks WHERE media_type = ? "
            "AND identity = ? AND field = ?",
            (media_type, identity, field),
        ).fetchone()
        return None if row is None else (row["path_fp"], row["checked_on"])

    def set_art_check(
        self, media_type: str, identity: str, field: str, path_fp: str, checked_on: str
    ) -> None:
        """Record that the slot's local file existed on ``checked_on`` (no
        commit)."""
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO art_checks "
                "(media_type, identity, field, path_fp, checked_on) VALUES (?, ?, ?, ?, ?)",
                (media_type, identity, field, path_fp, checked_on),
            )
        except sqlite3.Error:
            log.exception(
                "Failed to record a local art check", event="tracker.error",
                media_type=media_type, identity=identity, field=field,
            )

    # ------------------------------------------------------------------
    # Movie sets
    # ------------------------------------------------------------------

    def get_movie_collection(self, tmdb_id: str) -> str | None:
        """The stored TMDB collection of a movie ("" for none), or None when
        TMDB has not been asked yet."""
        row = self._conn.execute(
            "SELECT collection_id FROM movie_collections WHERE tmdb_id = ?", (tmdb_id,),
        ).fetchone()
        return None if row is None else row["collection_id"]

    def get_movie_collection_row(self, tmdb_id: str) -> dict[str, str] | None:
        """The stored collection answer of a movie with the date it was
        asked (``collection_id`` "" for none, ``checked_on`` "" when never
        dated), or None when TMDB has not been asked yet."""
        row = self._conn.execute(
            "SELECT collection_id, checked_on FROM movie_collections WHERE tmdb_id = ?",
            (tmdb_id,),
        ).fetchone()
        if row is None:
            return None
        return {"collection_id": row["collection_id"] or "",
                "checked_on": row["checked_on"] or ""}

    def set_movie_collection(self, tmdb_id: str, collection_id: str, checked_on: str) -> None:
        """Record a movie's TMDB collection, "" for none (no commit)."""
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO movie_collections (tmdb_id, collection_id, checked_on) "
                "VALUES (?, ?, ?)",
                (tmdb_id, collection_id, checked_on),
            )
        except sqlite3.Error:
            log.exception("Failed to record a movie collection", event="tracker.error",
                          tmdb_id=tmdb_id)

    def add_set_names(self, identity: str, names: Iterable[str]) -> None:
        """Add known names of a set's collection, lowercased and stripped;
        empty names are skipped (no commit)."""
        self._add_names("set_names", identity, names)

    def add_merged_set_names(self, identity: str, names: Iterable[str]) -> None:
        """Add names learned from a merged set (see set_merged_names), as
        add_set_names does."""
        self._add_names("set_merged_names", identity, names)

    def _add_names(self, table: str, identity: str, names: Iterable[str]) -> None:
        rows = sorted({(identity, n.strip().lower()) for n in names if n.strip()})
        try:
            self._conn.executemany(
                "INSERT OR IGNORE INTO {} (identity, name) VALUES (?, ?)".format(table), rows,
            )
        except sqlite3.Error:
            log.exception("Failed to record set names", event="tracker.error",
                          identity=identity)

    def get_set_names(self, identity: str) -> frozenset[str]:
        """Every known lowercased name of a set's collection, merged ones
        included."""
        rows = self._conn.execute(
            "SELECT name FROM set_names WHERE identity = ? "
            "UNION SELECT name FROM set_merged_names WHERE identity = ?",
            (identity, identity),
        ).fetchall()
        return frozenset(r["name"] for r in rows)

    def get_merged_set_names(self, identity: str) -> frozenset[str]:
        """The known names learned only from a merge: those set_names does
        not hold too. They never let a set be chosen as the managed one."""
        rows = self._conn.execute(
            "SELECT name FROM set_merged_names WHERE identity = ? "
            "EXCEPT SELECT name FROM set_names WHERE identity = ?",
            (identity, identity),
        ).fetchall()
        return frozenset(r["name"] for r in rows)

    def get_set_move(self, identity: str) -> dict[str, Any] | None:
        """A movie's recorded set move, or None."""
        row = self._conn.execute(
            "SELECT kodi_id, from_name, to_setid, moved_on, locked FROM set_moves "
            "WHERE identity = ?", (identity,),
        ).fetchone()
        return None if row is None else dict(row)

    def record_set_move(
        self, identity: str, kodi_id: int, from_name: str, to_setid: int, moved_on: str,
    ) -> None:
        """Record that MetaMender moved a movie into a set, replacing an
        earlier unlocked move (no commit). A locked move stays as it is."""
        try:
            self._conn.execute(
                "INSERT INTO set_moves (identity, kodi_id, from_name, to_setid, moved_on, "
                "locked) VALUES (?, ?, ?, ?, ?, 0) ON CONFLICT(identity) DO UPDATE SET "
                "kodi_id = excluded.kodi_id, from_name = excluded.from_name, "
                "to_setid = excluded.to_setid, moved_on = excluded.moved_on "
                "WHERE set_moves.locked = 0",
                (identity, kodi_id, from_name, to_setid, moved_on),
            )
        except sqlite3.Error:
            log.exception("Failed to record a set move", event="tracker.error",
                          identity=identity)

    def lock_set_move(self, identity: str) -> None:
        """Mark a movie's move as undone by the user, for good (no commit)."""
        try:
            self._conn.execute(
                "UPDATE set_moves SET locked = 1 WHERE identity = ?", (identity,),
            )
        except sqlite3.Error:
            log.exception("Failed to lock a set move", event="tracker.error",
                          identity=identity)

    def get_set_seen(self, identity: str) -> dict[str, Any] | None:
        """The managed set a movie was last seen in, or None."""
        row = self._conn.execute(
            "SELECT kodi_id, setid, seen_on, locked FROM set_seen WHERE identity = ?",
            (identity,),
        ).fetchone()
        return None if row is None else dict(row)

    def record_set_seen(self, rows: Iterable[tuple[str, int, int]], seen_on: str) -> None:
        """Record each (identity, kodi_id, setid) as seen in that managed set,
        replacing an unlocked earlier sighting (no commit). A locked row
        stays as it is."""
        try:
            self._conn.executemany(
                "INSERT INTO set_seen (identity, kodi_id, setid, seen_on, locked) "
                "VALUES (?, ?, ?, ?, 0) ON CONFLICT(identity) DO UPDATE SET "
                "kodi_id = excluded.kodi_id, setid = excluded.setid, "
                "seen_on = excluded.seen_on WHERE set_seen.locked = 0",
                [(identity, kodi_id, setid, seen_on) for identity, kodi_id, setid in rows],
            )
        except sqlite3.Error:
            log.exception("Failed to record set members seen", event="tracker.error")

    def lock_set_seen(self, identity: str) -> None:
        """Mark a movie as taken out of its set by the user, for good (no
        commit)."""
        try:
            self._conn.execute(
                "UPDATE set_seen SET locked = 1 WHERE identity = ?", (identity,),
            )
        except sqlite3.Error:
            log.exception("Failed to lock a set sighting", event="tracker.error",
                          identity=identity)

    def moves_into(self, to_setid: int) -> list[dict[str, Any]]:
        """Every recorded move into a set, with the movie's identity, oldest
        first."""
        rows = self._conn.execute(
            "SELECT identity, kodi_id, from_name, to_setid, moved_on, locked FROM set_moves "
            "WHERE to_setid = ? ORDER BY moved_on, identity", (to_setid,),
        ).fetchall()
        return [dict(r) for r in rows]

    def clear_field_status(self) -> int:
        """Delete all field_status rows (the Reset-tracker action). Returns count.

        field_keep is left alone: locks and kept originals are the user's."""
        try:
            cur = self._conn.execute("DELETE FROM field_status")
            self._conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            log.exception("Failed to clear field status", event="tracker.error")
            return 0

    def forget_field_fingerprint(self, media_type: str, identity: str, field: str) -> bool:
        """Clear one field's settings fingerprint (no commit), so the next
        scan checks it again whatever its clock says, keeping its provenance,
        as forget_item_fields does for a re-enabled field. False when the
        write failed."""
        try:
            self._conn.execute(
                "UPDATE field_status SET settings_fp = NULL WHERE field = ? AND item_id IN "
                "(SELECT id FROM items WHERE media_type = ? AND identity = ?)",
                (field, media_type, identity),
            )
        except sqlite3.Error:
            log.exception("Failed to forget field fingerprint", event="tracker.error",
                          media_type=media_type, identity=identity, field=field)
            return False
        return True

    def forget_item_fields(self, media_type: str, identity: str, enabled: Iterable[str]) -> int:
        """Clear the settings fingerprint of every field of one item not in
        ``enabled``. A field switched off and on again then no longer matches
        its fingerprint, so the scan checks it once more, keeping its
        provenance. Commits only when a row changed, since the scan calls it
        for every item. Returns the number of rows cleared."""
        keep = sorted(set(enabled))
        marks = ",".join("?" * len(keep))
        not_kept = "AND field NOT IN ({})".format(marks) if keep else ""
        try:
            cur = self._conn.execute(
                "UPDATE field_status SET settings_fp = NULL "
                "WHERE settings_fp IS NOT NULL {} AND item_id IN "
                "(SELECT id FROM items WHERE media_type = ? AND identity = ?)".format(not_kept),
                (*keep, media_type, identity),
            )
            if cur.rowcount:
                self._conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            log.exception("Failed to forget disabled fields", event="tracker.error",
                          media_type=media_type, identity=identity)
            return 0

    def commit(self) -> None:
        """Commit the current transaction (callers batch one item's writes)."""
        self._conn.commit()

    def rollback(self) -> None:
        """Drop the current transaction's uncommitted writes."""
        self._conn.rollback()

    def get_show_ids_by_kodi_id(self) -> dict[int, dict[str, str]]:
        """Kodi id -> the ids MetaMender recorded for that TV show.

        Keys ``tmdb``, ``tvdb`` and ``imdb`` appear only when non-empty;
        ``identity`` and ``last_seen`` (empty when never seen) let the caller
        tell whether the row is still the show Kodi lists under that id. A
        Kodi id held by more than one tvshow row is left out: a removed
        show's row keeps its id until pruned and Kodi reuses ids, so no row
        can be trusted to be the current show.
        """
        rows = self._conn.execute(
            "SELECT kodi_id, identity, tmdb_id, tvdb_id, imdb_id, last_seen "
            "FROM items WHERE media_type = 'tvshow' AND kodi_id IS NOT NULL"
        ).fetchall()
        held = Counter(int(r["kodi_id"]) for r in rows)
        recorded: dict[int, dict[str, str]] = {}
        for row in rows:
            entry = {"identity": str(row["identity"]),
                     "last_seen": str(row["last_seen"] or "")}
            for key, column in (("tmdb", "tmdb_id"), ("tvdb", "tvdb_id"),
                                ("imdb", "imdb_id")):
                if row[column]:
                    entry[key] = str(row[column])
            recorded[int(row["kodi_id"])] = entry
        return {k: v for k, v in recorded.items() if held[k] == 1}

    def get_tracked_show_ids(self) -> frozenset[int]:
        """Kodi ids of every TV show the tracker knows."""
        cursor = self._conn.execute(
            "SELECT kodi_id FROM items WHERE media_type = 'tvshow' AND kodi_id IS NOT NULL"
        )
        return frozenset(row["kodi_id"] for row in cursor.fetchall())

    def get_checked_show_ids(self) -> frozenset[int]:
        """Kodi ids of the TV shows whose id cross-reference lookups have
        answered at least once.

        For a show in this set a missing TMDB or TVDB id is an answer (the
        provider has no such show); for any other show it is not known yet.
        """
        cursor = self._conn.execute(
            "SELECT kodi_id FROM items "
            "WHERE media_type = 'tvshow' AND ids_checked IS NOT NULL "
            "AND kodi_id IS NOT NULL"
        )
        return frozenset(row["kodi_id"] for row in cursor.fetchall())

    # ------------------------------------------------------------------
    # Cycle tracking and scan state (Task 2.4)
    # ------------------------------------------------------------------

    def start_new_cycle(self) -> None:
        """Reset cycle_processed to 0 for all items."""
        try:
            cursor = self._conn.execute("UPDATE items SET cycle_processed = 0")
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to start new cycle",
                event="tracker.error",
            )
            return

        log.info(
            "New scan cycle started",
            event="tracker.cycle_start",
            items_reset=cursor.rowcount,
        )

    def begin_cycle(self, resume_interrupted: bool) -> bool:
        """Open a scan cycle. Returns True if a fresh cycle was started.

        A cycle is resumed only when the previous one was interrupted AND the
        user asked to resume. A cycle that ran to completion always starts
        fresh: `cycle_processed` would otherwise stay 1 for every item, the
        whole library would be skipped from the second cycle on, and the
        per-field refetch schedule would never come around again.
        """
        interrupted = self.get_scan_state(_CYCLE_COMPLETE_KEY) == "0"
        started_fresh = not (interrupted and resume_interrupted)
        if started_fresh:
            self.start_new_cycle()
        else:
            log.info(
                "Resuming interrupted scan cycle",
                event="tracker.cycle_resume",
            )
        self.set_scan_state(_CYCLE_COMPLETE_KEY, "0")
        return started_fresh

    def mark_cycle_complete(self) -> None:
        """Record that the current cycle reached the end of the library.

        Only a cycle that was not cut short (shutdown, providers down) may be
        marked complete, or the next run resumes from a watermark that never
        covered the whole library.
        """
        self.set_scan_state(_CYCLE_COMPLETE_KEY, "1")

    def clear_number_match(self, media_type: str, identity: str) -> None:
        """Drop the ids a number match gave an episode (upsert_item never
        clears an id); the kept original title and date stay."""
        try:
            self._conn.execute(
                "UPDATE items SET tmdb_id = NULL, tvdb_id = NULL, imdb_id = NULL, "
                "tmdb_season = NULL, number_matched = 0 "
                "WHERE media_type = ? AND identity = ?",
                (media_type, identity),
            )
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to clear number match",
                event="tracker.error", media_type=media_type, identity=identity,
            )

    def mark_cycle_processed(self, media_type: str, identity: str) -> None:
        """Mark an item as processed in the current cycle."""
        try:
            self._conn.execute(
                "UPDATE items SET cycle_processed = 1 "
                "WHERE media_type = ? AND identity = ?",
                (media_type, identity),
            )
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to mark cycle processed",
                event="tracker.error",
                media_type=media_type,
                identity=identity,
            )

    def set_scan_state(self, key: str, value: str) -> None:
        """Insert or replace a key-value pair in the scan_state table."""
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO scan_state (key, value) VALUES (?, ?)",
                (key, value),
            )
            self._conn.commit()
        except sqlite3.Error:
            log.exception(
                "Failed to set scan state",
                event="tracker.error",
                key=key,
            )

    def get_scan_state(self, key: str) -> str | None:
        """Get a value from the scan_state table, or None if not found."""
        cursor = self._conn.execute(
            "SELECT value FROM scan_state WHERE key = ?",
            (key,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return row["value"]  # type: ignore[no-any-return]
