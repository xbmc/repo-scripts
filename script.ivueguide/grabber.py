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

# Online channel list with a bundled fallback for offline use.
GITHUB_FREEVIEW_URL = "https://raw.githubusercontent.com/totaltec2014/ivue4/refs/heads/main/script.ivueguide/freeview.json"
BUNDLED_FREEVIEW_PATH = os.path.join(translatePath(addonid.getAddonInfo('path')), 'freeview.json')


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

_EPG_PROG_STATE = {"channels": 0, "start": 25.0, "span": 21.0, "lock": threading.Lock()}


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
    if getattr(resp, "failed", 0) or resp.qsize() != len(urls):
        raise RuntimeError(
            "EPG schedule download incomplete (%d of %d requests failed or missing)."
            % (getattr(resp, "failed", 0) + len(urls) - resp.qsize(), len(urls))
        )

    pages = []
    while not resp.empty():
        try:
            page = json.loads(resp.get_nowait())
        except Exception as e:
            raise RuntimeError("Invalid EPG schedule response: %s" % e)
        if not isinstance(page, dict) or not isinstance(page.get('schedule'), list):
            raise RuntimeError("EPG schedule response had an unexpected format.")
        pages.append(page)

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
                cur_start_dt = datetime.datetime(*(time.strptime(startt, '%Y%m%d%H%M%S')[:6]))
                cur_end_dt = datetime.datetime(*(time.strptime(endt, '%Y%m%d%H%M%S')[:6]))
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

    total = sum(len(items) for items in channels.values() if isinstance(items, dict))
    if total == 0:
        return 'Fetch Failed'
    _EPG_PROG_STATE["channels"] = total

    tmpxml = userxml + '.tmp'
    channel_count = 0
    programme_count = 0
    grab_failed = False
    scraped = []

    try:
        with open(tmpxml, 'w', encoding='utf-8') as xml_file:
            xml_file.write('<?xml version="1.0" encoding="UTF-8"?>\n')
            xml_file.write('<tv>\n')

            # Write channel definitions into the temporary file first.
            # The temporary file is discarded if programme retrieval is incomplete.
            for group in channels.values():
                if not isinstance(group, dict):
                    continue
                for item in group.values():
                    if not isinstance(item, dict):
                        continue
                    name = item.get('name', '')
                    xmlid = item.get('xml_id', '')
                    name2 = item.get('rename', '')
                    logo = item.get('logo', '')
                    if not xmlid or not (name or name2):
                        continue
                    xml_file.write('\t<channel id="%s">\n' % _escape_attrib(xmlid, 'utf-8'))
                    display_name = name2 or name
                    xml_file.write('\t\t<display-name lang="en">%s</display-name>\n' % _escape_text(display_name, 'utf-8'))
                    xml_file.write('\t\t<icon src="%s" />\n' % _escape_attrib(logo, 'utf-8'))
                    xml_file.write('\t\t<url>iVue EPG Grabber</url>\n')
                    xml_file.write('\t</channel>\n')
                    channel_count += 1

            if channel_count == 0:
                try:
                    os.remove(tmpxml)
                except Exception:
                    pass
                return 'Fetch Failed'

            # Fetch programme data separately so one failed group does not
            # prevent the remaining channel definitions being retained.
            for group in channels.values():
                if not isinstance(group, dict) or not group:
                    continue
                unique_ids = [str(item) for item in group]
                try:
                    grabbed = uk_listsings('', dict(group), unique_ids, progress_callback=progress_callback)
                    if grabbed:
                        scraped.append(grabbed)
                        programme_count += len(grabbed)
                    else:
                        grab_failed = True
                except Exception as e:
                    grab_failed = True
                    xbmc.log('[iVue] EPG programme grab failed: %s' % e, xbmc.LOGERROR)

            # Do not publish a mixed/partial schedule. If any channel group
            # failed, discard this temporary file and preserve the previous guide.
            if grab_failed:
                scraped = []
                programme_count = 0

            if progress_callback:
                progress_callback(48, "Writing XML...")
            else:
                try:
                    dp.update(98, strings(30116))
                except Exception:
                    pass

            for block in scraped:
                xml_file.write(''.join(block))
            xml_file.write('</tv>')

        if progress_callback:
            progress_callback(50, "Loading into database...")
        else:
            try:
                dp.close()
            except Exception:
                pass

        # Preserve an existing guide when a refresh is incomplete.
        # On first install, publish the channel definitions so the guide
        # can still open even when programme retrieval is unavailable.
        if grab_failed or programme_count == 0:
            if not os.path.exists(userxml):
                os.replace(tmpxml, userxml)
                xbmc.log(
                    '[iVue] Initial guide created with channels only; programme data unavailable.',
                    xbmc.LOGWARNING
                )
            else:
                try:
                    os.remove(tmpxml)
                except Exception:
                    pass
                xbmc.log(
                    '[iVue] EPG refresh was incomplete; preserving the last known-good guide.',
                    xbmc.LOGWARNING
                )
            return 'Fetch Partial'

        os.replace(tmpxml, userxml)
        return 'Fetch OK'

    except Exception as e:
        xbmc.log('[iVue] Could not build EPG XML: %s' % e, xbmc.LOGERROR)
        try:
            if os.path.exists(tmpxml):
                os.remove(tmpxml)
        except Exception:
            pass
        # Never delete or overwrite the last known-good XMLTV file on a
        # file-generation failure.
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
            response = _EPG_SESSION.get(req_url, timeout=10, headers=headers)
            if response.status_code != 200:
                raise RuntimeError("HTTP %s" % response.status_code)
            data = response.text
            if dates:
                data = data.replace('data-nosnippet><b>', 'data-nosnippet><b>' + dates + ' ')
            result.put(data)
        except Exception as e:
            with prog_lock:
                result.failed = getattr(result, "failed", 0) + 1
            xbmc.log('[iVue] EPG request failed: %s' % e, xbmc.LOGWARNING)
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
    """Prefer the latest valid online channel list; fall back to bundled JSON."""
    bundled_data = _read_json_safe(BUNDLED_FREEVIEW_PATH, {})
    bundled_entries = _extract_freeview_entries(bundled_data)

    try:
        response = _EPG_SESSION.get(GITHUB_FREEVIEW_URL, timeout=10, headers=headers)
        if response.status_code == 200:
            online_data = _parse_json_lenient(response.text)
            # Do not accept syntactically valid but empty or unusable channel data.
            if _extract_freeview_entries(online_data):
                return online_data, GITHUB_FREEVIEW_URL
            xbmc.log("[iVue] Online freeview.json was invalid or contained no channels; using bundled copy.", xbmc.LOGWARNING)
        else:
            xbmc.log(
                "[iVue] Online freeview.json request returned HTTP %s; using bundled copy." % response.status_code,
                xbmc.LOGWARNING
            )
    except Exception as e:
        xbmc.log("[iVue] Online freeview.json fetch failed; using bundled copy: %s" % e, xbmc.LOGWARNING)

    if bundled_entries:
        return bundled_data, BUNDLED_FREEVIEW_PATH

    xbmc.log("[iVue] Bundled freeview.json is missing or contains no usable channels.", xbmc.LOGERROR)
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


def update_uk_listings(auto=False, progress_callback=None):
    if progress_callback:
        progress_callback(2, "Fetching channel list...")

    sec = 'uk channels'
    special_logos_base = "special://home/userdata/addon_data/script.ivueguide/logos"

    sanitize_fn = logo_builder.sanitize_filename if logo_builder is not None else (lambda n: re.sub(r'[\\/*?:"<>|]', "", n).strip())
    logos_dir = logo_builder.OUTPUT_DIR if logo_builder is not None else translatePath(special_logos_base)

    source_data, loaded_from = _load_freeview_source()
    entries = _extract_freeview_entries(source_data)
    if not entries:
        msg = f"Could not read channels from online or bundled freeview.json."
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

        final_title = raw_name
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


if __name__ == '__main__':
    prnum = sys.argv[1] if len(sys.argv) > 1 else ""
    if prnum == 'grab':
        online_chans = update_uk_listings(auto=True)
        xml_config(channel_list=online_chans)

