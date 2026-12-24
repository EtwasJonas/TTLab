from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, func, or_, select
from typing import List, Tuple
from datetime import datetime, timezone
import os
import sys
import uuid
import json
import time
import subprocess
import tempfile
import threading
import zipfile
import aiofiles
import asyncio
from concurrent.futures import ThreadPoolExecutor

from app.database import get_db, init_db, async_session_maker
from app.models import Match, Rally
from app.schemas import (
    UploadResponse,
    MatchResponse,
    RallyResponse,
    RallyDetectionResponse,
    ProcessingStatus,
    MatchUpdate,
    RallyUpdate,
    ClipSettingsResponse,
    ClipSettingsUpdate,
    AnnotationCreate,
    DatasetCreate,
    DatasetExport,
    BoundaryReviewUpdate,
)
from app.rally_detection import RallyDetector
from app.video_processor import VideoProcessor
from app import labeling, boundary_review, settings as clip_settings
from dotenv import load_dotenv

load_dotenv()

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB chunks so large videos don't fill RAM

# Projektstamm (backend/app -> zwei Ebenen hoch) - Basis fuer alle
# absoluten Daten-Pfade und das Shutdown-Skript.
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    async with async_session_maker() as db:
        # A process killed during analysis must be restartable instead of staying
        # permanently stuck in the processing state.
        result = await db.execute(select(Match).where(Match.status == "processing"))
        stale_matches = result.scalars().all()
        for stale_match in stale_matches:
            stale_match.status = "pending"
            stale_match.progress = 0
            stale_match.progress_message = "Analyse kann erneut gestartet werden"
        await db.commit()
    print("[OK] Datenbank initialisiert")

    # Ball-Detektor beim Start Probe-laden und das Ergebnis sichtbar machen
    # (/api/health): so sieht man SOFORT, ob das ML-Modell aktiv ist oder die
    # Heuristik greift - inklusive der echten Fehlermeldung beim Laden.
    global BALL_DETECTOR_STATUS
    from app.ball_detector import MODELS_DIR, find_model_file
    model_file = find_model_file()
    BALL_DETECTOR_STATUS = {
        "mode": os.getenv("TTLAB_BALL_DETECTION", "auto"),
        "models_dir": MODELS_DIR,
        "model_file": os.path.basename(model_file) if model_file else None,
        "cwd": os.getcwd(),
        "python": sys.executable,
    }
    if model_file:
        try:
            from app.ball_detector import MLBallDetector

            detector = MLBallDetector(model_file)
            BALL_DETECTOR_STATUS.update(ok=True, aktiv=detector.model_version)
            print(f"[OK] ML-Ballerkennung bereit: {detector.model_version}")
        except Exception as e:  # noqa: BLE001 - diagnose, do not crash startup
            BALL_DETECTOR_STATUS.update(
                ok=False, aktiv="heuristic_v0.5 (FALLBACK - ML fehlgeschlagen)", error=str(e)
            )
            print(f"[WARNUNG] ML-Modell konnte beim Start NICHT geladen werden: {e}")
    else:
        BALL_DETECTOR_STATUS.update(ok=False, aktiv="heuristic_v0.5",
                                    error=f"Kein .onnx in {MODELS_DIR}")
        print(f"[HINWEIS] Kein ML-Modell in {MODELS_DIR} - Heuristik aktiv")
    yield


app = FastAPI(title="TTLab API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Absolute Default-Pfade (Projektstamm/data), unabhaengig vom
# Arbeitsverzeichnis des Prozesses; .env kann ueberschreiben.
_PROJECT_DATA = os.path.join(_PROJECT_ROOT, "data")
VIDEO_STORAGE_PATH = os.getenv("VIDEO_STORAGE_PATH", os.path.join(_PROJECT_DATA, "videos"))
CLIP_STORAGE_PATH = os.getenv("CLIP_STORAGE_PATH", os.path.join(_PROJECT_DATA, "clips"))

os.makedirs(VIDEO_STORAGE_PATH, exist_ok=True)
os.makedirs(CLIP_STORAGE_PATH, exist_ok=True)
os.makedirs(labeling.DATASETS_PATH, exist_ok=True)


@app.post("/api/upload", response_model=UploadResponse)
async def upload_video(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(('.mp4', '.avi', '.mov', '.mkv', '.webm')):
        raise HTTPException(status_code=400, detail="Ungültiges Videoformat")

    unique_id = str(uuid.uuid4())
    safe_filename = f"{unique_id}_{file.filename}"
    file_path = os.path.join(VIDEO_STORAGE_PATH, safe_filename)

    # Stream to disk in chunks instead of loading the whole video into memory
    async with aiofiles.open(file_path, 'wb') as out_file:
        while chunk := await file.read(UPLOAD_CHUNK_SIZE):
            await out_file.write(chunk)

    async with async_session_maker() as db:
        match = Match(
            filename=safe_filename,
            original_filename=file.filename,
            file_path=file_path,
            status="pending"
        )
        db.add(match)
        await db.commit()
        await db.refresh(match)

    return {
        "match_id": match.id,
        "filename": file.filename,
        "message": "Video uploaded. Mark table corners and start analysis."
    }


def start_analysis_job(match_id: int, mode: str = "background"):
    loop = asyncio.get_running_loop()
    loop.run_in_executor(None, process_match_background_sync, match_id, mode)


def process_match_background_sync(match_id: int, mode: str = "background"):
    cpu_count = os.cpu_count() or 4
    if mode == "performance":
        # Full power: all cores minus one, every frame at full resolution.
        # The detection result is identical to the single-threaded analysis.
        workers = max(1, cpu_count - 1)
        frame_step = 1
        motion_max_width = None
    else:
        # Background: a bit less than half the cores, reduced motion
        # analysis (half resolution, every second frame) so the PC stays
        # usable for other work.
        workers = max(1, cpu_count // 2 - 1)
        frame_step = 2
        motion_max_width = 960

    async def update_progress(value: float, message: str):
        async with async_session_maker() as progress_db:
            result = await progress_db.execute(select(Match).where(Match.id == match_id))
            current = result.scalar_one_or_none()
            if current:
                current.progress = value
                current.progress_message = message
                await progress_db.commit()

    async def process():
        loop = asyncio.get_running_loop()

        # Called from worker threads: schedule the DB update on
        # this event loop instead of blocking the worker.
        def progress_callback(progress: float, message: str):
            asyncio.run_coroutine_threadsafe(update_progress(progress, message), loop)

        try:
            async with async_session_maker() as db:
                result = await db.execute(select(Match).where(Match.id == match_id))
                match = result.scalar_one_or_none()
                
                if not match:
                    return

                match.status = "processing"
                match.progress = 1
                match.progress_message = "Analyse wird vorbereitet"
                await db.commit()

            await update_progress(2, "Videodaten werden gelesen")
            rally_detector = RallyDetector()
            # Run blocking detection in a worker thread so the loop stays free
            # to process the live progress updates scheduled by the callback.
            rallies = await asyncio.to_thread(
                rally_detector.detect_rallies,
                match.file_path,
                use_audio=True,
                progress_callback=progress_callback,
                table_points=json.loads(match.table_points) if match.table_points else None,
                frame_step=frame_step,
                motion_workers=workers,
                ball_workers=workers,
                motion_max_width=motion_max_width,
            )
            await update_progress(70, f"{len(rallies)} Rally-Kandidaten gefunden")

            processor = VideoProcessor(CLIP_STORAGE_PATH)
            
            video_info = await asyncio.to_thread(processor.get_video_info, match.file_path)
            async with async_session_maker() as db:
                result = await db.execute(select(Match).where(Match.id == match_id))
                current = result.scalar_one_or_none()
                if current:
                    current.duration = video_info['duration']
                    current.progress = 72
                    current.progress_message = "Rally-Clips werden erstellt"
                    await db.commit()

            clip_global = clip_settings.load_settings()
            for rally_data in rallies:
                core_start = float(rally_data.get('core_start', rally_data['start_time']))
                core_end = float(rally_data.get('core_end', rally_data['end_time']))
                start, end, duration = clip_settings.compute_clip_bounds(
                    core_start,
                    core_end,
                    clip_global['start_offset'],
                    clip_global['end_offset'],
                    video_info.get('duration'),
                )
                rally_data['core_start'] = round(core_start, 2)
                rally_data['core_end'] = round(core_end, 2)
                rally_data['start_time'] = start
                rally_data['end_time'] = end
                rally_data['duration'] = duration

            # Clip extraction runs in a thread pool with parallel FFmpeg
            # processes; progress updates arrive via progress_callback.
            t_clips = time.time()
            processed_rallies = await asyncio.to_thread(
                processor.create_rally_clips,
                match.file_path,
                rallies,
                match_id,
                workers,
                progress_callback,
            )
            print(f"Clip-Phase: {time.time() - t_clips:.1f}s ({len(processed_rallies)} Clips, {workers} Worker)")

            await update_progress(99, "Ergebnisse werden gespeichert")
            async with async_session_maker() as db:
                for rally_data in processed_rallies:
                    has_clip = bool(rally_data.get('clip_filename'))
                    rally = Rally(
                        match_id=match_id,
                        start_time=rally_data['start_time'],
                        end_time=rally_data['end_time'],
                        duration=rally_data['duration'],
                        core_start=rally_data.get('core_start'),
                        core_end=rally_data.get('core_end'),
                        start_offset=None,
                        end_offset=None,
                        clip_start=rally_data['start_time'] if has_clip else None,
                        clip_end=rally_data['end_time'] if has_clip else None,
                        clip_filename=rally_data.get('clip_filename'),
                        clip_path=rally_data.get('clip_path'),
                        highlight_score=rally_data.get('highlight_score', 0.0),
                        is_highlight=rally_data.get('is_highlight', False),
                        validation_status=rally_data.get('validation_status', 'accepted'),
                        confidence=rally_data.get('confidence', 0.0),
                        impact_count=rally_data.get('impact_count', 0),
                        model_version=rally_data.get('model_version'),
                    )
                    db.add(rally)

                result = await db.execute(select(Match).where(Match.id == match_id))
                match = result.scalar_one_or_none()
                if not match:
                    return
                match.status = "completed"
                match.progress = 100
                match.progress_message = f"Fertig: {len(processed_rallies)} Rallys"
                await db.commit()

            print(f"[OK] Match {match_id} erfolgreich verarbeitet: {len(processed_rallies)} Rallys")

        except Exception as e:
            print(f"[FEHLER] Fehler bei der Verarbeitung von Match {match_id}: {e}")
            async with async_session_maker() as db:
                result = await db.execute(select(Match).where(Match.id == match_id))
                match = result.scalar_one_or_none()
                if match:
                    match.status = "failed"
                    match.progress_message = "Analyse fehlgeschlagen"
                    match.error_message = str(e)
                    await db.commit()
    
    asyncio.run(process())


@app.get("/api/matches", response_model=List[MatchResponse])
async def get_matches(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Match).order_by(Match.upload_date.desc()))
    matches = result.scalars().all()
    return matches


@app.get("/api/matches/{match_id}", response_model=MatchResponse)
async def get_match(match_id: int, db: AsyncSession = Depends(get_db)):
    return await _get_match_or_404(match_id, db)


@app.patch("/api/matches/{match_id}", response_model=MatchResponse)
async def update_match(match_id: int, payload: MatchUpdate, db: AsyncSession = Depends(get_db)):
    match = await _get_match_or_404(match_id, db)

    if payload.result not in {None, "win", "loss", "draw", "unknown"}:
        raise HTTPException(status_code=400, detail="Ungültiges Ergebnis")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(match, field, value)
    await db.commit()
    await db.refresh(match)
    return match


@app.patch("/api/rallies/{rally_id}", response_model=RallyResponse)
async def update_rally(
    rally_id: int,
    update_data: RallyUpdate,
    db: AsyncSession = Depends(get_db)
):
    if update_data.validation_status and update_data.validation_status not in {"accepted", "review", "rejected"}:
        raise HTTPException(status_code=400, detail="Ungültiger Rally-Status")
    result = await db.execute(select(Rally).where(Rally.id == rally_id))
    rally = result.scalar_one_or_none()
    if not rally:
        raise HTTPException(status_code=404, detail="Rally nicht gefunden")

    fields_set = update_data.model_fields_set
    if "start_offset" in fields_set:
        if update_data.start_offset is None:
            rally.start_offset = None
        else:
            try:
                rally.start_offset = clip_settings.validate_offset(update_data.start_offset, "Start-Offset")
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
    if "end_offset" in fields_set:
        if update_data.end_offset is None:
            rally.end_offset = None
        else:
            try:
                rally.end_offset = clip_settings.validate_offset(update_data.end_offset, "End-Offset")
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))

    if update_data.validation_status:
        rally.validation_status = update_data.validation_status
    if update_data.user_marked_highlight is not None:
        rally.user_marked_highlight = update_data.user_marked_highlight
        rally.is_highlight = update_data.user_marked_highlight
    if update_data.notes is not None:
        rally.notes = update_data.notes

    if "start_offset" in fields_set or "end_offset" in fields_set:
        current_settings = clip_settings.load_settings()
        start_offset, end_offset = clip_settings.resolve_offsets(
            rally.start_offset, rally.end_offset, current_settings
        )
        match_result = await db.execute(select(Match).where(Match.id == rally.match_id))
        match = match_result.scalar_one_or_none()
        core_start = rally.core_start if rally.core_start is not None else rally.start_time
        core_end = rally.core_end if rally.core_end is not None else rally.end_time
        start, end, duration = clip_settings.compute_clip_bounds(
            core_start, core_end, start_offset, end_offset,
            match.duration if match else None,
        )
        rally.start_time = start
        rally.end_time = end
        rally.duration = duration

    await db.commit()
    await db.refresh(rally)
    return rally


@app.get("/api/settings", response_model=ClipSettingsResponse)
async def get_clip_settings():
    return clip_settings.load_settings()


@app.put("/api/settings", response_model=ClipSettingsResponse)
async def update_clip_settings(payload: ClipSettingsUpdate, db: AsyncSession = Depends(get_db)):
    try:
        start_offset = clip_settings.validate_offset(payload.start_offset, "Start-Offset")
        end_offset = clip_settings.validate_offset(payload.end_offset, "End-Offset")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    previous = clip_settings.load_settings()
    saved = clip_settings.save_settings(start_offset, end_offset)

    try:
        match_rows = (await db.execute(select(Match.id, Match.duration))).all()
        durations = {row[0]: row[1] for row in match_rows}
        rallies = (await db.execute(select(Rally))).scalars().all()
        for rally in rallies:
            resolved_start, resolved_end = clip_settings.resolve_offsets(
                rally.start_offset, rally.end_offset, saved
            )
            core_start = rally.core_start if rally.core_start is not None else rally.start_time
            core_end = rally.core_end if rally.core_end is not None else rally.end_time
            start, end, duration = clip_settings.compute_clip_bounds(
                core_start, core_end, resolved_start, resolved_end,
                durations.get(rally.match_id),
            )
            rally.start_time = start
            rally.end_time = end
            rally.duration = duration
        await db.commit()
    except Exception as e:
        await db.rollback()
        clip_settings.save_settings(previous["start_offset"], previous["end_offset"])
        raise HTTPException(
            status_code=500,
            detail=f"Einstellungen konnten nicht gespeichert werden: {e}",
        )
    return saved


def _run_ffmpeg_concat(list_file: str, output_path: str, fast: bool) -> None:
    """Concatenate the clips listed in list_file into output_path."""
    command = ['ffmpeg', '-y', '-f', 'concat', '-safe', '0', '-i', list_file]
    if fast:
        # Fast copy mode (no re-encoding, ~2 seconds)
        command += ['-c', 'copy']
    else:
        # Compatible mode (re-encoded, works everywhere)
        command += [
            '-c:v', 'libx264',
            '-preset', 'medium',
            '-crf', '23',
            '-c:a', 'aac',
            '-b:a', '192k',
            '-movflags', '+faststart',
            '-pix_fmt', 'yuv420p',
        ]
    command.append(output_path)
    subprocess.run(command, check=True, capture_output=True, text=True)


async def _export_match_video(
    match_id: int,
    db: AsyncSession,
    highlights_only: bool,
    fast: bool,
) -> FileResponse:
    """Shared implementation for the highlights/all-rallies video export."""
    match, rallies = await _collect_rally_clips(match_id, db, highlights_only)
    await _ensure_rallies_clips_current(rallies, match, db)

    prefix = "highlights" if highlights_only else "all_rallies"
    output_filename = f"{prefix}_{match_id}.mp4"
    output_path = os.path.join(CLIP_STORAGE_PATH, output_filename)

    # Create list file for FFmpeg concat (absolute paths with forward slashes)
    list_file = os.path.join(CLIP_STORAGE_PATH, f"{prefix}_{match_id}.txt")
    with open(list_file, 'w', encoding='utf-8') as f:
        for rally in rallies:
            clip_path = os.path.abspath(os.path.join(CLIP_STORAGE_PATH, rally.clip_filename)).replace('\\', '/')
            f.write(f"file '{clip_path}'\n")

    try:
        await asyncio.to_thread(_run_ffmpeg_concat, list_file, output_path, fast)
    except subprocess.CalledProcessError as e:
        raise HTTPException(status_code=500, detail=f"FFmpeg error: {e.stderr}")
    finally:
        if os.path.exists(list_file):
            os.remove(list_file)

    return FileResponse(output_path, media_type='video/mp4', filename=output_filename)


@app.get("/api/matches/{match_id}/export-highlights-video")
async def export_highlights_video(match_id: int, fast: bool = False, db: AsyncSession = Depends(get_db)):
    """Export all highlights as a single concatenated video file."""
    return await _export_match_video(match_id, db, highlights_only=True, fast=fast)


@app.get("/api/matches/{match_id}/export-all-rallies-video")
async def export_all_rallies_video(match_id: int, fast: bool = False, db: AsyncSession = Depends(get_db)):
    """Export all rallies as a single concatenated video file."""
    return await _export_match_video(match_id, db, highlights_only=False, fast=fast)


def _clip_payload(rally: Rally, base_url: str) -> dict:
    version = f"{round(rally.start_time * 1000)}-{round(rally.end_time * 1000)}"
    return {
        "id": rally.id,
        "start_time": rally.start_time,
        "end_time": rally.end_time,
        "url": f"{base_url}/api/rallies/{rally.id}/clip?v={version}",
        "duration": rally.duration,
    }


_clip_locks = {}
_clip_locks_guard = threading.Lock()


def _get_clip_lock(clip_filename: str) -> threading.Lock:
    with _clip_locks_guard:
        lock = _clip_locks.get(clip_filename)
        if lock is None:
            lock = threading.Lock()
            _clip_locks[clip_filename] = lock
        return lock


def _clip_is_current(rally: Rally) -> bool:
    if not rally.clip_filename or rally.clip_start is None or rally.clip_end is None:
        return False
    clip_path = os.path.join(CLIP_STORAGE_PATH, rally.clip_filename)
    return (
        os.path.exists(clip_path)
        and abs(rally.clip_start - rally.start_time) < 0.005
        and abs(rally.clip_end - rally.end_time) < 0.005
    )


async def _ensure_rallies_clips_current(rallies: List[Rally], match: Match, db: AsyncSession) -> None:
    stale = [rally for rally in rallies if not _clip_is_current(rally)]
    if not stale:
        return
    if not match.file_path or not os.path.exists(match.file_path):
        raise HTTPException(status_code=404, detail="Videodatei nicht gefunden")
    jobs = []
    for rally in stale:
        if not rally.clip_filename:
            raise HTTPException(status_code=404, detail="Clip nicht gefunden")
        jobs.append((rally.clip_filename, rally.start_time, rally.end_time))

    def extract_all() -> dict:
        paths = {}

        def extract_one(filename: str, start_time: float, end_time: float) -> None:
            with _get_clip_lock(filename):
                paths[filename] = VideoProcessor(CLIP_STORAGE_PATH).extract_rally_clip_atomic(
                    match.file_path, filename, start_time, end_time
                )

        with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
            futures = [pool.submit(extract_one, *job) for job in jobs]
            for future in futures:
                future.result()
        return paths

    try:
        paths = await asyncio.to_thread(extract_all)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Clip konnte nicht erstellt werden: {e}",
        )
    for rally in stale:
        rally.clip_path = paths[rally.clip_filename]
        rally.clip_start = rally.start_time
        rally.clip_end = rally.end_time
    await db.commit()


async def _ensure_rally_clip_current(rally: Rally, match: Match, db: AsyncSession) -> str:
    if not rally.clip_filename:
        raise HTTPException(status_code=404, detail="Clip nicht gefunden")
    clip_path = os.path.join(CLIP_STORAGE_PATH, rally.clip_filename)
    if _clip_is_current(rally):
        return clip_path
    if not match.file_path or not os.path.exists(match.file_path):
        raise HTTPException(status_code=404, detail="Videodatei nicht gefunden")

    lock = _get_clip_lock(rally.clip_filename)
    await asyncio.to_thread(lock.acquire)
    try:
        await db.refresh(rally)
        if _clip_is_current(rally):
            return os.path.join(CLIP_STORAGE_PATH, rally.clip_filename)
        try:
            clip_path = await asyncio.to_thread(
                VideoProcessor(CLIP_STORAGE_PATH).extract_rally_clip_atomic,
                match.file_path,
                rally.clip_filename,
                rally.start_time,
                rally.end_time,
            )
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Clip konnte nicht erstellt werden: {e}",
            )
        rally.clip_path = clip_path
        rally.clip_start = rally.start_time
        rally.clip_end = rally.end_time
        await db.commit()
        return clip_path
    finally:
        lock.release()


async def _collect_rally_clips(
    match_id: int,
    db: AsyncSession,
    highlights_only: bool,
) -> Tuple[Match, List[Rally]]:
    """Shared implementation for the clip URL listing endpoints."""
    match = await _get_match_or_404(match_id, db)

    query = select(Rally).where(
        Rally.match_id == match_id,
        Rally.clip_filename.isnot(None),
    )
    if highlights_only:
        # Mirror the frontend isMarked logic (user_marked_highlight ||
        # is_highlight) so every rally shown as highlight is exported.
        query = query.where(or_(Rally.is_highlight == True, Rally.user_marked_highlight == True))
    rallies = (await db.execute(query.order_by(Rally.start_time))).scalars().all()

    if not rallies:
        raise HTTPException(
            status_code=404,
            detail="Keine Highlights verfügbar" if highlights_only else "Keine Clips verfügbar",
        )
    return match, rallies


@app.get("/api/matches/{match_id}/download-all-rallies")
async def download_all_rallies(match_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Download all rallies as individual clips or combined video."""
    match, rallies = await _collect_rally_clips(match_id, db, highlights_only=False)
    base_url = str(request.base_url).rstrip('/')
    return {
        "match_id": match_id,
        "filename": match.original_filename,
        "clips": [_clip_payload(rally, base_url) for rally in rallies],
        "total": len(rallies),
    }


@app.get("/api/matches/{match_id}/download-highlights")
async def download_highlights(match_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Download only highlighted rallies."""
    match, rallies = await _collect_rally_clips(match_id, db, highlights_only=True)
    base_url = str(request.base_url).rstrip('/')
    return {
        "match_id": match_id,
        "filename": match.original_filename,
        "highlights": [_clip_payload(rally, base_url) for rally in rallies],
        "total": len(rallies),
    }


@app.post("/api/matches/{match_id}/analyze", response_model=dict)
async def start_analysis(match_id: int, mode: str = "background", db: AsyncSession = Depends(get_db)):
    if mode not in {"background", "performance"}:
        raise HTTPException(status_code=400, detail="Ungültiger Analyse-Modus")

    match = await _get_match_or_404(match_id, db)
    
    if match.status in ["processing", "completed"]:
        return {"message": "Analyse läuft bereits oder ist abgeschlossen"}

    if not match.table_points:
        raise HTTPException(status_code=400, detail="Bitte zuerst die vier Tischecken markieren")
    
    match.status = "pending"
    match.progress = 0
    match.progress_message = "Analyse wird gestartet"
    match.error_message = None
    await db.commit()
    start_analysis_job(match_id, mode)

    return {"message": "Analyse gestartet", "match_id": match_id}


@app.post("/api/matches/{match_id}/reevaluate-highlights", response_model=dict)
async def reevaluate_highlights(match_id: int, db: AsyncSession = Depends(get_db)):
    """Re-apply the current highlight heuristics to an existing analysis.

    Reclassifies all rallies of a match from their stored duration/impact/
    score values without re-analysing the video. Manual user markings
    (user_marked_highlight) are never touched and always keep the rally
    a highlight, so re-evaluation can never drop them from exports.
    """
    match = await _get_match_or_404(match_id, db)

    rally_result = await db.execute(
        select(Rally).where(Rally.match_id == match_id).order_by(Rally.start_time)
    )
    rallies = rally_result.scalars().all()
    if not rallies:
        raise HTTPException(status_code=404, detail="Keine Rallys vorhanden")

    max_score = max((r.confidence or 0.0 for r in rallies), default=0.0)
    detector = RallyDetector()
    updated = 0
    for rally in rallies:
        is_highlight, highlight_score = detector.classify_highlight(
            rally.duration,
            rally.impact_count or 0,
            rally.confidence or 0.0,
            max_score,
        )
        # Manual markings always win over the heuristic.
        if rally.user_marked_highlight:
            is_highlight = True
        if rally.is_highlight != is_highlight or abs((rally.highlight_score or 0.0) - highlight_score) > 1e-9:
            rally.is_highlight = is_highlight
            rally.highlight_score = highlight_score
            updated += 1
    await db.commit()

    highlights = sum(1 for r in rallies if r.is_highlight)
    return {
        "message": "Highlights neu bewertet",
        "highlights": highlights,
        "updated": updated,
        "total_rallies": len(rallies),
    }


@app.get("/api/matches/{match_id}/rallies", response_model=RallyDetectionResponse)
async def get_match_rallies(match_id: int, db: AsyncSession = Depends(get_db)):
    match = await _get_match_or_404(match_id, db)

    rally_result = await db.execute(
        select(Rally)
        .where(Rally.match_id == match_id)
        .order_by(Rally.start_time)
    )
    rallies = rally_result.scalars().all()

    return {
        "match_id": match_id,
        "rallies": rallies,
        "total_rallies": len(rallies)
    }


@app.get("/api/matches/{match_id}/status", response_model=ProcessingStatus)
async def get_processing_status(match_id: int, db: AsyncSession = Depends(get_db)):
    match = await _get_match_or_404(match_id, db)

    count_result = await db.execute(
        select(func.count()).select_from(Rally).where(Rally.match_id == match_id)
    )
    rallies_count = count_result.scalar_one()

    return {
        "match_id": match_id,
        "status": match.status,
        "progress": match.progress,
        "progress_message": match.progress_message,
        "rallies_count": rallies_count
    }


@app.get("/api/clips/{clip_filename}")
async def get_clip(clip_filename: str):
    clip_path = os.path.join(CLIP_STORAGE_PATH, clip_filename)
    
    if not os.path.exists(clip_path):
        raise HTTPException(status_code=404, detail="Clip nicht gefunden")
    
    return FileResponse(clip_path, media_type="video/mp4")


@app.get("/api/rallies/{rally_id}/clip")
async def get_rally_clip(rally_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Rally).where(Rally.id == rally_id))
    rally = result.scalar_one_or_none()
    if not rally or not rally.clip_filename:
        raise HTTPException(status_code=404, detail="Clip nicht gefunden")
    match = await _get_match_or_404(rally.match_id, db)
    clip_path = await _ensure_rally_clip_current(rally, match, db)
    return FileResponse(clip_path, media_type="video/mp4")


@app.get("/api/videos/{video_filename}")
async def get_video(video_filename: str):
    video_path = os.path.join(VIDEO_STORAGE_PATH, video_filename)
    
    if not os.path.exists(video_path):
        raise HTTPException(status_code=404, detail="Video nicht gefunden")
    
    return FileResponse(video_path, media_type="video/mp4")


@app.get("/api/boundary-review/{match_id}")
async def get_boundary_review(match_id: int, db: AsyncSession = Depends(get_db)):
    await _get_match_or_404(match_id, db)
    return boundary_review.load_reviews(match_id)


@app.put("/api/boundary-review/{match_id}")
async def put_boundary_review(
    match_id: int, payload: BoundaryReviewUpdate, db: AsyncSession = Depends(get_db)
):
    await _get_match_or_404(match_id, db)
    result = await db.execute(
        select(Rally.id, Rally.start_time, Rally.end_time).where(Rally.match_id == match_id)
    )
    known = {str(rally_id): (start, end) for rally_id, start, end in result.all()}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stored = {}
    for key, item in payload.rallies.items():
        if key not in known:
            raise HTTPException(
                status_code=400, detail=f"Unbekannter Ballwechsel {key} für Match {match_id}"
            )
        if item.desired_start < 0 or item.desired_end <= item.desired_start:
            raise HTTPException(
                status_code=400, detail="Ungültige Grenzen: Ende muss nach dem Start liegen"
            )
        clip_start, clip_end = known[key]
        stored[key] = {
            "clip_start": clip_start,
            "clip_end": clip_end,
            "desired_start": round(float(item.desired_start), 3),
            "desired_end": round(float(item.desired_end), 3),
            "good": bool(item.good),
            "note": (item.note or "").strip()[:2000],
            "end_type": (item.end_type or "").strip()[:20] or None,
            "throwback_start": (
                round(float(item.throwback_start), 3) if item.throwback_start is not None else None
            ),
            "not_a_rally": bool(item.not_a_rally),
            "updated_at": now,
        }
    return boundary_review.save_reviews(match_id, stored)


@app.get("/api/boundary-review/{match_id}/rallies/{rally_id}/preview")
async def get_boundary_review_preview(
    match_id: int, rally_id: int, db: AsyncSession = Depends(get_db)
):
    match = await _get_match_or_404(match_id, db)
    result = await db.execute(
        select(Rally).where(Rally.id == rally_id, Rally.match_id == match_id)
    )
    rally = result.scalar_one_or_none()
    if not rally:
        raise HTTPException(status_code=404, detail="Ballwechsel nicht gefunden")
    if not match.file_path or not os.path.exists(match.file_path):
        raise HTTPException(status_code=404, detail="Videodatei nicht gefunden")

    start, end = boundary_review.preview_bounds(rally.start_time, rally.end_time, match.duration)
    try:
        path = await asyncio.to_thread(
            boundary_review.ensure_preview_clip,
            match.file_path,
            match_id,
            rally_id,
            start,
            end,
        )
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Vorschau-Clip konnte nicht erstellt werden: {e}"
        )
    return FileResponse(path, media_type="video/mp4")


@app.get("/api/boundary-review/{match_id}/rallies/{rally_id}/ball-track")
async def get_boundary_review_ball_track(
    match_id: int, rally_id: int, db: AsyncSession = Depends(get_db)
):
    match = await _get_match_or_404(match_id, db)
    result = await db.execute(
        select(Rally).where(Rally.id == rally_id, Rally.match_id == match_id)
    )
    rally = result.scalar_one_or_none()
    if not rally:
        raise HTTPException(status_code=404, detail="Ballwechsel nicht gefunden")
    if not match.file_path or not os.path.exists(match.file_path):
        raise HTTPException(status_code=404, detail="Videodatei nicht gefunden")

    start, end = boundary_review.preview_bounds(rally.start_time, rally.end_time, match.duration)
    try:
        preview_file = await asyncio.to_thread(
            boundary_review.ensure_preview_clip,
            match.file_path,
            match_id,
            rally_id,
            start,
            end,
        )
        track = await asyncio.to_thread(boundary_review.ensure_ball_track, preview_file)
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"ML-Balltrack konnte nicht erstellt werden: {e}"
        )
    return {"match_id": match_id, "rally_id": rally_id, **track}


@app.delete("/api/matches/{match_id}")
async def delete_match(match_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Match).where(Match.id == match_id))
    match = result.scalar_one_or_none()

    if not match:
        raise HTTPException(status_code=404, detail="Match nicht gefunden")

    # Dateien können von anderen Prozessen geöffnet sein (Labeling-Reader
    # mit persistentem VideoCapture, Browser-Stream, Antivirus-Scan).
    # Reader schließen + kurze Retry-Schleife; wenn weiterhin gesperrt,
    # Match NICHT löschen, sondern verständlich antworten.
    labeling._readers.close_video(match.file_path)

    def _remove_with_retry(path: str) -> None:
        for attempt in range(4):
            try:
                os.remove(path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.5)

    try:
        rally_result = await db.execute(
            select(Rally).where(Rally.match_id == match_id)
        )
        rallies = rally_result.scalars().all()

        def _remove_all_files() -> None:
            if match.file_path and os.path.exists(match.file_path):
                _remove_with_retry(match.file_path)
            for rally in rallies:
                if rally.clip_path and os.path.exists(rally.clip_path):
                    labeling._readers.close_video(rally.clip_path)
                    _remove_with_retry(rally.clip_path)

        await asyncio.to_thread(_remove_all_files)
    except PermissionError:
        raise HTTPException(
            status_code=409,
            detail=(
                "Match kann nicht gelöscht werden: Die Video-/Clip-Datei wird "
                "noch von einem anderen Programm verwendet (z.B. offener "
                "Videoplayer oder Antivirus-Scan). Fenster schließen und "
                "erneut versuchen."
            ),
        )
    
    # Bulk delete rallies instead of one DELETE per row
    await db.execute(delete(Rally).where(Rally.match_id == match_id))
    await db.delete(match)
    await db.commit()

    return {"message": "Match erfolgreich gelöscht"}


# --- V0.6: Labeling tool (ball-tracking dataset) -----------------------------
#
# The labeling UI (frontend route /labeling) needs two things from the
# backend: single frames as JPEG (the browser cannot decode HEVC Main 10
# videos itself) and a place to store YOLO-format annotations. All frame
# navigation is index-based; see app/labeling.py for the storage layout.


async def _get_match_or_404(match_id: int, db: AsyncSession) -> Match:
    result = await db.execute(select(Match).where(Match.id == match_id))
    match = result.scalar_one_or_none()
    if not match:
        raise HTTPException(status_code=404, detail="Match nicht gefunden")
    return match


@app.get("/api/matches/{match_id}/video-info", response_model=dict)
async def get_match_video_info(match_id: int, db: AsyncSession = Depends(get_db)):
    """Video metadata (fps, frame count, duration) for the labeling UI."""
    match = await _get_match_or_404(match_id, db)
    try:
        info = await asyncio.to_thread(labeling.get_video_info, match.file_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Video nicht lesbar: {e}")
    return {
        "match_id": match_id,
        "duration": info["duration"],
        "fps": info["fps"],
        "frame_count": info["frame_count"],
        "width": info["width"],
        "height": info["height"],
        "codec": info["codec"],
        "rotation": info.get("rotation", 0),
    }


@app.get("/api/matches/{match_id}/frame")
async def get_match_frame(
    match_id: int,
    frame: int,
    max_width: int = labeling.DISPLAY_MAX_WIDTH,
    db: AsyncSession = Depends(get_db),
):
    """Single video frame as JPEG (downscaled to max_width for the UI).

    Frames are extracted server-side with OpenCV so HEVC/10-bit videos
    work in every browser. Results are cached - see app/labeling.py.
    """
    match = await _get_match_or_404(match_id, db)
    if frame < 0:
        raise HTTPException(status_code=400, detail="Frame-Index muss >= 0 sein")
    try:
        jpeg = await asyncio.to_thread(
            labeling.get_frame_jpeg, match.file_path, frame, max_width
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Frames are stable, so the browser may cache them. No "immutable"
    # though: rendering changes (e.g. the V0.6 rotation fix) would be
    # blocked from users for the full max-age otherwise.
    return Response(
        content=jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/labeling/datasets")
async def list_labeling_datasets():
    """All datasets with frame statistics (dataset picker in the labeling UI)."""
    return await asyncio.to_thread(labeling.list_datasets)


@app.post("/api/labeling/datasets", status_code=201)
async def create_labeling_dataset(payload: DatasetCreate):
    """Create a new, empty dataset for ball annotations."""
    try:
        stats = await asyncio.to_thread(labeling.create_dataset, payload.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return stats


@app.get("/api/labeling/datasets/{dataset}/annotations")
async def get_labeling_annotations(dataset: str):
    """All labeled frames of a dataset, ordered by match and frame index."""
    try:
        return await asyncio.to_thread(labeling.get_annotations, dataset)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/labeling/datasets/{dataset}/annotations")
async def save_labeling_annotation(dataset: str, payload: AnnotationCreate, db: AsyncSession = Depends(get_db)):
    """Store one labeled frame (full-res image + YOLO labels + annotations.json).

    payload.bboxes contains one box per visible ball (multiple balls on
    the floor -> multiple boxes); an empty list marks a negative sample.
    Re-saving the same frame overwrites the previous annotation.
    """
    match = await _get_match_or_404(payload.match_id, db)
    try:
        stats = await asyncio.to_thread(
            labeling.save_annotation,
            dataset,
            match.file_path,
            payload.match_id,
            payload.frame_index,
            payload.bboxes,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return stats


@app.delete("/api/labeling/datasets/{dataset}/annotations/{match_id}/{frame_index}")
async def delete_labeling_annotation(dataset: str, match_id: int, frame_index: int):
    """Remove a single labeled frame from the dataset."""
    try:
        stats = await asyncio.to_thread(
            labeling.delete_annotation, dataset, match_id, frame_index
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return stats


@app.post("/api/labeling/datasets/{dataset}/export")
async def export_labeling_dataset(dataset: str, payload: DatasetExport):
    """Build the ultralytics training layout (train/val split + data.yaml).

    The split is deterministic for a given seed. Afterwards the dataset can
    be trained with backend/ml/train_yolo.py (see backend/ml/README.md).
    """
    try:
        result = await asyncio.to_thread(
            labeling.export_dataset, dataset, payload.val_ratio, payload.seed
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return result


@app.get("/api/labeling/datasets/{dataset}/download")
async def download_labeling_dataset(dataset: str):
    """Download the exported YOLO dataset as a ZIP (for the training PC).

    Contains the yolo/ folder (images, labels, data.yaml) - exactly what
    train_yolo.py needs. The ZIP path is portable: data.yaml uses a
    relative 'path', so training works wherever the archive is extracted.
    """
    try:
        labeling.validate_dataset_name(dataset)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    yolo_dir = os.path.join(labeling.DATASETS_PATH, dataset, "yolo")
    if not os.path.isfile(os.path.join(yolo_dir, "data.yaml")):
        raise HTTPException(
            status_code=400,
            detail="Kein Export vorhanden - zuerst 'Trainings-Export erstellen' klicken",
        )

    def build_zip() -> str:
        zip_path = os.path.join(tempfile.gettempdir(), f"ttlab_{dataset}_yolo.zip")
        if os.path.exists(zip_path):
            os.remove(zip_path)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
            for root, _dirs, files in os.walk(yolo_dir):
                for file_name in files:
                    file_path = os.path.join(root, file_name)
                    arcname = os.path.join(
                        f"{dataset}_yolo", os.path.relpath(file_path, yolo_dir)
                    )
                    zf.write(file_path, arcname)
        return zip_path

    zip_path = await asyncio.to_thread(build_zip)

    # Delete the temporary ZIP after the response has been sent.
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{dataset}_yolo.zip",
        background=BackgroundTask(lambda: os.path.exists(zip_path) and os.remove(zip_path)),
    )


BALL_DETECTOR_STATUS: dict = {}


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "version": "0.1.0", "ball_detection": BALL_DETECTOR_STATUS}


# ---------------------------------------------------------------------------
# Beenden-Button (Frontend-Kopfzeile): faehrt Backend + Frontend-Devserver
# und die TTLab-Shell-Fenster herunter.
# ---------------------------------------------------------------------------

_SHUTDOWN_SCRIPT = os.path.join(_PROJECT_ROOT, "shutdown_ttlab.ps1")


@app.post("/api/shutdown")
async def shutdown_ttlab(db: AsyncSession = Depends(get_db)):
    """TTLab komplett beenden (Backend, Frontend-Devserver, Shell-Fenster).

    Verweigert das Beenden, solange eine Videoanalyse laeuft - ein abgebrochenes
    Analyse-Verarbeiten wuerde sonst Arbeit verlieren. Alles andere speichert
    automatisch (Notizen-Debounce, Labeling-Auto-Save).
    """
    result = await db.execute(select(Match).where(Match.status == "processing"))
    running = result.scalars().all()
    if running:
        names = [m.custom_title or m.original_filename for m in running]
        titles = ", ".join(f"#{m.id} ({name})" for m, name in zip(running, names))
        raise HTTPException(
            status_code=409,
            detail=(
                "Beenden abgelehnt: Es laeuft noch eine Videoanalyse. "
                f"Warte, bis sie fertig ist. Betroffen: {titles}"
            ),
        )

    if not os.path.isfile(_SHUTDOWN_SCRIPT):
        raise HTTPException(
            status_code=500,
            detail=f"Shutdown-Skript nicht gefunden: {_SHUTDOWN_SCRIPT}",
        )

    # Detached: das Skript ueberlebt den Tod dieses Prozesses und raeumt
    # danach auch den Frontend-Devserver und die Shell-Fenster weg.
    # Wichtig: DETACHED_PROCESS + close_fds laesst powershell lautlos sterben
    # (ungueltige Standard-Handles) - CREATE_NO_WINDOW + DEVNULL funktioniert.
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            _SHUTDOWN_SCRIPT,
            str(os.getpid()),
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=False,
    )
    return {"message": "TTLab wird beendet", "pid": os.getpid()}
