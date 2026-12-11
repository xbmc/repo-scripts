# -*- coding: utf-8 -*-
"""
Offline place lookups from the bundled BOM forecast town gazetteer (data/places.py) - no network needed.
Turns a latitude/longitude into the nearest BOM forecast town, with its state, timezone and forecast districts.
"""

from .data.places import PLACES
from .util import distance_km

# The ACT's forecasts & observations are in the NSW products
FTP_STATE = {'ACT': 'NSW'}


class Town:
    __slots__ = ('aac', 'name', 'state', 'timezone', 'latitude', 'longitude', 'public_district', 'fire_district', 'metropolitan')

    def __init__(self, row):
        (self.aac, self.name, self.state, self.timezone, self.latitude, self.longitude,
         self.public_district, self.fire_district, self.metropolitan) = row

    def distance_km(self, latitude, longitude):
        return distance_km(latitude, longitude, self.latitude, self.longitude)

    def __repr__(self):
        return f'Town({self.name}, {self.state} {self.aac})'


TOWNS = [Town(row) for row in PLACES]
_BY_AAC = {town.aac: town for town in TOWNS}


def town_by_aac(aac):
    return _BY_AAC.get(aac)


def towns_by_distance(latitude, longitude, state=None, limit=None):
    """
    BOM forecast towns, nearest first (optionally only those in a state)
    """
    towns = [t for t in TOWNS if not state or t.state == state or FTP_STATE.get(t.state) == state]
    towns.sort(key=lambda t: t.distance_km(latitude, longitude))
    return towns[:limit] if limit else towns


def nearest_town(latitude, longitude, state=None):
    towns = towns_by_distance(latitude, longitude, state, limit=1)
    return towns[0] if towns else None
