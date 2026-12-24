"""Hysteresis decoding of per-frame in-play probabilities.

Enter the in-play state at p >= enter, leave after p < exit holds for
min_hold frames. Returns the last frame index inside the state (-1 if never
entered). Frame rate is the shared 25 fps grid.
"""

GRID_FPS = 25.0

DEFAULT_ENTER = 0.6
DEFAULT_EXIT = 0.4
DEFAULT_MIN_HOLD = int(0.4 * GRID_FPS)  # 10 frames


def decode_end(probabilities, enter: float = DEFAULT_ENTER, exit_: float = DEFAULT_EXIT,
               min_hold: int = DEFAULT_MIN_HOLD) -> int:
    import numpy as np

    p = np.asarray(probabilities, dtype=np.float32)
    n = len(p)
    in_state = False
    low_run = 0
    last_inside = -1
    for i in range(n):
        if p[i] >= enter:
            in_state = True
            low_run = 0
            last_inside = i
        elif in_state:
            if p[i] >= exit_:
                low_run = 0
                last_inside = i
            else:
                low_run += 1
                if low_run >= min_hold:
                    break
    return last_inside


def target_end(target, threshold: float = 0.5) -> int:
    import numpy as np

    idx = np.nonzero(np.asarray(target) >= threshold)[0]
    return int(idx[-1]) if len(idx) else -1
