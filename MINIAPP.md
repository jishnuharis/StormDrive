# StormDrive Mini App report

## Added
Uploads (50 MB), file and folder share links, five tabs, bulk copy/rename/favourite, duplicate
cleaner, photo preview, audio and video playback, PDF view and download, recently opened,
revoked and expired links, backup status, type correction, largest folders, pausable and
resumable uploads (2 MB chunks; unfinished uploads are kept for 24 hours), and an Uploads view
under Recent with every stored, duplicate and failed upload.

## Database
Three new tables, created automatically: `opened`, `ended_shares`, `upload_log`. No existing data changes.
Unfinished uploads are kept as files in an `upload-sessions` folder next to the database.
No new environment variables. Deploy on Railway as before.

## New endpoints
upload, share, home, recent, saved, duplicates, pin, type, largest-folders, bulk, activity.
Resumable upload: `POST upload/start`, `GET upload/{id}` (position), `POST upload/{id}/chunk?offset=N`,
`POST upload/{id}/finish`, `DELETE upload/{id}`. Upload history: `GET upload-log`.

## Security
Owner sign-in on every /api route. Downloads use short-lived tokens; only PDFs open inline.

## Limits
Download, PDF and playback follow the Bot API and MTProto size limits. Ended links are logged
only from this version on; expired links show while the database still holds them. Backup status is read-only.

## Not verified
Real Telegram, real phones, Railway, and visual layout.

## Tests
`pytest` (backend, including the resumable upload routes, duplicates, cancel and failures).
`cd tests/frontend && npm install && npm test` (Linux) checks all five tabs for sideways scrolling
and page errors at 320, 390 and 768 px with fake data. `npm run flows` opens every panel and
control (about 65 checks), including pause, resume and the Uploads view, against a fake server.
Both run in Chromium with fake data; neither talks to Telegram.
