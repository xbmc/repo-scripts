"""Kodi-facing local backup, restore, settings and editor flow."""

import xbmcgui

from . import utils
from .advanced_editor import AdvancedBackupEditor
from .backup import XbmcBackup

BACKUP = 0
RESTORE = 1
SETTINGS = 2
ADVANCED_EDITOR = 3
LAUNCHER = 4


def _selected_mode(params):
    mode = -1
    if params.get("mode") == "backup":
        mode = BACKUP
    elif params.get("mode") == "restore":
        mode = RESTORE
    elif params.get("mode") == "launcher":
        mode = LAUNCHER
    if mode != -1:
        return mode

    options = [utils.getString(30016), utils.getString(30017), utils.getString(30099)]
    if utils.getSettingInt("backup_selection_type") == 1:
        options.append(utils.getString(30125))
    return xbmcgui.Dialog().select(
        utils.getString(30010) + " - " + utils.getString(30023), options
    )


def _run_editor_action(params):
    action = params.get("action")
    editor = AdvancedBackupEditor()
    if action == "advanced_editor":
        editor.showMainScreen()
    elif action == "advanced_copy_config":
        editor.copySimpleConfig()


def _restore(backup, params):
    restore_points = backup.listBackups()
    point_names = [point[1] for point in restore_points]
    folder_names = [point[0] for point in restore_points]
    selected = -1
    archive = params.get("archive")
    if archive:
        if archive in folder_names:
            selected = folder_names.index(archive)
            utils.log(str(selected) + " : " + archive)
        else:
            utils.showNotification(utils.getString(30045))
            utils.log(archive + " is not a valid restore point")
    else:
        selected = xbmcgui.Dialog().select(
            utils.getString(30010) + " - " + utils.getString(30021), point_names
        )
    if selected != -1:
        backup.selectRestore(restore_points[selected][0])
    selected_sets = params.get("sets")
    backup.restore(selectedSets=selected_sets.split("|") if selected_sets else None)


def run(params):
    mode = _selected_mode(params)
    if mode == -1:
        return
    if mode == SETTINGS:
        utils.openSettings()
        return
    if mode == ADVANCED_EDITOR and utils.getSettingInt("backup_selection_type") == 1:
        AdvancedBackupEditor().showMainScreen()
        return
    if mode == LAUNCHER:
        _run_editor_action(params)
        return
    if mode not in (BACKUP, RESTORE):
        xbmcgui.Dialog().ok(utils.getString(30010), "%s %s" % (utils.getString(30159), params.get("mode", "")))
        return

    backup = XbmcBackup()
    if not backup.remoteConfigured():
        xbmcgui.Dialog().ok(utils.getString(30010), utils.getString(30045))
        utils.openSettings()
    elif mode == RESTORE:
        _restore(backup, params)
    else:
        backup.backup()
