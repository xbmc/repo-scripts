"""Non-interactive actions invoked by the Duskmate Android applications."""

from .credentials import clear_restored_credentials
from .duskmate_cloud import backup_cloud, request_cancel, restore_cloud


def dispatch(params):
    action = params.get("action")
    if action == "backup_cloud":
        backup_cloud(
            params["upload_url"],
            params["key"],
            params.get("backup_mode", "move"),
            params.get("operation_id"),
        )
    elif action == "cancel_cloud":
        request_cancel(params.get("operation_id"))
    elif action == "restore_cloud":
        restore_cloud(
            params["download_url"],
            params["key"],
            params.get("completion_url"),
            params.get("operation_id"),
        )
    elif action == "clear_restored_credentials":
        clear_restored_credentials()
    else:
        return False
    return True
