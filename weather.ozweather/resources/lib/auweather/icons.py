# -*- coding: utf-8 -*-
"""
Weather 'descriptors' - every source's weather codes are mapped to the BOM classic API's icon_descriptor names,
which OzWeather, 10-foot.dash & Home Assistant cards already understand:

    sunny, clear, mostly_sunny, partly_cloudy, cloudy, hazy, light_rain, windy, fog, shower, rain, dusty,
    frost, snow, storm, light_shower, heavy_shower, tropical_cyclone

(Day/night variants are up to the consumer - the forecast days have sunrise/sunset.)
"""

from .util import to_number

DESCRIPTORS = ('sunny', 'clear', 'mostly_sunny', 'partly_cloudy', 'cloudy', 'hazy', 'light_rain', 'windy', 'fog', 'shower',
               'rain', 'dusty', 'frost', 'snow', 'storm', 'light_shower', 'heavy_shower', 'tropical_cyclone')

# The BOM's forecast icon codes - icon_code in the new API, forecast_icon_code in the FTP XML products
# See http://www.bom.gov.au/schema/v1.7/product.xsd
BOM_ICON_CODES = {
    1: 'sunny',
    2: 'clear',
    3: 'partly_cloudy',
    4: 'cloudy',
    6: 'hazy',
    8: 'light_rain',
    9: 'windy',
    10: 'fog',
    11: 'shower',
    12: 'rain',
    13: 'dusty',
    14: 'frost',
    15: 'snow',
    16: 'storm',
    17: 'light_shower',
    18: 'heavy_shower',
    19: 'tropical_cyclone',
}

# WMO weather codes (Open-Meteo) -> (outlook text, descriptor)
# See https://open-meteo.com/en/docs - 'WMO Weather interpretation codes'
WMO_CODES = {
    0: ('Sunny', 'sunny'),
    1: ('Mostly sunny', 'mostly_sunny'),
    2: ('Partly cloudy', 'partly_cloudy'),
    3: ('Cloudy', 'cloudy'),
    45: ('Fog', 'fog'),
    48: ('Fog', 'fog'),
    51: ('Light drizzle', 'light_rain'),
    53: ('Drizzle', 'light_rain'),
    55: ('Heavy drizzle', 'light_rain'),
    56: ('Freezing drizzle', 'light_rain'),
    57: ('Freezing drizzle', 'light_rain'),
    61: ('Light rain', 'light_rain'),
    63: ('Rain', 'rain'),
    65: ('Heavy rain', 'rain'),
    66: ('Freezing rain', 'rain'),
    67: ('Freezing rain', 'rain'),
    71: ('Light snow', 'snow'),
    73: ('Snow', 'snow'),
    75: ('Heavy snow', 'snow'),
    77: ('Snow grains', 'snow'),
    80: ('Light showers', 'light_shower'),
    81: ('Showers', 'shower'),
    82: ('Heavy showers', 'heavy_shower'),
    85: ('Snow showers', 'snow'),
    86: ('Snow showers', 'snow'),
    95: ('Thunderstorms', 'storm'),
    96: ('Thunderstorms with hail', 'storm'),
    99: ('Thunderstorms with hail', 'storm'),
}

# The classic API sometimes used older/longer descriptors - normalise them
_CLASSIC_ALIASES = {
    'heavy_showers': 'heavy_shower',
    'showers': 'shower',
    'light_showers': 'light_shower',
    'storms': 'storm',
    'thunderstorm': 'storm',
    'haze': 'hazy',
    'dust': 'dusty',
    'cyclone': 'tropical_cyclone',
}


def bom_icon_code_to_descriptor(icon_code):
    number = to_number(icon_code)
    return None if number is None else BOM_ICON_CODES.get(int(number))


def wmo_code_to_text_and_descriptor(code):
    number = to_number(code)
    return (None, None) if number is None else WMO_CODES.get(int(number), (None, None))


def normalise_descriptor(descriptor):
    if not descriptor:
        return None
    descriptor = str(descriptor).strip().lower().replace('-', '_').replace(' ', '_')
    return _CLASSIC_ALIASES.get(descriptor, descriptor)


def text_to_descriptor(text):
    """
    The descriptor a short forecast text names, if it is one (e.g. 'Mostly sunny.' -> mostly_sunny), else None
    """
    descriptor = normalise_descriptor(str(text or '').strip().rstrip('.'))
    return descriptor if descriptor in DESCRIPTORS else None
