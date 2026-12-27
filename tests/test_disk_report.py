import io

from PIL import Image

from disk_report import W, render_disk_report

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _open(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def test_empty_dict_renders_png():
    data = render_disk_report({})
    assert data.startswith(PNG_SIGNATURE)
    img = _open(data)
    assert img.size[0] == W


def test_none_renders_png():
    assert render_disk_report(None).startswith(PNG_SIGNATURE)


def test_full_report_renders_png():
    data = render_disk_report({
        "vol_dir": "/data",
        "uptime": "2h 5m",
        "used_disk": 40 * 1024 ** 3,
        "total_disk": 100 * 1024 ** 3,
        "free_disk": 60 * 1024 ** 3,
        "file_count": 120,
        "tg_total": 3 * 1024 ** 3,
        "unknown_count": 2,
        "ram_str": "85.2 MB",
        "type_counts": {"video": 40, "image": 60, "document": 20},
        "type_sizes": {"video": 2 * 1024 ** 3, "image": 500 * 1024 ** 2, "document": 10 * 1024 ** 2},
        "top5": [("Lecture recording.mkv", 1_100_000_000), ("Trip clip.mp4", 48_000_000)],
        "oldest": ("2026-01-02", "first.pdf"),
        "newest": ("2026-12-26", "latest.jpg"),
        "db_files": [("metadata.json", 20480), ("metadata.backup.1.json", 19000)],
        "last_save_str": "3m ago",
        "backup_health": ["ok", "ok", "corrupt", "missing", "ok"],
        "db_path_env": "/data/metadata.json",
        "timestamp": "2026-12-26 16:00:00",
    })
    assert data.startswith(PNG_SIGNATURE)
    assert _open(data).size[0] == W


def test_size_history_adds_section_and_increases_height():
    base = render_disk_report({"file_count": 1})
    with_history = render_disk_report({
        "file_count": 1,
        "size_history": [(f"2026-12-{d:02d}", d * 1000) for d in range(1, 11)],
    })
    assert with_history.startswith(PNG_SIGNATURE)
    assert _open(with_history).size[1] > _open(base).size[1]


def test_missing_db_path_still_renders():
    data = render_disk_report({"db_path_env": None, "backup_health": []})
    assert data.startswith(PNG_SIGNATURE)


def test_non_numeric_values_fall_back_safely():
    data = render_disk_report({"used_disk": "bad", "total_disk": None, "top5": []})
    assert data.startswith(PNG_SIGNATURE)


def test_storage_bars_never_fill_the_strip():
    from disk_report import _bar_spans

    # One day of history used to stretch across the whole strip.
    (x1, x2), = _bar_spans(1, 100, 480)
    assert x2 - x1 <= 14 * 2
    assert x1 > 100 and x2 < 100 + 480


def test_storage_bars_stay_in_order_and_inside_the_strip():
    from disk_report import _bar_spans

    spans = _bar_spans(30, 100, 480)
    assert len(spans) == 30
    assert all(a[1] < b[0] for a, b in zip(spans, spans[1:]))
    assert spans[0][0] >= 100 and spans[-1][1] <= 100 + 480
    assert _bar_spans(0, 100, 480) == []
