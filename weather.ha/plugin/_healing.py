"""The fixes nobody has to be asked about: Home Assistant got a new IP (found again by its uuid), it
switched from http to https (never the other way round), or the weather entity was renamed and there is
only one.

Used by the background service, and by a weather update which failed: that one fixes what it can and tries
again right away, so Kodi gets its weather from the very update it asked for."""
from typing import Callable, Tuple

from lib.homeassistant import Diagnosis, Finding, diagnose, find_by_uuid, loses_encryption, same_place
from lib.kodi import KodiLogLevel

# findings that may mean the address now leads somewhere else: worth looking for our HA by its uuid
_MAYBE_MOVED = (Finding.UNREACHABLE, Finding.NOT_HOME_ASSISTANT, Finding.TOKEN_REJECTED, Finding.CERTIFICATE,
                Finding.NOT_ONBOARDED)


def check_settings(kodi) -> Diagnosis:
    return diagnose(kodi.home_assistant_url_raw, kodi.home_assistant_token, kodi.home_assistant_entity_forecast,
                    check_ssl=kodi.get_check_ssl)


def heal(kodi, result: Diagnosis,
         save: Callable = lambda setter, value: setter(value)) -> Tuple[Diagnosis, bool]:
    """Returns the diagnosis after the fixes, and if anything was changed (only ever our own settings)."""
    fixed = False
    for _ in range(3):
        if kodi.corrected_elsewhere():
            break                                   # what they say counts, not what we found out about the old ones
        if result.url_changed and result.finding != Finding.NOT_ENCRYPTED:
            kodi.log("Fixed: Home Assistant answers at %s now" % result.url, level=KodiLogLevel.WARNING)
            save(kodi.move_home_assistant, result.url)
            result.url_given = result.url           # what the settings say now
            fixed = True
        if result.finding in _MAYBE_MOVED and kodi.home_assistant_uuid:
            found = find_by_uuid(kodi.home_assistant_uuid, check_ssl=kodi.get_check_ssl)
            if (found and found.finding == Finding.OK and not same_place(found.url, result.url)
                    and not loses_encryption(result.url_given, found.url) and not kodi.corrected_elsewhere()):
                kodi.log("Fixed: Home Assistant moved to %s" % found.url, level=KodiLogLevel.WARNING)
                save(kodi.move_home_assistant, found.url)
                fixed = True
                result = check_settings(kodi)
                continue
        suggested = result.suggested_entity
        if result.finding == Finding.ENTITY_MISSING and suggested is not None:
            kodi.log("Fixed: weather %s is gone, using %s (the only one)" % (result.entity_id, suggested.entity_id),
                     level=KodiLogLevel.WARNING)
            save(kodi.set_home_assistant_entity_forecast, suggested.entity_id)
            fixed = True
            result = check_settings(kodi)
            continue
        break
    return result, fixed
