# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from json import loads
from jurialmunkey.ftools import cached_property
from jurialmunkey.futils import load_filecontent
from resources.lib.skinsettings.grouplist import DialogGroup, GroupClickButton, GroupListControl, ListedGroup
from resources.lib.skinsettings.items import (
    ButtonSetting,
    DefinitionEntries,
    RadioButtonSetting,
    SkinSettingsCategory,
    SkinSettingsGroup,
    link_settings,
)
from resources.lib.skinsettings.search import SearchDisabled, get_search


class SkinSettingsDefinition:
    setting_classes = {
        'button': ButtonSetting,
        'radiobutton': RadioButtonSetting,
    }
    group_class = SkinSettingsGroup

    def __init__(self, filepath):
        self.filepath = filepath

    @cached_property
    def meta(self):
        return self.get_meta()

    def get_meta(self):
        return loads(str(load_filecontent(self.filepath)))

    def get_entries(self, section):
        return enumerate(DefinitionEntries(self.meta.get(section, {})).entries)

    @cached_property
    def search(self):
        return self.get_search()

    def get_search(self):
        if 'search' not in self.meta:
            return SearchDisabled()
        return get_search(self.meta['search'])

    @cached_property
    def categories(self):
        return self.get_categories()

    def get_categories(self):
        search_categories = self.search.categories
        offset = len(search_categories)
        return search_categories + [
            SkinSettingsCategory(key, meta, rank + offset)
            for rank, (key, meta) in self.get_entries('categories')
        ]

    @cached_property
    def categories_by_key(self):
        return {category.key: category for category in self.categories}

    @cached_property
    def groups(self):
        return self.get_groups()

    def get_groups(self):
        return [
            self.group_class(key, meta, rank, self.categories_by_key[meta['category']], self.search)
            for rank, (key, meta) in self.get_entries('groups')
        ]

    @cached_property
    def groups_by_key(self):
        return {group.key: group for group in self.groups}

    @cached_property
    def settings(self):
        return self.get_settings()

    def get_settings(self):
        return link_settings([
            self.setting_classes[meta['control']](key, meta, rank, self.groups_by_key[meta['group']], self.search)
            for rank, (key, meta) in self.get_entries('settings')
        ])

    @cached_property
    def search_labels(self):
        """Hidden labels holding the text that the search matches for each setting."""
        return self.get_search_labels()

    def get_search_labels(self):
        return self.search.get_search_labels(self.settings)

    @cached_property
    def layout(self):
        """Search controls, then group labels followed by their settings, ordered by category, group and setting."""
        return self.get_layout()

    def get_layout(self):
        return self.search.list_items + sorted(self.groups + self.settings, key=lambda item: item.order)

    @cached_property
    def ordered_settings(self):
        """Settings in the order they appear in the settings list."""
        return self.get_ordered_settings()

    def get_ordered_settings(self):
        return sorted(self.settings, key=lambda setting: setting.order)

    @cached_property
    def controls(self):
        return self.get_controls()

    def get_control_items(self):
        return self.categories + self.search.list_items + self.search.placed_items + self.groups + self.settings

    def get_controls(self):
        return {item.control_id: item for item in self.get_control_items()}


class GroupListDefinition(SkinSettingsDefinition):
    """Definition whose groups are listed in a group list placed by the skin rather than labelled in the settings."""

    group_class = ListedGroup

    @cached_property
    def group_list(self):
        return GroupListControl()

    @cached_property
    def group_click(self):
        return GroupClickButton()

    @cached_property
    def ordered_groups(self):
        """Groups with settings in the order their settings appear in the settings list. Groups without settings are
        never in view so the group list leaves them out."""
        return self.get_ordered_groups()

    def get_ordered_groups(self):
        # Reading the settings adds them to their groups, which the group list items need.
        return tuple(dict.fromkeys(setting.group for setting in self.ordered_settings))

    @cached_property
    def group_views(self):
        """Off-screen lists of the settings in view for each group."""
        return self.get_group_views()

    def get_group_views(self):
        return [group.view for group in self.ordered_groups]

    @cached_property
    def group_list_items(self):
        """Static items of the group list, in the order the list shows them."""
        return self.get_group_list_items()

    def get_group_list_items(self):
        return [
            item
            for group in self.ordered_groups
            for item in group.list_items
        ]

    def get_layout(self):
        return self.search.list_items + self.ordered_settings

    def get_control_items(self):
        items = self.categories + self.search.list_items + self.search.placed_items + self.settings
        return items + [self.group_list, self.group_click]


class GroupDialogDefinition(GroupListDefinition):
    """Definition of the dialog group mode, whose groups show their settings in a dialog or act as their setting."""

    group_class = DialogGroup
