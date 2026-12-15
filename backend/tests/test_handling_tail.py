"""Tests for the relaxed handling-tail filter (calibrated on review labels).

Post-rally ball handling can decay slower than the strict bounce filter
expects: gaps and heights still trend down, but with noise. A suffix of at
least 3 impacts that does not grow beyond small tolerances is trimmed.
"""
import numpy as np

from app.rally_detection import RallyDetector


class TestStripHandlingTail:
    def test_relaxed_decay_suffix_trimmed(self, detector):
        times = [0.0, 0.3, 0.7, 1.3, 2.3, 2.9, 3.45]
        heights = [1.0, 0.5, 1.0, 0.5, 0.55, 0.45, 0.4]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is True
        assert t == [0.0, 0.3, 0.7]
        assert h == [1.0, 0.5, 1.0]

    def test_slightly_longer_last_gap_still_trimmed(self, detector):
        times = [0.0, 0.3, 0.7, 1.2, 2.2, 2.9, 3.5]
        heights = [1.0, 0.5, 1.0, 0.5, 0.52, 0.47, 0.44]
        t, _, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is True
        assert t == [0.0, 0.3, 0.7]

    def test_growing_gaps_not_trimmed(self, detector):
        times = [0.0, 0.5, 1.0, 2.5, 4.5, 7.0]
        heights = [1.0, 0.8, 0.6, 0.4, 0.3, 0.2]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is False
        assert t == times and h == heights

    def test_growing_heights_not_trimmed(self, detector):
        times = [0.0, 0.5, 1.0, 1.8, 2.4, 2.9]
        heights = [0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is False
        assert t == times and h == heights

    def test_suffix_too_short_not_trimmed(self, detector):
        times = [0.0, 0.5, 1.0, 1.6]
        heights = [1.0, 0.5, 1.0, 0.4]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is False
        assert t == times and h == heights

    def test_too_few_peaks_left_not_trimmed(self, detector):
        times = [0.0, 1.0, 1.8, 2.5]
        heights = [1.0, 0.8, 0.7, 0.6]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is False
        assert t == times and h == heights

    def test_kept_span_too_short_not_trimmed(self, detector):
        times = [0.0, 0.1, 1.0, 1.8, 2.5]
        heights = [1.0, 0.8, 0.7, 0.6, 0.5]
        t, h, trimmed = detector._strip_handling_tail(times, heights)
        assert trimmed is False
        assert t == times and h == heights


class TestDefaultsAndWiring:
    def test_new_defaults(self, detector):
        assert detector.handling_tail is True
        assert detector.side_trim is False
        assert not hasattr(detector, "max_rally_duration")

    def test_filter_disabled(self, detector):
        detector.handling_tail = False
        times = [0.0, 0.5, 1.0, 1.8, 2.4, 2.9]
        heights = [1.0, 0.5, 1.0, 0.5, 0.45, 0.4]
        assert detector._strip_handling_tail(times, heights) == (times, heights, False)

    def test_rallies_from_audio_peaks_applies_handling_tail(self, detector):
        peak_t = np.array([0.0, 0.5, 1.0, 1.4, 2.3, 3.1, 3.8])
        peak_h = np.array([1.0, 0.5, 1.0, 0.50, 0.45, 0.40, 0.38])
        candidates = detector._rallies_from_audio_peaks(
            peak_t, peak_h, np.ones(100), 0.1, "video_existiert_nicht.mp4",
            None, 1, None, object(),
        )
        assert len(candidates) == 1
        start, end, _score, impacts, _hits, _gate = candidates[0]
        assert start == 0.0
        assert end == 1.3
        assert impacts == 3

    def test_strict_bounce_filter_unchanged(self, detector):
        times = [0.0, 0.8, 1.6, 2.4, 3.0, 3.35, 3.6, 3.75]
        heights = [1.0, 0.9, 1.0, 0.9, 0.5, 0.4, 0.3, 0.2]
        t, h, trimmed = detector._strip_bounce_tail(times, heights)
        assert trimmed is True
        assert t == [0.0, 0.8, 1.6]
        assert h == [1.0, 0.9, 1.0]
