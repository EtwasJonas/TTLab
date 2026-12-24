"""Rally-end metric against human boundary-review labels.

Loads data/boundary_review/match_*.json and compares clip ends (either the
stored DB values or a prediction file) against the human-labeled desired ends.

Usage:
    python -m ml.end_eval                 # stored clip ends from the DB
    python -m ml.end_eval --predictions p.json
Prediction file format: {"<match_id>": {"<rally_id>": end_seconds}}
"""

import argparse
import glob
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data")
)
REVIEW_DIR = os.path.join(DATA_DIR, "boundary_review")
DB_PATH = os.path.join(DATA_DIR, "db", "ttlab.db")
def _differs(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) > 0.01


def is_labeled(label: dict) -> bool:
    """Human-confirmed label: good, not_a_rally, or desired bounds changed.

    The review page pre-fills desired_start/end with the clip bounds, so a
    rally where only end_type or a note was set must not count as labeled.
    """
    if label.get("good") or label.get("not_a_rally"):
        return True
    return _differs(label.get("desired_start"), label.get("clip_start")) or _differs(
        label.get("desired_end"), label.get("clip_end")
    )


def label_end(label: dict) -> float | None:
    """Human-marked point end (core-end estimate) or None."""
    end = label.get("desired_end")
    if end is None and label.get("good"):
        end = label.get("clip_end")
    return float(end) if end is not None else None


def load_labels() -> dict:
    """All reviewed rally ends: {(match_id, rally_id): {"desired_end": seconds}}.

    Note: the 32 labels from 15.12.2026 were recorded while a 0.3 s end
    padding was active — good-as-is labels carry that tail in clip_end.
    """
    labels = {}
    for path in sorted(glob.glob(os.path.join(REVIEW_DIR, "match_*.json"))):
        match_id = int(os.path.basename(path)[6:-5])
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for rally_id, label in data.get("rallies", {}).items():
            if not is_labeled(label) or label.get("not_a_rally"):
                continue
            desired_end = label_end(label)
            if desired_end is None:
                continue
            labels[(match_id, int(rally_id))] = {"desired_end": desired_end}
    return labels


def load_stored_ends() -> dict:
    """Current clip ends from the DB: {(match_id, rally_id): end_seconds}."""
    ends = {}
    con = sqlite3.connect(DB_PATH)
    try:
        for match_id, rally_id, end in con.execute(
            "SELECT match_id, id, COALESCE(core_end, end_time) FROM rallies"
        ):
            ends[(match_id, rally_id)] = float(end)
    finally:
        con.close()
    return ends


def metrics(signed: list) -> dict:
    """signed: prediction - desired_end. cut_rate = share of real play cut short."""
    n = len(signed)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "mae": round(sum(abs(e) for e in signed) / n, 3),
        "bias": round(sum(signed) / n, 3),
        "within_0.3": round(100 * sum(1 for e in signed if abs(e) <= 0.3) / n, 1),
        "within_0.5": round(100 * sum(1 for e in signed if abs(e) <= 0.5) / n, 1),
        "within_1.0": round(100 * sum(1 for e in signed if abs(e) <= 1.0) / n, 1),
        "cut_rate": round(100 * sum(1 for e in signed if e < -0.3) / n, 1),
    }


def evaluate(clip_ends: dict) -> dict:
    """clip_ends: {(match_id, rally_id): end_seconds} -> per-match + total metrics."""
    labels = load_labels()
    per_match = {}
    for (match_id, rally_id), label in labels.items():
        end = clip_ends.get((match_id, rally_id))
        if end is None:
            continue
        per_match.setdefault(match_id, []).append(end - label["desired_end"])
    out = {}
    for match_id, deltas in sorted(per_match.items()):
        out[match_id] = metrics(deltas)
    out["total"] = metrics([d for deltas in per_match.values() for d in deltas])
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", help="JSON file {(match_id): {(rally_id): end}}")
    args = parser.parse_args()

    if args.predictions:
        with open(args.predictions, encoding="utf-8") as f:
            raw = json.load(f)
        clip_ends = {
            (int(m), int(r)): float(e)
            for m, rallies in raw.items()
            for r, e in rallies.items()
        }
        source = args.predictions
    else:
        clip_ends = load_stored_ends()
        source = "stored DB clip ends"

    result = evaluate(clip_ends)
    result["_source"] = source
    result["_generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    print(f"Rally-End-Metriken ({source})")
    print(f"{'Match':>6} {'n':>4} {'MAE':>6} {'Bias':>6} {'<=0.3s':>7} {'<=0.5s':>7} {'<=1.0s':>7} {'cut':>6}")
    for key, m in result.items():
        if not isinstance(m, dict) or m.get("n", 0) == 0:
            continue
        name = "total" if key == "total" else f"#{key}"
        print(
            f"{name:>6} {m['n']:>4} {m['mae']:>6.2f} {m['bias']:>6.2f} "
            f"{m['within_0.3']:>6.1f}% {m['within_0.5']:>6.1f}% {m['within_1.0']:>6.1f}% {m['cut_rate']:>5.1f}%"
        )

    out_dir = os.path.join(DATA_DIR, "end_eval")
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"end_eval_{stamp}.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"Gespeichert: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
