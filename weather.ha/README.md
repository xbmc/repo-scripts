[![Build App](https://github.com/Eugeniusz-Gienek/kodi_weather_ha/actions/workflows/checks.yml/badge.svg)](https://github.com/Eugeniusz-Gienek/kodi_weather_ha/actions/workflows/checks.yml)
# KODI weather forecast from HomeAssistant

Shows the weather from Your Home Assistant in Kodi. Needs Kodi 19 or newer.

## Wiki
This repo has a [Wiki section](https://github.com/Eugeniusz-Gienek/kodi_weather_ha/wiki/Manual) describing the installation and configuring steps
## ...or you may use these quick instructions
1. Install the add-on in Kodi
2. Open its settings and press **Set up / fix weather**
3. Scan the QR code with Your phone (camera or any QR reader app - not the Kodi remote app) and log in to Home Assistant there
4. Done. Enjoy :)

The add-on finds Home Assistant on the network by itself, picks the weather entity (asks only if there's more than one) and makes Kodi use it for the weather.

If something stops working later - HA got a new IP, the login was removed, the certificate changed... - the add-on fixes what it can on its own and asks about the rest. It only asks when You're on the home screen and nothing is playing. Pressing the same button again also checks and repairs everything.

### The old way still works
Address and token can still be typed in by hand, switch the settings level to Expert for that. A token is made in Home Assistant under Your profile -> Security -> Long-lived access tokens -> Create token.

HA with a self-signed certificate or Your own CA: no need to switch off certificate checking anymore, the setup button can trust exactly that one certificate.

## Weather on Your phone
The official Kodi remote app Kore doesn't have a weather page. If You'd like one, have a look at [Kinopilot](https://github.com/Eugeniusz-Gienek/kinopilot) - my fork of Kore. It shows the weather from Kodi's weather add-on (this one, or any other) and lets You switch the provider and location right from the phone. And some other useful bits on top, e.g. no more replaced playlist after one careless tap in Files, or live technical details of what's playing.
