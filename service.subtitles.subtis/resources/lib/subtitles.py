"""
Subtis subtitle service addon for Kodi.

This addon integrates with the subt.is API to search and download Spanish subtitles
for movies. It registers as a subtitle provider in Kodi's subtitle menu.

Actions:
    search: Asks the API for the playing video's subtitle, which it matches by hash, size or
        exact file name, without downloading it.
    download: Downloads the chosen subtitle into the addon's temp directory.

The automatic download when a movie starts is a separate service (autodownload.py) that
reuses these functions. service.py, the entry point Kodi runs, only calls main().
"""

import os
import re
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from enum import Enum
from typing import Any, Dict, NamedTuple, Optional, Tuple, Union

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from .subtis_api import (
    API_BASE,
    FOUND,
    NONE,
    download_link,
    imdb_id_of,
    read_match,
    read_srt,
    video_query,
)

__addon__ = xbmcaddon.Addon()
__scriptid__ = __addon__.getAddonInfo("id")
__version__ = __addon__.getAddonInfo("version")

__profile__ = xbmcvfs.translatePath(__addon__.getAddonInfo("profile"))
__temp__ = xbmcvfs.translatePath(os.path.join(__profile__, "temp", ""))

USER_AGENT = f"Kodi Subtis Addon/{__version__}"
LANGUAGE_CODE = "es"
NOTIFICATION_DURATION_MS = 10000
REQUEST_TIMEOUT_SEC = 20
DOWNLOAD_TIMEOUT_SEC = 30
AUTO_TIMEOUT_SEC = 5
MAX_ERROR_BYTES = 65536
SUBTIS_API_BASE = API_BASE
HASH_CHUNK_BYTES = 65536
HASH_CHUNK_FORMAT = f"<{HASH_CHUNK_BYTES // 8}Q"
EPISODE_MEDIA_TYPES = {"episode", "tvshow"}
EPISODE_FILE_PATTERN = re.compile(r"s\d{2}e\d{2}", re.IGNORECASE)
STREAM_PREFIXES = (
    "http://",
    "https://",
    "pvr://",
    "plugin://",
    "rtmp://",
    "rtmpe://",
    "rtmps://",
    "rtmpt://",
    "rtmpte://",
    "rtp://",
    "rtsp://",
    "rtsps://",
    "satip://",
    "sdp://",
    "tcp://",
    "udp://",
    "mms://",
    "mmsh://",
    "mmst://",
    "shout://",
    "shouts://",
    "rss://",
    "rsss://",
)
WEBDAV_PREFIXES = ("dav://", "davs://")
STACK_PREFIX = "stack://"


class Miss(Enum):
    """Why there is no subtitle, as the notification that says so."""

    NOT_FOUND = ("No se encontró subtítulo para el video.", xbmcgui.NOTIFICATION_INFO)
    UNAVAILABLE = ("El servicio no está disponible, probá más tarde.", xbmcgui.NOTIFICATION_ERROR)

    def __init__(self, message: str, level: str) -> None:
        self.message = message
        self.level = level


def log(message: str) -> None:
    xbmc.log(f"### SUBTIS ### {message}", level=xbmc.LOGDEBUG)


def notify(message: str, level: str = xbmcgui.NOTIFICATION_INFO) -> None:
    xbmcgui.Dialog().notification("Subtis", message, level, NOTIFICATION_DURATION_MS)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject 3xx redirects so captive portals or proxies never receive video fingerprints."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


_HTTP_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def unstacked(video_path: str) -> str:
    """The address without the stack:// Kodi puts before a video in several parts."""
    if video_path.lower().startswith(STACK_PREFIX):
        return video_path[len(STACK_PREFIX) :]
    return video_path


def is_stream(video_path: str) -> bool:
    """Whether Kodi plays the video from a URL (the web, live TV, another add-on) and not a file."""
    return unstacked(video_path).lower().startswith(STREAM_PREFIXES)


def video_file_name(video_path: str) -> str:
    """
    The video's exact file name. A stream's URL or a WebDAV address loses Kodi's pipe headers, its
    query and its fragment, so tokens are never sent, and an RTMP URL the options after its first
    space. A file share's path (smb://, nfs://) keeps # and ?, which are part of the name there. All
    lose percent escapes, so spaces are not encoded twice.
    """
    if "://" not in video_path:
        return os.path.basename(video_path)
    address = unstacked(video_path)
    if address.lower().startswith(STREAM_PREFIXES + WEBDAV_PREFIXES):
        name_end = r"[|?# ]" if address.lower().startswith("rtmp") else r"[|?#]"
        address = re.split(name_end, address, maxsplit=1)[0]
        video_path = address.split("://", 1)[1].partition("/")[2]
    return urllib.parse.unquote(os.path.basename(video_path))


def is_episode(media_type: str, video_path: str) -> bool:
    """
    Episodes played from a folder have no media type, so the file name is checked too, with the
    pattern of getIsTvShow in @subtis/shared.
    """
    return media_type in EPISODE_MEDIA_TYPES or bool(
        EPISODE_FILE_PATTERN.search(video_file_name(video_path))
    )


def api_get(url: str, timeout: int) -> Union[Tuple[int, str, bytes], Miss]:
    """
    GET a /v2 URL: its status, Content-Type and body, or Miss.UNAVAILABLE when the API cannot be
    reached (a network error or a timeout). Never logs the URL, which names the video.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    try:
        try:
            with _HTTP_OPENER.open(request, timeout=timeout) as response:
                return response.status, response.headers.get("Content-Type", ""), response.read()
        except urllib.error.HTTPError as error:
            with error:
                content_type = error.headers.get("Content-Type", "") if error.headers else ""
                return error.code, content_type, error.read(MAX_ERROR_BYTES)
    except Exception as exc:
        log(f"Request failed ({type(exc).__name__})")
        return Miss.UNAVAILABLE


def found_or_miss(answer: Tuple[str, Any]) -> Any:
    """
    What the API found, or the Miss to show, by the rule of every Subtis client (subtis_api): the
    API's JSON 400 or 404 is no subtitle, anything else is an unavailable service.
    """
    kind, value = answer
    if kind == FOUND:
        return value
    if kind == NONE:
        log("No subtitle for the video")
        return Miss.NOT_FOUND
    log(f"Subtis unavailable ({value})")
    return Miss.UNAVAILABLE


def get_srt(url: str, timeout: int = DOWNLOAD_TIMEOUT_SEC) -> Union[bytes, Miss]:
    """GET a route that serves the SRT itself, which counts a download."""
    answer = api_get(url, timeout)
    if isinstance(answer, Miss):
        return answer
    return found_or_miss(read_srt(*answer))


def calculate_video_hash(video_path: str, file_size: int) -> str:
    """
    The OpenSubtitles hash: the size plus every little-endian uint64 of the first and last
    64 KiB, wrapped at 2^64. Kodi's VFS reads local files and network shares alike, and only
    readBytes returns bytes.
    """
    video = xbmcvfs.File(video_path)

    try:
        head = video.readBytes(HASH_CHUNK_BYTES)
        target = file_size - HASH_CHUNK_BYTES
        if video.seek(target, 0) != target:
            raise OSError("seek failed")
        tail = video.readBytes(HASH_CHUNK_BYTES)
    finally:
        video.close()

    words = struct.unpack(HASH_CHUNK_FORMAT, head) + struct.unpack(HASH_CHUNK_FORMAT, tail)
    return f"{(file_size + sum(words)) & 0xFFFFFFFFFFFFFFFF:016x}"


def video_imdb_id(player: xbmc.Player) -> Optional[str]:
    """
    The IMDb ID of a movie from the library, so the API only answers with that movie's subtitles.
    Kodi 20 has getUniqueID; Kodi 19's getIMDBNumber can hold another scraper's ID, which
    imdb_id_of drops like any value that is not an IMDb ID. Files played from a folder have none.
    """
    tag = player.getVideoInfoTag()
    for read in (lambda: tag.getUniqueID("imdb"), tag.getIMDBNumber):
        try:
            movie = imdb_id_of(read())
        except Exception:
            continue
        if movie is not None:
            return movie
    return None


def subtitles_url(route: str, video_path: str, imdb_id: Optional[str] = None) -> str:
    """
    The URL of /v2/subtitles/<route> for the video: its exact file name, plus its size and hash
    when Kodi can read the file, and the movie's IMDb ID when Kodi knows it. Files under 128 KiB
    send no hash.
    """
    file_size = video_hash = None

    try:
        if xbmcvfs.exists(video_path):
            file_size = xbmcvfs.Stat(video_path).st_size()
            if file_size >= 2 * HASH_CHUNK_BYTES:
                video_hash = calculate_video_hash(video_path, file_size)
    except Exception as exc:
        log(f"Could not fingerprint the video ({type(exc).__name__})")

    query = video_query(
        "kodi", __version__, video_file_name(video_path), file_size, video_hash, imdb_id
    )
    encoded = urllib.parse.urlencode(query, quote_via=urllib.parse.quote)
    return f"{SUBTIS_API_BASE}/subtitles/{route}?{encoded}"


class Match(NamedTuple):
    torrent_id: int
    subtitle_id: int
    synced: bool

    @property
    def link(self) -> str:
        return download_link(self.torrent_id, self.subtitle_id, SUBTIS_API_BASE)


def find_subtitle_link(video_path: str, imdb_id: Optional[str] = None) -> Union[Match, Miss]:
    """The video's match, a pinned SRT pair, without downloading it. Only is_synced: true syncs."""
    answer = api_get(subtitles_url("match", video_path, imdb_id), REQUEST_TIMEOUT_SEC)
    if isinstance(answer, Miss):
        return answer

    status, _, body = answer
    match = found_or_miss(read_match(status, body, SUBTIS_API_BASE))
    if isinstance(match, Miss):
        return match
    return Match(match["torrent_id"], match["subtitle_id"], match.get("is_synced") is True)


def fetch_subtitle(video_path: str, imdb_id: Optional[str] = None) -> Union[bytes, Miss]:
    """
    Downloads the video's subtitle, always an SRT, in one request that counts a download. It waits
    less than the menu's download: Kodi waits for its service at exit, and a person can still
    search by hand when the API is slow.
    """
    return get_srt(subtitles_url("auto", video_path, imdb_id), AUTO_TIMEOUT_SEC)


def write_file(path: str, content: bytes) -> bool:
    """Writes the file, creating its folder, and removes what it wrote if the write fails."""
    try:
        xbmcvfs.mkdirs(os.path.dirname(path))
        file_handle = xbmcvfs.File(path, "w")
        try:
            written = bool(file_handle.write(content))
        finally:
            file_handle.close()

    except Exception as exc:
        log(f"Could not write subtitle ({type(exc).__name__})")
        written = False

    if not written and xbmcvfs.exists(path):
        xbmcvfs.delete(path)

    return written


def build_subtitle_result(pair: Match, file_name: str) -> Tuple[str, xbmcgui.ListItem]:
    """Display the name locally and pass only the pair IDs to the download action."""
    listitem = xbmcgui.ListItem(label=LANGUAGE_CODE, label2=file_name)
    listitem.setArt({"icon": "5", "thumb": LANGUAGE_CODE})
    listitem.setProperty("sync", "true" if pair.synced else "false")
    listitem.setProperty("hearing_imp", "false")

    query = urllib.parse.urlencode(
        {"action": "download", "torrent": pair.torrent_id, "subtitle": pair.subtitle_id}
    )

    return f"plugin://{__scriptid__}/?{query}", listitem


def get_params() -> Dict[str, str]:
    return dict(urllib.parse.parse_qsl(sys.argv[2].lstrip("?")))


def handle_search(handle: int, player: xbmc.Player) -> None:
    """Handles the search action: finds subtitles for the currently playing media."""
    try:
        video_path = player.getPlayingFile()
        media_type = player.getVideoInfoTag().getMediaType()
        imdb_id = video_imdb_id(player)
    except RuntimeError:  # no video plays, or it ended between two of these calls
        log("Search requested but no video is playing")
        notify("No hay reproducción activa.")
        return

    if is_episode(media_type, video_path):
        log("TV episodes are not supported")
        notify("Soporte para series próximamente.", xbmcgui.NOTIFICATION_WARNING)
        return

    pair = find_subtitle_link(video_path, imdb_id)

    if isinstance(pair, Miss):
        notify(pair.message, pair.level)
        return

    url, listitem = build_subtitle_result(pair, video_file_name(video_path))
    xbmcplugin.addDirectoryItem(
        handle=handle,
        url=url,
        listitem=listitem,
        isFolder=False,
    )


def handle_download(handle: int, params: Dict[str, str]) -> None:
    """Fetch the selected pair from the API and hand Kodi a local copy."""
    torrent_id, subtitle_id = params.get("torrent", ""), params.get("subtitle", "")
    if not all(re.fullmatch(r"[1-9][0-9]{0,15}", x) for x in (torrent_id, subtitle_id)):
        log("Missing or invalid download IDs")
        return

    pair = Match(int(torrent_id), int(subtitle_id), False)
    subtitle = get_srt(pair.link)

    if isinstance(subtitle, Miss):
        notify(subtitle.message, subtitle.level)
        return

    subtitle_path = os.path.join(__temp__, f"{torrent_id}-{subtitle_id}.es.srt")

    if not write_file(subtitle_path, subtitle):
        notify("No se pudo guardar el subtítulo.", xbmcgui.NOTIFICATION_ERROR)
        return

    listitem = xbmcgui.ListItem(label=subtitle_path)
    xbmcplugin.addDirectoryItem(
        handle=handle,
        url=subtitle_path,
        listitem=listitem,
        isFolder=False,
    )


def main() -> None:
    params = get_params()
    handle = int(sys.argv[1])
    action = params.get("action")

    if action == "search":
        player = xbmc.Player()
        handle_search(handle, player)
    elif action == "download":
        handle_download(handle, params)

    xbmcplugin.endOfDirectory(handle)
