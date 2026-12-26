# -*- coding: utf-8 -*-
"""
The BOM's new API (api.bom.gov.au/apikey/v1), as used by the BOM website since the classic API was blocked in
December 2026.  It's undocumented - https://github.com/bremor/bureau_of_meteorology 'api doc/NewAPI.md' (v2 branch)
is the best description of it.

Locations are 'places' (e.g. o2141205888 = Ascot Vale), each with a forecast grid cell, a precis forecast area
(e.g. VIC_PT042), forecast/fire/metropolitan districts, and its nearest & nearby observation stations.
"""

import datetime
from decimal import Decimal, ROUND_DOWN
from urllib.parse import quote

from ..http import HttpError
from ..icons import bom_icon_code_to_descriptor
from ..models import new_day, new_hour, new_observations, new_warning
from ..util import (log, parse_time, mps_to_kmh, degrees_to_compass, first_not_none, parallel, round_or_none, round_bom_temp,
                    to_number, uv_category)

SOURCE_ID = 'bom_new'
NAME = 'BOM new API'
PROVIDES = ('observations', 'forecast', 'warnings', 'hourly')
ATTRIBUTION = 'Weather data from the Bureau of Meteorology'

API_URL = 'https://api.bom.gov.au/apikey/v1'

# The API only answers requests that look like they come from the BOM website
HEADERS = {
    'Origin': 'https://www.bom.gov.au',
    'Referer': 'https://www.bom.gov.au/',
}

# Place details - only nearby stations that actually measure temperature.  Not match_coastal_status, as that can skip
# the closest station (e.g. Essendon Airport for Ascot Vale, which the BOM website does use)
PLACE_DETAILS_PARAMS = {
    'filter': 'nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB',
    'radius': 100000,
    'nearby_limit': 10,
}

# How long (seconds) to cache each kind of response
TTL = {
    'search': 86400,
    'place': 21600,
    'observations': 120,
    'daily': 600,
    'hourly': 600,
    'texts': 900,
    'astro': 43200,
    'warnings': 120,
}

# A place found from coordinates, but further than this from them, isn't used for the forecast - the grid cell at the
# coordinates is (as the BOM website does)
MAX_PLACE_GRID_DISTANCE_M = 12000
# Kept as the coordinates' grid when the BOM gives none, so it isn't looked up again every time
NO_COORDINATE_GRID = {'x': None, 'y': None, 'preferred': False}

# Observations older than this are unusable (the station may have stopped reporting)
MAX_OBSERVATIONS_AGE = datetime.timedelta(minutes=60)
# The BOM can stamp an observation at the next ten-minute boundary, ahead of the clock
MAX_OBSERVATIONS_FUTURE_SKEW = datetime.timedelta(minutes=12)
# How many nearby stations to try, if the nearest station has no usable observations
MAX_NEARBY_STATIONS = 3


def _get(http, path, params=None, ttl=None):
    return http.get_json(f'{API_URL}/{path}', params=params, headers=HEADERS, ttl=ttl)


def _optional(http, description, path, params=None, ttl=None):
    """
    Get an optional extra - log, and return None, on any failure
    """
    try:
        return _get(http, path, params, ttl)
    except Exception as inst:
        log.warning(f'Could not get {description} from the BOM new API: {inst}')
        return None


# LOCATIONS

def search(http, text, limit=20):
    """
    BOM places matching the text, as the BOM website's search box gives them.

    :return: list of {name, state, postcode, latitude, longitude, bom_place_id}
    """
    json = _get(http, 'locations/places/autocomplete', {'name': text, 'limit': limit, 'website-sort': 'true'}, TTL['search'])
    results = []
    for candidate in json.get('candidates') or []:
        if not candidate.get('id') or candidate.get('type', 'place') != 'place':
            continue
        state = candidate.get('state')
        postcode = candidate.get('postcode')
        coordinate = candidate.get('coordinate') or {}
        results.append({
            'name': candidate.get('name'),
            'state': state.get('abbrev') if isinstance(state, dict) else state,
            'postcode': postcode.get('name') if isinstance(postcode, dict) else postcode,
            'latitude': to_number(coordinate.get('latitude')),
            'longitude': to_number(coordinate.get('longitude')),
            'bom_place_id': candidate['id'],
        })
    return results


def place_at(http, latitude, longitude):
    """
    The BOM place at the given coordinates (as the BOM website's 'use my location' does).  The place may be some way
    off, so the forecast grid cell at the coordinates themselves is returned too.

    :return: (place ID, {x, y, timezone, preferred} for the coordinates' grid cell, or None if not given) -
        preferred if the place is too far away for its own grid cell to be the better forecast
    """
    json = _get(http, 'locations/places/search', {
        'coordinate': f'"{longitude:.3f},{latitude:.3f}"',
        'filter': 'type:place,nearby_type:bom_stn',
        'radius': 100000,
        'website-sort': 'true',
    }, TTL['place'])
    place = json.get('place') or {}
    if not place.get('id'):
        raise RuntimeError(f'No BOM place found at {latitude},{longitude}')
    distance = to_number(place.get('distance'))
    log.info(f"BOM place at {latitude},{longitude} is {place.get('name')} ({place['id']}), distance {distance} m")

    information = json.get('coordinate_information') or {}
    grid = (information.get('gridcells') or {}).get('forecast') or {}
    if grid.get('x') is None or grid.get('y') is None:
        return place['id'], None
    return place['id'], {
        'x': grid['x'],
        'y': grid['y'],
        'timezone': information.get('timezone'),
        'preferred': distance is not None and distance > MAX_PLACE_GRID_DISTANCE_M,
    }


def place_details(http, place_id):
    json = _get(http, f"locations/places/details/place/{quote(str(place_id), safe='')}", PLACE_DETAILS_PARAMS, TTL['place'])
    place = json.get('place') or {}
    hierarchy = place.get('location_hierarchy') or {}
    if not (place.get('gridcells') or {}).get('forecast') or not (hierarchy.get('nearest') or {}).get('id'):
        raise RuntimeError(f'Incomplete BOM place details for {place_id}: {json}')
    return place


def _aac(hierarchy, key):
    value = hierarchy.get(key)
    if isinstance(value, list):
        value = value[0] if value else None
    return (value or {}).get('aac') if isinstance(value, dict) else None


def _metropolitan_aac(hierarchy):
    """
    The metropolitan (city forecast) area named the same as the precis area, e.g. Melbourne - if there is one
    """
    precis_description = (hierarchy.get('precis_fcst') or {}).get('description')
    for area in hierarchy.get('metropolitan') or []:
        if area.get('aac') and precis_description and area.get('description') == precis_description:
            return area['aac']
    return None


def _update_hints(ctx, place_id, place):
    hierarchy = place.get('location_hierarchy') or {}
    state = place.get('state')
    ctx.set_hint('bom_place_id', place_id)
    ctx.set_hint('name', place.get('name'))
    ctx.set_hint('state', state.get('abbrev') if isinstance(state, dict) else state)
    coordinate_grid = ctx.hint('bom_coordinate_grid') or {}
    ctx.set_hint('timezone', (coordinate_grid.get('preferred') and coordinate_grid.get('timezone')) or place.get('timezone'))
    ctx.set_hint('bom_station_id', str((hierarchy.get('nearest') or {}).get('id') or '') or None)
    ctx.set_hint('precis_aac', _aac(hierarchy, 'precis_fcst'))
    ctx.set_hint('public_district_aac', _aac(hierarchy, 'public_district'))
    ctx.set_hint('fire_district_aac', _aac(hierarchy, 'fire_district'))
    ctx.set_hint('metropolitan_aac', _metropolitan_aac(hierarchy))


# OBSERVATIONS

def _usable_observations(json, now_utc):
    obs = (json or {}).get('obs') or {}
    temp = (obs.get('temp') or {}).get('dry_bulb_1min_cel')
    observed = parse_time(obs.get('datetime_utc'))
    return (to_number(temp) is not None and observed is not None
            and -MAX_OBSERVATIONS_FUTURE_SKEW <= now_utc - observed <= MAX_OBSERVATIONS_AGE)


def _station_number(station_id):
    text = str(station_id or '').strip()
    return str(int(text)) if text.isdigit() else text


def latest_observations(http, hierarchy, now_utc, preferred_station_id=None):
    """
    The latest observations from the place's nearest station (or the preferred station, if one is given) - or, if it
    has none usable (e.g. it's down), from the first of the place's nearby stations that does.

    :return: (observations json, the station used) - raises if there are none usable
    """
    nearest = hierarchy['nearest']
    nearby = [s for s in (hierarchy.get('nearby') or []) if isinstance(s, dict) and s.get('id')]
    candidates = [nearest] + [s for s in nearby if str(s['id']) != str(nearest['id'])][:MAX_NEARBY_STATIONS]
    preferred = _station_number(preferred_station_id)
    if preferred:
        candidates = [{'id': preferred, 'name': f'station {preferred}'}] + [s for s in candidates if _station_number(s['id']) != preferred]

    for station in candidates:
        try:
            json = _get(http, f"observations/latest/{quote(str(station['id']), safe='')}/atm/surf_air", {'include_qc_results': 'false'}, TTL['observations'])
        except HttpError as inst:
            # 404 = no observations for this station; anything else means the API itself is failing
            if inst.status != 404:
                raise
            log.warning(f"No observations from station {station.get('name')} ({station['id']}) - HTTP 404")
            continue
        if _usable_observations(json, now_utc):
            if station is not candidates[0]:
                log.info(f"Using observations from nearby station {station.get('name')} ({station['id']}), "
                         f"as station {candidates[0].get('name')} ({candidates[0]['id']}) has none usable")
            return json, station
        log.warning(f"Observations from station {station.get('name')} ({station['id']}) are missing or stale")

    raise RuntimeError(f"No usable observations from station {candidates[0].get('name')} ({candidates[0]['id']}) or the nearby stations")


def _observations(json, station):
    obs = json.get('obs') or {}
    temp = obs.get('temp') or {}
    wind = obs.get('wind') or {}
    pressure = obs.get('pres') or {}
    identity = (json.get('stn') or {}).get('identity') or {}
    return new_observations(
        time=parse_time(obs.get('datetime_utc')),
        station=identity.get('bom_stn_name') or station.get('name'),
        station_id=str(identity.get('bom_stn_num') or station.get('id')),
        temp=round_or_none(temp.get('dry_bulb_1min_cel'), 1),
        feels_like=round_or_none(temp.get('apparent_1min_cel'), 1),
        humidity=round_or_none(temp.get('rel_hum_percent')),
        dew_point=round_or_none(temp.get('dew_pnt_1min_cel'), 1),
        pressure=round_or_none(first_not_none(pressure.get('msl_hpa'), pressure.get('qnh_hpa')), 1),
        wind_kmh=mps_to_kmh(first_not_none(wind.get('speed_10m_mps'), wind.get('speed_10m_avg_mps'))),
        wind_dir=wind.get('dirn_10m_ord') or degrees_to_compass(wind.get('dirn_10m_deg_t')),
        # The current gust, as the BOM website shows - 'max' is a running peak, so only used if there's no current one
        gust_kmh=mps_to_kmh(first_not_none(wind.get('gust_speed_10m_mps'), wind.get('gust_speed_10m_max_mps'))),
        rain_since_9am=round_or_none((obs.get('precip') or {}).get('since_0900lct_total_mm'), 1),
    )


# FORECAST

def _text_aac_groups(ctx):
    """
    The areas to get the extended text & fire danger for - the BOM rejects (HTTP 422) some mixes of area types in one
    request, so: the forecast & fire districts together (as the BOM website does), then the metropolitan area
    """
    groups = []
    districts = [aac for aac in (ctx.hint('public_district_aac'), ctx.hint('fire_district_aac')) if aac]
    if districts:
        groups.append(districts)
    if ctx.hint('metropolitan_aac'):
        groups.append([ctx.hint('metropolitan_aac')])
    return groups


def _texts_by_date(texts_jsons):
    """
    date_utc -> [the text items for that date, from each response]
    """
    merged = {}
    for json in texts_jsons:
        for item in ((json or {}).get('fcst') or {}).get('daily') or []:
            merged.setdefault(item.get('date_utc'), []).append(item)
    return merged


def _weather_texts(item):
    return (((item or {}).get('atm') or {}).get('surf_air') or {}).get('weather') or {}


def _pick_extended_text(items):
    """
    The most local extended forecast text for a day
    """
    weathers = [_weather_texts(item) for item in items]
    for key in ('locality_text', 'metropolitan_text', 'public_district_text', 'district_text', 'region_text'):
        for weather in weathers:
            if weather.get(key):
                return weather[key]
    return None


def _pick_fire_danger(items):
    """
    The fire danger rating (e.g. 'Moderate') for a day, from the fire district's texts:
    {'rating': {'fire_district_code': 'Moderate', 'public_district_code': 'Moderate', 'fire_behaviour_index': 13}, ...}
    """
    for item in items:
        fire_danger = (((item or {}).get('terr') or {}).get('surf_land') or {}).get('fire_danger')
        if isinstance(fire_danger, str) and fire_danger.strip():
            return fire_danger.strip()
        if not isinstance(fire_danger, dict):
            continue
        rating = fire_danger.get('rating') if isinstance(fire_danger.get('rating'), dict) else {}
        for value in (rating.get('fire_district_code'), rating.get('public_district_code'), fire_danger.get('category'),
                      fire_danger.get('locality_text'), fire_danger.get('metropolitan_text'),
                      fire_danger.get('public_district_text'), fire_danger.get('region_text')):
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _forecast(ctx, place, daily_json, precis_json, text_jsons, astro_json):
    tz, now = ctx.tz, ctx.now

    # The daily data includes past days - start from today (the last day starting before now)
    daily = ((daily_json.get('fcst') or {}).get('daily')) or []
    today_index = 0
    for i, day in enumerate(daily):
        date = parse_time(day.get('date_utc'))
        if date and date <= now:
            today_index = i
    daily = daily[today_index:]
    if not daily:
        raise RuntimeError('No daily forecast')

    precis_by_date = _texts_by_date([precis_json])
    texts_by_date = _texts_by_date(text_jsons)
    astro_by_date = {item.get('date_utc'): item.get('astro') or {} for item in ((astro_json or {}).get('fcst') or {}).get('daily') or []}

    days = []
    for day in daily:
        date_utc = day.get('date_utc')
        surf_air = (day.get('atm') or {}).get('surf_air') or {}
        precip = surf_air.get('precip') or {}
        radiation = surf_air.get('radiation') or {}
        precis_items = precis_by_date.get(date_utc) or []
        text_items = texts_by_date.get(date_utc) or []
        astro = astro_by_date.get(date_utc) or day.get('astro') or {}
        # Rain - the 75% chance amount at least, up to the 25% chance amount (as the BOM website shows)
        rain_high = first_not_none(precip.get('exceeding_25percentchance_total_mm'), precip.get('exceeding_50percentchance_total_mm'))
        rain_low = first_not_none(precip.get('exceeding_75percentchance_total_mm'), 0)
        uv_index = round_or_none(radiation.get('uv_clear_sky_max_code'))
        days.append(new_day(
            date=parse_time(date_utc).astimezone(tz),
            short_text=_weather_texts(precis_items[0]).get('precis_text') if precis_items else None,
            extended_text=_pick_extended_text(text_items),
            descriptor=bom_icon_code_to_descriptor((surf_air.get('weather') or {}).get('icon_code')),
            temp_max=round_bom_temp(surf_air.get('temp_max_cel')),
            temp_min=round_bom_temp(surf_air.get('temp_min_cel')),
            rain_chance=round_or_none(precip.get('any_probability_percent')),
            rain_min=None if rain_high is None else max(0, int(to_number(rain_low) // 1)),
            rain_max=None if rain_high is None else max(0, round_or_none(rain_high)),
            uv_index=uv_index,
            uv_category=uv_category(uv_index),
            uv_start=parse_time(radiation.get('uv_period_start')),
            uv_end=parse_time(radiation.get('uv_period_end')),
            sunrise=parse_time(astro.get('sunrise_utc')),
            sunset=parse_time(astro.get('sunset_utc')),
            fire_danger=_pick_fire_danger(text_items),
        ))
    hierarchy = place.get('location_hierarchy') or {}
    return {
        'days': days,
        'issued': parse_time((daily_json.get('meta') or {}).get('issue_time_utc')),
        'region': (hierarchy.get('precis_fcst') or {}).get('description'),
    }


# FORECAST GRID

def _forecast_grids(place, coordinate_grid):
    """
    The grid cells to get the forecast for, best first: the place's, and the one at the coordinates (if known, and
    different) - which comes first if the place is far from them
    """
    grids = [place['gridcells']['forecast']]
    if coordinate_grid and coordinate_grid.get('x') is not None and coordinate_grid.get('y') is not None \
            and (coordinate_grid['x'], coordinate_grid['y']) != (grids[0].get('x'), grids[0].get('y')):
        grids.insert(0 if coordinate_grid.get('preferred') else 1, coordinate_grid)
    return grids


def _grid_forecast(http, kind, grids, params, ttl):
    """
    The forecast of this kind (daily, 1hourly...) from the first of the grid cells that has one
    """
    for i, grid in enumerate(grids):
        try:
            return _get(http, f"forecasts/{kind}/{grid['x']}/{grid['y']}", params, ttl)
        except HttpError as inst:
            if inst.status != 404 or i == len(grids) - 1:
                raise
            log.warning(f"No {kind} forecast for grid {grid['x']},{grid['y']} - trying the next")


# HOURLY

# How many hours of the hourly forecast to keep
HOURS = 72


def _rain_range(precip):
    """
    (min, max) rain in mm - the 75% chance amount at least, up to the 25% chance amount (as the BOM website shows)
    """
    high = first_not_none(precip.get('exceeding_25percentchance_total_mm'), precip.get('exceeding_50percentchance_total_mm'))
    if high is None:
        return None, None
    low = first_not_none(precip.get('exceeding_75percentchance_total_mm'), 0)
    return max(0, int(to_number(low) // 1)), max(0, round_or_none(high))


def _hourly_rain_range(precip, hours):
    """
    (min, max) rain in mm for one hour of a forecast period of this many hours - the period's range spread evenly
    across its hours, to 1 decimal place
    """
    high = to_number(first_not_none(precip.get('exceeding_25percentchance_total_mm'), precip.get('exceeding_50percentchance_total_mm')))
    if high is None:
        return None, None
    low = to_number(first_not_none(precip.get('exceeding_75percentchance_total_mm'), 0)) or 0
    hours = max(1, hours)
    return max(0, round(low / hours, 1)), max(0, round(high / hours, 1))


def _hourly(ctx, hourly_json, three_hourly_json):
    """
    The 1 hourly forecast (temperature, wind etc.), with the rain & weather from the 3 hourly forecast period
    each hour is in (its rain amounts spread across the period's hours)
    """
    periods = []
    for day in (three_hourly_json or {}).get('fcst') or []:
        for period in day.get('3hourly') or []:
            start, end = parse_time(period.get('start_time_utc')), parse_time(period.get('end_time_utc'))
            if start and end:
                periods.append((start, end, (period.get('atm') or {}).get('surf_air') or {}))
    period_hours = {(start, end): round((end - start).total_seconds() / 3600) for start, end, _ in periods}

    start_from = ctx.now_utc.replace(minute=0, second=0, microsecond=0)
    hours = []
    for day in (hourly_json or {}).get('fcst') or []:
        for item in day.get('1hourly') or []:
            time = parse_time(item.get('time_utc'))
            if time is None or time < start_from:
                continue
            surf_air = (item.get('atm') or {}).get('surf_air') or {}
            wind = surf_air.get('wind') or {}
            start, end, period = next(((start, end, air) for start, end, air in periods if start <= time < end), (None, None, {}))
            precip = period.get('precip') or {}
            rain_min, rain_max = _hourly_rain_range(precip, period_hours.get((start, end), 3))
            hours.append(new_hour(
                time=time,
                temp=round_or_none(surf_air.get('temp_cel'), 1),
                feels_like=round_or_none(surf_air.get('temp_apparent_cel'), 1),
                humidity=round_or_none(surf_air.get('hum_relative_percent')),
                wind_kmh=mps_to_kmh(wind.get('speed_10m_avg_mps')),
                wind_dir=degrees_to_compass(wind.get('dirn_10m_deg_t')),
                gust_kmh=mps_to_kmh(wind.get('gust_speed_10m_max_mps')),
                rain_chance=round_or_none(first_not_none(precip.get('precip_any_probability_percent'), precip.get('any_probability_percent'))),
                rain_min=rain_min,
                rain_max=rain_max,
                descriptor=bom_icon_code_to_descriptor((period.get('weather') or {}).get('icon_code')),
                uv_index=round_or_none((surf_air.get('radiation') or {}).get('uv_clear_sky_code')),
            ))
    hours.sort(key=lambda hour: hour['time'])
    if not hours:
        raise RuntimeError('No hourly forecast')
    return {'hours': hours[:HOURS], 'issued': parse_time(((hourly_json or {}).get('meta') or {}).get('issue_time_utc'))}


# WARNINGS

# The BOM's warning type codes (as on its website's warnings page):
#   WBU bushwalkers weather alert, WCH coastal hazard, WFW fire weather, WFL flood, WFT flood watch, WFR frost,
#   WHS hazardous surf, WHW heatwave, WMS marine wind, WOW ocean wind, WRW road weather alert,
#   WST (or STW) severe thunderstorm, WSW (or SWW) severe weather, WSG sheep graziers, WTC tropical cyclone, WTW tsunami
# Those for the sea or the coast as a whole, flagged as marine (codes starting WM are too)
MARINE_WARNING_TYPES = {'WOW', 'WHS', 'WCH'}


def _warnings(json, now_utc):
    warnings = []
    for warning in (json or {}).get('warnings') or []:
        title = warning.get('title') or warning.get('short_title')
        if not title:
            continue
        expires = parse_time(first_not_none(warning.get('expires_datetime_utc'), warning.get('expiry_time'), warning.get('expiry_time_utc')))
        if expires and expires < now_utc:
            continue
        warning_type = str(warning.get('type') or '')
        warnings.append(new_warning(
            id=warning.get('id'),
            title=title,
            sub_title=warning.get('sub_title'),
            type=warning_type or None,
            severity=warning.get('severity_code'),
            issued=parse_time(first_not_none(warning.get('issue_datetime_utc'), warning.get('issue_time'))),
            expires=expires,
            # Marine, ocean & coastal warnings (e.g. 'Marine Wind Warning' for a whole coast)
            marine='marine' in title.lower() or warning_type.upper().startswith('WM') or warning_type.upper() in MARINE_WARNING_TYPES,
        ))
    return warnings


# THE SOURCE

def fetch(ctx, sections):
    http = ctx.http
    place_id = ctx.hint('bom_place_id')
    if not place_id:
        place_id, coordinate_grid = place_at(http, ctx.latitude, ctx.longitude)
        ctx.set_hint('bom_coordinate_grid', coordinate_grid or dict(NO_COORDINATE_GRID))
    elif not ctx.hint('bom_coordinate_grid'):
        # A place saved before the coordinates' grid was kept - look that up once, keeping the saved place
        try:
            ctx.set_hint('bom_coordinate_grid', place_at(http, ctx.latitude, ctx.longitude)[1] or dict(NO_COORDINATE_GRID))
        except Exception as inst:
            log.warning(f'Could not find the forecast grid at {ctx.latitude},{ctx.longitude}: {inst}')
    place = place_details(http, place_id)
    _update_hints(ctx, place_id, place)
    hierarchy = place.get('location_hierarchy') or {}
    grids = _forecast_grids(place, ctx.hint('bom_coordinate_grid'))
    log.info(f"BOM place {place.get('name')} ({place_id}): grid {grids[0].get('x')},{grids[0].get('y')}, "
             f"station {hierarchy['nearest'].get('name')} ({hierarchy['nearest']['id']}), precis area {ctx.hint('precis_aac')}")

    def get_observations():
        json, station = latest_observations(http, hierarchy, ctx.now_utc, ctx.hint('observation_station_id'))
        return _observations(json, station)

    def get_forecast():
        coordinate = place.get('coordinate') or {}
        precis_aac = ctx.hint('precis_aac')
        tasks = {'daily': lambda: _grid_forecast(http, 'daily', grids, {'timezone': ctx.timezone_name}, TTL['daily'])}
        if precis_aac:
            tasks['precis'] = lambda: _optional(http, 'precis texts', 'forecasts/texts', {'aac': precis_aac, 'timezone': ctx.timezone_name}, TTL['texts'])
        for i, aacs in enumerate(_text_aac_groups(ctx)):
            tasks[f'texts{i}'] = (lambda aacs=aacs: _optional(http, f'forecast texts for {aacs}', 'forecasts/texts',
                                                               [('aac', aac) for aac in aacs] + [('timezone', ctx.timezone_name)], TTL['texts']))
        if coordinate.get('longitude') is not None and coordinate.get('latitude') is not None:
            tasks['astro'] = lambda: _optional(http, 'sunrise/sunset', f"forecasts/astro/{coordinate['longitude']}/{coordinate['latitude']}", ttl=TTL['astro'])
        done = parallel(tasks)
        if isinstance(done['daily'], Exception):
            raise done['daily']
        text_jsons = [v for k, v in sorted(done.items()) if k.startswith('texts')]
        return _forecast(ctx, place, done['daily'], done.get('precis'), text_jsons, done.get('astro'))

    def get_warnings():
        coordinate = place.get('coordinate') or {}
        latitude = first_not_none(coordinate.get('latitude'), ctx.latitude)
        longitude = first_not_none(coordinate.get('longitude'), ctx.longitude)
        # The BOM website truncates the coordinates (towards zero) to 2 decimal places
        lon = Decimal(str(longitude)).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        lat = Decimal(str(latitude)).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        return _warnings(_get(http, 'warnings/list', {'area_type': 'coordinate', 'area_code': f'{lon},{lat}'}, TTL['warnings']), ctx.now_utc)

    def get_hourly():
        params = {'timezone': ctx.timezone_name}
        done = parallel({
            'hourly': lambda: _grid_forecast(http, '1hourly', grids, params, TTL['hourly']),
            '3hourly': lambda: _grid_forecast(http, '3hourly', grids, params, TTL['hourly']),
        })
        if isinstance(done['hourly'], Exception):
            raise done['hourly']
        three_hourly = done['3hourly']
        if isinstance(three_hourly, Exception):
            log.warning(f'Could not get 3 hourly forecast from the BOM new API: {three_hourly}')
            three_hourly = None
        return _hourly(ctx, done['hourly'], three_hourly)

    getters = {'observations': get_observations, 'forecast': get_forecast, 'warnings': get_warnings, 'hourly': get_hourly}
    results = {}
    for section, result in parallel({s: getters[s] for s in sections if s in getters}).items():
        if isinstance(result, Exception):
            log.warning(f'BOM new API {section} failed: {result}')
        else:
            results[section] = result
    return results
