# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
"""Reads a look: a folder with look.json and the images it names.

A look can come from another add-on, so everything in it is checked here, once.
What load_look returns can be drawn without further checks.
"""
import json
import os
import re
from typing import Any, Dict, NamedTuple, Optional, Sequence, Tuple

import xbmcvfs

INTERFACE = 1
FILE_NAME = "look.json"

# Colours that follow the theme the user chose, beside those of the look itself.
THEME_COLORS = ("ThemeAccent", "ThemeGlow", "ThemeBackground")

_COLOR = re.compile(r"[0-9A-Fa-f]{8}\Z")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_TEXTS = ("track", "artist", "label", "raw", "number", "total")
_ALIGNMENTS = ("left", "center", "right")
_ASPECTS = ("stretch", "keep", "crop")
# What an item can depend on: two settings of the user, and whether the chapter has
# a name of its own. With "no_" in front it is the opposite.
_CONDITIONS = tuple(no + name for name in ("background", "number", "name") for no in ("", "no_"))
_SLIDES_FROM = ("top_or_bottom", "side")
# Far beyond any screen, and small enough for the numbers in Kodi.
_LARGEST = 10000
# Kodi crashes on a lone surrogate.
_SURROGATE = re.compile("[\ud800-\udfff]")


class LookError(ValueError):
    """A look that cannot be used. The text names the fault."""


class Item(NamedTuple):
    kind: str
    x: int
    y: int
    w: int
    h: int
    # The name of a colour. Empty for an image without a tint.
    color: str
    file: str = ""
    text: str = ""
    size: int = 0
    bold: bool = False
    align: str = "left"
    upper: bool = False
    scroll: bool = False
    shadow: bool = False
    wrap: bool = False
    aspect: str = "stretch"
    # All of them have to hold.
    conditions: Tuple[str, ...] = ()


class Layout(NamedTuple):
    width: int
    height: int
    items: Tuple[Item, ...]


class Margins(NamedTuple):
    """The room between the box and the edges of the screen."""
    left: int = 60
    right: int = 60
    top: int = 60
    bottom: int = 120


class Look(NamedTuple):
    colors: Dict[str, str]
    layouts: Dict[str, Layout]
    # Empty when the look leaves it to the user.
    slide_from: str = ""
    margins: Margins = Margins()


def load_look(folder: str, colors: Optional[Dict[str, Any]] = None, within: Optional[Sequence[str]] = None) -> Look:
    """Read the look in a folder, a normal or special:// path.

    `colors` fills or replaces the colours of the look. With `within`, the
    folder has to be inside one of those.
    """
    if _SURROGATE.search(folder):
        raise LookError("the folder is no valid text")
    folder = xbmcvfs.translatePath(folder)
    if within is not None and not any(_is_inside(folder, xbmcvfs.translatePath(parent)) for parent in within if parent):
        raise LookError("the folder is not inside that of the add-on")
    try:
        with open(os.path.join(folder, FILE_NAME), encoding="utf-8") as file:
            data = json.load(file)
    except OSError as error:
        # Its text would hold the folder, and that can be an address with a login.
        raise LookError("%s cannot be read: %s" % (FILE_NAME, error.strerror)) from error
    except (ValueError, RecursionError) as error:
        raise LookError("%s cannot be read: %s" % (FILE_NAME, error)) from error
    if not isinstance(data, dict):
        raise LookError("%s holds no object" % FILE_NAME)
    if _whole(data, "interface") != INTERFACE:
        raise LookError("interface is not %d" % INTERFACE)

    colors = {**_of_type(data, "colors", dict), **(colors or {})}
    for name, value in colors.items():
        if not isinstance(value, str) or not _COLOR.match(value):
            raise LookError("colour %s is not AARRGGBB: %r" % (name, value))
    layouts = _of_type(data, "layouts", dict)
    for name in ("medium", "single"):
        if name not in layouts:
            raise LookError("layout %s is missing" % name)
    slide_from = data.get("slide_from", "")
    if "slide_from" in data and slide_from not in _SLIDES_FROM:
        raise LookError("slide_from is not one of %s: %r" % (", ".join(_SLIDES_FROM), slide_from))
    names = {*colors, *THEME_COLORS}
    return Look(colors, {name: _layout(layouts, name, folder, names)
                         for name in ("full", "medium", "single") if name in layouts}, slide_from, _margins(data))


def _is_inside(folder: str, parent: str) -> bool:
    try:
        folder, parent = (os.path.normcase(os.path.realpath(path)) for path in (folder, parent))
        return os.path.commonpath((folder, parent)) == parent
    except (OSError, ValueError):
        # Two drives on Windows, or a name that no folder can have.
        return False


def pick_layout(look: Look, wanted: str) -> str:
    """The layout to use: a look may leave out "full", and then shows no record label."""
    return wanted if wanted in look.layouts else "medium"


def _margins(data) -> Margins:
    if "margins" not in data:
        return Margins()
    given = _of_type(data, "margins", dict)
    margins = Margins()._replace(**{side: _whole(given, side) for side in Margins._fields if side in given})
    if min(margins) < 0:
        raise LookError("margins has a number below 0")
    return margins


def _layout(layouts, name, folder, colors) -> Layout:
    data = _of_type(layouts, name, dict)
    items = _of_type(data, "items", list)
    return Layout(_length(data, "width"), _length(data, "height"),
                  tuple(_item(item, folder, colors) for item in items))


def _item(data, folder, colors) -> Item:
    if not isinstance(data, dict):
        raise LookError("an item is no object: %r" % (data,))
    kind = data.get("type")
    if kind not in ("image", "text"):
        raise LookError("type is not image or text: %r" % (kind,))
    given = data.get("if")
    conditions = [] if given is None else given if isinstance(given, list) else [given]
    if any(condition not in _CONDITIONS for condition in conditions):
        raise LookError("if is not one or more of %s: %r" % (", ".join(_CONDITIONS), given))
    color = data.get("color", "")
    if (not isinstance(color, str) or color not in colors) and (kind == "text" or "color" in data):
        raise LookError("color is not known: %r" % (color,))
    base = Item(kind, _whole(data, "x"), _whole(data, "y"), _length(data, "w"), _length(data, "h"),
                color, conditions=tuple(conditions))
    if kind == "image":
        aspect = data.get("aspect", "stretch")
        if aspect not in _ASPECTS:
            raise LookError("aspect is not one of %s: %r" % (", ".join(_ASPECTS), aspect))
        return base._replace(file=_image(data, folder), aspect=aspect)

    text = _of_type(data, "text", str)
    if _SURROGATE.search(text):
        raise LookError("text is no valid text: %r" % text)
    for name in _PLACEHOLDER.findall(text):
        if name not in _TEXTS:
            raise LookError("text has an unknown name: %r" % name)
    align = data.get("align", "left")
    if align not in _ALIGNMENTS:
        raise LookError("align is not one of %s: %r" % (", ".join(_ALIGNMENTS), align))
    wrap, scroll = _flag(data, "wrap"), _flag(data, "scroll")
    if wrap and (scroll or align != "left"):
        # The text box that Kodi gives an add-on has no alignment.
        raise LookError("wrap does not go together with scroll, or with another align than left")
    return base._replace(text=text, size=_length(data, "size"), align=align,
                         bold=_flag(data, "bold"), upper=_flag(data, "upper"),
                         scroll=scroll, shadow=_flag(data, "shadow"), wrap=wrap)


def _image(data, folder) -> str:
    name = _of_type(data, "file", str)
    # Both kinds of slash on every platform, so that a look works everywhere or nowhere.
    parts = name.split("/")
    if _SURROGATE.search(name):
        raise LookError("file is no valid text: %r" % name)
    if "\\" in name or ":" in name or not all(parts) or ".." in parts:
        raise LookError("file is not inside the folder of the look: %r" % name)
    path = os.path.join(folder, *parts)
    if not os.path.isfile(path):
        raise LookError("file does not exist: %r" % name)
    return path


def _of_type(data, key, kind) -> Any:
    value = data.get(key)
    if not isinstance(value, kind):
        raise LookError("%s is missing or no %s" % (key, kind.__name__))
    return value


def _whole(data, key) -> int:
    value = data.get(key)
    # True is an int in Python.
    if not isinstance(value, int) or isinstance(value, bool):
        raise LookError("%s is missing or no whole number" % key)
    if abs(value) > _LARGEST:
        raise LookError("%s is beyond %d" % (key, _LARGEST))
    return value


def _length(data, key) -> int:
    value = _whole(data, key)
    if value <= 0:
        raise LookError("%s is not above 0" % key)
    return value


def _flag(data, key) -> bool:
    value = data.get(key, False)
    if not isinstance(value, bool):
        raise LookError("%s is not true or false" % key)
    return value
