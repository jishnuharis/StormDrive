"""A stored ZIP64 whose layout is known in advance, so any byte range of it can be produced."""

from __future__ import annotations

import struct
import zlib

FLAGS = 0x808  # sizes and CRC follow the data; names are UTF-8
DATE = (0 << 9) | (1 << 5) | 1  # 1980-01-01, so every build is identical
MAX = 0xFFFFFFFF


def _local(name: bytes) -> bytes:
    return struct.pack("<4s5H3L2H", b"PK\x03\x04", 45, FLAGS, 0, 0, DATE, 0, MAX, MAX,
                       len(name), 20) + name + struct.pack("<2H2Q", 1, 16, 0, 0)


def _descriptor(crc: int, size: int) -> bytes:
    return struct.pack("<4sL2Q", b"PK\x07\x08", crc, size, size)


def _central(name: bytes, crc: int, size: int, offset: int) -> bytes:
    return (struct.pack("<4s6H3L5H2L", b"PK\x01\x02", 45, 45, FLAGS, 0, 0, DATE, crc, MAX, MAX,
                        len(name), 28, 0, 0, 0, 0, MAX)
            + name + struct.pack("<2H3Q", 1, 24, size, size, offset))


def _end(count: int, directory: int, at: int) -> bytes:
    return (struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, count, count, directory, at)
            + struct.pack("<4sLQL", b"PK\x06\x07", 0, at + directory, 1)
            + struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, MAX, MAX, 0))


def total_size(entries: list[tuple[str, int, object]]) -> int:
    """``entries`` are (path in the ZIP, size, key)."""
    body = sum(30 + 20 + len(n.encode()) + size + 24 for n, size, _k in entries)
    return body + sum(46 + 28 + len(n.encode()) for n, _s, _k in entries) + 56 + 20 + 22


async def stream(entries, read, crcs: dict, start: int, end: int):
    """Bytes ``start`` to ``end`` (inclusive). ``read(key)`` yields a whole file.

    A file skipped by a resumed download is read again only if its CRC is not in ``crcs``.
    """
    pos = 0

    def clip(data: bytes) -> bytes:
        nonlocal pos
        piece = data[max(0, start - pos):max(0, end + 1 - pos)]
        pos += len(data)
        return piece

    offsets = []
    for name, size, key in entries:
        offsets.append(pos)
        if piece := clip(_local(name.encode())):
            yield piece
        if pos > end:
            return
        needed = pos + size > start  # some of its data is wanted
        # Otherwise only the CRC matters, and only if the range goes on to use it.
        if needed or (key not in crcs and end >= pos + size):
            crc, got = 0, 0
            async for chunk in read(key):
                crc, got = zlib.crc32(chunk, crc), got + len(chunk)
                if piece := clip(chunk):
                    yield piece
                if pos > end and got < size:
                    return
            if got != size:
                raise OSError(f"{name} came back incomplete")
            crcs[key] = crc
        else:
            pos += size
        if pos > end:
            return
        if piece := clip(_descriptor(crcs[key], size)):
            yield piece
    at = pos
    for (name, size, key), offset in zip(entries, offsets):
        if pos > end:
            return
        if piece := clip(_central(name.encode(), crcs[key], size, offset)):
            yield piece
    if piece := clip(_end(len(entries), pos - at, at)):
        yield piece
