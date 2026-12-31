"""Pinned upstream inference files, isolated from the Plus Python packages."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

REVISION = "ecbb8cd605dcd557e15637b3327230cd933dcad8"
PREPROCESS = "83dc50289d22a81b1e9998f5b9e111aef7c1fdcd"
SOURCE = "81aeb3ae772c70093c3de74dc23c92d983801ae4"
SOURCE_FILES = json.loads(
    (Path(__file__).parent / "model-configs/soulx-singer/sources.json").read_text(encoding="utf8")
)
WEIGHTS = {
    "model.pt": (2818092278, "447eaf41f91a6b6659d55e9ec3c9b809221724fb8592aebaec35a23751a5b500",
                 f"https://huggingface.co/Soul-AILab/SoulX-Singer/resolve/{REVISION}/model.pt"),
    "rmvpe.pt": (181184272, "6d62215f4306e3ca278246188607209f09af3dc77ed4232efdd069798c4ec193",
                 f"https://huggingface.co/Soul-AILab/SoulX-Singer-Preprocess/resolve/{PREPROCESS}/rmvpe/rmvpe.pt"),
}
PACKAGES = (
    "transformers==4.41.2", "tokenizers==0.19.1", "huggingface-hub==0.35.3",
    "accelerate==1.10.1", "cmudict==1.1.2", "importlib-resources==7.1.0",
    "importlib-metadata==10.2.0", "zipp==4.1.2",
)


def matches(path: Path, digest: str) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def packages_ready(root: Path) -> bool:
    return all((root / "deps" / (p.replace("-", "_").replace("==", "-") + ".dist-info") / "METADATA").is_file()
               for p in PACKAGES)


def ready(root: Path) -> bool:
    return all((root / name).is_file() and (root / name).stat().st_size == spec[0]
               for name, spec in WEIGHTS.items()) and packages_ready(root) and all(
        (root / "code" / name).is_file() for name in SOURCE_FILES
    )


def verify(root: Path) -> None:
    for name, sha in SOURCE_FILES.items():
        if not matches(root / "code" / name, sha):
            raise ValueError(f"SoulX 运行文件校验失败，请重新安装 {name}")
    for name, (_, sha, _) in WEIGHTS.items():
        if not matches(root / name, sha):
            raise ValueError(f"SoulX 权重校验失败，请重新安装 {name}")


def install(root: Path, download, update) -> None:
    def fetch(path, url, sha, start, span):
        if matches(path, sha):
            return
        dest = path.with_name(path.name + ".install")
        download("soulx", url, dest, label=path.name, progress_start=start, progress_span=span)
        if not matches(dest, sha):
            dest.unlink(missing_ok=True)
            raise ValueError(f"SoulX 文件校验失败：{path.name}")
        os.replace(dest, path)

    for i, (name, sha) in enumerate(SOURCE_FILES.items()):
        remote = "preprocess/tools/f0_extraction.py" if name == "f0_extraction.py" else name
        fetch(root / "code" / name, f"https://raw.githubusercontent.com/Soul-AILab/SoulX-Singer/{SOURCE}/{remote}",
              sha, 0.04 * i / len(SOURCE_FILES), 0.04 / len(SOURCE_FILES))
    if not packages_ready(root):
        update("soulx", message="正在安装 SoulX 独立推理依赖", progress=0.05)
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
             "--no-deps", "--upgrade", "--target", str(root / "deps"), *PACKAGES],
            capture_output=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            raise RuntimeError("SoulX 依赖安装失败：" + result.stderr.decode(errors="replace")[-500:])
    for name, (_, sha, url) in WEIGHTS.items():
        start, span = (0.08, 0.85) if name == "model.pt" else (0.93, 0.07)
        fetch(root / name, url + "?download=true", sha, start, span)
    if not ready(root):
        raise ValueError("SoulX 运行环境不完整，请重新下载。")
