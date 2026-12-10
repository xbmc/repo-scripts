"""The background service: keeps the weather working without anybody having to notice.

What can be fixed without asking is fixed quietly: Home Assistant got a new IP (found again by its
uuid), it switched between http and https, or the weather entity was renamed and there is only one.
Experts can turn that off ("Fix problems by itself"); then these become questions too.
What needs the user becomes ONE question, asked once per Kodi start and only when nobody is busy:
an idle home screen, no playback, no other dialog. Saying yes opens the setup right at the fix.
Problems that can't be fixed from Kodi (Home Assistant switched off...) are only mentioned once they
have lasted a while - Home Assistant restarting for an update isn't worth a word."""
import time
import traceback
from typing import Callable, Dict, Optional, Set

import xbmc

from lib.homeassistant import (Diagnosis, Finding, diagnose, find_by_uuid, find_home_assistants, same_place,
                               uuid_for)
from lib.kodi import KodiLogLevel
from ._kodi_adapter import _KodiHomeAssistantWeatherPluginAdapter, _HomeAssistantWeatherPluginStrings as Messages
from ._prompt import ask as ask_dialog


class Question:
    """What the service may ask - one string id per question, the text is the question."""
    SET_UP = 30361
    LOG_IN = 30365
    LOG_IN_AGAIN = 30366
    CERTIFICATE_CHANGED = 30367
    CERTIFICATE_UNCHECKABLE = 30368
    USE_THE_ONE_FOUND = 30369
    FIX_ADDRESS = 30370
    PICK_WEATHER = 30371
    PICK_WORKING_WEATHER = 30372


class _Label:
    SET_IT_UP = 30362
    NOT_NOW = 30363
    FIX_IT = 30364


class _Toast:
    WEATHER_NOT_WORKING = 30373
    SET_UP_HA_AGAIN = 30374
    NO_WEATHER = 30375


# findings that may mean the address now leads somewhere else: worth looking for our HA by its uuid
_MAYBE_MOVED = (Finding.UNREACHABLE, Finding.NOT_HOME_ASSISTANT, Finding.TOKEN_REJECTED, Finding.CERTIFICATE,
                Finding.NOT_ONBOARDED)

# nothing Kodi can do about these: say it once they've lasted a while
_TOASTS = {
    Finding.UNREACHABLE: Messages.HOMEASSISTANT_CANT_REACH,
    Finding.NOT_HOME_ASSISTANT: Messages.HOMEASSISTANT_NOT_HOMEASSISTANT,
    Finding.ENTITY_UNAVAILABLE: _Toast.WEATHER_NOT_WORKING,
    Finding.NOT_ONBOARDED: _Toast.SET_UP_HA_AGAIN,
    Finding.NO_WEATHER_ENTITIES: _Toast.NO_WEATHER,
    Finding.UNKNOWN: Messages.HOMEASSISTANT_UNEXPECTED_RESPONSE,
}


class WeatherService:
    FIRST_CHECK_AFTER = 30              # seconds; let Kodi and the network come up first
    CHECK_EVERY = 6 * 60 * 60           # all fine: a quiet look now and then
    RECHECK_FIRST = 3 * 60              # something's wrong: look again soon, it may fix itself...
    RECHECK_MAX = 30 * 60               # ...and less often the longer it lasts
    SETTLE = 5                          # after settings were saved or setup closed
    LONG_OUTAGE = 10 * 60               # unreachable this long: maybe it's somewhere else now
    LONG_UNAVAILABLE = 3 * 60 * 60      # HA's weather broken this long: offer a working one, if any
    SAY_IT_AFTER = 10 * 60              # problems Kodi can't fix: mention them after this long
    SET_UP_OFFERS = 3                   # never set up: offered on this many Kodi starts, then left alone
    STATE_FILE = "service.json"

    def __init__(self, kodi: Callable[[], _KodiHomeAssistantWeatherPluginAdapter] = _KodiHomeAssistantWeatherPluginAdapter,
                 clock: Callable[[], float] = time.time, ask: Callable = ask_dialog):
        # a fresh look at the settings every time: setup runs as its own script and saves them there
        self._new_kodi = kodi
        self.kodi = kodi()
        self.clock = clock
        self._ask = ask
        now = clock()
        self.next_check = now + self.FIRST_CHECK_AFTER
        self.recheck = self.RECHECK_FIRST
        self.question: Optional[int] = None         # what to ask once the moment is right
        self.asked: Set[int] = set()                # asked during this Kodi start (whatever the answer)
        self.last_finding: Optional[str] = None
        self.since: Dict[str, float] = {}           # finding -> when it started, while it lasts
        self.uuid_looked_up_for = ""                # address whose uuid was looked up this Kodi start
        self.settings_changed_at: Optional[float] = None
        self.ignore_settings_until = 0.0            # our own quiet fixes aren't "the user changed something"
        self.update_problem_seen = self.kodi.last_update_problem
        self.setup_was_open = False
        self.offered_set_up_this_start = False

    # -- called by Kodi ------------------------------------------------------------------------
    def settings_changed(self) -> None:
        now = self.clock()
        if self.kodi.setup_open or now < self.ignore_settings_until:
            return              # setup saves as it goes; it's checked when it's closed
        self.settings_changed_at = now

    def tick(self) -> None:
        """Called every few seconds. Cheap unless it's time to check Home Assistant."""
        now = self.clock()
        self.kodi = self._new_kodi()
        self.kodi.service_alive()
        if self.kodi.setup_open:
            self.setup_was_open = True
            return
        if self.setup_was_open:                     # see what setup left behind
            self.setup_was_open = False
            self.uuid_looked_up_for = ""            # it may be another HA now, or the same one reinstalled
            self.next_check = min(self.next_check, now + self.SETTLE)
        if self.settings_changed_at is not None and now - self.settings_changed_at >= self.SETTLE:
            self.settings_changed_at = None
            self.uuid_looked_up_for = ""
            self.next_check = now
        update_problem = self.kodi.last_update_problem
        if update_problem > self.update_problem_seen:
            self.update_problem_seen = update_problem
            self.next_check = min(self.next_check, now)
        if now >= self.next_check and not self.kodi.settings_dialog_open():
            self.check(now)             # (a quiet fix saved now would be undone by the settings dialog)
        if self.question is not None and self.question not in self.asked and self.kodi.kodi_is_idle():
            self.ask(self.question)

    # -- looking at Home Assistant -------------------------------------------------------------
    def check(self, now: float) -> None:
        kodi = self.kodi
        if kodi.weather_provider != kodi.addon_id:
            if kodi.required_settings_done():
                self._all_quiet(now)        # set up, but Kodi gets its weather elsewhere: not our business
            else:
                self._not_set_up(now)       # e.g. just installed, or setup was left half way
            return
        if not (kodi.home_assistant_url_raw.strip() or kodi.home_assistant_token):
            self._not_set_up(now)
            return
        result = self._diagnose()
        result, fixed = self.heal(result) if kodi.fix_by_itself else (result, False)
        if result.ok and not result.url_changed:
            if fixed:
                kodi.refresh_weather_if_ours()
            if kodi.fix_by_itself:
                self.learn_uuid(result.url)     # only needed to follow HA by itself
            if self.last_finding not in (None, Finding.OK):
                kodi.log("Home Assistant works again", level=KodiLogLevel.INFO)
            kodi.problem_solved()
            self._all_quiet(now)
            self.last_finding = Finding.OK
            return
        finding = Finding.BAD_URL if result.url_changed else result.finding    # not fixed by itself: ask
        confirmed = finding == self.last_finding        # seen twice in a row: not just a hiccup
        for other in list(self.since):
            if other != finding:
                del self.since[other]
        lasted = now - self.since.setdefault(finding, now)
        self.last_finding = finding
        self.question = self.question_for(result, confirmed, lasted)
        if self.question is None and lasted >= self.SAY_IT_AFTER and finding in _TOASTS:
            self._say(_TOASTS[finding])
        self.next_check = now + self.recheck
        self.recheck = min(self.recheck * 2, self.RECHECK_MAX)
        kodi.log("Weather check: %s %s (for %d min)" % (finding, result.detail, lasted // 60),
                 level=KodiLogLevel.WARNING)

    def _diagnose(self) -> Diagnosis:
        kodi = self.kodi
        return diagnose(kodi.home_assistant_url_raw, kodi.home_assistant_token, kodi.home_assistant_entity_forecast,
                        check_ssl=kodi.get_check_ssl)

    def heal(self, result: Diagnosis):
        """The fixes nobody has to be asked about. Returns the diagnosis after them, and if anything changed."""
        kodi = self.kodi
        fixed = False
        for _ in range(3):
            if result.url_changed:
                kodi.log("Fixed: Home Assistant answers at %s now" % result.url, level=KodiLogLevel.WARNING)
                self._quietly(kodi.move_home_assistant, result.url)
                result.url_given = result.url           # what the settings say now
                fixed = True
            if result.finding in _MAYBE_MOVED and kodi.home_assistant_uuid:
                found = find_by_uuid(kodi.home_assistant_uuid, check_ssl=kodi.get_check_ssl)
                if found and found.finding == Finding.OK and not same_place(found.url, result.url):
                    kodi.log("Fixed: Home Assistant moved to %s" % found.url, level=KodiLogLevel.WARNING)
                    self._quietly(kodi.move_home_assistant, found.url)
                    fixed = True
                    result = self._diagnose()
                    continue
            suggested = result.suggested_entity
            if result.finding == Finding.ENTITY_MISSING and suggested is not None:
                kodi.log("Fixed: weather %s is gone, using %s (the only one)" % (result.entity_id, suggested.entity_id),
                         level=KodiLogLevel.WARNING)
                self._quietly(kodi.set_home_assistant_entity_forecast, suggested.entity_id)
                fixed = True
                result = self._diagnose()
                continue
            break
        return result, fixed

    def learn_uuid(self, url: str) -> None:
        """Which HA this is, from its announcement - so it can be found again if its IP changes.
        Once per address per Kodi start; HA in Docker without host networking doesn't announce itself."""
        if not url or self.uuid_looked_up_for == url:
            return
        self.uuid_looked_up_for = url
        uuid = uuid_for(url, check_ssl=self.kodi.get_check_ssl)
        if uuid and uuid != self.kodi.home_assistant_uuid:
            self._quietly(self.kodi.set_home_assistant_uuid, uuid)
            self.kodi.log("This Home Assistant is %s" % uuid, level=KodiLogLevel.INFO)

    def question_for(self, result: Diagnosis, confirmed: bool, lasted: float) -> Optional[int]:
        finding = result.finding
        if finding == Finding.BAD_URL or result.url_changed:
            return Question.FIX_ADDRESS                 # settings, not the network: no need to wait
        if not confirmed:
            return None
        if finding == Finding.NO_TOKEN:
            return Question.LOG_IN
        if finding == Finding.TOKEN_REJECTED:
            return Question.LOG_IN_AGAIN
        if finding == Finding.CERTIFICATE:
            return Question.CERTIFICATE_CHANGED if self.kodi.certificate_pin else Question.CERTIFICATE_UNCHECKABLE
        if finding == Finding.ENTITY_MISSING:
            return Question.PICK_WEATHER
        if finding == Finding.ENTITY_UNAVAILABLE and lasted >= self.LONG_UNAVAILABLE:
            others = [e for e in result.weather_entities if e.available and e.entity_id != result.entity_id]
            return Question.PICK_WORKING_WEATHER if others else None
        if finding in (Finding.UNREACHABLE, Finding.NOT_HOME_ASSISTANT) and lasted >= self.LONG_OUTAGE:
            elsewhere = [f for f in find_home_assistants([], check_ssl=self.kodi.get_check_ssl)
                         if not same_place(f.url, result.url)]
            return Question.USE_THE_ONE_FOUND if elsewhere else None
        return None

    def _not_set_up(self, now: float) -> None:
        self.question = None
        self.next_check = now + self.CHECK_EVERY
        if self.offered_set_up_this_start:
            self.question = Question.SET_UP
            return
        state = self.kodi.load_state(self.STATE_FILE)
        offers = state.get("set_up_offers", 0)
        if isinstance(offers, int) and offers < self.SET_UP_OFFERS:
            self.question = Question.SET_UP

    def _all_quiet(self, now: float) -> None:
        self.question = None
        self.since.clear()
        self.recheck = self.RECHECK_FIRST
        self.next_check = now + self.CHECK_EVERY

    # -- talking to the user -------------------------------------------------------------------
    def ask(self, question: int) -> None:
        kodi = self.kodi
        if kodi.get_err_not_inform:
            return                              # an expert who wants no pop-ups at all
        self.asked.add(question)
        if question == Question.SET_UP and not self.offered_set_up_this_start:
            self.offered_set_up_this_start = True
            state = kodi.load_state(self.STATE_FILE)
            offers = state.get("set_up_offers", 0)
            state["set_up_offers"] = (offers if isinstance(offers, int) else 0) + 1
            kodi.save_state(self.STATE_FILE, state)
        yes = _Label.SET_IT_UP if question == Question.SET_UP else _Label.FIX_IT
        answer = self._ask(kodi.addon_name, kodi.localized(question), kodi.localized(yes),
                           kodi.localized(_Label.NOT_NOW), while_waiting=kodi.service_alive)
        if answer is None:
            self.asked.discard(question)        # playback started: it wasn't really answered
            return
        kodi.log("Asked %d, answer: %s" % (question, "fix it" if answer else "not now"), level=KodiLogLevel.INFO)
        if answer:
            how = "setup" if question == Question.SET_UP else "setup,fix"
            xbmc.executebuiltin("RunScript(%s,%s)" % (kodi.addon_id, how))

    def _say(self, message_id: int) -> None:
        if not self.kodi.get_err_not_inform:
            self.kodi.notify_problem(message_id)        # once per Kodi start, never during a video

    def _quietly(self, setter, value) -> None:
        self.ignore_settings_until = self.clock() + 15
        setter(value)


class _Monitor(xbmc.Monitor):
    def __init__(self, service: WeatherService):
        super().__init__()
        self.service = service

    def onSettingsChanged(self):
        self.service.settings_changed()


def run_service(tick_seconds: float = 5) -> None:
    service = WeatherService()
    monitor = _Monitor(service)
    reported = set()
    service.kodi.log("Weather service started", level=KodiLogLevel.INFO)
    try:
        while not monitor.waitForAbort(tick_seconds):
            try:
                service.tick()
            except Exception:
                # never let the service die - but don't fill the log with the same story every few seconds
                story = traceback.format_exc()
                if story not in reported:
                    reported.add(story)
                    service.kodi.log("Unexpected problem in the weather service, please report it with this log:\n"
                                     + story, level=KodiLogLevel.ERROR)
                service.next_check = service.clock() + service.RECHECK_MAX
                service.question = None
    finally:
        service.kodi.service_stopped()
