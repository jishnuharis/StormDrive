import shutil
import subprocess
from types import SimpleNamespace as N

import pytest

from test_handlers import bot_env, run  # noqa: F401


def test_check_reports_only_missing_messages(bot_env):
    import archive

    rows = [{"message_id": i, "folder": "Root", "filename": f"f{i}", "file_unique_id": u}
            for i, u in ((1, "a"), (2, "a"), (3, "b"))]
    sent, edits = [], []

    class Bot:
        async def forward_message(self, message_id, **kw):
            if message_id == 2:
                raise RuntimeError("Message to forward not found")
            if message_id == 3:
                raise RuntimeError("Chat not found")
            return N(message_id=100)

        async def delete_message(self, **kw):
            assert kw["chat_id"] == archive.OWNER_ID

        async def send_message(self, chat_id, text):
            sent.append(text)

    async def edit_text(text):
        edits.append(text)

    run(archive._run_check(Bot(), N(all_files=lambda include_trashed: rows), N(edit_text=edit_text)))
    assert "1 missing, 1 could not be checked" in edits[-1]
    assert sent == ["• Root/f2 (another copy works)\n"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_large_video_preview_uses_only_the_ends(bot_env, tmp_path, monkeypatch):
    import media
    import mtproto

    clip = tmp_path / "big.mp4"  # the MP4 index is written at the end by default
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=640x360:d=12,geq=random(1)*255:128:128",
                    "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", str(clip)], check=True)
    size = clip.stat().st_size
    assert size > media.VIDEO_DOWNLOAD_LIMIT
    fetched = []

    class Client:
        async def get_input_entity(self, peer):
            return peer

        async def get_messages(self, peer, ids):
            from telethon.tl import types

            return N(file=N(size=size), media=types.MessageMediaDocument())

        async def iter_download(self, m, offset, limit, request_size, file_size):
            assert offset % request_size == 0
            with open(clip, "rb") as fh:
                fh.seek(offset)
                for _ in range(limit):
                    chunk = fh.read(request_size)
                    if not chunk:
                        return
                    fetched.append(len(chunk))
                    yield chunk

    async def get_client():
        return Client()

    monkeypatch.setattr(mtproto, "enabled", lambda: True)
    monkeypatch.setattr(mtproto, "_get_client", get_client)
    frame = run(media.preview_image(None, "id", size, "video", message_id=5))
    assert frame and frame[:2] == b"\xff\xd8"
    assert sum(fetched) < 18 * 1024 * 1024
