# SPDX-License-Identifier: GPL-2.0-only
"""The settings scripts that connect this Kodi to CrossWatch: Pair, Link, the manual setup
and Unpair.

Each ends by writing connection.json, which the running service watches, so it switches
over without a restart; connection.py says why the connection is not a setting. The status
line is still a setting, written last; the actions close the settings screen before they
run (<close>true</close> in settings.xml), because with it open Kodi would only stage that
write on it.
"""

from __future__ import annotations

from typing import Callable

from resources.lib import log as logmod
from resources.lib import paths, status
from resources.lib.config import read_settings
from resources.lib.connection import Connection, split_token, write_connection
from resources.lib.constants import (
    CONNECTION_NOT_SAVED,
    LINK_AUTOCLOSE_SECONDS,
    LINK_CONFIRM,
    MANUAL_TOKEN,
    MANUAL_URL,
    NOTIFY_HEADING,
    PAIR_ADDRESS,
    PAIR_BAD_ADDRESS,
    PAIR_CERTIFICATE,
    PAIR_CODE,
    PAIR_DONE,
    PAIR_FAILED,
    PAIR_INVALID_CODE,
    PAIR_RATE_LIMITED,
    PAIR_UNREACHABLE,
    UNPAIR_CONFIRM,
)
from resources.lib.kodi import KodiApi, KodiRuntime
from resources.lib.pairing import (
    WEBHOOK_PATH,
    PairResult,
    address_hint,
    exchange_code,
    normalise_address,
    normalise_code,
)
from resources.lib.reporter import InvalidWebhookUrl, target_of

_log = logmod.get_logger("config")

Exchange = Callable[[str, str], PairResult]


def _store(kodi: KodiApi, url: str, token: str, line: str | None) -> bool:
    """URL and token in one write, so the service never reads one without the other. With no
    line, the status waits for the first ping reply, which names the instance."""
    if not write_connection(paths.connection_path(kodi), Connection(url=url, token=token)):
        kodi.ok(kodi.localised(NOTIFY_HEADING), kodi.localised(CONNECTION_NOT_SAVED))
        return False
    if line is not None:
        status.write(kodi, line)
    return True


def _failure(kodi: KodiApi, result: PairResult, address: str) -> str:
    if result.outcome == "invalid_code":
        return kodi.localised(PAIR_INVALID_CODE)
    if result.outcome == "rate_limited":
        return kodi.localised(PAIR_RATE_LIMITED)
    if result.outcome == "unreachable":
        return status.fill(kodi.localised(PAIR_UNREACHABLE), address)
    if result.outcome == "certificate":
        return status.fill(kodi.localised(PAIR_CERTIFICATE), address)
    return status.fill(kodi.localised(PAIR_FAILED), str(result.status))


def _redeem(kodi: KodiApi, exchange: Exchange, address: str, code: str) -> bool:
    """Swap a code for the token and store the connection. A failure changes no setting."""
    heading = kodi.localised(NOTIFY_HEADING)
    result = exchange(address, code)
    if result.outcome != "paired":
        # A dialog rather than a toast: these messages are too long for one, and the
        # household has to act on them.
        kodi.ok(heading, _failure(kodi, result, address))
        return False
    logmod.set_secret(result.token)
    # The address the code was posted to, not the url in the reply: it is the one proven to
    # reach CrossWatch from this Kodi, where CrossWatch's own idea of its address may sit
    # behind Docker or a proxy.
    url = f"{address}{WEBHOOK_PATH}"
    if not _store(kodi, url, result.token, status.paired(kodi, result.instance, url)):
        return False
    kodi.notify(heading, status.fill(kodi.localised(PAIR_DONE), result.instance or status.address_of(url)))
    return True


def pair(kodi: KodiApi, exchange: Exchange = exchange_code) -> bool:
    """Ask for the address, then the code. A cancel or a failure changes no setting."""
    heading = kodi.localised(NOTIFY_HEADING)
    typed = kodi.text_input(kodi.localised(PAIR_ADDRESS), address_hint(read_settings(kodi).webhook_base_url))
    if not typed.strip():
        return False
    address = normalise_address(typed)
    if address is None:
        kodi.ok(heading, status.fill(kodi.localised(PAIR_BAD_ADDRESS), typed.strip()))
        return False
    code = normalise_code(kodi.text_input(kodi.localised(PAIR_CODE)))
    if not code:
        return False
    return _redeem(kodi, exchange, address, code)


def manual(kodi: KodiApi) -> bool:
    """The webhook URL and token typed or pasted, for a CrossWatch that can't pair.

    A URL with ?token= on the end, as CrossWatch's manual option offers it, needs no second
    question. A cancel, an empty answer or an address that isn't http(s) changes nothing.
    """
    heading = kodi.localised(NOTIFY_HEADING)
    typed = kodi.text_input(kodi.localised(MANUAL_URL), read_settings(kodi).webhook_base_url).strip()
    if not typed:
        return False
    url, token = split_token(typed)
    try:
        # The reporter's own check, so an address it would refuse is never stored.
        usable = bool(target_of(url).host)
    except InvalidWebhookUrl:
        usable = False
    if not usable:
        kodi.ok(heading, status.fill(kodi.localised(PAIR_BAD_ADDRESS), url))
        return False
    if not token:
        token = kodi.text_input(kodi.localised(MANUAL_TOKEN)).strip()
        if not token:
            return False
    logmod.set_secret(token)
    if not _store(kodi, url, token, None):
        return False
    _log.info("config.manual_saved")
    return True


def parse_arguments(argv: list[str]) -> dict[str, str]:
    """key=value arguments, as Addons.ExecuteAddon passes an array of them."""
    return dict(arg.split("=", 1) for arg in argv if "=" in arg)


def link(kodi: KodiApi, arguments: dict[str, str], exchange: Exchange = exchange_code) -> bool:
    """CrossWatch's shortcut: it hands over its address and a one-time code, the household
    says yes on the TV, and the code is redeemed exactly like a typed one.

    A code rather than the token, because Kodi writes every script argument to kodi.log at
    debug level (xbmc/interfaces/python/PythonInvoker.cpp); a code found there is single use
    and expires within minutes. It is spent only after the yes. Malformed arguments never
    reach a dialog: they did not come from a person.
    """
    url = arguments.get("url", "").strip()
    code = normalise_code(arguments.get("code", ""))
    if not url or not code:
        _log.warning("config.link_rejected", reason="missing")
        return False
    address = normalise_address(url)
    if address is None:
        _log.warning("config.link_rejected", reason="url")
        return False
    question = status.fill(kodi.localised(LINK_CONFIRM), status.address_of(address))
    if not kodi.confirm(kodi.localised(NOTIFY_HEADING), question, autoclose=LINK_AUTOCLOSE_SECONDS):
        _log.info("config.link_declined")
        return False
    linked = _redeem(kodi, exchange, address, code)
    _log.info("config.link_result", linked=linked)
    return linked


def unpair(kodi: KodiApi) -> bool:
    """Stored watches stay on disk: pairing again with the same token still delivers them."""
    if not kodi.confirm(kodi.localised(NOTIFY_HEADING), kodi.localised(UNPAIR_CONFIRM)):
        return False
    if not _store(kodi, "", "", status.not_paired(kodi)):
        return False
    _log.info("config.unpaired")
    return True


def _runtime() -> KodiApi:
    kodi = KodiRuntime()
    settings = read_settings(kodi)
    # A separate interpreter with its own module state, as for the other settings screens.
    logmod.configure(log_dir=paths.log_dir(kodi), debug=settings.debug_logging, sink=kodi.log)
    logmod.set_secret(settings.webhook_token)
    return kodi


def pair_main() -> None:
    pair(_runtime())


def link_main(arguments: dict[str, str]) -> None:
    link(_runtime(), arguments)


def unpair_main() -> None:
    unpair(_runtime())


def manual_main() -> None:
    manual(_runtime())
