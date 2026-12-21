"""Apply skin settings through Skin.SetBool / SetString / Reset builtins (2026-12-16).

Split out of dev_snapshot.py when dev mode moved to Madnox Tools (it restores Skin Shortcuts menu files, which the
Kodi repository's helper may not touch). Used by the Preset Manager, the setup wizard and settings history.
Builtins instead of copying settings.xml back: Kodi keeps skin settings in memory and saves them itself, so a
copied file can be overwritten.
"""
import xml.etree.ElementTree as ET

import xbmc
import xbmcvfs

SKIN_SETTINGS = "special://profile/addon_data/skin.madnox/settings.xml"


def _esc(value):
    """Quote a builtin parameter when it holds a comma, bracket or quote."""
    if any(c in value for c in ',()"'):
        return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return value


def _read_settings(path):
    """{id: (type, value)} from a skin settings.xml."""
    out = {}
    try:
        for s in ET.parse(path).getroot().findall("setting"):
            sid = s.get("id")
            if sid:
                out[sid] = (s.get("type", "bool"), s.text or "")
    except (ET.ParseError, OSError) as e:
        xbmc.log(f"[Madnox] could not read {path}: {e}", xbmc.LOGERROR)
    return out


def apply_settings(snap):
    """Apply {id: (type, value)} as live skin settings; settings that exist now but not in snap are reset.
    Returns how many were reset."""
    now = _read_settings(xbmcvfs.translatePath(SKIN_SETTINGS))
    snap_ids = {k.lower() for k in snap}
    for sid in now:
        if sid.lower() not in snap_ids:
            xbmc.executebuiltin(f"Skin.Reset({sid})")
    for sid, (stype, value) in snap.items():
        if stype == "bool":
            xbmc.executebuiltin(f"Skin.SetBool({sid})" if value == "true" else f"Skin.Reset({sid})")
        elif value == "":
            xbmc.executebuiltin(f"Skin.Reset({sid})")
        else:
            xbmc.executebuiltin(f"Skin.SetString({sid},{_esc(value)})")
    return len(set(k.lower() for k in now) - snap_ids)
