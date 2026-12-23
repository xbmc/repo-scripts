"""Kodi's movie set information folder: where a set's own artwork and
set.nfo live, one subfolder per set named after the set.

Kodi derives the subfolder name with ``CUtil::MakeLegalFileName`` using
``LEGAL_WIN32_COMPAT`` (xbmc/Util.cpp), so a set called "Star Wars: Saga" is
looked up as "Star Wars_ Saga". Everything goes through ``xbmcvfs`` so SMB,
NFS and other VFS paths work.

Logging:
    Logger: 'setfolder'
    Key events:
        - setfolder.list_failed (ERROR, with the trace): the root could not
          be listed; each name is then asked about on its own
        - setfolder.exists_failed (ERROR, with the trace): a VFS call
          failed; no folder is reported
"""
from __future__ import annotations

import unicodedata
from typing import Iterable, Optional

import xbmcvfs

from resources.lib.utils import get_logger

log = get_logger('setfolder')

_ILLEGAL = '/\\?:*"<>|'
_TABLE = {ord(c): "_" for c in _ILLEGAL}


def legal_name(title: str) -> str:
    """The folder name Kodi uses for a set title."""
    return title.translate(_TABLE).rstrip(". ")


def _fold(name: str) -> str:
    """A key equal for names a case-insensitive share treats as one folder,
    and for the composed and decomposed forms of an accented letter."""
    return unicodedata.normalize("NFC", name).casefold()


class SetFolders:
    """The subfolders of one movie set information folder, ``root``, for
    one scan pass.

    The root is listed once, on first use. A name whose legal folder name
    is in the listing exactly is a hit and one that matches no entry in
    any case is a miss, with no further VFS call. A name the listing holds
    only in another case (or Unicode form) is settled by asking the share
    whether that folder exists, once per name: a case-insensitive share
    (SMB, Windows) finds it, a case-sensitive one does not, as a lookup of
    each name always answered. When the listing fails, every name is asked
    that way instead. The answers are kept for this object's life, so it
    must not outlive the pass: a folder made or removed meanwhile is seen
    by the next pass."""

    def __init__(self, root: str) -> None:
        self.root = root
        self._listed = False
        self._dirs: Optional[frozenset[str]] = None
        self._folded: frozenset[str] = frozenset()
        self._exists: dict[str, bool] = {}

    def first(self, names: Iterable[str]) -> Optional[str]:
        """The first of ``names``, in the order given, whose folder
        ``root/<legal_name>/`` exists; None for an empty root, no match or
        a VFS error (the caller treats all of those as "no folder"). A
        local Windows root (``D:\\Sets\\``: backslashes and no slash) is
        joined with backslashes; any other root with slashes."""
        if not self.root:
            return None
        if not self._listed:
            self._list()
        try:
            for name in names:
                if self._has(legal_name(name)):
                    return name
        except Exception:
            log.exception("Set folder lookup failed", event="setfolder.exists_failed",
                          root=self.root)
        return None

    def _sep(self) -> str:
        return "\\" if "\\" in self.root and "/" not in self.root else "/"

    def _base(self) -> str:
        return self.root.rstrip(self._sep())

    def _list(self) -> None:
        self._listed = True
        try:
            dirs, files = xbmcvfs.listdir(self._base() + self._sep())
        except Exception:
            log.exception("Set folder listing failed", event="setfolder.list_failed",
                          root=self.root)
            return
        self._dirs = frozenset(dirs)
        self._folded = frozenset(_fold(entry) for entry in list(dirs) + list(files))

    def _has(self, legal: str) -> bool:
        if self._dirs is not None:
            if legal in self._dirs:
                return True
            if _fold(legal) not in self._folded:
                return False
        if legal not in self._exists:
            self._exists[legal] = bool(xbmcvfs.exists(
                "{0}{1}{2}{1}".format(self._base(), self._sep(), legal)))
        return self._exists[legal]
