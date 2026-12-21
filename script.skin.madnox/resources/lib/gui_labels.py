"""Info labels read on Kodi's main thread (kodi-review 2026-12-16).

xbmc.getInfoLabel evaluates in the script's own thread without the GUI lock, so a polling loop that reads list or
container labels while the GUI thread changes the list (folder load, view switch, scrolling) can crash Kodi.
JSON-RPC XBMC.GetInfoLabels is answered on the main thread. Use info() in every loop that polls the GUI.
"""
import json

import xbmc


def labels(*names):
    """{name: value} for the given info labels; '' for each one when the call fails."""
    query = {'jsonrpc': '2.0', 'id': 1, 'method': 'XBMC.GetInfoLabels', 'params': {'labels': list(names)}}
    try:
        result = json.loads(xbmc.executeJSONRPC(json.dumps(query))).get('result') or {}
    except (ValueError, TypeError):
        result = {}
    return {n: result.get(n, '') for n in names}


def info(name):
    """One info label, read on the main thread."""
    return labels(name)[name]
