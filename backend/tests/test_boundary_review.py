import os

import numpy as np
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


class _FakeDetector:
    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        idx = self.calls
        self.calls += 1
        if idx in (0, 3):
            return [[100, 50, 20, 10, 0.9]]
        if idx in (1, 4):
            return []
        return [[40, 30, 10, 10, 0.5], [150, 80, 10, 10, 0.88]]


def test_ball_track_samples_caches_and_detects_best(review_root, tmp_path, monkeypatch):
    model = tmp_path / "ball.onnx"
    model.write_bytes(b"model")
    clip = str(tmp_path / "clip.mp4")
    detector = _FakeDetector()
    opens = []

    class FakeCapture:
        def __init__(self, path):
            opens.append(path)
            self.index = 0
            self.released = False

        def isOpened(self):
            return True

        def get(self, prop):
            if prop == boundary_review.cv2.CAP_PROP_FPS:
                return 30.0
            if prop == boundary_review.cv2.CAP_PROP_FRAME_COUNT:
                return 12
            return 0

        def read(self):
            if self.index >= 12:
                return False, None
            self.index += 1
            return True, np.zeros((100, 200, 3), dtype=np.uint8)

        def grab(self):
            if self.index >= 12:
                return False
            self.index += 1
            return True

        def release(self):
            self.released = True

    monkeypatch.setattr(boundary_review, "REVIEW_PATH", str(review_root))
    monkeypatch.setattr(boundary_review, "find_model_file", lambda: str(model))
    monkeypatch.setattr(boundary_review, "_get_ml_detector", lambda path: detector)
    monkeypatch.setattr(boundary_review, "get_display_rotation", lambda path: 0)
    monkeypatch.setattr(boundary_review.cv2, "VideoCapture", FakeCapture)

    track = boundary_review.ensure_ball_track(clip)
    assert len(opens) == 1
    assert detector.calls == 3
    assert track["model"]["name"] == "ball.onnx"
    assert round(track["step"], 4) == round(4 / 30, 4)
    assert track["duration"] == 0.4
    assert len(track["points"]) == 3
    assert track["points"][0] == {
        "t": 0.0, "x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1, "conf": 0.9, "count": 1,
    }
    assert track["points"][1] == {"t": 0.133, "x": None, "y": None}
    assert track["points"][2]["x"] == 0.75
    assert track["points"][2]["y"] == 0.8
    assert track["points"][2]["conf"] == 0.88
    assert track["points"][2]["count"] == 2
    assert (tmp_path / "clip.mp4.track.json").exists()
    assert not (tmp_path / "clip.mp4.track.json.tmp").exists()

    cached = boundary_review.ensure_ball_track(clip)
    assert cached == track
    assert len(opens) == 1
    assert detector.calls == 3

    stat = os.stat(model)
    os.utime(model, (stat.st_atime + 5, stat.st_mtime + 5))
    refreshed = boundary_review.ensure_ball_track(clip)
    assert refreshed["points"] == track["points"]
    assert len(opens) == 2
    assert detector.calls == 6


def test_ball_track_requires_model(review_root, monkeypatch):
    monkeypatch.setattr(boundary_review, "find_model_file", lambda: None)
    with pytest.raises(RuntimeError, match="Kein ML-Modell"):
        boundary_review.ensure_ball_track("clip.mp4")
