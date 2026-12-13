# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
from jurialmunkey.ftools import cached_property
from jurialmunkey.parser import boolean
from resources.lib.filters.items import is_excluded
from resources.lib.filters.parameters import get_filters
from resources.lib.lists.koditools.common import WindowProperties, clear_windowprops_decorator
from resources.lib.lists.koditools.scripts import ScriptContainerDirectory
from resources.lib.lists.labelgetter import ListInfoLabelGetter, ListItemAbsoluteInfoLabelGetter
from resources.lib.methods.builtins import BuiltinCallback


FILTER_KEY_NAMES = ('filter_key', 'exclude_key')


class ContainerPositionItem:
    """Infolabels of one absolute container position, read only for the keys the filters use."""

    def __init__(self, container, position, keys):
        self.getter = ListItemAbsoluteInfoLabelGetter(container, position)
        self.keys = keys

    @cached_property
    def metadata(self):
        return self.get_metadata()

    def get_metadata(self):
        return {'infolabels': {key: self.getter.get_infolabel(key) for key in self.keys}}

    def get_matched(self, filters):
        return not any(is_excluded(self.metadata, **rules) for rules in filters.values())


class ContainerFirstPosition:
    """Absolute position of the first container item from start onwards that passes every filter group, else -1."""

    def __init__(self, container, filters, start=None):
        self.container = container
        self.filters = filters
        self.start_value = start

    @cached_property
    def numitems(self):
        return self.get_numitems()

    def get_numitems(self):
        return int(ListInfoLabelGetter(self.container).get_infolabel('NumItems') or 0)

    @cached_property
    def keys(self):
        return self.get_keys()

    def get_keys(self):
        keys = (
            rules[name]
            for rules in self.filters.values()
            for name in FILTER_KEY_NAMES
            if rules.get(name)
        )
        return tuple(dict.fromkeys(keys))

    @cached_property
    def start(self):
        return self.get_start()

    def get_start(self):
        if not self.start_value:
            return 0
        return max(int(self.start_value), 0)

    @cached_property
    def positions(self):
        return self.get_positions()

    def get_positions(self):
        return range(self.start, self.numitems)

    def get_matched(self, position):
        return ContainerPositionItem(self.container, position, self.keys).get_matched(self.filters)

    @cached_property
    def position(self):
        return self.get_position()

    def get_position(self):
        return next((position for position in self.positions if self.get_matched(position)), -1)


class ContainerLastPosition(ContainerFirstPosition):
    """Searches backwards from start (default the last item) so the first match is the last one before start."""

    def get_start(self):
        if not self.start_value:
            return self.numitems - 1
        return min(int(self.start_value), self.numitems - 1)

    def get_positions(self):
        return range(self.start, -1, -1)


class ListGetFirstPosition(ScriptContainerDirectory):
    """
    One item labelled with the absolute position of the first item in the container that passes the filters.
    Filters use the usual filter_ and exclude_ params (with __N groups) where keys are ListItem infolabels.
    Optional start is the absolute position to search from and reverse=true searches backwards.
    The executebuiltin template formats {x} with the position, e.g. SetFocus(50,{x},absolute).
    No match gives an empty directory, clears window_prop and skips executebuiltin and run_script.
    """

    finders = {
        False: ContainerFirstPosition,
        True: ContainerLastPosition,
    }

    def get_finder(self, container, filters, start=None, reverse=None):
        return self.finders[boolean(reverse)](container, filters, start)

    def get_item(self, label):
        item = self.get_list_item(label)
        item[1].setProperty('position', label)
        return item

    @clear_windowprops_decorator
    def get_directory(
        self,
        container,
        start=None,
        reverse=None,
        executebuiltin=None,
        window_prop=None,
        window_id=None,
        **kwargs,
    ):
        position = self.get_finder(container, get_filters(**kwargs), start, reverse).position
        if position == -1:
            self.add_items([])
            return
        label = str(position)
        WindowProperties(window_prop, window_id).set(0, label)
        self.add_items([self.get_item(label)])
        BuiltinCallback(executebuiltin, position, None, self.params).run()
        self.run_item_script([{'Label': label}])
