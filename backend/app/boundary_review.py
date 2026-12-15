"""Storage and preview clips for manual rally boundary review.

Labels are saved separately from the database under data/boundary_review/.
The review page never modifies matches or rallies; it only reads them and
stores desired clip boundaries for offline tuning.
"""

import json
import os
import threading
from datetime import datetime, timezone

from app.video_processor import VideoProcessor

_PREVIEW_PADDING = 2.0
_DEFAULT_REVIEW_PATH = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "boundary_review")
)
REVIEW_PATH = os.getenv("BOUNDARY_REVIEW_PATH", _DEFAULT_REVIEW_PATH)
_preview_lock = threading.Lock()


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
