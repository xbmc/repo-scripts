import traceback

import xbmc

if __name__ == '__main__':
    try:
        # keeps the weather working in the background: quiet fixes, and a question only at a good moment
        from plugin._service import run_service
        run_service()
    except Exception:
        xbmc.log("[weather.ha] The weather service stopped, please report it with this log:\n"
                 + traceback.format_exc(), xbmc.LOGERROR)
