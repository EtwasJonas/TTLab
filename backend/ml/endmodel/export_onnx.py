"""Export the trained rally-end TCN to ONNX (flat (B, T, F) input).

Usage: python -m ml.endmodel.export_onnx [--state end_tcn_audio+ball+pose.pt] [--out rally_end_tcn.onnx]
"""

import argparse
import os
import sys

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
OUT_DIR = os.path.join(DATA_DIR, "endmodel")
MODELS_DIR = os.path.join(DATA_DIR, "models", "end")


def main():
    import torch
    from ml.endmodel.model import EndTCN, GROUPS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default="end_tcn_audio+ball+pose.pt")
    parser.add_argument("--out", default=os.path.join(MODELS_DIR, "rally_end_tcn.onnx"))
    args = parser.parse_args()

    state_path = os.path.join(OUT_DIR, args.state)
    if not os.path.exists(state_path):
        raise SystemExit(f"Zustandsdatei fehlt: {state_path}")
    feature_dim = sum(GROUPS.values())
    model = EndTCN()
    model.load_state_dict(torch.load(state_path, map_location="cpu", weights_only=True))
    model.eval()

    class Flat(torch.nn.Module):
        """(B, T, F) in -> (B, T) out; group slicing traced into the graph."""

        def __init__(self, inner: EndTCN):
            super().__init__()
            self.inner = inner

        def forward(self, x):
            from ml.endmodel.model import split_groups

            return self.inner(split_groups(x))

    flat = Flat(model).eval()
    example = torch.zeros(1, 400, feature_dim)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    torch.onnx.export(
        flat,
        example,
        args.out,
        input_names=["features"],
        output_names=["in_play"],
        dynamic_axes={"features": {0: "batch", 1: "time"}, "in_play": {0: "batch", 1: "time"}},
        opset_version=17,
    )
    print(f"Exportiert: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
