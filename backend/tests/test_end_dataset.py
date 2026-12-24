import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ml.end_dataset import GRID_FPS, build_window
from ml.endmodel.decode import decode_end, target_end


def test_decode_end_hysteresis():
    p = np.zeros(100, dtype=np.float32)
    p[10:30] = 0.7  # clearly in play
    p[30:40] = 0.5  # between exit and enter -> stays in play
    p[40:] = 0.1  # low run -> exits after min_hold
    end = decode_end(p)
    assert 35 <= end <= 40  # last frame with p >= 0.4 before the low run

    assert decode_end(np.zeros(50)) == -1  # never entered
    p2 = np.zeros(60, dtype=np.float32)
    p2[5:] = 0.9  # stays in play until the end
    assert decode_end(p2) == 59


def test_target_end():
    y = np.zeros(50, dtype=np.float32)
    y[10:20] = 1.0
    assert target_end(y) == 19
    assert target_end(np.zeros(10)) == -1


def test_build_window_shape_and_target():
    times = np.arange(1000, dtype=np.float32) / GRID_FPS
    feats = np.random.RandomState(0).rand(1000, 90).astype(np.float32)
    window, target = build_window(feats, times, anchor=30.0, desired=(25.0, 30.0))
    assert window.shape == (400, 90)
    assert target.shape == (400,)
    # window covers [18 s, 34 s]; desired segment (25 s, 30 s] -> frames 175..300
    positive = np.nonzero(target > 0)[0]
    assert positive[0] == 176 and positive[-1] == 299
    # sin^2 ramp: 0 at the edge, rising to 1 four frames in
    assert target[175] == 0.0
    assert 0.1 < target[176] < 0.3
    assert target[180] == 1.0
    # frames after the anchor (300) are 0
    assert np.all(target[300:] == 0)


def test_build_window_not_a_rally_has_zero_target():
    times = np.arange(1000, dtype=np.float32) / GRID_FPS
    feats = np.zeros((1000, 90), dtype=np.float32)
    window, target = build_window(feats, times, anchor=20.0, desired=(21.0, 20.0))
    assert window.shape == (400, 90)
    assert np.all(target == 0)
