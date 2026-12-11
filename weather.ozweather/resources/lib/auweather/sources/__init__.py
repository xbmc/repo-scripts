# -*- coding: utf-8 -*-
"""
The weather data sources.  Each is a module with:

    SOURCE_ID, NAME, ATTRIBUTION
    PROVIDES - the result sections it can fill (see models.SECTIONS)
    fetch(ctx, sections) -> {section: data} for the sections it managed (raise if it can't do anything at all)
"""

from . import arpansa, bom_classic, bom_ftp, bom_new, open_meteo

SOURCES = {module.SOURCE_ID: module for module in (bom_new, bom_classic, bom_ftp, open_meteo, arpansa)}
