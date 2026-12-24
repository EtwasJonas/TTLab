"""Train the TrackNet ball tracker (leave-one-match-out validation).

Usage (from backend/):
    python -m ml.tracknet.train --val-match 9
    python -m ml.tracknet.train --val-match 9 --final   # train on all matches

Metric: F1 with 4 px tolerance at 288x512 between decoded and labeled center.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import numpy as np
import torch
from torch.utils.data import DataLoader

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
OUT_DIR = os.path.join(DATA_DIR, "tracknet")
BATCH = 4
LR = 1e-3  # official TrackNetV2 learning rate
MAX_EPOCHS = 30
PATIENCE = 8


def evaluate(model, loader, device) -> dict:
    from ml.tracknet.model import TOLERANCE_PX, decode_heatmap

    model.eval()
    tp = fp = fn = 0
    with torch.no_grad():
        for x, target in loader:
            pred = model(x.to(device)).cpu()
            for b in range(len(x)):
                det = decode_heatmap(pred[b, 0])
                tgt = decode_heatmap(target[b, 0])
                if tgt is None and det is None:
                    continue
                if tgt is not None and det is not None:
                    dist = float(np.hypot(det[0] - tgt[0], det[1] - tgt[1]))
                    if dist <= TOLERANCE_PX:
                        tp += 1
                    else:
                        fp += 1
                        fn += 1
                elif tgt is not None:
                    fn += 1
                else:
                    fp += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(precision, 3),
            "recall": round(recall, 3), "f1": round(f1, 3)}


def evaluate_loss(model, loader, device) -> float:
    from ml.tracknet.model import weighted_bce

    model.eval()
    total, n = 0.0, 0
    with torch.no_grad():
        for x, target in loader:
            pred = model(x.to(device)).cpu()
            total += float(weighted_bce(pred, target)) * len(x)
            n += len(x)
    return total / max(1, n)


def train_once(train_ds, val_ds, device, epochs: int, seed: int = 0):
    from ml.tracknet.model import TrackNet, weighted_bce

    torch.manual_seed(seed)
    model = TrackNet().to(device)
    loader = DataLoader(train_ds, batch_size=BATCH, shuffle=True, num_workers=0)
    val_loader = DataLoader(val_ds, batch_size=BATCH, num_workers=0)
    optimizer = torch.optim.Adam(model.parameters(), lr=LR)
    # select/early-stop on val loss: F1 with 4 px tolerance stays 0 for many
    # epochs while localization is still emerging (killed training at epoch 8)
    best_loss, best_state, best_epoch, best_f1, bad = float("inf"), None, 0, 0.0, 0
    for epoch in range(epochs):
        model.train()
        running = 0.0
        for x, target in loader:
            pred = model(x.to(device))
            loss = weighted_bce(pred, target.to(device))
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            running += float(loss)
        val_loss = evaluate_loss(model, val_loader, device)
        metrics = evaluate(model, val_loader, device)
        marker = ""
        if val_loss < best_loss:
            best_loss, best_epoch, best_f1, bad = val_loss, epoch, metrics["f1"], 0
            best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
            marker = " *"
        else:
            bad += 1
        print(
            f"  Epoche {epoch}: loss {running / max(1, len(loader)):.4f} "
            f"val_loss {val_loss:.4f} val {metrics}{marker}"
        )
        if bad >= PATIENCE:
            break
    model.load_state_dict(best_state)
    return model, best_epoch, best_f1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--val-match", type=int, default=None, help="Match als Validation (wenn genug Matches gelabelt)")
    parser.add_argument(
        "--val-frac", type=float, default=0.2,
        help="Anteil der letzten Frames pro Match als Validation (temporale Aufteilung)",
    )
    parser.add_argument("--final", action="store_true", help="Auf allen Matches trainieren")
    parser.add_argument("--epochs", type=int, default=MAX_EPOCHS)
    parser.add_argument("--limit", type=int, default=None, help="nur die ersten N Train-Frames (Rauchtest)")
    args = parser.parse_args()

    from ml.tracknet.dataset import TrackNetDataset

    device = torch.device("cpu")  # no NVIDIA GPU in this machine
    print(f"Device: {device}")

    results = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if args.final:
        train_ds = TrackNetDataset(flip=True, brightness=True)
        val_ds = TrackNetDataset(temporal_frac=args.val_frac)
        model, best_epoch, best_f1 = train_once(train_ds, val_ds, device, args.epochs)
        results["final"] = {"best_epoch": best_epoch, "val_f1": best_f1}
        os.makedirs(OUT_DIR, exist_ok=True)
        state_path = os.path.join(OUT_DIR, "tracknet_final.pt")
        torch.save(model.state_dict(), state_path)
        results["state"] = state_path
        print(f"Finalmodell gespeichert: {state_path}")
    else:
        base = TrackNetDataset()
        train_ds = TrackNetDataset(flip=True, brightness=True)
        if args.val_match is not None:
            # whole-match holdout: no frame of the validation match leaks into train
            val_ds = TrackNetDataset()
            val_ds.items = [a for a in base.items if a["match_id"] == args.val_match]
            train_ds.items = [a for a in base.items if a["match_id"] != args.val_match]
        else:
            val_ds = TrackNetDataset(temporal_frac=args.val_frac)
            val_keys = {(a["match_id"], a["frame_index"]) for a in val_ds.items}
            train_ds.items = [
                a for a in base.items if (a["match_id"], a["frame_index"]) not in val_keys
            ]
        if args.limit:
            train_ds.items = train_ds.items[: args.limit]
        print(f"Train: {len(train_ds)} Frames, Val: {len(val_ds)} Frames")
        model, best_epoch, best_f1 = train_once(train_ds, val_ds, device, args.epochs)
        results[f"fold_temporal_{args.val_frac}"] = {"best_epoch": best_epoch, "f1": best_f1}
        os.makedirs(OUT_DIR, exist_ok=True)
        state_path = os.path.join(OUT_DIR, f"tracknet_temporal.pt")
        torch.save(model.state_dict(), state_path)
        results["state"] = state_path
        print(f"Fold-Modell gespeichert: {state_path}")

    os.makedirs(OUT_DIR, exist_ok=True)
    results_path = os.path.join(OUT_DIR, "train_results.json")
    if os.path.exists(results_path):
        with open(results_path, encoding="utf-8") as f:
            existing = json.load(f)
        existing.update(results)
        results = existing
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"Ergebnisse: {results_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
