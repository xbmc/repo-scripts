"""Comprobaciones del puerto compartidas por el servicio y el menú. No importa módulos de Kodi."""
import socket
import urllib.error
import urllib.request

ADDON_ID = 'service.tdtonline.web'
SERVER_NAME = 'TDTOnline'
DEFAULT_PORT = 8586


# La otra web del mismo autor: los ajustes de cada una enlazan con la otra si está en este Kodi
SIBLING_ID = 'service.localcinema.web'
SIBLING_NAME = 'LocalCinema'
SIBLING_SERVER = 'LocalCinema'
SIBLING_PORT = 8585


def server_name(port, timeout=2):
    """Cabecera Server de la web que escucha en ese puerto local (aunque pida contraseña), o ''."""
    try:
        response = urllib.request.urlopen('http://127.0.0.1:{}/static/logo.svg'.format(port), timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error
    except (OSError, ValueError):
        return ''
    return response.headers.get('Server') or ''


def is_ours(port):
    return server_name(port).startswith(SERVER_NAME)


def port_status(port):
    """'free' si se puede usar, 'ours' si ya lo usa TDT Online y 'busy' si lo usa otro programa."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Igual que el servidor: un puerto en TIME_WAIT cuenta como libre
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(('0.0.0.0', port))
        return 'free'
    except OSError:
        return 'ours' if is_ours(port) else 'busy'
    finally:
        probe.close()


def free_port_near(port, tries=50):
    for candidate in range(port + 1, min(port + 1 + tries, 65536)):
        if port_status(candidate) == 'free':
            return candidate
    return None
