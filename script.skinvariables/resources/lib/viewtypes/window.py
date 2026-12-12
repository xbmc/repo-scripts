# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
import xbmcvfs
from jurialmunkey.ftools import cached_property
from resources.lib.scriptwindow.controller import ScriptWindowController, ScriptWindowFile
from resources.lib.scriptwindow.window import ScriptDialog
from resources.lib.viewtypes.common import ADDON
from resources.lib.viewtypes.windowitems import NO_CONTROL, VIEW_LIST_ID


class ViewTypesWindowFile(ScriptWindowFile):
    """The skin's window file for the viewtype selector dialog. Used as it is since the dialog fills its lists."""

    filename = 'script-skinvariables-viewtypes.xml'


class ViewTypesDialog(ScriptDialog):
    """Lists the views offered for the content. Clicking a view chooses it and closes the dialog.

    With a group list, the views of the selected group fill the view list. The group with the current view is selected
    when the dialog opens and the current view is selected in the view list, which is focused.
    """

    def __init__(self, *args, layout=None, **kwargs):
        self.layout = layout
        # Position of the group whose views fill the view list.
        self.group_position = layout.start_position
        self.choice = None

    @property
    def controls(self):
        return self.layout.controls

    @property
    def group(self):
        return self.layout.groups[self.group_position]

    def onInit(self):
        self.set_properties(self.layout.properties)
        self.layout.show_groups(self)
        self.fill_views()
        self.layout.view_list.select(self, self.group.start_position)
        self.setFocusId(VIEW_LIST_ID)

    def onAction(self, action):
        super().onAction(action)
        self.controls.get(self.getFocusId(), NO_CONTROL).onaction(self)

    def fill_views(self):
        self.layout.view_list.fill(self, self.group.views)

    def show_group(self, position):
        """Fill the view list with the views of the group at the position when another group is selected.

        The position is below zero when Kodi focuses the group list before onInit fills it.
        """
        if position < 0 or position == self.group_position:
            return
        self.group_position = position
        self.fill_views()

    def choose_view(self, position):
        self.choice = self.group.views[position].source
        self.close()


class ViewTypesWindowController(ScriptWindowController):
    """Shows the viewtype selector dialog from the skin's window file without writing a generated file."""

    window_file_class = ViewTypesWindowFile
    window_class = ViewTypesDialog

    def __init__(self, layout):
        self.layout = layout

    @cached_property
    def available(self):
        """Whether every skin folder has the window file for the dialog."""
        return self.get_available()

    def get_available(self):
        return all(
            xbmcvfs.exists(f'special://skin/{folder}/{self.window_file_class.filename}')
            for folder in self.folders
        )

    def get_scriptpath(self):
        return ADDON.getAddonInfo('path')

    def get_window_kwargs(self):
        return {'layout': self.layout}

    def get_result(self, window):
        return window.choice

    def run(self):
        return self.show()
