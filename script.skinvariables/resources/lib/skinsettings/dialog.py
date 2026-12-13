# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from resources.lib.scriptwindow.window import CLOSE_ACTIONS, ScriptDialog
from resources.lib.skinsettings.state import FocusedViewState
from resources.lib.skinsettings.window import SettingsListMixin


class SkinSettingsDialog(SettingsListMixin, ScriptDialog):
    """Dialog that shows the settings of the group opened from the settings window of the dialog group mode.

    The settings window gives the dialog the view properties that the visibility of its settings reads, so the dialog
    shows the opened group as soon as it initialises. The dialog keeps the last focused control so that a new dialog
    opened after a skin reload can focus it again.
    """

    def __init__(self, *args, properties=None, view_state=None, onclose=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.properties = properties
        # Focus on the default control can reach the dialog before it initialises, so the view to restore is kept apart.
        self.initial_view_state = view_state
        self.view_state = view_state
        self.onclose = onclose
        self.set_properties(properties)

    def onInit(self):
        self.initial_view_state.apply(self)

    def onFocus(self, control_id):
        self.view_state = FocusedViewState(control_id)
        super().onFocus(control_id)

    def onAction(self, action):
        super().onAction(action)
        if action.getId() not in CLOSE_ACTIONS:
            return
        self.onclose()
