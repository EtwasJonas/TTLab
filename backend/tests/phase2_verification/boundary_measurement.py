"""P1 + P7: Boundary-Messung (Rally-Grenzen) gegen die User-Ground-Truth.

Messfrage: Was macht der P7-Boundary-Snap (Ball-Anker statt fester
Buffer) + Head-Strip (Vor-Serve-Peaks entfernen) mit Presence UND
Grenzen? Methodik wie playzone_measurement.py (frozen, bewusst
dupliziert - siehe HANDOVER.md "Technical debt"):

  1. Motion + Audio ONCE pro Video (frame_step=1, volle Aufloesung,
     motion parallel) -> Temp-Cache
  2. Vier Varianten mit DEMSELBEN Detector (ML, Spielzone 0.0 =
     Produktions-Default):
       baseline: head_strip=False, boundary_snap=False, side_trim=False (V0.6)
       snapped:  head_strip=True,  boundary_snap=True,  side_trim=False (P7)
       trimmed:  head_strip=True,  boundary_snap=False, side_trim=True
       review:   head_strip=True,  boundary_snap=False, side_trim=False,
                 handling_tail=True, max_duration=8.0 (new default)
  3. Vergleich gegen die User-Ground-Truth (matches.rallies,
     validation_status): accepted = echter Ballwechsel, rejected =
     keiner. Match-Regel: Zeit-Ueberlappung >= 20 % des kuerzeren
     Fensters. P1: fuer jedes TP-Paar zusaetzlich Start-/End-Offset
     (detektiert - GT) und IoU.

Aequivalenz-Anker: baseline auf Match 2 muss die ML-Realtest-Zahlen
reproduzieren (ml_realtest_results.json: F1 0.821 / P 0.839 / R 0.804)
- sonst hat sich unabsichtlich etwas geaendert.

GT-Einschraenkung (wichtig fuer die Interpretation): die GT-Fenster
stammen aus der damals detektierten Pipeline (vom User abgenickt, aber
nie auf Grenzqualitaet geprueft). IoU/Offsets gegen diese Fenster
messen daher Regressions-/Drift-Verhalten, nicht absolute Guete. Die
echte Grenz-Guete beurteilt der User an ein paar Clips (HANDOVER § 5).

Pfade sind hardcoded wie bei allen Skripten hier. BACKEND zeigt auf
den Arbeitszweig (neuer Code), DB/Video/Modell auf die Haupt-Installation.
"""
import json
import os
import sqlite3
import sys
import time

import numpy as np

MAIN = r"C:\Users\Jonas\Documents\OpenCode\ttlab"
BACKEND = os.path.join(MAIN, "backend")
DB = os.path.join(MAIN, "data", "db", "ttlab.db")
MODEL = os.path.join(MAIN, "data", "models", "ball_yolov8n.onnx")
CACHE = r"C:\Users\Jonas\AppData\Local\Temp\opencode\boundary_cache"
OVERLAP_RATIO = 0.2
MATCHES = ((2, "match2"), (7, "match7"))  # Match 5 wurde aus der DB geloescht (10.12.2026)
# ML-Realtest (04.10.2026, ml_realtest_results.json): Match 2, Faktor 0.0
EQUIVALENCE_ANCHOR = {"precision": 0.839, "recall": 0.804, "f1": 0.821}
os.makedirs(CACHE, exist_ok=True)

sys.path.insert(0, BACKEND)
from app.rally_detection import RallyDetector  # noqa: E402
from app.ball_detector import MLBallDetector  # noqa: E402
from scipy import signal  # noqa: E402


def load_match(match_id):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    path, points = con.execute(
        "SELECT file_path, table_points FROM matches WHERE id=?", (match_id,)
    ).fetchone()
    rows = con.execute(
        "SELECT start_time, end_time, validation_status, impact_count "
        "FROM rallies WHERE match_id=? ORDER BY start_time",
        (match_id,),
    ).fetchall()
    con.close()
    rel_video = os.path.normpath(os.path.join(MAIN, "backend", path))
    gt = {
        "accepted": [(r[0], r[1], r[3]) for r in rows if r[2] == "accepted"],
        "rejected": [(r[0], r[1]) for r in rows if r[2] == "rejected"],
    }
    return rel_video, json.loads(points) if points else None, gt


def motion_audio_once(detector, video_path, tag):
    """Motion+Audio einmal berechnen (und im Temp-Cache ablegen)."""
    mfile = os.path.join(CACHE, f"{tag}_motion.npy")
    afile = os.path.join(CACHE, f"{tag}_audio.npz")
    if os.path.exists(mfile) and os.path.exists(afile):
        motion = np.load(mfile)
        fps = float(np.load(mfile + ".fps.npy"))
        a = np.load(afile)
        return motion, fps, a["onset"], a["times"]
    workers = max(1, (os.cpu_count() or 4) - 1)
    t0 = time.time()
    motion, fps = detector.extract_motion_features(video_path, frame_step=1, max_workers=workers)
    onset, times, _ = detector.extract_audio_features(video_path)
    print(f"  [Motion+Audio: {time.time()-t0:.0f}s, {len(motion)} Frames, fps={fps}]")
    np.save(mfile, motion)
    np.save(mfile + ".fps.npy", np.array([fps]))
    np.savez(afile, onset=onset, times=times)
    return motion, fps, onset, times


def peaks_like_pipeline(detector, motion, fps, onset, times):
    time_resolution = times[1] - times[0] if len(times) > 1 else 0.1
    motion_resampled = detector._resample_motion(motion, fps, times)
    combined = detector._combine_scores(motion_resampled, onset)
    audio_norm = detector._normalize(onset)
    peak_idx, props = signal.find_peaks(
        audio_norm,
        height=float(np.percentile(audio_norm, 75)),
        prominence=0.12,
        distance=max(1, int(0.12 / time_resolution)),
    )
    return times[peak_idx], np.asarray(props["peak_heights"], dtype=float), combined, time_resolution


def detect_variant(detector, video_path, table_points, peak_times, peak_heights, combined, tres,
                   head_strip, snap, side_trim=False, handling_tail=False, max_duration=12.0):
    detector.head_strip = head_strip
    detector.boundary_snap = snap
    detector.side_trim = side_trim
    detector.handling_tail = handling_tail
    detector.max_rally_duration = max_duration
    ball_workers = max(1, (os.cpu_count() or 4) - 1)
    t0 = time.time()
    candidates = detector._rallies_from_audio_peaks(
        peak_times, peak_heights, combined, tres,
        video_path, table_points, ball_workers, None, ml_detector,
    )
    # Post-Filter wie in detect_rallies (Dauer-Clamp + Mindestdauer)
    out = []
    for cand in candidates:
        start, end, score = cand[:3]
        impact = int(cand[3]) if len(cand) > 3 else 0
        duration = end - start
        if duration > detector.max_rally_duration:
            end = start + detector.max_rally_duration
            duration = detector.max_rally_duration
        if duration >= detector.min_rally_duration:
            out.append((start, end, impact))
    tag = "review" if handling_tail else ("trimmed" if side_trim else ("snapped" if snap else "baseline"))
    print(f"    {tag}: {len(out)} Rallys ({time.time()-t0:.0f}s)")
    return out


def overlap(a_s, a_e, b_s, b_e):
    return max(0.0, min(a_e, b_e) - max(a_s, b_s))


def evaluate(detected, gt):
    """Presence-Metriken (wie playzone_measurement) + P1-Boundary-Metriken
    für jedes TP-Paar (Start-/End-Offset, IoU)."""
    acc = gt["accepted"]
    rej = gt["rejected"]
    matched_acc = set()
    tp, fp = 0, 0
    offsets = []
    matched_rej = 0
    for (s, e, imp) in detected:
        best_ratio, best_i = 0.0, -1
        for i, (gs, ge, _) in enumerate(acc):
            ov = overlap(s, e, gs, ge)
            if ov > 0:
                r = ov / min(e - s, ge - gs)
                if r > best_ratio:
                    best_ratio, best_i = r, i
        if best_i >= 0 and best_ratio >= OVERLAP_RATIO:
            tp += 1
            if best_i not in matched_acc:
                matched_acc.add(best_i)
                gs, ge, _ = acc[best_i]
                union = (e - s) + (ge - gs) - overlap(s, e, gs, ge)
                offsets.append({
                    "start_offset": round(s - gs, 2),
                    "end_offset": round(e - ge, 2),
                    "iou": round(overlap(s, e, gs, ge) / union, 3) if union > 0 else 0.0,
                })
        else:
            fp += 1
            if any(overlap(s, e, rs, re_) >= OVERLAP_RATIO * min(e - s, re_ - rs) for rs, re_ in rej):
                matched_rej += 1
    fn = len(acc) - len(matched_acc)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "detected": len(detected), "tp": tp, "fp": fp, "fn": fn,
        "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
        "matched_rejected": matched_rej,
        "boundaries": offsets,
    }


def variant_diff(base, snap):
    """Direkter Varianten-Vergleich: wie viel Footage hat der Snap
    pro Grenze ergänzt (nur TP-Paare mit Overlap >= Regel)."""
    def best_match(det, cands):
        best, best_r = None, 0.0
        for c in cands:
            ov = overlap(det[0], det[1], c[0], c[1])
            if ov > 0:
                r = ov / min(det[1] - det[0], c[1] - c[0])
                if r > best_r:
                    best, best_r = c, r
        return best if best_r >= OVERLAP_RATIO else None

    starts, ends, start_moved, end_moved = [], [], 0, 0
    for d in snap:
        b = best_match(d, base)
        if b is None:
            continue
        ds, de = d[0] - b[0], d[1] - b[1]
        starts.append(ds)
        ends.append(de)
        start_moved += int(ds <= -0.1)
        end_moved += int(de >= 0.1)
    n = len(starts)
    return {
        "pairs": n,
        "start_ext_mean": round(float(np.mean(starts)), 2) if n else None,
        "end_ext_mean": round(float(np.mean(ends)), 2) if n else None,
        "start_moved_earlier": start_moved,
        "end_moved_later": end_moved,
    }


ml_detector = MLBallDetector(MODEL)
detector = RallyDetector()
detector.play_zone_factor = 0.0

results = {}
for match_id, tag in MATCHES:
    video, points, gt = load_match(match_id)
    print(f"\n=== Match {match_id} ({tag}) ===")
    print(f"  Ground-Truth: {len(gt['accepted'])} accepted, {len(gt['rejected'])} rejected")
    motion, fps, onset, times = motion_audio_once(detector, video, tag)
    peak_times, peak_heights, combined, tres = peaks_like_pipeline(detector, motion, fps, onset, times)
    print(f"  Audio-Peaks: {len(peak_times)}")
    results[tag] = {"gt_accepted": len(gt["accepted"]), "gt_rejected": len(gt["rejected"]), "variants": {}}

    base = detect_variant(detector, video, points, peak_times, peak_heights, combined, tres, False, False)
    snap = detect_variant(detector, video, points, peak_times, peak_heights, combined, tres, True, True)
    trimmed = detect_variant(detector, video, points, peak_times, peak_heights, combined, tres, True, False, True)
    review = detect_variant(detector, video, points, peak_times, peak_heights, combined, tres,
                            True, False, handling_tail=True, max_duration=8.0)

    base_m = evaluate(base, gt)
    snap_m = evaluate(snap, gt)
    trim_m = evaluate(trimmed, gt)
    review_m = evaluate(review, gt)
    results[tag]["variants"]["baseline"] = base_m
    results[tag]["variants"]["snapped"] = snap_m
    results[tag]["variants"]["trimmed"] = trim_m
    results[tag]["variants"]["review"] = review_m
    results[tag]["variant_diff"] = variant_diff(base, snap)

    print(f"  baseline: P={base_m['precision']} R={base_m['recall']} F1={base_m['f1']} "
          f"(FP={base_m['fp']}, auf abgelehnten: {base_m['matched_rejected']})")
    print(f"  snapped:  P={snap_m['precision']} R={snap_m['recall']} F1={snap_m['f1']} "
          f"(FP={snap_m['fp']}, auf abgelehnten: {snap_m['matched_rejected']})")
    print(f"  trimmed:  P={trim_m['precision']} R={trim_m['recall']} F1={trim_m['f1']} "
          f"(FP={trim_m['fp']}, auf abgelehnten: {trim_m['matched_rejected']})")
    print(f"  review:   P={review_m['precision']} R={review_m['recall']} F1={review_m['f1']} "
          f"(FP={review_m['fp']}, auf abgelehnten: {review_m['matched_rejected']})")
    for name, m in (("baseline", base_m), ("snapped", snap_m), ("trimmed", trim_m), ("review", review_m)):
        b = m["boundaries"]
        if b:
            print(f"  {name} Grenzen (TP-Paare): Start-Off {np.mean([x['start_offset'] for x in b]):+.2f}s, "
                  f"End-Off {np.mean([x['end_offset'] for x in b]):+.2f}s, IoU {np.mean([x['iou'] for x in b]):.3f}")
    print(f"  Diff snapped-baseline: {results[tag]['variant_diff']}")

    if match_id == 2:
        ok = (base_m["precision"], base_m["recall"], base_m["f1"]) == (
            EQUIVALENCE_ANCHOR["precision"], EQUIVALENCE_ANCHOR["recall"], EQUIVALENCE_ANCHOR["f1"]
        )
        print(f"  Aequivalenz-Anker (ML-Realtest Faktor 0.0): "
              f"{'PASS' if ok else 'FAIL - unerwartete Abweichung!'}")

out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boundary_results.json")
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2, ensure_ascii=False)
print(f"\nErgebnisse: {out_path}")
