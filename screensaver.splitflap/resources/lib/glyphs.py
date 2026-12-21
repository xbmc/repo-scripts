"""Resolve a character and half to a glyph file.

Order: runtime cache, then the selected pack, then the bundled set, then
tofu. Tofu is bundled like any other glyph, so the fallback can never
itself be missing -- if it is, that is a packaging bug and we say so
loudly rather than recursing.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from .charset import TOFU
from .geometry import Half
from .glyphgen import accent_filename, glyph_filename

# The top halves glyphgen.glyph_filename() writes. At most five digits, so a
# stray name can never be outside chr()'s range.
_TOP_GLYPH_RE = re.compile(r"t_([0-9a-f]{4,5})\.png")


def glyph_dirs(profile: str, addon_path: str, glyph_pack: str) -> list[str]:
    """Search-dir order for glyph resolution: profile override, pack, bundled.

    Order is load-bearing: earlier directories win when a character exists
    in more than one, so a per-profile override always beats a configured
    glyph pack, which always beats the bundled set. `glyph_pack` empty means
    no pack is configured, so that entry is omitted rather than pointing at
    an empty `resource://` URI.
    """
    dirs = [f"{profile}/glyphs"]
    if glyph_pack:
        dirs.append(f"resource://{glyph_pack}")
    dirs.append(f"{addon_path}/resources/media/glyphs")
    return dirs


class GlyphIndex:
    def __init__(self, search_dirs: list[str], exists: Callable[[str], bool]) -> None:
        self._dirs = list(search_dirs)
        self._exists = exists
        # Resolved (ch, half) -> path, populated on first lookup. Safe
        # because the index is built once per screensaver activation and
        # the glyph files on disk can't change mid-session -- a stale cache
        # entry isn't a scenario that arises here.
        self._resolved: dict[tuple[str, str], str] = {}

    def _find(self, ch: str, half: Half) -> str | None:
        name = glyph_filename(ch, half)
        for d in self._dirs:
            path = f"{d}/{name}"
            if self._exists(path):
                return path
        return None

    def path(self, ch: str, half: Half) -> str:
        key = (ch, half)
        cached = self._resolved.get(key)
        if cached is not None:
            return cached

        found = self._find(ch, half)
        if found is None:
            found = self._find(TOFU, half)
            if found is None:
                raise LookupError(
                    f"tofu glyph {TOFU!r} is missing from every search dir "
                    f"{self._dirs!r} -- "
                    "the bundled set is incomplete"
                )
        self._resolved[key] = found
        return found

    def accent_path(self, half: Half) -> str:
        """Resolve the accent tile's texture through the same search order.

        A pack may ship its own accent card; otherwise the bundled one is
        used. Unlike a character this has no codepoint, so it cannot fall
        back to tofu -- a missing accent card raises, because a bright tile
        silently reverting to a dark one is the bug this whole path exists
        to fix.
        """
        name = accent_filename(half)
        for directory in self._dirs:
            path = f"{directory}/{name}"
            if self._exists(path):
                return path
        raise LookupError(
            f"accent tile {name!r} is missing from every search dir "
            f"{self._dirs!r} -- the bundled set is incomplete"
        )

    def asset_path(self, name: str) -> str:
        """Resolve a non-character asset (the casing, the white fill).

        Same search order as glyphs, so a pack can restyle the housing.
        Raises rather than falling back: a missing frame texture would
        leave Kodi's live UI showing through the board's border.
        """
        for directory in self._dirs:
            path = f"{directory}/{name}"
            if self._exists(path):
                return path
        raise LookupError(
            f"frame asset {name!r} is missing from every search dir "
            f"{self._dirs!r} -- the bundled set is incomplete"
        )

    def charset(self, candidates: Iterable[str]) -> set[str]:
        """Characters with BOTH halves present, so a tile can render them."""
        out = set()
        for ch in candidates:
            if self._find(ch, "top") and self._find(ch, "bottom"):
                out.add(ch)
        return out


def pack_letterset(filenames: Iterable[str]) -> set[str]:
    """The characters a glyph pack supplies, read from its file names.

    A pack can ADD characters the bundled set doesn't cover (e.g. Cyrillic),
    but only characters offered as CANDIDATES ever reach
    `GlyphIndex.charset`. The names are the source because Kodi serves
    nothing but images from an image resource add-on: a manifest file
    beside the glyphs cannot be read through `resource://`.
    """
    return {chr(int(match[1], 16))
            for match in map(_TOP_GLYPH_RE.fullmatch, filenames) if match}
