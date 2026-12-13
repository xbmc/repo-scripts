# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from itertools import product
import xbmc
from jurialmunkey.ftools import cached_property
from resources.lib.skinsettings.items import PROPERTY_PREFIX, SkinSettingsGroup, get_label_info


# Kodi keeps clicks on 2 to 4 from scripts and the template removes 7 to 18, so the group list avoids both.
GROUP_LIST_ID = 21
SETTINGS_LIST_ID = 5
# Container and control infolabels do not find controls with negative ids, so the generated ids are positive.
GROUP_VIEW_ID_START = 410000
GROUP_CLICK_ID = 420000
GROUP_PROPERTY_PREFIX = f'{PROPERTY_PREFIX}.Group'
GROUP_LABEL_PROPERTY = f'{GROUP_PROPERTY_PREFIX}.Label'
GROUP_DESCRIPTION_PROPERTY = f'{GROUP_PROPERTY_PREFIX}.Description'
GROUP_ICON_PROPERTY = f'{GROUP_PROPERTY_PREFIX}.Icon'
GROUP_KEY_INFOLABEL = f'Container({GROUP_LIST_ID}).ListItem.Property(Key)'


class ListedGroup(SkinSettingsGroup):
    """Group listed in the group list rather than labelled in the settings list. Its settings show while selected."""

    @property
    def icon(self):
        """Icon of the group's item in the group list."""
        return str(self.meta.get('icon', ''))

    @property
    def header_properties(self):
        """Window properties that label the settings of the group when they show apart from the group list."""
        return {
            GROUP_LABEL_PROPERTY: self.label_text,
            GROUP_DESCRIPTION_PROPERTY: self.description_text,
            GROUP_ICON_PROPERTY: self.icon,
        }

    @cached_property
    def selected_condition(self):
        return self.get_selected_condition()

    def get_selected_condition(self):
        # The settings follow the group list in the same window without the script setting a property.
        return f'String.IsEqual({GROUP_KEY_INFOLABEL},{self.key})'

    def get_setting_visible(self, setting):
        return f'[{setting.available}] + [{self.selected_condition}]'

    @cached_property
    def view(self):
        """Off-screen list of the group's settings that Kodi fills with those in view."""
        return GroupView(self)

    @cached_property
    def list_items(self):
        """Static items of the group list for the group."""
        return self.get_list_items()

    def get_list_items(self):
        return [GroupListItem(self)]


class DialogGroup(ListedGroup):
    """Group of the dialog group mode. Its settings show in a dialog written for the group, which holds no others.

    A group that allows it acts as its setting when its definition has only that setting. Clicking the group runs the
    setting in place of opening its settings, and its group list item carries the setting's type, secondary label and
    state.
    """

    def get_setting_visible(self, setting):
        return setting.available

    @cached_property
    def is_direct(self):
        return self.get_is_direct()

    def get_is_direct(self):
        return bool(self.meta.get('direct', False)) and len(self.settings) == 1 and self.settings[0].can_act_directly

    @property
    def direct_setting(self):
        return self.settings[0]

    def get_list_items(self):
        if not self.is_direct:
            return super().get_list_items()
        flag_states = [flag.states for flag in self.direct_setting.direct_flags]
        return [DirectGroupListItem(self, states) for states in product(*flag_states)]


class GroupView:
    """Off-screen list written for a group with an item for each of its settings, shown while the setting is in view.

    Kodi counts and labels the settings in view, which the group list items read. A hidden container stops updating its
    items, so the list is placed outside the window instead.
    """

    control_id_start = GROUP_VIEW_ID_START
    separator = ' / '

    def __init__(self, group):
        self.group = group

    @property
    def control_id(self):
        return self.control_id_start + self.group.rank

    @cached_property
    def in_view_condition(self):
        """Condition for any setting of the group to be in view."""
        return self.get_in_view_condition()

    def get_in_view_condition(self):
        return f'Integer.IsGreater(Container({self.control_id}).NumItems,0)'

    def get_label_info(self, position):
        prefix = f',{self.separator}' if position else ''
        return f'$INFO[Container({self.control_id}).ListItemAbsolute({position}).Label{prefix}]'

    @cached_property
    def label2(self):
        """Labels of the settings in view, which the group list item shows as its secondary label."""
        return self.get_label2()

    def get_label2(self):
        return ''.join(self.get_label_info(position) for position in range(len(self.group.settings)))

    @cached_property
    def items(self):
        return self.get_items()

    def get_items(self):
        return [GroupViewItem(setting) for setting in self.group.settings]


class StaticItem:
    """Static list item that the template writes. Tags are (tag, text, attrib) in the order they are written."""

    @cached_property
    def tags(self):
        return self.get_tags()

    def get_tags(self):
        raise NotImplementedError


class GroupViewItem(StaticItem):
    """Item of a group view for a setting, shown while the setting is in view whichever group is selected."""

    def __init__(self, setting):
        self.setting = setting

    def get_tags(self):
        return [
            ('label', get_label_info(self.setting.label), {}),
            ('visible', self.setting.available, {}),
        ]


class GroupListItem(StaticItem):
    """Item of the group list for a group, shown while any of its settings are in view.

    Kodi runs the clicks of static items itself rather than passing them to the script, so the item clicks the hidden
    button of the group list, which does reach the script.
    """

    def __init__(self, group):
        self.group = group

    def get_visible_conditions(self):
        return self.group.visible_conditions + [self.group.view.in_view_condition]

    @cached_property
    def visible(self):
        return self.get_visible()

    def get_visible(self):
        return ' + '.join(f'[{condition}]' for condition in self.get_visible_conditions())

    def get_properties(self):
        return {
            'Key': self.group.key,
            'Category': self.group.category.key,
            'CategoryLabel': get_label_info(self.group.category.label),
            'Description': get_label_info(self.group.description),
        }

    def get_tags(self):
        return [
            ('label', get_label_info(self.group.label), {}),
            ('label2', self.group.view.label2, {}),
            ('icon', self.group.icon, {}),
            *[('property', value, {'name': name}) for name, value in self.get_properties().items()],
            ('onclick', f'SendClick({GROUP_CLICK_ID})', {}),
            ('visible', self.visible, {}),
        ]


class DirectGroupListItem(GroupListItem):
    """Item of a direct group for one state of each flag of its setting, shown while those states hold.

    The items of a group sit next to each other so the group list keeps its selection when the setting changes state.
    """

    def __init__(self, group, states):
        super().__init__(group)
        self.states = states

    @property
    def setting(self):
        return self.group.direct_setting

    def get_visible_conditions(self):
        return super().get_visible_conditions() + [state.condition for state in self.states if state.condition]

    def get_properties(self):
        return {
            **super().get_properties(),
            'SettingType': self.setting.template,
            'SettingLabel2': get_label_info(self.setting.label2),
            **{state.name: state.value for state in self.states},
        }


class GroupClickButton:
    """Hidden button that the group list items click so the script can open the selected group."""

    control_id = GROUP_CLICK_ID

    def onfocus(self, window):
        pass

    def onclick(self, window):
        window.click_group()


class GroupListControl:
    """List placed by the skin that Kodi fills with the groups in view. Shows the settings of the selected one.

    Kodi keeps the Python object of the control after a skin reload frees the control it points at. Calls that Kodi
    sends to the control by id still reach the new control, so the selection is set through the control object, but
    the items are read from Kodi's infolabels for the list.
    """

    control_id = GROUP_LIST_ID
    size_infolabel = f'Container({GROUP_LIST_ID}).NumItems'

    @staticmethod
    def get_key(position):
        return xbmc.getInfoLabel(f'Container({GROUP_LIST_ID}).ListItemAbsolute({position}).Property(Key)')

    @property
    def size(self):
        return int(xbmc.getInfoLabel(self.size_infolabel))

    def get_position(self, key):
        """Position of the group in the list, or else of the first group."""
        return next((position for position in range(self.size) if self.get_key(position) == key), 0)

    def select(self, window, key):
        window.getControl(self.control_id).selectItem(self.get_position(key))

    def onfocus(self, window):
        window.show_group()

    def onaction(self, window):
        # Kodi moves the list selection before passing the action to the script.
        window.show_group()
