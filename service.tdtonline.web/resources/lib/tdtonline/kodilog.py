"""Registro en kodi.log. Fuera de Kodi (pruebas en el PC) se escribe por consola.

Dentro de Kodi, siempre xbmc.log: lo que va a la consola, Kodi lo guarda a nivel debug y con el debug apagado se pierde.
"""
import sys

try:
    import xbmc
except ImportError:
    xbmc = None


def log(message, warning=False):
    text = '[TDT Online] {}'.format(message)
    if xbmc is None:
        sys.stdout.write(text + '\n')
    else:
        xbmc.log(text, xbmc.LOGWARNING if warning else xbmc.LOGINFO)
