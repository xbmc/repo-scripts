# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from xbmcgui import ListItem
from jurialmunkey.ftools import cached_property
from resources.lib.viewtypes.items import ViewTypesGroup


VIEW_LIST_ID = 6
GROUP_LIST_ID = 3

PROPERTY_PREFIX = 'SkinVariables.ViewTypes'
HEADER_PROPERTY = f'{PROPERTY_PREFIX}.Header'
CURRENT_VIEWID_PROPERTY = f'{PROPERTY_PREFIX}.Current.ViewID'
CURRENT_LABEL_PROPERTY = f'{PROPERTY_PREFIX}.Current.Label'


class ViewTypesWindowListItem:
    """Values for an item of a list in the selector dialog. Builds a new ListItem for each list fill."""

    def __init__(self, source, current_viewid):
        self.source = source
        self.current_viewid = current_viewid

    @property
    def name(self):
        return self.source.name

    @property
    def icon(self):
        return self.source.icon

    @cached_property
    def is_current(self):
        return self.get_is_current()

    def get_is_current(self):
        raise NotImplementedError

    @cached_property
    def properties(self):
        return self.get_properties()

    def get_properties(self):
        return {'IsCurrent': str(self.is_current).lower()}

    def get_listitem(self):
        listitem = ListItem(label=self.name, offscreen=True)
        listitem.setArt({'icon': self.icon, 'thumb': self.icon})
        listitem.setProperties(self.properties)
        listitem.select(self.is_current)
        return listitem


class ViewTypesWindowView(ViewTypesWindowListItem):
    """Item of the view list for a viewtype shown under a group."""

    def __init__(self, source, current_viewid, group):
        super().__init__(source, current_viewid)
        self.group = group

    @property
    def view_id(self):
        return self.source.view_id

    def get_is_current(self):
        return self.view_id == self.current_viewid

    @cached_property
    def preview_properties(self):
        """Values of the view set on its group's item so that skins can preview the views of a group."""
        return self.get_preview_properties()

    def get_preview_properties(self):
        return {
            'label': self.name,
            'icon': self.icon,
            'viewid': self.view_id,
        }

    def get_properties(self):
        return {
            **super().get_properties(),
            'ViewID': self.view_id,
            'Group': self.group.name,
            'GroupID': self.group.key,
        }


class ViewTypesWindowGroup(ViewTypesWindowListItem):
    """Item of the group list. Its views fill the view list while it is selected."""

    @cached_property
    def views(self):
        return self.get_views()

    def get_views(self):
        return tuple(ViewTypesWindowView(item, self.current_viewid, self.source) for item in self.source.items)

    def get_is_current(self):
        return any(view.is_current for view in self.views)

    @cached_property
    def start_position(self):
        """Position of the current view in the view list, or else the first view."""
        return self.get_start_position()

    def get_start_position(self):
        return next((position for position, view in enumerate(self.views) if view.is_current), 0)

    @cached_property
    def positioned_views(self):
        """Pairs of position and view for each view in the group, then the last view again at position -1."""
        return self.get_positioned_views()

    def get_positioned_views(self):
        return (*enumerate(self.views), (-1, self.views[-1]))

    @cached_property
    def views_properties(self):
        """Preview values of each view in the group as item.N.key by the position of the view."""
        return self.get_views_properties()

    def get_views_properties(self):
        return {
            f'item.{position}.{key}': value
            for position, view in self.positioned_views
            for key, value in view.preview_properties.items()
        }

    def get_properties(self):
        return {
            **super().get_properties(),
            **self.views_properties,
            'GroupID': self.source.key,
            'Total': str(len(self.views)),
        }


class ViewTypesListControl:
    """List of the selector dialog. Filled with a new ListItem for each item."""

    control_id = None

    def get_control(self, window):
        return window.getControl(self.control_id)

    def fill(self, window, items):
        control = self.get_control(window)
        control.reset()
        control.addItems([item.get_listitem() for item in items])

    def select(self, window, position):
        self.get_control(window).selectItem(position)

    def get_selected_position(self, window):
        """Position of the selected item. Below zero while the list is empty."""
        return self.get_control(window).getSelectedPosition()

    def onfocus(self, window):
        pass

    def onclick(self, window):
        pass

    def onaction(self, window):
        pass


class ViewListControl(ViewTypesListControl):
    """List of the views of the shown group. Clicking a view chooses it."""

    control_id = VIEW_LIST_ID

    def onclick(self, window):
        window.choose_view(self.get_selected_position(window))


class GroupListControl(ViewTypesListControl):
    """List of the groups. Focusing it or moving its selection shows the views of the selected group."""

    control_id = GROUP_LIST_ID

    def onfocus(self, window):
        window.show_group(self.get_selected_position(window))

    def onclick(self, window):
        window.setFocusId(VIEW_LIST_ID)

    def onaction(self, window):
        # Kodi moves the list selection before passing the action to the script.
        window.show_group(self.get_selected_position(window))


NO_CONTROL = ViewTypesListControl()


class ViewTypesWindowLayout:
    """Every view in the view list under one unnamed group. The window has no group list."""

    def __init__(self, items, current_viewid, header='', configured_groups=()):
        self.items = items
        self.current_viewid = current_viewid
        self.header = header
        self.configured_groups = configured_groups

    @cached_property
    def groups(self):
        return self.get_groups()

    def get_groups(self):
        return (ViewTypesWindowGroup(ViewTypesGroup('', self.items), self.current_viewid),)

    @cached_property
    def views(self):
        return self.get_views()

    def get_views(self):
        return tuple(view for group in self.groups for view in group.views)

    @cached_property
    def start_position(self):
        """Position of the group with the current view, or else the first group."""
        return self.get_start_position()

    def get_start_position(self):
        return next((position for position, group in enumerate(self.groups) if group.is_current), 0)

    @cached_property
    def current_label(self):
        return self.get_current_label()

    def get_current_label(self):
        return next((view.name for view in self.views if view.is_current), '')

    @cached_property
    def view_list(self):
        return ViewListControl()

    @cached_property
    def controls(self):
        """Lists of the window by control id."""
        return self.get_controls()

    def get_controls(self):
        return {VIEW_LIST_ID: self.view_list}

    @cached_property
    def properties(self):
        """Window properties set when the dialog opens."""
        return self.get_properties()

    def get_properties(self):
        return {
            HEADER_PROPERTY: self.header,
            CURRENT_VIEWID_PROPERTY: self.current_viewid or '',
            CURRENT_LABEL_PROPERTY: self.current_label,
        }

    def show_groups(self, window):
        pass


class ViewTypesWindowGroupedLayout(ViewTypesWindowLayout):
    """Configured groups in the group list. The view list shows the views of the selected group."""

    def get_groups(self):
        return tuple(ViewTypesWindowGroup(group, self.current_viewid) for group in self.configured_groups)

    @cached_property
    def group_list(self):
        return GroupListControl()

    def get_controls(self):
        return {**super().get_controls(), GROUP_LIST_ID: self.group_list}

    def show_groups(self, window):
        self.group_list.fill(window, self.groups)
        self.group_list.select(window, self.start_position)


# Layouts by the groups param. Every view is shown in one list when the param is not given.
GROUP_LAYOUT_CLASSES = {
    'list': ViewTypesWindowGroupedLayout,
}


def get_viewtypes_window_layout(items, current_viewid, header='', configured_groups=(), group_mode=None):
    if not configured_groups:
        return ViewTypesWindowLayout(items, current_viewid, header)
    layout_class = GROUP_LAYOUT_CLASSES.get(group_mode, ViewTypesWindowLayout)
    return layout_class(items, current_viewid, header, configured_groups)
