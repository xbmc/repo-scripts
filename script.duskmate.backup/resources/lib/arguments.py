"""Argument parsing shared by Kodi RunScript and Addons.ExecuteAddon calls."""

import sys
import urllib.parse


def get_params(argv=None):
    params = {}
    for argument in sys.argv if argv is None else argv:
        value = argument[1:] if argument.startswith("?") else argument
        if "=" not in value:
            continue
        # A caller may pass one query string or one key=value argument at a
        # time. Never log the result: it can contain a signed URL or key.
        for key, parsed_value in urllib.parse.parse_qsl(value, keep_blank_values=True):
            params[key] = parsed_value
    return params
