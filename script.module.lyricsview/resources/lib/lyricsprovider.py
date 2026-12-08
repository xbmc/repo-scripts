"""Lyrics View as a lyrics add-on (xbmc.python.lyrics): what the player's
Lyrics button runs once it is chosen there (Estuary's MusicOSD runs
RunScript($INFO[Skin.String(LyricScript_Path)]), and lists the
xbmc.python.lyrics add-ons when that is empty).

For the item playing, in order:

1. For the Apple Music add-on's songs and live radio: Apple's lyrics,
   word-timed when Apple has them, fetched here with the tokens that add-on
   saved (applemusic.py). An add-on that puts its id in the home window
   property "lyricsview.handler" while its item plays is run instead.
2. The lyrics on the item's music info tag (MusicPlayer.Lyrics): embedded
   lyrics of local files, or LRC an add-on attached.
3. A .lrc file next to a local or network file (song.mp3 -> song.lrc).
4. Online (online.py): Apple Music, then LRCLIB, by default, for songs
   with no lyrics of their own (or first, with "Prefer online lyrics").
5. For a song from PlexKodiConnect: the lyrics Plex has for the track
   (a .lrc or .txt next to the music on the server, or LyricFind's). The
   track's Plex id comes from its address (plex_id=), or else from a search
   of the Plex server by title, artist, album and length; Kodi's databases
   are never opened. Plex lists them as the track's streams with streamType 4 and serves each at
   its key, /library/streams/<id>.
"""

import json
import os
import sys
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

# The module's own lib (lyricsview), two folders up from resources/lib.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "lib"))
from lyricsview import MODULE_ID, parse_lrc, parse_ttml, show  # noqa: E402
import applemusic  # noqa: E402
import online  # noqa: E402

HANDLER = "lyricsview.handler"


def log(msg):
    xbmc.log("[%s] %s" % (MODULE_ID, msg), xbmc.LOGINFO)


def handler():
    """The add-on that asked to show its own item's lyrics, if installed."""
    addon_id = xbmcgui.Window(10000).getProperty(HANDLER)
    if not addon_id or addon_id == MODULE_ID:
        return None
    try:
        xbmcaddon.Addon(addon_id)
    except RuntimeError:
        return None
    return addon_id


def sidecar(path):
    """The text of path's .lrc file, for files Kodi can read directly."""
    if not path or "://" in path and not path.split("://", 1)[0] in ("smb", "nfs", "file", "special"):
        return ""
    lrc = os.path.splitext(path)[0] + ".lrc"
    if not xbmcvfs.exists(lrc):
        return ""
    f = xbmcvfs.File(lrc)
    try:
        return f.read()
    finally:
        f.close()


PKC = "plugin.video.plexkodiconnect"


def _plex_track(playing):
    """The Plex id of the playing PlexKodiConnect song, from its address:
    PlexKodiConnect's add-on paths carry plex_id=, and the Plex server's
    own addresses /library/metadata/<id>. Kodi's library entry for the song
    is asked too (JSON-RPC), for when the player holds a resolved address."""
    import re
    paths = [playing or ""]
    dbid = xbmc.getInfoLabel("MusicPlayer.DBID")
    if dbid.isdigit():
        reply = json.loads(xbmc.executeJSONRPC(json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "AudioLibrary.GetSongDetails",
            "params": {"songid": int(dbid), "properties": ["file"]}})))
        paths.append(((reply.get("result") or {}).get("songdetails") or {}).get("file") or "")
    for path in paths:
        m = re.search(r"[?&]plex_id=(\d+)", path) or re.search(r"/library/metadata/(\d+)", path)
        if m:
            return m.group(1)
    return None


def _plex_search(server, token):
    """The Plex id of the playing song found by name on the Plex server, for
    PlexKodiConnect's direct paths (the song's own file, no Plex id in it):
    same title and artist, and album and length when both sides have them."""
    title = xbmc.getInfoLabel("MusicPlayer.Title")
    artist = xbmc.getInfoLabel("MusicPlayer.Artist")
    if not title or not artist:
        return None
    album = xbmc.getInfoLabel("MusicPlayer.Album").lower()
    length = xbmc.Player().getTotalTime() if xbmc.Player().isPlayingAudio() else 0
    found = _plex_get(server, "/search?" + urlencode({"query": title, "type": 10}), token, json_=True)
    for item in (found.get("MediaContainer") or {}).get("Metadata") or []:
        if (item.get("title") or "").lower() != title.lower():
            continue
        artists = {(item.get(k) or "").lower() for k in ("originalTitle", "grandparentTitle")}
        if artist.lower() not in artists:
            continue
        if album and item.get("parentTitle") and item["parentTitle"].lower() != album:
            continue
        if length and item.get("duration") and abs(item["duration"] / 1000.0 - length) > 3:
            continue
        return item.get("ratingKey")
    return None


def _plex_server(playing):
    """(server address, token): from the playing address when it is the
    Plex server's own (PlexKodiConnect's add-on paths), else from
    PlexKodiConnect's settings."""
    u = urlparse(playing or "")
    token = (parse_qs(u.query).get("X-Plex-Token") or [""])[0]
    if u.scheme in ("http", "https") and "/library/parts/" in u.path and token:
        return "%s://%s" % (u.scheme, u.netloc), token
    try:
        pkc = xbmcaddon.Addon(PKC)
    except RuntimeError:
        return None, None
    host, port = pkc.getSetting("ipaddress"), pkc.getSetting("port")
    if not host or not port:
        return None, None
    scheme = "https" if pkc.getSetting("https") == "true" else "http"
    return "%s://%s:%s" % (scheme, host, port), pkc.getSetting("accessToken")


def _plex_get(server, path, token, json_=False):
    sep = "&" if "?" in path else "?"
    req = Request(server + path + sep + urlencode({"X-Plex-Token": token}) if token else server + path,
                  headers={"Accept": "application/json" if json_ else "*/*"})
    with urlopen(req, timeout=10) as resp:
        body = resp.read().decode("utf-8", "replace")
    return json.loads(body) if json_ else body


def plex_lyrics():
    """The lyrics Plex has for the playing PlexKodiConnect song, or ""."""
    playing = xbmc.getInfoLabel("Player.FilenameAndPath")
    plex_id = _plex_track(playing)
    server, token = _plex_server(playing)
    if not server:
        if plex_id:
            log("Plex track %s, but no Plex server address" % plex_id)
        return ""
    if not plex_id:
        plex_id = _plex_search(server, token)
        if not plex_id:
            return ""
    meta = _plex_get(server, "/library/metadata/%s" % plex_id, token, json_=True)
    streams = []
    for item in (meta.get("MediaContainer") or {}).get("Metadata") or []:
        for media in item.get("Media") or []:
            for part in media.get("Part") or []:
                streams += [st for st in part.get("Stream") or [] if st.get("streamType") == 4 and st.get("key")]
    if not streams:
        log("Plex has no lyrics for track %s" % plex_id)
        return ""
    # Your own file next to the music first, then timed before untimed.
    streams.sort(key=lambda st: ("localmedia" not in (st.get("provider") or ""), not st.get("timed")))
    for st in streams:
        # Routes as VitaPlex fetches them (its plex_client.cpp fetchLyrics):
        # /library/streams/<id> alone answers 200 with an empty body for
        # lyrics. <key>.<codec> serves a file next to the music (.lrc or
        # .txt); <key>?format=xml is Plex's own lyrics document, for
        # LyricFind's lyrics.
        routes = ([st["key"] + "." + st["codec"]] if st.get("codec") else []) + [st["key"] + "?format=xml"]
        for route in routes:
            try:
                body = _plex_get(server, route, token)
            except Exception as exc:
                log("Plex lyrics %s: %s" % (route.split("/")[-1].split("?")[0], type(exc).__name__))
                continue
            text = _plex_xml_to_lrc(body) if "<Line" in body else body
            if text.strip():
                log("Plex lyrics for track %s: %s from %s (%s)" % (
                    plex_id, "timed" if st.get("timed") else "untimed",
                    route.rsplit("/", 1)[-1], st.get("provider") or "?"))
                return text
    log("Plex lyrics for track %s: every route came back empty" % plex_id)
    return ""


def _plex_xml_to_lrc(body):
    """Plex's lyrics document as LRC: <Line startOffset="ms"> holding
    <Span text="..."/> (LyricFind's shape) or <Span>text</Span>."""
    import re
    from xml.sax.saxutils import unescape
    out = []
    for m in re.finditer(r"<Line\b([^>]*)>(.*?)</Line>", body, re.S):
        at = re.search(r'start(?:Time)?Offset="(\d+)"', m.group(1))
        words = re.findall(r'<Span\b[^>]*\btext="([^"]*)"', m.group(2)) or [
            t for t in re.findall(r">([^<]+)<", m.group(2)) if t.strip()]
        text = " ".join(unescape(w, {"&quot;": '"', "&apos;": "'", "&#34;": '"', "&#39;": "'"}).strip()
                        for w in words).strip()
        if at:
            ms = int(at.group(1))
            out.append("[%02d:%05.2f]%s" % (ms // 60000, (ms % 60000) / 1000.0, text))
        elif text:
            out.append(text)
    return "\n".join(out)


def current_lines():
    apple = applemusic.current()
    if apple and apple.get("id"):
        # Before the song's info tag: the Apple Music add-on puts line-timed
        # lyrics there; Apple's word-timed ones are better.
        try:
            lines = applemusic.song_lines(apple["id"], parse_ttml)
        except Exception as exc:
            log("Apple Music lyrics failed: %s" % type(exc).__name__)
            lines = []
        if lines:
            log("Lyrics from Apple Music: %d line(s)" % len(lines))
            return lines
    text = xbmc.getInfoLabel("MusicPlayer.Lyrics")
    source = "the song's info tag"
    if not text.strip():
        text = sidecar(xbmc.getInfoLabel("Player.FilenameAndPath"))
        source = "a .lrc file"
    if not text.strip():
        try:
            text = plex_lyrics()
        except Exception as exc:
            # Never the address: it carries the Plex token.
            log("Plex lyrics failed: %s" % type(exc).__name__)
            text = ""
        source = "Plex"
    lines = parse_lrc(text) if text.strip() else []
    # Online sources (Apple Music, LRCLIB): when the song has no lyrics of
    # its own, or first when "Prefer online lyrics" is on. Not for the Apple
    # Music add-on's own items, handled above.
    if online.enabled() and not apple and (not lines or online.prefer_online()):
        try:
            found, name = online.lines(parse_lrc, parse_ttml)
        except Exception as exc:
            log("Online lyrics failed: %s" % type(exc).__name__)
            found, name = [], None
        if found:
            lines, source = found, name
    log("Lyrics from %s: %d line(s)" % (source, len(lines)) if lines else "No lyrics for this item")
    return lines


def main():
    if not xbmc.Player().isPlaying():
        if "auto" in sys.argv[1:]:
            return
        return xbmcgui.Dialog().notification("Lyrics", "Nothing is playing", xbmcgui.NOTIFICATION_INFO, 3000)
    apple = applemusic.current()
    if apple and apple.get("live"):
        # Live radio: the song on air's lyrics, switching when it changes
        # (the stream's address never does, hence watch=).
        lines, title, subtitle, art = applemusic.live_lyrics(parse_ttml)
        if not lines and "auto" in sys.argv[1:]:
            return
        return show(lines, loader=lambda: applemusic.live_lyrics(parse_ttml), title=title,
                    subtitle=subtitle, art=art, watch=applemusic.on_air)
    other = handler()
    if other:
        log("Handing the lyrics to %s" % other)
        # ",auto" when the service opened it: the add-on stays quiet (no
        # empty view) when its item has no lyrics.
        return xbmc.executebuiltin("RunScript(%s%s)" % (other, ",auto" if "auto" in sys.argv[1:] else ""))
    lines = current_lines()
    if not lines:
        if "auto" in sys.argv[1:]:
            return      # opened by the service: no notice when there are none
        s = xbmcaddon.Addon(MODULE_ID).getLocalizedString
        return xbmcgui.Dialog().notification("Lyrics", s(30000), xbmcgui.NOTIFICATION_INFO, 3000)
    show(lines, loader=current_lines)


if __name__ == "__main__":
    main()
