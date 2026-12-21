"""
The /v2 contract of the Subtis Python clients: Kodi, Bazarr and Subliminal.

Bazarr and Subliminal load a provider as a single file, so `sync.py` copies the code between the
markers into each provider, and the Kodi add-on ships this whole file as `subtis_api.py`. Edit it
here, then run `python3 packages/python-common/sync.py`. Each client's tests fail while its copy
differs. The code runs on Python 3.8 (Kodi 19) and uses only the standard library. It needs
`from __future__ import annotations`, which every copy has. Bazarr's copy is formatted at 88
columns, so write statements that both 88 and 100 columns leave alone.

The rule `read_answer` follows is the one in `packages/shared/v2/result.ts`.
"""

from __future__ import annotations

# >>> subtis_api
# fmt: off
import json
import re
from typing import Any

API_BASE = "https://api.subt.is/v2"
SRT_MEDIA_TYPE = "application/x-subrip"
MATCH_METHODS = ("oshash", "filebytes", "filename")
OSHASH_PATTERN = re.compile(r"[0-9a-f]{16}")
IMDB_ID_PATTERN = re.compile(r"tt[0-9]{7,10}")

FOUND = "found"
NONE = "none"
UNAVAILABLE = "unavailable"


def read_answer(status: int, body: bytes, found: Any) -> tuple[str, Any]:
    """
    Classify an answer of the /v2 API by the rule every Subtis client follows.

    `found` is what the route's parser made of the body, None when it does not fit. Returns
    `(kind, value)`:

    - `FOUND` and `found`: a 2xx whose body fits the route.
    - `NONE` and the API's message: a 400 or 404 whose body is the API's JSON error,
      `{"message": "..."}`. There is nothing for this request.
    - `UNAVAILABLE` and what went wrong: anything else. A plain 404 (a host without /v2), 401,
      403, 409, 429, a 5xx, a redirect or a body that does not fit. A network error or a timeout
      is unavailable too: the client says so without calling this.

    The value of `UNAVAILABLE` never includes the body, so it can be logged.
    """
    if 200 <= status < 300:
        if found is not None:
            return FOUND, found
        return UNAVAILABLE, f"Unexpected answer (HTTP {status})"
    if status in (400, 404):
        message = api_error_message(body)
        if message is not None:
            return NONE, message
    return UNAVAILABLE, f"HTTP {status}"


def api_error_message(body: bytes) -> str | None:
    """The message of the API's JSON error, `{"message": "..."}`, or None for any other body."""
    try:
        error = json.loads(body)
    except (ValueError, RecursionError):
        return None
    message = error.get("message") if isinstance(error, dict) else None
    return message if isinstance(message, str) else None


def read_match(status: int, body: bytes, api_base: str = API_BASE) -> tuple[str, Any]:
    """An answer of `/v2/subtitles/match`. Found is the match, a dict that `parse_match` checked."""
    found = parse_match(body, api_base) if 200 <= status < 300 else None
    return read_answer(status, body, found)


def parse_match(body: bytes, api_base: str = API_BASE) -> dict[str, Any] | None:
    """
    The match in a `/v2/subtitles/match` body, or None when it does not fit.

    It fits with positive pair IDs, the lookup that found it, an SRT, and as `subtitle_link` the
    pair's download link on this API, the only URL a client fetches. `is_synced`, `imdb_id` and
    `releases` are optional.
    """
    try:
        match = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(match, dict):
        return None
    torrent_id, subtitle_id = match.get("torrent_id"), match.get("subtitle_id")
    releases = match.get("releases", [])
    link = match.get("subtitle_link")
    if (
        type(torrent_id) is int
        and torrent_id > 0
        and type(subtitle_id) is int
        and subtitle_id > 0
        and match.get("matched_by") in MATCH_METHODS
        and match.get("file_extension", "srt") == "srt"
        and isinstance(match.get("imdb_id", ""), str)
        and isinstance(releases, list)
        and all(isinstance(release, str) for release in releases)
        and link == download_link(torrent_id, subtitle_id, api_base)
    ):
        return match
    return None


def read_srt(status: int, content_type: str, body: bytes) -> tuple[str, Any]:
    """
    An answer of a route that serves the SRT itself: `/v2/subtitles/auto` and a download link.

    Found is the SRT's bytes, served as `application/x-subrip`.
    """
    served = media_type(content_type) == SRT_MEDIA_TYPE and is_srt(body)
    return read_answer(status, body, body if served else None)


def is_srt(body: bytes) -> bool:
    """Whether the body starts like an SRT: a cue number or time, never HTML or JSON."""
    text = body.lstrip(b"\xef\xbb\xbf").lstrip()
    return text[:1].isdigit() and b"-->" in text


def media_type(content_type: str) -> str:
    """The media type of a Content-Type header, without its parameters."""
    return content_type.split(";", 1)[0].strip().lower()


def download_link(torrent_id: int, subtitle_id: int, api_base: str = API_BASE) -> str:
    """The pair's download link. Fetching it counts a download."""
    return f"{api_base}/torrents/{torrent_id}/subtitles/{subtitle_id}/download"


def imdb_id_of(value: object) -> str | None:
    """An IMDb ID such as `tt0133093`, or None for anything else (a TMDb ID, an empty string)."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if IMDB_ID_PATTERN.fullmatch(value) else None


def video_query(
    client: str,
    client_version: str,
    filename: str,
    filebytes: int | None = None,
    oshash: str | None = None,
    imdb_id: str | None = None,
) -> dict[str, str]:
    """
    The query of `/v2/subtitles/match` and `/v2/subtitles/auto`.

    It holds what the client knows of the video, its exact file name, size and OpenSubtitles
    hash, the movie's IMDb ID when the host knows it, and who asks. It leaves out what is unknown
    or malformed, which the API would reject.
    """
    query = {"filename": filename} if filename else {}
    if type(filebytes) is int and filebytes > 0:
        query["filebytes"] = str(filebytes)
    if isinstance(oshash, str) and OSHASH_PATTERN.fullmatch(oshash.lower()):
        query["oshash"] = oshash.lower()
    movie = imdb_id_of(imdb_id)
    if movie is not None:
        query["imdb_id"] = movie
    query["client"] = client
    query["client_version"] = client_version
    return query
# fmt: on
# <<< subtis_api
