"""Download large archive files over MTProto (Telethon).

The standard Bot API only lets a bot download 20 MB. MTProto has no such limit
and works in ranges, so a video preview needs just the start and end of the file.
Optional: without API_ID and API_HASH this module stays off.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from pathlib import Path

from config import API_HASH, API_ID, ARCHIVE_CHAT_ID, BOT_TOKEN, DATA_DIR

log = logging.getLogger(__name__)

CHUNK = 512 * 1024
EDGE = 16 * CHUNK  # 8 MB from each end
WHOLE_LIMIT = 100 * 1024 * 1024  # PDFs need the whole file

_client = None
_lock = asyncio.Lock()


def enabled() -> bool:
    return bool(API_ID and API_HASH)


async def _get_client():
    global _client
    async with _lock:
        if _client is None:
            from telethon import TelegramClient

            # Updates stay with the Bot API side of the bot.
            client = TelegramClient(str(DATA_DIR / "telethon"), API_ID, API_HASH, receive_updates=False)
            await client.start(bot_token=BOT_TOKEN)
            _client = client
    return _client


async def _fetch_range(client, media, out, start: int, end: int, size: int) -> None:
    out.seek(start)
    chunks = -(-(end - start) // CHUNK)
    async for chunk in client.iter_download(
            media, offset=start, limit=chunks, request_size=CHUNK, file_size=size):
        out.write(chunk)


async def _message(message_id: int):
    """The client, and the archive message with this ID (None if it is gone)."""
    from telethon import utils

    client = await _get_client()
    peer_id, peer_type = utils.resolve_id(ARCHIVE_CHAT_ID)
    peer = await client.get_input_entity(peer_type(peer_id))
    return client, await client.get_messages(peer, ids=message_id)


PIECE = 512 * 1024  # upload piece size Telegram expects
SMALL = 10 * 1024 * 1024  # above this Telegram wants the "big file" calls


def new_file_id() -> int:
    return secrets.randbits(62)


async def save_part(file_id: int, index: int, total: int, data: bytes, big: bool) -> None:
    """Hand one piece of a file to Telegram. Sending the same piece again is harmless."""
    from telethon.tl.functions.upload import SaveBigFilePartRequest, SaveFilePartRequest

    client = await _get_client()
    request = (SaveBigFilePartRequest(file_id, index, total, data) if big
               else SaveFilePartRequest(file_id, index, data))
    if not await client(request):
        raise OSError("Telegram did not accept a piece")


async def send_parts(file_id: int, total: int, name: str, big: bool) -> int:
    """Turn the saved pieces into a document in the archive group. Returns its message ID."""
    from telethon import utils
    from telethon.tl import types

    client = await _get_client()
    peer_id, peer_type = utils.resolve_id(ARCHIVE_CHAT_ID)
    peer = await client.get_input_entity(peer_type(peer_id))
    handle = (types.InputFileBig(file_id, total, name) if big
              else types.InputFile(file_id, total, name, ""))
    message = await client.send_file(
        peer, handle, force_document=True, attributes=[types.DocumentAttributeFilename(name)])
    return message.id


async def size_of(message_id: int) -> int | None:
    """The size of an archive file, or None if it cannot be read."""
    _client_, message = await _message(message_id)
    if message is None or message.file is None:
        return None
    return message.file.size


async def iter_bytes(message_id: int, start: int, end: int):
    """Yield the bytes from ``start`` to ``end`` (inclusive) of an archive file."""
    client, message = await _message(message_id)
    if message is None or message.file is None:
        return
    skip = start % CHUNK  # offsets must be a multiple of the request size
    left = end - start + 1
    async for chunk in client.iter_download(
            message.media, offset=start - skip, request_size=CHUNK, file_size=message.file.size):
        piece = bytes(chunk[skip:skip + left])
        skip = 0
        if piece:
            left -= len(piece)
            yield piece
        if left <= 0:
            break


async def download(message_id: int, target: Path, whole: bool = False) -> bool:
    """Save an archive file to ``target``. Unless ``whole``, the middle is left empty."""
    from telethon.tl import types

    client, message = await _message(message_id)
    if message is None or message.file is None or not isinstance(message.media, types.MessageMediaDocument):
        return False
    size = message.file.size
    if whole and size > WHOLE_LIMIT:
        return False
    with open(target, "wb") as out:
        if whole or size <= 2 * EDGE:
            await _fetch_range(client, message.media, out, 0, size, size)
        else:
            await _fetch_range(client, message.media, out, 0, EDGE, size)
            # Offsets must be a multiple of the request size.
            tail = (size - EDGE) // CHUNK * CHUNK
            await _fetch_range(client, message.media, out, tail, size, size)
    return True
