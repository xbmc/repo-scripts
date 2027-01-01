# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rouzax
import os
from typing import Optional, Union

import xbmcaddon

from resources.lib.drawing import Drawing
from resources.lib.log import ADDON_ID
from resources.lib.look import load_look, pick_layout
from resources.lib.request import Request, looks_allowed
from resources.lib.skin import SkinDrawing, skin_draws
from resources.lib.skin_fonts import fonts_for

Notification = Union[Drawing, SkinDrawing]

THEME_COLORS = {
    0: {  # Golden Hour
        'accent': 'FFF5A623',
        'accentglow': 'FFF5C564',
    },
    1: {  # Ultraviolet
        'accent': 'FFA78BFA',
        'accentglow': 'FFC4B5FD',
    },
    2: {  # Ember
        'accent': 'FFF87171',
        'accentglow': 'FFFCA5A5',
    },
    3: {  # Nightfall
        'accent': 'FF60A5FA',
        'accentglow': 'FF93C5FD',
    },
}

# The colour of the box. Its opacity is a setting.
_BACKGROUND = "0D1117"


def _decide_layout(parsed_name, show_label_setting):
    """Return 'full', 'medium', or 'single' based on parser result + setting.

    - 'single': parser did not match the festival format; show the raw name only.
    - 'full': parser matched AND the user wants the label AND the chapter
      name actually included a [Label] tag.
    - 'medium': parser matched but either the user disabled the label or
      there was no [Label] tag to show.
    """
    has_parsed = bool(parsed_name["artist"])
    if not has_parsed:
        return "single"
    has_label_text = bool(parsed_name["label"])
    if show_label_setting and has_label_text:
        return "full"
    return "medium"


def _get_position_key(setting_value):
    positions = {
        0: "bottom_center",
        1: "bottom_left",
        2: "bottom_right",
        3: "top_center",
        4: "top_left",
        5: "top_right",
    }
    return positions.get(setting_value, "bottom_center")


def _edge(position, from_side):
    """The edge of the screen that a slide comes from. The centre is at no side."""
    vertical, _, side = position.partition("_")
    return side if from_side and side != "center" else vertical


def create_chapter_overlay(parsed_name, window=None, request: Optional[Request] = None) -> Notification:
    """Show the notification for a chapter and return what shows it.

    The caller hides it when its time is over, and removes it. `window` is
    another window than that of the video, such as a dialog. `request` holds
    what another add-on asked for this video; what it leaves open follows the
    settings.
    """
    addon = xbmcaddon.Addon(ADDON_ID)
    position = _get_position_key(int(addon.getSetting("position") or "0"))
    show_label = addon.getSetting("show_label") == "true"
    look = None
    if request is not None:
        position = request.position or position
        show_label = show_label if request.show_label is None else request.show_label
        if looks_allowed(addon):
            look = request.look

    opacity = min(100, max(0, int(addon.getSetting("opacity") or "70")))
    theme = THEME_COLORS.get(int(addon.getSetting("theme") or "0"), THEME_COLORS[0])
    background = "{:02X}".format(int(opacity * 255 / 100)) + _BACKGROUND
    show_background = addon.getSetting("show_background") == "true"
    style = int(addon.getSetting("animation") or "0")
    from_side = style == 2
    if look is not None and look.slide_from:
        from_side = look.slide_from == "side"
    # A look does not replace a fade: some people choose it to have no movement.
    animation = _edge(position, from_side) if style else "fade"
    wanted = _decide_layout(parsed_name, show_label)
    show_number = addon.getSetting("show_number") == "true"
    # Without the label unless the user wants to see it.
    texts = {"name": "", "number": "", "total": "", **parsed_name, "label": parsed_name["label"] if wanted == "full" else ""}

    if look is None and window is None and skin_draws():
        drawing: Notification = SkinDrawing({
            "Position": position,
            "Layout": wanted,
            "Track": texts["track"],
            "Artist": texts["artist"],
            "Label": texts["label"],
            "Raw": texts["raw"],
            "Number": texts["number"],
            "Total": texts["total"],
            "Name": texts["name"],
            "ShowNumber": "1" if show_number else "",
            "Animation": "slide" if style else "fade",
            "SlideFrom": animation if style else "",
            "ShowBackground": "1" if show_background else "",
            "Accent": theme["accent"],
            "AccentGlow": theme["accentglow"],
            "Background": background,
        })
    else:
        if look is None:
            look = load_look(os.path.join(addon.getAddonInfo("path"), "resources", "look"))
        layout = look.layouts[pick_layout(look, wanted)]
        colors = {
            **look.colors,
            "ThemeAccent": theme["accent"],
            "ThemeGlow": theme["accentglow"],
            "ThemeBackground": background,
        }
        fonts = fonts_for({(item.size, item.bold) for item in layout.items if item.kind == "text"})
        facts = {"background": show_background, "number": show_number, "name": bool(texts["artist"] or texts["name"])}
        drawing = Drawing(layout, position, texts, colors, fonts, facts, animation, window, look.margins)
    drawing.show()
    return drawing
