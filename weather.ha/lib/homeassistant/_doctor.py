"""Finds out, step by step, what (if anything) stands between Kodi and the weather.

Always ends with exactly ONE answer, so the user is told one thing to fix - never a wall of text.
Used by the "test connection" button, the setup wizard and the self-repair logic.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import requests

from ._errors import RequestErrorCode, code_for_exception
from . import _http
from ._forecast import HomeAssistantWeatherCondition
from ._input import clean_entity_id, clean_server_url, clean_token

FORECAST_DAILY = 1
FORECAST_HOURLY = 2
_TIMEOUT = (5, 15)


class Finding:
    """The one answer. In order of the checks."""
    BAD_URL = "bad_url"                         # the address can't be used at all
    UNREACHABLE = "unreachable"                 # nobody answers there
    CERTIFICATE = "certificate"                 # https certificate can't be verified
    NOT_HOME_ASSISTANT = "not_home_assistant"   # something answers, but it isn't HA
    NOT_ENCRYPTED = "not_encrypted"             # the settings say https, but HA answers only with http
    NOT_ONBOARDED = "not_onboarded"             # HA is there, but was never set up
    NO_TOKEN = "no_token"                       # HA found, we just aren't logged in yet
    TOKEN_REJECTED = "token_rejected"           # HA says no to our token
    NO_WEATHER_ENTITIES = "no_weather"          # HA has no weather integration at all
    ENTITY_MISSING = "entity_missing"           # our entity isn't there (renamed, removed, typo)
    ENTITY_UNAVAILABLE = "entity_unavailable"   # there, but the integration is down right now
    UNKNOWN = "unknown"                         # something we didn't foresee - details in the log
    OK = "ok"


@dataclass
class WeatherEntity:
    entity_id: str
    name: str
    state: Optional[str]
    hourly: bool
    daily: bool

    @property
    def available(self) -> bool:
        return HomeAssistantWeatherCondition.parse(self.state) is not None


@dataclass
class Diagnosis:
    finding: str
    detail: str = ""                    # for the log only, never shown as the main message
    url: str = ""                       # the address that was checked (http/https corrected if needed)
    url_given: str = ""                 # what the settings said, cleaned
    still_starting: bool = False        # HA is up, but not everything in it yet
    entity_id: str = ""                 # cleaned entity id that was checked
    ha_version: str = ""
    location_name: str = ""
    weather_entities: List[WeatherEntity] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.finding == Finding.OK

    @property
    def url_changed(self) -> bool:
        """True when the address only works with the other scheme - worth saving to the settings, except
        when it's NOT_ENCRYPTED: that's for the user to decide."""
        return bool(self.url and self.url_given and self.url != self.url_given)

    @property
    def suggested_entity(self) -> Optional[WeatherEntity]:
        """The entity to use without asking: the only one there is, or the only one that works."""
        if self.still_starting:
            return None             # the right one may just not be there yet
        if len(self.weather_entities) == 1:
            return self.weather_entities[0]
        working = [e for e in self.weather_entities if e.available]
        return working[0] if len(working) == 1 else None


class _Stop(Exception):
    def __init__(self, finding: str, detail: str = ""):
        super().__init__(detail)
        self.finding, self.detail = finding, detail


def _finding_for_code(code: int) -> str:
    return {
        RequestErrorCode.SSL: Finding.CERTIFICATE,
        RequestErrorCode.BAD_URL: Finding.BAD_URL,
    }.get(code, Finding.UNREACHABLE)


def _get(url: str, token: Optional[str], check_ssl: bool) -> requests.Response:
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        return _http.get(url, check_ssl, headers=headers, timeout=_TIMEOUT)
    except requests.exceptions.RequestException as e:
        raise _Stop(_finding_for_code(code_for_exception(e)), str(e))
    except ValueError as e:
        raise _Stop(Finding.BAD_URL, str(e))


def _json(response: requests.Response):
    try:
        return response.json()
    except ValueError:
        return None


def _probe_once(url: str, check_ssl: bool):
    """(finding, scheme_mixup): scheme_mixup means "try the other scheme" - plain http spoken to an
    https port (connection opens, then gets dropped) or https spoken to a plain http port (SSL error)."""
    try:
        r = _http.get(url + "/auth/providers", check_ssl, timeout=_TIMEOUT)
    except requests.exceptions.SSLError:
        return Finding.CERTIFICATE, url.startswith("https://")
    except requests.exceptions.ConnectionError as e:
        established = not isinstance(e, requests.exceptions.ConnectTimeout) and "NewConnectionError" not in repr(e)
        return Finding.UNREACHABLE, url.startswith("http://") and established
    except requests.exceptions.RequestException as e:
        return _finding_for_code(code_for_exception(e)), False
    except ValueError:
        return Finding.BAD_URL, False
    data = _json(r)
    if r.status_code == 400 and isinstance(data, dict) and data.get("code") == "onboarding_required":
        return Finding.NOT_ONBOARDED, False
    if r.ok and (isinstance(data, list) or (isinstance(data, dict) and "providers" in data)):
        return Finding.OK, False    # a list is what HA versions before 2023 sent
    return Finding.NOT_HOME_ASSISTANT, False


def probe(url: str, check_ssl: bool = True) -> Tuple[str, str]:
    """Is it Home Assistant? Returns (finding, url) - the url may come back with the other scheme
    when HA turned out to speak https where http was typed (or the other way round)."""
    finding, mixup = _probe_once(url, check_ssl)
    if not mixup:
        return finding, url
    scheme, rest = url.split("://", 1)
    other = ("https" if scheme == "http" else "http") + "://" + rest
    other_finding, _ = _probe_once(other, check_ssl)
    if other_finding in (Finding.OK, Finding.NOT_ONBOARDED):
        return other_finding, other
    if scheme == "http" and other_finding == Finding.CERTIFICATE and _http.certificate_fingerprint(other):
        return other_finding, other     # it has a certificate, so it's not just HA restarting in this moment
    return finding, url


def loses_encryption(old_url: str, new_url: str) -> bool:
    """Whoever breaks https on purpose would get the token in plain text, so this step always needs a yes."""
    return old_url.startswith("https://") and new_url.startswith("http://")


def is_home_assistant(url: str, check_ssl: bool = True) -> str:
    """Just the finding of probe(): OK, NOT_ONBOARDED, NOT_HOME_ASSISTANT, UNREACHABLE, CERTIFICATE, BAD_URL."""
    return probe(url, check_ssl)[0]


def list_weather_entities(url: str, token: str, check_ssl: bool = True) -> List[WeatherEntity]:
    r = _get(url + "/api/states", token, check_ssl)
    if r.status_code in (401, 403):
        raise _Stop(Finding.TOKEN_REJECTED, "HTTP %d on /api/states" % r.status_code)
    states = _json(r)
    if not r.ok or not isinstance(states, list):
        raise _Stop(Finding.NOT_HOME_ASSISTANT, "HTTP %d on /api/states" % r.status_code)
    entities = []
    for state in states:
        entity_id = state.get("entity_id") if isinstance(state, dict) else None
        if not isinstance(entity_id, str) or not entity_id.startswith("weather."):
            continue
        attributes = state.get("attributes") if isinstance(state.get("attributes"), dict) else {}
        try:
            features = int(attributes.get("supported_features") or 0)
        except (TypeError, ValueError):
            features = 0
        name = attributes.get("friendly_name")
        entities.append(WeatherEntity(
            entity_id=entity_id,
            name=name if isinstance(name, str) and name.strip() else entity_id,
            state=state.get("state") if isinstance(state.get("state"), str) else None,
            hourly=bool(features & FORECAST_HOURLY),
            daily=bool(features & FORECAST_DAILY),
        ))
    return sorted(entities, key=lambda e: (not e.available, e.name.lower()))


def diagnose(raw_url: str, raw_token: str, raw_entity_id: str, check_ssl: bool = True) -> Diagnosis:
    """Runs the checks in order and stops at the first problem. Never raises."""
    url = clean_server_url(raw_url)
    token = clean_token(raw_token)
    entity_id = clean_entity_id(raw_entity_id, domain="weather")
    result = Diagnosis(finding=Finding.OK, url=url, url_given=url, entity_id=entity_id)
    try:
        if not url:
            raise _Stop(Finding.BAD_URL, "the address is empty or can't be used")   # never what was typed
        found, url = probe(url, check_ssl)
        result.url = url
        if loses_encryption(result.url_given, url):
            raise _Stop(Finding.NOT_ENCRYPTED, url)     # so the token isn't sent there
        if found != Finding.OK:
            raise _Stop(found, url)
        if not token:
            raise _Stop(Finding.NO_TOKEN)

        r = _get(url + "/api/config", token, check_ssl)
        if r.status_code in (401, 403):
            raise _Stop(Finding.TOKEN_REJECTED, "HTTP %d on /api/config" % r.status_code)
        config = _json(r)
        if isinstance(config, dict):
            result.ha_version = str(config.get("version") or "")
            result.location_name = str(config.get("location_name") or "")
            result.still_starting = config.get("state") not in (None, "RUNNING")

        result.weather_entities = list_weather_entities(url, token, check_ssl)
        if not result.weather_entities:
            raise _Stop(Finding.NO_WEATHER_ENTITIES)
        entity = next((e for e in result.weather_entities if e.entity_id == entity_id), None)
        if entity is None:
            raise _Stop(Finding.ENTITY_MISSING, "no %r" % entity_id)
        if not entity.available:
            raise _Stop(Finding.ENTITY_UNAVAILABLE, "%s is %r" % (entity_id, entity.state))
    except _Stop as stop:
        result.finding, result.detail = stop.finding, stop.detail
    except Exception as e:      # a doctor that crashes is worse than no doctor
        # not repr(): for some exceptions it has the whole text they stumbled over, e.g. the token
        result.finding, result.detail = Finding.UNKNOWN, "unexpected %s: %s" % (type(e).__name__, e)
    return result
