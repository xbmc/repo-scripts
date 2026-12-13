# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
import xbmc
import xbmcgui
from jurialmunkey.ftools import cached_property
from resources.lib.scriptwindow.window import CLOSE_ACTIONS, ScriptWindow, ScriptWindowMixin
from resources.lib.skinsettings.grouplist import (
    GROUP_CLICK_ID,
    GROUP_KEY_INFOLABEL,
    GROUP_LIST_ID,
    SETTINGS_LIST_ID,
)
from resources.lib.skinsettings.items import CATEGORY_LABEL_PROPERTY, CATEGORY_PROPERTY
from resources.lib.skinsettings.search import SettingsSearch, SettingsTags, SettingsVisibility
from resources.lib.skinsettings.state import (
    ControlFocus,
    GroupSavedViewState,
    SavedViewState,
    SkinSettingsViewState,
)


DESCRIPTION_CONTROL_ID = 6


class SettingsListMixin(ScriptWindowMixin):
    """Passes focus and clicks to the items of a definition and shows the description of the focused item."""

    def __init__(self, *args, definition=None, **kwargs):
        self.definition = definition

    @property
    def controls(self):
        return self.definition.controls

    def set_description(self, text):
        self.getControl(DESCRIPTION_CONTROL_ID).setText(text)


class SettingsWindowMixin(SettingsListMixin):
    """Lists settings from a definition and searches them. Subclasses arrange the view."""

    def __init__(self, *args, view_state=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.view_state = view_state
        self.search_query = ''
        self.search_tag = ''

    def get_text(self, control_id):
        return self.getControl(control_id).getText()

    def set_text(self, control_id, text):
        self.getControl(control_id).setText(text)

    @property
    def settings_search(self):
        raise NotImplementedError

    def update_search(self):
        self.set_properties(self.settings_search.properties)

    def set_search(self, query):
        self.search_query = query
        self.update_search()
        self.change_search()

    def set_tag(self, tag):
        self.search_tag = tag
        self.update_search()
        self.change_search()

    def change_search(self):
        """React to a new search, tag or search scope."""
        self.definition.search.onchangesearch(self)

    def clear_search(self):
        self.search_query = ''
        self.search_tag = ''
        self.update_search()

    def restore_search(self, query, tag):
        """Show the search without the search mode reacting to it as a new search."""
        self.search_query = query
        self.search_tag = tag
        self.update_search()
        self.definition.search.onrestore(self)

    def choose_tag(self, heading):
        # Selecting the search view first lets the tags reflect the settings that the search shows.
        self.definition.search.onchoosetag(self)
        tag_settings = self.definition.search.get_tag_settings(self, self.definition.settings)
        tags = SettingsTags(self.settings_search, tag_settings, self.window_id)
        position = xbmcgui.Dialog().select(heading, tags.labels, preselect=tags.preselect)
        if position == -1:
            return
        self.set_tag(tags.get_tag(position))

    @cached_property
    def window_id(self):
        """Id of this window. Read on first use when this window is active, which dialogs over it do not change."""
        return self.get_window_id()

    def get_window_id(self):
        return xbmcgui.getCurrentWindowId()

    def onInit(self):
        self.view_state.apply(self)


class SkinSettingsWindow(SettingsWindowMixin, ScriptWindow):
    """Settings window that shows the settings of the selected category."""

    saved_view_class = SavedViewState

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Kodi runs the queued callbacks while the restore waits for focus, including the focus events of the restore.
        self.is_restoring = False
        # Control focused by the last restore, whose later focus events still come from the restore.
        self.restored_focus_id = None

    @property
    def category(self):
        """Key of the selected category."""
        return self.getProperty(CATEGORY_PROPERTY)

    def get_category_properties(self, key):
        # A view saved before any category had focus has no category to label.
        category = self.definition.categories_by_key.get(key)
        return {CATEGORY_PROPERTY: key, CATEGORY_LABEL_PROPERTY: category.label_text if category else ''}

    def set_category(self, key):
        # Returning focus to the selected category is not a change so the search mode decides whether it keeps the
        # search.
        if self.category == key:
            self.definition.search.onreturncategory(self)
            return
        self.set_properties(self.get_category_properties(key))
        self.definition.search.onchangecategory(self)

    @property
    def settings_search(self):
        return SettingsSearch(self.search_query, self.search_tag)

    def restore_view(self, category, query, tag, properties):
        # Sets the category directly because changing it would clear the search that the view restores.
        self.set_properties({**properties, **self.get_category_properties(category)})
        self.restore_search(query, tag)

    def get_restored_category_ids(self, category):
        # The category list returns focus to the category it last focused, which Kodi sets to its first category when
        # the window initialises after a skin reload, so the restored category is focused first. A view saved before
        # any category had focus has no category to focus.
        categories = self.definition.categories_by_key
        return [categories[category].control_id] if category in categories else []

    def restore_controls(self):
        """Restore the state of controls that the restored view shows, once Kodi has drawn it."""

    def restore_focus(self, category, focus_id):
        """Focus the restored category, restore the controls it shows, then focus the control of the restored view."""
        self.is_restoring = True
        for control_id in self.get_restored_category_ids(category):
            ControlFocus(self, control_id).focus()
        # Focusing the category waits for Kodi to draw the restored view, so controls that it fills from conditions,
        # such as the group list, have their items when they are restored.
        self.restore_controls()
        ControlFocus(self, focus_id).focus()
        self.is_restoring = False
        self.restored_focus_id = focus_id

    def pass_restored_focus(self, control_id):
        """Whether the focus event comes from restoring the view. Focus on any other control ends the restore."""
        if self.is_restoring:
            return True
        if control_id != self.restored_focus_id:
            self.restored_focus_id = None
        return control_id == self.restored_focus_id

    def get_state_properties(self):
        """Window properties of the view that a saved view restores."""
        return self.definition.search.get_state_properties(self)

    def get_saved_view_kwargs(self):
        return {}

    def get_saved_view(self, focus_id):
        return self.saved_view_class(
            self.category,
            self.search_query,
            self.search_tag,
            self.get_state_properties(),
            focus_id,
            **self.get_saved_view_kwargs(),
        )

    def save_view(self, control_id):
        """Save the view that the window shows again when it initialises, such as after a skin reload."""
        self.view_state = self.get_saved_view(control_id)

    def onClick(self, control_id):
        # Skin reloads start from a click. Kodi focuses its first category when the window initialises after a
        # reload, so the view is saved here before that focus can change the category.
        self.save_view(control_id)
        super().onClick(control_id)

    def onFocus(self, control_id):
        # The restored view is already set, which focus events from restoring it would change, such as the category
        # clearing the restored search or the group list showing a group before the groups are listed again.
        if self.pass_restored_focus(control_id):
            return
        super().onFocus(control_id)


class SkinSettingsGroupListWindow(SkinSettingsWindow):
    """Settings window with a group list placed by the skin. Only the settings of the selected group show.

    Kodi fills the group list with the groups in view from the static items that the template writes, and keeps the
    selected group selected while it stays in view. The script reads the selected group from the list when it needs it.
    """

    saved_view_class = GroupSavedViewState

    @property
    def group_list(self):
        return self.definition.group_list

    @property
    def group(self):
        """Key of the selected group. Empty while the group list has no groups."""
        return xbmc.getInfoLabel(GROUP_KEY_INFOLABEL)

    @property
    def selected_group(self):
        return self.definition.groups_by_key[self.group]

    def show_group(self):
        """Show the description of the selected group."""
        if not self.group:
            return
        self.set_description(self.selected_group.description)

    def open_group(self):
        """Move to the settings of the selected group."""
        self.setFocusId(SETTINGS_LIST_ID)

    def click_group(self):
        self.show_group()
        self.open_group()

    def get_saved_view_kwargs(self):
        return {'group': self.group}

    def restore_controls(self):
        # Restoring the controls is part of applying the saved view, which is the view state of the window.
        self.group_list.select(self, self.view_state.group)

    def save_view(self, control_id):
        # Group list items click a hidden button, which cannot take focus, so the view focuses the group list instead.
        super().save_view(GROUP_LIST_ID if control_id == GROUP_CLICK_ID else control_id)

    def onAction(self, action):
        super().onAction(action)
        # Close actions that reach here have closed the window, whose group list can no longer be read.
        if action.getId() in CLOSE_ACTIONS or self.getFocusId() != GROUP_LIST_ID:
            return
        self.group_list.onaction(self)


class SkinSettingsGroupDialogWindow(SkinSettingsGroupListWindow):
    """Group list window that opens the settings of a clicked group in a separate dialog supplied by the skin.

    The dialog of each group is written when the group first opens and holds only its settings. It is shown without
    waiting for it to close, so the window keeps running the callbacks of both, and is given the properties that the
    conditions of its settings and its header read. A skin reload closes the dialog and initialises the window again,
    which restores its view and then opens a new dialog on the same group.

    Groups that act as their setting run it when clicked in place of opening their settings.
    """

    def __init__(self, *args, dialog_controllers=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.dialog_controllers = dialog_controllers
        # Dialog of the opened group and its controller until the dialog is closed.
        self.settings_dialog = None
        self.dialog_controller = None

    def get_dialog_properties(self):
        return {
            **self.settings_search.properties,
            **self.get_category_properties(self.category),
            **self.definition.search.get_view_properties(self),
            **self.selected_group.header_properties,
        }

    def show_dialog(self, dialog_controller, properties, view_state):
        self.dialog_controller = dialog_controller
        self.settings_dialog = dialog_controller.get_window(
            properties=properties,
            view_state=view_state,
            onclose=self.close_dialog,
        )
        self.settings_dialog.show()

    def run_direct(self, group):
        group.direct_setting.run_direct(SettingsVisibility(group.settings, self.window_id))

    def open_group(self):
        group = self.selected_group
        if group.is_direct:
            self.run_direct(group)
            return
        self.show_dialog(self.dialog_controllers[group.key], self.get_dialog_properties(), SkinSettingsViewState())

    def reopen_dialog(self):
        """Open a new dialog on the settings and focus of the dialog that the skin reload closed."""
        dialog = self.settings_dialog
        dialog.close()
        self.show_dialog(self.dialog_controller, dialog.properties, dialog.view_state)

    def close_dialog(self):
        self.settings_dialog = None
        self.dialog_controller = None

    def onInit(self):
        super().onInit()
        if self.settings_dialog is None:
            return
        self.reopen_dialog()

    def onAction(self, action):
        # The dialog takes the actions while it is open, but Kodi passes the select action that opened it after the
        # click. Kodi reads the infolabels of the group list from the dialog by then, so the list cannot be read.
        if self.settings_dialog is not None:
            return
        super().onAction(action)
