Kodi OzWeather
===================================

`weather.ozweather`

[!["Buy Me A Coffee"](https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png)](https://www.buymeacoffee.com/bossanova808) 

Script for Kodi for high quality Australian weather data sourced directly from the BOM.  

Available from the Kodi official repository (i.e. don't install from here - just go to Add-ons -> Get Add-ons -> Weather -> OzWeather)

Retrieves BOM data including current conditions, 7-day forecast, and animated radar images.

Weather data comes from the first of these that works (for each part of the data - current observations, forecast and warnings - separately):

1. The BOM's new API (as used by the BOM website)
2. The BOM's classic API (blocked by the BOM since December 2026, but kept in case it returns)
3. The BOM's FTP products (current observations, 7-day town forecasts, extended forecasts, fire danger and UV)
4. [Open-Meteo](https://open-meteo.com/) (weather data by Open-Meteo.com, CC BY 4.0) - only if none of the BOM's sources are available

When a fallback is in use, a note (e.g. `(via BOM FTP)`, or `(observations via BOM FTP)`) is available to skins as `WeatherSourceNote`, and shown under the radar by the OzWeather skin files.  A specific source can be forced in the Troubleshooting settings.

Script works fine stand-alone for standard high quality Australian weather data, but you need to make skin changes for the best bit, which is the animated BOM radar support.  See the Kodi [wiki page](http://wiki.xbmc.org/index.php?title=Add-on:OzWeather) for full details and links to a tool to make this very easy (or the actual modified skin files, if you wish to do this manually).

Contributions of skin files for other skins gratefully accepted....just message me on the forums with your skin files.

Support is via the [forum thread](<https://forum.kodi.tv/showthread.php?tid=116905>), or open an issue here.



