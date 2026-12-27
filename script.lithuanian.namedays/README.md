# Lithuanian Name Days for Kodi

A small Kodi add-on that shows who celebrates a name day in Lithuania.

- names for today and the next seven days
- the whole calendar, month by month
- search for a name, with or without Lithuanian letters (`Zivile` finds `Živilė`)
- an optional notification when Kodi starts, off by default (add-on settings)

The calendar is stored in the add-on. It needs no internet connection and no account. The interface is in English and Lithuanian.

## Install

Download the zip file from the [releases](https://github.com/ello-lithuania/script.lithuanian.namedays/releases) and choose *Add-ons → Install from zip file* in Kodi 19 or newer. The add-on appears under *Add-ons → Program add-ons*.

## Tests

`python -m unittest discover -s tests` checks the calendar logic. `tests/in_kodi.sh` opens the add-on in a real Kodi and saves screenshots; GitHub Actions runs both, together with the official add-on checker.

## Licence

GPL-3.0-or-later. The calendar comes from [lietuviski-vardadieniai](https://github.com/ello-lithuania/lietuviski-vardadieniai) (CC BY-SA 4.0). It is also online, in Lithuanian, at [dovanasuvardu.lt](https://dovanasuvardu.lt/vardadieniai/).
