"""Run one So-VITS-SVC conversion in a short-lived process."""

from __future__ import annotations

import io
import json
import math
import os
import sys
import traceback
from pathlib import Path

import numpy as np
import onnxruntime as ort
import soundfile as sf
import torch
import torchaudio
from scipy.signal import resample_poly

from svc_engine import inference_config


def resample(audio: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate:
        return audio.astype(np.float32, copy=False)
    divisor = math.gcd(source_rate, target_rate)
    return resample_poly(audio, target_rate // divisor, source_rate // divisor, axis=0).astype(np.float32)


def convert_timeline(audio, source_rate, target_rate, ranges, chunk_seconds, convert, progress):
    """Convert isolated phrases and leave silent gaps untouched, even after resampling."""
    output = np.zeros(len(audio), dtype=np.float32)
    # Only exceptionally long phrases need sliding windows to bound peak VRAM.
    chunk_size = target_rate * (12 if ranges else chunk_seconds)
    overlap = max(1, round(target_rate * 0.35))
    stride = chunk_size - overlap
    intervals = ranges or [(0, len(audio))]
    previous_end = 0
    for index, (start, end) in enumerate(intervals):
        end = min(end, len(audio))
        if start < 0 or end <= start or end <= previous_end:
            raise ValueError("人声分句时间无效，请重新拼接后再转换。")
        mono = resample(audio[start:end].mean(axis=1), source_rate, target_rate)
        result = np.zeros_like(mono)
        starts = range(0, max(1, len(mono) - overlap), stride)
        for part_index, offset in enumerate(starts):
            part = mono[offset:offset + chunk_size]
            label = f"正在逐句转换 {index + 1}/{len(intervals)} 句" if ranges else f"正在转换人声 {part_index + 1}/{len(starts)} 段"
            progress(0.12 + 0.83 * (index + part_index / len(starts)) / len(intervals), label)
            if len(part) < target_rate // 8 or float(np.max(np.abs(part), initial=0)) < 1e-5:
                converted = np.zeros_like(part)
            else:
                converted = convert(part)
            shared = min(overlap, len(part)) if offset else 0
            if shared:
                fade = np.linspace(0, 1, shared, dtype=np.float32)
                result[offset:offset + shared] *= 1 - fade
                result[offset:offset + shared] += converted[:shared] * fade
            result[offset + shared:offset + len(part)] = converted[shared:]
        result = resample(result, target_rate, source_rate)[:end - start]
        if len(result) < end - start:
            result = np.pad(result, (0, end - start - len(result)))
        # The source stem already contains any slight overlaps between adjacent takes.
        shared = max(0, previous_end - start)
        if shared:
            fade = np.linspace(0, 1, shared, dtype=np.float32)
            output[start:previous_end] *= 1 - fade
            result[:shared] *= fade
        output[start:end] += result
        previous_end = end
    return output


def main(request: dict) -> None:
    source_root = Path(request["source_root"])
    sys.path.insert(0, str(source_root))
    os.chdir(source_root)
    import utils
    from inference.infer_tool import Svc
    from modules.F0Predictor import RMVPEF0Predictor as rmvpe_module

    # The upstream encoders expect either fairseq or ONNX. Use ONNX on CPU so
    # the encoder does not compete with the singing and F0 networks for VRAM.
    assets = Path(request["assets"])
    config = inference_config(json.loads(Path(request["config"]).read_text(encoding="utf-8-sig")))
    runtime_config = Path(request["progress"]).parent / "runtime-config.json"
    runtime_config.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    encoder_name = config["model"]["speech_encoder"]
    encoder_file = "vec-768-layer-12.onnx" if "768" in encoder_name else "vec-256-layer-9.onnx"

    def load_checkpoint(path, model, optimizer=None, **_kwargs):
        # Upstream can silently leave mismatched layers randomly initialized.
        # Accept compressed releases without the training-only posterior encoder.
        checkpoint = torch.load(path, map_location="cpu", weights_only=True)
        if not isinstance(checkpoint, dict) or not isinstance(checkpoint.get("model"), dict):
            raise RuntimeError("权重不是 So-VITS-SVC 4.1 的生成器检查点。")
        state = checkpoint["model"]
        if state and all(key.startswith("module.") for key in state):
            state = {key[7:]: value for key, value in state.items()}
        expected = model.state_dict()
        invalid = [key for key, value in expected.items()
                   if not key.startswith("enc_q.") and
                   (key not in state or not isinstance(state[key], torch.Tensor) or state[key].shape != value.shape)]
        if invalid:
            raise RuntimeError(f"权重与 config.json 不匹配，缺失或尺寸错误的层：{', '.join(invalid[:5])}")
        model.load_state_dict({key: value for key, value in state.items() if not key.startswith("enc_q.")}, strict=False)
        return model, optimizer, checkpoint.get("learning_rate"), checkpoint.get("iteration")

    utils.load_checkpoint = load_checkpoint

    class OnnxEncoder:
        def __init__(self) -> None:
            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            self.session = ort.InferenceSession(str(assets / encoder_file), sess_options=options, providers=["CPUExecutionProvider"])

        def encoder(self, wav: torch.Tensor) -> torch.Tensor:
            data = wav.detach().float().cpu().numpy().reshape(1, 1, -1)
            result = self.session.run(None, {self.session.get_inputs()[0].name: data})[0]
            return torch.from_numpy(result).transpose(1, 2).to(wav.device)

    utils.get_speech_encoder = lambda *_args, **_kwargs: OnnxEncoder()
    original_rmvpe = rmvpe_module.RMVPE
    rmvpe_module.RMVPE = lambda model_path, **kwargs: original_rmvpe(str(assets / "rmvpe.pt"), **kwargs)

    def load_audio(path, *args, **kwargs):
        data, rate = sf.read(path, dtype="float32", always_2d=True)
        return torch.from_numpy(data.T.copy()), rate

    torchaudio.load = load_audio
    if not hasattr(torchaudio, "set_audio_backend"):
        torchaudio.set_audio_backend = lambda *_args, **_kwargs: None

    progress_path = Path(request["progress"])

    def progress(fraction: float, label: str) -> None:
        temporary = progress_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"fraction": fraction, "label": label}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(progress_path)

    progress(0.03, "正在加载 So-VITS-SVC 歌手与音高模型")
    requested = request["device"]
    cuda_available = requested != "cpu" and torch.cuda.is_available()
    free_bytes = torch.cuda.mem_get_info()[0] if cuda_available else 0
    if requested == "cuda" and (not cuda_available or free_bytes < 2 * 1024**3):
        raise RuntimeError("CUDA 不可用或剩余显存不足 2 GiB。请释放显存、选择 CPU 或使用自动模式。")
    device = "cuda" if requested != "cpu" and cuda_available and free_bytes >= 2 * 1024**3 else "cpu"
    progress(0.04, f"正在使用 {device.upper()} 加载转换模型")
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    singer = Svc(request["model"], str(runtime_config), device=device, cluster_model_path="")
    target_rate = int(singer.target_sample)
    audio, source_rate = sf.read(request["source"], dtype="float32", always_2d=True)

    def convert(part):
        pad = round(target_rate * 0.5)
        buffer = io.BytesIO()
        sf.write(buffer, np.pad(part, (pad, pad)), target_rate, format="WAV", subtype="FLOAT")
        buffer.seek(0)
        with torch.inference_mode():
            result, _, _ = singer.infer(
                request["speaker"], int(request["semitones"]), buffer,
                auto_predict_f0=False, f0_predictor="rmvpe", noice_scale=0.4,
            )
        converted = result.detach().float().cpu().numpy().reshape(-1)[pad:pad + len(part)]
        return np.pad(converted, (0, max(0, len(part) - len(converted))))

    output = convert_timeline(audio, source_rate, target_rate, request.get("phrase_ranges"),
                              int(request["chunk_seconds"]), convert, progress)
    if audio.shape[1] > 1:
        output = np.repeat(output[:, None], audio.shape[1], axis=1)
    if not np.isfinite(output).all():
        raise RuntimeError("转换结果包含无效采样。")
    sf.write(request["output"], np.clip(output, -1, 1), source_rate, subtype="PCM_16")
    progress(1.0, "人声转换完成")


if __name__ == "__main__":
    try:
        main(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
