"""Los canales de TDT Online como add-on de vídeo: Vídeos (o Música) > Add-ons > TDT Online.

Menús: TV, Radio y Favoritos; dentro de TV y Radio, sus favoritos y los grupos que se ven en la web. Cada
canal lleva lo que se emite ahora. Lee todo del servidor del add-on (service.py), así que refleja al
momento lo que se cambie en la web: listas, grupos ocultos y favoritos.
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, quote, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from .control import DEFAULT_PORT
from .kodilists import visible_channels

ADDON = xbmcaddon.Addon()

BASE = sys.argv[0]
HANDLE = int(sys.argv[1])
ARGS = dict(parse_qsl(sys.argv[2][1:]))


# Si Kodi aún no ha leído los textos nuevos del add-on (los guarda hasta que se reinicia), estos
FALLBACK = {
    'es': {32041: 'TV', 32042: 'Radio', 32043: 'Favoritos', 32044: 'Ahora: {}', 32045: 'Después: {}',
           32046: 'TDT Online no está en marcha. Actívalo en los ajustes del add-on.',
           32047: 'Kodi no puede abrir este canal', 32048: 'Aún no hay canales: añade tus listas en la web de TDT Online.'},
    'en': {32041: 'TV', 32042: 'Radio', 32043: 'Favourites', 32044: 'Now: {}', 32045: 'Next: {}',
           32046: 'TDT Online is not running. Turn it on in the add-on settings.',
           32047: 'Kodi cannot play this channel', 32048: 'No channels yet: add your lists in the TDT Online web.'},
}


def text(string_id):
    found = ADDON.getLocalizedString(string_id)
    if found:
        return found
    lang = 'es' if xbmc.getLanguage(xbmc.ISO_639_1) == 'es' else 'en'
    return FALLBACK[lang].get(string_id, '')


def server_url(path):
    try:
        port = int(ADDON.getSetting('port'))
    except ValueError:
        port = DEFAULT_PORT
    return 'http://127.0.0.1:{}{}'.format(port, path)


def api(path):
    request = urllib.request.Request(server_url(path), headers={'Accept-Encoding': 'identity'})
    password = ADDON.getSetting('password')
    if password:
        user = ADDON.getSetting('username') or 'kodi'
        token = base64.b64encode('{}:{}'.format(user, password).encode('utf-8')).decode('ascii')
        request.add_header('Authorization', 'Basic ' + token)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode('utf-8'))


def link(**query):
    return '{}?{}'.format(BASE, urlencode(query))


def folder(label, query, icon='DefaultFolder.png'):
    item = xbmcgui.ListItem(label)
    item.setArt({'icon': icon, 'thumb': icon})
    xbmcplugin.addDirectoryItem(HANDLE, link(**query), item, isFolder=True)


def clock(stamp):
    return time.strftime('%H:%M', time.localtime(stamp))


def now_line(channel, now):
    """«Ahora: título (hh:mm-hh:mm)» y lo siguiente, si la guía tiene el canal."""
    events = now.get(channel.get('epg') or '') or []
    lines = []
    for string_id, event in zip((32044, 32045), events[:2]):
        start, stop, title = event[0], event[1], event[2]
        lines.append(text(string_id).format('{} ({}-{})'.format(title, clock(start), clock(stop))))
    return lines


def add_channels(items, now, radio):
    for channel, _, _ in items:
        lines = now_line(channel, now)
        label = channel.get('n', '')
        item = xbmcgui.ListItem(label, label2=lines[0] if lines else '')
        logo = channel.get('logo') or ('DefaultAudio.png' if radio else 'DefaultVideo.png')
        item.setArt({'thumb': logo, 'icon': logo, 'poster': logo})
        tag = item.getVideoInfoTag()
        tag.setTitle(label)
        tag.setPlot('\n'.join(lines))
        tag.setMediaType('video')
        item.setProperty('IsPlayable', 'true')
        xbmcplugin.addDirectoryItem(HANDLE, link(play=channel['id']), item, isFolder=False)


def sections():
    """TV y Radio: lo que da visible_channels (en el orden de la web) y los grupos visibles, en orden."""
    prefs = api('/api/groups')
    favorites = api('/api/favorites')
    out = {}
    for key, path, radio in (('tv', '/api/channels', False), ('radio', '/api/radio', True)):
        data = api(path)
        items = visible_channels(data, prefs, favorites, radio)
        groups = []
        for _, group, favorite in items:
            if not favorite and group not in groups:
                groups.append(group)
        out[key] = (items, groups)
    return out


def show_root():
    folder(text(32041), {'section': 'tv'}, 'DefaultTVShows.png')
    folder(text(32042), {'section': 'radio'}, 'DefaultMusicSongs.png')
    folder(text(32043), {'section': 'fav'}, 'DefaultFavourites.png')
    xbmcplugin.endOfDirectory(HANDLE)


def show_section(section, group=None, fav=False):
    data = sections()
    now = api('/api/now').get('items') or {}
    if section == 'fav':  # Los favoritos de TV y luego los de Radio
        xbmcplugin.setContent(HANDLE, 'videos')
        for key in ('tv', 'radio'):
            add_channels([i for i in data[key][0] if i[2]], now, key == 'radio')
        xbmcplugin.endOfDirectory(HANDLE)
        return
    items, groups = data[section]
    radio = section == 'radio'
    if group is None and not fav:
        if not items:
            xbmcgui.Dialog().notification(ADDON.getAddonInfo('name'), text(32048))
        if any(i[2] for i in items):
            folder(text(32043), {'section': section, 'fav': '1'}, 'DefaultFavourites.png')
        for name in groups:
            folder(name, {'section': section, 'group': name})
        xbmcplugin.endOfDirectory(HANDLE)
        return
    xbmcplugin.setContent(HANDLE, 'videos')
    if fav:
        add_channels([i for i in items if i[2]], now, radio)
    else:
        add_channels([i for i in items if i[1] == group and not i[2]], now, radio)
    xbmcplugin.endOfDirectory(HANDLE)


def play(channel_id):
    try:
        found = api('/api/kodi/channel/' + quote(channel_id, safe=''))
    except urllib.error.HTTPError:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo('name'), text(32047), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return
    item = xbmcgui.ListItem(found.get('name', ''), path=found['url'])
    if found.get('logo'):
        item.setArt({'thumb': found['logo'], 'icon': found['logo']})
    xbmcplugin.setResolvedUrl(HANDLE, True, item)


def main():
    try:
        if 'play' in ARGS:
            play(ARGS['play'])
        elif 'section' in ARGS:
            show_section(ARGS['section'], ARGS.get('group'), ARGS.get('fav') == '1')
        else:
            show_root()
    except (urllib.error.URLError, OSError) as error:  # El servidor no responde: el servicio está parado
        xbmc.log('[TDT Online] plugin.py: {}'.format(error), xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(ADDON.getAddonInfo('name'), text(32046), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)

