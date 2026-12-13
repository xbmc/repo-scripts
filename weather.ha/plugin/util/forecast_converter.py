import re
from datetime import datetime
from typing import Optional, Union

from lib.homeassistant import (
    HomeAssistantHourlyForecast, HomeAssistantForecastMeta, HomeAssistantDailyForecast,
    HomeAssistantForecast, HomeAssistantSunInfo, HomeAssistantWeatherCondition
)
from lib.homeassistant._sun import HomeAssistantSunState
from lib.kodi import (
    KodiHourlyForecastData, KodiWindDirectionCode, KodiDailyForecastData, KodiForecastData,
    KodiGeneralForecastData, KodiCurrentForecastData, KodiConditionCode
)
from lib.unit.speed import Speed, SpeedKph, speed_unit
from lib.unit.temperature import Temperature, TemperatureCelsius, temperature_unit
from lib.util.thermal_comfort import ThermalComfort


class ForecastConverter:
    @staticmethod
    def __temperature(unit_name, value) -> Temperature:
        # an unknown unit shows as blank rather than as a wrong number
        unit = temperature_unit(unit_name)
        return unit(value) if unit is not None else TemperatureCelsius(None)

    @staticmethod
    def __speed(unit_name, value) -> Speed:
        unit = speed_unit(unit_name)
        return unit(value) if unit is not None else SpeedKph(None)

    @staticmethod
    def __is_night(moment: datetime, sunrise: Optional[datetime], sunset: Optional[datetime]) -> bool:
        if sunrise is None or sunset is None:
            return False
        return not (sunrise.time() < moment.time() < sunset.time())

    @staticmethod
    def __translate_hourly_ha_forecast_to_kodi_forecast(
            ha_forecast: HomeAssistantHourlyForecast, forecast_meta: HomeAssistantForecastMeta,
            sunset: Optional[datetime], sunrise: Optional[datetime]
    ) -> Optional[KodiHourlyForecastData]:
        timestamp = ForecastConverter.__parse_homeassistant_datetime(datetime_str=ha_forecast.datetime)
        if timestamp is None:
            return None     # an hour we can't place in time is useless
        temperature = ForecastConverter.__temperature(forecast_meta.temperature_unit, ha_forecast.temperature)
        wind_speed = ForecastConverter.__speed(forecast_meta.wind_speed_unit, ha_forecast.wind_speed)
        return KodiHourlyForecastData(
            temperature=temperature,
            wind_speed=wind_speed,
            wind_direction=KodiWindDirectionCode.from_bearing(bearing=ha_forecast.wind_bearing),
            precipitation=ForecastConverter.__format_precipitation(
                precipitation=ha_forecast.precipitation, precipitation_unit=forecast_meta.precipitation_unit
            ),
            humidity=ha_forecast.humidity,
            feels_like=ThermalComfort.feels_like(
                temperature=temperature,
                wind_speed=wind_speed
            ),
            dew_point=ThermalComfort.dew_point(
                temperature=temperature,
                humidity_percent=ha_forecast.humidity
            ),
            condition=ForecastConverter.__translate_condition(
                ha_condition=ha_forecast.condition,
                is_night=ForecastConverter.__is_night(timestamp, sunrise, sunset)
            ),
            timestamp=timestamp,
            pressure="",
        )

    @staticmethod
    def __translate_daily_ha_forecast_to_kodi_forecast(
            ha_forecast: HomeAssistantDailyForecast,
            forecast_meta: HomeAssistantForecastMeta) -> Optional[KodiDailyForecastData]:
        timestamp = ForecastConverter.__parse_homeassistant_datetime(datetime_str=ha_forecast.datetime)
        if timestamp is None:
            return None
        return KodiDailyForecastData(
            temperature=ForecastConverter.__temperature(forecast_meta.temperature_unit, ha_forecast.temperature),
            wind_speed=ForecastConverter.__speed(forecast_meta.wind_speed_unit, ha_forecast.wind_speed),
            wind_direction=KodiWindDirectionCode.from_bearing(bearing=ha_forecast.wind_bearing),
            precipitation=ForecastConverter.__format_precipitation(
                precipitation=ha_forecast.precipitation, precipitation_unit=forecast_meta.precipitation_unit
            ),
            condition=ForecastConverter.__translate_condition(ha_condition=ha_forecast.condition),
            timestamp=timestamp,
            low_temperature=ForecastConverter.__temperature(forecast_meta.temperature_unit, ha_forecast.templow),
        )

    @staticmethod
    def translate_ha_forecast_to_kodi_forecast(
            ha_forecast: HomeAssistantForecast, ha_sun_info: Optional[HomeAssistantSunInfo]) -> KodiForecastData:
        current = ha_forecast.current
        temperature = ForecastConverter.__temperature(current.temperature_unit, current.temperature)
        wind_speed = ForecastConverter.__speed(current.wind_speed_unit, current.wind_speed)
        # the sun entity is a nice-to-have: without it we just don't know sunrise/sunset
        sunrise = ForecastConverter.__parse_homeassistant_datetime(ha_sun_info.next_rising) if ha_sun_info else None
        sunset = ForecastConverter.__parse_homeassistant_datetime(ha_sun_info.next_setting) if ha_sun_info else None
        if ha_sun_info is not None and ha_sun_info.state is not None:
            is_night_now = ha_sun_info.state == HomeAssistantSunState.BELOW_HORIZON
        else:
            is_night_now = ForecastConverter.__is_night(datetime.now(), sunrise, sunset)

        ha_condition = current.condition
        if ha_condition is None and len(ha_forecast.hourly) > 0:
            ha_condition = ha_forecast.hourly[0].condition
        if ha_condition is None and len(ha_forecast.daily) > 0:
            ha_condition = ha_forecast.daily[0].condition

        hourly = [
            ForecastConverter.__translate_hourly_ha_forecast_to_kodi_forecast(
                ha_forecast=hourly_forecast, forecast_meta=current, sunrise=sunrise, sunset=sunset,
            )
            for hourly_forecast in ha_forecast.hourly
        ]
        daily = [
            ForecastConverter.__translate_daily_ha_forecast_to_kodi_forecast(
                ha_forecast=daily_forecast, forecast_meta=current
            )
            for daily_forecast in ha_forecast.daily
        ]

        return KodiForecastData(
            General=KodiGeneralForecastData(
                location=current.friendly_name or "",
                attribution=current.attribution or "",
            ),
            Current=KodiCurrentForecastData(
                temperature=temperature,
                wind_speed=wind_speed,
                wind_direction=KodiWindDirectionCode.from_bearing(bearing=current.wind_bearing),
                precipitation=ForecastConverter.__format_precipitation(
                    precipitation=ha_forecast.hourly[0].precipitation if len(ha_forecast.hourly) > 0 else None,
                    precipitation_unit=current.precipitation_unit
                ),  # conversion not implemented in Kodi
                condition=ForecastConverter.__translate_condition(ha_condition=ha_condition, is_night=is_night_now),
                humidity=current.humidity,
                feels_like=ThermalComfort.feels_like(
                    temperature=temperature,
                    wind_speed=wind_speed,
                ),
                dew_point=ThermalComfort.dew_point(
                    temperature=temperature,
                    humidity_percent=current.humidity
                ),
                uv_index=int(round(current.uv_index)) if current.uv_index is not None else None,
                cloudiness=int(round(current.cloud_coverage)) if current.cloud_coverage is not None else None,
                pressure=ForecastConverter.__format_pressure(
                    pressure=current.pressure, pressure_unit=current.pressure_unit
                ),
                sunrise=sunrise,
                sunset=sunset,
            ),
            HourlyForecasts=[h for h in hourly if h is not None],
            DailyForecasts=[d for d in daily if d is not None],
        )

    @staticmethod
    def __translate_condition(
            ha_condition: Union[HomeAssistantWeatherCondition, None], is_night: bool = False
    ) -> Union[KodiConditionCode, None]:
        if ha_condition is None:
            return None
        elif ha_condition == HomeAssistantWeatherCondition.CLEAR_NIGHT.value:
            return KodiConditionCode.CLEAR_NIGHT
        elif ha_condition == HomeAssistantWeatherCondition.CLOUDY.value:
            return KodiConditionCode.CLOUDY if not is_night else KodiConditionCode.MOSTLY_CLOUDY_NIGHT
        elif ha_condition == HomeAssistantWeatherCondition.FOG.value:
            return KodiConditionCode.FOGGY
        elif ha_condition == HomeAssistantWeatherCondition.HAIL.value:
            return KodiConditionCode.HAIL
        elif ha_condition == HomeAssistantWeatherCondition.LIGHTNING.value:
            return KodiConditionCode.THUNDERSTORMS
        elif ha_condition == HomeAssistantWeatherCondition.LIGHTNING_RAINY.value:
            return KodiConditionCode.THUNDERSHOWERS
        elif ha_condition == HomeAssistantWeatherCondition.PARTLY_CLOUDY.value:
            return KodiConditionCode.PARTLY_CLOUDY if not is_night else KodiConditionCode.PARTLY_CLOUDY_NIGHT
        elif ha_condition == HomeAssistantWeatherCondition.POURING.value:
            return KodiConditionCode.SHOWERS_2
        elif ha_condition == HomeAssistantWeatherCondition.RAINY.value:
            return KodiConditionCode.SHOWERS
        elif ha_condition == HomeAssistantWeatherCondition.SNOWY.value:
            return KodiConditionCode.SNOW
        elif ha_condition == HomeAssistantWeatherCondition.SNOWY_RAINY.value:
            return KodiConditionCode.MIXED_RAIN_AND_SNOW
        elif ha_condition == HomeAssistantWeatherCondition.SUNNY.value:
            return KodiConditionCode.SUNNY
        elif ha_condition == HomeAssistantWeatherCondition.WINDY.value:
            return KodiConditionCode.WINDY
        elif ha_condition == HomeAssistantWeatherCondition.WINDY_CLOUDY.value:
            return KodiConditionCode.WINDY
        elif ha_condition == HomeAssistantWeatherCondition.EXCEPTIONAL.value:
            return KodiConditionCode.SEVERE_THUNDERSTORMS
        else:
            return None     # a condition we don't know yet - no icon is better than no weather

    @staticmethod
    def __format_precipitation(precipitation: Union[float, None], precipitation_unit: str) -> Union[str, None]:
        if precipitation is None:
            return None
        precipitation_unit = precipitation_unit or ""
        # scientific rounding to 0 or 1 significant decimal
        if precipitation > 3:
            fmt = "{:.0f} {}"
        else:
            fmt = "{:.1f} {}"
        return fmt.format(precipitation, precipitation_unit)

    @staticmethod
    def __format_pressure(pressure: Union[float, None], pressure_unit: str) -> str:
        if pressure is None:
            return ""
        return "{:.0f} {}".format(pressure, pressure_unit or "").strip()

    # 2026-12-06T15:00:00+00:00, ...Z, with any number of fractional digits, 'T' or space
    _ISO_DATETIME = re.compile(
        r"^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(:\d{2})?(?:[.,](\d+))?)?\s*(Z|[+-]\d{2}:?\d{2})?$",
        re.IGNORECASE
    )

    @staticmethod
    def __parse_homeassistant_datetime(datetime_str) -> Optional[datetime]:
        """Tolerant ISO 8601 parsing that also works on Python 3.8 (Kodi 19), whose fromisoformat()
        doesn't know 'Z' and wants exactly 3 or 6 fractional digits. None if it can't be parsed."""
        if not isinstance(datetime_str, str):
            return None
        match = ForecastConverter._ISO_DATETIME.match(datetime_str.strip())
        if not match:
            return None
        date, hours_minutes, seconds, fraction, tz = match.groups()
        text = "%sT%s%s" % (date, hours_minutes or "00:00", seconds or ":00")
        if fraction:
            text += "." + fraction[:6].ljust(6, "0")
        if tz:
            tz = "+00:00" if tz.upper() == "Z" else tz
            text += tz if ":" in tz else tz[:3] + ":" + tz[3:]
        try:
            # tz=None adds time offset to match Kodi's set time
            return datetime.fromisoformat(text).astimezone(tz=None)
        except (ValueError, OverflowError, OSError):
            return None
