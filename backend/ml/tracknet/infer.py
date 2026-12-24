"""TrackNet ONNX inference: per-frame ball positions on a 25 fps grid.

Runs the heatmap model only every `stride` grid frames (0.16 s at stride 4)
and in batches — CPU inference for the full model is otherwise too slow for
whole videos. Output matches ml.features.ball: (T, 6) x/y/vx/vy/visible/side.
"""

import os
from typing import Optional

import cv2
import numpy as np

from ml.tracknet.model import HEIGHT, THRESHOLD, WIDTH

GRID_FPS = 25.0
DEFAULT_STRIDE = 4
DEFAULT_BATCH = 8

_session = None
_session_path = None


def find_tracknet_model() -> Optional[str]:
    # subdirectory: find_model_file() treats the newest data/models/*.onnx as
    # the YOLO ball detector — the tracker must stay invisible to it
    path = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data",
                     "models", "tracknet", "ball_tracknet.onnx")
    )
    return path if os.path.exists(path) else None


def _get_session(model_path: str):
    global _session, _session_path
    import onnxruntime as ort

    if _session is None or _session_path != model_path:
        _session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        _session_path = model_path
    return _session


def _decode(heatmap: np.ndarray) -> Optional[tuple[float, float, float]]:
    mask = heatmap > THRESHOLD
    if not mask.any():
        return None
    count, labels = cv2.connectedComponents(mask.astype(np.uint8))
    if count <= 1:
        return None
    sizes = np.bincount(labels.ravel())[1:]
    best = 1 + int(np.argmax(sizes))
    ys, xs = np.nonzero(labels == best)
    return float(xs.mean() / WIDTH), float(ys.mean() / HEIGHT), float(heatmap[ys, xs].max())


def track_ball(
    video_path: str,
    table_points: Optional[list] = None,
    t_start: float = 0.0,
    t_end: Optional[float] = None,
    stride: int = DEFAULT_STRIDE,
    batch: int = DEFAULT_BATCH,
    progress: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Returns (features (T, 6) on the LOCAL 25 fps grid, times (T,))."""
    session = _get_session(find_tracknet_model())
    input_name = session.get_inputs()[0].name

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

    from app.video_processor import get_display_rotation

    rotation_value = get_display_rotation(video_path)
    centroid_x = float(np.mean([p[0] for p in table_points])) if table_points else None

    features = np.zeros((t_count, 6), dtype=np.float32)
    # ring buffer of the last 3 grid frames + pending prediction windows
    ring: list[tuple[int, np.ndarray]] = []  # (slot, resized frame)
    pending: list[tuple[int, list[np.ndarray]]] = []
    next_center = 0  # stride pacing: next slot whose center should be predicted
    last_visible: Optional[tuple[int, float, float]] = None  # (slot, x, y)

    def flush():
        nonlocal pending, last_visible
        if not pending:
            return
        # same tensor layout as training (dataset.py): RGB, 0-1, (9, H, W)
        def to_tensor(frames):
            rgb = np.stack([f[:, :, ::-1] for f in frames])  # (3, H, W, 3)
            return rgb.transpose(0, 3, 1, 2).reshape(9, HEIGHT, WIDTH).astype(np.float32) / 255.0

        stack = np.stack([to_tensor(frames) for _, frames in pending])
        heatmaps = session.run(None, {input_name: stack})[0]
        for (slot, _), hm in zip(pending, heatmaps):
            det = _decode(hm[0])
            if det is not None:
                x, y, conf = det
                features[slot, 0] = x
                features[slot, 1] = y
                features[slot, 4] = conf
                if last_visible is not None:
                    prev_slot, prev_x, prev_y = last_visible
                    dt = (slot - prev_slot) / GRID_FPS
                    if dt > 0:
                        features[slot, 2] = (x - prev_x) / dt
                        features[slot, 3] = (y - prev_y) / dt
                if centroid_x is not None:
                    features[slot, 5] = 1.0 if x >= centroid_x else -1.0
                last_visible = (slot, x, y)
        pending = []

    def resized(frame: np.ndarray) -> np.ndarray:
        from app.video_processor import rotate_frame

        frame = rotate_frame(frame, rotation_value) if rotation_value else frame
        return cv2.resize(frame, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)

    cap.set(cv2.CAP_PROP_POS_MSEC, t_start * 1000) if t_start > 0 else None
    grid_frame_every = max(1.0, fps / GRID_FPS)  # video frames per grid slot
    frames_read = 0
    last_slot = -1
    while True:
        if frames_read < int(round((last_slot + 1) * grid_frame_every)):
            # not on the grid yet: grab (decode without conversion) and skip
            if not cap.grab():
                break
            frames_read += 1
            continue
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        frames_read += 1
        slot = int(round((frames_read - 1) / fps * GRID_FPS))
        if slot > last_slot:
            if slot >= t_count:
                break
            ring.append((slot, resized(frame)))
            if len(ring) > 3:
                ring = ring[-3:]
            if len(ring) == 3:
                center_slot = ring[1][0]
                if center_slot >= next_center and ring[0][0] < center_slot < ring[2][0]:
                    # input (before, center, after) on the 25 fps grid ->
                    # predict the center; slot gaps from fps rounding tolerated
                    pending.append((center_slot, [ring[0][1], ring[1][1], ring[2][1]]))
                    next_center = center_slot + stride
                    if len(pending) >= batch:
                        flush()
            last_slot = slot
        if progress and frames_read % 1000 == 0:
            print(f"  TrackNet: Frame {frames_read}/{total or '?'}")
    flush()
    cap.release()
    return features, times
