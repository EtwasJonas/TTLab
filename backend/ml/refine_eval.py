"""Evaluate the end-model refiner against human labels without a re-analysis.

Loads a match's stored rallies (core_end), runs app.end_model.refine_end per
rally, writes a predictions JSON and prints the end metric comparison.

Usage (from backend/): python -m ml.refine_eval --match 7 [--store]
"""

import argparse
import json
import os
import sqlite3
import sys

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data")
)
DB_PATH = os.path.join(DATA_DIR, "db", "ttlab.db")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", type=int, required=True)
    parser.add_argument("--store", action="store_true", help="Vorhersagen als JSON speichern")
    args = parser.parse_args()

    from app import end_model
    from app.ball_detector import create_ball_detector
    from ml.end_eval import evaluate, load_labels

    con = sqlite3.connect(DB_PATH)
    try:
        video_path, table_points_raw = con.execute(
            "SELECT file_path, table_points FROM matches WHERE id=?", (args.match,)
        ).fetchone()
        rows = con.execute(
            "SELECT id, COALESCE(core_end, end_time) FROM rallies WHERE match_id=?", (args.match,)
        ).fetchall()
    finally:
        con.close()
    table_points = json.loads(table_points_raw) if table_points_raw else None
    detector = create_ball_detector()

    predictions = {}
    for rally_id, core_end in rows:
        refined, diag = end_model.refine_end(
            video_path, float(core_end), table_points, detector
        )
        if refined is not None:
            predictions[str(rally_id)] = refined
        print(f"Rally {rally_id}: {core_end:.2f} -> {refined if refined is not None else '(behalten)'} {diag}")

    labels = load_labels()
    known = {k for k in labels if k[0] == args.match}
    clip_ends = {(args.match, int(r)): e for r, e in predictions.items() if (args.match, int(r)) in known}

    print("\nGespeicherte Enden (Pipeline):")
    stored = {
        (args.match, int(rally_id)): float(end)
        for rally_id, end in rows
        if (args.match, int(rally_id)) in known
    }
    baseline = evaluate(stored)
    print(baseline.get(args.match) or baseline.get("total"))
    print("End-Modell:")
    refined_metrics = evaluate(clip_ends)
    print(refined_metrics.get(args.match) or refined_metrics.get("total"))

    if args.store:
        out_dir = os.path.join(DATA_DIR, "end_eval")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, f"refine_match_{args.match}.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({str(args.match): predictions}, f, indent=2)
        print(f"Gespeichert: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
