# Duskmate Backup

Duskmate Backup is a Kodi settings backup and recovery utility. It supports local
backup and restore plus encrypted transfers initiated by Duskmate. The add-on does
not provide media, resolve streams, install player packs or scrapers, or add a
third-party repository.

The encrypted transfer path receives short-lived upload or download URLs from the
Duskmate Android app. Kodi never receives a permanent cloud credential. Archives
are compressed and encrypted on the TV before upload.

Provider-specific Dropbox and Google Drive upload paths are not part of this
candidate. Duskmate transfers use short-lived signed URLs and client-side
encryption instead of permanent provider credentials.

## Scope

- Kodi configuration and databases
- installed add-on inventory and add-on settings
- household replication, recovery and handover credential cleanup
- local backup and restore

Third-party repository sources are never added automatically. Add-on packages are
not redistributed by the Duskmate service.

## Licence and provenance

This project is based on Rob Weber's `script.xbmcbackup` and retains its MIT
licence and copyright notice in `LICENSE.txt`. Duskmate modifications are marked
in the commit history and summarised in `changelog.md` and
`third_party_notices.md`.

## Official Kodi repository preparation

See `OFFICIAL_REPOSITORY_CHECKLIST.md` and `SUBMISSION_PR_DRAFT.md`. Submission is
an owner action; this repository does not submit or publish itself.
