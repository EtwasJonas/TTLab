# TTLab – Working Conventions for Coding Agents

## Git: Commit and push proactively – but not everything

- **As soon as a completed, verified unit of work stands: commit AND push to
  GitHub** (remote `origin`, currently branch `ml-ball-recognition`).
- **But: no unnecessary commits** (user clarification, 04.10.2026). Small changes
  (e.g. renaming a match in the UI, one-line UX tweaks, doc minutiae) do NOT get
  their own commit immediately – they accumulate and go into the next topically
  fitting commit. Professional standard: one commit per completed topic/feature,
  not per toolkit interaction.
- Logical commits (one topic per commit, German message in the style of the
  existing history). Before every commit: check `git status` + `git diff`,
  commit nothing unknown or secret, keep build artifacts out.
- Never `--force` push, never bypass hooks.

## Review after major changes

- After every major feature or change (new pipeline step, API endpoint/surface,
  data format/export, labeling workflow, ML integration, dependency or infra
  change), review the work before calling it done:
  - Use the `ponytail-review` skill on the change, or `ponytail-audit` when the
    change touches broad or existing code (like the 17.12.2026 audit).
  - Fix must-fix findings (bugs, security, data loss, breakage at expected
    load), add one small test for new risky logic, and re-run the relevant
    checks (backend pytest, frontend tsc/build, e2e when UI flows changed).
  - Small changes (wording, one-line UI tweaks, config minutiae) do not need a
    separate review.
- Record findings that stay open in `HANDOVER.md` (known issues / technical
  debt) instead of leaving them only in the chat.

## Project core facts

- Local table-tennis video analysis: FastAPI backend (:8000) + Next.js frontend
  (:3000), SQLite at `data/db/ttlab.db` (`data/` is NEVER in the repo).
- Key doc: `HANDOVER.md` (English; condensed project knowledge: version history,
  measurements, decisions, open questions, next steps – update after every
  session).
- Python venv was moved: use pip ONLY as `python -m pip`
  (`backend\venv\Scripts\pip.exe` points to a dead old path).
- Tests: `cd backend && python -m pytest tests -q` (unit) and
  `cd frontend && npm run e2e` (needs running servers + Edge; deletes its own
  test datasets via `DELETE /api/labeling/datasets/<name>`, NEVER touch
  `v1-ml-training`).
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
- Ground truth: matches 2, 5 and 7 are user-validated (UI titles
  `MATCH n – NICHT LOESCHEN (Ground-Truth)`). NEVER re-analyze or delete them;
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
