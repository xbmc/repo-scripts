"""What the Choose image picker shows for one art slot: the candidates both
sites gave, grouped by the language steps the scan tries, with "Now" on the
image Kodi holds and "MetaMender's pick" on the image the scan would choose;
or, when there is nothing to choose from, the message to show instead.

Pure: built from the fetched candidates and the slot's scan inputs, nothing
is read or written here. Strings come through ``lang`` so tests can patch
it.

Logging: none (pure computation).
"""
from __future__ import annotations

import re
from typing import Any, Callable, NamedTuple, Optional, Union

from resources.lib.engine.art import (
    ART_RULES,
    ENGLISH,
    GATE_CHANGED,
    GATE_LOCAL,
    GATE_OTHER,
    ORDER_TEXTLESS_ONLY,
    Poster,
    art_tiers,
    image_key,
    rank_images,
    unwrap,
)
from resources.lib.engine.artpick import (
    GATE_PROTECTED,
    TMDB_IMAGES,
    SlotInputs,
    choose_art,
    fanart_slot_images,
    slot_languages,
    tile_url,
    tmdb_candidates,
)
from resources.lib.engine.chain import TRANSIENT
from resources.lib.engine.scanctx import kodi_form
from resources.lib.service.artfetch import (
    SITE_DOWN,
    SITE_KEY,
    SITE_NO_KEY,
    SITE_NONE,
    Candidates,
    SiteAnswer,
)
from resources.lib.ui.field_labels import FIELD_LABELS

# Messages shown instead of the window.
MESSAGE_FETCH_FAILED = 32802
MESSAGE_NO_IMAGES = 32803
MESSAGE_TMDB_KEY = 32804
MESSAGE_NO_IDS = 32805
MESSAGE_NO_TMDB_KEY = 32346

_WITHOUT_TEXT = 32794
_OTHER_LANGUAGE = 32795
# "{} ({} votes)", as Details shows a rating.
_VOTES = 32573
_LIKES = 32816
# "{} · {}": the art type and the item's name.
_SEPARATED = 32624
_IMAGES_FROM = 32814
_FANART_DOWN = 32806
_TMDB_DOWN = 32807
_TEXTLESS_ONLY = 32808
_LOCKED = 32809
_NFO_UNKNOWN = 32813
_UNMANAGED = 32817
# Why the scan picks nothing for a slot the gate leaves alone.
_VERDICT_REASONS = {
    GATE_CHANGED: 32810,
    GATE_LOCAL: 32811,
    GATE_OTHER: 32811,
    GATE_PROTECTED: 32812,
}

# Brand names, not translated.
SITE_NAMES = {"tmdb": "TMDB", "fanart": "fanart.tv"}
# Art types whose preview is wider than tall.
_WIDE_FIELDS = frozenset({"fanart", "banner", "landscape", "clearlogo"})
# The only language codes the sites use; anything else may carry Kodi label
# markup and is never shown.
_LANGUAGE_CODE = re.compile(r"[a-z]{2}")

_NOT_SERVED = SiteAnswer(SITE_NONE, None)
_FAILED = (SITE_DOWN, SITE_KEY, SITE_NO_KEY)


class PickerInputs(NamedTuple):
    """``kodi_value`` is Kodi's value as read; ``verdict`` is
    artpick.slot_verdict's; ``nfo_unknown`` means the media folder could not
    be read when the NFO check ran; ``no_ids`` means no site that serves the
    field could be asked for want of an id (artfetch.pick_ids); ``season``
    is a season's number, None for any other item; ``media_type`` is the
    item's MediaType name; ``unmanaged`` means no scan manages the slot (the
    item is in no included library or folder, the art type is not ticked, or
    it is a set the scan leaves alone), so there is no scan pick to mark."""
    field: str
    title: str
    slot: SlotInputs
    candidates: Candidates
    kodi_value: str
    locked: bool
    verdict: Optional[str]
    nfo_unknown: bool
    media_type: str
    no_ids: bool = False
    season: Optional[int] = None
    unmanaged: bool = False


class PickerRow(NamedTuple):
    """One candidate: ``url`` is the original, written when chosen; ``tile``
    a small rendition for the list; ``provider`` "tmdb" or "fanart"."""
    url: str
    tile: str
    provider: str
    lang: Optional[str]
    lang_label: str
    score: str
    size: str
    now: bool
    pick: bool


class PickerGroup(NamedTuple):
    """``code`` None is the group without text."""
    code: Optional[str]
    label: str
    rows: list[PickerRow]


class PickerView(NamedTuple):
    heading: str
    sub: str
    notes: list[str]
    groups: list[PickerGroup]
    wide: bool


def language_label(
    code: Optional[str], lang: Callable[[int], str], language_name: Callable[[str], str],
) -> str:
    """A group's or row's language: Kodi's name for a two-letter code,
    "Other" for any other code or one Kodi has no name for."""
    if code is None:
        return lang(_WITHOUT_TEXT)
    name = language_name(code) if _LANGUAGE_CODE.fullmatch(code) else ""
    return name or lang(_OTHER_LANGUAGE)


def _tmdb_serves(field: str, media_type: str) -> bool:
    """Whether TMDB has images of this art type: a season's only posters."""
    if media_type == "season":
        return field == "poster"
    return field in TMDB_IMAGES


def _score(poster: Poster, lang: Callable[[int], str]) -> str:
    if poster.provider == "tmdb":
        return lang(_VOTES).format("{:.1f}".format(float(poster.score[0])), int(poster.score[1]))
    return lang(_LIKES).format(int(poster.score[0]))


def _size(poster: Poster) -> str:
    # TMDB's candidates carry no pixel size; fanart.tv's types are HD or SD.
    if poster.provider == "tmdb":
        return ""
    return "SD" if poster.sd else "HD"


def _now_key(kodi_value: str) -> str:
    url = unwrap(kodi_form(kodi_value or ""))
    return image_key(url) if url else ""


def _pick_key(
    inputs: PickerInputs, tmdb: SiteAnswer, fanart: SiteAnswer, fanart_images: list[Poster],
    incomplete: bool, notes: list[str], lang: Callable[[int], str],
) -> str:
    """The image key of the scan's pick, or "" when there is no pick to
    mark, with the reason in ``notes`` when the slot is left alone. An
    ``incomplete`` list already has its site's note from the caller. The
    scan leaves an unmanaged, locked or gated slot alone, so choose_art is
    not asked for one."""
    reason: Optional[int] = None
    if inputs.unmanaged:
        reason = _UNMANAGED
    elif inputs.locked:
        reason = _LOCKED
    elif inputs.verdict is not None:
        reason = _VERDICT_REASONS.get(inputs.verdict)
    elif inputs.nfo_unknown:
        reason = _NFO_UNKNOWN
    elif not incomplete:
        def fanart_answer() -> Any:
            return TRANSIENT if fanart.status in _FAILED else fanart_images

        pick = choose_art(inputs.slot, tmdb.record, fanart_answer)
        if pick is TRANSIENT:
            # Unreached while an incomplete list skips choose_art; guards a
            # TRANSIENT pick should that rule change. Only fanart.tv's
            # answer is read lazily, so only it can leave the pick open.
            reason = _FANART_DOWN
        elif pick is not None:
            return image_key(pick.url)
    if reason is not None:
        text = lang(reason)
        if text not in notes:
            notes.append(text)
    return ""


def build_picker(
    inputs: PickerInputs,
    lang: Callable[[int], str],
    language_name: Callable[[str], str],
) -> Union[PickerView, int]:
    """The picker's view, or the string id of the message to show instead
    of a window.

    Only sites that serve the art type count: a site that failed (down, or
    TMDB's key rejected) makes the list incomplete, which a note says and
    which leaves no pick to mark. With no candidate to list, the message
    says the images could not be fetched when any such site failed, and
    that there are none only when every one answered.
    """
    if inputs.no_ids:
        return MESSAGE_NO_IDS
    field, slot = inputs.field, inputs.slot
    rule = ART_RULES[field]
    tmdb_serves = _tmdb_serves(field, inputs.media_type)
    tmdb = inputs.candidates.tmdb if tmdb_serves else _NOT_SERVED
    fanart = inputs.candidates.fanart
    fanart_images = fanart_slot_images(fanart.record, field, inputs.media_type, inputs.season)
    pools = {
        "tmdb": tmdb_candidates(field, tmdb.record) if tmdb_serves else [],
        "fanart": fanart_images,
    }

    notes: list[str] = []
    if fanart.status in _FAILED:
        notes.append(lang(_FANART_DOWN))
    if tmdb.status == SITE_DOWN:
        notes.append(lang(_TMDB_DOWN))
    elif tmdb.status == SITE_KEY:
        notes.append(lang(MESSAGE_TMDB_KEY))
    elif tmdb.status == SITE_NO_KEY:
        notes.append(lang(MESSAGE_NO_TMDB_KEY))
    incomplete = bool(notes)
    if rule.order == ORDER_TEXTLESS_ONLY:
        notes.append(lang(_TEXTLESS_ONLY))

    # The scan's language steps, each once, then English, which the scan
    # reaches only as a last resort but the user may still want. Key art
    # never has text, so it has no English group.
    folder_code, fallback_code = slot_languages(slot)
    tiers = art_tiers(rule, slot.art_source, folder_code, fallback_code, slot.english)
    codes = list(dict.fromkeys(code for code, _provider in tiers))
    if rule.order != ORDER_TEXTLESS_ONLY and ENGLISH not in codes:
        codes.append(ENGLISH)
    providers = list(dict.fromkeys(provider for _code, provider in tiers))

    now_key = _now_key(inputs.kodi_value)
    pick_key = _pick_key(inputs, tmdb, fanart, fanart_images, incomplete, notes, lang)

    groups: list[PickerGroup] = []
    for code in codes:
        label = language_label(code, lang, language_name)
        rows: list[PickerRow] = []
        for provider in providers:
            tier = [p for p in pools[provider] if p.lang == code]
            if not tier:
                continue
            for poster, _score_value in rank_images(tier, slot.tie_break):
                key = image_key(poster.url)
                rows.append(PickerRow(
                    url=poster.url, tile=tile_url(poster, field), provider=poster.provider,
                    lang=poster.lang, lang_label=label, score=_score(poster, lang),
                    size=_size(poster), now=bool(now_key) and key == now_key,
                    pick=bool(pick_key) and key == pick_key,
                ))
        if rows:
            groups.append(PickerGroup(code, label, rows))

    count = sum(len(group.rows) for group in groups)
    if not count:
        if tmdb.status == SITE_KEY:
            return MESSAGE_TMDB_KEY
        if tmdb.status == SITE_NO_KEY:
            return MESSAGE_NO_TMDB_KEY
        if incomplete:
            return MESSAGE_FETCH_FAILED
        return MESSAGE_NO_IMAGES

    answered = {"tmdb": tmdb, "fanart": fanart}
    sites = ", ".join(
        SITE_NAMES[provider] for provider in providers
        if answered[provider].status not in _FAILED and answered[provider].record is not None
    )
    field_label = lang(FIELD_LABELS.get(field, 0)) or field
    return PickerView(
        heading=lang(_SEPARATED).format(field_label, inputs.title),
        sub=lang(_IMAGES_FROM).format(count, sites),
        notes=notes,
        groups=groups,
        wide=field in _WIDE_FIELDS,
    )
