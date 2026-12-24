"""Pose features (stub for phase 2).

Real YOLO-pose features land in phase 3 together with the tracker; until then
this returns all zeros with the availability flag (column 0) set to 0 so the
feature matrix shape stays stable.
"""

import numpy as np

GRID_FPS = 25.0
FEATURE_DIM = 16  # col 0 = available flag, 15 zeros until phase 3


def pose_features(video_path: str, times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    features = np.zeros((len(times), FEATURE_DIM), dtype=np.float32)
    return features, times.astype(np.float32)
