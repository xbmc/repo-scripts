import xbmc

from resources.lib.scheduler import BackupScheduler
from resources.lib.duskmate_cloud import resume_restored_player_addons

# start the backup scheduler
try:
    resume_restored_player_addons()
except Exception as error:
    xbmc.log("script.duskmate.backup: restored player state verification failed: %s" % type(error).__name__, xbmc.LOGERROR)
BackupScheduler().start()
