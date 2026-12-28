"""/save <link>: download a file from a public web address into the Inbox."""

import ipaddress
import logging
import tempfile
from pathlib import Path
from urllib.parse import unquote

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import ThreadedResolver
from yarl import URL

from config import ARCHIVE_CHAT_ID
from inbox_rules import route_inbox
from media import classify_by_extension
from paths import ROOT, child_path
from uploads import build_record

MAX_BYTES = 50 * 1000 * 1000
log = logging.getLogger(__name__)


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
                resp.raise_for_status()
                given = resp.content_disposition.filename if resp.content_disposition else None
                name = Path((given or unquote(url.name)).replace("\\", "/")).name.lstrip(".")[-150:] or "download"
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


async def save_link(bot, store, link: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = await download(link, Path(tmp))
        size = path.stat().st_size
        with path.open("rb") as f:
            sent = await bot.send_document(ARCHIVE_CHAT_ID, f, filename=path.name,
                                           disable_content_type_detection=True)
        obj = sent.document or sent.video or sent.audio or sent.animation
        inbox = child_path(ROOT, "Inbox")
        file_type = classify_by_extension(path.name)
        folder = route_inbox(path.name, file_type, store.inbox_rules()) or inbox
        store.create_folder(folder)
        store.add_file(build_record(sent.message_id, path.name, folder, file_type, "document", obj, size))
        return f"✅ Saved {path.name} to {folder}."


async def save_command(update, context) -> None:
    if len(context.args or []) != 1:
        await update.message.reply_text("Use: /save https://example.com/file.pdf")
        return

    async def run():
        try:
            text = await save_link(context.bot, context.bot_data["store"], context.args[0])
        except ValueError as err:
            text = f"⚠ {err}"
        except Exception:
            log.warning("could not save a link", exc_info=True)
            text = "⚠ Could not save that link."
        await update.message.reply_text(text)

    context.application.create_task(run(), update=update)
