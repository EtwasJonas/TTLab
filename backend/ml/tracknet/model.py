"""TrackNet-style heatmap ball tracker (table-tennis ball, 288x512).

Minimal TrackNetV2/V3 U-Net: 3 consecutive RGB frames in (9 ch), one heatmap
out (center frame supervised — our labels are sparse, unlike TrackNet's dense
per-frame labels). Decode: threshold 0.5, largest blob centroid.
"""

import torch
import torch.nn as nn

IN_FRAMES = 3
HEIGHT = 288
WIDTH = 512
SIGMA = 2.5
THRESHOLD = 0.5
TOLERANCE_PX = 4.0  # TP tolerance for evaluation


class Double2DConv(nn.Module):
    def __init__(self, in_dim, out_dim):
        super().__init__()
        self.seq = nn.Sequential(
            nn.Conv2d(in_dim, out_dim, 3, padding=1),
            nn.BatchNorm2d(out_dim),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_dim, out_dim, 3, padding=1),
            nn.BatchNorm2d(out_dim),
            nn.ReLU(inplace=True),
        )

    def forward(self, x):
        return self.seq(x)


class Triple2DConv(nn.Module):
    def __init__(self, in_dim, out_dim):
        super().__init__()
        self.seq = nn.Sequential(
            nn.Conv2d(in_dim, out_dim, 3, padding=1),
            nn.BatchNorm2d(out_dim),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_dim, out_dim, 3, padding=1),
            nn.BatchNorm2d(out_dim),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_dim, out_dim, 3, padding=1),
            nn.BatchNorm2d(out_dim),
            nn.ReLU(inplace=True),
        )

    def forward(self, x):
        return self.seq(x)


class TrackNet(nn.Module):
    """Input (N, 9, 288, 512) -> output (N, 1, 288, 512) sigmoid heatmap."""

    def __init__(self, in_dim: int = IN_FRAMES * 3, out_dim: int = 1):
        super().__init__()
        self.down1 = Double2DConv(in_dim, 64)
        self.down2 = Double2DConv(64, 128)
        self.down3 = Double2DConv(128, 256)
        self.bottleneck = Triple2DConv(256, 512)
        self.up1 = Double2DConv(768, 256)
        self.up2 = Double2DConv(384, 128)
        self.up3 = Double2DConv(192, 64)
        self.predictor = nn.Conv2d(64, out_dim, 1)
        self.sigmoid = nn.Sigmoid()
        self.pool = nn.MaxPool2d(2, 2)
        self.upsample = nn.Upsample(scale_factor=2, mode="nearest")

    def forward(self, x):
        x1 = self.down1(x)  # 64, 288, 512
        x2 = self.down2(self.pool(x1))  # 128, 144, 256
        x3 = self.down3(self.pool(x2))  # 256, 72, 128
        x = self.bottleneck(self.pool(x3))  # 512, 36, 64
        x = self.up1(torch.cat([self.upsample(x), x3], dim=1))  # 256, 72, 128
        x = self.up2(torch.cat([self.upsample(x), x2], dim=1))  # 128, 144, 256
        x = self.up3(torch.cat([self.upsample(x), x1], dim=1))  # 64, 288, 512
        return self.sigmoid(self.predictor(x))


def weighted_bce(pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    """Plain BCE over the heatmap.

    The official TrackNetV2 wBCE (w = prediction) has a stable constant-output
    equilibrium when positives are ~0.1% of pixels: the (1-p)^2 factor dampens
    the blob gradient below the background term, and training collapses to a
    near-constant heatmap (measured: loss 0.0007, F1 0.0 even on train frames).
    Plain BCE gives blob pixels gradient ~1/p, so localization is the steepest
    descent direction and training escapes the constant minimum.
    """
    eps = 1e-7
    p = pred.clamp(eps, 1 - eps)
    t = target.clamp(0.0, 1.0)
    loss = -(t * torch.log(p) + (1 - t) * torch.log(1 - p))
    return loss.mean()


def gaussian_heatmap(cx: float, cy: float, sigma: float = SIGMA) -> torch.Tensor:
    ys, xs = torch.meshgrid(
        torch.arange(HEIGHT, dtype=torch.float32),
        torch.arange(WIDTH, dtype=torch.float32),
        indexing="ij",
    )
    return torch.exp(-((xs - cx) ** 2 + (ys - cy) ** 2) / (2 * sigma**2))


def decode_heatmap(heatmap: torch.Tensor, threshold: float = THRESHOLD):
    """Largest blob centroid above the threshold -> (x, y, confidence) | None."""
    import numpy as np

    hm = heatmap.detach().cpu().numpy()
    mask = (hm > threshold).astype(np.uint8)
    if not mask.any():
        return None
    count, labels = cv2_connected(mask)
    if count == 0:
        return None
    best = 1 + int(np.argmax(np.bincount(labels.ravel())[1:]))
    ys, xs = np.nonzero(labels == best)
    return float(xs.mean()), float(ys.mean()), float(hm[ys, xs].max())


def cv2_connected(mask):
    import cv2

    return cv2.connectedComponents(mask)
