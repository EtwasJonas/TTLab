import pytest

from app import boundary_review


@pytest.fixture
def review_root(tmp_path, monkeypatch):
    root = tmp_path / "boundary_review"
    monkeypatch.setattr(boundary_review, "REVIEW_PATH", str(root))
    return root


def test_load_missing_returns_empty(review_root):
    data = boundary_review.load_reviews(42)
    assert data == {"match_id": 42, "updated_at": None, "rallies": {}}


def test_save_and_load_roundtrip(review_root):
    rallies = {
        "7": {
            "clip_start": 1.0,
            "clip_end": 5.0,
            "desired_start": 1.2,
            "desired_end": 4.8,
            "good": False,
            "note": "Ball rolled away",
            "updated_at": "2026-12-15T10:00:00+00:00",
        }
    }
    saved = boundary_review.save_reviews(3, rallies)
    assert saved["match_id"] == 3
    assert saved["updated_at"]
    assert (review_root / "match_3.json").exists()
    assert not (review_root / "match_3.json.tmp").exists()
    loaded = boundary_review.load_reviews(3)
    assert loaded["rallies"] == rallies
    assert loaded["updated_at"] == saved["updated_at"]


def test_corrupted_file_returns_empty(review_root):
    review_root.mkdir(parents=True, exist_ok=True)
    (review_root / "match_9.json").write_text("{broken", encoding="utf-8")
    assert boundary_review.load_reviews(9) == {
        "match_id": 9,
        "updated_at": None,
        "rallies": {},
    }


def test_preview_bounds_adds_padding_and_clamps():
    assert boundary_review.preview_bounds(10.0, 14.0, 60.0) == (8.0, 16.0)
    assert boundary_review.preview_bounds(1.0, 4.0, 60.0) == (0.0, 6.0)
    assert boundary_review.preview_bounds(55.0, 58.0, 60.0) == (53.0, 60.0)


def test_preview_clip_is_generated_once_and_cached(review_root, monkeypatch):
    calls = []

    def fake_extract(self, input_path, output_path, start_time, end_time, ffmpeg_threads=0):
        calls.append((input_path, start_time, end_time))
        with open(output_path, "wb") as f:
            f.write(b"fake-mp4")

    monkeypatch.setattr(boundary_review.VideoProcessor, "_extract_clip", fake_extract)
    first = boundary_review.ensure_preview_clip("source.mov", 3, 7, 8.0, 16.0)
    second = boundary_review.ensure_preview_clip("source.mov", 3, 7, 8.0, 16.0)
    assert first == second
    assert calls == [("source.mov", 8.0, 16.0)]
    assert open(first, "rb").read() == b"fake-mp4"

    other = boundary_review.ensure_preview_clip("source.mov", 3, 7, 8.0, 17.0)
    assert other != first
    assert len(calls) == 2
