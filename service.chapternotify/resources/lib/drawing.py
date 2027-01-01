# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""Draws a layout as controls inside Kodi's fullscreen video window.

Every window that an add-on opens is modal: Kodi sends it the keys of the
remote, and the video gets none. Controls added to the window that is already
there cannot have the focus, so every key keeps its own work.
"""
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import xbmc
import xbmcgui

from resources.lib import log
from resources.lib.look import Item, Layout, Margins

VIDEO_WINDOW = 12005
HOME_WINDOW = 10000
DRAWN_PROPERTY = "ChapterNotify.Drawn"

# How long after hide() the animation has ended and remove() can follow.
HIDE_SECONDS = 0.5

# The space that sizes in a look are in.
_WIDTH, _HEIGHT = 1920, 1080

# Kodi adds the controls and answers in one go with whatever it does next. If
# that is a reload of the skin, it has not deleted them yet at that moment.
# Also the time in which it has certainly drawn a frame.
_SETTLE_MS = 100

_SHADOW = "AA000000"
_SLIDE = 80
_ALIGNMENTS = {"left": 0, "right": 1, "center": 2}
_CENTER_Y = 4
# The numbers of Kodi.
_ASPECTS = {"stretch": 0, "crop": 1, "keep": 2}
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def box_origin(position: str, width: int, height: int, margins: Margins = Margins()) -> Tuple[int, int]:
    """The top left corner of the box."""
    vertical, _, side = position.partition("_")
    x = {"left": margins.left, "right": _WIDTH - margins.right - width}.get(side, (_WIDTH - width) // 2)
    return x, margins.top if vertical == "top" else _HEIGHT - margins.bottom - height


def clear_drawn() -> None:
    """Hide whatever an earlier run of the service left in the video window."""
    xbmcgui.Window(HOME_WINDOW).clearProperty(DRAWN_PROPERTY)


def _place_of(control: Any) -> Tuple[int, int, int, int]:
    return control.getX(), control.getY(), control.getWidth(), control.getHeight()


class ControlsGone(RuntimeError):
    """The skin was reloaded while the notification was being drawn."""


class Drawing:
    """One notification on screen. Shown, hidden and removed once."""

    def __init__(self, layout: Layout, position: str, texts: Dict[str, str], colors: Dict[str, str],
                 fonts: Dict[Tuple[int, bool], str], facts: Dict[str, bool], animation: str,
                 window: Optional[Any] = None, margins: Margins = Margins()) -> None:
        """`facts` says for each condition of an item whether it holds.

        `animation` is "fade", or the edge of the screen to slide from and back to.

        `window` is another window than that of the video, such as a dialog.
        """
        self._layout = layout
        self._origin = box_origin(position, layout.width, layout.height, margins)
        self._texts = texts
        self._colors = colors
        self._fonts = fonts
        self._facts = facts
        self._animation = animation
        self._in_video = window is None
        self._window = window if window is not None else xbmcgui.Window(VIDEO_WINDOW)
        self._scale = (self._window.getWidth() / _WIDTH, self._window.getHeight() / _HEIGHT)
        self._controls: List[Any] = []
        # Kodi keeps the controls of a service that crashed. Their id never
        # comes back, so they stay hidden. They are not removed, because by
        # then their numbers can belong to controls of another add-on.
        self._id = "id" + os.urandom(6).hex()
        condition = "String.IsEqual(Window(Home).Property(%s),%s)" % (DRAWN_PROPERTY, self._id)
        self._animations = self._make_animations(condition)
        self._condition = condition + " + Player.HasVideo" if self._in_video else condition

    def show(self) -> None:
        """Raises ControlsGone when a reload of the skin came in between."""
        scrolling: List[Tuple[Any, str]] = []
        controls: List[Any] = []
        for item in self._layout.items:
            if not all(self._holds(condition) for condition in item.conditions):
                continue
            if item.kind == "image":
                controls.append(self._image(item))
                continue
            text = self._fill(item)
            if item.shadow:
                # The controls that Kodi gives an add-on draw no shadow.
                controls.append(self._text(item, text, _SHADOW, 1, scrolling))
            controls.append(self._text(item, text, self._colors[item.color], 0, scrolling))
        try:
            for control in controls:
                control.setVisible(False)
            marker = self._add_marker() if self._in_video else None
            self._controls = self._controls + controls
            self._window.addControls(controls)
            if marker is not None:
                xbmc.sleep(_SETTLE_MS)
                self._alive(marker)
            for control, text in scrolling:
                control.addLabel(text)
            for control in controls:
                self._alive(control).setAnimations(self._animations)
                self._alive(control).setVisibleCondition(self._condition)
            # Long enough for a frame in which the condition is false. Kodi
            # would show the controls at once otherwise, and let them leave.
            xbmc.sleep(_SETTLE_MS)
            for control in controls:
                self._alive(control).setVisible(True)
            # Each setter can take a frame. Kodi looks at the property for all
            # controls in the same frame, so their animations start together.
            self._home().setProperty(DRAWN_PROPERTY, self._id)
        except Exception:
            self.remove()
            raise

    def _holds(self, condition: str) -> bool:
        if condition.startswith("no_"):
            return not self._facts[condition[3:]]
        return self._facts[condition]

    def _add_marker(self) -> Any:
        """An invisible control that is in the window before the others are made.

        A text keeps the font it was made with. After a reload Kodi has freed
        that font, but can still add the text to the new window, and drawing
        it would crash. The marker is then gone, while the texts are not.
        """
        marker = xbmcgui.ControlImage(0, 0, 1, 1, "")
        marker.setVisible(False)
        self._controls = [marker]
        self._window.addControls([marker])
        return marker

    def hide(self) -> None:
        """Let the controls go with their animation.

        Through the property only: after a reload of the skin the controls no
        longer exist in Kodi, and a setter on one would crash it.
        """
        home = self._home()
        if home.getProperty(DRAWN_PROPERTY) == self._id:
            home.clearProperty(DRAWN_PROPERTY)

    def remove(self) -> None:
        self.hide()
        controls, self._controls = self._controls, []
        ours, gone = [], None
        for control in controls:
            try:
                ours.append(self._alive(control))
            except ControlsGone as error:
                gone = error
        if gone:
            log.debug("Controls were already gone", event="drawing.gone", error=str(gone))
        try:
            if ours:
                self._window.removeControls(ours)
        except RuntimeError as error:
            log.debug("Controls went while removing them", event="drawing.gone", error=str(error))

    def _alive(self, control: Any) -> Any:
        """Give the control back if Kodi still has it.

        addControls waits for Kodi's own thread. When that is reloading the
        skin, the controls are gone before the call returns, and a setter
        would crash Kodi. Removing one that is gone would too, when another
        add-on has a control with the same number by then, so the place is
        compared as well.

        A setter waits until Kodi lets add-ons in between two frames, and a
        reload can run before that. getControl does not wait for it, so a call
        that does goes first: Kodi then stays open for a few milliseconds,
        which is enough for the check and the setter.

        Only a new Window object asks Kodi: the one that added the controls
        answers from its own list.
        """
        if self._in_video:
            xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)")
            # Kept in a variable: Kodi frees what getControl gives together
            # with the Window object, and using it after that crashes.
            window = xbmcgui.Window(VIDEO_WINDOW)
            try:
                found = window.getControl(control.getId())
            except RuntimeError as error:
                raise ControlsGone(str(error)) from error
            if _place_of(found) != _place_of(control):
                raise ControlsGone("Control %d is not ours" % control.getId())
        return control

    @staticmethod
    def _home():
        return xbmcgui.Window(HOME_WINDOW)

    def _place(self, item: Item, offset: int = 0) -> Tuple[int, int, int, int]:
        across, down = self._scale
        return (round((self._origin[0] + item.x + offset) * across),
                round((self._origin[1] + item.y + offset) * down),
                max(1, round(item.w * across)), max(1, round(item.h * down)))

    def _image(self, item: Item):
        aspect = _ASPECTS[item.aspect]
        if not item.color:
            return xbmcgui.ControlImage(*self._place(item), item.file, aspectRatio=aspect)
        return xbmcgui.ControlImage(*self._place(item), item.file, aspectRatio=aspect, colorDiffuse=self._colors[item.color])

    def _text(self, item: Item, text: str, color: str, offset: int, scrolling: List[Tuple[Any, str]]):
        place = self._place(item, offset)
        font = self._fonts[item.size, item.bold]
        if item.wrap:
            box = xbmcgui.ControlTextBox(*place, font=font, textColor=color)
            box.setText(text)
            return box
        alignment = _CENTER_Y | _ALIGNMENTS[item.align]
        if not item.scroll:
            return xbmcgui.ControlLabel(*place, text, font=font, textColor=color, alignment=alignment)
        control = xbmcgui.ControlFadeLabel(*place, font=font, textColor=color, _alignment=alignment)
        # It takes its text only once it is in the window.
        scrolling.append((control, text))
        return control

    def _fill(self, item: Item) -> str:
        text = _PLACEHOLDER.sub(lambda match: self._texts[match.group(1)], item.text)
        if item.upper:
            text = text.upper()
        # Kodi crashes on a lone surrogate.
        return text.encode("utf-8", "replace").decode("utf-8")

    def _way_out(self) -> Tuple[int, int]:
        """How far to slide. Sideways all of it leaves the screen: a wide box would appear halfway otherwise."""
        across, down = self._scale
        left, items = self._origin[0], self._layout.items
        if self._animation == "left":
            return -math.ceil((left + max((item.x + item.w for item in items), default=0)) * across), 0
        if self._animation == "right":
            return math.ceil((_WIDTH - left - min((item.x for item in items), default=0)) * across), 0
        return 0, round((-_SLIDE if self._animation == "top" else _SLIDE) * down)

    def _make_animations(self, condition: str) -> List[Tuple[str, str]]:
        if self._animation == "fade":
            coming = "effect=fade start=0 end=100 time=500"
            going = "effect=fade start=100 end=0 time=500"
        else:
            away = "%d,%d" % self._way_out()
            coming = "effect=slide start=%s end=0,0 time=400 tween=sine easing=out" % away
            going = "effect=slide start=0,0 end=%s time=400 tween=sine easing=in" % away
        # Not "Visible": Kodi plays that only for a control that it has
        # processed while hidden, which one that was just added has not been.
        return [("conditional", "%s reversible=false condition=%s" % (coming, condition)), ("Hidden", going)]
