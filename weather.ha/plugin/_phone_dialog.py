"""The "scan this with your phone" screen: a QR code, two short lines, Back to cancel.

Built from plain controls (no skin XML), so it looks the same in every skin. Coordinates are
Kodi's 1280x720 window space for Python dialogs.
"""
import os
import threading
import time

import xbmc
import xbmcgui

from lib.homeassistant import LoginError, LoginOutcome, PhoneLogin
from lib.util.qr_image import write_qr_png, write_solid_png

_CANCEL_ACTIONS = (10, 92, 13)      # ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, ACTION_STOP


class _QrWindow(xbmcgui.WindowDialog):
    def __init__(self, *args):
        super().__init__()
        self.cancelled = False

    def onAction(self, action):
        if action.getId() in _CANCEL_ACTIONS:
            self.cancelled = True
            self.close()


# People start, get distracted and come back hours later. Nothing in the login needs a short limit:
# HA's one-time code only starts its own clock after the user logged in on the phone, and our code
# stays valid while it's on screen (a stale HA login page on the phone: just scan again).
WAIT_FOR_PHONE = 12 * 60 * 60


def wait_for_phone(login: PhoneLogin, phone_url: str, folder: str, title: str, how: str,
                   no_camera: str, back_hint: str, timeout: float = WAIT_FOR_PHONE) -> LoginOutcome:
    """Shows the QR code until the phone finished logging in, the user pressed Back,
    Kodi is closing - or, as a last resort, after 12 hours."""
    os.makedirs(folder, exist_ok=True)
    qr_path = os.path.join(folder, "login-%d.png" % int(time.time() * 1000))   # new name: Kodi caches textures
    veil_path = os.path.join(folder, "white.png")
    write_qr_png(phone_url, qr_path, scale=12)
    write_solid_png(veil_path)

    window = _QrWindow()
    width, height, qr_size = 1280, 720, 440
    qr_x, qr_y = 120, (height - qr_size) // 2
    text_x = qr_x + qr_size + 60
    text_w = width - text_x - 80
    window.addControl(xbmcgui.ControlImage(0, 0, width, height, veil_path, colorDiffuse="0xF2101418"))
    window.addControl(xbmcgui.ControlImage(qr_x, qr_y, qr_size, qr_size, qr_path))
    window.addControl(xbmcgui.ControlLabel(text_x, qr_y + 20, text_w, 50, title,
                                           font="font30", textColor="0xFFFFFFFF"))
    how_box = xbmcgui.ControlTextBox(text_x, qr_y + 90, text_w, 100, font="font13", textColor="0xFFDDDDDD")
    window.addControl(how_box)
    how_box.setText(how)
    window.addControl(xbmcgui.ControlLabel(text_x, qr_y + 230, text_w, 40, no_camera,
                                           font="font12", textColor="0xFFAAAAAA"))
    window.addControl(xbmcgui.ControlLabel(text_x, qr_y + 270, text_w, 50, phone_url,
                                           font="font13", textColor="0xFF18BCF2"))
    window.addControl(xbmcgui.ControlLabel(text_x, qr_y + qr_size - 40, text_w, 40, back_hint,
                                           font="font12", textColor="0xFF888888"))

    result = {}
    modal_over = threading.Event()

    def watch_login():
        monitor = xbmc.Monitor()
        result["outcome"] = login.wait(should_stop=lambda: window.cancelled or monitor.abortRequested(),
                                       timeout=timeout)
        # the window may not even be on screen yet - keep closing until the modal loop is over
        while not modal_over.is_set():
            window.close()
            modal_over.wait(0.2)

    watcher = threading.Thread(target=watch_login, daemon=True)
    watcher.start()
    try:
        window.doModal()
    finally:
        window.cancelled = True     # Back was pressed, or the watcher closed us - either way we're done
        modal_over.set()
        watcher.join(30)
        del window
        try:
            os.remove(qr_path)
        except OSError:
            pass
    return result.get("outcome") or LoginOutcome(error=LoginError.CANCELLED)
