import os
import sys

import cv2
import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ml.features import audio, ball, pose


@pytest.fixture
def wav_path(tmp_path):
    sr = 22050
    y = 0.3 * np.sin(2 * np.pi * 440 * np.arange(sr * 3) / sr)
    y[sr : sr + 2000] += 0.8 * np.random.RandomState(0).randn(2000)  # impact burst
    path = str(tmp_path / "tone.wav")
    sf.write(path, y.astype(np.float32), sr)
    return path


class StubDetector:
    """Always sees a ball gliding from left to right at mid height."""

    def __init__(self):
        self.frame_index = 0

    def detect(self, frame):
        self.frame_index += 1
        h, w = frame.shape[:2]
        cx = w * (0.2 + 0.5 * min(1.0, self.frame_index / 100))
        bw, bh = 0.02 * w, 0.02 * h
        return [[cx - bw / 2, h / 2 - bh / 2, bw, bh, 0.9]]


def test_audio_features_shape_and_grid(wav_path):
    feats, times = audio.audio_features(wav_path)
    assert feats.dtype == np.float32
    assert feats.shape[1] == audio.FEATURE_DIM == 68
    assert times.shape[0] == feats.shape[0]
    # 3 s audio -> ~75 frames at 25 fps (within one frame tolerance)
    assert 73 <= feats.shape[0] <= 77
    assert np.allclose(np.diff(times), 1 / 25.0, atol=1e-6)
    # impact band energy rises during the burst (second 1)
    burst = int(times[(times > 1.0) & (times < 1.2)][0])
    assert feats[burst, audio.N_MELS + 1] > feats[10, audio.N_MELS + 1]


def test_ball_features_with_stub(tmp_path):
    path = str(tmp_path / "clip.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 25, (64, 48))
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    for _ in range(50):
        writer.write(frame)
    writer.release()

    table_points = [[0.1, 0.8], [0.9, 0.8], [0.9, 0.4], [0.1, 0.4]]
    feats, times = ball.ball_features(path, table_points, detector=StubDetector())
    assert feats.shape == (50, ball.FEATURE_DIM) == (50, 6)
    assert np.allclose(np.diff(times), 1 / 25.0, atol=1e-3)
    visible = feats[:, 4] > 0.5  # confidence doubles as visibility strength
    assert visible.sum() >= 25
    xs = feats[visible, 0]
    assert xs[0] < xs[-1]  # glides left -> right
    assert np.all(np.isin(feats[visible, 5], [-1.0, 1.0]))  # side relative to centroid 0.5
    vx = feats[visible, 2]
    assert np.all(vx[1:] > 0)


def test_pose_stub():
    times = np.arange(100, dtype=np.float32) / 25.0
    feats, out_times = pose.pose_features("whatever", times)
    assert feats.shape == (100, pose.FEATURE_DIM)
    assert np.all(feats == 0)
    assert np.allclose(out_times, times)
