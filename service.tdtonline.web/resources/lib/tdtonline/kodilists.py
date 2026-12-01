"""Los canales de la web, para verlos desde el propio Kodi.

- Una lista M3U y una guía XMLTV para el cliente PVR IPTV Simple: los canales salen en TV y Radio de
  Kodi, con su parrilla de programación.
- Los menús del add-on de vídeo (plugin.py): TV, Radio, Favoritos y los grupos.

Lo mismo que se ve en la web: los grupos ocultos no salen (salvo los canales favoritos, que siempre
salen) y los favoritos van primero, en su orden.
"""
import time
from xml.sax.saxutils import escape, quoteattr

FAVORITES = 'Favoritos'


def group_visible(group, prefs, radio):
    """Como groupVisible de app.js: lo que ha elegido el usuario o, si no, lo de por defecto."""
    pref = prefs.get(('radio:' if radio else '') + group.get('n', ''))
    return pref if isinstance(pref, bool) else group.get('d') != 0


def visible_channels(data, prefs, favorites, radio):
    """[(canal, nombre del grupo, favorito)] en el orden de la web: favoritos y después los grupos visibles."""
    groups = data.get('groups') or []
    channels = data.get('channels') or []
    by_id = {c['id']: c for c in channels}

    def group_name(channel):
        index = channel.get('g')
        return groups[index].get('n', '') if isinstance(index, int) and 0 <= index < len(groups) else ''

    fav_ids = [i for i in favorites if i in by_id]
    fav_set = set(fav_ids)
    out = [(by_id[i], group_name(by_id[i]), True) for i in fav_ids]
    shown = [i for i, g in enumerate(groups) if group_visible(g, prefs, radio)]
    for index in shown:
        for channel in channels:
            if channel.get('g') == index and channel['id'] not in fav_set:
                out.append((channel, groups[index].get('n', ''), False))
    return out


def first_target(channel, sources, target_for):
    """La dirección para Kodi de la primera emisión del canal que Kodi puede abrir, o None."""
    for src in channel.get('src') or ():
        source = sources.get(src.get('id'))
        target = target_for(source) if source else None
        if target:
            return target
    return None


def _attr(value):
    return (value or '').replace('"', "'").replace('\n', ' ').strip()


def build_m3u(tv, radio, sources, target_for):
    """Lista M3U para IPTV Simple. tv y radio: lo que da visible_channels.

    Cada canal lleva su grupo (y Favoritos, separado por «;», si lo es), su logo, su id de la guía y
    un número: primero los favoritos de TV, después la TV y luego la radio, como en la web.
    """
    lines = ['#EXTM3U']
    number = 0
    for items, is_radio in ((tv, False), (radio, True)):
        for channel, group, favorite in items:
            target = first_target(channel, sources, target_for)
            if not target:
                continue
            number += 1
            groups = [g for g in (FAVORITES if favorite else '', group) if g]
            attrs = ['tvg-chno="{}"'.format(number), 'tvg-name="{}"'.format(_attr(channel.get('n')))]
            if channel.get('epg'):
                attrs.append('tvg-id="{}"'.format(_attr(channel['epg'])))
            if channel.get('logo'):
                attrs.append('tvg-logo="{}"'.format(_attr(channel['logo'])))
            if groups:
                attrs.append('group-title="{}"'.format(_attr(';'.join(groups))))
            if is_radio:
                attrs.append('radio="true"')
            lines.append('#EXTINF:-1 {},{}'.format(' '.join(attrs), _attr(channel.get('n'))))
            lines.append(target)
    return '\n'.join(lines) + '\n'


def xmltv_time(stamp):
    return time.strftime('%Y%m%d%H%M%S +0000', time.gmtime(stamp))


def build_xmltv(channels, epg):
    """Guía XMLTV con la programación de los canales que la tienen. channels: [canal] (con epg, n, logo).

    epg: id de la guía -> [(inicio, fin, título, sinopsis, género, imagen)], como en Guide.
    """
    seen = {}
    for channel in channels:
        key = channel.get('epg')
        if key and key in epg and key not in seen:
            seen[key] = channel
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<tv generator-info-name="TDT Online">']
    for key, channel in seen.items():
        out.append('<channel id={}><display-name>{}</display-name>{}</channel>'.format(
            quoteattr(key), escape(channel.get('n') or key),
            '<icon src={}/>'.format(quoteattr(channel['logo'])) if channel.get('logo') else ''))
    for key in seen:
        for start, stop, title, desc, genre, image in epg[key]:
            parts = ['<programme start="{}" stop="{}" channel={}>'.format(xmltv_time(start), xmltv_time(stop), quoteattr(key)),
                     '<title>{}</title>'.format(escape(title or ''))]
            if desc:
                parts.append('<desc>{}</desc>'.format(escape(desc)))
            if genre:
                parts.append('<category>{}</category>'.format(escape(genre)))
            if image:
                parts.append('<icon src={}/>'.format(quoteattr(image)))
            parts.append('</programme>')
            out.append(''.join(parts))
    out.append('</tv>')
    return '\n'.join(out).encode('utf-8')
