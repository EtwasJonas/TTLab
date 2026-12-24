"""Ablation: train the end TCN with different feature groups and report.

Usage (from backend/): python -m ml.endmodel.ablation
Runs audio-only, ball-only, audio+ball, audio+ball+pose with the same folds
and decode, then prints one comparison table.
"""

import json
import os
import sys

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
OUT_DIR = os.path.join(DATA_DIR, "endmodel")

COMBOS = [
    ("audio",),
    ("ball",),
    ("audio", "ball"),
    ("audio", "ball", "pose"),
]


def main():
    from ml.endmodel.train import run

    for combo in COMBOS:
        tag = "+".join(combo)
        print(f"=== Ablation: {tag} ===")
        run(dict.fromkeys(combo), folds_only=True, tag=tag)

    print("\n=== Vergleich (val ueber alle Folds) ===")
    print(f"{'Gruppen':<22} {'MAE':>6} {'Bias':>6} {'<=0.5s':>7} {'cut':>6} {'n':>4}")
    for combo in COMBOS:
        tag = "+".join(combo)
        path = os.path.join(OUT_DIR, f"results_{tag}.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            total = json.load(f)["total"]
        if total.get("n", 0) == 0:
            continue
        mae = total.get("mae")
        bias = total.get("bias")
        print(
            f"{tag:<22} "
            f"{mae if mae is not None else '-':>6} "
            f"{bias if bias is not None else '-':>6} "
            f"{total['within_0.5']:>6.1f}% {total['cut_rate']:>5.1f}% {total['n']:>4}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
