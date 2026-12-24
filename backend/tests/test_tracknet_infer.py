import os
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ml.tracknet import infer
from ml.tracknet.model import HEIGHT, WIDTH


class StubSession:
    """Predicts a Gaussian blob whose x position follows the frame index."""

    def __init__(self):
        self.calls = 0
        self.inputs = []

    def run(self, _none, feeds):
        x = feeds["features"]
        assert x.ndim == 4 and x.shape[1] == 9 and x.shape[2:] == (HEIGHT, WIDTH)
        assert x.dtype == np.float32
        assert float(x.min()) >= 0.0 and float(x.max()) <= 1.0
        self.inputs.append(x)
        n = x.shape[0]
        out = np.zeros((n, 1, HEIGHT, WIDTH), dtype=np.float32)
        for i in range(n):
            self.calls += 1
            cx = int((0.2 + 0.3 * (self.calls % 10) / 10) * WIDTH)
            yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
            out[i, 0] = np.exp(-((xx - cx) ** 2 + (yy - HEIGHT // 2) ** 2) / 50.0)
        return [out]

    def get_inputs(self):
        class _In:
            name = "features"

        return [_In()]


@pytest.fixture
def stubbed_session(monkeypatch):
    session = StubSession()
    monkeypatch.setattr(infer, "_get_session", lambda _p: session)
    monkeypatch.setattr(infer, "find_tracknet_model", lambda: "stub.onnx")
    return session


def _write_video(path, frames: int, fps: float = 30.0):
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, (64, 48))
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    frame[:, :] = (10, 20, 30)  # BGR
    for _ in range(frames):
        writer.write(frame)
    writer.release()


def test_weighted_bce_pushes_the_right_way():
    import math

    import torch

    from ml.tracknet.model import weighted_bce

    def f(p, t):
        return float(weighted_bce(torch.full((1, 1, 1, 1), p), torch.full((1, 1, 1, 1), t)))

    # plain BCE: cost = -log(p) on ball pixels, -log(1-p) on background
    assert abs(f(0.9, 1.0) - -math.log(0.9)) < 1e-3
    assert f(0.1, 1.0) > 2.0  # ball pixel, missed -> expensive
    assert f(0.9, 0.0) > 2.0  # background, false positive -> expensive
    assert abs(f(0.1, 0.0) - -math.log(0.9)) < 1e-3
    # blob pixels at low p get a steep 1/p gradient, so localization is the
    # steepest descent direction (the old wBCE collapsed to a constant here)
    assert f(0.05, 1.0) - f(0.1, 1.0) > 0.5


def test_track_ball_grid_alignment(tmp_path, stubbed_session):
    path = str(tmp_path / "clip.avi")
    _write_video(path, frames=90, fps=30.0)  # 3 s -> 75 grid slots
    feats, times = infer.track_ball(path)
    assert times.shape[0] == 75
    assert np.allclose(np.diff(times), 1 / 25.0, atol=1e-6)
    visible = feats[:, 4] > 0
    # stride 4 -> about one detection per 4 slots
    assert 12 <= int(visible.sum()) <= 24
    slots = np.nonzero(visible)[0]
    assert np.all(np.diff(slots) <= 5)
    assert np.all((feats[visible, 0] > 0.1) & (feats[visible, 0] < 0.6))
    assert slots[0] < 4  # first slot reached (no off-by-one)
    # model input matches training: per frame RGB order, 3 spatially identical frames
    x = stubbed_session.inputs[0]
    assert abs(float(x[0, 0].mean()) - 30 / 255.0) < 0.03  # R
    assert abs(float(x[0, 1].mean()) - 20 / 255.0) < 0.03  # G
    assert abs(float(x[0, 2].mean()) - 10 / 255.0) < 0.03  # B


def test_dataset_applies_display_rotation(tmp_path, monkeypatch):
    import json

    import torch

    from app import video_processor
    from ml.tracknet import dataset as ds_module

    path = str(tmp_path / "clip.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 25, (64, 48))
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    frame[:, :32] = 255  # bright left half -> after 180 deg the right half is bright
    for _ in range(30):
        writer.write(frame)
    writer.release()

    ann = [{"match_id": 99, "frame_index": 10, "time_ms": 400.0, "has_ball": True,
            "bboxes": [[0.25, 0.5, 0.05, 0.05]]}]
    ann_path = tmp_path / "annotations.json"
    ann_path.write_text(json.dumps(ann), encoding="utf-8")
    monkeypatch.setattr(ds_module, "match_video_paths", lambda: {99: path})
    monkeypatch.setattr(video_processor, "get_display_rotation", lambda _p: 180)

    ds = ds_module.TrackNetDataset(annotations_path=str(ann_path), match_ids=[99])
    x, target = ds[0]
    assert x.shape == (9, HEIGHT, WIDTH) and target.shape == (1, HEIGHT, WIDTH)
    assert isinstance(x, torch.Tensor)
    # 180 deg display rotation: the bright left half ends up on the right
    left, right = float(x[0, :, :WIDTH // 2].mean()), float(x[0, :, WIDTH // 2 :].mean())
    assert right > left
    # bbox is in display coordinates (unflipped): cx = 0.25
    _, idx = target[0].view(-1).max(0)
    col = int(idx) % WIDTH
    assert abs(col - int(0.25 * WIDTH)) <= 2


def test_track_ball_window_offset(tmp_path, stubbed_session):
    path = str(tmp_path / "clip.avi")
    _write_video(path, frames=150, fps=30.0)  # 5 s
    # window [2 s, 4.5 s] -> local grid of ~62 slots, times start at 0
    feats, times = infer.track_ball(path, t_start=2.0, t_end=4.5)
    assert 55 <= times.shape[0] <= 65
    assert times[0] == 0.0
    assert np.allclose(np.diff(times), 1 / 25.0, atol=1e-6)
    assert (feats[:, 4] > 0).any()
