"""Training windows + per-frame in-play targets for the rally-end model.

Window design (end-anchored): every sample is a fixed 16 s window ending 4 s
after the anchor. Anchor = desired_end (training) or the pipeline's core_end
(inference later). The model learns where inside this window play actually
stops, which keeps train/inference layouts identical.

Targets: 1 between desired_start and desired_end with a sin^2 ramp over the
4 frames at both edges (TTNet-style soft labels). not_a_rally clips -> all 0.
Only human-confirmed labels count (ml.end_eval.is_labeled). Note: the first
labels (15.12.2026) were recorded with a 0.3 s end padding active, so
good-as-is labels from that batch carry that tail; treat as label noise.

Folds are split strictly BY MATCH (leave-one-match-out).
"""

import argparse
import io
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
REVIEW_DIR = os.path.join(DATA_DIR, "boundary_review")
FEATURES_DIR = os.path.join(DATA_DIR, "features")
OUT_DIR = os.path.join(DATA_DIR, "end_dataset")

GRID_FPS = 25.0
WINDOW_BEFORE = 12.0  # seconds before the anchor
WINDOW_AFTER = 4.0  # seconds after the anchor
RAMP_FRAMES = 4
FEATURE_ORDER = ("audio", "ball", "pose")


def load_all_labels() -> dict:
    """{(match_id, rally_id): raw label dict} for every reviewed rally."""
    import glob

    labels = {}
    for path in sorted(glob.glob(os.path.join(REVIEW_DIR, "match_*.json"))):
        match_id = int(os.path.basename(path)[6:-5])
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for rally_id, label in data.get("rallies", {}).items():
            labels[(match_id, int(rally_id))] = label
    return labels


def load_features(match_id: int) -> tuple[np.ndarray, np.ndarray]:
    """Concatenated (T, F) features + (T,) times for a match (audio+ball+pose)."""
    parts = []
    times = None
    for name in FEATURE_ORDER:
        path = os.path.join(FEATURES_DIR, f"match_{match_id}", f"{name}.npz")
        if not os.path.exists(path):
            raise SystemExit(f"Feature-Cache fehlt: {path} (erst ml.features.build laufen lassen)")
        with np.load(path) as data:
            feats = data["features"]
            if times is None:
                times = data["times"]
            elif len(data["times"]) != len(times):
                raise SystemExit(f"Gitter-Laengen passen nicht zusammen: {path}")
        parts.append(feats)
    return np.concatenate(parts, axis=1).astype(np.float32), times


def build_window(feats: np.ndarray, times: np.ndarray, anchor: float, desired: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Fixed-size window around the anchor + soft in-play target."""
    w_len = int(round((WINDOW_BEFORE + WINDOW_AFTER) * GRID_FPS))
    grid_start = anchor - WINDOW_BEFORE
    idx0 = int(np.searchsorted(times, grid_start))
    window = np.zeros((w_len, feats.shape[1]), dtype=np.float32)
    take = min(w_len, max(0, len(feats) - idx0))
    if take > 0:
        window[:take] = feats[idx0 : idx0 + take]

    target = np.zeros(w_len, dtype=np.float32)
    s, e = desired
    # segment position relative to the window, in frames on the global grid
    fs = int(np.ceil((s - times[0]) * GRID_FPS)) - idx0
    fe = int(np.floor((e - times[0]) * GRID_FPS)) - idx0
    fs, fe = max(fs, 0), min(fe, w_len - 1)
    if fe >= fs:
        target[fs : fe + 1] = 1.0
        dist = np.minimum(np.arange(fs, fe + 1) - fs, fe - np.arange(fs, fe + 1))
        ramp = np.sin(np.pi / 2 * np.minimum(dist, RAMP_FRAMES) / RAMP_FRAMES) ** 2
        target[fs : fe + 1] = ramp.astype(np.float32)
    return window, target


def build_folds(force: bool = False) -> list[dict]:
    from ml.end_eval import is_labeled, label_end

    labels = load_all_labels()
    by_match: dict[int, list] = {}
    for (match_id, rally_id), label in labels.items():
        if not is_labeled(label):
            continue
        by_match.setdefault(match_id, []).append((rally_id, label))

    features_cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for match_id in sorted(by_match):
        try:
            features_cache[match_id] = load_features(match_id)
        except SystemExit as e:
            print(f"[WARNUNG] Match {match_id} uebersprungen: {e}")
    folds = []
    for held_out in sorted(features_cache):
        out_path = os.path.join(OUT_DIR, f"fold_{held_out}.npz")
        if os.path.exists(out_path) and not force:
            folds.append({"held_out": held_out, "path": out_path, "skipped": True})
            continue
        windows, targets, meta = [], [], []
        for match_id in sorted(features_cache):
            feats, times = features_cache[match_id]
            for rally_id, label in by_match[match_id]:
                desired_end = label_end(label)
                if desired_end is None:
                    desired_end = label.get("clip_end")
                if desired_end is None:
                    continue
                desired_start = label.get("desired_start") or label.get("clip_start")
                if label.get("not_a_rally"):
                    desired = (desired_end + 1.0, desired_end)  # empty segment -> all-zero target
                else:
                    desired = (desired_start, desired_end)
                window, target = build_window(feats, times, desired_end, desired)
                windows.append(window)
                targets.append(target)
                meta.append(
                    {
                        "match_id": match_id,
                        "rally_id": rally_id,
                        "anchor": float(desired_end),
                        "window_start": float(max(0.0, desired_end - WINDOW_BEFORE)),
                        "is_val": match_id == held_out,
                    }
                )
        os.makedirs(OUT_DIR, exist_ok=True)
        buffer = io.BytesIO()
        np.savez_compressed(
            buffer,
            x=np.stack(windows),
            y=np.stack(targets),
            meta=json.dumps(meta),
            built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        tmp_path = out_path + ".tmp"
        with open(tmp_path, "wb") as f:
            f.write(buffer.getvalue())
        os.replace(tmp_path, out_path)
        folds.append(
            {
                "held_out": held_out,
                "path": out_path,
                "n_total": len(windows),
                "n_val": sum(1 for m in meta if m["is_val"]),
                "positive_ratio": round(float(np.mean(np.concatenate(targets))), 3),
            }
        )
    return folds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="Folds neu bauen")
    parser.add_argument("--info", action="store_true", help="Nur Zusammenfassung zeigen")
    args = parser.parse_args()

    if args.info:
        if not os.path.isdir(OUT_DIR):
            print("Keine Folds vorhanden.")
            return 0
        for path in sorted(os.listdir(OUT_DIR)):
            with np.load(os.path.join(OUT_DIR, path)) as data:
                meta = json.loads(str(data["meta"]))
                val = [m for m in meta if m["is_val"]]
                print(f"{path}: {len(meta)} Samples, {len(val)} val, x{data['x'].shape}")
        return 0

    folds = build_folds(force=args.force)
    for fold in folds:
        if fold.get("skipped"):
            print(f"Fold (Match {fold['held_out']} zurueckgehalten): existiert, uebersprungen")
        else:
            print(
                f"Fold (Match {fold['held_out']} zurueckgehalten): {fold['n_total']} Samples, "
                f"{fold['n_val']} val, Positiv-Anteil {fold['positive_ratio']}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
