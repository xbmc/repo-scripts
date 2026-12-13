"""The logins (long-lived tokens) this add-on made in Home Assistant: listing and removing them.

Only tokens named by this add-on ('Kodi weather · ...') are ever looked at - tokens people made by
hand for scripts or other apps don't even show up. Nothing is removed unless asked for by id.
"""
from dataclasses import dataclass
from typing import Iterable, List, Optional

from ._login import ca_bundle, parse_token_name
from ._websocket import MiniWebSocket, WebSocketError


class TokenError(Exception):
    pass


@dataclass
class KodiLogin:
    id: str
    name: str
    device: str
    tag: str                    # '' for logins made by add-on versions before the installation tag
    created: str                # ISO time as HA sends it
    last_used: Optional[str]
    current: bool               # the login this connection (this Kodi, right now) uses


class _Session:
    """A websocket session authenticated with a long-lived token."""

    def __init__(self, url: str, token: str, check_ssl: bool):
        self.ws = MiniWebSocket("ws" + url[len("http"):] + "/api/websocket", check_ssl=check_ssl,
                                cafile=ca_bundle() if check_ssl is True else None)
        self.next_id = 1
        try:
            hello = self.ws.recv_json()
            if not isinstance(hello, dict) or hello.get("type") != "auth_required":
                raise TokenError("unexpected greeting")
            self.ws.send_json({"type": "auth", "access_token": token})
            if (self.ws.recv_json() or {}).get("type") != "auth_ok":
                raise TokenError("login refused")
        except (WebSocketError, TokenError):
            self.ws.close()
            raise

    def call(self, message: dict):
        message = dict(message, id=self.next_id)
        self.next_id += 1
        self.ws.send_json(message)
        while True:
            answer = self.ws.recv_json()
            if isinstance(answer, dict) and answer.get("id") == message["id"]:
                if not answer.get("success"):
                    raise TokenError(str((answer.get("error") or {}).get("message", "failed"))[:200])
                return answer.get("result")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ws.close()


def list_kodi_logins(url: str, token: str, check_ssl: bool = True) -> List[KodiLogin]:
    """All logins named by this add-on, oldest first. Raises TokenError / WebSocketError."""
    with _Session(url, token, check_ssl) as session:
        tokens = session.call({"type": "auth/refresh_tokens"})
    logins = []
    for t in tokens if isinstance(tokens, list) else []:
        parsed = parse_token_name(t.get("client_name")) if isinstance(t, dict) else None
        if parsed is None or not isinstance(t.get("id"), str):
            continue
        logins.append(KodiLogin(id=t["id"], name=t["client_name"], device=parsed[0], tag=parsed[1],
                                created=str(t.get("created_at") or ""), last_used=t.get("last_used_at"),
                                current=bool(t.get("is_current"))))
    return sorted(logins, key=lambda login: login.created)


def remove_logins(url: str, token: str, ids: Iterable[str], check_ssl: bool = True) -> int:
    """Removes exactly the given logins (never the current one). Returns how many were removed."""
    removed = 0
    with _Session(url, token, check_ssl) as session:
        current = {t.get("id") for t in session.call({"type": "auth/refresh_tokens"}) or []
                   if isinstance(t, dict) and t.get("is_current")}
        for login_id in ids:
            if login_id in current:
                continue        # removing the login we're using would cut this Kodi off
            try:
                session.call({"type": "auth/delete_refresh_token", "refresh_token_id": login_id})
                removed += 1
            except TokenError:
                continue        # already gone
    return removed
