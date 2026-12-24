import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class StubSession:
    def __init__(self, prob):
        self.prob = prob.astype(np.float32)

    def run(self, _none, feeds):
        assert feeds["features"].shape == (1, len(self.prob), 90)
        return [self.prob[None]]


def _run(monkeypatch, prob, core_end=10.0):
    from app import end_model

    monkeypatch.setattr(end_model, "_get_session", lambda: StubSession(prob))
    x = np.zeros((len(prob), 90), dtype=np.float32)
    return end_model.refine_from_window(x, 0.0, core_end)


def test_refine_moves_end_earlier_when_tail_is_confident_out(monkeypatch):
    prob = np.full(400, 0.1, dtype=np.float32)
    prob[:101] = 0.9  # in play until frame 100 -> 4.0 s
    refined, diag = _run(monkeypatch, prob, core_end=10.0)
    assert refined == 4.0
    assert diag["decoded_frame"] == 100


def test_guard_keeps_original_when_cut_part_may_be_play(monkeypatch):
    prob = np.full(400, 0.25, dtype=np.float32)  # below exit but above guard
    prob[:101] = 0.9
    refined, diag = _run(monkeypatch, prob, core_end=10.0)
    assert refined is None
    assert "guard" in diag["reason"]


def test_no_decoded_segment_keeps_original(monkeypatch):
    refined, diag = _run(monkeypatch, np.full(400, 0.05, dtype=np.float32))
    assert refined is None
    assert "no in-play" in diag["reason"]


def test_rally_detection_hook_has_end_model():
    # regression: the hook called end_model.refine_end without importing the
    # module -> NameError swallowed by the per-candidate try/except
    from app import end_model, rally_detection

    assert rally_detection.end_model is end_model
