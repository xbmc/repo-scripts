"""Punto de entrada del add-on: conecta el servidor web con la API de Kodi.

El servidor se inicia, se para y se reconfigura desde los ajustes sin reiniciar Kodi.
"""
import json
import os
import threading
from urllib.parse import unquote

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .control import ADDON_ID, DEFAULT_PORT, free_port_near, port_status
from .guide import REFRESH_CHOICES, Filters, parse_own
from .server import Config, make_server

ADDON = xbmcaddon.Addon()
ROOT = xbmcvfs.translatePath(ADDON.getAddonInfo('path'))
ICON = os.path.join(ROOT, 'resources', 'icon.png')


# Cambiar estos ajustes obliga a crear el servidor de nuevo; los demás se aplican en caliente
RESTART_FIELDS = ('port',)
PORT_WAIT_S = 15  # Lo que se espera a que el servicio de otro perfil suelte el puerto


def log(message):
    xbmc.log('[TDT Online] {}'.format(message), xbmc.LOGINFO)


def text(string_id):
    return ADDON.getLocalizedString(string_id)


def notify(message, error=False):
    addon = xbmcaddon.Addon()
    if error or addon.getSettings().getBool('notify'):
        xbmcgui.Dialog().notification(addon.getAddonInfo('name'), message, ICON, 6000 if error else 4000)


def web_url(port):
    return 'http://{}:{}'.format(xbmc.getIPAddress() or 'localhost', port)


class KodiBackend:
    def rpc(self, method, params):
        request = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}
        response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        if 'error' in response:
            raise RuntimeError('{}: {}'.format(method, response['error']))
        return response.get('result', {})

    def addon_port(self, addon_id, default):
        """Puerto de otro add-on web de este Kodi, o None si no está instalado o está desactivado."""
        try:
            details = self.rpc('Addons.GetAddonDetails', {'addonid': addon_id, 'properties': ['enabled']}).get('addon', {})
        except RuntimeError:  # No instalado: Kodi responde con un error
            return None
        if not details.get('enabled'):
            return None
        try:
            return int(xbmcaddon.Addon(addon_id).getSetting('port'))
        except (RuntimeError, ValueError):
            return default

    def has_addon(self, addon_id):
        return bool(xbmc.getCondVisibility('System.HasAddon({})'.format(addon_id)))

    def play(self, target):
        self.rpc('Player.Open', {'item': {'file': target}})

    def stop(self):
        for player in self.rpc('Player.GetActivePlayers', {}):
            self.rpc('Player.Stop', {'playerid': player['playerid']})

    def profiles(self):
        """(perfil activo, [(nombre, lockmode, foto)]) de este Kodi. lockmode: 0 sin bloqueo, 1 numérico, 2 mando,
        3 texto. foto: la ruta local de la imagen que se le ha puesto en Kodi, o ''."""
        current = self.rpc('Profiles.GetCurrentProfile', {}).get('label', '')
        found = self.rpc('Profiles.GetProfiles', {'properties': ['lockmode', 'thumbnail']}).get('profiles') or []
        return current, [(p.get('label', ''), int(p.get('lockmode') or 0), self.local_image(p.get('thumbnail') or '')) for p in found]

    @staticmethod
    def local_image(path):
        """image://<ruta codificada>/ (como lo da JSON-RPC) a una ruta del disco; '' si no es un archivo local."""
        if path.startswith('image://'):
            path = unquote(path[len('image://'):].rstrip('/'))
        if '://' in path and not path.startswith('special://'):
            return ''
        return xbmcvfs.translatePath(path) if path else ''

    def load_profile(self, name, code=None):
        """Kodi cambia de perfil un momento después de responder: se para este servicio y arranca el del otro perfil."""
        params = {'profile': name, 'prompt': False}
        if code:
            params['password'] = {'value': code, 'encryption': 'none'}
        self.rpc('Profiles.LoadProfile', params)


def setting_choice(addon, name, choices, default):
    try:
        value = int(addon.getSetting(name))
    except ValueError:
        return default
    return value if value in choices else default


def save_setting(name, value):
    """La web cambia ajustes del add-on: Kodi avisa luego con onSettingsChanged."""
    addon = xbmcaddon.Addon()
    if isinstance(value, bool):
        addon.getSettings().setBool(name, value)
    else:
        addon.setSetting(name, str(value))


def read_own(addon):
    """Listas propias: JSON en un ajuste oculto que solo cambia la web."""
    try:
        return parse_own(json.loads(addon.getSetting('own_lists') or '[]')) or ()
    except ValueError:
        return ()


def read_config(addon):
    try:
        port = int(addon.getSetting('port'))
    except ValueError:
        port = DEFAULT_PORT
    return Config(
        port=port,
        site_name=addon.getSetting('site_name') or 'TDT Online',
        username=addon.getSetting('username') or 'kodi',
        password=addon.getSetting('password'),
        version=addon.getAddonInfo('version'),
        cache_dir=xbmcvfs.translatePath(addon.getAddonInfo('profile')),
        filters=Filters(embeds=addon.getSettings().getBool('embeds'), own=read_own(addon)),
        refresh_hours=setting_choice(addon, 'refresh_hours', REFRESH_CHOICES, 12),
        kodi_play=addon.getSettings().getBool('kodi_play'),
    )


class Service(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.server = None
        self.thread = None
        self.config = None
        self._lock = threading.RLock()

    @property
    def running(self):
        return self.server is not None

    def start_anywhere(self, config):
        """Arranca en el puerto de los ajustes o, si lo tiene otro programa, en el siguiente libre, que se guarda.
        Si lo tiene TDT Online (el servicio del perfil anterior, al cambiar de perfil, aún no lo ha soltado),
        espera a que lo suelte: cambiar de puerto entonces dejaría a la web esperando en el de antes."""
        for _ in range(PORT_WAIT_S):
            if port_status(config.port) != 'ours' or self.abortRequested():
                break
            self.waitForAbort(1)
        if port_status(config.port) == 'busy':
            other = free_port_near(config.port)
            if other is None:
                notify(text(32003).format(config.port), error=True)
                return False
            log('El puerto {} lo usa otro programa: se usa el {}'.format(config.port, other))
            old_port, config = config.port, config._replace(port=other)
            if not self.start(config, quiet=True):
                return False
            xbmcaddon.Addon().setSetting('port', str(other))  # Kodi avisa luego con onSettingsChanged: ya es el puerto en marcha
            notify(text(32006).format(old_port, web_url(other)), error=True)
            return True
        return self.start(config)

    def start(self, config, quiet=False):
        try:
            server = make_server(KodiBackend(), config, os.path.join(ROOT, 'web'))
        except OSError as error:
            log('No se puede usar el puerto {}: {}'.format(config.port, error))
            if not quiet:
                notify(text(32003).format(config.port), error=True)
            return False
        server.save_setting = save_setting
        self.server = server
        self.config = config
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.thread.start()
        log('Sirviendo en el puerto {}'.format(config.port))
        if not quiet:
            notify(text(32001).format(web_url(config.port)))
        return True

    def stop(self):
        server, self.server = self.server, None
        if server is None:
            return
        server.guide.stop()
        server.shutdown()
        server.server_close()
        server.close_connections()
        self.thread.join(5)
        log('Detenido')

    def apply(self):
        """Lleva el servidor al estado que piden los ajustes guardados."""
        with self._lock:
            addon = xbmcaddon.Addon()
            config = read_config(addon)
            if not addon.getSettings().getBool('enabled'):
                if self.running:
                    self.stop()
                    notify(text(32002))
                return
            if not self.running:
                if not self.start_anywhere(config):
                    addon.getSettings().setBool('enabled', False)  # El interruptor refleja que no está en marcha
                return
            old = self.config
            if any(getattr(config, f) != getattr(old, f) for f in RESTART_FIELDS):
                if port_status(config.port) != 'free':
                    notify(text(32004).format(config.port, old.port), error=True)
                    addon.setSetting('port', str(old.port))
                    return
                self.stop()
                if not self.start(config):
                    self.start(old)
                    addon.setSetting('port', str(old.port))
            elif config != old:
                self.server.config = config
                self.server.guide.set_options(config.filters, config.refresh_hours, config.site_name)
                self.config = config

    def restart(self):
        with self._lock:
            if self.running:
                self.stop()
        self.apply()

    def onSettingsChanged(self):
        self.apply()

    def onNotification(self, sender, method, data):
        if sender != ADDON_ID:
            return
        if method == 'Other.restart':
            self.restart()
        elif method == 'Other.refresh' and self.running:
            self.server.guide.refresh_now()
            notify(text(32005))


def main():
    addon = xbmcaddon.Addon()
    autostart = addon.getSettings().getBool('autostart')
    if addon.getSettings().getBool('enabled') != autostart:
        addon.getSettings().setBool('enabled', autostart)
    service = Service()
    service.apply()
    service.waitForAbort()
    service.stop()

