"""Wait for me: a show goes on to its next episode only after the viewer has watched it.

Settings > Channels > Wait for me: None (every show goes on as it airs), Shows on my list
(wait_for_me.json, Channel manager > Shows that wait for me) or All shows.

A waiting show keeps its slots.  Every airing is planned as the episode after the last one
watched on CableBox: planning never moves its bookmark (scheduler._bm_set), only an airing the
viewer had on screen for more than the chosen share of the programme does (tv.wait_tick).  The
bookmark is the show's shared one (series.json) on every channel and in every pinned slot, so
watching it anywhere counts everywhere.  A block planned for a waiting show says so ("w": the
series, "wa": the bookmark it was planned after); when the bookmark moves, airings already
planned after the old one are planned again (scheduler.follow_waiting).

Only time watched on CableBox counts: Kodi's play counts and resume points are neither read
nor changed.  Marathons, holidays and specials the viewer set up air as planned and don't count;
a waiting show has no summer reruns."""
import hashlib
import os
import time

from .kodiutil import PROFILE, load_json, save_json

NONE, LISTED, ALL = 0, 1, 2          # setting wait_mode
SHARES = (0.5, 0.9)                  # setting wait_share: Half, Most
FILE = os.path.join(PROFILE, "wait_for_me.json")     # in the profile, like never_air.json: an upgrade keeps it
_LIST = [0.0, None, (), frozenset()]                 # [looked at, the file's mtime, titles, in lower case]


def _read():
    now = time.time()
    if abs(now - _LIST[0]) > 2:              # asked for every series of a pool: the file is looked at every 2 s
        _LIST[0] = now
        try:
            stamp = os.path.getmtime(FILE)
        except OSError:
            stamp = 0
        if stamp != _LIST[1]:
            data = load_json(FILE, {}) if stamp else {}
            got = data.get("titles") if isinstance(data, dict) else None
            _LIST[1], _LIST[2] = stamp, tuple(t for t in (got or []) if isinstance(t, str))
            _LIST[3] = frozenset(t.lower() for t in _LIST[2])
    return _LIST


def titles():
    """The titles on the list, as saved (kept while the setting is None or All shows)."""
    return list(_read()[2])


def save(names):
    from .library import natural_key
    save_json(FILE, {"titles": sorted(set(names), key=natural_key)})
    _LIST[0], _LIST[1] = 0.0, None


def mode(cfg):
    return int((cfg or {}).get("wait") or 0)


def active(cfg):
    m = mode(cfg)
    return m == ALL or (m == LISTED and bool(_read()[2]))


def fingerprint(cfg):
    """What plans depend on ('' when no show waits: hashes stay as they are without it)."""
    if not active(cfg):
        return ""
    names = "*" if mode(cfg) == ALL else "\n".join(sorted(_read()[3]))
    return "w" + hashlib.md5(names.encode("utf-8")).hexdigest()[:6]


def series(key):
    """The show's shared bookmark key behind a run's own: 'rule:<id>|tv:Title' -> 'tv:Title'."""
    return key.split("|", 1)[1] if key.startswith("rule:") and "|" in key else key


def waits(key, cfg):
    """Does the show behind this bookmark key wait for the viewer?  TV shows (with All shows
    also a folder's shows); never a special's own run ('event:') or a rerun's bookmark."""
    m = mode(cfg)
    if m == NONE or not key:
        return False
    key = series(key)
    if m == ALL:
        return key.startswith(("tv:", "dir:")) and not key.endswith(":rerun")
    return key.startswith("tv:") and key[3:].lower() in _read()[3]


def share(i):
    return SHARES[i] if 0 <= i < len(SHARES) else SHARES[0]


class Airings(object):
    """The seconds of each airing the viewer had on screen.  An airing is one programme in
    one slot of one channel; leaving and coming back adds up.  Seconds are read off the
    picture's own position, so a pause, a stall or a break adds nothing."""
    GAP = 30.0                   # two looks further apart than this are two stretches

    def __init__(self, share_, kept=None, now=0):
        self.share = share_
        self.items = {}          # (channel id, block start, file) -> airing
        self.last = None         # (key, position, when): the last look, None: not on screen
        for a in kept or ():     # the TV was off for a moment during an airing
            try:
                if a["end"] > now:
                    self.items[(a["ch"], a["s"], a["p"])] = dict(a)
            except (KeyError, TypeError):
                pass

    def off(self):
        """The programme isn't on screen (a break, another channel)."""
        self.last = None

    def see(self, key, pos, now, make):
        """One look: the programme is on screen at `pos`.  make(): a new airing's details
        (its length "len", its end "end"...).  Returns the airing."""
        a = self.items.get(key)
        if a is None:
            a = self.items[key] = dict(make(), ch=key[0], s=key[1], p=key[2], secs=0.0, done=False)
        last, self.last = self.last, (key, pos, now)
        if last is not None and last[0] == key:
            dt, moved = now - last[2], pos - last[1]
            if 0 < dt <= self.GAP and 0 < moved <= dt * 1.25 + 0.5:
                a["secs"] += moved
        return a

    def part(self, a):
        """The share of the programme seen so far."""
        return min(1.0, a["secs"] / a["len"]) if a.get("len") else 0.0

    def watched(self, a):
        """More than the chosen share seen."""
        return self.part(a) > self.share

    def ended(self, now):
        """Airings over by now, taken off the books."""
        out = [k for k, a in self.items.items() if a["end"] <= now]
        return [self.items.pop(k) for k in out]
