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

    def run(self, _none, feeds):
        x = feeds["features"]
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
    for _ in range(frames):
        writer.write(frame)
    writer.release()


def test_weighted_bce_pushes_the_right_way():
    import torch

    from ml.tracknet.model import weighted_bce

    def f(p, t):
        return float(weighted_bce(torch.full((1, 1, 1, 1), p), torch.full((1, 1, 1, 1), t)))

    assert f(0.9, 1.0) < 0.05  # ball pixel, correct -> cheap
    assert f(0.1, 1.0) > 1.0  # ball pixel, missed -> expensive
    assert f(0.9, 0.0) > 1.0  # background, false positive -> expensive
    assert f(0.1, 0.0) < 0.05  # background, correct -> cheap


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


def test_track_ball_window_offset(tmp_path, stubbed_session):
    path = str(tmp_path / "clip.avi")
    _write_video(path, frames=150, fps=30.0)  # 5 s
    # window [2 s, 4.5 s] -> local grid of ~62 slots, times start at 0
    feats, times = infer.track_ball(path, t_start=2.0, t_end=4.5)
    assert 55 <= times.shape[0] <= 65
    assert times[0] == 0.0
    assert np.allclose(np.diff(times), 1 / 25.0, atol=1e-6)
    assert (feats[:, 4] > 0).any()
