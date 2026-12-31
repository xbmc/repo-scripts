"""
Background service of the Subtis add-on: when a movie starts playing without a Spanish
subtitle, it downloads one and loads it, as the VLC extension and the IINA plugin do.

It only runs once the person turns on the "auto_download" setting, off by default, since it
saves files next to their videos. The subtitle menu (subtitles.py) works either way.
autodownload.py, the entry point Kodi starts at login, only calls main().
"""

import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .subtitles import (
    Miss,
    __profile__,
    fetch_subtitle,
    is_episode,
    is_stream,
    log,
    notify,
    video_imdb_id,
    write_file,
)

CACHE_DIR = os.path.join(__profile__, "cache", "")
SPANISH_LANGUAGES = {"es", "spa", "esp", "spl", "español", "espanol", "castellano"}
FORCED_NAMES = ("forced", "forzad")


def should_auto_download(player: xbmc.Player, video_path: str) -> bool:
    """
    Movies played from a file, with the setting on. Streams have no folder to save the subtitle
    in, and rarely a release name to match.
    """
    return (
        player.isPlayingVideo()
        and xbmcaddon.Addon().getSettingBool("auto_download")
        and not is_stream(video_path)
        and not is_episode(player.getVideoInfoTag().getMediaType(), video_path)
    )


def is_spanish(language: str) -> bool:
    """Whether a subtitle stream's language (an ISO code, or a name for some files) is Spanish."""
    code = language.strip().lower()
    return code in SPANISH_LANGUAGES or code.startswith(("es-", "es_", "spanish"))


def is_full_spanish(stream: Dict[str, Any]) -> bool:
    """
    Whether a subtitle stream is Spanish and complete. A forced track only translates signs and
    foreign dialogue: Kodi 20 flags it (isforced), and Kodi 19, or a track flagged only in its name,
    says so in the name ("Forced", "Forzados").
    """
    name = str(stream.get("name") or "").lower()
    return (
        is_spanish(str(stream.get("language") or ""))
        and stream.get("isforced") is not True
        and not any(word in name for word in FORCED_NAMES)
    )


def json_rpc(method: str, params: Dict[str, Any]) -> Any:
    """The result of a Kodi JSON-RPC call, or None when Kodi answers with an error."""
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(request))).get("result")
    except (ValueError, TypeError, AttributeError):
        return None


def subtitle_streams(player: xbmc.Player) -> Tuple[List[Dict[str, Any]], Dict[str, Any], bool]:
    """
    The playing video's subtitle streams (index, language, name and, since Kodi 20, isforced), the
    one selected and whether subtitles show. From JSON-RPC, the only API that tells forced tracks
    apart; when it does not answer, from the player, which knows only languages.
    """
    players = json_rpc("Player.GetActivePlayers", {}) or []
    video = next((p for p in players if isinstance(p, dict) and p.get("type") == "video"), None)
    if video is not None:
        state = json_rpc(
            "Player.GetProperties",
            {
                "playerid": video.get("playerid"),
                "properties": ["subtitles", "currentsubtitle", "subtitleenabled"],
            },
        )
        if isinstance(state, dict) and isinstance(state.get("subtitles"), list):
            current = state.get("currentsubtitle")
            return (
                [stream for stream in state["subtitles"] if isinstance(stream, dict)],
                current if isinstance(current, dict) else {},
                state.get("subtitleenabled") is True,
            )

    languages = player.getAvailableSubtitleStreams()
    return (
        [{"index": index, "language": language} for index, language in enumerate(languages)],
        {"language": player.getSubtitles()},
        bool(xbmc.getCondVisibility("VideoPlayer.SubtitlesEnabled")),
    )


def show_spanish_stream(player: xbmc.Player) -> bool:
    """
    Turns on the video's own complete Spanish subtitle, unless one is already showing. False when
    the video has none: a forced Spanish track does not count.
    """
    streams, current, enabled = subtitle_streams(player)
    spanish = next((stream for stream in streams if is_full_spanish(stream)), None)
    if spanish is None:
        return False

    if not (enabled and is_full_spanish(current)):
        player.setSubtitleStream(int(spanish.get("index", 0)))
        player.showSubtitles(True)
    return True


def subtitle_paths(video_path: str) -> Tuple[str, str]:
    """
    Where the subtitle is saved: <video name>.es.srt next to the video, so Kodi loads it by
    itself next time. Never <video name>.srt: YTS ships an English subtitle under that name.
    When that folder is not writable, the add-on's cache, with a hash of the video's path in the
    name, since videos in different folders can share a name.
    """
    video_stem = os.path.splitext(video_path)[0]
    path_hash = hashlib.sha1(video_path.encode("utf-8")).hexdigest()[:12]
    cached = os.path.join(CACHE_DIR, f"{os.path.basename(video_stem)}.{path_hash}.es.srt")
    return f"{video_stem}.es.srt", cached


def save_sidecar(path: str, data: bytes) -> bool:
    """Publish a complete local file exclusively. Kodi VFS shares use the private cache."""
    if not os.path.isabs(path):
        return False
    # Not tempfile: on Windows, Python 3.8's keeps retrying in a read-only folder for hours.
    temp_path = os.path.join(os.path.dirname(path), f"tmp{os.urandom(4).hex()}")
    try:
        with open(temp_path, "xb") as output:
            try:
                output.write(data)
                output.close()
                try:
                    os.link(temp_path, path)
                except FileExistsError:
                    return os.path.isfile(path)
            finally:
                if not output.closed:
                    output.close()
                os.unlink(temp_path)
        return True
    except (OSError, AttributeError):
        return False


def obtain_subtitle(video_path: str, imdb_id: Optional[str] = None) -> Optional[str]:
    """
    Returns the subtitle saved earlier, or downloads and saves one, so the API, which counts a
    download every time it serves the file, is not asked again. Notifies how the download went.
    """
    paths = subtitle_paths(video_path)

    for path in paths:
        if xbmcvfs.exists(path):
            log("Using an existing Spanish subtitle")
            return path

    subtitle = fetch_subtitle(video_path, imdb_id)

    if isinstance(subtitle, Miss):
        notify(subtitle.message, subtitle.level)
        return None

    sidecar, cached = paths
    if xbmcvfs.exists(sidecar):
        return sidecar
    if save_sidecar(sidecar, subtitle):
        notify("Subtítulo descargado.")
        return sidecar
    if xbmcvfs.exists(cached) or write_file(cached, subtitle):
        notify("Subtítulo descargado.")
        return cached

    notify("No se pudo guardar el subtítulo.", xbmcgui.NOTIFICATION_ERROR)
    return None


def download_for_playing_video(player: xbmc.Player) -> None:
    video_path = player.getPlayingFile()

    if not should_auto_download(player, video_path):
        return

    if show_spanish_stream(player):
        log("The video already has a Spanish subtitle")
        return

    subtitle_path = obtain_subtitle(video_path, video_imdb_id(player))

    if subtitle_path is None:
        return

    if player.isPlayingVideo() and player.getPlayingFile() == video_path:
        # Kodi keeps the folder's file list from when the movie started, and opens no file missing
        # from it. Python wrote the subtitle, so Kodi must list the folder again.
        xbmcvfs.listdir(os.path.dirname(subtitle_path))
        player.setSubtitles(subtitle_path)
    else:
        log("The video changed while its subtitle was looked up")


class SubtisPlayer(xbmc.Player):
    def onAVStarted(self) -> None:
        try:
            download_for_playing_video(self)
        except Exception as exc:
            log(f"Automatic download failed ({type(exc).__name__})")


def main() -> None:
    """Kodi calls the player's callbacks only while it exists, so it lives until Kodi stops."""
    player = SubtisPlayer()
    log("Automatic download service started")
    xbmc.Monitor().waitForAbort()
    del player
