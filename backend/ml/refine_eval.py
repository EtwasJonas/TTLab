"""Evaluate the end-model refiner against human labels — fast path.

Uses the cached per-video features (data/features/match_X/*.npz) instead of
re-scanning the video: every rally window is sliced from the cache and pushed
through the ONNX end model. Seconds instead of hours.

Usage (from backend/): python -m ml.refine_eval --match 7 [--store]
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

import numpy as np

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data")
)
DB_PATH = os.path.join(DATA_DIR, "db", "ttlab.db")
FEATURES_DIR = os.path.join(DATA_DIR, "features")

GRID_FPS = 25.0
WINDOW_BEFORE = 12.0
WINDOW_AFTER = 4.0


def load_match_features(match_id: int) -> tuple[np.ndarray, np.ndarray]:
    parts = []
    times = None
    for name in ("audio", "ball", "pose"):
        path = os.path.join(FEATURES_DIR, f"match_{match_id}", f"{name}.npz")
        if not os.path.exists(path):
            raise SystemExit(f"Feature-Cache fehlt: {path} (erst ml.features.build laufen lassen)")
        with np.load(path) as data:
            parts.append(data["features"])
            if times is None:
                times = data["times"]
    feats = np.concatenate(parts, axis=1).astype(np.float32)
    return feats, np.asarray(times, dtype=np.float32)


def window_at(feats: np.ndarray, times: np.ndarray, anchor: float) -> np.ndarray:
    """Same window layout as ml.end_dataset.build_window (end-anchored, 16 s)."""
    w_len = int(round((WINDOW_BEFORE + WINDOW_AFTER) * GRID_FPS))
    idx0 = int(np.searchsorted(times, anchor - WINDOW_BEFORE))
    window = np.zeros((w_len, feats.shape[1]), dtype=np.float32)
    take = min(w_len, max(0, len(feats) - idx0))
    if take > 0:
        window[:take] = feats[idx0 : idx0 + take]
    return window


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", type=int, required=True)
    parser.add_argument("--store", action="store_true", help="Vorhersagen als JSON speichern")
    args = parser.parse_args()

    from app import end_model
    from ml.end_eval import evaluate, load_labels

    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute(
            "SELECT id, COALESCE(core_end, end_time) FROM rallies WHERE match_id=?", (args.match,)
        ).fetchall()
    finally:
        con.close()

    feats, times = load_match_features(args.match)
    labels = load_labels()
    known = {k for k in labels if k[0] == args.match}

    predictions = {}
    for rally_id, core_end in rows:
        window = window_at(feats, times, float(core_end))
        refined, diag = end_model.refine_from_window(window, float(core_end) - WINDOW_BEFORE, float(core_end))
        if refined is not None:
            predictions[str(rally_id)] = refined
        print(f"Rally {rally_id}: {core_end:.2f} -> {refined if refined is not None else '(behalten)'} {diag}")

    clip_ends = {(args.match, int(r)): e for r, e in predictions.items() if (args.match, int(r)) in known}
    stored = {
        (args.match, int(rally_id)): float(end)
        for rally_id, end in rows
        if (args.match, int(rally_id)) in known
    }

    print("\nGespeicherte Enden (Pipeline):")
    print(evaluate(stored).get(args.match) or evaluate(stored).get("total"))
    print("End-Modell:")
    print(evaluate(clip_ends).get(args.match) or evaluate(clip_ends).get("total"))

    if args.store:
        out_dir = os.path.join(DATA_DIR, "end_eval")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"refine_match_{args.match}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "_generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    str(args.match): predictions,
                },
                f,
                indent=2,
            )
        print(f"Gespeichert: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
