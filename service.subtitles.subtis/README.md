# Subtis Subtitles (Kodi)

Subtitle service add-on for Kodi that uses the [Subtis](https://subtis.io) API to search and download Spanish subtitles, by hand or, once you turn it on, automatically.

## Requirements

- Kodi 19+ (Matrix) with xbmc.python 3.0.0
- Internet connection

## Installation

1. Download the add-on ZIP (release or locally packaged).
2. In Kodi: **Add-ons** → **Install from ZIP file** → select the ZIP.
3. Wait for the success notification.

### Manual packaging (if you cloned the repo)

1. Create a folder named `service.subtitles.subtis`.
2. Copy `addon.xml`, `service.py`, `autodownload.py`, `README.md`, `LICENSE` and `resources/` into it.
3. Zip the folder keeping the root structure intact.

## Usage

The automatic download is off until you turn it on: **Add-ons** → **My add-ons** → **Subtitles** → **Subtis Subtitles** → **Configure**, then **Download the subtitle when a movie starts**. It saves files next to your videos, so the add-on asks first.

Then play a movie. When it has no Spanish subtitle, the add-on looks one up and loads it, and a notification says whether it was downloaded, not found or unavailable. The subtitle is saved next to the video as `<video name>.es.srt`, so Kodi loads it by itself next time and the add-on does not download it again.

It does nothing when:
- the video already has a complete Spanish subtitle, embedded or next to it. If that subtitle is not on, the add-on turns it on. A forced Spanish track (only signs and foreign dialogue: flagged forced, or named "Forced" or "Forzados") does not count, so the add-on downloads a complete one;
- it is a TV episode (Kodi's media type, or `S01E02` in the file name);
- it is a stream (`http`, `rtp`, `rtmp`, live TV, another add-on's stream);
- **Download the subtitle when a movie starts** is off in the add-on settings.

To search by hand:
1. Open the subtitle menu (press `T` or use the OSD).
2. Choose **Download**, then **Subtis**.
3. Pick the result. Kodi downloads and applies it.

**Note:** TV shows/series are not supported yet.

## How it works

### Search

Search sends the available basename, byte count and OpenSubtitles hash to
`GET /v2/subtitles/match`, plus the movie's IMDb ID (`imdb_id`) when it is in
Kodi's library, so the API only answers with that movie's subtitles. The API
resolves the hash first, then the exact name and size or a single unambiguous
identifier. It rejects conflicting matches. Only `is_synced: true` marks a
result as synchronized in Kodi. Selecting a result downloads the Spanish SRT
from the exact pair URL reconstructed from the two positive IDs.

Every Subtis client reads the API's answers the same way:

- a 2xx whose body fits (a match, or an SRT) is the subtitle;
- a 400 or 404 whose body is the API's JSON error, `{"message": "…"}`, means
  there is no subtitle ("No se encontró subtítulo para el video.");
- anything else (a plain 404 from a host without `/v2`, 401, 403, 409, 429, a
  5xx, a body that does not fit, a network error or a timeout) means the service
  is unavailable ("El servicio no está disponible, probá más tarde.").

Use the add-on ZIP built from this checkout or verify that the installed
add-on is at least 2.0.0.

### Add-on actions

| Action     | Description                                                              |
|------------|--------------------------------------------------------------------------|
| `search`   | Looks up a subtitle for the playing media and lists it (no download)     |
| `download` | Downloads the subtitle from `subtitle_link` and saves it in the temp dir |

The automatic download is a separate service (`autodownload.py`), which Kodi starts at login. Once you turn it on, when a movie starts it makes one request, `GET /v2/subtitles/auto`, which runs the same match and returns the SRT itself. It gives up after 5 seconds without an answer, so Kodi never waits long for it at exit.

### API endpoints

Base URL: `https://api.subt.is/v2`. Both routes take `filename`, `filebytes`, `oshash` (16 hex chars) and, for library movies, `imdb_id` as query parameters, plus `client=kodi` and `client_version`, and answer only with Spanish SRTs.

| Endpoint | Use |
|----------|-----|
| `GET /subtitles/match` | Search: the match and its link. Counts no download |
| `GET /subtitles/auto` | Automatic download: the SRT itself (`filename` required). Counts a download |

**Match (200):**
```json
{
  "torrent_id": 94,
  "subtitle_id": 247,
  "match_tier": 1,
  "queried_times": 1252,
  "subtitle_link": "https://api.subt.is/v2/torrents/94/subtitles/247/download",
  "is_synced": false,
  "file_extension": "srt",
  "matched_by": "filebytes"
}
```

The response has no title, so the result is labelled with the video's file name. Fetching `subtitle_link` returns the SRT and counts a download.

**No match (404):**
```json
{ "message": "Subtitle not found" }
```

### Storage

Subtitles picked from the subtitle menu are stored temporarily at:
```
{kodi_profile}/addon_data/service.subtitles.subtis/temp/
```

Manual downloads use `<torrent-id>-<subtitle-id>.es.srt`.

Automatic downloads reuse existing Spanish sidecars and create new `<video name>.es.srt` files exclusively. When local exclusive creation is unavailable, it saves the subtitle to `{kodi_profile}/addon_data/service.subtitles.subtis/cache/`, named after the video plus a hash of its path. Either copy is reused the next time the video plays, without asking the API again.

## Repository structure

```
.
├── addon.xml              # Add-on manifest
├── service.py             # Entry point of the subtitle menu
├── autodownload.py        # Entry point of the service Kodi starts at login
├── README.md              # Documentation
└── resources/
    ├── lib/
    │   ├── subtitles.py   # Subtitle menu: search and download
    │   ├── autodownload.py  # Automatic download when a movie starts
    │   └── subtis_api.py  # The /v2 contract, a copy of packages/python-common/subtis_api.py
    ├── icon.png           # Add-on icon
    ├── fanart.jpg         # Add-on fanart
    ├── settings.xml       # Add-on settings (automatic download, off by default)
    └── language/          # Setting labels (en_gb, es_es)
```

## Development

### Logs

Add-on logs use the `### SUBTIS ###` prefix and Kodi's debug level, so they appear once debug logging is on. You can find them in:

- **Kodi** → **System** → **Logging** (enable debug).
- Log file (by OS):
  - Windows: `%APPDATA%\Kodi\kodi.log`
  - Linux: `~/.kodi/temp/kodi.log`
  - macOS: `~/Library/Logs/kodi.log`

The add-on never logs a URL or a file name. Example log:
```
### SUBTIS ### No subtitle for the video
### SUBTIS ### Subtis unavailable (HTTP 502)
```

### Publishing

Before publishing, update the version in `addon.xml`:
```xml
<addon id="service.subtitles.subtis" version="X.Y.Z" ...>
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "No active playback" | Make sure a movie is playing |
| "Subtitle not found for the video" | The file is not in Subtis database |
| "Service unavailable, try later" | The API could not be reached, failed, or does not serve `/v2` |
| "TV shows support coming soon" | TV shows are not supported yet |
| Subtitle doesn't appear | Check logs for network or API errors |

## Current limitations

- Movies only (no series/episodes).
- Spanish subtitles only.
- Exact matches only (hash, size or file name): a renamed file with an unknown size and hash won't be found.

