"""Project-local dry vocal takes shared by previews and timeline renders."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np

import model_assets
import soulx_assets


def _source(path: str | None) -> tuple:
    if not path:
        return ()
    file = Path(path)
    try:
        stat = file.stat()
        return file.name, stat.st_size, stat.st_mtime_ns
    except OSError:
        return file.name, None


def key(project: dict, segment: dict, lyrics: str, steps: int, pitch_shift: int) -> str:
    """Index changes alone (e.g. inserting a row) don't alter the sung phrase."""
    midi = project.get("workflow_type") == "midi"
    guide = _source(project.get("midi_path" if midi else "vocals_path"))
    reference = segment.get("voice_reference_index")
    ref = None
    if not midi:
        if reference is not None and 0 <= reference < len(project["segments"]):
            ref = project["segments"][reference]
        else:
            ref = segment
    if midi:
        prompt = ["profile", None, _source(project.get("prompt_path")), project.get("prompt_text")]
    elif (ref and ref.get("original", "").strip() and guide and guide[-1] is not None
          and float(ref["end"]) - float(ref["start"]) >= 0.3):
        prompt = ["line", float(ref["start"]), float(ref["end"]), ref["original"].strip()]
    else:
        prompt = ["source", _source(project.get("source_prompt_path") or project.get("prompt_path")),
                  project.get("source_prompt_text") or project.get("prompt_text")]
    revision = model_assets.PLUS_REVISION
    if project.get("singing_engine") == "soulx":
        revision = ["soulx-v1", soulx_assets.REVISION, soulx_assets.SOURCE, soulx_assets.PREPROCESS]
    inputs = [
        "take-v1", revision, midi, guide, project.get("selected_track_index") if midi else None,
        float(segment["start"]), float(segment["end"]), lyrics.strip(), steps, pitch_shift, prompt,
    ]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _path(project: dict, signature: str) -> Path:
    return Path(project["session_dir"]) / "generations" / ".takes" / f"{signature}.npy"


def _link(source: Path, target: Path) -> None:
    """Never edit a linked take in place. Old renders keep their original audio."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        try:
            os.link(source, temporary)
        except OSError:
            shutil.copyfile(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def store(project: dict, signature: str, path: Path) -> None:
    _link(path, _path(project, signature))


def valid(path: Path, frames: int) -> bool:
    try:
        audio = np.load(path, mmap_mode="r", allow_pickle=False)
        return audio.shape == (frames, 2) and audio.dtype == np.float32
    except (OSError, ValueError, EOFError, AttributeError):
        return False


def reuse(project: dict, signature: str, target: Path, frames: int) -> bool:
    if not valid(_path(project, signature), frames):
        return False
    try:
        _link(_path(project, signature), target)
        return True
    except FileNotFoundError:
        return False


def active_takes(project: dict) -> list[dict[str, Any]]:
    """Older manifests lack timestamps. Only trust the still-current draft."""
    draft = project.get("vocal_draft") or {}
    if not draft.get("run_id"):
        return []
    if "takes" in draft:
        return draft["takes"]
    root = (Path(project["session_dir"]) / "generations").resolve()
    run = (root / draft["run_id"]).resolve()
    if run.parent != root:
        return []
    try:
        manifest = json.loads((run / "request.json").read_text(encoding="utf-8"))
        return [item for item in manifest["changed"] if 0 <= item["index"] < len(project["segments"])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def render_settings(project: dict) -> dict:
    draft = project.get("vocal_draft") or {}
    previous = project.get("last_generation") or {}
    settings = {**(project.get("render_settings") or {}), **previous, **draft}
    return {
        field: settings[field] for field in (
            "steps", "pitch_shift", "normalize_vocals", "target_lufs", "denoise_strength",
            "suggested_accompaniment_volume_percent", "accompaniment_volume_percent",
            "use_full_song_accompaniment",
        ) if field in settings
    }


def _legacy_takes(project: dict) -> dict[str, Path]:
    draft = project.get("vocal_draft") or {}
    if project.get("legacy_voice") or project.get("singer_profile"):
        return {}
    if not draft.get("generated_only") or "takes" in draft or not draft.get("steps"):
        return {}
    paths = {}
    for item in active_takes(project):
        i = item["index"]
        row = project["segments"][i]
        if not item.get("lyrics") or row.get("edited", "").strip() != item["lyrics"].strip():
            continue
        signature = key(project, row, item["lyrics"], draft["steps"], draft.get("pitch_shift", 0))
        path = Path(project["session_dir"]) / "generations" / draft["run_id"] / f"line_{i + 1:04d}.npy"
        paths[signature] = path
    return paths


def remember(project: dict) -> None:
    """Capture previous render settings and import pre-cache takes before edits."""
    project["render_settings"] = render_settings(project)
    for signature, path in _legacy_takes(project).items():
        if path.is_file() and not _path(project, signature).exists():
            store(project, signature, path)


def rewrite_frames(segment: dict, rate: int) -> int:
    return int(segment["end"] * rate) - int(segment["start"] * rate)


def reusable_indices(project: dict, steps: int, pitch_shift: int, rate: int) -> list[int]:
    legacy = _legacy_takes(project)
    result = []
    for index, row in enumerate(project["segments"]):
        if not row["edited"].strip():
            continue
        signature = key(project, row, row["edited"], steps, pitch_shift)
        path = _path(project, signature)
        if not path.is_file() and signature in legacy:
            path = legacy[signature]
        if valid(path, rewrite_frames(row, rate)):
            result.append(index)
    return result
