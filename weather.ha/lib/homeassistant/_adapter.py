import math
import time
import urllib.parse
from typing import Callable, Dict, Union

import requests, urllib3
from requests import RequestException

from ._errors import RequestError, RequestErrorCode
from . import _http
from ._forecast import (
    HomeAssistantForecast, HomeAssistantCurrentForecast, HomeAssistantHourlyForecast, HomeAssistantDailyForecast
)
from ._sun import HomeAssistantSunInfo, HomeAssistantSunState

# If the user selects not to check for SSL certificate, this doesn't mean we have to flood the log with the mentions of that being bad. User has a choice.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

class HomeAssistantAdapter:
    TIMEOUT = (5, 15)   # seconds: connect, read

    @staticmethod
    def __make_headers_from_token(token: str) -> Dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # Only these can get better on their own. A 401 or 404 won't, and every retried 401 is one more
    # "invalid authentication" warning in HA's log (or a step closer to an IP ban if that's enabled).
    _RETRYABLE_STATUS = (408, 429, 500, 502, 503, 504)

    @staticmethod
    def _default_wait(seconds: float) -> bool:
        """Sleeps; returns True if we should give up (the Kodi side passes an abort-aware version)."""
        time.sleep(seconds)
        return False

    @staticmethod
    def __api_url(server_url: str, path: str) -> str:
        # Home Assistant can't live under a sub path, so only scheme://host:port of the setting counts.
        parts = urllib.parse.urlsplit(server_url)
        return "%s://%s%s" % (parts.scheme, parts.netloc, path)

    @staticmethod
    def __request(url: str, token: str, post: bool = False,
                  data: Union[Dict[str, str], None] = None, check_ssl = True, request_attempts = 5,
                  wait: Callable[[float], bool] = None) -> requests.Response:
        method = "POST" if post else "GET"
        wait = wait or HomeAssistantAdapter._default_wait
        try:
            request_attempts = max(1, int(request_attempts))
        except (TypeError, ValueError):
            request_attempts = 5
        headers = HomeAssistantAdapter.__make_headers_from_token(token=token)
        err_code_received = RequestErrorCode.UNREACHABLE
        err_msg = "No response"
        for attempt in range(request_attempts):
            # 1, 2, 4, 8, 8... seconds between attempts - gives the network time to come up after boot
            if attempt and wait(min(2 ** (attempt - 1), 8)):
                break
            try:
                # verify= is simply ignored by requests for plain http, so one code path is enough
                if post:
                    r = _http.post(url, check_ssl, headers=headers, json=data, params={"return_response": True},
                                   timeout=HomeAssistantAdapter.TIMEOUT)
                else:
                    r = _http.get(url, check_ssl, headers=headers, params=data, timeout=HomeAssistantAdapter.TIMEOUT)
            except requests.exceptions.SSLError as e:
                err_code_received, err_msg = RequestErrorCode.SSL, str(e)
                break   # a certificate won't fix itself in a few seconds
            except (requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema,
                    requests.exceptions.InvalidURL, ValueError) as e:
                err_code_received, err_msg = RequestErrorCode.BAD_URL, str(e)
                break
            except RequestException as e:
                err_code_received, err_msg = RequestErrorCode.UNREACHABLE, str(e)
                continue
            if r.ok:
                return r
            err_code_received, err_msg = r.status_code, r.text
            if r.status_code not in HomeAssistantAdapter._RETRYABLE_STATUS:
                break
        raise RequestError(error_code=err_code_received, url=url, method=method, body=err_msg)

    @staticmethod
    def __json(response: requests.Response) -> dict:
        """Home Assistant always answers its API with a JSON object; anything else means we're
        talking to something else (wrong port, a reverse proxy's login page, a router page...)."""
        try:
            data = response.json()
        except ValueError:
            raise RequestError(error_code=RequestErrorCode.NOT_HOME_ASSISTANT, url=response.url,
                               method=response.request.method if response.request else "GET",
                               body=response.text[:500])
        if not isinstance(data, dict):
            raise RequestError(error_code=RequestErrorCode.NOT_HOME_ASSISTANT, url=response.url,
                               method=response.request.method if response.request else "GET",
                               body=response.text[:500])
        return data

    @staticmethod
    def filter_attributes(attributes_received,forecast_type='current'):
        output_attributes = {}
        allowed_keys = [
            'temperature',
            'dew_point',
            'temperature_unit',
            'humidity',
            'uv_index',
            'pressure',
            'pressure_unit',
            'wind_bearing',
            'wind_speed',
            'wind_speed_unit',
            'precipitation_unit',
            'supported_features',
            'visibility_unit',
            'attribution',
            'friendly_name',
            'cloud_coverage'
        ]
        if forecast_type == 'hourly':
            allowed_keys = [
                'temperature',
                'humidity',
                'uv_index',
                'wind_bearing',
                'wind_speed',
                'cloud_coverage',
                'condition',
                'datetime',
                'precipitation',
            ]
        elif forecast_type == 'daily':
            allowed_keys = [
                'temperature',
                'humidity',
                'uv_index',
                'wind_bearing',
                'wind_speed',
                'condition',
                'datetime',
                'precipitation',
                'templow',
            ]
        if not isinstance(attributes_received, dict):
            attributes_received = {}
        for key in attributes_received:
            if key in allowed_keys:
                output_attributes[key] = HomeAssistantAdapter.__clean_value(key, attributes_received[key])
        for key in allowed_keys:
            if not key in output_attributes:
                output_attributes[key] = None
        return output_attributes

    _NUMERIC_KEYS = (
        'temperature', 'dew_point', 'humidity', 'uv_index', 'pressure', 'wind_speed', 'cloud_coverage',
        'precipitation', 'templow',
    )
    _TEXT_KEYS = (
        'temperature_unit', 'pressure_unit', 'wind_speed_unit', 'precipitation_unit', 'visibility_unit',
        'attribution', 'friendly_name', 'condition', 'datetime',
    )

    @staticmethod
    def __number(value) -> Union[float, None]:
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def __clean_value(key: str, value):
        """Some integrations send numbers as strings, NaN, or other surprises - make it predictable."""
        if key in HomeAssistantAdapter._NUMERIC_KEYS:
            return HomeAssistantAdapter.__number(value)
        if key == 'wind_bearing':
            # a number of degrees, or a compass point like 'NNE' (both are handled later)
            number = HomeAssistantAdapter.__number(value)
            if number is not None:
                return number
            return value.strip() if isinstance(value, str) and value.strip() else None
        if key == 'supported_features':
            number = HomeAssistantAdapter.__number(value)
            return int(number) if number is not None else 0
        if key in HomeAssistantAdapter._TEXT_KEYS:
            return value if isinstance(value, str) else None
        return value

    @staticmethod
    def __forecast_items(response_json: dict, entity_id: str) -> list:
        service_response = response_json.get("service_response")
        if not isinstance(service_response, dict):
            return []
        entry = service_response.get(entity_id)
        if entry is None and len(service_response) == 1:
            entry = next(iter(service_response.values()))   # asked for one entity, got one back
        forecast = entry.get("forecast") if isinstance(entry, dict) else None
        return [item for item in forecast if isinstance(item, dict)] if isinstance(forecast, list) else []

    @staticmethod
    def get_forecast(server_url: str, entity_id: str, token: str, check_ssl: bool, request_attempts: int,
                     wait: Callable[[float], bool] = None) -> HomeAssistantForecast:
        # Based on Home Assistant's WeatherEntityFeature IntFlag
        FORECAST_DAILY = 1
        FORECAST_HOURLY = 2

        current_url = HomeAssistantAdapter.__api_url(server_url, f"/api/states/{entity_id}")
        forecast_url = HomeAssistantAdapter.__api_url(server_url, "/api/services/weather/get_forecasts")

        current = HomeAssistantAdapter.__request(url=current_url, token=token, check_ssl=check_ssl, request_attempts=request_attempts, wait=wait)
        current_json = HomeAssistantAdapter.__json(current)
        if "attributes" not in current_json and "state" not in current_json:
            raise RequestError(error_code=RequestErrorCode.UNEXPECTED_DATA, url=current_url, method="GET",
                               body=str(current_json)[:500])
        current_forecast_attributes = HomeAssistantAdapter.filter_attributes(current_json.get("attributes"), 'current')
        current_forecast_attributes['condition'] = current_json.get('state')
        supported_features = current_forecast_attributes.get("supported_features") or 0

        def forecasts(kind: str):
            # a missing hourly or daily forecast is not worth failing the whole update for
            try:
                response = HomeAssistantAdapter.__request(
                    url=forecast_url, token=token, post=True, data={"entity_id": entity_id, "type": kind},
                    check_ssl=check_ssl, request_attempts=request_attempts, wait=wait
                )
                items = HomeAssistantAdapter.__forecast_items(HomeAssistantAdapter.__json(response), entity_id)
            except RequestError:
                return []
            return [HomeAssistantAdapter.filter_attributes(item, kind) for item in items]

        hourly_forecast_attributes = forecasts('hourly') if supported_features & FORECAST_HOURLY else []
        daily_forecast_attributes = forecasts('daily') if supported_features & FORECAST_DAILY else []

        return HomeAssistantForecast(
            current=HomeAssistantCurrentForecast(**current_forecast_attributes),
            hourly=[
                HomeAssistantHourlyForecast(**hourly_forecast)
                for hourly_forecast in hourly_forecast_attributes
            ],
            daily=[
                HomeAssistantDailyForecast(**daily_forecast)
                for daily_forecast in daily_forecast_attributes
            ],
        )

    @staticmethod
    def get_sun_info(server_url: str, entity_id: str, token: str, check_ssl: bool, request_attempts: int,
                     wait: Callable[[float], bool] = None) -> HomeAssistantSunInfo:
        sun_url = HomeAssistantAdapter.__api_url(server_url, f"/api/states/{entity_id}")
        sun = HomeAssistantAdapter.__request(url=sun_url, token=token, check_ssl=check_ssl, request_attempts=request_attempts, wait=wait)
        sun_data = HomeAssistantAdapter.__json(sun)
        return HomeAssistantSunInfo.from_state(sun_data.get("state"), sun_data.get("attributes"))
