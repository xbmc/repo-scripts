# -*- coding: utf-8 -*-
"""
Small helpers shared by the sources - units, compass points, times, geohashes, distances, sunrise/sunset, UV.
"""

import concurrent.futures
import datetime
import logging
import math
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

log = logging.getLogger('auweather')

COMPASS_POINTS = ('N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW')

GEOHASH_BASE32 = '0123456789bcdefghjkmnpqrstuvwxyz'


# TIMEZONES - pytz where available (Kodi always has it, and zoneinfo has no timezone data on Windows without the
# tzdata package), otherwise zoneinfo (Python 3.9+)

try:
    import pytz as _pytz
except ImportError:  # pragma: no cover - depends on the environment
    _pytz = None


def get_timezone(name):
    if _pytz is not None:
        return _pytz.timezone(name)
    try:
        import zoneinfo  # noqa - Python 3.9+
    except ImportError:  # pragma: no cover - Python 3.8 without pytz
        raise RuntimeError('Timezones need pytz, or Python 3.9+')
    return zoneinfo.ZoneInfo(name)


def local_datetime(date, tz, hour=0, minute=0):
    """
    Aware datetime of a local time on the given date (correct across daylight saving changes with pytz or zoneinfo)
    """
    naive = datetime.datetime(date.year, date.month, date.day, hour, minute)
    if hasattr(tz, 'localize'):
        return tz.localize(naive)
    return naive.replace(tzinfo=tz)


def local_midnight(date, tz):
    return local_datetime(date, tz)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_time(text):
    """
    Parse an ISO 8601 time ('2026-12-09T23:20:00Z', '2026-12-10T16:05:00+11:00', with or without fractional seconds)
    to an aware datetime (UTC if no offset is given), or None
    """
    if not text:
        return None
    try:
        text = str(text).strip().replace('Z', '+00:00')
        if '.' in text:
            # Python 3.8's fromisoformat is fussy about fractional seconds
            head, _, tail = text.partition('.')
            offset_at = next((i for i, c in enumerate(tail) if c in '+-'), len(tail))
            text = head + tail[offset_at:]
        dt = datetime.datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        log.warning(f'Could not parse time [{text}]')
        return None


def from_unixtime(seconds, tz):
    return None if seconds is None else datetime.datetime.fromtimestamp(seconds, tz)


# NUMBERS & UNITS

def to_number(value):
    """
    A float from a number or numeric string (e.g. '17.2', '5%'), or None
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip().rstrip('%'))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def round_or_none(value, digits=None):
    """
    Round to digits places, or to an int if digits is None - None stays None
    """
    value = to_number(value)
    if value is None:
        return None
    return round(value, digits) if digits else int(round(value))


def round_bom_temp(value):
    """
    Round a forecast temperature to an int as the BOM website does: judged on the first decimal place (the rest are
    ignored), with .5 going to the odd integer (17.5 -> 17, 32.5 -> 33) - None stays None
    """
    value = to_number(value)
    if value is None:
        return None
    tenths = Decimal(str(value)).quantize(Decimal('0.1'), rounding=ROUND_DOWN)
    if abs(tenths % 1) == Decimal('0.5'):
        lower = math.floor(tenths)
        return lower if lower % 2 else lower + 1
    return int(tenths.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None


def mps_to_kmh(speed):
    speed = to_number(speed)
    return None if speed is None else int(round(speed * 3.6))


def degrees_to_compass(degrees):
    degrees = to_number(degrees)
    if degrees is None:
        return None
    return COMPASS_POINTS[int((degrees + 11.25) // 22.5) % 16]


def uv_category(uv_index):
    """
    The WHO category for a UV index
    """
    uv_index = to_number(uv_index)
    if uv_index is None:
        return None
    uv_index = round(uv_index)
    if uv_index < 3:
        return 'Low'
    if uv_index < 6:
        return 'Moderate'
    if uv_index < 8:
        return 'High'
    if uv_index < 11:
        return 'Very High'
    return 'Extreme'


# PLACES

def distance_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def geohash_decode(geohash):
    """
    (latitude, longitude) of the centre of a geohash, or None if it isn't one
    """
    if not geohash:
        return None
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    is_lon = True
    for char in str(geohash).lower():
        if char not in GEOHASH_BASE32:
            return None
        bits = GEOHASH_BASE32.index(char)
        for shift in range(4, -1, -1):
            target = lon_range if is_lon else lat_range
            mid = (target[0] + target[1]) / 2
            if (bits >> shift) & 1:
                target[0] = mid
            else:
                target[1] = mid
            is_lon = not is_lon
    return (lat_range[0] + lat_range[1]) / 2, (lon_range[0] + lon_range[1]) / 2


def geohash_encode(latitude, longitude, precision=7):
    """
    The geohash for a latitude & longitude (the BOM's classic API uses 7 character geohashes)
    """
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    geohash, bits, bit_count, is_lon = "", 0, 0, True
    while len(geohash) < precision:
        target, value = (lon_range, longitude) if is_lon else (lat_range, latitude)
        mid = (target[0] + target[1]) / 2
        bits <<= 1
        if value >= mid:
            bits |= 1
            target[0] = mid
        else:
            target[1] = mid
        is_lon = not is_lon
        bit_count += 1
        if bit_count == 5:
            geohash += GEOHASH_BASE32[bits]
            bits, bit_count = 0, 0
    return geohash


# SUN

def sun_times(local_date, latitude, longitude):
    """
    Sunrise & sunset (aware UTC datetimes) on a date, by the NOAA approximations - within a minute or two.
    Only used when a source doesn't give them.

    :return: (sunrise, sunset), or (None, None) if the sun doesn't rise/set that day
    """
    day_of_year = local_date.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (day_of_year - 1)
    equation_of_time = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                                 - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    declination = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
                   - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
                   - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    lat = math.radians(latitude)
    cos_hour_angle = math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(declination)) - math.tan(lat) * math.tan(declination)
    if not -1 <= cos_hour_angle <= 1:
        return None, None
    hour_angle = math.degrees(math.acos(cos_hour_angle))
    utc_midnight = datetime.datetime(local_date.year, local_date.month, local_date.day, tzinfo=datetime.timezone.utc)
    sunrise_minutes = 720 - 4 * (longitude + hour_angle) - equation_of_time
    sunset_minutes = 720 - 4 * (longitude - hour_angle) - equation_of_time
    # (Minutes from UTC midnight on the local date - negative for an Australian morning, which is the previous UTC day)
    # (To the second - it's an estimate anyway)
    return (utc_midnight + datetime.timedelta(seconds=round(sunrise_minutes * 60)),
            utc_midnight + datetime.timedelta(seconds=round(sunset_minutes * 60)))


# CONCURRENCY

def parallel(tasks, max_workers=6):
    """
    Run independent calls at the same time.

    :param tasks: {name: zero argument callable}
    :return: {name: result}, with any exception raised as the result
    """
    if not tasks:
        return {}
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(tasks))) as pool:
        futures = {pool.submit(task): name for name, task in tasks.items()}
        for future in concurrent.futures.as_completed(futures):
            try:
                results[futures[future]] = future.result()
            except Exception as inst:
                results[futures[future]] = inst
    return results
