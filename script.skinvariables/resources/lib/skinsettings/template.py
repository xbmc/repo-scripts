# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
import xml.etree.ElementTree as ET
import xbmcvfs
from jurialmunkey.ftools import cached_property
from resources.lib.scriptwindow.template import ScriptWindowTemplate, TemplateControl


class SkinSettingsTemplate(ScriptWindowTemplate):
    """Builds the scripted window from a skin template file written for the script."""

    filename = 'script-skinvariables-skinsettings.xml'
    category_list_id = '3'
    settings_list_id = '5'
    template_ids = {
        'category': '10',
        'group': '14',
        'button': '7',
        'radiobutton': '8',
        'edit': '12',
        'tags': '17',
        'scope': '18',
    }
    # Kodi hides its default template controls in native settings windows so the script removes them.
    # The script also removes its tags and scope buttons when the definition does not use them.
    default_ids = ('7', '8', '9', '10', '11', '12', '13', '14', '15', '17', '18')

    def __init__(self, folder, definition):
        super().__init__(folder)
        self.definition = definition

    @cached_property
    def category_elements(self):
        return self.get_category_elements()

    def get_category_elements(self):
        return [self.get_element(category) for category in self.definition.categories]

    @cached_property
    def settings_elements(self):
        return self.get_settings_elements()

    def get_settings_elements(self):
        return [self.get_element(item) for item in self.definition.layout]

    @cached_property
    def placed_items(self):
        """Items the search places at the template controls positioned by the skin."""
        return self.get_placed_items()

    def get_placed_items(self):
        return self.definition.search.placed_items

    def get_placed_ids(self):
        return {self.template_ids[item.template] for item in self.placed_items}

    def configure_placed_items(self):
        for item in self.placed_items:
            self.get_template(item.template).configure(item)

    @cached_property
    def list_elements(self):
        """Generated elements by the id of the list that they fill."""
        return self.get_list_elements()

    def get_list_elements(self):
        return {self.category_list_id: self.category_elements, self.settings_list_id: self.settings_elements}

    @staticmethod
    def get_search_label_element(search_label):
        # Written by the script rather than cloned from the skin because the label is never shown.
        element = ET.Element('control', {'type': 'label', 'id': str(search_label.control_id)})
        ET.SubElement(element, 'visible').text = 'false'
        ET.SubElement(element, 'label').text = search_label.label
        return element

    @cached_property
    def search_label_elements(self):
        """Hidden labels that the search conditions of the settings read, in the window that evaluates them."""
        return self.get_search_label_elements()

    def get_search_labels(self):
        return self.definition.search_labels

    def get_search_label_elements(self):
        return [self.get_search_label_element(search_label) for search_label in self.get_search_labels()]

    def get_document(self):
        # Elements are cloned from the default templates before those are removed.
        list_elements = self.list_elements
        self.remove_default_elements()
        self.configure_placed_items()
        for control_id, elements in list_elements.items():
            self.controls[control_id].element.extend(elements)
        self.root.find('controls').extend(self.search_label_elements)
        return self.root


class SettingsCategoryTemplate(SkinSettingsTemplate):
    """Builds the scripted window from the skin's SettingsCategory.xml when the skin has no script template."""

    filename = 'SettingsCategory.xml'


class GroupListTemplate(SkinSettingsTemplate):
    """Builds the settings window of the group list modes. Kodi fills the group list from the static items written for
    each group, which read the off-screen lists written for the settings of each group.

    Elements are written by the script rather than cloned from the skin because the skin only places the group list.
    """

    group_list_id = '21'
    # The off-screen lists sit outside the window but stay visible, as hidden containers stop updating their items.
    view_position = {'left': '-10000', 'top': '-10000', 'width': '1', 'height': '1'}
    view_layouts = ('itemlayout', 'focusedlayout')

    @staticmethod
    def get_static_item_element(item):
        element = ET.Element('item')
        element.extend(TemplateControl.get_override_element(*tag) for tag in item.tags)
        return element

    def get_content_element(self, items):
        element = ET.Element('content')
        element.extend(self.get_static_item_element(item) for item in items)
        return element

    def get_view_element(self, view):
        element = ET.Element('control', {'type': 'list', 'id': str(view.control_id)})
        element.extend(TemplateControl.get_override_element(tag, text, {}) for tag, text in self.view_position.items())
        element.extend(ET.Element(tag, {'width': '1', 'height': '1'}) for tag in self.view_layouts)
        element.append(self.get_content_element(view.items))
        return element

    @cached_property
    def view_elements(self):
        """Off-screen lists of the groups, which go first so Kodi updates them before the group list reads them."""
        return self.get_view_elements()

    def get_view_elements(self):
        return [self.get_view_element(view) for view in self.definition.group_views]

    @staticmethod
    def get_click_element(button):
        element = ET.Element('control', {'type': 'button', 'id': str(button.control_id)})
        ET.SubElement(element, 'visible').text = 'false'
        return element

    def fill_group_list(self):
        # The script writes the content of the group list, replacing any content that the skin gave it.
        element = self.controls[self.group_list_id].element
        for content in element.findall('content'):
            element.remove(content)
        element.append(self.get_content_element(self.definition.group_list_items))

    def get_document(self):
        root = super().get_document()
        self.fill_group_list()
        controls = root.find('controls')
        controls[0:0] = self.view_elements
        controls.append(self.get_click_element(self.definition.group_click))
        return root


class RequiredTemplateMixin:
    """Template that the skin must supply for the mode. Kodi's settings window cannot stand in for it."""

    def get_root(self):
        if not xbmcvfs.exists(self.filepath):
            raise FileNotFoundError(f'Skin settings template {self.filepath} is required by the dialog group mode')
        return super().get_root()


class GroupDialogWindowTemplate(RequiredTemplateMixin, GroupListTemplate):
    """Builds the settings window of the dialog group mode, which lists the categories but not their settings."""

    def get_list_elements(self):
        return {self.category_list_id: self.category_elements}


class GroupDialogTemplate(RequiredTemplateMixin, SkinSettingsTemplate):
    """Builds the dialog that shows the settings of a group opened from the settings window."""

    filename = 'script-skinvariables-skinsettings-dialog.xml'

    def __init__(self, folder, definition, group):
        super().__init__(folder, definition)
        self.group = group

    def get_settings_elements(self):
        # Search controls stay in the settings window, so the dialog only lists the settings of the group.
        return [self.get_element(setting) for setting in self.group.settings]

    def get_search_labels(self):
        return self.definition.search.get_search_labels(self.group.settings)

    def get_list_elements(self):
        return {self.settings_list_id: self.settings_elements}

    def get_placed_items(self):
        return []


def get_skinsettings_template(folder, definition):
    exists = xbmcvfs.exists(SkinSettingsTemplate.get_filepath(folder))
    template_class = SkinSettingsTemplate if exists else SettingsCategoryTemplate
    return template_class(folder, definition)
