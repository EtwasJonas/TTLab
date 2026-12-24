import os
import sys

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ml.endmodel.decode import decode_end
from ml.endmodel.model import EndTCN, split_groups
from ml.endmodel.train import _metrics, _weighted_bce, predict_ends


def test_split_groups_offsets():
    x = torch.arange(2 * 5 * 90, dtype=torch.float32).reshape(2, 5, 90)
    groups = split_groups(x)
    assert groups["audio"].shape == (2, 5, 68)
    assert groups["ball"].shape == (2, 5, 6)
    assert groups["pose"].shape == (2, 5, 16)
    assert float(groups["ball"][0, 0, 0]) == 68.0  # ball starts after 68 audio dims
    assert float(groups["pose"][0, 0, 0]) == 74.0


def test_end_tcn_forward_shapes():
    model = EndTCN()
    x = split_groups(torch.rand(2, 40, 90))
    out = model(x)
    assert out.shape == (2, 40)
    assert float(out.min()) >= 0.0 and float(out.max()) <= 1.0


def test_split_groups_selected_ball_only():
    # ablation subset: x carries only the selected columns
    x = torch.arange(2 * 5 * 6, dtype=torch.float32).reshape(2, 5, 6)
    groups = split_groups(x, {"ball": 6})
    assert groups["ball"].shape == (2, 5, 6)
    assert float(groups["ball"][0, 0, 0]) == 0.0
    model = EndTCN(groups={"ball": 6})
    out = model(groups)
    assert out.shape == (2, 5)


def test_weighted_bce_and_metrics():
    pred = torch.full((1, 40), 0.5)
    target = torch.zeros(1, 40)
    target[0, 10:20] = 1.0
    loss = _weighted_bce(pred, target)
    assert torch.isfinite(loss)
    # perfect prediction at frame 19, target end 19
    m = _metrics([19], [19])
    assert m["mae"] == 0.0 and m["within_0.5"] == 100.0 and m["cut_rate"] == 0.0
    m2 = _metrics([16], [19])  # cut 3 frames = 0.12 s -> not a cut, within 0.5
    assert m2["within_0.5"] == 100.0
    m3 = _metrics([10], [19])  # 0.36 s early -> a cut, still within 0.5 s
    assert m3["cut_rate"] == 100.0 and m3["within_0.5"] == 100.0
    m4 = _metrics([5], [19])  # 0.56 s early -> cut and outside 0.5 s
    assert m4["cut_rate"] == 100.0 and m4["within_0.5"] == 0.0


def test_predict_ends_smoke():
    model = EndTCN()
    model.eval()
    x = np.random.RandomState(0).rand(2, 40, 90).astype(np.float32)
    y = np.zeros((2, 40), dtype=np.float32)
    y[:, 5:25] = 1.0
    prob, pred_ends, target_ends = predict_ends(model, x, y)
    assert prob.shape == (2, 40)
    assert len(pred_ends) == len(target_ends) == 2
    assert all(t == 24 for t in target_ends)
