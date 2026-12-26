from enum import IntEnum
from typing import Set

import xbmc

from lib.homeassistant import clean_server_url, clean_token, clean_entity_id, hide_address, hide_tokens
from lib.homeassistant._http import is_pinned
from lib.kodi import KodiLogLevel, KodiWeatherPluginAdapter, KodiPluginSetting


class _HomeAssistantWeatherPluginSettings(KodiPluginSetting):
    LOCATION_TITLE = KodiPluginSetting(setting_id="loc_title", setting_type=str)
    USE_HOME_ASSISTANT_LOCATION_NAME = KodiPluginSetting(setting_id="useHALocName", setting_type=bool)
    HOME_ASSISTANT_SERVER = KodiPluginSetting(setting_id="ha_server", setting_type=str)
    HOME_ASSISTANT_TOKEN = KodiPluginSetting(setting_id="ha_key", setting_type=str)
    HOME_ASSISTANT_WEATHER_FORECAST_ENTITY_ID = KodiPluginSetting(
        setting_id="ha_weather_forecast_entity_id", setting_type=str
    )
    HOME_ASSISTANT_SUN_ENTITY_ID = KodiPluginSetting(setting_id="ha_sun_entity_id", setting_type=str)
    LOG_ENABLED = KodiPluginSetting(setting_id="logEnabled", setting_type=bool)
    CHECK_SSL =  KodiPluginSetting(setting_id="ha_check_ssl", setting_type=bool)
    REQUEST_ATTEMPTS =  KodiPluginSetting(setting_id="ha_request_attempts", setting_type=int)
    ERR_NOT_INFORM = KodiPluginSetting(setting_id="errNotInform", setting_type=bool)
    REMOVE_SECONDS = KodiPluginSetting(setting_id="remove_seconds", setting_type=bool)
    CERTIFICATE_PIN = KodiPluginSetting(setting_id="ha_cert_pin", setting_type=str)
    HOME_ASSISTANT_UUID = KodiPluginSetting(setting_id="ha_uuid", setting_type=str)
    FIX_BY_ITSELF = KodiPluginSetting(setting_id="ha_fix_by_itself", setting_type=bool)


class _HomeAssistantWeatherPluginStrings(IntEnum):
    SETTINGS_REQUIRED = 30329   # points to the "Set up / fix weather" button
    HOMEASSISTANT_UNAUTHORIZED = 30011
    HOMEASSISTANT_UNREACHABLE = 30013
    HOMEASSISTANT_UNEXPECTED_RESPONSE = 30014
    HOMEASSISTANT_CANT_REACH = 30021
    HOMEASSISTANT_NOT_HOMEASSISTANT = 30022
    HOMEASSISTANT_CERTIFICATE = 30023
    HOMEASSISTANT_BAD_ADDRESS = 30024
    HOMEASSISTANT_NO_SUCH_ENTITY = 30025
    HOMEASSISTANT_UNREADABLE_DATA = 30026
    ADDON_SHORT_NAME = 30200


# What this script has read from the settings so far. A weather update which began before a wrong address (or
# token) was corrected there still logs the old one.
_addresses_used: Set[str] = set()
_tokens_used: Set[str] = set()


class _KodiHomeAssistantWeatherPluginAdapter(KodiWeatherPluginAdapter):
    def __init__(self) -> None:
        super().__init__()
        self._allow_logging = self._get_setting(setting=_HomeAssistantWeatherPluginSettings.LOG_ENABLED)
        self._began_with = self._connection

    def required_settings_done(self) -> bool:
        return (
            bool(self.home_assistant_token)
            and bool(self.home_assistant_url)
            and bool(self.home_assistant_entity_forecast)
        )   # the sun entity is optional
    @property
    def get_check_ssl(self):
        """True / False, or the fingerprint of the one certificate the user chose to trust."""
        if not self._get_setting(setting=_HomeAssistantWeatherPluginSettings.CHECK_SSL):
            return False        # expert switched checking off
        return self.certificate_pin or True

    @property
    def certificate_pin(self) -> str:
        pin = (self._get_setting(setting=_HomeAssistantWeatherPluginSettings.CERTIFICATE_PIN) or "").strip().lower()
        return pin if is_pinned(pin) else ""

    def set_certificate_pin(self, fingerprint: str) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.CERTIFICATE_PIN, fingerprint or "")

    @property
    def home_assistant_uuid(self) -> str:
        """Which Home Assistant the address belongs to (from its own announcement on the network).
        Stored together with the address it was learned for: if the address gets changed some other
        way (e.g. typed in the Expert settings), the old uuid stops counting by itself."""
        stored = (self._get_setting(setting=_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_UUID) or "").strip()
        uuid, _, url = stored.partition(" ")
        return uuid if url and url == self.home_assistant_url else ""

    def set_home_assistant_uuid(self, uuid: str) -> None:
        value = "%s %s" % (uuid, self.home_assistant_url) if uuid and self.home_assistant_url else ""
        self._set_setting(_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_UUID, value)

    @staticmethod
    def _still_hidden(url: str, typed: str) -> str:
        """Keeps an @ behind the address, so hide_address still knows that it may come from a login."""
        return url + "/#@" if "@" in typed else url

    def is_another_home_assistant(self, uuid: str) -> bool:
        """Only when that's certain, i.e. both of them have announced who they are."""
        return bool(uuid and self.home_assistant_uuid) and uuid != self.home_assistant_uuid

    def use_home_assistant(self, url: str, uuid: str, typed: str = "") -> None:
        """Another (or the first) Home Assistant: a certificate trusted for the old one doesn't count, and
        the old one's token is none of its business. typed: the text in which the address was found."""
        same_one = bool(uuid) and uuid == self.home_assistant_uuid
        if self.is_another_home_assistant(uuid):
            self.set_home_assistant_token("")
        self.set_home_assistant_url(self._still_hidden(url, typed))
        self.set_home_assistant_uuid(uuid)
        if not same_one:
            self.set_certificate_pin("")

    def move_home_assistant(self, url: str) -> None:
        """The same Home Assistant at a new address (new IP, http <-> https): keeps what we know about it."""
        uuid = self.home_assistant_uuid
        self.set_home_assistant_url(self._still_hidden(url, self.home_assistant_url_raw))
        self.set_home_assistant_uuid(uuid)

    @property
    def remove_seconds(self) -> bool:
        return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.REMOVE_SECONDS)

    @property
    def fix_by_itself(self) -> bool:
        """The service may follow HA to a new address etc. without asking (on unless an expert said no)."""
        return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.FIX_BY_ITSELF) is not False

    @property
    def get_err_not_inform(self) -> bool:
        return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.ERR_NOT_INFORM)


    @property
    def home_assistant_url_raw(self) -> str:
        typed = self._get_setting(setting=_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_SERVER) or ""
        if "@" in typed:
            _addresses_used.add(typed)
        return typed

    @property
    def home_assistant_url(self) -> str:
        return clean_server_url(self.home_assistant_url_raw)

    @property
    def _connection(self) -> tuple:
        return self.home_assistant_url_raw, self.home_assistant_token, self.home_assistant_entity_forecast

    def corrected_elsewhere(self) -> bool:
        """Somebody (the user, the setup, the service) has changed the settings since this object was made.
        Reading them again here isn't enough: sometimes Kodi shows us the new ones, sometimes still the old."""
        return type(self)()._connection != self._began_with

    def _set_setting(self, setting: KodiPluginSetting, value) -> None:
        super()._set_setting(setting, value)
        self._began_with = self._connection         # our own changes aren't somebody else's

    @property
    def request_attempts(self) -> int:
        return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.REQUEST_ATTEMPTS)

    @property
    def home_assistant_entity_forecast(self) -> str:
        return clean_entity_id(
            self._get_setting(setting=_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_WEATHER_FORECAST_ENTITY_ID),
            domain="weather"
        )

    @property
    def home_assistant_entity_sun(self) -> str:
        return clean_entity_id(
            self._get_setting(setting=_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_SUN_ENTITY_ID),
            domain="sun"
        )

    def without_secrets(self, text: str) -> str:
        """No token and no password in the log. Also to be used before cutting a text: what's left of a
        token after the cut is harder to recognise."""
        for token in sorted({self.home_assistant_token, *_tokens_used}, key=len, reverse=True):
            text = hide_tokens(text, token)
        for typed in {self.home_assistant_url_raw, *_addresses_used}:
            text = hide_address(text, typed)
        return text

    @property
    def home_assistant_token(self) -> str:
        token = clean_token(self._get_setting(setting=_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_TOKEN))
        if token:
            _tokens_used.add(token)
        return token

    @staticmethod
    def wait(seconds: float) -> bool:
        """Sleep between retries without holding up Kodi's shutdown. True means Kodi is closing."""
        return xbmc.Monitor().waitForAbort(seconds)

    @property
    def override_location(self) -> str:
        if not self._get_setting(setting=_HomeAssistantWeatherPluginSettings.USE_HOME_ASSISTANT_LOCATION_NAME):
            return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.LOCATION_TITLE)
        else:
            return ""

    # -- writing settings (the setup wizard) -------------------------------------------------------
    DEFAULT_LOCATION_TITLE = "Home Assistant"

    @property
    def location_title(self) -> str:
        return self._get_setting(setting=_HomeAssistantWeatherPluginSettings.LOCATION_TITLE) or ""

    def set_location_title(self, value: str) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.LOCATION_TITLE, value)

    def set_home_assistant_url(self, value: str) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_SERVER, value)

    def set_home_assistant_token(self, value: str) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_TOKEN, value)

    def set_home_assistant_entity_forecast(self, value: str) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.HOME_ASSISTANT_WEATHER_FORECAST_ENTITY_ID, value)

    def set_check_ssl(self, value: bool) -> None:
        self._set_setting(_HomeAssistantWeatherPluginSettings.CHECK_SSL, value)
