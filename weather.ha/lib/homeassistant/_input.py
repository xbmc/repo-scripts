"""Cleaning up what people type (or paste, or edit over SSH) into the settings.

Everything here is forgiving on purpose: if we can tell what was meant, we use that.
"""
import re
import unicodedata
import urllib.parse

_QUOTES = "\"'`\u201c\u201d\u2018\u2019"
_HOST_PART = re.compile(r"[\w-]{1,63}\Z")       # one part between the dots, 63 is DNS' own limit


# Home Assistant's tokens always start like this; {20,} so that nobody's eyjafjallajokull.local gets hidden
_TOKEN_SHAPED = re.compile(r"eyJ[\w-]{20,}(?:\.[\w-]*)*", re.IGNORECASE)
_ENTITY_ID = re.compile(r"\w+\.\w+\Z")


def _is_host_name(host: str) -> bool:
    return len(host) <= 253 and all(_HOST_PART.match(part) for part in host.rstrip(".").split("."))


def clean_server_url(raw: str) -> str:
    """'192.168.1.10:8123', ' http://ha:8123/lovelace/0 ' -> 'http://192.168.1.10:8123', 'http://ha:8123'.

    Home Assistant can't be served from a sub path, so anything after the host (often copied
    from the browser address bar) is dropped. Returns '' if no host can be found.

    user:password@ is dropped, and what can't be a host name (a token pasted into the wrong field) isn't
    taken for one. For the log that's not enough, see hide_address.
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
    if ":" not in host and not _is_host_name(host):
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
    return entity_id if _ENTITY_ID.match(entity_id) else ""     # e.g. a token in the wrong field


def hide_address(text: str, typed: str) -> str:
    """For everything that gets logged. An address with an @ in it may be a login, and those can't be told
    apart reliably: john.doe:12#34@ha.local reads like the host john.doe with the port 12, which is the
    beginning of the password. So whatever we took for host and port of such an address becomes ***."""
    if "@" not in (typed or ""):
        return text
    parts = urllib.parse.urlsplit(clean_server_url(typed))
    host = (parts.hostname or "").rstrip(".")
    for piece in filter(None, (host, unicodedata.normalize("NFKC", host), parts.port)):
        text = re.sub(r"(?<![\w-])%s(?![\w-])" % re.escape(str(piece)), "***", text, flags=re.IGNORECASE)
    return re.sub(r"[\w.-]*xn--[\w.-]+", "***", text)      # how names with other letters look in error texts


def hide_tokens(text: str, token: str = "") -> str:
    """For everything that gets logged: the given token, and whatever looks like one (also only the
    beginning of it, or one that isn't in the settings) becomes ***."""
    text = str(text)
    if len(token) >= 8:
        text = text.replace(token, "***")
    return _TOKEN_SHAPED.sub("***", text)
