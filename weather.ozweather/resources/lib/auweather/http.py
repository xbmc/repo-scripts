# -*- coding: utf-8 -*-
"""
The HTTP/FTP client the sources use, with an optional response cache (see cache.py).

Pass your own (anything with the same two methods) to get_weather() etc. to change timeouts or caching, or to test -
see tests/conftest.py's FakeHttp.
"""

import json
import urllib.request

from .cache import DEFAULT_CACHE

# A current desktop browser User-Agent - some of the sources refuse obvious scripts
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'


class HttpError(RuntimeError):
    def __init__(self, status, url, message=None):
        super().__init__(message or f'HTTP {status} from {url}')
        self.status = status
        self.url = url


def cache_key(url, params=None):
    if params:
        items = params.items() if isinstance(params, dict) else params
        url += '?' + '&'.join(f'{k}={v}' for k, v in sorted((str(k), str(v)) for k, v in items))
    return 'auweather:' + url


class Http:
    """
    requests for http(s) (with a short connect timeout, so an unreachable host fails fast), urllib for ftp
    """

    def __init__(self, connect_timeout=5, read_timeout=15, ftp_timeout=30, cache=DEFAULT_CACHE, session=None):
        self.timeout = (connect_timeout, read_timeout)
        self.ftp_timeout = ftp_timeout
        self.cache = cache
        self._session = session

    @property
    def session(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    def _cached(self, key):
        return None if self.cache is None else self.cache.get(key)

    def _store(self, key, value, ttl):
        if self.cache is not None and ttl:
            self.cache.set(key, value, ttl)

    def get_json(self, url, params=None, headers=None, ttl=None):
        """
        GET url (params - a dict, or a list of pairs for repeated keys) and return the decoded JSON - from the cache
        if it's there, and if ttl (seconds) is given, cache it.  Raises HttpError on any status other than 200.
        """
        key = cache_key(url, params)
        if ttl:
            cached = self._cached(key)
            if cached is not None:
                return json.loads(cached)
        all_headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
        all_headers.update(headers or {})
        response = self.session.get(url, params=params, headers=all_headers, timeout=self.timeout)
        if response.status_code != 200:
            raise HttpError(response.status_code, response.url)
        # Cached as text, so callers always get their own copy
        text = response.text
        value = json.loads(text)
        self._store(key, text, ttl)
        return value

    def get_bytes(self, url, headers=None, ttl=None):
        """
        GET an http(s) or ftp url and return the body - cached as for get_json.  Raises HttpError on any non-200 status.
        """
        key = cache_key(url)
        if ttl:
            cached = self._cached(key)
            if cached is not None:
                return cached
        if url.startswith('ftp://'):
            with urllib.request.urlopen(url, timeout=self.ftp_timeout) as response:
                body = response.read()
        else:
            all_headers = {'User-Agent': USER_AGENT}
            all_headers.update(headers or {})
            response = self.session.get(url, headers=all_headers, timeout=self.timeout)
            if response.status_code != 200:
                raise HttpError(response.status_code, response.url)
            body = response.content
        self._store(key, body, ttl)
        return body
