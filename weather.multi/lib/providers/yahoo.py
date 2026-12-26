from ..conversions import *

class Weather():
    def __init__():
        pass

    def get_weather(data, loc, locid):
    #current - standard
        set_property('Location'                    , loc)
        set_property('Current.Location'            , '%s, %s' % (data['location']['town'],data['location']['country']))
        set_property('Current.Condition'           , data['location']['outlook'])
        set_property('Current.Temperature'         , convert_temp(data['location']['temperature'], 'F', 'C'))
        if  data['conditions']['conditions']['uv'] and 'value' in data['conditions']['conditions']['uv']:
            set_property('Current.UVIndex'             , str(data['conditions']['conditions']['uv']['value']))
        else:
            set_property('Current.UVIndex'              , '')
        if  data['conditions']['conditions']['airQuality'] and 'value' in data['conditions']['conditions']['airQuality']:
            set_property('Current.AirQuality'          , data['conditions']['conditions']['airQuality']['value'] + ' UAQI')
        else:
            set_property('Current.AirQuality'              , '')
        if  data['conditions']['conditions']['pollen'] and 'value' in data['conditions']['conditions']['pollen']:
            set_property('Current.Pollen'              , data['conditions']['conditions']['pollen']['value'])
        else:
            set_property('Current.Pollen'              , '')
        if data['location']['outlook'].lower() in DAYNIGHT:
            # yahoo does not tell if this current icon refers to day or nighttime, nor does it provide the current local time of the location
            # so first figure out the current time from the hourly forecasts. the first item is always 'now', which isn't helpful so skip it
            approxtime = ''
            if len(data['forecasts'][0]['conditionsForecasts']) > 1: # make sure there's at least two items left in the hourly forecast for today
                for item in data['forecasts'][0]['conditionsForecasts']:
                    if item['time'] == 'Now' or item['text'] == 'Sunrise' or item['text'] == 'Sunset':
                        continue # when today's hourly list holds only Now and Sunset
                    approxtime  = item['time'] # time of the 'next' hour, approxtime will still be empty
                    if approxtime == 'Midnight':
                        approxtime = '12 AM'
                    elif approxtime == 'Noon':
                        approxtime = '12 PM'
                    break
            elif not approxtime: # we have more than 2 values, or the previous code only had Now and Sunset
                for item in data['forecasts'][1]['conditionsForecasts']: # at +/- 11PM we have only 'now' in the hourly forecast, so look at the next day
                    if item['text'] == 'Sunrise' or item['text'] == 'Sunset':
                        continue
                    approxtime  = item['time'] # time of the 'next' hour
                    if approxtime == 'Midnight':
                        approxtime = '12 AM'
                    elif approxtime == 'Noon':
                        approxtime = '12 PM'
                    break
            approxhour = dateutil.parser.parse(approxtime).timetuple()
            currenthour = approxhour.tm_hour - 1 # substract 1 hour to get the 'current' hour
            # let's define day and night based on sunrise and sunset
            sunrise = dateutil.parser.parse(data['location']['sunrise']).timetuple()
            sunset = dateutil.parser.parse(data['location']['sunset']).timetuple()
            sunrisehour = sunrise.tm_hour
            sunsethour = sunset.tm_hour
            if currenthour < sunrisehour or currenthour >= sunsethour: # current hour is after sunset and before sunrise: it's night
                condition = '%s Night' % data['location']['outlook']
            else:
                condition = '%s Day' % data['location']['outlook'] # current hour is between sunrise and sunset; it's day
        else:
            condition = data['location']['outlook']
        set_property('Current.OutlookIcon'         , '%s.png' % get_outlook(condition)) # Kodi translates it to Current.ConditionIcon
        set_property('Current.FanartCode'          , get_outlook(condition))
        set_property('Current.Wind'                , convert_speed(data['forecasts'][0]['windForecasts'][0]['speed'], 'mph', 'kmh'))
        set_property('Current.WindDirection'       , xbmc.getLocalizedString(WINDDIR[data['forecasts'][0]['windForecasts'][0]['direction']]))
        set_property('Current.Humidity'            , data['conditions']['condition']['value'].rstrip('%'))
        set_property('Current.DewPoint'            , convert_temp(data['conditions']['condition']['text'].split('.')[0].lstrip('The dew point is ').rstrip('°F'), 'F', 'C'))
        set_property('Current.FeelsLike'           , convert_temp(data['location']['realfeel'], 'F', 'C'))
    #current - extended
        set_property('Current.WindChill'           , convert_temp(windchill(data['location']['temperature'], data['forecasts'][0]['windForecasts'][0]['speed']), 'F') + TEMPUNIT)
        if 'F' in TEMPUNIT:
            set_property('Current.Visibility'      , data['conditions']['conditions']['visibility']['value'] + ' mi')
            set_property('Current.Pressure'        , str(round(float(data['conditions']['conditions']['barometricPressure']['value']),2)) + ' inHg')
        else:
            set_property('Current.Visibility'      , str(round(1.60934 * int(data['conditions']['conditions']['visibility']['value']))) + ' km')
            set_property('Current.Pressure'        , str(int(round((33.864 * float(data['conditions']['conditions']['barometricPressure']['value']))))) + ' mbar')
        set_property('Current.Precipitation'       , str(data['forecasts'][0]['precipitationForecasts'][0]['probabilityOfPrecipitation']) + '%')
        if 'F' in TEMPUNIT:
            set_property('Current.PrecipitationAmount' , str(data['forecasts'][0]['precipitationForecasts'][0]['absoluteQuantity']) + 'in')
        else:
            set_property('Current.PrecipitationAmount' , str(round(data['forecasts'][0]['precipitationForecasts'][0]['absoluteQuantity'] * 25.4)) + 'mm')
        set_property('Current.IsFetched'           , 'true')
    #forecast - extended
        set_property('Forecast.City'               , data['location']['town'])
        set_property('Forecast.Country'            , data['location']['country'])
        set_property('Forecast.IsFetched'          , 'true')
    #today - extended
        set_property('Today.Sunrise'               , convert_datetime(data['location']['sunrise'], 'ampm', None, None))
        set_property('Today.Sunset'                , convert_datetime(data['location']['sunset'], 'ampm', None, None))
        set_property('Today.Moonphase'             , MOONPHASE[data['conditions']['conditions']['moon']['title'].lower()])
        set_property('Today.MoonphaseIcon'         , data['conditions']['conditions']['moon']['icon'])
        set_property('Today.IsFetched'             , 'true')
    #hourly - extended
        hours = []
        for forecast, day_label in zip(data['forecasts'], [33006, 33007]):
            # all three lists carry the sunrise and sunset entries at the same index
            for item, rain, wind in zip(forecast['conditionsForecasts'], forecast['precipitationForecasts'], forecast['windForecasts']):
                if item['text'] == 'Sunrise' or item['text'] == 'Sunset':
                    continue
                hours.append((day_label, item, rain, wind))
        for count, (day_label, item, rain, wind) in enumerate(hours[:24]):
            set_property('Hourly.%i.Time'          % (count + 1), convert_datetime(item['time'], 'ampm', None, None))
            set_property('Hourly.%i.ShortDate'     % (count + 1), xbmc.getLocalizedString(day_label))
            set_property('Hourly.%i.Temperature'   % (count + 1), convert_temp(item['temperature'], 'F') + TEMPUNIT)
            set_property('Hourly.%i.Outlook'       % (count + 1), get_condition(item['iconLabel']))
            if item['iconLabel'].lower() in DAYNIGHT:
                if 'Night' in item['icon']:
                    condition = '%s Night' % item['iconLabel']
                else:
                    condition = '%s Day' % item['iconLabel']
            else:
                condition = item['iconLabel']
            set_property('Hourly.%i.OutlookIcon'   % (count + 1), '%s.png' % get_outlook(condition))
            set_property('Hourly.%i.FanartCode'    % (count + 1), get_outlook(condition))
            if 'F' in TEMPUNIT:
                set_property('Hourly.%i.PrecipitationAmount'   % (count + 1), str(rain['absoluteQuantity']) + 'in')
            else:
                set_property('Hourly.%i.PrecipitationAmount'   % (count + 1), str(round(rain['absoluteQuantity'] * 25.4)) + 'mm')
            set_property('Hourly.%i.Precipitation'             % (count + 1), str(rain['probabilityOfPrecipitation']) + '%')
            set_property('Hourly.%i.WindDirection' % (count + 1), xbmc.getLocalizedString(WINDDIR[wind['direction']]))
            set_property('Hourly.%i.WindSpeed'     % (count + 1), convert_speed(wind['speed'], 'mph') + SPEEDUNIT)
        set_property('Hourly.IsFetched'          , 'true')

    def get_daily_weather(data):
    #daily - standard
        for count, item in enumerate(data['forecasts']):
            try:
                day, date = item['date'].split(' ')
                set_property('Day%i.Title'       % count, xbmc.getLocalizedString(LONGDAY[day]) + ' ' + date)
            except:
                day = item['date']
                set_property('Day%i.Title'       % count, xbmc.getLocalizedString(LONGDAY[day]))
            set_property('Day%i.HighTemp'        % count, convert_temp(item['highTemperature'], 'F', 'C'))
            set_property('Day%i.LowTemp'         % count, convert_temp(item['lowTemperature'], 'F', 'C'))
            set_property('Day%i.Outlook'         % count, item['iconLabel'])
            if item['iconLabel'].lower() in DAYNIGHT:
                condition = '%s Day' % item['iconLabel']
            else:
                condition = item['iconLabel']
            set_property('Day%i.OutlookIcon'      % count, '%s.png' % get_outlook(condition))
            set_property('Day%i.FanartCode'       % count, get_outlook(condition))
            if count == MAXDAYS:
                break
    #daily - extended
        for count, item in enumerate(data['forecasts']):
            try:
                day, date = item['date'].split(' ')
                set_property('Daily.%i.ShortDay'     % (count + 1), xbmc.getLocalizedString(SHORTDAY[day]))
                set_property('Daily.%i.LongDay'      % (count + 1), xbmc.getLocalizedString(LONGDAY[day]))
                set_property('Daily.%i.ShortDate'    % (count + 1), date)
                set_property('Daily.%i.LongDate'     % (count + 1), date)
            except:
                day = item['date']
                set_property('Daily.%i.ShortDay'     % (count + 1), xbmc.getLocalizedString(SHORTDAY[day]))
                set_property('Daily.%i.LongDay'      % (count + 1), xbmc.getLocalizedString(LONGDAY[day]))
                set_property('Daily.%i.ShortDate'    % (count + 1), '')
                set_property('Daily.%i.LongDate'     % (count + 1), '')
            set_property('Daily.%i.HighTemperature'  % (count + 1), convert_temp(item['highTemperature'], 'F') + TEMPUNIT)
            set_property('Daily.%i.LowTemperature'   % (count + 1), convert_temp(item['lowTemperature'], 'F') + TEMPUNIT)
            set_property('Daily.%i.Outlook'          % (count + 1), get_condition(item['iconLabel']))

            if item['iconLabel'].lower() in DAYNIGHT:
                condition = '%s Day' % item['iconLabel']
            else:
                condition = item['iconLabel']
            set_property('Daily.%i.OutlookIcon'      % (count + 1), '%s.png' % get_outlook(condition))
            set_property('Daily.%i.FanartCode'       % (count + 1), get_outlook(condition))
        set_property('Daily.IsFetched'               , 'true')
