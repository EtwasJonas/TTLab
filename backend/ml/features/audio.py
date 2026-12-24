"""Audio features on a 25 fps grid: log-mel, RMS, 10 kHz impact-band energy,
onset strength, spectral centroid.

The 10 kHz high-pass band isolates table-bounce/racket impact energy
(arXiv 2409.11760: table bounces peak around 11 kHz, robust against speech).
"""

import os

import numpy as np

SAMPLE_RATE = 22050
GRID_FPS = 25.0
HOP = int(round(SAMPLE_RATE / GRID_FPS))  # 882 samples = 40 ms
N_MELS = 64
FEATURE_DIM = N_MELS + 4  # mel + rms + hp_energy + onset + centroid


def _load_audio(video_path: str, offset: float, duration: float | None):
    """Decode via ffmpeg to a temp WAV — libsndfile can't read AAC/MOV and
    librosa's audioread fallback deadlocks on these files."""
    import subprocess
    import tempfile

    import soundfile as sf

    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", f"{offset:.3f}",
        "-i", video_path,
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
    ]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += [tmp.name]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg-Audio-Fehler: {result.stderr[:200]}")
        y, sr = sf.read(tmp.name, dtype="float32", always_2d=False)
    finally:
        os.unlink(tmp.name)
    if y.ndim > 1:
        y = y.mean(axis=1)
    return y, sr


def audio_features(
    video_path: str, offset: float = 0.0, duration: float | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Returns (features (T, 68) float32, times (T,) seconds on a 25 fps grid).

    With offset/duration the grid is LOCAL to the window (times start at 0);
    without them it covers the whole video.
    """
    import librosa
    from scipy.signal import butter, sosfiltfilt

    y, sr = _load_audio(video_path, offset, duration)
    if len(y) < HOP:
        return np.zeros((0, FEATURE_DIM), dtype=np.float32), np.zeros((0,), dtype=np.float32)

    y_hp = sosfiltfilt(butter(4, 10000, "hp", fs=sr, output="sos"), y)

    common = {"hop_length": HOP, "n_fft": 2048}
    mel = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=N_MELS, fmax=11000, **common)
    log_mel = np.log1p(mel).T
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=HOP).T
    hp_energy = librosa.feature.rms(y=y_hp, frame_length=2048, hop_length=HOP).T
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)[:, None]
    centroid = librosa.feature.spectral_centroid(y=y, sr=sr, **common).T

    t = min(len(log_mel), len(rms), len(hp_energy), len(onset), len(centroid))
    features = np.concatenate(
        [log_mel[:t], rms[:t], hp_energy[:t], onset[:t], centroid[:t]], axis=1
    ).astype(np.float32)
    times = np.arange(t, dtype=np.float32) / GRID_FPS
    return features, times
