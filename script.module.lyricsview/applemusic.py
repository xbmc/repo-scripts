"""Apple Music's lyrics, fetched by Lyrics View itself.

The Apple Music add-on (plugin.audio.applemusic) says what it is playing in
the home window property "lyricsview.applemusic":

    {"file": <the playing address>, "id": <Apple song id>}   a song
    {"file": <the playing address>, "live": true}            live radio

For live radio the song on air is in its property "applemusic.live":
{"title", "artist", "album", "art", "adamids"}; adamids holds Apple's song
id per storefront when the station sends one.

The tokens are the ones that add-on saved: Apple's developer token
(token.json) and your media-user-token (its setting, its own sign-in in
session.json, else the Apple TV add-on's sign-in), the order it uses
itself. Lyrics View never renews them; the Apple Music add-on does, as you
browse and play. The lyrics are Apple's TTML: "syllable-lyrics" (word
timing) when the song has it, else "lyrics" (line timing), as the web
player reads them (attributes.ttml).
"""

import json
import re
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

AM = "plugin.audio.applemusic"
ATV = "plugin.video.appletv"
PROP = "lyricsview.applemusic"
LIVE = "applemusic.live"
SF_CACHE = "lyricsview.applemusic.storefront"
AMP = "https://amp-api.music.apple.com"
ORIGIN = "https://music.apple.com"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")

# Apple's numeric storefront ids, for stations that key their song ids by
# number rather than country code (the Apple Music add-on's table).
STOREFRONT_NUMBERS = {"us": "143441", "gb": "143444", "ca": "143455", "au": "143460", "de": "143443",
                      "fr": "143442", "jp": "143462", "nl": "143452", "ie": "143449", "nz": "143461",
                      "es": "143454", "it": "143450", "mx": "143468", "br": "143503", "se": "143456"}


def log(msg):
    xbmc.log("[script.module.lyricsview] Apple Music: %s" % msg, xbmc.LOGINFO)


def _home():
    return xbmcgui.Window(10000)


def _same_file(a, b):
    return bool(a) and bool(b) and a.split("|")[0] == b.split("|")[0]


def current():
    """What the Apple Music add-on says is playing, if it is still what
    Kodi is playing: {"id": ...} for a song, {"live": True} for live radio,
    else None."""
    try:
        note = json.loads(_home().getProperty(PROP) or "{}")
    except ValueError:
        return None
    if not note:
        return None
    # The address the player reads, as the Apple Music service noted it
    # (Player.getPlayingFile). Not Player.FilenameAndPath: for an add-on's
    # item that is the plugin:// address Kodi opened, which never matches.
    try:
        playing = xbmc.Player().getPlayingFile()
    except Exception:
        playing = ""
    if not _same_file(note.get("file", ""), playing):
        log("its note is for another stream; not using it")
        return None
    return note


# -- tokens ---------------------------------------------------------------

def _profile_json(addon_id, name):
    path = xbmcvfs.translatePath("special://profile/addon_data/%s/%s" % (addon_id, name))
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle) or {}
    except (OSError, ValueError):
        return {}


def _tokens():
    """(developer token, media-user-token) as the Apple Music add-on saved
    them."""
    dev = _profile_json(AM, "token.json").get("token") or ""
    try:
        mut = xbmcaddon.Addon(AM).getSetting("media_user_token").strip()
    except RuntimeError:
        mut = ""
    mut = (mut or (_profile_json(AM, "session.json").get("tokens") or {}).get("media_user_token")
           or (_profile_json(ATV, "session.json").get("tokens") or {}).get("media_user_token") or "")
    return dev, mut.strip()


def _get(path, params=None):
    dev, mut = _tokens()
    if not dev or not mut:
        raise LookupError("the Apple Music add-on has no saved %s" % ("sign-in" if dev else "developer token"))
    url = AMP + path + ("?" + urlencode(params) if params else "")
    req = Request(url, headers={
        "Authorization": "Bearer " + dev, "media-user-token": mut, "Cookie": "media-user-token=" + mut,
        "Origin": ORIGIN, "Referer": ORIGIN + "/", "User-Agent": UA, "Accept": "application/json"})
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def storefront():
    """Your Apple Music country: the Apple Music add-on's setting, else
    Apple's answer for your account (kept for the session), else "us"."""
    try:
        sf = xbmcaddon.Addon(AM).getSetting("storefront").strip().lower()
    except RuntimeError:
        sf = ""
    if sf and sf != "auto":
        return sf
    sf = _home().getProperty(SF_CACHE)
    if sf:
        return sf
    try:
        sf = _get("/v1/me/storefront")["data"][0]["id"]
    except Exception as exc:
        log("storefront lookup failed (%s); using us" % type(exc).__name__)
        return "us"
    _home().setProperty(SF_CACHE, sf)
    return sf


# -- lyrics ---------------------------------------------------------------

def lyrics_ttml(song_id, syllable=False):
    rel = "syllable-lyrics" if syllable else "lyrics"
    try:
        d = _get("/v1/catalog/%s/songs/%s/%s" % (storefront(), quote(str(song_id)), rel))
    except Exception as exc:
        # 404 is a song without that kind of lyrics; anything else is logged.
        if getattr(exc, "code", None) != 404:
            log("%s for %s: %s %s" % (rel, song_id, type(exc).__name__, getattr(exc, "code", "")))
        return None
    data = d.get("data") or []
    attrs = (data[0].get("attributes") or {}) if data else {}
    return attrs.get("ttml") or attrs.get("ttmlLocalizations")


def song_lines(song_id, parse_ttml):
    """A song's lines: word-timed when Apple has them, else line-timed."""
    ttml = lyrics_ttml(song_id, syllable=True)
    kind = "word-timed" if ttml else "line-timed"
    ttml = ttml or lyrics_ttml(song_id)
    lines = parse_ttml(ttml) if ttml else []
    log("song %s: %s" % (song_id, ("%s, %d line(s)" % (kind, len(lines))) if lines else "no lyrics"))
    return lines


def _match_song(title, artist, duration=0):
    """The catalogue song for a title and artist (the Apple Music add-on's
    rule): the first search result with the same name and artist. With a
    duration (seconds), only a song within 3 seconds of it, so a live or
    alternate version isn't taken for the one playing."""
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()
    base = lambda t: norm(re.sub(r"\s*[\(\[].*?[\)\]]", "", t or ""))
    res = _get("/v1/catalog/%s/search" % storefront(),
               {"term": "%s %s" % (artist, title), "types": "songs", "limit": 25})
    songs = (((res.get("results") or {}).get("songs") or {}).get("data")) or []
    first = norm(artist).split(" ")[0]
    for strict in (True, False):
        for song in songs:
            a = song.get("attributes") or {}
            same = norm(a.get("name")) == norm(title) if strict else base(a.get("name")) == base(title)
            if duration and a.get("durationInMillis") and abs(a["durationInMillis"] / 1000.0 - duration) > 3:
                continue
            if same and first and first in norm(a.get("artistName")):
                return song.get("id")
    return None


def on_air():
    """The live station's song on air, for noticing a change."""
    try:
        meta = json.loads(_home().getProperty(LIVE) or "{}")
    except ValueError:
        meta = {}
    return meta.get("title"), meta.get("artist")


def live_lyrics(parse_ttml):
    """(lines, title, subtitle, art) for the song on air: by the station's
    song id, else by title and artist; unsynced, since live radio gives no
    position in the song."""
    try:
        meta = json.loads(_home().getProperty(LIVE) or "{}")
    except ValueError:
        meta = {}
    title, artist = meta.get("title", ""), meta.get("artist", "")
    art = (meta.get("art") or "").replace("{w}", "600").replace("{h}", "600").replace("{f}", "jpg")
    subtitle = " · ".join(x for x in (artist, meta.get("album")) if x)
    lines = []
    if title:
        try:
            ids = meta.get("adamids") or {}
            sid = None
            if ids:
                sf = storefront()
                sid = (ids.get(sf) or ids.get(sf.upper()) or ids.get(STOREFRONT_NUMBERS.get(sf, ""))
                       or next(iter(ids.values())))
            how = "station's song id" if sid else "search"
            if not sid and artist:      # no id: a clip, or a station that sends none
                sid = _match_song(title, artist)
            ttml = lyrics_ttml(sid) if sid else None
            if not ttml and how != "search" and artist:
                sid = _match_song(title, artist)
                ttml = lyrics_ttml(sid) if sid else None
            log("on air: %s - %s -> %s (%s)" % (artist, title, sid or "no match", how))
            lines = [dict(l, start=None, end=None, words=[]) for l in parse_ttml(ttml)] if ttml else []
        except Exception as exc:
            log("live lyrics failed: %s" % type(exc).__name__)
    return lines, title or "Live radio", subtitle, art


def find_song_lines(title, artist, duration, parse_ttml):
    """Lyrics for any song (a local file, Plex) from Apple Music, found by
    title, artist and length: (lines, Apple song id) or ([], None)."""
    sid = _match_song(title, artist, duration)
    if not sid:
        return [], None
    return song_lines(sid, parse_ttml), sid
