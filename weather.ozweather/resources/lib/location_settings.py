# -*- coding: utf-8 -*-
import re

from bossanova808.constants import ADDON
from bossanova808.utilities import get_setting
from bossanova808.logger import Logger

# noinspection PyPackages
from .auweather.util import geohash_decode, geohash_encode

# Details OzWeather 2.9.9 cached in the settings (now kept as hints - see weather_data.py).
# Cleared whenever a location is (re)chosen in the settings.
CACHED_KEYS = ['BOMPlaceID', 'BOMPrecisAAC', 'BOMStationID', 'BOMTimezone', 'BOMState']


class LocationSettings:
    """
    The settings for one of the (up to 6) OzWeather locations, e.g. Location1BOM = 'Ascot Vale, VIC 3032 (r1r11df)'
    """

    def __init__(self, index):
        self.index = str(index)
        self.prefix = f'Location{index}'

    def get(self, key):
        return get_setting(self.prefix + key) or ""

    def set(self, key, value):
        value = "" if value is None else str(value)
        if self.get(key) != value:
            Logger.debug(f"Setting {self.prefix}{key} to [{value}]")
            ADDON.setSetting(self.prefix + key, value)

    def clear_cache(self):
        # noinspection PyPackages
        from .weather_data import forget_hints
        for key in CACHED_KEYS:
            self.set(key, "")
        forget_hints(self.index)

    @property
    def display_name(self):
        return self.get('BOM')

    @property
    def name(self):
        """
        Just the place name, e.g. 'Ascot Vale'
        """
        return self.display_name.split(',')[0].strip()

    @property
    def state(self):
        """
        e.g. 'VIC' - cached from the new API, else from the display name
        """
        cached = self.get('BOMState')
        if cached:
            return cached.upper()
        match = re.search(r',\s*([A-Za-z]{2,3})\b', self.display_name)
        return match.group(1).upper() if match else ""

    @property
    def geohash(self):
        """
        The classic API's location geohash - or, for locations chosen via the new API, one calculated from the coordinates
        """
        geohash = self.get('BOMGeoHash')
        if not geohash and self.coordinates:
            geohash = geohash_encode(*self.coordinates)
        return geohash

    @property
    def coordinates(self):
        """
        (latitude, longitude) from the settings, or from the geohash
        """
        try:
            return float(self.get('Lat')), float(self.get('Lon'))
        except ValueError:
            return geohash_decode(self.get('BOMGeoHash'))
