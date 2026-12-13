"""Entry point of the lyrics add-on (xbmc.python.lyrics); the code is in
resources/lib/lyricsprovider.py."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))
from lyricsprovider import main  # noqa: E402

main()
