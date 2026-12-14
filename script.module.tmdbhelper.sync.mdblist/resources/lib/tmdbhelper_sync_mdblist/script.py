from xbmc import executebuiltin
from jurialmunkey.ftools import cached_property
from jurialmunkey.parser import boolean


class Script:
    configure_builtin = (
        'RunScript(plugin.video.themoviedb.helper,configure_sync_provider,'
        'addon_id=script.module.tmdbhelper.sync.mdblist)')

    def __init__(self, registry):
        self.registry = registry

    @cached_property
    def provider(self):
        return self.get_provider()

    def get_provider(self):
        return self.registry.find_provider('mdblist')

    def configure_provider(self):
        executebuiltin(self.configure_builtin)

    def like_list(self, like_list, delete=False):
        from tmdbhelper_sync_mdblist.actions.like import ItemLikeList
        ItemLikeList(self.provider, like_list, delete=boolean(delete)).sync()

    def route(self, like_list=None, delete=False):
        if like_list is None:
            return self.configure_provider()
        if self.provider is None:
            return
        return self.like_list(like_list, delete=delete)

    def run(self, *args):
        return self.route(**dict(arg.split('=', 1) for arg in args))
