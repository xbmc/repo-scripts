# -*- coding: utf-8 -*-
"""
The BOM's public FTP products (ftp://ftp.bom.gov.au/anon/gen/fwo/ - see http://www.bom.gov.au/catalogue/anon-ftp.shtml):

- per state, the latest observations from every station (IDx60920)
- per state, the 7-day precis (town) forecasts - icon, short text, min/max, rain chance & amount (e.g. IDV10753)
- the district & city forecasts - extended text, fire danger, UV alert (e.g. IDV10750, IDV10751)

The forecast town & districts come from the cached hints, or the bundled BOM gazetteer (the nearest town), so this
works from just a latitude/longitude.
"""

import datetime
import time
import re
import xml.etree.ElementTree as ElementTree

from ..data.ftp_products import PRECIS_PRODUCTS, DISTRICT_PRODUCTS, FIRE_PRODUCTS
from ..icons import bom_icon_code_to_descriptor
from ..models import new_day, new_observations
from ..places import FTP_STATE, town_by_aac, towns_by_distance
from ..util import log, parse_time, distance_km, local_datetime, local_midnight, parallel, round_or_none, to_number, uv_category

SOURCE_ID = 'bom_ftp'
NAME = 'BOM FTP'
PROVIDES = ('observations', 'forecast')
ATTRIBUTION = 'Weather data from the Bureau of Meteorology'

FTP_URL = 'ftp://ftp.bom.gov.au/anon/gen/fwo/'

OBSERVATIONS_PRODUCTS = {
    'VIC': 'IDV60920',
    'NSW': 'IDN60920',
    'QLD': 'IDQ60920',
    'SA': 'IDS60920',
    'WA': 'IDW60920',
    'TAS': 'IDT60920',
    'NT': 'IDD60920',
}

# How long (seconds) to cache each kind of product (the observations are updated every 10 minutes)
TTL = {'observations': 120, 'precis': 600, 'district': 900, 'fire': 900}

# Observations older than this are unusable (the station may have stopped reporting)
MAX_OBSERVATIONS_AGE = datetime.timedelta(minutes=90)
# How many of the nearest towns to try, if the nearest isn't in the forecasts
MAX_TOWNS = 10


class _Products:
    """
    Downloads (once per call) & parses the FTP XML products
    """

    def __init__(self, http):
        self.http = http
        self.parsed = {}

    def get(self, product, kind):
        if product not in self.parsed:
            url = f'{FTP_URL}{product}.xml'
            log.debug(f'Getting {url}')
            self.parsed[product] = ElementTree.fromstring(self.http.get_bytes(url, ttl=TTL[kind]))
        return self.parsed[product]


def _areas(xml, aac):
    return [area for area in xml.iter('area') if area.get('aac') == aac]


# OBSERVATIONS

def _station_elements(station):
    level = station.find('period/level')
    return {} if level is None else {element.get('type'): element for element in level.findall('element')}


def _station_time(station):
    period = station.find('period')
    return None if period is None else parse_time(period.get('time-utc'))


def _usable(station, now_utc):
    observed = _station_time(station)
    return ('air_temperature' in _station_elements(station) and observed is not None
            and datetime.timedelta(minutes=-5) <= now_utc - observed <= MAX_OBSERVATIONS_AGE)


def _find_station(ctx, xml):
    """
    The cached station if it's reporting, else the nearest station that is
    """
    stations = [s for s in xml.iter('station') if _usable(s, ctx.now_utc)]
    for hint in ('observation_station_id', 'bom_station_id'):
        station_id = to_number(ctx.hint(hint))
        if station_id is None:
            continue
        for station in stations:
            if to_number(station.get('bom-id')) == station_id:
                return station
        log.warning(f'Station {ctx.hint(hint)} is not reporting in the BOM FTP observations')
    if not stations:
        return None
    return min(stations, key=lambda s: distance_km(ctx.latitude, ctx.longitude, float(s.get('lat')), float(s.get('lon'))))


def _observations(station):
    elements = _station_elements(station)

    def value(element_type, digits=1):
        element = elements.get(element_type)
        return None if element is None else round_or_none(element.text, digits)

    wind_dir = elements.get('wind_dir')
    return new_observations(
        time=_station_time(station),
        station=station.get('description') or (station.get('stn-name') or '').title(),
        station_id=str(int(station.get('bom-id'))) if (station.get('bom-id') or '').isdigit() else station.get('bom-id'),
        temp=value('air_temperature'),
        feels_like=value('apparent_temp'),
        humidity=value('rel-humidity', None),
        dew_point=value('dew_point'),
        pressure=value('msl_pres') if 'msl_pres' in elements else value('pres'),
        wind_kmh=value('wind_spd_kmh', None),
        wind_dir=None if wind_dir is None or wind_dir.text in (None, 'CALM') else wind_dir.text,
        gust_kmh=value('gust_kmh', None),
        rain_since_9am=value('rainfall'),
    )


# FORECAST

def _local_date(period):
    start = period.get('start-time-local')
    return datetime.datetime.fromisoformat(start).date() if start else None


def _find_precis_area(ctx, products, state):
    """
    The cached precis area, else the nearest town that's in the forecasts
    """
    candidates = []
    if ctx.hint('precis_aac'):
        candidates.append(ctx.hint('precis_aac'))
    candidates += [town.aac for town in towns_by_distance(ctx.latitude, ctx.longitude, state, limit=MAX_TOWNS)]
    for aac in candidates:
        product = PRECIS_PRODUCTS.get(aac)
        if not product:
            continue
        areas = _areas(products.get(product, 'precis'), aac)
        if areas:
            return areas[0], products.get(product, 'precis')
        log.warning(f'Precis area {aac} is not in {product}')
    return None, None


def _same_place(area_description, town_name):
    """
    e.g. 'Melbourne' & 'Melbourne', 'Darwin City' & 'Darwin' - but not 'Geelong and Surf Coast' & 'Aireys Inlet'
    """
    if not area_description or not town_name:
        return False
    return area_description.lower().startswith(town_name.lower())


def _texts(period):
    """
    A forecast period's texts (or elements), with blank ones dropped
    """
    texts = {}
    for item in list(period.findall('text')) + list(period.findall('element')):
        value = (item.text or '').strip()
        if value:
            texts[item.get('type')] = value
    return texts


def _district_candidates(ctx, town):
    """
    The areas whose forecasts have the extended text, best first: the city ('metropolitan') area, then the public
    district.  (From a town's list of city areas, only one named the same as the town - e.g. Melbourne for Melbourne,
    but not Geelong for Aireys Inlet.)
    """
    candidates = []
    if ctx.hint('metropolitan_aac'):
        candidates.append(ctx.hint('metropolitan_aac'))
    if town:
        candidates += [aac for aac in town.metropolitan if _same_place((DISTRICT_PRODUCTS.get(aac) or (None, None))[1], town.name)]
    public_district = ctx.hint('public_district_aac') or (town.public_district if town else None)
    if public_district:
        candidates.append(public_district)
    return [aac for aac in candidates if aac in DISTRICT_PRODUCTS]


def _district_area(ctx, products, town):
    for aac in _district_candidates(ctx, town):
        product = DISTRICT_PRODUCTS[aac][0]
        try:
            areas = _areas(products.get(product, 'district'), aac)
        except Exception as inst:
            log.warning(f'Could not get district forecast {product}: {inst}')
            continue
        if areas:
            return areas[0]
    return None


def _fire_dangers(ctx, products, town):
    """
    Fire danger ratings by local date, from the fire district forecasts (for states whose district/city forecasts don't
    include them)
    """
    aac = ctx.hint('fire_district_aac') or (town.fire_district if town else None)
    product = FIRE_PRODUCTS.get(aac)
    if not product:
        return {}
    try:
        areas = _areas(products.get(product, 'fire'), aac)
    except Exception as inst:
        log.warning(f'Could not get fire danger forecast {product}: {inst}')
        return {}
    if not areas:
        return {}
    return {_local_date(period): _texts(period).get('fire_danger') for period in areas[0].findall('forecast-period')}


_UV_ALERT = re.compile(r'(\d{1,2}:\d{2}\s*[ap]m)\s*to\s*(\d{1,2}:\d{2}\s*[ap]m).*?reach\s*(\d+)', re.IGNORECASE)


def _uv_alert(text, local_date, tz):
    """
    'Sun protection 8:50am to 5:40pm, UV Index predicted to reach 13 [Extreme]' -> (start, end, index)
    """
    match = _UV_ALERT.search(text or '')
    if not match:
        return None, None, None

    def at(time_text):
        # (time.strptime, as datetime.strptime can raise TypeError after its first use in a Kodi session)
        parsed = time.strptime(time_text.replace(' ', '').upper(), '%I:%M%p')
        return local_datetime(local_date, tz, parsed.tm_hour, parsed.tm_min)

    return at(match.group(1)), at(match.group(2)), int(match.group(3))


def _rain_range(text):
    """
    '0 to 2 mm' -> (0, 2), '1 mm' -> (1, 1), None -> (None, None)
    """
    numbers = [float(n) for n in re.findall(r'\d+(?:\.\d+)?', text or '')]
    if not numbers:
        return None, None
    as_number = [int(n) if n == int(n) else n for n in numbers]
    return as_number[0], as_number[-1]


def _forecast(ctx, area, precis_xml, district_area):
    tz, today = ctx.tz, ctx.now.date()

    district_by_date = {}
    if district_area is not None:
        for period in district_area.findall('forecast-period'):
            district_by_date[_local_date(period)] = _texts(period)

    days = []
    for period in area.findall('forecast-period'):
        local_date = _local_date(period)
        if local_date is None or local_date < today:
            continue
        elements = texts = _texts(period)
        district = district_by_date.get(local_date) or {}
        uv_start, uv_end, uv_index = _uv_alert(district.get('uv_alert'), local_date, tz)
        rain_min, rain_max = _rain_range(elements.get('precipitation_range'))
        days.append(new_day(
            date=local_midnight(local_date, tz),
            short_text=texts.get('precis'),
            extended_text=district.get('forecast'),
            descriptor=bom_icon_code_to_descriptor(elements.get('forecast_icon_code')),
            temp_max=round_or_none(elements.get('air_temperature_maximum')),
            temp_min=round_or_none(elements.get('air_temperature_minimum')),
            rain_chance=round_or_none(texts.get('probability_of_precipitation')),
            rain_min=rain_min,
            rain_max=rain_max,
            uv_index=uv_index,
            uv_category=uv_category(uv_index),
            uv_start=uv_start,
            uv_end=uv_end,
            fire_danger=district.get('fire_danger'),
        ))
    if not days:
        raise RuntimeError(f"No forecast days for {area.get('description')}")
    issued = precis_xml.find('amoc/issue-time-utc')
    return {
        'days': days,
        'issued': parse_time(issued.text) if issued is not None else None,
        'region': area.get('description'),
    }


# THE SOURCE

def fetch(ctx, sections):
    state = FTP_STATE.get(ctx.state, ctx.state)
    if state not in OBSERVATIONS_PRODUCTS:
        raise RuntimeError(f'Unknown state [{ctx.state}] - can not use the BOM FTP products')
    products = _Products(ctx.http)

    def get_observations():
        station = _find_station(ctx, products.get(OBSERVATIONS_PRODUCTS[state], 'observations'))
        if station is None:
            raise RuntimeError('no station reporting')
        log.info(f"BOM FTP observations from {station.get('description')} ({station.get('bom-id')})")
        return _observations(station)

    def get_forecast():
        area, precis_xml = _find_precis_area(ctx, products, state)
        if area is None:
            raise RuntimeError('no precis forecast area found')
        town = town_by_aac(area.get('aac'))
        district_area = _district_area(ctx, products, town)
        ctx.set_hint('precis_aac', area.get('aac'))
        log.info(f"BOM FTP forecast for {area.get('description')} ({area.get('aac')}), extended text from "
                 f"{district_area.get('description') if district_area is not None else 'nowhere'}")
        forecast = _forecast(ctx, area, precis_xml, district_area)
        if any(day['fire_danger'] is None for day in forecast['days']):
            fire_dangers = _fire_dangers(ctx, products, town)
            for day in forecast['days']:
                day['fire_danger'] = day['fire_danger'] or fire_dangers.get(day['date'].date())
        return forecast

    getters = {'observations': get_observations, 'forecast': get_forecast}
    results = {}
    for section, result in parallel({s: getters[s] for s in sections if s in getters}).items():
        if isinstance(result, Exception):
            log.warning(f'BOM FTP {section} failed: {result}')
        else:
            results[section] = result
    return results
