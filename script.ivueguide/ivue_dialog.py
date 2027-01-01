import os
import xbmcaddon
import xbmcgui
import threading
import xbmc


addonID = 'script.ivueguide'
_notify_win = None
_notify_controls = []
_notify_timer = None
_TOAST_STATE = {"win": None, "controls": [], "timer": None, "icon": None}
ADDON = xbmcaddon.Addon(addonID)
ADDON_PATH = ADDON.getAddonInfo("path")

ACTION_PAGE_UP = 5
ACTION_PAGE_DOWN = 6
ACTION_PREVIOUS_MENU = 10
ACTION_NAV_BACK = 92
ACTION_MOUSE_WHEEL_UP = 104
ACTION_MOUSE_WHEEL_DOWN = 105
REMOTE_0 = 58
REMOTE_9 = 67
KEY_ESC = 61467
BACK_ACTIONS = (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, KEY_ESC)

def _bold(text):
    text = str(text)
    return text if "[B]" in text or "[b]" in text else f"[B]{text}[/B]"



class CustomTextViewer(xbmcgui.WindowXMLDialog):
    LINES_PER_PAGE = 16

    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop("heading", "")
        self.text = kwargs.pop("text", "")
        self.lines = self.text.splitlines()
        self.offset = 0
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.getControl(1).setLabel(_bold(self.heading))
        self._render_page()
        self.setFocusId(103)

    def _render_page(self):
        total = len(self.lines)
        max_offset = max(0, total - self.LINES_PER_PAGE)
        self.offset = max(0, min(self.offset, max_offset))
        chunk = "\n".join(self.lines[self.offset : self.offset + self.LINES_PER_PAGE])
        self.getControl(5).setText(chunk)
        self.getControl(105).setVisible(self.offset > 0)
        self.getControl(106).setVisible(self.offset < max_offset)

    def onClick(self, controlId):
        if controlId == 102:  # Close
            self.close()
        elif controlId == 103:  # Bottom (latest lines)
            self.offset = max(0, len(self.lines) - self.LINES_PER_PAGE)
            self._render_page()
        elif controlId == 104:
            self.offset = 0
            self._render_page()
        elif controlId == 105:
            self.offset -= self.LINES_PER_PAGE
            self._render_page()
        elif controlId == 106:
            self.offset += self.LINES_PER_PAGE
            self._render_page()

    def onAction(self, action):
        aid = action.getId()
        if aid in BACK_ACTIONS or action.getButtonCode() == KEY_ESC:
            self.close()
        elif aid in (ACTION_PAGE_UP, ACTION_MOUSE_WHEEL_UP):
            self.offset -= self.LINES_PER_PAGE
            self._render_page()
        elif aid in (ACTION_PAGE_DOWN, ACTION_MOUSE_WHEEL_DOWN):
            self.offset += self.LINES_PER_PAGE
            self._render_page()


    

class CustomYesNoDialog(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop("heading", "")
        self.message = kwargs.pop("message", "")
        self.nolabel = kwargs.pop("nolabel", "No")
        self.yeslabel = kwargs.pop("yeslabel", "Yes")
        self.default_yes = kwargs.pop("default_yes", True)
        self.single_button = kwargs.pop("single_button", False)
        self.result = -1
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.getControl(1).setLabel(_bold(self.heading))
        self.getControl(2).setText(_bold(self.message))
        btn_yes = self.getControl(101)
        btn_no = self.getControl(102)
        btn_yes.setLabel(_bold(self.yeslabel))
        if self.single_button:
            btn_no.setVisible(False)
            btn_yes.setPosition(542, 460)
            self.setFocusId(101)
        else:
            btn_no.setLabel(_bold(self.nolabel))
            self.setFocusId(101 if self.default_yes else 102)

    def onClick(self, controlId):
        if controlId == 101:
            self.result = True
            self.close()
        elif controlId == 102:
            self.result = False
            self.close()

    def onAction(self, action):
        if action.getId() in BACK_ACTIONS or action.getButtonCode() == KEY_ESC:
            self.result = -1
            self.close()

class CustomSelectDialog(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop("heading", "")
        self.items = kwargs.pop("items", [])
        self.selected_index = -1
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.getControl(1).setLabel(_bold(self.heading))
        list_control = self.getControl(6)
        list_control.reset()
        for item in self.items:
            if isinstance(item, xbmcgui.ListItem):
                list_control.addItem(item)
            else:
                list_control.addItem(xbmcgui.ListItem(_bold(item)))
        self.setFocusId(6)

    def onClick(self, controlId):
        if controlId == 6:
            self.selected_index = self.getControl(6).getSelectedPosition()
            self.close()
        elif controlId == 102:
            self.selected_index = -1
            self.close()

    def onAction(self, action):
        if action.getId() in BACK_ACTIONS or action.getButtonCode() == KEY_ESC:
            self.selected_index = -1
            self.close()


class CustomNumericDialog(xbmcgui.WindowXMLDialog):
    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop("heading", "")
        self.value = str(kwargs.pop("default", ""))
        self.result = ""
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.getControl(1).setLabel(_bold(self.heading))
        self.getControl(10).setLabel(_bold(self.value))
        self.setFocusId(101)

    def _update(self):
        self.getControl(10).setLabel(_bold(self.value))

    def onClick(self, controlId):
        if 200 <= controlId <= 209:  # Digits 0-9 (IDs 200..209)
            if len(self.value) < 4:
                self.value += str(controlId - 200)
                self._update()
        elif controlId == 210:  # Backspace
            self.value = self.value[:-1]
            self._update()
        elif controlId == 211:  # Clear
            self.value = ""
            self._update()
        elif controlId == 101:  # OK
            self.result = self.value
            self.close()
        elif controlId == 102:  # Cancel
            self.result = ""
            self.close()

    def onAction(self, action):
        aid = action.getId()
        if REMOTE_0 <= aid <= REMOTE_9 and len(self.value) < 4:
            self.value += str(aid - REMOTE_0)
            self._update()
        elif aid in BACK_ACTIONS or action.getButtonCode() == KEY_ESC:
            self.result = ""
            self.close()


class CustomInputDialog(xbmcgui.WindowXMLDialog):
    ROWS = [
        list("1234567890"),
        list("QWERTYUIOP"),
        list("ASDFGHJKL"),
        ["SHIFT"] + list("ZXCVBNM") + ["DEL"],
        ["CLEAR", "SPACE"],
    ]

    def __init__(self, *args, **kwargs):
        self.heading = kwargs.pop("heading", "")
        self.value = str(kwargs.pop("default", ""))
        self.uppercase = True
        self.result = ""
        self.key_buttons = {}
        super().__init__(*args, **kwargs)

    def onInit(self):
        self.getControl(1).setLabel(_bold(self.heading))
        self.getControl(10).setLabel(_bold(self.value))
        self._build_keyboard()
        # Focus 'Q' (row 1, col 0) on startup
        self.setFocus(self.key_buttons[(1, 0)])

    def _build_keyboard(self):
        skin = _get_skin_dir("custom_input.xml")
        media_dir = os.path.join(ADDON_PATH, "resources", "skins", skin, "media")
        focus_tex = os.path.join(media_dir, "key_focus.png")
        nofocus_tex = os.path.join(media_dir, "key_nofocus.png")

        start_y = 258
        row_h = 44
        gap = 8
        grid_controls = []

        for r_idx, row in enumerate(self.ROWS):
            y = start_y + r_idx * (row_h + gap)
            widths = []
            for key in row:
                if key == "SPACE":
                    widths.append(156)
                elif key in ("SHIFT", "DEL", "CLEAR"):
                    widths.append(116)
                else:
                    widths.append(68)

            total_w = sum(widths) + gap * (len(row) - 1)
            x = int(640 - (total_w / 2))

            for c_idx, key in enumerate(row):
                w = widths[c_idx]
                lbl = self._format_key_label(key)
                btn = xbmcgui.ControlButton(
                    x, y, w, row_h, lbl,
                    font="font14",
                    textColor="E6FFFFFF",
                    focusedColor="FFFFFFFF",
                    alignment=6,
                    focusTexture=focus_tex,
                    noFocusTexture=nofocus_tex,
                )
                grid_controls.append((r_idx, c_idx, key, btn))
                x += w + gap

        self.addControls([b for _, _, _, b in grid_controls])
        for r_idx, c_idx, key, btn in grid_controls:
            self.key_buttons[(r_idx, c_idx)] = btn
            self.key_buttons[btn.getId()] = key

        for r_idx, row in enumerate(self.ROWS):
            cols = len(row)
            for c_idx in range(cols):
                btn = self.key_buttons[(r_idx, c_idx)]
                btn.controlLeft(self.key_buttons[(r_idx, (c_idx - 1) % cols)])
                btn.controlRight(self.key_buttons[(r_idx, (c_idx + 1) % cols)])

                if r_idx > 0:
                    up_c = min(c_idx, len(self.ROWS[r_idx - 1]) - 1)
                    btn.controlUp(self.key_buttons[(r_idx - 1, up_c)])
                else:
                    btn.controlUp(self.getControl(101))

                if r_idx < len(self.ROWS) - 1:
                    dn_c = min(c_idx, len(self.ROWS[r_idx + 1]) - 1)
                    btn.controlDown(self.key_buttons[(r_idx + 1, dn_c)])
                else:
                    btn.controlDown(self.getControl(101 if c_idx == 0 else 102))

        btn_ok = self.getControl(101)
        btn_cancel = self.getControl(102)
        btn_ok.controlUp(self.key_buttons[(len(self.ROWS) - 1, 0)])
        btn_ok.controlDown(self.key_buttons[(0, 0)])
        btn_cancel.controlUp(self.key_buttons[(len(self.ROWS) - 1, 1)])
        btn_cancel.controlDown(self.key_buttons[(0, len(self.ROWS[0]) - 1)])





    def _format_key_label(self, key):
        if key == "SHIFT":
            return "[B]ABC[/B]" if self.uppercase else "[B]abc[/B]"
        if key in ("DEL", "CLEAR", "SPACE"):
            return f"[B]{key}[/B]"
        ch = key.upper() if self.uppercase else key.lower()
        return f"[B]{ch}[/B]"

    def _refresh_caps(self):
        for item, btn in list(self.key_buttons.items()):
            if isinstance(item, tuple):
                r_idx, c_idx = item
                key = self.ROWS[r_idx][c_idx]
                btn.setLabel(self._format_key_label(key))

    def _update_display(self):
        self.getControl(10).setLabel(_bold(self.value))

    def onClick(self, controlId):
        if controlId == 101:  # OK / Search
            self.result = self.value
            self.close()
        elif controlId == 102:  # Cancel
            self.result = ""
            self.close()
        elif controlId in self.key_buttons:
            key = self.key_buttons[controlId]
            if key == "SHIFT":
                self.uppercase = not self.uppercase
                self._refresh_caps()
            elif key == "DEL":
                self.value = self.value[:-1]
                self._update_display()
            elif key == "CLEAR":
                self.value = ""
                self._update_display()
            elif key == "SPACE":
                self.value += " "
                self._update_display()
            else:
                ch = key.upper() if self.uppercase else key.lower()
                self.value += ch
                self._update_display()

    def onAction(self, action):
        if action.getId() in BACK_ACTIONS or action.getButtonCode() == KEY_ESC:
            self.result = ""
            self.close()



def _get_skin_dir(xml_name):
    skin = ADDON.getSetting("skin") or "Default"
    xml_path = os.path.join(ADDON_PATH, "resources", "skins", skin, "720p", xml_name)
    return skin if os.path.exists(xml_path) else "Default"

def yesno(heading, message, nolabel="No", yeslabel="Yes", default_yes=True):
    skin = _get_skin_dir("custom_yesno.xml")
    dlg = CustomYesNoDialog(
        "custom_yesno.xml",
        ADDON_PATH,
        skin,
        "720p",
        heading=heading,
        message=message,
        nolabel=nolabel,
        yeslabel=yeslabel,
        default_yes=default_yes,
    )
    dlg.doModal()
    res = dlg.result
    del dlg
    return res

def ok(heading, message, oklabel="OK"):
    skin = _get_skin_dir("custom_yesno.xml")
    dlg = CustomYesNoDialog(
        "custom_yesno.xml",
        ADDON_PATH,
        skin,
        "720p",
        heading=heading,
        message=message,
        yeslabel=oklabel,
        default_yes=True,
        single_button=True,
    )
    dlg.doModal()
    del dlg
    return True

def select(heading, items):
    skin = _get_skin_dir("custom_select.xml")
    dlg = CustomSelectDialog(
        "custom_select.xml",
        ADDON_PATH,
        skin,
        "720p",
        heading=heading,
        items=items,
    )
    dlg.doModal()
    idx = dlg.selected_index
    del dlg
    return idx
    
def numeric(input_type, heading, default=""):
    skin = _get_skin_dir("custom_numeric.xml")
    dlg = CustomNumericDialog(
        "custom_numeric.xml", ADDON_PATH, skin, "720p",
        heading=heading, default=default
    )
    dlg.doModal()
    res = dlg.result
    del dlg
    return res


def text_input(heading, default=""):
    skin = _get_skin_dir("custom_input.xml")
    dlg = CustomInputDialog(
        "custom_input.xml", ADDON_PATH, skin, "720p",
        heading=heading, default=default
    )
    dlg.doModal()
    res = dlg.result
    del dlg
    return res
    
def textbox(heading, text):
    skin = _get_skin_dir("custom_textbox.xml")
    dlg = CustomTextViewer(
        "custom_textbox.xml",
        ADDON_PATH,
        skin,
        "720p",
        heading=heading,
        text=text,
    )
    dlg.doModal()
    del dlg


def _clear_toast():
    timer = _TOAST_STATE.get("timer")
    if timer:
        try:
            timer.cancel()
        except Exception:
            pass
    _TOAST_STATE["timer"] = None

    win = _TOAST_STATE.get("win")
    controls = _TOAST_STATE.get("controls") or []
    if win and controls:
        try:
            win.removeControls(controls)
        except Exception:
            for ctrl in controls:
                try:
                    win.removeControl(ctrl)
                except Exception:
                    pass
    _TOAST_STATE["win"] = None
    _TOAST_STATE["controls"] = []
    _TOAST_STATE["icon"] = None

def notify(heading, message, icon="", time=4000, sound=False):
    heading_txt = "[B]%s[/B]" % str(heading or "iVue")
    msg_txt = str(message or "")

    # Prefer orange iVue icon if available, otherwise fall back to icon.png
    default_icon = os.path.join(ADDON_PATH, "resources", "png", "ivue_orange_logo.png")
    if not os.path.exists(default_icon):
        default_icon = os.path.join(ADDON_PATH, "resources", "skins", "Default", "media", "ivue_orange_logo.png")
    if not os.path.exists(default_icon):
        default_icon = os.path.join(ADDON_PATH, "icon.png")

    icon_path = str(icon) if (icon and not str(icon).endswith("icon.png")) else default_icon

    skin = _get_skin_dir("custom_yesno.xml")
    panel_tex = os.path.join(ADDON_PATH, "resources", "skins", skin, "media", "notify_panel.png")
    if not os.path.exists(panel_tex):
        panel_tex = os.path.join(ADDON_PATH, "resources", "skins", "Default", "media", "notify_panel.png")

    if xbmcgui.getCurrentWindowDialogId() != 9999:
        xbmcgui.Dialog().notification(
            str(heading or "iVue"), msg_txt, icon_path, int(time), sound)
        return

    try:
        win_id = xbmcgui.getCurrentWindowDialogId()
        if win_id == 9999:
            win_id = xbmcgui.getCurrentWindowId()
        win = xbmcgui.Window(win_id)
    except Exception:
        xbmc.executebuiltin(
            'Notification("%s", "%s", %d, "%s")'
            % (
                str(heading or "iVue").replace('"', "'"),
                msg_txt.replace('"', "'"),
                int(time),
                icon_path.replace('"', "'"),
            )
        )
        return

    # Reuse existing toast controls on the same window for zero-flicker updates
    existing_win = _TOAST_STATE.get("win")
    existing_ctrls = _TOAST_STATE.get("controls") or []
    if existing_win is win and len(existing_ctrls) == 4 and _TOAST_STATE.get("icon") == icon_path:
        old_timer = _TOAST_STATE.get("timer")
        if old_timer:
            try:
                old_timer.cancel()
            except Exception:
                pass
        try:
            existing_ctrls[2].setLabel(heading_txt)
            existing_ctrls[3].setLabel(msg_txt)
            t = threading.Timer(max(1.0, int(time) / 1000.0), _clear_toast)
            t.daemon = True
            _TOAST_STATE["timer"] = t
            t.start()
            return
        except Exception:
            pass

    _clear_toast()

    try:
        card_w, card_h = 370, 74
        card_x = 1280 - card_w - 10
        card_y = 44

        bg_ctrl = xbmcgui.ControlImage(
            card_x,
            card_y,
            card_w,
            card_h,
            panel_tex,
        )
        icon_ctrl = xbmcgui.ControlImage(
            card_x + 12,
            card_y + 11,
            52,
            52,
            icon_path,
            aspectRatio=2,
        )
        title_ctrl = xbmcgui.ControlLabel(
            card_x + 74,
            card_y + 11,
            card_w - 86,
            24,
            heading_txt,
            font="font13",
            textColor="FFFF7E14",
        )
        msg_ctrl = xbmcgui.ControlLabel(
            card_x + 74,
            card_y + 37,
            card_w - 86,
            26,
            msg_txt,
            font="font12",
            textColor="FFECEFF4",
        )

        controls = [bg_ctrl, icon_ctrl, title_ctrl, msg_ctrl]
        win.addControls(controls)

        t = threading.Timer(max(1.0, int(time) / 1000.0), _clear_toast)
        t.daemon = True
        _TOAST_STATE["win"] = win
        _TOAST_STATE["controls"] = controls
        _TOAST_STATE["timer"] = t
        _TOAST_STATE["icon"] = icon_path
        t.start()
    except Exception:
        xbmc.executebuiltin(
            'Notification("%s", "%s", %d, "%s")'
            % (
                str(heading or "iVue").replace('"', "'"),
                msg_txt.replace('"', "'"),
                int(time),
                icon_path.replace('"', "'"),
            )
        )



if __name__ == "__main__":
    import sys
    heading = sys.argv[1] if len(sys.argv) > 1 else "Programme Reminder"
    message = sys.argv[2] if len(sys.argv) > 2 else ""
    icon = sys.argv[3] if len(sys.argv) > 3 else ""
    xbmcgui.Dialog().notification(heading, message, icon, 5000, False)

