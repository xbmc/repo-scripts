# -*- coding: utf-8 -*-
"""
The BOM's classic API (api.weather.bom.gov.au/v1) - blocked by the BOM (HTTP 403 for everyone) since 2026-12-09,
but kept in case it comes back.  Locations are 7 character geohashes (observations & forecasts use 6).
"""

from ..icons import normalise_descriptor
from ..models import new_day, new_observations, new_warning
from ..util import log, parse_time, geohash_encode, geohash_decode, parallel, round_or_none, uv_category, to_number

SOURCE_ID = 'bom_classic'
NAME = 'BOM classic API'
PROVIDES = ('observations', 'forecast', 'warnings')
ATTRIBUTION = 'Weather data from the Bureau of Meteorology'

API_URL = 'https://api.weather.bom.gov.au/v1/locations'

# How long (seconds) to cache each kind of response
TTL = {'search': 86400, 'location': 86400, 'observations': 120, 'daily': 600, 'warnings': 120}


def _data(http, url, params=None, ttl=None):
    return http.get_json(url, params=params, ttl=ttl)


def search(http, text):
    """
    :return: list of {name, state, postcode, latitude, longitude, geohash}
    """
    json = _data(http, API_URL, {'search': text}, TTL['search'])
    results = []
    for location in json.get('data') or []:
        coordinates = geohash_decode(location.get('geohash'))
        if not coordinates:
            continue
        results.append({
            'name': location.get('name'),
            'state': location.get('state'),
            'postcode': location.get('postcode'),
            'latitude': coordinates[0],
            'longitude': coordinates[1],
            'geohash': location.get('geohash'),
        })
    return results


def _observations(json):
    data = json.get('data') or {}
    metadata = json.get('metadata') or {}
    station = data.get('station') or {}
    return new_observations(
        time=parse_time(metadata.get('observation_time') or metadata.get('issue_time')),
        station=station.get('name'),
        station_id=station.get('bom_id'),
        temp=round_or_none(data.get('temp'), 1),
        feels_like=round_or_none(data.get('temp_feels_like'), 1),
        humidity=round_or_none(data.get('humidity')),
        wind_kmh=round_or_none((data.get('wind') or {}).get('speed_kilometre')),
        wind_dir=(data.get('wind') or {}).get('direction'),
        gust_kmh=round_or_none((data.get('gust') or {}).get('speed_kilometre')),
        rain_since_9am=round_or_none(data.get('rain_since_9am'), 1),
    )


def _forecast(ctx, json):
    tz, today = ctx.tz, ctx.now.date()
    metadata = json.get('metadata') or {}
    days = []
    for day in json.get('data') or []:
        date = parse_time(day.get('date'))
        if not date:
            continue
        date = date.astimezone(tz)
        if date.date() < today:
            continue
        rain = day.get('rain') or {}
        amount = rain.get('amount') or {}
        uv = day.get('uv') or {}
        astronomical = day.get('astronomical') or {}
        uv_index = round_or_none(uv.get('max_index'))
        days.append(new_day(
            date=date,
            short_text=day.get('short_text'),
            extended_text=day.get('extended_text'),
            descriptor=normalise_descriptor(day.get('icon_descriptor')),
            temp_max=round_or_none(day.get('temp_max')),
            temp_min=round_or_none(day.get('temp_min')),
            rain_chance=round_or_none(rain.get('chance')),
            rain_min=round_or_none(amount.get('min')) if amount.get('min') is not None else (0 if amount.get('max') is not None else None),
            rain_max=round_or_none(amount.get('max')) if amount.get('max') is not None else round_or_none(amount.get('min')),
            uv_index=uv_index,
            uv_category=uv_category(uv_index),
            uv_start=parse_time(uv.get('start_time')),
            uv_end=parse_time(uv.get('end_time')),
            sunrise=parse_time(astronomical.get('sunrise_time')),
            sunset=parse_time(astronomical.get('sunset_time')),
            fire_danger=day.get('fire_danger') or None,
        ))
    if not days:
        raise RuntimeError('No daily forecast')
    return {
        'days': days,
        'issued': parse_time(metadata.get('issue_time')),
        'region': (metadata.get('forecast_region') or '').title() or None,
    }


def _warnings(json, now_utc):
    warnings = []
    for warning in json.get('data') or []:
        title = warning.get('title') or warning.get('short_title')
        if not title:
            continue
        expires = parse_time(warning.get('expiry_time'))
        if expires and expires < now_utc:
            continue
        warning_type = str(warning.get('type') or '')
        warnings.append(new_warning(
            id=warning.get('id'),
            title=title,
            type=warning_type or None,
            severity=warning.get('warning_group_type'),
            issued=parse_time(warning.get('issue_time')),
            expires=expires,
            marine='marine' in title.lower() or 'marine' in warning_type.lower(),
        ))
    return warnings


def fetch(ctx, sections):
    http = ctx.http
    geohash = geohash_encode(ctx.latitude, ctx.longitude, 7)
    area_hash = geohash[:6]

    # The location info - mainly to fail fast (it's been returning 403 since December 2026), and for the timezone
    location = (_data(http, f'{API_URL}/{geohash}', ttl=TTL['location']).get('data')) or {}
    ctx.set_hint('timezone', location.get('timezone'))
    ctx.set_hint('state', location.get('state'))
    ctx.set_hint('name', location.get('name'))

    def get_observations():
        observations = _observations(_data(http, f'{API_URL}/{area_hash}/observations', ttl=TTL['observations']))
        if to_number(observations['temp']) is None:
            raise RuntimeError('no temperature')
        return observations

    getters = {
        'observations': get_observations,
        'forecast': lambda: _forecast(ctx, _data(http, f'{API_URL}/{area_hash}/forecasts/daily', ttl=TTL['daily'])),
        'warnings': lambda: _warnings(_data(http, f'{API_URL}/{geohash}/warnings', ttl=TTL['warnings']), ctx.now_utc),
    }
    results = {}
    for section, result in parallel({s: getters[s] for s in sections if s in getters}).items():
        if isinstance(result, Exception):
            log.warning(f'BOM classic API {section} failed: {result}')
        else:
            results[section] = result
    return results
