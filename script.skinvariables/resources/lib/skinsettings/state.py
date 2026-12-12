# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
import xbmc
from jurialmunkey.ftools import cached_property


class ControlFocus:
    """Focuses a control of a window, asking again until the window reports it focused or the timeout passes.

    Kodi refuses to focus hidden controls and only shows the controls of newly set window properties once it next
    draws the window. The conditions that scripts evaluate are cached until a frame is drawn, so focusing a control
    that the properties show also lets the script evaluate them again. Kodi evaluates script conditions against the
    topmost dialog rather than the window, so focus is read from the window itself.
    """

    interval = 0.02
    timeout = 1

    def __init__(self, window, control_id):
        self.window = window
        self.control_id = control_id

    @cached_property
    def attempts(self):
        return int(self.timeout / self.interval)

    @property
    def is_focused(self):
        return self.window.getFocusId() == self.control_id

    def focus(self):
        monitor = xbmc.Monitor()
        for _ in range(self.attempts):
            self.window.setFocusId(self.control_id)
            if monitor.waitForAbort(self.interval) or self.is_focused:
                return


class SkinSettingsViewState:
    """View of newly opened settings. The skin decides the category and focus."""

    def apply(self, window):
        pass


class FocusedViewState(SkinSettingsViewState):
    """View that focuses a control when the window initialises, such as the last focused setting of a dialog."""

    def __init__(self, focus_id):
        self.focus_id = focus_id

    def apply(self, window):
        ControlFocus(window, self.focus_id).focus()


class SavedViewState(SkinSettingsViewState):
    """View saved when a setting is clicked. The settings show it again with focus on the setting when the window
    initialises, such as after a skin reload."""

    def __init__(self, category, query, tag, properties, focus_id):
        self.category = category
        self.query = query
        self.tag = tag
        self.properties = properties
        self.focus_id = focus_id

    def apply(self, window):
        window.restore_view(self.category, self.query, self.tag, self.properties)
        window.restore_focus(self.category, self.focus_id)


class GroupSavedViewState(SavedViewState):
    """Saved view of a settings window with a group list, which selects the saved group again."""

    def __init__(self, *args, group=''):
        super().__init__(*args)
        self.group = group
