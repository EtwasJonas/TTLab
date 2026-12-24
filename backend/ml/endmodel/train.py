"""Train the rally-end TCN on the leave-one-match-out folds.

Usage (from backend/):
    python -m ml.endmodel.train                 # all folds + final model + ONNX
    python -m ml.endmodel.train --groups audio ball
    python -m ml.endmodel.train --folds-only    # no final retrain

Metrics per fold are computed from decoded end frames vs the soft target end;
results are written to data/endmodel/results_{tag}.json.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import numpy as np

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
OUT_DIR = os.path.join(DATA_DIR, "endmodel")

GRID_FPS = 25.0
ANCHOR_FRAME = int(12.0 * GRID_FPS)  # desired_end sits at this frame in every window
BATCH = 16
MAX_EPOCHS = 80
PATIENCE = 12
LR = 1e-3
END_WEIGHT = 2.0
END_WEIGHT_RADIUS = int(0.5 * GRID_FPS)  # frames around the anchor


def _weighted_bce(pred, target):
    import torch
    import torch.nn.functional as F

    weight = torch.ones_like(target)
    low = max(0, ANCHOR_FRAME - END_WEIGHT_RADIUS)
    high = ANCHOR_FRAME + END_WEIGHT_RADIUS
    weight[:, low : high + 1] = END_WEIGHT
    return (F.binary_cross_entropy(pred, target, weight=weight, reduction="mean"))


def _metrics(pred_ends: list[int], target_ends: list[int]) -> dict:
    pairs = [(p, t) for p, t in zip(pred_ends, target_ends) if p >= 0 and t >= 0]
    n = len(target_ends)
    if n == 0:
        return {"n": 0}
    deltas = [(p - t) / GRID_FPS for p, t in pairs]
    return {
        "n": n,
        "decoded": len(pairs),
        "mae": round(float(np.mean([abs(d) for d in deltas])), 3) if deltas else None,
        "bias": round(float(np.mean(deltas)), 3) if deltas else None,
        "within_0.5": round(100 * sum(1 for d in deltas if abs(d) <= 0.5) / n, 1),
        "cut_rate": round(100 * sum(1 for d in deltas if d < -0.3) / n, 1),
    }


def train_fold(x_train, y_train, x_val, y_val, groups, seed: int = 0, verbose: bool = True,
               epochs: int = MAX_EPOCHS, lr: float = LR, patience: int = PATIENCE):
    import torch
    from ml.endmodel.model import EndTCN, split_groups

    torch.manual_seed(seed)
    model = EndTCN(groups=groups)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    best_val, best_state, best_epoch, bad = float("inf"), None, 0, 0

    x_train_t = torch.from_numpy(x_train)
    y_train_t = torch.from_numpy(y_train)
    x_val_t = torch.from_numpy(x_val)
    y_val_t = torch.from_numpy(y_val)

    for epoch in range(epochs):
        model.train()
        perm = torch.randperm(len(x_train_t))
        for i in range(0, len(perm), BATCH):
            idx = perm[i : i + BATCH]
            pred = model(split_groups(x_train_t[idx], groups))
            loss = _weighted_bce(pred, y_train_t[idx])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            val_pred = model(split_groups(x_val_t, groups))
            val_loss = float(_weighted_bce(val_pred, y_val_t))
        if val_loss < best_val - 1e-4:
            best_val, best_epoch, bad = val_loss, epoch, 0
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
            if bad >= patience:
                break
        if verbose and epoch % 10 == 0:
            print(f"    Epoche {epoch}: val_loss {val_loss:.4f}")
    model.load_state_dict(best_state)
    model.eval()
    return model, best_epoch


def predict_ends(model, x, y, batch: int = 32, groups: dict = None):
    import torch
    from ml.endmodel.decode import decode_end, target_end
    from ml.endmodel.model import GROUPS, split_groups

    groups = groups or GROUPS
    preds = []
    with torch.no_grad():
        for i in range(0, len(x), batch):
            preds.append(model(split_groups(torch.from_numpy(x[i : i + batch]), groups)).numpy())
    prob = np.concatenate(preds, axis=0)
    pred_ends = [decode_end(prob[j]) for j in range(len(prob))]
    target_ends = [target_end(y[j]) for j in range(len(y))]
    return prob, pred_ends, target_ends


def run(groups: dict, folds_only: bool, tag: str, epochs: int = MAX_EPOCHS, lr: float = LR, patience: int = PATIENCE) -> dict:
    from ml.end_dataset import OUT_DIR as FOLD_DIR, FEATURE_ORDER
    from ml.endmodel.model import GROUPS

    # feature-group slicing against the full 90-dim dataset layout
    offsets, offset = {}, 0
    for name in FEATURE_ORDER:
        offsets[name] = (offset, offset + GROUPS[name])
        offset += GROUPS[name]
    cols = []
    selected = {name: GROUPS[name] for name in groups}
    for name in groups:
        lo, hi = offsets[name]
        cols.extend(range(lo, hi))

    fold_paths = sorted(
        os.path.join(FOLD_DIR, f) for f in os.listdir(FOLD_DIR) if f.startswith("fold_")
    )
    if not fold_paths:
        raise SystemExit("Keine Folds gefunden (erst python -m ml.end_dataset --force)")

    results = {"groups": list(groups), "folds": {}, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    best_epochs = []
    all_pred_ends, all_target_ends = [], []
    for path in fold_paths:
        held_out = os.path.basename(path)[5:-4]
        with np.load(path) as data:
            x = data["x"][:, :, cols]
            y = data["y"]
            meta = json.loads(str(data["meta"]))
        is_val = np.array([m["is_val"] for m in meta])
        if is_val.all() or not is_val.any():
            print(f"  Fold {held_out}: keine val/train-Aufteilung, uebersprungen")
            continue
        print(f"Fold {held_out} (val {int(is_val.sum())}, train {int((~is_val).sum())}) ...")
        model, best_epoch = train_fold(x[~is_val], y[~is_val], x[is_val], y[is_val], selected,
                                       epochs=epochs, lr=lr, patience=patience)
        best_epochs.append(best_epoch + 1)
        _, pred_ends, target_ends = predict_ends(model, x[is_val], y[is_val], groups=selected)
        metrics = _metrics(pred_ends, target_ends)
        results["folds"][held_out] = metrics
        all_pred_ends.extend(pred_ends)
        all_target_ends.extend(target_ends)
        print(f"  val: {metrics}")

    results["total"] = _metrics(all_pred_ends, all_target_ends)
    print(f"GESAMT (val ueber alle Folds): {results['total']}")

    if not folds_only:
        median_epochs = max(5, int(np.median(best_epochs))) if best_epochs else epochs
        print(f"Finalmodell: Training auf allen Matches ({median_epochs} Epochen) ...")
        # every fold file holds the identical x/y set, only is_val differs
        with np.load(fold_paths[0]) as data:
            x_all = data["x"][:, :, cols]
            y_all = data["y"]
        model, _ = train_fold(x_all, y_all, x_all[:1], y_all[:1], selected,
                              epochs=median_epochs, lr=lr, patience=patience)  # val unused
        os.makedirs(OUT_DIR, exist_ok=True)
        state_path = os.path.join(OUT_DIR, f"end_tcn_{tag}.pt")
        import torch

        torch.save(model.state_dict(), state_path)
        results["final_state"] = state_path
        results["final_epochs"] = median_epochs
        print(f"  gespeichert: {state_path}")

    os.makedirs(OUT_DIR, exist_ok=True)
    results_path = os.path.join(OUT_DIR, f"results_{tag}.json")
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"Ergebnisse: {results_path}")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--groups", nargs="+", default=["audio", "ball", "pose"], choices=list(["audio", "ball", "pose"])
    )
    parser.add_argument("--folds-only", action="store_true")
    parser.add_argument("--tag", default=None, help="Suffix fuer Ergebnis-/Modelldateien")
    parser.add_argument("--epochs", type=int, default=MAX_EPOCHS)
    parser.add_argument("--lr", type=float, default=LR)
    parser.add_argument("--patience", type=int, default=PATIENCE)
    args = parser.parse_args()
    tag = args.tag or "+".join(args.groups) or "all"
    run(dict.fromkeys(args.groups), args.folds_only, tag,
        epochs=args.epochs, lr=args.lr, patience=args.patience)
    return 0


if __name__ == "__main__":
    sys.exit(main())
