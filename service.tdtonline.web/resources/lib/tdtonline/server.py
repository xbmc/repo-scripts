"""Servidor HTTP de la web. No importa módulos de Kodi: los recibe por `backend`.

El reenvío de vídeo (/p/...) solo abre direcciones de la lista de canales o las
que el propio servidor ha escrito al reescribir una lista HLS, firmadas con una
clave guardada en la carpeta de datos. Así no sirve como proxy abierto.
"""
import base64
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

from .control import SERVER_NAME, SIBLING_ID, SIBLING_NAME, SIBLING_PORT, SIBLING_SERVER, server_name
from .guide import SUGGEST, Filters, Guide, own_json, parse_own
from .kodilists import build_m3u, build_xmltv, first_target, visible_channels
from .kodilog import log

Config = namedtuple('Config', 'port site_name username password version cache_dir filters refresh_hours kodi_play',
                    defaults=('', Filters(), 12, True))

CHUNK = 64 * 1024
MAX_PLAYLIST = 2 * 1024 * 1024
PROXY_SLOTS = 12  # Descargas reenviadas a la vez: cada una ocupa un hilo de la Pi
BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36'
YOUTUBE_ADDON = 'plugin.video.youtube'
LOGO_MAX = 1024 * 1024  # Un logo más grande no se guarda
LOGO_DAYS = 7  # Se vuelve a pedir pasado este tiempo (si falla, vale la copia vieja)
LOGO_CACHE_MAX = 40 * 1024 * 1024  # Tope de la carpeta: se borran primero los más viejos
LOGO_RETRY = 3600  # Un logo que no se ha podido descargar no se vuelve a pedir hasta pasado este tiempo

STATIC_TYPES = {
    '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
    '.woff2': 'font/woff2', '.svg': 'image/svg+xml', '.png': 'image/png', '.txt': 'text/plain; charset=utf-8',
    '.webmanifest': 'application/manifest+json', '.mp4': 'video/mp4',
}
URI_ATTR = re.compile(r'URI="([^"]+)"')


def index_static(folder):
    """Lista cerrada de estáticos: ninguna URL puede construir una ruta de disco."""
    found = {}
    for base, _, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            found[os.path.relpath(full, folder).replace(os.sep, '/')] = full
    return found


def load_secret(cache_dir):
    path = os.path.join(cache_dir, 'proxy.key')
    try:
        with open(path, 'rb') as handle:
            key = handle.read()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_bytes(32)
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(key)
    except OSError as error:  # Sin guardarla, las listas abiertas dejan de valer al reiniciar
        log('No se puede guardar la clave del reenvío: {}'.format(error), warning=True)
    return key


def is_playlist(content_type, url, head):
    kind = (content_type or '').lower()
    return 'mpegurl' in kind or urlsplit(url).path.lower().endswith('.m3u8') or head.lstrip().startswith(b'#EXTM3U')


def rewrite_playlist(text, base, wrap):
    """Cada dirección de la lista HLS pasa a ser una del propio servidor."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            out.append(line)
        elif stripped.startswith('#'):
            out.append(URI_ATTR.sub(lambda m: 'URI="{}"'.format(wrap(urljoin(base, m.group(1)))), line))
        else:
            out.append(wrap(urljoin(base, stripped)))
    return '\n'.join(out) + '\n'


def kodi_target(source, youtube_installed):
    """Dirección que entiende Player.Open de Kodi, o None si Kodi no puede abrirla."""
    if source['kind'] in ('hls', 'audio'):
        extra = {}
        if source.get('ua'):
            extra['User-Agent'] = source['ua']
        if source.get('ref'):
            extra['Referer'] = source['ref']
        return source['url'] + ('|' + urlencode(extra, quote_via=quote) if extra else '')
    if source['kind'] == 'yt' and youtube_installed:
        kind, value = source['yt']
        if kind == 'channel':
            return 'plugin://{}/play/?channel_id={}&live=1'.format(YOUTUBE_ADDON, value)
        return 'plugin://{}/play/?video_id={}'.format(YOUTUBE_ADDON, value)
    return None


class Sibling:
    """La otra web (LocalCinema) si está instalada y activada en este Kodi, con su puerto y si responde."""

    def __init__(self, backend):
        self.backend = backend
        self._cache = (0, None)
        self._lock = threading.Lock()

    def info(self):
        with self._lock:
            if time.monotonic() - self._cache[0] < 30:
                return self._cache[1]
            port = None
            try:
                port = self.backend.addon_port(SIBLING_ID, SIBLING_PORT)
            except Exception as error:  # Sin esto, los ajustes de la web seguirían funcionando igual
                log('No se puede consultar {}: {}'.format(SIBLING_ID, error), warning=True)
            found = None if port is None else {
                'name': SIBLING_NAME, 'port': port, 'running': server_name(port, timeout=1.5).startswith(SIBLING_SERVER),
            }
            self._cache = (time.monotonic(), found)
            return found


AVATAR_MAX = 4 * 1024 * 1024  # Las fotos de los perfiles de Kodi


def photo_version(path):
    """Algo que cambia con la foto de un perfil (para la caché del navegador); '' si no hay foto."""
    try:
        info = os.stat(path) if path else None
    except OSError:
        return ''
    return '{:x}{:x}'.format(int(info.st_mtime), info.st_size) if info and os.path.isfile(path) else ''


def image_type(declared, body):
    """Tipo de la imagen por sus primeros bytes (o el que dice el servidor, si es de imagen); '' si no lo es."""
    head = body[:512]
    if head.startswith(b'\x89PNG'):
        return 'image/png'
    if head.startswith(b'\xff\xd8'):
        return 'image/jpeg'
    if head.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if head.startswith(b'RIFF') and head[8:12] == b'WEBP':
        return 'image/webp'
    if head.startswith(b'\x00\x00\x01\x00'):
        return 'image/x-icon'
    if b'<svg' in head.lower():
        return 'image/svg+xml'
    if declared.startswith('image/') and declared != 'image/svg+xml':
        return declared
    return ''


class Logos:
    """Logos de los canales guardados en disco. La web los pide aquí, en la misma dirección que la página,
    para poder mirar sus colores (muchos servidores de logos no admiten CORS) y no descargarlos cada vez."""

    def __init__(self, cache_dir):
        self.dir = os.path.join(cache_dir, 'logos') if cache_dir else ''
        self.slots = threading.Semaphore(6)
        self._lock = threading.Lock()
        self._failed = {}
        self._trimmed = 0

    def _path(self, url):
        return os.path.join(self.dir, hashlib.sha1(url.encode('utf-8')).hexdigest()) if self.dir else ''

    def get(self, url):
        """(tipo, bytes) del logo, o None si no se ha podido descargar."""
        path = self._path(url)
        saved = None
        if path:
            try:
                with open(path, 'rb') as handle:
                    kind, _, body = handle.read().partition(b'\n')
                saved = (kind.decode('ascii'), body)
                if time.time() - os.path.getmtime(path) < LOGO_DAYS * 86400:
                    return saved
            except (OSError, ValueError):
                saved = None
        with self._lock:
            failed = self._failed.get(url, 0)
        if time.time() - failed < LOGO_RETRY:
            return saved
        with self.slots:
            try:
                request = urllib.request.Request(url, headers={'User-Agent': BROWSER_UA, 'Accept': 'image/*,*/*;q=0.5'})
                with urllib.request.urlopen(request, timeout=15) as upstream:
                    declared = (upstream.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                    body = upstream.read(LOGO_MAX + 1)
            except (OSError, ValueError):
                body, declared = b'', ''
        kind = image_type(declared, body) if 0 < len(body) <= LOGO_MAX else ''
        if not kind:
            with self._lock:
                self._failed[url] = time.time()
            return saved
        if path:
            try:
                os.makedirs(self.dir, exist_ok=True)
                temp = path + '.tmp{}'.format(threading.get_ident())
                with open(temp, 'wb') as handle:
                    handle.write(kind.encode('ascii') + b'\n' + body)
                os.replace(temp, path)
            except OSError as error:
                log('No se puede guardar el logo: {}'.format(error), warning=True)
            self._trim()
        return kind, body

    def _trim(self):
        """Como mucho una vez por hora: deja la carpeta por debajo del tope, borrando los más viejos."""
        with self._lock:
            if time.time() - self._trimmed < 3600:
                return
            self._trimmed = time.time()
        try:
            files = []
            for name in os.listdir(self.dir):
                full = os.path.join(self.dir, name)
                info = os.stat(full)
                files.append((info.st_mtime, info.st_size, full))
            total = sum(f[1] for f in files)
            for _, size, full in sorted(files):
                if total <= LOGO_CACHE_MAX:
                    break
                os.remove(full)
                total -= size
        except OSError:
            pass


class Favorites:
    """Ids de canal en el orden que ha elegido el usuario, compartidos por todos los navegadores."""

    def __init__(self, cache_dir):
        self.path = os.path.join(cache_dir, 'favorites.json') if cache_dir else ''
        self._lock = threading.Lock()
        self.items = []
        try:
            with open(self.path, encoding='utf-8') as handle:
                data = json.load(handle)
            self.items = [i for i in data if isinstance(i, str)][:500]
        except (OSError, ValueError, TypeError):
            pass

    def snapshot(self):
        with self._lock:
            return list(self.items)

    def set(self, channel, on):
        with self._lock:
            if on and channel not in self.items:
                self.items.append(channel)
            elif not on and channel in self.items:
                self.items.remove(channel)
            self._save()
            return list(self.items)

    def reorder(self, order):
        with self._lock:
            known = [i for i in order if i in self.items]
            self.items = list(dict.fromkeys(known + self.items))
            self._save()
            return list(self.items)

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + '.tmp', 'w', encoding='utf-8') as handle:
                json.dump(self.items, handle)
            os.replace(self.path + '.tmp', self.path)
        except OSError as error:
            log('No se pueden guardar los favoritos: {}'.format(error), warning=True)


class GroupPrefs:
    """Grupos que el usuario ha mostrado u ocultado en la web, por nombre. Lo demás sigue lo de por defecto."""

    def __init__(self, cache_dir):
        self.path = os.path.join(cache_dir, 'groups.json') if cache_dir else ''
        self._lock = threading.Lock()
        self.items = {}
        try:
            with open(self.path, encoding='utf-8') as handle:
                data = json.load(handle)
            self.items = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, bool)}
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def snapshot(self):
        with self._lock:
            return dict(self.items)

    def update(self, changes):
        with self._lock:
            for name, visible in changes.items():
                if visible is None:
                    self.items.pop(name, None)
                else:
                    self.items[name] = visible
            if len(self.items) > 1000:  # Nombres de grupos que ya no existen
                self.items = dict(list(self.items.items())[-1000:])
            self._save()
            return dict(self.items)

    def reset(self):
        with self._lock:
            self.items = {}
            self._save()
            return {}

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + '.tmp', 'w', encoding='utf-8') as handle:
                json.dump(self.items, handle, ensure_ascii=False)
            os.replace(self.path + '.tmp', self.path)
        except OSError as error:
            log('No se pueden guardar los grupos: {}'.format(error), warning=True)


ENGINES = ('auto', 'hlsjs', 'native', 'kodi')


def valid_pref(key, value):
    """Preferencias de la web que se guardan en Kodi para todos los navegadores."""
    if key == 'engine':
        return value in ENGINES
    if key == 'collapsed':  # Grupos plegados en «Todos»
        return isinstance(value, list) and len(value) <= 600 and all(isinstance(v, str) and len(v) <= 150 for v in value)
    if key == 'mini':  # Seguir viendo en una ventana pequeña al salir del canal
        return isinstance(value, bool)
    if key == 'view':  # Lista o mosaico de logos
        return value in ('list', 'logos')
    if key in ('filter_tv', 'filter_radio'):  # Grupo elegido en la barra: all, fav o «g:» y su nombre
        return isinstance(value, str) and (value in ('all', 'fav') or value.startswith('g:') and len(value) <= 150)
    return False


class UiPrefs:
    """Grupos plegados, grupo elegido, vista y reproductor: los mismos en todos los navegadores."""

    def __init__(self, cache_dir):
        self.path = os.path.join(cache_dir, 'prefs.json') if cache_dir else ''
        self._lock = threading.Lock()
        self.items = {}
        try:
            with open(self.path, encoding='utf-8') as handle:
                data = json.load(handle)
            self.items = {k: v for k, v in data.items() if valid_pref(k, v)}
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def snapshot(self):
        with self._lock:
            return dict(self.items)

    def update(self, changes):
        with self._lock:
            self.items.update(changes)
            if self.path:
                try:
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    with open(self.path + '.tmp', 'w', encoding='utf-8') as handle:
                        json.dump(self.items, handle, ensure_ascii=False)
                    os.replace(self.path + '.tmp', self.path)
                except OSError as error:
                    log('No se pueden guardar las preferencias: {}'.format(error), warning=True)
            return dict(self.items)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 60
    server_version = SERVER_NAME
    sys_version = ''

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.server.connections.add(self.connection)

    def finish(self):
        self.server.connections.discard(self.connection)
        super().finish()

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            # Cambiar de canal corta la descarga en curso: es normal
            self.close_connection = True

    def respond(self, status, body=b'', content_type='text/plain; charset=utf-8', headers=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def respond_json(self, data, status=200):
        self.respond(status, json.dumps(data, ensure_ascii=False), 'application/json; charset=utf-8', {'Cache-Control': 'no-store'})

    def authorized(self):
        config = self.server.config
        if not config.password:
            return True
        header = self.headers.get('Authorization', '')
        if not header.startswith('Basic '):
            return False
        try:
            user, _, password = base64.b64decode(header[6:]).decode('utf-8').partition(':')
        except ValueError:
            return False
        user_ok = hmac.compare_digest(user.encode(), config.username.encode())
        password_ok = hmac.compare_digest(password.encode(), config.password.encode())
        return user_ok and password_ok

    def deny(self):
        return self.respond(401, 'Acceso restringido', headers={'WWW-Authenticate': 'Basic realm="TDT Online", charset="UTF-8"'})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.authorized():
            return self.deny()
        path = unquote(urlsplit(self.path).path)
        parts = [p for p in path.split('/') if p]
        head = parts[0] if parts else ''
        guide = self.server.guide
        if head == 'static' and len(parts) >= 2:
            return self.serve_static('/'.join(parts[1:]))
        if head == 'p' and len(parts) == 3:
            return self.proxy(parts[1], parts[2])
        if path == '/api/channels':
            return self.serve_channels()
        if path == '/api/radio':
            return self.serve_channels(radio=True)
        if path == '/api/now':
            return self.respond_json(guide.now_playing())
        if head == 'api' and len(parts) == 3 and parts[1] == 'resolve':
            return self.resolve(parts[2])
        if head == 'api' and len(parts) == 3 and parts[1] == 'epg':
            return self.respond_json(guide.schedule(parts[2]))
        if path == '/api/favorites':
            return self.respond_json(self.server.favorites.snapshot())
        if path == '/api/groups':
            return self.respond_json(self.server.group_prefs.snapshot())
        if path == '/api/prefs':
            return self.respond_json(self.server.ui_prefs.snapshot())
        if path == '/api/status':
            return self.respond_json(self.status())
        if path == '/api/logo':
            return self.serve_logo()
        if path == '/api/kodi/avatar':
            return self.serve_avatar()
        # Desde el propio Kodi: lista y guía para IPTV Simple, y la dirección de un canal para plugin.py
        if path == '/kodi/canales.m3u':
            return self.serve_kodi_m3u()
        if path == '/kodi/guia.xml.gz':
            return self.serve_kodi_epg()
        if head == 'api' and len(parts) == 4 and parts[1] == 'kodi' and parts[2] == 'channel':
            return self.kodi_channel(parts[3])
        if head == 'api':
            return self.respond(404, 'No encontrado')
        if path == '/manifest.webmanifest':
            return self.serve_static('manifest.webmanifest')
        return self.serve_static('index.html')

    def status(self):
        data = self.server.guide.status()
        data['kodiPlay'] = self.server.config.kodi_play
        data['kodiYoutube'] = self.server.config.kodi_play and self.server.backend.has_addon(YOUTUBE_ADDON)
        filters = self.server.config.filters
        data['sources'] = []  # Sin listas incluidas: solo las propias
        data['own'] = self.server.guide.own_status(filters.own)  # Listas propias: nombre, dirección, guía, sección, n y error
        data['suggest'] = SUGGEST  # Lista de demostración, que se añade con un toque
        data['sibling'] = self.server.sibling.info()
        data['profiles'] = self.profiles()
        return data

    def profiles(self):
        """Perfiles de Kodi, para cambiar de uno a otro desde la web: None si solo hay uno.
        {'current': nombre, 'list': [{'name', 'lock'}]}; lock: 0 sin código, 1 numérico, 2 con el mando, 3 texto."""
        found = self.kodi_profiles()
        if found is None:
            return None
        current, found = found
        return {'current': current, 'list': [{'name': name, 'lock': lock, 'photo': photo_version(photo)} for name, lock, photo in found]}

    def kodi_profiles(self):
        """(activo, [(nombre, lock, ruta de su foto)]) con más de un perfil; si no, None."""
        try:
            current, found = self.server.backend.profiles()
        except Exception as error:  # Sin esto, la web sigue funcionando igual
            log('No se pueden consultar los perfiles de Kodi: {}'.format(error), warning=True)
            return None
        return (current, found) if len(found) >= 2 else None

    def serve_avatar(self):
        """La foto de un perfil de Kodi (solo esas: no sirve cualquier archivo), por su nombre."""
        name = (parse_qs(urlsplit(self.path).query).get('n') or [''])[0]
        found = self.kodi_profiles()
        path = next((photo for n, _, photo in (found or (None, ()))[1] if n == name), '')
        if not photo_version(path):
            return self.respond(404, 'Sin foto')
        try:
            with open(path, 'rb') as handle:
                body = handle.read(AVATAR_MAX + 1)
        except OSError:
            return self.respond(404, 'Sin foto')
        kind = image_type('', body)
        if len(body) > AVATAR_MAX or not kind or kind == 'image/svg+xml':
            return self.respond(415, 'No es una foto')
        return self.respond(200, body, kind, {'Cache-Control': 'private, max-age=604800'})

    def load_profile(self, body):
        name, code = body.get('name'), body.get('code')
        if not isinstance(name, str) or len(name) > 100 or not (code is None or isinstance(code, str) and len(code) <= 64):
            return self.respond(400, 'Valor no válido')
        profiles = self.profiles()
        profile = next((p for p in (profiles or {}).get('list', ()) if p['name'] == name), None)
        if profile is None:
            return self.respond(404, 'Perfil no encontrado')
        if name == profiles['current']:
            return self.respond_json({'ok': True, 'same': True})
        if profile['lock'] == 2:
            return self.respond(409, 'Este perfil se abre con el mando, desde la tele')
        if profile['lock'] and not code:
            return self.respond(403, 'Hace falta el código del perfil')
        try:
            self.server.backend.load_profile(name, code if profile['lock'] else None)
        except Exception as error:
            log('Kodi no puede cambiar al perfil {}: {}'.format(name, error), warning=True)
            return self.respond(403 if profile['lock'] else 502, 'Código incorrecto' if profile['lock'] else 'Kodi no ha podido cambiar de perfil')
        log('Cambio al perfil {} desde la web'.format(name))
        return self.respond_json({'ok': True})

    def do_POST(self):
        if not self.authorized():
            return self.deny()
        path = urlsplit(self.path).path
        # Solo JSON: un formulario de otra web no puede enviarlo sin permiso del navegador
        if (self.headers.get('Content-Type') or '').split(';')[0].strip() != 'application/json':
            return self.respond(415, 'Se espera JSON')
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 65536:
            return self.respond(413, 'Petición demasiado grande')
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except ValueError:
            return self.respond(400, 'JSON no válido')
        if not isinstance(body, dict):
            return self.respond(400, 'Valor no válido')
        favorites = self.server.favorites
        if path == '/api/favorites':
            if isinstance(body.get('order'), list):
                return self.respond_json(favorites.reorder([i for i in body['order'] if isinstance(i, str)]))
            channel = body.get('id')
            if not isinstance(channel, str) or len(channel) > 120 or not isinstance(body.get('on'), bool):
                return self.respond(400, 'Valor no válido')
            return self.respond_json(favorites.set(channel, body['on']))
        if path == '/api/groups':
            prefs = self.server.group_prefs
            if body.get('reset') is True:
                return self.respond_json(prefs.reset())
            changes = body.get('groups')
            if not isinstance(changes, dict) or len(changes) > 500 or \
                    not all(isinstance(k, str) and len(k) <= 120 and (v is None or isinstance(v, bool)) for k, v in changes.items()):
                return self.respond(400, 'Valor no válido')
            return self.respond_json(prefs.update(changes))
        if path == '/api/lists':
            return self.set_own(body)
        if path == '/api/prefs':
            if not body or not all(valid_pref(k, v) for k, v in body.items()):
                return self.respond(400, 'Valor no válido')
            return self.respond_json(self.server.ui_prefs.update(body))
        if path == '/api/refresh':
            self.server.guide.refresh_now()
            return self.respond_json(self.status(), 202)
        if path == '/api/kodi/play':
            return self.play_on_kodi(body.get('source'))
        if path == '/api/kodi/stop':
            if not self.server.config.kodi_play:
                return self.respond(403, 'Desactivado en los ajustes')
            self.server.backend.stop()
            return self.respond_json({'ok': True})
        if path == '/api/kodi/profile':
            return self.load_profile(body)
        return self.respond(404, 'No encontrado')

    def set_own(self, body):
        """Listas propias, todas de una vez: {"own": [{key, name, url, epg}…]}. Sin key, es una nueva."""
        own = parse_own(body.get('own'))
        if own is None:
            return self.respond(400, 'Dirección no válida: tiene que empezar por http:// o https://')
        config = self.server.config
        # Las guardadas antes de pedir la sección se dejan como están (sin descargar) hasta que se elija
        if any(o.url and not o.section and o not in config.filters.own for o in own):
            return self.respond(400, 'Elige si la lista es de TV o de radio')
        filters = config.filters._replace(own=own)
        self.server.config = config._replace(filters=filters)
        self.server.guide.set_options(filters, config.refresh_hours, config.site_name)
        save = getattr(self.server, 'save_setting', None)
        if save:
            save('own_lists', json.dumps(own_json(own), ensure_ascii=False))
        return self.respond_json(self.status())

    def play_on_kodi(self, sid):
        if not self.server.config.kodi_play:
            return self.respond(403, 'Desactivado en los ajustes')
        source = self.server.guide.sources.get(sid) if isinstance(sid, str) else None
        if not source:
            return self.respond(404, 'Canal no encontrado')
        backend = self.server.backend
        target = kodi_target(source, backend.has_addon(YOUTUBE_ADDON))
        if not target:
            return self.respond(409, 'Kodi no puede abrir este canal' if source['kind'] != 'yt' else 'Falta el add-on de YouTube en Kodi')
        try:
            backend.play(target)
        except Exception as error:
            log('Kodi no puede abrir {}: {}'.format(source['url'], error), warning=True)
            return self.respond(502, 'Kodi no ha podido abrir el canal')
        return self.respond_json({'ok': True})

    # Los canales en Kodi (kodilists.py)
    def kodi_sections(self):
        """[(datos de la sección, es radio)] de TV y Radio, como los da /api/channels y /api/radio."""
        guide = self.server.guide
        guide.wait_ready(20)
        out = []
        for radio in (False, True):
            payload, _ = guide.snapshot(radio)
            out.append((json.loads(gzip.decompress(payload)) if payload else {}, radio))
        return out

    def kodi_target_for(self):
        youtube = self.server.backend.has_addon(YOUTUBE_ADDON)
        return lambda source: kodi_target(source, youtube)

    def kodi_visible(self):
        prefs = self.server.group_prefs.snapshot()
        favorites = self.server.favorites.snapshot()
        return [visible_channels(data, prefs, favorites, radio) for data, radio in self.kodi_sections()]

    def serve_kodi_m3u(self):
        tv, radio = self.kodi_visible()
        body = build_m3u(tv, radio, self.server.guide.sources, self.kodi_target_for())
        self.respond(200, body, 'audio/x-mpegurl; charset=utf-8', {'Cache-Control': 'no-store'})

    def serve_kodi_epg(self):
        tv, radio = self.kodi_visible()
        body = build_xmltv([c for c, _, _ in tv + radio], self.server.guide.epg)
        self.respond(200, gzip.compress(body, 6), 'application/gzip', {'Cache-Control': 'no-store'})

    def kodi_channel(self, channel_id):
        """Dirección para Kodi del canal o emisora (la primera emisión que puede abrir)."""
        for data, _ in self.kodi_sections():
            for channel in data.get('channels') or ():
                if channel['id'] == channel_id:
                    target = first_target(channel, self.server.guide.sources, self.kodi_target_for())
                    if not target:
                        return self.respond(409, 'Kodi no puede abrir este canal')
                    return self.respond_json({'url': target, 'name': channel.get('n', ''), 'logo': channel.get('logo', '')})
        return self.respond(404, 'Canal no encontrado')

    def serve_static(self, name):
        packed = self.server.static.get(name + '.gz')
        full = packed or self.server.static.get(name)
        if not full:
            return self.respond(404, 'No encontrado')
        with open(full, 'rb') as handle:
            body = handle.read()
        headers = {'Cache-Control': 'public, max-age=604800' if name.startswith(('hls/', 'fonts/')) else 'no-cache'}
        content_type = STATIC_TYPES.get(os.path.splitext(name)[1], 'application/octet-stream')
        if packed:
            headers['Content-Encoding'] = 'gzip'
        else:
            headers['Accept-Ranges'] = 'bytes'
            # Safari solo reproduce vídeo (keep-awake.mp4) si el servidor responde a rangos
            match = re.match(r'^bytes=(\d*)-(\d*)$', self.headers.get('Range') or '')
            if match and (match.group(1) or match.group(2)):
                size = len(body)
                if match.group(1):
                    start, end = int(match.group(1)), min(int(match.group(2) or size - 1), size - 1)
                else:
                    start, end = max(0, size - int(match.group(2))), size - 1
                if start > end or start >= size:
                    return self.respond(416, headers={'Content-Range': 'bytes */{}'.format(size)})
                headers['Content-Range'] = 'bytes {}-{}/{}'.format(start, end, size)
                return self.respond(206, body[start:end + 1], content_type, headers)
        self.respond(200, body, content_type, headers)

    def serve_channels(self, radio=False):
        guide = self.server.guide
        guide.wait_ready(20)  # Solo espera la primera vez, sin copia guardada
        payload, etag = guide.snapshot(radio)
        if payload is None:
            return self.respond(503, guide.error or 'Descargando la lista de canales', headers={'Retry-After': '5'})
        if self.headers.get('If-None-Match') == etag:
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Content-Length', '0')
            return self.end_headers()
        if 'gzip' not in (self.headers.get('Accept-Encoding') or ''):
            return self.respond(200, gzip.decompress(payload), 'application/json; charset=utf-8', {'ETag': etag, 'Cache-Control': 'no-cache'})
        self.respond(200, payload, 'application/json; charset=utf-8', {'Content-Encoding': 'gzip', 'ETag': etag, 'Cache-Control': 'no-cache'})

    def serve_logo(self):
        """Logo de un canal de la lista (solo esos: no reenvía cualquier dirección), guardado en disco."""
        url = (parse_qs(urlsplit(self.path).query).get('u') or [''])[0]
        if url not in self.server.guide.logos:
            return self.respond(404, 'Logo no encontrado')
        found = self.server.logos.get(url)
        if not found:
            return self.respond(502, 'No se puede descargar el logo')
        kind, body = found
        return self.respond(200, body, kind, {'Cache-Control': 'private, max-age=604800',
                                              'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; sandbox"})

    # Reenvío de vídeo
    def sign(self, sid, url):
        return hmac.new(self.server.secret, '{}\n{}'.format(sid, url).encode('utf-8'), hashlib.sha256).hexdigest()[:20]

    def wrap(self, sid, url):
        encoded = base64.urlsafe_b64encode(url.encode('utf-8')).decode('ascii').rstrip('=')
        return '/p/{}/{}.{}'.format(sid, self.sign(sid, url), encoded)

    def proxy(self, sid, token):
        source = self.server.guide.sources.get(sid)
        if not source or source['kind'] not in ('hls', 'audio'):
            return self.respond(404, 'Canal no encontrado')
        if token in ('index.m3u8', 'stream'):
            url = source['url']
        else:
            signature, _, encoded = token.partition('.')
            try:
                url = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
            except ValueError:
                return self.respond(400, 'Dirección no válida')
            if not hmac.compare_digest(signature, self.sign(sid, url)) or not url.startswith(('http://', 'https://')):
                return self.respond(403, 'Dirección no permitida')
        if not self.server.proxy_slots.acquire(timeout=10):
            return self.respond(503, 'Demasiadas descargas a la vez', headers={'Retry-After': '2'})
        try:
            return self.relay(sid, source, url)
        finally:
            self.server.proxy_slots.release()

    def resolve(self, sid):
        """Sigue la redirección de una emisión (jmp2.uk) y devuelve la dirección final al navegador."""
        source = self.server.guide.sources.get(sid)
        if not source or source['kind'] != 'hls' or not source['url'].startswith('https://jmp2.uk/'):
            return self.respond(404, 'Canal no encontrado')
        try:
            request = urllib.request.Request(source['url'], headers={'User-Agent': BROWSER_UA, 'Accept': '*/*'})
            with urllib.request.urlopen(request, timeout=15) as upstream:
                upstream.read(64)
                final = upstream.geturl()
        except (OSError, ValueError) as error:
            return self.respond(502, 'No se puede conectar con el canal: {}'.format(error))
        if not final.startswith('https://'):
            return self.respond(502, 'Dirección final no válida')
        return self.respond_json({'url': final})

    def relay(self, sid, source, url):
        headers = {'User-Agent': source.get('ua') or BROWSER_UA, 'Accept': '*/*'}
        if source.get('ref'):
            headers['Referer'] = source['ref']
            parts = urlsplit(source['ref'])
            headers['Origin'] = '{}://{}'.format(parts.scheme, parts.netloc)
        if source['kind'] == 'audio':
            # Como el navegador: sin esto, algunas emisoras (Triton: SER, Cadena 100...) mandan unos
            # segundos y cortan cuando la petición parece de un navegador
            headers['Range'] = 'bytes=0-'
        try:
            upstream = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20)
        except urllib.error.HTTPError as error:
            error.close()
            return self.respond(502, 'El canal responde {}'.format(error.code), headers={'X-Upstream-Status': str(error.code)})
        except (OSError, ValueError) as error:
            return self.respond(502, 'No se puede conectar con el canal: {}'.format(error))
        with upstream:
            content_type = upstream.headers.get('Content-Type') or 'application/octet-stream'
            final = upstream.geturl()
            head = upstream.read(16)
            if is_playlist(content_type, final, head):
                rest = upstream.read(MAX_PLAYLIST)
                text = (head + rest).decode('utf-8', 'replace')
                body = rewrite_playlist(text, final, lambda target: self.wrap(sid, target))
                return self.respond(200, body, 'application/vnd.apple.mpegurl', {'Cache-Control': 'no-store'})
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            length = upstream.headers.get('Content-Length')
            if length and length.isdigit():
                self.send_header('Content-Length', length)
            else:
                self.close_connection = True  # Sin longitud, el final lo marca el cierre
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            if self.command == 'HEAD':
                return None
            data = head
            while data:
                self.wfile.write(data)
                data = upstream.read(CHUNK)
        return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        self.connections = set()
        super().__init__(*args, **kwargs)

    def close_connections(self):
        """Kodi espera a todos los hilos al detener el add-on: se cortan las conexiones abiertas."""
        for connection in list(self.connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def log_error(self, message):
        log(message, warning=True)


def make_server(backend, config, web_root):
    server = Server(('0.0.0.0', config.port), Handler)
    server.backend = backend
    server.config = config
    server.static = index_static(web_root)
    server.secret = load_secret(config.cache_dir)
    server.proxy_slots = threading.BoundedSemaphore(PROXY_SLOTS)
    server.favorites = Favorites(config.cache_dir)
    server.group_prefs = GroupPrefs(config.cache_dir)
    server.ui_prefs = UiPrefs(config.cache_dir)
    server.sibling = Sibling(backend)
    server.logos = Logos(config.cache_dir)
    server.guide = Guide(config.cache_dir, config.filters, config.refresh_hours, config.version, config.site_name)
    server.guide.start()
    return server
