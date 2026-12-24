"""Ball features on a 25 fps grid from the ML detector.

Per grid frame: x/y (frame fractions), vx/vy (per second), visibility flag and
side relative to the net (sign of x minus the table polygon centroid, +1 right).
"""

import os
from typing import Optional

import cv2
import numpy as np

GRID_FPS = 25.0
FEATURE_DIM = 6  # x, y, vx, vy, visible, side


def _best_detection(detector, frame) -> Optional[tuple[float, float, float]]:
    detections = detector.detect(frame)
    if not detections:
        return None
    height, width = frame.shape[:2]
    best = max(detections, key=lambda d: d[4])
    return float(best[0]) / width, float(best[1]) / height, float(best[4])


def ball_features(
    video_path: str,
    table_points: Optional[list] = None,
    detector=None,
    progress: bool = False,
    t_start: float = 0.0,
    t_end: Optional[float] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Returns (features (T, 6) float32, times (T,) seconds on a 25 fps grid).

    With t_start/t_end the grid is LOCAL to the window (times start at 0);
    without them it covers the whole video. Uses the TrackNet heatmap model
    when data/models/ball_tracknet.onnx exists, else the YOLO ML detector.
    """
    from ml.tracknet.infer import find_tracknet_model

    if detector is None and find_tracknet_model() is not None:
        from ml.tracknet.infer import track_ball

        return track_ball(
            video_path, table_points, t_start=t_start, t_end=t_end, progress=progress
        )
    return _ball_features_yolo(video_path, table_points, detector, progress, t_start, t_end)


def _ball_features_yolo(
    video_path: str,
    table_points: Optional[list] = None,
    detector=None,
    progress: bool = False,
    t_start: float = 0.0,
    t_end: Optional[float] = None,
) -> tuple[np.ndarray, np.ndarray]:
    from app.ball_detector import MLBallDetector, find_model_file
    from app.video_processor import get_display_rotation, rotate_frame

    if detector is None:
        model_path = find_model_file()
        if not model_path:
            raise RuntimeError("Kein ML-Modell gefunden")
        detector = MLBallDetector(model_path)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Video nicht lesbar: {video_path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    video_duration = total / fps if total else 0.0
    window_end = video_duration if t_end is None else min(t_end, video_duration)
    duration = max(0.0, window_end - t_start)
    t_count = max(1, int(np.ceil(duration * GRID_FPS)))
    times = np.arange(t_count, dtype=np.float32) / GRID_FPS

    rotation = get_display_rotation(video_path)
    centroid_x = float(np.mean([p[0] for p in table_points])) if table_points else None

    # Sequential scan; only frames on the 25 fps grid are decoded+detected,
    # the rest are grabbed (no conversion) — 120 fps iPhone videos would
    # otherwise cost 4.8x more detector calls than needed.
    hits: dict[int, tuple[float, float, float]] = {}
    index = 0
    last_slot = -1
    next_needed = 0
    if t_start > 0:
        cap.set(cv2.CAP_PROP_POS_MSEC, t_start * 1000)
    while True:
        if index < next_needed:
            if not cap.grab():
                break
            index += 1
            continue
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        frame = rotate_frame(frame, rotation)
        slot = min(t_count - 1, int(round(index / fps * GRID_FPS)))
        if slot > last_slot:
            det = _best_detection(detector, frame)
            if det is not None:
                hits[slot] = det
            last_slot = slot
            next_needed = int(round((slot + 1) * fps / GRID_FPS))
        index += 1
        if progress and index % 2000 == 0:
            print(f"  Ball-Features: Frame {index}/{total or '?'}")
        if t_start + index / fps > window_end + 1.0:
            break
    cap.release()

    features = np.zeros((t_count, FEATURE_DIM), dtype=np.float32)
    last_x = last_y = None
    for i, t in enumerate(times):
        hit = hits.get(i)
        if hit is None:
            last_x = last_y = None
            continue
        x, y, conf = hit
        features[i, 0] = x
        features[i, 1] = y
        features[i, 4] = conf  # detection confidence doubles as visibility strength
        if last_x is not None:
            features[i, 2] = (x - last_x) * GRID_FPS
            features[i, 3] = (y - last_y) * GRID_FPS
        if centroid_x is not None:
            features[i, 5] = 1.0 if x >= centroid_x else -1.0
        last_x, last_y = x, y
    return features, times
