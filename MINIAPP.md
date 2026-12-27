# StormDrive Mini App report

## Added
Uploads (50 MB), file and folder share links, five tabs, bulk copy/rename/favourite, duplicate
cleaner, photo preview, audio and video playback, PDF view and download, recently opened,
ended links, backup status, type correction, largest folders.

## Database
Two new tables, created automatically: `opened`, `ended_shares`. No existing data changes.
No new environment variables. Deploy on Railway as before.

## New endpoints
upload, share, home, recent, saved, duplicates, pin, type, largest-folders, bulk, activity.

## Security
Owner sign-in on every /api route. Downloads use short-lived tokens; only PDFs open inline.

## Limits
Download, PDF and playback follow the Bot API and MTProto size limits. Ended links are logged
only from this version on; expired links are not listed. Backup status is read-only.

## Not verified
Real Telegram, real phones, Railway, and visual layout.
