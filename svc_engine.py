"""Install and run the optional, isolated So-VITS-SVC inference runtime."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import sysconfig
import time
import threading
import urllib.request
import uuid
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, Callable

import model_assets

ROOT = Path(__file__).resolve().parent
REVISION = "730930d337d171479eadf305f96cbed4bb393e77"
RUNTIME = Path(os.environ.get("YINGSTUDIO_SVC_RUNTIME", model_assets.MODEL_ROOT / "so-vits-svc-runtime")).resolve()
SOURCE = RUNTIME / "source"
VENV = RUNTIME / "venv"
ASSET_DIR = model_assets.MODEL_ROOT / "so-vits-svc"
VOICE_DIR = model_assets.DATA_ROOT / "voice-models"
ASSETS = {
    "vec-768-layer-12.onnx": (
        "https://huggingface.co/NaruseMioShirakana/MoeSS-SUBModel/resolve/3ff2e37e161ebcb3c4711e7ec870472342260842/vec-768-layer-12.onnx",
        "b3886e7dff1495cda514f94f4680a7b1261e05d6929f5c764cdb17934b413c2a",
    ),
    "vec-256-layer-9.onnx": (
        "https://huggingface.co/NaruseMioShirakana/MoeSS-SUBModel/resolve/3ff2e37e161ebcb3c4711e7ec870472342260842/vec-256-layer-9.onnx",
        "61d0d0598803f74d5a4bcba65ca367571889accc0e86196f0982e8e455d56393",
    ),
    "rmvpe.pt": (
        "https://huggingface.co/datasets/ylzz1997/rmvpe_pretrain_model/resolve/1d7161d803a487a0ee2e366f5e8e3a72bef52263/rmvpe.pt",
        "1d49bd662038808878c9d7420e0f583f506fe69086cc384f0da88f0b3a4e1115",
    ),
}
ENCODERS = {
    "vec768l12": "vec-768-layer-12.onnx",
    "vec768l12-onnx": "vec-768-layer-12.onnx",
    "vec256l9": "vec-256-layer-9.onnx",
    "vec256l9-onnx": "vec-256-layer-9.onnx",
}
_SETUP_LOCK = threading.Lock()
_SETUP_STATE: dict[str, Any] = {"status": "idle", "progress": 0.0, "message": "", "error": ""}


def python_path() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def runtime_ready() -> bool:
    return python_path().is_file() and (SOURCE / "models.py").is_file() and (RUNTIME / "revision.txt").is_file() and (RUNTIME / "revision.txt").read_text(encoding="utf-8").strip() == REVISION


def assets_ready() -> bool:
    return all(asset_ready(name) for name in ASSETS)


def asset_ready(name: str) -> bool:
    path = ASSET_DIR / name
    try:
        stat = path.stat()
        return path.is_file() and stat.st_size > 100_000_000 and _asset_sha256(str(path), stat.st_size, stat.st_mtime_ns) == ASSETS[name][1]
    except OSError:
        return False


@lru_cache(maxsize=12)
def _asset_sha256(path: str, _size: int, _modified: int) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def install_asset(name: str, stream: BinaryIO) -> None:
    if name not in ASSETS:
        raise ValueError("未知的公共权重。")
    with _SETUP_LOCK:
        if _SETUP_STATE["status"] == "installing":
            raise ValueError("转换组件正在安装，请等待安装结束后上传。")
        ASSET_DIR.mkdir(parents=True, exist_ok=True)
        temporary = ASSET_DIR / f".{name}.{uuid.uuid4().hex}.upload"
        checksum, size = hashlib.sha256(), 0
        try:
            with temporary.open("wb") as target:
                while chunk := stream.read(8 * 1024 * 1024):
                    size += len(chunk)
                    if size > 1024**3:
                        raise ValueError("单个公共权重不能超过 1 GB。")
                    checksum.update(chunk)
                    target.write(chunk)
            if checksum.hexdigest() != ASSETS[name][1]:
                raise ValueError("文件 SHA-256 与固定版本不一致，请下载对应权重。")
            temporary.replace(ASSET_DIR / name)
        finally:
            temporary.unlink(missing_ok=True)


def setup_state() -> dict[str, Any]:
    with _SETUP_LOCK:
        state = dict(_SETUP_STATE)
    return {**state, "runtime_ready": runtime_ready(), "assets_ready": assets_ready(), "model_dir": str(ASSET_DIR),
            "assets": [{"name": name, "ready": asset_ready(name), "url": url} for name, (url, _) in ASSETS.items()]}


def _setup_update(**values: Any) -> None:
    with _SETUP_LOCK:
        _SETUP_STATE.update(values)


def _download_assets(progress: Callable[[float, str], None]) -> None:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    for index, (name, (url, digest)) in enumerate(ASSETS.items()):
        target = ASSET_DIR / name
        if asset_ready(name):
            progress(0.35 + 0.6 * (index + 1) / len(ASSETS), f"{name} 已就绪")
            continue
        partial = target.with_suffix(target.suffix + ".partial")
        offset = partial.stat().st_size if partial.exists() else 0
        headers = {"User-Agent": "Song-of-Theseus/1.0"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
            if offset and response.status != 206:
                offset = 0
            total = offset + int(response.headers.get("Content-Length", 0) or 0)
            received = offset
            with partial.open("ab" if offset else "wb") as stream:
                while chunk := response.read(8 * 1024 * 1024):
                    stream.write(chunk)
                    received += len(chunk)
                    fraction = min(1.0, received / total) if total else 0.0
                    progress(0.35 + 0.6 * (index + fraction) / len(ASSETS), f"正在下载 {name}")
        checksum = hashlib.sha256()
        with partial.open("rb") as stream:
            while chunk := stream.read(8 * 1024 * 1024):
                checksum.update(chunk)
        if checksum.hexdigest() != digest:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"{name} 校验失败，请重新下载。")
        partial.replace(target)


def start_setup() -> dict[str, Any]:
    with _SETUP_LOCK:
        if _SETUP_STATE["status"] == "installing":
            return {**_SETUP_STATE, "runtime_ready": runtime_ready(), "assets_ready": assets_ready(), "model_dir": str(ASSET_DIR),
                    "assets": [{"name": name, "ready": asset_ready(name), "url": url} for name, (url, _) in ASSETS.items()]}
        if runtime_ready() and assets_ready():
            return {**_SETUP_STATE, "status": "ready", "progress": 1.0, "runtime_ready": True, "assets_ready": True, "model_dir": str(ASSET_DIR),
                    "assets": [{"name": name, "ready": True, "url": url} for name, (url, _) in ASSETS.items()]}
        _SETUP_STATE.update(status="installing", progress=0.01, message="正在准备运行环境", error="")

    def install() -> None:
        def report(fraction: float, label: str) -> None:
            _setup_update(progress=fraction, message=label)
        try:
            install_runtime(report)
            _download_assets(report)
            _setup_update(status="ready", progress=1.0, message="So-VITS-SVC 已就绪", error="")
        except Exception as exc:
            _setup_update(status="failed", message="安装失败", error=str(exc))

    threading.Thread(target=install, name="svc-setup", daemon=True).start()
    return setup_state()


def install_runtime(progress: Callable[[float, str], None] = lambda *_: None) -> None:
    """Reuse the host PyTorch installation while isolating SVC packages and CUDA memory."""
    if runtime_ready():
        return
    RUNTIME.mkdir(parents=True, exist_ok=True)
    staging = RUNTIME / f"source-{uuid.uuid4().hex}"
    archive = RUNTIME / f"source-{uuid.uuid4().hex}.zip"
    try:
        (RUNTIME / "revision.txt").unlink(missing_ok=True)
        progress(0.02, "正在下载 So-VITS-SVC 推理源码")
        request = urllib.request.Request(
            f"https://codeload.github.com/svc-develop-team/so-vits-svc/zip/{REVISION}",
            headers={"User-Agent": "Song-of-Theseus/1.0"},
        )
        with urllib.request.urlopen(request, timeout=90) as response, archive.open("wb") as target:
            shutil.copyfileobj(response, target)
        staging.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                target = (staging / member.filename).resolve()
                if not target.is_relative_to(staging.resolve()):
                    raise RuntimeError("So-VITS-SVC 源码压缩包路径无效。")
            bundle.extractall(staging)
        extracted = next(staging.iterdir())
        if not (extracted / "models.py").is_file() or not (extracted / "LICENSE").is_file():
            raise RuntimeError("So-VITS-SVC 源码不完整。")
        if SOURCE.exists():
            SOURCE.rename(RUNTIME / f"source-backup-{uuid.uuid4().hex}")
        extracted.replace(SOURCE)
        progress(0.05, "正在准备独立的 So-VITS-SVC 运行环境")
        if not python_path().is_file():
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True, stdout=subprocess.DEVNULL)
        # A venv created inside the app's venv does not inherit that venv's packages.
        # Add its site directory after the SVC venv's own packages.
        purelib = subprocess.check_output(
            [str(python_path()), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"], text=True
        ).strip()
        host_sites = [entry for entry in sys.path if entry and Path(entry).name.lower() == "site-packages"]
        host_sites.append(sysconfig.get_paths()["purelib"])
        Path(purelib, "song_of_theseus_base.pth").write_text(
            "\n".join(dict.fromkeys(host_sites)) + "\n", encoding="utf-8"
        )
        subprocess.run(
            [str(python_path()), "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "faiss-cpu==1.12.0"],
            check=True,
        )
        subprocess.run(
            [str(python_path()), "-c", "import torch, onnxruntime, faiss, librosa, scipy, soundfile; from inference.infer_tool import Svc"],
            cwd=str(SOURCE), check=True,
        )
        (RUNTIME / "revision.txt").write_text(REVISION + "\n", encoding="utf-8")
        progress(0.08, "So-VITS-SVC 运行环境已就绪")
    finally:
        archive.unlink(missing_ok=True)
        if staging.exists():
            shutil.rmtree(staging)


def _config_int(value: Any, field: str) -> int:
    if value is None:
        raise ValueError(f"歌手配置缺少 {field}。")
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise ValueError(f"歌手配置中的 {field} 必须为正整数。")
    return value


def inference_config(config: dict[str, Any]) -> dict[str, Any]:
    """Build the upstream constructor's config without depending on training files."""
    if not isinstance(config, dict) or not isinstance(config.get("model"), dict):
        raise ValueError("配置缺少 model 模型结构，请选择与权重配套的 So-VITS-SVC 4.1 JSON。")
    model = dict(config["model"])
    audio = config.get("data") or {}
    if not isinstance(audio, dict):
        raise ValueError("配置中的 data 应为音频参数对象。")

    encoder = model.get("speech_encoder")
    if encoder is None:
        dim = _config_int(model.get("ssl_dim"), "model.ssl_dim（或指定 model.speech_encoder）")
        encoder = {768: "vec768l12", 256: "vec256l9"}.get(dim)
    if not isinstance(encoder, str) or encoder not in ENCODERS:
        raise ValueError("目前支持 vec768l12 和 vec256l9 及对应 ONNX 编码器的 4.1 模型。")
    expected_dim = 768 if "768" in encoder else 256
    if _config_int(model.get("ssl_dim", expected_dim), "model.ssl_dim") != expected_dim:
        raise ValueError("配置中的 ssl_dim 与编码器不匹配。")
    if model.get("vocoder_name", "nsf-hifigan") not in ("nsf-hifigan", "nsf-snake-hifigan"):
        raise ValueError("当前仅支持 nsf-hifigan 和 nsf-snake-hifigan 声码器。")

    rate = _config_int(audio.get("sampling_rate", model.get("sampling_rate")), "采样率 data.sampling_rate 或 model.sampling_rate")
    if not 16000 <= rate <= 96000:
        raise ValueError("配置中的 sampling_rate 不受支持。")
    if "sampling_rate" in model and _config_int(model["sampling_rate"], "model.sampling_rate") != rate:
        raise ValueError("模型与音频配置中的采样率不一致。")
    rates = model.get("upsample_rates")
    if not isinstance(rates, list) or not rates or any(type(value) is not int or value < 1 for value in rates):
        raise ValueError("配置中的 model.upsample_rates 应为正整数列表。")
    stride = math.prod(rates)
    hop = _config_int(audio.get("hop_length", stride), "data.hop_length")
    if hop != stride or not 64 <= hop <= 2048:
        raise ValueError("hop_length 须在 64–2048 之间，并等于 model.upsample_rates 的乘积。")
    limit = _config_int(model.get("n_speakers"), "model.n_speakers")
    speakers = config.get("spk")
    if not speakers and limit == 1:
        speakers = {"默认歌手": 0}
    if not isinstance(speakers, dict) or not speakers:
        raise ValueError("多歌手模型需要配置 spk 歌手与编号的对应关系。")
    if any(not isinstance(name, str) or not name or type(idx) is not int or not 0 <= idx < limit for name, idx in speakers.items()):
        raise ValueError("配置中的歌手编号无效。")

    # The pinned Svc loader reads train.segment_size to construct SynthesizerTrn.
    # Only training uses it for random crops. infer() never reads it or enc_q.
    model.update(speech_encoder=encoder, ssl_dim=expected_dim, sampling_rate=rate, n_speakers=limit)
    return {
        "model": model, "spk": speakers,
        "data": {"sampling_rate": rate, "hop_length": hop,
                 "filter_length": _config_int(audio.get("filter_length", 2048), "data.filter_length"),
                 "unit_interpolate_mode": audio.get("unit_interpolate_mode", "left")},
        "train": {"segment_size": 20 * hop},
    }


def validate_config(data: dict[str, Any]) -> dict[str, Any]:
    config = inference_config(data)
    return {"encoder": config["model"]["speech_encoder"], "sample_rate": config["data"]["sampling_rate"],
            "speakers": config["spk"]}


def run_conversion(
    source: Path, output: Path, model_dir: Path, speaker: str, semitones: int,
    device: str, chunk_seconds: int, progress: Callable[[float, str], None],
    canceled: Callable[[], bool],
    *, phrase_ranges: list[tuple[int, int]] | None = None,
) -> bool:
    if not runtime_ready() or not assets_ready():
        raise RuntimeError("请先在设置中安装 So-VITS-SVC 运行环境和公共权重。")
    work = output.parent / f".svc-{uuid.uuid4().hex}"
    work.mkdir(parents=True)
    progress_file, log_file = work / "progress.json", work / "runtime.log"
    request_file = work / "request.json"
    request_file.write_text(json.dumps({
        "source": str(source.resolve()), "output": str(output.resolve()),
        "model": str((model_dir / "model.pth").resolve()), "config": str((model_dir / "config.json").resolve()),
        "assets": str(ASSET_DIR), "speaker": speaker, "semitones": semitones,
        "device": device, "chunk_seconds": chunk_seconds, "phrase_ranges": phrase_ranges,
        "progress": str(progress_file.resolve()), "source_root": str(SOURCE),
    }, ensure_ascii=False), encoding="utf-8")
    process = None
    try:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["MPLBACKEND"] = "Agg"
        for attempt in range(2):
            run_env = env.copy()
            if device == "cpu":
                run_env["CUDA_VISIBLE_DEVICES"] = ""
            progress_file.unlink(missing_ok=True)
            with log_file.open("wb") as log:
                process = subprocess.Popen(
                    [str(python_path()), str(ROOT / "svc_runner.py"), str(request_file)],
                    cwd=str(SOURCE), env=run_env, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                while process.poll() is None:
                    if canceled():
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        output.unlink(missing_ok=True)
                        return False
                    try:
                        state = json.loads(progress_file.read_text(encoding="utf-8"))
                        progress(float(state["fraction"]), str(state["label"]))
                    except (OSError, ValueError, KeyError):
                        pass
                    time.sleep(0.5)
            if process.returncode == 0 and output.is_file():
                return True
            output.unlink(missing_ok=True)
            tail = log_file.read_text(encoding="utf-8", errors="replace")[-3500:]
            if attempt == 0 and device == "auto" and ("out of memory" in tail.lower() or "OutOfMemoryError" in tail):
                # The failed process has exited, so its CUDA allocation is released.
                device = "cpu"
                request = json.loads(request_file.read_text(encoding="utf-8"))
                request["device"] = "cpu"
                request_file.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
                progress(0.04, "GPU 显存不足，已释放显存，正在使用 CPU 重试")
                continue
            raise RuntimeError(f"So-VITS-SVC 转换失败（{process.returncode}）\n{tail}")
        return False
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["install-runtime"]:
        install_runtime(lambda _, label: print(label, flush=True))
    else:
        raise SystemExit("Usage: python svc_engine.py install-runtime")
