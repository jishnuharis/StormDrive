"""Save a file from a public web address: used by /save and by the Mini App."""

import asyncio
import ipaddress
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import ThreadedResolver
from telegram.error import TelegramError
from yarl import URL

from cards import make_preview, needs_duration, needs_preview
from config import ARCHIVE_CHAT_ID
from dbthread import db as _db
from inbox_rules import route_inbox
from media import (TIMED_TYPES, classify_by_extension, detect_mime, effective_type, mime_extension,
                   mime_to_type, probe_duration)
from paths import ROOT, child_path
from uploads import _media_of, build_record

MAX_BYTES = 50 * 1000 * 1000
LINK_LIMIT = 2000  # characters in a link
log = logging.getLogger(__name__)


class Duplicate(ValueError):
    """The file is already in the drive."""


@dataclass
class Saved:
    rec: dict
    folder: str


def public_ip(host: str) -> bool:
    ip = ipaddress.ip_address(host.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class PublicResolver(AbstractResolver):
    """Refuses names that point inside the server's own network, at connect time."""

    def __init__(self):
        self._inner = ThreadedResolver()

    async def resolve(self, host, port=0, family=0):
        found = await self._inner.resolve(host, port, family)
        if not found or not all(public_ip(f["host"]) for f in found):
            raise OSError("That address is not public.")
        return found

    async def close(self):
        await self._inner.close()


def check_url(url: URL) -> None:
    if url.scheme not in ("http", "https") or not url.host or url.user or url.password:
        raise ValueError("Send a plain http or https link.")
    try:
        allowed = public_ip(url.host)
    except ValueError:
        return  # a name, not an IP: PublicResolver checks it
    if not allowed:
        raise ValueError("That address is not public.")


def safe_name(raw: str) -> str:
    """A plain file name: no folders or control characters, and short enough for the disk."""
    name = "".join(ch for ch in Path(raw.replace("\\", "/")).name if ord(ch) >= 32).lstrip(".")
    suffix = Path(name).suffix
    if len(suffix.encode()) > 20:
        suffix = ""
    stem = name[:len(name) - len(suffix)].encode()[:180].decode("utf-8", "ignore")
    return stem + suffix or "download"


async def download(link: str, folder: Path) -> Path:
    url = URL(link)
    timeout = aiohttp.ClientTimeout(total=300)
    connector = aiohttp.TCPConnector(resolver=PublicResolver())
    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        for _ in range(6):
            check_url(url)  # every redirect is checked again
            async with session.get(url, allow_redirects=False) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    url = url.join(URL(resp.headers["Location"]))
                    continue
                if resp.status >= 400:
                    raise ValueError(f"The link answered with status {resp.status}.")
                given = resp.content_disposition.filename if resp.content_disposition else None
                name = safe_name(given or unquote(url.name))
                target, size = folder / name, 0
                with target.open("wb") as out:
                    async for chunk in resp.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise ValueError("The file is larger than 50 MB.")
                        out.write(chunk)
                if not size:
                    raise ValueError("The file is empty.")
                return target
    raise ValueError("Too many redirects.")


def _link_label(link: str) -> str:
    """A name for the upload history when the file never arrived."""
    try:
        url = URL(link)
        return (url.name or url.host or "link")[:200]
    except ValueError:
        return "link"


async def save_link(bot, store, link: str, force: bool = False) -> Saved:
    """Download a link and store it in the Inbox, or in the folder the Inbox rules pick.

    Raises ValueError with a message for the user when the link cannot be saved, and Duplicate
    when the file is already stored and ``force`` is not set. Every outcome goes to the upload history.
    """
    inbox = child_path(ROOT, "Inbox")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            path = await download(link, Path(tmp))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            await _db(store.log_upload, _link_label(link), inbox, None, "failed", "Could not download that link.")
            raise ValueError("Could not download that link. Try again.")
        except ValueError as err:
            await _db(store.log_upload, _link_label(link), inbox, None, "failed", str(err))
            raise

        name, size = path.name, path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(8192)
        file_type = classify_by_extension(name)
        if file_type == "other":
            file_type = mime_to_type(detect_mime(head)) or "other"
        try:
            with path.open("rb") as handle:
                sent = await bot.send_document(ARCHIVE_CHAT_ID, handle, filename=name,
                                               disable_content_type_detection=True,
                                               read_timeout=300, write_timeout=300)
        except Exception:
            await _db(store.log_upload, name, inbox, size, "failed", "Telegram did not accept the file.")
            raise
        kind, obj = _media_of(sent)

        dups = await _db(store.find_duplicates, obj.file_unique_id)
        if dups and not force:
            try:
                await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=sent.message_id)
            except TelegramError:
                log.warning("could not remove the duplicate copy %s", sent.message_id)
            note = f"Already stored as {dups[0]['filename']} in {dups[0]['folder']}."
            await _db(store.log_upload, name, inbox, size, "duplicate", note)
            raise Duplicate(note)

        folder = route_inbox(name, file_type, await _db(store.inbox_rules)) or inbox
        try:
            rec = build_record(sent.message_id, name, folder, file_type, kind, obj, size)
            if not rec["extension"]:
                rec["extension"] = mime_extension(detect_mime(head)) or None
            if rec["duration"] is None and effective_type(rec) in TIMED_TYPES:
                rec["duration"] = await probe_duration(path.read_bytes())
            await _db(store.create_folder, folder)
            await _db(store.add_file, rec)
        except Exception:
            log.exception("could not record a saved link")
            await bot.delete_message(chat_id=ARCHIVE_CHAT_ID, message_id=sent.message_id)
            await _db(store.log_upload, name, folder, size, "failed", "Could not save the file.")
            raise ValueError("Could not save the file. Try again.")
        await _db(store.log_upload, name, folder, size, "stored", None, sent.message_id)
        if needs_preview(rec) or needs_duration(rec):
            try:
                await make_preview(bot, rec, obj.file_id, store)
            except Exception:
                log.warning("no preview for %s", sent.message_id, exc_info=True)
        if folder != inbox:
            await _db(store.touch_folder, folder)
        return Saved(rec, folder)


def saved_text(saved: Saved) -> str:
    return f"✅ Saved {saved.rec['filename']} to {saved.folder}."


async def save_command(update, context) -> None:
    args = context.args or []
    force = len(args) == 2 and args[1].lower() == "force"
    if len(args) != 1 and not force:
        await update.message.reply_text("Use: /save https://example.com/file.pdf")
        return
    link, store = args[0], context.bot_data["store"]

    async def run():
        try:
            text = saved_text(await save_link(context.bot, store, link, force))
        except Duplicate as dup:
            text = f"⚠ {dup} To store it again, send: /save {link} force"
        except ValueError as err:
            text = f"⚠ {err}"
        except Exception:
            log.warning("could not save a link", exc_info=True)
            text = "⚠ Could not save that link."
        await update.message.reply_text(text)

    context.application.create_task(run(), update=update)
