import base64
import hashlib
import json
import os
import time
import requests
import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDONID = ADDON.getAddonInfo('id')

APIURL = 'http://ws.audioscrobbler.com/2.0/'
AUTHURL = 'https://ws.audioscrobbler.com/2.0/'
HEADERS = {'User-Agent': 'Kodi Media Center', 'Accept-Charset': 'utf-8'}
STATUS = 'YzkxMGMwOTlkMzY3MTdlMzM2ZmMwZDAwOTVhMGM4YWRhMjJhNzI1ZmMwODE2MWVmNzYyMGM5MDI2NTkxMzA1ZQ=='

LANGUAGE = ADDON.getLocalizedString
ADDONVERSION = ADDON.getAddonInfo('version')
CWD = ADDON.getAddonInfo('path')
DEBUG = ADDON.getSettingBool('Debug')
DATAPATH = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
WINDOW = xbmcgui.Window(10000)

def log(txt):
    if DEBUG:
        message = '%s: %s' % (ADDONID, txt)
        xbmc.log(msg=message, level=xbmc.LOGDEBUG)

def read_settings(puser=False, ppwd=False):
    # read settings
    settings = {}
    user = ADDON.getSettingString('lastfmuser')
    pwd = ADDON.getSettingString('lastfmpass')
    songs = ADDON.getSettingBool('lastfmsubmitsongs')
    radio = ADDON.getSettingBool('lastfmsubmitradio')
    videos = ADDON.getSettingBool('lastfmsubmitvideos')
    sesskey = ADDON.getSettingString('lastfmkey')
    singleartist = ADDON.getSettingBool('lastfmsingleartist')
    # if puser or ppwd is true, we were called by onSettingsChanged
    if puser or ppwd:
        # check if user has changed it's username or password
        if (puser != user) or (ppwd != pwd):
            # username or password changed, we need to get a new sessionkey
            sesskey = False
    # get a session key if needed
    if user and pwd and (not sesskey):
        # collect post data
        data = {}
        data['username'] = user
        data['password'] = pwd
        data['method'] = 'auth.getMobileSession'
        response = lastfm.post(data, True)
        if not response:
            sesskey = ''
        elif 'session' in response:
            sesskey = response['session']['key']
        elif 'error' in response:
            msg  = response['message'] 
            xbmc.executebuiltin('Notification(%s,%s,%i)' % (LANGUAGE(32011), msg, 7000))
            log('Last.fm returned failed response: %s' % msg)
            sesskey = ''
        else:
            log('Last.fm an unknown authentication response')
            sesskey = ''
        if sesskey:
            ADDON.setSettingString('lastfmkey', sesskey)
    elif not (user and pwd):
        # no username or password
        xbmc.executebuiltin('Notification(%s,%s,%i)' % (LANGUAGE(32011), LANGUAGE(32027), 7000))
    settings['user'] = user
    settings['pwd'] = pwd
    settings['songs'] = songs
    settings['radio'] = radio
    settings['videos'] = videos
    settings['sesskey'] = sesskey
    settings['singleartist'] = singleartist
    return settings

def set_prop(key, val):
    # set property for skins
    WINDOW.setProperty(key, val)

def clear_prop(key):
    # clear skin property
    val = WINDOW.clearProperty(key)
    return val

def read_file(item):
    # read the queue file if we have one
    path = os.path.join(DATAPATH, item)
    if xbmcvfs.exists(path):
        f = open(path, 'r')
        data =  f.read() 
        if data:
            data = eval(data)
        f.close()
        return data
    else:
        return None

def write_file(item, data):
    # create the data dir if needed
    if not xbmcvfs.exists(DATAPATH):
        xbmcvfs.mkdir(DATAPATH)
    # save data to file
    queue_file = os.path.join(DATAPATH, item)
    f = open(queue_file, 'w')
    f.write(repr(data))
    f.close()

def md5sum(txt):
    # generate a md5 hash
    if isinstance (txt,str):
        txt = txt
    md5hash = hashlib.md5()
    md5hash.update(txt.encode("utf-8"))
    return md5hash.hexdigest()

def getsig(params):
    app = base64.b64decode(STATUS)[::-1].decode("utf-8")
    params['api_key'] = ''.join([app[48:64], app[16:32]])
    # dict to list
    # signature params need to be sorted
    siglist = sorted(params.items())
    # create signature string
    sigstring = ''.join(map(''.join,siglist))
    # add api secret and create a request signature
    sig = md5sum(sigstring + ''.join([app[32:48], app[0:16]]))
    return sig

def jsonparse(response):
    # parse response
    return json.loads(response)

def drop_sesskey():
    # drop our key, this will trigger onsettingschanged to fetch a new key
    ADDON.setSettingString('lastfmkey', '')

class LastFM:
    def __init__(self):
        self.SESS = requests.Session()

    def post(self, params, auth=False):
        # create a signature
        apisig = getsig(params)
        # add response format
        params['format'] = 'json'
        # add api signature
        params['api_sig'] = apisig
        # get the url we need
        if auth:
            baseurl = AUTHURL
        else:
            baseurl = APIURL
        # submit post data
        return self.connect(baseurl, params)

    def connect(self, url, data):
        # connect to last.fm
        try:
            req = self.SESS.post(url, data=data, headers=HEADERS, timeout=10)
            result = req.json()
        except:
            xbmc.executebuiltin('Notification(%s,%s,%i)' % (LANGUAGE(32011), LANGUAGE(32026), 7000))
            log('Failed to connect to Last.fm')
            return
        log('post response %s' % str(result))
        return result

lastfm = LastFM()
