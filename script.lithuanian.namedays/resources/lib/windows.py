# SPDX-License-Identifier: GPL-3.0-or-later
import datetime

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import namedays

ADDON = xbmcaddon.Addon()
TITLE = ADDON.getAddonInfo('name')
MONTHS = range(21, 33)  # Kodi's own strings: January to December


def text(number):
    return ADDON.getLocalizedString(number)


def month_name(number):
    return xbmc.getLocalizedString(MONTHS[number - 1])


def item(label, names):
    return xbmcgui.ListItem(label, ', '.join(names) or text(32008))


def show_list(heading, rows):
    """Show rows and open the full text of the selected one, until the user goes back."""
    position = 0
    dialog = xbmcgui.Dialog()
    while True:
        position = dialog.select(heading, [item(*row) for row in rows], preselect=position, useDetails=True)
        if position < 0:
            return
        label, names = rows[position]
        dialog.textviewer(label, '\n'.join(names) or text(32008))


def show_week(calendar):
    rows = []
    for number, (day, names) in enumerate(namedays.upcoming(calendar, datetime.date.today())):
        label = '%s %d' % (month_name(day.month), day.day)
        if number < 2:
            label = '%s, %s' % (text(32005 + number), label)
        rows.append((label, names))
    show_list(text(32002), rows)


def show_months(calendar):
    position = datetime.date.today().month - 1
    while True:
        position = xbmcgui.Dialog().select(text(32003), [month_name(n) for n in range(1, 13)], preselect=position)
        if position < 0:
            return
        name = month_name(position + 1)
        show_list(name, [('%s %d' % (name, day), names) for day, names in namedays.month(calendar, position + 1)])


def show_search(calendar):
    query = xbmcgui.Dialog().input(text(32004))
    if not query:
        return
    rows = []
    for name, keys in namedays.search(calendar, query):
        rows.append((name, ['%s %d' % (month_name(int(key[:2])), int(key[3:])) for key in keys]))
    if rows:
        show_list(query, rows)
    else:
        xbmcgui.Dialog().ok(TITLE, text(32007) % query)


def main():
    calendar = namedays.load()
    actions = (show_week, show_months, show_search)
    position = 0
    while True:
        today = namedays.names_on(calendar, datetime.date.today())
        entries = [item(text(32002), today), xbmcgui.ListItem(text(32003)), xbmcgui.ListItem(text(32004))]
        position = xbmcgui.Dialog().select(TITLE, entries, preselect=position, useDetails=True)
        if position < 0:
            return
        actions[position](calendar)
