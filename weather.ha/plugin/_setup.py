"""The "Set up / fix weather" button.

One loop for everything: check (connection doctor) -> fix the ONE thing it found -> check again,
until the weather works or the user presses Back. So setting up from scratch and repairing a setup
that broke are the same path, and the user is only ever asked what can't be found out automatically.
Every question is one short line; the first / default choice is always the right one for a beginner.
"""
import traceback
import urllib.parse
from enum import IntEnum
from typing import Optional

import xbmc
import xbmcgui
import xbmcvfs

from lib.homeassistant import (
    Diagnosis, Finding, KodiLogin, LoginError, PhoneLogin, TokenError, clean_server_url, clean_token, diagnose,
    find_home_assistants, is_home_assistant, list_kodi_logins, local_ip_towards, loses_encryption, probe,
    remove_logins, unique_token_name,
)
from lib.homeassistant._closing import closing
from lib.homeassistant._http import certificate_fingerprint, readable_fingerprint
from lib.homeassistant._websocket import WebSocketError
from lib.kodi import KodiLogLevel
from ._closing import hang_up_when_kodi_closes
from ._kodi_adapter import _HomeAssistantWeatherPluginStrings as Messages
from ._kodi_adapter import _KodiHomeAssistantWeatherPluginAdapter
from ._phone_dialog import wait_for_phone


class Texts(IntEnum):
    LOOKING = 30302
    CHECKING = 30303
    WHICH_HA = 30304
    ADDRESS = 30305
    LOG_IN = 30306
    BY_PHONE = 30307
    BY_TYPING = 30308
    BY_FILE = 30309
    SCAN = 30310
    THEN_LOG_IN = 30311
    NO_CAMERA = 30312
    BACK_CANCELS = 30313
    WHICH_WEATHER = 30314
    NOT_WORKING_NOW = 30315
    NO_WEATHER = 30316
    ALL_GOOD_CHANGE = 30317
    OTHER_HA = 30318
    OTHER_WEATHER = 30319
    LOG_IN_AGAIN = 30320
    CERTIFICATE = 30321
    NOT_ONBOARDED = 30322
    LOGIN_REFUSED = 30323
    LOGIN_TIMEOUT = 30324
    LOGIN_UNREACHABLE = 30325
    LOGIN_PORT = 30326
    ALL_SET = 30327
    EMPTY_FILE = 30328
    PAGE_DONE = 30330
    PAGE_FAILED = 30331
    PAGE_STALE = 30332
    PAGE_CONTINUE = 30333
    TYPE_ADDRESS = 30334
    USE_FOR_KODI_WEATHER = 30335
    TIDY_QUESTION = 30336
    OLD_LOGINS = 30337
    KEEP_THEM = 30338
    REMOVE = 30339
    WHICH_TO_REMOVE = 30350
    THIS_KODI = 30351
    OLDER_VERSION = 30352
    CREATED = 30353
    LAST_USED = 30354
    NO_OLD_LOGINS = 30355
    REMOVED = 30356
    CERT_OWN = 30357
    CERT_CHANGED = 30358
    FINGERPRINT = 30359
    TRUST_IT = 30360
    ONLY_UNENCRYPTED = 30378
    CANCEL = 222            # Kodi's own "Cancel"


_FINDING_MESSAGES = {
    Finding.BAD_URL: Messages.HOMEASSISTANT_BAD_ADDRESS,
    Finding.UNREACHABLE: Messages.HOMEASSISTANT_CANT_REACH,
    Finding.NOT_HOME_ASSISTANT: Messages.HOMEASSISTANT_NOT_HOMEASSISTANT,
    Finding.CERTIFICATE: Messages.HOMEASSISTANT_CERTIFICATE,
    Finding.TOKEN_REJECTED: Messages.HOMEASSISTANT_UNAUTHORIZED,
}

_LOGIN_ERRORS = {
    LoginError.REJECTED: Texts.LOGIN_REFUSED,
    LoginError.TOKEN_CREATION: Texts.LOGIN_REFUSED,
    LoginError.TIMEOUT: Texts.LOGIN_TIMEOUT,
    LoginError.UNREACHABLE: Texts.LOGIN_UNREACHABLE,
    LoginError.PORT: Texts.LOGIN_PORT,
}

_FOUND_HA = (Finding.OK, Finding.NOT_ONBOARDED, Finding.CERTIFICATE)


class SetupWizard:
    MAX_ROUNDS = 8      # a safety net; a normal setup needs 3-4 rounds at most

    def __init__(self, kodi: Optional[_KodiHomeAssistantWeatherPluginAdapter] = None):
        self.kodi = kodi or _KodiHomeAssistantWeatherPluginAdapter()
        self.dialog = xbmcgui.Dialog()

    # -- small helpers ---------------------------------------------------------------------------
    def text(self, string_id, *args) -> str:
        return self.kodi.localized(string_id, *args)

    def tell(self, string_id, *args) -> None:
        self.dialog.ok(self.kodi.addon_name, self.text(string_id, *args))

    def check(self) -> Diagnosis:
        progress = xbmcgui.DialogProgress()
        progress.create(self.kodi.addon_name, self.text(Texts.CHECKING))
        try:
            result = diagnose(self.kodi.home_assistant_url_raw, self.kodi.home_assistant_token,
                              self.kodi.home_assistant_entity_forecast, check_ssl=self.kodi.get_check_ssl)
        finally:
            progress.close()
        self.kodi.log("Setup check: %s %s" % (result.finding, result.detail), level=KodiLogLevel.INFO)
        if result.ok and self.kodi.certificate_pin and is_home_assistant(result.url, True) == Finding.OK:
            # the certificate is now trusted publicly (e.g. moved to Let's Encrypt): no pin needed any more
            self.kodi.set_certificate_pin("")
            self.kodi.log("Certificate is publicly trusted now, dropped the pinned one", level=KodiLogLevel.INFO)
        return result

    def trust_certificate(self, url: str) -> bool:
        """HA has its own certificate (self-signed / home CA): trust exactly that one, checks stay on.
        The fingerprint is shown so experts can compare it with the real one."""
        fingerprint = certificate_fingerprint(url)
        if not fingerprint:
            self.tell(Messages.HOMEASSISTANT_CANT_REACH)
            return False
        question = Texts.CERT_CHANGED if self.kodi.certificate_pin else Texts.CERT_OWN
        message = "%s\n%s" % (self.text(question), self.text(Texts.FINGERPRINT, readable_fingerprint(fingerprint)))
        if not self.dialog.yesno(self.kodi.addon_name, message, nolabel=self.text(Texts.CANCEL),
                                 yeslabel=self.text(Texts.TRUST_IT)):
            return False
        self.kodi.set_certificate_pin(fingerprint)
        self.kodi.log("Trusting the certificate %s" % fingerprint, level=KodiLogLevel.INFO)
        return True

    def encryption_settled(self, old_url: str, new_url: str) -> bool:
        """From https to http only if the user says so: everything, the login too, goes unencrypted then."""
        return not loses_encryption(old_url, new_url) or self.dialog.yesno(
            self.kodi.addon_name, self.text(Texts.ONLY_UNENCRYPTED))

    # -- the whole thing -------------------------------------------------------------------------
    def run(self) -> bool:
        # an open settings dialog would write its old values back over what we save
        xbmc.executebuiltin("Dialog.Close(addonsettings,true)")
        self.kodi.setup_started()       # weather updates in the meantime keep quiet
        try:
            result = self.check()
            if result.ok:
                return self.change_something(result)
            return self.repair(result)
        finally:
            self.kodi.setup_finished()

    def fix(self) -> bool:
        """Opened by the service's question: straight to the repair, no "what to change" menu."""
        xbmc.executebuiltin("Dialog.Close(addonsettings,true)")
        self.kodi.setup_started()
        try:
            result = self.check()
            if result.ok:                   # it got better by itself in the meantime
                self.finish(result)
                return True
            return self.repair(result)
        finally:
            self.kodi.setup_finished()

    def repair(self, result: Diagnosis) -> bool:
        previous = None
        for _ in range(self.MAX_ROUNDS):
            if closing():
                return False
            if not self.encryption_settled(result.url_given, result.url):
                return False
            if result.url_changed:                      # e.g. http typed, HA speaks https: fix it quietly
                self.kodi.move_home_assistant(result.url)
            finding = result.finding
            if finding == Finding.OK:
                self.finish(result)
                return True
            if finding in (Finding.BAD_URL, Finding.UNREACHABLE, Finding.NOT_HOME_ASSISTANT):
                if not self.find_home_assistant():
                    return False
            elif finding == Finding.NOT_ENCRYPTED:
                pass                                    # they just agreed to it: check again, now with http
            elif finding == Finding.CERTIFICATE:
                if not self.trust_certificate(result.url):
                    return False
            elif finding == Finding.NOT_ONBOARDED:
                self.tell(Texts.NOT_ONBOARDED)
                return False
            elif finding in (Finding.NO_TOKEN, Finding.TOKEN_REJECTED):
                if previous == Finding.TOKEN_REJECTED:
                    self.tell(Texts.LOGIN_REFUSED)      # the token they just gave us didn't work either
                if not self.log_in(result.url):
                    return False
            elif finding == Finding.NO_WEATHER_ENTITIES:
                self.tell(Texts.NO_WEATHER)
                return False
            elif finding in (Finding.ENTITY_MISSING, Finding.ENTITY_UNAVAILABLE):
                chosen = self.pick_weather(result)
                if chosen is None:
                    return False
                if finding == Finding.ENTITY_UNAVAILABLE and chosen == result.entity_id:
                    self.finish(result)                 # their choice; it'll show once HA's weather is back
                    return True
            else:
                self.tell(Messages.HOMEASSISTANT_UNEXPECTED_RESPONSE)
                return False
            previous = finding
            result = self.check()
        self.kodi.log("Setup gave up, still: %s %s" % (result.finding, result.detail), level=KodiLogLevel.WARNING)
        self.tell(_FINDING_MESSAGES.get(result.finding, Messages.HOMEASSISTANT_UNEXPECTED_RESPONSE))
        return False

    def change_something(self, result: Diagnosis) -> bool:
        choice = self.dialog.select(self.text(Texts.ALL_GOOD_CHANGE), [
            self.text(Texts.OTHER_HA), self.text(Texts.OTHER_WEATHER), self.text(Texts.LOG_IN_AGAIN),
            self.text(Texts.OLD_LOGINS)])
        if choice == 0:
            return self.find_home_assistant(always_ask=True) and self.repair(self.check())
        if choice == 1:
            if self.pick_weather(result, always_ask=True) is None:
                return False
            return self.repair(self.check())
        if choice == 2:
            return self.log_in(result.url) and self.repair(self.check())
        if choice == 3:
            self.manage_old_logins(result)
            return True
        return True     # Back: nothing to change

    def finish(self, result: Diagnosis) -> None:
        if result.location_name and self.kodi.location_title in ("", self.kodi.DEFAULT_LOCATION_TITLE):
            self.kodi.set_location_title(result.location_name)     # "Dom" says more than "Home Assistant"
        self.kodi.problem_solved()
        provider = self.kodi.weather_provider
        if provider and provider != self.kodi.addon_id:
            # they use another weather add-on in Kodi; ask before replacing it
            if not self.dialog.yesno(self.kodi.addon_name, self.text(Texts.USE_FOR_KODI_WEATHER)):
                return
        self.kodi.become_weather_provider_and_refresh()
        xbmcgui.Dialog().notification(self.kodi.addon_name, self.text(Texts.ALL_SET), xbmcgui.NOTIFICATION_INFO)

    # -- step: which Home Assistant -----------------------------------------------------------
    def find_home_assistant(self, always_ask: bool = False) -> bool:
        progress = xbmcgui.DialogProgress()
        progress.create(self.kodi.addon_name, self.text(Texts.LOOKING))
        try:
            found = find_home_assistants([self.kodi.home_assistant_url_raw], check_ssl=self.kodi.get_check_ssl)
        finally:
            progress.close()
        if len(found) == 1 and not always_ask and not self.kodi.is_another_home_assistant(found[0].uuid):
            chosen = found[0]
        elif found:
            labels = ["%s  -  %s" % (f.name or "Home Assistant", f.url) for f in found] + [self.text(Texts.TYPE_ADDRESS)]
            index = self.dialog.select(self.text(Texts.WHICH_HA), labels)
            if index < 0:
                return False
            if index == len(found):
                return self.type_address()
            chosen = found[index]
        else:
            return self.type_address()
        if not self.encryption_settled(self.kodi.home_assistant_url, chosen.url):
            return False
        # uuid '' if it didn't announce itself
        self.kodi.use_home_assistant(chosen.url, chosen.uuid, typed=self.kodi.home_assistant_url_raw)
        self.kodi.log("Using Home Assistant %r at %s (uuid %s)" % (chosen.name, chosen.url, chosen.uuid or "?"),
                      level=KodiLogLevel.INFO)
        return True

    def type_address(self) -> bool:
        typed = self.kodi.home_assistant_url_raw or "http://"
        while True:
            typed = self.dialog.input(self.text(Texts.ADDRESS), defaultt=typed)
            if not typed:
                return False
            url = clean_server_url(typed)
            if not url:
                self.tell(Messages.HOMEASSISTANT_BAD_ADDRESS)
                continue
            progress = xbmcgui.DialogProgress()
            progress.create(self.kodi.addon_name, self.text(Texts.CHECKING))
            try:
                finding, url = probe(url, self.kodi.get_check_ssl)
                if finding not in _FOUND_HA and url.count(":") == 1:     # no port typed: try HA's default
                    with_port = probe(url + ":8123", self.kodi.get_check_ssl)
                    if with_port[0] in _FOUND_HA:
                        finding, url = with_port
            finally:
                progress.close()
            if finding in _FOUND_HA:
                if not self.encryption_settled(clean_server_url(typed), url):
                    continue
                self.kodi.use_home_assistant(url, "", typed=typed)      # which HA it is gets learned later
                return True
            self.tell(_FINDING_MESSAGES.get(finding, Messages.HOMEASSISTANT_CANT_REACH))

    # -- step: logging in ------------------------------------------------------------------------
    def log_in(self, url: str) -> bool:
        while True:
            choice = self.dialog.select(self.text(Texts.LOG_IN), [
                self.text(Texts.BY_PHONE), self.text(Texts.BY_TYPING), self.text(Texts.BY_FILE)])
            if choice < 0:
                return False
            token = (self.token_from_phone, self.token_typed, self.token_from_file)[choice](url)
            if token:
                self.kodi.set_home_assistant_token(token)
                self.offer_to_tidy(url, token)
                return True

    def _phone_address(self, url: str) -> str:
        host = urllib.parse.urlsplit(url).hostname or ""
        address = local_ip_towards(host)
        if not address or address.startswith("127.") or address == "::1":
            address = xbmc.getIPAddress()      # HA runs on this same box: use the LAN address instead
        return address

    def token_from_phone(self, url: str) -> Optional[str]:
        login = PhoneLogin(
            url, self._phone_address(url),
            unique_token_name(xbmc.getInfoLabel("System.FriendlyName"), self.kodi.installation_tags()[0]),
            check_ssl=self.kodi.get_check_ssl,
            texts={"page_title": self.kodi.addon_name, "done": self.text(Texts.PAGE_DONE),
                   "failed": self.text(Texts.PAGE_FAILED), "stale": self.text(Texts.PAGE_STALE),
                   "continue": self.text(Texts.PAGE_CONTINUE)},
        )
        try:
            phone_url = login.start()
        except OSError as e:
            self.kodi.log("Phone login: no web server (%s)" % e, level=KodiLogLevel.WARNING)
            self.tell(Texts.LOGIN_PORT)
            return None
        outcome = wait_for_phone(login, phone_url, self.kodi.profile_folder, title=self.text(Texts.SCAN),
                                 how=self.text(Texts.THEN_LOG_IN), no_camera=self.text(Texts.NO_CAMERA),
                                 back_hint=self.text(Texts.BACK_CANCELS))
        if outcome.ok:
            self.kodi.log("Phone login worked, token %r" % outcome.token_name, level=KodiLogLevel.INFO)
            return outcome.token
        self.kodi.log("Phone login: %s %s" % (outcome.error, outcome.detail), level=KodiLogLevel.WARNING)
        if outcome.error in _LOGIN_ERRORS:
            self.tell(_LOGIN_ERRORS[outcome.error])
        return None

    def token_typed(self, url: str) -> Optional[str]:
        typed = self.dialog.input(self.text(Texts.BY_TYPING), type=xbmcgui.INPUT_ALPHANUM,
                                  option=xbmcgui.ALPHANUM_HIDE_INPUT)
        return clean_token(typed) or None

    def token_from_file(self, url: str) -> Optional[str]:
        path = self.dialog.browseSingle(1, self.text(Texts.BY_FILE), "files")
        if not path:
            return None
        try:
            f = xbmcvfs.File(path)
            try:
                content = f.read()
            finally:
                f.close()
        except Exception as e:      # network shares can fail in many ways
            # only the kind of problem: the exception itself can have the file's content in it
            self.kodi.log("Token file unreadable: %s" % type(e).__name__, level=KodiLogLevel.WARNING)
            content = ""
        token = clean_token(content if isinstance(content, str) else content.decode("utf-8", "replace"))
        if not token:
            self.tell(Texts.EMPTY_FILE)
            return None
        return token

    # -- old logins ------------------------------------------------------------------------------
    def _yesno_default_no(self, message: str, no_label: str, yes_label: str) -> bool:
        try:        # Kodi 20+: say it explicitly. Kodi 19 focuses "No" by itself.
            return self.dialog.yesno(self.kodi.addon_name, message, nolabel=no_label, yeslabel=yes_label,
                                     defaultbutton=xbmcgui.DLG_YESNO_NO_BTN)
        except (TypeError, AttributeError):
            return self.dialog.yesno(self.kodi.addon_name, message, nolabel=no_label, yeslabel=yes_label)

    def _kodi_logins(self, url: str, token: str):
        try:
            return list_kodi_logins(url, token, self.kodi.get_check_ssl)
        except (TokenError, WebSocketError) as e:
            self.kodi.log("Couldn't list the Kodi logins: %s" % e, level=KodiLogLevel.WARNING)
            return None

    def _remove(self, url: str, token: str, logins) -> None:
        try:
            removed = remove_logins(url, token, [login.id for login in logins], self.kodi.get_check_ssl)
        except (TokenError, WebSocketError) as e:
            self.kodi.log("Couldn't remove old logins: %s" % e, level=KodiLogLevel.WARNING)
            return
        self.kodi.log("Removed %d old logins" % removed, level=KodiLogLevel.INFO)
        xbmcgui.Dialog().notification(self.kodi.addon_name, self.text(Texts.REMOVED, removed),
                                      xbmcgui.NOTIFICATION_INFO)

    def offer_to_tidy(self, url: str, token: str) -> None:
        """After a login: offer to remove THIS Kodi's older logins - certainly unused, as a Kodi only
        uses one at a time. Never other Kodis' logins, never hand-made tokens. Default: keep."""
        _, my_tags = self.kodi.installation_tags()
        logins = self._kodi_logins(url, token) or []
        older = [login for login in logins if login.tag in my_tags and not login.current]
        if older and self._yesno_default_no(self.text(Texts.TIDY_QUESTION, len(older)),
                                            no_label=self.text(Texts.KEEP_THEM), yes_label=self.text(Texts.REMOVE)):
            self._remove(url, token, older)

    def _login_label(self, login: KodiLogin, my_tags, with_last_use: bool) -> str:
        if login.tag in my_tags:
            who = "%s (%s)" % (login.device, self.text(Texts.THIS_KODI))
        elif login.tag:
            who = "%s (#%s)" % (login.device, login.tag)
        else:
            who = "%s (%s)" % (login.device, self.text(Texts.OLDER_VERSION))
        parts = [who, self.text(Texts.CREATED, login.created[:10])]
        if with_last_use and login.last_used:
            parts.append(self.text(Texts.LAST_USED, str(login.last_used)[:10]))
        return " · ".join(parts)

    def manage_old_logins(self, result: Diagnosis) -> None:
        """Every login this add-on ever made on this HA, except the one in use. Nothing preselected,
        only what's ticked is removed."""
        token = self.kodi.home_assistant_token
        logins = self._kodi_logins(result.url, token)
        if logins is None:
            self.tell(Messages.HOMEASSISTANT_UNEXPECTED_RESPONSE)
            return
        others = [login for login in logins if not login.current]
        if not others:
            self.tell(Texts.NO_OLD_LOGINS)
            return
        _, my_tags = self.kodi.installation_tags()
        try:        # HA records when long-lived tokens were last used only since 2026.12
            with_last_use = tuple(int(x) for x in result.ha_version.split(".")[:2]) >= (2026, 12)
        except ValueError:
            with_last_use = False
        chosen = self.dialog.multiselect(self.text(Texts.WHICH_TO_REMOVE),
                                         [self._login_label(login, my_tags, with_last_use) for login in others])
        if chosen:
            self._remove(result.url, token, [others[i] for i in chosen])

    # -- step: which weather ---------------------------------------------------------------------
    def pick_weather(self, result: Diagnosis, always_ask: bool = False) -> Optional[str]:
        entities = result.weather_entities
        suggested = result.suggested_entity
        if suggested is not None and not always_ask and result.finding == Finding.ENTITY_MISSING:
            chosen = suggested
        else:
            names = [e.name for e in entities]
            labels = []
            for e in entities:
                label = e.name if names.count(e.name) == 1 else "%s (%s)" % (e.name, e.entity_id)
                labels.append(label if e.available else "%s  -  %s" % (label, self.text(Texts.NOT_WORKING_NOW)))
            index = self.dialog.select(self.text(Texts.WHICH_WEATHER), labels)
            if index < 0:
                return None
            chosen = entities[index]
        self.kodi.set_home_assistant_entity_forecast(chosen.entity_id)
        self.kodi.log("Using weather %s (%r)" % (chosen.entity_id, chosen.name), level=KodiLogLevel.INFO)
        return chosen.entity_id


def run_setup(fix: bool = False) -> bool:
    with hang_up_when_kodi_closes():
        wizard = SetupWizard()
        try:
            return wizard.fix() if fix else wizard.run()
        except Exception:
            wizard.kodi.log("Unexpected problem in the setup, please report it with this log:\n"
                            + traceback.format_exc(), level=KodiLogLevel.ERROR)
            return False
