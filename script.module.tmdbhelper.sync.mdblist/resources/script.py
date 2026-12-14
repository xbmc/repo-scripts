import sys
from tmdbhelper_lib.sync.providers.interface import SyncProviderRegistry

if __name__ == '__main__':
    registry = SyncProviderRegistry()
    registry.providers  # Discovery loads this package through the core loader, without adding its path.
    from tmdbhelper_sync_mdblist.script import Script
    Script(registry).run(*sys.argv[1:])
