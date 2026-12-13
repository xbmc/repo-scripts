# -*- coding: utf-8 -*-
# License: GPL v.3 https://www.gnu.org/copyleft/gpl.html
import xbmc


class SettingAction:
    """Builtin of a setting definition. Actions without a condition always run.

    Buttons give it to the skin as an onclick while the script runs it for other controls.
    """

    def __init__(self, meta):
        self.meta = meta

    @property
    def action(self):
        return self.meta['action']

    @property
    def condition(self):
        return self.meta.get('condition', '')

    @property
    def is_active(self):
        return not self.condition or xbmc.getCondVisibility(self.condition)

    @property
    def override(self):
        attrib = {'condition': self.condition} if self.condition else {}
        return ('onclick', self.action, attrib)

    def run(self):
        # Waiting runs the actions in order, so an action such as a skin reload runs after the changes before it.
        xbmc.executebuiltin(self.action, True)


class SettingActions:
    """Builtins of a setting definition, run as Kodi runs onclicks: every condition is checked before any action runs.

    Checking each condition after the earlier actions ran would let a set of conditional actions that step a value
    through its options run them all, such as 32 to 48, then 48 to 64, then 64 back to 32.
    """

    def __init__(self, metas):
        self.actions = [SettingAction(meta) for meta in metas]

    @property
    def overrides(self):
        return [action.override for action in self.actions]

    @property
    def active_actions(self):
        return [action for action in self.actions if action.is_active]

    def run(self):
        for action in self.active_actions:
            action.run()
