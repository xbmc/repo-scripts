import os
import re
import json
import unicodedata
import time
import threading
from io import BytesIO
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib3
from PIL import Image, ImageFilter, ImageDraw, ImageChops
import xbmcvfs, xbmcgui, xbmc
from strings import strings as localize


ADDON_ID = "script.ivueguide"

USE_HD_LOGOS = True 


CPU_WORKERS = min(8, os.cpu_count() or 4)
NET_WORKERS = 64
PADDING_RATIO = 0.80

RESAMPLE_LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
RESAMPLE_NEAREST = getattr(Image, "Resampling", Image).NEAREST
RESAMPLE_BICUBIC = getattr(Image, "Resampling", Image).BICUBIC

OUTPUT_DIR = xbmcvfs.translatePath(f"special://home/userdata/addon_data/{ADDON_ID}/logos")
TEMPLATE_PATH = xbmcvfs.translatePath(f"special://home/addons/{ADDON_ID}/resources/logos/template.png")




CLOUDFRONT_BASE = "https://d2n0069hmnqmmx.cloudfront.net/epgdata/1.0/newchanlogos/10000/10000/skychb"
TV_LOGOS_CDN_BASE = "https://raw.githubusercontent.com/tv-logo/tv-logos/main/countries"
TV_LOGOS_TREE_API = "https://api.github.com/repos/tv-logo/tv-logos/git/trees/main?recursive=1"

OFF_WHITE = (244, 246, 249)
DARK_SLATE = (28, 32, 40)
MID_SLATE = (112, 120, 134)
FILM4_DARK = (24, 34, 48)
QUEST_AMBER = (236, 174, 48)
QUEST_DARK_TEXT = (38, 38, 40)
VIRGIN_RED = (204, 0, 0)
TG4_PURPLE = (66, 36, 118)

FALLBACK_PALETTE = [
    (28, 32, 40),
    (22, 44, 68),
    (56, 24, 52),
    (18, 54, 58),
    (78, 22, 34),
    (44, 34, 26),
]

ROI_FAST_HINTS = ("rt", "virgin", "tg4", "la4", "oireachtas", "bbc", "vmtv")
ROI_EXCLUSIVE_RE = re.compile(
    r"(?:rt[eé]|virgin(?:\s*media)?\s*(?:one|two|three|four|more|1|2|3|4)|vmtv|tg4|c[uú]la4|oireachtas|bbc\s*(?:one|two|1|2)\s*ni\b)",
    re.IGNORECASE,
)


ITV_1_TO_4_RE = re.compile(r"^(?:itv\s*[1-4])(?:\s*\+1)?(?:\s*(?:hd|uhd))?$", re.IGNORECASE)
FILM4_RE = re.compile(r"\bfilm\s*4(?:\s*\+1)?(?:\s*(?:hd|uhd))?\b", re.IGNORECASE)
VIRGIN_RE = re.compile(r"\b(?:virgin|vmtv|heart)\b", re.IGNORECASE)
TG4_RE = re.compile(r"\btg\s*4\b", re.IGNORECASE)
BBC_PARL_RE = re.compile(r"\bbbc\s*parl(?:iament)?\b", re.IGNORECASE)

WHITE_OR_OFFWHITE_BRANDS = [
    (re.compile(r"\brt[eé]\s*(?:two|2)\b", re.IGNORECASE), (38, 134, 78), 0.65, True),
    (re.compile(r"\brt[eé]", re.IGNORECASE), (18, 86, 128), 0.65, True),
    (re.compile(r"\bbbc\s*news\b", re.IGNORECASE), (156, 16, 24), 0.45, False),
    (re.compile(r"\bbbc\s*alba\b|\bbbcalba\b", re.IGNORECASE), (22, 74, 118), 0.45, False),
    (re.compile(r"\bbbc\s*parl(?:iament)?\b", re.IGNORECASE), (98, 22, 54), 0.45, False),
    (re.compile(r"\bstv\b", re.IGNORECASE), (0, 62, 138), 0.50, False),
]

U_AND_CHANNELS = [
    (re.compile(r"\bu\s*&\s*yesterday\b|^yesterday\b", re.IGNORECASE), (56, 178, 92), (255, 255, 255)),
    (re.compile(r"\bu\s*&\s*w\b", re.IGNORECASE), (232, 44, 88), (255, 255, 255)),
    (re.compile(r"\bu\s*&\s*eden\b|^eden\b", re.IGNORECASE), (168, 212, 58), (28, 32, 40)),
    (re.compile(r"\bu\s*&\s*drama\b|^drama\b", re.IGNORECASE), (136, 92, 198), (255, 255, 255)),
    (re.compile(r"\bu\s*&\s*dave\b|^dave\b", re.IGNORECASE), (132, 186, 168), (28, 32, 40)),
]

EXACT_BOX_BRANDS = [
    (re.compile(pat, re.IGNORECASE), rgb) for pat, rgb in [
        (r"\bsky\s*news\b", (14, 38, 92)),
        (r"\bsky\s*mix\b", (86, 24, 168)),
        (r"\bsky\s*arts\b", (112, 26, 98)),
        (r"\bs4c\b", (16, 118, 122)),
        (r"\brt[eé]\s*(?:two|2)\b", (38, 134, 78)),
        (r"\brt[eé]\s*news\b", (18, 86, 128)),
        (r"\brt[eé]", (18, 86, 128)),
        # BBC Radio official broadcast colours
        (r"\bbbc\s*r(?:adio)?\s*1(?:x|\s*xtra)?\b", (224, 24, 118)),
        (r"\bbbc\s*r(?:adio)?\s*2\b", (228, 96, 22)),
        (r"\bbbc\s*r(?:adio)?\s*3\b", (188, 22, 44)),
        (r"\bbbc\s*r(?:adio)?\s*4(?:\s*extra)?\b", (20, 56, 128)),
        (r"\bbbc\s*r(?:adio)?\s*5\s*(?:l|live|sx|sports\s*extra)?\b", (16, 136, 148)),
        (r"\bbbc\s*r(?:adio)?\s*6(?:\s*music)?\b", (18, 122, 74)),
        (r"\bbbc\s*r(?:adio)?\s*(?:london|scot(?:land)?|ulster|wales|cymru|nan\s*gaidheal|foyle|asian)\b", (24, 108, 62)),
        # BBC Four official broadcast colour
        (r"\bbbc\s*(?:four|4)\b", (58, 34, 112)),
        # Remaining BBC & abbreviated EPG channels from screenshots
        (r"\bbbc\s*world\b", (168, 16, 24)),
        (r"\bbbc\s*r(?:adio|n)?\s*nan\s*g[aà]id(?:heal)?\b", (24, 108, 62)),
        (r"\bbbc\s*r(?:adio|n)?\s*asian\b", (186, 42, 24)),
        (r"\bbbc\s*(?:rb|red\s*button)\b", (184, 0, 0)),
        # Abbreviated GREAT! channels ("G! Mystery +1", "G! Action", etc.)
        (r"\bg!\s*mystery\b", (72, 22, 54)),
        (r"\bg!\s*action\b", (26, 36, 62)),
        (r"\bg!\s*tv\b", (24, 42, 86)),
        (r"\bg!\s*(?:christmas|xmas)\b", (118, 20, 36)),
        (r"\bg!\b", (48, 28, 76)),
        # Jewellery Maker (off-white card so dark "Maker" text on the right is visible)
        (r"\bjewellery\s*maker\b", OFF_WHITE),
    ]
]

BRANDS = [
    (re.compile(pat), rgb) for pat, rgb in [
        (r"\be4\b|\be4\s*extra\b", (58, 22, 68)),
        (r"\bdmax\b|\bjewellery\s*maker\b|\bgeo\s*news\b", OFF_WHITE),
        (r"\blegend|\bclubland|\btrue\s*crime", (32, 34, 40)),
        (r"\bchannels\s*24\b", (20, 52, 92)),
        (r"\bs4c\b", (16, 118, 122)),
        (r"\bblaze\b", (40, 32, 28)),
        (r"\breally\b", (64, 24, 58)),
        (r"\bchristmas\s*24", (128, 22, 36)),
        (r"\brt[eé]\s*(?:two|2)\b", (38, 134, 78)),
        (r"\brt[eé]", (18, 86, 128)),
        (r"\bbbc\s*(?:one|1)", (184, 0, 0)),
        (r"\bbbc\s*(?:two|2)", (0, 114, 114)),
        (r"\bbbc\s*three\b", (142, 16, 86)),
        (r"\bbbc\s*four\b", (32, 34, 42)),
        (r"\bbbc\s*news\b", (156, 16, 24)),
        (r"\bbbc\s*parl", (98, 22, 54)),
        (r"\bbbc\s*scotland|\bbbcscotland\b", (18, 64, 116)),
        (r"\bbbc\s*alba\b", (22, 74, 118)),
        (r"\bcbbc\b", (20, 26, 34)),
        (r"\bcbeebies\b", (92, 34, 134)),
        (r"\bbbc\b", (36, 38, 44)),
        (r"\bitv\s*quiz\b", (86, 28, 124)),
        (r"\bitv|\bstv\b|\butv\b", OFF_WHITE),
        (r"\b5\s*action\b", (32, 36, 44)),
        (r"\b5\s*star\b", (32, 36, 44)),
        (r"\b5\s*usa\b", OFF_WHITE),
        (r"\bchannel\s*4\b|\bc4\b", DARK_SLATE),
        (r"\bmore\s*4\b", (24, 66, 52)),
        (r"\b4\s*seven\b", (48, 28, 82)),
        (r"\b5\s*select\b", OFF_WHITE),
        (r"\bchannel\s*5\b|^5(?:\s*(?:hd|uhd|\+1))?$", DARK_SLATE),
        (r"\bsky\b", OFF_WHITE),
        (r"\bgb\s*news\b", (148, 20, 32)),
        (r"\btalk\b", (14, 112, 86)),
        (r"\b(?:great!?|g!)\s*action\b", (26, 36, 62)),
        (r"\b(?:great!?|g!)\s*mystery\b", (72, 22, 54)),
        (r"\b(?:great!?|g!)\s*tv\b", (24, 42, 86)),
        (r"\b(?:great!?|g!)\s*(?:christmas|xmas)\b", (118, 20, 36)),
        (r"\b(?:great!?|g!)\b", (48, 28, 76)),
    ]
]

SLUG_ALIASES = {
    "bbc one scot": "bbc-one-scotland",
    "bbc1 scot": "bbc-one-scotland",
    "bbc one scotland": "bbc-one-scotland",
    "bbc1 scotland": "bbc-one-scotland",
    "bbc scotland": "bbc-scotland", "bbcscotland": "bbc-scotland",
    "bbc alba": "bbc-alba", "bbcalba": "bbc-alba",
    "bbc news": "bbc-news", "bbcnews": "bbc-news",
    "bbc parliament": "bbc-parliament", "bbc parl": "bbc-parliament", "bbcparl": "bbc-parliament",     
    "itv1": "itv1", "itv 1": "itv1", "itv2": "itv2", "itv 2": "itv2",
    "itv3": "itv3", "itv 3": "itv3", "itv4": "itv4", "itv 4": "itv4",
    "itvbe": "itvbe", "itv quiz": "itv-quiz", "stv": "stv", "utv": "utv",
    "channel 4": "channel-4", "more4": "more4", "more 4": "more4",
    "film4": "film4", "film 4": "film4", "e4": "e4", "e4 extra": "e4-extra", "4seven": "4seven",
    "channel 5": "channel-5", "5star": "5star", "5usa": "5usa", "5action": "5action", "5select": "5select", "5drama": "5drama",
    "sky arts": "sky-arts", "sky news": "sky-news", "sky mix": "sky-mix",
    "pop": "pop", "pop max": "pop-max", "tiny pop": "tiny-pop",

    # U& Network rebrands (formerly UKTV)
    "u&dave": "u-and-dave", "u & dave": "u-and-dave", "dave": "u-and-dave",
    "u&dave ja vu": "u-and-dave-ja-vu", "dave ja vu": "u-and-dave-ja-vu",
    "u&w": "u-and-w", "u & w": "u-and-w",
    "u&drama": "u-and-drama", "u & drama": "u-and-drama", "drama": "u-and-drama",
    "u&yesterday": "u-and-yesterday", "u & yesterday": "u-and-yesterday", "yesterday": "u-and-yesterday",
    "u&eden": "u-and-eden", "u & eden": "u-and-eden", "eden": "u-and-eden",

    # GREAT! Network & Movies
    "great! movies": "great-movies", "great movies": "great-movies",
    "great! action": "great-action", "great action": "great-action", "g! action": "great-action",
    "great! mystery": "great-mystery", "great mystery": "great-mystery", "g! mystery": "great-mystery",
    "great! romance": "great-romance", "great romance": "great-romance", "g! romance": "great-romance",
    "great! christmas": "great-christmas", "great christmas": "great-christmas", "g! christmas": "great-christmas", "g! xmas": "great-christmas",
    "great! tv": "great-tv", "great tv": "great-tv", "g! tv": "great-tv",
    "legend": "legend", "legend xtra": "legend-xtra", "true crime": "true-crime", "true crime xtra": "true-crime-xtra",
    "talking pictures tv": "talking-pictures-tv", "talkingpictures": "talking-pictures-tv",

    "quest": "quest", "quest red": "quest-red", "dmax": "dmax", "really": "really",
    "food network": "food-network", "hgtv": "hgtv", "blaze": "blaze",

    # Music & Entertainment
    "clubland tv": "clubland-tv", "now 70s": "now-70s", "now 80s": "now-80s", "now 90s": "now-90s", "now rock": "now-rock",
    "challenge": "challenge", "pick": "sky-mix", "gb news": "gb-news", "talktv": "talk", "talk": "talk",
    
    "rte1": "rte-one", "rte 1": "rte-one", "rte one": "rte-one",
    "rte2": "rte-two", "rte 2": "rte-two", "rte two": "rte-two",
    "rtejr": "rtejr", "rte jr": "rtejr", "rte kidsjr": "rtejr", "rté kidsjr": "rtejr", "rte news": "rte-news",
    "virgin media one": "virgin-media-one", "virgin one": "virgin-media-one", "virgin 1": "virgin-media-one",
    "virgin media two": "virgin-media-two", "virgin two": "virgin-media-two", "virgin 2": "virgin-media-two",
    "virgin media three": "virgin-media-three", "virgin three": "virgin-media-three", "virgin 3": "virgin-media-three",
    "virgin media four": "virgin-media-four", "virgin four": "virgin-media-four", "virgin 4": "virgin-media-four",
    "virgin media more": "virgin-media-more", "virgin more": "virgin-media-more",
    "tg4": "tg4", "cula4": "cula4", "oireachtas tv": "oireachtas-tv",

}

_CARD_CACHE = {}
_CARD_LOCK = threading.Lock()
_HTTP = urllib3.PoolManager(
    num_pools=16,
    maxsize=NET_WORKERS,
    block=False,
    headers={"User-Agent": "Mozilla/5.0 (Linux; Android 15) Kodi/21"},
    retries=False,
)


def http_get_bytes(url, timeout=1.5, extra_headers=None):
    try:
        r = _HTTP.request("GET", url, timeout=urllib3.Timeout(connect=1.0, read=timeout), headers=extra_headers)
        if r.status == 200 and r.data:
            return r.data
    except Exception:
        pass
    return None


def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()


def strip_hd_suffix(name):
    return re.sub(r"\s*(?:UHD|HD)$", "", (name or "").strip(), flags=re.IGNORECASE).strip()

def load_template_specs(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"Template '{path}' not found.")
    tpl = Image.open(path).convert("RGBA")
    mask = tpl.getchannel("A")
    if mask.getextrema() == (255, 255):
        w, h = tpl.size
        corners = [tpl.getpixel((0, 0)), tpl.getpixel((w - 1, 0)), tpl.getpixel((0, h - 1)), tpl.getpixel((w - 1, h - 1))]
        bg_rgb = Counter(corners).most_common(1)[0][0][:3]
        diff = ImageChops.difference(tpl.convert("RGB"), Image.new("RGB", tpl.size, bg_rgb)).convert("L")
        mask = diff.point(lambda d: 255 if d > 15 else 0)
    # Render at 3x template resolution (~660x396) so HD logos look razor-sharp in Kodi & Android Files
    scale = 3 if tpl.width < 300 else (2 if tpl.width < 500 else 1)    
    if scale > 1:
        size = (tpl.width * scale, tpl.height * scale)
        mask = mask.resize(size, RESAMPLE_BICUBIC)
    else:
        size = tpl.size
    return size, mask


def build_shared_overlays(size, mask):
    w, h = size
    gloss = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse([(-int(w * 0.25), -int(h * 0.95)), (int(w * 1.25), int(h * 0.56))], fill=(255, 255, 255, 62))
    gloss = gloss.filter(ImageFilter.GaussianBlur(radius=1.0))
    outer_ring = ImageChops.subtract(mask, mask.filter(ImageFilter.MinFilter(3))).point(lambda a: int(a * 0.45))
    rim = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    rim.putalpha(outer_ring)
    return Image.alpha_composite(gloss, rim)


def get_cached_card(size, mask, overlay, rgb):
    with _CARD_LOCK:
        card = _CARD_CACHE.get(rgb)
    if card is not None:
        return card.copy()
    w, h = size
    r, g, b = rgb
    denom = max(1, h - 1)
    strip = Image.new("RGBA", (1, h))
    strip.putdata([(max(0, min(255, int(r * (1.16 - 0.32 * (y / denom))))),
                    max(0, min(255, int(g * (1.16 - 0.32 * (y / denom))))),
                    max(0, min(255, int(b * (1.16 - 0.32 * (y / denom))))), 255) for y in range(h)])
    card = Image.alpha_composite(strip.resize((w, h), RESAMPLE_BICUBIC), overlay)
    card.putalpha(mask)
    with _CARD_LOCK:
        _CARD_CACHE[rgb] = card
    return card.copy()


def rel_lum(rgb):
    r, g, b = [((v / 255.0) / 12.92 if (v / 255.0) <= 0.03928 else (((v / 255.0) + 0.055) / 1.055) ** 2.4) for v in rgb]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(c1, c2):
    l1, l2 = rel_lum(c1), rel_lum(c2)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def color_dist(c1, c2):
    return ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2) ** 0.5


def analyze_fg(logo):
    colors = logo.resize((48, 48), RESAMPLE_NEAREST).getcolors(2304)
    if not colors:
        return False, False, [], []
    n = 0
    white_cnt = 0
    dark_cnt = 0
    quant = Counter()
    sat_quant = Counter()
    for cnt, (r, g, b, a) in colors:
        if a <= 128:
            continue
        n += cnt
        if r > 205 and g > 205 and b > 205:
            white_cnt += cnt
        if r < 70 and g < 70 and b < 70:
            dark_cnt += cnt
        q = ((r // 16) * 16, (g // 16) * 16, (b // 16) * 16)
        quant[q] += cnt
        if (max(r, g, b) - min(r, g, b)) > 40 and not (r > 215 and g > 215 and b > 215):
            sat_quant[q] += cnt
    if not n:
        return False, False, [], []
    has_white = white_cnt >= n * 0.05
    has_dark = dark_cnt >= n * 0.05
    top_all = [col for col, cnt in quant.most_common(5) if cnt >= n * 0.03]
    top_colored = [col for col, cnt in sat_quant.most_common(4) if cnt >= max(2, n * 0.02)]
    return has_white, has_dark, top_all, top_colored


def is_clash(card_rgb, fg_info):
    has_white, has_dark, top_all, top_colored = fg_info
    lum = 0.299 * card_rgb[0] + 0.587 * card_rgb[1] + 0.114 * card_rgb[2]
    is_neutral_card = (max(card_rgb) - min(card_rgb)) < 25

    if has_white and lum > 155:
        return True
    if has_dark and lum < 80:
        return True

    for col in top_colored:
        if contrast_ratio(card_rgb, col) < 3.2 or color_dist(card_rgb, col) < 115:
            return True

    for col in top_all:
        min_cr = 2.6 if is_neutral_card else 3.0
        min_cd = 75 if is_neutral_card else 105
        if contrast_ratio(card_rgb, col) < min_cr or color_dist(card_rgb, col) < min_cd:
            return True
    return False


def detect_solid_tile_bg(logo):
    w, h = logo.size
    if w < 16 or h < 16:
        return None
    if sum(logo.getchannel("A").histogram()[230:]) / (w * h) < 0.82:
        return None
    ins = 2
    edges = (list(logo.crop((ins, ins, w - ins, ins + 1)).getdata()) +
             list(logo.crop((ins, h - ins - 1, w - ins, h - ins)).getdata()) +
             list(logo.crop((ins, ins, ins + 1, h - ins)).getdata()) +
             list(logo.crop((w - ins - 1, ins, w - ins, h - ins)).getdata()))
    opaque = [((r // 8) * 8, (g // 8) * 8, (b // 8) * 8) for r, g, b, a in edges if a > 220]
    if len(opaque) < len(edges) * 0.70:
        return None
    dom, cnt = Counter(opaque).most_common(1)[0]
    if cnt < len(opaque) * 0.80:
        return None
    lum = 0.299 * dom[0] + 0.587 * dom[1] + 0.114 * dom[2]
    if lum > 225:
        return OFF_WHITE
    if lum < 35:
        return DARK_SLATE
    return dom


def get_u_and_channel_style(names):
    for nm in names:
        if not nm:
            continue
        low = re.sub(r"\s+", " ", nm.lower()).strip()
        for pat, bg_rgb, fg_rgb in U_AND_CHANNELS:
            if pat.search(low):
                return bg_rgb, fg_rgb
    return None, None


def tint_transparent_fg(logo, target_rgb):
    w, h = logo.size
    if w < 12 or h < 8:
        return logo
    if sum(logo.getchannel("A").histogram()[230:]) / (w * h) >= 0.85:
        return logo
    r, g, b, a = logo.split()
    return Image.merge("RGBA", (
        r.point(lambda _: target_rgb[0]),
        g.point(lambda _: target_rgb[1]),
        b.point(lambda _: target_rgb[2]),
        a,
    ))


def matches_any(names, pattern, strip_ws=False):
    for nm in names:
        if not nm:
            continue
        val = re.sub(r"\s+", " ", nm).strip() if strip_ws else nm
        if pattern.search(val):
            return True
    return False


def choose_virgin_bg(logo):
    # White text -> Virgin red background; Red text -> crisp off-white background
    colors = logo.resize((48, 48), RESAMPLE_NEAREST).getcolors(2304) or []
    white_cnt = 0
    red_cnt = 0
    for cnt, (r, g, b, a) in colors:
        if a <= 128:
            continue
        if r > 210 and g > 210 and b > 210:
            white_cnt += cnt
        elif r > 130 and r > g + 55 and r > b + 55:
            red_cnt += cnt
    return OFF_WHITE if red_cnt >= white_cnt else VIRGIN_RED


def choose_brand_or_offwhite(logo, brand_rgb, min_white_ratio=0.45, check_green=False):
    colors = logo.resize((48, 48), RESAMPLE_NEAREST).getcolors(2304) or []
    white_cnt = 0
    green_cnt = 0
    total_vis = 0
    white_thresh = 225 if check_green else 215
    for cnt, (r, g, b, a) in colors:
        if a <= 128:
            continue
        total_vis += cnt
        if r > white_thresh and g > white_thresh and b > white_thresh:
            white_cnt += cnt
        elif check_green and g > r + 15 and g > b - 10:
            green_cnt += cnt
    has_green = check_green and total_vis > 0 and green_cnt > total_vis * 0.02
    if total_vis and white_cnt > total_vis * min_white_ratio and not has_green:
        return brand_rgb
    return OFF_WHITE


def prepare_tg4_fg(logo):
    w, h = logo.size
    if w < 12 or h < 8:
        return logo
    opaque_ratio = sum(logo.getchannel("A").histogram()[230:]) / float(w * h)
    px = list(logo.getdata())
    out = []
    if opaque_ratio > 0.85:
        # Solid rectangular tile (e.g. GitHub tg4-ie.png): key out the corner background color
        bg_r, bg_g, bg_b, _ = logo.getpixel((2, 2))
        for r, g, b, a in px:
            dist = abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b)
            if dist < 95:
                out.append((255, 255, 255, 0))
            else:
                out.append((255, 255, 255, 255))
    else:
        # Transparent / CloudFront box logo: strip light grey/white box & whiten TG4 letters
        for r, g, b, a in px:
            if a < 25 or (r > 175 and g > 175 and b > 175 and abs(r - b) < 35):
                out.append((255, 255, 255, 0))
            else:
                out.append((255, 255, 255, a))

    cleaned = Image.new("RGBA", (w, h))
    cleaned.putdata(out)
    bbox = cleaned.getchannel("A").point(lambda v: 255 if v > 25 else 0).getbbox()
    return cleaned.crop(bbox) if bbox else cleaned


def is_quest_main_channel(clean_name, names):
    c = re.sub(r"\s+", " ", (clean_name or "")).strip().lower()
    if c in ("quest", "quest hd", "quest uhd"):
        return True
    for nm in names:
        if not nm:
            continue
        low = re.sub(r"\s+", " ", nm.lower()).strip()
        if "+1" in low or "red" in low:
            return False
        if re.match(r"^quest(?:\s*(?:hd|uhd))?$", low):
            return True
    return False


def prepare_quest_main_fg(logo):
    w, h = logo.size
    if w < 12 or h < 8:
        return logo
    if sum(logo.getchannel("A").histogram()[230:]) / (w * h) >= 0.85:
        return logo
    r, g, b, a = logo.split()
    return Image.merge("RGBA", (
        r.point(lambda _: QUEST_DARK_TEXT[0]),
        g.point(lambda _: QUEST_DARK_TEXT[1]),
        b.point(lambda _: QUEST_DARK_TEXT[2]),
        a,
    ))


def choose_bg(names, logo, is_hires=False, epg_num=None, is_quest_main=False):
    if is_quest_main:
        return QUEST_AMBER
    if matches_any(names, VIRGIN_RE):
        return choose_virgin_bg(logo)
    for pat, brand_rgb, min_white, check_green in WHITE_OR_OFFWHITE_BRANDS:
        if matches_any(names, pat):
            return choose_brand_or_offwhite(logo, brand_rgb, min_white, check_green)
    if matches_any(names, TG4_RE):
        return TG4_PURPLE
    if matches_any(names, FILM4_RE):
        return FILM4_DARK


    for nm in names:
        if not nm:
            continue
        low = re.sub(r"\s+", " ", nm.lower()).strip()
        for pat, rgb in EXACT_BOX_BRANDS:
            if pat.search(low):
                return rgb

    fg_info = analyze_fg(logo)
    has_white, has_dark, _, _ = fg_info

    if matches_any(names, ITV_1_TO_4_RE, strip_ws=True):
        return DARK_SLATE if (has_white and not has_dark) else OFF_WHITE

    for nm in names:
        if not nm:
            continue
        low = re.sub(r"\s+", " ", nm.lower()).strip()
        base = re.sub(r"(?:^|\s| )(?:hd|uhd|\+1)(?=\s|$)|(?<=[a-z0-9])(?:hd|uhd|\+1)$", "", low).strip()
        for pat, rgb in BRANDS:
            if pat.search(base) or pat.search(low):
                if not is_clash(rgb, fg_info):
                    return rgb
                break


    tile_bg = detect_solid_tile_bg(logo)
    if tile_bg is not None:
        return tile_bg

    if has_white and has_dark and not is_clash(MID_SLATE, fg_info):
        return MID_SLATE

    if has_dark and not has_white and not is_clash(OFF_WHITE, fg_info):
        return OFF_WHITE

    if not is_clash(DARK_SLATE, fg_info):
        return DARK_SLATE

    key = "".join(n for n in names if n)
    idx = sum(ord(c) for c in key) % len(FALLBACK_PALETTE)
    for cand in FALLBACK_PALETTE[idx:] + FALLBACK_PALETTE[:idx] + [DARK_SLATE, MID_SLATE, OFF_WHITE]:
        if not is_clash(cand, fg_info):
            return cand

    return DARK_SLATE if has_white else OFF_WHITE


def crop_tight_fg(raw):
    alpha = raw.getchannel("A")
    bbox = alpha.point(lambda a: 255 if a > 90 else 0).getbbox()
    if not bbox:
        bbox = alpha.point(lambda a: 255 if a > 25 else 0).getbbox()
    return raw.crop(bbox) if bbox else raw


def scale_logo(logo, max_w, max_h, fast_cf=False):
    w, h = max(1, logo.width), max(1, logo.height)
    aspect = w / float(h)
    eff_max_w = int(max_w * (0.90 / PADDING_RATIO)) if aspect >= 2.6 else max_w
    ratio = min(eff_max_w / w, max_h / h)
    if fast_cf and ratio > 2.2:
        ratio = 2.2
    tw, th = max(1, int(round(w * ratio))), max(1, int(round(h * ratio)))
    cur = logo
    if cur.width > tw * 2 and cur.height > th * 2:
        factor = max(1, min(cur.width // (tw * 2), cur.height // (th * 2)))
        if factor > 1:
            pre_w = max(1, cur.width // factor)
            pre_h = max(1, cur.height // factor)
            cur = cur.resize((pre_w, pre_h), RESAMPLE_LANCZOS)
    resized = cur.resize((tw, th), RESAMPLE_LANCZOS)
    r, g, b, a = resized.split()
    rgb_sharp = Image.merge("RGB", (r, g, b)).filter(
        ImageFilter.UnsharpMask(radius=0.8, percent=90, threshold=2)
    )
    sr, sg, sb = rgb_sharp.split()
    return Image.merge("RGBA", (sr, sg, sb, a))



def normalize_bbc1_lon(name):
    n = re.sub(r"\s+", " ", (name or "")).strip()
    n = re.sub(r"(?i)^bbc\s*(?:one|1)\s*lon(?:don)?(?=\s|$|hd|uhd|\+1)", "BBC One", n)
    return re.sub(r"(?i)^bbc\s*one(?=(?:hd|uhd|\+1))", "BBC One ", n).strip()

def _to_ascii_english(text):
    norm = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).encode("ascii", "ignore").decode("ascii")


def clean_channel_title(raw):
    s = _to_ascii_english(re.sub(r"\s+", " ", (raw or "")).strip())
    m_suf = re.search(r"(\s*(?:UHD|HD|\+1))+$", s, re.IGNORECASE)
    suf = (" " + " ".join(re.findall(r"UHD|HD|\+1", m_suf.group(0).upper()))) if m_suf else ""
    if m_suf:
        s = s[:m_suf.start()].strip()
    if re.match(r"^stv(?:\s+(?!\+1\b)[a-z]+)*$", s, re.IGNORECASE):
        s = "STV"
    low = s.lower()
    if low in SLUG_ALIASES:
        slug = SLUG_ALIASES[low]
        special = {
            "itvbe": "ITVBe", "5star": "5STAR", "5usa": "5 USA", "5action": "5ACTION",
            "5select": "5SELECT", "5drama": "5DRAMA", "4seven": "4seven",
            "rte-one": "RTE One", "rte2": "RTE2", "rte-two": "RTE2", "rtejr": "RTE jr", "rte-news": "RTE News",
            "tg4": "TG4", "cula4": "Cula4", "pop": "POP", "pop-max": "POP Max",
            "u-and-dave": "U&Dave", "u-and-dave-ja-vu": "U&Dave Ja Vu",
            "u-and-w": "U&W", "u-and-drama": "U&Drama",
            "u-and-yesterday": "U&Yesterday", "u-and-eden": "U&Eden",
            "great-movies": "GREAT! Movies", "great-action": "GREAT! Action", "great-mystery": "GREAT! Mystery",
            "great-romance": "GREAT! Romance", "great-christmas": "GREAT! Christmas", "great-tv": "GREAT! TV",
            "talking-pictures-tv": "Talking Pictures TV", "dmax": "DMAX", "hgtv": "HGTV",
            "clubland-tv": "Clubland TV", "now-70s": "NOW 70s", "now-80s": "NOW 80s",
            "now-90s": "NOW 90s", "now-rock": "NOW Rock", "gb-news": "GB News",
        }
        if slug in special:
            return _to_ascii_english(normalize_bbc1_lon(f"{special[slug]}{suf}"))
        words = ["BBC" if w == "bbc" else "ITV" if w == "itv" else w.capitalize()
                 for w in slug.replace("-", " ").split()]
        return _to_ascii_english(normalize_bbc1_lon(f"{' '.join(words)}{suf}"))


    
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    s = re.sub(r"^BBC([A-Za-z])", r"BBC \1", s, flags=re.IGNORECASE)
    return _to_ascii_english(normalize_bbc1_lon(re.sub(r"\s+", " ", f"{s}{suf}").strip()))
    


def skip_github(clean_name, short_name, sg=None):
    comb = f"{clean_name} {short_name}".lower()
    if re.search(r"\bbbc\s*(?:news|alba|parl(?:iament)?)\b", comb):
        return False
    return bool(re.search(r"(?:^|[^a-z])(?:bbc|cbbc|cbeebies)", comb))






def load_github_tree_paths():
    if not USE_HD_LOGOS:
        return set(), {}
    data = http_get_bytes(TV_LOGOS_TREE_API, timeout=1.5, extra_headers={"Accept": "application/vnd.github.v3+json"})
    if not data:
        return set(), {}
    try:
        tree = json.loads(data.decode("utf-8")).get("tree", [])
        paths = set()
        norm_map = {}
        for item in tree:
            p = item.get("path", "")
            for folder, sfx in (("united-kingdom", "-uk"), ("ireland", "-ie")):
                if p.startswith(f"countries/{folder}/") and p.endswith(".png"):
                    paths.add(p)
                    rel = p[10:]
                    stem = rel[len(folder) + 1:-4].lower()
                    if stem.endswith(sfx):
                        stem = stem[:-len(sfx)]
                    norm_key = re.sub(r"[^a-z0-9]", "", stem)
                    norm_map.setdefault((folder, norm_key), []).append(rel)
        return paths, norm_map
    except Exception as e:
        xbmc.log(f"[iVue Logos] Tree parse error: {e}", xbmc.LOGERROR)
        return set(), {}


def resolve_hires_url(candidates, tree_paths, norm_map):
    if not tree_paths:
        return None
    cdn_base = TV_LOGOS_CDN_BASE
    slugs = []
    for raw in candidates:
        if not raw:
            continue
        ascii_raw = _to_ascii_english(raw)
        low = re.sub(r"\s+", " ", ascii_raw.lower()).strip()
        is_hd = bool(re.search(r"(?:^|\s)(?:hd|uhd)(?=\s|$)|(?<=[a-z0-9])(?:hd|uhd)$", low))
        base = re.sub(r"(?:^|\s)(?:hd|uhd)(?=\s|$)|(?<=[a-z0-9])(?:hd|uhd)$", "", low).strip()
        clean = re.sub(r"[^a-z0-9\s\-+&]", "", base).strip()
        comp = re.sub(r"[^a-z0-9]", "", clean)
        bases = [SLUG_ALIASES[k] for k in (clean, comp) if k in SLUG_ALIASES]
        auto = re.sub(r"-+", "-", re.sub(r"\s+", "-", clean.replace("&", "and").replace("+", "plus"))).strip("-")
        if auto and auto not in bases:
            bases.append(auto)
        for b in bases:
            opts = (f"{b}-hz-hd", f"{b}-hz", b) if is_hd else (f"{b}-hz", f"{b}-hz-hd", b)
            for s in opts:
                if s not in slugs:
                    slugs.append(s)
    for folder, sfx in (("united-kingdom", "uk"), ("ireland", "ie")):
        for slug in slugs:
            rel_path = f"countries/{folder}/{slug}-{sfx}.png"
            if rel_path in tree_paths:
                return f"{cdn_base}/{folder}/{slug}-{sfx}.png"
            m_list = norm_map.get((folder, re.sub(r"[^a-z0-9]", "", slug)))
            if m_list:
                first_rel = next(iter(m_list))
                return f"{cdn_base}/{first_rel}"
    return None




def _build_channel_list(raw_items, tree_paths, norm_map):
    channels = []
    for item in raw_items:
        sid, short, final_clean = item["sid"], item["short"], item["final_clean"]
        cands, cf_url = item["cands"], item["cf_url"]
        epg_num, sg = item.get("epg_num"), item.get("sg")
        hires_url = None if skip_github(final_clean, short, sg) else resolve_hires_url(cands, tree_paths, norm_map)
        channels.append((sid, short, final_clean, cands, hires_url, cf_url, epg_num, sg))
    return channels



def run(preloaded_items=None, background=False, ini_paths=None, skip_existing=True, progress_callback=None):
    t0 = time.time()
    built_count = 0
    done_count = 0
    count_lock = threading.Lock()
    epg_t, pipe_t = 0.0, 0.0
    pbg = None
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        missing_file = os.path.join(OUTPUT_DIR, "_missing.txt")
        known_missing = set()
        if skip_existing and os.path.exists(missing_file):
            try:
                with open(missing_file, "r", encoding="utf-8") as mf:
                    known_missing = {line.strip() for line in mf if line.strip()}
            except Exception:
                pass

        t_epg0 = time.time()
        if preloaded_items is not None:
            if skip_existing:
                existing_files = set(os.listdir(OUTPUT_DIR))
                pending_items = []
                for it in preloaded_items:
                    fn = sanitize_filename(it["final_clean"])
                    if fn and f"{fn}.png" not in existing_files and fn not in known_missing:
                        pending_items.append(it)
            else:
                pending_items = preloaded_items

            if pending_items:
                if progress_callback:
                    progress_callback(6.5, "Fetching HD logo list...")
                else:
                    pbg = xbmcgui.DialogProgressBG()
                    pbg.create(localize(32135), localize(32136))
                tree_paths, norm_map = load_github_tree_paths()
                channels = _build_channel_list(pending_items, tree_paths, norm_map)
            else:
                channels = []
        else:
            return
        epg_t = time.time() - t_epg0

        if channels:
            total_ch = len(channels)
            if progress_callback:
                progress_callback(7.0, localize(32137, total_ch))
            elif pbg is None:
                pbg = xbmcgui.DialogProgressBG()
                pbg.create(localize(32135), localize(32137, total_ch))
            else:
                pbg.update(5, localize(32135), localize(32137, total_ch))

            size, mask = load_template_specs(TEMPLATE_PATH)
            overlay = build_shared_overlays(size, mask)
            card_w, card_h = size
            max_w = int(card_w * PADDING_RATIO)
            max_h = int(card_h * PADDING_RATIO)

            def download_worker(ch):
                sid, short, clean, cands, hires_url, cf_url, epg_num, sg = ch
                if hires_url:
                    data = http_get_bytes(hires_url, timeout=1.5)
                    if data:
                        return ch, data, True
                data = http_get_bytes(cf_url, timeout=1.5) or http_get_bytes(cf_url, timeout=2.0)
                return (ch, data, False) if data else None

            def render_worker(ch, img_bytes, used_hires):
                nonlocal built_count, done_count
                sid, short, clean, cands, hires_url, cf_url, epg_num, sg = ch
                try:
                    clean_file = sanitize_filename(clean)
                    if not clean_file:
                        return
                    raw = Image.open(BytesIO(img_bytes)).convert("RGBA")
                    fg = crop_tight_fg(raw)
                    all_names = [clean, short] + cands

                    u_bg, u_fg = get_u_and_channel_style(all_names)
                    if u_bg is not None:
                        fg = tint_transparent_fg(fg, u_fg)
                        bg_rgb = u_bg
                    else:
                        if matches_any(all_names, TG4_RE) and not used_hires:
                            fg = prepare_tg4_fg(fg)
                        quest_main = is_quest_main_channel(clean, all_names)
                        if quest_main:
                            fg = prepare_quest_main_fg(fg)
                        bg_rgb = choose_bg(all_names, fg, is_hires=used_hires, epg_num=epg_num, is_quest_main=quest_main)

                    if matches_any(all_names, BBC_PARL_RE):
                        tight_bbox = raw.getchannel("A").point(lambda a: 255 if a > 90 else 0).getbbox()
                        if tight_bbox:
                            fg = raw.crop(tight_bbox)
                        scaled = scale_logo(fg, int(card_w * 0.90), max_h, fast_cf=(not used_hires))
                    else:
                        scaled = scale_logo(fg, max_w, max_h, fast_cf=(not used_hires))

                    card = get_cached_card(size, mask, overlay, bg_rgb)
                    card.paste(scaled, ((card_w - scaled.width) // 2, (card_h - scaled.height) // 2), mask=scaled)

                    out_path = os.path.join(OUTPUT_DIR, f"{clean_file}.png")
                    card.save(out_path, format="PNG", compress_level=1)
                    with count_lock:
                        built_count += 1
                        done_count += 1
                        if done_count % 10 == 0 or done_count == total_ch:
                            if progress_callback:
                                skin_pct = 7.0 + (3.0 * done_count / total_ch)
                                progress_callback(skin_pct, localize(32138, (done_count, total_ch)))
                            elif pbg is not None:
                                pct = min(99, int(5 + (94.0 * done_count / total_ch)))
                                pbg.update(pct, localize(32135), localize(32138, (done_count, total_ch)))
                except Exception:
                    pass

            t_pipe0 = time.time()
            with ThreadPoolExecutor(max_workers=NET_WORKERS) as net_ex, \
                 ThreadPoolExecutor(max_workers=CPU_WORKERS) as cpu_ex:
                net_futs = [net_ex.submit(download_worker, c) for c in channels]
                cpu_futs = []
                for nf in as_completed(net_futs):
                    res = nf.result()
                    if res is not None:
                        cpu_futs.append(cpu_ex.submit(render_worker, *res))
                for cf in as_completed(cpu_futs):
                    cf.result()
            pipe_t = time.time() - t_pipe0

            existing_after = set(os.listdir(OUTPUT_DIR))
            newly_missing = []
            for ch in channels:
                _, _, clean_nm, _, _, _, _, _ = ch
                fn = sanitize_filename(clean_nm)
                if fn and f"{fn}.png" not in existing_after and fn not in known_missing:
                    newly_missing.append(fn)
            if newly_missing:
                try:
                    with open(missing_file, "a", encoding="utf-8") as mf:
                        for nm in newly_missing:
                            mf.write(nm + "\n")
                except Exception:
                    pass
    finally:
        if pbg is not None:
            try:
                pbg.close()
            except Exception:
                pass
