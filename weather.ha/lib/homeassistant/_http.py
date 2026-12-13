"""Every HTTP request to Home Assistant goes through here, so certificates are handled the same way
everywhere. `check_ssl` is one of:

  True               check the certificate normally (public CA, e.g. Let's Encrypt / Nabu Casa)
  False              don't check at all (expert setting, kept for those who want it)
  "<sha256 hex>"     "trust exactly this certificate" - for HA with its own certificate (self-signed
                     or a home CA). Anything else at that address is refused, so it's still safe.
"""
import hashlib
import re
import socket
import ssl
import urllib.parse
import warnings
from typing import Dict, Optional, Union

import requests
from requests.adapters import HTTPAdapter

CheckSsl = Union[bool, str]
_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")


def is_pinned(check_ssl: CheckSsl) -> bool:
    return isinstance(check_ssl, str) and bool(_FINGERPRINT.match(check_ssl))


class _PinnedAdapter(HTTPAdapter):
    def __init__(self, fingerprint: str):
        self.fingerprint = fingerprint
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs["assert_fingerprint"] = self.fingerprint     # urllib3 compares the server's certificate
        return super().init_poolmanager(*args, **kwargs)


_sessions: Dict[str, requests.Session] = {}


def _pinned_session(fingerprint: str) -> requests.Session:
    session = _sessions.get(fingerprint)
    if session is None:
        session = requests.Session()
        session.trust_env = False       # an environment CA bundle must not override the pin
        session.mount("https://", _PinnedAdapter(fingerprint))
        _sessions[fingerprint] = session
    return session


def request(method: str, url: str, check_ssl: CheckSsl, **kwargs) -> requests.Response:
    if is_pinned(check_ssl):
        with warnings.catch_warnings():
            # urllib3 warns about "unverified" requests - but the fingerprint IS the verification
            warnings.simplefilter("ignore")
            return _pinned_session(check_ssl).request(method, url, verify=False, **kwargs)
    return requests.request(method, url, verify=bool(check_ssl), **kwargs)


def get(url: str, check_ssl: CheckSsl, **kwargs) -> requests.Response:
    return request("GET", url, check_ssl, **kwargs)


def post(url: str, check_ssl: CheckSsl, **kwargs) -> requests.Response:
    return request("POST", url, check_ssl, **kwargs)


def certificate_fingerprint(url: str, timeout: float = 10) -> Optional[str]:
    """SHA-256 of the certificate the server at an https:// address shows, None if there is none."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return None
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE         # we only want to LOOK at it here
    try:
        with socket.create_connection((parts.hostname, parts.port or 443), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=parts.hostname) as tls:
                der = tls.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError, ValueError):
        return None
    return hashlib.sha256(der).hexdigest() if der else None


def readable_fingerprint(fingerprint: str, groups: int = 8) -> str:
    """'3E:D6:F0:BE:CC:1C:04:77 ...' - enough for an expert to compare with what HA shows."""
    pairs = [fingerprint[i:i + 2].upper() for i in range(0, len(fingerprint), 2)]
    return ":".join(pairs[:groups]) + (" …" if len(pairs) > groups else "")
