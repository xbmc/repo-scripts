# SPDX-License-Identifier: GPL-3.0-or-later
"""Lithuanian name day calendar. No Kodi imports, so it can be tested anywhere."""
import datetime
import json
import os
import unicodedata

DATA = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'namedays.json')


def load(path=DATA):
    """Return the calendar as {'MM-DD': [names]}."""
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def fold(text):
    """Lower-case text without diacritics, so that 'Zivile' finds 'Živilė'."""
    parts = unicodedata.normalize('NFD', text.strip().lower())
    return ''.join(c for c in parts if unicodedata.category(c) != 'Mn')


def names_on(calendar, day):
    """Names celebrated on a datetime.date."""
    return calendar.get(day.strftime('%m-%d'), [])


def upcoming(calendar, start, days=7):
    """List of (date, names) for the given number of days, first day included."""
    dates = [start + datetime.timedelta(days=n) for n in range(days)]
    return [(day, names_on(calendar, day)) for day in dates]


def month(calendar, number):
    """List of (day of the month, names) for one month."""
    prefix = '%02d-' % number
    return [(int(key[3:]), calendar[key]) for key in sorted(calendar) if key.startswith(prefix)]


def search(calendar, query):
    """List of (name, ['MM-DD', ...]) for names starting with the query, exact matches first."""
    wanted = fold(query)
    if not wanted:
        return []
    found = {}
    for key in sorted(calendar):
        for name in calendar[key]:
            if fold(name).startswith(wanted):
                found.setdefault(name, []).append(key)
    return sorted(found.items(), key=lambda item: (fold(item[0]) != wanted, fold(item[0]), item[0]))
