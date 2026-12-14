# TTLab – Working Conventions for Coding Agents

## Git: Commit and push proactively – but not everything

- **As soon as a completed, verified unit of work stands: commit AND push to
  GitHub** (remote `origin`, currently branch `ml-ball-recognition`).
- **But: no unnecessary commits** (user clarification, 04.10.2026). Small changes
  (e.g. renaming a match in the UI, one-line UX tweaks, doc minutiae) do NOT get
  their own commit immediately – they accumulate and go into the next topically
  fitting commit. Professional standard: one commit per completed topic/feature,
  not per toolkit interaction.
- Logical commits (one topic per commit, **English** message — user decision
  14.12.2026; the older German history stays as is). All public texts (commit
  messages, PR/issue texts, README, docs) are in English. Before every commit:
  check `git status` + `git diff`, commit nothing unknown or secret, keep build
  artifacts out.
- Never `--force` push, never bypass hooks.

## Project core facts

- Local table-tennis video analysis: FastAPI backend (:8000) + Next.js frontend
  (:3000), SQLite at `data/db/ttlab.db` (`data/` is NEVER in the repo).
- Key doc: `HANDOVER.md` (English; condensed project knowledge: version history,
  measurements, decisions, open questions, next steps – update after every
  session).
- Python venv was moved: use pip ONLY as `python -m pip`
  (`backend\venv\Scripts\pip.exe` points to a dead old path).
- Tests: `cd backend && python -m pytest tests -q` (unit) and
  `cd frontend && npm run e2e` (needs running servers + Edge; cleans up its own
  `*test_*` datasets, NEVER touch `v1-ml-training`).
- Before changing the rally-detection pipeline: follow the bit-identity workflow
  in `backend/tests/phase2_verification/README.md`.
- Mask semantics DECIDED (27.09.2026, ML realtest 04.10.2026):
  `TTLAB_PLAY_ZONE=0.0` (table plate) is the default. Zone 1.0 would raise recall
  (0.938 vs 0.804) but costs precision (0.746 vs 0.839); F1 is nearly equal
  (0.831 vs 0.821) and the small control match favors the plate – the zone stays
  available as an opt-in env var (0.0–3.0).
- Environment variables: `TTLAB_PLAY_ZONE` (0.0–3.0, default 0.0),
  `TTLAB_RALLY_GATE` (`review` (default) | `reject` | `off`),
  `TTLAB_BALL_DETECTION` (`auto` | `ml` | `heuristic`).
- ML ball detector: `ball_yolov8n.onnx` in `data/models/` (mAP50 0.804,
  618 labeled frames, trained on GTX 1050 with `torch==2.5.1+cu118`). `auto`
  uses ML when the model exists, heuristic is the fallback (a broken model never
  aborts an analysis); ONNX runtime is CPU-only, the ML pass is ~2× slower.
- Ground truth: matches 2 and 7 are user-validated (UI titles
  `MATCH n – NICHT LOESCHEN (Ground-Truth)`); match 5 was deleted from the DB
  (noticed 10.12.2026). NEVER re-analyze or delete them;
  evaluation runs via `backend/ml/evaluate.py` without touching the DB.
- All data paths are absolute (cwd-independent). `TTLab starten.bat` forces the
  venv python for uvicorn (a global Miniforge python once silently disabled ML);
  `/api/health` reports `python`, model file and activity and marks a fallback
  as `ok: false`.
- Backend `start` of the shutdown endpoint (`/api/shutdown` →
  `shutdown_ttlab.ps1`): Popen with `CREATE_NO_WINDOW` + DEVNULL handles, NOT
  `DETACHED_PROCESS`+`close_fds` (it dies silently).

## Style

- No comments except real complexity; follow the existing patterns of the file.
- Backend error messages and console output in German (existing style).
- The UI is bilingual (English AND German via `lib/translations.ts`) – every
  user-visible string must exist in both languages.
