"""Non-interactive actions invoked by the Duskmate Android applications."""

from .credentials import clear_restored_credentials_report
from .duskmate_cloud import backup_cloud, request_cancel, restore_cloud, resume_pending_addon_settings
from .lan_replication import authorize_peer as authorize_lan_peer, host as host_lan, prepare_receive as prepare_lan_receive, receive as receive_lan, request_cancel as cancel_lan


def dispatch(params):
    action = params.get("action")
    if action == "backup_cloud":
        backup_cloud(
            params["upload_url"],
            params["key"],
            params.get("backup_mode", "move"),
            params.get("operation_id"),
            params.get("app_configuration"),
            params.get("include_addons", "true").lower() == "true",
            params.get("include_logins", "false").lower() == "true",
        )
    elif action == "cancel_cloud":
        request_cancel(params.get("operation_id"))
    elif action == "restore_cloud":
        restore_cloud(
            params["download_url"],
            params["key"],
            params.get("completion_url"),
            params.get("operation_id"),
            params.get("keep_hardware", "true").lower() == "true",
        )
    elif action == "clear_restored_credentials":
        report = clear_restored_credentials_report()
        from .duskmate_cloud import _set_status
        _set_status({"state": "complete" if report["clean"] else "blocked", "operation": "credential_cleanup",
                     "code": "clean" if report["clean"] else "unknown_credential_format", "report": report})
    elif action == "apply_saved_addon_settings":
        resume_pending_addon_settings()
    elif action == "lan_host":
        host_lan(
            params["operation_id"], params.get("app_configuration"),
            params.get("include_addons", "true").lower() == "true",
            params.get("include_logins", "false").lower() == "true",
        )
    elif action == "lan_prepare_receive":
        prepare_lan_receive(params["operation_id"])
    elif action == "lan_authorize_peer":
        authorize_lan_peer(params["operation_id"], params["answer"])
    elif action == "lan_receive":
        receive_lan(
            params["operation_id"], params["offer"],
            params.get("keep_hardware", "true").lower() == "true",
        )
    elif action == "lan_cancel":
        cancel_lan(params.get("operation_id"))
    else:
        return False
    return True
