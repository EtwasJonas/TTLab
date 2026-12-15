"""Tests for the one-side tail trim (post-rally ball handling).

A real rally alternates table sides; post-rally ball handling (pick up
and bounce on the table) stays on one side. Positions are (x, y, t) in
normalized display coordinates, just like the rally gate positions.
"""
import numpy as np
import pytest

from app.rally_detection import RallyDetector

TABLE = [(0.2, 0.4), (0.8, 0.4), (0.8, 0.6), (0.2, 0.6)]


@pytest.fixture(autouse=True)
def _enable_side_trim(detector):
    detector.side_trim = True
    detector.handling_tail = False


def side_pos(times, sides):
    xs = {"L": 0.3, "R": 0.7}
    return [(xs[s], 0.5, t) for s, t in zip(sides, times)]


class TestTrimOneSideTail:
    def test_alternating_sides_not_trimmed(self, detector):
        times = [0.0, 0.5, 1.0, 1.5, 2.0]
        positions = side_pos(times, "LRLRL")
        assert detector._trim_one_side_tail(times, positions, TABLE) == times

    def test_short_one_side_tail_not_trimmed(self, detector):
        detector.one_side_timeout = 1.0
        times = [0.0, 0.5, 1.0, 1.5, 2.0]
        # last side change at 1.5, same side until 2.0 (0.5 <= 1.0)
        positions = side_pos(times, "LRLRR")
        assert detector._trim_one_side_tail(times, positions, TABLE) == times

    def test_trailing_handling_is_trimmed(self, detector):
        detector.one_side_timeout = 1.0
        times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
        positions = side_pos([0.0, 0.5, 1.0, 1.5, 2.5, 3.0, 3.5], "LRLRRRR")
        result = detector._trim_one_side_tail(times, positions, TABLE)
        assert result == [0.0, 0.5, 1.0, 1.5, 2.0]

    def test_pure_one_side_group_dropped(self, detector):
        detector.one_side_timeout = 1.0
        times = [0.0, 0.5, 1.0, 1.5, 2.0]
        positions = side_pos(times, "LLLLL")
        assert detector._trim_one_side_tail(times, positions, TABLE) is None

    def test_sparse_one_side_tracking_not_dropped(self, detector):
        detector.one_side_timeout = 1.0
        times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
        positions = side_pos([0.0, 1.0, 3.0], "LLL")
        assert detector._trim_one_side_tail(times, positions, TABLE) == times

    def test_drop_when_trim_leaves_too_little(self, detector):
        detector.one_side_timeout = 1.0
        times = [0.0, 0.1, 2.0, 2.5, 3.0]
        positions = side_pos([0.0, 0.1, 2.0, 2.5, 3.0], "RLLLL")
        assert detector._trim_one_side_tail(times, positions, TABLE) is None

    def test_vertical_table_orientation(self, detector):
        detector.one_side_timeout = 1.0
        table = [(0.4, 0.2), (0.6, 0.2), (0.6, 0.8), (0.4, 0.8)]
        times = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
        positions = [
            (0.5, 0.3, 0.0), (0.5, 0.7, 0.5), (0.5, 0.3, 1.0),
            (0.5, 0.7, 1.5), (0.5, 0.7, 2.0), (0.5, 0.7, 2.5),
            (0.5, 0.7, 3.0),
        ]
        result = detector._trim_one_side_tail(times, positions, table)
        assert result == [0.0, 0.5, 1.0, 1.5, 2.0]

    def test_disabled_and_missing_evidence_untouched(self, detector):
        times = [0.0, 0.5, 1.0, 2.0, 2.5]
        positions = side_pos([0.0, 0.5, 1.0, 2.0, 2.5], "LLLLL")
        assert detector._trim_one_side_tail(times, None, TABLE) == times
        assert detector._trim_one_side_tail(times, positions[:1], TABLE) == times
        assert detector._trim_one_side_tail(times, positions, None) == times
        detector.side_trim = False
        assert detector._trim_one_side_tail(times, positions, TABLE) == times


class TestWiring:
    def test_boundary_snap_off_by_default(self, detector):
        assert detector.boundary_snap is False

    def test_rallies_from_audio_peaks_applies_side_trim(self, detector, monkeypatch):
        detector.one_side_timeout = 1.0
        table = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        peak_t = np.array([0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5])
        peak_h = np.array([1.0, 0.5, 1.0, 0.5, 1.0, 0.5, 1.0, 0.5])

        def fake_ball_scanner(video_path, table_points, ball_detector=None):
            def release():
                pass

            def scan(peak_times):
                positions = []
                for i, t in enumerate(peak_times):
                    x = 0.3 if i % 2 == 0 else 0.7
                    if t >= 1.5:
                        x = 0.7
                    positions.append((x, 0.5, t))
                return len(positions), positions

            return release, scan

        monkeypatch.setattr(detector, "_ball_scanner", fake_ball_scanner)
        candidates = detector._rallies_from_audio_peaks(
            peak_t, peak_h, np.ones(200), 0.1, "video_existiert_nicht.mp4",
            table, 1, None, object(),
        )
        assert len(candidates) == 1
        start, end, _score, impacts, _hits, _gate = candidates[0]
        assert start == 0.0 and end == 2.3 and impacts == 5
