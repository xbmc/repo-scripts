# -*- coding: utf-8 -*-
"""
Open-Meteo (https://open-meteo.com/) - the last resort when none of the BOM's sources are available, and the fallback
for the current UV index away from ARPANSA's sites.  Its own best model for the location (its BOM model was withdrawn).
Weather data by Open-Meteo.com, licensed under CC BY 4.0 - free for non-commercial use.
"""

import datetime

from ..icons import wmo_code_to_text_and_descriptor
from ..models import new_day, new_hour, new_observations
from ..util import log, degrees_to_compass, from_unixtime, get_timezone, round_or_none, uv_category

SOURCE_ID = 'open_meteo'
NAME = 'Open-Meteo'
PROVIDES = ('observations', 'forecast', 'uv_now', 'hourly')
ATTRIBUTION = 'Weather data by Open-Meteo.com (CC BY 4.0)'

API_URL = 'https://api.open-meteo.com/v1/forecast'
GEOCODING_URL = 'https://geocoding-api.open-meteo.com/v1/search'

# How long (seconds) to cache responses (Open-Meteo's current conditions are 15 minutely)
TTL = {'search': 86400, 'forecast': 300}

# Australian state names (as Open-Meteo's geocoding gives them) -> abbreviations
STATES = {
    'Victoria': 'VIC', 'New South Wales': 'NSW', 'Queensland': 'QLD', 'South Australia': 'SA', 'Western Australia': 'WA',
    'Tasmania': 'TAS', 'Northern Territory': 'NT', 'Australian Capital Territory': 'ACT',
}


def search(http, text, limit=20):
    """
    Australian places matching the text, from Open-Meteo's geocoding (GeoNames).

    :return: list of {name, state, postcode, latitude, longitude}
    """
    json = http.get_json(GEOCODING_URL, {'name': text, 'count': limit, 'countryCode': 'AU', 'language': 'en', 'format': 'json'}, ttl=TTL['search'])
    return [{
        'name': result.get('name'),
        'state': STATES.get(result.get('admin1'), result.get('admin1')),
        'postcode': (result.get('postcodes') or [None])[0],
        'latitude': result.get('latitude'),
        'longitude': result.get('longitude'),
    } for result in json.get('results') or [] if result.get('latitude') is not None]


def _get(ctx):
    return ctx.http.get_json(API_URL, {
        'latitude': f'{ctx.latitude:.4f}',
        'longitude': f'{ctx.longitude:.4f}',
        'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,dew_point_2m,pressure_msl,'
                   'wind_speed_10m,wind_direction_10m,wind_gusts_10m,uv_index',
        'hourly': 'precipitation,temperature_2m,apparent_temperature,relative_humidity_2m,precipitation_probability,'
                  'weather_code,wind_speed_10m,wind_direction_10m,wind_gusts_10m,uv_index',
        'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,'
                 'uv_index_max,sunrise,sunset',
        'timezone': 'auto',
        'timeformat': 'unixtime',
        'past_days': 1,
        'forecast_days': 7,
    }, ttl=TTL['forecast'])


def _observations(json, tz, now):
    current = json.get('current') or {}
    if current.get('temperature_2m') is None:
        raise RuntimeError('No current temperature')
    # Rain since 9am - each hourly precipitation value is the total for the preceding hour
    nine_am = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now < nine_am:
        nine_am -= datetime.timedelta(days=1)
    hourly = json.get('hourly') or {}
    rain_since_9am = sum(amount or 0 for time, amount in zip(hourly.get('time') or [], hourly.get('precipitation') or [])
                         if nine_am < from_unixtime(time, tz) <= now)
    return new_observations(
        time=from_unixtime(current.get('time'), tz),
        station='Open-Meteo',
        temp=round_or_none(current.get('temperature_2m'), 1),
        feels_like=round_or_none(current.get('apparent_temperature'), 1),
        humidity=round_or_none(current.get('relative_humidity_2m')),
        dew_point=round_or_none(current.get('dew_point_2m'), 1),
        pressure=round_or_none(current.get('pressure_msl'), 1),
        wind_kmh=round_or_none(current.get('wind_speed_10m')),
        wind_dir=degrees_to_compass(current.get('wind_direction_10m')),
        gust_kmh=round_or_none(current.get('wind_gusts_10m')),
        rain_since_9am=round(rain_since_9am, 1),
    )


def _forecast(json, tz, today):
    daily = json.get('daily') or {}
    days = []
    for i, time in enumerate(daily.get('time') or []):
        date = from_unixtime(time, tz)
        if date.date() < today:
            continue

        def value(key):
            values = daily.get(key) or []
            return values[i] if i < len(values) else None

        text, descriptor = wmo_code_to_text_and_descriptor(value('weather_code'))
        rain = round_or_none(value('precipitation_sum'))
        uv_index = round_or_none(value('uv_index_max'))
        days.append(new_day(
            date=date,
            short_text=f'{text}.' if text else None,
            descriptor=descriptor,
            temp_max=round_or_none(value('temperature_2m_max')),
            temp_min=round_or_none(value('temperature_2m_min')),
            rain_chance=round_or_none(value('precipitation_probability_max')),
            rain_min=rain,
            rain_max=rain,
            uv_index=uv_index,
            uv_category=uv_category(uv_index),
            sunrise=from_unixtime(value('sunrise'), datetime.timezone.utc),
            sunset=from_unixtime(value('sunset'), datetime.timezone.utc),
        ))
    if not days:
        raise RuntimeError('No daily forecast')
    return {'days': days, 'issued': None, 'region': None}


# How many hours of the hourly forecast to keep
HOURS = 72


def _hourly(json, tz, now):
    hourly = json.get('hourly') or {}
    start_from = now.replace(minute=0, second=0, microsecond=0)
    hours = []
    for i, time in enumerate(hourly.get('time') or []):
        time = from_unixtime(time, tz)
        if time < start_from:
            continue

        def value(key):
            values = hourly.get(key) or []
            return values[i] if i < len(values) else None

        rain = round_or_none(value('precipitation'), 1)
        hours.append(new_hour(
            time=time.astimezone(datetime.timezone.utc),
            temp=round_or_none(value('temperature_2m'), 1),
            feels_like=round_or_none(value('apparent_temperature'), 1),
            humidity=round_or_none(value('relative_humidity_2m')),
            wind_kmh=round_or_none(value('wind_speed_10m')),
            wind_dir=degrees_to_compass(value('wind_direction_10m')),
            gust_kmh=round_or_none(value('wind_gusts_10m')),
            rain_chance=round_or_none(value('precipitation_probability')),
            rain_min=rain,
            rain_max=rain,
            descriptor=wmo_code_to_text_and_descriptor(value('weather_code'))[1],
            uv_index=round_or_none(value('uv_index')),
        ))
        if len(hours) == HOURS:
            break
    if not hours or all(hour['temp'] is None for hour in hours):
        raise RuntimeError('No hourly forecast')
    return {'hours': hours, 'issued': None}


def _uv_now(json, tz):
    current = json.get('current') or {}
    index = round_or_none(current.get('uv_index'), 1)
    if index is None:
        raise RuntimeError('No current UV index')
    return {'index': index, 'category': uv_category(index), 'time': from_unixtime(current.get('time'), tz),
            'site': 'Open-Meteo (modelled)', 'distance_km': 0}


def fetch(ctx, sections):
    json = _get(ctx)
    if not ctx.hint('timezone') and json.get('timezone'):
        ctx.set_hint('timezone', json['timezone'])
    tz = get_timezone(json.get('timezone') or ctx.timezone_name)
    now = ctx.now_utc.astimezone(tz)
    results = {}
    for section, build in (('observations', lambda: _observations(json, tz, now)),
                           ('forecast', lambda: _forecast(json, tz, now.date())),
                           ('uv_now', lambda: _uv_now(json, tz)),
                           ('hourly', lambda: _hourly(json, tz, now))):
        if section in sections:
            try:
                results[section] = build()
            except Exception as inst:
                log.warning(f'Open-Meteo {section} failed: {inst}')
    return results
