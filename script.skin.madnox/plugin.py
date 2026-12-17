import sys
from urllib.parse import parse_qsl

# Plugin entry (2026-11-07): plugin://script.skin.madnox/?mode=set&setid=N lists a movie set with its missing films
# (Collection completion, item 13 #8). Not shown in the add-ons browser as a destination of its own.
from resources.lib import collection_completion

handle = int(sys.argv[1])
params = dict(parse_qsl(sys.argv[2].lstrip('?')))
if params.get('mode') == 'set' and params.get('setid', '').isdigit():
    collection_completion.list_set(handle, int(params['setid']))
else:
    import xbmcplugin
    xbmcplugin.endOfDirectory(handle, succeeded=False)
