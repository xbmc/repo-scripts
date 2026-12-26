import traceback
from typing import Tuple, Union

from lib.homeassistant import (
    HomeAssistantAdapter, RequestError, RequestErrorCode, HomeAssistantForecast, HomeAssistantSunInfo
)
from lib.homeassistant._closing import closing
from lib.kodi import KodiLogLevel
from .util.forecast_converter import ForecastConverter
from ._closing import hang_up_when_kodi_closes
from ._healing import check_settings, heal
from ._kodi_adapter import _KodiHomeAssistantWeatherPluginAdapter, _HomeAssistantWeatherPluginStrings


class KodiHomeAssistantWeatherPlugin:
    # How long the last good forecast may stand in for a fresh one. Kodi refreshes every 30 minutes;
    # past this, showing nothing is more honest than showing old weather.
    LAST_FORECAST_MAX_AGE = 12 * 60 * 60

    def __init__(self):
        self._kodi_adapter = _KodiHomeAssistantWeatherPluginAdapter()
        self._tried_again = False
        self._kodi_adapter.log("Home Assistant Weather started.")

        if self._kodi_adapter.home_assistant_url_raw.strip() and not self._kodi_adapter.home_assistant_url:
            self._kodi_adapter.log("The Home Assistant address in the settings can't be used.", level=KodiLogLevel.ERROR)
            self._notify(_HomeAssistantWeatherPluginStrings.HOMEASSISTANT_BAD_ADDRESS)
        elif not self._kodi_adapter.required_settings_done():
            self._notify(_HomeAssistantWeatherPluginStrings.SETTINGS_REQUIRED)
            self._kodi_adapter.log("Settings for Home Assistant Weather not yet provided. Plugin will not work.")
        else:
            try:
                with hang_up_when_kodi_closes():
                    self.apply_forecast()
            except Exception:
                # Something we didn't foresee. Log everything needed for a bug report, keep the last
                # good weather on screen, and don't let Kodi show its script error dialog.
                self._kodi_adapter.log(
                    message="Unexpected problem while updating the weather, please report it with this log:\n"
                            + traceback.format_exc(),
                    level=KodiLogLevel.ERROR
                )
                self._fall_back_to_last_forecast()
        self._kodi_adapter.log("Home Assistant Weather init finished.")

    def _get_forecast_handling_errors(self) \
            -> Tuple[Union[HomeAssistantForecast, None], Union[HomeAssistantSunInfo, None]]:
        forecast = None
        for second_try in (False, True):
            try:
                forecast = HomeAssistantAdapter.get_forecast(
                    server_url=self._kodi_adapter.home_assistant_url,
                    entity_id=self._kodi_adapter.home_assistant_entity_forecast,
                    token=self._kodi_adapter.home_assistant_token,
                    check_ssl=self._kodi_adapter.get_check_ssl,
                    request_attempts=self._kodi_adapter.request_attempts,
                    wait=self._wait,
                )
                break
            except RequestError as e:
                if closing():
                    return None, None       # cut off by Kodi's exit, that's not a problem worth a word
                reason = (f"{e.error_code} ({e.method} {e.url}): "
                          f"{self._kodi_adapter.without_secrets(e.body or '')[:300]}")
                if not second_try and self._worth_another_try(e):
                    self._tried_again = True
                    self._kodi_adapter.log(f"One more try, it should work now. The first one failed: {reason}",
                                           level=KodiLogLevel.WARNING)
                    continue
                self._kodi_adapter.log(f"Could not retrieve forecast from Home Assistant: {reason}",
                                       level=KodiLogLevel.ERROR)
                message, args = self._message_for_error(e)
                self._notify(message, *args)
                return None, None
        # The sun entity only adds sunrise/sunset and day/night icons - weather without it is still weather
        sun_info = None
        if self._kodi_adapter.home_assistant_entity_sun:
            try:
                sun_info = HomeAssistantAdapter.get_sun_info(
                    server_url=self._kodi_adapter.home_assistant_url,
                    entity_id=self._kodi_adapter.home_assistant_entity_sun,
                    token=self._kodi_adapter.home_assistant_token,
                    check_ssl=self._kodi_adapter.get_check_ssl,
                    request_attempts=1,
                    wait=self._kodi_adapter.wait,
                )
            except RequestError as e:
                if closing():
                    return None, None
                self._kodi_adapter.log(
                    message=f"No sun info ({e.error_code}), continuing without sunrise/sunset.",
                    level=KodiLogLevel.WARNING
                )
        return forecast, sun_info

    def _wait(self, seconds: float) -> bool:
        """Between two attempts. True: no more of them - Kodi closes, or somebody has corrected the settings
        and it's no use to go on with the old ones."""
        while seconds > 0:
            if self._kodi_adapter.wait(min(seconds, 1)) or self._kodi_adapter.corrected_elsewhere():
                return True
            seconds -= 1
        return False

    def _worth_another_try(self, e: RequestError) -> bool:
        """Repairs quietly what can be repaired, e.g. when Home Assistant has a new IP. True: all is well now -
        thanks to that, or because Home Assistant is back. Or somebody else (the user, the service) was faster."""
        corrected = self._kodi_adapter.corrected_elsewhere()
        kodi = self._kodi_adapter = _KodiHomeAssistantWeatherPluginAdapter()    # with the settings as they are now
        if closing() or (e.error_code in (401, 403) and not corrected):
            return False            # looking closer means trying the login again, and HA counts (and bans) those
        if not kodi.fix_by_itself or kodi.setup_open or kodi.settings_dialog_open():
            return corrected and kodi.required_settings_done()      # with a dialog open they're just being changed
        result, fixed = heal(kodi, check_settings(kodi))
        just_busy = e.error_code >= 500 or e.error_code in (408, 429)       # and asked often enough already
        return result.ok and (fixed or corrected or not just_busy)

    def _message_for_error(self, e: RequestError):
        strings = _HomeAssistantWeatherPluginStrings
        if e.error_code == 401:
            return strings.HOMEASSISTANT_UNAUTHORIZED, ()
        if e.error_code == 404 and "/api/states/" in e.url:
            return strings.HOMEASSISTANT_NO_SUCH_ENTITY, (e.url.rsplit("/", 1)[-1],)
        return {
            RequestErrorCode.UNREACHABLE: strings.HOMEASSISTANT_CANT_REACH,
            RequestErrorCode.NOT_HOME_ASSISTANT: strings.HOMEASSISTANT_NOT_HOMEASSISTANT,
            RequestErrorCode.SSL: strings.HOMEASSISTANT_CERTIFICATE,
            RequestErrorCode.BAD_URL: strings.HOMEASSISTANT_BAD_ADDRESS,
            RequestErrorCode.UNEXPECTED_DATA: strings.HOMEASSISTANT_UNREADABLE_DATA,
        }.get(e.error_code, strings.HOMEASSISTANT_UNEXPECTED_RESPONSE), ()

    def apply_forecast(self):
        forecast, sun_info = self._get_forecast_handling_errors()
        if closing():
            return          # it may be only half a forecast, don't keep that one for the next start
        if forecast is None:
            self._kodi_adapter.log(message="No forecasts were found.", level=KodiLogLevel.WARNING)
            self._fall_back_to_last_forecast()
            return
        kodi_forecast = ForecastConverter.translate_ha_forecast_to_kodi_forecast(
            ha_forecast=forecast,
            ha_sun_info=sun_info,
        )
        if self._kodi_adapter.override_location:
            kodi_forecast.General.location = self._kodi_adapter.override_location
        self._kodi_adapter.set_weather_properties(forecast=kodi_forecast, remove_seconds=self._kodi_adapter.remove_seconds)
        self._kodi_adapter.remember_forecast()
        self._kodi_adapter.problem_solved()
        self._kodi_adapter.log(message="Weather updated successfully.",
                               level=KodiLogLevel.WARNING if self._tried_again else KodiLogLevel.INFO)

    def _notify(self, message_id: int, *args) -> None:
        if self._kodi_adapter.service_running:
            # the service takes a look: it fixes what it can quietly, and picks a good moment for the rest
            self._kodi_adapter.record_update_problem()
        elif not self._kodi_adapter.get_err_not_inform:
            self._kodi_adapter.notify_problem(message_id, *args)

    def _fall_back_to_last_forecast(self) -> None:
        if not self._kodi_adapter.restore_last_forecast(max_age_seconds=self.LAST_FORECAST_MAX_AGE):
            self._kodi_adapter.clear_weather_properties()
