import sys
import traceback

import xbmc

if __name__ == '__main__':
    try:
        if len(sys.argv) > 1 and sys.argv[1] == "setup":
            # the "Set up / fix weather" button: RunScript(weather.ha,setup)
            # the service's "Fix it" answer:      RunScript(weather.ha,setup,fix)
            from plugin._setup import run_setup
            run_setup(fix=sys.argv[2:3] == ["fix"])
        else:
            # Kodi asking for the weather (argv[1] is the location number)
            from plugin import KodiHomeAssistantWeatherPlugin
            KodiHomeAssistantWeatherPlugin()
    except Exception:
        # Last line of defence (e.g. a missing dependency): log it, but never show Kodi's script error dialog
        xbmc.log("[weather.ha] Unexpected problem, please report it with this log:\n" + traceback.format_exc(),
                 xbmc.LOGERROR)
