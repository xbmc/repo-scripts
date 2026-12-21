"""URL-safe copies of text the skin puts into library filters and plugin URLs (kodi-review / kdk, 2026-12-16).

A skin cannot URL-encode: $INFO[ListItem.Title] dropped into a videodb://...?xsp={...} filter or a plugin:// query
breaks on a title such as "Law & Order" (the & ends the value), on | or a quote, and + turns into a space. The skin
reads these Home window properties instead:

    Madnox.Xsp.<Name>   the text as a JSON string body (\\ and " escaped), then percent-encoded: goes between %22..%22
                        inside an xsp filter value
    Madnox.Url.<Name>   the text percent-encoded: goes into a plugin:// query value

    action=url_values&set=<name>    keeps one set of properties current while its window is open (info dialogs:
                                    the focused cast member or album changes the values), then clears them.
"""
import json
from urllib.parse import quote

import xbmc
import xbmcgui

from resources.lib.gui_labels import labels

HOME = xbmcgui.Window(10000)

# set name -> (window that must stay open, {property name: info label})
SETS = {
    # DialogVideoInfo.xml and DialogMusicInfo.xml (both use the DialogInfo_Music include: music videos open in the
    # video one), so one set serves both
    'info': ('Window.IsActive(movieinformation) | Window.IsActive(musicinformation) | '
             'Window.IsActive(songinformation)', {
                 'Title': 'ListItem.Title',
                 'TVShowTitle': 'ListItem.TVShowTitle',
                 'Director': 'ListItem.Director',
                 'Writer': 'ListItem.Writer',
                 'CastName': 'Container(50).ListItem.Label',
                 'Artist': 'ListItem.Artist',
                 'Album': 'ListItem.Album',
                 'FocusArtist': 'Container.ListItem.Artist',
                 'FocusAlbum': 'Container.ListItem.Album',
             }),
    'favourites': ('Window.IsActive(favouritesbrowser)', {
        'Label': 'ListItem.Label',
    }),
}


def xsp(text):
    """Text as the inside of a JSON string, percent-encoded for a videodb:// / musicdb:// ?xsp= filter."""
    return quote(json.dumps(text or '', ensure_ascii=False)[1:-1], safe='')


def url(text):
    """Text percent-encoded for a plugin:// query value."""
    return quote(text or '', safe='')


def publish(name, text):
    HOME.setProperty('Madnox.Xsp.' + name, xsp(text))
    HOME.setProperty('Madnox.Url.' + name, url(text))


def clear(name):
    HOME.clearProperty('Madnox.Xsp.' + name)
    HOME.clearProperty('Madnox.Url.' + name)


def run(params):
    entry = SETS.get(params.get('set', ''))
    if not entry:
        return
    window, names = entry
    running = 'Madnox.UrlValues.' + params['set']
    if HOME.getProperty(running):
        return  # one watcher per set: a second open of the same dialog reuses it
    HOME.setProperty(running, 'true')
    mon = xbmc.Monitor()
    last = {}
    seen, ticks = False, 0
    try:
        while not mon.abortRequested():
            got = labels(*names.values())
            for prop, info in names.items():
                value = got.get(info, '')
                if last.get(prop) != value:
                    publish(prop, value)
                    last[prop] = value
            # the window may not count as active yet when its onload starts this: allow 3 s for it to show
            if xbmc.getCondVisibility(window):
                seen = True
            elif seen or ticks >= 12:
                break
            ticks += 1
            if mon.waitForAbort(0.25):
                break
    finally:
        for prop in names:
            clear(prop)
        HOME.clearProperty(running)
