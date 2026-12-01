import sys
from lib.utils import *


if ( __name__ == "__main__" ):
    # run as service
    from lib import lastfm
    log('script version %s started' % ADDONVERSION)
    lastfm.Main()
log('script stopped')
