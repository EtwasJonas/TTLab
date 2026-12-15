"""Szenarien für die P7-Rally-Grenzen: Head-Strip + Boundary-Snap.

Head-Strip (Spiegel von _strip_bounce_tail): Vor-Serve-Ballbehandlung
(Aufpicke-Dribbling vor dem Wurf) erzeugt schrumpfende Abstände UND
schrumpfende Lautstärke am Gruppen-Kopf, gefolgt vom lauten ersten
echten Schlag. Echte Rallys beginnen mit dem Schlag und alternieren -
sie werden nie beschnitten.

Boundary-Snap: die fixen Buffer bleiben der innere Anker, die Grenze
darf sich nur nach AUßEN verschieben (nie Rally-Inhalt abschneiden).
"""
import numpy as np
import pytest

from app.rally_detection import RallyDetector


def check_head_unchanged(detector, times, heights):
    t, h, trimmed = detector._strip_serve_head(list(times), list(heights))
    return t == list(times) and h == list(heights) and trimmed is False


class TestStripServeHead:
    def test_dribble_head_is_stripped(self, detector):
        # Aufpicke-Dribbling (leise, Lücken schrumpfen), dann lauter Aufschlag
        times = [10.0, 10.4, 10.7, 10.9, 11.5]
        heights = [0.6, 0.5, 0.4, 0.3, 1.0]
        t, h, trimmed = detector._strip_serve_head(times, heights)
        assert trimmed is True
        assert t == [11.5] and h == [1.0]

    def test_real_rally_head_not_stripped(self, detector):
        # Schlag laut, Platten-Bounce leise, Schlag laut: alternierend,
        # Abstände gleichbleibend -> kein Decay-Muster
        times = [0.0, 0.8, 1.6, 2.4, 3.2]
        heights = [1.0, 0.5, 1.0, 0.5, 1.0]
        assert check_head_unchanged(detector, times, heights)

    def test_serve_plus_bounce_not_stripped(self, detector):
        # Kritisch: Aufschlag + ein leiser Platten-Bounce (2 Impacts) darf
        # NICHT als Decay-Kopf gelten (deshalb mind. 3 Impacts im Muster)
        assert check_head_unchanged(detector, [0.0, 0.3], [1.0, 0.4])
        assert check_head_unchanged(detector, [0.0, 0.3, 0.9], [1.0, 0.4, 1.0])

    def test_whole_group_decaying_not_stripped(self, detector):
        # Reiner ausklingender Ball ohne lauten Folge-Schlag: keine klare
        # Lautstärke-Spitze am Übergang -> unverändert (Tail-Filter
        # verwirft die Gruppe komplett)
        times = [10.0, 10.4, 10.7, 10.9]
        heights = [0.8, 0.6, 0.45, 0.3]
        assert check_head_unchanged(detector, times, heights)

    def test_weak_rise_not_stripped(self, detector):
        # Decay-Kopf, aber kein klarer Lautstärke-Sprung (0.5 <= 0.45/0.9)
        times = [10.0, 10.4, 10.7, 11.3]
        heights = [0.6, 0.5, 0.45, 0.5]
        assert check_head_unchanged(detector, times, heights)

    def test_short_group_not_stripped(self, detector):
        assert check_head_unchanged(detector, [0.0], [1.0])
        assert check_head_unchanged(detector, [0.0, 0.5], [1.0, 0.1])

    def test_input_lists_not_mutated(self, detector):
        times = [10.0, 10.4, 10.7, 10.9, 11.5]
        heights = [0.6, 0.5, 0.4, 0.3, 1.0]
        t_in, h_in = list(times), list(heights)
        detector._strip_serve_head(times, heights)
        assert times == t_in and heights == h_in


class TestSnapHelpers:
    def test_strip_bounds(self, detector):
        # first_peak=10, last_peak=13: Start-Streifen [8.4, 9.2],
        # End-Streifen [13.3, 14.2] (Buffer 0.8/0.3, Fenster 0.8/0.9)
        assert detector._snap_strip_bounds(10.0, 13.0) == pytest.approx((8.4, 9.2, 13.3, 14.2))

    def test_strip_bounds_clamp_at_zero(self, detector):
        assert detector._snap_strip_bounds(0.5, 1.0) == (0.0, 0.0, 1.3, 2.2)

    def test_apply_snap_extends_outward(self, detector):
        s, e = RallyDetector._apply_boundary_snap(9.2, 13.3, 8.5, 14.0)
        assert (s, e) == (8.5, 14.0)

    def test_apply_snap_keeps_anchor_without_evidence(self, detector):
        s, e = RallyDetector._apply_boundary_snap(9.2, 13.3, None, None)
        assert (s, e) == (9.2, 13.3)

    def test_apply_snap_never_pulls_inward(self, detector):
        # Beweis kommt per Konstruktion aus dem Streifen, aber min/max
        # sicherstellen es auch dann
        s, e = RallyDetector._apply_boundary_snap(9.2, 13.3, 9.5, 13.0)
        assert (s, e) == (9.2, 13.3)

    def test_apply_snap_clamps_negative_start(self, detector):
        s, _e = RallyDetector._apply_boundary_snap(0.0, 3.0, -0.5, None)
        assert s == 0.0


class TestWiring:
    PEAKS_T = [10.0, 10.4, 10.7, 10.9, 11.5, 12.3, 13.1]
    PEAKS_H = [0.6, 0.5, 0.4, 0.3, 1.0, 0.9, 1.0]
    TABLE = [(0, 0), (1, 0), (1, 1), (0, 1)]

    def _run(self, detector, head_strip, snap, table_points=None):
        detector.head_strip = head_strip
        detector.boundary_snap = snap
        detector.handling_tail = False
        return detector._rallies_from_audio_peaks(
            np.array(self.PEAKS_T),
            np.array(self.PEAKS_H),
            np.ones(200),
            0.1,
            "video_existiert_nicht.mp4",
            table_points,
            1,
            None,
            None,
        )

    def test_head_strip_moves_candidate_start(self, detector):
        base = self._run(detector, head_strip=False, snap=False)
        stripped = self._run(detector, head_strip=True, snap=False)
        # Basis: Start am ersten Dribbling-Peak (10.0 - 0.8), 7 Impacts.
        assert base[0][0] == 9.2 and base[0][3] == 7
        # Gestrippt: Start am echten Aufschlag (11.5 - 0.8), 3 Impacts.
        assert stripped[0][0] == 10.7 and stripped[0][3] == 3

    def test_snap_extends_candidates(self, detector, monkeypatch):
        # Ball-Evidenz an beiden Streifen-Rändern "gefunden"
        def fake_snap_scanner(video_path, table_points, ball_detector=None):
            def release():
                pass

            def scan(first_peak, last_peak):
                return first_peak - 1.0, last_peak + 1.0

            return release, scan

        def fake_ball_scanner(video_path, table_points, ball_detector=None):
            def release():
                pass

            def scan(peak_times):
                return len(peak_times), None

            return release, scan

        monkeypatch.setattr(detector, "_snap_scanner", fake_snap_scanner)
        monkeypatch.setattr(detector, "_ball_scanner", fake_ball_scanner)
        result = self._run(detector, head_strip=False, snap=True, table_points=self.TABLE)
        # Start 10.0 - 0.8 = 9.2 -> nach außen auf 9.0 (Ball-Evidenz),
        # Ende 13.1 + 0.3 = 13.4 -> nach außen auf 14.1
        assert result[0][0] == 9.0 and result[0][1] == 14.1

    def test_snap_degrades_to_buffers_without_video(self, detector, monkeypatch):
        # Echte Scanner: Video nicht öffnbar -> _snap_scanner liefert
        # (None, None) -> die Buffer-Anker bleiben unverändert erhalten
        def fake_ball_scanner(video_path, table_points, ball_detector=None):
            def release():
                pass

            def scan(peak_times):
                return len(peak_times), None

            return release, scan

        monkeypatch.setattr(detector, "_ball_scanner", fake_ball_scanner)
        off = self._run(detector, head_strip=False, snap=False, table_points=self.TABLE)
        on = self._run(detector, head_strip=False, snap=True, table_points=self.TABLE)
        assert [c[:3] for c in off] == [c[:3] for c in on]
