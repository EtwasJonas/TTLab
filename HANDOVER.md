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
Match 2 (`MOV, 180°-iPhone`, 97 accepted / 21 rejected), Match 7 (`Training_Theodor.mov`, 72/28).
Both carry the UI title `MATCH n - NICHT LOESCHEN (Ground-Truth)`. **Match 5 (MP4, 16/4) was
deleted from the DB by the user (noticed 10.12.2026)** — the mask-semantics table below is the
historical 04.10.2026 record. Matches 4 (70/19/1 review) and 9 (55/12, `Training_Theodor3.mov`)
also carry user-validated rallies but are not documented ground truth. Measurement methodology
and scripts: `backend/tests/phase2_verification/` (match rule: time overlap ≥ 20 % of the
shorter window).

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

### Boundary snapping + head-strip (10.12.2026, measured — branch `rally-boundaries`)

| Variant | Match 2 P / R / F1 | Match 7 P / R / F1 | Boundaries (TP pairs) |
|---|---|---|---|
| Baseline (V0.6 behavior) | 0.839 / 0.804 / **0.821** | 0.814 / 0.792 / 0.803 | M7: ±0.00 s, IoU 0.999 |
| Snapped (P7 on) | 0.830 / 0.804 / 0.817 | 0.824 / 0.778 / 0.800 | M2 end −0.26 → **−0.11 s**; M7 ext. −0.13/+0.12 s |

Equivalence anchor (match 2 baseline == ML realtest P 0.839 / R 0.804 / F1 0.821): **PASS**.
Match 7's baseline reproduces its GT boundaries at IoU 0.999 / ±0.00 s — proof that the harness
replicates the pipeline exactly; match 2's GT stems from an older pipeline version, so its
offsets (+0.40 / −0.26 s) measure pipeline drift since validation, not human-judged truth.
Effect of P7: boundaries extend outward only (never cut content), ~0.1–0.15 s mean, 15–38 % of
rallies touched; presence metrics essentially unchanged (F1 −0.003/−0.004, one extra FP in
match 2, one TP lost + one FP lost in match 7). Head-strip removed 15 (M2) / 7 (M7) pre-serve
heads. Boundary *quality* itself is only verifiable by watching clips (§ 5 verification item 2).

### Side-change trim + snap default off (14.12.2026, measured — branch `rally-boundaries`)

User feedback: clips often run long after the rally (ball retrieved, bounced on the table) and the
ground-truth windows are only reliable for *rally presence*, not boundaries. Two changes:

- **Side-change trim (Phase 2.25, default on).** ML validation now records `(x, y, t)` positions per
  peak. `_trim_one_side_tail` splits the table along its long axis (larger coordinate range of the
  4 table points, center = min/max midpoint); a trailing same-side run longer than
  `one_side_timeout = 1.5 s` is cut at `t_switch + 1.5 s`. Pure one-sided groups are dropped only
  when the ball is tracked densely (`len(positions)*2 >= len(times)`); sparse tracking usually
  means the ball is outside the camera/table, so those groups stay. Heuristic detector provides no
  positions → trim inactive.
- **Boundary snap default off** (`boundary_snap=False`, still opt-in): snapping extended clips
  outward into post-rally handling. `head_strip=True` stays default.

| Variant | Match 2 P / R / F1 | Match 7 P / R / F1 | End offset M2 / M7 (IoU) |
|---|---|---|---|
| Head-strip, snap off, no side trim | 0.839 / 0.804 / 0.821 | 0.824 / 0.778 / 0.800 | −0.26 / ±0.00 s (0.893 / 0.997) |
| Side trim on, snap off (**new default**) | **0.854 / 0.784 / 0.817** | **0.833 / 0.764 / 0.797** | **−0.68 / −0.37 s** (0.841 / 0.956) |

Tradeoff: precision up, recall slightly down (M2 loses 2 accepted groups: dense all-same handling,
trimmed below min duration; M7 loses 1 dense all-same), tails shortened by ~0.4–0.7 s. Timeout sweep
1.0–2.0 s: 1.5 s best balance. Harness `detect_variant` pins `side_trim=False` for baseline/snapped
so the old anchor still holds; measured variant appended as `variants.trimmed` in
`boundary_results.json`.

### Rally-end ML pipeline (24.12.2026, branch `rally-boundaries`, phases 0–6 code complete)

Learned rally-end refinement: the existing pipeline keeps finding WHERE rallies are; a small TCN
decides WHEN each one ends. Plan: `~/.opencode/plan/rally-end-detection.md`.

- **Metric (`ml.end_eval.py`):** end error vs. human review labels. Baseline on match 7's 32
  labels: **MAE 1.50 s, bias +1.36 s, 18.8 % within 0.3 s, cut_rate 12.5 %**.
- **Labeling (phase 1):** `/review` now has end-type (net/out/missed/winner/let), throwback-start
  marker, "not a rally" flag, arrow-key seeking, labeled counter. New label fields flow through
  schema → PUT → storage. **USER TASK: ≥ 300 rally ends across ≥ 4 matches** (only match 7's 32
  exist; match 11's 12 labels point to a deleted video and are unusable).
- **Features (phase 2, `ml/features/`):** 25 fps grid per video, cached in `data/features/match_X/`:
  audio (68: log-mel + 10 kHz impact band + onset/centroid; decoded via **ffmpeg** — librosa's
  audioread DEADLOCKS on these MOVs), ball (6: x/y, vx/vy, detection confidence as visibility,
  side vs. table centroid), pose (16 zero stub until phase 3 poses land). Videos are 120 fps —
  feature scans grab-skip to grid frames only (~5× faster than naive).
- **TrackNet tracker (phase 3, `ml/tracknet/`):** 3-frame U-Net → heatmap (σ 2.5), context frames
  spaced at 25 fps. Plain BCE — the official wBCE (w = prediction) collapsed to a constant heatmap
  (loss 0.0007, F1 0.0 even on train frames: stable constant-output equilibrium when blobs are
  0.1 % of pixels). **180° display rotation**: matches 2/4/7 have rotation metadata; labels were
  made on rotated frames, the dataset now rotates too (`dataset.py`, regression test). Early stop
  on val loss (F1 = 0 for many epochs while localization emerges). Result after the fixes
  (25.12.2026, 30 epochs CPU ≈ 10 h, 494/124 temporal split of match 2): val **F1 0.59 @ thr 0.3**
  (P 0.71 / R 0.50), thr 0.5: F1 0.51 (P 0.95 / R 0.35) — still below the YOLO detector
  (P 0.839 / R 0.753) and NOT exported (an ONNX at `data/models/tracknet/ball_tracknet.onnx`
  would auto-activate in `features/ball.py`). **This machine has NO NVIDIA GPU anymore** (AMD 890M
  iGPU) — CPU training ~20 min/epoch; GTX 1050 desktop (Linux, `ml/README.md`) or torch-directml
  are the speedups. All 618 ball labels are from match 2 (615) + match 4 (3) → only temporal split
  possible until more matches are labeled. **USER TASK: ~1000 more labeled ball frames.**
- **Dataset (phase 4, `ml/end_dataset.py`):** end-anchored 16 s windows (12 s before / 4 s after
  the anchor), sin²-soft in-play targets, strict per-match folds.
- **End TCN (phase 5, `ml/endmodel/`):** per-group projections → dilated TCN → per-frame in-play
  probability; hysteresis decode (enter 0.6 / exit 0.4 / hold 0.4 s). Ablation runner for
  audio/ball/+pose. Smoke result (overfit on 32 match-7 clips, NOT generalizable): refined ends
  MAE 1.07 s but **bias −1.07 s and cut_rate 35 %** — the never-cut guard (mean P < 0.2 over the
  cut part) is NOT sufficient with an underconfident model. Do not tune thresholds before more
  labels exist.
- **Integration (phase 6, `app/end_model.py`):** `TTLAB_END_MODEL=off` default; `on` refines
  candidate `core_end` (clip bounds follow automatically via the core±padding logic). Model files
  live in `data/models/end/` and `data/models/tracknet/` subdirectories — `find_model_file()`
  picks the NEWEST `data/models/*.onnx` as the ball detector, so end-model/tracker ONNX files must
  never land in the top level (that hijacked the whole pipeline once).
- **Fast evaluation (`ml.refine_eval.py`):** slices cached features instead of re-scanning video
  (seconds instead of hours). Runtime path `refine_end()` still scans per window — at analysis
  time the hook must reuse already-computed ball features, otherwise phase 6 adds ~4 min/rally.
- 142 backend tests green; frontend build/typecheck green. Torch 2.6.0+cpu installed in the venv
  (the cu118 wheel is useless here), onnx added.

### Human-labeled boundary tuning (15.12.2026, branch `rally-boundaries`)
User reviewed 37 clips needing changes + 7 good-as-is across matches 7 and 11 (44 labels stored
locally in `data/boundary_review/`, never committed). Analysis: clip starts were mostly right
(match 11 all 12, match 7 24 of 32), but ends ran long with post-rally ball handling (+1.90 s mean
over desired end). ML positions filtered to the table plate (`TTLAB_PLAY_ZONE=0.0`) were too sparse
on reviewed clips for side trim; side trim only fired rarely and could cut real long rallies.

- **Relaxed handling-tail filter (Phase 1, default on).** After the strict bounce/head strip,
  `_strip_handling_tail` removes a suffix of at least 3 peaks whose consecutive intervals and
  heights decay monotonically within tolerances (interval <= 1.05x previous, height <= 1.15x
  previous), keeping at least 2 peaks and 0.15 s. Calibrated on the human labels.
- **No clip duration cap (15.12.2026, user decision).** `max_rally_duration` was removed entirely.
  An 8 s cap had helped the labels (MAE 1.21 s) but silently cut long real rallies, so the pipeline
  never truncates clips.
- **Side-change trim default off** (`side_trim=False`, opt-in); added a density guard
  (`len(positions)*2 >= len(times)`) so sparse tracking never trims. Code/tests remain for A/B.

| Label end error vs desired end (44 clips) | MAE | Bias | Within 0.5 s | Within 1 s | Good clips MAE |
|---|---|---|---|---|---|
| Stored clips (before tuning) | 1.89 s | +1.89 s | 25 % | 36 % | 0.00 s |
| New default (handling tail, no duration cap) | **1.56 s** | +1.44 s | **39 %** | **50 %** | 0.00 s |

GT presence (old GT windows only reliable for presence, no duration cap): match 2 P 0.738 /
R 0.784 / F1 **0.760**, match 7 P 0.836 / R 0.778 / F1 **0.806**. Removing the cap exposes
long merged handling groups as false positives on match 2 (15 extra FP) while recovering one
accepted rally on match 7; recall stays at or above the previous default.
The measurement harness pins legacy flags for baseline/snapped/trimmed and appends
`variants.review` in `boundary_results.json`.

### Core rally boundaries & padding offsets (15.12.2026, branch `rally-boundaries`)

- **Core boundaries vs. clip padding.** Each rally stores `core_start`/`core_end` (first and last
  detected contacts) separately from the padded clip bounds `start_time`/`end_time`/`duration`.
  New analyses write the core fields and compute clips from core ± padding offsets.
- **Migration/backfill.** Existing rows keep their stored clip bounds under the defaults:
  `core_start = round(start_time + 0.8, 2)`,
  `core_end = max(core_start + 0.01, round(end_time - 0.3, 2))`, and
  `clip_start`/`clip_end` = old `start_time`/`end_time`.
- **Global padding settings.** `data/settings.json` stores default lead-in `start_offset = 0.8 s`
  and follow-through `end_offset = 0.3 s`; `GET/PUT /api/settings` reads/saves them and recomputes
  effective bounds for all rallies (per-rally overrides win over global values). No duration cap.
- **Per-rally overrides.** `PATCH /api/rallies/{id}` accepts nullable `start_offset`/`end_offset`
  (explicit `null` clears an override back to the global value) and recomputes the clip bounds.
- **Lazy clip regeneration.** `GET /api/rallies/{id}/clip?v={start_ms}-{end_ms}` regenerates a
  clip when `clip_start`/`clip_end` differ from the current bounds, writing atomically via ffmpeg;
  exports ensure all selected clips are current before concatenating. The old `/api/clips/{file}`
  route remains for compatibility.
- **Review-fix hardening (17.12.2026).** Ground-truth evaluation reads
  `COALESCE(core_start, start_time)` / `COALESCE(core_end, end_time)`, so padding offsets do not shift
  GT windows. Lazy clip regeneration locks per file, refreshes the rally and re-checks currency inside
  the lock. Global settings are rolled back (DB and file) if saving bounds fails. Exports regenerate
  stale clips in parallel (up to 4 workers). Clip bounds are rounded then clamped to video duration.
  `boundary_snap` is documented as a measurement-harness-only legacy option.
- **Normal-mode UI only.** Completed match view has a global padding panel and per-rally override
  fields with reset-to-global; the Review page and its endpoints are untouched. 124 backend tests
  green; frontend typecheck/build green.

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

**Branch `rally-boundaries` (10.12.2026, PR open, not merged):** P1 (boundary metrics) + P7
(boundary snapping + head-strip) + side-change trim (14.12.2026) implemented and measured —
results in § 4 and `backend/tests/phase2_verification/boundary_results.json`. `RallyDetector`
defaults: `head_strip=True`, `boundary_snap=False` (opt-in), `side_trim=False` (opt-in),
`one_side_timeout=1.5`, `handling_tail=True` (no duration cap); all are plain attributes
(no env vars) and the measurement harness flips them for A/B. The snap mask always includes ≥ 1.0
table-heights of airspace regardless of `TTLAB_PLAY_ZONE` (boundary anchor must follow the ball in
flight). Core boundaries + global/per-rally padding offsets are documented above; 124 backend
tests green.

**Boundary review page (15.12.2026, branch `rally-boundaries`):** `/review` (nav "Review") lists
all completed matches read-only and plays a cached H.264 preview padded 2 s before/after each
current clip. User sets desired start/end, marks "good as-is" or adds a note; auto-save writes
per-rally labels (`clip_start/end`, `desired_start/end`, `good`, `note`, `updated_at`) atomically
to `data/boundary_review/match_{id}.json`. Previews are cached under
`data/boundary_review/previews/`. The optional ML ball marker (on by default, toggle in controls)
runs the ONNX detector over the preview at ~8 fps and overlays a yellow ring + confidence on the
current video frame; misses show "No ball detected". Tracks are cached next to the preview as
`.mp4.track.json` (invalidated when the model file changes) and the first computation takes ~5 s
on a 10 s clip.
Backend endpoints: `GET/PUT /api/boundary-review/{match_id}`,
`GET /api/boundary-review/{match_id}/rallies/{rally_id}/preview` and
`GET /api/boundary-review/{match_id}/rallies/{rally_id}/ball-track`. DB and ground-truth rows are
never modified by the review page; normal-mode padding offsets can recompute stored clip bounds.
The first 44 labels informed the 15.12.2026 boundary tuning above. 122 backend
tests green; frontend build/type check green.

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

---

## 6. Rally Detection Quality — Improvement Proposals

Status quo: ML + plate, F1 0.821 on match 2, gate in `review` mode. The remaining error mass is
false positives (ball handling that looks like a rally) and missed/short rallies in bad light.

**Mode policy (user decision 10.12.2026):** audio and visuals are BOTH first-class by default —
audio is cheap and precise when the recording is healthy. What is missing is an *audio-quality
assessment*: the program must detect when the audio is bad or misleading (tournament recordings:
ambience, no close mic, speech) and then use **visuals only**. The ball-trajectory path is the
automatic fallback for that case — and doubles as the boundary-precision upgrade for all videos.

Ordered by expected value; **every change must go through the bit-identity workflow
(`backend/tests/phase2_verification/README.md`) and be measured against the ground truth.**

Research basis (10.12.2026, checked via Exa):
- Sound-based bounce detection in table tennis ([arXiv 2409.11760](https://arxiv.org/html/2409.11760)):
  table-bounce energy ≈ 11 kHz; 10 kHz Butterworth high-pass + energy peaks vs. a decaying
  moving-average threshold → onset accuracy 0.09–0.2 ms, precision 0.98 even with speech overlaid;
  small CNN on 15 ms mel windows, F1 0.96–0.97, 4.2 ms inference on CPU.
- Tennis events from acoustics (IBM, [MMSports '19](https://doi.org/10.1145/3347318.3355520)):
  MFCC + CNN event classifier (atomic events F1 92.4 %), point boundaries predicted from
  event-confidence trends (~80 % P/R) — boundaries come from events, not fixed offsets.
- [TTNet (CVPRW '20)](https://doi.org/10.1109/cvprw50498.2020.00450): two-stage global/local ball
  localization (2 px RMSE), event spotting 97 % at 120 fps; events are labeled as smooth sin²
  targets (±4 frames) because a fast event cannot be pinned to a single frame.
- TrackNet family ([V1](https://arxiv.org/abs/1907.03698),
  [V3](https://doi.org/10.1145/3595916.3626370), V6 doi 10.1145/3805622.3810690): heatmap ball
  tracking for racket sports; TrackNetV3 F1 98.56 % (badminton) vs. YOLOv7 68 % on the same data —
  plain detection struggles with fast, tiny, blurred balls; **BlurBall** is a table-tennis tracking
  dataset with 62 % blurred frames (used by TrackNetV6).
- Classical multi-view TT umpiring (Miles-Board et al., [Open University](https://oro.open.ac.uk/88642/9/88642final.pdf)):
  second-order motion model predicts the ball position → ROI ≈ 2× ball diameter → segmentation +
  feature-based detection inside the ROI. Robot-TT tracking rejects observations > 3σ from the
  Kalman prediction ([arXiv 1908.07332](https://arxiv.org/pdf/1908.07332)).
- [BDTA (2023)](https://doi.org/10.3233/JIFS-224300): event classification from trajectory math
  (velocity-direction change + table-region conditions); ball detection P 97.8.
- [RiRTAD (2025)](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=5669026) + Fine-Grained
  Table Tennis dataset: end-to-end rally + intra-rally action detection (long-term path).
- [SuperFlux (Böck/Widmer, DAFx '13)](https://www.dafx.de/paper-archive/2013/papers/09.dafx2013_submission_12.pdf):
  maximum-filtered spectral flux with µ-offset frame difference — up to 60 % fewer false onsets on
  vibrato-like material; reference implementation `github.com/CPJKU/SuperFlux`.

- **P0 – Expand the ground truth first.** ~~Only matches 2/5/7 are measured; match 5 is tiny
  (16 rallies).~~ Match 5 was deleted (10.12.2026); matches 2/7 remain measured. Matches 4 and 9
  already carry user-validated rallies (70/19, 55/12) — adding them to the measurement scripts is
  cheap (one `MATCHES` tuple entry each) and doubles the evidence base. Without more data, every
  other change is measured on too little data.
- **P1 – Boundary metrics in the harness. DONE (10.12.2026, branch `rally-boundaries`).**
  `boundary_measurement.py` (sibling of the frozen `playzone_measurement.py`, methodology
  consciously duplicated) measures per-TP-pair start/end offset + IoU alongside presence
  metrics, plus a snapped-vs-baseline diff. Result JSON is committed
  (`boundary_results.json`). Finding: the harness reproduces the pipeline bit-exactly (match 7
  baseline IoU 0.999 vs GT); boundary offsets only measure drift vs pipeline-derived GT windows,
  not absolute quality.
- **P2 – Audio-health assessment → automatic mode selection.** THE user requirement (10.12.2026):
  audio stays primary when healthy; on bad audio the program must fall back to visuals-only.
  Compute cheap per-video metrics on the audio track: energy share in the impact band, peak
  rate/regularity vs. plausible rally cadence, SNR estimate, clipping ratio, speech-band dominance.
  Output `audio_quality = good | degraded | bad`; `bad` → skip audio peak grouping and use the
  visual path (P3); `degraded` → keep audio but lower its weight. Surface the decision in the
  analysis status/log. No ML needed for v1.
- **P3 – Visual-only fallback path (ball trajectory).** Per-frame ball detection **only inside
  candidate windows** (±2 s around motion/audio candidate groups ≈ 150 s of a 15-min match; fully
  visual variant: around motion segments). ROI gating à la the classical umpiring framework
  (ROI ≈ 2× ball diameter around a second-order-motion/Kalman prediction, enlarge on miss, reject
  detections > 3σ from the prediction) keeps CPU cost sane (~30 ms/frame YOLOv8n onnxruntime →
  +5–10 min per match for the windowed variant). From the trajectory: rally assembly, `impact_count`
  via velocity-direction changes (BDTA), boundaries = first/last frame the ball is visible over the
  table (TTNet anchors events on temporal context, not single frames). This path makes the program
  robust against bad audio AND lifts boundary precision for all videos. Run automatically when P2
  says `bad`; also usable as an opt-in quality mode.
- **P4 – Ball-position continuity between consecutive peaks.** Cheaper intermediate before P3:
  today each peak is validated independently; the gate only uses aggregate stats. A real rally
  implies the ball travels: sample the ball position mid-flight (t_i + ~0.15 s) in `_ball_scanner`
  and require opposite halves / monotone x-trend for a majority of consecutive peak pairs.
  Strongest structural discriminator against dribbling/throwing garbage; start as a `review`-only
  flag (gate style) and measure.
- **P5 – ML confidence weighting per peak.** `MLBallDetector` returns confidences; use them
  (drop peaks below a threshold before grouping, or weight the group score). Directly attacks the
  bad-light problem: low-confidence detections stop creating fake groups. Small change, measurable
  with the existing harness.
- **P6 – Long-rally handling.** The duration cap is removed (15.12.2026): long rallies are no
  longer truncated. Next step: split long groups at internal pauses; also consider a gap tolerance
  that grows with an established rally (one lost peak splits real rallies today, `group_gap=1.25`
  fixed).
- **P7 – Boundary snapping + head-strip. DONE (10.12.2026, branch `rally-boundaries`).**
  `_snap_rally_boundaries` scans a strip strictly OUTSIDE the buffer anchors (start
  `[first_peak−1.6, first_peak−0.8]`, end `[last_peak+0.3, last_peak+1.2]`) for the outermost
  ball frame and pulls the boundary outward only — the fixed buffers
  (`rally_buffer_start=0.8`/`rally_buffer_end=0.3`) remain the fallback when no ball is found.
  Head-strip mirrors `_strip_bounce_tail`: serve toss / ball handling before the first real hit
  no longer inflates the start (15 heads removed in match 2, 7 in match 7). Measured effect § 4:
  F1 −0.003/−0.004, recall unchanged (M2) / −0.014 (M7), boundaries extend outward only.
  Decision 14.12.2026: `boundary_snap=False` by default (snapping extended into post-rally
  handling; GT windows only judge presence), `head_strip=True` stays default; snap is opt-in.
- **P7b – Side-change trim. DONE (14.12.2026, branch `rally-boundaries`).**
  `_trim_one_side_tail` uses ML `(x, y, t)` positions: cuts a trailing one-sided run > 1.5 s at
  `t_switch + 1.5 s`, drops pure one-sided groups only with dense tracking
  (`len(positions)*2 >= len(times)`). Default on; heuristic detector has no positions → inactive.
  Measured § 4: tail offsets −0.68 / −0.37 s (was −0.26 / 0.00), M2 F1 0.821 → 0.817, M7 0.800 →
  0.797 (precision up, one or two dense all-same groups dropped).
- **P8 – Audio stage upgrade (when audio is used).** Band-limit the onset envelope to the impact
  band (`librosa` supports band limits) or 10 kHz Butterworth high-pass; replace the global 75th
  percentile with a decaying moving-average threshold; optional SuperFlux max-filter. Cleaner
  groups, less gate load — and the same metrics feed P2's health assessment.
- **P9 – Re-measure the play zone with ML + confidence weighting.** Zone 1.0 already reaches
  R 0.938; its precision loss (0.746) might be recovered by P5, which would make the zone the best
  variant. Rerun `playzone_measurement.py` with the ML detector after P5.
- **P10 – Model generation 2; heatmap tracking head.** Label more/diverse frames (fast balls, bad
  light, motion blur — exactly the current recall gaps), retrain. Later: a TrackNet-style heatmap
  regression head for the trajectory path (V3: F1 98.56 vs. YOLOv7 68 on fast tiny balls; BlurBall
  shows 62 % blurred frames in TT). Highest long-term leverage.
- **P11 – Rally-gate refinements** (already noted in V0.6): ball velocity/direction between frames,
  cadence analysis; sweep raw data is cached (`%TEMP%\ttlab_evaluate_cache\group_data.json`).
- **P12 – End-to-end rally/intra-rally detection (long-term).** RiRTAD-style temporal action
  detection or TTNet-style event spotting on our own data; needs FTT-scale labeled data. Only if
  P2–P10 plateau.
- **P13 – Audio peak classifier CNN (optional).** Small CNN on 15–30 ms mel windows separating
  table hits from toss/handling/ambience (IBM tennis pattern); would replace the statistical gate
  Rule A. Only worth it if audio stays the primary candidate source after P2/P8 and labels exist
  (labeling tool).

---

## 7. Roadmap

| Horizon | Items |
|---|---|
| Next | Open user verification (§ 5); **merge/review branch `rally-boundaries` (P1+P7 done, measured)**; rally-quality items from § 6 (P4/P5 cheap wins; P2 audio-health + P3 visual fallback = user priority) |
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
| `GET /api/matches` (`result`, `limit`, `offset`) · `GET/PATCH/DELETE /api/matches/{id}` | Match CRUD, metadata |
| `POST /api/matches/{id}/analyze?mode=performance\|background` | Start analysis (default `background`: frame_step 2, 960 px; `performance`: full res, bit-identical quality) |
| `POST /api/matches/{id}/reevaluate-highlights` | Re-apply highlight rules |
| `GET /api/matches/{id}/rallies` · `GET /api/matches/{id}/status` | Rallies, processing status/progress |
| `PATCH /api/rallies/{id}` | Validation status, notes, manual highlight |
| `GET /api/matches/{id}/export-highlights-video\|export-all-rallies-video?fast=` | Concat export (fast = stream copy) |
| `GET /api/matches/{id}/download-all-rallies\|download-highlights` | ZIP downloads |
| `GET /api/clips/{file}` · `GET /api/videos/{file}` | Range-capable streaming |
| `GET /api/matches/{id}/video-info` · `GET /api/matches/{id}/frame?frame=N` | Labeling: video metadata, JPEG frame (server-side, HEVC-capable) |
| `GET/POST /api/labeling/datasets` · `.../annotations` · `.../export` · `.../download` | Labeling datasets, annotations, YOLO export + ZIP |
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
