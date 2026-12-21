"""First-run setup wizard (Custom_1134_SetupWizard.xml), 2026-10-15.

Replaces the old chain of first-run prompts (1133 style chooser, check_widgets / install_extras /
migrate_v2 yesno boxes). The window only collects choices into Home window properties; this module
does the navigation (so hidden steps are skipped) and applies everything on Finish, with one reload.

    action=setup_wizard&cmd=open[&rerun=1]   detect what to offer, reset choices, open 1134
    action=setup_wizard&cmd=choose&value=N   store choice N for the current step, go to the next step
    action=setup_wizard&cmd=toggle&value=N   switch card N of the current step (Comfort, First steps)
    action=setup_wizard&cmd=resume           back to the Language step after Kodi reloaded the skin in the new language
    action=setup_wizard&cmd=next | cmd=back  move without choosing (Skip / Back)
    action=setup_wizard&cmd=finish           apply the choices (also run, cancelled=1, when the window
                                             is closed early, so nothing re-prompts)
    action=setup_wizard&cmd=guide            after the reload: offer the user guide
"""
import re

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib import apply_template
from resources.lib import home_style
from resources.lib import lane
from resources.lib import preset_manager
from resources.lib import wizard_more as more
from resources.lib.texts import T

LOG = "[Madnox Wizard]"
WIN = xbmcgui.Window(10000)
P = "Madnox.Wiz."
WINDOW_ID = 1134

# Step numbers match the groups in Custom_1134_SetupWizard.xml
WELCOME, STYLE, STARTUP, MENUS, WIDGETS, EXTRAS, IMPORT, DONE = range(1, 9)
# Home style (Hub Home, 2026-10-22): numbered last so no Sel id moved, shown right after Style
HOME = 9
# 2026-12-14: Language comes first; Comfort and First steps are switches (properties Tog<step>_<card>), not one choice
LANGUAGE, COMFORT, SAVER, FIRST = 10, 11, 12, 13

DONE_FLAGS = ("Madnox.Settings.Initialized", "Madnox.StyleChosen", "madnox.extrasinstalled", "Madnox.SetupDone")
# Skin Shortcuts v3 only. Never set on Omega: they travel with the profile to Kodi 22, where Home would then skip
# offering the old menus (migrate_v2) and the default widgets (check_widgets)
DONE_FLAGS_V3 = ("Madnox_V2Menus_Checked", "Madnox_Widgets_Initialized")

_MODERN_INCLUDE = "special://skin/16x9/Includes_CustomSelect.xml"
# Madnox Tools (KittmasterRepo only): extras, and everything that changes Skin Shortcuts' saved menus
TOOLS = "script.madnox.tools"


def _log(msg, level=xbmc.LOGINFO):
    xbmc.log(f"{LOG} {msg}", level)


def _get(key):
    return WIN.getProperty(P + key)


def _set(key, value):
    WIN.setProperty(P + key, str(value))


def _cond(c):
    return xbmc.getCondVisibility(c)


def _steps():
    """The steps shown this run, in order."""
    steps = [LANGUAGE, WELCOME, STYLE]
    if _get("HasHub") == "1":
        steps.append(HOME)
    steps.append(STARTUP)
    # Menus + Widgets write Skin Shortcuts' saved menus: Madnox Tools does that (KittmasterRepo only), not the helper
    tools = _get("Tools") == "1"
    if tools and _get("HasOmegaMenus") == "1":
        steps.append(MENUS)
    # Not after "Restore them": the restored menus bring their own widgets, so this choice would do nothing
    restoring = _get("HasOmegaMenus") == "1" and _get(f"Sel{MENUS}") == "1"
    if tools and not restoring and _get("IsV3") == "1" and (_get("Rerun") == "1" or _get("First") == "1"
                                                            or _get("HasWidgets") != "1"):
        steps.append(WIDGETS)
    steps += [COMFORT, SAVER]
    # Extras step only with Madnox Tools installed (the installer is not part of the helper in Kodi's repo)
    if _cond("System.AddonIsEnabled(script.madnox.tools)"):
        steps.append(EXTRAS)
    if _get("HasImport") == "1":
        steps.append(IMPORT)
    steps += [FIRST, DONE]
    return steps


def _go(step):
    steps = _steps()
    _set("Step", step)
    _set("StepNum", steps.index(step) + 1)
    _set("StepCount", len(steps))
    if step == DONE:
        _set("Summary", _summary())
    _focus(step)


def _focus(step):
    # Style has the four Look cards (51-54), these others three cards each; every other step starts on 21
    first = {STARTUP: 31, STYLE: 51, HOME: 61, LANGUAGE: 71, COMFORT: 81, SAVER: 91, FIRST: 101}.get(step, 21)
    xbmc.executebuiltin(f"SetFocus({first})")


def _show(step):
    """Open the window on a step. The window's own default (21) is hidden on most steps, so focus once it is up."""
    _go(step)
    xbmc.executebuiltin(f"ActivateWindow({WINDOW_ID})")  # no wait: that would last until the window closes
    for _ in range(20):
        if _cond(f"Window.IsActive({WINDOW_ID})"):
            break
        xbmc.sleep(100)
    xbmc.sleep(150)
    _focus(step)


def _language_card():
    _set("Region", more.setting("locale.country") or "")
    _set("LangText", T(32568, len(more.languages())))


def _language(value):
    """The Language step: card 1 goes on, 2 = another language (Kodi reloads the skin), 3 = another region."""
    if value == "1":
        _move(1)
        return
    if value == "3":
        more.pick_region()
        _language_card()
        return
    pack = more.pick_language()
    if not pack:
        _focus(LANGUAGE)
        return
    region = more.setting("locale.country") or ""
    # The texts only change when the skin reloads, and Kodi holds that back while this window is open. So close it:
    # "Finished" keeps that from counting as closed early.
    # The alarm has the name Home.xml uses for the first run, so only one of the two can fire; both end up in _resume.
    _set("Finished", "1")
    _set("Resume", "1")
    _set("OldRegion", region)
    xbmc.executebuiltin("AlarmClock(MadnoxSetupWizard,RunScript(script.skin.madnox,action=setup_wizard,cmd=resume),00:00:06,true,false)")
    xbmc.executebuiltin(f"Dialog.Close({WINDOW_ID},true)")
    xbmc.sleep(500)
    if more.set_setting("locale.language", pack):
        more.font_for(pack)
    _log(f"language now {more.setting('locale.language')}")
    xbmc.executebuiltin("ReloadSkin()")


def _resume():
    if _get("Resume") != "1":
        return
    WIN.clearProperty(P + "Resume")
    more.pick_region(after_language=True, before=_get("OldRegion"))
    WIN.clearProperty(P + "Finished")
    _language_card()
    _set("SaverNow", more.saver_name())
    _show(LANGUAGE)


def _toggle(params):
    key = f"Tog{_get('Step')}_{params.get('value', '')}"
    _set(key, "0" if _get(key) == "1" else "1")


def _on(step):
    return [_get(f"Tog{step}_{n}") == "1" for n in (1, 2, 3)]


def _move(delta):
    steps = _steps()
    cur = int(_get("Step") or LANGUAGE)
    i = steps.index(cur) if cur in steps else 0
    _go(steps[max(0, min(len(steps) - 1, i + delta))])


def _modern_settings():
    """Every bool the Style page's Modern master switches on (parsed from ModernMasterOnclicks, so
    the wizard never drifts from the Style page)."""
    path = xbmcvfs.translatePath(_MODERN_INCLUDE)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    block = re.search(r'<include name="ModernMasterOnclicks">(.*?)</include>', text, re.S)
    if not block:
        return []
    return re.findall(r'condition="!\$EXP\[ModernAllOn\]">Skin\.SetBool\(([^)]+)\)', block.group(1))


def _look(sel):
    """The Look for Style card sel (1-4, same order as resources/looks), or None."""
    looks = preset_manager._list_looks()
    try:
        return looks[int(sel) - 1]
    except (ValueError, IndexError):
        return None


def _style_sel():
    """The Style card to apply. Re-run + Keep my settings: only when picked, because Sel2 starts on plain Classic / Modern
    (ring only) and Skip would otherwise replace Cinematic, Minimal or the user's own mix."""
    if _get("Rerun") == "1" and _get("Sel1") != "2" and _get("StyleChosen") != "1":
        return ""
    return _get("Sel2")


def _summary():
    yes = "[COLOR FF66BB66]✓[/COLOR]"
    lines = []
    if _get("Rerun") == "1":
        lines.append(f"{yes} {xbmc.getLocalizedString(31999 if _get('Sel1') == '2' else 31997)}")
    look = _look(_style_sel())
    if look:
        lines.append(f"{yes} {xbmc.getLocalizedString(31799)}: {look[1]}")
    if HOME in _steps() and _get("HomeChosen") == "1" and _get("Sel9") in ("1", "2", "3"):
        lines.append(f"{yes} {xbmc.getLocalizedString(31712)}: "
                     f"{xbmc.getLocalizedString(home_style.LABELS[int(_get('Sel9'))])}")
    startup = {"1": 31015, "2": 31022, "3": 31024}.get(_get("Sel3"))
    if startup:
        lines.append(f"{yes} {xbmc.getLocalizedString(31987)}: {xbmc.getLocalizedString(startup)}")
    if MENUS in _steps() and _get("Sel4") == "1":
        lines.append(f"{yes} {T(32453)}")
    if WIDGETS in _steps() and _get("Sel5") == "1":
        lines.append(f"{yes} {T(32466)}")
    names = [T(i) for i, on in zip((32574, 32576, 32578), _on(COMFORT)) if on]
    if _get(f"Sel{SAVER}") == "1":
        minutes = _get("SaverMinutes")
        names.append("Madnox Ambient" + (f" ({xbmc.getLocalizedString(14044).replace('{0:d}', minutes)})" if minutes else ""))
    elif _get(f"Sel{SAVER}") == "3":
        names.append(T(32584))
    if names:
        lines.append(f"{yes} {', '.join(names)}")
    if _get("Sel6") == "1":
        lines.append(f"{yes} {xbmc.getLocalizedString(31067)}")
    if IMPORT in _steps() and _get("Sel7") == "1":
        lines.append(f"{yes} {xbmc.getLocalizedString(31851)}: {_get('ImportName')}")
    if any(_on(FIRST)):
        lines.append(f"{yes} {T(32587)}: {', '.join(x for x, on in zip((T(32590), xbmc.getLocalizedString(31847), T(32397)), _on(FIRST)) if on)}")
    return "[CR]".join(lines)


def _dev():
    return _cond("Skin.HasSetting(Madnox.DevMode)")


def _open(params):
    # First run: Home starts this again after the language change reloaded the skin
    if _get("Resume") == "1":
        _resume()
        return
    rerun = params.get("rerun") == "1"
    # Dev mode (Madnox Tools dev_snapshot.py): snapshot first so the run can be undone; first=1 simulates a first run
    first = _dev() and params.get("first") == "1"
    _set("First", "1" if first else "0")
    WIN.clearProperty(P + "Dev")
    WIN.clearProperty(P + "DevSnap")
    tools = _cond(f"System.AddonIsEnabled({TOOLS})")
    _set("Tools", "1" if tools else "0")
    if _dev() and tools:
        # dev mode lives in Madnox Tools (its snapshots restore Skin Shortcuts files); it publishes the name
        snap = params.get("snap")
        if not snap:
            WIN.clearProperty("Madnox.Tools.LastSnap")
            xbmc.executebuiltin(f"RunScript({TOOLS},action=dev,cmd=snapshot,label=before wizard,publish=1)", True)
            snap = WIN.getProperty("Madnox.Tools.LastSnap")
        if snap:
            _set("Dev", "DEV · snapshot saved")
            _set("DevSnap", snap)
    for k in ("Sel1", "Sel2", "Sel3", "Sel4", "Sel5", "Sel6", "Sel7", "Sel9", "Sel12", "StyleChosen", "HomeChosen", "Finished", "Summary",
              "SaverMinutes", "OldRegion"):
        WIN.clearProperty(P + k)
    # Import step (item 16): only when a supported skin's saved settings are in this Kodi
    from resources.lib import skin_import
    found = skin_import.available()
    _set("HasImport", "1" if found else "0")
    _set("ImportName", ", ".join(found))
    _set("Rerun", "1" if rerun else "0")
    # Menus + Widgets steps are Skin Shortcuts v3 only (the Omega lane runs v2): resources/lib/lane.py
    is_v3 = lane.is_v3()
    _set("IsV3", "1" if is_v3 else "0")
    # What Skin Shortcuts already holds: Madnox Tools looks (the helper never reads Skin Shortcuts' files)
    WIN.clearProperty("Madnox.Tools.HasOmegaMenus")
    WIN.clearProperty("Madnox.Tools.HasWidgets")
    if tools:
        xbmc.executebuiltin(f"RunScript({TOOLS},action=menus,cmd=probe)", True)
    _set("HasOmegaMenus", "1" if WIN.getProperty("Madnox.Tools.HasOmegaMenus") == "1" else "0")
    _set("HasWidgets", "1" if WIN.getProperty("Madnox.Tools.HasWidgets") == "1" else "0")
    # Preselect the current state (only shown as the ring; nothing applies until Finish)
    _set("Sel2", "2" if _cond("Skin.HasSetting(SettingsModern)") else "1")
    _set("HasHub", "1" if home_style.has_hub() else "0")
    _set("Sel9", home_style.current())
    if rerun:
        if not _cond("String.IsEmpty(Skin.String(IntroVideoSelectStartupValue))"):
            _set("Sel3", "1")
        elif _cond("Skin.HasSetting(startuplogoshowonstart)"):
            _set("Sel3", "2")
        else:
            _set("Sel3", "3")
    # New steps: the switches show what is on now, the cards what is set now
    for n, on in enumerate(more.comfort_now(), 1):
        _set(f"Tog{COMFORT}_{n}", "1" if on else "0")
        _set(f"Tog{FIRST}_{n}", "0")
    _set("SaverNow", more.saver_name())
    _language_card()
    _show(LANGUAGE)


def _choose(params):
    step = int(_get("Step") or LANGUAGE)
    value = params.get("value", "")
    if step == LANGUAGE:
        _language(value)
        return
    if step == DONE:
        _finish({})
        return
    _set(f"Sel{step}", value)
    if step == STYLE:
        _set("StyleChosen", "1")
    if step == HOME:
        _set("HomeChosen", "1")  # Sel9 starts as the current style (ring only): Skip must not override the Look
    if step == SAVER and value == "1":
        minutes = more.pick_saver_minutes()
        if not minutes:
            WIN.clearProperty(f"{P}Sel{SAVER}")
            return
        _set("SaverMinutes", minutes)
    if step == STARTUP and value == "1":
        # Intro video: the normal picker (Custom_1110) sets Skin.String(IntroVideoSelectStartupValue)
        xbmc.executebuiltin(f"SetProperty(CustomSelect,{xbmc.getLocalizedString(31474)},home)")
        xbmc.executebuiltin("ActivateWindow(1110)")
    _move(1)


def _finish(params):
    if _get("Finished") == "1":
        return
    _set("Finished", "1")
    cancelled = params.get("cancelled") == "1"
    first_run = _get("First") == "1" or not _cond("Skin.HasSetting(Madnox.Settings.Initialized)")
    steps = _steps()
    sel = {s: _get(f"Sel{s}") for s in steps}
    sel[STYLE] = _style_sel()
    _log(f"finish (cancelled={cancelled}, first_run={first_run}, choices={sel})")

    xbmc.executebuiltin(f"Dialog.Close({WINDOW_ID},true)")

    # 1. Defaults: always on a first run (it used to run silently), on a re-run only when asked
    if first_run or (not cancelled and sel.get(WELCOME) == "2"):
        # the template lists the intro video (empty): keep the one the Startup step's picker just set
        from resources.lib.gui_labels import info
        intro = info("Skin.String(IntroVideoSelectStartupValue)") if not cancelled and sel.get(STARTUP) == "1" else ""
        apply_template.run({"reload": "0"})
        if intro:
            from resources.lib.skin_settings import _esc
            xbmc.executebuiltin(f"Skin.SetString(IntroVideoSelectStartupValue,{_esc(intro)})")

    if not cancelled:
        # 2. Style = a Look (3f). A re-run saves the auto-backup first (Advanced > Preset manager)
        look = _look(sel.get(STYLE))
        if look:
            if not first_run:
                preset_manager._auto_backup()
            preset_manager._apply_partial({k: (v[0], v[1]) for k, v in look[3].items()})
            _log(f"look {look[1]} applied ({len(look[3])} settings)")
        elif sel.get(STYLE):
            # no look files: the old Classic / Modern switch
            modern = sel.get(STYLE) != "1"
            for setting in _modern_settings():
                xbmc.executebuiltin(f"Skin.SetBool({setting})" if modern else f"Skin.Reset({setting})")
        xbmc.executebuiltin("ClearProperty(VertSubOpen,Home)")

        # 2a. Home style after the Look (a Look sets MainMenuModern); the one reload comes at the end
        if HOME in steps and _get("HomeChosen") == "1" and sel.get(HOME) in ("1", "2", "3"):
            home_style.apply(sel[HOME], reload=False)

        # 2b. Import from another skin (item 16): after the Look so its colours win; its own pick + checklist
        if IMPORT in steps and sel.get(IMPORT) == "1":
            from resources.lib import skin_import
            # a re-run that applied a Look already saved the auto-backup from before the wizard; keep that one
            skin_import.run({"reload": "0", "backup": "0" if look and not first_run else "1"})

        # 3. Startup (intro video string is already set by the picker)
        startup = sel.get(STARTUP)
        if startup in ("2", "3"):
            xbmc.executebuiltin("Skin.Reset(IntroVideoSelectStartupValue)")
            xbmc.executebuiltin("Skin.SetBool(startuplogoshowonstart)" if startup == "2"
                                else "Skin.Reset(startuplogoshowonstart)")

        # 3b. Comfort switches, screensaver (a Kodi setting); First steps wait until the skin has reloaded
        more.apply_comfort(*_on(COMFORT))
        more.apply_saver(sel.get(SAVER), _get("SaverMinutes"))
        later = ".".join(str(n) for n, on in enumerate(_on(FIRST), 1) if on)
        if later:
            xbmc.executebuiltin(f"Skin.SetString({more.FIRST_STEPS},{later})")

        # 4./5. Menus win over default widgets (both write the same userdata file). Madnox Tools does both: the
        # helper never changes Skin Shortcuts' saved menus (xbmc/repo-scripts#3034). The steps only show with Tools.
        if MENUS in steps and sel.get(MENUS) == "1":
            xbmc.executebuiltin(f"RunScript({TOOLS},action=migrate_v2,confirmed=1)", True)
        elif WIDGETS in steps and sel.get(WIDGETS) == "1":
            xbmc.executebuiltin(f"RunScript({TOOLS},action=check_widgets,confirmed=1,force=1)", True)

    # Closed early with old Omega menus waiting: leave that flag unset, so Home still asks about them after the reload
    keep_offer = cancelled and MENUS in steps
    for flag in DONE_FLAGS + (DONE_FLAGS_V3 if lane.is_v3() else ()):
        if not (keep_offer and flag == "Madnox_V2Menus_Checked"):
            xbmc.executebuiltin(f"Skin.SetBool({flag})")

    # Dev mode: after the reload, Home asks Keep / Restore (Madnox Tools dev_snapshot.py cmd=ask). Home properties
    # survive ReloadSkin.
    if not cancelled and _dev() and _get("DevSnap"):
        WIN.setProperty("Madnox.DevAskRestore", _get("DevSnap"))
        # The reload returns to whatever window was open (often Skin settings, not Home): an alarm survives ReloadSkin
        xbmc.executebuiltin(f"AlarmClock(MadnoxDevAsk,RunScript({TOOLS},action=dev,cmd=ask),00:00:05,true,true)")

    # 6. Extras last: it shows its own progress dialog (and may offer to close Kodi)
    if not cancelled and sel.get(EXTRAS) == "1" and _dev():
        # Dev mode: add-ons are the one thing a snapshot can't undo, so only report
        _log("dev mode: extras dry run, nothing installed")
        xbmc.executebuiltin('Notification(Madnox dev,Extras dry run: nothing installed,5000)')
    elif not cancelled and sel.get(EXTRAS) == "1" and _cond("System.AddonIsEnabled(script.madnox.tools)"):
        # The extras installer lives in Madnox Tools (KittmasterRepo only, not in Kodi's repo). Run it in-line
        # (the wait flag): it shows its own progress dialog and may offer to close Kodi
        xbmc.executebuiltin("RunScript(script.madnox.tools,action=install_extras,confirmed=1)", True)

    # 7. User guide: asked after the reload (an alarm survives ReloadSkin), so the chosen Home style is already
    # behind the question and not the old one
    if not cancelled:
        xbmc.executebuiltin("AlarmClock(MadnoxGuideAsk,RunScript(script.skin.madnox,action=setup_wizard,cmd=guide),"
                            "00:00:04,true,false)")

    xbmc.executebuiltin("Dialog.Close(all,true)")
    xbmc.executebuiltin("ReloadSkin()")


def _guide():
    """Offer the user guide once the reloaded skin has settled: Skin Shortcuts may still build and reload once more."""
    monitor = xbmc.Monitor()
    quiet = 0
    for _ in range(60):
        busy = (WIN.getProperty("skinshortcuts-isbuilding") or WIN.getProperty("skinshortcuts-isrunning")
                or _cond("System.HasActiveModalDialog"))
        quiet = 0 if busy else quiet + 1
        if quiet >= 4:
            break
        if monitor.waitForAbort(0.5):
            return
    else:
        _log("guide question skipped: the screen stayed busy")
        return
    more.first_steps()
    if _cond("Skin.HasSetting(KidsMode)"):
        return  # Kids mode was just set up and reloads the skin
    strings = xbmcaddon.Addon("resource.images.madnox.strings").getLocalizedString
    if xbmcgui.Dialog().yesno(xbmc.getLocalizedString(10043), strings(32430) or "Open the Madnox user guide now?"):
        xbmc.executebuiltin("RunScript(script.skin.madnox,action=help,chapter=firstrun)")


def run(params=None):
    params = params or {}
    cmd = params.get("cmd", "open")
    if cmd == "open":
        _open(params)
    elif cmd == "choose":
        _choose(params)
    elif cmd == "toggle":
        _toggle(params)
    elif cmd == "resume":
        _resume()
    elif cmd == "next":
        _move(1)
    elif cmd == "back":
        _move(-1)
    elif cmd == "finish":
        _finish(params)
    elif cmd == "guide":
        _guide()
    elif cmd == "first_steps":
        # Madnox Tools (script.madnox.tools) runs this after its guided repository step
        more.first_steps()
