# -*- coding: utf-8 -*-
"""
auweather - Australian weather data for OzWeather, 10-foot.dash & Home Assistant, from (in order of preference):

    BOM new API -> BOM classic API -> BOM FTP products -> Open-Meteo      (observations, forecast, warnings)
    ARPANSA (near its sites) -> Open-Meteo                                (current UV index)

Each section of the data comes from the first source that can supply it, so e.g. if the BOM new API's observations
fail, its forecast is still used, with the observations from the BOM's FTP products.

    import auweather
    weather = auweather.get_weather(-37.777, 144.913, hints=saved_hints)
    saved_hints = weather['location']

See models.py for the data, and README.md.

Python 3.8+ (Kodi Matrix), with requests (and pytz, if available - otherwise zoneinfo).
Use only relative imports in here - the package is copied into other projects (e.g. OzWeather's resources/lib).
"""

import datetime

from .context import Context
from .icons import text_to_descriptor
from .models import SECTIONS, DEFAULT_SECTIONS
from .sources import SOURCES
from .util import log, sun_times, uv_category

__version__ = '0.1.0'

# The order the sources are tried in, for the observations, forecast & warnings
DEFAULT_ORDER = ('bom_new', 'bom_classic', 'bom_ftp', 'open_meteo')

# For the current UV index - measured (ARPANSA) beats modelled
UV_ORDER = ('arpansa', 'open_meteo')

# A source that fails outright is skipped for this long (seconds) for that location, so a dead source (e.g. the
# classic API) doesn't slow every update - unless it's the only source asked for
SKIP_FAILED_FOR = 900

SOURCE_NAMES = {source_id: module.NAME for source_id, module in SOURCES.items()}


def _chains(order, sections):
    chains = {}
    for section in sections:
        candidates = UV_ORDER if section == 'uv_now' else order
        chains[section] = [s for s in candidates if s in SOURCES and section in SOURCES[s].PROVIDES]
    return chains


def get_weather(latitude, longitude, hints=None, sources=None, sections=DEFAULT_SECTIONS, http=None, now=None):
    """
    Get the weather for a location.

    :param latitude: e.g. -37.777 (3 decimal places is ~100m - plenty)
    :param longitude: e.g. 144.913
    :param hints: the 'location' dict from a previous result, to skip the location lookups (optional)
    :param sources: the source ids to try, in order (default DEFAULT_ORDER) - e.g. ['bom_ftp'] to force one
    :param sections: which sections to get (default all but 'hourly' - see models.SECTIONS)
    :param http: an Http (or compatible) instance (optional)
    :param now: aware datetime to treat as now (for testing)
    :return: the weather dict - see models.py
    """
    ctx = Context(latitude, longitude, hints, http, now.astimezone(datetime.timezone.utc) if now else None)
    order = list(sources or DEFAULT_ORDER)
    unknown = [s for s in order if s not in SOURCES]
    if unknown:
        raise ValueError(f'Unknown weather source(s): {unknown}')
    chains = _chains(order, sections)
    cache = getattr(ctx.http, 'cache', None)
    priority = list(UV_ORDER[:1]) + order + [s for s in SOURCES if s not in order]

    data = dict.fromkeys(SECTIONS)
    filled_by, errors, tried = {}, {}, set()
    while True:
        # Each unfilled section wants the next source in its chain - try the highest priority one of those,
        # for all the sections that want it
        wanted = {}
        for section in sections:
            if section in filled_by:
                continue
            next_source = next((s for s in chains[section] if s not in tried), None)
            if next_source:
                wanted.setdefault(next_source, []).append(section)
        if not wanted:
            break
        source_id = min(wanted, key=priority.index)
        tried.add(source_id)
        skip_key = f'auweather:failed:{source_id}:{ctx.latitude:.2f},{ctx.longitude:.2f}'
        if len(order) > 1 and cache is not None and cache.get(skip_key):
            log.info(f'Skipping {source_id} - it failed recently')
            errors[source_id] = 'skipped - failed recently'
            continue
        try:
            log.debug(f'Trying {source_id} for {wanted[source_id]}')
            results = SOURCES[source_id].fetch(ctx, wanted[source_id])
        except Exception as inst:
            log.warning(f'Weather source {source_id} failed: {inst}')
            errors[source_id] = str(inst)
            if cache is not None:
                cache.set(skip_key, True, SKIP_FAILED_FOR)
            continue
        for section in wanted[source_id]:
            if results.get(section) is not None:
                data[section] = results[section]
                filled_by[section] = source_id
        missing = [s for s in wanted[source_id] if s not in filled_by]
        if missing and source_id not in errors:
            errors[source_id] = f"no {', '.join(missing)}"

    _complete_forecast(ctx, data.get('forecast'), data.get('hourly'))
    _complete_hourly(ctx, data.get('hourly'))

    location = dict(ctx.hints)
    location.update({'latitude': ctx.latitude, 'longitude': ctx.longitude, 'timezone': ctx.timezone_name,
                     'state': ctx.state, 'name': ctx.name})
    data.update({
        'location': location,
        'sources': filled_by,
        'errors': errors,
        'attribution': _attribution(filled_by),
        'updated': ctx.now_utc,
    })
    return data


def _complete_forecast(ctx, forecast, hourly=None):
    """
    Fill in what can be worked out - sunrise/sunset where the source doesn't give them, UV categories, and a missing
    weather descriptor (the BOM sometimes omits today's icon late at night)
    """
    if not forecast:
        return
    for i, day in enumerate(forecast['days']):
        if day.get('descriptor') is None:
            day['descriptor'] = text_to_descriptor(day.get('short_text')) or (_current_hour_descriptor(ctx, day, hourly) if i == 0 else None)
            if day['descriptor']:
                log.info(f"No weather descriptor for {day['date'].date()} - using {day['descriptor']}")
        if day.get('sunrise') is None or day.get('sunset') is None:
            sunrise, sunset = sun_times(day['date'].date(), ctx.latitude, ctx.longitude)
            day['sunrise'] = day.get('sunrise') or sunrise
            day['sunset'] = day.get('sunset') or sunset
        if day.get('uv_category') is None:
            day['uv_category'] = uv_category(day.get('uv_index'))


def _current_hour_descriptor(ctx, day, hourly):
    """
    The descriptor of the hourly forecast's current hour (or the first one left on this day), if there is one
    """
    hours = [hour for hour in (hourly or {}).get('hours') or []
             if hour.get('time') and hour.get('descriptor') and hour['time'].astimezone(ctx.tz).date() == day['date'].date()
             and hour['time'] + datetime.timedelta(hours=1) > ctx.now_utc]
    return hours[0]['descriptor'] if hours else None


def _complete_hourly(ctx, hourly):
    """
    Day or night for each hour, from sunrise/sunset at the location
    """
    if not hourly:
        return
    sun = {}
    for hour in hourly['hours']:
        if hour.get('is_night') is not None or hour.get('time') is None:
            continue
        local_date = hour['time'].astimezone(ctx.tz).date()
        if local_date not in sun:
            sun[local_date] = sun_times(local_date, ctx.latitude, ctx.longitude)
        sunrise, sunset = sun[local_date]
        if sunrise is not None:
            hour['is_night'] = not (sunrise <= hour['time'] < sunset)


def _attribution(filled_by):
    attribution = []
    for source_id in [filled_by[section] for section in SECTIONS if section in filled_by]:
        text = SOURCES[source_id].ATTRIBUTION
        if text not in attribution:
            attribution.append(text)
    return attribution


def fallback_note(weather, preferred='bom_new'):
    """
    A short note of where the main data came from, when it's not the preferred source - '' if it is, e.g.
    '(via BOM FTP)', or '(observations via BOM FTP, forecast via Open-Meteo)'
    """
    used = {section: weather['sources'].get(section) for section in ('observations', 'forecast')}
    if all(source == preferred for source in used.values()):
        return ''
    if len(set(used.values())) == 1:
        source = next(iter(used.values()))
        return f'(via {SOURCE_NAMES.get(source, "no source")})'
    parts = [f'{section} via {SOURCE_NAMES.get(source, "no source")}' for section, source in used.items() if source != preferred]
    return f"({', '.join(parts)})"


def search_locations(text, http=None, sources=('bom_new', 'bom_classic', 'open_meteo')):
    """
    Find places matching some text (e.g. 'Ascot Vale' or a postcode), from the first source that answers.

    :return: (source id, [{name, state, postcode, latitude, longitude, ...source specific ids}])
    """
    from .http import Http
    http = http or Http()
    for source_id in sources:
        try:
            results = SOURCES[source_id].search(http, text)
        except Exception as inst:
            log.warning(f'Location search with {source_id} failed: {inst}')
            continue
        if results:
            return source_id, results
    return None, []


def to_json(value):
    """
    The weather dict (or any part of it), with datetimes as ISO 8601 strings - ready for json.dumps()
    """
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return value
