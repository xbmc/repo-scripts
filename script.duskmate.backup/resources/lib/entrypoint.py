"""Top-level dispatch kept deliberately small for Kodi repository review."""

from .arguments import get_params
from .duskmate_actions import dispatch
from .interactive import run


def main(argv=None):
    params = get_params(argv)
    if not dispatch(params):
        run(params)
