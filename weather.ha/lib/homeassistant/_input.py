"""Cleaning up what people type (or paste, or edit over SSH) into the settings.

Everything here is forgiving on purpose: if we can tell what was meant, we use that.
"""
import re
import urllib.parse

_QUOTES = "\"'`\u201c\u201d\u2018\u2019"


def clean_server_url(raw: str) -> str:
    """'192.168.1.10:8123', ' http://ha:8123/lovelace/0 ' -> 'http://192.168.1.10:8123', 'http://ha:8123'.

    Home Assistant can't be served from a sub path, so anything after the host (often copied
    from the browser address bar) is dropped. Returns '' if no host can be found.
    """
    url = (raw or "").strip().strip(_QUOTES).strip()
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url.lstrip("/")
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        port = parts.port           # raises ValueError for a port that isn't a number
    except ValueError:
        return ""
    if not host:
        return ""
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        scheme = "http"
    if ":" in host:                 # IPv6 literal
        host = "[%s]" % host
    return "%s://%s%s" % (scheme, host, ":%d" % port if port else "")


def clean_token(raw: str) -> str:
    """Tokens never contain whitespace, so any space/newline in there came from copy-paste."""
    token = re.sub(r"^\s*(authorization\s*:\s*)?bearer\s+", "", raw or "", flags=re.IGNORECASE)
    return re.sub(r"\s+", "", token).strip(_QUOTES)


def clean_entity_id(raw: str, domain: str) -> str:
    """' Weather.Forecast_Home ' -> 'weather.forecast_home'; 'forecast_home' -> 'weather.forecast_home'."""
    entity_id = re.sub(r"\s+", "", raw or "").strip(_QUOTES).lower()
    if not entity_id:
        return ""
    if "." not in entity_id:
        entity_id = "%s.%s" % (domain, entity_id)
    return entity_id
