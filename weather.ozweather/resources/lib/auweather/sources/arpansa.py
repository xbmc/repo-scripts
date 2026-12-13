# -*- coding: utf-8 -*-
"""
ARPANSA's real-time UV index, measured at a handful of sites (mostly capital cities) - used for the current UV index
when the location is near one of them.  https://www.arpansa.gov.au/our-services/monitoring/ultraviolet-radiation-monitoring/ultraviolet-radation-data-information

Conditions of use (summarised): acknowledge ARPANSA as the source ('UV observations courtesy of ARPANSA'); don't
associate the data with promoting goods/services or advertising; developers should let ARPANSA know they use it
(uv.index@arpansa.gov.au); qualify reliance on the data (it's measured, not a forecast, and sites go offline).
"""

import datetime
import time
import xml.etree.ElementTree as ElementTree

from ..util import log, distance_km, round_or_none, uv_category, to_number

SOURCE_ID = 'arpansa'
NAME = 'ARPANSA'
PROVIDES = ('uv_now',)
ATTRIBUTION = 'UV observations courtesy of ARPANSA'

URL = 'https://uvdata.arpansa.gov.au/xml/uvvalues.xml'

# How long (seconds) to cache the data (updated every minute)
TTL = 60

# How close a site must be for its UV index to stand for the location's
MAX_DISTANCE_KM = 50

# Measurements older than this are unusable
MAX_AGE = datetime.timedelta(minutes=30)

# ARPANSA's site ids (the XML's location id) -> (latitude, longitude) of the detector
SITES = {
    'Adelaide': (-34.92, 138.62),
    'Alice Springs': (-23.80, 133.89),
    'Brisbane': (-27.45, 153.03),
    'Canberra': (-35.31, 149.20),
    'Darwin': (-12.43, 130.89),
    'Emerald': (-23.52, 148.16),
    'Gold Coast': (-28.03, 153.40),
    'Kingston': (-42.99, 147.29),
    'Melbourne': (-37.73, 145.10),
    'Newcastle': (-32.90, 151.72),
    'Perth': (-31.92, 115.96),
    'Sydney': (-33.88, 151.03),
    'Townsville': (-19.33, 146.76),
}


def nearest_site(latitude, longitude):
    """
    :return: (site, distance km) of the nearest ARPANSA site
    """
    return min(((site, distance_km(latitude, longitude, *coordinates)) for site, coordinates in SITES.items()), key=lambda s: s[1])


def fetch(ctx, sections):
    if 'uv_now' not in sections:
        return {}
    site, distance = nearest_site(ctx.latitude, ctx.longitude)
    if distance > MAX_DISTANCE_KM:
        log.debug(f'Nearest ARPANSA UV site {site} is {distance:.0f}km away - too far to use')
        return {}
    xml = ElementTree.fromstring(ctx.http.get_bytes(URL, ttl=TTL))
    for location in xml.iter('location'):
        if location.get('id') != site:
            continue
        if (location.findtext('status') or '').strip().lower() != 'ok':
            raise RuntimeError(f'ARPANSA site {site} is unavailable')
        # utcdatetime is e.g. 2026/12/10 05:16
        # (time.strptime, as datetime.strptime can raise TypeError after its first use in a Kodi session)
        reading_time = datetime.datetime(*time.strptime(location.findtext('utcdatetime').strip(), '%Y/%m/%d %H:%M')[:6],
                                         tzinfo=datetime.timezone.utc)
        if ctx.now_utc - reading_time > MAX_AGE:
            raise RuntimeError(f'ARPANSA site {site} reading is stale ({reading_time})')
        index = round_or_none(location.findtext('index'), 1)
        if to_number(index) is None:
            raise RuntimeError(f'No UV index for ARPANSA site {site}')
        return {'uv_now': {'index': index, 'category': uv_category(index), 'time': reading_time.astimezone(ctx.tz),
                           'site': site, 'distance_km': round(distance, 1)}}
    raise RuntimeError(f'ARPANSA site {site} is not in the data')
