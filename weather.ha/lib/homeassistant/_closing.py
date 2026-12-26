"""Kodi can't close before the add-on's scripts have ended, and a script which waits for an answer can't
end. So every open connection is remembered here, and when Kodi closes, hang_up() ends them all: whoever
waits for one gets an ordinary connection error at once. Nothing new gets started after that."""
import socket
import threading
import weakref
from typing import Callable, Optional

_lock = threading.Lock()
_open = weakref.WeakSet()
_closing = threading.Event()
_ask_kodi: Optional[Callable[[], bool]] = None


def closing() -> bool:
    """Asks Kodi itself, so nothing new gets started in the moment before hang_up()."""
    ask = _ask_kodi                             # another thread may just be setting it to None
    return _closing.is_set() or (ask is not None and ask())


def watch(connection: socket.socket) -> socket.socket:
    with _lock:
        _open.add(connection)
    if closing():
        end(connection)
    return connection


def end(connection: socket.socket) -> None:
    try:
        connection.shutdown(socket.SHUT_RDWR)   # unlike close() this also wakes up a thread waiting for it
    except (OSError, ValueError):
        pass                                    # already gone


def hang_up() -> None:
    _closing.set()
    with _lock:
        connections = list(_open)
    for connection in connections:
        end(connection)


def start_over(ask_kodi: Optional[Callable[[], bool]] = None) -> None:
    global _ask_kodi
    _ask_kodi = ask_kodi
    _closing.clear()


def forget_kodi() -> None:
    """Kodi complains about scripts which end while something still holds one of its objects."""
    global _ask_kodi
    _ask_kodi = None
