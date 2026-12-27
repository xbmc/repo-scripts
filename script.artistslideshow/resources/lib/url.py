# v.0.5.6

import socket
import requests as _requests


class URL(object):

    def __init__(self, returntype='text', headers={}, timeout=10):
        """Creates a Requests wrapper object."""
        self.TIMEOUT = timeout
        self.HEADERS = headers
        self.RETURNTYPE = returntype

    def Get(self, theurl, **kwargs):
        return self._urlcall(theurl, 'get', kwargs)

    def Post(self, theurl, **kwargs):
        return self._urlcall(theurl, 'post', kwargs)

    def Put(self, theurl, **kwargs):
        return self._urlcall(theurl, 'put', kwargs)

    def Delete(self, theurl, **kwargs):
        return self._urlcall(theurl, 'delete', kwargs)

    def _urlcall(self, theurl, urltype, kwargs):
        loglines = []
        urldata = ''
        bad_r = False
        auth, params, thedata = self._unpack_args(kwargs)
        try:
            params_safe = {k: v for k, v in params.items(
            ) if 'api' not in k and 'key' not in k}
        except AttributeError:
            params_safe = {
                'message': 'params passed as string, redacted just in case'}
        try:
            if urltype == "get":
                urldata = _requests.get(
                    theurl, auth=auth, params=params, headers=self.HEADERS, timeout=self.TIMEOUT)
            elif urltype == "post":
                urldata = _requests.post(
                    theurl, auth=auth, params=params, data=thedata, headers=self.HEADERS, timeout=self.TIMEOUT)
            elif urltype == "put":
                urldata = _requests.put(theurl, auth=auth, params=params,
                                        data=thedata, headers=self.HEADERS, timeout=self.TIMEOUT)
            elif urltype == "delete":
                urldata = _requests.delete(
                    theurl, auth=auth, params=params, data=thedata, headers=self.HEADERS, timeout=self.TIMEOUT)
            try:
                loglines.append("the url is: " + theurl)
            except AttributeError:
                loglines.append(
                    "invalid response object returned from request")
            loglines.append(
                'the params (not including API or client keys) are: ')
            loglines.append(params_safe)
            loglines.append('the data are: ')
            loglines.append(thedata)
            urldata.raise_for_status()
        except _requests.exceptions.ConnectionError as e:
            loglines.append('site unreachable at ' + theurl)
            loglines.append(type(e).__name__)
            bad_r = True
        except _requests.exceptions.Timeout as e:
            loglines.append('timeout error while downloading from ' + theurl)
            loglines.append(type(e).__name__)
            bad_r = True
        except socket.timeout as e:
            loglines.append('timeout error while downloading from ' + theurl)
            loglines.append(type(e).__name__)
            bad_r = True
        except _requests.exceptions.HTTPError as e:
            loglines.append('HTTP Error while downloading from ' + theurl)
            loglines.append(type(e).__name__)
            loglines.append('HTTP status %s' % e.response.status_code)
            bad_r = True
        except _requests.exceptions.RequestException as e:
            loglines.append('unknown error while downloading from ' + theurl)
            loglines.append(type(e).__name__)
            bad_r = True
        except UnicodeError as e:
            loglines.append('invalid character in the request to ' + theurl)
            loglines.append(type(e).__name__)
            bad_r = True
        if bad_r:
            return False, loglines, ''
        if urldata:
            loglines.append('returning URL as ' + self.RETURNTYPE)
            if self.RETURNTYPE == 'text':
                thedata = urldata.text
            elif self.RETURNTYPE == 'binary':
                thedata = urldata.content
            elif self.RETURNTYPE == 'json':
                thedata = urldata.json()
            else:
                loglines.append(
                    'unable to convert returned object to acceptable type')
                return False, loglines, ''
        else:
            return False, loglines, ''
        loglines.append('-----URL OBJECT RETURNED-----')
        loglines.append(thedata)
        return urldata.status_code, loglines, thedata

    def _unpack_args(self, kwargs):
        try:
            auth = kwargs['auth']
        except KeyError:
            auth = None
        try:
            params = kwargs['params']
        except KeyError:
            params = {}
        try:
            thedata = kwargs['data']
        except KeyError:
            if self.RETURNTYPE == 'json':
                thedata = []
            else:
                thedata = ''
        return auth, params, thedata
