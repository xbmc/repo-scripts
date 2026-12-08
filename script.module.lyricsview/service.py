"""Entry point of the service that shows lyrics automatically; the code is
in resources/lib/autoshow.py."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))
from autoshow import main  # noqa: E402

main()
