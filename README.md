# StormDrive

A private Telegram bot that turns a private group into a file archive. You send files to the bot, organise them into folders, and retrieve them later from an inline menu. The files themselves live in the archive group. The bot keeps the metadata in a SQLite database.

Only the owner can use the drive; a visitor to the Mini App sees just the About page. Anyone else who joins the archive group is removed automatically.

![StormDrive Mini App: home, files, file details and storage analytics](screenshots/miniapp.png)

![StormDrive Mini App: settings, timeline and shared links](screenshots/miniapp-settings.png)

![StormDrive Mini App: About page, FAQ and large text](screenshots/miniapp-about.png)

*Screenshots use sample data.*

## Features

- Folder tree with create, rename, move and delete. Empty folders are kept.
- Store mode: send files into the open folder. Files sent outside Store mode go to an Inbox folder.
- Mini App inside Telegram: browse, upload, preview, play, share and manage the drive (see [Mini App](#mini-app)).
- Browse as a list or as cards. Cards show a rendered thumbnail like a phone gallery, with a duration badge on videos and audio.
- Search by file name, scoped to the current folder or all folders, filtered to the last 7 or 30 days.
- Browse by type, Recent and Favourites views.
- Multi-select with bulk retrieve, favourite, copy, move, rename pattern, set type and delete.
- Trash: deleted files stay recoverable for 30 days, then they are removed for good.
- Duplicate detection: you are asked before a file that is already in the archive is stored again.
- Uploads from the mini app are sent in 2 MB chunks. An upload can be paused and resumed, and a dropped connection or a retry continues from where it stopped. Unfinished uploads are removed after 24 hours.
- Upload history: the mini app's Recent tab has an Uploads view listing every stored, duplicate and failed upload, from the mini app and the chat.
- Share links can be revoked at any time.
- Tags and notes on files, both matched by search.
- Pinned folders on the main menu, and recent folders when storing, moving or copying.
- Sort by date added, name, size, type or last change. Undo right after a delete.
- Duplicate cleaner that keeps one copy and moves the rest to Trash.
- Share a file or a whole folder for 1 hour, 1 day, 7 days, or one time.
- Daily automatic backup to the owner's DM, and manual `/backup` and `/restore`.
- Disk report image with storage use, file-type breakdown, backup health and storage over time.

## Requirements

- Python 3.11 or newer (the Docker image uses 3.12)
- A bot token from [@BotFather](https://t.me/BotFather)
- A private Telegram group to act as the archive, with the bot added as an admin
- `libmagic` on the system, for detecting file types from their content. Without it, documents with unknown extensions are stored as "other" and the owner gets a notice on startup.

## Setup

```bash
pip install -r requirements.txt
```

## Configuration

Configuration is through environment variables.

| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | yes | Bot token from BotFather |
| `ARCHIVE_CHAT_ID` | yes | Numeric ID of the archive group (a negative number) |
| `OWNER_ID` | yes | Your Telegram user ID. The only user who can operate the bot |
| `DB_PATH` | no | SQLite database path. Default `stormdrive.sqlite` |
| `API_ID`, `API_HASH` | no | From [my.telegram.org](https://my.telegram.org). Enables previews for videos over 20 MB |
| `PORT` | no | Port for the Mini App web server. The Mini App is off when unset. Railway sets it for you |
| `PUBLIC_URL` | no | Public HTTPS address of the Mini App. Adds the **Drive** menu button in your chat and fills in the link preview |
| `BACKUP_UPLOAD_URL` | no | Base URL for an off-site copy of each daily snapshot. Each file is sent with an HTTP PUT to `<URL>/<file name>` |
| `BACKUP_UPLOAD_TOKEN` | no | Sent as a bearer token with each off-site PUT |
| `BACKUP_S3_BUCKET`, `BACKUP_S3_KEY_ID`, `BACKUP_S3_SECRET` | no | Off-site copies to S3 or S3-compatible storage (AWS, Backblaze B2, Cloudflare R2, MinIO). Requests are signed with AWS Signature V4 |
| `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION`, `BACKUP_S3_PREFIX` | no | Endpoint (default `https://s3.amazonaws.com`), region (default `us-east-1`) and key prefix for the S3 copies |

If `DB_PATH` ends in `.json` (the old format), the bot imports it into a sibling `.sqlite` file on startup. The original JSON file is copied to a `.pre-sqlite.bak.json` backup and is not modified.

Backups are stored in a `backups` folder next to the database, and thumbnail renders are cached in a `thumbs` folder next to it.

## Running

```bash
export BOT_TOKEN="123456:ABC..."
export ARCHIVE_CHAT_ID="-1001234567890"
export OWNER_ID="987654321"
python main.py
```

### Docker

```bash
docker build -t stormdrive .
docker run -d \
  -e BOT_TOKEN="..." \
  -e ARCHIVE_CHAT_ID="..." \
  -e OWNER_ID="..." \
  -v /your/data/dir:/data \
  stormdrive
```

The database and its backups live in `/data`.

## Commands

| Command | What it does |
|---|---|
| `/start`, `/menu` | Open the main menu |
| `/search` | Search names, tags, notes and document text |
| `/recent` | The 12 most recently stored files |
| `/trash` | Deleted files that can still be restored |
| `/stats` | Folder statistics |
| `/disk` | Disk and archive report image |
| `/backup` | Send a database snapshot to your DM |
| `/restore` | Reply to a `.sqlite` or `.json` backup file with this command |
| `/check` | List files missing from the archive group |
| `/backfill` | Fill in thumbnails, durations, sizes and file extensions that are missing, including the length of music and voice notes. Run it once after upgrading. |
| `/save <link> [force]` | Store a file from a public web link (50 MB at most). `force` stores a file that is already there again. Also in the Mini App: Files → ⋮ → Save from a link |
| `/rule` | List, add or remove Inbox sorting rules |
| `/joinme` | Single-use invite link to the archive group |
| `/cancel` | Cancel the current prompt |
| `/help` | Short help |

## Using the bot

- **Store.** Open Store from the menu, navigate to a folder, then send files. The caption becomes the file name. Without a caption, the original file name is used, including its extension.
- **Inbox.** Any file sent outside Store mode is saved to `Root/Inbox`.
- **Browse.** A folder shows a thumbnail sheet, twelve files per page, with one button per file in the same order. Tap a file to open it, use Previous and Next to step through files, or Get this page to receive them all.
- **Select.** Tap Select, pick files, then Done for bulk actions.
- **Share.** Open a file (or Folder options) and tap Share. Pick 1 hour, 1 day, 7 days or one-time. You can revoke the link from the same screen. A folder link includes its subfolders.
- **Trash.** Deleting a file or folder moves it to Trash. Restore it from Trash, or delete it for good. Items in Trash older than 30 days are removed by the daily job.

## Data and backups

- The database is SQLite with WAL mode. Each change runs in a transaction, so a tap cannot leave the database half-written.
- A snapshot is taken every day at 03:00 IST and sent to the owner's DM. The last 14 snapshots are kept on disk. If an off-site target is configured (S3 variables, or `BACKUP_UPLOAD_URL`), each snapshot is also copied there, and the daily message says whether the copy was saved.

### Dependencies

`requirements.txt` and `requirements-dev.txt` list what the project needs. The Docker image and CI install from the lock files, `requirements.lock` and `requirements-dev.lock`, which pin every package and transitive dependency so that builds are reproducible.

After changing a requirements file, regenerate the locks and commit them:

```bash
uv pip compile requirements.txt --universal --python-version 3.12 -o requirements.lock
uv pip compile requirements-dev.txt --universal --python-version 3.12 -o requirements-dev.lock
```
- On startup, if the database cannot be opened, the newest valid snapshot is restored automatically.
- `/restore` replaces the live database. The previous database is saved as `stormdrive-pre-restore-*.sqlite` in the backups folder first.
- Menu state (current folder, selections) is saved to `session.json` next to the database, so it survives a restart.

## Security

- Every command and button checks `OWNER_ID`. Anyone else gets "Unauthorized", plus a button to the About page. All `/api` routes refuse them.
- Share links are the one exception. Anyone with a valid link can receive that file, or every file in the shared folder. Links expire, can be revoked, and use a 16-byte random token.
- Offline copies in the Mini App are stored unencrypted on the device. Revoking links or cancelling downloads does not remove them; use Settings → Remove offline files.
- The archive group guard removes anyone other than the owner who joins, and sends an alert to the owner's DM.

## Limitations

- Thumbnails come from Telegram's own thumbnails, or are rendered from the file (a video frame, a song's cover art, a PDF's first page). The Bot API stops at 20 MB, so larger files get a rendered preview only when `API_ID` and `API_HASH` are set.
- With `API_ID` and `API_HASH` set, Mini App uploads over 2000 MB are stored in parts and shown as one file (in the chat and in share links they arrive as a one-time download button, which needs `PUBLIC_URL`). Without them the limit is 50 MB. Large files need that much free disk space on the server while they upload, and the upload must finish within the one-hour sign-in.
- Offline copies are removed when the file is unfavourited or moved to Trash (checked the next time the app is online).
- Offline files: favourites only, up to 500 MB each, within the free space the browser allows. Opening the app with no connection depends on the Telegram client and browser.
- Search inside documents covers PDF, DOCX and text files up to 20 MB (first 50 pages of a PDF). Scanned pages have no text to search.
- The Mini App's Trash view lists the 500 most recently deleted files.
- The Mini App signs you in for one hour. After that, reopen it from the bot.
- Files without a thumbnail show a text placeholder card.
- Records stored before this version have no thumbnails, durations or sizes until you run `/backfill`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

Browser tests for the Mini App (Linux, Chromium, fake data):

```bash
cd tests/frontend
npm ci
for t in *.js; do node "$t" || exit 1; done
```

The tests cover path handling, the store (folders, trash, share tokens, search, size history), JSON migration, thumbnail and disk report rendering, and the bot's callback flows. The callback tests use a fake bot, so they do not talk to Telegram. Live behaviour (uploads, thumbnails from real messages, flood limits when sending many cards) still needs a manual check on a real archive.

## Mini App

Set `PORT` and `PUBLIC_URL`, then open **Drive** from the menu button in your chat with the bot. Only the owner can sign in.

| Tab | What is there |
|---|---|
| Home | Storage ring, Upload, New folder, pinned and recently used folders, recent files |
| Files | Folders and files, search with filters, type chips, sorting, multi-select, folder actions |
| Recent | Stored files by day, opened files, and the upload history |
| Saved | Favourites and pinned folders |
| Settings | Trash, shared links, duplicate cleaner, timeline, storage analytics, backups and preferences |

- **Thumbnails.** The Mini App shows the clean picture or frame with only a duration badge; files without one show a type icon.
- **Length.** Videos, music and voice notes show their length on the thumbnail and under the file's details.
- **Files.** Preview photos, play audio and video, read PDFs, rename, tag, add notes, move, copy, share and trash.
- **Storage analytics.** Tap a folder to drill into it; Back goes up one level. **Show in Files** opens that folder.
- **Timeline.** Pick today, this week or a month. The files open in the same screen.
- **Profile.** Settings shows your Telegram photo (tap to enlarge), name and drive totals.
- **About.** Features, FAQ, news, plans and creator contact. Visitors see only this page; with `PUBLIC_URL` set, `/start` offers them a button to it.
- **Settings.** Theme, accent colour, small, medium or large text, grid or list, high contrast, reduced motion, start screen, default sort, thumbnails, haptics, confirm before Trash, play next track, and clearing search and download history. Text size scales icons and spacing too. Preferences are stored on the device.

## License

MIT, see [LICENSE](LICENSE). Bundled third-party files keep their own licenses: the Inter font (SIL OFL 1.1, see [fonts/OFL-Inter.txt](fonts/OFL-Inter.txt)), DejaVu Sans Mono in `fonts/code.woff2` (Bitstream Vera license) and PDF.js (Apache 2.0).
