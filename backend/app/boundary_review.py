"""Storage and preview clips for manual rally boundary review.

Labels are saved separately from the database under data/boundary_review/.
The review page never modifies matches or rallies; it only reads them and
stores desired clip boundaries for offline tuning.
"""

import json
import os
import threading
from datetime import datetime, timezone

import cv2

from app.ball_detector import MLBallDetector, find_model_file
from app.video_processor import VideoProcessor, get_display_rotation, rotate_frame

_PREVIEW_PADDING = 2.0
BALL_TRACK_FPS = 8.0
_DEFAULT_REVIEW_PATH = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "boundary_review")
)
REVIEW_PATH = os.getenv("BOUNDARY_REVIEW_PATH", _DEFAULT_REVIEW_PATH)
_preview_lock = threading.Lock()
_track_lock = threading.Lock()
_ml_detector = None
_ml_detector_path = None
_ml_detector_lock = threading.Lock()


def _review_file(match_id: int) -> str:
    return os.path.join(REVIEW_PATH, f"match_{int(match_id)}.json")


def _empty_reviews(match_id: int) -> dict:
    return {"match_id": int(match_id), "updated_at": None, "rallies": {}}


def load_reviews(match_id: int) -> dict:
    path = _review_file(match_id)
    if not os.path.exists(path):
        return _empty_reviews(match_id)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"[WARNUNG] Boundary-Review-Datei nicht lesbar ({path}): {e}")
        return _empty_reviews(match_id)
    if not isinstance(data, dict) or not isinstance(data.get("rallies"), dict):
        return _empty_reviews(match_id)
    return {
        "match_id": int(match_id),
        "updated_at": data.get("updated_at"),
        "rallies": data["rallies"],
    }


def save_reviews(match_id: int, rallies: dict) -> dict:
    os.makedirs(REVIEW_PATH, exist_ok=True)
    payload = {
        "match_id": int(match_id),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rallies": rallies,
    }
    path = _review_file(match_id)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)
    return payload


def preview_bounds(start_time: float, end_time: float, duration: float | None) -> tuple[float, float]:
    start = max(0.0, float(start_time) - _PREVIEW_PADDING)
    limit = float(duration) if duration and duration > 0 else float(end_time) + _PREVIEW_PADDING
    end = min(limit, float(end_time) + _PREVIEW_PADDING)
    if end <= start:
        end = start + 0.5
    return start, end


def preview_path(match_id: int, rally_id: int, start: float, end: float) -> str:
    start_ms = round(start * 1000)
    end_ms = round(end * 1000)
    filename = f"match_{int(match_id)}_rally_{int(rally_id)}_{start_ms}_{end_ms}.mp4"
    return os.path.join(REVIEW_PATH, "previews", filename)


def ensure_preview_clip(
    video_path: str, match_id: int, rally_id: int, start: float, end: float
) -> str:
    out_path = preview_path(match_id, rally_id, start, end)
    if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
        return out_path

    with _preview_lock:
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            return out_path
        previews_dir = os.path.dirname(out_path)
        os.makedirs(previews_dir, exist_ok=True)
        tmp_path = os.path.join(previews_dir, f".{os.path.basename(out_path)}.{threading.get_ident()}.tmp.mp4")
        try:
            VideoProcessor(previews_dir)._extract_clip(video_path, tmp_path, start, end)
            if not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
                raise RuntimeError("Vorschau-Clip ist leer")
            os.replace(tmp_path, out_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    return out_path


def _get_ml_detector(model_path: str):
    global _ml_detector, _ml_detector_path
    if _ml_detector is not None and _ml_detector_path == model_path:
        return _ml_detector
    with _ml_detector_lock:
        if _ml_detector is None or _ml_detector_path != model_path:
            _ml_detector = MLBallDetector(model_path)
            _ml_detector_path = model_path
        return _ml_detector


def _model_meta(model_path: str) -> dict:
    return {
        "name": os.path.basename(model_path),
        "mtime": round(os.path.getmtime(model_path), 3),
    }


def _read_cached_track(cache_path: str, model_meta: dict):
    if not os.path.exists(cache_path):
        return None
    try:
        with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("model") != model_meta:
        return None
    if not isinstance(data.get("points"), list) or not data["points"]:
        return None
    return data


def ensure_ball_track(clip_path: str) -> dict:
    """Per-frame ML ball detections for a preview clip (cached as JSON).

    Samples the video sequentially (no repeated seeks) and stores the best
    detection per sample; samples without a ball keep x/y=None so the UI
    can tell a miss from a stale detection.
    """
    model_path = find_model_file()
    if not model_path:
        raise RuntimeError("Kein ML-Modell gefunden")
    model_meta = _model_meta(model_path)
    cache_path = clip_path + ".track.json"
    cached = _read_cached_track(cache_path, model_meta)
    if cached is not None:
        return cached

    with _track_lock:
        cached = _read_cached_track(cache_path, model_meta)
        if cached is not None:
            return cached
        detector = _get_ml_detector(model_path)
        cap = cv2.VideoCapture(clip_path)
        if not cap.isOpened():
            raise RuntimeError("Vorschau-Clip nicht lesbar")
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            step = max(1, int(round(fps / BALL_TRACK_FPS)))
            rotation = get_display_rotation(clip_path)
            points = []
            frame_index = 0
            while True:
                if frame_index % step == 0:
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    frame = rotate_frame(frame, rotation)
                    detections = detector.detect(frame)
                    if detections:
                        height, width = frame.shape[:2]
                        best = max(detections, key=lambda d: d[4])
                        points.append({
                            "t": round(frame_index / fps, 3),
                            "x": round(float(best[0]) / width, 4),
                            "y": round(float(best[1]) / height, 4),
                            "w": round(float(best[2]) / width, 4),
                            "h": round(float(best[3]) / height, 4),
                            "conf": round(float(best[4]), 3),
                            "count": len(detections),
                        })
                    else:
                        points.append({"t": round(frame_index / fps, 3), "x": None, "y": None})
                    frame_index += 1
                else:
                    if not cap.grab():
                        break
                    frame_index += 1
        finally:
            cap.release()

        if not points:
            raise RuntimeError("Vorschau-Clip enthält keine lesbaren Frames")
        duration = total_frames / fps if total_frames > 0 else None
        track = {
            "step": step / fps,
            "fps": round(fps, 3),
            "duration": round(duration, 3) if duration else None,
            "model": model_meta,
            "points": points,
        }
        tmp_path = cache_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(track, f, separators=(",", ":"))
            os.replace(tmp_path, cache_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        return track
