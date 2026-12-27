"""Run blocking store calls in a worker thread, so the event loop keeps serving requests."""

from __future__ import annotations

import asyncio


async def db(fn, *args, **kwargs):
    return await asyncio.to_thread(fn, *args, **kwargs)
