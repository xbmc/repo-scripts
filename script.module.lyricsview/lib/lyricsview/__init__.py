"""Synced lyrics over Kodi's player, for any add-on.

Kodi shows lyrics only as plain text. This module adds the full-screen
lyrics view streaming apps have: the line being sung large and white,
filling in word by word when the lyrics have word timing, the rest dimmed;
it follows the song, and the viewer can scroll (keys, mouse wheel, touch)
and click or select a line to play from it.

    from lyricsview import parse_ttml, parse_lrc, show

    lines = parse_lrc(lrc_text)          # or parse_ttml(ttml_text)
    show(lines, loader=next_song_lines)  # blocks until the viewer closes it

Lines are dicts: {"start": seconds or None, "end": seconds or None,
"text": str, "words": [(start, end, text), ...]}. "words" may be empty;
start/end are None for unsynced lyrics (then the view is a plain,
scrollable sheet).

loader, if given, is called (with no arguments) when the playing item
changes while the view is open, and returns the new item's lines (or an
empty list). Without it the view shows "No lyrics" for the next item.

Kodi lists give every row the same height, so long lines are split into
one-line rows before they reach the list; the rows of the sung line are all
shown large.
"""

import re
import threading
import time
import xml.etree.ElementTree as ET

try:
    import xbmc
    import xbmcaddon
    import xbmcgui
    import xbmcvfs
except ImportError:      # parsing is usable (and tested) outside Kodi
    xbmc = xbmcaddon = xbmcgui = xbmcvfs = None

MODULE_ID = "script.module.lyricsview"
SKIN_FILE = "script-lyricsview.xml"


# -- reading lyrics ---------------------------------------------------------

def _seconds(value):
    """Clock values: "12.345", "1:02.345", "00:01:02.345", optionally with
    a trailing "s" (TTML)."""
    if not value:
        return None
    value = value.strip().rstrip("s")
    try:
        parts = [float(p) for p in value.split(":")]
    except ValueError:
        return None
    total = 0.0
    for part in parts:
        total = total * 60 + part
    return total


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_ttml(ttml):
    """Lines from TTML: each <p begin end> a line; timed <span>s inside it
    give word timing (as in Apple Music's "syllable" lyrics). Background
    vocals (<span ttm:role="x-bg">) overlap the lead line and are left out."""
    root = ET.fromstring(ttml)
    lines = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        for parent in list(p.iter()):
            for child in list(parent):
                if any(k.endswith("role") and "bg" in (v or "") for k, v in child.attrib.items()):
                    # Its tail (text after it) goes to the element before
                    # it, or to the parent's text when it came first.
                    tail = child.tail
                    at = list(parent).index(child)
                    parent.remove(child)
                    if tail:
                        if at:
                            parent[at - 1].tail = (parent[at - 1].tail or "") + tail
                        else:
                            parent.text = (parent.text or "") + tail
        words = []
        for span in p.iter():
            if span is p or _local(span.tag) != "span" or span.get("begin") is None:
                continue
            text = "".join(span.itertext()) + (span.tail or "")
            words.append((_seconds(span.get("begin")), _seconds(span.get("end")), text))
        text = re.sub(r"\s+", " ", "".join(p.itertext())).strip()
        if text:
            lines.append({"start": _seconds(p.get("begin")), "end": _seconds(p.get("end")),
                          "text": text, "words": words})
    return lines


# [mm:ss.xx], and the [mm:ss:xx] some files use.
_LRC_TIME = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")
_LRC_WORD = re.compile(r"<(\d+):(\d+(?:[.:]\d+)?)>")
_LRC_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]", re.I | re.M)


def _lrc_seconds(m, s):
    return int(m) * 60 + float(s.replace(":", "."))


def parse_lrc(lrc):
    """Lines from LRC: "[mm:ss.xx]text", several timestamps on one line
    allowed, and "enhanced" word timing ("<mm:ss.xx>word"). Tag lines such
    as [ar:...] are skipped; text without timestamps is unsynced."""
    timed, plain = [], []
    # [offset:ms]: a positive offset shows the lyrics sooner.
    found = _LRC_OFFSET.search(lrc)
    shift = int(found.group(1)) / 1000.0 if found else 0.0
    for raw in lrc.splitlines():
        stamps = [max(0.0, _lrc_seconds(m, s) - shift) for m, s in _LRC_TIME.findall(raw)]
        body = _LRC_TIME.sub("", raw)
        if not stamps:
            if re.match(r"\s*\[[a-z]+:", raw, re.I):
                continue                 # [ar:], [ti:], [offset:] ...
            if raw.strip():
                plain.append({"start": None, "end": None, "text": raw.strip(), "words": []})
            continue
        words = []
        marks = list(_LRC_WORD.finditer(body))
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            words.append((max(0.0, _lrc_seconds(m.group(1), m.group(2)) - shift), None, body[m.end():end]))
        text = re.sub(r"\s+", " ", _LRC_WORD.sub("", body)).strip()
        if text:
            for t in stamps:
                timed.append({"start": t, "end": None, "text": text, "words": list(words)})
    if not timed:
        return plain
    timed.sort(key=lambda l: l["start"])
    for a, b in zip(timed, timed[1:]):
        a["end"] = b["start"]
    return timed


def to_lrc(lines):
    """(text for a song's info tag, plain text, synced?). Synced lines
    become LRC ("[mm:ss.xx]line"), the format Kodi's lyrics scripts read."""
    if not lines:
        return "", "", False
    plain = "\n".join(l["text"] for l in lines)
    if all(l["start"] is not None for l in lines):
        lrc = "\n".join("[%02d:%05.2f]%s" % (int(l["start"] // 60), l["start"] % 60, l["text"]) for l in lines)
        return lrc, plain, True
    return plain, plain, False


# -- laying lyrics out -------------------------------------------------------

# Sung words are white, like the line itself; words not yet sung are dimmed,
# so the word-by-word fill shows.
SUNG_COLOR = "FFFFFFFF"
REST_COLOR = "80FFFFFF"

# Characters of the large font (font37) that fit the 730-wide column: a
# 48-character line just fitted in Estuary; a little under, since letters
# vary in width.
# A line is one row (up to ROW_CHARS characters, what fits the normal lyric
# font, font27, in the 730-wide list) while it isn't being sung. The line
# being sung is drawn larger (font37), where only about 44 * 27 / 37 = 32
# characters fit, so that line alone is split at SUNG_ROW_CHARS (a 44
# character row was cut off once it became the sung line).
ROW_CHARS = 44
SUNG_ROW_CHARS = 32


def current_index(lines, now):
    idx = -1
    for i, line in enumerate(lines):
        if line["start"] is not None and line["start"] <= now:
            idx = i
        else:
            break
    return idx


def rows(lines, per_row=ROW_CHARS, sung=-1, sung_per_row=SUNG_ROW_CHARS):
    """Each line split into rows of at most per_row characters (greedy
    word wrap), the sung line (index sung) at sung_per_row: [{line, start,
    end}] with the line's index and the row's character span in its text."""
    out = []
    for i, line in enumerate(lines):
        text = line["text"]
        width = sung_per_row if i == sung else per_row
        a = 0
        while a < len(text):
            if len(text) - a <= width:
                b = len(text)
            else:
                cut = text.rfind(" ", a, a + width + 1)
                b = cut if cut > a else a + width
            out.append({"line": i, "start": a, "end": b})
            a = b + 1 if b < len(text) and text[b] == " " else b
    return out


def sung_chars(line, now):
    """How many characters of the line's text have been sung."""
    if not line["words"]:
        return 0
    sung = "".join(t for start, end, t in line["words"] if start is not None and now >= start)
    return len(re.sub(r"\s+", " ", sung).lstrip())


def row_karaoke(line, row, now):
    """One row of the sung line: the part already sung white, the rest
    dimmed."""
    text = line["text"][row["start"]:row["end"]]
    if not line["words"]:
        return text
    n = max(0, min(len(text), sung_chars(line, now) - row["start"]))
    return "[COLOR %s]%s[/COLOR][COLOR %s]%s[/COLOR]" % (SUNG_COLOR, text[:n], REST_COLOR, text[n:])


# -- the view ----------------------------------------------------------------

def _log(msg):
    if xbmc:
        xbmc.log("[%s] %s" % (MODULE_ID, msg), xbmc.LOGINFO)


def show(lines, loader=None, title=None, subtitle=None, follow=True, art=None, watch=None):
    """Open the lyrics view; returns when it is closed. title / subtitle
    (and art, a thumbnail) replace the player's own title, artist and
    artwork in the header.

    follow=False is for an item that isn't playing: a scrollable lyrics
    sheet that ignores the player (no following, no click to play) and
    stays open until Back; pass title/subtitle/art for its header.

    watch, a callable, replaces "the playing file changed" as the sign of
    a new item, for streams whose address never changes (live radio):
    when its value changes, loader is called; if loader returns
    (lines, title, subtitle, art) the header changes too."""
    if not follow:
        lines = [dict(l, start=None, end=None, words=[]) for l in lines or []]
    view = LyricsDialog(SKIN_FILE, xbmcvfs.translatePath(xbmcaddon.Addon(MODULE_ID).getAddonInfo("path")),
                        "default", "1080i", lines=lines, loader=loader, title=title, subtitle=subtitle,
                        follow=follow, art=art, watch=watch)
    view.doModal()
    del view


if xbmcgui is not None:
    # Back, previous menu and stop close; transport keys go to the player.
    CLOSE = (9, 10, 92)
    MOUSE_LEFT_CLICK = 100        # also what a tap on a touch screen sends
    PANEL_LEFT = 1080.0 / 1920    # where the lyrics panel starts, of the width
    PASS = {12: "PlayerControl(Play)", 14: "PlayerControl(Next)", 15: "PlayerControl(Previous)",
            13: "PlayerControl(Stop)", 77: "PlayerControl(Forward)", 78: "PlayerControl(Rewind)"}

    class LyricsDialog(xbmcgui.WindowXMLDialog):
        """The view: a fixedlist, so Kodi itself scrolls, follows keys, the
        mouse and touch, and animates. It follows the song unless the list
        was moved by hand in the last IDLE seconds."""

        IDLE = 3.0       # seconds after scrolling before following the song again
        LIST, STATUS = 100, 201

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.lines = kwargs.get("lines") or []
            self.loader = kwargs.get("loader")
            self.title = kwargs.get("title")
            self.subtitle = kwargs.get("subtitle")
            self.art = kwargs.get("art")
            self.follow = kwargs.get("follow", True)
            self.watch = kwargs.get("watch")
            self.player = xbmc.Player()
            self.running = True
            self.last_user = 0.0         # when the lyrics were last scrolled by hand
            self.selected = None         # the row the view last selected
            self.expect = None           # ...and is waiting for Kodi to apply
            s = xbmcaddon.Addon(MODULE_ID).getLocalizedString
            self.text = {"none": s(30000), "words": s(30001), "synced": s(30002), "plain": s(30003)}

        def onInit(self):
            self.list = self.getControl(self.LIST)
            self.status = self.getControl(self.STATUS)
            if self.title:
                self.setProperty("title", self.title)
            if self.subtitle:
                self.setProperty("subtitle", self.subtitle)
            if self.art:
                self.setProperty("art", self.art)
            self._fill(self.lines)
            self.setFocusId(self.LIST)
            if self.follow:
                threading.Thread(target=self._follow, daemon=True).start()

        def _fill(self, lines):
            self.lines = list(lines or [])
            self.synced = bool(self.lines) and all(l["start"] is not None for l in self.lines)
            self._layout(-1)
            words = any(l["words"] for l in self.lines)
            self.status.setLabel(self.text["words"] if words else self.text["synced"] if self.synced
                                 else self.text["plain"] if self.lines else "")
            self.shown = -1
            self.shown_text = {}
            self.selected = None
            self.last_user = 0.0          # a new item starts by following

        def _layout(self, sung):
            """(Re)build the list's rows, the sung line split to fit its
            larger font. Kodi's list can't insert rows, so it is refilled;
            a refill keeps the scroll position (CGUIBaseContainer::Reset
            leaves the offset), but its next move is a jump, not a scroll,
            so this is done only when the sung line's rows differ."""
            self.rows = rows(self.lines, sung=sung)
            self.first_row = {}
            items = []
            for n, row in enumerate(self.rows):
                self.first_row.setdefault(row["line"], n)
                item = xbmcgui.ListItem(self.lines[row["line"]]["text"][row["start"]:row["end"]])
                if row["line"] == sung:
                    item.setProperty("current", "1")
                items.append(item)
            self.list.reset()
            self.list.addItems(items or [xbmcgui.ListItem(self.text["none"])])

        def _needs_split(self, idx):
            return 0 <= idx < len(self.lines) and len(self.lines[idx]["text"]) > SUNG_ROW_CHARS

        def _load(self):
            """The loader's lines; a (lines, title, subtitle, art) tuple
            also updates the header."""
            got = self.loader() if self.loader else []
            if isinstance(got, tuple):
                got, title, subtitle, art = (list(got) + [None] * 4)[:4]
                for key, value in (("title", title), ("subtitle", subtitle), ("art", art)):
                    self.setProperty(key, value or "")
            return got

        def _line_rows(self, idx):
            return [n for n, r in enumerate(self.rows) if r["line"] == idx]

        def _follow(self):
            monitor = xbmc.Monitor()
            playing = None
            idle_since = None
            while self.running and not monitor.abortRequested():
                try:
                    if not self.player.isPlaying():
                        # Between two items (or a player hand-over) Kodi is
                        # briefly not playing; close only once it stays so.
                        idle_since = idle_since or time.time()
                        if time.time() - idle_since > 5:
                            break
                        monitor.waitForAbort(0.25)
                        continue
                    idle_since = None
                    now = self.player.getTime()
                    current = self.watch() if self.watch else self.player.getPlayingFile()
                except Exception:
                    break
                if playing is None:
                    playing = current
                elif current != playing:
                    playing = current
                    try:
                        self._fill(self._load())
                    except Exception as exc:
                        _log("Loading the next item's lyrics failed: %s" % exc)
                        self._fill([])
                if self.synced:
                    idx = max(0, current_index(self.lines, now))
                    if idx != self.shown and (self._needs_split(idx) or self._needs_split(self.shown)):
                        # The sung line's rows change: refill, then select
                        # again (by the line, as the row numbers moved).
                        was_line = self.rows[self.selected]["line"] if (
                            self.selected is not None and 0 <= self.selected < len(self.rows)) else idx
                        self._layout(idx)
                        self.shown = idx
                        self.shown_text = {}
                        self.selected = None
                        if time.time() - self.last_user <= self.IDLE:
                            # Scrolled by hand: stay on the line they were on.
                            self._select(self.first_row.get(was_line, 0))
                    elif idx != self.shown:
                        # The old line's rows back to plain text and small,
                        # the new line's rows large.
                        if 0 <= self.shown < len(self.lines):
                            for n in self._line_rows(self.shown):
                                r = self.rows[n]
                                item = self.list.getListItem(n)
                                item.setLabel(self.lines[self.shown]["text"][r["start"]:r["end"]])
                                item.setProperty("current", "")
                        for n in self._line_rows(idx):
                            self.list.getListItem(n).setProperty("current", "1")
                        self.shown = idx
                        self.shown_text = {}
                    self._watch_user()
                    target = self.first_row.get(idx, 0)
                    if time.time() - self.last_user > self.IDLE and target != self.selected:
                        self._select(target)
                    if self.lines[idx]["words"]:
                        for n in self._line_rows(idx):
                            text = row_karaoke(self.lines[idx], self.rows[n], now)
                            if self.shown_text.get(n) != text:
                                self.list.getListItem(n).setLabel(text)
                                self.shown_text[n] = text
                monitor.waitForAbort(0.1)
            self.running = False
            self.close()

        def _select(self, row):
            # selectItem is applied by Kodi's GUI thread, so the list reports
            # the old row for a moment; that isn't the viewer scrolling.
            self.expect = (self.list.getSelectedPosition(), time.time() + 1.0)
            self.list.selectItem(row)
            self.selected = row

        def _watch_user(self):
            """Notice the list moved by hand: keys, the wheel, touch or the
            mouse all change the selected row without the view."""
            pos = self.list.getSelectedPosition()
            if self.expect:
                old, until = self.expect
                if pos == old and pos != self.selected and time.time() < until:
                    return
                self.expect = None
            if self.selected is not None and pos != self.selected:
                self.last_user = time.time()
                self.selected = pos

        def _outside(self, action):
            """A click or tap left of the lyrics panel (which starts at 1080
            of the skin's 1920). Kodi itself closes a dialog only on a right
            click outside its controls (CGUIWindow::OnMouseEvent), which a
            touch screen can't make; mouse actions reach onAction with the
            screen position in getAmount1/2 (WindowXML::OnAction)."""
            try:
                width = xbmcgui.getScreenWidth()
            except Exception:
                return False
            return bool(width) and action.getAmount1() < width * PANEL_LEFT

        def onClick(self, control_id):
            """Click (or select) on a line plays from it."""
            if control_id != self.LIST or not self.synced or not self.rows:
                return
            pos = self.list.getSelectedPosition()
            if 0 <= pos < len(self.rows):
                start = self.lines[self.rows[pos]["line"]]["start"]
                if start is not None:
                    self.player.seekTime(max(0.0, start - 0.05))
                    self.last_user = 0.0

        def onAction(self, action):
            aid = action.getId()
            if aid in CLOSE or (aid == MOUSE_LEFT_CLICK and self._outside(action)):
                self.running = False
                self.close()
            elif aid in PASS:
                xbmc.executebuiltin(PASS[aid])
            elif aid in (3, 4, 5, 6, 104, 105):        # keys, page keys, wheel
                self.last_user = time.time()
