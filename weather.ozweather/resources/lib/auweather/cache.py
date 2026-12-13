# -*- coding: utf-8 -*-
"""
A simple time-to-live cache for responses (and for remembering sources that are down).

Anything with these two methods can be used instead - e.g. OzWeather can supply a disk cache, as Kodi runs each
weather refresh in a fresh Python interpreter:

    get(key) -> value, or None if missing/expired
    set(key, value, ttl_seconds)

Values are JSON-compatible data or bytes.
"""

import threading
import time


class MemoryCache:

    def __init__(self, max_entries=500):
        self._data = {}
        self._lock = threading.Lock()
        self.max_entries = max_entries

    def get(self, key):
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires, value = entry
            if expires < time.monotonic():
                del self._data[key]
                return None
            return value

    def set(self, key, value, ttl):
        if not ttl or ttl <= 0:
            return
        with self._lock:
            if len(self._data) >= self.max_entries:
                now = time.monotonic()
                for k in [k for k, (expires, _) in self._data.items() if expires < now]:
                    del self._data[k]
                if len(self._data) >= self.max_entries:
                    # Drop the soonest to expire
                    del self._data[min(self._data, key=lambda k: self._data[k][0])]
            self._data[key] = (time.monotonic() + ttl, value)

    def clear(self):
        with self._lock:
            self._data.clear()


class NoCache:
    def get(self, key):
        return None

    def set(self, key, value, ttl):
        pass


# Shared by default, so a long-running process (a web service, Home Assistant) gets caching for free
DEFAULT_CACHE = MemoryCache()
