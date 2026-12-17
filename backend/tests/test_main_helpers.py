import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app import main
from app.main import _get_match_or_404


def _mock_db_returning(*results):
    db = MagicMock()

    async def execute_empty(*_args, **_kwargs):
        return MagicMock()

    db.execute = AsyncMock(side_effect=list(results)) if results else execute_empty
    db.commit = AsyncMock()
    return db


def _match_result(match):
    result = MagicMock()
    result.scalar_one_or_none.return_value = match
    return result


def test_get_match_or_404_raises_404():
    db = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=result)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_get_match_or_404(999, db))
    assert exc.value.status_code == 404


class TestStoragePath:
    def test_rejects_traversal_in_clip_and_video_endpoints(self):
        for name in ("..\\..\\data\\db\\ttlab.db", "../secret", "..", "", "sub/clip.mp4"):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(main.get_clip(name))
            assert exc.value.status_code == 400
            with pytest.raises(HTTPException) as exc:
                asyncio.run(main.get_video(name))
            assert exc.value.status_code == 400

    def test_plain_missing_filename_returns_404(self):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(main.get_clip("missing_clip_xyz.mp4"))
        assert exc.value.status_code == 404


class TestVideoInfoRotation:
    @pytest.mark.parametrize("rotation,expected", [
        (0, (1920, 1080)),
        (180, (1920, 1080)),
        (90, (1080, 1920)),
        (270, (1080, 1920)),
    ])
    def test_swaps_dimensions_for_quarter_turns(self, monkeypatch, rotation, expected):
        match = SimpleNamespace(id=7, file_path="fake.mp4")
        db = _mock_db_returning(_match_result(match))
        info = {
            "duration": 10.0, "fps": 30.0, "frame_count": 300,
            "width": 1920, "height": 1080, "codec": "h264", "rotation": rotation,
        }
        monkeypatch.setattr(main.labeling, "get_video_info", lambda path: info)
        data = asyncio.run(main.get_match_video_info(7, db))
        assert (data["width"], data["height"]) == expected
        assert data["rotation"] == rotation


class TestStartAnalysisGuard:
    def _match(self, **overrides):
        attrs = dict(
            id=1, status="pending", table_points="[[0,0],[1,0],[1,1],[0,1]]",
            progress=0, progress_message=None, error_message=None,
        )
        attrs.update(overrides)
        return SimpleNamespace(**attrs)

    def test_second_call_while_running_is_refused(self, monkeypatch):
        monkeypatch.setattr(main, "_running_analyses", set())
        started = []
        monkeypatch.setattr(main, "start_analysis_job", lambda match_id, mode: started.append(match_id))
        match = self._match()
        db = _mock_db_returning(_match_result(match), _match_result(match))

        first = asyncio.run(main.start_analysis(1, "background", db))
        second = asyncio.run(main.start_analysis(1, "performance", db))

        assert first["message"] == "Analyse gestartet"
        assert "läuft bereits" in second["message"]
        assert started == [1]
        assert 1 in main._running_analyses

    def test_completed_match_is_not_started(self, monkeypatch):
        monkeypatch.setattr(main, "_running_analyses", set())
        started = []
        monkeypatch.setattr(main, "start_analysis_job", lambda match_id, mode: started.append(match_id))
        db = _mock_db_returning(_match_result(self._match(status="completed")))
        result = asyncio.run(main.start_analysis(1, "background", db))
        assert "läuft bereits" in result["message"]
        assert started == []

    def test_lock_released_when_commit_fails(self, monkeypatch):
        monkeypatch.setattr(main, "_running_analyses", set())
        match = self._match()
        db = _mock_db_returning(_match_result(match))
        db.commit = AsyncMock(side_effect=RuntimeError("db down"))
        with pytest.raises(RuntimeError):
            asyncio.run(main.start_analysis(1, "background", db))
        assert 1 not in main._running_analyses

    def test_shutdown_blocked_while_job_queued(self, monkeypatch):
        monkeypatch.setattr(main, "_running_analyses", {5})
        result = MagicMock()
        result.scalars.return_value.all.return_value = [
            SimpleNamespace(id=5, custom_title=None, original_filename="video.mp4")
        ]
        db = _mock_db_returning(result)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(main.shutdown_ttlab(db))
        assert exc.value.status_code == 409


def test_delete_match_returns_409_when_file_locked(tmp_path, monkeypatch):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    match = SimpleNamespace(id=1, file_path=str(video))
    rally_result = MagicMock()
    rally_result.scalars.return_value.all.return_value = []
    db = _mock_db_returning(_match_result(match), rally_result)
    monkeypatch.setattr(main.labeling._readers, "close_video", lambda path: None)
    monkeypatch.setattr(main.os, "remove", lambda path: (_ for _ in ()).throw(PermissionError("locked")))
    monkeypatch.setattr(main.time, "sleep", lambda seconds: None)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.delete_match(1, db))
    assert exc.value.status_code == 409
