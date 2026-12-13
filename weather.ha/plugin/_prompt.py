"""A question from the background service: the fix is the default button, and it gets out of the way
if playback starts (e.g. from a phone remote app) while it's waiting for an answer."""
import threading
from typing import Callable, Optional

import xbmc
import xbmcgui

_YES_BUTTON = 11            # Kodi's yes/no dialog: 10 is "No", 11 is "Yes"


def ask(heading: str, message: str, yes_label: str, no_label: str,
        while_waiting: Callable[[], None] = lambda: None) -> Optional[bool]:
    """True: fix it now. False: not now (also Back). None: closed because something started playing,
    so it wasn't really answered."""
    closed = threading.Event()
    interrupted = threading.Event()
    move_focus = threading.Event()      # Kodi 19 can't be told the default button, so we press it there

    def watch():
        focused = False
        while not closed.wait(0.5):
            while_waiting()
            if move_focus.is_set() and not focused and xbmc.getCondVisibility("Window.IsActive(yesnodialog)"):
                xbmc.executebuiltin("SetFocus(%d)" % _YES_BUTTON)
                focused = True
            if xbmc.getCondVisibility("Player.HasMedia"):
                interrupted.set()
                xbmc.executebuiltin("Dialog.Close(yesnodialog,true)")
                return

    watcher = threading.Thread(target=watch, name="weather.ha question", daemon=True)
    watcher.start()
    dialog = xbmcgui.Dialog()
    try:
        try:        # Kodi 20+
            answer = dialog.yesno(heading, message, nolabel=no_label, yeslabel=yes_label,
                                  defaultbutton=xbmcgui.DLG_YESNO_YES_BTN)
        except (TypeError, AttributeError):     # Kodi 19
            move_focus.set()
            answer = dialog.yesno(heading, message, nolabel=no_label, yeslabel=yes_label)
    finally:
        closed.set()
        watcher.join(2)
    return None if interrupted.is_set() else bool(answer)
