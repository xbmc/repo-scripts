"""Song and album intro summaries from Wikipedia, which needs no API key."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

import xbmc

from lib.data.api.client import ApiSession
from lib.kodi.client import log
from lib.data.api.client import RateLimitHit, RetryableError

_SMART_QUOTES = re.compile(r'[\u201c\u201d\u2018\u2019\u00ab\u00bb]')
_HTML_TAGS = re.compile(r'<[^>]+>')

_NON_SONG_HINTS = re.compile(
    r'\b(film|movie|album|television|tv series|novel|video game|disambiguation)\b'
    r'|topics referred to by the same term',
    re.IGNORECASE,
)
_SONG_HINTS = re.compile(r'\b(song|single|track|ep)\b', re.IGNORECASE)
_NON_ALBUM_HINTS = re.compile(
    r'\b(film|movie|television|tv series|novel|video game|disambiguation)\b'
    r'|topics referred to by the same term',
    re.IGNORECASE,
)
_ALBUM_HINTS = re.compile(r'\b(album|ep|compilation)\b', re.IGNORECASE)

_RETRYABLE_CODES = {'readonly', 'maxlag', 'internal_api_error'}
_NOT_FOUND_CODES = {'missingtitle', 'nosuchsection', 'invalidtitle'}

_WIKI_LANG_MAP = {
    'pt-br': 'pt',
    'zh-cn': 'zh',
    'zh-tw': 'zh',
}


def _wiki_lang(lang: str) -> str:
    """Wikipedia subdomain for a language code, regional variants folded to the base language."""
    return _WIKI_LANG_MAP.get(lang, lang)


def _is_other_kind(description: str, context: str) -> bool:
    """True when a search hit reads as another kind of page, with no word for the kind wanted."""
    if context == 'track':
        other, wanted = _NON_SONG_HINTS, _SONG_HINTS
    elif context == 'album':
        other, wanted = _NON_ALBUM_HINTS, _ALBUM_HINTS
    else:
        return False
    return bool(other.search(description)) and not wanted.search(description)


class ApiWikipedia:
    """Wikipedia API client for music track and album summaries."""

    def __init__(self):
        self.session = ApiSession(
            service_name="Wikipedia",
            timeout=(5.0, 10.0),
            max_retries=2,
            backoff_factor=0.5,
            rate_limit=(10, 10.0),
        )

    def _base_url(self, lang: str) -> str:
        """Wikipedia host for one language."""
        return f"https://{_wiki_lang(lang)}.wikipedia.org"

    def _action_request(
        self,
        params: Dict[str, Any],
        lang: str = 'en',
        abort_flag=None,
    ) -> Optional[dict]:
        """Make a MediaWiki action request; errors arrive in a 200 body, transient ones raise."""
        url = f"{self._base_url(lang)}/w/api.php"
        all_params: Dict[str, Any] = {"format": "json"}
        all_params.update(params)

        data = self.session.get(url, params=all_params, abort_flag=abort_flag)
        if not data:
            return None

        error = data.get('error')
        if isinstance(error, dict):
            code = error.get('code', '')
            info = error.get('info', 'Unknown error')

            if code == 'ratelimited':
                raise RateLimitHit("Wikipedia")

            if any(code.startswith(c) for c in _RETRYABLE_CODES):
                raise RetryableError("Wikipedia", f"{code}: {info}")

            if code in _NOT_FOUND_CODES:
                return None

            log("API", f"Wikipedia: {code}: {info}", xbmc.LOGWARNING)
            return None

        return data

    def _search(
        self,
        query: str,
        lang: str = 'en',
        limit: int = 5,
        abort_flag=None,
    ) -> Optional[list]:
        """Search one Wikipedia edition; pages carry the title, description and excerpt."""
        url = f"{self._base_url(lang)}/w/rest.php/v1/search/page"
        data = self.session.get(
            url, params={"q": query, "limit": limit}, abort_flag=abort_flag
        )
        if not data:
            return None
        pages = data.get('pages')
        if isinstance(pages, list):
            return pages
        return None

    def _get_extract(
        self,
        title: str,
        lang: str = 'en',
        abort_flag=None,
    ) -> Optional[str]:
        """Get one page's plain-text intro."""
        data = self._action_request(
            {
                "action": "query",
                "titles": title,
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
            },
            lang=lang,
            abort_flag=abort_flag,
        )
        if not data:
            return None

        query_data = data.get('query')
        if not isinstance(query_data, dict):
            return None
        pages = query_data.get('pages')
        if not isinstance(pages, dict):
            return None

        for page in pages.values():
            extract = page.get('extract')
            if extract:
                return extract.strip()
        return None

    def _validate_result(
        self, page: dict, item_name: str, artist: str, context: str = 'track',
    ) -> bool:
        """Validate that a search hit is the song or album asked for, not a same-named article."""
        title = page.get('title', '')
        title_clean = _SMART_QUOTES.sub('', title).lower().strip()
        item_lower = item_name.lower().strip()

        if not title_clean.startswith(item_lower):
            return False

        description = page.get('description') or ''
        if description and _is_other_kind(description, context):
            return False

        artist_lower = artist.lower()
        if artist_lower in title.lower():
            return True

        if artist_lower in description.lower():
            return True

        excerpt = page.get('excerpt', '')
        if excerpt:
            plain = _HTML_TAGS.sub('', excerpt).lower()
            if artist_lower in plain:
                return True

        return False

    def _get_summary(
        self,
        name: str,
        artist: str,
        lang: str,
        search_suffix: str,
        context: str,
        abort_flag=None,
    ) -> Optional[str]:
        """Get the intro of the first search hit that passes validation."""
        pages = self._search(
            f'"{name}" "{artist}" {search_suffix}', lang=lang, abort_flag=abort_flag
        )
        if not pages:
            return None
        for page in pages:
            if self._validate_result(page, name, artist, context=context):
                return self._get_extract(
                    page.get('title', ''), lang=lang, abort_flag=abort_flag
                )
        return None

    def get_track_summary(
        self,
        artist: str,
        track: str,
        lang: str = 'en',
        abort_flag=None,
    ) -> Optional[str]:
        """Get the Wikipedia intro for a song; None without a valid match."""
        return self._get_summary(track, artist, lang, 'song', 'track', abort_flag)

    def get_album_summary(
        self,
        artist: str,
        album: str,
        lang: str = 'en',
        abort_flag=None,
    ) -> Optional[str]:
        """Get the Wikipedia intro for an album; None without a valid match."""
        return self._get_summary(album, artist, lang, 'album', 'album', abort_flag)
