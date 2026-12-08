"""Lyrics from online sources for any song: local files, Plex, anything
Kodi plays that has no lyrics of its own (or, with "Prefer online lyrics",
before its own).

Sources, in the order the settings choose:
- Apple Music: found by title, artist and length with the tokens the Apple
  Music add-on saved (applemusic.py); word-timed when Apple has it.
- LRCLIB (lrclib.net): a free lyrics database, no account. /api/get
  matches title, artist, album and length (within 2 seconds); /api/search
  is the fallback, taking a result within 3 seconds. Line-timed LRC.
- Musixmatch: the API Musixmatch's own iPhone app uses (as CU LRC Lyrics'
  musixmatchlrc scraper does), with an anonymous app token kept for a day;
  Musixmatch refuses token requests made too often ("captcha"), and then
  it is skipped for 10 minutes. Word-timed ("richsync") when Musixmatch
  has it, else line-timed. Unofficial: Musixmatch can stop it any time.
  Its answers are checked: nothing marked restricted or instrumental,
  nothing for a version of another length, and the words must be at
  least half the same as LRCLIB's when LRCLIB has the song (Musixmatch has
  handed out wrong or scrambled lyrics that nothing in its answer marks).
- NetEase Cloud Music (music.163.com): its public search and lyrics API,
  as CU LRC Lyrics' music163 scraper uses it; the same title, artist and
  3-second length match. Line-timed LRC; its Chinese credit lines
  (lyricist, composer...) are dropped and instrumentals count as none.

What a song was found as (or that nothing was) is remembered for the
session in a home window property, so each song is looked up once.
"""

import difflib
import hashlib
import json
import os
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import applemusic

MODULE_ID = "script.module.lyricsview"
LRCLIB = "https://lrclib.net"
UA = "Lyrics View (Kodi add-on script.module.lyricsview)"
ORDERS = {0: ("apple", "musixmatch", "lrclib", "netease"), 1: ("lrclib", "netease", "musixmatch", "apple"),
          2: ("musixmatch", "apple", "lrclib", "netease"), 3: ("netease", "lrclib", "musixmatch", "apple")}
MXM = "https://apic-appmobile.musixmatch.com/ws/1.1/"
MXM_HEADERS = {"x-mxm-app-version": "10.1.1", "X-Cookie": "x-mxm-token-guid=",
               "User-Agent": "Musixmatch/2025120901 CFNetwork/3860.300.31 Darwin/25.2.0",
               "Accept": "application/json"}
NETEASE = "https://music.163.com"
NETEASE_UA = "Mozilla/5.0 (Windows NT 10.0; WOW64; rv:51.0) Gecko/20100101 Firefox/51.0"
NAMES = {"apple": "Apple Music", "musixmatch": "Musixmatch", "lrclib": "LRCLIB", "netease": "NetEase"}


def log(msg):
    xbmc.log("[%s] Online lyrics: %s" % (MODULE_ID, msg), xbmc.LOGINFO)


def _setting(kind, key, default):
    try:
        addon = xbmcaddon.Addon(MODULE_ID)
        return addon.getSettingBool(key) if kind is bool else addon.getSettingInt(key)
    except Exception:
        return default


def enabled():
    return _setting(bool, "online_enabled", True)


def prefer_online():
    return _setting(bool, "online_prefer", False)


def playing_song():
    """(title, artist, album, length in seconds) of what is playing."""
    try:
        length = int(xbmc.Player().getTotalTime() or 0)
    except Exception:
        length = 0
    return (xbmc.getInfoLabel("MusicPlayer.Title"), xbmc.getInfoLabel("MusicPlayer.Artist"),
            xbmc.getInfoLabel("MusicPlayer.Album"), length)


def _lrclib(path, params):
    req = Request(LRCLIB + path + ("?" + urlencode(params) if params else ""), headers={"User-Agent": UA})
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def lrclib_text(title, artist, album, duration):
    """LRCLIB's lyrics (timed when it has them): (text, id) or ("", None)."""
    hit = None
    try:
        params = {"track_name": title, "artist_name": artist}
        if album:
            params["album_name"] = album
        if duration:
            params["duration"] = duration
        hit = _lrclib("/api/get", params)
    except Exception as exc:
        if getattr(exc, "code", None) != 404:
            log("LRCLIB get: %s %s" % (type(exc).__name__, getattr(exc, "code", "")))
    if not hit or not (hit.get("syncedLyrics") or hit.get("plainLyrics")):
        try:
            found = _lrclib("/api/search", {"track_name": title, "artist_name": artist}) or []
        except Exception as exc:
            log("LRCLIB search: %s" % type(exc).__name__)
            found = []
        near = [h for h in found if not duration or not h.get("duration")
                or abs(float(h["duration"]) - duration) <= 3]
        near.sort(key=lambda h: (not h.get("syncedLyrics"), abs(float(h.get("duration") or duration) - duration)))
        hit = next((h for h in near if h.get("syncedLyrics") or h.get("plainLyrics")), None)
    if not hit or hit.get("instrumental"):
        return "", None
    return hit.get("syncedLyrics") or hit.get("plainLyrics") or "", hit.get("id")


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _netease(path, params):
    req = Request(NETEASE + path + "?" + urlencode(params), headers={"User-Agent": NETEASE_UA})
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


# NetEase puts credits first as "作词 : ..." (lyricist), "作曲 : ..."
# (composer) and the like: a short Chinese label, then a colon.
_CREDIT = re.compile(r"^(\[[^\]]*\])+\s*[\u4e00-\u9fff]{1,8}\s*[:：]")
_INSTRUMENTAL = "纯音乐"   # "instrumental, please enjoy"


def netease_text(title, artist, duration):
    """NetEase's lyrics: (text, id) or ("", None)."""
    found = (_netease("/api/search/get", {"s": "%s %s" % (artist, title), "type": 1, "limit": 10})
             .get("result") or {}).get("songs") or []
    first = _norm(artist).split(" ")[0]
    for song in found:
        names = " ".join(a.get("name", "") for a in song.get("artists") or [])
        if _norm(song.get("name")) != _norm(title) or not first or first not in _norm(names):
            continue
        if duration and song.get("duration") and abs(song["duration"] / 1000.0 - duration) > 3:
            continue
        lrc = ((_netease("/api/song/lyric", {"id": song["id"], "lv": -1, "kv": -1, "tv": -1})
                .get("lrc") or {}).get("lyric") or "")
        if not lrc.strip() or _INSTRUMENTAL in lrc[:200]:
            continue
        return "\n".join(l for l in lrc.splitlines() if not _CREDIT.match(l)), song["id"]
    return "", None


def _mxm(method, params):
    req = Request(MXM + method + "?" + urlencode(dict(params, format="json", app_id="mac-ios-v2.0")),
                  headers=MXM_HEADERS)
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))["message"]


def _mxm_token():
    """Musixmatch's app token, kept a day in the profile folder; None while
    Musixmatch is refusing token requests (it asks for a captcha)."""
    path = os.path.join(xbmcvfs.translatePath("special://profile/addon_data/%s/" % MODULE_ID),
                        "musixmatch_token.json")
    try:
        with open(path, encoding="utf-8") as handle:
            saved = json.load(handle)
    except (OSError, ValueError):
        saved = {}
    now = time.time()
    if saved.get("token") and saved.get("until", 0) > now:
        return saved["token"]
    if saved.get("blocked_until", 0) > now:
        return None
    msg = _mxm("token.get", {})
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    token = body.get("user_token")
    saved = ({"token": token, "until": now + 86400} if token
             else {"blocked_until": now + 600})
    if not token:
        log("Musixmatch refused a token (%s); skipping it for 10 minutes"
            % (msg.get("header") or {}).get("hint", (msg.get("header") or {}).get("status_code")))
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(saved, handle)
    except OSError:
        pass
    return token


def _richsync_lines(body):
    """Musixmatch's word timing as Lyrics View lines: each line has ts/te
    (seconds) and its pieces l: [{c: text, o: offset from ts}]; a space is
    a piece of its own, joined to the word before it."""
    lines = []
    for row in json.loads(body):
        start, end = float(row.get("ts", 0)), float(row.get("te", 0)) or None
        words = []
        for piece in row.get("l") or []:
            text, at = piece.get("c", ""), start + float(piece.get("o", 0))
            if words and not text.strip():
                s, e, t = words[-1]
                words[-1] = (s, e, t + text)
            else:
                words.append((at, None, text))
        words = [(s, (words[i + 1][0] if i + 1 < len(words) else end), t) for i, (s, e, t) in enumerate(words)]
        text = (row.get("x") or "".join(t for _, _, t in words)).strip()
        if text:
            lines.append({"start": start, "end": end, "text": text, "words": words})
    return lines


def musixmatch_lines(title, artist, duration, parse_lrc, track_id=None):
    """Musixmatch's lyrics: (lines, track id) or ([], None)."""
    token = _mxm_token()
    if not token:
        return [], None
    if not track_id:
        calls = _mxm("macro.subtitles.get", {
            "namespace": "lyrics_richsynched", "subtitle_format": "lrc", "q_artist": artist,
            "q_artists": artist, "q_track": title, "usertoken": token})["body"]["macro_calls"]
        track = ((calls.get("matcher.track.get") or {}).get("message") or {}).get("body") or {}
        track = track.get("track") if isinstance(track, dict) else None
        if not track or _norm(track.get("track_name")) != _norm(title):
            return [], None
        first = _norm(artist).split(" ")[0]
        if not first or first not in _norm(track.get("artist_name")):
            return [], None
        if duration and track.get("track_length") and abs(track["track_length"] - duration) > 3:
            return [], None
        if track.get("restricted") or track.get("instrumental"):
            log("Musixmatch: %s - %s is %s" % (artist, title, "restricted" if track.get("restricted") else "instrumental"))
            return [], None
        track_id = track.get("track_id")
        if not track.get("has_richsync"):
            subs = ((calls.get("track.subtitles.get") or {}).get("message") or {}).get("body")
            lst = subs.get("subtitle_list") if isinstance(subs, dict) else []
            sub = lst[0]["subtitle"] if lst else {}
            lrc = sub.get("subtitle_body") or "" if _usable(sub, "subtitle_length", duration) else ""
            return (parse_lrc(lrc) if lrc else []), (track_id if lrc else None)
    msg = _mxm("track.richsync.get", {"track_id": track_id, "usertoken": token})
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    rich = body.get("richsync") or {}
    if rich.get("richsync_body") and _usable(rich, "richsync_length", duration):
        return _richsync_lines(rich["richsync_body"]), track_id
    msg = _mxm("track.subtitle.get", {"track_id": track_id, "subtitle_format": "lrc", "usertoken": token})
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    sub = body.get("subtitle") or {}
    lrc = sub.get("subtitle_body") or "" if _usable(sub, "subtitle_length", duration) else ""
    return (parse_lrc(lrc) if lrc else []), (track_id if lrc else None)


def _usable(item, length_key, duration):
    """Musixmatch's own flags on a lyrics item: not restricted, and its
    length (when given) within 3 seconds of the song playing."""
    if not item:
        return False
    if item.get("restricted"):
        log("Musixmatch: lyrics marked restricted; not used")
        return False
    length = item.get(length_key)
    if duration and length and abs(float(length) - duration) > 3:
        log("Musixmatch: lyrics are for a %ss version, the song is %ss; not used" % (length, duration))
        return False
    return True


def _words(lines):
    return " ".join(_norm(l["text"]) for l in lines).split()


def agrees_with_lrclib(lines, title, artist, album, duration, parse_lrc):
    """Whether Musixmatch's words agree with LRCLIB's for the same song
    (at least half the same, in order). Musixmatch has handed out wrong or
    scrambled lyrics; nothing in its answer marks them. True when LRCLIB
    doesn't have the song (nothing to compare with)."""
    try:
        text, _ = lrclib_text(title, artist, album, duration)
    except Exception:
        return True
    other = parse_lrc(text) if text else []
    if not other:
        return True
    same = difflib.SequenceMatcher(None, _words(lines), _words(other), autojunk=False).ratio()
    if same < 0.5:
        log("Musixmatch's lyrics for %s - %s are only %d%% the same as LRCLIB's; not used"
            % (artist, title, same * 100))
        return False
    return True


def _sources():
    """The sources switched on, in the chosen order."""
    order = ORDERS.get(_setting(int, "online_order", 0), ORDERS[0])
    return tuple(src for src in order if _setting(bool, "online_" + src, True))


def _remembered(key):
    return xbmcgui.Window(10000).getProperty("lyricsview.online." + key)


def _remember(key, value):
    xbmcgui.Window(10000).setProperty("lyricsview.online." + key, value)


def lines(parse_lrc, parse_ttml):
    """(lines, source name) for the playing song from the online sources,
    or ([], None)."""
    title, artist, album, duration = playing_song()
    if not title or not artist:
        return [], None
    key = hashlib.md5(("%s\\n%s\\n%s" % (title, artist, duration)).lower().encode("utf-8")).hexdigest()
    seen = _remembered(key)
    if seen == "none":
        return [], None
    if seen:
        # Found before this session: fetch it again by its id, no search.
        source, _, ident = seen.partition(":")
        try:
            if source == "apple":
                got = applemusic.song_lines(ident, parse_ttml)
                if got:
                    return got, "Apple Music"
            elif source == "lrclib":
                hit = _lrclib("/api/get/%s" % int(ident), {})
                got = parse_lrc(hit.get("syncedLyrics") or hit.get("plainLyrics") or "")
                if got:
                    return got, "LRCLIB"
            elif source == "musixmatch":
                got, _ = musixmatch_lines("", "", 0, parse_lrc, track_id=int(ident))
                if got:
                    return got, "Musixmatch"
            elif source == "netease":
                lrc = ((_netease("/api/song/lyric", {"id": int(ident), "lv": -1, "kv": -1, "tv": -1})
                        .get("lrc") or {}).get("lyric") or "")
                got = parse_lrc("\n".join(l for l in lrc.splitlines() if not _CREDIT.match(l)))
                if got:
                    return got, "NetEase"
        except Exception as exc:
            log("%s %s again: %s" % (source, ident, type(exc).__name__))
    for source in _sources():
        try:
            if source == "apple":
                got, sid = applemusic.find_song_lines(title, artist, duration, parse_ttml)
                if got:
                    log("Apple Music, song %s, for %s - %s" % (sid, artist, title))
                    _remember(key, "apple:%s" % sid)
                    return got, "Apple Music"
            elif source == "lrclib":
                text, lid = lrclib_text(title, artist, album, duration)
                got = parse_lrc(text) if text else []
                if got:
                    log("LRCLIB %s, for %s - %s" % (lid, artist, title))
                    _remember(key, "lrclib:%s" % lid)
                    return got, "LRCLIB"
            elif source == "musixmatch":
                got, mid = musixmatch_lines(title, artist, duration, parse_lrc)
                if got and not agrees_with_lrclib(got, title, artist, album, duration, parse_lrc):
                    got = []
                if got:
                    log("Musixmatch %s (%s), for %s - %s" % (
                        mid, "word-timed" if any(l["words"] for l in got) else "line-timed", artist, title))
                    _remember(key, "musixmatch:%s" % mid)
                    return got, "Musixmatch"
            elif source == "netease":
                text, nid = netease_text(title, artist, duration)
                got = parse_lrc(text) if text else []
                if got:
                    log("NetEase %s, for %s - %s" % (nid, artist, title))
                    _remember(key, "netease:%s" % nid)
                    return got, "NetEase"
        except LookupError as exc:     # Apple Music not signed in
            log("Apple Music skipped: %s" % exc)
        except Exception as exc:
            log("%s failed: %s" % (source, type(exc).__name__))
    log("nothing for %s - %s" % (artist, title))
    _remember(key, "none")
    return [], None
