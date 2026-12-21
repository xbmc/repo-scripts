from json import loads
from urllib.parse import unquote
from xbmc import executebuiltin
from jurialmunkey.ftools import cached_property
from tmdbhelper_sync_trakt.account import TraktAccountActions
from tmdbhelper_sync_trakt.diagnostics import run_diagnostic


class Script:
    configure_builtin = (
        'RunScript(plugin.video.themoviedb.helper,configure_sync_provider,'
        'addon_id=script.module.tmdbhelper.sync.trakt)')

    def __init__(self, registry):
        self.registry = registry

    @cached_property
    def provider(self):
        return self.get_provider()

    def get_provider(self):
        return self.registry.find_provider('trakt')

    @property
    def routes(self):
        return {'authenticate': self.authenticate, 'revoke': self.revoke}

    @cached_property
    def account_actions(self):
        return TraktAccountActions(self.provider)

    def authenticate(self):
        return self.account_actions.authenticate()

    def revoke(self):
        return self.account_actions.revoke()

    def configure_provider(self):
        executebuiltin(self.configure_builtin)

    def diagnose(self, action, payload=None, **parameters):
        if payload is not None:
            parameters.update(loads(unquote(payload)))
        return run_diagnostic(self.provider, action, **parameters)

    def route(self, action=None, **parameters):
        if action is None:
            return self.configure_provider()
        if self.provider is None:
            return
        route = self.routes.get(action)
        if route is None:
            return self.diagnose(action, **parameters)
        return route()

    def run(self, *args):
        return self.route(**dict(arg.split('=', 1) for arg in args))
