# -*- coding: utf-8 -*-
"""
Turns the weather from the auweather library (see auweather/models.py) into the Kodi weather window labels
OzWeather has always set (originally from the BOM's classic API), so skins see the same labels whichever
source the data came from.
"""

import datetime
import math
import time

from bossanova808.logger import Logger
from resources.lib.store import Store

# noinspection PyPackages
from .auweather.util import round_or_none, uv_category

# auweather's weather descriptors -> Store.WEATHER_CODES descriptors, where they differ
# (partly cloudy shows the icon the classic API always gave it)
DESCRIPTORS = {
    'partly_cloudy': 'mostly_sunny',
    'dusty': 'hazy',
    'frost': 'frost_then_sunny',
    'heavy_shower': 'heavy_showers',
    'tropical_cyclone': 'storm',
}


def set_key(weather_data, index, key, value):
    """
    Set a key - for old and new weather label support
    """

    if value == "":
        return

    value = str(value)

    if index == 0:
        weather_data['Current.' + key] = value.strip()
    weather_data['Day' + str(index) + '.' + key] = value.strip()
    weather_data['Daily.' + str(index + 1) + '.' + key] = value.strip()


def set_keys(weather_data, index, keys, value):
    """
    Set a group of keys at once - for old and new weather label support
    """
    if value == "":
        return

    for key in keys:
        set_key(weather_data, index, key, value)


def utc_str_to_local_str(utc_str, utc_format='%Y-%m-%dT%H:%M:%SZ', local_format='%I:%M%p'):
    """
    Given a UTC time string, return the (system) local time in the given format, e.g. '3:20pm'
    (time.strptime, as datetime.strptime has a long-standing bug in embedded Pythons - https://forum.kodi.tv/showthread.php?tid=112916)
    """
    utc = datetime.datetime(*(time.strptime(utc_str, utc_format)[0:6]), tzinfo=datetime.timezone.utc)
    return utc.astimezone().strftime(local_format).lstrip('0').lower()


def local_time_str(dt, tz):
    """
    e.g. 6:01am
    """
    if not dt:
        return ""
    return dt.astimezone(tz).strftime('%I:%M%p').lstrip('0').lower()


def warnings_text(warnings, location_name, now):
    """
    Current warnings (auweather's), formatted for the extended outlook - marine warnings (e.g. a 'Marine Wind Warning'
    for the whole Victorian coast) aren't useful for a land location, so are left out
    """
    text = ""
    for warning in warnings or []:
        if warning.get('marine') or not warning.get('title'):
            continue
        expires = warning.get('expires')
        if expires and expires < now:
            continue
        title = warning['title']
        if warning.get('sub_title'):
            title = f"{title} - {warning['sub_title']}"
        expiry_text = ""
        if expires:
            local_expiry = expires.astimezone(now.tzinfo)
            expiry_text = local_expiry.strftime('%I:%M%p').lstrip('0').lower()
            if local_expiry.date() != now.date():
                expiry_text = local_expiry.strftime('%d/%m ') + expiry_text
            expiry_text = f' (expires {expiry_text})'
        text += f'- {title}{expiry_text}\n'
    if text:
        text = f"[B]Major Warnings[/B], current for {location_name}:\n" + text
    return text


def now_and_later(days, now):
    """
    The classic BOM API's 'now' & 'later' labels for the current day, which the OzWeather skin files use:
    before sunrise, today's Min then Max; during the day, today's Max then the Overnight Min;
    after sunset (or once today's max is no longer given), the Overnight Min then Tomorrow's Max

    :return: (now_label, now_value, later_label, later_value)
    """
    today = days[0]
    tomorrow = days[1] if len(days) > 1 else {}
    sunrise, sunset = today.get('sunrise'), today.get('sunset')
    if sunrise and now < sunrise and today.get('temp_min') is not None:
        return 'Min', today.get('temp_min'), 'Max', today.get('temp_max')
    if (sunset and now > sunset) or today.get('temp_max') is None:
        return 'Overnight Min', tomorrow.get('temp_min'), "Tomorrow's Max", tomorrow.get('temp_max')
    return 'Max', today.get('temp_max'), 'Overnight Min', tomorrow.get('temp_min')


def _outlook_text(day):
    """
    The short outlook, falling back to the first sentence of the extended text, then the icon descriptor
    """
    if day.get('short_text'):
        return day['short_text']
    if day.get('extended_text'):
        text = day['extended_text'].split('. ')[0].strip()
        return text if text.endswith('.') else text + '.'
    if day.get('descriptor'):
        return day['descriptor'].replace('_', ' ').capitalize() + '.'
    return ""


def _icon_code(day, is_night):
    """
    Prefer the short text as the icon descriptor where it is one (as the classic code does), else the descriptor
    """
    descriptor = DESCRIPTORS.get(day.get('descriptor'), day.get('descriptor'))
    if day.get('short_text'):
        from_short_text = day['short_text'].lower().replace(' ', '_').replace('.', '').strip()
        if from_short_text in Store.WEATHER_CODES:
            descriptor = from_short_text
    codes = Store.WEATHER_CODES_NIGHT if is_night else Store.WEATHER_CODES
    return codes.get(descriptor, 'na') if descriptor else 'na'


def _format_rain_amount(rain_min, rain_max):
    rain_min = rain_min or 0
    rain_max = rain_max if rain_max is not None else rain_min
    if not rain_min and not rain_max:
        return 'None'
    if rain_min == rain_max:
        return f'{rain_max:g}mm'
    return f'{rain_min:g}-{rain_max:g}mm'


def build_weather_data(observations, days, tz, now, warnings_text="", region="", forecast_type="",
                       observations_note="", forecast_issued=None):
    """
    Build the Kodi weather window labels from normalised observations and forecast days.

    :param observations: auweather's observations (temp may be "" if there are none)
    :param days: auweather's forecast days, starting with today
    :param tz: the location's (pytz) timezone
    :param now: aware datetime, now
    :param warnings_text: any current major warnings, formatted for the extended outlook
    :param region: the forecast region name
    :param forecast_type: the forecast type name
    :param observations_note: replaces the default '(Current weather observations retrieved from X station)' note
    :param forecast_issued: aware datetime the forecast was issued, if known
    :return: dict of window property names to values
    """
    weather_data = {}

    # OBSERVATIONS
    temp = observations['temp']
    station = observations.get('station') or ""
    weather_data['ObservationsStation'] = station
    if observations.get('time'):
        weather_data['ObservationsUpdated'] = local_time_str(observations['time'], tz)
    if forecast_issued:
        weather_data['ForecastUpdated'] = local_time_str(forecast_issued, tz)
    weather_data['ForecastRegion'] = (region or "").title()
    weather_data['ForecastType'] = (forecast_type or "").title()

    # OzW_ versions of the labels avoid Kodi's numeric 'magic' on the standard labels
    weather_data['Current.Temperature'] = temp
    weather_data['Current.Ozw_Temperature'] = temp
    humidity = round_or_none(observations.get('humidity'))
    weather_data['Current.Humidity'] = humidity or 0
    weather_data['Current.Ozw_Humidity'] = "N/A" if humidity is None else humidity
    wind_kmh = observations.get('wind_kmh')
    if wind_kmh is not None:
        weather_data['Current.WindSpeed'] = wind_kmh
        weather_data['Current.OzW_WindSpeed'] = wind_kmh
        weather_data['Current.Wind'] = wind_kmh
    if observations.get('wind_dir'):
        weather_data['Current.WindDirection'] = observations['wind_dir']
    gust_kmh = observations.get('gust_kmh')
    weather_data['Current.WindGust'] = "N/A " if gust_kmh is None else f'{gust_kmh}'
    rain_since_9am = observations.get('rain_since_9am')
    weather_data['Current.Precipitation'] = weather_data['Current.RainSince9'] = 0 if rain_since_9am is None else rain_since_9am

    feels_like = observations.get('feels_like')
    if feels_like is None and isinstance(temp, (int, float)) and humidity is not None and wind_kmh is not None:
        # Australian Apparent Temperature
        water_vapour_pressure = (humidity / 100) * 6.105 * math.exp((17.27 * temp) / (237.7 + temp))
        feels_like = round(temp + (0.33 * water_vapour_pressure) - (0.70 * wind_kmh / 3.6) - 4.00, 1)
    if feels_like is None:
        feels_like = temp
    weather_data['Current.FeelsLike'] = feels_like
    weather_data['Current.OzW_FeelsLike'] = feels_like
    weather_data['Current.Ozw_FeelsLike'] = feels_like

    dew_point = observations.get('dew_point')
    pressure = observations.get('pressure')
    weather_data['Current.DewPoint'] = "N/A" if dew_point is None else dew_point
    weather_data['Current.Pressure'] = "N/A" if pressure is None else pressure
    weather_data['Current.FireDangerText'] = ""

    # Where the observations are from goes on the end of the extended text (after any warnings)
    observations_note = observations_note or f"(Current weather observations retrieved from {station} station)."
    warnings_text = f"{warnings_text}\n{observations_note}\n\n"
    weather_data['Current.WarningsText'] = warnings_text

    if not days:
        return weather_data

    # TODAY
    today = days[0]
    is_night = bool(today.get('sunrise') and today.get('sunset') and (now < today['sunrise'] or now > today['sunset']))
    weather_data['Current.Condition'] = _outlook_text(today)
    weather_data['Current.ConditionLong'] = today.get('extended_text') or ""
    weather_data['Current.Sunrise'] = weather_data['Today.Sunrise'] = local_time_str(today.get('sunrise'), tz)
    weather_data['Current.Sunset'] = weather_data['Today.Sunset'] = local_time_str(today.get('sunset'), tz)
    weather_data['Current.FireDanger'] = today.get('fire_danger') or 'None'
    now_label, now_value, later_label, later_value = now_and_later(days, now)
    weather_data['Current.NowLabel'] = now_label
    weather_data['Current.NowValue'] = "" if now_value is None else now_value
    weather_data['Current.LaterLabel'] = later_label
    weather_data['Current.LaterValue'] = "" if later_value is None else later_value

    # EACH FORECAST DAY
    for i, day in enumerate(days):
        date = day['date']
        set_key(weather_data, i, "ShortDay", date.strftime('%a'))
        set_key(weather_data, i, "Title", date.strftime('%A'))
        set_key(weather_data, i, "LongDay", date.strftime('%A'))
        set_key(weather_data, i, "ShortDate", date.strftime('%b ') + date.strftime('%d').lstrip('0'))

        outlook_text = _outlook_text(day)
        set_key(weather_data, i, "Outlook", outlook_text)
        set_key(weather_data, i, "Condition", outlook_text)

        icon_code = _icon_code(day, is_night and i == 0)
        if icon_code == 'na' and (day.get('descriptor') or day.get('short_text')):
            Logger.error(f"Could not find an icon code for descriptor [{day.get('descriptor')}] / short text [{day.get('short_text')}]")
        set_keys(weather_data, i, ["OutlookIcon", "ConditionIcon"], f'{icon_code}.png')
        set_keys(weather_data, i, ["FanartCode"], icon_code)

        # Today's max (or min) may not be given at some times of day - use the now/later values
        temp_max, temp_min = day.get('temp_max'), day.get('temp_min')
        if i == 0 and temp_max is None:
            temp_max = now_value if now_label == "Tomorrow's Max" else later_value if later_label == "Tomorrow's Max" else None
        if i == 0 and temp_min is None:
            temp_min = now_value if now_label == "Overnight Min" else later_value if later_label == "Overnight Min" else None
        set_keys(weather_data, i, ["HighTemp", "HighTemperature"], "" if temp_max is None else temp_max)
        set_keys(weather_data, i, ["LowTemp", "LowTemperature"], "" if temp_min is None else temp_min)

        rain_chance = day.get('rain_chance')
        if rain_chance is None:
            set_keys(weather_data, i, ["RainChance", "ChancePrecipitation"], "")
            set_keys(weather_data, i, ["RainChanceAmount", "RainAmount", "Precipitation"], "")
        else:
            set_keys(weather_data, i, ["RainChance", "ChancePrecipitation"], f'{round_or_none(rain_chance)}%')
            set_keys(weather_data, i, ["RainChanceAmount", "RainAmount", "Precipitation"], _format_rain_amount(day.get('rain_min'), day.get('rain_max')))

        uv_index = round_or_none(day.get('uv_index'))
        if uv_index is not None:
            set_key(weather_data, i, 'UVIndex', f'{uv_index} ({uv_category(uv_index)})')
            set_key(weather_data, i, 'UVCategory', uv_category(uv_index))
        else:
            set_key(weather_data, i, 'UVIndex', "")
            set_key(weather_data, i, 'UVCategory', "")

        extended_text = day.get('extended_text') or outlook_text
        if i == 0 and day.get('uv_start') and day.get('uv_end'):
            extended_text += f"\n\nSun protection is recommended from {local_time_str(day['uv_start'], tz)} to {local_time_str(day['uv_end'], tz)}."
        if i == 0 and warnings_text:
            extended_text = f'{extended_text}\n\n{warnings_text}'
        set_key(weather_data, i, "OutlookLong", extended_text)
        set_key(weather_data, i, "ConditionLong", extended_text)

    return weather_data
