"""Rally-end refinement with the trained TCN (TTLAB_END_MODEL=on).

For each rally candidate the model looks at a 16 s window ending 4 s after the
pipeline's core_end and predicts per-frame in-play probability; the decoded
last in-play frame becomes the refined core_end. Any failure returns the
original core_end (analysis never aborts because of the end model).
"""

import os

import numpy as np

END_MODEL_ENV = "TTLAB_END_MODEL"
WINDOW_BEFORE = 12.0
WINDOW_AFTER = 4.0
GRID_FPS = 25.0
NEVER_MOVE_GUARD = 0.2  # mean in-play probability required over the cut part

_model_session = None
_model_path_used = None
_model_lock = None


def is_enabled() -> bool:
    return os.getenv(END_MODEL_ENV, "off").strip().lower() == "on"


def model_path() -> str:
    # subdirectory on purpose: find_model_file() picks the newest *.onnx in
    # data/models/ as the BALL detector — the end model must stay invisible
    return os.path.normpath(
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "models", "end", "rally_end_tcn.onnx"
        )
    )


def _get_session():
    global _model_session, _model_path_used, _model_lock
    import threading

    import onnxruntime as ort

    if _model_lock is None:
        _model_lock = threading.Lock()
    path = model_path()
    with _model_lock:
        if _model_session is None or _model_path_used != path:
            if not os.path.exists(path):
                raise RuntimeError(f"End-Modell nicht gefunden: {path}")
            _model_session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
            _model_path_used = path
        return _model_session


def refine_from_window(x: np.ndarray, window_start: float, core_end: float) -> tuple[float | None, dict]:
    """Run the TCN on a ready-built (T, F) window and decode the refined end."""
    import numpy as np

    from ml.endmodel.decode import decode_end

    session = _get_session()
    prob = session.run(None, {"features": x[None].astype(np.float32)})[0][0]
    n = len(prob)
    end_frame = decode_end(prob)
    if end_frame < 0:
        return None, {"reason": "no in-play segment decoded"}
    refined = window_start + end_frame / GRID_FPS

    # never-cut guard: only move earlier when the model is confident that the
    # cut part is out of play (plan rule from phase 6).
    if refined < core_end:
        cut_lo = max(0, int(np.ceil((refined - window_start) * GRID_FPS)))
        cut_hi = min(n, int((core_end - window_start) * GRID_FPS))
        if cut_hi > cut_lo:
            mean_prob = float(np.mean(prob[cut_lo:cut_hi]))
            if mean_prob >= NEVER_MOVE_GUARD:
                return None, {"reason": f"guard: mean P {mean_prob:.2f} over cut part"}
    return round(refined, 2), {"decoded_frame": end_frame, "window_start": round(window_start, 2)}


def refine_end(
    video_path: str,
    core_end: float,
    table_points: list | None = None,
    ball_detector=None,
) -> tuple[float | None, dict]:
    """Returns (refined_end | None, diagnostics). None = keep the original end."""
    import numpy as np

    from ml.features import audio, ball

    window_start = max(0.0, core_end - WINDOW_BEFORE)
    audio_feats, times = audio.audio_features(
        video_path, offset=window_start, duration=WINDOW_BEFORE + WINDOW_AFTER
    )
    ball_feats, _ = ball.ball_features(
        video_path,
        table_points,
        detector=ball_detector,
        t_start=window_start,
        t_end=window_start + WINDOW_BEFORE + WINDOW_AFTER,
    )
    n = min(len(audio_feats), len(ball_feats), int((WINDOW_BEFORE + WINDOW_AFTER) * GRID_FPS))
    if n < int(2.0 * GRID_FPS):
        return None, {"reason": "window too short"}
    # pose group is a zero stub until phase 3 ships real pose features
    pose_zeros = np.zeros((n, 16), dtype=np.float32)
    x = np.concatenate([audio_feats[:n], ball_feats[:n], pose_zeros], axis=1, dtype=np.float32)
    return refine_from_window(x, window_start, core_end)
