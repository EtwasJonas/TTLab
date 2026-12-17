import json
import math
import os
import threading

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SETTINGS_PATH = os.getenv(
    "TTLAB_SETTINGS_PATH",
    os.path.join(_PROJECT_ROOT, "data", "settings.json"),
)

DEFAULT_START_OFFSET = 0.8
DEFAULT_END_OFFSET = 0.3

_lock = threading.Lock()


def validate_offset(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Ungültiger {label}")
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"Ungültiger {label}")
    return round(value, 2)


def default_settings() -> dict:
    return {
        "start_offset": DEFAULT_START_OFFSET,
        "end_offset": DEFAULT_END_OFFSET,
    }


def load_settings() -> dict:
    path = SETTINGS_PATH
    if not os.path.exists(path):
        return default_settings()
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return {
            "start_offset": validate_offset(raw["start_offset"], "Start-Offset"),
            "end_offset": validate_offset(raw["end_offset"], "End-Offset"),
        }
    except Exception as e:
        print(f"[WARNUNG] Einstellungen konnten nicht geladen werden ({e}) - verwende Standardwerte")
        return default_settings()


def save_settings(start_offset: float, end_offset: float) -> dict:
    result = {
        "start_offset": validate_offset(start_offset, "Start-Offset"),
        "end_offset": validate_offset(end_offset, "End-Offset"),
    }
    path = SETTINGS_PATH
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with _lock:
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2)
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
    return result


def resolve_offsets(start_offset, end_offset, settings: dict):
    resolved_start = settings["start_offset"] if start_offset is None else start_offset
    resolved_end = settings["end_offset"] if end_offset is None else end_offset
    return float(resolved_start), float(resolved_end)


def compute_clip_bounds(
    core_start: float,
    core_end: float,
    start_offset: float,
    end_offset: float,
    video_duration=None,
):
    start = max(0.0, float(core_start) - float(start_offset))
    end = float(core_end) + float(end_offset)
    limit = None
    if video_duration is not None and math.isfinite(float(video_duration)) and float(video_duration) > 0:
        limit = math.floor(float(video_duration) * 100 + 1e-9) / 100
        start = min(start, limit)
        end = min(end, limit)
    if end < start:
        end = start
    start = round(start, 2)
    end = round(end, 2)
    duration = round(max(0.0, end - start), 2)
    return start, end, duration
