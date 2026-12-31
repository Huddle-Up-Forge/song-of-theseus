"""One persistent SoulX process, used exclusively by the GPU scheduler."""
from __future__ import annotations

import atexit
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

import model_assets
import soulx_assets

_worker: subprocess.Popen | None = None
_verified = None


def running():
    return _worker is not None and _worker.poll() is None


@atexit.register
def release():
    global _worker
    process, _worker = _worker, None
    if process is None:
        return
    try:
        process.stdin.close()
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait()
    finally:
        process.stdout.close()


def _start():
    global _worker, _verified
    release()
    root = model_assets.SOULX_DIR
    if not model_assets.soulx_model_ready():
        raise RuntimeError("请先在设置中安装 SoulX-Singer 和 RMVPE。")
    files = [root / key for key in soulx_assets.WEIGHTS] + [root / "code" / key for key in soulx_assets.SOURCE_FILES]
    stamp = [(path, path.stat().st_size, path.stat().st_mtime_ns) for path in files]
    if _verified != stamp:
        soulx_assets.verify(root)
        _verified = stamp
    log = model_assets.DATA_ROOT / "soulx-inference.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as stream:
        _worker = subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).with_name("soulx_runner.py")), str(root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stream,
            encoding="utf-8", text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"},
        )


def render(*, reference, reference_text, lyrics, steps, seed, length, rate, guide=None,
           pitch_shift=0, notes=None):
    if not running():
        _start()
    with tempfile.TemporaryDirectory(prefix="soulx-") as folder:
        output = Path(folder) / "take.npy"
        request = dict(reference=str(reference), reference_text=reference_text, lyrics=lyrics,
                       steps=steps, seed=seed, length=length, rate=rate, guide=str(guide),
                       pitch_shift=pitch_shift, notes=notes, output=str(output))
        try:
            _worker.stdin.write(json.dumps(request) + "\n")
            _worker.stdin.flush()
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    line = pool.submit(_worker.stdout.readline).result(timeout=600)
                except TimeoutError:
                    _worker.kill()
                    raise RuntimeError("SoulX 推理超时，已释放进程。")
            if not line:
                raise RuntimeError("推理进程退出，请查看数据目录下的 soulx-inference.log。")
            response = json.loads(line)
            if not response.get("ok"):
                raise RuntimeError(response.get("error", "未返回歌声。"))
            audio = np.load(output, allow_pickle=False)
            if audio.shape != (length,) or not np.isfinite(audio).all():
                raise ValueError("输出采样或时长无效。")
            return np.repeat(audio[:, None], 2, axis=1)
        except Exception as exc:
            release()
            raise RuntimeError(f"SoulX-Singer：{exc}") from exc
