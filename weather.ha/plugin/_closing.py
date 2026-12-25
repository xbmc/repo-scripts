import threading

import xbmc

from lib.homeassistant import _closing


class hang_up_when_kodi_closes:
    """with hang_up_when_kodi_closes(): ...everything that talks to Home Assistant...
    Without it Kodi would have to wait at exit until a slow or silent Home Assistant answers."""

    def __enter__(self):
        self._monitor = xbmc.Monitor()
        _closing.start_over(ask_kodi=self._monitor.abortRequested)
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="weather.ha closing", daemon=True)
        self._thread.start()
        return self

    def _watch(self):
        while not self._done.wait(0.3):
            if self._monitor.abortRequested():
                _closing.hang_up()
                return

    def __exit__(self, *exception):
        self._done.set()
        self._thread.join(2)
        _closing.forget_kodi()
        return False
