"""Dilated TCN for per-frame in-play probability (rally-end refinement).

Input: (B, T, F) feature windows -> per-feature-group linear projection ->
concat -> 4-layer dilated TCN (kernel 3, dilations 1/2/4/8, 64 ch) ->
sigmoid per frame. Small on purpose (a few hundred labeled windows).
"""

import torch
import torch.nn as nn

GROUPS = {"audio": 68, "ball": 6, "pose": 16}
TCN_CHANNELS = 64
DILATIONS = (1, 2, 4, 8)


class DilatedBlock(nn.Module):
    def __init__(self, channels: int, dilation: int, dropout: float):
        super().__init__()
        self.conv = nn.Conv1d(
            channels, channels, kernel_size=3, dilation=dilation, padding=dilation
        )
        self.norm = nn.GroupNorm(1, channels)
        self.drop = nn.Dropout(dropout)
        self.act = nn.ReLU()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.act(self.norm(self.drop(self.conv(x))))


class EndTCN(nn.Module):
    def __init__(self, groups: dict = GROUPS, channels: int = TCN_CHANNELS, dropout: float = 0.2):
        super().__init__()
        self.group_names = list(groups)
        self.projections = nn.ModuleDict(
            {name: nn.Linear(dim, 32) for name, dim in groups.items()}
        )
        self.input_proj = nn.Conv1d(32 * len(groups), channels, kernel_size=1)
        self.blocks = nn.ModuleList(
            DilatedBlock(channels, d, dropout) for d in DILATIONS
        )
        self.head = nn.Conv1d(channels, 1, kernel_size=1)

    def forward(self, x: dict[str, torch.Tensor]) -> torch.Tensor:
        # (B, T, F) -> (B, T, groups*32) -> (B, C, T)
        parts = [self.projections[name](x[name]) for name in self.group_names]
        h = self.input_proj(torch.cat(parts, dim=2).transpose(1, 2))
        for block in self.blocks:
            h = block(h)
        return torch.sigmoid(self.head(h)).transpose(1, 2).squeeze(-1)  # (B, T)


def split_groups(x: torch.Tensor, groups: dict = GROUPS) -> dict[str, torch.Tensor]:
    """Split a flat (B, T, sum(dims)) feature tensor into the given groups."""
    out, offset = {}, 0
    for name, dim in groups.items():
        out[name] = x[:, :, offset : offset + dim]
        offset += dim
    return out
