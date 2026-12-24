"""Dump one TrackNet sample: input stats, target max/location, prediction max/location.

Usage (from backend/): python -m ml.tracknet.debug_sample [index]
"""

import os
import sys

import numpy as np
import torch

from ml.tracknet.dataset import TrackNetDataset
from ml.tracknet.model import TrackNet

STATE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data",
                 "tracknet", "tracknet_temporal.pt")
)

idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
ds = TrackNetDataset()
x, target = ds[idx]
print(f"sample {idx}: x {tuple(x.shape)} target {tuple(target.shape)}")
print(f"x: mean {x.mean():.4f} std {x.std():.4f} min {x.min():.3f} max {x.max():.3f}")
for c in range(x.shape[0]):
    ch = x[c]
    print(f"  ch{c}: mean {ch.mean():.4f} std {ch.std():.4f} max {ch.max():.3f}")
t = target[0]
ti = np.unravel_index(int(t.argmax()), t.shape)
print(f"target: max {t.max():.3f} at (y {ti[0]}, x {ti[1]}); nonzero px {(t > 0.01).sum()}")

model = TrackNet()
model.load_state_dict(torch.load(STATE, map_location="cpu"))
model.eval()
with torch.no_grad():
    pred = model(x.unsqueeze(0))[0, 0]
pi = np.unravel_index(int(pred.argmax()), pred.shape)
print(f"pred: max {pred.max():.4f} at (y {pi[0]}, x {pi[1]}); mean {pred.mean():.5f}")
print(f"pred>0.05 px: {(pred > 0.05).sum()}, >0.2 px: {(pred > 0.2).sum()}")
print(f"item: {ds.items[idx]}")
