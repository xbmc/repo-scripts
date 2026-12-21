"""Setup wizard: language, region, screensaver, comfort switches and first steps (2026-12-14).

setup_wizard.py owns the window and the order of the steps; this module does the Kodi side of the newer ones.
Everything here happens only after the user picked it in the wizard.
"""
import json
import os
import re

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib.texts import S, T, toast

PACK = "resource.language."
SAVER_ID = "screensaver.madnox"
SAVER_MINUTES = (1, 2, 3, 5, 10, 15, 20, 30, 45, 60)
FIRST_STEPS = "Madnox.FirstSteps"   # Skin string: survives the reload, and a Kodi restart asked for by the extras

# Language codes Madnox is translated into: own name, English name (Kodi's own list shows only the English one)
NAMES = {
    "af_za": ("Afrikaans", "Afrikaans"), "am_et": ("አማርኛ", "Amharic"), "ar_sa": ("العربية", "Arabic"),
    "ast_es": ("Asturianu", "Asturian"), "az_az": ("Azərbaycanca", "Azerbaijani"), "be_by": ("Беларуская", "Belarusian"),
    "bg_bg": ("Български", "Bulgarian"), "bs_ba": ("Bosanski", "Bosnian"), "ca_es": ("Català", "Catalan"),
    "cs_cz": ("Čeština", "Czech"), "cy_gb": ("Cymraeg", "Welsh"), "da_dk": ("Dansk", "Danish"),
    "de_de": ("Deutsch", "German"), "el_gr": ("Ελληνικά", "Greek"), "en_au": ("English (Australia)", ""),
    "en_gb": ("English (UK)", ""), "en_nz": ("English (New Zealand)", ""), "en_us": ("English (US)", ""),
    "eo": ("Esperanto", "Esperanto"), "es_ar": ("Español (Argentina)", "Spanish"), "es_es": ("Español", "Spanish"),
    "es_mx": ("Español (México)", "Spanish"), "et_ee": ("Eesti", "Estonian"), "eu_es": ("Euskara", "Basque"),
    "fa_af": ("دری", "Persian, Afghanistan"), "fa_ir": ("فارسی", "Persian"), "fi_fi": ("Suomi", "Finnish"),
    "fil": ("Filipino", "Filipino"), "fo_fo": ("Føroyskt", "Faroese"), "fr_ca": ("Français (Canada)", "French"),
    "fr_fr": ("Français", "French"), "gl_es": ("Galego", "Galician"), "he_il": ("עברית", "Hebrew"),
    "hi_in": ("हिन्दी", "Hindi"), "hr_hr": ("Hrvatski", "Croatian"), "hu_hu": ("Magyar", "Hungarian"),
    "hy_am": ("Հայերեն", "Armenian"), "id_id": ("Bahasa Indonesia", "Indonesian"), "is_is": ("Íslenska", "Icelandic"),
    "it_it": ("Italiano", "Italian"), "ja_jp": ("日本語", "Japanese"), "kn_in": ("ಕನ್ನಡ", "Kannada"),
    "ko_kr": ("한국어", "Korean"), "lt_lt": ("Lietuvių", "Lithuanian"), "lv_lv": ("Latviešu", "Latvian"),
    "mi": ("Te reo Māori", "Maori"), "mk_mk": ("Македонски", "Macedonian"), "ml_in": ("മലയാളം", "Malayalam"),
    "mn_mn": ("Монгол", "Mongolian"), "ms_my": ("Bahasa Melayu", "Malay"), "mt_mt": ("Malti", "Maltese"),
    "my_mm": ("မြန်မာ", "Burmese"), "nb_no": ("Norsk", "Norwegian"), "nl_nl": ("Nederlands", "Dutch"),
    "pl_pl": ("Polski", "Polish"), "pt_br": ("Português (Brasil)", "Portuguese"), "pt_pt": ("Português", "Portuguese"),
    "ro_ro": ("Română", "Romanian"), "ru_ru": ("Русский", "Russian"), "si_lk": ("සිංහල", "Sinhala"),
    "sk_sk": ("Slovenčina", "Slovak"), "sl_si": ("Slovenščina", "Slovenian"), "sq_al": ("Shqip", "Albanian"),
    "sr_rs": ("Српски", "Serbian"), "sr_rs@latin": ("Srpski (latinica)", "Serbian"), "sv_se": ("Svenska", "Swedish"),
    "szl": ("Ślōnski", "Silesian"), "ta_in": ("தமிழ்", "Tamil"), "te_in": ("తెలుగు", "Telugu"), "tg_tj": ("Тоҷикӣ", "Tajik"),
    "th_th": ("ไทย", "Thai"), "tr_tr": ("Türkçe", "Turkish"), "uk_ua": ("Українська", "Ukrainian"),
    "uz_uz": ("Oʻzbekcha", "Uzbek"), "vi_vn": ("Tiếng Việt", "Vietnamese"), "zh_cn": ("简体中文", "Chinese, simplified"),
    "zh_tw": ("繁體中文", "Chinese, traditional"),
}

# The normal fonts (or the Home menu's Bebas Neue) lack letters for these (checked against our texts, 2026-12-14).
# "Noto Sans World" ships with the skin; Chinese, Japanese and Korean need the big Arial that Kodi itself has.
WORLD_SET = "Noto Sans World"
ARIAL_SET = "Arial (Unicode)"
FONT_SETS = {c: WORLD_SET for c in ("am_et", "ar_sa", "az_az", "fa_af", "fa_ir", "he_il", "hi_in", "hy_am", "kn_in", "ml_in", "mn_mn", "my_mm",
                                    "si_lk", "ta_in", "te_in", "tg_tj", "th_th", "uz_uz", "vi_vn")}
FONT_SETS.update({c: ARIAL_SET for c in ("ja_jp", "ko_kr", "zh_cn", "zh_tw")})
FONT_FLAG = "Madnox.FontForLanguage"
# The region offered first after a change is the first one in the language pack (its home country), except for these.
# Kodi itself takes the first by alphabet: Australia for every English.
LIKELY_REGION = {"de_de": "Deutschland", "en_gb": "UK (24h)", "en_au": "Australia (12h)"}


def _log(msg):
    xbmc.log(f"[Madnox Wizard] {msg}", xbmc.LOGINFO)


def _rpc(method, params):
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))).get("result")
    except ValueError:
        return None


def setting(key):
    return (_rpc("Settings.GetSettingValue", {"setting": key}) or {}).get("value")


def set_setting(key, value):
    return _rpc("Settings.SetSettingValue", {"setting": key, "value": value}) is True


def _cond(c):
    return xbmc.getCondVisibility(c)


# ---------------------------------------------------------------- language and region

def languages():
    """[(code, label)], English first (Kodi starts in it), then by own name. Only languages this skin has a folder for."""
    folder = xbmcvfs.translatePath("special://skin/language/")
    codes = [c for c in NAMES if os.path.isdir(os.path.join(folder, PACK + c))]
    codes.sort(key=lambda c: (not c.startswith("en_"), NAMES[c][1] or NAMES[c][0], NAMES[c][0]))
    font = setting("lookandfeel.font") or ""

    def label(c):
        own, english = NAMES[c]
        if english in ("", own):
            return own
        need = FONT_SETS.get(c)
        readable = not need or c in ("mn_mn", "tg_tj", "vi_vn") or font.startswith(need)
        return f"{english} - {own}" if readable else english
    return [(c, label(c)) for c in codes]


def font_for(pack):
    """Choose a font that has the letters of the new language; back to the normal one when the wizard had changed it."""
    font = setting("lookandfeel.font") or ""
    need = FONT_SETS.get(pack[len(PACK):])
    if need:
        if not font.startswith(need) and set_setting("lookandfeel.font", need):
            xbmc.executebuiltin(f"Skin.SetBool({FONT_FLAG})")
    elif _cond(f"Skin.HasSetting({FONT_FLAG})"):
        if font.startswith((WORLD_SET, ARIAL_SET)):
            set_setting("lookandfeel.font", "Default")
        xbmc.executebuiltin(f"Skin.Reset({FONT_FLAG})")


def pick_language():
    """Ask for a language and get its pack. Returns the pack id to switch to, or None (cancelled, same, not installed)."""
    items = languages()
    now = setting("locale.language") or PACK + "en_gb"
    cur = next((i for i, x in enumerate(items) if PACK + x[0] == now), 0)
    i = xbmcgui.Dialog().select(T(32564), [x[1] for x in items], preselect=cur)
    if i < 0 or PACK + items[i][0] == now:
        return None
    pack = PACK + items[i][0]
    if not _cond(f"System.HasAddon({pack})"):
        # Kodi asks its own question and shows the progress
        xbmc.executebuiltin(f"InstallAddon({pack})", True)
        monitor = xbmc.Monitor()
        for _ in range(10):
            if _cond(f"System.HasAddon({pack})") or monitor.waitForAbort(0.5):
                break
        else:
            toast(S(248), T(32599))
            return None
    return pack


def regions():
    """The regions of the current language, as Kodi offers them."""
    found = _rpc("Settings.GetSettings", {"level": "expert", "filter": {"section": "interface", "category": "regional"}}) or {}
    for s in found.get("settings", []):
        if s.get("id") == "locale.country":
            return [o.get("value") for o in s.get("options") or [] if o.get("value")]
    return []


def home_region(pack):
    """The first region named in the language pack."""
    for root in ("special://home/addons/", "special://xbmc/addons/"):
        path = f"{root}{pack}/resources/langinfo.xml"
        if xbmcvfs.exists(path):
            with xbmcvfs.File(path) as f:
                m = re.search(r'<region\s[^>]*?name="([^"]+)"', f.read())
            return m.group(1) if m else ""
    return ""


def pick_region(after_language=False, before=""):
    """after_language: say nothing when the language has only one region. before = the region before the change."""
    items = regions()
    now = setting("locale.country")
    if len(items) < 2:
        if not after_language:
            toast(S(20026), now or "")
        return
    start = now
    if after_language:
        pack = setting("locale.language") or ""
        likely = LIKELY_REGION.get(pack[len(PACK):])
        if not likely and pack.endswith("_in"):   # the Indian packs start with the USA
            likely = next((x for x in items if x.startswith("India")), None)
        likely = likely or home_region(pack)
        start = likely if likely in items else before if before in items else now
    i = xbmcgui.Dialog().select(T(32598), items, preselect=items.index(start) if start in items else 0)
    if i >= 0:
        set_setting("locale.country", items[i])
    elif after_language and start in items:
        set_setting("locale.country", start)


# ---------------------------------------------------------------- screensaver

def saver_name():
    mode = setting("screensaver.mode")
    if not mode:
        return T(32584)
    return xbmc.getInfoLabel(f"System.AddonTitle({mode})") or mode


def pick_saver_minutes():
    now = setting("screensaver.time")
    label = S(14044)
    names = [label.replace("{0:d}", str(m)) for m in SAVER_MINUTES]
    start = SAVER_MINUTES.index(now) if now in SAVER_MINUTES else SAVER_MINUTES.index(3)
    i = xbmcgui.Dialog().select(T(32586), names, preselect=start)
    return SAVER_MINUTES[i] if i >= 0 else 0


def apply_saver(choice, minutes):
    if choice == "1" and _cond(f"System.HasAddon({SAVER_ID})"):
        set_setting("screensaver.mode", SAVER_ID)
        if minutes:
            set_setting("screensaver.time", int(minutes))
    elif choice == "3":
        set_setting("screensaver.mode", "")


# ---------------------------------------------------------------- comfort switches

def comfort_now():
    """Which of the three cards is on now."""
    return (bool(xbmc.getInfoLabel("Skin.String(SpoilerGuard)")), bool(xbmc.getInfoLabel("Skin.String(Motion)")),
            _cond("Skin.HasSetting(TrailersDisabled)"))


def apply_comfort(spoilers, motion, trailers):
    """Only what differs: a finer choice made in Skin settings (Hide instead of Blur, No motion) stays as it is."""
    now = comfort_now()
    if spoilers != now[0]:
        xbmc.executebuiltin("Skin.SetString(SpoilerGuard,blur)" if spoilers else "Skin.Reset(SpoilerGuard)")
        # after the reload: guard what is in the library, or take the pictures away again
        xbmc.executebuiltin("AlarmClock(MadnoxSpoilerScan,RunScript(script.skin.madnox,action=spoiler_scan,clear=1),00:00:10,silent)")
    if motion != now[1]:
        xbmc.executebuiltin("Skin.SetString(Motion,reduced)" if motion else "Skin.Reset(Motion)")
    if trailers != now[2]:
        xbmc.executebuiltin("Skin.SetBool(TrailersDisabled)" if trailers else "Skin.Reset(TrailersDisabled)")


# ---------------------------------------------------------------- first steps, after the reload

def _until_back(window):
    """Wait until the user has left a Kodi window and everything it opened."""
    monitor = xbmc.Monitor()
    if monitor.waitForAbort(1.5):
        return False
    quiet = 0
    while quiet < 3:
        quiet = 0 if _cond(f"Window.IsActive({window}) | System.HasActiveModalDialog") else quiet + 1
        if monitor.waitForAbort(0.4):
            return False
    return True


def first_steps():
    """Open what was ticked on the First steps card, one by one. Runs once: the list is cleared first."""
    todo = xbmc.getInfoLabel(f"Skin.String({FIRST_STEPS})").split(".")
    xbmc.executebuiltin(f"Skin.Reset({FIRST_STEPS})")
    if todo == [""]:
        return
    _log(f"first steps: {todo}")
    dialog = xbmcgui.Dialog()
    if "1" in todo:
        dialog.ok(T(32590), T(32596, S(999)))
        xbmc.executebuiltin("ActivateWindow(videos,sources://video/,return)")
        if not _until_back("videos"):
            return
    if "2" in todo:
        dialog.ok(S(31847), T(32597))
        xbmc.executebuiltin("ActivateWindow(servicesettings,weather)")
        if not _until_back("servicesettings"):
            return
    # Last: it reloads the skin (and asks for the PIN itself)
    if "3" in todo and not _cond("Skin.HasSetting(KidsMode)"):
        from resources.lib import kids_mode
        kids_mode.run({"action": "kids_toggle"})
