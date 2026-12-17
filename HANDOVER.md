# TTLab – Project Handover

**Version:** V0.6 (completed 04.10.2026) · **Doc updated:** 10.12.2026
**Type:** Locally hosted video-analysis platform for table tennis with AI-assisted rally detection.
Agent conventions live in [`AGENTS.md`](AGENTS.md); this document carries the project knowledge:
history, measurements, decisions, open questions and next steps.

---

## 1. Overview

TTLab analyses table-tennis videos fully locally: it detects rallies (motion + audio + ball
detection), extracts them as clips and offers tactical evaluation (validation, highlights,
statistics, export). 100 % local — no cloud, no telemetry.

Core features: automatic rally detection with two analysis modes (⚡ performance / 🌙 background),
manual table calibration (4 clicks), rally validation (`accepted`/`review`/`rejected`), automatic
highlight classification, keyboard shortcuts, match metadata + statistics dashboard, clip/highlight
export (Windows-Media-Player-compatible), integrated labeling tool + YOLO training pipeline.

---

## 2. Architecture & Stack

```
Browser ── Next.js frontend (:3000, app router, Tailwind, DE/EN)
              │ REST
              ▼
          FastAPI backend (:8000)
              ├── rally_detection.py   motion (OpenCV frame diff) + audio (librosa) + ball validation
              ├── ball_detector.py     heuristic brightness detector + MLBallDetector (ONNX, CPU)
              ├── labeling.py          frame server + datasets + YOLO export (server-side JPEG frames)
              ├── video_processor.py   FFmpeg wrapper + display-rotation helpers
              ├── main.py              API routes, background analysis job, shutdown
              └── database.py          async engine, sessions, startup migrations
              ▼ SQLAlchemy (async)            ▼ FFmpeg
          SQLite data/db/ttlab.db        data/videos/ (originals), data/clips/ (rally clips),
                                         data/datasets/ (labeling), data/models/ (ONNX)
```

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind 3.4 |
| Backend | FastAPI 0.115, Python 3.13, SQLAlchemy 2 (async), aiosqlite |
| Video/Audio | OpenCV 4.11, FFmpeg 7, librosa 0.11, NumPy 2 |
| ML | YOLOv8n ball model → ONNX (`data/models/ball_yolov8n.onnx`), onnxruntime 1.20 (CPU only, **no torch in the backend**) |

Analysis data flow: upload (streaming, 1 MB chunks) → background job → motion scores + audio
onset envelope (parallel) → audio-peak grouping → bounce-tail filter → ball validation per group
(parallel, ML or heuristic) → rally assembly → clip extraction → DB.

---

## 3. Version History

| Version | Content |
|---|---|
| V0.1 | Upload, rally detection (motion+audio), clip extraction, player + timeline, highlights |
| V0.2 | Match metadata (players, result, score, notes), result filter, dashboard statistics |
| V0.3 | Manual table calibration, ball-candidate validation, validation statuses, 100 ms navigation, auto-play queue |
| V0.4 | Dual-mode video export (fast ~2 s / WMP-compatible ~60 s), H.264 + AAC + yuv420p |
| V0.5 | Parallel analysis (segment-parallel motion, parallel ball validation, 1-seek ball reading ~2.8× faster), bounce-decay filter, recalibrated highlight rules, HEVC 10-bit → 8-bit re-encode migration, shortcuts + player UX, streaming upload, pytest + e2e suites |
| V0.6 | Labeling tool + YOLO training pipeline, MLBallDetector (ONNX) with heuristic fallback, display-rotation fix, play-zone option, rally gate, ML realtest + decision (ML + plate default), shutdown endpoint, absolute data paths, `/api/health` model diagnostics |

### V0.6 in detail (completed 04.10.2026)

- **Labeling (Phase 1):** Route `/labeling`, server-side frame extraction (browsers cannot decode
  HEVC Main 10), frames in display orientation (iPhone rotation matrices), multi-box per frame,
  negative frames, datasets under `data/datasets/<name>/`, YOLO export with deterministic 80/20
  split + ZIP download. User labeled **618 frames** (517 ball / 101 negative) → dataset
  `v1-ml-training`.
- **Training:** YOLOv8n on the GTX-1050 desktop (`torch==2.5.1+cu118` — newer builds dropped
  Pascal support), 100 epochs, **mAP50 0.804** (P 0.917 / R 0.753). Guide: `backend/ml/README.md`.
- **ML integration (Phase 2):** `MLBallDetector` (onnxruntime, shared CPU session, Ultralytics
  letterbox preprocessing exactly reproduced), `create_ball_detector()`: newest ONNX in
  `data/models/` → ML, else heuristic; `TTLAB_BALL_DETECTION=auto|ml|heuristic`; a broken model
  degrades to heuristic with a warning instead of aborting. `rallies.model_version` records which
  detector produced a rally.
- **Rotation fix:** analysis reads frames in display orientation (shared `get_display_rotation`/
  `rotate_frame` with the labeling tool). Before the fix, table masks were rotated 180° on
  iPhone-MOV videos (ball hits match 2: 21 → 12 after the fix — a precision gain, not a loss).
- **Play-zone option:** `rally_detection.play_zone_polygon()` expands the ball-validation polygon
  upward by `TTLAB_PLAY_ZONE` × table height (0.0–3.0, default 0.0 = bit-identical V0.5). Only the
  ball mask is expandable — the motion mask stays on the plate (walking people cause motion
  false positives). Decision → § 4.
- **Rally gate:** flags whole groups as probable ball handling (see § 4). `TTLAB_RALLY_GATE=
  review|reject|off`, default `review` (flagged rallies land as ⚠ review; boundaries are never
  touched — user requirement: never cut rally ends, never move rally starts).
- **Ops:** `/api/shutdown` (+409 protection while an analysis runs), `TTLab starten.bat` cleans up
  stale processes, forces the venv python (a global Miniforge python once silently disabled ML —
  `/api/health` now reports python path, model file and `ok:false` on fallback), absolute data
  paths, DELETE-with-file-lock robustness (409 instead of 500).

---

## 4. Measured Decisions (do not re-litigate without new data)

**Ground truth** (user-validated rallies in the DB, never re-analyze/delete these matches):
Match 2 (`MOV, 180°-iPhone`, 97 accepted / 21 rejected), Match 5 (`MP4, unrotated`, 16/4),
Match 7 (`Training_Theodor.mov`, 72/28). Matches 2 and 7 carry the UI title
`MATCH n - NICHT LOESCHEN (Ground-Truth)`. Measurement methodology and scripts:
`backend/tests/phase2_verification/` (match rule: time overlap ≥ 20 % of the shorter window).

### Mask semantics: table plate vs play zone (DECIDED)

| Variant | Match 2 P / R / F1 | Match 5 F1 | False rallies on rejected GT |
|---|---|---|---|
| Heuristic, plate (0.0) | 0.752 / 0.907 / 0.822 | 0.788 | 4 of 21 detected |
| Heuristic, zone 0.5–1.5 | R 1.0, P ≈ 0.66 (F1 ≈ 0.79) | 0.71–0.73 | all 21 detected |
| **ML, plate (0.0) ← default** | **0.839** / 0.804 / 0.821 | 0.759 | **4** |
| ML, zone 0.5 | 0.744 / 0.928 / 0.826 | 0.743 | 12 |
| ML, zone 1.0 | 0.746 / 0.938 / **0.831** | 0.778 | 12 |

Interpretation: the plate is the better rally *discriminator* (a real rally bounces the ball on
the plate; ball-handling garbage flies through the air). The zone buys recall but loses
precision, and with ML the F1 gap is small (0.821 vs 0.831) while the control match 5 still
favors the plate. **Default stays `TTLAB_PLAY_ZONE=0.0` + ML.** The zone remains available as an
opt-in experiment.

### Rally gate (04.10.2026, verified)

Flags groups that look like pure ball handling (dribbling/throwing/bouncing). Rule A: ≥ 3 ball
positions with local x-range < 0.12 (normalized) and ball present at ≥ 40 % of peaks. Rule B:
0 ball positions in a short group (< 10 peaks). Tuned on match 7 (fresh ground truth): at rally
level 6 of 49 garbage rallies flagged with only 3 of 169 collateral flags (1.8 %); replay
verification on matches 2 and 7. Limits: thrown-back balls with wide flight escape rule A; the
heuristic detector has no positions → gate inactive there. Ideas for the next iteration: ball
velocity/direction between frames, cadence analysis (sweep data cached in
`%TEMP%\ttlab_evaluate_cache\group_data.json`).

### Highlight rules

A rally is a highlight if **duration ≥ 10 s OR impact sounds ≥ 24 OR score ≥ 0.9 × match
maximum** (calibrated to ~10–17 % of rallies per match). Manual marks
(`user_marked_highlight`) always win. `POST /api/matches/{id}/reevaluate-highlights` re-applies
the rules without re-analysis.

---

## 5. Current State & Open Items

**V0.6 is done.** One open user verification (from 04.10.2026):
1. Restart TTLab via the desktop bat, check `http://localhost:8000/api/health` → `aktiv: ball_yolov8n`.
2. Upload + analyze a **new** video: expect noticeably fewer garbage clips, dubious ones as ⚠ review.
   If real rally clips feel "cut too short", note match + time — that would be a small tuning step
   (`rally_buffer_start/end`), not a blocker.
3. Never re-analyze/delete the ground-truth matches.

### Known issues

1. **False-positive rallies** — greatly reduced by bounce filter, rally gate and ML validation,
   but not zero (bad light, thrown-back balls with wide flight). Workaround: review queue.
2. **Ball detection in bad light** — the heuristic brightness filter is rigid; the ML model helps
   (P 0.839) but its recall is 0.753 (fast balls, poor lighting under-represented in training data).
3. **Timeline rendering** with 100+ rallies is slow (no virtual scrolling).
4. **No mobile layout** (desktop is the primary use case).
5. **SQLite locking** — only one analysis at a time; PostgreSQL migration is a long-term item.

### Technical debt

- ~~Labeling frame-cache LRU eviction crashes (`popitem(last=False)` on a plain dict →
  `/frame` 500s after 100 frames)~~ **fixed in the 10.12.2026 checkup** (+ regression test).
- ~~Blocking sync calls on the event loop (FFmpeg concat export, match-delete file removal,
  video info, labeling dataset endpoints)~~ **wrapped in `asyncio.to_thread` in the checkup.**
- Migrations are manual (`database.py`: `create_all` + `ALTER TABLE` on startup; no history, no
  rollback). Alembic would fix this — low priority, works today.
- `backend/ml/evaluate.py` and `tests/phase2_verification/playzone_measurement.py` duplicate ~120
  lines — intentional: both are frozen measurement scripts (documented methodology, committed
  result JSONs). Do not consolidate.
- `backend/reencode_clips.py` is a completed one-off migration (10-bit → 8-bit clips, already run
  over all 406 clips). Kept for reference.
- Long-video browser timeout: analysis survives in the background (progress in DB); WebSocket/SSE
  would be the real fix. Low priority.
- **Checkup 10.12.2026** (branch `project-checkup`): dead code and duplicates removed across
  backend/frontend, match lookups deduplicated into `_get_match_or_404` (regression test in
  `tests/test_main_helpers.py`), e2e cleanup bug fixed (tests used to delete hardcoded annotation
  ids that 404'd and leaked annotations into the real DB — they now delete the annotation of the
  match actually clicked), fresh checkouts create `data/db/` automatically (`database.py`),
  schemas cleaned (`MatchCreate`/`RallyCreate` removed, `clip_path` no longer exposed).
  Backend: 70 tests green; e2e: 6/6 suites green.
- **Audit 17.12.2026** (branch `project-checkup`): duplicate-analysis guard via
  `_running_analyses` (+ shutdown 409 covers queued jobs), auto-save flush on fast frame
  switch/unmount, re-export clears stale train/val files, path traversal rejected on
  clip/video endpoints, display-rotated video-info dimensions (90°/270°), notes debounce
  flush, dead API endpoints removed, beat tracking removed, labeling dataset DELETE
  endpoint (e2e cleans up its datasets), corrupt `annotations.json` rebuilt from raw files,
  reader/info caches capped, optimistic rally edits check HTTP errors, pending polling
  after analysis start. Backend tests expanded (`test_main_helpers.py`, `test_labeling.py`).

---

## 6. Rally Detection Quality — Improvement Proposals

Status quo: ML + plate, F1 0.821 on match 2, gate in `review` mode. The remaining error mass is
false positives (ball handling that looks like a rally) and missed/short rallies in bad light.
Ordered by expected value; **every change must go through the bit-identity workflow
(`backend/tests/phase2_verification/README.md`) and be measured against the ground truth.**

- **P0 – Expand the ground truth first.** Only matches 2/5/7 are measured; match 5 is tiny
  (16 rallies). Label rally time windows for 3–5 more matches (cheap — only start/end times, no
  frame labels). Without this, every other change is measured on too little data.
- **P1 – Ball-position continuity between consecutive peaks.** Today each peak is validated
  independently; the gate only uses aggregate stats (x-range, presence rate). A real rally implies
  the ball travels: between consecutive impacts the ball should cross the table (opposite halves
  or monotone x-trend). Sample the ball position mid-flight (t_i + ~0.15 s) in `_ball_scanner` and
  require the trend for a majority of consecutive peak pairs. Strongest structural discriminator
  against dribbling/throwing garbage; start as a `review`-only flag (gate style) and measure.
- **P2 – ML confidence weighting per peak.** `MLBallDetector` returns confidences; use them
  (drop peaks below a threshold before grouping, or weight the group score). Directly attacks the
  bad-light problem: low-confidence detections stop creating fake groups. Small change, measurable
  with the existing harness.
- **P3 – Long-rally handling.** Rallies are truncated at 12 s (`max_rally_duration`); the tail of
  a real 20 s rally is silently lost. Raise the cap (~20–25 s) or split long groups at internal
  pauses; also consider a gap tolerance that grows with an established rally (one lost peak splits
  real rallies today, `group_gap=1.25` fixed).
- **P4 – Band-passed audio onset.** Peak picking runs on the full-band onset envelope; speech and
  ambience create peaks. Table impacts live in roughly 1–4 kHz — filter the onset envelope
  (`librosa` supports band limits) before `find_peaks` for cleaner groups and less gate load.
- **P5 – Re-measure the play zone with ML + confidence weighting.** Zone 1.0 already reaches
  R 0.938; its precision loss (0.746) might be recovered by P2, which would make the zone the best
  variant. Rerun `playzone_measurement.py` with the ML detector after P2.
- **P6 – Model generation 2.** Label more/diverse frames (fast balls, bad light — exactly the
  current recall gaps), retrain. Highest long-term leverage, also for P2/P5 quality.
- **P7 – Rally-gate refinements** (already noted in V0.6): ball velocity/direction between frames,
  cadence analysis; sweep raw data is cached (`%TEMP%\ttlab_evaluate_cache\group_data.json`).
- **P8 – Clip-buffer tuning** (`rally_buffer_start=0.8`/`rally_buffer_end=0.3`) if the open user
  verification confirms "clips too short".

---

## 7. Roadmap

| Horizon | Items |
|---|---|
| Next | Open user verification (§ 5); rally-quality items from § 6 (P0/P2 are the cheapest wins) |
| Mid-term | V0.7 shot classification (forehand/backhand, topspin/slice), PostgreSQL + Alembic, WebSocket progress |
| Long-term | V0.9 one-file desktop app (`next build` with `output: 'export'` served by FastAPI + PyInstaller + bundled FFmpeg — deliberately last, dependencies still moving); multi-camera, 3D trajectory, cloud sync, mobile |

---

## 8. Repository Structure

```
backend/
  app/            main.py, database.py, models.py, schemas.py, rally_detection.py,
                  ball_detector.py, video_processor.py, labeling.py
  ml/             train_yolo.py, export_onnx.py, evaluate.py, README.md (training guide)
  tests/          pytest suite + phase2_verification/ (bit-identity workflow, measurement scripts)
  reencode_clips.py  one-off 10-bit→8-bit clip migration (completed)
frontend/
  app/            page.tsx (dashboard), layout.tsx, labeling/page.tsx, globals.css
  components/     MatchList, MatchDetail, VideoUpload, FrameLabeler, ShortcutsModal,
                  ShutdownButton, LanguageSwitcher
  lib/            api.ts, types.ts, translations.ts (DE/EN), LanguageContext.tsx
  e2e/            7 puppeteer suites + run.mjs (npm run e2e)
data/             NEVER in the repo: videos/, clips/, datasets/, models/, db/ttlab.db
docs/             logo, screenshots/
AGENTS.md         agent conventions (auto-loaded)
HANDOVER.md       this document
README.md / README.de.md   user-facing docs (EN/DE)
install-TTLab.bat  one-click installer (winget-based)
TTLab starten.bat  start backend + frontend + browser
shutdown_ttlab.ps1  shutdown helper (called by /api/shutdown)
```

---

## 9. Setup

End users: double-click `install-TTLab.bat` (installs Python, Node.js, FFmpeg via winget), then
`TTLab starten.bat`. Developer manual:

```powershell
# Backend (Python 3.13)
cd backend
python -m venv venv; .\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# Frontend (Node 20+)
cd frontend
npm install
npm run dev        # http://localhost:3000
```

FFmpeg must be on PATH. API docs: `http://localhost:8000/docs` (Swagger). Tests:
`python -m pytest tests -q` (backend) and `npm run e2e` (frontend, needs running servers + Edge).

---

## 10. API Overview

Base URL `http://localhost:8000`; IDs are **integers**; match status: `pending` → `processing` →
`completed`/`failed`. Authoritative reference: Swagger under `/docs`.

| Method + Path | Purpose |
|---|---|
| `POST /api/upload` | Upload video (streaming), create match |
| `GET /api/matches` · `GET/PATCH/DELETE /api/matches/{id}` | Match CRUD, metadata |
| `POST /api/matches/{id}/analyze?mode=performance\|background` | Start analysis (default `background`: frame_step 2, 960 px; `performance`: full res, bit-identical quality) |
| `POST /api/matches/{id}/reevaluate-highlights` | Re-apply highlight rules |
| `GET /api/matches/{id}/rallies` | Rallies |
| `PATCH /api/rallies/{id}` | Validation status, notes, manual highlight |
| `GET /api/matches/{id}/export-highlights-video\|export-all-rallies-video?fast=` | Concat export (fast = stream copy) |
| `GET /api/clips/{file}` · `GET /api/videos/{file}` | Range-capable streaming |
| `GET /api/matches/{id}/video-info` · `GET /api/matches/{id}/frame?frame=N` | Labeling: video metadata, JPEG frame (server-side, HEVC-capable) |
| `GET/POST /api/labeling/datasets` · `DELETE /api/labeling/datasets/{name}` · `.../annotations` · `.../export` · `.../download` | Labeling datasets, annotations, YOLO export + ZIP |
| `POST /api/shutdown` | Stop TTLab (409 while an analysis runs) |
| `GET /api/health` | Health + model/python diagnostics |

---

## 11. Database Schema

SQLite at `data/db/ttlab.db` (absolute path, `DATABASE_URL` override). Startup migrations add
missing columns (`database.py`).

**matches**: `id` PK · `filename`, `original_filename`, `file_path` · `duration` · `upload_date`,
`match_date` · `status` (pending/processing/completed/failed) · `error_message`, `progress`,
`progress_message` · `player_name`, `opponent_name`, `result` (win/loss/draw/unknown), `score`,
`notes`, `custom_title` · `table_points` (JSON string, 4 points)

**rallies**: `id` PK · `match_id` FK (cascade delete) · `start_time`, `end_time`, `duration` (seconds,
float) · `clip_filename`, `clip_path` · `is_highlight`, `highlight_score`, `user_marked_highlight` ·
`validation_status` (accepted/review/rejected) · `confidence`, `impact_count`, `notes` ·
`model_version` (heuristic_v0.5 or ONNX filename) · `created_at`
