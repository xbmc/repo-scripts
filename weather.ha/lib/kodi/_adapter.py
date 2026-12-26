import hashlib
import json
import os.path
import secrets
import time
import xml.etree.ElementTree as ElementTree
from abc import abstractmethod
from datetime import datetime, timezone
from typing import Dict, List, Tuple, Type, Union

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from lib.unit.speed import Speed, SpeedKph, speed_unit
from lib.unit.temperature import Temperature, TemperatureCelsius, temperature_unit

from ._forecast import KodiForecastData, KodiHourlyForecastData, KodiDailyForecastData
from ._properties import _KodiWeatherProperties, _KodiHourlyWeatherProperties, _KodiDailyWeatherProperties, \
    _KodiDailyWeatherPropertiesCompat
from ._settings import KodiPluginSetting, _Setting_Type
from ._values import _KodiMagicValues, KodiLogLevel


class KodiWeatherPluginAdapter:

    def __init__(self) -> None:
        self._window = xbmcgui.Window(_KodiMagicValues.WEATHER_WINDOW_ID)   # kwargs unsupported
        self._kodi_addon = xbmcaddon.Addon()
        self.__addon_id = self._kodi_addon.getAddonInfo(id=_KodiMagicValues.ADDON_INFO_ADDON_ID)
        self._allow_logging = False     # override this after construction if needed
        self._written = {}              # every weather property set during this run, for the cache

    @property
    def cwd(self) -> str:
        return self._kodi_addon.getAddonInfo(id=_KodiMagicValues.ADDON_INFO_PATH_ID)

    @property
    def temperature_unit(self) -> Type[Temperature]:
        return temperature_unit(xbmc.getRegion(id=_KodiMagicValues.REGION_TEMPERATURE_UNIT_ID), default=TemperatureCelsius)

    @property
    def wind_speed_unit(self) -> Type[Speed]:
        return speed_unit(xbmc.getRegion(id=_KodiMagicValues.REGION_WIND_SPEED_UNIT_ID), default=SpeedKph)

    @property
    def time_format(self) -> str:
        return xbmc.getRegion(id=_KodiMagicValues.REGION_TIME_FORMAT_ID)

    @property
    def short_date_format(self) -> str:
        return xbmc.getRegion(id=_KodiMagicValues.REGION_SHORT_DATE_FORMAT_ID)

    @property
    def long_date_format(self) -> str:
        return xbmc.getRegion(id=_KodiMagicValues.REGION_LONG_DATE_FORMAT_ID)

    def _get_localized_string(self, string_id: int):
        return self._kodi_addon.getLocalizedString(id=string_id) or xbmc.getLocalizedString(id=string_id)

    def _get_setting(self, setting: KodiPluginSetting) -> _Setting_Type:
        try:
            if setting.setting_type == bool:
                return self._kodi_addon.getSettingBool(id=setting.setting_id)
            elif setting.setting_type == int:
                return self._kodi_addon.getSettingInt(id=setting.setting_id)
            elif setting.setting_type == float:
                return self._kodi_addon.getSettingNumber(id=setting.setting_id)
            elif setting.setting_type == str:
                return self._kodi_addon.getSettingString(id=setting.setting_id)
            else:
                return self._kodi_addon.getSetting(id=setting.setting_id)
        except TypeError:
            return self._kodi_addon.getSetting(id=setting.setting_id)

    def _set_setting(self, setting: KodiPluginSetting, value: _Setting_Type) -> None:
        addon_id = setting.setting_id
        # Kodi's Addon object keeps the settings it has read once and saves them all together. An old one would
        # undo what the user, the setup or the service have changed since.
        self._kodi_addon = xbmcaddon.Addon()
        try:
            if setting.setting_type == bool:
                self._kodi_addon.setSettingBool(id=addon_id, value=bool(value))
            elif setting.setting_type == int:
                self._kodi_addon.setSettingInt(id=addon_id, value=int(value))
            elif setting.setting_type == float:
                self._kodi_addon.setSettingNumber(id=addon_id, value=float(value))
            else:
                self._kodi_addon.setSettingString(id=addon_id, value=str(value))
        except (TypeError, AttributeError):
            self._kodi_addon.setSetting(id=addon_id, value=str(value).lower() if isinstance(value, bool) else str(value))

    def localized(self, string_id: int, *args) -> str:
        text = self._get_localized_string(string_id=int(string_id))
        if args:
            try:
                text = text % args
            except (TypeError, ValueError):
                pass
        return text

    @property
    def addon_id(self) -> str:
        return self.__addon_id

    @staticmethod
    def _jsonrpc(method: str, params: dict) -> dict:
        answer = xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
        try:
            return json.loads(answer)
        except (TypeError, ValueError):
            return {}

    @property
    def weather_provider(self) -> str:
        """Which add-on Kodi uses for its weather (Settings > Services > Weather), '' if none."""
        result = self._jsonrpc("Settings.GetSettingValue", {"setting": "weather.addon"}).get("result")
        return (result or {}).get("value") or "" if isinstance(result, dict) else ""

    def _set_weather_provider(self, addon_id: str) -> bool:
        result = self._jsonrpc("Settings.SetSettingValue", {"setting": "weather.addon", "value": addon_id})
        return result.get("result") is True

    def become_weather_provider_and_refresh(self) -> bool:
        """Only for the setup, where the user asked for it (and is asked first if another weather add-on is in use).
        Makes Kodi use this add-on for its weather and fetch it NOW. Kodi only re-fetches by itself
        every 30 minutes, and its Weather.Refresh builtin does nothing until the weather window was
        opened once - but changing this setting always makes it refresh."""
        if self.weather_provider == self.addon_id:
            self._set_weather_provider("")
        return self._set_weather_provider(self.addon_id)

    def ask_for_fresh_weather(self) -> None:
        """After a quiet fix. No Kodi setting gets touched here, nobody was asked: if the weather window
        wasn't opened yet Kodi ignores this and fetches the weather with its next update."""
        if self.weather_provider == self.addon_id:
            xbmc.executebuiltin("Weather.Refresh")

    # -- which Kodi is this? -------------------------------------------------------------------
    _INSTALLATION_FILE = "installation.json"

    @staticmethod
    def _kodi_device_uuid() -> str:
        """Kodi's own installation UUID (made once on first start, kept in its settings - not in any
        add-on's folders). Hidden from JSON-RPC, so it's read from Kodi's settings file."""
        for place in ("special://profile/guisettings.xml", "special://masterprofile/guisettings.xml"):
            try:
                root = ElementTree.parse(xbmcvfs.translatePath(place)).getroot()
            except (OSError, ElementTree.ParseError):
                continue
            for setting in root.iter("setting"):
                if setting.get("id") == "services.deviceuuid" and (setting.text or "").strip():
                    return setting.text.strip()
        return ""

    def installation_tags(self) -> Tuple[str, List[str]]:
        """(tag for new logins, every tag this Kodi has used). The tag is a short hash of Kodi's UUID,
        so it survives removing the add-on and its data; if Kodi hasn't written its UUID yet, a random
        tag kept in the add-on's data folder stands in. All tags ever used count as 'this Kodi'."""
        path = self._profile_path(self._INSTALLATION_FILE)
        try:
            with open(path, encoding="utf-8") as f:
                tags = [t for t in json.load(f).get("tags", []) if isinstance(t, str) and t]
        except (OSError, ValueError, AttributeError):
            tags = []
        uuid = self._kodi_device_uuid()
        if uuid:
            current = hashlib.sha256(uuid.encode("utf-8")).hexdigest()[:6]   # the real UUID never leaves Kodi
        else:
            current = tags[0] if tags else secrets.token_hex(3)
        if current not in tags:
            tags.append(current)
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"tags": tags}, f)
            except OSError as e:
                self.log(message=f"Could not save the installation tag: {e}", level=KodiLogLevel.WARNING)
        return current, tags

    @property
    def addon_name(self) -> str:
        return self._kodi_addon.getAddonInfo(id=_KodiMagicValues.ADDON_INFO_NAME_ID)

    @property
    def profile_folder(self) -> str:
        return os.path.dirname(self._profile_path("x"))

    def log(self, message: str, level: KodiLogLevel = KodiLogLevel.DEBUG):
        # problems always go to the log - otherwise a user's log never shows what went wrong
        if self._allow_logging or level in (KodiLogLevel.WARNING, KodiLogLevel.ERROR, KodiLogLevel.CRITICAL):
            xbmc.log(msg=f"[{self.__addon_id}] {self.without_secrets(message)}", level=level.value)

    def without_secrets(self, text: str) -> str:
        """Everything that gets logged goes through here: people post their logs publicly."""
        return text

    @abstractmethod
    def required_settings_done(self) -> bool:
        raise NotImplementedError()

    def notification(self, message_id: int, *args) -> None:
        message = self._get_localized_string(string_id=message_id)
        if args:
            try:
                message = message % args
            except (TypeError, ValueError):
                pass    # a translation with a broken placeholder still shows something
        xbmcgui.Dialog().notification(
            heading=self._kodi_addon.getAddonInfo(id=_KodiMagicValues.ADDON_INFO_NAME_ID),
            message=message,
            icon=xbmcgui.NOTIFICATION_ERROR
        )
    
    def _set_window_property(self, key: str, value: str) -> None:
        # Kodi only takes strings here; a None anywhere would end the whole update with a TypeError
        value = "" if value is None else value if isinstance(value, str) else str(value)
        self._written[key] = value
        self._window.setProperty(
            key=key,
            value=value
        )
        self.log(message=f"{key} := {value}", level=KodiLogLevel.DEBUG)

    # -- last good forecast --------------------------------------------------------------------
    _CACHE_FILE = "last_forecast.json"

    def _profile_path(self, filename: str) -> str:
        folder = xbmcvfs.translatePath(self._kodi_addon.getAddonInfo(id=_KodiMagicValues.ADDON_INFO_PROFILE_ID))
        if not xbmcvfs.exists(folder):
            xbmcvfs.mkdirs(folder)
        return os.path.join(folder, filename)

    def remember_forecast(self) -> None:
        """Keep what we just showed, so a short HA outage (or a Kodi restart during one) doesn't blank it."""
        try:
            path = self._profile_path(self._CACHE_FILE)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"saved": time.time(), "properties": self._written}, f)
            os.replace(path + ".tmp", path)
        except (OSError, TypeError, ValueError) as e:
            self.log(message=f"Could not save the forecast for later: {e}", level=KodiLogLevel.WARNING)

    def restore_last_forecast(self, max_age_seconds: float) -> bool:
        """Shows the last good forecast again if it isn't too old. False if there is nothing usable."""
        try:
            with open(self._profile_path(self._CACHE_FILE), encoding="utf-8") as f:
                cached = json.load(f)
            age = time.time() - float(cached["saved"])
            properties: Dict[str, str] = cached["properties"]
            if not isinstance(properties, dict) or not 0 <= age <= max_age_seconds:
                return False
            for key, value in properties.items():
                if isinstance(key, str) and isinstance(value, str):
                    self._window.setProperty(key=key, value=value)
        except (OSError, KeyError, TypeError, ValueError):
            return False
        self.log(message=f"Showing the last good forecast from {age / 60:.0f} minutes ago.", level=KodiLogLevel.INFO)
        return True

    # -- telling the user about problems, without nagging -----------------------------------------
    _PROBLEM_PROPERTY = "weather.ha.problem"

    # -- the setup wizard is open: weather updates keep quiet meanwhile ---------------------------
    _SETUP_PROPERTY = "weather.ha.setup_open"
    _SETUP_MAX_AGE = 12 * 60 * 60           # a crashed wizard can't keep notifications off for ever

    def setup_started(self) -> None:
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).setProperty(self._SETUP_PROPERTY, str(time.time()))

    def setup_finished(self) -> None:
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).clearProperty(self._SETUP_PROPERTY)

    @property
    def setup_open(self) -> bool:
        try:
            started = float(xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).getProperty(self._SETUP_PROPERTY))
        except ValueError:
            return False
        return 0 <= time.time() - started < self._SETUP_MAX_AGE

    def notify_problem(self, message_id: int, *args) -> None:
        """Once per problem per Kodi session, never on top of a playing video or an open setup."""
        if self.setup_open:
            self.log(message="Setup is open, not interrupting it with a weather notification.")
            return      # not marked as reported, so it's shown later if it's still a problem
        home = xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID)
        problem = "%s|%s" % (message_id, "|".join(str(a) for a in args))
        if home.getProperty(self._PROBLEM_PROPERTY) == problem:
            self.log(message="Problem already reported in this session, not showing it again.")
            return
        if xbmc.Player().isPlayingVideo():
            self.log(message="Not interrupting a video with a weather notification.")
            return   # not marked as reported, so it is shown once the video is over
        home.setProperty(self._PROBLEM_PROPERTY, problem)
        self.notification(message_id, *args)

    def problem_solved(self) -> None:
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).clearProperty(self._PROBLEM_PROPERTY)

    # -- the background service and the weather updates ---------------------------------------
    _SERVICE_PROPERTY = "weather.ha.service_alive"
    _SERVICE_MAX_SILENCE = 10 * 60          # it says so every few seconds; a dead one is noticed by this
    _UPDATE_PROBLEM_PROPERTY = "weather.ha.update_problem"

    def service_alive(self) -> None:
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).setProperty(self._SERVICE_PROPERTY, str(time.time()))

    def service_stopped(self) -> None:
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).clearProperty(self._SERVICE_PROPERTY)

    @property
    def service_running(self) -> bool:
        try:
            said = float(xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).getProperty(self._SERVICE_PROPERTY))
        except ValueError:
            return False
        return 0 <= time.time() - said < self._SERVICE_MAX_SILENCE

    def record_update_problem(self) -> None:
        """A weather update failed: the service takes a look (and decides if and when to say something)."""
        xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).setProperty(self._UPDATE_PROBLEM_PROPERTY, str(time.time()))

    @property
    def last_update_problem(self) -> float:
        try:
            return float(xbmcgui.Window(_KodiMagicValues.HOME_WINDOW_ID).getProperty(self._UPDATE_PROBLEM_PROPERTY))
        except ValueError:
            return 0.0

    @staticmethod
    def settings_dialog_open() -> bool:
        """An open settings dialog writes its own copy of the values back when it's closed -
        anything saved meanwhile would be lost."""
        return xbmc.getCondVisibility("Window.IsActive(addonsettings)")

    @staticmethod
    def kodi_is_idle(idle_seconds: int = 10) -> bool:
        """Nobody is watching or doing anything: the home screen, no playback, no dialog, no screensaver,
        and the remote untouched for a few seconds. The only good moment for a question."""
        visible = xbmc.getCondVisibility
        return (visible("Window.IsActive(home)") and visible("System.IdleTime(%d)" % idle_seconds)
                and not visible("Player.HasMedia") and not visible("System.ScreenSaverActive")
                and not visible("System.HasActiveModalDialog"))

    def load_state(self, name: str) -> dict:
        """Small things to remember across Kodi starts, in the add-on's data folder."""
        try:
            with open(self._profile_path(name), encoding="utf-8") as f:
                state = json.load(f)
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_state(self, name: str, state: dict) -> None:
        try:
            path = self._profile_path(name)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(state, f)
            os.replace(path + ".tmp", path)
        except (OSError, TypeError, ValueError) as e:
            self.log(message="Could not save %s: %s" % (name, e), level=KodiLogLevel.WARNING)

    def clear_weather_properties(self) -> None:
        for property_set in _KodiWeatherProperties.all():
            for key in property_set.values:
                self._set_window_property(key=key, value="")

    @staticmethod
    def format_unit(unit: Union[Temperature, Speed], value_format: str = "{:.0f}") -> str:
        if unit is None or unit.value is None:
            return ""
        separator = "" if isinstance(unit, Temperature) and unit.unit.startswith("°") else " "
        return (value_format + separator + "{}").format(unit.value, unit.unit)

    def set_weather_properties(self, forecast: KodiForecastData, remove_seconds: bool=False) -> None:
        percent = "{:.0f} %".format
        true = "true"
        self._set_window_property(key=_KodiWeatherProperties.GENERAL.LOCATION_1, value=forecast.General.location)
        self._set_window_property(key=_KodiWeatherProperties.GENERAL.LOCATIONS, value="1")
        # current
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.CONDITION,
            value=forecast.Current.condition_str
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.TEMPERATURE,
            value=self.format_unit(
                TemperatureCelsius.from_si_value(forecast.Current.temperature.si_value())
            ) if forecast.Current.temperature.value is not None else ""
        )   # converted by Kodi from °C
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.UV_INDEX,
            value=str(forecast.Current.uv_index) if forecast.Current.uv_index is not None else ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.OUTLOOK_ICON,
            value=forecast.Current.outlook_icon
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.FANART_CODE,
            value=str(forecast.Current.fanart_code)
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.WIND,
            value=self.format_unit(
                SpeedKph.from_si_value(forecast.Current.wind_speed.si_value())
            ) if forecast.Current.wind_speed.value is not None else ""
        )   # converted by Kodi from km/h
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.WIND_DIRECTION,
            value=self._get_localized_string(string_id=forecast.Current.wind_direction.value)
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.HUMIDITY,
            value=str(forecast.Current.humidity) if forecast.Current.humidity is not None else ""
        )    # % is added by Kodi
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.DEW_POINT,
            value=self.format_unit(
                TemperatureCelsius.from_si_value(forecast.Current.dew_point.si_value())
            ) if forecast.Current.dew_point.value is not None else ""
        )     # converted by Kodi from °C
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.FEELS_LIKE,
            value=self.format_unit(
                TemperatureCelsius.from_si_value(forecast.Current.feels_like.si_value())
            ) if forecast.Current.feels_like.value is not None else ""
        )   # converted by Kodi from °C
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.WIND_CHILL,
            value=self.format_unit(
                self.temperature_unit.from_si_value(forecast.Current.feels_like.si_value())
            ) if forecast.Current.feels_like.value is not None else ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.PRECIPITATION,
            value=forecast.Current.precipitation or ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.CLOUDINESS,
            value=percent(forecast.Current.cloudiness) if forecast.Current.cloudiness is not None else ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.CURRENT.PRESSURE,
            value=forecast.Current.pressure or ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.SUNRISE,
            value=forecast.Current.sunrise.strftime(
                self.time_format.replace(":%S", "") if remove_seconds else self.time_format
            ) if forecast.Current.sunrise is not None else ""
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.SUNSET,
            value=forecast.Current.sunset.strftime(
                self.time_format.replace(":%S", "") if remove_seconds else self.time_format
            ) if forecast.Current.sunset is not None else ""
        )

        # hourly
        for hourly_forecast, hourly_properties in zip(
                forecast.HourlyForecasts,
                _KodiWeatherProperties.hourlies()
        ):
            hourly_forecast: KodiHourlyForecastData
            hourly_properties: _KodiHourlyWeatherProperties
            self._set_window_property(
                key=hourly_properties.TIME,
                value=hourly_forecast.timestamp.strftime(self.time_format)
            )
            self._set_window_property(
                key=hourly_properties.LONG_DATE,
                value=hourly_forecast.timestamp.strftime(self.long_date_format)
            )
            self._set_window_property(
                key=hourly_properties.SHORT_DATE,
                value=hourly_forecast.timestamp.strftime(self.short_date_format)
            )
            self._set_window_property(
                key=hourly_properties.OUTLOOK,
                value=hourly_forecast.condition_str
            )
            self._set_window_property(
                key=hourly_properties.OUTLOOK_ICON,
                value=hourly_forecast.outlook_icon
            )
            self._set_window_property(
                key=hourly_properties.FANART_CODE,
                value=str(hourly_forecast.fanart_code)
            )
            self._set_window_property(
                key=hourly_properties.WIND_SPEED,
                value=self.format_unit(
                    self.wind_speed_unit.from_si_value(hourly_forecast.wind_speed.si_value())
                ) if hourly_forecast.wind_speed.value is not None else ""
            )
            self._set_window_property(
                key=hourly_properties.WIND_DIRECTION,
                value=self._get_localized_string(string_id=hourly_forecast.wind_direction.value)
            )
            self._set_window_property(
                key=hourly_properties.HUMIDITY,
                value=percent(hourly_forecast.humidity) if hourly_forecast.humidity is not None else ""
            )
            self._set_window_property(
                key=hourly_properties.TEMPERATURE,
                value=self.format_unit(
                    self.temperature_unit.from_si_value(hourly_forecast.temperature.si_value())
                ) if hourly_forecast.temperature.value is not None else ""
            )
            self._set_window_property(
                key=hourly_properties.DEW_POINT,
                value=self.format_unit(
                    self.temperature_unit.from_si_value(hourly_forecast.dew_point.si_value())
                ) if hourly_forecast.dew_point.value is not None else ""
            )
            self._set_window_property(
                key=hourly_properties.FEELS_LIKE,
                value=self.format_unit(
                    self.temperature_unit.from_si_value(hourly_forecast.feels_like.si_value())
                ) if hourly_forecast.feels_like.value is not None else ""
            )
            self._set_window_property(
                key=hourly_properties.PRESSURE,
                value=hourly_forecast.pressure or ""
            )
            self._set_window_property(
                key=hourly_properties.PRECIPITATION,
                value=hourly_forecast.precipitation or ""
            )

        # daily
        for daily_forecast, daily_properties, daily_properties_compat in zip(
            forecast.DailyForecasts,
            _KodiWeatherProperties.dailies(),
            _KodiWeatherProperties.dailies_compat(),
        ):
            daily_forecast: KodiDailyForecastData
            daily_properties: _KodiDailyWeatherProperties
            daily_properties_compat: _KodiDailyWeatherPropertiesCompat
            self._set_window_property(
                key=daily_properties.SHORT_DATE,
                value=daily_forecast.timestamp.strftime(self.short_date_format)
            )
            self._set_window_property(
                key=daily_properties.SHORT_DAY,
                value=self._get_localized_string(
                    string_id=daily_forecast.timestamp.isoweekday() + _KodiMagicValues.MESSAGE_OFFSET_DAY_SHORT)
            )
            self._set_window_property(
                key=daily_properties.LONG_DAY,
                value=self._get_localized_string(
                    string_id=daily_forecast.timestamp.isoweekday() + _KodiMagicValues.MESSAGE_OFFSET_DAY_LONG)
            )
            self._set_window_property(
                key=daily_properties.HIGH_TEMPERATURE,
                value=self.format_unit(
                    self.temperature_unit.from_si_value(daily_forecast.temperature.si_value())
                ) if daily_forecast.temperature.value is not None else ""
            )
            self._set_window_property(
                key=daily_properties.LOW_TEMPERATURE,
                value=self.format_unit(
                    self.temperature_unit.from_si_value(daily_forecast.low_temperature.si_value())
                ) if daily_forecast.low_temperature.value is not None else ""
            )
            self._set_window_property(
                key=daily_properties.OUTLOOK,
                value=daily_forecast.condition_str
            )
            self._set_window_property(
                key=daily_properties.OUTLOOK_ICON,
                value=daily_forecast.outlook_icon
            )
            self._set_window_property(
                key=daily_properties.FANART_CODE,
                value=str(daily_forecast.fanart_code)
            )
            self._set_window_property(
                key=daily_properties.WIND_SPEED,
                value=self.format_unit(
                    self.wind_speed_unit.from_si_value(daily_forecast.wind_speed.si_value())
                ) if daily_forecast.wind_speed.value is not None else ""
            )
            self._set_window_property(
                key=daily_properties.WIND_DIRECTION,
                value=self._get_localized_string(string_id=daily_forecast.wind_direction.value)
            )
            self._set_window_property(
                key=daily_properties.PRECIPITATION,
                value=daily_forecast.precipitation or ""
            )
            self._set_window_property(
                key=daily_properties_compat.TITLE,
                value=self._get_localized_string(
                    string_id=daily_forecast.timestamp.isoweekday() + _KodiMagicValues.MESSAGE_OFFSET_DAY_SHORT)
            )
            self._set_window_property(
                key=daily_properties_compat.HIGH_TEMP,
                value=self.format_unit(
                    TemperatureCelsius.from_si_value(daily_forecast.temperature.si_value())
                ) if daily_forecast.temperature.value is not None else ""
            )   # converted by skins from °C
            self._set_window_property(
                key=daily_properties_compat.LOW_TEMP,
                value=self.format_unit(
                    TemperatureCelsius.from_si_value(daily_forecast.low_temperature.si_value())
                ) if daily_forecast.low_temperature.value is not None else ""
            )   # converted by skins from °C
            self._set_window_property(
                key=daily_properties_compat.OUTLOOK,
                value=daily_forecast.condition_str
            )
            self._set_window_property(
                key=daily_properties_compat.OUTLOOK_ICON,
                value=daily_forecast.outlook_icon
            )
            self._set_window_property(
                key=daily_properties_compat.FANART_CODE,
                value=str(daily_forecast.fanart_code)
            )
        # general
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.LOCATION,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.CURRENT_LOCATION,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_LOCATION,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.REGIONAL_LOCATION,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_CITY,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_COUNTRY,
            value=forecast.General.location
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_LATITUDE,
            value="0"
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_LONGITUDE,
            value="0"
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_FETCHED,
            value=true
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.FORECAST_UPDATED,
            value=datetime.now(tz=timezone.utc).isoformat()
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.UPDATED,
            value=datetime.now(tz=timezone.utc).isoformat()
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.WEATHER_PROVIDER,
            value=forecast.General.attribution
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.WEATHER_PROVIDER_LOGO,
            value=xbmcvfs.translatePath(os.path.join(self.cwd, "resources", "banner_no_bg.png"))
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.WEATHER_IS_FETCHED,
            value=true
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.CURRENT_IS_FETCHED,
            value=true
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.HOURLY_IS_FETCHED,
            value=true
        )
        self._set_window_property(
            key=_KodiWeatherProperties.GENERAL.DAILY_IS_FETCHED,
            value=true
        )
