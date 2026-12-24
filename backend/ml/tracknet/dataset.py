"""TrackNet training dataset from the TTLab labeling export.

Samples are 3 frames spaced at 25 fps (f-context, f, f+context) around each
labeled frame pulled straight from the match videos; the CENTER frame is
supervised (our labels are sparse). Targets: Gaussian heatmap (sigma 2.5) at
the bbox center of the labeled ball; has_ball=False frames give empty
heatmaps (negatives).

Split happens in train.py: whole-match holdout or temporal tail (temporal_frac).
"""

import json
import os
import sqlite3
from typing import Optional

import cv2
import numpy as np
import torch
from torch.utils.data import Dataset

from ml.tracknet.model import HEIGHT, WIDTH, gaussian_heatmap

IN_CH = 9  # 3 frames x RGB

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
DB_PATH = os.path.join(DATA_DIR, "db", "ttlab.db")
ANNOTATIONS_PATH = os.path.join(DATA_DIR, "datasets", "v1-ml-training", "annotations.json")


def match_video_paths() -> dict:
    con = sqlite3.connect(DB_PATH)
    try:
        return {int(i): p for i, p in con.execute("SELECT id, file_path FROM matches")}
    finally:
        con.close()


class TrackNetDataset(Dataset):
    def __init__(
        self,
        annotations_path: str = ANNOTATIONS_PATH,
        match_ids: Optional[list] = None,
        flip: bool = False,
        brightness: bool = False,
        temporal_frac: float = 0.0,
    ):
        """temporal_frac > 0: take the LAST fraction of match-2 frames
        (sorted by frame_index) as this split — the honest fold while all
        labels live in one match. shortcut: replace by per-match folds once
        more matches are labeled."""
        with open(annotations_path, encoding="utf-8") as f:
            items = json.load(f)
        self.videos = match_video_paths()
        if match_ids is not None:
            items = [a for a in items if a["match_id"] in match_ids]
        if temporal_frac > 0:
            items = sorted(items, key=lambda a: (a["match_id"], a["frame_index"]))
            cut = int(len(items) * (1 - temporal_frac))
            items = items[cut:]
        self.items = items
        self.flip = flip
        self.brightness = brightness
        # context frames are sampled at 25 fps spacing so training matches
        # the inference grid (120 fps videos would otherwise give ~identical
        # neighbor frames with almost no temporal signal)
        self._fps_cache: dict[int, float] = {}
        self._rotation_cache: dict[int, int] = {}

    def _rotation(self, match_id: int) -> int:
        # labels were made on display-rotated frames (labeling.py rotates);
        # the raw video is rotated 180 deg for the ground-truth matches
        if match_id not in self._rotation_cache:
            from app.video_processor import get_display_rotation

            self._rotation_cache[match_id] = get_display_rotation(self.videos[match_id])
        return self._rotation_cache[match_id]

    def _fps(self, match_id: int) -> float:
        if match_id not in self._fps_cache:
            cap = cv2.VideoCapture(self.videos[match_id])
            self._fps_cache[match_id] = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
            cap.release()
        return self._fps_cache[match_id]

    def __len__(self) -> int:
        return len(self.items)

    def _load_frames(self, video_path: str, frame_index: int, context: int) -> Optional[np.ndarray]:
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            return None
        try:
            # one seek, then grab/read forward (3 seeks per sample was the
            # dominant training cost on 120 fps H.264 videos)
            targets = [max(0, frame_index - context), frame_index, frame_index + context]
            cap.set(cv2.CAP_PROP_POS_FRAMES, targets[0])
            frames = []
            pos = targets[0]
            for t in targets:
                while pos < t:
                    if not cap.grab():
                        return None
                    pos += 1
                ok, frame = cap.read()
                if not ok or frame is None:
                    return None
                frames.append(frame)
                pos += 1
            return np.stack(frames)
        finally:
            cap.release()

    def __getitem__(self, idx: int):
        ann = self.items[idx]
        context = max(1, round(self._fps(ann["match_id"]) / 25.0))
        frames = self._load_frames(self.videos[ann["match_id"]], int(ann["frame_index"]), context)
        if frames is None:
            # unreadable video -> empty sample so batch shapes stay stable
            return torch.zeros(IN_CH, HEIGHT, WIDTH), torch.zeros((1, HEIGHT, WIDTH))
        rotation = self._rotation(ann["match_id"])
        if rotation:
            from app.video_processor import rotate_frame

            frames = np.stack([rotate_frame(f, rotation) for f in frames])

        do_flip = self.flip and np.random.rand() < 0.5
        gain = 1.0 + np.random.uniform(-0.25, 0.25) if self.brightness else 1.0
        resized = np.stack(
            [cv2.resize(f, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA) for f in frames]
        )
        if do_flip:
            resized = resized[:, :, :, ::-1]
        if gain != 1.0:
            resized = np.clip(resized * gain, 0, 255)

        x = torch.from_numpy(np.ascontiguousarray(resized)).permute(3, 0, 1, 2)
        x = x.reshape(IN_CH, HEIGHT, WIDTH).float() / 255.0

        target = torch.zeros((1, HEIGHT, WIDTH))
        if ann.get("has_ball") and ann.get("bboxes"):
            cx, cy = float(ann["bboxes"][0][0]), float(ann["bboxes"][0][1])
            if do_flip:
                cx = 1.0 - cx
            target[0] = gaussian_heatmap(cx * WIDTH, cy * HEIGHT)
        return x, target
