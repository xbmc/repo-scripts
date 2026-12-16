#-*- coding: utf-8 -*-
import xbmc, xbmcvfs, xbmcplugin, xbmcaddon, xbmcgui
import re
import sys
import os
import ast
import json
import datetime
import time
import requests
import threading
import unicodedata
try:
    import Queue
except:
    import queue as Queue

import logomaker as logo_builder

from datetime import datetime as dtdeep
from operator import itemgetter
from itertools import count as _iter_count

import html as _html
from concurrent.futures import ThreadPoolExecutor
from utils import local_strings as strings
import ivue_dialog

_EPG_SESSION = requests.Session()
_EPG_ADAPTER = requests.adapters.HTTPAdapter(pool_connections=24, pool_maxsize=24)
_EPG_SESSION.mount("https://", _EPG_ADAPTER)
_EPG_SESSION.mount("http://", _EPG_ADAPTER)

pyver = sys.version_info[0]
prnum = ""
try:
    prnum = sys.argv[1]
except:
    pass


myAddon = 'script.ivueguide'
addonid = xbmcaddon.Addon(myAddon)
dialog = xbmcgui.Dialog()
pdialog = xbmcgui.DialogProgressBG()
translatePath = xbmcvfs.translatePath
userpath = translatePath(addonid.getAddonInfo('Profile'))
savepath = os.path.join(userpath, 'resources', 'xml_config')
userxml = os.path.join(userpath, 'freeview.xml')

# GitHub raw URL for freeview.json
GITHUB_FREEVIEW_URL = "https://raw.githubusercontent.com/totaltec2014/ivue4/refs/heads/main/script.ivueguide/freeview.json"


# Lightweight disk cache for categories (avoids re-fetching GitHub URL)
category_cache_file = os.path.join(savepath, 'category_cache.json')

_ONLINE_CHANNELS_CACHE = {}


headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/72.0.3626.121 Safari/537.36'}
channelGenres = {"3": "Entertainment", "4": "Radio", "5": "News", "6": "Movies", "7": "Sports", "18": "Adult"}
programGenres = {"1": "Shopping", "2": "Kids", "3": "Entertainment", "4": "Music", "5": "Documentary", "6": "Movie", "7": "Sports"}
programSubGenres = {
    (2, 1): "Cartoons",
    (2, 5): "Pre-School",
    (3, 1): "Action",
    (3, 2): "Comedy",
    (3, 3): "Crime",
    (3, 4): "Drama",
    (3, 5): "Game Show",
    (3, 6): "Science Fiction",
    (3, 7): "Soap",
    (3, 8): "Animation",
    (3, 10): "Cookery",
    (3, 11): "Reality",
    (3, 13): "Gardening",
    (3, 14): "Travel",
    (3, 17): "Homes and Property",
    (3, 18): "Homes and Property",
    (3, 22): "Antiques",
    (3, 23): "Motoring",
    (4, 1): "Classical",
    (5, 1): "Business",
    (5, 7): "Politics",
    (5, 8): "News",
    (5, 9): "Nature",
    (5, 10): "Religion",
    (5, 11): "Science",
    (5, 14): "History",
    (6, 1): "Action",
    (6, 2): "Animation",
    (6, 4): "Comedy",
    (6, 5): "Family",
    (6, 6): "Drama",
    (6, 8): "Science Fiction",
    (6, 9): "Thriller",
    (6, 10): "Horror",
    (6, 11): "Romance",
    (6, 13): "Mystery",
    (6, 14): "Western",
    (6, 19): "War",
    (7, 1): "American Football",
    (7, 2): "Cycling",
    (7, 4): "Basketball",
    (7, 6): "Cricket",
    (7, 7): "Fishing",
    (7, 8): "Football",
    (7, 9): "Golf",
    (7, 11): "Motorsport",
    (7, 12): "Horse Racing",
    (7, 13): "Rugby",
    (7, 17): "Tennis",
    (7, 18): "Wrestling",
    (7, 19): "Darts",
    (7, 20): "Sailing",
}


def _read_text_file(fpath):
    """Read a UTF-8 (with or without BOM) file on Android via standard open() or xbmcvfs.File()."""
    if not fpath:
        return ""
    try:
        with open(fpath, "r", encoding="utf-8-sig") as f:
            return f.read()
    except Exception:
        pass
    try:
        vf = xbmcvfs.File(fpath, "r")
        raw = vf.read()
        vf.close()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8-sig", "ignore")
        return raw.lstrip("\ufeff")
    except Exception:
        return ""


def _write_text_file(fpath, content):
    """Write UTF-8 text via open() with xbmcvfs.File() fallback."""
    parent = os.path.dirname(fpath)
    if parent:
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception:
            try:
                xbmcvfs.mkdirs(parent)
            except Exception:
                pass
    try:
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
            return True
    except Exception:
        pass
    try:
        vf = xbmcvfs.File(fpath, "w")
        vf.write(content)
        vf.close()
        return True
    except Exception:
        return False


def _parse_json_lenient(raw):
    """Parse strict JSON, JSON with trailing commas, or Python-style dict text."""
    if not raw or not raw.strip():
        return {}
    text = raw.strip().lstrip("\ufeff")
    try:
        return json.loads(text)
    except Exception:
        pass
    # Strip trailing commas before } or ]
    cleaned = re.sub(r",\s*([}\]])", r"\1", text)
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    # Fallback for Python dict literals (None / True / False / single quotes)
    try:
        val = ast.literal_eval(cleaned)
        if isinstance(val, (dict, list)):
            return val
    except Exception:
        pass
    return {}


def _read_json_safe(fpath, default=None):
    if default is None:
        default = {}
    raw = _read_text_file(fpath)
    if not raw:
        return default
    parsed = _parse_json_lenient(raw)
    return parsed if isinstance(parsed, (dict, list)) else default


def _write_json_safe(fpath, data):
    _write_text_file(fpath, json.dumps(data, ensure_ascii=False, indent=4))


try:
    os.stat(savepath)
except:
    os.makedirs(savepath)


############### CLEAN SKY NAMING HELPERS ####################

_CLEAN_NAME_ALIASES = {
    "itv1": "ITV1", "itv 1": "ITV1", "itv2": "ITV2", "itv 2": "ITV2",
    "itv3": "ITV3", "itv 3": "ITV3", "itv4": "ITV4", "itv 4": "ITV4",
    "itvbe": "ITVBe", "itv quiz": "ITV Quiz", "stv": "STV", "utv": "UTV",
    "channel 4": "Channel 4", "more4": "More4", "more 4": "More4",
    "film4": "Film4", "film 4": "Film4", "e4": "E4", "e4 extra": "E4 Extra", "4seven": "4seven",
    "channel 5": "Channel 5", "5star": "5STAR", "5usa": "5 USA", "5action": "5ACTION", "5select": "5SELECT",
    "sky arts": "Sky Arts", "sky news": "Sky News", "sky mix": "Sky Mix",
    "rte one": "RTE One", "rte2": "RTE2", "rte two": "RTE2", "rtejr": "RTE jr", "rte news": "RTE News",
    "virgin media one": "Virgin Media One", "virgin media two": "Virgin Media Two",
    "virgin media three": "Virgin Media Three", "virgin media four": "Virgin Media Four", "tg4": "TG4",
}

_EPG_PROG_STATE = {"channels": 0, "start": 25.0, "span": 21.0, "lock": threading.Lock()}


def _normalize_bbc1_lon(name):
    n = re.sub(r"\s+", " ", (name or "")).strip()
    n = re.sub(r"(?i)^bbc\s*(?:one|1)\s*lon(?:don)?(?=\s|$|hd|uhd|\+1)", "BBC One", n)
    return re.sub(r"(?i)^bbc\s*one(?=(?:hd|uhd|\+1))", "BBC One ", n).strip()


def _strip_hd_suffix(name):
    return re.sub(r"\s*(?:UHD|HD)$", "", (name or "").strip(), flags=re.IGNORECASE).strip()


def _clean_sky_title(raw):
    s = re.sub(r"\s+", " ", (raw or "")).strip()
    m_suf = re.search(r"(\s*(?:UHD|HD|\+1))+$", s, re.IGNORECASE)
    suf = (" " + " ".join(re.findall(r"UHD|HD|\+1", m_suf.group(0).upper()))) if m_suf else ""
    if m_suf:
        s = s[:m_suf.start()].strip()
    low = s.lower()
    if low in _CLEAN_NAME_ALIASES:
        return _normalize_bbc1_lon(f"{_CLEAN_NAME_ALIASES[low]}{suf}")
    
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return _normalize_bbc1_lon(re.sub(r"\s+", " ", f"{s}{suf}").strip())


############### CATEGORIES (CACHED - NO EXTRA URL CALLS) ####################

def _save_category_cache(channel_map):
    global _ONLINE_CHANNELS_CACHE
    _ONLINE_CHANNELS_CACHE = channel_map
    cat_map = {}
    for sec_data in channel_map.values():
        if not isinstance(sec_data, dict):
            continue
        for info in sec_data.values():
            if not isinstance(info, dict):
                continue
            cat = info.get('category', 'Other')
            if cat and cat != 'Other':
                name = (info.get('rename') or info.get('name') or '').strip().lower()
                if name:
                    cat_map.setdefault(cat, [])
                    if name not in cat_map[cat]:
                        cat_map[cat].append(name)
    _write_json_safe(category_cache_file, cat_map)


def currentcategories():
    if _ONLINE_CHANNELS_CACHE:
        categories = set()
        for item in _ONLINE_CHANNELS_CACHE:
            if not isinstance(_ONLINE_CHANNELS_CACHE[item], dict):
                continue
            for d in _ONLINE_CHANNELS_CACHE[item]:
                cat = _ONLINE_CHANNELS_CACHE[item][d].get('category', 'Other')
                if cat != 'Other':
                    categories.add(cat)
        if categories:
            return sorted(categories)

    cached = _read_json_safe(category_cache_file, {})
    if isinstance(cached, dict):
        return sorted(k for k in cached.keys() if k and k != 'Other')
    return []


def categoryChannels(current):
    if _ONLINE_CHANNELS_CACHE:
        categories = set()
        for item in _ONLINE_CHANNELS_CACHE:
            if not isinstance(_ONLINE_CHANNELS_CACHE[item], dict):
                continue
            for d in _ONLINE_CHANNELS_CACHE[item]:
                cat = _ONLINE_CHANNELS_CACHE[item][d].get('category', 'Other')
                if cat == current:
                    name = _ONLINE_CHANNELS_CACHE[item][d].get('rename') or _ONLINE_CHANNELS_CACHE[item][d].get('name', '')
                    if name:
                        categories.add(name.lower())
        if categories:
            return categories

    cached = _read_json_safe(category_cache_file, {})
    if isinstance(cached, dict) and current in cached:
        return set(cached[current])
    return set()


############### uk XML ####################

def uk_listsings(name, mydict={}, ids=[], progress_callback=None):
    limit = int(addonid.getSetting('limit'))
    ofset = addonid.getSetting('ukoffset')
    timeoffset = ofset.replace(':', '')
    urls = []
    queues = []
    seen_events = set()
    id_order = {str(sid): idx for idx, sid in enumerate(ids)}
    base_now = datetime.datetime.now()

    for sids in chunks(ids, 20):
        string_of_sids = ','.join(list(sids))
        for x in range(limit):
            listing_day = (base_now + datetime.timedelta(days=x)).strftime('%Y%m%d')
            urls.append(f'https://awk.epgsky.com/hawk/linear/schedule/{listing_day}/{string_of_sids}')

    resp = fetch_parallel(urls, progress_callback=progress_callback)
    pages = [json.loads(resp.get()) for _ in range(resp.qsize())]

    gmtime = time.gmtime
    strftime = time.strftime
    img_base = "https://images.metadata.sky.com/pd-image"
    for page in pages:
        for schedule in page.get('schedule', []):
            channel_id = str(schedule['sid'])
            order_idx = id_order.get(channel_id, 999999)
            for program in schedule.get('events', []):
                st = program['st']
                start_time = strftime('%Y%m%d%H%M%S', gmtime(st))
                event_key = (channel_id, start_time)
                if event_key in seen_events:
                    continue
                seen_events.add(event_key)
                end_time = strftime('%Y%m%d%H%M%S', gmtime(st + program['d']))
                desc = program.get('sy') or "No Information available"
                title = program['t'].replace('?', '')

                img_urls = []
                # 1. Try all widescreen 16-9/640 images first
                if program.get("programmeuuid"):
                    img_urls.append(f"{img_base}/{program['programmeuuid']}/16-9/640")
                if program.get("seasonuuid"):
                    img_urls.append(f"{img_base}/{program['seasonuuid']}/16-9/640")
                if program.get("seriesuuid"):
                    img_urls.append(f"{img_base}/{program['seriesuuid']}/16-9/640")

                # 2. Only check /cover images if no 16-9/640 image was available
                if program.get("programmeuuid"):
                    img_urls.append(f"{img_base}/{program['programmeuuid']}/cover")
                if program.get("seasonuuid"):
                    img_urls.append(f"{img_base}/{program['seasonuuid']}/cover")
                if program.get("seriesuuid"):
                    img_urls.append(f"{img_base}/{program['seriesuuid']}/cover")

                progimage = '|'.join(img_urls)

                season = program.get("seasonnumber", "")
                episode = program.get("episodenumber", "")
                eg, esg = program.get("eg") or 0, program.get("esg") or 0
                genre = programGenres.get(str(eg))
                subgenre = programSubGenres.get((eg, esg))
                if eg == 5 and subgenre:
                    genre, subgenre = subgenre, None

                queues.append((order_idx, start_time, end_time, desc, progimage, channel_id, title, season, episode, genre, subgenre))

    if not queues:
        return []

    queues.sort(key=itemgetter(0, 1))
    programs = []
    append = programs.append

    # Group events per channel to fill any off-air / missing schedule gaps seamlessly
    by_cid = {}
    cid_order = []
    for row in queues:
        cid = row[5]
        if cid not in by_cid:
            by_cid[cid] = []
            cid_order.append(cid)
        by_cid[cid].append(row)

    MAX_GAP = datetime.timedelta(hours=6)

    def _emit_gap(xmlid, g_start, g_end):
        cur = g_start
        while cur < g_end:
            nxt = min(g_end, cur + MAX_GAP)
            s_str = cur.strftime('%Y%m%d%H%M%S')
            e_str = nxt.strftime('%Y%m%d%H%M%S')
            append(f'\t<programme start="{s_str} {timeoffset}" stop="{e_str} {timeoffset}" channel="{xmlid}">\n')
            append('\t\t<title lang="en">Off Air / No Information</title>\n')
            append('\t\t<desc lang="en">No programme information available for this time slot.</desc>\n')
            append('\t</programme>\n')
            cur = nxt

    for cid in cid_order:
        info = mydict.get(cid)
        if not info:
            continue
        xmlid = info.get('xml_id')
        prev_end_dt = None

        for _, startt, endt, desc, progimg, _, title, season, episode, genre, subgenre in by_cid[cid]:
            try:
                cur_start_dt = datetime.datetime.strptime(startt, '%Y%m%d%H%M%S')
                cur_end_dt = datetime.datetime.strptime(endt, '%Y%m%d%H%M%S')
            except Exception:
                cur_start_dt = cur_end_dt = None

            if prev_end_dt and cur_start_dt and (cur_start_dt - prev_end_dt).total_seconds() > 60:
                _emit_gap(xmlid, prev_end_dt, cur_start_dt)

            append(f'\t<programme start="{startt} {timeoffset}" stop="{endt} {timeoffset}" channel="{xmlid}">\n')
            append(f'\t\t<title lang="en">{_fast_xml_text(title)}</title>\n')
            append(f'\t\t<desc lang="en">{_fast_xml_text(desc)}</desc>\n')
            if progimg:
                append(f'\t\t<icon src="{_fast_xml_attr(progimg)}"/>\n')
            if genre:
                append(f'\t\t<category lang="en">{genre}</category>\n')
            if subgenre:
                append(f'\t\t<category lang="en">{subgenre}</category>\n')
            if season != '' and episode != '':
                append(f'\t\t<episode-num system="onscreen">S{season}E{episode}</episode-num>\n')
            elif episode != '':
                append(f'\t\t<episode-num system="onscreen">S0E{episode}</episode-num>\n')
            append('\t</programme>\n')

            if cur_end_dt and (prev_end_dt is None or cur_end_dt > prev_end_dt):
                prev_end_dt = cur_end_dt

    return programs


############### MAKE XML ####################

def xml_config(xml=None, iv=None, channel_list=None, progress_callback=None):
    channels = channel_list if isinstance(channel_list, dict) and channel_list else _ONLINE_CHANNELS_CACHE

    total = 0
    for d in channels:
        if isinstance(channels[d], dict):
            total += len(channels[d])
    if total == 0:
        return 'Fetch Failed'
    _EPG_PROG_STATE["channels"] = total
    
    grabcount = 0
    if xml is None:
        try:
            xml = open(userxml, 'w+', encoding='utf-8')
        except:
            xml = open(userxml, 'w+')
    scraped = []
    xml.write('<?xml version="1.0" encoding="UTF-8"?>\n')
    xml.write('<tv>\n')

    try:
        for chan in channels:
            if not isinstance(channels[chan], dict) or not channels[chan]:
                continue
            unique_ids = []
            uk_dict = {k: v for k, v in channels[chan].items()}
            for item in channels[chan]:
                unique_ids.append(str(item))
                name = channels[chan][item].get('name', '')
                xmlid = channels[chan][item].get('xml_id', '')
                name2 = channels[chan][item].get('rename', '')
                logo = channels[chan][item].get('logo', '')
                xml.write('\t<channel id="%s">\n' % xmlid)
                if name2:
                    xml.write('\t\t<display-name lang="en">%s</display-name>\n' % _escape_text(name2, 'utf-8'))
                else:
                    xml.write('\t\t<display-name lang="en">%s</display-name>\n' % _escape_text(name, 'utf-8'))
                xml.write('\t\t<icon src="%s" />\n' % _escape_attrib(logo, 'utf-8'))
                xml.write('\t\t<url>iVue EPG Grabber</url>\n')
                xml.write('\t</channel>\n')
            grabbed = uk_listsings('', uk_dict, unique_ids, progress_callback=progress_callback)
            scraped.append(grabbed)
            if len(scraped) > 0:
                grabcount += 1
    except Exception as e:
        ivue_dialog.ok(strings(30107), str(e))
        grabcount = 0

    if progress_callback:
        progress_callback(48, "Writing XML...")
    else:
        try:
            dp.update(98, strings(30116))
        except Exception:
            pass

    for block in scraped:
        if block:
            xml.write(''.join(block))
    xml.write('</tv>')

    xml.close()
    if progress_callback:
        progress_callback(50, "Loading into database...")
    else:
        try:
            dp.close()
        except:
            pass

    if grabcount > 0:
        return 'Fetch OK'
    else:
        try:
            os.remove(userxml)
        except:
            pass
        return 'Fetch Failed'


def chunks(data, SIZE=10000):
    for start in range(0, len(data), SIZE):
        yield data[start:start + SIZE]


############### FORMATTING ####################

_escape_map = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
}

if sys.version[:3] == "1.5":
    _escape = re.compile(r"[&<>\"\x80-\xff]+")
else:
    _escape = re.compile(r"[&<>\"\x80-\uffff]+")


def _encode(s, encoding):
    try:
        if pyver >= 3:
            return s.encode(encoding).decode('utf-8', 'ignore')
        else:
            return s.encode(encoding)
    except AttributeError:
        return s


def _encode_entity(text, pattern=_escape):
    def escape_entities(m, map=_escape_map):
        out = []
        append = out.append
        for char in m.group():
            text = map.get(char)
            if text is None:
                text = "&#%d;" % ord(char)
            append(text)
        return ''.join(out)

    try:
        return _encode(pattern.sub(escape_entities, text), "ascii")
    except TypeError:
        return text


def _escape_text(text, encoding=None):
    try:
        if encoding:
            try:
                text = _encode(text.lstrip(' '), encoding)
            except UnicodeError:
                return _encode_entity(text.lstrip(' '))
        text = text.replace("&", "&amp;")
        text = text.replace("<", "&lt;")
        text = text.replace(">", "&gt;")
        if pyver >= 3:
            return text.decode('utf-8', 'ignore').replace('&', '&amp;').lstrip(' ')
        else:
            return text.lstrip(' ')
    except (TypeError, AttributeError):
        return text.lstrip(' ')


def _escape_attrib(text, encoding=None):
    try:
        if encoding:
            try:
                text = _encode(text, encoding)
            except UnicodeError:
                return _encode_entity(text)
        text = text.replace("&", "&amp;")
        text = text.replace("'", "&apos;")
        text = text.replace("\"", "&quot;")
        text = text.replace("<", "&lt;")
        text = text.replace(">", "&gt;")
        if pyver >= 3:
            return text.decode('utf-8', 'ignore').replace('&', '&amp;')
        else:
            return text
    except (TypeError, AttributeError):
        return text


def remove_accents(text, code):
    normalized = unicodedata.normalize('NFD', (text + code).replace('&', 'and').replace(' ', '').replace('+', 'Plus').replace('!', ''))
    return ''.join(char for char in normalized if unicodedata.category(char) != 'Mn')


def _fast_xml_text(text):
    if not text:
        return ""
    return _html.escape(str(text).lstrip(' '), quote=False)


def _fast_xml_attr(text):
    if not text:
        return ""
    return _html.escape(str(text), quote=True)


def fetch_parallel(urls_to_load, uk=False, progress_callback=None):
    global dp
    if not progress_callback:
        dp = xbmcgui.DialogProgress()
        dp.create(strings(30107), strings(30121))
    total = max(1, len(urls_to_load))
    result = Queue.Queue()
    done_box = [0]
    prog_lock = threading.Lock()

    def _worker(item):
        if not progress_callback and dp.iscanceled():
            return
        if isinstance(item, (list, tuple)):
            req_url, dates = item
        else:
            req_url, dates = item, None
        try:
            data = _EPG_SESSION.get(req_url, timeout=10, headers=headers).text
            if dates:
                data = data.replace('data-nosnippet><b>', 'data-nosnippet><b>' + dates + ' ')
            result.put(data)
        except Exception:
            pass
        with prog_lock:
            done_box[0] += 1
            step = done_box[0]
            if progress_callback:
                ch_total = _EPG_PROG_STATE["channels"] or total
                ch_done = min(ch_total, max(1, int(round(ch_total * step / total))))
                pct = _EPG_PROG_STATE["start"] + (_EPG_PROG_STATE["span"] * step / total)
                progress_callback(pct, f"Grabbing EPG ({ch_done}/{ch_total})...")
            else:
                pct = int(90.0 * step / total)
                dp.update(pct, strings(30121))

    with ThreadPoolExecutor(max_workers=20) as ex:
        list(ex.map(_worker, urls_to_load))

    if progress_callback:
        progress_callback(46, "Writing XML...")
    else:
        dp.update(92, strings(30116))
    return result


################ ONLINE FREEVIEW LOADER #################

def _load_freeview_source():
    """Load freeview.json from GitHub."""
    if GITHUB_FREEVIEW_URL:
        try:
            r = _EPG_SESSION.get(GITHUB_FREEVIEW_URL, timeout=10)
            if r.status_code == 200:
                parsed = _parse_json_lenient(r.text)
                if parsed:
                    return parsed, GITHUB_FREEVIEW_URL
        except Exception as e:
            xbmc.log(f"[iVue] GitHub freeview.json fetch failed: {e}", xbmc.LOGERROR)
    return {}, ""


def _extract_freeview_entries(source_data):
    """Extract (sid, raw_name, xml_id, category) tuples from any freeview.json structure."""
    entries = []
    if not source_data:
        return entries

    # Format A: Top-level dict with section wrapper e.g. {"uk channels": {"2002": {"name": ...}}}
    if isinstance(source_data, dict):
        sample_val = next(iter(source_data.values()), None)
        if isinstance(sample_val, dict) and "name" not in sample_val and "title" not in sample_val:
            for _, chan_map in source_data.items():
                if not isinstance(chan_map, dict):
                    continue
                for sid, info in chan_map.items():
                    if isinstance(info, dict):
                        nm = (info.get("name") or info.get("title") or "").strip()
                        if sid and nm:
                            entries.append((
                                str(sid).strip(),
                                nm,
                                (info.get("xml_id") or "").strip(),
                                (info.get("category") or "Other").strip(),
                            ))
                    elif isinstance(info, str) and sid and info.strip():
                        entries.append((str(sid).strip(), info.strip(), "", "Other"))
            return entries

        # Format B: Direct {"2002": {"name": "BBC One", ...}} or {"2002": "BBC One"}
        for sid, info in source_data.items():
            if isinstance(info, dict):
                nm = (info.get("name") or info.get("title") or "").strip()
                if sid and nm:
                    entries.append((
                        str(sid).strip(),
                        nm,
                        (info.get("xml_id") or "").strip(),
                        (info.get("category") or "Other").strip(),
                    ))
            elif isinstance(info, str) and sid and info.strip():
                entries.append((str(sid).strip(), info.strip(), "", "Other"))
        return entries

    # Format C: List of channel objects [{"sid": "2002", "name": "BBC One"}, ...]
    if isinstance(source_data, list):
        for item in source_data:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("sid") or item.get("id") or item.get("provider_id") or "").strip()
            nm = (item.get("name") or item.get("title") or "").strip()
            if sid and nm:
                entries.append((
                    sid,
                    nm,
                    (item.get("xml_id") or "").strip(),
                    (item.get("category") or "Other").strip(),
                ))
    return entries


def update_uk_listsings(auto=False, progress_callback=None):
    if progress_callback:
        progress_callback(2, "Fetching channel list...")

    sec = 'uk channels'
    special_logos_base = "special://home/userdata/addon_data/script.ivueguide/logos"

    clean_fn = logo_builder.clean_channel_title if logo_builder is not None else _clean_sky_title
    sanitize_fn = logo_builder.sanitize_filename if logo_builder is not None else (lambda n: re.sub(r'[\\/*?:"<>|]', "", n).strip())
    logos_dir = logo_builder.OUTPUT_DIR if logo_builder is not None else translatePath(special_logos_base)

    source_data, loaded_from = _load_freeview_source()
    entries = _extract_freeview_entries(source_data)
    if not entries:
        msg = f"Could not read channels from:\n{GITHUB_FREEVIEW_URL}"
        xbmc.log(f"[iVue] {msg}", xbmc.LOGERROR)
        if not auto:
            ivue_dialog.ok('iVue', msg)
        return {}

    logo_items = []
    seen_sids = set()
    for sid, raw_name, existing_xml_id, cat in entries:
        if not sid or not raw_name or sid in seen_sids:
            continue
        seen_sids.add(sid)

        final_title = clean_fn(raw_name)
        cands = [final_title] if final_title == raw_name else [final_title, raw_name]
        cf_url = "https://d2n0069hmnqmmx.cloudfront.net/epgdata/1.0/newchanlogos/10000/10000/skychb{}.png".format(sid)

        xml_id = existing_xml_id or remove_accents(final_title, '.ie' if re.search(r"\b(?:rte|virgin\s*media|tg4|cula4|oireachtas)\b", final_title, re.IGNORECASE) else '.uk')

        logo_items.append({
            'sid': sid,
            'short': raw_name,
            'final_clean': final_title,
            'cands': cands,
            'cf_url': cf_url,
            'epg_num': None,
            'sg': None,
            'xml_id': xml_id,
            'cat': cat or 'Other',
        })

    try:
        os.makedirs(logos_dir, exist_ok=True)
        existing_lower = {f.lower(): f for f in os.listdir(logos_dir)}
    except Exception:
        existing_lower = {}

    needs_logos = any(
        f"{sanitize_fn(it['final_clean'])}.png".lower() not in existing_lower
        for it in logo_items
    )

    if needs_logos and logo_builder is not None:
        _EPG_PROG_STATE["start"] = 25.0
        _EPG_PROG_STATE["span"] = 21.0
        if progress_callback:
            progress_callback(5, "Building missing logos...")
        try:
            logo_builder.run(
                preloaded_items=logo_items,
                background=False,
                skip_existing=True,
                progress_callback=progress_callback,
            )
        except TypeError:
            logo_builder.run(preloaded_items=logo_items, background=False, skip_existing=True)
        except Exception as e:
            xbmc.log(f"[iVue] Logo build failed: {e}", xbmc.LOGERROR)
        if progress_callback:
            progress_callback(25, "Preparing EPG...")
    else:
        _EPG_PROG_STATE["start"] = 3.0
        _EPG_PROG_STATE["span"] = 43.0
        if progress_callback:
            progress_callback(3, "Preparing EPG...")

    try:
        existing_lower = {f.lower(): f for f in os.listdir(logos_dir)}
    except Exception:
        existing_lower = {}

    new_data = {}
    for item in logo_items:
        sid = item['sid']
        final_title = item['final_clean']
        matched_png = ""
        for candidate in (final_title, item['short']):
            if not candidate:
                continue
            png_name = f"{sanitize_fn(candidate)}.png"
            real_fn = existing_lower.get(png_name.lower())
            if real_fn:
                matched_png = f"{special_logos_base}/{real_fn}"
                break

        new_data[sid] = {
            'name': final_title,
            'logo': matched_png,
            'xml_id': item['xml_id'],
            'category': item['cat'],
        }

    online_channels = {sec: new_data}
    _save_category_cache(online_channels)

    if auto:
        return online_channels
    else:
        ivue_dialog.ok(strings(30107), strings(30122, len(new_data)))
        return online_channels


if prnum == 'grab':
    online_chans = update_uk_listsings(auto=True)
    try:
        file = open(userxml, 'w+', encoding='utf-8')
    except:
        file = open(userxml, 'w')
    xml_config(file, channel_list=online_chans)
