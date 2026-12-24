"""Export the trained TrackNet to ONNX.

Usage: python -m ml.tracknet.export_onnx [--state tracknet_temporal.pt] [--out ball_tracknet.onnx]
"""

import argparse
import os
import sys

DATA_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data")
)
STATE_DIR = os.path.join(DATA_DIR, "tracknet")
MODELS_DIR = os.path.join(DATA_DIR, "models")


def main():
    import torch
    from ml.tracknet.model import IN_FRAMES, TrackNet

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default="tracknet_temporal.pt")
    parser.add_argument("--out", default=os.path.join(MODELS_DIR, "tracknet", "ball_tracknet.onnx"))
    args = parser.parse_args()

    state_path = os.path.join(STATE_DIR, args.state)
    if not os.path.exists(state_path):
        raise SystemExit(f"Zustandsdatei fehlt: {state_path}")
    model = TrackNet()
    model.load_state_dict(torch.load(state_path, map_location="cpu", weights_only=True))
    model.eval()
    example = torch.zeros(1, IN_FRAMES * 3, 288, 512)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    torch.onnx.export(
        model,
        example,
        args.out,
        input_names=["features"],
        output_names=["heatmaps"],
        dynamic_axes={"features": {0: "batch"}, "heatmaps": {0: "batch"}},
        opset_version=17,
    )
    print(f"Exportiert: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
