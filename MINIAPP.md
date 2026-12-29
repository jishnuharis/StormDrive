# StormDrive Mini App notes

Developer notes. For features and setup, see the [README](README.md#mini-app).

## Files
`miniapp.py` starts the web server, `web/` holds the API, and `miniapp_page.html`, `miniapp_js/`
and `miniapp_style.css` are the page. PDF.js and the fonts are served from this repository.

## Screens
Sheets slide up over the drive. Full screens (storage, timeline, trash, preview and so on) cover it,
and Back goes up one level before closing. Cards inside full screens open files but cannot be multi-selected.

## Visitors
The page asks `GET /api/me` first. A 401 shows only the About screen. The About text and contact
details are the `ABOUT` and `CREATOR` constants in `miniapp_js/8-about.js`; forks should change them.

## Database
The Mini App adds three tables, created automatically: `opened`, `ended_shares`, `upload_log`.
Unfinished uploads are kept in an `upload-sessions` folder next to the database for 24 hours.

## API
All `/api` routes need the owner's Telegram sign-in data. A request that changes files takes at most
200 IDs; the page splits larger selections (bulk rename is the exception).
Resumable upload (2 MB chunks): `POST upload/start`, `GET upload/{id}`, `POST upload/{id}/chunk?offset=N`,
`POST upload/{id}/finish`, `DELETE upload/{id}`. History: `GET upload-log`.

## Downloads and playback
`/stream/{id}` needs a short-lived, HttpOnly cookie for that file. Only PDFs open inline.
Size limits follow the Bot API, or MTProto when it is set up.

## Offline files
`GET api/offline/{id}` returns a favourite's bytes to the signed-in owner. The page keeps them in IndexedDB (`miniapp_js/8e-offline.js`), and `sw.js` keeps the app itself, network first.

## Save from a link
`POST api/save-link` with `{url, force}`: 200 with the saved file and folder, 409 for a duplicate, 400 for a link that cannot be saved, 502 when Telegram or the download fails. `/save` uses the same `fetchurl.save_link`.

## Not verified
Real Telegram clients, real phones and Railway. Browser tests run in Chromium against a fake server.
