# -*- coding: utf-8 -*-
"""
The normalised data every source produces.  Any value may be None if the source doesn't have it.
All times are aware datetimes; temperatures are °C; speeds km/h; rain mm; pressure hPa.

get_weather() returns a dict:

    {
      'location':     {latitude, longitude, name, timezone, state, ...hints} - pass back in as hints next time,
      'observations': OBSERVATION_KEYS dict, or None
      'forecast':     {'days': [DAY_KEYS dict, ...today first], 'issued': datetime, 'region': str}, or None
      'warnings':     [WARNING_KEYS dict, ...], or None (if no source could be reached - [] means no warnings)
      'hourly':       {'hours': [HOUR_KEYS dict, ...from the current hour], 'issued': datetime}, or None - only if asked for
      'uv_now':       UV_NOW_KEYS dict, or None
      'sources':      {section name: source id} - which source filled each section
      'errors':       {source id: error message} - for the sources that failed
      'attribution':  [str, ...] - credits the data's licences require you to show
      'updated':      datetime (UTC) the data was fetched
    }

Hints - details of the location the sources work out, cached so later calls skip the lookups (and so the FTP
source has them if the BOM's APIs are down): see HINT_KEYS.
"""

SECTIONS = ('observations', 'forecast', 'warnings', 'uv_now', 'hourly')

# What get_weather() gets unless asked for others (the hourly forecast is only for those that use it)
DEFAULT_SECTIONS = ('observations', 'forecast', 'warnings', 'uv_now')

OBSERVATION_KEYS = ('time', 'station', 'station_id', 'temp', 'feels_like', 'humidity', 'dew_point', 'pressure',
                    'wind_kmh', 'wind_dir', 'gust_kmh', 'rain_since_9am')

DAY_KEYS = ('date', 'short_text', 'extended_text', 'descriptor', 'temp_max', 'temp_min', 'rain_chance', 'rain_min',
            'rain_max', 'uv_index', 'uv_category', 'uv_start', 'uv_end', 'sunrise', 'sunset', 'fire_danger')

# Each hour's forecast - the rain is for the BOM's 3 hour period the hour is in (as the BOM website shows it),
# or for the hour itself from Open-Meteo.  is_night is from sunrise/sunset at the location.
HOUR_KEYS = ('time', 'temp', 'feels_like', 'humidity', 'wind_kmh', 'wind_dir', 'gust_kmh', 'rain_chance', 'rain_min',
             'rain_max', 'descriptor', 'uv_index', 'is_night')

WARNING_KEYS = ('id', 'title', 'sub_title', 'type', 'severity', 'issued', 'expires', 'marine')

UV_NOW_KEYS = ('index', 'category', 'time', 'site', 'distance_km')

HINT_KEYS = (
    'name',                 # the location's name, e.g. 'Ascot Vale'
    'state',                # e.g. 'VIC'
    'timezone',             # e.g. 'Australia/Melbourne'
    'bom_place_id',         # the BOM new API place, e.g. 'o2141205888'
    'bom_coordinate_grid',  # the forecast grid cell at the coordinates, e.g. {'x': 552, 'y': 144, 'timezone': ...,
                            # 'preferred': False} - preferred over the place's own if the place is far away
    'bom_station_id',       # the nearest BOM observations station, e.g. '86038'
    'precis_aac',           # the precis (town) forecast area, e.g. 'VIC_PT042'
    'public_district_aac',  # the forecast district, e.g. 'VIC_PW007'
    'fire_district_aac',    # the fire weather district, e.g. 'VIC_FW007'
    'metropolitan_aac',     # the city forecast area, if in one, e.g. 'VIC_ME001'
    'observation_station_id',  # set by the caller, never by a source: the BOM station to use for observations
                               # (if it's reporting), instead of the nearest - e.g. '23000' (Adelaide West Terrace)
)


def new_observations(**values):
    observations = dict.fromkeys(OBSERVATION_KEYS)
    observations.update(values)
    return observations


def new_day(**values):
    day = dict.fromkeys(DAY_KEYS)
    day.update(values)
    return day


def new_hour(**values):
    hour = dict.fromkeys(HOUR_KEYS)
    hour.update(values)
    return hour


def new_warning(**values):
    warning = dict.fromkeys(WARNING_KEYS)
    warning['marine'] = False
    warning.update(values)
    return warning
