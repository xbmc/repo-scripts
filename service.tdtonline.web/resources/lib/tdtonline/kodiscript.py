"""Menú de TDT Online: lo abren los botones de los ajustes y la entrada en Programas.

El servidor vive en service.py. Este script solo cambia ajustes o le avisa por JSON-RPC.
"""
import json
import sys

import xbmc
import xbmcaddon
import xbmcgui

from .control import ADDON_ID, DEFAULT_PORT, free_port_near, port_status

ADDON = xbmcaddon.Addon()
NAME = ADDON.getAddonInfo('name')



def text(string_id):
    return ADDON.getLocalizedString(string_id)


def current_port():
    try:
        return int(ADDON.getSetting('port'))
    except ValueError:
        return DEFAULT_PORT


def tell_service(message):
    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'JSONRPC.NotifyAll', 'params': {'sender': ADDON_ID, 'message': message}}
    xbmc.executeJSONRPC(json.dumps(request))


def status():
    port = current_port()
    if port_status(port) == 'ours':
        body = text(32010).format('http://{}:{}'.format(xbmc.getIPAddress() or 'localhost', port))
        if ADDON.getSetting('password'):
            body += '[CR]' + text(32011).format(ADDON.getSetting('username') or 'kodi')
    else:
        body = text(32012)
    body += '[CR][CR]' + text(32013).format(ADDON.getAddonInfo('version'))
    xbmcgui.Dialog().ok(NAME, body)


def check_port():
    raw = xbmcgui.Dialog().numeric(0, text(32020), str(current_port()))
    if not raw:
        return
    port = int(raw)
    if not 1024 <= port <= 65535:
        xbmcgui.Dialog().ok(NAME, text(32021))
        return
    state = port_status(port)
    if state == 'free':
        message = text(32022).format(port)
    elif state == 'ours':
        message = text(32023).format(port)
    else:
        alternative = free_port_near(port)
        message = text(32024).format(port) + ('[CR]' + text(32025).format(alternative) if alternative else '')
    xbmcgui.Dialog().ok(NAME, message)


def toggle():
    ADDON.getSettings().setBool('enabled', not ADDON.getSettings().getBool('enabled'))


def menu():
    running = ADDON.getSettings().getBool('enabled')
    options = [
        (text(32031 if running else 32030), toggle),
        (text(32032), status),
        (text(32033), lambda: tell_service('restart')),
        (text(32034), lambda: tell_service('refresh')),
        (text(32035), check_port),
        (text(32036), ADDON.openSettings),
    ]
    choice = xbmcgui.Dialog().select(NAME, [label for label, _ in options])
    if choice >= 0:
        options[choice][1]()

ACTIONS = {
    'status': status,
    'check_port': check_port,
    'restart': lambda: tell_service('restart'),
    'refresh': lambda: tell_service('refresh'),
}


def main():
    ACTIONS.get(sys.argv[1] if len(sys.argv) > 1 else '', menu)()
