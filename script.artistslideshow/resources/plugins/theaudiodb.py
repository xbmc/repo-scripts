# v.0.4.0

import os
import time
import random
import xbmcvfs
from resources.lib.url import URL
from resources.lib.fileops import readFile, writeFile, deleteFile, checkPath
import json as _json
import urllib.parse


class objectConfig(object):
    def __init__(self):
        self.ARTISTFILENAME = 'theaudiodbartistbio.nfo'
        self.ALBUMFILENAME = 'theaudiodbartistsalbums.nfo'
        self.IDFILENAME = 'theaudiodbid.nfo'
        self.CACHETIMEFILENAME = 'theaudiodbcachetime.nfo'
        self.ALBUMCACHETIMEFILENAME = 'theaudiodbalbumcachetime.nfo'
        self.HASCLIENTKEY = False
        secsinweek = int(7 * 24 * 60 * 60)
        self.CACHEEXPIRE = {'low': int(
            1 * secsinweek), 'high': int(2 * secsinweek)}
        self.CACHEEXPIREWITHCLIENTKEY = int(secsinweek / 7)
        self.LOGLINES = []
        # API version 1 calls
        url = 'https://www.theaudiodb.com/api/v1/json/123/'
        self.ARTISTMBIDURL = url + 'artist-mb.php'
        self.ARTISTSEARCHURL = url + 'search.php'
        self.ARTISTTADBIDURL = url + 'artist.php'
        self.ALBUMURL = url + 'album.php'
        self.ALBUMSEARCHURL = url + 'searchalbum.php'
        # API verion 2 calls
        urlv2 = 'https://www.theaudiodb.com/api/v2/json/'
        self.ARTISTMBIDURLV2 = urlv2 + 'lookup/artist_mb/'
        self.ARTISTSEARCHURLV2 = urlv2 + 'search/artist/'
        self.ARTISTTADBIDURLV2 = urlv2 + 'lookup/artist/'
        self.ALBUMURLV2 = urlv2 + 'list/discography/'

    def provides(self):
        return ['bio', 'albums', 'images', 'mbid']

    def getAlbumList(self, album_params):
        self.LOGLINES = []
        self._set_filepaths(album_params)
        url_params = {}
        albums = []
        json_data = ''
        self._check_clientkey(album_params.get('clientapikey', False))
        url, url_params = self._determine_url(album_params, 'album')
        if url:
            json_data = self._get_data(
                self.ALBUMFILEPATH, self.ALBUMCACHEFILEPATH, url, url_params)
        if json_data:
            first_key = next(iter(json_data))
            rawalbums = json_data.get(first_key)
            if rawalbums is not None and not isinstance(rawalbums, str):
                for album in rawalbums:
                    albums.append((album.get('strAlbum', ''),
                                  album.get('strAlbumThumb', '')))
        return albums, self.LOGLINES

    def getBio(self, bio_params):
        self.LOGLINES = []
        self._set_filepaths(bio_params)
        url_params = {}
        bio = ''
        json_data = ''
        self._check_clientkey(bio_params.get('clientapikey', False))
        url, url_params = self._determine_url(bio_params, 'bio')
        if url:
            json_data = self._get_data(
                self.ARTISTFILEPATH, self.CACHEFILEPATH, url, url_params)
            self.LOGLINES.extend(['the json data is:', json_data])
        if json_data:
            artist = self._first_artist(json_data)
            if artist is not None:
                bio = artist.get(
                    'strBiography' + bio_params.get('lang', '').upper(), '')
        return bio, self.LOGLINES

    def getImageList(self, img_params):
        self.LOGLINES = []
        self._set_filepaths(img_params)
        url_params = {}
        images = []
        json_data = ''
        self._check_clientkey(img_params.get('clientapikey', False))
        url, url_params = self._determine_url(img_params, 'images')
        if url:
            json_data = self._get_data(
                self.ARTISTFILEPATH, self.CACHEFILEPATH, url, url_params)
        if json_data:
            artist = self._first_artist(json_data)
            if artist is not None:
                for count in range(4):
                    if count == 0:
                        num = ''
                    else:
                        num = str(count + 1)
                    image = artist.get('strArtistFanart' + num, '')
                    if image:
                        images.append(image)
                if img_params.get('getall', False):
                    image = artist.get('strArtistThumb')
                    if image:
                        images.append(image)
        return images, self.LOGLINES

    def getMBID(self, mbid_params):
        self.LOGLINES = []
        self._set_filepaths(mbid_params)
        exists, cloglines = checkPath(self.ARTISTFILEPATH, False)
        self.LOGLINES.extend(cloglines)
        if exists:
            cloglines, rawdata = readFile(self.ARTISTFILEPATH)
            self.LOGLINES.extend(cloglines)
            try:
                json_data = _json.loads(rawdata)
            except ValueError:
                self.LOGLINES.append(
                    'no valid JSON data returned from ' + self.ARTISTFILEPATH)
                return '', self.LOGLINES
            self.LOGLINES.append(
                'musicbrainz ID found in %s file' % self.ARTISTFILEPATH)
            try:
                artist = self._first_artist(json_data)
                return artist.get('strMusicBrainzID', ''), self.LOGLINES
            except (TypeError, IndexError):
                self.LOGLINES.append(
                    'error reading musicbrainz ID from ' + self.ARTISTFILEPATH)
                return '', self.LOGLINES
        else:
            return '', self.LOGLINES

    def _first_artist(self, json_data):
        if isinstance(json_data, dict) and json_data:
            artists = next(iter(json_data.values()))
            if isinstance(artists, list) and artists:
                return artists[0]
        return {}

    def _check_clientkey(self, clientkey):
        if clientkey:
            self.LOGLINES.append('user client key detected for TheAudioDB')
            self.HASCLIENTKEY = True
            self.CACHEEXPIRE['low'] = self.CACHEEXPIREWITHCLIENTKEY
            self.CACHEEXPIRE['high'] = self.CACHEEXPIREWITHCLIENTKEY

    def _determine_url(self, params, url_type):
        url_params = {}
        clientapikey = params.get('clientapikey', '')
        tadbid = self._get_audiodbid()
        mbid = params.get('mbid', '')
        if clientapikey:
            # use v2 API endpoint
            self.JSONURL = URL(returntype='json',
                               headers={'X-API-KEY': clientapikey})
            if tadbid:
                self.LOGLINES.append(
                    'found tadbid, using tadbidurl to get information from theaudiodb')
                if url_type == 'album':
                    return self.ALBUMURLV2 + tadbid, {}
                else:
                    return self.ARTISTTADBIDURLV2 + tadbid, {}
            if mbid and url_type != 'album':
                self.LOGLINES.append(
                    'found mbid, using mbidurl to get information from theaudiodb')
                return self.ARTISTMBIDURLV2 + mbid, {}
            artist = params.get('artist', '')
            if artist:
                self.LOGLINES.append(
                    'no mbid or tadbid found, using artist name to get information from theaudiodb')
                return self.ARTISTSEARCHURLV2 + urllib.parse.quote(artist), {}
            else:
                self.LOGLINES.append(
                    'no mbid or tadbid found, no albums returned from theaudiodb')
                return '', {}
        else:
            # use v1 free API endpoint
            self.JSONURL = URL(returntype='json')
            if tadbid:
                url_params['i'] = tadbid
                self.LOGLINES.append(
                    'found tadbid, using tadbidurl to get information from theaudiodb')
                if url_type == 'album':
                    return self.ALBUMURL, url_params
                else:
                    return self.ARTISTTADBIDURL, url_params
            if mbid and url_type != 'album':
                url_params['i'] = params.get('mbid', '')
                self.LOGLINES.append(
                    'found mbid, using mbidurl to get information from theaudiodb')
                return self.ARTISTMBIDURL, url_params
            url_params['s'] = params.get('artist', '')
            self.LOGLINES.append(
                'no mbid or tadbid found, using artist name to get information from theaudiodb')
            if url_type == 'album':
                return self.ALBUMSEARCHURL, url_params
            else:
                return self.ARTISTSEARCHURL, url_params

    def _get_audiodbid(self):
        audiodbid = ''
        exists, cloglines = checkPath(self.IDFILEPATH, False)
        self.LOGLINES.extend(cloglines)
        if not exists:
            exists, cloglines = checkPath(self.ARTISTFILEPATH, False)
            self.LOGLINES.extend(cloglines)
            if exists:
                rloglines, rawdata = readFile(self.ARTISTFILEPATH)
                self.LOGLINES.extend(rloglines)
                try:
                    gotData = True
                    json_data = _json.loads(rawdata)
                except ValueError:
                    self.LOGLINES.append(
                        'no valid JSON data returned from theaudiodb.com, setting artist to None')
                    gotData = False
                if gotData:
                    artist = self._first_artist(json_data)
                else:
                    artist = None
                if artist is not None:
                    if len(artist) > 0:
                        audiodbid = artist.get('idArtist', '')
                if audiodbid:
                    success, wloglines = writeFile(audiodbid, self.IDFILEPATH)
                    self.LOGLINES.extend(wloglines)
        rloglines, audiodbid = readFile(self.IDFILEPATH)
        self.LOGLINES.extend(rloglines)
        return audiodbid

    def _get_cache_time(self, cachefilepath):
        rawdata = ''
        self.LOGLINES.append(
            'getting the cache timeout information for theaudiodb')
        exists, cloglines = checkPath(cachefilepath, False)
        self.LOGLINES.extend(cloglines)
        if exists:
            success = True
        else:
            success = self._put_cache_time(cachefilepath)
        if success:
            rloglines, rawdata = readFile(cachefilepath)
            self.LOGLINES.extend(rloglines)
        try:
            cachetime = int(rawdata)
        except ValueError:
            cachetime = 0
        # this is to honor client key cache time immediately instead of after old cache expires
        if self.HASCLIENTKEY and cachetime > self.CACHEEXPIREWITHCLIENTKEY:
            return self.CACHEEXPIREWITHCLIENTKEY
        else:
            return cachetime

    def _get_data(self, filepath, cachefilepath, url, url_params):
        json_data = None
        if self._update_cache(filepath, cachefilepath):
            success, uloglines, json_data = self.JSONURL.Get(
                url, params=url_params)
            self.LOGLINES.extend(uloglines)
            if success:
                success, wloglines = writeFile(
                    _json.dumps(json_data), filepath)
                self.LOGLINES.extend(wloglines)
        exists, cloglines = checkPath(filepath, False)
        self.LOGLINES.extend(cloglines)
        if exists:
            self._get_audiodbid()  # this is to generate the id file if it doesn't exist
            rloglines, rawdata = readFile(filepath)
            self.LOGLINES.extend(rloglines)
            try:
                json_data = _json.loads(rawdata)
            except ValueError:
                success, dloglines = deleteFile(filepath)
                self.LOGLINES.extend(dloglines)
                self.LOGLINES.append(
                    'Deleted old cache file. New file will be download on next run.')
                json_data = ''
        return json_data

    def _put_cache_time(self, cachefilepath):
        cachetime = random.randint(
            self.CACHEEXPIRE['low'], self.CACHEEXPIRE['high'])
        success, wloglines = writeFile(str(cachetime), cachefilepath)
        self.LOGLINES.extend(wloglines)
        return success

    def _set_filepaths(self, params):
        self.ARTISTFILEPATH = os.path.join(
            params.get('infodir', ''), self.ARTISTFILENAME)
        self.CACHEFILEPATH = os.path.join(
            params.get('infodir', ''), self.CACHETIMEFILENAME)
        self.ALBUMCACHEFILEPATH = os.path.join(
            params.get('infodir', ''), self.ALBUMCACHETIMEFILENAME)
        self.ALBUMFILEPATH = os.path.join(
            params.get('infodir', ''), self.ALBUMFILENAME)
        self.IDFILEPATH = os.path.join(
            params.get('infodir', ''), self.IDFILENAME)
        self.EXCLUSIONFILEPATH = params.get('exclusionsfile', '')

    def _update_cache(self, filepath, cachefilepath):
        exists, cloglines = checkPath(filepath, False)
        self.LOGLINES.extend(cloglines)
        if exists:
            st = xbmcvfs.Stat(filepath)
            if time.time() - st.st_mtime() < self._get_cache_time(cachefilepath):
                self.LOGLINES.append('cached info found for theaudiodb')
                return False
            else:
                self.LOGLINES.append(
                    'outdated cached info found for theaudiodb')
                return self._put_cache_time(cachefilepath)
        else:
            self.LOGLINES.append(
                'no theaudiodb cachetime file found, creating it')
            return self._put_cache_time(cachefilepath)
