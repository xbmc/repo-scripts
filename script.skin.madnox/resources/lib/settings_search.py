import re
import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

# Settings search (2026-11-05, handoff open item 12). action=settings_search
# Type a word -> every Skin settings control whose name or help text matches -> Select jumps there
# (category list 7000 -> page grouplist 70xx -> the control). The index is read from the live skin XML on
# each run, so it can never go stale and each lane indexes its own files. Phase 1 = the 9 Skin settings pages;
# pages inside dialog 1111 (Cinema mode, Maintenance...) are found through the button that opens them.

LIST = 7000
INTERACTIVE = ('button', 'radiobutton', 'togglebutton', 'edit', 'spincontrolex', 'sliderex', 'colorbutton')
PILL_INCLUDES = ('SettingsAddonPill',)  # page includes whose params carry a real button (id + label)
TAG = '[settings_search]'

FALLBACK = {
    32145: 'Search settings', 32146: 'No settings match "%s"', 32147: '%d settings match "%s"',
    32148: 'Hidden until the setting it depends on is turned on',
}


def S(string_id):
    return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id) or FALLBACK.get(string_id, '')


def log(msg):
    xbmc.log('%s %s' % (TAG, msg), xbmc.LOGINFO)


def _addon_string(m):
    try:
        return xbmcaddon.Addon(m.group(1)).getLocalizedString(int(m.group(2)))
    except Exception:
        return ''


def clean(text):
    """$LOCALIZE / $ADDON -> text; drop $VAR/$INFO/$PARAM/$EXP, [COLOR] tags and < > arrows."""
    if not text:
        return ''
    text = re.sub(r'\$LOCALIZE\[(\d+)\]', lambda m: xbmc.getLocalizedString(int(m.group(1))), text)
    text = re.sub(r'\$ADDON\[([\w.\-]+) (\d+)\]', _addon_string, text)
    text = re.sub(r'\$(VAR|INFO|PARAM|EXP|ESCINFO|ESCVAR)\[[^\]]*\]', '', text)
    text = re.sub(r'\[/?[A-Z]+[^\]]*\]', '', text)
    text = text.replace('&lt;', '').replace('&gt;', '').replace('<', '').replace('>', '')
    return re.sub(r'\s+', ' ', text).strip(' :-')


def _read(name):
    path = xbmcvfs.translatePath('special://skin/16x9/%s' % name)
    try:
        return ET.parse(path).getroot()
    except Exception as e:
        log('cannot read %s: %s' % (name, e))
        return None


def help_texts():
    """Control id -> help text, from SettingsDescriptionVar (Control.HasFocus(id) values)."""
    out = {}
    root = _read('Includes_Settings.xml')
    if root is None:
        return out
    # one <Page>DescriptionVar per page (GeneralDescriptionVar...), values keyed on Control.HasFocus(id)
    for var in root.iter('variable'):
        if not (var.get('name') or '').endswith('DescriptionVar'):
            continue
        for value in var.findall('value'):
            cond = value.get('condition') or ''
            ids = re.findall(r'Control\.HasFocus\((\d+)\)', cond)
            rest = re.sub(r'Control\.HasFocus\(\d+\)|[\s|\[\]]', '', cond)
            if ids and not rest:  # only plain "HasFocus(a) | HasFocus(b)" conditions
                for cid in ids:
                    out.setdefault(int(cid), clean(value.text))
    return out


KEY_RE = re.compile(r'Skin\.(?:ToggleSetting|SetBool|Reset|SetString|HasSetting|String)\(\s*([\w.\-]+)', re.I)


INVERT_RE = re.compile(r'!\s*Skin\.HasSetting\(\s*([\w.\-]+)\s*\)', re.I)


def inverted_of(ctl):
    """Keys a switch shows inverted (selected = !Skin.HasSetting(key)): its On means the key is false."""
    return sorted({k.lower() for x in ctl.findall('selected') for k in INVERT_RE.findall(x.text or '')})


def toggle_of(ctl):
    """The one key a plain switch toggles (a single unconditional Skin.ToggleSetting onclick), else ''.
    Switches with side effects (reloads, other keys) return '' so Favourites jump to them instead."""
    if ctl.get('type') not in ('radiobutton', 'togglebutton'):
        return ''
    clicks = ctl.findall('onclick')
    if len(clicks) != 1 or clicks[0].get('condition'):
        return ''
    m = re.fullmatch(r'\s*Skin\.ToggleSetting\(\s*([\w.\-]+)\s*\)\s*', clicks[0].text or '', re.I)
    key = m.group(1).lower() if m else ''
    return key if key and keys_of(ctl) == [key] else ''


def keys_of(ctl):
    """Skin setting ids a control changes or shows (onclick / selected), lower case like settings.xml."""
    text = ' '.join((x.text or '') + ' ' + (x.get('condition') or '') for x in ctl if x.tag in ('onclick', 'selected'))
    return sorted({k.lower() for k in KEY_RE.findall(text)})


def build_index():
    root = _read('SkinSettings.xml')
    if root is None:
        return []
    parent = {c: p for p in root.iter() for c in p}
    helps = help_texts()

    # category list: item id -> (position, label)
    cats = {}
    for ctl in root.iter('control'):
        if ctl.get('type') == 'list' and ctl.get('id') == str(LIST):
            for pos, item in enumerate(ctl.iter('item')):
                cats[int(item.get('id'))] = (pos, clean(item.findtext('label')))
            break

    entries, seen = [], set()
    for page in root.iter('control'):
        if page.get('type') != 'grouplist':
            continue
        m = re.search(r'Container\(%d\)\.Hasfocus\((\d+)\)' % LIST, page.findtext('visible') or '', re.I)
        if not m or int(m.group(1)) not in cats:
            continue
        item_id = int(m.group(1))
        pos, cat_label = cats[item_id]
        page_id = int(page.get('id'))

        def add(cid, label, conds, keys=(), invert=(), toggle=''):
            label = clean(label)
            if not label or (page_id, cid) in seen:
                return
            seen.add((page_id, cid))
            entries.append({'id': cid, 'label': label, 'help': helps.get(cid, ''), 'page': cat_label,
                            'pos': pos, 'group': page_id, 'visible': ' + '.join('[%s]' % c for c in conds),
                            'keys': list(keys), 'invert': list(invert), 'toggle': toggle})

        for ctl in page.iter('control'):
            if ctl.get('type') not in INTERACTIVE or not (ctl.get('id') or '').isdigit():
                continue
            conds, node = [], ctl
            while node is not None and node is not page:
                conds += [v.text.strip() for v in node.findall('visible') if v.text and v.text.strip()]
                node = parent.get(node)
            add(int(ctl.get('id')), ctl.findtext('label'), conds, keys_of(ctl), inverted_of(ctl), toggle_of(ctl))

        for inc in page.iter('include'):
            if inc.get('content') not in PILL_INCLUDES:
                continue
            p = {x.get('name'): (x.text or '') for x in inc.findall('param')}
            if p.get('id', '').isdigit():
                add(int(p['id']), p.get('label'), [p['visible']] if p.get('visible') else [])
    entries += subpage_entries(root, cats, parent, helps)
    log('indexed %d settings' % len(entries))
    return entries


# ---- dialog 1111 sub-pages (Cinema mode, Trailers, Maintenance, Top bar...) ------------------------------------
# A Skin settings button sets Window(home).Property(CustomSelectGroup|CustomSelectPage) and opens 1111, whose
# <include condition="String.IsEqual(Window(home).Property(...),X)"> picks the page. We index the controls of that
# include and open it by replaying the button's own onclicks, so the opening logic stays the skin's.

SUBPAGE = 1111
PROP_RE = re.compile(r'SetProperty\((CustomSelectGroup|CustomSelectPage),(.*?),home\)', re.I)
COND_RE = re.compile(r'String\.IsEqual\(Window\(home\)\.Property\((CustomSelectGroup|CustomSelectPage)\),(.*)\)\s*$', re.I)


def include_defs():
    defs = {}
    folder = xbmcvfs.translatePath('special://skin/16x9/')
    _dirs, files = xbmcvfs.listdir(folder)
    for name in files:
        if name.lower().startswith('includes') and name.lower().endswith('.xml'):
            root = _read(name)
            if root is None:
                continue
            for inc in root.findall('include'):
                if inc.get('name'):
                    defs.setdefault(inc.get('name'), inc)
    return defs


def _controls(node, defs, depth=0):
    """Interactive controls under node, following plain <include>name</include> one level at a time."""
    out = []
    for child in node:
        if child.tag == 'control':
            if child.get('type') in INTERACTIVE and (child.get('id') or '').isdigit():
                out.append(child)
            out += _controls(child, defs, depth)
        elif child.tag == 'include' and depth < 4:
            name = child.get('content') or (child.text or '').strip()
            if name in defs and not child.get('content'):
                out += _controls(defs[name], defs, depth + 1)
    return out


def subpage_entries(root, cats, parent, helps):
    dialog = _read('Custom_%d_CustomSelectGrouplist.xml' % SUBPAGE)
    if dialog is None:
        return []
    pages = {}  # (prop, resolved value) -> include name
    for inc in dialog.iter('include'):
        m = COND_RE.match(inc.get('condition') or '')
        if m and inc.text and inc.text.strip():
            pages[(m.group(1).lower(), clean(m.group(2)).lower())] = inc.text.strip()
    if not pages:
        return []
    defs = include_defs()
    out = []
    for page in root.iter('control'):
        if page.get('type') != 'grouplist':
            continue
        m = re.search(r'Container\(%d\)\.Hasfocus\((\d+)\)' % LIST, page.findtext('visible') or '', re.I)
        if not m or int(m.group(1)) not in cats:
            continue
        pos, cat_label = cats[int(m.group(1))]
        for btn in page.iter('control'):
            clicks = [(c.get('condition') or '', (c.text or '').strip()) for c in btn.findall('onclick')]
            if not any('activatewindow(%d)' % SUBPAGE in t.lower() for _c, t in clicks):
                continue
            target = None
            for _c, t in clicks:
                pm = PROP_RE.search(t)
                if pm:
                    target = pages.get((pm.group(1).lower(), clean(pm.group(2)).lower())) or target
            if not target or target not in defs:
                continue
            via = clean(btn.findtext('label'))
            for ctl in _controls(defs[target], defs):
                label = clean(ctl.findtext('label'))
                if not label:
                    continue
                conds = [v.text.strip() for v in ctl.findall('visible') if v.text and v.text.strip()]
                # No help line: pop-up pages (dialog 1111) reuse control ids such as 102-105, so the Skin settings
                # help keyed on those ids belongs to other rows (e.g. Top bar > Now playing showed General's Reset help).
                out.append({'id': int(ctl.get('id')), 'label': label, 'help': '',
                            'page': '%s > %s' % (cat_label, via), 'pos': pos, 'group': SUBPAGE,
                            'visible': ' + '.join('[%s]' % c for c in conds), 'open': clicks,
                            'keys': keys_of(ctl), 'invert': inverted_of(ctl), 'toggle': toggle_of(ctl)})
    return out


def search(entries, text):
    words = [w for w in text.lower().split() if w]
    hits = []
    for e in entries:
        hay = ('%s %s %s' % (e['label'], e['help'], e['page'])).lower()
        if all(w in hay for w in words):
            # name matches first, then help-only matches; keep page order inside each group
            rank = 0 if all(w in e['label'].lower() for w in words) else 1
            hits.append((rank, e['pos'], e))
    return [h[2] for h in sorted(hits, key=lambda h: (h[0], h[1]))]


def is_visible(e):
    if not e['visible'] or '$' in e['visible']:
        return True  # $EXP/$VAR/$PARAM only resolve inside the skin; Python logs a parse error for them
    try:
        return bool(xbmc.getCondVisibility(e['visible']))
    except Exception:
        return True


def _wait(cond, timeout=3.0):
    monitor = xbmc.Monitor()
    waited = 0.0
    while waited < timeout:
        if xbmc.getCondVisibility(cond):
            return True
        if monitor.waitForAbort(0.05):
            return False
        waited += 0.05
    return False


def jump(e, visible):
    if e.get('open'):
        return jump_subpage(e, visible)
    close_subpage()  # a 1111 page on top would keep focus off the Skin settings controls
    if not xbmc.getCondVisibility('Window.IsActive(skinsettings)'):
        xbmc.executebuiltin('ActivateWindow(SkinSettings)')
        _wait('Window.IsActive(skinsettings)')
        xbmc.sleep(200)
    xbmc.executebuiltin('SetFocus(%d,%d,absolute)' % (LIST, e['pos']))
    _wait('Control.IsVisible(%d)' % e['group'], 1.5)
    target = e['id'] if visible else e['group']
    # Kodi 22 RC1 can drop a SetFocus sent in the same frame the page appears: retry until it sticks
    for _ in range(6):
        xbmc.executebuiltin('SetFocus(%d)' % target)
        if _wait('Control.HasFocus(%d)' % target, 0.3):
            break
    if not visible:
        xbmcgui.Dialog().notification(e['label'], S(32148), xbmcgui.NOTIFICATION_INFO, 4000)


def expand(action):
    """Fill in what the skin fills in at click time: executebuiltin() leaves $LOCALIZE/$ADDON/$INFO literal."""
    action = re.sub(r'\$LOCALIZE\[(\d+)\]', lambda m: xbmc.getLocalizedString(int(m.group(1))), action)
    action = re.sub(r'\$ADDON\[([\w.\-]+) (\d+)\]', _addon_string, action)
    return re.sub(r'\$INFO\[([^\]]+)\]', lambda m: xbmc.getInfoLabel(m.group(1)), action)


def close_subpage():
    if xbmc.getCondVisibility('Window.IsActive(%d)' % SUBPAGE):
        xbmc.executebuiltin('Dialog.Close(%d,true)' % SUBPAGE)
        _wait('!Window.IsActive(%d)' % SUBPAGE, 2.0)
        xbmc.sleep(150)


def jump_subpage(e, visible):
    # 1111 picks its page only when it opens (include conditions), so a page already showing must close first
    close_subpage()
    if not xbmc.getCondVisibility('Window.IsActive(skinsettings)'):
        xbmc.executebuiltin('ActivateWindow(SkinSettings)')
        _wait('Window.IsActive(skinsettings)')
    # replay the opening button (its conditions are checked now, the same moment a click would)
    for cond, action in e['open']:
        if not cond or xbmc.getCondVisibility(cond):
            xbmc.executebuiltin(expand(action))
    if not _wait('Window.IsActive(%d)' % SUBPAGE, 4.0):
        log('page did not open for %s' % e['label'])
        return
    if visible:
        # the page's own scan (RunScript in the button) and the open animation can eat early SetFocus calls
        _wait('Control.IsVisible(%d)' % e['id'], 3.0)
        ok = False
        for _ in range(16):
            xbmc.executebuiltin('SetFocus(%d)' % e['id'])
            if _wait('Control.HasFocus(%d)' % e['id'], 0.3):
                ok = True
                break
        log('focus %d (%s): %s' % (e['id'], e['label'], 'ok' if ok else 'FAILED'))
    else:
        xbmcgui.Dialog().notification(e['label'], S(32148), xbmcgui.NOTIFICATION_INFO, 4000)


def run(params=None):
    # optional: query=<words> skips the keyboard, pick=<n> (1-based) jumps to that hit without the list
    params = params or {}
    text = params.get('query', '').strip().strip('"') or xbmcgui.Dialog().input(S(32145), type=xbmcgui.INPUT_ALPHANUM).strip()
    if not text:
        return
    entries = build_index()
    hits = search(entries, text)
    log('%d hits' % len(hits))  # never the typed words
    if hits and params.get('pick', '').isdigit() and 0 < int(params['pick']) <= len(hits):
        e = hits[int(params['pick']) - 1]
        jump(e, is_visible(e))
        return
    if not hits:
        xbmcgui.Dialog().notification(S(32145), S(32146) % text, xbmcgui.NOTIFICATION_INFO, 3000)
        return
    from resources.lib import favourites
    favs = favourites.load()
    items, shown = [], []
    for e in hits:
        visible = is_visible(e)
        li = xbmcgui.ListItem(e['label'] if visible else '[COLOR grey]%s[/COLOR]' % e['label'])
        if favourites.find(favs, e) >= 0:  # the dialog font has no star glyph: the skin's star image in the icon slot
            li.setArt({'icon': 'icons/colored/star_pin.png'})
        path = e['page'] + ('  -  ' + e['help'] if e['help'] else '')
        li.setLabel2(path if visible else '%s  -  %s' % (e['page'], S(32148)))
        items.append(li)
        shown.append((e, visible))
    pick = xbmcgui.Dialog().select(S(32147) % (len(hits), text), items, useDetails=True)
    if pick >= 0:
        if favourites.menu(shown[pick][0]):
            jump(*shown[pick])
