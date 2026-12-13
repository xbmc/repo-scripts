# -*- coding: utf-8 -*-
"""
What a source needs to know about the location and the request - created by get_weather() for each call.
"""

from .places import nearest_town, town_by_aac
from .util import get_timezone, utc_now


class Context:

    def __init__(self, latitude, longitude, hints=None, http=None, now_utc=None):
        from .http import Http
        self.latitude = float(latitude)
        self.longitude = float(longitude)
        self.hints = {k: v for k, v in (hints or {}).items() if v not in (None, '')}
        self.http = http or Http()
        self.now_utc = now_utc or utc_now()
        self._town = None
        self._tz = None

    def hint(self, key):
        return self.hints.get(key)

    def set_hint(self, key, value):
        if value not in (None, ''):
            self.hints[key] = value

    @property
    def town(self):
        """
        The location's BOM forecast town - the cached precis area if there is one, else the nearest town
        """
        if self._town is None:
            self._town = town_by_aac(self.hint('precis_aac')) or nearest_town(self.latitude, self.longitude)
        return self._town

    @property
    def timezone_name(self):
        return self.hint('timezone') or (self.town.timezone if self.town else None) or 'Australia/Sydney'

    @property
    def tz(self):
        if self._tz is None or getattr(self._tz, 'zone', getattr(self._tz, 'key', None)) != self.timezone_name:
            self._tz = get_timezone(self.timezone_name)
        return self._tz

    @property
    def now(self):
        """
        Now, in the location's timezone
        """
        return self.now_utc.astimezone(self.tz)

    @property
    def state(self):
        return self.hint('state') or (self.town.state if self.town else None)

    @property
    def name(self):
        return self.hint('name') or (self.town.name if self.town else None)
