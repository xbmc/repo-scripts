# -*- coding: utf-8 -*-
#
#      Copyright (C) 2014 Tommy Winther
#      http://tommy.winther.nu
#
#      Modified for FTV Guide (09/2014 onwards)
#      by Thomas Geppert [bluezed] - bluezed.apps@gmail.com
#
#      Modified for TV Guide Fullscren (2016)
#      by primaeval - primaeval.dev@gmail.com
#
#  This Program is free software; you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 2, or (at your option)
#  any later version.
#
#  This Program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this Program; see the file LICENSE.txt.  If not, write to
#  the Free Software Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.
#  http://www.gnu.org/copyleft/gpl.html
#
import xbmc, xbmcvfs
try:
    from configparser import ConfigParser
except ImportError:
    from ConfigParser import ConfigParser

import os
import xbmcaddon

translatePath = xbmcvfs.translatePath

adon    = 'script.ivueguide'


def config_parse():
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    ini_path = translatePath(os.path.join('special://profile', 'addon_data', adon, 'addons.ini'))
    try:config.read(ini_path, 'utf-8-sig')
    except: config.read(ini_path)
    return config


class StreamsService(object):
    def __init__(self, addon):
        self.addonsParser = config_parse() 

    def getAddons(self):
        return self.addonsParser.sections()

    def getAddonStreams(self, id):
        if id:
            return self.addonsParser.items(id)

    def detectStream(self, channel):
        exact_matches = []
        for id in self.getAddons():
            try:
                xbmcaddon.Addon(id)
            except Exception:
                continue # ignore addons that are not installed

            for label, stream in self.getAddonStreams(id):
                if type(stream) is list:
                    stream = stream[0]

                exact_label = (label.lower()).replace(' fhd','').replace(' hd','').replace(' uhd','').replace(' sd','').replace(' 4k','').replace('fhd','').replace('hd','').replace('uhd','').replace('sd','').replace('4k','')

                if exact_label.lower() == str(channel.title).lower().replace(':',''):
                    exact_matches.append((id, label, stream))

        return exact_matches