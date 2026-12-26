"""Manage user supplied So-VITS-SVC 4.1 voice checkpoints."""

from __future__ import annotations

import json
import os
import shutil
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterator

import svc_engine


def model_dir(identifier: str) -> Path:
    if len(identifier) != 32 or any(c not in "0123456789abcdef" for c in identifier):
        raise ValueError("歌手模型编号无效。")
    return svc_engine.VOICE_DIR / identifier


def load_model(identifier: str) -> dict[str, Any]:
    folder = model_dir(identifier)
    try:
        data = json.loads((folder / "voice.json").read_text(encoding="utf-8"))
        if not (folder / "model.pth").is_file() or not (folder / "config.json").is_file():
            raise ValueError("歌手模型文件不完整。")
        return data
    except FileNotFoundError as exc:
        raise ValueError("找不到这个转换歌手。") from exc


def list_models() -> list[dict[str, Any]]:
    if not svc_engine.VOICE_DIR.is_dir():
        return []
    models = []
    for path in svc_engine.VOICE_DIR.iterdir():
        try:
            models.append(load_model(path.name))
        except (ValueError, OSError, json.JSONDecodeError):
            continue
    return sorted(models, key=lambda item: item["name"].casefold())


def _check_sizes(weight_size: int, config_size: int) -> None:
    if not 1_000_000 <= weight_size <= 2 * 1024**3:
        raise ValueError("歌手权重大小应在 1 MB 到 2 GiB 之间。")
    if not 0 < config_size <= 2 * 1024**2:
        raise ValueError("歌手配置文件不能为空或超过 2 MiB。")


@contextmanager
def _model_files(upload: BinaryIO, config: BinaryIO | None) -> Iterator[tuple[BinaryIO, BinaryIO]]:
    if config is not None:
        _check_sizes(upload.seek(0, os.SEEK_END), config.seek(0, os.SEEK_END))
        upload.seek(0)
        config.seek(0)
        yield upload, config
        return
    with zipfile.ZipFile(upload) as archive:
        candidates: dict[str, list[zipfile.ZipInfo]] = {".pth": [], ".json": []}
        for item in archive.infolist():
            relative = PurePosixPath(item.filename)
            if relative.is_absolute() or ".." in relative.parts or "\\" in item.filename:
                raise ValueError("ZIP 包含无效路径。")
            if item.is_dir():
                continue
            if (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("ZIP 不能包含符号链接。")
            suffix = relative.suffix.lower()
            if suffix in candidates:
                candidates[suffix].append(item)
        configs = [item for item in candidates[".json"] if PurePosixPath(item.filename).name.lower() == "config.json"]
        configs = configs or candidates[".json"]
        if len(candidates[".pth"]) != 1 or len(configs) != 1:
            raise ValueError("ZIP 需包含一个 .pth 权重和对应的 JSON 配置，也可以直接分别上传两个文件。")
        weight, settings = candidates[".pth"][0], configs[0]
        _check_sizes(weight.file_size, settings.file_size)
        with archive.open(weight) as weights, archive.open(settings) as parameters:
            yield weights, parameters


def install_model(name: str, upload: BinaryIO, config: BinaryIO | None = None) -> dict[str, Any]:
    name = name.strip()
    if not 1 <= len(name) <= 50:
        raise ValueError("歌手名称请填写 1–50 个字符。")
    identifier = uuid.uuid4().hex
    folder = model_dir(identifier)
    folder.mkdir(parents=True)
    try:
        with _model_files(upload, config) as (weights, parameters):
            try:
                config_data = json.loads(parameters.read().decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("无法读取歌手配置，请选择 UTF-8 编码的 JSON 文件。") from exc
            metadata = svc_engine.validate_config(config_data)
            (folder / "config.json").write_text(json.dumps(config_data, ensure_ascii=False), encoding="utf-8")
            with (folder / "model.pth").open("wb") as dst:
                shutil.copyfileobj(weights, dst, length=8 * 1024 * 1024)
        result = {"id": identifier, "name": name, **metadata, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        (folder / "voice.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def delete_model(identifier: str) -> None:
    folder = model_dir(identifier)
    if not folder.is_dir():
        raise ValueError("找不到这个转换歌手。")
    shutil.rmtree(folder)
