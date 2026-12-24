"""Build cached per-video features for the rally-end model.

Usage (from backend/):
    python -m ml.features.build --match 7
    python -m ml.features.build --all

Cache: data/features/match_{id}/{audio,ball,pose}.npz (resumable, atomic writes).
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
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
DB_PATH = os.path.join(DATA_DIR, "db", "ttlab.db")
FEATURES_DIR = os.path.join(DATA_DIR, "features")


def _save_npz(path: str, **arrays) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    buffer = io.BytesIO()
    np.savez_compressed(buffer, **arrays)
    tmp_path = path + ".tmp"
    with open(tmp_path, "wb") as f:
        f.write(buffer.getvalue())
    os.replace(tmp_path, path)


def _load_cached(path: str):
    if not os.path.exists(path):
        return None
    try:
        with np.load(path) as data:
            return {key: data[key] for key in data.files}
    except (OSError, ValueError) as e:
        print(f"[WARNUNG] Feature-Cache nicht lesbar ({path}): {e}")
        return None


def build_match(match_id: int, db_path: str = DB_PATH, force: bool = False) -> dict:
    from ml.features import audio, ball, pose

    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT file_path, table_points FROM matches WHERE id=?", (match_id,)
        ).fetchone()
    finally:
        con.close()
    if row is None:
        raise SystemExit(f"Match {match_id} nicht gefunden")
    video_path, table_points_raw = row
    if not video_path or not os.path.exists(video_path):
        raise SystemExit(f"Video nicht vorhanden: {video_path}")
    table_points = json.loads(table_points_raw) if table_points_raw else None

    out_dir = os.path.join(FEATURES_DIR, f"match_{match_id}")
    status = {}
    if force:
        for name in ("audio", "ball", "pose"):
            path = os.path.join(out_dir, f"{name}.npz")
            if os.path.exists(path):
                os.remove(path)

    audio_cache = _load_cached(os.path.join(out_dir, "audio.npz"))
    if audio_cache is None:
        print(f"Match {match_id}: Audio-Features ...")
        feats, times = audio.audio_features(video_path)
        _save_npz(
            os.path.join(out_dir, "audio.npz"),
            features=feats,
            times=times,
            built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        audio_cache = {"features": feats, "times": times}
    times = audio_cache["times"]

    ball_cache = _load_cached(os.path.join(out_dir, "ball.npz"))
    if ball_cache is None:
        print(f"Match {match_id}: Ball-Features (ML-Modell ueber alle Frames) ...")
        feats, _ = ball.ball_features(video_path, table_points, progress=True)
    else:
        feats = ball_cache["features"]
    # duration estimates (audio decode vs frame_count/fps) can differ by a few
    # frames of rounding — align the ball grid to the audio grid instead of
    # failing, the tail difference is well under 0.2 s
    if len(feats) != len(times):
        print(
            f"[WARNUNG] Ball-Gitter {len(feats)} != Audio-Gitter {len(times)}, angleichen"
        )
        if len(feats) > len(times):
            feats = feats[: len(times)]
        else:
            pad = np.zeros((len(times) - len(feats), feats.shape[1]), dtype=np.float32)
            feats = np.vstack([feats, pad])
        _save_npz(
            os.path.join(out_dir, "ball.npz"),
            features=feats,
            times=times,
            built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )

    pose_cache = _load_cached(os.path.join(out_dir, "pose.npz"))
    if pose_cache is None:
        feats_pose, _ = pose.pose_features(video_path, times)
        _save_npz(os.path.join(out_dir, "pose.npz"), features=feats_pose, times=times)
    status["audio_frames"] = int(len(times))
    print(f"Match {match_id}: Features bereit ({len(times)} Frames @ 25 fps) -> {out_dir}")
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--match", type=int)
    group.add_argument("--all", action="store_true")
    group.add_argument("--list", action="store_true", help="Cache-Status anzeigen")
    parser.add_argument("--force", action="store_true", help="Cache neu bauen")
    args = parser.parse_args()

    if args.list:
        if not os.path.isdir(FEATURES_DIR):
            print("Kein Feature-Cache vorhanden.")
            return 0
        for entry in sorted(os.listdir(FEATURES_DIR)):
            names = sorted(
                n[:-4] for n in os.listdir(os.path.join(FEATURES_DIR, entry)) if n.endswith(".npz")
            )
            print(f"{entry}: {', '.join(names) or 'leer'}")
        return 0

    if args.match is not None:
        build_match(args.match, force=args.force)
        return 0

    con = sqlite3.connect(DB_PATH)
    try:
        ids = [r[0] for r in con.execute("SELECT id FROM matches ORDER BY id")]
    finally:
        con.close()
    for match_id in ids:
        try:
            build_match(match_id, force=args.force)
        except SystemExit as e:
            print(f"[WARNUNG] Match {match_id} uebersprungen: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
