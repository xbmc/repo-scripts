# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)
"""Skip intros and recaps an add-on marked in its upnext_data.

An add-on sends ``skip_segments``, a list of ``{"kind", "start", "end"}`` in
seconds of the playing file. While playback is inside an intro or recap, a
Skip button appears; pressing it jumps to the segment's end. A kind may occur
more than once: each range is skipped on its own, never the gap between.
With automatic skipping, a note can come first: Back cancels the skip, and the
same button then offers to always play the intro of that show.
Credits are left to the Up Next popup, which ``notification_offset`` times.
"""

from xbmcgui import WindowXMLDialog
import keptintros
from utils import addon_path, binge_mode, get_int, get_setting_bool, is_armv7, localize, log as ulog

SKIPPABLE = ('intro', 'recap')
LABELS = {'intro': 30052, 'recap': 30053}
NOTE_LABELS = {'intro': 30062, 'recap': 30063}
KEEP_LABEL = 30064
AUTO_SKIP_SETTINGS = {'intro': 'autoSkipIntro', 'recap': 'autoSkipRecap'}
# No button for the last second of a range: the skip would land where playback already is.
END_MARGIN = 1.0
# Seconds of playback that the note stays before the skip, and the offer to always play the intro after it
NOTE_TIME = 3
OFFER_TIME = 6
ACTION_NAV_BACK = 92
ACTION_PREVIOUS_MENU = 10
BUTTON = 3010


def log(msg, level=2):
    ulog(msg, name='Skip', level=level)


def parse_segments(data):
    """Valid, skippable segments from upnext_data, as sorted (kind, start, end)."""
    segments = []
    for segment in (data or {}).get('skip_segments') or []:
        try:
            # Both bounds must be given: a range with no start must not
            # become one from zero and skip the opening of the episode.
            kind = segment['kind']
            start, end = float(segment['start']), float(segment['end'])
        except (KeyError, TypeError, ValueError):
            continue
        if kind in SKIPPABLE and 0 <= start < end:
            segments.append((kind, start, end))
    return sorted(segments, key=lambda segment: segment[1])


def active_segment(segments, play_time):
    for segment in segments:
        if segment[1] <= play_time < segment[2] - END_MARGIN:
            return segment
    return None


def playing_episode(data):
    """The add-on's own details of the playing episode, as (show title, season, episode)"""
    episode = (data or {}).get('current_episode')
    episode = episode if isinstance(episode, dict) else {}
    show = episode.get('showtitle')
    return show.strip() if isinstance(show, str) else '', get_int(episode, 'season'), get_int(episode, 'episode')


def skips_by_itself(kind, data):
    """Return whether an intro or recap is skipped without the viewer choosing to"""
    binge = binge_mode()
    if not (binge or get_setting_bool(AUTO_SKIP_SETTINGS[kind], default=False)):
        return False
    if kind != 'intro':
        return True
    show, season, episode = playing_episode(data)
    if keptintros.keeps(show):  # chosen for this one show, so also in binge mode
        return False
    is_first = episode == 1 and season != 0 and season != -1  # not a special, nor without a season
    return binge or not is_first or not get_setting_bool('playFirstIntro', default=False)


class SkipButton(WindowXMLDialog):
    """A small, non-modal button over the video."""

    def __init__(self, *args, **kwargs):
        self.on_skip = kwargs.pop('on_skip', None)
        self.label = kwargs.pop('label', '')
        self.dismissed = False
        if is_armv7():
            WindowXMLDialog.__init__(self)
        else:
            WindowXMLDialog.__init__(self, *args, **kwargs)

    def onInit(self):  # pylint: disable=invalid-name
        self.setProperty('label', self.label)

    def onClick(self, controlId):  # pylint: disable=invalid-name
        if controlId == BUTTON:
            if self.on_skip:
                self.on_skip()
            self.close()

    def onAction(self, action):  # pylint: disable=invalid-name
        if action.getId() in (ACTION_NAV_BACK, ACTION_PREVIOUS_MENU):
            self.dismissed = True
            self.close()


def make_button(label, on_skip):
    return SkipButton('script-upnext-skip.xml', addon_path(), 'default', '1080i', label=label, on_skip=on_skip)


class Skipper:
    """Called once a second by the monitor with the playing position."""

    def __init__(self, player, button_factory=make_button):
        self.player = player
        self.button_factory = button_factory
        self.button = None
        self.current = None
        self.handled = set()  # segments skipped or dismissed during this playback
        self.note_ends = self.offer_ends = None  # the playing time until which the button is one of these

    def reset(self):
        self.hide()
        self.current = None
        self.handled = set()

    def hide(self):
        self.note_ends = self.offer_ends = None
        if self.button is not None:
            self.button.close()
            self.button = None

    def skip(self, segment):
        self.handled.add(segment)
        try:
            now = self.player.getTime()
        except RuntimeError:
            now = None
        if now is not None and now >= segment[2] - END_MARGIN:
            # The range has passed (a button left open while the Up Next
            # popup held the monitor): skipping now would jump backwards.
            log('Not skipping %s: playback is already past %.0f s' % (segment[0], segment[2]))
            return
        log('Skipping %s from %.0f to %.0f s' % segment)
        self.player.seekTime(segment[2])

    def show(self, label, on_press):
        self.button = self.button_factory(localize(label), on_press)
        self.button.show()

    def offer_to_keep(self, show, play_time):
        """After Back on the note, offer to always play the intro of this show"""
        self.show(KEEP_LABEL, lambda: keptintros.add(show))
        self.offer_ends = play_time + OFFER_TIME

    def update(self, data, play_time):
        has_button = get_setting_bool('enableSkipSegments', default=True)
        if not (binge_mode() or has_button):
            self.hide()
            return
        segment = active_segment(parse_segments(data), play_time)
        if segment != self.current:
            self.hide()
            self.current = segment
        if segment is None:
            return
        if self.button is not None and self.button.dismissed:
            show = playing_episode(data)[0] if self.note_ends is not None and segment[0] == 'intro' else None
            self.handled.add(segment)
            self.hide()
            if show:
                self.offer_to_keep(show, play_time)
            return
        if segment in self.handled:
            if self.offer_ends is not None and play_time >= self.offer_ends:
                self.hide()
            return
        if self.note_ends is not None:
            if play_time >= self.note_ends:
                self.hide()
                self.skip(segment)
            return
        if skips_by_itself(segment[0], data):
            has_note = get_setting_bool('noteBeforeSkip', default=False) and not binge_mode()
            if not has_note or play_time + NOTE_TIME >= segment[2] - END_MARGIN:
                self.skip(segment)
                return
            self.hide()
            self.show(NOTE_LABELS[segment[0]], lambda: self.skip(segment))
            self.note_ends = play_time + NOTE_TIME
        elif self.button is None and has_button:
            self.show(LABELS[segment[0]], lambda: self.skip(segment))
