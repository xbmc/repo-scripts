import json
import os
import re

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

# Help window (user guide, 2026-11-10). action=help [chapter=<id>] [section=<n, 0-based>]
# Window = Custom_1142_Help.xml (Classic / Modern by Skin.HasSetting(SettingsModern), like the other settings screens).
# Data = resources/help/<lang>/help.json (screenshots: resource.images.skin.madnox/resources/help/<lang>/), built OUTSIDE Kodi by the handoff tool docs/tools/build_help.py from the
# Markdown guide. Nothing here parses Markdown; the text is already Kodi formatting.
#   List 7200 = chapters; the open chapter shows its sections under it. The right side reads the focused item's
#   properties (Title, Text, Image, Where, Chapter), so moving through the list needs no script call.
#   Search (button 201) = keyboard -> matching sections in the same list; Back leaves the search, then the window.
#   {ACCENT} in the text = the skin highlight colour (window property Accent, set by the window's onload).
#   [[piers]]..[[/lane]] / [[omega]]..[[/lane]] = lane blocks: only the running Kodi's block is kept.
#   chapters with kids: hide are left out while Kids mode is on.

ACTION_BACK = (9, 10, 92, 110)
LIST, TEXT_SCROLL = 7200, 61
SEARCH = (201, 202)  # Classic / Modern search button
ADDON = xbmcaddon.Addon('script.skin.madnox')
FALLBACK = {32427: 'Search the guide', 32428: 'Where'}


def S(string_id):
    return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id) or FALLBACK.get(string_id, '')


def L(string_id):
    return xbmc.getLocalizedString(string_id)


def help_folder():
    base = os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo('path')), 'resources', 'help')
    lang = xbmc.getLanguage(xbmc.ISO_639_1) or 'en'
    folder = os.path.join(base, lang)
    return folder if os.path.isfile(os.path.join(folder, 'help.json')) else os.path.join(base, 'en')


def lane():
    try:
        return 'piers' if int(xbmc.getInfoLabel('System.BuildVersion').split('.')[0]) >= 22 else 'omega'
    except ValueError:
        return 'piers'


def keep_lane(text, mine, tools=False):
    """[[piers]] / [[omega]] blocks: keep the running lane's. [[tools]] blocks: keep only with Madnox Tools on."""
    def block(m):
        if m.group(1) == 'tools':
            # written as "line[[tools]][CR]more[[/lane]]": kept = the block with its own line breaks, minus the markers
            return m.group(0)[len('[[tools]]'):-len('[[/lane]]')] if tools else ''
        return m.group(2) if m.group(1) == mine else ''
    text = re.sub(r'\[\[(piers|omega|tools)\]\](?:\[CR\])?(.*?)(?:\[CR\])?\[\[/lane\]\]', block, text, flags=re.S)
    return re.sub(r'(\[CR\]){3,}', '[CR][CR]', text).strip()


def plain_text(text):
    text = re.sub(r'\[/?(B|I|COLOR[^\]]*|CR)\]', ' ', text)
    return ' '.join(text.replace('•', ' ').split())


def load():
    folder = help_folder()
    try:
        with open(os.path.join(folder, 'help.json'), encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        xbmc.log('[help] cannot read help.json in %s: %s' % (folder, e), xbmc.LOGERROR)
        return [], folder
    mine, kids = lane(), xbmc.getCondVisibility('Skin.HasSetting(KidsMode)')
    tools = xbmc.getCondVisibility('System.AddonIsEnabled(script.madnox.tools)')
    chapters = []
    for ch in data.get('chapters', []):
        if ch.get('lanes', 'both') not in ('both', mine) or (kids and ch.get('kids') == 'hide'):
            continue
        # sections about the separate Madnox Tools add-on only show when it is installed and enabled
        ch['sections'] = [s for s in ch['sections'] if not s.get('needs') or
                          xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % s['needs'])]
        if not ch['sections']:
            continue
        for sec in ch['sections']:
            full = sec['text']
            sec['text'] = keep_lane(full, mine, tools)
            if sec['text'] != full:  # search only what is shown
                sec['plain'] = plain_text(sec['title'] + ' ' + sec['text'])
        chapters.append(ch)
    return chapters, folder


class HelpWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs):
        self.chapters, self.folder = load()
        self.open_ch = 0
        self.term = ''
        self.start = kwargs.get('start', (None, 0))

    def onInit(self):
        self.accent = self.getProperty('Accent') or xbmc.getInfoLabel('Window(1142).Property(Accent)') or 'FF4FC3F7'
        if not self.chapters:
            self.setProperty('Empty', '1')
            self.setFocusId(self.search_id())
            return
        ch_id, sec = self.start
        pos = 0
        for i, ch in enumerate(self.chapters):
            if ch['id'] == ch_id:
                self.open_ch = i
                pos = i + 1 + min(sec, len(ch['sections']) - 1) if len(ch['sections']) > 1 else i
                break
        self.fill(pos)

    def focus_text(self):
        if xbmc.getCondVisibility('Control.IsVisible(%d)' % TEXT_SCROLL):  # hidden when the text fits
            self.setFocusId(TEXT_SCROLL)

    def search_id(self):
        return 202 if xbmc.getCondVisibility('Skin.HasSetting(SettingsModern)') else 201

    # ---- list items --------------------------------------------------------------------------------------------
    def text(self, t):
        return t.replace('{ACCENT}', self.accent)

    def image(self, name):
        """Screenshots live in the image add-on: resource.images.skin.madnox/resources/help/<lang>/ (English fallback)."""
        if not name:
            return ''
        lang = os.path.basename(self.folder)
        for code in (lang, 'en'):
            path = 'special://home/addons/resource.images.skin.madnox/resources/help/%s/%s' % (code, name)
            if xbmcvfs.exists(path):
                return path
        return ''

    def chapter_item(self, i, ch):
        item = xbmcgui.ListItem(ch['title'])
        item.setLabel2(ch['number'])
        first = ch['sections'][0] if ch['sections'] else {}
        if len(ch['sections']) > 1 or ch['intro']:
            body = self.text(ch['intro'])
            if len(ch['sections']) > 1:
                body += ('[CR][CR]' if body else '') + '[CR]'.join('•  ' + s['title'] for s in ch['sections'])
        else:
            body = self.text(first.get('text', ''))
        item.setProperties({'Kind': 'chapter', 'Index': str(i), 'Open': 'true' if i == self.open_ch and len(ch['sections']) > 1 else '',
                            'Title': ch['title'], 'Chapter': ch['number'], 'Text': body,
                            'Image': self.image(first.get('image', '')), 'Where': first.get('where', ''),
                            'Count': str(len(ch['sections'])) if len(ch['sections']) > 1 else ''})
        return item

    def section_item(self, i, j, ch, sec, label2=''):
        item = xbmcgui.ListItem(sec['title'])
        item.setLabel2(label2)
        item.setProperties({'Kind': 'section', 'Index': str(i), 'Section': str(j), 'Title': sec['title'],
                            'Chapter': '%s  %s' % (ch['number'], ch['title']), 'Text': self.text(sec['text']),
                            'Image': self.image(sec['image']), 'Where': sec['where']})
        return item

    def fill(self, pos=0):
        """Chapters, with the open chapter's sections under it (a one-section chapter shows no sub-rows)."""
        self.term = ''
        self.clearProperty('Search')
        self.clearProperty('Results')
        items = []
        for i, ch in enumerate(self.chapters):
            items.append(self.chapter_item(i, ch))
            if i == self.open_ch and len(ch['sections']) > 1:
                items += [self.section_item(i, j, ch, s) for j, s in enumerate(ch['sections'])]
        self.show(items, pos)

    def show(self, items, pos):
        control = self.getControl(LIST)
        control.reset()
        control.addItems(items)
        if items:
            self.setFocusId(LIST)
            xbmc.sleep(50)  # selectItem right after addItems in onInit is ignored until the list has laid out
            control.selectItem(max(0, min(pos, len(items) - 1)))
        else:
            self.setFocusId(self.search_id())

    # ---- search ------------------------------------------------------------------------------------------------
    def search(self):
        term = xbmcgui.Dialog().input(S(32427), self.term).strip()
        if not term:
            return
        words = term.lower().split()
        hits = []
        for i, ch in enumerate(self.chapters):
            for j, sec in enumerate(ch['sections']):
                hay = sec['plain'].lower()
                found = [re.search(r'\b' + re.escape(w), hay) for w in words]  # word starts: pin, not sPINning
                if all(found):
                    title_hit = all(re.search(r'\b' + re.escape(w), sec['title'].lower()) for w in words)
                    at = found[0].start()
                    snippet = sec['plain'][max(0, at - 30):at + 60].strip() if at >= 0 else ''
                    hits.append((not title_hit, i, j, ch, sec, '…%s…' % snippet if snippet else ch['title']))
        hits.sort(key=lambda h: (h[0], h[1], h[2]))  # title matches first, then guide order
        self.term = term
        self.setProperty('Search', term)
        self.setProperty('Results', '%s: %d' % (L(283), len(hits)) if hits else L(284))
        self.show([self.section_item(i, j, ch, sec, '%s  ·  %s' % (ch['title'], snip))
                   for _t, i, j, ch, sec, snip in hits], 0)

    # ---- events ------------------------------------------------------------------------------------------------
    def onClick(self, control_id):
        if control_id in SEARCH:
            self.search()
        elif control_id == LIST:
            item = self.getControl(LIST).getSelectedItem()
            i = int(item.getProperty('Index'))
            if item.getProperty('Kind') == 'chapter':
                if self.open_ch == i and len(self.chapters[i]['sections']) > 1:
                    self.focus_text()
                    return
                self.open_ch = i
                self.fill(i)
            elif self.term:  # a search hit: open its chapter at that section
                self.open_ch = i
                sec = int(item.getProperty('Section'))
                # a one-section chapter has no sub-rows, so its own row is the target (same rule as onInit)
                self.fill(i + 1 + sec if len(self.chapters[i]['sections']) > 1 else i)
            else:
                self.focus_text()

    def onAction(self, action):
        if action.getId() in ACTION_BACK:
            if self.getFocusId() == TEXT_SCROLL:
                self.setFocusId(LIST)
            elif self.term:
                self.fill(self.open_ch)
            else:
                self.close()


def run(params):
    try:
        section = int(params.get('section', 0))
    except ValueError:
        section = 0
    skin_path = xbmcaddon.Addon('skin.madnox').getAddonInfo('path')
    ui = HelpWindow('Custom_1142_Help.xml', skin_path, 'default', '1080i', start=(params.get('chapter'), section))
    ui.doModal()
    del ui
