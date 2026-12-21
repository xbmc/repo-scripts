import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import json
import os
import re

# Kodi log viewer + System tile count (Event Log page > "Kodi log" pill).
# Window = Custom_1138_KodiLog.xml opened as a WindowXML over the Event log, so Back / "Events" returns to it.
#   cmd=open   (default) the viewer
#   The Event log tile subtitle (Home property MadnoxLog.TileText) is set when the viewer loads the log;
#   the log is read only when the user opens the viewer (Kodi repo review, 2026-12-16).
#   cmd=notify_on  Event log hint: switch on Kodi's event + notification logging
#   cmd=notify_off Event log pill: stop logging pop-ups again
# Lines are grouped by level + text, so a message repeated 40 times is one row with Count 40
# (Kodi's own "Skipped N duplicate messages.." lines are added to the row above).

HOME = xbmcgui.Window(10000)
MAX_ROWS = 4000  # newest grouped rows kept; a debug log can be tens of MB
LINE = re.compile(r'^\ufeff?(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\.\d+ T:\d+\s+(\w+) <(\w+)>: ?(.*)$')
SKIPPED = re.compile(r'^Skipped (\d+) duplicate messages')
SOURCE = re.compile(r'^\[([\w.\-]+)\]\s*')  # add-on lines: "[plugin.video.youtube] ..."
LEVELS = {'error': 'error', 'fatal': 'error', 'warning': 'warning', 'info': 'info', 'debug': 'debug'}

ACTION_BACK = (9, 10, 92, 110)
LIST, DETAIL = 7100, 300
BTN_EVENTS, BTN_ALL, BTN_ERRORS, BTN_WARNINGS = 101, 111, 112, 113
BTN_SESSION, BTN_REFRESH, BTN_LATEST = 121, 122, 123


def S(string_id):
    # see maintenance.S: strings added while Kodi is up are '' until a restart
    return xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id) or FALLBACK.get(string_id, '')


FALLBACK = {
    32130: '%d errors', 32131: '1 error', 32132: '%d warnings', 32133: '1 warning', 32134: 'No errors this session',
    32135: 'This session', 32136: 'Previous session', 32137: '%d lines', 32138: 'Debug logging', 32139: 'On',
    32140: 'Off', 32141: 'Started', 32142: 'No log file found', 32143: 'Notification logging is on. New alerts will be kept here.',
    32144: 'Notification logging is off. Pop-ups are no longer kept here.',
}


def log_path(previous=False):
    return xbmcvfs.translatePath('special://logpath/' + ('kodi.old.log' if previous else 'kodi.log'))


def read_lines(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read().splitlines()
    except OSError:
        return None


def parse(lines):
    """Group the log into rows: {level, time, date, src, msg, full, count}, in first-seen order."""
    rows, index, last = [], {}, None
    for line in lines:
        m = LINE.match(line)
        if not m:
            if last is not None and line.strip():
                last['full'] += '\n' + line  # traceback / continuation
            continue
        date, clock, level, _comp, msg = m.groups()
        level = LEVELS.get(level.lower(), 'info')
        skipped = SKIPPED.match(msg)
        if skipped and last is not None:
            last['count'] += int(skipped.group(1))
            continue
        key = (level, msg)
        row = index.get(key)
        if row:
            row['count'] += 1
            row['last'] = clock
        else:
            src = SOURCE.match(msg)
            row = {'level': level, 'date': date, 'time': clock, 'last': clock, 'count': 1,
                   'src': src.group(1) if src else '', 'msg': msg[src.end():].lstrip(': ') if src else msg,
                   'full': '%s %s  %s: %s' % (date, clock, level.upper(), msg)}
            index[key] = row
            rows.append(row)
        last = row
    return rows  # load() counts on all rows, then keeps the last MAX_ROWS for the list


def counts(rows):
    errors = sum(r['count'] for r in rows if r['level'] == 'error')
    warnings = sum(r['count'] for r in rows if r['level'] == 'warning')
    return errors, warnings


def plural(n, many, one):
    return S(one) if n == 1 else S(many) % n


def tile_text(errors, warnings):
    if errors:
        text = '[COLOR FFE2574C]%s[/COLOR]' % plural(errors, 32130, 32131)
        return text + ', ' + plural(warnings, 32132, 32133) if warnings else text
    if warnings:
        return '%s, [COLOR FFE0B04A]%s[/COLOR]' % (S(32134), plural(warnings, 32132, 32133))
    return S(32134)


def set_setting(setting, value):
    xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.SetSettingValue',
                                    'params': {'setting': setting, 'value': value}}))


def notify_on():
    set_setting('eventlog.enabled', True)
    set_setting('eventlog.enablednotifications', True)
    xbmcgui.Dialog().notification(xbmc.getLocalizedString(14111), S(32143), xbmcgui.NOTIFICATION_INFO, 4000)


def notify_off():
    # only the pop-up copies stop; Kodi's own events (scans, add-on updates) keep being logged
    set_setting('eventlog.enablednotifications', False)
    xbmcgui.Dialog().notification(xbmc.getLocalizedString(14111), S(32144), xbmcgui.NOTIFICATION_INFO, 4000)


def fmt_size(size):
    for unit in ('B', 'KB', 'MB'):
        if size < 1024 or unit == 'MB':
            return ('%d %s' if unit == 'B' else '%.0f %s') % (size, unit)
        size /= 1024.0


class KodiLogWindow(xbmcgui.WindowXML):
    def onInit(self):
        self.level = getattr(self, 'level', 'all')
        self.previous = getattr(self, 'previous', False)
        if not hasattr(self, 'rows'):
            self.load()
        self.fill(latest=True)

    def prop(self, name, value):
        self.setProperty(name, value)

    def load(self):
        path = log_path(self.previous)
        lines = read_lines(path)
        every = parse(lines) if lines else []
        errors, warnings = counts(every)  # counted before the cut, so early errors in a long log still count
        self.rows = every[-MAX_ROWS:]
        self.prop('Errors', str(errors))
        self.prop('Warnings', str(warnings))
        self.prop('All', str(sum(r['count'] for r in every)))
        self.prop('Lines', S(32137) % len(lines) if lines else S(32142))
        self.prop('Session', S(32136) if self.previous else S(32135))
        self.prop('File', os.path.basename(path))
        self.prop('Size', fmt_size(os.path.getsize(path)) if lines is not None else '-')
        self.prop('Debug', '%s %s' % (S(32138), S(32139) if xbmc.getCondVisibility('System.GetBool(debug.showloginfo)') else S(32140)))
        self.prop('Started', '%s %s' % (self.rows[0]['date'], self.rows[0]['time']) if self.rows else '-')
        if not self.previous:
            HOME.setProperty('MadnoxLog.TileText', tile_text(errors, warnings))

    def fill(self, latest=False):
        self.prop('Filter', self.level)
        control = self.getControl(LIST)
        control.reset()
        items = []
        for row in self.rows:
            if self.level != 'all' and row['level'] != self.level:
                continue
            item = xbmcgui.ListItem(row['msg'])
            item.setLabel2(row['time'])
            item.setProperty('Level', row['level'])
            item.setProperty('Source', row['src'])
            item.setProperty('Count', str(row['count']) if row['count'] > 1 else '')
            repeats = '\n×%d, last at %s' % (row['count'], row['last']) if row['count'] > 1 else ''
            item.setProperty('Full', row['full'] + repeats)
            items.append(item)
        control.addItems(items)
        if items and latest:
            control.selectItem(len(items) - 1)
        self.setFocusId(LIST if items else BTN_ALL)

    def onClick(self, control_id):
        if control_id == BTN_EVENTS:
            self.close()
        elif control_id in (BTN_ALL, BTN_ERRORS, BTN_WARNINGS):
            self.level = {BTN_ALL: 'all', BTN_ERRORS: 'error', BTN_WARNINGS: 'warning'}[control_id]
            self.fill(latest=True)
        elif control_id == BTN_SESSION:
            self.previous = not self.previous
            self.load()
            self.fill(latest=True)
        elif control_id == BTN_REFRESH:
            self.load()
            self.fill(latest=True)
        elif control_id == BTN_LATEST:
            control = self.getControl(LIST)
            if control.size():
                control.selectItem(control.size() - 1)
                self.setFocusId(LIST)

    def onAction(self, action):
        if action.getId() in ACTION_BACK:
            self.close()


def run(params):
    cmd = params.get('cmd', 'open')
    if cmd == 'count':
        return  # old Settings.xml onload; the log is read only when the viewer opens
    elif cmd == 'notify_on':
        notify_on()
    elif cmd == 'notify_off':
        notify_off()
    else:
        skin_path = xbmcaddon.Addon('skin.madnox').getAddonInfo('path')
        ui = KodiLogWindow('Custom_1138_KodiLog.xml', skin_path, 'default', '1080i')
        ui.doModal()
        del ui
