"""Logging in to Home Assistant from a phone, so nobody ever has to type or paste a token.

How it goes:
  1. Kodi starts a tiny one-time web server and shows its address as a QR code.
  2. The phone opens it and is sent on to Home Assistant's own, normal login page.
  3. After logging in, HA sends the phone back to Kodi with a one-time code.
  4. Kodi trades the code for a short session, asks HA for a long-lived token for itself,
     and ends the short session again. The phone gets a "done" page.

Only HA's built-in login (OAuth2 / IndieAuth) is used - nothing has to be installed in HA.
The long-lived token only ever travels between Kodi and HA, never to the phone.
"""
import base64
import hashlib
import html
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, Optional, Tuple

import requests

from . import _closing, _http
from ._websocket import MiniWebSocket, WebSocketError

_TIMEOUT = (5, 20)


class LoginError:
    PORT = "port"                       # couldn't open the little web server on Kodi
    TIMEOUT = "timeout"                 # nobody finished logging in in time
    CANCELLED = "cancelled"             # Kodi side gave up (dialog closed, Kodi shutting down)
    REJECTED = "rejected"               # HA refused the one-time code
    UNREACHABLE = "unreachable"         # Kodi couldn't talk to HA to finish the login
    TOKEN_CREATION = "token_creation"   # logged in, but HA didn't give us a long-lived token


@dataclass
class LoginOutcome:
    token: Optional[str] = None         # the long-lived token, when it worked
    error: Optional[str] = None         # a LoginError value otherwise
    detail: str = ""                    # for the log; never contains secrets
    token_name: str = ""                # how the token is called in HA's profile page

    @property
    def ok(self) -> bool:
        return self.token is not None


DEFAULT_TEXTS = {
    "page_title": "Kodi weather",
    "done": "Done! Kodi is now connected to Home Assistant. You can put your phone away.",
    "failed": "That didn't work. Please try again from Kodi.",
    "stale": "This link is old. Please scan the code that Kodi shows right now.",
    "continue": "Continue to Home Assistant",
}


def local_ip_towards(host: str) -> Optional[str]:
    """The address of this machine on the network that leads to `host` (usually the home LAN).
    Nothing is sent - connecting a UDP socket only picks the route."""
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect((host, 9))
                return s.getsockname()[0]
        except OSError:
            continue
    return None


TOKEN_NAME_PREFIX = "Kodi weather · "
_TOKEN_NAME = re.compile(
    r"^Kodi weather · (?P<device>.*?)(?: · #(?P<tag>[0-9a-f]{4,16}))? · "
    r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?: \(\d+\))?$")


def unique_token_name(device: str, tag: str = "", now: Optional[datetime] = None) -> str:
    """'Kodi weather · <device> · #<installation tag> · <date>'. The tag tells this Kodi's logins from
    other Kodis' (device names are often all 'LibreELEC'); the time is in because HA refuses two
    long-lived tokens with the same name for one user."""
    now = now or datetime.now()
    device = " ".join((device or "").replace("·", " ").split())[:40] or "Kodi"
    middle = "%s · #%s" % (device, tag) if tag else device
    return "%s%s · %s" % (TOKEN_NAME_PREFIX, middle, now.strftime("%Y-%m-%d %H:%M"))


def parse_token_name(name) -> Optional[Tuple[str, str]]:
    """(device, tag) for names this add-on made (tag '' from older versions), None for anything else."""
    match = _TOKEN_NAME.match(name) if isinstance(name, str) else None
    return (match.group("device"), match.group("tag") or "") if match else None


def ca_bundle() -> str:
    """The CA file requests itself would use, so the websocket trusts exactly the same certificates."""
    return os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE") or requests.certs.where()


def _pkce_pair():
    verifier = secrets.token_urlsafe(48)        # 64 chars of [A-Za-z0-9_-], within RFC 7636 limits
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):      # the phone (or a closing Kodi) hung up, that's fine
            super().handle_error(request, client_address)


class PhoneLogin:
    """start() -> address for the QR code; wait() -> LoginOutcome. One login per object."""

    def __init__(self, ha_url: str, local_ip: str, token_name: str, check_ssl: bool = True,
                 port: int = 0, lifespan_days: int = 3650, texts: Optional[Dict[str, str]] = None):
        self.ha_url = ha_url.rstrip("/")
        self.local_ip = local_ip
        self.token_name = token_name
        self.check_ssl = check_ssl
        self.port = port
        self.lifespan_days = lifespan_days
        self.texts = dict(DEFAULT_TEXTS, **(texts or {}))
        self.state = secrets.token_urlsafe(24)
        self._verifier, self._challenge = _pkce_pair()
        self._outcome: Optional[LoginOutcome] = None
        self._finished = threading.Event()
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self._bound_port = port

    # -- addresses -----------------------------------------------------------------------------
    @property
    def phone_url(self) -> str:
        host = "[%s]" % self.local_ip if ":" in self.local_ip else self.local_ip
        return "http://%s:%d/" % (host, self._bound_port)

    @property
    def authorize_url(self) -> str:
        query = urllib.parse.urlencode({
            "response_type": "code",
            "client_id": self.phone_url,
            "redirect_uri": self.phone_url + "done",       # same host:port as client_id - HA's rule
            "state": self.state,
            # PKCE: HA 2026.10+ checks it; older versions ignore both halves, so it's safe everywhere
            "code_challenge": self._challenge,
            "code_challenge_method": "S256",
        })
        return "%s/auth/authorize?%s" % (self.ha_url, query)

    # -- life cycle ------------------------------------------------------------------------------
    def start(self) -> str:
        session = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5     # browsers open spare connections and say nothing; the script can't end before those

            def setup(self):
                super().setup()
                _closing.watch(self.connection)

            def log_message(self, *args):
                pass    # never write codes or states into Kodi's log

            def _page(self, status: int, text: str, link: Optional[str] = None):
                body = (
                    "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "<title>%s</title><style>body{font-family:sans-serif;max-width:32em;margin:3em auto;"
                    "padding:0 1em;font-size:1.2em;line-height:1.5;text-align:center}"
                    "a{display:inline-block;margin-top:1em;padding:.7em 1.2em;border-radius:.5em;"
                    "background:#18bcf2;color:#fff;text-decoration:none}</style></head><body><p>%s</p>%s</body></html>"
                ) % (html.escape(session.texts["page_title"]), html.escape(text),
                     "<a href='%s'>%s</a>" % (html.escape(link, quote=True), html.escape(session.texts["continue"]))
                     if link else "")
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                try:
                    parts = urllib.parse.urlsplit(self.path)
                except ValueError:                      # somebody's network scanner
                    return self._page(400, session.texts["stale"])
                query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
                if parts.path == "/":
                    if session._outcome is not None:
                        return self._page(200, session.texts["done" if session._outcome.ok else "failed"])
                    self.send_response(302)
                    self.send_header("Location", session.authorize_url)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return None
                if parts.path == "/done":
                    if not secrets.compare_digest(query.get("state", "").encode(), session.state.encode()):
                        return self._page(400, session.texts["stale"])
                    outcome = session._complete(query.get("code", ""))
                    return self._page(200 if outcome.ok else 502, session.texts["done" if outcome.ok else "failed"])
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None

        try:
            self._server = _Server(("", self.port), Handler)
        except OSError as e:
            self._finish(LoginOutcome(error=LoginError.PORT, detail=str(e)))
            raise
        self._bound_port = self._server.server_port
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.phone_url

    def wait(self, should_stop: Optional[Callable[[], bool]] = None, timeout: float = 600,
             poll: float = 0.25) -> LoginOutcome:
        """Blocks until the login finished, timed out, or should_stop() says to give up."""
        deadline = time.monotonic() + timeout
        try:
            while not self._finished.wait(poll):
                if should_stop is not None and should_stop():
                    self._finish(LoginOutcome(error=LoginError.CANCELLED))
                elif time.monotonic() > deadline:
                    self._finish(LoginOutcome(error=LoginError.TIMEOUT))
            return self._outcome
        finally:
            self.close()

    def close(self) -> None:
        # Synchronous, so no thread is left behind when the script ends (Kodi waits for those).
        # Safe from request handler threads too: serve_forever runs in its own thread.
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
            self._thread.join(2)        # shutdown() returns a moment before the thread really ends

    def _finish(self, outcome: LoginOutcome) -> LoginOutcome:
        with self._lock:
            if self._outcome is None:
                self._outcome = outcome
                self._finished.set()
            return self._outcome

    # -- the actual login, run when the phone comes back with the code --------------------------
    def _complete(self, code: str) -> LoginOutcome:
        with self._lock:
            if self._outcome is not None:       # phone reloaded the page: just show the result again
                return self._outcome
            try:
                outcome = self._exchange(code)
            except Exception as e:              # or Kodi would wait for hours for a login that's over
                outcome = LoginOutcome(error=LoginError.UNREACHABLE, detail="unexpected %s" % type(e).__name__)
            self._outcome = outcome
            self._finished.set()
            return outcome

    def _exchange(self, code: str) -> LoginOutcome:
        try:
            r = _http.post(self.ha_url + "/auth/token", self.check_ssl, data={
                "grant_type": "authorization_code", "code": code,
                "client_id": self.phone_url, "code_verifier": self._verifier,
            }, timeout=_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return LoginOutcome(error=LoginError.UNREACHABLE, detail="token endpoint: %s" % e)
        if r.status_code in (400, 401, 403):
            return LoginOutcome(error=LoginError.REJECTED, detail="token endpoint HTTP %d" % r.status_code)
        try:
            tokens = r.json()
            access, refresh = tokens["access_token"], tokens.get("refresh_token")
        except (ValueError, KeyError, TypeError):
            return LoginOutcome(error=LoginError.REJECTED, detail="token endpoint HTTP %d, no token" % r.status_code)
        try:
            return self._long_lived_token(access)
        finally:
            self._revoke(refresh)               # the short session isn't needed any more, whatever happened

    def _long_lived_token(self, access_token: str) -> LoginOutcome:
        ws_url = "ws" + self.ha_url[len("http"):] + "/api/websocket"
        try:
            with MiniWebSocket(ws_url, check_ssl=self.check_ssl, cafile=ca_bundle() if self.check_ssl is True else None) as ws:
                hello = ws.recv_json()
                if not isinstance(hello, dict) or hello.get("type") != "auth_required":
                    return LoginOutcome(error=LoginError.TOKEN_CREATION, detail="unexpected greeting")
                ws.send_json({"type": "auth", "access_token": access_token})
                answer = ws.recv_json()
                if not isinstance(answer, dict) or answer.get("type") != "auth_ok":
                    return LoginOutcome(error=LoginError.TOKEN_CREATION, detail="websocket auth refused")
                name, last_error = self.token_name, ""
                for attempt in range(1, 4):
                    ws.send_json({"id": attempt, "type": "auth/long_lived_access_token",
                                  "client_name": name, "lifespan": self.lifespan_days})
                    result = ws.recv_json()
                    while isinstance(result, dict) and result.get("id") != attempt:
                        result = ws.recv_json()     # skip anything that isn't our answer
                    if isinstance(result, dict) and result.get("success") and isinstance(result.get("result"), str):
                        return self._verified(result["result"], name)
                    error = result.get("error") if isinstance(result, dict) else None
                    last_error = str(error.get("message") if isinstance(error, dict) else error)[:200]
                    name = "%s (%d)" % (self.token_name, attempt + 1)    # most likely: name already taken
                return LoginOutcome(error=LoginError.TOKEN_CREATION, detail=last_error)
        except WebSocketError as e:
            return LoginOutcome(error=LoginError.UNREACHABLE, detail="websocket: %s" % e)

    def _verified(self, token: str, name: str) -> LoginOutcome:
        """One real API call with the new token before calling it a success."""
        try:
            r = _http.get(self.ha_url + "/api/", self.check_ssl, headers={"Authorization": "Bearer " + token},
                          timeout=_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return LoginOutcome(error=LoginError.UNREACHABLE, detail="checking new token: %s" % e)
        if not r.ok:
            return LoginOutcome(error=LoginError.TOKEN_CREATION, detail="new token got HTTP %d" % r.status_code)
        return LoginOutcome(token=token, token_name=name)

    def _revoke(self, refresh_token: Optional[str]) -> None:
        if not refresh_token:
            return
        try:
            _http.post(self.ha_url + "/auth/revoke", self.check_ssl, data={"token": refresh_token}, timeout=_TIMEOUT)
        except requests.exceptions.RequestException:
            pass    # worst case HA removes an unused session by itself later
