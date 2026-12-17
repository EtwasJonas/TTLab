import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app import settings as clip_settings
from app.database import init_db
from app.rally_detection import RallyDetector
from app.schemas import ClipSettingsUpdate, RallyUpdate


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._value

    def all(self):
        return self._rows

    def scalars(self):
        result = self

        class _Scalars:
            def all(self_inner):
                return result._rows

        return _Scalars()


class _FakeDb:
    def __init__(self, results):
        self.results = list(results)
        self.commit = AsyncMock()
        self.refresh = AsyncMock()
        self.rollback = AsyncMock()

    async def execute(self, _query):
        return self.results.pop(0)


def _patch_settings_path(monkeypatch, tmp_path):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(clip_settings, "SETTINGS_PATH", str(path))
    return path


def test_settings_defaults_save_load_and_validation(monkeypatch, tmp_path):
    path = _patch_settings_path(monkeypatch, tmp_path)
    assert clip_settings.load_settings() == {"start_offset": 0.8, "end_offset": 0.3}

    saved = clip_settings.save_settings(1.25, 0.555)
    assert saved == {"start_offset": 1.25, "end_offset": 0.56}
    assert clip_settings.load_settings() == saved
    assert path.exists()

    for value in (-0.1, float("nan"), float("inf"), True, "0.5", None):
        with pytest.raises(ValueError):
            clip_settings.validate_offset(value, "Start-Offset")

    path.write_text("{broken", encoding="utf-8")
    assert clip_settings.load_settings() == {"start_offset": 0.8, "end_offset": 0.3}


def test_compute_clip_bounds_and_resolve_offsets():
    assert clip_settings.compute_clip_bounds(10.0, 14.0, 0.8, 0.3) == (9.2, 14.3, 5.1)
    assert clip_settings.compute_clip_bounds(0.5, 3.0, 0.8, 0.5) == (0.0, 3.5, 3.5)
    assert clip_settings.compute_clip_bounds(10.0, 59.8, 0.8, 0.5, video_duration=60.0) == (9.2, 60.0, 50.8)
    assert clip_settings.compute_clip_bounds(10.0, 10.02, 1.0, 0.0) == (9.0, 10.02, 1.02)

    edge = clip_settings.compute_clip_bounds(10.0, 59.5, 0.8, 0.6, video_duration=60.006)
    assert edge == (9.2, 60.0, 50.8)
    assert edge[1] <= 60.006

    settings = {"start_offset": 0.8, "end_offset": 0.3}
    assert clip_settings.resolve_offsets(None, None, settings) == (0.8, 0.3)
    assert clip_settings.resolve_offsets(1.2, None, settings) == (1.2, 0.3)
    assert clip_settings.resolve_offsets(None, 0.0, settings) == (0.8, 0.0)


def test_init_db_backfills_legacy_core_and_clip_bounds(monkeypatch, tmp_path):
    db_path = tmp_path / "legacy.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")

    async def setup():
        async with engine.begin() as conn:
            await conn.execute(text(
                "CREATE TABLE rallies ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, match_id INTEGER NOT NULL, "
                "start_time FLOAT NOT NULL, end_time FLOAT NOT NULL, duration FLOAT NOT NULL, "
                "clip_filename VARCHAR, clip_path VARCHAR, is_highlight BOOLEAN, "
                "highlight_score FLOAT, created_at DATETIME)"
            ))
            await conn.execute(text(
                "INSERT INTO rallies (match_id, start_time, end_time, duration, clip_filename) "
                "VALUES (2, 9.2, 15.3, 6.1, 'match_2_rally_001.mp4')"
            ))

    asyncio.run(setup())
    monkeypatch.setattr("app.database.engine", engine)
    asyncio.run(init_db())

    async def check():
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            row = (await session.execute(text(
                "SELECT core_start, core_end, clip_start, clip_end, start_offset, end_offset "
                "FROM rallies WHERE id = 1"
            ))).one()
            return tuple(row)

    try:
        assert asyncio.run(check()) == (10.0, 15.0, 9.2, 15.3, None, None)
    finally:
        asyncio.run(engine.dispose())


def test_detector_returns_core_bounds_only_when_requested():
    detector = RallyDetector()
    detector.handling_tail = False
    detector.head_strip = False
    detector.boundary_snap = False
    peaks_t = np.array([10.0, 10.5, 11.0, 11.4])
    peaks_h = np.array([0.5, 0.5, 0.5, 0.5])
    scores = np.ones(200)
    args = (peaks_t, peaks_h, scores, 0.1, "video_existiert_nicht.mp4", None, 1, None, object())

    default = detector._rallies_from_audio_peaks(*args)
    assert len(default[0]) == 6
    assert default[0][0] == 9.2
    assert default[0][1] == pytest.approx(11.7)

    with_core = detector._rallies_from_audio_peaks(*args, return_core=True)
    assert len(with_core[0]) == 8
    assert with_core[0][:6] == default[0]
    assert with_core[0][6:8] == (10.0, 11.4)


def test_atomic_clip_extraction_replaces_and_cleans_up(monkeypatch, tmp_path):
    from app.video_processor import VideoProcessor

    processor = VideoProcessor(str(tmp_path))
    target = tmp_path / "match_1_rally_001.mp4"
    target.write_bytes(b"old")

    def fake_extract(_input, output, _start, _end, ffmpeg_threads=0):
        with open(output, "wb") as handle:
            handle.write(b"new")

    monkeypatch.setattr(processor, "_extract_clip", fake_extract)
    result = processor.extract_rally_clip_atomic("input.mp4", target.name, 1.0, 2.0)
    assert result == str(target)
    assert target.read_bytes() == b"new"
    assert list(tmp_path.glob("*.tmp.mp4")) == []

    def broken_extract(_input, output, _start, _end, ffmpeg_threads=0):
        with open(output, "wb") as handle:
            handle.write(b"partial")
        raise RuntimeError("ffmpeg kaputt")

    monkeypatch.setattr(processor, "_extract_clip", broken_extract)
    with pytest.raises(RuntimeError):
        processor.extract_rally_clip_atomic("input.mp4", target.name, 1.0, 2.0)
    assert target.read_bytes() == b"new"
    assert list(tmp_path.glob("*.tmp.mp4")) == []


def test_clip_current_and_ensure_regenerates(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "CLIP_STORAGE_PATH", str(tmp_path))
    clip_file = tmp_path / "match_1_rally_001.mp4"
    clip_file.write_bytes(b"clip")
    rally = SimpleNamespace(
        id=1, clip_filename="match_1_rally_001.mp4", clip_path=str(clip_file),
        start_time=1.0, end_time=3.0, clip_start=1.0, clip_end=3.0,
    )
    assert main._clip_is_current(rally)
    rally.clip_end = 3.5
    assert not main._clip_is_current(rally)
    rally.clip_end = None
    assert not main._clip_is_current(rally)
    rally.clip_end = 3.0

    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"video")
    match = SimpleNamespace(file_path=str(video_file))
    db = _FakeDb([])

    rally.start_time = 0.5
    rally.end_time = 3.5
    calls = []

    class FakeProcessor:
        def __init__(self, _path):
            pass

        def extract_rally_clip_atomic(self, video_path, filename, start, end):
            calls.append((video_path, filename, start, end))
            clip_file.write_bytes(b"new")
            return str(clip_file)

    monkeypatch.setattr(main, "VideoProcessor", FakeProcessor)
    path = asyncio.run(main._ensure_rally_clip_current(rally, match, db))
    assert path == str(clip_file)
    assert calls == [(match.file_path, "match_1_rally_001.mp4", 0.5, 3.5)]
    assert (rally.clip_start, rally.clip_end) == (0.5, 3.5)
    assert db.commit.await_count == 1

    # Fresh clip must not trigger another extraction.
    asyncio.run(main._ensure_rally_clip_current(rally, match, db))
    assert len(calls) == 1

    rally.clip_end = 4.0
    match.file_path = str(tmp_path / "missing.mp4")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main._ensure_rally_clip_current(rally, match, db))
    assert exc.value.status_code == 404


def test_ensure_rechecks_after_lock_refresh(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "CLIP_STORAGE_PATH", str(tmp_path))
    clip_file = tmp_path / "match_1_rally_001.mp4"
    clip_file.write_bytes(b"clip")
    video_file = tmp_path / "source.mp4"
    video_file.write_bytes(b"video")
    rally = SimpleNamespace(
        id=1, clip_filename=clip_file.name, clip_path=str(clip_file),
        start_time=1.0, end_time=3.0, clip_start=0.5, clip_end=0.5,
    )
    match = SimpleNamespace(file_path=str(video_file))
    db = _FakeDb([])

    async def refresh(target):
        target.clip_start = target.start_time
        target.clip_end = target.end_time

    db.refresh = AsyncMock(side_effect=refresh)

    class FailProcessor:
        def __init__(self, storage_path):
            self.storage_path = storage_path

        def extract_rally_clip_atomic(self, *args, **kwargs):
            raise AssertionError("clip should not be re-extracted")

    monkeypatch.setattr(main, "VideoProcessor", FailProcessor)
    path = asyncio.run(main._ensure_rally_clip_current(rally, match, db))
    assert path == str(clip_file)
    assert db.commit.await_count == 0


def test_update_rally_offsets_override_and_clear(monkeypatch, tmp_path):
    _patch_settings_path(monkeypatch, tmp_path)
    rally = SimpleNamespace(
        id=1, match_id=1, start_time=9.2, end_time=15.3, duration=6.1,
        core_start=10.0, core_end=15.0, start_offset=None, end_offset=None,
        validation_status="accepted", user_marked_highlight=False,
        is_highlight=False, notes=None,
    )
    match = SimpleNamespace(duration=100.0)
    db = _FakeDb([_FakeResult(rally), _FakeResult(match)])
    updated = asyncio.run(main.update_rally(1, RallyUpdate(start_offset=1.5), db))
    assert updated.start_offset == 1.5
    assert updated.end_offset is None
    assert (updated.start_time, updated.end_time, updated.duration) == (8.5, 15.3, 6.8)

    # Explicit null clears the override and falls back to the global setting.
    db = _FakeDb([_FakeResult(rally), _FakeResult(match)])
    updated = asyncio.run(main.update_rally(1, RallyUpdate(start_offset=None), db))
    assert updated.start_offset is None
    assert (updated.start_time, updated.end_time, updated.duration) == (9.2, 15.3, 6.1)

    # Omitting offsets must not touch the bounds.
    rally.start_time, rally.end_time, rally.duration = 1.0, 2.0, 1.0
    db = _FakeDb([_FakeResult(rally)])
    updated = asyncio.run(main.update_rally(1, RallyUpdate(notes="ok"), db))
    assert (updated.start_time, updated.end_time) == (1.0, 2.0)
    assert updated.notes == "ok"

    db = _FakeDb([_FakeResult(rally)])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.update_rally(1, RallyUpdate(end_offset=-1), db))
    assert exc.value.status_code == 400


def test_update_clip_settings_recomputes_all_rallies(monkeypatch, tmp_path):
    path = _patch_settings_path(monkeypatch, tmp_path)
    rally_global = SimpleNamespace(
        match_id=1, start_time=9.2, end_time=15.3, duration=6.1,
        core_start=10.0, core_end=15.0, start_offset=None, end_offset=None,
    )
    rally_override = SimpleNamespace(
        match_id=1, start_time=8.0, end_time=15.8, duration=7.8,
        core_start=10.0, core_end=15.0, start_offset=2.0, end_offset=0.5,
    )
    db = _FakeDb([
        _FakeResult(rows=[(1, 100.0)]),
        _FakeResult(rows=[rally_global, rally_override]),
    ])
    saved = asyncio.run(main.update_clip_settings(ClipSettingsUpdate(start_offset=1.0, end_offset=0.4), db))
    assert saved == {"start_offset": 1.0, "end_offset": 0.4}
    assert clip_settings.load_settings() == saved
    assert path.exists()
    assert (rally_global.start_time, rally_global.end_time, rally_global.duration) == (9.0, 15.4, 6.4)
    assert (rally_override.start_time, rally_override.end_time, rally_override.duration) == (8.0, 15.5, 7.5)
    assert db.commit.await_count == 1


def test_update_clip_settings_restores_previous_on_commit_failure(monkeypatch, tmp_path):
    path = _patch_settings_path(monkeypatch, tmp_path)
    clip_settings.save_settings(1.25, 0.56)
    rally = SimpleNamespace(
        match_id=1, start_time=9.2, end_time=15.3, duration=6.1,
        core_start=10.0, core_end=15.0, start_offset=None, end_offset=None,
    )
    db = _FakeDb([_FakeResult(rows=[(1, 100.0)]), _FakeResult(rows=[rally])])
    db.commit = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.update_clip_settings(ClipSettingsUpdate(start_offset=0.5, end_offset=0.2), db))
    assert exc.value.status_code == 500
    assert "Einstellungen konnten nicht gespeichert werden" in exc.value.detail
    assert clip_settings.load_settings() == {"start_offset": 1.25, "end_offset": 0.56}
    assert path.exists()
    assert db.rollback.await_count == 1
