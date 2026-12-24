import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ml import end_eval


def _write_labels(tmp_path, labels):
    match_dir = tmp_path / "boundary_review"
    match_dir.mkdir()
    (match_dir / "match_9.json").write_text(
        json.dumps({"match_id": 9, "updated_at": None, "rallies": labels}),
        encoding="utf-8",
    )


def test_load_labels_uses_desired_end_and_good_fallback(tmp_path):
    _write_labels(
        tmp_path,
        {
            "1": {"clip_end": 10.0, "desired_end": 8.0, "good": False},
            "2": {"clip_end": 12.0, "desired_end": None, "good": True},
            "3": {"clip_end": 14.0, "desired_end": None, "good": False},
        },
    )
    with patch.object(end_eval, "REVIEW_DIR", str(tmp_path / "boundary_review")):
        labels = end_eval.load_labels()
    assert labels[(9, 1)]["desired_end"] == 8.0
    assert labels[(9, 2)]["desired_end"] == 12.0  # good-as-is -> clip_end
    assert (9, 3) not in labels  # neither desired_end nor good


def test_load_labels_skips_touched_but_unlabeled_and_not_a_rally(tmp_path):
    _write_labels(
        tmp_path,
        {
            # only end_type set: desired bounds still equal the clip bounds
            "1": {"clip_start": 1.0, "clip_end": 5.0, "desired_start": 1.0, "desired_end": 5.0,
                  "good": False, "end_type": "net"},
            "2": {"clip_start": 1.0, "clip_end": 5.0, "desired_start": 1.0, "desired_end": 4.0,
                  "good": False},
            "3": {"clip_start": 1.0, "clip_end": 5.0, "desired_start": 1.0, "desired_end": 5.0,
                  "good": False, "not_a_rally": True},
        },
    )
    with patch.object(end_eval, "REVIEW_DIR", str(tmp_path / "boundary_review")):
        labels = end_eval.load_labels()
    assert (9, 1) not in labels  # touched but not confirmed
    assert labels[(9, 2)]["desired_end"] == 4.0
    assert (9, 3) not in labels  # handling clip, no real end


def test_metrics_counts_cut_and_overrun(tmp_path):
    _write_labels(
        tmp_path,
        {
            "1": {"clip_end": 10.0, "desired_end": 8.0, "good": False},  # +2.0 late
            "2": {"clip_end": 12.0, "desired_end": 13.0, "good": False},  # -1.0 cut
        },
    )
    with patch.object(end_eval, "REVIEW_DIR", str(tmp_path / "boundary_review")):
        result = end_eval.evaluate({(9, 1): 10.0, (9, 2): 12.0})
    m = result["total"]
    assert m["n"] == 2
    assert m["mae"] == 1.5
    assert m["bias"] == 0.5
    assert m["cut_rate"] == 50.0
    assert m["within_1.0"] == 50.0  # only the -1.0 cut is within 1 s


def test_evaluate_skips_unknown_rallies(tmp_path):
    _write_labels(tmp_path, {"1": {"clip_end": 10.0, "desired_end": 8.0, "good": False}})
    with patch.object(end_eval, "REVIEW_DIR", str(tmp_path / "boundary_review")):
        result = end_eval.evaluate({(9, 1): 8.2, (9, 99): 1.0})
    assert result["total"]["n"] == 1
    assert result["total"]["within_0.3"] == 100.0
