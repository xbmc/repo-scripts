import xbmc, xbmcvfs
import xbmcgui, os
import json
import utils
import ivue_dialog
translatePath = xbmcvfs.translatePath


jsonGetCodec = '{"jsonrpc":"2.0", "method":"Settings.GetSettingValue", "params":{"setting":"videoplayer.usemediacodec"}, "id":1}'
jsonSetCodec = '{"jsonrpc":"2.0", "method":"Settings.SetSettingValue", "params":{"setting":"videoplayer.usemediacodec", "value":%s},"id":1}'

codec = json.loads(xbmc.executeJSONRPC(jsonGetCodec))["result"]["value"]

jsonGetSurfaceCodec = '{"jsonrpc":"2.0", "method":"Settings.GetSettingValue", "params":{"setting":"videoplayer.usemediacodecsurface"}, "id":1}'
jsonSetSurfaceCodec = '{"jsonrpc":"2.0", "method":"Settings.SetSettingValue", "params":{"setting":"videoplayer.usemediacodecsurface", "value":%s},"id":1}'

surfaceCodec = json.loads(xbmc.executeJSONRPC(jsonGetSurfaceCodec))["result"]["value"]

if codec == False:
    media = utils.local_strings(30010)
else: 
    media =utils.local_strings(30011)

if surfaceCodec == False:
    surfacemedia = utils.local_strings(30012)
else: 
    surfacemedia = utils.local_strings(30013)

def setSurfaceCodec():
    if surfaceCodec == False:
        xbmc.executeJSONRPC(jsonSetSurfaceCodec % "true")
        ivue_dialog.ok(utils.local_strings(30107), utils.local_strings(30016))
    else:
        xbmc.executeJSONRPC(jsonSetSurfaceCodec  % "false")
        ivue_dialog.ok(utils.local_strings(30107), utils.local_strings(30017))

def setCodec():
    if codec == False:
        xbmc.executeJSONRPC(jsonSetCodec % "true")
        ivue_dialog.ok(utils.local_strings(30107), utils.local_strings(30014))
    else:
        xbmc.executeJSONRPC(jsonSetCodec  % "false")
        ivue_dialog.ok(utils.local_strings(30107), utils.local_strings(30015))

