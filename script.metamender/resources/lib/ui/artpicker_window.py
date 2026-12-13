"""The Choose image picker: the slot's candidates on the left, grouped by
language under headings, a large preview of the selected one on the right,
and "Use this image" and Close below. Same family style as the Details
window it opens from.

The window only shows the view it is given and says which row was chosen;
fetching and writing happen in service/artchoice.py.

Logging: none (the service logs what it does).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, cast

import xbmcgui

from resources.lib.ui.artpicker_model import SITE_NAMES, PickerRow, PickerView
from resources.lib.ui.details_window import skip_heading
from resources.lib.ui.theme import publish_theme
from resources.lib.utils import get_addon, lang

_XML = "script-metamender-artpicker.xml"
ROW_LIST = 50
USE = 31
CLOSE = 33
# PickerChoice.on_click's answer for a click that ends the window.
CLOSE_WINDOW = -1

_ACTION_PREVIOUS_MENU = 10
_ACTION_NAV_BACK = 92
# Moves that can land the list on a heading, and the way each one went.
_UPWARD = frozenset({3, 5, 104})      # up, page up, wheel up

_USE_LABEL = 32793
_CLOSE_LABEL = 32589
_NOW_LABEL = 32815
_PICK_LABEL = 32796
# "{} · {}", joining the two markers on one line.
_SEPARATED = 32624


@dataclass
class PickerEntry:
    """One item of the list: a group heading (``row`` None) or a candidate."""

    label: str
    label2: str
    heading: bool
    row: Optional[PickerRow]


def picker_entries(view: PickerView) -> list[PickerEntry]:
    """Each group's heading, then its candidates: the site's name and its
    score."""
    entries: list[PickerEntry] = []
    for group in view.groups:
        entries.append(PickerEntry(group.label, "", True, None))
        for row in group.rows:
            entries.append(PickerEntry(
                SITE_NAMES.get(row.provider, row.provider), row.score, False, row))
    return entries


def first_row_position(entries: list[PickerEntry]) -> int:
    """Where the selection starts: the first candidate."""
    for pos, entry in enumerate(entries):
        if not entry.heading:
            return pos
    return 0


def entry_properties(entry: PickerEntry) -> dict[str, str]:
    """The list item's properties, which the row layout and the preview
    pane read from the selected item. The markers hold their own label, so
    an empty one hides its badge; ``MM.Markers`` is both on one line, for
    the places that have room for only one."""
    row = entry.row
    if row is None:
        return {"heading": "1", "MM.Preview": "", "MM.Lang": "", "MM.Source": "",
                "MM.Score": "", "MM.Size": "", "MM.Now": "", "MM.Pick": "",
                "MM.Markers": ""}
    now = lang(_NOW_LABEL) if row.now else ""
    pick = lang(_PICK_LABEL) if row.pick else ""
    return {
        "heading": "",
        "MM.Preview": row.url,
        "MM.Lang": row.lang_label,
        "MM.Source": SITE_NAMES.get(row.provider, row.provider),
        "MM.Score": row.score,
        "MM.Size": row.size,
        "MM.Now": now,
        "MM.Pick": pick,
        "MM.Markers": lang(_SEPARATED).format(now, pick) if now and pick else now or pick,
    }


def window_properties(view: PickerView) -> dict[str, str]:
    """The window properties that hold for the whole view. ``MM.Wide``
    switches the preview to a wide image on top with the details under it;
    ``MM.NoteLines`` makes room for every note, one line each."""
    return {
        "MM.Heading": view.heading,
        "MM.Sub": view.sub,
        "MM.Notes": "\n".join(view.notes),
        "MM.NoteLines": str(len(view.notes)) if view.notes else "",
        "MM.Wide": "true" if view.wide else "",
        "MM.Use": lang(_USE_LABEL),
        "MM.Close": lang(_CLOSE_LABEL),
    }


class PickerChoice:
    """What the window's clicks mean, kept out of the window class so it can
    be tested: ``chosen`` is the row "Use this image" took, None until then
    and after Close or Back."""

    def __init__(self, entries: list[PickerEntry]) -> None:
        self.entries = entries
        self.chosen: Optional[PickerRow] = None

    def _row(self, position: int) -> Optional[PickerRow]:
        if 0 <= position < len(self.entries):
            return self.entries[position].row
        return None

    def on_click(self, control_id: int, position: int) -> Optional[int]:
        """The control to move focus to, CLOSE_WINDOW, or None for nothing.
        A click on a candidate moves to "Use this image", which takes the
        candidate selected in the list."""
        if control_id == ROW_LIST:
            return USE if self._row(position) is not None else None
        if control_id == USE:
            row = self._row(position)
            if row is None:
                return None
            self.chosen = row
            return CLOSE_WINDOW
        if control_id == CLOSE:
            self.chosen = None
            return CLOSE_WINDOW
        return None

    def on_back(self) -> None:
        self.chosen = None


class ArtPickerWindow(xbmcgui.WindowXMLDialog):
    """The view's properties are set before doModal(), so the visibility
    conditions hold from the first frame."""

    choice: PickerChoice

    def onInit(self) -> None:
        control = self._list()
        control.reset()
        items = []
        for entry in self.choice.entries:
            item = xbmcgui.ListItem(entry.label, entry.label2)
            if entry.row is not None:
                item.setArt({"thumb": entry.row.tile})
            for key, value in entry_properties(entry).items():
                item.setProperty(key, value)
            items.append(item)
        control.addItems(items)
        control.selectItem(first_row_position(self.choice.entries))
        self.setFocusId(ROW_LIST)

    def _list(self) -> xbmcgui.ControlList:
        return cast(xbmcgui.ControlList, self.getControl(ROW_LIST))

    def onAction(self, action: Any) -> None:
        action_id = action.getId()
        if action_id in (_ACTION_PREVIOUS_MENU, _ACTION_NAV_BACK):
            self.choice.on_back()
            self.close()
            return
        if self.getFocusId() != ROW_LIST:
            return
        # Kodi has already moved the list when this runs; a heading is not
        # a candidate, so the move carries on past it.
        control = self._list()
        position = control.getSelectedPosition()
        target = skip_heading(self.choice.entries, position,
                              -1 if action_id in _UPWARD else 1)
        if target != position:
            control.selectItem(target)

    def onClick(self, controlId: int) -> None:
        step = self.choice.on_click(controlId, self._list().getSelectedPosition())
        if step == CLOSE_WINDOW:
            self.close()
        elif step is not None:
            self.setFocusId(step)


def show_picker_window(view: PickerView) -> Optional[PickerRow]:
    """Show the picker until the user chooses or closes it: the chosen row,
    or None after Close or Back."""
    window = ArtPickerWindow(_XML, get_addon().getAddonInfo("path"), "Default", "1080i")
    choice = PickerChoice(picker_entries(view))
    window.choice = choice
    for key, value in window_properties(view).items():
        window.setProperty(key, value)
    publish_theme()
    window.doModal()
    del window
    return choice.chosen
