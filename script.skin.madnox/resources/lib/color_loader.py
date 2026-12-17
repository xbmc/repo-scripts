import os
import re
import json
import xbmc
import xbmcgui
import xbmcvfs
import xml.etree.ElementTree as ET
import threading
import time
from typing import cast

DEFAULT_PALETTE = "special://home/addons/resource.images.skin.madnox/resources/colors/madnox-(24-colors).xml"

# Kodi settings this picker may edit through JSON-RPC (setting=... param), with Kodi's defaults
# and the Home property the Skin Settings rows read (same names as core_color_helper.py).
KODI_SETTINGS = {
    'subtitles.colorpick': ('FFFFFFFF', 'Applied_Color_GUISettings.Text'),
    'subtitles.bordercolorpick': ('FF000000', 'Applied_Color_GUISettings.Border'),
    'subtitles.shadowcolor': ('FF000000', 'Applied_Color_GUISettings.Shadow'),
    'subtitles.bgcolorpick': ('FF000000', 'Applied_Color_GUISettings.Background'),
}

# Skin strings the skin draws with its own alpha + the picked RGB: setting -> alpha-less copy.
# Glass: <strength alpha> + tint. Resolution / aspect flags: the flags' BB fade + colour (white "diffused" art).
RGB_COPIES = {
    'ModernGlass.color': 'ModernGlass.rgb',
    'MediaFlagResolutionColorSettingsValue': 'MediaFlagResolutionColor.rgb',
    'MediaFlagAspectRatioColorSettingsValue': 'MediaFlagAspectRatioColor.rgb',
}


def rpc_get(setting):
    req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue', 'params': {'setting': setting}}
    resp = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
    return str(resp.get('result', {}).get('value', ''))


def rpc_set(setting, value):
    req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.SetSettingValue', 'params': {'setting': setting, 'value': value}}
    resp = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
    if resp.get('result') is not True:
        xbmc.log(f"[MyColorDialog] Settings.SetSettingValue({setting},{value}) failed: {resp}", xbmc.LOGERROR)
        return False
    return True


def clean_title(raw):
    # DialogTitle carries $VAR[1BlankSpace] (an invisible "1") as spacing; turn it back into a space
    raw = re.sub(r'\[COLOR=?00ffffff\]1\[/COLOR\]', ' ', raw or '', flags=re.I)
    # case tags would fight the Modern kicker's [UPPERCASE]
    raw = re.sub(r'\[/?(UPPERCASE|LOWERCASE|CAPITALIZE)\]', '', raw, flags=re.I)
    return re.sub(r'\s+', ' ', raw).strip()


def palette_name(path):
    # "madnox-(24-colors).xml" -> "Madnox", "material-design-(266-colors).xml" -> "Material design"
    base = os.path.splitext(os.path.basename(path or ''))[0]
    base = re.sub(r'-?\(.*\)$', '', base).replace('-', ' ').replace('_', ' ').strip()
    return base[:1].upper() + base[1:] if base else ''


class MyColorDialog(xbmcgui.WindowXMLDialog):
    def __init__(self, xmlFilename, scriptPath, color_file=None, setting=None):
        super().__init__(xmlFilename, scriptPath)
        self.color_file = color_file
        self.setting = setting if setting in KODI_SETTINGS else ""
        self._monitor_stop = False
        self._stop_event = threading.Event()  # wakes the watcher at once on close (Back)
        self._monitor_thread = None
        self._last_palette_path = ""
        self.active_panel_setting = ""

    def onInit(self):
        super().onInit()
        if not self.color_file:
            from_skin = xbmc.getInfoLabel("Skin.String(mycolorfile)")
            if from_skin:
                self.color_file = xbmcvfs.translatePath(from_skin)
            else:
                self.color_file = xbmcvfs.translatePath(DEFAULT_PALETTE)
        self._last_palette_path = self.color_file
        # Modern header: "Panel settings: Style" -> kicker "Panel settings", title "Style"
        title = clean_title(xbmc.getInfoLabel("Window(Home).Property(DialogTitle)"))
        kicker, _, name = title.partition(":")
        self.setProperty("PickerKicker", kicker.strip() if name else "")
        self.setProperty("PickerTitle", name.strip() if name else title)
        if self.setting:
            # Kodi setting mode: read/write through JSON-RPC, never Skin.SetString
            self.setProperty("EditSetting", self.setting)
            self.active_panel_setting = ""
            current = rpc_get(self.setting).lstrip("#").upper() or KODI_SETTINGS[self.setting][0]
            self.setProperty("ColorSelectedPicker", current)
            self.setProperty("SelectedColorNumOnly", current)
        else:
            param_name = xbmc.getInfoLabel("Window(Home).Property(ActiveControlPanelName)")
            self.active_panel_setting = param_name
            current_color = xbmc.getInfoLabel("Window(Home).Property(ActiveControlPanelNameValue)")
            if current_color:
                color_stripped = current_color.lstrip("#").upper() or "FFFFFFFF"
                self.setProperty("SelectedColorNumOnly", color_stripped)
                self.setProperty("ColorSelectedPicker", color_stripped)
            else:
                self.setProperty("ColorSelectedPicker", "Default")
        # Grid first: Kodi's <defaultcontrol> can't focus panel 6 while it's still empty, so focus it here,
        # on the colour in use when the palette has it (like Kodi's own picker)
        self.populate_colors()
        self.focus_current()
        xbmc.sleep(300)
        self.reset_sliders()
        self._monitor_stop = False
        self._stop_event.clear()
        self._monitor_thread = threading.Thread(target=self.monitor_mycolorfile)
        self._monitor_thread.start()

    def reset_sliders(self):
        try:
            cast(xbmcgui.ControlSlider, self.getControl(3015)).setPercent(100)
            cast(xbmcgui.ControlSlider, self.getControl(3200)).setPercent(0)
            cast(xbmcgui.ControlSlider, self.getControl(3201)).setPercent(0)
            cast(xbmcgui.ControlSlider, self.getControl(3202)).setPercent(0)
        except Exception as e:
            xbmc.log(f"[MyColorDialog] Failed to set slider percent: {e}", xbmc.LOGERROR)

    def focus_current(self):
        try:
            panel = cast(xbmcgui.ControlList, self.getControl(6))
            current = self.getProperty("ColorSelectedPicker").lstrip("#").upper()
            for i in range(panel.size()):
                if panel.getListItem(i).getProperty("Hex") == current:
                    panel.selectItem(i)
                    break
            self.setFocusId(6)
        except Exception as e:
            xbmc.log(f"[MyColorDialog] Failed to focus the palette: {e}", xbmc.LOGERROR)

    def populate_colors(self):
        if not self.color_file: return
        try:
            panel = cast(xbmcgui.ControlList, self.getControl(6))
            panel.reset()
            tree = ET.parse(self.color_file)
            root = tree.getroot()
            opaque = xbmc.getInfoLabel("$LOCALIZE[31659]")
            alpha = xbmc.getInfoLabel("$LOCALIZE[31426]")
            count = 0
            for color_el in root.findall('color'):
                color_name = color_el.get("name", "Unknown")
                color_hex = (color_el.text or "#FFFFFF").strip()
                hex_up = color_hex.lstrip("#").upper()
                list_item = xbmcgui.ListItem(label=color_name)
                list_item.setLabel2(color_hex)
                list_item.setProperty("SelectedColor", color_hex)
                list_item.setProperty("SelectedColorNumOnly", color_hex)
                # Modern: uppercase hex for the "in use" dot, name without "0% Transparent", alpha chip text
                list_item.setProperty("Hex", hex_up)
                list_item.setProperty("Name", re.sub(r'^\d+% Transparent ', '', color_name))
                try:
                    a = round(int(hex_up[:2], 16) / 2.55) if len(hex_up) == 8 else 100
                except ValueError:
                    a = 100
                list_item.setProperty("Alpha", opaque if a >= 100 else f"{alpha} {a}%")
                panel.addItem(list_item)
                count += 1
            self.setProperty("PaletteName", palette_name(self.color_file))
            self.setProperty("PaletteCount", str(count))
        except Exception as e:
            xbmc.log(f"[MyColorDialog] Error populating panel from '{self.color_file}': {e}", xbmc.LOGERROR)

    def save_kodi_setting(self, hex8):
        hex8 = hex8.lstrip("#").upper()
        if rpc_set(self.setting, hex8):
            self.setProperty("SelectedColorNumOnly", hex8)
            self.setProperty("ColorSelectedPicker", hex8)
            xbmcgui.Window(10000).setProperty(KODI_SETTINGS[self.setting][1], hex8)

    def onClick(self, controlId):
        if controlId == 6:
            panel = cast(xbmcgui.ControlList, self.getControl(6))
            item = panel.getSelectedItem()
            if item:
                color_hex = item.getProperty("SelectedColor") or "#FFFFFF"
                if not color_hex.startswith("#"): color_hex = "#" + color_hex
                self.setProperty("SelectedColor", color_hex)
                color_hex_num = (color_hex.lstrip("#") or "FFFFFF").upper()
                if self.setting:
                    self.save_kodi_setting(color_hex_num)
                    return
                self.setProperty("SelectedColorNumOnly", color_hex_num)
                self.setProperty("ColorSelectedPicker", color_hex_num)
                if self.active_panel_setting:
                    xbmc.executebuiltin(f"Skin.SetString({self.active_panel_setting},{color_hex_num})")
                    self.setProperty("ActiveControlPanelNameValue", color_hex_num)
                    self.sync_rgb_copy(color_hex_num)
        elif controlId == 3203:
            new_color = (xbmc.getInfoLabel("$VAR[Def_Percent_To_Hex_Color]").lstrip("#") or "FFFFFFFF").upper()
            if self.setting:
                # Kodi has its own opacity setting per subtitle colour, so the colour itself stays opaque
                self.save_kodi_setting("FF" + new_color[2:])
                return
            self.setProperty("SelectedColorNumOnly", new_color)
            self.setProperty("ActiveControlPanelNameValue", new_color)
            self.setProperty("ColorSelectedPicker", new_color)
        elif controlId == 3011:
            self.reset_sliders()
            if self.setting:
                self.save_kodi_setting(KODI_SETTINGS[self.setting][0])
        elif controlId == 3010 and self.setting:
            # Custom colour in Kodi setting mode (skin mode keeps the XML's Skin.SetString keyboard)
            current = self.getProperty("ColorSelectedPicker")
            value = xbmcgui.Dialog().input(xbmc.getInfoLabel("$LOCALIZE[31668]"), current, type=xbmcgui.INPUT_ALPHANUM)
            value = (value or "").strip().lstrip("#").upper()
            if not value:
                return
            if len(value) == 6:
                value = "FF" + value
            if re.fullmatch(r'[0-9A-F]{8}', value):
                self.save_kodi_setting(value)
            else:
                xbmcgui.Dialog().notification(xbmc.getInfoLabel("$LOCALIZE[31425]"), xbmc.getInfoLabel("$LOCALIZE[31669]"), xbmcgui.NOTIFICATION_WARNING, 4000)

    def onAction(self, action):
        # 92 = Back (remote / Backspace): close through our own close() so the watcher thread stops and the glass tint is synced
        if action in (9, 10, 92): self.close()
        else: super().onAction(action)

    def sync_rgb_copy(self, value=None):
        # Settings the skin draws as <its own alpha> + RGB keep an alpha-less copy (see RGB_COPIES).
        # value: the colour just written (Skin.SetString is queued, so reading it back right away can be stale)
        target = RGB_COPIES.get(self.active_panel_setting)
        if not target:
            return
        if value is None:
            value = xbmc.getInfoLabel(f"Skin.String({self.active_panel_setting})")
        value = value.lstrip("#").upper()
        if re.fullmatch(r"[0-9A-F]{8}", value):
            if xbmc.getInfoLabel(f"Skin.String({target})") != value[2:]:
                xbmc.executebuiltin(f"Skin.SetString({target},{value[2:]})")
        elif xbmc.getInfoLabel(f"Skin.String({target})"):
            xbmc.executebuiltin(f"Skin.Reset({target})")

    def close(self):
        self.sync_rgb_copy()
        self._monitor_stop = True
        self._stop_event.set()
        if self._monitor_thread: self._monitor_thread.join(2.0)
        super().close()

    def monitor_mycolorfile(self):
        monitor = xbmc.Monitor()
        while not self._monitor_stop:
            if self._stop_event.wait(1.2) or monitor.abortRequested():
                break
            current_path = xbmc.getInfoLabel("Skin.String(mycolorfile)")
            current_path = xbmcvfs.translatePath(current_path) if current_path else xbmcvfs.translatePath(DEFAULT_PALETTE)
            if current_path != self._last_palette_path:
                self._last_palette_path = current_path
                self.color_file = current_path
                self.populate_colors()
            if self.active_panel_setting:
                current_setting = (xbmc.getInfoLabel(f"Skin.String({self.active_panel_setting})").lstrip("#").upper() or "Default")
                if self.getProperty("ColorSelectedPicker") != current_setting:
                    self.setProperty("ColorSelectedPicker", current_setting)
                # keeps the copy right while the picker is open (Apply / Custom colour / Default write from the XML)
                self.sync_rgb_copy()

# --- MODULE ENTRY POINT ---
def run(params):
    xml_file = "Custom_1104_DialogOverlayColorPicker.xml"
    addon_path = xbmcvfs.translatePath("special://home/addons/skin.madnox/16x9/")
    color_file_arg = params.get('colorfile')
    if color_file_arg:
        color_file_arg = xbmcvfs.translatePath(color_file_arg)
    setting = params.get('setting', '').strip()
    setting = setting if setting in KODI_SETTINGS else ""
    # Set before the window loads so the XML (Window(Home).Property(ColorPickerSetting)) is right from the first frame
    home = xbmcgui.Window(10000)
    home.setProperty("ColorPickerSetting", setting)
    dialog = MyColorDialog(xml_file, addon_path, color_file=color_file_arg, setting=setting)
    dialog.doModal()
    del dialog
    home.clearProperty("ColorPickerSetting")
