import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import json
import random
import os
import re
import time
import shutil
import copy
import datetime
import struct
import threading

from resources.lib.texts import S, T

# Madnox Cinema shares its CONTENT folder layout with PreShow Experience (script.preshowexperience):
# one media library on disk, two independent engines. Madnox only ever READS PreShow's settings
# (content.path, for display + "use PreShow's folder"); it never writes them, and PreShow never
# reads Madnox's skin settings. Old Madnox folder names (Feature_Intros, Audio/..., Ratings/...)
# are still read as a fallback until the user runs "Check / repair", which copies them into the
# PreShow layout, verifies every file, then MOVES (renames) the old folders into an archive folder.
# Nothing is ever deleted.

VIDEO_EXT = ('.mp4', '.mkv', '.mpg', '.mpeg', '.avi', '.mov', '.wmv', '.m4v', '.ts', '.m2ts')
PRESHOW_ID = 'script.preshowexperience'
ARCHIVE_PREFIX = '_Madnox_Legacy_Archive_'

# --- PreShow Experience content tree (mirrors preshowexperience/content.py UserContent._tree) ---
AUDIO_DIR = 'Audio Format Bumpers'
RATINGS_DIR = 'Ratings Bumpers'
VIDEO_DIR = 'Video Bumpers'

AUDIO_FORMATS = ['Auro-3D', 'Dolby Atmos', 'Dolby Digital', 'Dolby Digital Plus', 'Dolby TrueHD',
                 'DTS', 'DTS-HD Master Audio', 'DTS-X', 'Datasat', 'Other', 'THX']
# Madnox-only extras PreShow tolerates (it loads any sub-folder as a format name)
AUDIO_EXTRAS = ['Stereo', 'Dolby Stereo']
RATING_SYSTEMS = ['MPAA', 'BBFC', 'DEJUS', 'FSK']
VIDEO_BUMPERS = ['PreShow', 'Sponsors', 'Commercials', 'Countdown', 'Courtesy', 'Feature Intro',
                 'Feature Outro', 'Intermission', 'Short Film', 'Theater Intro', 'Theater Outro',
                 'Trailers Intro', 'Trailers Outro', 'Trivia Intro', 'Trivia Outro']
PLAIN_DIRS = ['Music', 'Actions', 'Sequences', 'Trailers', 'Trivia', 'Slideshow']
# Madnox-only: studio logos (not part of PreShow's tree; PreShow ignores unknown root folders)
BRANDS_DIR = 'Brands'

REQUIRED_TREE = (
    [AUDIO_DIR + '/' + f for f in AUDIO_FORMATS + AUDIO_EXTRAS] +
    [RATINGS_DIR + '/' + s for s in RATING_SYSTEMS] +
    [VIDEO_DIR + '/' + v for v in VIDEO_BUMPERS] +
    PLAIN_DIRS + [BRANDS_DIR]
)

# Stage -> folders to try, PreShow layout first, then old Madnox names (pre-migration fallback)
STAGE_FOLDERS = {
    'feature_intro': [VIDEO_DIR + '/Feature Intro', 'Feature_Intros', 'Intros'],
    'feature_outro': [VIDEO_DIR + '/Feature Outro', 'Feature_Outros', 'Outros'],
    'trailers_intro': [VIDEO_DIR + '/Trailers Intro', 'Trailer_Intros'],
    'trailers_outro': [VIDEO_DIR + '/Trailers Outro', 'Trailer_Outros'],
    'courtesy': [VIDEO_DIR + '/Courtesy', 'Courtesy'],
    'countdown': [VIDEO_DIR + '/Countdown', 'Countdowns'],
    'trailers': ['Trailers'],
    'intermission': [VIDEO_DIR + '/Intermission'],
    'snack_bar': [VIDEO_DIR + '/Commercials/Snack Bar'],
    # optional stages (item 8E, 2026-10-27); Commercials/Snack Bar stays the Retro snack bar's own pick
    'theater_intro': [VIDEO_DIR + '/Theater Intro'],
    'commercials': [VIDEO_DIR + '/Commercials'],  # + every subfolder, see SUBFOLDER_STAGES
    'short_film': [VIDEO_DIR + '/Short Film'],
}

# --- OPTIONAL STAGES (item 8E): off by default. Skin.HasSetting(CinemaTheaterIntro),
# Skin.String(CinemaCommercials) '' / 1 / 2 / 3, Skin.String(CinemaShortFilm) '' / On / Under2h.
# A style can set them (keys theater_intro / commercials / short_film). Mid-film intermission: handoff open item 10.
SHORT_FILM_MAX_RUNTIME = 2 * 3600
# stages whose folders are searched with all their subfolders (users sort clips their own way); value = names skipped
SUBFOLDER_STAGES = {'commercials': ['snack bar']}

def with_subfolders(path, sep, skip, depth=3):
    """path + every subfolder below it (skip = lower-case folder names left out)."""
    out = [path]
    if depth <= 0: return out
    for d in list_dir(path)[0]:
        if d.lower() in skip or d.startswith('.'): continue
        out += with_subfolders(path + d + sep, sep, skip, depth - 1)
    return out  # 'Under2h': only before films shorter than this

# Old Madnox folder -> PreShow folder (Ratings handled separately: files are renamed to the rating)
LEGACY_MAP = [
    ('Feature_Intros', VIDEO_DIR + '/Feature Intro'),
    ('Intros', VIDEO_DIR + '/Feature Intro'),
    ('Feature_Outros', VIDEO_DIR + '/Feature Outro'),
    ('Outros', VIDEO_DIR + '/Feature Outro'),
    ('Trailer_Intros', VIDEO_DIR + '/Trailers Intro'),
    ('Trailer_Outros', VIDEO_DIR + '/Trailers Outro'),
    ('Courtesy', VIDEO_DIR + '/Courtesy'),
    ('Countdowns', VIDEO_DIR + '/Countdown'),
    ('Audio', AUDIO_DIR),
]
LEGACY_RATINGS = 'Ratings'

# --- SHOW STYLES (item 8B, 2026-10-27): Skin.String(CinemaStyle) picks one; '' = My settings (the toggles as set).
# A style only OVERRIDES while it is active, it never changes a toggle. Keywords pick by file name inside the
# normal stage folders; nothing matching = the usual random pick, so a style never leaves a stage empty.
# --- THEME LOCK (item 8C, 2026-10-27): Skin.String(CinemaTheme) '' = Random (old behaviour: a random set, never
# the last one twice), 'Rotate' = the complete sets in order, one per show, or a set name (the "<Theme> - <Stage>"
# file-name prefix) = always that set. A fixed set beats the season; a style's keywords still win their own stages.
THEME_STAGES = ['Feature Intro', 'Feature Outro', 'Trailers Intro', 'Trailers Outro', 'Courtesy', 'Countdown', 'Intermission']
THEME_MIN_STAGES = 3  # fewer = a one-off clip, not a bumper set

# on-screen name of each stage (the keys double as PreShow folder names, so they stay English in the code)
STAGE_TEXT = {'theater intro': 31900, 'feature intro': 32479, 'trailers intro': 32480, 'trailers outro': 32481,
              'snack bar': 32482, 'commercials': 31171, 'courtesy': 31461, 'intermission': 32483, 'short film': 31902,
              'countdown': 31460, 'feature outro': 32484, 'trailer': 20410}


def stage_name(stage):
    sid = STAGE_TEXT.get(stage.lower())
    return (T(sid) if sid >= 32000 else S(sid)) if sid else stage

# --- SMART PICKS (item 8D, 2026-10-27): the movie steers the picks. Weakest rule: a style or a fixed theme always
# wins. Off with Skin.HasSetting(CinemaDisableSmart). Horror -> Halloween bumpers + Horror MPAA; before 1980 ->
# Vintage/Retro MPAA + film countdown; 4K/HDR -> "4K"/"UHD" audio bumpers first; no repeat of recent picks.
HISTORY_FILE = 'special://profile/addon_data/script.skin.madnox/cinema_history.json'
HISTORY_KEEP = 40  # file names, all stages together (about the last 5 shows)

def load_history():
    try:
        with open(xbmcvfs.translatePath(HISTORY_FILE), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []

def save_history(names):
    try:
        path = xbmcvfs.translatePath(HISTORY_FILE)
        make_dirs(os.path.dirname(path))
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(names[-HISTORY_KEEP:], f)
    except Exception as e:
        log('history save failed: %s' % e)

def short_theme(name):
    return name.replace(' PreShow Experience Bumper Set', '').strip()

STYLE_LABELS = {'Quick': 'Quick', 'Retro': 'Retro Drive-in', 'IMAX': 'IMAX Night', 'Kids': 'Kids'}
STYLES = {
    'Quick': {
        'on': ['FeatureIntro', 'Ratings'],
        'off': ['TrailerIntro', 'TrailerOutro', 'Audio', 'Courtesy', 'Countdown', 'Studio', 'FeatureOutro'],
        'trailers': 1,
        'theater_intro': False, 'commercials': 0, 'short_film': '',
    },
    'Retro': {
        'on': ['TrailerIntro', 'Ratings', 'Countdown'],
        'keywords': {'trailers_intro': ['coming soon'], 'countdown': ['film'],
                     'intermission': ['filmack', 'concession']},
        'mpaa': ['vintage', 'retro'],
        'snack_bar': 2,        # Video Bumpers/Commercials/Snack Bar, after the trailers
        'intermission': True,  # just before the countdown (never mid-film)
        'commercials': 1,
    },
    'IMAX': {
        'on': ['Audio', 'Countdown', 'Studio'],
        'keywords': {'countdown': ['imax']},
        'studio_keyword': 'imax',  # an IMAX logo from Brands/ takes the studio slot
        'audio_first': ['Dolby Atmos', 'DTS-X'],
    },
    'Kids': {
        'on': ['Courtesy', 'Ratings'],
        'keywords': {'courtesy': ['spongebob']},
        'mpaa': ['colors'],
        'max_trailers': 2,
        'short_film': 'On',
    },
}

# --- SEASONAL (item 8A, 2026-10-27): Seasonal/<season>/<same PreShow path> is tried before the
# normal folder for every stage while the season is active. Nothing is moved. Skin.String(CinemaSeason):
# '' = Auto (date windows below), 'Off', or a season name to force it.
SEASONAL_DIR = 'Seasonal'
SEASONS = ['Halloween', 'Christmas', 'Valentines', 'Autumn', 'Patriotic']

def season_for_date(day):
    m, d = day.month, day.day
    if m == 10: return 'Halloween'
    if m == 12: return 'Christmas'
    if m == 2 and d <= 14: return 'Valentines'
    if m == 11: return 'Autumn'
    if m == 7 and d <= 7: return 'Patriotic'
    if m == 5:
        # Memorial Day weekend: the Saturday to the last Monday of May
        last_monday = 31 - (datetime.date(day.year, 5, 31).weekday() % 7)
        if last_monday - 2 <= d <= last_monday: return 'Patriotic'
    return None

def active_season():
    choice = get_skin_string('CinemaSeason')
    if choice == 'Off': return None
    if choice in SEASONS: return choice
    return season_for_date(datetime.date.today())
MPAA_RATINGS = ['G', 'PG', 'PG-13', 'R', 'NC-17', 'NR']

# --- HELPER FUNCTIONS ---

def log(msg):
    xbmc.log('[Madnox Cinema] %s' % msg, level=xbmc.LOGINFO)

def get_skin_string(setting):
    value = xbmc.getInfoLabel('Skin.String(%s)' % setting)
    return value if value != '' else None

def set_skin_string(setting, value):
    xbmc.executebuiltin('Skin.SetString(%s,%s)' % (setting, value))

def set_skin_name(setting, value):
    # quoted: bumper-set names carry "&" and apostrophes (Chrome & Fire, Valentine's Day 2025). Not for paths:
    # a quoted \NAS\share path could lose backslashes.
    xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (setting, value))

def is_disabled(feature_suffix):
    return xbmc.getCondVisibility('Skin.HasSetting(CinemaDisable%s)' % feature_suffix)

def mpaa_code(text):
    """'Rated PG-13' / 'USA:R' -> 'PG-13' / 'R'; None when there is no usable rating."""
    clean = (text or '').replace('Rated ', '').replace('USA:', '').strip().upper()
    if re.search(r'\bNC-?17\b', clean): return 'NC-17'
    if re.search(r'\bPG-?13\b', clean): return 'PG-13'
    if re.search(r'\bPG\b', clean): return 'PG'
    if re.search(r'\bNR\b', clean) or 'NOT RATED' in clean: return 'NR'
    if re.search(r'\bR\b', clean): return 'R'
    if re.search(r'\bG\b', clean): return 'G'
    return None

def json_call(method, params=None):
    payload = {
        'jsonrpc': '2.0', 'method': method, 'params': params or {}, 'id': 1
    }
    try:
        response = xbmc.executeJSONRPC(json.dumps(payload))
        return json.loads(response)
    except Exception as e:
        log('JSONRPC Error: %s' % str(e))
        return {}

def preshow_content_path():
    """PreShow's content.path, read-only. None when PreShow is missing/disabled/unset."""
    try:
        value = xbmcaddon.Addon(PRESHOW_ID).getSetting('content.path')
        return value or None
    except Exception:
        return None

def brand_words(name):
    """'Warner Bros. Pictures' -> ['warner', 'bros', 'pictures']; drops (2023), [4K], ® and punctuation."""
    name = re.sub(r'[\(\[].*?[\)\]]', ' ', name.lower())
    name = ' '.join(re.findall(r'[a-z0-9]+', name.replace('&', ' and ')))
    for long_name, short in STUDIO_ALIASES:
        name = re.sub(r'\b%s\b' % long_name, short, name)
    return [w for w in name.split() if not re.match(r'^(19|20)\d\d$', w)]

# Spelling variants between library studio names and logo file names
STUDIO_ALIASES = [
    ('metro goldwyn mayer', 'mgm'),
    ('lions gate', 'lionsgate'),
    ('tri star', 'tristar'),
    ('twentieth century', '20th century'),
    ('dreamworks skg', 'dreamworks'),
]

def contains_run(words, part):
    """True when `part` appears as a consecutive run of whole words inside `words`."""
    n = len(part)
    return any(words[i:i + n] == part for i in range(len(words) - n + 1))

def same_path(a, b):
    if not a or not b:
        return False
    norm = lambda p: p.replace('\\', '/').rstrip('/').lower()
    return norm(a) == norm(b)

# --- PATH HANDLING (keeps the root's own separator: D:\, \\NAS\share\, smb://, nfs://) ---

class Root(object):
    def __init__(self, raw):
        raw = raw or ''
        self.sep = '/' if ('://' in raw or '/' in raw and '\\' not in raw) else '\\'
        if '://' not in raw:
            raw = xbmcvfs.translatePath(raw)
        self.path = raw.rstrip('/\\') + self.sep if raw else None

    def join(self, *parts):
        rel = self.sep.join(p.replace('/', self.sep).replace('\\', self.sep).strip(self.sep) for p in parts if p)
        return self.path + rel

    def dir(self, *parts):
        return self.join(*parts) + self.sep

# File ops: plain disk / UNC paths (D:\..., \\NAS\share\...) go through the OS, because Kodi's VFS
# mangles UNC paths (\\192.168.0.34\... -> /192.168.0.34/..., every mkdirs/listdir fails, 2026-10-26).
# Only real VFS URLs (smb://, nfs://, special://...) use xbmcvfs.

def is_url(path):
    return '://' in path

def exists(path):
    if is_url(path):
        return xbmcvfs.exists(path)
    return os.path.exists(path)

def list_dir(path):
    try:
        if is_url(path):
            return xbmcvfs.listdir(path)
        entries = os.listdir(path)
        return ([e for e in entries if os.path.isdir(os.path.join(path, e))],
                [e for e in entries if os.path.isfile(os.path.join(path, e))])
    except Exception as e:
        log('listdir failed %s: %s' % (path, e))
        return [], []

def make_dirs(path):
    try:
        if is_url(path):
            xbmcvfs.mkdirs(path)
        else:
            os.makedirs(path, exist_ok=True)
    except Exception as e:
        log('mkdirs failed %s: %s' % (path, e))
    return exists(path)

def copy_file(src, dest):
    try:
        if is_url(src) or is_url(dest):
            return bool(xbmcvfs.copy(src, dest))
        shutil.copy2(src, dest)
        return True
    except Exception as e:
        log('copy failed %s -> %s: %s' % (src, dest, e))
        return False

def rename_path(src, dest):
    try:
        if is_url(src) or is_url(dest):
            return bool(xbmcvfs.rename(src, dest))
        os.rename(src, dest)
        return True
    except Exception as e:
        log('rename failed %s -> %s: %s' % (src, dest, e))
        return False

def file_size(path):
    try:
        if is_url(path):
            return xbmcvfs.Stat(path).st_size()
        return os.path.getsize(path)
    except Exception:
        return -1

def play_path(path):
    """Kodi's player wants smb:// for a UNC path (Win32 smb:// maps back to the OS share)."""
    if path.startswith('\\\\'):
        return 'smb://' + path[2:].replace('\\', '/')
    return path

def video_files(path):
    dirs, files = list_dir(path)
    return [f for f in files if f.lower().endswith(VIDEO_EXT)]

# --- MEDIA DURATION (line-up preview): read the length from the container header, no playback.
# MP4/MOV/M4V: moov/mvhd. MKV/WEBM: Segment/Info TimecodeScale + Duration. Anything else: None.

class _Reader(object):
    def __init__(self, path):
        self.vfs = is_url(path)
        self.f = xbmcvfs.File(path) if self.vfs else open(path, 'rb')

    def read(self, n):
        if n <= 0: return b''  # xbmcvfs readBytes(0) = read the WHOLE file (hung the preview on MKVs over nfs)
        data = self.f.readBytes(n) if self.vfs else self.f.read(n)
        return bytes(data)

    def seek(self, pos):
        self.f.seek(pos, 0)

    def tell(self):
        return self.f.tell()

    def close(self):
        self.f.close()

def _mp4_duration(r, end):
    pos = 0
    for _ in range(64):
        if pos + 8 > end: return None
        r.seek(pos)
        head = r.read(8)
        if len(head) < 8: return None
        size, kind = struct.unpack('>I4s', head)
        hdr = 8
        if size == 1:
            size = struct.unpack('>Q', r.read(8))[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr: return None
        if kind == b'moov':
            pos, end = pos + hdr, pos + size  # descend
            continue
        if kind == b'mvhd':
            ver = r.read(4)[0]
            if ver == 1:
                r.read(16)
                scale, dur = struct.unpack('>IQ', r.read(12))
            else:
                r.read(8)
                scale, dur = struct.unpack('>II', r.read(8))
            return dur / float(scale) if scale else None
        pos += size
    return None

def _avi_duration(r):
    # RIFF AVI: hdrl/avih holds microseconds per frame + total frames (Snack Bar clips are .avi)
    head = r.read(512)
    i = head.find(b'avih')
    if i < 0 or len(head) < i + 32: return None
    usec, _, _, _, frames = struct.unpack('<IIIII', head[i + 8:i + 28])
    return usec * frames / 1e6 if usec and frames else None

def _ebml_vint(r, keep_marker):
    first = r.read(1)
    if not first: return None, 0
    b = first[0]
    length = 1
    mask = 0x80
    while length <= 8 and not (b & mask):
        mask >>= 1
        length += 1
    if length > 8: return None, 0
    value = b if keep_marker else b & (mask - 1)
    for c in r.read(length - 1):
        value = (value << 8) | c
    if not keep_marker and value == (1 << (7 * length)) - 1:
        value = -1  # unknown size
    return value, length

def _mkv_duration(r, end):
    scale, dur = 1000000, None
    pos, stop = 0, end
    for _ in range(4096):
        if pos >= stop: break
        r.seek(pos)
        eid, l1 = _ebml_vint(r, True)
        size, l2 = _ebml_vint(r, False)
        if eid is None or size is None: break
        body = pos + l1 + l2
        if eid in (0x18538067, 0x1549A966):  # Segment, Info: descend
            if eid == 0x1549A966 and size > 0:
                stop = body + size
            pos = body
            continue
        if size < 0: break
        if eid == 0x2AD7B1:  # TimecodeScale
            scale = int.from_bytes(r.read(size), 'big')
        elif eid == 0x4489:  # Duration (float)
            raw = r.read(size)
            dur = struct.unpack('>f' if size == 4 else '>d', raw)[0]
        elif eid == 0x1F43B675:  # Cluster: Info was before it
            break
        pos = body + size
    return dur * scale / 1e9 if dur else None

def media_duration(path):
    if not path or path.startswith('plugin://'): return None
    ext = os.path.splitext(path.split('?')[0])[1].lower()
    try:
        size = file_size(path)
        if size <= 0: return None
        r = _Reader(path)
        try:
            if ext in ('.mp4', '.m4v', '.mov'):
                secs = _mp4_duration(r, size)
            elif ext in ('.mkv', '.webm'):
                secs = _mkv_duration(r, size)
            elif ext == '.avi':
                secs = _avi_duration(r)
            else:
                secs = None
        finally:
            r.close()
        return int(round(secs)) if secs else None
    except Exception as e:
        log('duration failed %s: %s' % (path, e))
        return None

def durations_timeboxed(urls, budget=8.0):
    """media_duration() for each url in a daemon thread: a VFS call that blocks (seen over nfs://,
    2026-10-27) can never hang the preview. Whatever is not read inside the budget shows as '?'."""
    out = {}
    def work():
        for u in urls:
            t = time.time()
            log('duration: %s' % u)
            out[u] = media_duration(u)
            log('duration: %s -> %s (%.2fs)' % (os.path.basename(u.rstrip('/\\')), out[u], time.time() - t))
    th = threading.Thread(target=work)
    th.daemon = True
    th.start()
    th.join(budget)
    if th.is_alive():
        log('duration: budget of %ss used up, %d of %d read' % (budget, len(out), len(urls)))
    return dict(out)

def fmt_time(secs):
    if not secs: return '?'
    h, rest = divmod(int(secs), 3600)
    m, s = divmod(rest, 60)
    return '%d:%02d:%02d' % (h, m, s) if h else '%d:%02d' % (m, s)

# --- MAIN LOGIC ---

class CinemaMode(object):
    def __init__(self, params):
        # 1. READ ARGUMENTS
        self.params = params
        self.mode = self.params.get('mode', 'playback')

        # 2. READ SETTINGS
        count_str = get_skin_string('TrailerCount')
        self.base_trailer_count = int(count_str) if count_str and count_str.isdigit() else 0
        self.trailer_count = self.base_trailer_count
        self.style_name = get_skin_string('CinemaStyle')
        self.style = STYLES.get(self.style_name, {})
        self.theme_mode = get_skin_string('CinemaTheme')
        self.locked_theme = None
        self.rules = self.style
        self.smart_on = not xbmc.getCondVisibility('Skin.HasSetting(CinemaDisableSmart)')
        self.extra_season = None
        self.history = load_history() if self.smart_on else []

        raw_path = get_skin_string('IntroPath')
        self.root = Root(raw_path) if raw_path else None
        self.intro_path = self.root.path if self.root else None

        self.trailer_source = get_skin_string('TrailerSource')
        if not self.trailer_source: self.trailer_source = '0'

        self.active_theme = None
        self.season = active_season()
        self.critical_msgs = []
        self.show_notifications = True if xbmc.getCondVisibility('Skin.HasSetting(CinemaNotifications)') else False

    def execute(self):
        if self.mode == 'setup':
            self.run_setup_wizard()
        elif self.mode == 'check':
            self.run_silent_check()
        elif self.mode == 'use_preshow_path':
            self.use_preshow_path()
        elif self.mode == 'pick_theme':
            self.pick_theme()
        elif self.mode == 'health':
            self.run_health()
        else:
            # Playback Mode
            self.dbid = self.params.get('dbid')
            self.dbtype = self.params.get('dbtype')

            # FALLBACK: If params are empty/missing, grab from Kodi UI
            if not self.dbid or self.dbid == "":
                self.dbid = xbmc.getInfoLabel('ListItem.DBID')
            if not self.dbtype or self.dbtype == "":
                self.dbtype = xbmc.getInfoLabel('ListItem.DBType') or 'movie'

            if self.dbid and self.dbtype == 'movie':
                if self.mode == 'preview':
                    self.run_preview()
                else:
                    self.run()
            else:
                log('Skipping: No DBID found or not a movie.')
                if self.dbid:
                    xbmc.executebuiltin('PlayMedia(videodb://movies/titles/%s)' % self.dbid)

    def notify(self, msg, is_error=False, force=False):
        if force or self.show_notifications:
            icon = xbmcgui.NOTIFICATION_ERROR if is_error else xbmcgui.NOTIFICATION_INFO
            xbmcgui.Dialog().notification(S(31295), msg, icon, 5000)
        else:
            log('SUPPRESSED NOTIFICATION: %s' % msg)

    # Critical problems (the show is visibly broken and the cause is not guessable) are ALWAYS shown,
    # whatever "Show error notifications" says - collected and shown once, combined, per play.
    def critical(self, msg):
        log('CRITICAL: %s' % msg)
        if msg not in self.critical_msgs:
            self.critical_msgs.append(msg)

    def show_critical(self):
        if self.critical_msgs:
            xbmcgui.Dialog().notification(S(31295), ' | '.join(self.critical_msgs),
                                          xbmcgui.NOTIFICATION_ERROR, 4000 + 3000 * len(self.critical_msgs))

    # =========================================================================
    # STATUS (silent) - Valid / Legacy (old folders to migrate) / Invalid (folders missing)
    # =========================================================================
    def missing_folders(self):
        return [f for f in REQUIRED_TREE if not exists(self.root.dir(f))]

    def legacy_folders(self):
        names = [old for old, new in LEGACY_MAP] + [LEGACY_RATINGS]
        return [n for n in dict.fromkeys(names) if exists(self.root.dir(n))]

    def publish_preshow_state(self):
        ps_path = preshow_content_path()
        set_skin_string('CinemaPreShowPath', ps_path or '')
        match = 'true' if same_path(ps_path, get_skin_string('IntroPath')) else ''
        set_skin_string('CinemaPathMatch', match)

    def run_silent_check(self):
        self.publish_preshow_state()
        set_skin_string('CinemaSeasonNow', season_for_date(datetime.date.today()) or '')
        if not self.root:
            set_skin_string('CinemaAssetsStatus', 'Invalid')
            return
        if self.legacy_folders():
            status = 'Legacy'
        elif self.missing_folders():
            status = 'Invalid'
        else:
            status = 'Valid'
        set_skin_string('CinemaAssetsStatus', status)
        log('Silent Check Complete. Status: %s' % status)

    def use_preshow_path(self):
        ps_path = preshow_content_path()
        if not ps_path:
            xbmcgui.Dialog().ok(S(31295), T(32478))
            return
        set_skin_string('IntroPath', ps_path)
        self.root = Root(ps_path)
        self.intro_path = self.root.path
        self.run_silent_check()

    # =========================================================================
    # CHECK / REPAIR: create the PreShow tree, then migrate old Madnox folders
    # =========================================================================
    def run_setup_wizard(self):
        dialog = xbmcgui.Dialog()
        if not self.root:
            dialog.ok(S(31295), T(32485))
            set_skin_string('CinemaAssetsStatus', 'Invalid')
            return

        missing = self.missing_folders()
        legacy = self.legacy_folders()

        if not missing and not legacy:
            self.run_silent_check()
            dialog.ok(S(31295), T(32486))
            return

        if missing:
            msg = '%s\n%s\n%s' % (T(32487, len(missing)), self.intro_path, T(32488))
            if dialog.yesno(S(31295), msg):
                errors = 0
                for folder in missing:
                    path = self.root.dir(folder)
                    if not make_dirs(path):
                        errors += 1
                        log('Failed to verify folder creation: %s' % path)
                if errors:
                    # Stop here: never start moving content into a half-built layout
                    dialog.ok(S(31295), T(32489, len(missing) - errors, errors))
                    self.run_silent_check()
                    return

        if legacy:
            self.migrate_legacy(legacy)

        self.run_silent_check()

    def plan_migration(self, legacy):
        """List of (src_file, dest_file) for every video in the old folders. Pure read, no writes."""
        plan = []
        for old, new in LEGACY_MAP:
            if old in legacy:
                self._plan_tree(self.root.dir(old), new, plan)
        if LEGACY_RATINGS in legacy:
            self._plan_ratings(plan)
        return plan

    def _plan_tree(self, src_dir, dest_rel, plan):
        dirs, files = list_dir(src_dir)
        for f in files:
            if f.lower().endswith(VIDEO_EXT):
                plan.append((src_dir + f, self.root.join(dest_rel, f)))
        for d in dirs:
            self._plan_tree(src_dir + d + self.root.sep, dest_rel + '/' + d, plan)

    def _plan_ratings(self, plan):
        # PreShow matches a rating bumper by FILE NAME (Ratings Bumpers/MPAA[/<style>]/PG-13.mp4)
        base = self.root.dir(LEGACY_RATINGS)
        dirs, files = list_dir(base)
        for rating in dirs:
            r_dir = base + rating + self.root.sep
            for f in video_files(r_dir):
                stem, ext = os.path.splitext(f)
                if stem.upper() == rating.upper():
                    dest = self.root.join(RATINGS_DIR, 'MPAA', rating + ext)
                else:
                    # "Theme - PG-13.mp4" -> style "Theme"; anything else keeps its name as the style
                    style = stem.rsplit(' - ', 1)[0] if ' - ' in stem else stem
                    dest = self.root.join(RATINGS_DIR, 'MPAA', style, rating + ext)
                plan.append((r_dir + f, dest))

    def _count_videos(self, path):
        dirs, files = list_dir(path)
        return (len([f for f in files if f.lower().endswith(VIDEO_EXT)]) +
                sum(self._count_videos(path + d + self.root.sep) for d in dirs))

    def migrate_legacy(self, legacy):
        dialog = xbmcgui.Dialog()
        plan = self.plan_migration(legacy)
        # Safety: an independent recount must match the plan, and there must be something to copy.
        # (A failed folder listing reads as "0 files" - archiving after that would hide the media.)
        expected = sum(self._count_videos(self.root.dir(n)) for n in legacy)
        if not plan or expected != len(plan):
            log('Migration refused: planned %s files, recount %s' % (len(plan), expected))
            dialog.ok(S(31295), T(32490))
            return
        archive_name = ARCHIVE_PREFIX + time.strftime('%Y-%m-%d')
        msg = '%s\n%s' % (T(32491, ', '.join(legacy)), T(32492, len(plan), archive_name))
        if not dialog.yesno('%s - %s' % (S(31295), T(32493)), msg):
            return

        copied, present, conflicts, failed = 0, 0, [], []
        progress = xbmcgui.DialogProgress()
        progress.create(S(31295), T(32494))
        for i, (src, dest) in enumerate(plan):
            if progress.iscanceled():
                failed.append('(cancelled)')
                break
            progress.update(int(i * 100 / max(len(plan), 1)), os.path.basename(src))
            src_size = file_size(src)
            if exists(dest):
                if file_size(dest) == src_size:
                    present += 1
                else:
                    conflicts.append(dest)
                    log('Migration conflict, left both untouched: %s -> %s' % (src, dest))
                continue
            dest_dir = dest[:dest.rfind(self.root.sep) + 1]
            if not exists(dest_dir):
                make_dirs(dest_dir)
            ok = copy_file(src, dest)
            if ok and file_size(dest) == src_size and src_size >= 0:
                copied += 1
                log('Copied %s -> %s' % (src, dest))
            else:
                failed.append(src)
                log('Copy FAILED or size mismatch: %s -> %s' % (src, dest))
        progress.close()

        report = '\n'.join((T(32495, copied), T(32496, present), T(32497, len(conflicts)), T(32498, len(failed))))
        if failed or conflicts or copied + present != len(plan):
            # Never archive the originals unless every file is safely in place
            dialog.ok(S(31295), report + '\n' + T(32499))
            return

        archive = self.root.dir(archive_name)
        if not make_dirs(archive):
            dialog.ok(S(31295), report + '\n' + T(32499))
            return
        moved, not_moved = [], []
        for name in legacy:
            src_dir = self.root.join(name)
            dest_dir = self.root.join(archive_name, name)
            if exists(dest_dir + self.root.sep) or not rename_path(src_dir, dest_dir):
                not_moved.append(name)
                log('Archive move failed (left in place): %s' % src_dir)
            else:
                moved.append(name)
        report += '\n' + T(32500, ', '.join(moved) or '-')
        if not_moved:
            report += '\n' + T(32501, ', '.join(not_moved))
        dialog.ok(S(31295), report)

    # =========================================================================
    # PLAYBACK LOGIC
    # =========================================================================
    # --- LINE-UP: build once, then play it or preview it (item 8F). Preview and playback share
    # build_lineup(), so "Play this line-up" plays exactly what the list showed. ---

    def build_lineup(self):
        """[{'stage', 'url', 'listitem'?, 'title'?}] in play order; the movie is {'stage': 'movie'}.
        CinemaLastTheme is only stored when the line-up is played, so a Re-roll leaves no trace."""
        lineup = []
        self.critical_msgs = []
        self.active_theme = None
        self.locked_theme = None
        raw_path = get_skin_string('IntroPath')
        self.root = Root(raw_path) if raw_path else None
        self.intro_path = self.root.path if self.root else None

        # --- PRE-FLIGHT CHECK ---
        if not self.intro_path:
            self.critical(T(32505))
        elif not exists(self.intro_path):
            # NAS asleep / share renamed: carry on with trailers + movie only
            self.critical(T(32506, self.intro_path))
            self.root, self.intro_path = None, None

        movie_details = self.movie_details = self.get_movie_details()
        self.trailer_count = self.style.get('trailers', self.base_trailer_count)
        if 'max_trailers' in self.style:
            self.trailer_count = min(self.trailer_count, self.style['max_trailers'])
        log('Style: %s' % (self.style_name or 'My settings'))
        self.rules, self.extra_season = self.smart_rules(movie_details)
        log('Season: %s' % (self.season or 'none'))

        def add(stage, url):
            if url: lineup.append({'stage': stage, 'url': url})
            return bool(url)

        self.resolve_theme_lock()

        # --- SEQUENCE 1: FEATURE INTRO ---
        if self.intro_path and not self.disabled('FeatureIntro'):
            f_intro = self.select_feature_intro('feature_intro')
            if add('Feature Intro', f_intro):
                filename = os.path.splitext(os.path.basename(f_intro))[0]
                if ' - ' in filename:
                    self.active_theme = filename.rsplit(' - ', 1)[0]
                    log('Active Theme: "%s"' % self.active_theme)
        if self.locked_theme:
            # the set has no feature intro (or the intro is off): the other stages still follow the lock
            self.active_theme = self.locked_theme
        theater_on, commercial_count, short_mode = self.optional_stages()

        # --- SEQUENCE 0: THEATER INTRO (first of all; picked after the feature intro so it follows its theme) ---
        if self.intro_path and theater_on:
            clip = self.get_smart_asset('theater_intro', match_theme=True)
            if clip: lineup.insert(0, {'stage': 'Theater Intro', 'url': clip})

        # --- SEQUENCE 2: TRAILERS ---
        if self.trailer_count > 0:
            trailers = self.collect_trailers()
            if trailers:
                if self.intro_path and not self.disabled('TrailerIntro'):
                    add('Trailers Intro', self.get_smart_asset('trailers_intro', match_theme=True))
                for t in trailers:
                    lineup.append({'stage': 'Trailer', 'url': t['url'], 'listitem': t['listitem'], 'title': t['title']})
                if self.intro_path and not self.disabled('TrailerOutro'):
                    add('Trailers Outro', self.get_smart_asset('trailers_outro', match_theme=True))
            else:
                # intro/outro are skipped too, so there is no empty "coming attractions" bookend
                self.critical(T(32537, self.trailer_count))

        # --- SEQUENCE 2b: SNACK BAR (Retro Drive-in) ---
        if self.intro_path and self.rules.get('snack_bar'):
            for clip in self.pick_several('snack_bar', self.rules['snack_bar']):
                add('Snack Bar', clip)

        # --- SEQUENCE 2c: COMMERCIALS (8E) ---
        if self.intro_path and commercial_count > 0:
            for clip in self.pick_several('commercials', commercial_count):
                add('Commercial', clip)

        # --- SEQUENCE 3: FORMAT BUMPERS ---
        if self.intro_path:
            if not self.disabled('Audio'):
                add('Audio Format Bumper', self.get_audio_bumper(movie_details))
            if not self.disabled('Courtesy'):
                add('Courtesy Bumper', self.get_smart_asset('courtesy', match_theme=True))
            if not self.disabled('Ratings'):
                add('Rating Bumper', self.get_rating_bumper(movie_details))

        # --- SEQUENCE 3b: INTERMISSION (Retro Drive-in, before the feature) ---
        if self.intro_path and self.rules.get('intermission'):
            add('Intermission', self.get_smart_asset('intermission'))

        # --- SEQUENCE 3c: SHORT FILM (8E, before the countdown) ---
        if self.intro_path and short_mode in ('On', 'Under2h'):
            runtime = int((movie_details or {}).get('runtime') or 0)
            if short_mode == 'On' or (runtime and runtime < SHORT_FILM_MAX_RUNTIME):
                add('Short Film', self.get_smart_asset('short_film'))
            else:
                log('Short film skipped: movie runs %s' % fmt_time(runtime) if runtime else 'Short film skipped: no runtime')

        # --- SEQUENCE 4: COUNTDOWN ---
        if self.intro_path and not self.disabled('Countdown'):
            add('Countdown', self.get_smart_asset('countdown', match_theme=True))

        # --- SEQUENCE 4b: STUDIO LOGO (Brands/<studio>.mkv, matched on the movie's studio) ---
        if self.intro_path and not self.disabled('Studio'):
            add('Studio Logo', self.get_studio_logo(movie_details))

        # --- SEQUENCE 5: MAIN MOVIE ---
        lineup.append({'stage': 'movie', 'url': None})

        # --- SEQUENCE 6: FEATURE OUTRO ---
        if self.intro_path and not self.disabled('FeatureOutro'):
            add('Feature Outro', self.get_smart_asset('feature_outro', match_theme=True))

        if self.intro_path and not [e for e in lineup if e['stage'] not in ('movie', 'Trailer')]:
            self.notify(T(32538, self.intro_path), is_error=True)
        return lineup

    def run(self):
        self.play_lineup(self.build_lineup())

    def scan_themes(self):
        """{set name: stages it covers} from "<Theme> - <Stage>" file names, normal + every season folder."""
        found = {}
        if not self.root: return found
        roots = [VIDEO_DIR]
        dirs, files = list_dir(self.root.dir(SEASONAL_DIR))
        roots += [SEASONAL_DIR + '/' + d + '/' + VIDEO_DIR for d in dirs]
        for r in roots:
            for st in THEME_STAGES:
                path = self.root.dir(r, st)
                if not exists(path): continue
                for f in video_files(path):
                    name = os.path.splitext(f)[0]
                    if ' - ' in name:
                        found.setdefault(name.rsplit(' - ', 1)[0], set()).add(st)
        return found

    def complete_sets(self):
        return sorted(t for t, st in self.scan_themes().items()
                      if len(st) >= THEME_MIN_STAGES and 'Feature Intro' in st)

    def pick_theme(self):
        busy = xbmcgui.DialogProgress()
        busy.create(S(31295), T(32502))
        try:
            found = self.scan_themes()
        finally:
            busy.close()
        sets = sorted((t for t, st in found.items() if len(st) >= THEME_MIN_STAGES), key=lambda t: short_theme(t).lower())
        loc = lambda n: xbmc.getInfoLabel('$LOCALIZE[%d]' % n)
        items = [xbmcgui.ListItem(loc(31892), loc(31894), offscreen=True),
                 xbmcgui.ListItem(loc(31893), loc(31895), offscreen=True)]
        for t in sets:
            missing = [st for st in THEME_STAGES if st not in found[t]]
            if not missing:
                detail = T(32503, len(THEME_STAGES))
            else:
                detail = T(32504, len(found[t]), len(THEME_STAGES), ', '.join(stage_name(m) for m in missing))
            items.append(xbmcgui.ListItem(short_theme(t), detail, offscreen=True))
        current = 0 if not self.theme_mode else 1 if self.theme_mode == 'Rotate' else \
            (sets.index(self.theme_mode) + 2 if self.theme_mode in sets else 0)
        choice = xbmcgui.Dialog().select(loc(31891), items, preselect=current, useDetails=True)
        if choice < 0: return
        if choice == 0:
            xbmc.executebuiltin('Skin.Reset(CinemaTheme)')
            xbmc.executebuiltin('Skin.Reset(CinemaThemeLabel)')
        elif choice == 1:
            set_skin_string('CinemaTheme', 'Rotate')
            xbmc.executebuiltin('Skin.Reset(CinemaThemeLabel)')
        else:
            set_skin_name('CinemaTheme', sets[choice - 2])
            set_skin_name('CinemaThemeLabel', short_theme(sets[choice - 2]))

    def smart_rules(self, details):
        """The style's rules plus what the movie suggests, for keys the style leaves alone."""
        rules = copy.deepcopy(self.style)
        if not self.smart_on or not details: return rules, None
        rules.setdefault('keywords', {})
        genres = [g.lower() for g in details.get('genre') or []]
        try: year = int(details.get('year') or 0)
        except ValueError: year = 0
        video = (details.get('streamdetails') or {}).get('video') or [{}]
        uhd = (video[0].get('width') or 0) >= 3200 or bool(video[0].get('hdrtype'))
        extra = None
        mpaa = []
        if 'horror' in genres:
            mpaa.append('horror')
            if get_skin_string('CinemaSeason') != 'Off' and self.season != 'Halloween':
                extra = 'Halloween'
            log('Smart: horror -> Halloween bumpers, Horror MPAA')
        if year and year < 1980:
            mpaa += ['vintage', 'retro']
            rules['keywords'].setdefault('countdown', ['film'])
            log('Smart: %s film -> vintage MPAA, film countdown' % year)
        if mpaa:
            rules.setdefault('mpaa', mpaa)  # tried in order: Horror has only R, so a PG-13 horror goes vintage
        if uhd:
            rules.setdefault('audio_words', ['4k', 'uhd'])
            log('Smart: 4K/HDR -> 4K/UHD audio bumpers first')
        return rules, extra

    def season_rels(self, rel):
        """Season copies of a folder: a smart-pick season (horror -> Halloween) first, then the active season."""
        out = []
        for season in (self.extra_season, self.season):  # horror -> Halloween beats the date's season
            if season and season not in [o.split('/')[1] for o in out]:
                out.append(SEASONAL_DIR + '/' + season + '/' + rel)
        return out

    def choose(self, paths):
        """random.choice that skips recently played files while others are left (smart picks only)."""
        if self.smart_on and len(paths) > 1:
            fresh = [x for x in paths if os.path.basename(x.rstrip('/\\')) not in self.history]
            if fresh: return random.choice(fresh)
        return random.choice(paths)

    def disabled(self, feature):
        if feature in self.style.get('off', []): return True
        if feature in self.style.get('on', []): return False
        return is_disabled(feature)

    # =========================================================================
    # LIBRARY HEALTH (item 8G, 2026-10-27): read-only scan of the content folder -> a list with the
    # warnings on top; Skin.String(CinemaHealthWarnings) = warning count for the badge on the Cinema page.
    # =========================================================================
    HEALTH_STAGES = [  # (label, STAGE_FOLDERS key, on/off test)
        ('Theater intro', 'theater_intro', lambda self: self.optional_stages()[0]),
        ('Feature intro', 'feature_intro', lambda self: not self.disabled('FeatureIntro')),
        ('Trailers intro', 'trailers_intro', lambda self: not self.disabled('TrailerIntro')),
        ('Trailers outro', 'trailers_outro', lambda self: not self.disabled('TrailerOutro')),
        ('Snack bar', 'snack_bar', lambda self: bool(self.rules.get('snack_bar'))),
        ('Commercials', 'commercials', lambda self: self.optional_stages()[1] > 0),
        ('Courtesy', 'courtesy', lambda self: not self.disabled('Courtesy')),
        ('Intermission', 'intermission', lambda self: bool(self.rules.get('intermission'))),
        ('Short film', 'short_film', lambda self: self.optional_stages()[2] in ('On', 'Under2h')),
        ('Countdown', 'countdown', lambda self: not self.disabled('Countdown')),
        ('Feature outro', 'feature_outro', lambda self: not self.disabled('FeatureOutro')),
    ]
    # what a warning row offers to switch off (stage key -> builtin)
    HEALTH_FIX = {
        'theater_intro': 'Skin.Reset(CinemaTheaterIntro)',
        'commercials': 'Skin.Reset(CinemaCommercials)',
        'short_film': 'Skin.Reset(CinemaShortFilm)',
        'feature_intro': 'Skin.SetBool(CinemaDisableFeatureIntro)',
        'trailers_intro': 'Skin.SetBool(CinemaDisableTrailerIntro)',
        'trailers_outro': 'Skin.SetBool(CinemaDisableTrailerOutro)',
        'courtesy': 'Skin.SetBool(CinemaDisableCourtesy)',
        'countdown': 'Skin.SetBool(CinemaDisableCountdown)',
        'feature_outro': 'Skin.SetBool(CinemaDisableFeatureOutro)',
    }

    def count_clips(self, rel):
        path = self.root.dir(rel)
        return len(video_files(path)) if exists(path) else None

    def health_scan(self, busy):
        """(warnings [(text, fix builtin or None)], info rows [(label, detail)])."""
        warns, rows = [], []
        start = time.time()
        if not self.root:
            return [(T(32505), None)], rows
        if not exists(self.intro_path):
            return [(T(32506, self.intro_path), None)], rows
        total = 0
        steps = len(self.HEALTH_STAGES) + 4
        # --- stages ---
        for i, (label, key, is_on) in enumerate(self.HEALTH_STAGES):
            label = stage_name(label)
            busy.update(int(i * 100 / steps), label)
            if busy.iscanceled(): break
            n = 0
            for rel in STAGE_FOLDERS[key]:
                top = self.root.dir(rel)
                if not exists(top): continue
                tops = with_subfolders(top, self.root.sep, SUBFOLDER_STAGES[key]) if key in SUBFOLDER_STAGES else [top]
                n += sum(len(video_files(d)) for d in tops)
            extra = ''
            if self.season:
                sc = self.count_clips(SEASONAL_DIR + '/' + self.season + '/' + STAGE_FOLDERS[key][0])
                if sc: extra = ' (+%d %s)' % (sc, self.season)
            total += n
            on = is_on(self)
            rows.append((label, '%s%s%s' % (T(32507, n), extra, '' if on else ' - ' + T(32508))))
            if on and n == 0 and not extra:
                warns.append((T(32509, label, STAGE_FOLDERS[key][0]), self.HEALTH_FIX.get(key)))
            elif on and key in ('short_film', 'commercials') and 0 < n <= 2:
                warns.append((T(32510, label, n), None))
        # brand-new / empty library: one warning instead of one per stage, rating, logo...
        empty_library = total == 0 and not any('(+' in r[1] for r in rows)
        # --- season ---
        busy.update(int((steps - 4) * 100 / steps), T(32511))
        if self.season:
            sdir = self.root.dir(SEASONAL_DIR, self.season)
            n = sum(len(video_files(sdir + d + self.root.sep)) for d in list_dir(sdir)[0]) if exists(sdir) else 0
            deep = 0
            vdir = self.root.dir(SEASONAL_DIR, self.season, VIDEO_DIR)
            if exists(vdir):
                deep = sum(len(video_files(vdir + d + self.root.sep)) for d in list_dir(vdir)[0])
            rows.append((T(32511), '%s: %s' % (self.season, T(32507, n + deep))))
            if n + deep == 0:
                warns.append((T(32512, self.season), None))
        # --- ratings ---
        busy.update(int((steps - 3) * 100 / steps), T(32513))
        mdir = self.root.dir(RATINGS_DIR, 'MPAA')
        have = {r: 0 for r in MPAA_RATINGS}
        sets = []
        if exists(mdir):
            dirs, files = list_dir(mdir)
            for f in files:
                code = os.path.splitext(f)[0].upper()
                if f.lower().endswith(VIDEO_EXT) and code in have: have[code] += 1
            for d in dirs:
                vf = video_files(mdir + d + self.root.sep)
                sets.append('%s %d' % (d, len(vf)))
                for f in vf:
                    code = os.path.splitext(f)[0].upper()
                    if code in have: have[code] += 1
        rows.append(('MPAA', ' / '.join('%s %d' % (r, have[r]) for r in MPAA_RATINGS)))
        if sets: rows.append(('MPAA: ' + T(32517), ', '.join(sets)))
        if not self.disabled('Ratings'):
            used = set()
            res = json_call('VideoLibrary.GetMovies', {'properties': ['mpaa']}).get('result', {})
            for m in res.get('movies', []):
                code = mpaa_code(m.get('mpaa', ''))
                if code: used.add(code)
            for r in MPAA_RATINGS:
                if r in used and not have[r]:
                    warns.append((T(32514, r), None))
        # --- audio + brands ---
        busy.update(int((steps - 2) * 100 / steps), S(292))
        adir = self.root.dir(AUDIO_DIR)
        if exists(adir):
            rows.append((S(292), ', '.join('%s %d' % (d, len(video_files(adir + d + self.root.sep)))
                                            for d in sorted(list_dir(adir)[0]))))
        b = self.count_clips(BRANDS_DIR)
        rows.append((S(31872), T(32515, b or 0)))
        if not self.disabled('Studio') and not b:
            warns.append((T(32516), 'Skin.SetBool(CinemaDisableStudio)'))
        # --- bumper sets ---
        busy.update(int((steps - 1) * 100 / steps), T(32517))
        found = self.scan_themes()
        complete = [t for t, st in found.items() if len(st) >= THEME_MIN_STAGES and 'Feature Intro' in st]
        rows.append((T(32517), T(32518, len(complete), len(found) - len(complete))))
        if self.theme_mode and self.theme_mode != 'Rotate' and self.theme_mode not in found:
            warns.append((T(32519, short_theme(self.theme_mode)),
                          'Skin.Reset(CinemaTheme)'))
        # --- trailers ---
        src = {'0': 'TMDb Helper', '1': T(32551), '2': S(20334)}.get(self.trailer_source, self.trailer_source)
        rows.append((S(20410), '%s, %s' % (src, T(32520, self.trailer_count))))
        rows.insert(0, (T(32521), T(32522, total, '%.1f' % (time.time() - start))))
        if empty_library:
            warns = [(T(32523), None)]
        return warns, rows

    def run_health(self):
        dialog = xbmcgui.Dialog()
        while True:
            busy = xbmcgui.DialogProgress()
            busy.create(S(31295), T(32524))
            try:
                warns, rows = self.health_scan(busy)
            finally:
                busy.close()
            set_skin_string('CinemaHealthWarnings', str(len(warns)) if warns else '0')
            items = []
            for text, fix in warns:
                items.append(xbmcgui.ListItem('[COLOR FFFF5050]%s[/COLOR]' % text,
                                              T(32525) if fix else '', offscreen=True))
            for label, detail in rows:
                items.append(xbmcgui.ListItem(label, detail, offscreen=True))
            heading = '%s - %s' % (S(31192), T(32526, len(warns)) if warns else S(31207))
            choice = dialog.select(heading, items, useDetails=True)
            if choice < 0 or choice >= len(warns) or not warns[choice][1]:
                return
            if dialog.yesno(S(31295), '%s[CR]%s' % (warns[choice][0], T(32527))):
                xbmc.executebuiltin(warns[choice][1])
                if xbmc.Monitor().waitForAbort(0.3):
                    return
                self.__init__(self.params)  # settings changed: re-read them, scan again
            else:
                return

    def optional_stages(self):
        """(theater intro on, commercials count, short film mode) - the style first, then the user's setting."""
        theater = self.rules.get('theater_intro', xbmc.getCondVisibility('Skin.HasSetting(CinemaTheaterIntro)'))
        try: commercials = int(self.rules.get('commercials', get_skin_string('CinemaCommercials') or 0))
        except ValueError: commercials = 0
        short = self.rules.get('short_film', get_skin_string('CinemaShortFilm') or '')
        return theater, commercials, short

    def pick_several(self, stage, count):
        files = []
        for path in self.stage_dirs(stage):
            files += [path + f for f in video_files(path)]
        random.shuffle(files)
        if self.smart_on:
            files.sort(key=lambda x: os.path.basename(x) in self.history)  # fresh first, still shuffled
        return files[:count]

    def play_lineup(self, lineup):
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        after_movie = False
        for index, entry in enumerate(lineup):
            if after_movie:
                # The movie goes in through JSON-RPC, which Kodi runs on another thread: a direct playlist.add
                # after it can land FIRST (outro played before the movie, 2026-10-27). Same channel = same order.
                result = json_call('Playlist.Add', params={'item': {'file': play_path(entry['url'])}, 'playlistid': 1})
                log('Queued (after movie): %s | %s | %s' % (entry['stage'], os.path.basename(entry['url']), result.get('result')))
            elif entry['stage'] == 'movie':
                result = json_call('Playlist.Add',
                        params={'item': {'movieid': int(self.dbid)}, 'playlistid': 1}
                ) if self.dbid else {}
                if result.get('result') == 'OK':
                    log('Queued Movie. Index: %s' % index)
                    after_movie = True
                else:
                    log('Error: Failed to queue main movie: %s' % result)
                    self.critical(T(32539))
                    playlist.clear()
                    self.show_critical()
                    return
            elif entry.get('listitem'):
                entry['listitem'].setPath(entry['url'])
                playlist.add(url=entry['url'], listitem=entry['listitem'], index=index)
                log('Queued Trailer: %s' % entry['title'])
            else:
                self.add_to_playlist(playlist, entry['url'], entry['stage'], index)

        if self.active_theme:
            set_skin_name('CinemaLastTheme', self.active_theme)
        if self.smart_on:
            played = [os.path.basename(e['url']) for e in lineup if e['url'] and e['stage'] not in ('movie', 'Trailer')]
            save_history([h for h in self.history if h not in played] + played)
        log('Starting Playback. Total items: %s' % len(lineup))
        xbmc.executebuiltin('Dialog.Close(all,true)')
        upnext_hold()
        xbmc.Player().play(playlist)
        self.show_critical()
        upnext_watch()

    def run_preview(self):
        """Line-up preview / dry run: the sequence as a list (stage, file, length, total run time) with
        Play this line-up / Re-roll at the top. Problems are listed too, so it doubles as a debugger."""
        dialog = xbmcgui.Dialog()
        while True:
            busy = xbmcgui.DialogProgress()
            busy.create(S(31295), T(32528))
            try:
                lineup = self.build_lineup()
                busy.update(50, T(32529))
                lengths = durations_timeboxed([e['url'] for e in lineup if e['url'] and not e['url'].startswith('plugin://')])
                rows, total, unknown = [], 0, 0
                for entry in lineup:
                    if entry['stage'] == 'movie':
                        stage = T(32550)
                        name = self.movie_details.get('title', 'Movie')
                        secs = int(self.movie_details.get('runtime') or 0) or None
                    else:
                        url = entry['url']
                        stage = stage_name(entry['stage'])
                        name = entry.get('title') or os.path.splitext(os.path.basename(url.rstrip('/\\')))[0]
                        secs = lengths.get(url)
                    if secs: total += secs
                    else: unknown += 1
                    rows.append((stage, name, secs))
            finally:
                busy.close()

            # total lives under Play: a long title + total in the heading ran into the dialog logo
            run_time = T(32530, fmt_time(total)) + ('  (+%s)' % T(32531, unknown) if unknown else '')
            heading = T(32532, self.movie_details.get('title', ''))
            if self.style_name:
                heading += '  -  %s' % STYLE_LABELS.get(self.style_name, self.style_name)
            items = [xbmcgui.ListItem('[B]%s[/B]' % T(32533), run_time, offscreen=True),
                     xbmcgui.ListItem('[B]%s[/B]' % T(32534), T(32535), offscreen=True)]
            for msg in self.critical_msgs:
                items.append(xbmcgui.ListItem('[COLOR FFFF6060]%s[/COLOR]' % T(32536), msg, offscreen=True))
            for n, (stage, name, secs) in enumerate(rows, 1):
                items.append(xbmcgui.ListItem('%d. %s  -  %s' % (n, stage, fmt_time(secs)), name, offscreen=True))

            choice = dialog.select(heading, items, useDetails=True)
            if choice == 0:
                self.play_lineup(lineup)
                return
            if choice != 1:
                return

    def add_to_playlist(self, playlist, url, title, index):
        li = xbmcgui.ListItem(title, offscreen=True)
        li.getVideoInfoTag().setTitle(title)
        url = play_path(url)
        li.setPath(url)
        playlist.add(url=url, listitem=li, index=index)
        log('Queued: %s | File: %s' % (title, os.path.basename(url)))

    # --- SMART ASSET LOGIC ---

    def stage_dirs(self, stage):
        """Existing folders for a stage: the active season's copy first, then the PreShow layout,
        then old Madnox names. An empty season folder just falls through to the normal one."""
        rels = list(STAGE_FOLDERS[stage])
        rels = self.season_rels(rels[0]) + rels
        dirs = [self.root.dir(f) for f in rels if exists(self.root.dir(f))]
        if stage in SUBFOLDER_STAGES:
            dirs = [d for top in dirs for d in with_subfolders(top, self.root.sep, SUBFOLDER_STAGES[stage])]
        return dirs

    def resolve_theme_lock(self):
        """Rotate / fixed bumper theme: decided once per line-up, whether or not the Feature intro stage is on."""
        if not self.root: return
        if self.theme_mode == 'Rotate':
            sets = self.complete_sets()
            if sets:
                last = get_skin_string('CinemaLastTheme')
                self.locked_theme = sets[(sets.index(last) + 1) % len(sets)] if last in sets else sets[0]
                log('Theme rotate -> "%s"' % self.locked_theme)
        elif self.theme_mode:
            self.locked_theme = self.theme_mode
            log('Theme locked -> "%s"' % self.locked_theme)

    def select_feature_intro(self, stage):
        if not self.root: return None
        if self.locked_theme:
            for target_path in self.stage_dirs(stage):
                hits = [f for f in video_files(target_path) if f.lower().startswith(self.locked_theme.lower() + ' - ')]
                if hits:
                    return self.choose([target_path + f for f in hits])
            log('Theme "%s" has no feature intro, random intro' % self.locked_theme)
        for target_path in self.stage_dirs(stage):
            valid_files = video_files(target_path)
            if not valid_files: continue

            last_theme = get_skin_string('CinemaLastTheme')
            if last_theme and len(valid_files) > 1:
                candidates = [f for f in valid_files if last_theme not in f]
                if candidates:
                    log('Avoiding Repeat of "%s"' % last_theme)
                    return self.choose([target_path + f for f in candidates])

            return self.choose([target_path + f for f in valid_files])
        if not self.stage_dirs(stage):
            self.notify(T(32540, STAGE_FOLDERS[stage][0]), is_error=True)
        else:
            self.notify(T(32541, STAGE_FOLDERS[stage][0]), is_error=True)
        return None

    def get_smart_asset(self, stage, match_theme=False):
        if not self.root: return None
        dirs = self.stage_dirs(stage)
        if not dirs:
            self.notify(T(32540, STAGE_FOLDERS[stage][0]), is_error=True)
            return None
        words = self.rules.get('keywords', {}).get(stage)
        if words:
            for path in dirs:
                hits = [f for f in video_files(path) if any(w in f.lower() for w in words)]
                if hits:
                    log('Pick: %s -> %s' % (stage, ', '.join(words)))
                    return self.choose([path + f for f in hits])
            log('Pick: no %s match for %s, random pick' % (stage, ', '.join(words)))
        if match_theme and self.locked_theme:
            for path in dirs:
                hits = [f for f in video_files(path) if self.locked_theme.lower() in f.lower()]
                if hits:
                    return self.choose([path + f for f in hits])
        for path in dirs:
            file = self._pick_video(path, match_theme)
            if file: return file
        self.notify(T(32541, STAGE_FOLDERS[stage][0]), is_error=True)
        return None

    def _pick_video(self, path, match_theme=False):
        valid_files = video_files(path)
        if not valid_files: return None

        if match_theme and self.active_theme:
            matched_files = [f for f in valid_files if self.active_theme.lower() in f.lower()]
            if matched_files:
                log('Matched Theme "%s" in %s' % (self.active_theme, path))
                return self.choose([path + f for f in matched_files])
            log('Theme "%s" not found in %s. Falling back to random.' % (self.active_theme, path))

        return self.choose([path + f for f in valid_files])

    def _audio_asset(self, name):
        rels = [AUDIO_DIR + '/' + name, 'Audio/' + name]
        rels = self.season_rels(rels[0]) + rels
        words = self.rules.get('audio_words')
        for rel in rels:
            path = self.root.dir(rel)
            if exists(path):
                if words:
                    hits = [path + f for f in video_files(path) if any(w in f.lower() for w in words)]
                    if hits: return self.choose(hits)
                file = self._pick_video(path, match_theme=True)
                if file: return file
        return None

    def get_audio_bumper(self, details):
        if not details or 'streamdetails' not in details: return None
        try:
            audio_streams = details['streamdetails'].get('audio', [])
            if not audio_streams:
                self.notify(T(32542), is_error=True)
                return None

            stream = audio_streams[0]
            codec = stream.get('codec', '').lower()
            try: channels = int(stream.get('channels', 2))
            except: channels = 2

            folder_name = 'Stereo'

            if 'truehd' in codec: folder_name = 'Dolby TrueHD'
            elif 'atmos' in codec: folder_name = 'Dolby Atmos'
            elif 'dtshd_ma' in codec or 'dts-hd' in codec: folder_name = 'DTS-HD Master Audio'
            elif 'dts' in codec and 'ma' in codec: folder_name = 'DTS-HD Master Audio'
            elif 'dts' in codec and 'x' in codec: folder_name = 'DTS-X'
            elif 'auro' in codec: folder_name = 'Auro-3D'
            elif 'dts' in codec: folder_name = 'DTS'
            elif 'eac3' in codec: folder_name = 'Dolby Digital Plus'
            elif 'ac3' in codec:
                folder_name = 'Dolby Digital' if channels > 2 else 'Dolby Stereo'
            elif channels > 2:
                folder_name = 'Dolby Digital'
            else:
                folder_name = 'Stereo'

            fallbacks = {
                'Dolby TrueHD': ['Dolby Digital'],
                'Dolby Atmos': ['Dolby TrueHD', 'Dolby Digital'],
                'DTS-HD Master Audio': ['DTS'],
                'DTS-X': ['DTS-HD Master Audio', 'DTS'],
                'Dolby Digital Plus': ['Dolby Digital'],
                'Dolby Stereo': ['Stereo', 'Other'],
                'Stereo': ['Other'],
            }
            tried = [folder_name] + fallbacks.get(folder_name, [])
            tried = [f for f in self.rules.get('audio_first', []) if f not in tried] + tried
            for name in tried:
                asset = self._audio_asset(name)
                if asset: return asset
            self.notify(T(32543, '%s (%s)' % (codec or '?', ', '.join(tried))), is_error=True)
        except Exception as e:
            log('Audio bumper error: %s' % e)
        return None

    def get_rating_bumper(self, details):
        if not details: return None
        mpaa = details.get('mpaa', '')
        clean_rating = mpaa.replace('Rated ', '').replace('USA:', '').strip().upper()

        rating = None
        if re.search(r'\bNC-?17\b', clean_rating): rating = 'NC-17'
        elif re.search(r'\bPG-?13\b', clean_rating): rating = 'PG-13'
        elif re.search(r'\bPG\b', clean_rating): rating = 'PG'
        elif re.search(r'\bNR\b', clean_rating) or 'NOT RATED' in clean_rating: rating = 'NR'
        elif re.search(r'\bR\b', clean_rating): rating = 'R'
        elif re.search(r'\bG\b', clean_rating): rating = 'G'
        if not rating:
            self.notify(T(32544, mpaa or '-'), is_error=True)
            return None

        # PreShow layout: Ratings Bumpers/MPAA/PG-13.mp4 or Ratings Bumpers/MPAA/<style>/PG-13.mp4
        mpaa_dirs = [self.root.dir(r) for r in self.season_rels(RATINGS_DIR + '/MPAA')] + [self.root.dir(RATINGS_DIR, 'MPAA')]
        for mpaa_dir in mpaa_dirs:
            candidates = self._rating_candidates(mpaa_dir, rating)
            if candidates: break
        prefer = self.rules.get('mpaa')
        if prefer:
            # a style's MPAA set beats the season's (seasonal Horror R would otherwise win for Retro/Kids)
            every = [c for d in mpaa_dirs for c in self._rating_candidates(d, rating)]
            for want in prefer:  # in order
                styled = [c for c in every if c[0] and c[0].lower() == want]
                if styled:
                    return random.choice(styled)[1]
        if candidates:
            if self.active_theme:
                themed = [c for c in candidates if c[0] and self.active_theme.lower() in c[0].lower()]
                if themed: return random.choice(themed)[1]
            return random.choice(candidates)[1]

        # Old Madnox layout: Ratings/PG-13/*.mp4
        legacy = self.root.dir(LEGACY_RATINGS, rating)
        if exists(legacy):
            file = self._pick_video(legacy, match_theme=True)
            if file: return file
        self.notify(T(32545, rating), is_error=True)
        return None

    def _rating_candidates(self, mpaa_dir, rating):
        candidates = []  # (style, path)
        if exists(mpaa_dir):
            dirs, files = list_dir(mpaa_dir)
            for f in files:
                if f.lower().endswith(VIDEO_EXT) and os.path.splitext(f)[0].upper() == rating:
                    candidates.append(('', mpaa_dir + f))
            for style in dirs:
                s_dir = mpaa_dir + style + self.root.sep
                for f in video_files(s_dir):
                    if os.path.splitext(f)[0].upper() == rating:
                        candidates.append((style, s_dir + f))
        return candidates

    def get_studio_logo(self, details):
        """Pick Brands/<logo> for the movie's studios (in library order). Names are compared as word
        runs: "Warner Bros. Pictures" -> Warner Bros.mkv, "Columbia Pictures" -> Columbia.mkv.
        Years / tags in file names are ignored: "20th Century Studios (2023)" -> 20th Century Studios."""
        if not details: return None
        studios = details.get('studio') or []
        brands_dir = self.root.dir(BRANDS_DIR)
        files = video_files(brands_dir) if exists(brands_dir) else []
        word = self.rules.get('studio_keyword')
        if word:
            hits = [f for f in files if word in f.lower()]
            if hits:
                pick = random.choice(hits)
                log('Style "%s": studio slot -> %s' % (self.style_name, pick))
                return brands_dir + pick
        if not studios:
            self.notify(T(32546), is_error=True)
            return None
        if not files:
            self.notify(T(32541 if exists(brands_dir) else 32540, BRANDS_DIR), is_error=True)
            return None

        candidates = [(brand_words(os.path.splitext(f)[0]), f) for f in files]
        for studio in studios:
            s = brand_words(studio)
            if not s: continue
            exact = [f for b, f in candidates if b == s]
            # logo name inside the studio name (longest wins), then studio name inside the logo name
            inside = sorted([(len(b), f) for b, f in candidates if b and contains_run(s, b)], reverse=True)
            around = [f for b, f in candidates if b and contains_run(b, s)]
            if exact:
                pick = random.choice(exact)
            elif inside:
                best = inside[0][0]
                pick = random.choice([f for n, f in inside if n == best])
            elif around:
                pick = random.choice(around)
            else:
                continue
            log('Studio "%s" -> %s' % (studio, pick))
            return brands_dir + pick
        log('No studio logo for: %s' % ', '.join(studios))
        self.notify(T(32547, ', '.join(studios)), is_error=True)
        return None

    def get_movie_details(self):
        if not self.dbid: return {}
        result = json_call('VideoLibrary.GetMovieDetails', {
            'movieid': int(self.dbid),
            'properties': ['title', 'runtime', 'mpaa', 'streamdetails', 'studio', 'genre', 'year']
        })
        if 'result' in result and 'moviedetails' in result['result']:
            return result['result']['moviedetails']
        return {}

    # --- TRAILER LOGIC ---
    # "Use what you have, otherwise go get something": local trailer files in the shared
    # Trailers folder first, then the chosen source; Library falls back to TMDb (in theaters).
    def collect_trailers(self):
        trailers = self.get_folder_trailers()
        sources = {'2': ['library', 'now_playing'], '1': ['upcoming'], '0': ['now_playing']}
        sources = list(sources.get(self.trailer_source, ['now_playing']))

        # Online trailers need TMDb Helper (the list) AND YouTube (the player). Checked only when an online source
        # is about to be used (Kodi otherwise skips unplayable playlist items silently, 2026-10-27), so a show filled
        # from the Trailers folder or the library never warns about the online add-ons.
        online = None
        for source in sources:
            remaining = self.trailer_count - len(trailers)
            if remaining <= 0: break
            if source != 'library':
                if online is None:
                    online = self.online_trailers_ok()
                if not online:
                    if 'library' not in sources:
                        sources.append('library')  # fill from library trailers that are local files
                    continue
            if source == 'library':
                log('Source: Local Library')
                found = [t for t in self.get_local_trailers(remaining * 3) if self.playable(t['url'])]
            elif source == 'upcoming':
                log('Source: TMDB Helper (Upcoming)')
                found = self.get_tmdb_trailers('info=upcoming&type=movie', remaining)
            else:
                log('Source: TMDB Helper (In Theaters)')
                found = self.get_tmdb_trailers('info=now_playing&type=movie', remaining)
            titles = set(t['title'] for t in trailers)
            trailers += [t for t in found if t['title'] not in titles]
        return trailers[:self.trailer_count]

    def playable(self, url):
        """A plugin:// trailer only plays when its add-on is installed AND enabled."""
        if url and url.startswith('plugin://'):
            addon_id = url[len('plugin://'):].split('/')[0].split('?')[0]
            return xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % addon_id)
        return bool(url)

    def online_trailers_ok(self):
        ok = True
        for addon_id, name in (('plugin.video.themoviedb.helper', 'TMDb Helper'), ('plugin.video.youtube', 'YouTube')):
            if not xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % addon_id):
                self.critical(T(32548 if xbmc.getCondVisibility('System.HasAddon(%s)' % addon_id) else 32549, name))
                ok = False
        return ok

    def get_folder_trailers(self):
        if not self.root: return []
        items = []
        for path in self.stage_dirs('trailers'):
            files = video_files(path)
            random.shuffle(files)
            for f in files[:self.trailer_count]:
                title = '%s (Trailer)' % os.path.splitext(f)[0]
                li = xbmcgui.ListItem(title, offscreen=True)
                li.getVideoInfoTag().setTitle(title)
                items.append({'url': play_path(path + f), 'listitem': li, 'title': title})
        if items: log('Source: Trailers folder (%s)' % len(items))
        return items

    def get_tmdb_trailers(self, query_params, limit):
        tmdb_url = 'plugin://plugin.video.themoviedb.helper/?%s' % query_params
        valid_items = []
        try:
            log('Fetching List: %s' % tmdb_url)
            data = json_call('Files.GetDirectory', {
                'directory': tmdb_url, 'media': 'video', 'properties': ['title', 'art', 'plot', 'year', 'rating', 'file', 'trailer']
            })
            if 'result' in data and 'files' in data['result']:
                files = data['result']['files']
                random.shuffle(files)
                count = 0
                for item in files:
                    if count >= limit: break
                    file_path = item.get('file', '')
                    tmdb_id_match = re.search(r'(?:tmdb_id|id)=(\d+)', file_path)
                    if tmdb_id_match and 'info=gemini' not in file_path:
                        tmdb_id = tmdb_id_match.group(1)
                        title = '%s (Trailer)' % item.get('title', 'Unknown')
                        trailer_url = self.resolve_online_trailer(tmdb_id)
                        if trailer_url:
                            li = xbmcgui.ListItem(title, offscreen=True)
                            tag = li.getVideoInfoTag()
                            tag.setTitle(title)
                            tag.setPlot(item.get('plot', ''))
                            li.setArt(item.get('art', {}))
                            valid_items.append({'url': trailer_url, 'listitem': li, 'title': title})
                            count += 1
        except Exception: pass
        return valid_items

    def resolve_online_trailer(self, tmdb_id):
        if not tmdb_id: return None
        try:
            details_url = 'plugin://plugin.video.themoviedb.helper/?info=details&type=movie&tmdb_id=%s' % tmdb_id
            data = json_call('Files.GetDirectory', {
                'directory': details_url, 'media': 'video', 'properties': ['trailer']
            })
            if 'result' in data and 'files' in data['result']:
                trailer = data['result']['files'][0].get('trailer', '')
                if 'plugin.video.youtube' in trailer: return trailer
        except Exception: pass
        return None

    def get_local_trailers(self, limit):
        unwatched = self._query_local_db(unwatched=True, limit=limit * 2)
        valid_items = self._process_local_candidates(unwatched, limit=limit)
        if len(valid_items) < limit:
            remaining = limit - len(valid_items)
            watched = self._query_local_db(unwatched=False, limit=remaining * 4)
            existing_ids = [x['dbid'] for x in valid_items]
            for item in self._process_local_candidates(watched, limit=remaining * 2):
                if len(valid_items) >= limit: break
                if item['dbid'] not in existing_ids: valid_items.append(item)
        return valid_items

    def _query_local_db(self, unwatched, limit):
        filters = [{'field': 'hastrailer', 'operator': 'true', 'value': []}]
        if unwatched: filters.append({'field': 'playcount', 'operator': 'lessthan', 'value': '1'})
        result = json_call('VideoLibrary.GetMovies', {
            'properties': ['title', 'plot', 'year', 'rating', 'art', 'trailer'],
            'filter': {'and': filters},
            'sort': {'method': 'random'},
            'limits': {'end': limit}
        })
        if 'result' in result and 'movies' in result['result']: return result['result']['movies']
        return []

    def _process_local_candidates(self, movies, limit):
        processed = []
        random.shuffle(movies)
        for item in movies:
            if len(processed) >= limit: break
            if str(item.get('movieid')) == str(self.dbid): continue
            title = '%s (Trailer)' % item.get('title', 'Unknown')
            trailer_url = item.get('trailer')
            if trailer_url:
                li = xbmcgui.ListItem(title, offscreen=True)
                tag = li.getVideoInfoTag()
                tag.setTitle(title)
                tag.setPlot(item.get('plot', ''))
                li.setArt(item.get('art', {}))
                processed.append({'url': trailer_url, 'listitem': li, 'title': title, 'dbid': item.get('movieid')})
        return processed

# Up Next 1.3.3+ pops up on ANY non-library video with a next item in the playlist (its "Enable on
# playlists" option): every bumper/trailer in the line-up, and its auto-close stopped playback
# (2026-11-09). Its only off switch is the Home property PseudoTVRunning=True, which it checks on
# every tick before showing anything. Raise it for the whole line-up, drop it when playback ends.
UPNEXT_HOLD = 'PseudoTVRunning'
UPNEXT_OWNER = 'MadnoxCinemaUpNextHold'


def upnext_hold():
    home = xbmcgui.Window(10000)
    if home.getProperty(UPNEXT_HOLD) != 'True':  # real PseudoTV owns it otherwise: leave it alone
        home.setProperty(UPNEXT_HOLD, 'True')
        home.setProperty(UPNEXT_OWNER, 'true')


def upnext_release():
    home = xbmcgui.Window(10000)
    if home.getProperty(UPNEXT_OWNER):
        home.clearProperty(UPNEXT_HOLD)
        home.clearProperty(UPNEXT_OWNER)


def upnext_watch():
    """Keep Up Next off until the line-up stops (gaps between items are short, so wait for a steady stop)."""
    monitor = xbmc.Monitor()
    player = xbmc.Player()
    started = False
    idle = 0
    waited = 0
    try:
        while not monitor.abortRequested():
            if monitor.waitForAbort(1):
                break
            if player.isPlayingVideo():
                started, idle = True, 0
                continue
            idle += 1
            waited += 1
            if (started and idle >= 5) or (not started and waited >= 60):
                break
    finally:
        upnext_release()


def run(params):
    CinemaMode(params).execute()
