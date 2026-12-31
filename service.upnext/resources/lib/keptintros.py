# -*- coding: utf-8 -*-
# GNU General Public License v2.0 (see COPYING or https://www.gnu.org/licenses/gpl-2.0.txt)
"""The shows whose intro is always played, although intros are skipped automatically.

They are in a file of their own: the settings window saves all settings as they
were when it opened, so a list kept there would lose what is changed meanwhile.
"""

import json
import os
from xbmcgui import Dialog
from xbmcvfs import translatePath
from utils import get_addon_info, localize, log as ulog

LABEL = 30665
NONE_YET = 30065


def _path():
    return os.path.join(translatePath(get_addon_info('profile')), 'kept_intros.json')


def load():
    """Return the titles of the shows, in alphabetical order"""
    try:
        with open(_path(), encoding='utf-8') as handle:
            shows = json.load(handle)
    except (OSError, ValueError):  # no show yet, or a damaged file
        return []
    return sorted((show for show in shows if isinstance(show, str)), key=str.casefold) if isinstance(shows, list) else []


def save(shows):
    """Write the titles, by way of a second file so that a crash doesn't leave half a list"""
    path = _path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + '.new', 'w', encoding='utf-8') as handle:
            json.dump(shows, handle, ensure_ascii=False)
        os.replace(path + '.new', path)
    except OSError as exc:
        ulog('Could not save the shows that keep their intro: %s' % exc.strerror, name='KeptIntros', level=0)


def keeps(show):
    """Return whether the intro of this show is always played"""
    return bool(show) and show.casefold() in [title.casefold() for title in load()]


def add(show):
    """Always play the intro of this show"""
    if not keeps(show):
        save(load() + [show])


def edit():
    """Show the list, where a show that is unticked has its intro skipped again"""
    shows = load()
    if not shows:
        Dialog().ok(localize(LABEL), localize(NONE_YET))
        return
    ticked = Dialog().multiselect(localize(LABEL), shows, preselect=list(range(len(shows))))
    if ticked is not None:  # None when closed with Back or Cancel
        save([shows[index] for index in ticked])
