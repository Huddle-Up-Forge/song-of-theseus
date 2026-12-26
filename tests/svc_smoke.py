"""Opt-in real SVC smoke test using an untrained, synthetic checkpoint.

Run with the installed SVC venv Python after installing the runtime and assets.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import svc_engine

import numpy as np
import soundfile as sf
import torch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=("cpu", "cuda", "auto"), default="cpu")
    parser.add_argument("--encoder", choices=("256", "768"), default="768")
    parser.add_argument("--phrases", action="store_true")
    args = parser.parse_args()
    if not svc_engine.runtime_ready() or not svc_engine.assets_ready():
        raise SystemExit("Install SVC runtime and public assets first.")

    sys.path.insert(0, str(svc_engine.SOURCE))
    from models import SynthesizerTrn

    config = {
        "data": {"sampling_rate": 44100, "unit_interpolate_mode": "nearest"},
        "model": {
            "inter_channels": 16, "hidden_channels": 16, "filter_channels": 32,
            "n_heads": 2, "n_layers": 1, "kernel_size": 3, "p_dropout": 0.0,
            "resblock": "1", "resblock_kernel_sizes": [3], "resblock_dilation_sizes": [[1, 3, 5]],
            "upsample_rates": [8, 8, 2, 2, 2], "upsample_initial_channel": 32,
            "upsample_kernel_sizes": [16, 16, 4, 4, 4], "gin_channels": 16,
            "ssl_dim": int(args.encoder), "n_speakers": 1, "n_flow_layer": 1,
            "use_automatic_f0_prediction": False, "vocoder_name": "nsf-hifigan",
        },
    }
    metadata = svc_engine.validate_config(config)
    speaker = next(iter(metadata["speakers"]))
    torch.set_num_threads(2)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        model = SynthesizerTrn(1025, 20, **config["model"])
        torch.save({"model": model.state_dict(), "iteration": 0, "learning_rate": 0}, root / "model.pth")
        del model
        rate = 44100
        t = np.arange(round(4.6 * rate)) / rate
        audio = (0.1 * np.sin(2 * np.pi * 220 * t) + 0.04 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        sf.write(root / "input.wav", audio, rate, subtype="FLOAT")
        ranges = [(rate // 2, rate), (rate * 2, rate * 4)] if args.phrases else None
        completed = svc_engine.run_conversion(root / "input.wav", root / "output.wav", root, speaker, 0,
                                              args.device, 4, lambda *_: None, lambda: False, phrase_ranges=ranges)
        assert completed
        converted, output_rate = sf.read(root / "output.wav", dtype="float32")
        assert output_rate == rate and len(converted) == len(audio) and np.isfinite(converted).all()
        if ranges:
            assert not converted[:rate // 2].any() and not converted[rate:2 * rate].any() and not converted[4 * rate:].any()
            assert all(converted[a:b].any() for a, b in ranges)
        print(f"SVC {args.device}, vec{args.encoder}: {len(converted)} samples at {output_rate} Hz, 2 chunks OK")


if __name__ == "__main__":
    main()
