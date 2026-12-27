import shutil
import subprocess
from types import SimpleNamespace as N

import pytest

from test_handlers import run  # noqa: F401


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_frame_is_cached_for_a_video_without_thumbnail(bot_env, tmp_path):
    import cards

    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=0.5", str(clip)], check=True)

    class Bot:
        async def get_file(self, file_id):
            async def download_to_drive(path):
                shutil.copy(clip, path)

            return N(download_to_drive=download_to_drive)

    rec = {"message_id": 1, "file_unique_id": "v1", "file_size": 100, "type": "video"}
    assert run(cards.make_preview(Bot(), rec, "id"))
    assert list(cards.THUMB_DIR.glob("v1-src*"))
    assert not run(cards.make_preview(Bot(), {**rec, "file_size": 30_000_000}, "id"))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_music_without_a_length_gets_one(bot_env, tmp_path):
    import cards
    import media

    song = tmp_path / "s.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3", str(song)], check=True)
    assert run(media.probe_duration(song.read_bytes())) == 3
    assert run(media.probe_duration(b"not audio")) is None

    class Bot:
        async def get_file(self, file_id):
            async def download_to_drive(path):
                shutil.copy(song, path)

            return N(download_to_drive=download_to_drive)

    saved = {}
    store = N(update_file=lambda mid, **changes: saved.update(changes))
    rec = {"message_id": 2, "file_size": 100, "type": "document", "filename": "s.mp3", "thumb_file_id": "t"}
    assert cards.needs_duration(rec)
    assert not run(cards.make_preview(Bot(), rec, "id", store))  # it already has a picture
    assert saved == {"duration": 3}
    assert not cards.needs_duration(rec)


@pytest.mark.parametrize("failures, expected_calls", [(2, 3), (5, 3)])
def test_invite_link_retries_network_errors(bot_env, monkeypatch, failures, expected_calls):
    from telegram.error import NetworkError

    import archive

    calls = []

    async def no_wait(seconds):
        pass

    class Bot:
        async def create_chat_invite_link(self, *args, **kwargs):
            calls.append(1)
            if len(calls) <= failures:
                raise NetworkError("httpx.ConnectError: ")
            return N(invite_link="https://t.me/+abc")

    monkeypatch.setattr(archive.asyncio, "sleep", no_wait)
    if failures < 3:
        assert run(archive._create_invite(Bot())) == "https://t.me/+abc"
    else:
        with pytest.raises(NetworkError):
            run(archive._create_invite(Bot()))
    assert len(calls) == expected_calls
