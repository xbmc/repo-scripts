# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from jurialmunkey.ftools import cached_property
from resources.lib.scriptwindow.controller import ScriptWindowController, ScriptWindowFile
from resources.lib.skinsettings.definition import GroupDialogDefinition, GroupListDefinition, SkinSettingsDefinition
from resources.lib.skinsettings.dialog import SkinSettingsDialog
from resources.lib.skinsettings.state import SkinSettingsViewState
from resources.lib.skinsettings.template import (
    GroupDialogTemplate,
    GroupDialogWindowTemplate,
    GroupListTemplate,
    get_skinsettings_template,
)
from resources.lib.skinsettings.window import (
    SkinSettingsGroupDialogWindow,
    SkinSettingsGroupListWindow,
    SkinSettingsWindow,
)


class SkinSettingsWindowFile(ScriptWindowFile):
    basefolder = 'special://profile/addon_data/script.skinvariables/skinsettings/'
    filename = 'script-skinvariables-skinsettings-generated.xml'

    def __init__(self, folder, definition):
        super().__init__(folder)
        self.definition = definition

    def get_template(self):
        return get_skinsettings_template(self.folder, self.definition)


class GroupListWindowFile(SkinSettingsWindowFile):
    """Settings window of the group list modes, whose group list is written with the window."""

    def get_template(self):
        return GroupListTemplate(self.folder, self.definition)


class GroupDialogWindowFile(GroupListWindowFile):
    """Settings window of the dialog group mode, which the skin must supply a template for."""

    def get_template(self):
        return GroupDialogWindowTemplate(self.folder, self.definition)


class SkinSettingsDialogFile(SkinSettingsWindowFile):
    """Dialog of a group in the dialog group mode, which the skin must supply a template for."""

    filename_format = 'script-skinvariables-skinsettings-dialog-{}-generated.xml'

    def __init__(self, folder, definition, group):
        super().__init__(folder, definition)
        self.group = group

    @classmethod
    def get_filename(cls, group):
        # The definition gives the group keys, which can hold characters that file names cannot, so the rank names it.
        return cls.filename_format.format(group.rank)

    @property
    def filename(self):
        return self.get_filename(self.group)

    def get_template(self):
        return GroupDialogTemplate(self.folder, self.definition, self.group)


class DefinitionWindowController(ScriptWindowController):
    """Controller of a window that shows the items of a skin settings definition."""

    window_file_class = SkinSettingsWindowFile

    def get_window_file(self, folder):
        return self.window_file_class(folder, self.definition)

    def get_window_kwargs(self):
        return {'definition': self.definition}


class SkinSettingsDialogController(DefinitionWindowController):
    """Writes the dialog of a group in the dialog group mode when the group first opens, and builds it for the settings
    window, which shows it. The dialog is written once each time the settings run, so it follows the definition.
    """

    window_file_class = SkinSettingsDialogFile
    window_class = SkinSettingsDialog

    def __init__(self, definition, group):
        self.definition = definition
        self.group = group
        self.is_written = False

    def get_window_file(self, folder):
        return self.window_file_class(folder, self.definition, self.group)

    def get_filename(self):
        return self.window_file_class.get_filename(self.group)

    def write(self):
        if self.is_written:
            return
        super().write()
        self.is_written = True

    def get_window(self, **kwargs):
        self.write()
        return super().get_window(**kwargs)


class SkinSettingsController(DefinitionWindowController):
    window_class = SkinSettingsWindow
    definition_class = SkinSettingsDefinition

    def __init__(self, filepath):
        self.filepath = filepath

    @cached_property
    def definition(self):
        return self.definition_class(self.filepath)

    def get_view_state(self):
        """View of the newly opened window."""
        return SkinSettingsViewState()

    def run(self):
        # Kodi keeps the window open when the skin reloads so the window restores its own view.
        self.write()
        return self.show(view_state=self.get_view_state())


class SkinSettingsGroupListController(SkinSettingsController):
    """Settings window whose groups are listed in a group list placed by the skin."""

    window_class = SkinSettingsGroupListWindow
    window_file_class = GroupListWindowFile
    definition_class = GroupListDefinition


class SkinSettingsGroupDialogController(SkinSettingsGroupListController):
    """Settings window that opens the settings of a clicked group in a separate dialog. The skin supplies both."""

    window_class = SkinSettingsGroupDialogWindow
    window_file_class = GroupDialogWindowFile
    definition_class = GroupDialogDefinition

    @cached_property
    def dialog_controllers(self):
        """Controllers of the group dialogs by group key."""
        return self.get_dialog_controllers()

    def get_dialog_controllers(self):
        return {
            group.key: SkinSettingsDialogController(self.definition, group)
            for group in self.definition.ordered_groups
        }

    def get_window_kwargs(self):
        return {**super().get_window_kwargs(), 'dialog_controllers': self.dialog_controllers}


# Controllers by the groups param. Group labels are shown in the settings list when the param is not given.
GROUP_CONTROLLER_CLASSES = {
    'list': SkinSettingsGroupListController,
    'dialog': SkinSettingsGroupDialogController,
}


def run_skinsettings(run_skinsettings, groups=None, **kwargs):
    GROUP_CONTROLLER_CLASSES.get(groups, SkinSettingsController)(run_skinsettings).run()
