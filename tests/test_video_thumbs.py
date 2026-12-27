import shutil
import subprocess
from types import SimpleNamespace as N

import pytest

from test_handlers import bot_env, run  # noqa: F401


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
