"""Advance the active source and own display timing.

Exactly one source is active; there is no cross-source rotation. The
source owns data freshness via refresh_in, we own presentation via hold,
so a source can never override a user's display setting.

Hold counts from when the flap SETTLES, so raising it doubles reading
time rather than adding a variable flap on top.

A source that raises is disabled for the session and we fall back. A
source that HANGS freezes the screensaver -- accepted, since the built-in
sources cannot hang; revisit when contributor discovery ships.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from .sources.base import Content, coerce


class _SourceLike(Protocol):
    """Duck-typed source interface for structural typing.

    We use a Protocol here instead of importing the concrete Source class
    from sources.base because we want structural typing (any object with
    a next() method works), not nominal typing. This allows test sources
    and third-party sources to work without inheriting from a base class.

    next() returns Any, not Content: a contributor may answer with a plain
    dict, which coerce() normalises. Declaring Content here would type a
    contract we do not actually require, and did in fact hide the bug where
    the render loop assumed attribute access.
    """

    def next(self) -> Any:
        ...


class Rotator:
    def __init__(
        self,
        source: _SourceLike,
        hold_s: float,
        fallback: _SourceLike | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._source = source
        self._hold = float(hold_s)
        self._fallback = fallback
        self._log = log or (lambda msg: None)
        self._current: Content | None = None
        self._settled_at: float | None = None
        self._polled_at: float | None = None
        self.failed = False

    def _call(self) -> Content:
        if not self.failed:
            try:
                return coerce(self._source.next())
            except Exception as exc:
                self.failed = True
                source_id = getattr(self._source, "id", "?")
                self._log(
                    f"source {source_id!r} raised {exc!r} -- disabled for this "
                    "session, falling back"
                )
        if self._fallback is not None:
            try:
                return coerce(self._fallback.next())
            except Exception as exc:
                self._log(f"fallback source also raised {exc!r}")
        return Content()

    def settled(self, now_s: float) -> None:
        """Tell the rotator the flap finished. Starts the hold clock."""
        self._settled_at = now_s

    def poll(self, now_s: float) -> Content | None:
        if self._current is None:
            self._current = self._call()
            self._polled_at = now_s
            self._settled_at = None
            return self._current

        refresh = self._current.refresh_in
        refresh_due = (
            refresh is not None
            and self._polled_at is not None
            and now_s - self._polled_at >= refresh
        )
        hold_due = (
            self._settled_at is not None
            and now_s - self._settled_at >= self._hold
        )
        if not (refresh_due or hold_due):
            return None

        self._current = self._call()
        self._polled_at = now_s
        self._settled_at = None
        return self._current
