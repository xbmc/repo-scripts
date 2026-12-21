"""Translated text for the helper's own messages (ids 32000-32999 live in resource.images.madnox.strings)."""
import xbmc
import xbmcaddon
import xbmcgui


def T(string_id, *args):
    """Text in the user's language, with {0} {1} filled in. A broken placeholder never stops the script."""
    text = xbmcaddon.Addon('resource.images.madnox.strings').getLocalizedString(string_id)
    if not args:
        return text
    try:
        return text.format(*args)
    except (IndexError, KeyError, ValueError):
        return '%s (%s)' % (text, ', '.join(str(a) for a in args))


def S(string_id):
    """Text from the skin (31000-31999) or from Kodi itself."""
    return xbmc.getLocalizedString(string_id)


def toast(heading, message, time_ms=5000, error=False):
    """Pop-up message. Not the Notification() builtin: a comma in a translation would cut the text there."""
    icon = xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification(heading, message, icon, time_ms)
