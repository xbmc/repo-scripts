# screensaver.kaster

A chromecast-like screensaver for Kodi

![logo](https://github.com/guss77/screensaver.kaster/raw/master/resources/images/icon.png)

Display beautiful pictures originally from the Chromecast screensaver, your own photos or from other online resources.

Supports:

 - Photographs from a local disk folder.
 - A curated list of original Chromecast screensaver photos from Google.
 - A set of current photos available from Chromecast Ambient Home Page.
 - Unsplash.com's random/new photos.
 - Custom online sources you can configure yourself.

### Screenshots

![screen1](https://github.com/guss77/screensaver.kaster/raw/master/resources/images/screenshot-1.png)

![screen2](https://github.com/guss77/screensaver.kaster/raw/master/resources/images/screenshot-2.png)

![screen3](https://github.com/guss77/screensaver.kaster/raw/master/resources/images/screenshot-3.png)

![screen4](https://github.com/guss77/screensaver.kaster/raw/master/resources/images/screenshot-4.png)


## Support for Unsplash Photos

Loading photos from Unsplash is optional and requires a user-provided Unsplash API key - as completely anonymous access is not allowed by Unsplash.

To enable the Unsplash data source - register for an Unsplash user account (it is free) and login, then go to [the Unsplash Applications page](https://unsplash.com/oauth/applications) and click on "New Application", then check all the boxes and accept the terms for the API usage, finally - in the dialog that opens - type in a name (could be "Kaster") and description (possibly "Kaster Screensaver") and approve. In the page that opens, scroll down to the "Keys" section and copy the "Access Key" and input that into the "Unsplash API Key" field in the Kaster settings dialog.

The "Unsplash Application" can remain in the starting "Demo mode" - which would have enough capacity for a single Kodi installation with Kaster, or even a few more.

## Support for Additional Custom Online Sources

You can host your own online Kaster-compatible image sources if you wish - all it takes is to have public URLs for some images you want to show (i.e. can be accessed online without authentication) and create a JSON file that lists those URLs, then publish it online so that Kaster can download periodically.

The Kaster JSON file format is basically a JSON array or objects, where each contains at least a `url` field and optionally either a `photographer` field, a `location` field, or both.

Example:

```json
[
  { "url": "https://example.com/photos/1.jpeg" },
  { "url": "https://example.com/photos/2.jpeg", "photographer": "John Smith" },
  { "url": "https://example.com/photos/3.jpeg", "location": "The Grand Canyon, Arizona, US" },
  { "url": "https://example.com/photos/4.jpeg", "photographer": "Jonah Wood", "location": "The Woods" }
]
```

For an example of an online image source that features such an actively updated image list, checkout the [Chromcast Ambient scrapper Github Project](https://github.com/guss77/chromecast-ambient-scapper) that is also used internally in Kaster as the Chromecast Ambient feature.
