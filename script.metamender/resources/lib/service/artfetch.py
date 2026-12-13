"""The Choose image picker's candidates for one art slot, fetched outside a
scan: TMDB and fanart.tv are asked at the same time, each site's outcome is
classified, and a site that has not answered by the deadline, or when the
user cancels, is given up on. Giving up does not cancel the fetch threads
(Python threads cannot be stopped), so a request still running then goes
on until its own HTTP deadline, and Kodi waits for it before the script
exits.

The picker runs in the Details window's own interpreter, so there is no
scan context and no circuit breaker: one failed request only marks its site
down for this list. Nothing here touches the tracker, so no maturity clock
moves.

Logging:
    Logger: 'details'
    Key events:
        - artpick.fetch_error (ERROR): A site's fetch raised something other
          than a provider error, or answered in a shape that cannot be
          read; the site counts as down
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, NamedTuple, Optional

from resources.lib.constants import PICKER_FETCH_DEADLINE_SEC
from resources.lib.data.media_types import MediaType
from resources.lib.engine.art import FANART_ONLY_FIELDS, drop_show_copies
from resources.lib.engine.artpick import TMDB_IMAGES, fanart_slot_images
from resources.lib.engine.artsources import fanart_request
from resources.lib.engine.ids import known_ids
from resources.lib.engine.scan import item_kodi_ids
from resources.lib.providers import tmdb
from resources.lib.utils import (
    ApiKeyError,
    ProviderAuthError,
    TransientProviderError,
    get_logger,
)

log = get_logger('details')

SITE_OK = "ok"
# 404, no id to ask with, or no images of the slot's type.
SITE_NONE = "none"
# Unreachable, past the deadline, or cancelled.
SITE_DOWN = "down"
# TMDB rejected the API key. fanart.tv's key is the add-on's own and
# optional, so its rejection is SITE_DOWN.
SITE_KEY = "key"
# No TMDB API key is set, so TMDB was not asked.
SITE_NO_KEY = "no_key"

_POLL_SEC = 0.1


class PickIds(NamedTuple):
    """The ids the sites are asked with: a season's are its show's, a set's
    ``tmdb`` is its TMDB collection id."""
    tmdb: Optional[str]
    imdb: Optional[str]
    tvdb: Optional[str]
    season: Optional[int]


class SiteAnswer(NamedTuple):
    """``record`` is TMDB's record (a season's is {"posters": [...]} without
    the show's own posters) or fanart.tv's whole answer; None when the site
    was not asked or did not answer."""
    status: str
    record: Any


class Candidates(NamedTuple):
    tmdb: SiteAnswer
    fanart: SiteAnswer
    cancelled: bool


_NOT_ASKED = SiteAnswer(SITE_NONE, None)
_DOWN = SiteAnswer(SITE_DOWN, None)


def _str_id(value: Any) -> Optional[str]:
    return str(value) if value else None


def pick_ids(
    media_type: MediaType, item: dict[str, Any], tracked: Optional[dict[str, Any]],
) -> PickIds:
    """The ids to ask with: those the scan starts from (ids.known_ids),
    which for a season are its show's, as details._enrich_season sets
    them, and for a set its collection's. A show without a TheTVDB id takes
    an untyped uniqueid as one, as tinyMediaManager writes them; the scan
    verifies that id with TheTVDB first, which the picker does not wait
    for."""
    kodi_ids = item_kodi_ids(item, media_type)
    tmdb_id, imdb_id, tvdb_id = known_ids(kodi_ids, tracked or {})
    if media_type.name == "tvshow" and not tvdb_id:
        tvdb_id = kodi_ids[3]
    season: Optional[int] = None
    if media_type.name == "season" and item.get("season") is not None:
        season = int(item["season"])
    return PickIds(_str_id(tmdb_id), _str_id(imdb_id), _str_id(tvdb_id), season)


def _tmdb_asks(media_type: MediaType, ids: PickIds, field: str) -> bool:
    """Whether TMDB has the slot's type and an id to be asked with; a
    season needs its number too."""
    if field in FANART_ONLY_FIELDS or not ids.tmdb:
        return False
    if media_type.name == "season":
        return ids.season is not None
    return media_type.name in ("movie", "tvshow", "set")


def _tmdb_fetch(
    media_type: MediaType, ids: PickIds, image_languages: tuple[str, ...],
    tmdb_language: str, api_key: str,
) -> Callable[[], Any]:
    """The TMDB request for the item's record, for an item _tmdb_asks
    allows."""
    tmdb_id = str(ids.tmdb)
    if media_type.name == "movie":
        return lambda: tmdb.fetch_movie(
            tmdb_id, api_key, tmdb_language, image_languages=image_languages)
    if media_type.name == "tvshow":
        return lambda: tmdb.fetch_tvshow(
            tmdb_id, api_key, tmdb_language, image_languages=image_languages)
    if media_type.name == "set":
        return lambda: tmdb.fetch_collection(tmdb_id, api_key, image_languages)
    season = int(ids.season or 0)

    def season_record() -> Any:
        # As the scan's season pass: posters that are the same file as one
        # of the show's own are left out.
        show = tmdb.fetch_tvshow(
            tmdb_id, api_key, tmdb_language, image_languages=image_languages)
        if show is None:
            return None
        posters = tmdb.fetch_season_posters(tmdb_id, season, api_key, image_languages)
        return {"posters": drop_show_copies(posters or [], show.get("posters") or [])}
    return season_record


def _fanart_fetch(
    media_type: MediaType, ids: PickIds, client_key: str,
) -> Optional[Callable[[], Any]]:
    """The fanart.tv request the scan would make, or None when there is no
    id to ask with (nor a season number to read the show's answer by)."""
    if media_type.name == "season" and ids.season is None:
        return None
    request = fanart_request(media_type.name, ids.tmdb, ids.imdb, ids.tvdb, client_key)
    return request[1] if request is not None else None


def can_ask(media_type: MediaType, ids: PickIds, field: str) -> bool:
    """Whether fetch_candidates would ask any site for ``field``: False
    when neither has an id to be asked with."""
    if _fanart_fetch(media_type, ids, "") is not None:
        return True
    return _tmdb_asks(media_type, ids, field)


def _classify(fetch: Callable[[], Any], images: Callable[[Any], Any], site: str) -> SiteAnswer:
    try:
        record = fetch()
        found = record is not None and bool(images(record))
    except ApiKeyError:
        return SiteAnswer(SITE_KEY, None)
    except (TransientProviderError, ProviderAuthError):
        return _DOWN
    except Exception:
        log.exception(
            "Art candidate fetch failed", event="artpick.fetch_error", site=site)
        return _DOWN
    if record is None:
        return _NOT_ASKED
    return SiteAnswer(SITE_OK if found else SITE_NONE, record)


def fetch_candidates(
    media_type: MediaType,
    ids: PickIds,
    field: str,
    image_languages: tuple[str, ...],
    tmdb_language: str,
    api_key: str,
    fanart_client_key: str,
    should_stop: Callable[[], bool],
    deadline: float = PICKER_FETCH_DEADLINE_SEC,
) -> Candidates:
    """Both sites' candidates for ``field``. Polls every 0.1 s until both
    have answered, ``should_stop()`` is true (``cancelled``) or ``deadline``
    seconds pass; a site still out then is SITE_DOWN and its late answer is
    dropped. TMDB is not asked for a fanart.tv-only type, nor without an API
    key (SITE_NO_KEY)."""
    tmdb_asked = _tmdb_asks(media_type, ids, field)
    no_key = tmdb_asked and not api_key
    tmdb_fetch = _tmdb_fetch(
        media_type, ids, image_languages, tmdb_language, api_key,
    ) if tmdb_asked and api_key else None
    fanart_fetch = _fanart_fetch(media_type, ids, fanart_client_key)
    tmdb_key = TMDB_IMAGES.get(field, "")
    jobs: dict[str, tuple[Callable[[], Any], Callable[[Any], Any]]] = {}
    if tmdb_fetch is not None:
        jobs["tmdb"] = (tmdb_fetch, lambda record: record.get(tmdb_key))
    if fanart_fetch is not None:
        jobs["fanart"] = (fanart_fetch, lambda answer: fanart_slot_images(
            answer, field, media_type.name, ids.season))

    answers: dict[str, SiteAnswer] = {}
    lock = threading.Lock()
    arrived = threading.Event()
    closed = [False]

    def run(site: str, fetch: Callable[[], Any], images: Callable[[Any], Any]) -> None:
        answer = _classify(fetch, images, site)
        with lock:
            if not closed[0]:
                answers[site] = answer
        arrived.set()

    for site, (fetch, images) in jobs.items():
        threading.Thread(
            target=run, args=(site, fetch, images), name="artfetch-" + site, daemon=True,
        ).start()

    cancelled = False
    end = time.monotonic() + deadline
    while True:
        with lock:
            if len(answers) == len(jobs):
                break
        if should_stop():
            cancelled = True
            break
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        arrived.wait(min(_POLL_SEC, remaining))
        arrived.clear()
    with lock:
        closed[0] = True
        got = dict(answers)

    def outcome(site: str) -> SiteAnswer:
        if site == "tmdb" and no_key:
            return SiteAnswer(SITE_NO_KEY, None)
        if site not in jobs:
            return _NOT_ASKED
        return got.get(site, _DOWN)

    return Candidates(outcome("tmdb"), outcome("fanart"), cancelled)
