# -*- coding: utf-8 -*-
"""
Loopz for Kodi.

When an episode or a movie finishes here, Loopz asks the member "did you watch it?".
Nothing is marked watched from Kodi: the answer is given in the app.

When playback stops or pauses before the end, Loopz is told where, so the member can pick up
from there on any device; and when a title starts that the member left further along somewhere
else, Kodi asks whether to resume from that point. It never seeks on its own.

Linking: the app shows a 6-digit code; the member types it in this add-on's
settings, and the add-on exchanges it for its own private link.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import unquote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = "service.loopz"
PAIR_URL = "https://loopztv.com/api/v1/home-server/kodi/pair"
FINISHED_AT = 0.9  # the same 90% Plex uses
MIN_LENGTH = 120  # trailers and samples are not watches
MIN_POSITION = 120  # under two minutes is "just started": Loopz keeps no position for it
RESUME_GAP = 120  # ask only when Loopz knows a point this far beyond what Kodi knows and what is on screen
HEARTBEAT = 180  # while a title plays, tell Loopz where it stands this often: Kodi may be closed or the TV switched off at any moment
LAST_WORD_WAIT = 2  # seconds for the one send made while Kodi is closing: Kodi gives a service only a few
RESUME_WAIT = 6  # seconds to wait for the answer: a slow network must not hold the question back for long

S_LINKED = 30010
S_NOT_LINKED = 30011
S_BAD_CODE = 30012
S_OFFLINE = 30013
S_BUSY = 30014
S_RESUME = 30020


def addon():
    # a fresh instance reads the settings as they are now
    return xbmcaddon.Addon(ADDON_ID)


def tr(string_id):
    return addon().getLocalizedString(string_id)


def log(msg):
    xbmc.log("[%s] %s" % (ADDON_ID, msg), xbmc.LOGDEBUG)


def notify(string_id, error=False):
    # the add-on's own icon (the Loopz logo) on confirmations; errors keep Kodi's red icon so they read as errors
    icon = xbmcgui.NOTIFICATION_ERROR if error else addon().getAddonInfo("icon")
    xbmcgui.Dialog().notification("Loopz", tr(string_id), icon, 5000)


def version():
    return addon().getAddonInfo("version")


def link_file():
    folder = xbmcvfs.translatePath("special://profile/addon_data/%s" % ADDON_ID)
    return os.path.join(folder, "link.json")


def read_link():
    try:
        with open(link_file(), "r", encoding="utf-8") as f:
            url = json.load(f).get("webhook_url", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return url if isinstance(url, str) and url.startswith("https://") else ""


def write_link(url):
    path = link_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"webhook_url": url}, f)


def show_status():
    addon().setSetting("status", tr(S_LINKED if read_link() else S_NOT_LINKED))


def post(url, payload, timeout=15):
    """POST JSON -> (status, body). Network failure -> (0, {})."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "Loopz-Kodi/%s" % version()},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    except (urllib.error.URLError, OSError, ValueError) as e:
        log("network: %s" % e)
        return 0, {}
    try:
        body = json.loads(raw or "{}")
    except ValueError:
        body = {}
    return status, body if isinstance(body, dict) else {}


# ---------------------------------------------------------------- linking

_pairing = threading.Lock()


def pair_from_settings():
    code = "".join(ch for ch in addon().getSetting("code") if ch.isdigit())
    if not code:
        return
    if not _pairing.acquire(blocking=False):
        return
    try:
        # the code is used once: clear it before anything else
        addon().setSetting("code", "")
        if len(code) != 6:
            notify(S_BAD_CODE, error=True)
            return
        device = xbmc.getInfoLabel("System.FriendlyName") or "Kodi"
        status, body = post(PAIR_URL, {"code": code, "device": device})
        url = body.get("webhook_url") if status == 200 and body.get("ok") else None
        if isinstance(url, str) and url.startswith("https://"):
            write_link(url)
            notify(S_LINKED)
        elif status == 0:
            notify(S_OFFLINE, error=True)
        elif status == 429:
            notify(S_BUSY, error=True)
        else:
            notify(S_BAD_CODE, error=True)
        show_status()
    finally:
        _pairing.release()


# ---------------------------------------------------------------- what is playing

def rpc(method, params):
    req = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    try:
        res = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
    except ValueError:
        return {}
    out = res.get("result") if isinstance(res, dict) else None
    return out if isinstance(out, dict) else {}


def ids_of(uniqueid):
    """Kodi "uniqueid" {"tmdb": "1396", "imdb": "tt0903747", "tvdb": "81189"} -> what Loopz reads."""
    out = {}
    if not isinstance(uniqueid, dict):
        return out
    for key in ("tmdb", "tvdb"):
        v = str(uniqueid.get(key) or "").strip()
        if v.isdigit() and int(v) > 0:
            out[key] = int(v)
    imdb = str(uniqueid.get("imdb") or "").strip()
    if imdb.startswith("tt") and imdb[2:].isdigit():
        out["imdb"] = imdb
    return out


def tag_ids(tag):
    """Items from streaming add-ons are not in the library: read what they set on the tag."""
    raw = {}
    for key in ("tmdb", "imdb", "tvdb"):
        try:
            raw[key] = tag.getUniqueID(key)
        except (AttributeError, RuntimeError):
            pass
    if not raw.get("imdb"):
        try:
            raw["imdb"] = tag.getIMDBNumber()
        except (AttributeError, RuntimeError):
            pass
    return ids_of(raw)


# ---------------------------------------------------------------- items known only by their name (IPTV and the like)
#
# An IPTV add-on plays "AR - Breaking Bad S01E02" with no library entry and no ids. Loopz reads the season and
# episode (or the film's year) from the name and asks the member on Home whether they watched it: a name can be
# matched to the wrong title, so it is never marked without that answer (the server's rule for byName).
# The stream's address is never sent or kept: an IPTV address carries the account's user name and password.

QUALITY = re.compile(
    r"\b(2160p|1080p|720p|576p|480p|4k|uhd|fhd|hd|sd|hevc|x26[45]|h\.?26[45]|web-?dl|webrip|bluray|brrip|hdrip|dvdrip|"
    r"multi|dubbed|subbed|vostfr|remux|10bit|hdr10?|dv|atmos)\b",
    re.I,
)
# a provider's language tag in front: "AR - ", "|EN| ", "[FR] ", "AR/EN: " (capitals only, so "It - Chapter Two" stays)
PREFIX = re.compile(r"^\s*[\[|(]?\s*[A-Z]{2,3}(?:\s*/\s*[A-Z]{2,3})?\s*[\]|)]?\s*[:|\-]+\s*|^\s*[\[|(]\s*[A-Z]{2,3}\s*[\]|)]\s*")
EPISODE = (
    re.compile(r"^(?P<t>.*?)[\s|:\-]*\bS(?P<s>\d{1,2})\s*[\-. ]?\s*E(?P<e>\d{1,4})\b", re.I),
    re.compile(r"^(?P<t>.*?)[\s|:\-]+(?P<s>\d{1,2})x(?P<e>\d{1,3})\b", re.I),
    re.compile(r"^(?P<t>.*?)[\s|:\-]*\bSeason\s*(?P<s>\d{1,2})\s*[,.\- ]*\s*Ep(?:isode)?\s*(?P<e>\d{1,4})\b", re.I),
    re.compile(r"^(?P<t>.*?)[\s|:\-]*\u0627\u0644\u0645\u0648\u0633\u0645\s*(?P<s>\d{1,2})\s*[,.\-\u060c ]*\s*\u0627\u0644\u062d\u0644\u0642\u0629\s*(?P<e>\d{1,4})"),
)
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def clean(name):
    s = unquote(str(name or ""))
    s = re.sub(r"[._]+", " ", s)
    s = PREFIX.sub("", s, count=1)
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = QUALITY.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip(" -|:,")
    # what the cut left open at the edges ("The Kid (" before its year); a whole "(US)" stays
    while s[-1:] in ("(", "["):
        s = s[:-1].strip(" -|:,")
    while s[:1] in (")", "]"):
        s = s[1:].strip(" -|:,")
    return s


def parse_name(raw):
    """"AR - Breaking Bad S01E02" -> the episode; "The Kid (1921) 1080p" -> the film. None when the name says neither."""
    s = clean(raw)
    if len(s) < 2:
        return None
    for rx in EPISODE:
        m = rx.search(s)
        if m:
            title, season, episode = clean(m.group("t")), int(m.group("s")), int(m.group("e"))
            if len(title) >= 2 and episode >= 1:
                return {"type": "episode", "title": title[:200], "season": season, "episode": episode, "ids": {}}
            return None
    # the last year in the name that is not in the future: "Blade Runner 2049 (2017)" is 2017
    latest = time.gmtime().tm_year + 1
    for m in reversed(list(YEAR.finditer(s))):
        year, title = int(m.group(1)), clean(s[: m.start()])
        if year <= latest and len(title) >= 2:
            return {"type": "movie", "title": title[:200], "year": year, "ids": {}}
    return None


def file_name(tag):
    """The file's own name, never its path or query: those carry the IPTV account. A bare number names nothing."""
    try:
        path = tag.getFilenameAndPath() or ""
    except (AttributeError, RuntimeError):
        path = ""
    base = unquote(path.split("?", 1)[0].split("|", 1)[0].rstrip("/").rsplit("/", 1)[-1])
    base = os.path.splitext(base)[0]
    return "" if not base or base.isdigit() else base


def by_name(tag, tagged):
    """What the names on screen say: the tag's episode numbers first, then each name in turn."""
    if tagged and tagged.get("type") == "episode":
        title = clean(tagged.get("title"))
        if len(title) >= 2:
            return dict(tagged, title=title[:200])
    names = []
    for get in (tag.getTitle, lambda: xbmc.getInfoLabel("Player.Title"), lambda: xbmc.getInfoLabel("VideoPlayer.Title"), lambda: file_name(tag)):
        try:
            name = get()
        except (AttributeError, RuntimeError):
            name = ""
        if name and name not in names:
            names.append(name)
    for name in names:
        item = parse_name(name)
        if item:
            return item
    # the tag said "movie" but the name has no year: its cleaned name is still worth a question
    if tagged and tagged.get("type") == "movie":
        title = clean(tagged.get("title"))
        if len(title) >= 2:
            return dict(tagged, title=title[:200])
    return None


def describe(tag):
    """The finished item as Loopz reads it, or None (radio, a live channel, a name that says nothing)."""
    if xbmc.getCondVisibility("Pvr.IsPlayingRadio"):
        return None
    if xbmc.getCondVisibility("Pvr.IsPlayingTv"):
        # IPTV Simple Client lists a provider's films and episodes as channels: the entry's own name tells them
        # apart ("Breaking Bad S01E02"); a live channel ("MBC 1 HD") says neither, and the programme guide's title
        # is never read — it names what airs, not what the member chose
        return parse_name(xbmc.getInfoLabel("VideoPlayer.ChannelName"))
    tagged = describe_tagged(tag)
    if tagged and tagged.get("ids"):
        return tagged
    return by_name(tag, tagged)


def describe_tagged(tag):
    """The item as the library or the add-on's tag describes it, or None for what is not an episode or a movie."""
    kind = tag.getMediaType()
    dbid = tag.getDbId()
    if kind == "movie":
        item = {"type": "movie", "title": tag.getTitle(), "year": tag.getYear() or None, "ids": tag_ids(tag)}
        if dbid and dbid > 0:
            d = rpc("VideoLibrary.GetMovieDetails", {"movieid": dbid, "properties": ["uniqueid", "year", "title"]})
            d = d.get("moviedetails") or {}
            item["ids"] = ids_of(d.get("uniqueid")) or item["ids"]
            item["title"] = d.get("title") or item["title"]
            item["year"] = d.get("year") or item["year"]
        return item if item["title"] or item["ids"] else None
    if kind != "episode":
        return None
    item = {
        "type": "episode",
        "title": tag.getTVShowTitle(),
        "season": tag.getSeason(),
        "episode": tag.getEpisode(),
        "ids": tag_ids(tag),
    }
    if dbid and dbid > 0:
        d = rpc(
            "VideoLibrary.GetEpisodeDetails",
            {"episodeid": dbid, "properties": ["tvshowid", "season", "episode", "showtitle", "uniqueid"]},
        )
        d = d.get("episodedetails") or {}
        item["ids"] = ids_of(d.get("uniqueid")) or item["ids"]
        item["title"] = d.get("showtitle") or item["title"]
        if isinstance(d.get("season"), int):
            item["season"] = d["season"]
        if isinstance(d.get("episode"), int):
            item["episode"] = d["episode"]
        show_id = d.get("tvshowid")
        if isinstance(show_id, int) and show_id > 0:
            s = rpc("VideoLibrary.GetTVShowDetails", {"tvshowid": show_id, "properties": ["uniqueid"]})
            show = ids_of((s.get("tvshowdetails") or {}).get("uniqueid"))
            if show:
                item["show"] = show
    if not isinstance(item["season"], int) or item["season"] < 0:
        return None
    if not isinstance(item["episode"], int) or item["episode"] < 1:
        return None
    return item


def send(item):
    url = read_link()
    if not url:
        return
    payload = dict(item, server="kodi", event="finished")
    for attempt in range(2):
        status, _ = post(url, payload)
        if status:
            return
        if attempt == 0:
            xbmc.Monitor().waitForAbort(30)
    log("could not reach Loopz")


def has_ids(item):
    """A position is kept without a question, so only what an id names is sent: a name alone may be another title."""
    return bool(item and (item.get("ids") or item.get("show")))


def send_position(item, pos, total, timeout=15):
    """Where the member stopped, in seconds. Sent once: a newer stop replaces it anyway."""
    url = read_link()
    if not url:
        return
    post(url, dict(item, server="kodi", event="position", pos=int(pos), len=int(total)), timeout=timeout)


def clock(seconds):
    s = max(0, int(seconds))
    h, m = s // 3600, (s % 3600) // 60
    return "%d:%02d:%02d" % (h, m, s % 60) if h else "%d:%02d" % (m, s % 60)


def kodi_resume(tag):
    """Where Kodi's own library says this item was left, in seconds (0: nowhere, or not a library item)."""
    try:
        kind, dbid = tag.getMediaType(), tag.getDbId()
    except (AttributeError, RuntimeError):
        return 0.0
    if not dbid or dbid <= 0:
        return 0.0
    if kind == "movie":
        d = rpc("VideoLibrary.GetMovieDetails", {"movieid": dbid, "properties": ["resume"]}).get("moviedetails") or {}
    elif kind == "episode":
        d = rpc("VideoLibrary.GetEpisodeDetails", {"episodeid": dbid, "properties": ["resume"]}).get("episodedetails") or {}
    else:
        return 0.0
    resume = d.get("resume")
    try:
        return float(resume.get("position") or 0) if isinstance(resume, dict) else 0.0
    except (TypeError, ValueError):
        return 0.0


def ask_resume(player, item, known):
    """Ask Loopz where the member stopped this title; offer to resume when Loopz knows a point Kodi does not."""
    url = read_link()
    if not url or addon().getSetting("resume") == "false":
        return
    status, body = post(url, dict(item, server="kodi", event="resume"), timeout=RESUME_WAIT)
    resume = body.get("resume") if status == 200 else None
    if not isinstance(resume, dict):
        return
    try:
        seconds = float(resume.get("seconds") or 0)
    except (TypeError, ValueError):
        return
    source = str(resume.get("source") or "")[:24] or "Loopz"
    try:
        # the title may have changed or stopped while the answer was on its way
        if player.item is not item or not player.isPlayingVideo():
            return
        now, total = player.getTime(), player.getTotalTime()
    except RuntimeError:
        return
    if seconds < MIN_POSITION or total < MIN_LENGTH or seconds / total >= FINISHED_AT:
        return
    # only forward: Kodi already knows this point or a later one (it offered it itself), or playback is already
    # there or past it — a point behind is never offered, it may be older than what Kodi has
    if seconds - known <= RESUME_GAP or seconds - now <= RESUME_GAP:
        return
    if not xbmcgui.Dialog().yesno("Loopz", tr(S_RESUME) % (clock(seconds), source), autoclose=15000):
        return
    try:
        if player.item is item and player.isPlayingVideo():
            player.seekTime(seconds)
    except RuntimeError as e:
        log("seek: %s" % e)


class Player(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.item = None
        self.pos = 0.0
        self.total = 0.0
        self.told = -1.0  # the position Loopz was last told for this item
        self.beat = 0.0  # when Loopz was last told, on the monotonic clock
        self.sending = None  # the last position send, so closing Kodi can wait for it

    def onAVStarted(self):
        self.finish()  # a playlist moving on: the previous item ended here
        if not self.isPlayingVideo() or not read_link():
            return
        known = 0.0
        try:
            tag = self.getVideoInfoTag()
            self.item = describe(tag)
            if has_ids(self.item):
                known = kodi_resume(tag)
        except RuntimeError as e:
            log("describe: %s" % e)
            self.item = None
        self.pos, self.total, self.told = 0.0, 0.0, -1.0
        self.beat = time.monotonic()
        if has_ids(self.item):
            # in the background: the answer may take seconds, and playback must not wait for it
            threading.Thread(target=ask_resume, args=(self, self.item, known), daemon=True).start()

    def worth_telling(self, item, pos, total):
        """A position worth keeping, and not the point Loopz already has."""
        if not has_ids(item) or total < MIN_LENGTH or pos < MIN_POSITION or pos / total >= FINISHED_AT:
            return False
        return abs(pos - self.told) >= 5

    def tell(self, item, pos, total):
        """Tell Loopz where playback stands, when it is worth keeping and not the point it already has."""
        self.beat = time.monotonic()
        if not self.worth_telling(item, pos, total):
            return
        self.told = pos
        self.sending = threading.Thread(target=send_position, args=(item, pos, total), daemon=True)
        self.sending.start()

    def last_word(self):
        """Kodi is closing: give the position a moment to leave, and no longer.

        A daemon thread dies with Kodi, so the send is waited for here. Kodi may have stopped playback first
        (the stop already started a send: wait for that one), or not (start one now). The wait is on the thread,
        not on the network call: a dead network or a stuck name lookup cannot hold Kodi's shutdown.
        """
        item, pos, total = self.item, self.pos, self.total
        self.item = None
        if item is not None and self.worth_telling(item, pos, total):
            self.told = pos
            self.sending = threading.Thread(target=send_position, args=(item, pos, total, LAST_WORD_WAIT), daemon=True)
            self.sending.start()
        t = self.sending
        if t is not None and t.is_alive():
            t.join(LAST_WORD_WAIT)

    def tick(self):
        if self.item is None:
            return
        try:
            if self.isPlayingVideo():
                self.pos, self.total = self.getTime(), self.getTotalTime()
        except RuntimeError:
            return
        # past 90% counts now, while it still plays: Back only hides the video, and quitting Kodi may not
        # leave time to send — finish() clears the item, so it is sent once
        if self.total >= MIN_LENGTH and self.pos / self.total >= FINISHED_AT:
            self.finish()
        elif time.monotonic() - self.beat >= HEARTBEAT and (self.total < MIN_LENGTH or self.pos / self.total < FINISHED_AT - 0.02):
            # the heartbeat: paused playback does not move, so tell() sends nothing new for it. Not in the last
            # stretch before 90%: "finished" follows within seconds and a position arriving after it would stay
            self.tell(self.item, self.pos, self.total)

    def finish(self):
        item, pos, total = self.item, self.pos, self.total
        self.item = None
        # the last position seen decides, ended or stopped: 90% and a real length
        if item is None or total < MIN_LENGTH:
            return
        if pos / total < FINISHED_AT:
            # stopped before the end: Loopz keeps where, for "continue where you stopped"
            self.tell(item, pos, total)
            return
        threading.Thread(target=send, args=(item,), daemon=True).start()

    def onPlayBackPaused(self):
        # a pause is often the last thing before the TV is switched off: the position goes now
        if self.item is None:
            return
        try:
            if self.isPlayingVideo():
                self.pos, self.total = self.getTime(), self.getTotalTime()
        except RuntimeError:
            return
        self.tell(self.item, self.pos, self.total)

    def onPlayBackEnded(self):
        self.finish()

    def onPlayBackStopped(self):
        self.finish()

    def onPlayBackError(self):
        self.item = None


class Monitor(xbmc.Monitor):
    def onSettingsChanged(self):
        threading.Thread(target=pair_from_settings, daemon=True).start()


def main():
    monitor = Monitor()
    player = Player()
    show_status()
    pair_from_settings()  # a code typed while Kodi was closing
    while not monitor.abortRequested():
        if monitor.waitForAbort(1):
            break
        player.tick()
    player.last_word()
