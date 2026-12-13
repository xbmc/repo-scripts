# Upstream and modifications

Duskmate Backup is derived from **Backup** (`script.xbmcbackup`) by Rob Weber:

- upstream repository: https://github.com/robweber/xbmcbackup
- upstream licence: MIT
- upstream copyright: Copyright (c) 2010 Rob Weber

The upstream MIT licence permits modification and redistribution. Its copyright
notice and complete licence text remain in `LICENSE.txt`.

## Duskmate modifications

Duskmate renamed the add-on, added client-side encrypted short-lived transfer
support for household backup, restore and seeding, added credential-cleanup and
cancellation actions, and limited the official-repository candidate to local
Kodi storage plus Duskmate's encrypted transfer path. Modified source is
identified by the Duskmate commit history and `changelog.md`.

The upstream Dropbox integration was still reachable through the settings UI
before the official-repository cleanup. It has been removed because Duskmate
does not use it. No current PyDrive/Google Drive implementation was present;
only historical upstream paths existed. The retained transfer path accepts
short-lived signed URLs from Duskmate and stores no permanent provider token.

## Scan exceptions

The owner accepted these attribution or upstream-history findings on
3 December 2026:

- **116 historical translation paths** contain translator e-mail addresses in
  upstream `.po` files. They are retained as translation attribution.
- **0 working-tree files / 717 historical commits** contain upstream author or
  committer metadata. Git attribution is retained; history is not rewritten.
- **7 historical files** contain localhost references in upstream Dropbox,
  PyDrive or ZIP-helper code. They are development/test endpoints in upstream
  history, not Duskmate service endpoints. The active Dropbox code was removed;
  no PyDrive code remains in the working tree.
- **1 historical test file** in commit `753fe90` contains the discoverable
  staging API hostname. The owner accepted it on 3 December 2026 because a
  hostname is not a credential or security boundary. The current test uses
  `example.invalid`; history is intentionally not rewritten.

The full-history scan found no private keys, access tokens, ADB endpoints or
private IPv4 device endpoints. No current source file contains a staging or
production Duskmate API hostname.
