import sys
import xbmc
import xbmcgui  # Added xbmcgui to interact with Kodi windows

# Core helpers
from resources.lib import apply_template
from resources.lib import color_loader
from resources.lib import core_color_helper
from resources.lib import intro_preview
from resources.lib import jump_to_letter
from resources.lib import madnox_cinema
from resources.lib import play_album_songs
from resources.lib import play_all_music_videos_from_container
from resources.lib import play_trailer
from resources.lib import preset_manager
from resources.lib import search_prepare
from resources.lib import whats_new
from resources.lib import process_ratings
# migrate_bgs / migrate_v2 / deploy_default_widgets / check_widgets / dev: moved to Madnox Tools (script.madnox.tools,
# KittmasterRepo only) 2026-12-16; they change Skin Shortcuts' saved menus, which this add-on may not (repo-scripts#3034)
from resources.lib import script_decrement_movie as decrement_movie
from resources.lib import script_decrement_person as decrement_person
from resources.lib import set_intro_label
from resources.lib import tmdb_helper_settingswriter as TMDb_Helper_SettingsWriter
from resources.lib import tmdb_installed_validation
from resources.lib import trailer_rolling
from resources.lib import collection_view_sync
from resources.lib import widget_label_prompt
from resources.lib import skip_parent_item
from resources.lib import lane


def get_params():
    params = {}
    current_key = None
    for arg in sys.argv[1:]:
        clean_arg = arg.strip().rstrip(',')
        if "=" in clean_arg:
            key, val = clean_arg.split("=", 1)
            current_key = key.strip().lower()
            params[current_key] = val.strip()
        elif current_key:
            params[current_key] += "," + clean_arg.strip()
            
    return params

def main():
    params = get_params()
    action = params.get("action", "").strip()
    
    if not action:
        return

    # v3-only actions never run on script.skinshortcuts 2.x (Omega lane): see resources/lib/lane.py
    if lane.blocked(action):
        return

    home_window = xbmcgui.Window(10000)
    home_window.setProperty('scriptdialog', f'script.skin.madnox ({action})')

    try:
        if action == "moon_phase":
            from resources.lib import moon_phase
            moon_phase.run()
        elif action == "play_trailer":
            play_trailer.run(params)
        elif action == "trailer_rolling":
            trailer_rolling.run()
        elif action == "play_album_songs":
            play_album_songs.run()
        elif action == "play_all_music_videos":
            play_all_music_videos_from_container.run()
        elif action == "decrement_movie":
            decrement_movie.run()
        elif action == "decrement_person":
            decrement_person.run()
        elif action == "validate_tmdb_helper":
            tmdb_installed_validation.run()
        elif action == "tmdb_widget_gate":
            tmdb_installed_validation.run_gate()
        elif action == "apply_template":
            apply_template.run()
        elif action == "intro_preview":
            intro_preview.run()
        elif action == "show_color_loader":
            color_loader.run(params)
        elif action == "write_setting":
            TMDb_Helper_SettingsWriter.run(params)
        elif action == "core_color_helper":
            core_color_helper.run(params)
        elif action == "set_intro_label":
            set_intro_label.run(params)
        elif action == "madnox_cinema":
            madnox_cinema.run(params)
        elif action == "process_ratings":
            process_ratings.run(params)
        elif action == "smsjump":
            jump_to_letter.run(params)
        elif action == "manage_presets":
            preset_manager.run()
        elif action == "looks":
            preset_manager.run_looks()
        elif action == "search_prepare":
            search_prepare.run(params)
        elif action == "url_values":
            from resources.lib import url_values
            url_values.run(params)
        elif action == "whatsnew":
            whats_new.run(params)
        elif action == "collection_view_sync":
            collection_view_sync.run(params)
        elif action == "widget_label_prompt":
            widget_label_prompt.run(params)
        elif action == "skip_parent_item":
            skip_parent_item.run(params)
        elif action == "skin_import":
            from resources.lib import skin_import
            skin_import.run(params)
        elif action == "showcase":
            from resources.lib import showcase
            showcase.run(params)
        elif action == "hub_step":
            from resources.lib import hub_step
            hub_step.run(params)
        elif action == "home_style":
            from resources.lib import home_style
            home_style.run(params)
        elif action == "setup_wizard":
            from resources.lib import setup_wizard
            setup_wizard.run(params)
        elif action == "kodi_log":
            from resources.lib import kodi_log
            kodi_log.run(params)
        elif action == "help":
            from resources.lib import help as help_window
            help_window.run(params)
        elif action == "support_pack":
            from resources.lib import support_pack
            support_pack.run(params)
        elif action == "settings_search":
            from resources.lib import settings_search
            settings_search.run(params)
        elif action == "favourites":
            from resources.lib import favourites
            favourites.run(params)
        elif action == "settings_history":
            from resources.lib import settings_history
            settings_history.run(params)
        elif action == "auto_dim":
            from resources.lib import auto_dim
            auto_dim.run(params)
        elif action == "surprise_me":
            from resources.lib import surprise_me
            surprise_me.run(params)
        elif action in ("collection_scan", "collection_clear", "collection_open", "collection_cycle"):
            from resources.lib import collection_completion
            collection_completion.run(params)
        elif action in ("spoiler_cycle", "spoiler_scan", "spoiler_watch", "spoiler_reveal"):
            from resources.lib import spoiler_guard
            spoiler_guard.run(params)
        elif action.startswith("kids_"):
            from resources.lib import kids_mode
            kids_mode.run(params)
        elif action == "motion_cycle":
            # Reduced motion (item 13 #10): Full (empty) -> reduced -> still -> Full
            cur = xbmc.getInfoLabel("Skin.String(Motion)")
            nxt = {"": "reduced", "reduced": "still"}.get(cur, "")
            if nxt:
                xbmc.executebuiltin("Skin.SetString(Motion,%s)" % nxt)
            else:
                xbmc.executebuiltin("Skin.Reset(Motion)")
        elif action == "library_health":
            from resources.lib import library_health
            library_health.run(params)
        elif action in ("disable_addon", "addon_menu"):
            # Skin settings > Add-ons. Kodi has EnableAddon() but no DisableAddon() builtin, so disabling goes through
            # JSON-RPC. addon_menu = enabled Configurable rows: pick Settings/Open or Disable.
            import json
            PROTECTED = ("script.skin.madnox", "resource.images.madnox.strings", "resource.images.skin.madnox", "skin.madnox")
            addon_id = params.get("addon", "").strip()
            opener = params.get("open", "settings").strip()
            if not addon_id:
                return
            name = xbmc.getInfoLabel(f"System.AddonTitle({addon_id})") or addon_id
            choice = "disable"
            if action == "addon_menu":
                first = xbmc.getLocalizedString(5) if opener == "settings" else name
                options = [first] if addon_id in PROTECTED else [first, xbmc.getLocalizedString(24021)]
                pick = xbmcgui.Dialog().contextmenu(options) if len(options) > 1 else 0
                if pick < 0:
                    return
                choice = "open" if pick == 0 else "disable"
            if choice == "open":
                if opener == "run":
                    xbmc.executebuiltin(f"RunScript({addon_id})")
                elif opener == "nodeeditor":
                    xbmc.executebuiltin("ActivateWindow(programs,plugin://plugin.library.node.editor/?ltype=video,return)")
                else:
                    xbmc.executebuiltin(f"Addon.OpenSettings({addon_id})")
            elif addon_id not in PROTECTED:
                if xbmcgui.Dialog().yesno(xbmc.getLocalizedString(24021), f"{xbmc.getLocalizedString(24021)}: {name}?"):
                    xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "Addons.SetAddonEnabled",
                                                    "params": {"addonid": addon_id, "enabled": False}}))

    finally:
        home_window.clearProperty('scriptdialog')

if __name__ == "__main__":
    main()
