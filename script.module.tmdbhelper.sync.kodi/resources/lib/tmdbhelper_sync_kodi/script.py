from xbmc import executebuiltin
from tmdbhelper_sync_kodi.settings import ImportHistorySettings


class Script:
    configure_builtin = (
        'RunScript(plugin.video.themoviedb.helper,configure_sync_provider,'
        'addon_id=script.module.tmdbhelper.sync.kodi)')

    def __init__(self, registry):
        self.registry = registry

    @property
    def routes(self):
        return {('import_history',): self.import_history}

    def import_history(self):
        ImportHistorySettings(self.registry).select()

    def configure_provider(self):
        executebuiltin(self.configure_builtin)

    def run(self, *args):
        self.routes.get(args, self.configure_provider)()
