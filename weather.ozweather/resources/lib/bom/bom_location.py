import sys
import xbmc
import xbmcgui

# Allow for unit testing this file (remember to install kodistubs!)
# This brings this addon's resources, and bossanova808 module stuff into scope
# (only when running this module *outside* of Kodi)
if not xbmc.getUserAgent():
    sys.path.insert(0, '../../..')
    sys.path.insert(0, '../../../../script.module.bossanova808/resources/lib')

from resources.lib.bom.bom_radar import closest_radar_to_lat_lon
from resources.lib.weather_data import search_locations
from resources.lib.location_settings import LocationSettings
from bossanova808.constants import ADDON, ADDON_NAME, TRANSLATE
from bossanova808.logger import Logger


def get_places_for(text):
    """
    Places matching the given text (from the BOM's new API, else the classic API, else Open-Meteo's geocoding)
    Each is a dict with the display name (e.g. 'Ascot Vale, VIC 3032 (o2141205888)'), BOM place ID (new API) or
    geohash (classic API), latitude & longitude
    """
    places = []
    for place in search_locations(text):
        if place.get('latitude') is None or place.get('longitude') is None:
            continue
        place_id = place.get('bom_place_id') or ""
        geohash = place.get('geohash') or ""
        postcode = f" {place['postcode']}" if place.get('postcode') else ""
        identifier = f" ({place_id or geohash})" if (place_id or geohash) else ""
        places.append({
            'name': f"{place.get('name')}, {place.get('state') or ''}{postcode}{identifier}",
            'place_id': place_id,
            'geohash': geohash,
            'latitude': place['latitude'],
            'longitude': place['longitude'],
        })
    return places


def find_bom_location():
    """
    Find BOM locations when the user inputs a postcode or suburb
    Searches with the BOM's new API (or the classic API, or Open-Meteo, if it fails), and saves the chosen result,
    e.g. 'Ascot Vale, VIC (o2141205888)' with its place ID (new API) or geohash (classic API), latitude & longitude
    """
    keyboard = xbmc.Keyboard('', TRANSLATE(32195), False)
    keyboard.doModal()

    if keyboard.isConfirmed() and keyboard.getText() != '':
        text = keyboard.getText()

        Logger.info("Doing locations search for " + text)
        try:
            places = get_places_for(text)
        except Exception as inst:
            Logger.error(f'Error searching for locations matching {text}: {inst}')
            places = []

        # Now get them to choose an actual location from the returned matched
        dialog = xbmcgui.Dialog()

        # None  found?
        if not places:
            dialog.ok(ADDON_NAME, xbmc.getLocalizedString(284))
        # Show the list, let the user choose
        else:
            selected = dialog.select(xbmc.getLocalizedString(396), [place['name'] for place in places])
            if selected != -1:
                place = places[selected]
                Logger.info(f'Chosen location: {place}')

                # Save the location, its place ID or geohash, latitude and longitude, and forget any details cached for the previous location
                location = LocationSettings(sys.argv[1][-1])
                location.clear_cache()
                ADDON.setSetting(sys.argv[1] + 'BOM', place['name'])
                ADDON.setSetting(sys.argv[1] + 'BOMPlaceID', place['place_id'])
                ADDON.setSetting(sys.argv[1] + 'BOMGeoHash', place['geohash'])
                ADDON.setSetting(sys.argv[1] + 'Lat', str(place['latitude']))
                ADDON.setSetting(sys.argv[1] + 'Lon', str(place['longitude']))
                # Use the lat, long to find the closest radar
                radar = closest_radar_to_lat_lon((place['latitude'], place['longitude']))
                Logger.info(f'Closest radar found: {radar}')
                ADDON.setSetting('Radar' + sys.argv[1][-1] + 'Lat', str(radar[0]))
                ADDON.setSetting('Radar' + sys.argv[1][-1] + 'Lon', str(radar[1]))
                ADDON.setSetting(sys.argv[1] + 'ClosestRadar', f'{radar[2]} - {radar[3]}')


###########################################################
# MAIN (only for unit testing outside Kodi)

if __name__ == "__main__":

    places_to_test = ['3032', 'ascot vale', 'MYRTLE BANK', 'no_results']
    for place in places_to_test:
        Logger.info(f'Testing location term "{place}"')
        get_places_for(place)
        Logger.info('')
