"""Reads the text of small documents so that search can match their contents."""

import asyncio
import io
import logging
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from media import download_name

LIMIT = 20 * 1024 * 1024  # the Bot API download limit
TEXT = {".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".html", ".css"}
log = logging.getLogger(__name__)
_failures: dict[int, int] = {}


def extract(name: str, data: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext in TEXT:
        text = data.decode("utf-8", "ignore")
    elif ext == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(data)
            f.flush()
            out = subprocess.run(["pdftotext", "-l", "50", f.name, "-"], capture_output=True, timeout=30, check=True)
        text = out.stdout.decode("utf-8", "ignore")
    else:  # .docx
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("word/document.xml").file_size > LIMIT:
                return ""
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        text = re.sub(r"<[^>]+>", "", xml.replace("</w:p>", "\n"))
    return text[:200_000]


async def index_batch(bot, store, batch: int = 5) -> None:
    done = store.indexed_ids()
    pending = [r for r in store.all_files()
               if r["message_id"] not in done and not r.get("deleted_at") and r.get("send_file_id")
               and 0 < (r.get("file_size") or 0) <= LIMIT and _failures.get(r["message_id"], 0) < 3
               and Path(download_name(r)).suffix.lower() in TEXT | {".pdf", ".docx"}]
    for rec in pending[:batch]:
        mid = rec["message_id"]
        try:
            tg_file = await bot.get_file(rec["send_file_id"])
            data = bytes(await tg_file.download_as_bytearray())
            store.set_doc_text(mid, await asyncio.to_thread(extract, download_name(rec), data))
        except Exception:
            _failures[mid] = _failures.get(mid, 0) + 1
            log.warning("could not index %s", mid, exc_info=True)


def register_jobs(app) -> None:
    async def job(context):
        await index_batch(context.bot, context.bot_data["store"])

    app.job_queue.run_repeating(job, interval=60, first=20)
