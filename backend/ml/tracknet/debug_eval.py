"""Diagnostic: F1 + activation stats of a saved TrackNet checkpoint on train/val.

Usage (from backend/): python -m ml.tracknet.debug_eval [--state data/tracknet/tracknet_temporal.pt]
"""

import argparse
import os
import sys

import numpy as np
import torch
from torch.utils.data import DataLoader

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
DEFAULT_STATE = os.path.join(DATA_DIR, "tracknet", "tracknet_temporal.pt")


def eval_split(model, ds, device, thresholds, limit=None):
    from ml.tracknet.model import TOLERANCE_PX, decode_heatmap

    if limit:
        ds.items = ds.items[:limit]
    loader = DataLoader(ds, batch_size=4, num_workers=0)
    model.eval()
    stats = {t: {"tp": 0, "fp": 0, "fn": 0} for t in thresholds}
    maxima = []
    with torch.no_grad():
        for x, target in loader:
            pred = model(x.to(device)).cpu()
            for b in range(len(x)):
                hm = pred[b, 0]
                maxima.append(float(hm.max()))
                tgt = decode_heatmap(target[b, 0])
                for t in thresholds:
                    det = decode_heatmap(hm, threshold=t)
                    if tgt is None and det is None:
                        continue
                    if tgt is not None and det is not None:
                        dist = float(np.hypot(det[0] - tgt[0], det[1] - tgt[1]))
                        if dist <= TOLERANCE_PX:
                            stats[t]["tp"] += 1
                        else:
                            stats[t]["fp"] += 1
                            stats[t]["fn"] += 1
                    elif tgt is not None:
                        stats[t]["fn"] += 1
                    else:
                        stats[t]["fp"] += 1
    lines = []
    n = max(1, len(maxima))
    for t in thresholds:
        s = stats[t]
        p = s["tp"] / (s["tp"] + s["fp"]) if s["tp"] + s["fp"] else 0.0
        r = s["tp"] / (s["tp"] + s["fn"]) if s["tp"] + s["fn"] else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        lines.append(f"    thr {t}: F1 {f1:.3f} (P {p:.3f} R {r:.3f}) tp {s['tp']} fp {s['fp']} fn {s['fn']}")
    print(f"  heatmap max: mean {np.mean(maxima):.3f} median {np.median(maxima):.3f} p90 {np.percentile(maxima, 90):.3f} (n={n})")
    for line in lines:
        print(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--limit", type=int, default=None, help="nur die ersten N Frames je Split")
    parser.add_argument("--val-only", action="store_true", help="Train-Split ueberspringen")
    args = parser.parse_args()

    from ml.tracknet.dataset import TrackNetDataset
    from ml.tracknet.model import TrackNet

    device = torch.device("cpu")
    model = TrackNet()
    model.load_state_dict(torch.load(args.state, map_location=device))
    print(f"State: {args.state}")

    val_ds = TrackNetDataset(temporal_frac=0.2)
    val_keys = {(a["match_id"], a["frame_index"]) for a in val_ds.items}
    train_ds = TrackNetDataset()
    train_ds.items = [
        a for a in train_ds.items if (a["match_id"], a["frame_index"]) not in val_keys
    ]
    if not args.val_only:
        print(f"Train: {len(train_ds)} Frames")
        eval_split(model, train_ds, device, [0.5, 0.3, 0.2, 0.1], limit=args.limit)
    print(f"Val: {len(val_ds)} Frames")
    eval_split(model, val_ds, device, [0.5, 0.3, 0.2, 0.1], limit=args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
