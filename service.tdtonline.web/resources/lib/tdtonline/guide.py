"""Canales y programación de las listas que añade el usuario.

- Listas propias (OwnList): cualquier lista que añada el usuario por su dirección (M3U, JSON,
  Enigma2, PLS o XSPF, que se pasan a M3U), con su guía XMLTV si la tiene. Sus grupos se
  unifican por país o temática, sea cual sea su idioma; los demás conservan su nombre.
  Si un canal está en dos listas, sus emisiones se juntan en un canal.
- Sin listas incluidas: con la lista vacía, la web sugiere la lista de demostración (SUGGEST).

Todo se descarga en un hilo aparte y se guarda en la carpeta de datos del add-on:
al arrancar sin Internet la web sigue mostrando la última copia.
"""
import bisect
import calendar
import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import re
import socket
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from collections import namedtuple

from .kodilog import log

# Lista de demostración (tdtonline-web/web/demo/): películas libres y una emisión de prueba, sin cadenas.
# La interfaz la ofrece con un toque mientras no esté añadida (como SUGGEST de local.js en la web)
DEMO_URL = 'https://jairamrb.com/tdtonline/app/demo/demo.m3u8'
DEMO_RADIO_URL = 'https://jairamrb.com/tdtonline/app/demo/radio.m3u'
SUGGEST = [{'name': 'Demostración de TDT Online', 'url': DEMO_URL, 'section': 'tv',
            'note': 'Películas de licencia libre (Blender Foundation, CC BY) y una emisión de prueba, para ver cómo funciona.'},
           {'name': 'Radio de demostración de TDT Online', 'url': DEMO_RADIO_URL, 'section': 'radio',
            'note': 'Música clásica de Chopin (Musopen, CC0) y audiolibros en español de LibriVox, de dominio público. Sale en la sección Radio.'}]
# Lista propia: key «u» y 10 cifras de la dirección (o «n» y 8 al azar mientras no tiene),
# para que al cambiar la dirección no se use la copia de la anterior.
# section: dónde sale, tv o radio. La elige el usuario al añadirla: sin elegir ('') no se descarga
# off: desactivada por el usuario (sigue configurada, pero no se descarga ni se ven sus canales)
OwnList = namedtuple('OwnList', 'key name url epg section off', defaults=('', False))
SECTIONS = ('', 'tv', 'radio')
MAX_OWN = 20
OWN_KEY = re.compile(r'^(?:u[0-9a-f]{10}|n[0-9a-f]{8})$')
TVG_URL = re.compile(r'(?:url-tvg|x-tvg-url)="([^"]+)"')


def own_key(url, key=''):
    if url:
        return 'u' + hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]
    return key if OWN_KEY.match(key or '') and key.startswith('n') else 'n' + os.urandom(4).hex()


def parse_own(value):
    """Listas propias guardadas o enviadas por la web, o None si algo no vale."""
    if not isinstance(value, list) or len(value) > MAX_OWN:
        return None
    found, urls = [], set()
    for item in value:
        if not isinstance(item, dict):
            return None
        name, url, epg = (item.get(k, '') for k in ('name', 'url', 'epg'))
        section = item.get('section', '')
        off = item.get('off', False)
        if not all(isinstance(v, str) for v in (name, url, epg)) or section not in SECTIONS or not isinstance(off, bool):
            return None
        name, url, epg = ' '.join(name.split())[:60], url.strip(), epg.strip()
        if len(url) > 2000 or len(epg) > 2000 or any(v and not v.startswith(('http://', 'https://')) for v in (url, epg)):
            return None
        if url and url in urls:  # La misma lista dos veces
            continue
        urls.add(url)
        found.append(OwnList(own_key(url, item.get('key') if isinstance(item.get('key'), str) else ''), name or 'Mi lista', url, epg, section, off))
    return tuple(found)


def own_json(own):
    return [{'key': o.key, 'name': o.name, 'url': o.url, 'epg': o.epg, 'section': o.section, 'off': o.off} for o in own]


AUDIO_EXT = ('mp3', 'aac', 'ogg', 'opus')


def url_ext(url):
    path = url.lower().split('?')[0].split('#')[0]
    last = path.rsplit('/', 1)[-1]
    return last.rsplit('.', 1)[-1] if '.' in last else ''


def m3u_guide(text):
    """Guía que anuncia la cabecera de la lista (#EXTM3U url-tvg="…"): la primera, si trae varias."""
    head = (text or '')[:4096].lstrip('\ufeff')
    if not head.startswith('#EXTM3U'):
        return ''
    match = TVG_URL.search(head.split('\n', 1)[0])
    url = match.group(1).split(',')[0].strip() if match else ''
    return url if url.startswith(('http://', 'https://')) else ''


# Cada lista propia al leerla: key de la copia, name y label (su etiqueta en los canales), url,
# layout own (TV, sus grupos unificados) u own-radio (en Radio) y epg, la guía que tiene o anuncia
Collection = namedtuple('Collection', 'key name label url layout epg')


def own_collection(item, text):
    layout = 'own-radio' if item.section == 'radio' else 'own'
    return Collection(item.key, item.name, item.name, item.url, layout, item.epg or m3u_guide(text))


def collections_for(filters, lists):
    """Las listas propias con dirección y sección, en su orden (también las de radio: se descargan
    igual, pero build las deja para build_radio).

    lists: textos descargados, para la guía que anuncia cada lista propia (None si no importa).
    """
    return [own_collection(o, (lists or {}).get(o.key)) for o in filters.own if o.url and o.section and not o.off]


REFRESH_CHOICES = (6, 12, 24)  # Horas entre descargas
RETRY_SECONDS = 15 * 60  # Tras un fallo de red
EPG_PAST = 3 * 3600  # Lo ya emitido que se conserva
EPG_AHEAD = 48 * 3600
MAX_DOWNLOAD = 32 * 1024 * 1024
DESCRIPTION = 700  # Caracteres de cada sinopsis

# Qué se muestra en la web: se aplica al construir la lista, sin volver a descargar.
# embeds: YouTube y Twitch incrustados · own: listas propias (OwnList)
Filters = namedtuple('Filters', 'embeds own', defaults=(True, ()))

SPAIN_KEY = 'cc:ES'  # El grupo de los canales de España
# Temáticas comunes de las listas propias, en este orden
THEMES = ('Cine', 'Series', 'Entretenimiento', 'Música', 'Deportes', 'Noticias', 'Infantil', 'Anime',
          'Documentales y cultura', 'Crimen y misterio', 'Estilo de vida', 'Variados', 'Religiosos')
THEME_WORDS = (
    ('Anime', ('anime',)),
    ('Infantil', ('kids', 'infantil', 'ninos', 'children', 'family', 'familia', 'animation', 'animacion')),
    ('Música', ('music', 'musica', 'ambiente')),
    ('Deportes', ('sport', 'deporte', 'outdoor', 'auto', 'motor')),
    ('Noticias', ('news', 'noticia', 'business', 'weather', 'actualidad', 'legislative')),
    ('Crimen y misterio', ('crime', 'crimen', 'policiac', 'misterio', 'mystery', 'thriller')),
    ('Cine', ('movie', 'cine', 'pelicula', 'film')),
    ('Series', ('series', 'serie', 'classic', 'novela')),
    ('Documentales y cultura', ('document', 'cultur', 'education', 'science', 'ciencia', 'history', 'historia',
                                'nature', 'naturaleza', 'travel', 'viaje')),
    ('Estilo de vida', ('lifestyle', 'estilo', 'cooking', 'cocina', 'food', 'home', 'hogar', 'shop', 'fashion')),
    ('Religiosos', ('religio',)),
    ('Entretenimiento', ('entertainment', 'entretenimiento', 'comedy', 'comedia', 'reality', 'game', 'concurso', 'humor')),
)
MARKS = re.compile('[\u24b6-\u24e9]')  # Ⓢ no HD, Ⓖ bloqueo geográfico, Ⓨ YouTube…
NAME_NOISE = re.compile(r'\s*(?:\(\d{3,4}[pi]\)|\[[^\]]*\])')  # «La 1 (1080p) [Geo-blocked]»
MATCH_NOISE = re.compile(r'\b(?:hd|fhd|uhd|sd|tv|channel|canal|television|directo)\b')

GENRES = {
    'NEWS': 'Informativo', 'SPORTS': 'Deportes', 'ENTERTAINMENT': 'Entretenimiento', 'MOVIE': 'Cine',
    'MOVIES': 'Cine', 'SERIES': 'Serie', 'DOCUMENTARY': 'Documental', 'KIDS': 'Infantil', 'CHILDREN': 'Infantil',
    'MUSIC': 'Música', 'MAGAZINE': 'Magacín', 'CULTURE': 'Cultura', 'EDUCATION': 'Educativo',
    'RELIGION': 'Religioso', 'SHOW': 'Espectáculo', 'TALKSHOW': 'Tertulia', 'GAMESHOW': 'Concurso',
    'REALITY': 'Telerrealidad', 'OTHER': '', 'UNKNOWN': '',
}


def slug(name):
    plain = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'[^a-z0-9]+', '-', plain).strip('-') or hashlib.sha1(name.encode('utf-8')).hexdigest()[:8]


def source_id(kind, url):
    return hashlib.sha1('{}|{}'.format(kind, url).encode('utf-8')).hexdigest()[:12]


def youtube_ids(url):
    """('channel', id) o ('video', id), o None si la dirección no se reconoce."""
    match = re.search(r'/channel/([\w-]+)', url)
    if match:
        return 'channel', match.group(1)
    match = re.search(r'(?:/live/|[?&]v=|youtu\.be/|/embed/)([\w-]{6,})', url)
    if match:
        return 'video', match.group(1)
    return None


def youtube_embed(kind, value):
    if kind == 'channel':
        return 'https://www.youtube.com/embed/live_stream?channel={}&autoplay=1'.format(value)
    return 'https://www.youtube.com/embed/{}?autoplay=1'.format(value)


def match_key(name):
    """Nombre reducido para reconocer el mismo canal en las dos listas («Divinity Ⓖ» = «Divinity»)."""
    plain = unicodedata.normalize('NFKD', MARKS.sub('', name)).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'[^a-z0-9]', '', MATCH_NOISE.sub('', plain))


def add_epg(record, collection, guide_id):
    """El id de la guía de otra lista que trae el mismo canal (si la lista tiene guía). El primero va en
    «epg» y los demás en «epgs»: la web usa el primero que tenga programación, porque la guía de una
    lista puede no traer ese canal aunque la de otra sí."""
    if not collection.epg or not guide_id:
        return
    if not record['epg']:
        record['epg'] = guide_id
    elif guide_id != record['epg'] and guide_id not in record.setdefault('epgs', []):
        record['epgs'].append(guide_id)


def ascii_lower(text):
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii').lower()


def parse_m3u(text):
    """Entradas de una lista M3U: nombre, logo, id de guía, país, grupo, dirección y cabeceras."""
    entries, pending, extra = [], None, {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('#EXTINF'):
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', line))
            quote = line.rfind('"')
            comma = line.find(',', quote if quote >= 0 else 0)
            name = line[comma + 1:].strip() if comma >= 0 else ''
            guide_id = attrs.get('tvg-id', '')
            country = attrs.get('tvg-country', '').upper()
            if not country:  # «La1.es@SD»
                match = re.search(r'\.([a-z]{2})(?:@|$)', guide_id)
                country = match.group(1).upper() if match else ''
            pending = {
                'name': name, 'logo': attrs.get('tvg-logo', ''), 'id': guide_id, 'country': country,
                'group': attrs.get('group-title', ''),
            } if name else None
            extra = {}
        elif line.startswith('#EXTVLCOPT:'):
            key, _, value = line[len('#EXTVLCOPT:'):].partition('=')
            if key == 'http-user-agent' and value:
                extra['ua'] = value
            elif key == 'http-referrer' and value:
                extra['ref'] = value
        elif line and not line.startswith('#'):
            if pending:
                pending['url'] = line
                pending.update(extra)
                entries.append(pending)
            pending, extra = None, {}
    return entries


# Otros formatos de lista: se pasan a M3U al descargarlos, y a partir de ahí todo es igual.
# Mismo código que toM3u de Channels.kt y de local.js (la web)
STREAM_URL = re.compile(r'^(?:https?|rtmpe?|rtsp|mms)://', re.I)
XML_ENTITY = re.compile(r'&(lt|gt|amp|quot|apos|#\d+|#x[0-9a-fA-F]+);')


def unescape_xml(text):
    def entity(match):
        name = match.group(1)
        named = {'lt': '<', 'gt': '>', 'amp': '&', 'quot': '"', 'apos': "'"}.get(name.lower())
        if named:
            return named
        return chr(int(name[2:], 16) if name[1] in 'xX' else int(name[1:]))
    return XML_ENTITY.sub(entity, re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', text or '', flags=re.S)).strip()


def m3u_entry(name, url, logo='', group='', guide_id='', ua='', ref=''):
    """Una entrada en M3U. Las comillas de los atributos se cambian, para que no corten la línea."""
    name, url = ' '.join(str(name or '').split()).replace('"', "'"), str(url or '').strip()  # Una comilla cortaría el nombre
    if not name or not STREAM_URL.match(url):
        return ''
    attrs = ''.join(' {}="{}"'.format(k, ' '.join(str(v).split()).replace('"', "'"))
                    for k, v in (('tvg-id', guide_id), ('tvg-logo', logo), ('group-title', group)) if v)
    lines = ['#EXTINF:-1{},{}'.format(attrs, name)]
    if ua:
        lines.append('#EXTVLCOPT:http-user-agent=' + ua)
    if ref:
        lines.append('#EXTVLCOPT:http-referrer=' + ref)
    return '\n'.join(lines + [url]) + '\n'


def json_text(value):
    return value.strip() if isinstance(value, str) else ''


def json_to_m3u(data):
    """JSON por países y ámbitos (como tv.json de TDTChannels), W3U de Wiseplay o una lista de objetos con nombre y dirección."""
    out = []
    if isinstance(data, dict) and isinstance(data.get('countries'), list):  # Por países y ámbitos
        for country in data['countries']:
            for ambit in (country or {}).get('ambits') or []:
                group = json_text((ambit or {}).get('name'))
                for item in (ambit or {}).get('channels') or []:
                    if not isinstance(item, dict):
                        continue
                    for option in item.get('options') or []:
                        if isinstance(option, dict):
                            out.append(m3u_entry(item.get('name'), json_text(option.get('url')), json_text(item.get('logo')),
                                                 group, json_text(item.get('epg_id'))))
        return ''.join(out)
    if isinstance(data, dict) and (isinstance(data.get('groups'), list) or isinstance(data.get('stations'), list)):  # W3U
        groups = list(data.get('groups') or [])
        if isinstance(data.get('stations'), list):
            groups.insert(0, {'name': json_text(data.get('name')), 'stations': data['stations']})
        for group in groups:
            if not isinstance(group, dict):
                continue
            for item in group.get('stations') or []:
                if isinstance(item, dict):
                    out.append(m3u_entry(item.get('name'), json_text(item.get('url')), json_text(item.get('image')),
                                         json_text(group.get('name')), '', json_text(item.get('userAgent')), json_text(item.get('referer'))))
        return ''.join(out)
    items = data if isinstance(data, list) else (data.get('channels') or data.get('stations') or data.get('items')) if isinstance(data, dict) else None
    for item in items if isinstance(items, list) else []:  # Genérica: [{name, url, logo, group}]
        if isinstance(item, dict):
            out.append(m3u_entry(
                item.get('name') or item.get('title'), json_text(item.get('url') or item.get('stream') or item.get('link')),
                json_text(item.get('logo') or item.get('image') or item.get('icon')), json_text(item.get('group') or item.get('category')),
                json_text(item.get('epg_id') or item.get('tvg_id'))))
    return ''.join(out)


def enigma2_to_m3u(text):
    """Bouquet de Enigma2 (userbouquet.*.tv o .radio): #SERVICE con la dirección y #DESCRIPTION con el nombre."""
    out, group, pending = [], '', None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('#SERVICE '):
            if pending:
                out.append(m3u_entry(pending[1], pending[0], '', group))
            fields = line[len('#SERVICE '):].split(':')
            pending = None
            if len(fields) > 1 and fields[1] == '64':  # Separador: el nombre del grupo viene en #DESCRIPTION
                pending = ('', '')
                group = ':'.join(fields[10:]).strip() if len(fields) > 10 else ''
            elif len(fields) > 10:
                url = urllib.parse.unquote(fields[10])
                if STREAM_URL.match(url):
                    pending = (url, urllib.parse.unquote(':'.join(fields[11:])) if len(fields) > 11 else '')
        elif line.startswith('#DESCRIPTION') and pending is not None:
            name = line[len('#DESCRIPTION'):].lstrip(': ').strip()
            if not pending[0]:
                group = name or group
            else:
                out.append(m3u_entry(name or pending[1], pending[0], '', group))
            pending = None
    if pending and pending[0]:
        out.append(m3u_entry(pending[1], pending[0], '', group))
    return ''.join(out)


def pls_to_m3u(text):
    """Lista PLS ([playlist], FileN=, TitleN=)."""
    files, titles = {}, {}
    for line in text.splitlines():
        key, _, value = line.strip().partition('=')
        match = re.match(r'(file|title)(\d+)$', key.strip(), re.I)
        if match:
            (files if match.group(1).lower() == 'file' else titles)[int(match.group(2))] = value.strip()
    return ''.join(m3u_entry(titles.get(n) or files[n], files[n]) for n in sorted(files))


def xspf_to_m3u(text):
    """Lista XSPF (<track> con <location>, <title> e <image>)."""
    out = []
    for track in re.findall(r'<track\b[^>]*>(.*?)</track>', text, re.S | re.I):
        def tag(name):
            match = re.search(r'<{0}\b[^>]*>(.*?)</{0}>'.format(name), track, re.S | re.I)
            return unescape_xml(match.group(1)) if match else ''
        url = tag('location')
        out.append(m3u_entry(tag('title') or url, url, tag('image')))
    return ''.join(out)


def to_m3u(text):
    """Cualquier lista admitida, en M3U: M3U, JSON, Enigma2, PLS, XSPF o una dirección por línea.
    Devuelve '' si no es ninguna o no trae ninguna emisión."""
    body = (text or '').lstrip('﻿').strip()
    if '#EXTINF' in body:
        return text
    if body[:10].lower() == '[playlist]':
        return pls_to_m3u(body)
    if body and body[0] in '{[':
        try:
            return json_to_m3u(json.loads(body))
        except ValueError:
            return ''
    if '#SERVICE ' in body:
        return enigma2_to_m3u(body)
    if re.match(r'(<\?xml[^>]*>\s*)?<playlist\b', body, re.I):
        return xspf_to_m3u(body)
    # Una dirección por línea (con o sin #EXTM3U y comentarios): se llaman por su dirección, sin el protocolo
    urls = [line.strip() for line in body.splitlines() if STREAM_URL.match(line.strip())]
    return ''.join(m3u_entry(url.split('://', 1)[1].split('?')[0].rstrip('/'), url) for url in urls)


def clean_name(name):
    return NAME_NOISE.sub('', MARKS.sub('', name)).strip()


_countries = None


def country_table():
    """Nombre de cada país en varios idiomas, de country_names.json (lo genera scripts/country_names.py):
    {'names': {nombre reducido: código}, 'countries': {código: {'es', 'en', 'ftv'}}}."""
    global _countries
    if _countries is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'country_names.json'), encoding='utf-8') as handle:
                _countries = json.load(handle)
        except (OSError, ValueError) as error:
            log('No se puede leer country_names.json: {}'.format(error), warning=True)
            _countries = {'names': {}, 'countries': {}}
    return _countries


# Letras que no se quedan en una sin acento al quitárselo: «Fußball» es «fussball», no «fuball»
LETTERS_ASCII = str.maketrans({'ß': 'ss', 'æ': 'ae', 'Æ': 'ae', 'ø': 'o', 'Ø': 'o', 'œ': 'oe', 'Œ': 'oe', 'ł': 'l', 'Ł': 'l', 'đ': 'd', 'Đ': 'd'})


def plain_words(text):
    """Minúsculas, sin acentos, solo las palabras: «ESPAÑA HD» -> «espana hd»."""
    return ' '.join(re.findall(r'[a-z]+', ascii_lower(text.translate(LETTERS_ASCII))))


# Las mismas temáticas en otros idiomas, solo para las listas propias (las demás listas no cambian)
OWN_EXTRA_WORDS = {
    'Anime': ('manga',),
    'Infantil': ('kinder', 'enfant', 'jeunesse', 'bambini', 'ragazzi', 'criancas', 'infantis', 'cartoon', 'dibujos', 'desenhos',
                 'zeichentrick', 'dessins', 'junior'),
    'Música': ('musik', 'musique', 'muziek', 'muzyka', 'musicale', 'hits'),
    'Deportes': ('desporto', 'futbol', 'football', 'fussball', 'calcio', 'soccer', 'tennis', 'golf', 'esport',
                 'deportiv'),  # «Deportivos» y «Deportivas» de TDTChannels
    'Noticias': ('nachrichten', 'actualites', 'notizie', 'nieuws', 'informacion', 'informativo', 'info', 'journal', 'telegiornale',
                 'wiadomosci'),
    'Crimen y misterio': ('krimi', 'policier', 'polar', 'giallo'),
    'Cine': ('filme', 'kino', 'cinema', 'filmy'),
    'Series': ('serien', 'fiction', 'telenovela', 'soap'),
    'Documentales y cultura': ('doku', 'dokumentation', 'documentaire', 'documentari', 'wissen', 'natur', 'histoire', 'storia',
                               'geschichte', 'wissenschaft', 'reise'),
    'Estilo de vida': ('cuisine', 'kochen', 'cucina', 'culinaria', 'mode', 'moda', 'shopping', 'teleshopping'),
    'Religiosos': ('kirche', 'christian', 'chretien', 'catolic', 'catholic', 'gospel'),
    'Entretenimiento': ('unterhaltung', 'divertissement', 'intrattenimento', 'entretenimento', 'comedie', 'show', 'humour', 'varietes'),
}
OWN_THEME_WORDS = tuple((theme, keys + OWN_EXTRA_WORDS.get(theme, ())) for theme, keys in THEME_WORDS)


def theme_words(group):
    """Temática de un grupo de una lista propia, por palabras enteras y en varios idiomas: «Sports»,
    «Deportes» y «Fußball» son Deportes, pero «Autonómicos» no es «auto» (motor). Con una palabra
    corta, solo ella o su plural."""
    words = plain_words(group).split()
    for theme, keys in OWN_THEME_WORDS:
        for key in keys:
            if any(w == key or w == key + 's' or (len(key) >= 5 and w.startswith(key)) for w in words):
                return theme
    return ''


# Grupos sin temática, en cualquier idioma: van a «Variados»
GENERIC_GROUPS = {'general', 'undefined', 'other', 'others', 'otros', 'otro', 'varios', 'variados', 'misc', 'miscellaneous',
                  'uncategorized', 'sin categoria', 'none', 'public', 'all', 'todos', 'channels', 'canales', 'tv',
                  'allgemein', 'sonstige', 'sonstiges', 'andere', 'autres', 'divers', 'altri', 'outros', 'overig', 'overige', 'geral',
                  'generale', 'generali'}


# Territorios de España que la tabla de países (Unicode CLDR) tiene aparte: Canarias (IC) y Ceuta y
# Melilla (EA). En una lista son comunidades, como Andalucía: se quedan con su nombre, no son un país
SPANISH_REGIONS = ('IC', 'EA')


def own_group(group):
    """Grupo unificado de una lista propia, sea del idioma que sea: ('country', código del país),
    ('theme', temática común) o ('own', su nombre). Con varias categorías («General;Public»), la
    primera que se reconoce."""
    parts = [p for p in re.split(r'[;,/|]', group) if p.strip()] or ['']
    names = country_table()['names']
    for part in parts:
        code = names.get(plain_words(part))
        if code and code not in SPANISH_REGIONS:
            return 'country', code
        theme = theme_words(part)
        if theme:
            return 'theme', theme
    if any(plain_words(p) in GENERIC_GROUPS for p in parts):
        return 'theme', 'Variados'
    return 'own', ' '.join(group.split())


def country_name(code):
    """Nombre en español de un país."""
    return (country_table()['countries'].get(code) or {}).get('es') or code


def own_group_label(group, collection):
    """Nombre del grupo de una lista propia en la sección Radio."""
    kind, value = own_group(group)
    if kind == 'country':
        return country_name(value)
    return value or collection.name


def m3u_option(entry, collection, filters, sources):
    """Emisión que el navegador o Kodi pueden abrir, o None si no se puede usar."""
    url, name = entry['url'], entry['name']
    if not url.startswith(('http://', 'https://')):
        return None
    lower = url.lower()
    if 'youtube.com/' in lower or 'youtu.be/' in lower:
        ids = youtube_ids(url) if filters.embeds else None
        if not ids:  # Las direcciones /@nombre/live no se pueden incrustar sin el id del canal
            return None
        sid = source_id('yt', url)
        sources[sid] = {'kind': 'yt', 'url': url, 'yt': ids}
        option = {'id': sid, 'k': 'yt', 'u': youtube_embed(*ids)}
    elif re.match(r'https?://(?:www\.)?twitch\.tv/\w+/?$', url):
        if not filters.embeds:
            return None
        channel = url.rstrip('/').rsplit('/', 1)[1]
        option = {'id': source_id('web', url), 'k': 'web', 'u': 'https://player.twitch.tv/?channel={}&parent=localhost'.format(channel)}
    elif '.m3u8' in lower or lower.split('?')[0].endswith('.m3u') or lower.startswith('https://jmp2.uk/'):
        # Las de jmp2.uk no acaban en .m3u8 pero son HLS
        sid = source_id('hls', url)
        sources[sid] = {'kind': 'hls', 'url': url, 'ua': entry.get('ua'), 'ref': entry.get('ref')}
        option = {'id': sid, 'k': 'hls', 'u': url}
        if entry.get('ua') or entry.get('ref'):  # El navegador no puede mandar esas cabeceras
            option['p'] = 1
        elif url.startswith('https://jmp2.uk/'):
            # Redirige sin cabeceras CORS: el servidor resuelve la redirección
            # y el navegador abre la dirección final, que sí las tiene
            option['r'] = 1
    else:  # DASH, páginas PHP, RTSP…: el navegador no los reproduce
        return None
    option['from'] = collection.label
    if 'Ⓢ' in name:
        option['res'] = 'SD'
    if 'Ⓖ' in name or 'Geo-blocked' in name:
        option['geo2'] = 'GEO'
    if 'Not 24/7' in name:
        option['res'] = (option.get('res', '') + ' a ratos').strip()
    return option


def prefer_direct(channels):
    """En cada canal, primero las emisiones que el navegador abre por sí mismo y después las que
    tienen que pasar por la Raspberry (p). El orden de las listas se mantiene dentro de cada grupo."""
    for channel in channels:
        channel['src'].sort(key=lambda option: 1 if option.get('p') else 0)
    return channels


def radio_option(entry, collection, sources):
    """Emisión de una lista propia de radio: HLS o audio directo (MP3, AAC, Icecast…), o None."""
    url = entry['url']
    if not url.startswith(('http://', 'https://')):
        return None
    ext = url_ext(url)
    kind = 'hls' if ext == 'm3u8' or '.m3u8' in url.lower() else 'audio'
    sid = source_id(kind, url)
    sources[sid] = {'kind': kind, 'url': url, 'ua': entry.get('ua'), 'ref': entry.get('ref')}
    option = {'id': sid, 'k': 'hls' if kind == 'hls' else 'au', 'u': url}
    if kind == 'audio':
        option['res'] = ext.upper() if ext in AUDIO_EXT else ''
    if entry.get('ua') or entry.get('ref'):  # El navegador no puede mandar esas cabeceras
        option['p'] = 1
    option['from'] = collection.label
    return option


def build_radio(filters, sources, lists=None):
    """Emisoras de radio de las listas propias de radio, con sus grupos. Ids con «r-» para no chocar con los de la tele."""
    seen = set()
    own_groups, own_channels, indexes, urls = [], [], {}, set()
    for collection in collections_for(filters, lists):
        text = (lists or {}).get(collection.key)
        if collection.layout != 'own-radio' or not text:
            continue
        mine = {}  # (grupo, nombre) -> emisora, para juntar sus emisiones
        for entry in parse_m3u(text):
            if entry['url'] in urls:
                continue
            name = clean_name(entry['name'])
            option = radio_option(entry, collection, sources) if name else None
            if not option:
                continue
            urls.add(entry['url'])
            label = own_group_label(entry['group'], collection)  # Unificado: «Sports» y «Deportes» son uno
            group = ascii_lower(label)
            if group not in indexes:
                indexes[group] = len(own_groups)
                own_groups.append({'n': label, 'sec': 'own', 'd': 1, 's': 'own'})
            index = indexes[group]
            same = mine.get((index, match_key(name)))
            if same:
                same['src'].append(option)
                continue
            key = 'r-' + slug(name)
            while key in seen:
                key += '-'
            seen.add(key)
            channel = {'id': key, 'n': name, 'g': index, 'logo': entry['logo'], 'epg': entry['id'] if collection.epg else '',
                       'web': '', 'tags': [], 'src': [option], 'pl': [collection.label]}
            mine[(index, match_key(name))] = channel
            own_channels.append(channel)
    return own_groups, prefer_direct(own_channels)


def build(filters, lists=None):
    """Lista para la web y mapa de fuentes que el servidor puede reproducir o reenviar.

    lists: clave de lista propia -> texto M3U descargado. Las listas se leen en su orden; un canal
    que ya trae otra lista (mismo nombre y país) suma su emisión a ese canal.
    """
    sources = {}
    groups = {}  # clave -> {'n': nombre, 'sec': es|tem|int|own, 'd': visible por defecto, 's': origen}
    records = []
    by_name, by_url = {}, set()
    url_record = {}  # Enlace -> canal de una lista que lo trae, para ponerle la etiqueta de las demás

    def add_group(key, label, sec, default, origin):
        if key not in groups:
            groups[key] = {'n': label, 'sec': sec, 'd': 1 if default else 0, 's': origin}

    def add_list(record, url, label):
        """Cada lista con su etiqueta: también en los canales que comparte con otra."""
        url_record[url] = record
        if label and label not in record['pls']:
            record['pls'].append(label)

    countries, own_keys = [], []
    for collection in collections_for(filters, lists):
        text = (lists or {}).get(collection.key)
        if not text or collection.layout == 'own-radio':  # Las de radio, en build_radio
            continue
        own = {}  # (grupo, nombre) -> canal de esta lista, para juntar sus emisiones
        for entry in parse_m3u(text):
            group = entry['group']
            if entry['url'] in by_url:  # El mismo enlace ya está en otra lista
                owner = url_record.get(entry['url'])
                if owner:
                    add_list(owner, entry['url'], collection.label)
                    # Lo que le falte al canal y traiga esta lista: su guía (si la lista tiene) y su logo
                    add_epg(owner, collection, entry['id'])
                    if not owner['logo']:
                        owner['logo'] = entry['logo']
                continue
            option = m3u_option(entry, collection, filters, sources)
            if not option:
                continue
            unified = own_group(group)  # Grupos unificados: «Sports» y «Deportes» son uno
            if unified[0] == 'country':  # El grupo dice el país de sus canales
                country = unified[1]
            else:
                country = 'ES' if group in ('Spain', 'News (ES)') else entry['country']
            name = clean_name(entry['name'])
            if not name:
                continue
            target = by_name.get(match_key(name))
            # Mismo canal: del mismo país en las dos listas
            if target and country and country == target['cc']:
                target['src'].append(option)
                by_url.add(entry['url'])
                add_list(target, entry['url'], collection.label)
                if not target['logo']:
                    target['logo'] = entry['logo']
                add_epg(target, collection, entry['id'])
                continue
            if unified[0] == 'theme':
                key = 'theme:' + unified[1]
                add_group(key, unified[1], 'tem', unified[1] != 'Religiosos', 'm3u')
            elif unified == ('country', 'ES'):
                key = SPAIN_KEY
                add_group(key, 'España', 'es', True, 'm3u')
            elif unified[0] == 'country':
                key = 'cc:' + unified[1]
                if key not in groups:
                    countries.append(key)
                add_group(key, country_name(unified[1]), 'int', True, 'ftv')
            else:  # Por su nombre: el mismo grupo en dos listas propias es uno
                label = unified[1] or collection.name
                key = 'own:' + ascii_lower(label)
                if key not in groups:
                    own_keys.append(key)
                add_group(key, label, 'own', True, 'own')
            mine = own.get((key, match_key(name)))
            if mine:
                mine['src'].append(option)
                by_url.add(entry['url'])
                add_list(mine, entry['url'], collection.label)
                continue
            record = {
                'group': key, 'n': name, 'logo': entry['logo'], 'epg': entry['id'] if collection.epg else '', 'web': '',
                'tags': [], 'src': [option], 'cc': country, 'pls': [],  # Etiquetas de las listas de las que sale
            }
            own[(key, match_key(name))] = record
            records.append(record)
            by_url.add(entry['url'])
            add_list(record, entry['url'], collection.label)
            by_name.setdefault(match_key(name), record)

    # Ids antes de ordenar: los de las primeras listas no cambian aunque se añadan otras
    seen = set()
    for record in records:
        channel_id = slug(record['n'])
        if channel_id in seen:  # El mismo nombre en dos grupos
            channel_id = '{}-{}'.format(channel_id, slug(groups[record['group']]['n']))
        while channel_id in seen:
            channel_id += '-'
        seen.add(channel_id)
        record['id'] = channel_id

    countries.sort(key=lambda k: ascii_lower(groups[k]['n']))
    order = own_keys + [k for k in (SPAIN_KEY,) if k in groups] + ['theme:' + t for t in THEMES if 'theme:' + t in groups] + countries
    members = {}
    for record in records:
        members.setdefault(record['group'], []).append(record)
    out_groups, channels = [], []
    for key in order:
        index = None
        for record in members.get(key, []):
            if index is None:
                index = len(out_groups)
                out_groups.append(groups[key])
            channel = {
                'id': record['id'], 'n': record['n'], 'g': index, 'logo': record['logo'], 'epg': record['epg'],
                'web': record['web'], 'tags': record['tags'], 'src': record['src'],
            }
            if record['pls']:
                channel['pl'] = record['pls']
            if record.get('epgs'):
                channel['epgs'] = record['epgs']
            channels.append(channel)
    return out_groups, prefer_direct(channels), sources


def xmltv_time(value):
    """'20261119065000 +0000' -> segundos Unix. Más rápido que strptime, que en la Pi se nota."""
    digits, _, zone = (value or '').partition(' ')
    stamp = calendar.timegm((int(digits[0:4]), int(digits[4:6]), int(digits[6:8]), int(digits[8:10]), int(digits[10:12]), int(digits[12:14] or 0), 0, 0, 0))
    if len(zone) == 5:
        offset = int(zone[1:3]) * 3600 + int(zone[3:5]) * 60
        stamp -= offset if zone[0] == '+' else -offset
    return stamp


def parse_epg(handle, now):
    """Id de la guía -> [(inicio, fin, título, sinopsis, género, imagen)], ordenado."""
    low, high = now - EPG_PAST, now + EPG_AHEAD
    found = {}
    for _, element in ElementTree.iterparse(handle, events=('end',)):
        if element.tag == 'programme':
            try:
                start, stop = xmltv_time(element.get('start')), xmltv_time(element.get('stop'))
            except (ValueError, IndexError):
                element.clear()
                continue
            if stop > low and start < high:
                icon = element.find('icon')
                genre = (element.findtext('category') or '').strip()
                found.setdefault(element.get('channel') or '', []).append((
                    start, stop, (element.findtext('title') or '').strip(), ' '.join((element.findtext('desc') or '').split())[:DESCRIPTION],
                    GENRES.get(genre.upper(), genre.capitalize()), icon.get('src', '') if icon is not None else '',
                ))
            element.clear()
        elif element.tag == 'channel':
            element.clear()
    for events in found.values():
        events.sort()
    return found


class Offline(ValueError):
    """Ninguna descarga ha llegado a su servidor: no hay Internet (o no hay DNS)."""


DOWNLOAD_WORKERS = 4  # Listas o guías que se descargan a la vez


def parallel(fetch, items):
    """[(resultado, None) o (None, error)] de fetch para cada elemento, en su orden, hasta 4 a la vez.
    Los errores que no son de red ni de formato (fallos del propio código) se lanzan, como antes."""
    def one(item):
        try:
            return fetch(item), None
        except (OSError, ValueError) as error:
            return None, error
    if len(items) <= 1:
        return [one(item) for item in items]
    with concurrent.futures.ThreadPoolExecutor(DOWNLOAD_WORKERS) as pool:
        return list(pool.map(one, items))


def list_error(error):
    """Por qué no se ha podido descargar una lista, para el usuario: sin detalles técnicos."""
    if network_failure(error):
        return 'No responde: revisa la dirección y la conexión'
    return 'No es una lista compatible (M3U, JSON, Enigma2, PLS o XSPF) o no trae canales' if isinstance(error, ValueError) else 'No se ha podido descargar: la dirección no es válida o el servidor no la da'


def network_failure(error):
    """El fallo es de la conexión (sin red, sin DNS, tiempo agotado), no del servidor ni de lo descargado."""
    if isinstance(error, Offline):
        return True
    if isinstance(error, urllib.error.HTTPError):  # El servidor ha respondido
        return False
    if isinstance(error, urllib.error.URLError):
        return isinstance(error.reason, OSError) or isinstance(error.reason, str)
    return isinstance(error, (socket.gaierror, socket.timeout, TimeoutError, ConnectionError))


def download(url, user_agent):
    request = urllib.request.Request(url, headers={'User-Agent': user_agent, 'Accept-Encoding': 'gzip'})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(MAX_DOWNLOAD + 1)
        if len(body) > MAX_DOWNLOAD:
            raise ValueError('{} ocupa demasiado'.format(url))
        if response.headers.get('Content-Encoding') == 'gzip':
            body = gzip.decompress(body)
    return body


class Guide:
    """Copia local de las listas y la guía, renovada en segundo plano."""

    def __init__(self, cache_dir, filters, refresh_hours, version, site_name):
        self.cache_dir = cache_dir
        self.filters = filters
        self.refresh_hours = refresh_hours
        self.user_agent = 'TDTOnline/{} (Kodi add-on)'.format(version)
        self.version = version
        self.site_name = site_name
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._force = False
        self._thread = None
        self.lists = {}  # Lista propia -> texto M3U
        self.radio_payload = None
        self.radio_etag = ''
        self.radio_count = 0
        self.epg = {}
        self.epg_starts = {}
        self.sources = {}
        self.channels = {}
        self.logos = frozenset()  # Logos de los canales y emisoras: los únicos que sirve /api/logo
        self.payload = None
        self.etag = ''
        self.lists_updated = 0
        self.epg_updated = 0
        self.epg_urls = []  # Guías que contiene la copia de la guía
        self.busy = False
        self.offline = False  # La última descarga ha fallado por falta de conexión
        self.epg_loading = True  # Aún se está leyendo la copia de la guía al arrancar (la web vuelve a preguntar)
        self.error = ''
        self.list_errors = {}  # Lista propia -> por qué no se ha podido descargar la última vez
        self.list_counts = {}  # Etiqueta de la lista -> canales o emisoras que se ven de ella

    # Archivos de la copia local
    def _path(self, name):
        return os.path.join(self.cache_dir, name)

    def _write(self, name, data):
        os.makedirs(self.cache_dir, exist_ok=True)
        path = self._path(name)
        with open(path + '.tmp', 'wb') as handle:
            handle.write(gzip.compress(data, 6))
        os.replace(path + '.tmp', path)

    def _read(self, name):
        path = self._path(name)
        with open(path, 'rb') as handle:
            return gzip.decompress(handle.read()), os.path.getmtime(path)

    def start(self):
        self._thread = threading.Thread(target=self._run, name='tdtonline-guide', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def wait_ready(self, timeout):
        return self._ready.wait(timeout)

    def refresh_now(self):
        self._force = True
        self._wake.set()

    def epg_wanted(self):
        urls = [c.epg for c in collections_for(self.filters, self.lists) if c.epg]
        return list(dict.fromkeys(urls))  # Dos listas propias pueden compartir guía

    def wants_lists(self):
        """Hay alguna lista que descargar. Sin ninguna, la web recibe una lista vacía al momento."""
        return bool(collections_for(self.filters, None))

    def _has_data(self):
        return bool(self.lists) or not self.wants_lists()

    def epg_missing(self):
        """Hay alguna guía de una lista activa que la copia no tiene (recién activada o versión anterior)."""
        return any(url not in self.epg_urls for url in self.epg_wanted())

    def missing(self):
        """Listas propias activadas que aún no se han descargado nunca."""
        return [c.key for c in collections_for(self.filters, None) if c.key not in self.lists]

    def set_options(self, filters, refresh_hours, site_name):
        changed = filters != self.filters or site_name != self.site_name
        old = self.filters
        self.filters, self.site_name = filters, site_name
        if refresh_hours != self.refresh_hours:
            self.refresh_hours = refresh_hours
            self._wake.set()
        # Listas propias quitadas o con otra dirección (otra clave): su copia ya no sirve
        own = {o.key for o in filters.own}
        for item in old.own:
            if item.key not in own:
                self.lists.pop(item.key, None)
                self.list_errors.pop(item.key, None)
                try:
                    os.remove(self._path('list-{}.m3u.gz'.format(item.key)))
                except OSError:
                    pass
        if changed and self._has_data():
            self._rebuild()
        # Recién activadas sin copia, o con guía propia que aún no se ha leído: se descargan ya
        if self.missing() or self.epg_missing():
            self.refresh_now()

    def _load_cache(self):
        for item in self.filters.own:
            if item.url:
                try:
                    self.lists[item.key] = self._read('list-{}.m3u.gz'.format(item.key))[0].decode('utf-8', 'replace')
                except OSError:
                    continue
        if self._has_data():
            self._rebuild()
        try:
            data, self.epg_updated = self._read('epg.json.gz')
            self._set_epg({key: [tuple(e) for e in events] for key, events in json.loads(data).items()})
            try:
                self.epg_urls = json.loads(self._read('epg-urls.json.gz')[0])
            except (OSError, ValueError):
                self.epg_urls = []
        except (OSError, ValueError) as error:
            if not isinstance(error, FileNotFoundError):
                log('Copia de la guía no válida: {}'.format(error), warning=True)
        finally:
            self.epg_loading = False

    def _rebuild(self):
        groups, channels, sources = build(self.filters, self.lists)
        body = json.dumps({
            'site': self.site_name, 'version': self.version, 'updated': int(self.lists_updated),
            'source': '', 'credits': [], 'groups': groups, 'channels': channels,
        }, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        radio_groups, radio_channels = build_radio(self.filters, sources, self.lists)
        counts = {}
        for channel in channels + radio_channels:
            for label in channel.get('pl') or ():
                counts[label] = counts.get(label, 0) + 1
        radio_body = json.dumps({'groups': radio_groups, 'channels': radio_channels}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        logos = frozenset(c['logo'] for c in channels + radio_channels if (c.get('logo') or '').startswith(('http://', 'https://')))
        with self._lock:
            self.sources = sources
            self.channels = {c['id']: c for c in channels}
            self.logos = logos
            self.payload = gzip.compress(body, 6)
            self.etag = '"{}"'.format(hashlib.sha1(body).hexdigest()[:16])
            self.radio_payload = gzip.compress(radio_body, 6)
            self.radio_etag = '"{}"'.format(hashlib.sha1(radio_body).hexdigest()[:16])
            self.radio_count = len(radio_channels)
            self.list_counts = counts
        self._ready.set()

    def _set_epg(self, epg):
        starts = {key: [e[0] for e in events] for key, events in epg.items()}
        with self._lock:
            self.epg, self.epg_starts = epg, starts

    def _fetch_lists(self):
        failed, errors = [], []
        collections = collections_for(self.filters, None)
        for collection, (text, error) in zip(collections, parallel(lambda c: download(c.url, self.user_agent), collections)):
            try:
                if error:
                    raise error
                text = to_m3u(text.decode('utf-8', 'replace'))  # JSON, Enigma2…: a M3U
                if '#EXTINF' not in text:
                    raise ValueError('lista vacía')
                self._write('list-{}.m3u.gz'.format(collection.key), text.encode('utf-8'))
                self.lists[collection.key] = text
                self.list_errors.pop(collection.key, None)
            except (OSError, ValueError) as error:  # Se sigue con la copia anterior, si la hay
                failed.append(collection.name)
                errors.append(error)
                self.list_errors[collection.key] = list_error(error)
                log('No se puede leer la lista {}: {}'.format(collection.name, error), warning=True)
        self.lists_updated = time.time()
        self._rebuild()
        log('Listas actualizadas: {} canales'.format(len(self.channels)))
        if failed:
            message = 'sin respuesta de ' + ', '.join(failed)
            raise Offline(message) if all(network_failure(e) for e in errors) else ValueError(message)

    def _fetch_epg(self):
        """Guías XMLTV de las listas propias (la que se indica al añadirla o la que anuncia la lista)."""
        urls = self.epg_wanted()
        if not urls:  # Ninguna lista tiene guía
            self._write('epg-urls.json.gz', b'[]')
            self.epg_updated, self.epg_urls = time.time(), []
            self._set_epg({})
            return
        epg, failed, errors = {}, [], []
        for url, (packed, error) in zip(urls, parallel(lambda u: download(u, self.user_agent), urls)):
            try:
                if error:
                    raise error
                with gzip.GzipFile(fileobj=io.BytesIO(packed)) if packed[:2] == b'\x1f\x8b' else io.BytesIO(packed) as handle:
                    epg.update(parse_epg(handle, time.time()))
            except (OSError, ValueError, ElementTree.ParseError) as error:
                failed.append(url)
                errors.append(error)
                log('No se puede leer la guía {}: {}'.format(url, error), warning=True)
        if not epg:
            raise Offline('guía vacía') if errors and all(network_failure(e) for e in errors) else ValueError('guía vacía')
        if failed:  # Lo que no se ha podido bajar se conserva de la copia anterior
            epg = dict(self.epg, **epg)
        self._write('epg.json.gz', json.dumps(epg, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        done = [u for u in urls if u not in failed]
        self._write('epg-urls.json.gz', json.dumps(done).encode('utf-8'))
        self.epg_updated, self.epg_urls = time.time(), done
        self._set_epg(epg)
        log('Guía actualizada: {} canales'.format(len(epg)))

    def _run(self):
        self._load_cache()
        failed_at = 0
        while not self._stop.is_set():
            now = time.time()
            period = self.refresh_hours * 3600
            force, self._force = self._force, False
            due = [(name, job) for name, job, updated in (('listas', self._fetch_lists, self.lists_updated), ('guía', self._fetch_epg, self.epg_updated))
                   if force or now - updated >= period or (name == 'listas' and self.missing()) or (name == 'guía' and self.epg_missing())]
            if due and (force or now - failed_at >= RETRY_SECONDS):
                self.busy, self.error, self.offline = True, '', False
                for name, job in due:
                    try:
                        job()
                    except Exception as error:  # Red caída, cambio de formato…: se sigue con la copia anterior
                        failed_at = time.time()
                        log('No se han podido descargar las {}: {}'.format(name, error), warning=True)
                        if network_failure(error):  # Lo que ve el usuario: sin detalles técnicos
                            self.offline = True
                            self.error = 'Sin conexión a Internet: ' + (
                                'se ve la última copia guardada' if self.lists
                                else 'aún no hay ninguna lista guardada')
                        elif not self.offline:
                            self.error = 'No se han podido descargar las {}: {}'.format(name, error)
                self.busy = False
            if self._has_data():
                if not self._ready.is_set():
                    self._rebuild()  # Sin ninguna lista: la web recibe la lista vacía
                self._ready.set()
            next_due = min(self.lists_updated, self.epg_updated) + period
            if self.error:
                next_due = min(next_due, failed_at + RETRY_SECONDS)
            self._wake.wait(max(30, min(3600, next_due - time.time())))
            self._wake.clear()

    # Consultas de la web
    def snapshot(self, radio=False):
        with self._lock:
            return (self.radio_payload, self.radio_etag) if radio else (self.payload, self.etag)

    def now_playing(self, now=None):
        """Para cada id de la guía: lo que se emite ahora y lo siguiente (inicio, fin, título, género)."""
        now = now or time.time()
        out = {}
        with self._lock:
            epg, starts = self.epg, self.epg_starts
        for key, events in epg.items():
            index = max(0, bisect.bisect_right(starts[key], now) - 1)
            if events[index][1] <= now:
                index += 1
            window = events[index:index + 3]
            if window:
                out[key] = [[e[0], e[1], e[2], e[4]] for e in window]
        return {'now': int(now), 'items': out, 'version': self.version}  # La web pide recargar si cambia

    def schedule(self, key, now=None):
        now = now or time.time()
        with self._lock:
            events = self.epg.get(key) or []
        return [{'s': e[0], 'e': e[1], 't': e[2], 'd': e[3], 'g': e[4], 'img': e[5]} for e in events if e[1] > now - EPG_PAST]

    def own_status(self, own):
        """Listas propias para la web, con n (canales o emisoras que se ven; None si aún no se ha
        descargado) y error (por qué no se ha podido descargar)."""
        return [dict(item, n=self.list_counts.get(o.name, 0) if o.key in self.lists else None, error=self.list_errors.get(o.key, ''))
                for o, item in zip(own, own_json(own))]

    def status(self):
        return {
            'channels': len(self.channels), 'radio': self.radio_count, 'epgChannels': len(self.epg), 'listsUpdated': int(self.lists_updated),
            'epgUpdated': int(self.epg_updated), 'busy': self.busy, 'checking': False, 'epgLoading': self.epg_loading,
            'checkAlive': 0, 'checkTotal': 0, 'healthUpdated': 0, 'error': self.error, 'offline': self.offline, 'refreshHours': self.refresh_hours,
            'version': self.version,
        }
