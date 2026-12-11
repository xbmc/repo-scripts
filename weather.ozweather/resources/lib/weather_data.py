# -*- coding: utf-8 -*-
"""
OzWeather's glue to the auweather library (resources/lib/auweather - a copy, never edited here), which gets the
weather from the BOM's new API, falling back to the classic API, the BOM's FTP products, and finally Open-Meteo.

Provides auweather with a disk cache (each Kodi weather refresh is a fresh Python interpreter, so a memory cache
would be useless) and routes its log to Kodi's log.  The details auweather works out for each location (BOM place,
station, forecast areas, timezone...) are saved as 'hints', so later refreshes skip those lookups.
"""

import datetime
import hashlib
import json
import logging
import os
import time

import xbmcvfs

from bossanova808.constants import PROFILE
from bossanova808.utilities import get_setting
from bossanova808.logger import Logger

# noinspection PyPackages
from . import auweather
# noinspection PyPackages
from .auweather.http import Http
# noinspection PyPackages
from .auweather.util import get_timezone
# noinspection PyPackages
from .weather_common import build_weather_data, warnings_text

CACHE_PATH = xbmcvfs.translatePath('special://temp/ozweather/cache/')
# Cached responses are kept at most a day (place searches), so anything older than this is litter
CACHE_PRUNE_AGE = 2 * 24 * 60 * 60
HINTS_FILE = os.path.join(PROFILE, 'location_hints.json')

# The ForceDataSource setting (Troubleshooting): 0 = automatic, else these, in order
FORCEABLE_SOURCES = ['bom_new', 'bom_classic', 'bom_ftp', 'open_meteo']


class KodiLogHandler(logging.Handler):
    """
    Sends the auweather library's log messages to the Kodi log
    """

    def emit(self, record):
        try:
            message = f'auweather: {record.getMessage()}'
            if record.levelno >= logging.ERROR:
                Logger.error(message)
            elif record.levelno >= logging.WARNING:
                Logger.warning(message)
            elif record.levelno >= logging.INFO:
                Logger.info(message)
            else:
                Logger.debug(message)
        except Exception:
            self.handleError(record)


def _setup_logging():
    log = logging.getLogger('auweather')
    if not any(isinstance(handler, KodiLogHandler) for handler in log.handlers):
        log.addHandler(KodiLogHandler())
        log.setLevel(logging.DEBUG)
        log.propagate = False


class KodiCache:
    """
    A disk cache for auweather (see auweather/cache.py), one file per entry in Kodi's temp folder:
    a header line ('<expiry unix time> <s|b>' - text or bytes), then the value
    """

    def __init__(self, path=CACHE_PATH):
        self.path = path
        if not xbmcvfs.exists(path):
            xbmcvfs.mkdirs(path)

    def _file(self, key):
        return os.path.join(self.path, hashlib.sha1(key.encode('utf-8')).hexdigest() + '.cache')

    def get(self, key):
        path = self._file(key)
        if not xbmcvfs.exists(path):
            return None
        try:
            f = xbmcvfs.File(path)
            data = bytes(f.readBytes())
            f.close()
            header, _, value = data.partition(b'\n')
            expiry, kind = header.decode('ascii').split()
            if float(expiry) < time.time():
                return None
            return value.decode('utf-8') if kind == 's' else value
        except Exception as inst:
            Logger.warning(f'Could not read cache file {path}: {inst}')
            return None

    def set(self, key, value, ttl):
        if not ttl or ttl <= 0:
            return
        if isinstance(value, str):
            kind, value = 's', value.encode('utf-8')
        elif isinstance(value, (bytes, bytearray)):
            kind = 'b'
        else:
            kind, value = 's', json.dumps(value).encode('utf-8')
        path = self._file(key)
        f = xbmcvfs.File(path, 'w')
        ok = f.write(bytearray(f'{time.time() + ttl:.0f} {kind}\n'.encode('ascii') + bytes(value)))
        f.close()
        if not ok:
            Logger.warning(f'Could not write cache file {path}')

    def prune(self):
        """
        Delete entries long expired
        """
        try:
            _, files = xbmcvfs.listdir(self.path)
            cutoff = time.time() - CACHE_PRUNE_AGE
            for name in files:
                path = os.path.join(self.path, name)
                if xbmcvfs.Stat(path).st_mtime() < cutoff:
                    xbmcvfs.delete(path)
        except Exception as inst:
            Logger.warning(f'Could not prune the weather cache: {inst}')


def http(cache=None):
    _setup_logging()
    return Http(cache=cache or KodiCache())


# HINTS - per location (1 - 6), and only for the coordinates they were worked out for

def _load_all_hints():
    if not xbmcvfs.exists(HINTS_FILE):
        return {}
    try:
        f = xbmcvfs.File(HINTS_FILE)
        text = f.read()
        f.close()
        return json.loads(text) if text else {}
    except Exception as inst:
        Logger.warning(f'Could not read {HINTS_FILE}: {inst}')
        return {}


def _save_all_hints(all_hints):
    if not xbmcvfs.exists(PROFILE):
        xbmcvfs.mkdirs(PROFILE)
    f = xbmcvfs.File(HINTS_FILE, 'w')
    f.write(json.dumps(all_hints, indent=2, sort_keys=True))
    f.close()


def _coordinates_key(coordinates):
    return f'{coordinates[0]:.4f},{coordinates[1]:.4f}'


def load_hints(location):
    """
    The saved hints for the location - plus its BOM place ID (from choosing it in the settings), and anything cached
    in the settings by OzWeather 2.9.9
    """
    entry = _load_all_hints().get(location.index) or {}
    hints = {}
    if entry.get('coordinates') == _coordinates_key(location.coordinates):
        hints = entry.get('hints') or {}
    for hint, setting in (('bom_place_id', 'BOMPlaceID'), ('precis_aac', 'BOMPrecisAAC'), ('bom_station_id', 'BOMStationID'),
                          ('timezone', 'BOMTimezone'), ('state', 'BOMState')):
        if not hints.get(hint) and location.get(setting):
            hints[hint] = location.get(setting)
    return hints


def save_hints(location, hints):
    all_hints = _load_all_hints()
    entry = {'coordinates': _coordinates_key(location.coordinates),
             'hints': {k: v for k, v in hints.items() if k not in ('latitude', 'longitude') and v}}
    if all_hints.get(location.index) != entry:
        all_hints[location.index] = entry
        _save_all_hints(all_hints)


def forget_hints(index):
    all_hints = _load_all_hints()
    if all_hints.pop(str(index), None) is not None:
        _save_all_hints(all_hints)


def forced_source():
    try:
        forced = int(get_setting('ForceDataSource') or 0)
    except ValueError:
        forced = 0
    if 1 <= forced <= len(FORCEABLE_SOURCES):
        return FORCEABLE_SOURCES[forced - 1]
    return None


def get_weather_data(location):
    """
    Get the weather for the location, and build the Kodi weather window labels from it.

    :param location: LocationSettings
    :return: (weather_data dict, source id, source note), or (None, None, None) if no weather could be retrieved
    """
    coordinates = location.coordinates
    if not coordinates:
        Logger.error(f'No coordinates for location {location.display_name} - can not get the weather')
        return None, None, None

    forced = forced_source()
    if forced:
        Logger.warning(f'Weather data source forced to {auweather.SOURCE_NAMES[forced]} (see the Troubleshooting settings)')

    cache = KodiCache()
    hints = load_hints(location)
    Logger.info(f'Getting the weather for {location.display_name} {coordinates}, hints {hints}')
    started = time.time()
    weather = auweather.get_weather(coordinates[0], coordinates[1], hints=hints, sources=[forced] if forced else None,
                                    sections=('observations', 'forecast', 'warnings'), http=http(cache))
    Logger.info(f"Weather sources {weather['sources']} in {time.time() - started:.2f}s")
    for source_id, error in weather['errors'].items():
        Logger.warning(f'{auweather.SOURCE_NAMES.get(source_id, source_id)}: {error}')
    save_hints(location, weather['location'])
    cache.prune()

    observations, forecast = weather['observations'], weather['forecast']
    if not observations and not forecast:
        return None, None, None

    tz = get_timezone(weather['location']['timezone'])
    now = datetime.datetime.now(tz)
    if weather['sources'].get('observations') == 'open_meteo':
        observations_note = "(Current weather modelled by Open-Meteo.com.)"
    elif observations:
        observations_note = ""
    else:
        observations = {'temp': ""}
        observations_note = "(No current weather observations are available.)"
    weather_data = build_weather_data(observations, forecast['days'] if forecast else [], tz, now,
                                      warnings_text=warnings_text(weather['warnings'], location.name, now),
                                      region=forecast['region'] if forecast else "",
                                      observations_note=observations_note,
                                      forecast_issued=forecast['issued'] if forecast else None)

    source = weather['sources'].get('forecast') or weather['sources'].get('observations')
    note = f"(forced: {auweather.SOURCE_NAMES[forced]})" if forced else auweather.fallback_note(weather)
    return weather_data, source, note


def search_locations(text):
    """
    :return: places matching the text (from the BOM's new API, else the classic API, else Open-Meteo), each a dict
    with name, state, postcode, latitude, longitude, and bom_place_id (new API) or geohash (classic API)
    """
    source_id, places = auweather.search_locations(text, http=http())
    Logger.info(f'Location search for [{text}] via {auweather.SOURCE_NAMES.get(source_id, source_id)}: {places}')
    return places
