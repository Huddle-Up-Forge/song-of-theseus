"""FastAPI service and persistent, single-GPU task scheduler for Song of Theseus."""

from __future__ import annotations

import asyncio
import copy
import json
import mimetypes
import importlib.util
import os
import shutil
import sqlite3
import threading
import time
import traceback
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
from typing import Any, Literal

import model_assets

import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import workflow
import svc_engine
import take_cache
import voice_models


ROOT = Path(__file__).resolve().parent
OUTPUT_ROOT = workflow.OUTPUT_ROOT
DATABASE_PATH = model_assets.DATA_ROOT / "yingstudio.sqlite3"
FRONTEND_DIST = ROOT / "frontend" / "dist"
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
MAX_MODEL_UPLOAD_BYTES = 12 * 1024 * 1024 * 1024
SUPPORTED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg"}
SUPPORTED_MIDI_EXTENSIONS = {".mid", ".midi"}
TERMINAL_STATES = {"succeeded", "failed", "canceled"}
GPU_IDLE_RELEASE_SECONDS = 30
_LYRICS_DRAFT_SAVE_LOCK = threading.Lock()
_FINAL_MIX_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _ClosingConnection(sqlite3.Connection):
    """Commit or roll back a context-managed connection, then close its file handle."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE_PATH, timeout=30, factory=_ClosingConnection)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _init_db() -> None:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                session_dir TEXT NOT NULL,
                status TEXT NOT NULL,
                duration REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                parent_id TEXT,
                kind TEXT NOT NULL,
                queueable INTEGER NOT NULL DEFAULT 1,
                priority INTEGER NOT NULL DEFAULT 10,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                progress REAL NOT NULL DEFAULT 0,
                label TEXT NOT NULL DEFAULT '',
                error TEXT,
                result_json TEXT,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id)
            );
            CREATE INDEX IF NOT EXISTS jobs_queue_idx
                ON jobs(queueable, status, priority, created_at);
            CREATE INDEX IF NOT EXISTS jobs_project_idx
                ON jobs(project_id, created_at DESC);
            """
        )


def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload_json"] or "{}")
    job = {
        "id": row["id"],
        "project_id": row["project_id"],
        "parent_id": row["parent_id"],
        "kind": row["kind"],
        "status": row["status"],
        "progress": float(row["progress"]),
        "label": row["label"],
        "error": row["error"],
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "cancel_requested": bool(row["cancel_requested"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if row["kind"] in {"preview", "midi_preview"}:
        job["line_index"] = payload.get("index")
    return job


def _get_job(job_id: str) -> dict[str, Any] | None:
    with _connect() as connection:
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        job = _job_dict(row)
        if job["kind"] == "generate_song":
            counts = connection.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS done "
                "FROM jobs WHERE parent_id=? AND kind='generate_line'",
                (job_id,),
            ).fetchone()
            job["line_count"] = int(counts["total"] or 0)
            job["lines_done"] = int(counts["done"] or 0)
        return job


def _project_row(project_id: str) -> sqlite3.Row | None:
    with _connect() as connection:
        return connection.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()


def _project_dir(project_id: str) -> Path:
    row = _project_row(project_id)
    if not row:
        raise HTTPException(status_code=404, detail="找不到这个项目。")
    directory = Path(row["session_dir"]).resolve()
    root = OUTPUT_ROOT.resolve()
    if not directory.is_relative_to(root):
        raise HTTPException(status_code=400, detail="项目路径无效。")
    return directory


def _use_source_voice(project: dict[str, Any]) -> None:
    """Migrate old Plus selections in memory. Preserve past exports until a new render."""
    if not project.pop("singer_profile", None):
        return
    project["legacy_voice"] = bool(project.get("vocal_draft") or project.get("last_generation"))
    project["latest_previews"] = {}
    project["midi_line_previews"] = {}
    for field in ("prompt_path", "prompt_text"):
        project[field] = project.get(f"source_{field}") if project.get("workflow_type") != "midi" else None


def _set_midi_reference(project: dict[str, Any]) -> None:
    path, text = workflow.midi_reference(Path(project["session_dir"]))
    project.update(prompt_path=str(path), prompt_text=text, source_prompt_path=str(path), source_prompt_text=text)


def _load_project(project_id: str) -> dict[str, Any]:
    directory = _project_dir(project_id)
    metadata_path = directory / "project.json"
    if not metadata_path.is_file():
        raise HTTPException(status_code=409, detail="项目仍在初始化或初始化失败。")
    try:
        project = json.loads(metadata_path.read_text(encoding="utf-8"))
        _use_source_voice(project)
        return project
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="项目元数据损坏。") from exc


def _save_project(project: dict[str, Any]) -> None:
    workflow._write_project(project)


def _conversion_source(project: dict[str, Any]) -> tuple[Path, str] | None:
    if project.get("legacy_voice"):
        return None
    root = Path(project["session_dir"]).resolve()
    if project.get("workflow_type") == "voice":
        source = project.get("voice_source") or {}
        path, version = source.get("path"), source.get("version")
    elif project.get("workflow_type") == "midi":
        source = project.get("midi_vocal_source")
        if not source and project.get("last_generation"):
            # Older MIDI outputs contain vocals only.
            old = project["last_generation"]
            source = {"path": old.get("path"), "version": old.get("path")}
        if not source:
            return None
        path, version = source.get("path"), source.get("version")
    else:
        draft = project.get("vocal_draft") or {}
        if draft and not draft.get("generated_only"):
            return None
        # A lyric project must use its rendered stem even when every line
        # matches the original. Only lyric-free projects can convert directly.
        if not draft and project.get("segments"):
            return None
        path = draft.get("path") if draft else project.get("vocals_path")
        version = path
    if not path or not version:
        return None
    resolved = Path(path).resolve()
    return (resolved, str(version)) if resolved.is_relative_to(root) and resolved.is_file() else None


def _conversion_ranges(project: dict) -> list[tuple[int, int]]:
    """Use the original render's sample positions, never a subsequently edited LRC."""
    if project.get("workflow_type") == "voice":
        return []
    if project.get("workflow_type") == "midi":
        source = project.get("midi_vocal_source") or {}
        if "ranges" in source:
            return source["ranges"]
        lines = project.get("midi_lyrics") or project.get("segments") or []
        return _midi_ranges(lines, bool(project.get("midi_lyrics")))
    takes = take_cache.active_takes(project)
    ranges = []
    for item in takes:
        row = item if "start" in item and "end" in item else project["segments"][item["index"]]
        ranges.append((int(row["start"] * workflow.DEMUCS_SAMPLE_RATE), int(row["end"] * workflow.DEMUCS_SAMPLE_RATE)))
    return sorted(ranges)


def _midi_ranges(rows: list[dict], lyric_mode: bool) -> list[tuple[int, int]]:
    rate = workflow.MIDI_SAMPLE_RATE
    ranges = []
    cursor = 0
    for row in rows:
        if lyric_mode:
            start, end = round(row["start"] * rate), round(row["end"] * rate)
        else:
            start, end = cursor, cursor + max(1, round((row["end"] - row["start"]) * rate))
            cursor = end
        if row.get("has_notes", True):
            ranges.append((start, end))
    return ranges


def _public_conversion(project: dict[str, Any]) -> dict[str, Any] | None:
    conversion, source = project.get("voice_conversion"), _conversion_source(project)
    if not conversion or not source or conversion.get("source_version") != source[1]:
        return None
    path = Path(conversion["path"]).resolve()
    if not path.is_relative_to(Path(project["session_dir"]).resolve()) or not path.is_file():
        return None
    return {key: conversion.get(key) for key in ("id", "voice_model_id", "voice_name", "speaker", "semitones", "device", "chunk_seconds", "chunk_mode", "created_at")}


def _converted_path(project: dict[str, Any]) -> Path:
    if not _public_conversion(project):
        raise HTTPException(status_code=409, detail="请先转换当前版本的人声。")
    return Path(project["voice_conversion"]["path"]).resolve()


def _insert_job(
    connection: sqlite3.Connection,
    project_id: str,
    kind: str,
    payload: dict[str, Any],
    *,
    parent_id: str | None = None,
    queueable: bool = True,
    priority: int = 10,
    label: str,
    job_id: str | None = None,
) -> str:
    identifier = job_id or uuid.uuid4().hex
    now = _now()
    connection.execute(
        "INSERT INTO jobs(id,project_id,parent_id,kind,queueable,priority,payload_json,status,progress,label,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            identifier, project_id, parent_id, kind, int(queueable), priority,
            json.dumps(payload, ensure_ascii=False), "queued", 0.0, label, now, now,
        ),
    )
    return identifier


def _create_job(project_id: str, kind: str, payload: dict[str, Any], **options: Any) -> str:
    with _connect() as connection:
        identifier = _insert_job(connection, project_id, kind, payload, **options)
    _SCHEDULER.wake()
    return identifier


def _update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress: float | None = None,
    label: str | None = None,
    error: str | None = None,
    result: dict[str, Any] | None = None,
    cancel_requested: bool | None = None,
) -> None:
    changes: list[str] = ["updated_at=?"]
    values: list[Any] = [_now()]
    for column, value in (
        ("status", status),
        ("progress", progress),
        ("label", label),
        ("error", error),
        ("result_json", json.dumps(result, ensure_ascii=False) if result is not None else None),
        ("cancel_requested", int(cancel_requested) if cancel_requested is not None else None),
    ):
        if value is not None:
            changes.append(f"{column}=?")
            values.append(value)
    values.append(job_id)
    with _connect() as connection:
        connection.execute(f"UPDATE jobs SET {','.join(changes)} WHERE id=?", values)


def _update_project_status(project_id: str, status: str) -> None:
    with _connect() as connection:
        connection.execute("UPDATE projects SET status=? WHERE id=?", (status, project_id))


class TaskScheduler:
    """Persistent FIFO-with-priority queue; only one job can touch the GPU."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self.release_requested = threading.Event()
        self._thread: threading.Thread | None = None
        self._stopping = False

    def start(self) -> None:
        self._recover_interrupted_work()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="yingstudio-gpu-queue", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=15)

    def wake(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def _recover_interrupted_work(self) -> None:
        with _connect() as connection:
            running = connection.execute(
                "SELECT id FROM jobs WHERE queueable=1 AND status='running'"
            ).fetchall()
            for row in running:
                connection.execute(
                    "UPDATE jobs SET status='queued', label='服务重启后自动续跑', updated_at=? WHERE id=?",
                    (_now(), row["id"]),
                )
            # A parent generation job is allowed to remain running while its
            # line-level work items are interleaved with previews.

    def _claim(self) -> dict[str, Any] | None:
        with _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM jobs WHERE queueable=1 AND status='queued' "
                "ORDER BY priority ASC, created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
            if not row:
                connection.commit()
                return None
            connection.execute(
                "UPDATE jobs SET status='running',label=?,updated_at=? WHERE id=?",
                ("工作线程已领取任务", _now(), row["id"]),
            )
            connection.commit()
            task = dict(row)
            task["status"] = "running"
            task["payload"] = json.loads(task.pop("payload_json"))
            return task

    def _run(self) -> None:
        print("Song of Theseus scheduler started (one GPU worker).", flush=True)
        last_activity: float | None = None
        try:
            while not self._stopping:
                if self.release_requested.is_set():
                    self.release_requested.clear()
                    workflow.release_inference_gpu()
                    last_activity = None
                task = self._claim()
                if task is None:
                    if last_activity is not None and time.monotonic() - last_activity >= GPU_IDLE_RELEASE_SECONDS:
                        workflow.release_inference_gpu()
                        last_activity = None
                    with self._condition:
                        self._condition.wait(timeout=1.0)
                    continue
                try:
                    self._dispatch(task)
                except Exception as exc:
                    traceback.print_exc()
                    message = str(exc).strip() or type(exc).__name__
                    _update_job(task["id"], status="failed", progress=1.0, label="任务失败", error=message)
                    parent_id = task.get("parent_id")
                    if parent_id:
                        self._fail_song(parent_id, message)
                    elif task["kind"] == "prepare":
                        _update_project_status(task["project_id"], "failed")
                finally:
                    last_activity = time.monotonic()
        finally:
            workflow.release_inference_gpu()

    def _dispatch(self, task: dict[str, Any]) -> None:
        handlers = {
            "prepare": self._prepare,
            "midi_generate_song": self._generate_midi_song,
            "midi_preview": self._preview_midi_line,
            "preview": self._preview,
            "aligned_preview": self._preview_aligned,
            "generate_line": self._generate_line,
            "finalize": self._finalize,
            "postprocess_vocals": self._postprocess_vocals,
            "voice_conversion": self._voice_conversion,
        }
        handler = handlers.get(task["kind"])
        if not handler:
            raise RuntimeError(f"Unknown queued task type: {task['kind']}")
        handler(task)

    def _voice_conversion(self, task: dict[str, Any]) -> None:
        project_id, payload = task["project_id"], task["payload"]
        project = _load_project(project_id)
        source = _conversion_source(project)
        if not source or source[1] != payload["source_version"]:
            raise RuntimeError("人声来源已更新，请重新提交转换。")
        model = voice_models.load_model(payload["voice_model_id"])
        self._progress(task["id"], 0.01, "正在释放歌声生成模型的显存")
        workflow.release_inference_gpu()
        output_dir = _project_dir(project_id) / "voice_conversions"
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / f"{uuid.uuid4().hex}.wav"

        def canceled() -> bool:
            current = _get_job(task["id"])
            return self._stopping or bool(current and current.get("cancel_requested"))

        try:
            ranges = _conversion_ranges(project) if payload.get("chunk_mode") == "phrases" else []
            if payload.get("chunk_mode") == "phrases" and not ranges:
                raise RuntimeError("找不到生成时的分句，请重新拼接或选择固定秒数。")
            completed = svc_engine.run_conversion(
                source[0], output, voice_models.model_dir(model["id"]), payload["speaker"],
                int(payload["semitones"]), payload["device"], int(payload["chunk_seconds"]),
                lambda fraction, label: self._progress(task["id"], 0.02 + 0.97 * fraction, label), canceled,
                **({"phrase_ranges": ranges} if ranges else {}),
            )
            if not completed or canceled():
                output.unlink(missing_ok=True)
                _update_job(task["id"], status="canceled", progress=1.0, label="人声转换已取消")
                return
            with _FINAL_MIX_LOCK:
                latest = _load_project(project_id)
                latest_source = _conversion_source(latest)
                if not latest_source or latest_source[1] != payload["source_version"]:
                    output.unlink(missing_ok=True)
                    raise RuntimeError("人声来源已变化，本次转换结果未应用。")
                latest["voice_conversion"] = {
                    "id": output.stem, "path": str(output), "source_version": payload["source_version"],
                    "voice_model_id": model["id"], "voice_name": model["name"],
                    "speaker": payload["speaker"], "semitones": payload["semitones"], "created_at": _now(),
                    "device": payload["device"], "chunk_seconds": payload["chunk_seconds"],
                    "chunk_mode": payload.get("chunk_mode", "fixed"),
                }
                _save_project(latest)
            _update_job(task["id"], status="succeeded", progress=1.0, label="转换人声已就绪，可独立试听",
                        result={"asset_url": f"/api/projects/{project_id}/assets/converted-vocals"})
        except Exception:
            output.unlink(missing_ok=True)
            raise

    def _progress(self, task_id: str, fraction: float, label: str) -> None:
        _update_job(task_id, progress=max(0.0, min(0.99, fraction)), label=label)

    def _prepare(self, task: dict[str, Any]) -> None:
        project_id = task["project_id"]
        directory = _project_dir(project_id)
        payload = task["payload"]
        project = workflow.prepare_session(
            directory,
            project_id,
            Path(payload["original_path"]),
            payload["lrc_text"],
            lambda fraction, label: self._progress(task["id"], fraction, label),
        )
        project["created_at"] = payload.get("created_at")
        project["title"] = payload.get("title") or project.get("title") or Path(project["original_path"]).stem
        _save_project(project)
        _update_project_status(project_id, "ready")
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label=(
                f"人声分离与歌词识别完成 · {len(project['segments'])} 句"
                if project.get("lyrics_source", "").startswith("whisper-")
                else f"人声分离完成 · {len(project['segments'])} 句"
            ),
            result={"line_count": len(project["segments"])},
        )

    def _generate_midi_song(self, task: dict[str, Any]) -> None:
        project_id, payload = task["project_id"], task["payload"]
        project = _load_project(project_id)
        _set_midi_reference(project)
        lyric_mode = bool(payload.get("lines"))
        rows = payload.get("lines") or project["segments"]
        line_project = {**project, "segments": rows}
        run_dir = _project_dir(project_id) / "generations" / payload["run_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        generated = reused = 0
        for index, row in enumerate(rows):
            current = _get_job(task["id"])
            if current and current.get("cancel_requested"):
                _update_job(task["id"], status="canceled", progress=current["progress"], label="已停止生成 MIDI 歌声")
                return
            if not row.get("has_notes", lyric_mode):
                continue
            lyrics = row["lyrics"] if lyric_mode else payload["lyrics"][index]
            signature = take_cache.key(project, row, lyrics, payload["steps"], payload["pitch_shift"])
            frames = max(1, round((row["end"] - row["start"]) * workflow.MIDI_SAMPLE_RATE))
            path = run_dir / f"section_{index + 1:03d}.npy"
            if not payload.get("force_regenerate") and take_cache.reuse(project, signature, path, frames):
                reused += 1
                continue

            def on_progress(fraction: float, label: str, *, position: int = index) -> None:
                self._progress(task["id"], (position + fraction) / len(rows) * 0.9, label)

            path = workflow.generate_midi_segment(
                line_project, index, lyrics, payload["steps"], payload["pitch_shift"], run_dir, on_progress,
            )
            take_cache.store(project, signature, path)
            generated += 1
            self._progress(task["id"], (index + 1) / len(rows) * 0.9, f"已生成 {generated} 句 · 复用 {reused} 句")

        current = _get_job(task["id"])
        if current and current.get("cancel_requested"):
            _update_job(task["id"], status="canceled", progress=current["progress"], label="已停止拼接")
            return

        self._progress(task["id"], 0.94, "正在按 MIDI 时间顺序拼接歌声")
        final_path = (workflow.finalize_midi_lyric_song(project, rows, run_dir) if lyric_mode
                      else workflow.finalize_midi_song(project, run_dir))
        with _FINAL_MIX_LOCK:
            latest = _load_project(project_id)
            _set_midi_reference(latest)
            latest.pop("legacy_voice", None)
            latest["last_generation"] = {
                "path": str(final_path), "steps": payload["steps"], "pitch_shift": payload["pitch_shift"],
                "changed_lines": generated + reused, "created_at": _now(),
            }
            latest["midi_vocal_source"] = {
                "path": str(final_path), "version": uuid.uuid4().hex, "ranges": _midi_ranges(rows, lyric_mode),
            }
            latest["voice_conversion"] = None
            latest["midi_mix"] = None
            latest["midi_lyrics"] = [
                {field: line[field] for field in ("index", "start", "end", "lyrics")} for line in rows
            ] if lyric_mode else []
            _save_project(latest)
        _update_job(
            task["id"], status="succeeded", progress=1.0,
            label=f"MIDI 歌声已拼接 · 新生成 {generated} 句 · 复用 {reused} 句",
            result={"asset_url": f"/api/projects/{project_id}/assets/final"},
        )

    def _preview_midi_line(self, task: dict[str, Any]) -> None:
        payload = task["payload"]
        project = _load_project(task["project_id"])
        _set_midi_reference(project)
        session_dir = _project_dir(task["project_id"])
        preview_id = payload["preview_id"]
        staging_dir = session_dir / "previews" / f"midi_work_{preview_id}"
        staging_dir.mkdir(parents=True, exist_ok=True)
        path = workflow.generate_midi_line_preview(
            project,
            float(payload["start"]),
            float(payload["end"]),
            payload["lyrics"],
            int(payload["steps"]),
            int(payload["pitch_shift"]),
            staging_dir,
            lambda fraction, label: self._progress(task["id"], fraction, label),
        )
        preview_name = f"midi_line_{preview_id}.wav"
        preview_path = session_dir / "previews" / preview_name
        shutil.move(str(path), str(preview_path))
        signature = take_cache.key(project, payload, payload["lyrics"], payload["steps"], payload["pitch_shift"])
        take_cache.store(project, signature, staging_dir / "section_001.npy")
        shutil.rmtree(staging_dir, ignore_errors=True)
        with _FINAL_MIX_LOCK:
            project = _load_project(task["project_id"])
            project.setdefault("midi_line_previews", {})[preview_id] = {
                "path": f"previews/{preview_name}",
                "lyrics": payload["lyrics"],
                "start": float(payload["start"]),
                "end": float(payload["end"]),
                "line_index": int(payload["index"]),
                "created_at": _now(),
            }
            _save_project(project)
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label=f"第 {int(payload['index']) + 1} 句重唱试听已就绪",
            result={
                "line_index": int(payload["index"]),
                "asset_url": f"/api/midi-projects/{task['project_id']}/previews/{preview_id}",
            },
        )

    def _preview(self, task: dict[str, Any]) -> None:
        payload = task["payload"]
        project = _load_project(task["project_id"])
        path = workflow.generate_preview(
            project,
            int(payload["index"]),
            payload["lyrics"],
            int(payload["steps"]),
            lambda fraction, label: self._progress(task["id"], fraction, label),
            int(payload.get("pitch_shift", 0)),
        )
        index = int(payload["index"])
        signature = take_cache.key(project, project["segments"][index], payload["lyrics"],
                                   payload["steps"], payload.get("pitch_shift", 0))
        take_cache.store(project, signature, path.with_suffix(".npy"))
        with _FINAL_MIX_LOCK:
            latest = _load_project(task["project_id"])
            latest.setdefault("latest_previews", {})[str(index)] = {
                "path": path.name, "lyrics": payload["lyrics"], "created_at": _now(),
                "signature": signature, "steps": payload["steps"], "pitch_shift": payload.get("pitch_shift", 0),
            }
            _save_project(latest)
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label="重唱试听已就绪",
            result={"line_index": int(payload["index"]), "asset_url": f"/api/projects/{task['project_id']}/lines/{payload['index']}/preview/generated"},
        )

    def _preview_aligned(self, task: dict[str, Any]) -> None:
        payload = task["payload"]
        project = _load_project(task["project_id"])
        path = workflow.generate_aligned_preview(
            project,
            int(payload["index"]),
            payload["chunks"],
            int(payload["steps"]),
            lambda fraction, label: self._progress(task["id"], fraction, label),
            int(payload.get("pitch_shift", 0)),
        )
        project.setdefault("latest_previews", {})[str(payload["index"])] = {
            "path": path.name,
            "lyrics": "".join(chunk["lyrics"].strip() for chunk in payload["chunks"]),
            "created_at": _now(),
        }
        _save_project(project)
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label="按歌词音节分组的试听已就绪",
            result={
                "line_index": int(payload["index"]),
                "asset_url": f"/api/projects/{task['project_id']}/lines/{payload['index']}/preview/generated",
            },
        )

    def _generate_line(self, task: dict[str, Any]) -> None:
        payload = task["payload"]
        parent_id = task["parent_id"]
        if not parent_id:
            raise RuntimeError("Song line task has no parent job.")
        parent = _get_job(parent_id)
        if not parent:
            raise RuntimeError("Song generation job disappeared.")
        if parent.get("cancel_requested") or parent.get("status") == "canceled":
            self._cancel_song(parent_id, "已按请求停止")
            _update_job(task["id"], status="canceled", label="已取消")
            return

        project = _load_project(task["project_id"])
        index = int(payload["index"])
        done = parent.get("lines_done", 0)
        total = max(1, parent.get("line_count", 1))
        _update_job(
            parent_id,
            status="running",
            label=f"正在重唱第 {index + 1} 句 · {done}/{total}",
        )

        def on_progress(fraction: float, label: str) -> None:
            self._progress(task["id"], fraction, label)
            parent_fraction = (done + max(0.0, min(0.95, fraction))) / total * 0.92
            _update_job(parent_id, status="running", progress=parent_fraction, label=label)

        run_dir = _project_dir(task["project_id"]) / "generations" / payload["run_id"]
        signature = take_cache.key(project, project["segments"][index], payload["lyrics"],
                                   payload["steps"], payload.get("pitch_shift", 0))
        if payload.get("signature", signature) != signature:
            raise RuntimeError("唱句参考或时间已变化，请按最新歌词重新拼接。")
        path = workflow.generate_line_chunk(
            project,
            index,
            payload["lyrics"],
            int(payload["steps"]),
            run_dir,
            on_progress,
            int(payload.get("pitch_shift", 0)),
        )
        take_cache.store(project, signature, path)
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label=f"第 {index + 1} 句已完成",
            result={"path": str(path)},
        )

        parent = _get_job(parent_id)
        if not parent:
            return
        done = parent["lines_done"]
        total = parent["line_count"]
        if parent.get("cancel_requested") or parent.get("status") == "canceled":
            self._cancel_song(parent_id, "当前句完成，任务已停止")
            return
        _update_job(
            parent_id,
            status="running",
            progress=min(0.92, done / max(1, total) * 0.92),
            label=f"已重唱 {done}/{total} 句",
        )
        if done == total:
            _create_job(
                task["project_id"],
                "finalize",
                {"run_id": payload["run_id"]},
                parent_id=parent_id,
                priority=12,
                label="正在制作改词人声版",
            )

    def _finalize(self, task: dict[str, Any]) -> None:
        parent_id = task["parent_id"]
        if not parent_id:
            raise RuntimeError("Finalize task has no song generation job.")
        parent = _get_job(parent_id)
        if not parent:
            raise RuntimeError("Song generation job disappeared before final mix.")
        if parent.get("cancel_requested"):
            self._cancel_song(parent_id, "已按请求停止")
            _update_job(task["id"], status="canceled", label="已取消")
            return

        project = _load_project(task["project_id"])
        manifest_path = _project_dir(task["project_id"]) / "generations" / task["payload"]["run_id"] / "request.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        _update_job(parent_id, status="running", progress=0.95, label="正在制作改词人声版")
        run_dir = manifest_path.parent
        changed = [
            {
                **item,
                "start": float(project["segments"][int(item["index"])]["start"]),
                "end": float(project["segments"][int(item["index"])]["end"]),
            }
            for item in manifest["changed"]
        ]
        raw_vocals_path = workflow.assemble_vocal_stem(project, run_dir, changed)
        normalize_vocals = bool(manifest.get("normalize_vocals", False))
        target_lufs = float(manifest.get("target_lufs", -18.0))
        denoise_strength = int(manifest.get("denoise_strength", 0))
        vocal_path = workflow.postprocess_vocal_stem(
            raw_vocals_path,
            run_dir,
            changed,
            normalize_vocals=normalize_vocals,
            target_lufs=target_lufs,
            denoise_strength=denoise_strength,
            output_name="yingmusic_edited_vocals.wav",
        )
        with _FINAL_MIX_LOCK:
            project = _load_project(task["project_id"])
            for item in changed:
                row = project["segments"][item["index"]]
                if item.get("signature") and item["signature"] != take_cache.key(
                    project, row, row["edited"], manifest["steps"], manifest["pitch_shift"]
                ):
                    raise RuntimeError("歌词或时间已更新，已保留生成片段，请按最新歌词重新拼接。")
            project.pop("legacy_voice", None)
            project["vocal_draft"] = {
                "path": str(vocal_path), "raw_path": str(raw_vocals_path),
                "generated_only": True, "run_id": manifest.get("run_id"),
                "steps": manifest["steps"], "pitch_shift": manifest.get("pitch_shift", 0),
                "normalize_vocals": normalize_vocals, "target_lufs": target_lufs, "denoise_strength": denoise_strength,
                "suggested_accompaniment_volume_percent": int(manifest.get("accompaniment_volume_percent", 100)),
                "changed_lines": len(changed), "created_at": _now(),
                "takes": [{"index": item["index"], "start": item["start"], "end": item["end"]} for item in changed],
            }
            project["last_generation"] = None
            project["voice_conversion"] = None
            _save_project(project)
        reused = manifest.get("reused_lines", 0)
        result = {"asset_url": f"/api/projects/{task['project_id']}/assets/edited-vocals"}
        _update_job(task["id"], status="succeeded", progress=1.0, label="改词人声版已就绪")
        _update_job(
            parent_id,
            status="succeeded",
            progress=1.0,
            label=f"人声已拼接 · 新生成 {len(changed) - reused} 句 · 复用 {reused} 句",
            result=result,
        )

    def _postprocess_vocals(self, task: dict[str, Any]) -> None:
        with _FINAL_MIX_LOCK:
            self._postprocess_vocals_locked(task)

    def _postprocess_vocals_locked(self, task: dict[str, Any]) -> None:
        project_id = task["project_id"]
        payload = task["payload"]
        project = _load_project(project_id)
        draft = project.get("vocal_draft") or {}
        if draft.get("run_id") != payload.get("run_id"):
            raise RuntimeError("改词人声版已更新，请刷新后重试后处理。")
        current = _get_job(task["id"])
        if current and current.get("cancel_requested"):
            _update_job(task["id"], status="canceled", progress=1.0, label="人声后处理已取消")
            return

        raw_path = Path(draft.get("raw_path", "")).resolve()
        run_dir = (_project_dir(project_id) / "generations" / str(draft["run_id"])).resolve()
        if raw_path.parent != run_dir or not raw_path.is_file():
            raise RuntimeError("找不到原始改词人声，无法重新处理。")
        manifest_path = run_dir / "request.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        changed = [
            {
                **item,
                "start": float(project["segments"][int(item["index"])]["start"]),
                "end": float(project["segments"][int(item["index"])]["end"]),
            }
            for item in manifest.get("changed", [])
        ]
        if not draft.get("generated_only"):
            if not changed or any(not (run_dir / f"line_{int(item['index']) + 1:04d}.npy").is_file()
                                  for item in changed):
                raise RuntimeError("旧版工程缺少重唱片段，请重新生成改词人声。")
            _update_job(task["id"], progress=0.05, label="正在按时间轴重拼已生成的唱句")
            raw_path = workflow.assemble_vocal_stem(
                project, run_dir, changed, output_name="yingmusic_generated_only_raw.wav"
            )
        output_name = f"yingmusic_edited_vocals_{uuid.uuid4().hex[:8]}.wav"
        _update_job(task["id"], progress=0.1, label="正在应用人声音量与降噪设置")
        output_path = workflow.postprocess_vocal_stem(
            raw_path,
            run_dir,
            changed,
            normalize_vocals=bool(payload["normalize_vocals"]),
            target_lufs=float(payload["target_lufs"]),
            denoise_strength=int(payload["denoise_strength"]),
            output_name=output_name,
        )
        current = _get_job(task["id"])
        if current and current.get("cancel_requested"):
            output_path.unlink(missing_ok=True)
            _update_job(task["id"], status="canceled", progress=1.0, label="人声后处理已取消")
            return

        latest = _load_project(project_id)
        latest_draft = latest.get("vocal_draft") or {}
        if latest_draft.get("run_id") != payload.get("run_id"):
            output_path.unlink(missing_ok=True)
            raise RuntimeError("改词人声版已被新任务替换，本次后处理结果已丢弃。")
        latest_draft.update({
            "path": str(output_path),
            "raw_path": str(raw_path),
            "generated_only": True,
            "normalize_vocals": bool(payload["normalize_vocals"]),
            "target_lufs": float(payload["target_lufs"]),
            "denoise_strength": int(payload["denoise_strength"]),
            "created_at": _now(),
        })
        latest["vocal_draft"] = latest_draft
        latest["last_generation"] = None
        latest["voice_conversion"] = None
        _save_project(latest)
        _update_job(
            task["id"],
            status="succeeded",
            progress=1.0,
            label="改词人声版后处理完成，可试听后合成",
            result={"asset_url": f"/api/projects/{project_id}/assets/edited-vocals"},
        )

    def _fail_song(self, parent_id: str, message: str) -> None:
        with _connect() as connection:
            connection.execute(
                "UPDATE jobs SET status='canceled',label='前序步骤失败，已停止后续句子',updated_at=? "
                "WHERE parent_id=? AND queueable=1 AND status='queued'",
                (_now(), parent_id),
            )
        _update_job(
            parent_id,
            status="failed",
            progress=1.0,
            label="整曲任务失败",
            error=message,
        )

    def _cancel_song(self, parent_id: str, label: str) -> None:
        with _connect() as connection:
            connection.execute(
                "UPDATE jobs SET status='canceled',label='已取消',updated_at=? "
                "WHERE parent_id=? AND queueable=1 AND status='queued'",
                (_now(), parent_id),
            )
        _update_job(parent_id, status="canceled", label=label, progress=min(1.0, (_get_job(parent_id) or {}).get("progress", 0.0)))


_SCHEDULER = TaskScheduler()


@asynccontextmanager
async def lifespan(_: FastAPI):
    _init_db()
    _SCHEDULER.start()
    yield
    _SCHEDULER.stop()


app = FastAPI(
    title="Song of Theseus Local API",
    version="1.0.0",
    lifespan=lifespan,
)


class LineEdit(BaseModel):
    index: int = Field(ge=0)
    text: str


SingingEngine = Literal["plus", "soulx"]


class EngineSelection(BaseModel):
    engine: SingingEngine


def _check_engine(project, request):
    if request.singing_engine and request.singing_engine != project.get("singing_engine", "plus"):
        raise HTTPException(status_code=409, detail="此工作区的歌声引擎已切换，请刷新页面后重试。")
    if project.get("singing_engine") == "soulx" and not model_assets.soulx_model_ready():
        raise HTTPException(status_code=409, detail="请在设置中补齐 SoulX-Singer 权重，或切回 Plus。")


class PreviewRequest(BaseModel):
    singing_engine: SingingEngine | None = None
    index: int = Field(ge=0)
    lyrics: str = Field(min_length=1, max_length=500)
    steps: int = Field(default=32, ge=8, le=64, multiple_of=4)
    pitch_shift: int = Field(default=0, ge=-12, le=12)


class AlignedPreviewChunk(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    lyrics: str = Field(min_length=1, max_length=100)


class AlignedPreviewRequest(BaseModel):
    singing_engine: SingingEngine | None = None
    index: int = Field(ge=0)
    chunks: list[AlignedPreviewChunk] = Field(min_length=2, max_length=16)
    steps: int = Field(default=32, ge=8, le=64, multiple_of=4)
    pitch_shift: int = Field(default=0, ge=-12, le=12)


class GenerateRequest(BaseModel):
    singing_engine: SingingEngine | None = None
    lines: list[LineEdit]
    force_regenerate: bool = False
    steps: int = Field(default=32, ge=8, le=64, multiple_of=4)
    pitch_shift: int = Field(default=0, ge=-12, le=12)
    accompaniment_volume_percent: int = Field(default=100, ge=0, le=200)
    normalize_vocals: bool = True
    target_lufs: float = Field(default=-18.0, ge=-30.0, le=-6.0)
    denoise_strength: int = Field(default=0, ge=0, le=100)


class VocalPostprocessRequest(BaseModel):
    normalize_vocals: bool = True
    target_lufs: float = Field(default=-18.0, ge=-30.0, le=-6.0)
    denoise_strength: int = Field(default=0, ge=0, le=100)


class VocalMixRequest(BaseModel):
    accompaniment_volume_percent: int = Field(default=100, ge=0, le=200)
    use_converted: bool = False
    use_full_song_accompaniment: bool = False


class VoiceConversionRequest(BaseModel):
    voice_model_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    speaker: str = Field(min_length=1, max_length=100)
    semitones: int = Field(default=0, ge=-12, le=12)
    device: Literal["auto", "cuda", "cpu"] = "auto"
    chunk_mode: Literal["auto", "phrases", "fixed"] = "auto"
    chunk_seconds: Literal[4, 8, 12] = 8


class MidiMixRequest(BaseModel):
    accompaniment_volume_percent: int = Field(default=100, ge=0, le=200)
    use_converted: bool = False


class RemixRequest(BaseModel):
    accompaniment_volume_percent: int = Field(ge=0, le=200)
    use_full_song_accompaniment: bool | None = None


class TimingUpdate(BaseModel):
    starts: list[float] = Field(min_length=1, max_length=1000)
    ends: list[float] | None = Field(default=None, min_length=1, max_length=1000)


class LyricsLineInput(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    original: str = Field(default="", max_length=500)
    edited: str = Field(default="", max_length=500)
    voice_reference_index: int | None = Field(default=None, ge=0)


class LyricsLinesUpdate(BaseModel):
    lines: list[LyricsLineInput] = Field(max_length=1000)


class WorkspaceRename(BaseModel):
    title: str = Field(min_length=1, max_length=100)


class MidiTrackSelection(BaseModel):
    track_index: int = Field(ge=0)


class MidiLyricLineRequest(BaseModel):
    index: int = Field(ge=0)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    lyrics: str = Field(min_length=1, max_length=500)


class MidiLinePreviewRequest(MidiLyricLineRequest):
    singing_engine: SingingEngine | None = None
    steps: int = Field(default=32, ge=8, le=64, multiple_of=4)
    pitch_shift: int = Field(default=0, ge=-12, le=12)


class MidiGenerateRequest(BaseModel):
    singing_engine: SingingEngine | None = None
    force_regenerate: bool = False
    lyrics: list[str] | None = Field(default=None, min_length=1, max_length=100)
    lines: list[MidiLyricLineRequest] | None = Field(default=None, min_length=1, max_length=1000)
    steps: int = Field(default=32, ge=8, le=64, multiple_of=4)
    pitch_shift: int = Field(default=0, ge=-12, le=12)


class LyricsDraftUpdate(BaseModel):
    lyrics: list[str] = Field(min_length=0, max_length=1000)
    originals: list[str] | None = Field(default=None, min_length=0, max_length=1000)
    voice_reference_indices: list[int | None] | None = Field(default=None, min_length=0, max_length=1000)
    revision: int | None = Field(default=None, ge=0)


class MidiLyricsDraftLine(BaseModel):
    id: str = Field(max_length=100)
    original: str = Field(max_length=500)
    edited: str = Field(max_length=500)
    startOverride: float | None = Field(default=None, ge=0)
    allocationUnits: int | None = Field(default=None, ge=0, le=500)


class MidiWorkspaceDraftUpdate(BaseModel):
    edited: list[str] = Field(min_length=0, max_length=1000)
    lrc_source: str = Field(default="", max_length=500_000)
    lrc_lines: list[MidiLyricsDraftLine] = Field(default_factory=list, max_length=1000)
    use_lrc_lyrics: bool = False


@app.get("/api/health")
def health() -> dict[str, Any]:
    queued = 0
    running = 0
    if DATABASE_PATH.exists():
        with _connect() as connection:
            queued = int(connection.execute("SELECT COUNT(*) FROM jobs WHERE queueable=1 AND status='queued'").fetchone()[0])
            running = int(connection.execute("SELECT COUNT(*) FROM jobs WHERE queueable=1 AND status='running'").fetchone()[0])
    free_memory = total_memory = None
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        free_memory = round(free / 1024**3, 2)
        total_memory = round(total / 1024**3, 2)
    return {
        "online": True,
        "singing_model": workflow.SINGING_MODEL_NAME,
        "singing_engines": {"plus": model_assets.plus_model_ready(), "soulx": model_assets.soulx_model_ready()},
        "device": workflow.DEVICE,
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "gpu_free_gib": free_memory,
        "gpu_total_gib": total_memory,
        "queued_tasks": queued,
        "running_tasks": running,
        "scheduler_workers": 1,
        "transcription": importlib.util.find_spec("faster_whisper") is not None,
    }


@app.get("/api/setup/models")
def setup_models() -> dict[str, Any]:
    return model_assets.setup_state()


@app.post("/api/setup/models/{asset_id}/download")
def download_setup_model(asset_id: str) -> dict[str, Any]:
    try:
        return model_assets.start_download(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/setup/models/{asset_id}/upload")
async def upload_setup_model(asset_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    if asset_id not in model_assets.MODEL_INFO:
        await file.close()
        raise HTTPException(status_code=404, detail="找不到这个模型。")
    if file.size is not None and file.size > MAX_MODEL_UPLOAD_BYTES:
        await file.close()
        raise HTTPException(status_code=413, detail="单个模型上传文件不能超过 12 GB。")
    try:
        return await model_assets.upload_model(asset_id, file.filename or "", file.file)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    finally:
        await file.close()


@app.get("/api/workspaces")
def list_workspaces() -> list[dict[str, Any]]:
    """Return resumable rewrite and MIDI projects, newest activity first."""
    with _connect() as connection:
        rows = connection.execute(
            "SELECT p.*, COALESCE((SELECT MAX(j.updated_at) FROM jobs j WHERE j.project_id=p.id), p.created_at) AS updated_at "
            "FROM projects p ORDER BY updated_at DESC LIMIT 100"
        ).fetchall()

    workspaces = []
    output_root = OUTPUT_ROOT.resolve()
    for row in rows:
        directory = Path(row["session_dir"]).resolve()
        if not directory.is_relative_to(output_root):
            continue
        try:
            project_path = directory / "project.json"
            project = json.loads(project_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        kind = project.get("workflow_type", "rewrite")
        is_midi = kind == "midi"
        source_name = (project.get("voice_filename", "人声音频") if kind == "voice" else
                       project.get("midi_filename", "旋律 MIDI") if is_midi else
                       Path(project.get("original_path", "原曲音频")).name)
        conversion = project.get("voice_conversion") or {}
        last_generation = project.get("last_generation")
        file_activity = datetime.fromtimestamp(
            project_path.stat().st_mtime, timezone.utc
        ).isoformat(timespec="seconds")
        updated_at = max(str(row["updated_at"]), file_activity)
        workspaces.append(
            {
                "id": row["id"],
                "workflow_type": kind if kind in ("midi", "voice") else "rewrite",
                "title": project.get("title") or source_name or ("MIDI 填词" if is_midi else "逐句改唱"),
                "status": row["status"],
                "duration": float(row["duration"]),
                "line_count": len(project.get("segments", [])),
                "created_at": row["created_at"],
                "updated_at": updated_at,
                "singer_name": conversion.get("voice_name"),
                "last_generation": (
                    {
                        "steps": last_generation.get("steps"),
                        "changed_lines": last_generation.get("changed_lines"),
                    }
                    if last_generation
                    else None
                ),
            }
        )
    return workspaces


@app.put("/api/workspaces/{project_id}")
def rename_workspace(project_id: str, request: WorkspaceRename) -> dict[str, str]:
    project = _load_project(project_id)
    title = request.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="工作区名称不能为空。")
    project["title"] = title
    _save_project(project)
    return {"id": project_id, "title": title}


@app.post("/api/workspaces/{project_id}/duplicate")
def duplicate_workspace(project_id: str) -> dict[str, Any]:
    project = _load_project(project_id)
    source_dir = _project_dir(project_id).resolve()
    output_root = OUTPUT_ROOT.resolve()
    if source_dir.parent != output_root or source_dir.name != project_id:
        raise HTTPException(status_code=400, detail="工作区目录路径无效。")
    if not source_dir.is_dir():
        raise HTTPException(status_code=404, detail="工作区文件不存在。")
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能复制。")

    def ensure_idle() -> None:
        with _connect() as connection:
            busy = connection.execute(
                "SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",
                (project_id,),
            ).fetchone()
        if busy:
            raise HTTPException(status_code=409, detail="请等当前任务结束后再复制工作区。")

    ensure_idle()

    duplicate_id = uuid.uuid4().hex
    duplicate_dir = (output_root / duplicate_id).resolve()
    if duplicate_dir.parent != output_root:
        raise HTTPException(status_code=400, detail="新工作区目录路径无效。")

    try:
        shutil.copytree(
            source_dir,
            duplicate_dir,
            ignore=shutil.ignore_patterns("generations", "previews", "voice_references", "voice_conversions", "midi_mixes", "voice_mixes"),
        )
    except OSError as exc:
        shutil.rmtree(duplicate_dir, ignore_errors=True)
        raise HTTPException(status_code=409, detail="复制工作区素材失败，请检查磁盘空间和文件状态。") from exc

    def remap_paths(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: remap_paths(item) for key, item in value.items()}
        if isinstance(value, list):
            return [remap_paths(item) for item in value]
        if isinstance(value, str):
            candidate = Path(value)
            if candidate.is_absolute():
                try:
                    relative = candidate.resolve().relative_to(source_dir)
                except (OSError, ValueError):
                    return value
                return str(duplicate_dir / relative)
        return value

    created_at = _now()
    duplicate = remap_paths(copy.deepcopy(project))
    source_title = project.get("title") or (
        Path(project.get("voice_filename", "人声转换")).stem
        if project.get("workflow_type") == "voice" else
        Path(project.get("midi_filename", "MIDI 填词")).stem
        if project.get("workflow_type") == "midi" else Path(project.get("original_path", "逐句改唱")).stem
    )
    suffix = "（副本）"
    duplicate.update({
        "id": duplicate_id,
        "session_dir": str(duplicate_dir),
        "title": f"{source_title[:100 - len(suffix)]}{suffix}",
        "created_at": created_at,
        "status": "ready",
        "engine_outputs": {},
        "last_generation": None,
        "vocal_draft": None,
        "midi_vocal_source": None,
        "voice_conversion": None,
        "midi_mix": None,
        "legacy_voice": False,
        "latest_previews": {},
        "midi_line_previews": {},
    })
    if isinstance(duplicate.get("segments"), list):
        duplicate["segments"] = [
            {**segment, "edited": str(segment.get("original", ""))}
            for segment in duplicate["segments"]
        ]
    if isinstance(duplicate.get("lrc_draft"), dict):
        draft = duplicate["lrc_draft"]
        draft["lines"] = [
            {**line, "edited": str(line.get("original", line.get("edited", "")))}
            for line in draft.get("lines", [])
        ]
    duplicate.pop("midi_lyrics", None)

    try:
        _save_project(duplicate)
        with _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            busy = connection.execute(
                "SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",
                (project_id,),
            ).fetchone()
            if busy:
                raise HTTPException(status_code=409, detail="请等当前任务结束后再复制工作区。")
            connection.execute(
                "INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                (duplicate_id, str(duplicate_dir), "ready", float(duplicate["duration"]), created_at),
            )
            connection.commit()
    except Exception:
        shutil.rmtree(duplicate_dir, ignore_errors=True)
        raise

    kind = duplicate.get("workflow_type", "rewrite")
    return {
        "id": duplicate_id,
        "workflow_type": kind if kind in ("midi", "voice") else "rewrite",
        "title": duplicate["title"],
        "status": "ready",
        "duration": float(duplicate["duration"]),
        "line_count": len(duplicate.get("segments", [])),
        "created_at": created_at,
        "updated_at": created_at,
        "singer_name": None,
        "last_generation": None,
    }


@app.delete("/api/workspaces/{project_id}")
def delete_workspace(project_id: str) -> dict[str, str]:
    directory = _project_dir(project_id)
    output_root = OUTPUT_ROOT.resolve()
    if directory.parent != output_root or directory.name != project_id:
        raise HTTPException(status_code=400, detail="工作区目录路径无效。")
    if not directory.is_dir():
        raise HTTPException(status_code=404, detail="工作区文件不存在。")

    trash = directory.with_name(f".{project_id}.deleting-{uuid.uuid4().hex}")
    connection = _connect()
    moved = False
    try:
        connection.execute("BEGIN IMMEDIATE")
        busy = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
        if busy:
            raise HTTPException(status_code=409, detail="工作区仍有任务排队或运行，请等任务结束后再删除。")
        try:
            directory.rename(trash)
            moved = True
        except OSError as exc:
            raise HTTPException(status_code=409, detail="工作区文件正在使用，暂时无法删除。") from exc
        connection.execute("DELETE FROM jobs WHERE project_id=?", (project_id,))
        deleted = connection.execute("DELETE FROM projects WHERE id=?", (project_id,))
        if deleted.rowcount == 0:
            raise HTTPException(status_code=404, detail="找不到这个工作区。")
        connection.commit()
    except Exception:
        connection.rollback()
        if moved and trash.exists() and not directory.exists():
            trash.rename(directory)
        raise
    finally:
        connection.close()

    shutil.rmtree(trash, ignore_errors=True)
    return {"id": project_id, "status": "deleted"}


@app.get("/api/voice-conversion/setup")
def voice_conversion_setup() -> dict[str, Any]:
    return svc_engine.setup_state()


def _public_voice_project(project: dict[str, Any]) -> dict[str, Any]:
    generation = project.get("last_generation")
    return {"id": project["id"], "title": project.get("title"), "workflow_type": "voice",
            "duration": project["duration"], "voice_filename": project.get("voice_filename"),
            "voice_conversion": _public_conversion(project),
            "last_generation": {key: generation.get(key) for key in (
                "created_at", "steps", "changed_lines", "voice_converted", "voice_conversion_id", "accompaniment_volume_percent"
            )} if generation else None,
            "accompaniment_name": (project.get("voice_accompaniment") or {}).get("name"),
            "jobs": list_jobs(project["id"])}


@app.get("/api/voice-projects/{project_id}")
def get_voice_project(project_id: str) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") != "voice":
        raise HTTPException(status_code=404, detail="找不到这个人声工作区。")
    return _public_voice_project(project)


@app.post("/api/voice-projects")
async def create_voice_project(file: UploadFile = File(...)) -> dict[str, Any]:
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_AUDIO_EXTENSIONS:
        await file.close()
        raise HTTPException(status_code=415, detail="人声支持 WAV、MP3、FLAC、OGG。")
    identifier = uuid.uuid4().hex
    directory = OUTPUT_ROOT / identifier
    directory.mkdir(parents=True)
    source = directory / f"source{suffix}"
    try:
        size = 0
        with source.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise ValueError("人声文件不能超过 300 MB。")
                target.write(chunk)
        duration = float(sf.info(str(source)).duration)
        if not 1 <= duration <= 600:
            raise ValueError("人声时长需在 1 秒至 10 分钟之间。")
        created = _now()
        project = {"id": identifier, "session_dir": str(directory), "workflow_type": "voice", "title": Path(filename).stem,
                   "voice_filename": filename, "duration": duration, "status": "ready", "created_at": created,
                   "voice_source": {"path": str(source), "version": uuid.uuid4().hex}, "last_generation": None, "segments": []}
        _save_project(project)
        with _connect() as connection:
            connection.execute("INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                               (identifier, str(directory), "ready", duration, created))
        return _public_voice_project(project)
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        shutil.rmtree(directory, ignore_errors=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@app.post("/api/voice-projects/{project_id}/mix")
def mix_voice_project(project_id: str, request: MidiMixRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        if project.get("workflow_type") != "voice":
            raise HTTPException(status_code=409, detail="此操作仅用于人声工作区。")
        with _connect() as connection:
            busy = connection.execute("SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1", (project_id,)).fetchone()
        if busy:
            raise HTTPException(status_code=409, detail="请等待当前任务结束后再混音。")
        original = _conversion_source(project)
        if not original:
            raise HTTPException(status_code=409, detail="原始人声不存在。")
        path = _converted_path(project) if request.use_converted else original[0]
        backing = project.get("voice_accompaniment") or {}
        backing_path = Path(backing["path"]).resolve() if backing.get("path") else None
        if backing_path and (not backing_path.is_relative_to(Path(project["session_dir"]).resolve()) or not backing_path.is_file()):
            raise HTTPException(status_code=409, detail="伴奏文件不存在。")
        output = _project_dir(project_id) / "voice_mixes" / f"{uuid.uuid4().hex}.wav"
        workflow.mix_midi_vocals(path, backing_path, output, request.accompaniment_volume_percent)
        # Keep filesystem paths private in the public response.
        project["last_generation"] = {"path": str(output), "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                                      "voice_converted": request.use_converted, "accompaniment_volume_percent": request.accompaniment_volume_percent,
                                      "voice_conversion_id": (project.get("voice_conversion") or {}).get("id") if request.use_converted else None,
                                      "changed_lines": 0, "steps": 0}
        _save_project(project)
        return _public_voice_project(project)


@app.post("/api/voice-conversion/setup")
def install_voice_conversion_setup() -> dict[str, Any]:
    return svc_engine.start_setup()


@app.post("/api/voice-conversion/assets/{name}")
async def upload_voice_conversion_asset(name: str, file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        await asyncio.to_thread(svc_engine.install_asset, name, file.file)
        return svc_engine.setup_state()
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@app.get("/api/voice-models")
def list_voice_models() -> list[dict[str, Any]]:
    return voice_models.list_models()


@app.post("/api/voice-models")
async def import_voice_model(
    name: str = Form(...), file: UploadFile = File(...), config: UploadFile | None = File(None),
) -> dict[str, Any]:
    try:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix == ".zip":
            if config is not None:
                raise ValueError("ZIP 内应自带配置，请勿同时上传单独的 JSON。")
            if file.size is not None and file.size > MAX_MODEL_UPLOAD_BYTES:
                raise ValueError("歌手模型压缩包超过 12 GB。")
        elif suffix == ".pth":
            if config is None or Path(config.filename or "").suffix.lower() != ".json":
                raise ValueError("请选择与 .pth 权重配套的 JSON 配置。")
        else:
            raise ValueError("请选择 .pth 权重和 JSON 配置，或包含两者的 ZIP。")
        return await asyncio.to_thread(voice_models.install_model, name, file.file, config.file if config else None)
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()
        if config is not None:
            await config.close()


@app.delete("/api/voice-models/{model_id}")
def delete_voice_model(model_id: str) -> dict[str, str]:
    with _FINAL_MIX_LOCK:
        return _delete_voice_model_locked(model_id)


def _delete_voice_model_locked(model_id: str) -> dict[str, str]:
    try:
        model = voice_models.load_model(model_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    with _connect() as connection:
        rows = connection.execute("SELECT payload_json FROM jobs WHERE kind='voice_conversion' AND status IN ('queued','running')").fetchall()
    if any(json.loads(row["payload_json"]).get("voice_model_id") == model["id"] for row in rows):
        raise HTTPException(status_code=409, detail="这个歌手正在转换，请等待任务结束后再删除。")
    voice_models.delete_model(model_id)
    return {"id": model_id, "status": "deleted"}


@app.post("/api/projects/{project_id}/voice-conversion")
def request_voice_conversion(project_id: str, request: VoiceConversionRequest) -> dict[str, str]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        source = _conversion_source(project)
        if not source:
            raise HTTPException(status_code=409, detail="请先生成当前工程的人声。")
        if not svc_engine.runtime_ready() or not svc_engine.assets_ready():
            raise HTTPException(status_code=409, detail="请先在设置中安装 So-VITS-SVC。")
        try:
            model = voice_models.load_model(request.voice_model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if request.speaker not in model["speakers"]:
            raise HTTPException(status_code=422, detail="配置中没有这个歌手编号。")
        with _connect() as connection:
            active = connection.execute(
                "SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1", (project_id,)
            ).fetchone()
        if active:
            raise HTTPException(status_code=409, detail="请等待当前工程任务结束后再转换。")
        phrases = request.chunk_mode != "fixed" and bool(_conversion_ranges(project))
        if request.chunk_mode == "phrases" and not phrases:
            raise HTTPException(status_code=422, detail="没有生成分句记录，请重新拼接或选择固定秒数。")
        job_id = _create_job(project_id, "voice_conversion", {
            "voice_model_id": model["id"], "speaker": request.speaker, "semitones": request.semitones,
            "source_version": source[1], "device": request.device, "chunk_seconds": request.chunk_seconds,
            "chunk_mode": "phrases" if phrases else "fixed",
        }, priority=10, label="等待人声转换")
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/projects/{project_id}/voice-conversion/apply-midi")
def apply_midi_conversion(project_id: str) -> dict[str, Any]:
    project = _load_project(project_id)
    return _mix_midi_project(project_id, int((project.get("midi_mix") or {}).get("volume", 100)), True)


@app.post("/api/midi-projects/{project_id}/mix")
def mix_midi_project(project_id: str, request: MidiMixRequest) -> dict[str, Any]:
    return _mix_midi_project(project_id, request.accompaniment_volume_percent, request.use_converted)


def _mix_midi_project(project_id: str, volume: int, use_converted: bool) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        if project.get("workflow_type") != "midi":
            raise HTTPException(status_code=409, detail="此操作仅用于 MIDI 工程。")
        with _connect() as connection:
            busy = connection.execute("SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1", (project_id,)).fetchone()
        if busy:
            raise HTTPException(status_code=409, detail="请等待当前任务结束后再混音。")
        original = _conversion_source(project)
        if not original:
            raise HTTPException(status_code=409, detail="请先生成 MIDI 人声。")
        path = _converted_path(project) if use_converted else original[0]
        source = project.get("midi_vocal_source") or {}
        if not source:
            project["midi_vocal_source"] = {"path": str(original[0]), "version": original[1]}
        backing = project.get("midi_accompaniment") or {}
        backing_path = Path(backing["path"]).resolve() if backing.get("path") else None
        if backing_path and (not backing_path.is_relative_to(Path(project["session_dir"]).resolve()) or not backing_path.is_file()):
            raise HTTPException(status_code=409, detail="伴奏文件不存在，请重新上传。")
        output = _project_dir(project_id) / "midi_mixes" / f"{uuid.uuid4().hex}.wav"
        workflow.mix_midi_vocals(path, backing_path, output, volume)
        previous = project.get("last_generation") or {}
        project["last_generation"] = {**previous, "path": str(output), "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                                      "voice_converted": use_converted, "accompaniment_volume_percent": volume,
                                      "voice_conversion_id": (project.get("voice_conversion") or {}).get("id") if use_converted else None}
        project["midi_mix"] = {"volume": volume, "use_converted": use_converted}
        _save_project(project)
        return _public_midi_project(project)


async def _upload_accompaniment(project_id: str, file: UploadFile, kind: str) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") != kind:
        await file.close()
        raise HTTPException(status_code=409, detail="工作区类型不匹配。")
    name = Path(file.filename or "").name
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED_AUDIO_EXTENSIONS:
        await file.close()
        raise HTTPException(status_code=415, detail="伴奏支持 WAV、MP3、FLAC、OGG。")
    destination = _project_dir(project_id) / f"{kind}_backing" / f"{uuid.uuid4().hex}{suffix}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        size = 0
        with destination.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise ValueError("伴奏文件不能超过 300 MB。")
                target.write(chunk)
        info = sf.info(str(destination))
        if not 0 < info.duration <= 600:
            raise ValueError("伴奏时长须在 10 分钟以内。")
        with _FINAL_MIX_LOCK:
            project = _load_project(project_id)
            project[f"{kind}_accompaniment"] = {"path": str(destination), "name": name}
            _save_project(project)
        return _public_midi_project(project) if kind == "midi" else _public_voice_project(project)
    except (ValueError, OSError, RuntimeError) as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        await file.close()


@app.post("/api/midi-projects/{project_id}/accompaniment")
async def upload_midi_accompaniment(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    return await _upload_accompaniment(project_id, file, "midi")


@app.post("/api/voice-projects/{project_id}/accompaniment")
async def upload_voice_accompaniment(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    return await _upload_accompaniment(project_id, file, "voice")


@app.delete("/api/voice-projects/{project_id}/accompaniment")
def remove_voice_accompaniment(project_id: str) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        if project.get("workflow_type") != "voice":
            raise HTTPException(status_code=409, detail="工作区类型不匹配。")
        project["voice_accompaniment"] = None
        _save_project(project)
        return _public_voice_project(project)


@app.delete("/api/midi-projects/{project_id}/accompaniment")
def remove_midi_accompaniment(project_id: str) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        if project.get("workflow_type") != "midi":
            raise HTTPException(status_code=409, detail="此操作仅用于 MIDI 工程。")
        project["midi_accompaniment"] = None
        _save_project(project)
        return _public_midi_project(project)


def _public_midi_project(project: dict[str, Any]) -> dict[str, Any]:
    last_generation = project.get("last_generation")
    segments = project.get("segments", [])
    if any("notes" not in section for section in segments):
        try:
            note_sections = workflow.midi_sections_for_track(
                Path(project["midi_path"]), int(project.get("selected_track_index", 0)),
            )
            segments = [
                {**section, "notes": note_sections[index].get("notes", [])}
                for index, section in enumerate(segments)
            ]
        except (KeyError, IndexError, OSError, workflow.WorkflowError):
            segments = [{**section, "notes": []} for section in segments]
    return {
        "id": project["id"],
        "status": project.get("status", "ready"),
        "singing_engine": project.get("singing_engine", "plus"),
        "workflow_type": "midi",
        "title": project.get("title") or Path(project.get("midi_filename", "旋律 MIDI")).stem,
        "render_settings": take_cache.render_settings(project),
        "phrase_count": len(_conversion_ranges(project)) if project.get("last_generation") else 0,
        "duration": project["duration"],
        "midi_filename": project.get("midi_filename", "melody.mid"),
        "tracks": project.get("tracks", []),
        "selected_track_index": project.get("selected_track_index", 0),
        "segments": segments,
        "legacy_voice": bool(project.get("legacy_voice")),
        "created_at": project.get("created_at"),
        "lrc_draft": project.get("lrc_draft"),
        "voice_conversion": _public_conversion(project),
        "midi_accompaniment": {"name": project["midi_accompaniment"]["name"]} if project.get("midi_accompaniment") else None,
        "mixed": bool(project.get("midi_mix") and last_generation),
        "midi_mix": project.get("midi_mix") or {"volume": 100, "use_converted": False},
        "last_generation": (
            {
                "steps": last_generation.get("steps"),
                "pitch_shift": last_generation.get("pitch_shift", 0),
                "accompaniment_volume_percent": last_generation.get("accompaniment_volume_percent", 100),
                "voice_converted": last_generation.get("voice_converted", False),
                "voice_conversion_id": last_generation.get("voice_conversion_id"),
                "changed_lines": last_generation.get("changed_lines"),
                "created_at": last_generation.get("created_at"),
            }
            if last_generation
            else None
        ),
        "jobs": list_jobs(project["id"]),
    }


@app.post("/api/midi-projects")
async def create_midi_project(
    midi_file: UploadFile = File(...),
) -> dict[str, Any]:
    filename = Path(midi_file.filename or "melody.mid").name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_MIDI_EXTENSIONS:
        await midi_file.close()
        raise HTTPException(status_code=415, detail="请上传 Standard MIDI 文件（.mid 或 .midi）。")

    project_id = uuid.uuid4().hex
    session_dir = OUTPUT_ROOT / project_id
    session_dir.mkdir(parents=True, exist_ok=True)
    midi_path = session_dir / f"melody{suffix}"
    uploaded_bytes = 0
    try:
        with midi_path.open("wb") as target:
            while chunk := await midi_file.read(1024 * 1024):
                uploaded_bytes += len(chunk)
                if uploaded_bytes > 100 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="MIDI 文件不能超过 100 MB。")
                target.write(chunk)
    except Exception:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise
    finally:
        await midi_file.close()

    try:
        midi_info = workflow.inspect_midi(midi_path)
    except workflow.WorkflowError as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        prompt_path, prompt_text = workflow.midi_reference(session_dir)
    except workflow.WorkflowError as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    created_at = _now()
    project = {
        "id": project_id,
        "session_dir": str(session_dir),
        "workflow_type": "midi",
        "title": Path(filename).stem or "MIDI 填词",
        "midi_path": str(midi_path),
        "midi_filename": filename,
        "tracks": midi_info["tracks"],
        "selected_track_index": midi_info["selected_track_index"],
        "prompt_path": str(prompt_path),
        "prompt_text": prompt_text,
        "source_prompt_path": str(prompt_path),
        "source_prompt_text": prompt_text,
        "sample_rate": workflow.MIDI_SAMPLE_RATE,
        "duration": midi_info["duration"],
        "status": "ready",
        "segments": midi_info["segments"],
        "created_at": created_at,
        "last_generation": None,
    }
    _save_project(project)
    with _connect() as connection:
        connection.execute(
            "INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
            (project_id, str(session_dir), "ready", project["duration"], created_at),
        )
    return _public_midi_project(project)


@app.get("/api/midi-projects/{project_id}")
def get_midi_project(project_id: str) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    row = _project_row(project_id)
    project["status"] = row["status"] if row else project.get("status", "ready")
    return _public_midi_project(project)


@app.put("/api/midi-projects/{project_id}/draft")
def save_midi_workspace_draft(
    project_id: str, request: MidiWorkspaceDraftUpdate
) -> dict[str, str]:
    with _FINAL_MIX_LOCK:
        return _save_midi_workspace_draft_locked(project_id, request)


def _save_midi_workspace_draft_locked(project_id: str, request: MidiWorkspaceDraftUpdate) -> dict[str, str]:
    project = _load_project(project_id)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="MIDI 工程准备完成后才能保存草稿。")
    segments = project.get("segments", [])
    if len(request.edited) != len(segments):
        raise HTTPException(status_code=409, detail="MIDI 歌词段数已变化，请刷新工程后重试。")
    if any(len(text) > 500 for text in request.edited):
        raise HTTPException(status_code=422, detail="单段歌词最多 500 个字符。")

    next_lrc = {
        "source": request.lrc_source,
        "lines": [line.model_dump(exclude={"allocationUnits"} if line.allocationUnits is None else set())
                  for line in request.lrc_lines],
        "enabled": request.use_lrc_lyrics,
    }
    changed = (
        (any(section.get("edited", "") != request.edited[index] for index, section in enumerate(segments))
         or (project.get("lrc_draft") or {}).get("enabled", False))
        if not request.use_lrc_lyrics else
        (project.get("lrc_draft") or {}).get("lines") != next_lrc["lines"]
        or not (project.get("lrc_draft") or {}).get("enabled", False)
    )
    project["segments"] = [
        {**section, "edited": request.edited[index]}
        for index, section in enumerate(segments)
    ]
    project["lrc_draft"] = next_lrc
    if changed:
        take_cache.remember(project)
        project["last_generation"] = None
        project["midi_vocal_source"] = None
        project["voice_conversion"] = None
        project["midi_mix"] = None
    _save_project(project)
    return {"status": "saved"}


@app.put("/api/midi-projects/{project_id}/track")
def select_midi_track(project_id: str, request: MidiTrackSelection) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _select_midi_track_locked(project_id, request)


def _select_midi_track_locked(project_id: str, request: MidiTrackSelection) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    if request.track_index >= len(project.get("tracks", [])):
        raise HTTPException(status_code=404, detail="所选 MIDI 音轨不存在。")
    track = project["tracks"][request.track_index]
    if track.get("is_drum") or not track.get("note_count"):
        raise HTTPException(status_code=422, detail="请选择包含旋律音符的非鼓组音轨。")
    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('midi_preview','midi_generate_song','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="生成过程中不能更改 MIDI 音轨。")
    if request.track_index != project.get("selected_track_index"):
        take_cache.remember(project)
        try:
            segments = workflow.midi_sections_for_track(Path(project["midi_path"]), request.track_index)
        except workflow.WorkflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        project["selected_track_index"] = request.track_index
        project["segments"] = segments
        project["last_generation"] = None
        project["midi_vocal_source"] = None
        project["voice_conversion"] = None
        project["midi_mix"] = None
        _save_project(project)
    return _public_midi_project(project)


def _normalize_midi_lyric_lines(
    project: dict[str, Any],
    requested: list[MidiLyricLineRequest],
) -> list[dict[str, Any]]:
    if not requested:
        raise HTTPException(status_code=422, detail="LRC 中没有可用歌词句。")
    duration = float(project["duration"])
    lines: list[dict[str, Any]] = []
    for position, item in enumerate(requested):
        if item.index != position:
            raise HTTPException(status_code=422, detail="歌词句必须按 LRC 中的顺序连续编号。")
        start = float(item.start)
        end = float(item.end)
        if not 0 <= start < end <= duration + 0.02:
            raise HTTPException(status_code=422, detail=f"第 {position + 1} 句的时间范围超出 MIDI 时长。")
        if end - start < 0.3:
            raise HTTPException(status_code=422, detail=f"第 {position + 1} 句的 MIDI 音符区间不足 0.3 秒，请合并相邻短句。")
        if end - start > 44.5:
            raise HTTPException(status_code=422, detail=f"第 {position + 1} 句超过 44.5 秒，请拆分此句。")
        if not item.lyrics.strip():
            raise HTTPException(status_code=422, detail=f"请填写第 {position + 1} 句歌词。")
        lines.append({
            "index": position,
            "start": start,
            "end": min(end, duration),
            "lyrics": item.lyrics.strip(),
        })

    for index, (current, following) in enumerate(zip(lines, lines[1:]), start=1):
        if following["start"] <= current["start"]:
            raise HTTPException(status_code=422, detail="分配后的 MIDI 乐句起点必须按歌词顺序递增。")
        if abs(current["end"] - following["start"]) > 0.02:
            raise HTTPException(status_code=422, detail=f"第 {index} 句的 MIDI 区间应连续接到第 {index + 1} 句。")
        current["end"] = following["start"]
    if abs(lines[-1]["end"] - duration) > 0.02:
        raise HTTPException(status_code=422, detail="最后一句的结束时间必须延伸到 MIDI 末尾。")
    lines[-1]["end"] = duration

    try:
        counts = workflow.midi_note_counts_for_ranges(
            Path(project["midi_path"]),
            int(project.get("selected_track_index", 0)),
            [(line["start"], line["end"]) for line in lines],
        )
    except workflow.WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for line, note_count in zip(lines, counts):
        if not note_count:
            raise HTTPException(status_code=422, detail=f"第 {line['index'] + 1} 句没有分到 MIDI 音符，请检查歌词字数或合并相邻短句。")
        line["note_count"] = int(note_count)
        line["has_notes"] = bool(note_count)
    return lines


@app.post("/api/midi-projects/{project_id}/preview")
def request_midi_line_preview(project_id: str, request: MidiLinePreviewRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _request_midi_line_preview_locked(project_id, request)


def _request_midi_line_preview_locked(project_id: str, request: MidiLinePreviewRequest) -> dict[str, Any]:
    project = _load_project(project_id)
    _check_engine(project, request)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    start, end = float(request.start), float(request.end)
    if not 0 <= start < end <= float(project["duration"]) + 0.02:
        raise HTTPException(status_code=422, detail="歌词时间范围必须落在 MIDI 时长内。")
    end = min(end, float(project["duration"]))
    if end - start < 0.3 or end - start > 44.5:
        raise HTTPException(status_code=422, detail="单句试听时长需在 0.3 到 44.5 秒之间。")
    try:
        note_count = workflow.midi_note_counts_for_ranges(
            Path(project["midi_path"]),
            int(project.get("selected_track_index", 0)),
            [(start, end)],
        )[0]
    except workflow.WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not note_count:
        raise HTTPException(status_code=422, detail="这句的 MIDI 音符区间为空，请检查歌词字数或合并相邻短句。")
    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('midi_preview','midi_generate_song','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="当前已有 MIDI 试听或整曲生成任务，请完成后再提交。")
    preview_id = uuid.uuid4().hex
    job_id = _create_job(
        project_id,
        "midi_preview",
        {
            "index": request.index,
            "start": start,
            "end": end,
            "lyrics": request.lyrics.strip(),
            "steps": request.steps,
            "pitch_shift": request.pitch_shift,
            "preview_id": preview_id,
        },
        priority=0,
        label=f"等待 MIDI 第 {request.index + 1} 句歌声试听",
    )
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/midi-projects/{project_id}/previews/{preview_id}")
def midi_line_preview_asset(project_id: str, preview_id: str) -> FileResponse:
    project = _load_project(project_id)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    preview = project.get("midi_line_previews", {}).get(preview_id)
    if not preview:
        raise HTTPException(status_code=404, detail="这句还没有生成歌声试听。")
    root = Path(project["session_dir"]).resolve()
    path = (root / preview["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="试听音频不存在。")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/midi-projects/{project_id}/generate")
def generate_midi_project(project_id: str, request: MidiGenerateRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _generate_midi_project_locked(project_id, request)


def _generate_midi_project_locked(project_id: str, request: MidiGenerateRequest) -> dict[str, Any]:
    project = _load_project(project_id)
    _check_engine(project, request)
    if project.get("workflow_type") != "midi":
        raise HTTPException(status_code=404, detail="找不到这个 MIDI 工程。")
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="MIDI 工程尚未就绪。")
    line_payload: list[dict[str, Any]] | None = None
    lyrics: list[str] | None = None
    if request.lines:
        line_payload = _normalize_midi_lyric_lines(project, request.lines)
        if not any(line["has_notes"] for line in line_payload):
            raise HTTPException(status_code=422, detail="这些歌词句没有分到 MIDI 音符，请检查歌词字数或分句。")
    elif request.lyrics:
        if len(request.lyrics) != len(project["segments"]):
            raise HTTPException(status_code=422, detail="歌词段落数量已变化，请刷新页面后再生成。")
        lyrics = [text.strip() for text in request.lyrics]
        for index, (segment, text) in enumerate(zip(project["segments"], lyrics), start=1):
            if segment.get("has_notes") and not text:
                raise HTTPException(status_code=422, detail=f"第 {index} 段有旋律音符，请填写歌词。")
            if len(text) > 500:
                raise HTTPException(status_code=422, detail=f"第 {index} 段歌词不能超过 500 个字符。")
        if not any(segment.get("has_notes") and text for segment, text in zip(project["segments"], lyrics)):
            raise HTTPException(status_code=422, detail="请至少填写一段歌词。")
    else:
        raise HTTPException(status_code=422, detail="请先导入 LRC 歌词或填写 MIDI 段落歌词。")

    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('midi_preview','midi_generate_song','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="此 MIDI 工程已有生成任务在队列中或正在运行。")

    run_id = uuid.uuid4().hex
    project["render_settings"] = {"steps": request.steps, "pitch_shift": request.pitch_shift}
    project["last_generation"] = None
    project["midi_vocal_source"] = None
    project["voice_conversion"] = None
    if lyrics is not None:
        project["segments"] = [
            {**segment, "edited": lyrics[index]}
            for index, segment in enumerate(project["segments"])
        ]
    _save_project(project)
    if line_payload:
        line_payload = [
            {key: line[key] for key in ("index", "start", "end", "lyrics", "note_count", "has_notes")}
            for line in line_payload
        ]
    job_id = _create_job(
        project_id,
        "midi_generate_song",
        {
            "run_id": run_id,
            "lyrics": lyrics,
            "lines": line_payload,
            "force_regenerate": request.force_regenerate,
            "steps": request.steps,
            "pitch_shift": request.pitch_shift,
        },
        priority=10,
        label=(
            f"等待 LRC 逐句 MIDI 歌声生成 · {sum(bool(item.get('has_notes')) for item in line_payload)} 句"
            if line_payload
            else f"等待 MIDI 歌声生成 · {sum(bool(item.get('has_notes')) for item in project['segments'])} 段"
        ),
    )
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/projects")
async def create_project(
    audio: UploadFile = File(...),
    lrc_file: UploadFile | None = File(default=None),
    pasted_lrc: str = Form(default=""),
    auto_transcribe: bool = Form(default=False),
) -> dict[str, Any]:
    suffix = Path(audio.filename or "song.wav").suffix.lower()
    if suffix not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=415, detail="请上传 WAV、MP3、FLAC 或 OGG 音频。")

    if pasted_lrc.strip():
        lrc_text = pasted_lrc
    elif lrc_file is not None:
        try:
            lrc_text = workflow._decode_lrc(await lrc_file.read())
        except workflow.WorkflowError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        lrc_text = ""
        if not auto_transcribe:
            raise HTTPException(status_code=422, detail="请上传 LRC、粘贴带时间戳的歌词，或启用本地自动识别。")


    project_id = uuid.uuid4().hex
    session_dir = OUTPUT_ROOT / project_id
    session_dir.mkdir(parents=True, exist_ok=True)
    original_path = session_dir / f"original{suffix}"
    uploaded_bytes = 0
    try:
        with original_path.open("wb") as target:
            while chunk := await audio.read(1024 * 1024):
                uploaded_bytes += len(chunk)
                if uploaded_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="单个音频文件不能超过 300 MB。")
                target.write(chunk)
    except Exception:
        original_path.unlink(missing_ok=True)
        try:
            session_dir.rmdir()
        except OSError:
            pass
        raise
    finally:
        await audio.close()

    try:
        duration = float(sf.info(str(original_path)).duration)
    except (OSError, RuntimeError) as exc:
        original_path.unlink(missing_ok=True)
        raise HTTPException(status_code=415, detail="无法读取该音频格式，请尝试转换为 WAV 或 MP3。") from exc
    if duration < 2 or duration > 600:
        original_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="音频时长必须在 2 秒到 10 分钟之间。")
    segments = workflow._parse_lrc(lrc_text, duration) if lrc_text.strip() else []
    if lrc_text.strip() and not segments:
        original_path.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="LRC 中没有有效的时间戳歌词。")

    created_at = _now()
    title = Path(Path(audio.filename or "song.wav").name).stem or "逐句改唱"
    project = {
        "id": project_id,
        "session_dir": str(session_dir),
        "title": title,
        "original_path": str(original_path),
        "sample_rate": 44_100,
        "duration": duration,
        "status": "preparing",
        "segments": segments,
        "created_at": created_at,
        "last_generation": None,
        "latest_previews": {},
    }
    (session_dir / "project.json").write_text(
        json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with _connect() as connection:
        connection.execute(
            "INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
            (project_id, str(session_dir), "preparing", duration, created_at),
        )
    job_id = _create_job(
        project_id,
        "prepare",
        {
            "original_path": str(original_path),
            "lrc_text": lrc_text,
            "created_at": created_at,
            "title": title,
            "auto_transcribe": bool(auto_transcribe and not lrc_text.strip()),
        },
        priority=5,
        label="等待本地识别与人声分离" if auto_transcribe and not lrc_text.strip() else "等待人声分离任务",
    )
    return {"project_id": project_id, "job_id": job_id, "status": "preparing"}


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict[str, Any]:
    project = _load_project(project_id)
    project_row = _project_row(project_id)
    jobs = list_jobs(project_id)
    last_generation = project.get("last_generation")
    return {
        "id": project["id"],
        "singing_engine": project.get("singing_engine", "plus"),
        "status": project_row["status"] if project_row else project["status"],
        "title": project.get("title") or Path(project.get("original_path", "逐句改唱")).stem,
        "duration": project["duration"],
        "segments": project["segments"],
        "lyrics_source": project.get("lyrics_source", "lrc"),
        "render_settings": take_cache.render_settings(project),
        "phrase_count": len(_conversion_ranges(project)),
        "legacy_voice": bool(project.get("legacy_voice")),
        "voice_conversion": _public_conversion(project),
        "created_at": project.get("created_at"),
        "last_generation": (
            {
                "steps": last_generation.get("steps"),
                "pitch_shift": last_generation.get("pitch_shift", 0),
                "accompaniment_volume_percent": last_generation.get("accompaniment_volume_percent", 100),
                "use_full_song_accompaniment": last_generation.get("use_full_song_accompaniment", False),
                "voice_converted": last_generation.get("voice_converted", False),
                "voice_conversion_id": last_generation.get("voice_conversion_id"),
                "changed_lines": last_generation.get("changed_lines"),
                "created_at": last_generation.get("created_at"),
            }
            if last_generation
            else None
        ),
        "vocal_draft": (
            {
                key: project["vocal_draft"].get(key)
                for key in (
                    "generated_only",
                    "run_id",
                    "steps",
                    "pitch_shift",
                    "normalize_vocals",
                    "target_lufs",
                    "denoise_strength",
                    "suggested_accompaniment_volume_percent",
                    "changed_lines",
                    "created_at",
                )
            }
            if project.get("vocal_draft")
            else None
        ),
        "latest_previews": {
            key: {"lyrics": value.get("lyrics", ""), "created_at": value.get("created_at")}
            for key, value in project.get("latest_previews", {}).items()
        },
        "jobs": jobs,
    }


_ENGINE_OUTPUT_FIELDS = (
    "vocal_draft", "last_generation", "voice_conversion", "latest_previews",
    "midi_line_previews", "midi_vocal_source", "midi_mix", "legacy_voice", "render_settings",
)


def _song_inputs(project):
    # A/B comparisons share edits. Only restore a mix if its source is still current.
    rows = [[row.get(key) for key in ("start", "end", "original", "edited", "voice_reference_index")]
            for row in project.get("segments", [])]
    draft = project.get("lrc_draft") or {}
    payload = json.dumps(
        [rows, project.get("selected_track_index"), project.get("midi_accompaniment"),
         draft.get("lines") if draft.get("enabled") else None],
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


@app.put("/api/projects/{project_id}/singing-engine")
def select_singing_engine(project_id: str, request: EngineSelection) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        project = _load_project(project_id)
        if project.get("workflow_type") == "voice" or project.get("status") != "ready":
            raise HTTPException(status_code=409, detail="请在已就绪的改唱或 MIDI 工作区切换歌声引擎。")
        current = project.get("singing_engine", "plus")
        if current != request.engine:
            with _connect() as connection:
                busy = connection.execute(
                    "SELECT 1 FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",
                    (project_id,),
                ).fetchone()
            if busy:
                raise HTTPException(status_code=409, detail="请等当前工作区任务完成后再切换引擎。")
            if request.engine == "soulx" and not model_assets.soulx_model_ready():
                raise HTTPException(status_code=409, detail="请先在设置中安装 SoulX-Singer。")
            if request.engine == "plus" and not model_assets.plus_model_ready():
                raise HTTPException(status_code=409, detail="请先在设置中安装 YingMusic-Singer-Plus。")
            take_cache.remember(project)
            inputs = _song_inputs(project)
            saved = project.setdefault("engine_outputs", {})
            saved[current] = {
                "inputs": inputs,
                "outputs": {k: project.pop(k) for k in _ENGINE_OUTPUT_FIELDS if k in project},
            }
            previous = saved.pop(request.engine, {})
            if previous.get("inputs") == inputs:
                project.update(previous["outputs"])
            elif previous:
                project["render_settings"] = previous["outputs"].get("render_settings", {})
            project["singing_engine"] = request.engine
            _save_project(project)
            _SCHEDULER.release_requested.set()
            _SCHEDULER.wake()
        return _public_midi_project(project) if project.get("workflow_type") == "midi" else get_project(project_id)


@app.get("/api/projects/{project_id}/render-plan")
def render_plan(project_id: str, steps: int = 32, pitch_shift: int = 0) -> dict[str, Any]:
    project = _load_project(project_id)
    return {"reusable": take_cache.reusable_indices(project, steps, pitch_shift, workflow.DEMUCS_SAMPLE_RATE)}


@app.put("/api/projects/{project_id}/draft")
def save_project_lyrics_draft(
    project_id: str, request: LyricsDraftUpdate
) -> dict[str, Any]:
    with _FINAL_MIX_LOCK, _LYRICS_DRAFT_SAVE_LOCK:
        return _save_project_lyrics_draft_locked(project_id, request)


def _save_project_lyrics_draft_locked(
    project_id: str, request: LyricsDraftUpdate
) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") == "midi":
        raise HTTPException(status_code=404, detail="找不到这个改唱工程。")
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能保存歌词草稿。")
    segments = project.get("segments", [])
    if len(request.lyrics) != len(segments):
        raise HTTPException(status_code=409, detail="歌词行数已变化，请刷新工作区后重试。")
    if request.originals is not None and len(request.originals) != len(segments):
        raise HTTPException(status_code=409, detail="原唱歌词行数已变化，请刷新工作区后重试。")
    if request.voice_reference_indices is not None and len(request.voice_reference_indices) != len(segments):
        raise HTTPException(status_code=409, detail="声纹参考行数已变化，请刷新工作区后重试。")
    if any(len(text) > 500 for text in request.lyrics):
        raise HTTPException(status_code=422, detail="单句歌词最多 500 个字符。")
    if request.originals is not None and any(len(text) > 500 for text in request.originals):
        raise HTTPException(status_code=422, detail="单句原唱歌词最多 500 个字符。")
    if request.voice_reference_indices is not None and any(
        index is not None and index >= len(segments)
        for index in request.voice_reference_indices
    ):
        raise HTTPException(status_code=422, detail="声纹参考句索引超出范围。")

    current_revision = int(project.get("draft_revision", 0))
    if request.revision is not None and request.revision < current_revision:
        return {"status": "stale", "revision": current_revision}

    draft_changed = any(
        segment.get("edited", "") != request.lyrics[index]
        or (
            request.originals is not None
            and segment.get("original", "") != request.originals[index]
        )
        or (
            request.voice_reference_indices is not None
            and segment.get("voice_reference_index")
            != request.voice_reference_indices[index]
        )
        for index, segment in enumerate(segments)
    )
    if draft_changed:
        take_cache.remember(project)
    project["segments"] = [
        {
            **segment,
            "edited": request.lyrics[index],
            "original": request.originals[index]
            if request.originals is not None
            else segment.get("original", ""),
            "voice_reference_index": request.voice_reference_indices[index]
            if request.voice_reference_indices is not None
            else segment.get("voice_reference_index"),
        }
        for index, segment in enumerate(segments)
    ]
    final_invalidated = bool(
        draft_changed and (project.get("last_generation") or project.get("vocal_draft") or project.get("voice_conversion"))
    )
    if draft_changed:
        for index, row in enumerate(project["segments"]):
            previews = project.get("latest_previews", {})
            preview = previews.get(str(index))
            if preview and preview.get("signature") != take_cache.key(
                project, row, row["edited"], preview.get("steps"), preview.get("pitch_shift", 0)
            ):
                del previews[str(index)]
        project["last_generation"] = None
        project["vocal_draft"] = None
        project["voice_conversion"] = None
    project["draft_revision"] = max(current_revision + 1, request.revision or 0)
    _save_project(project)
    return {
        "status": "saved",
        "revision": project["draft_revision"],
        "final_invalidated": final_invalidated,
    }


@app.put("/api/projects/{project_id}/lines")
def update_project_lyric_lines(
    project_id: str, request: LyricsLinesUpdate
) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _update_project_lyric_lines_locked(project_id, request)


def _update_project_lyric_lines_locked(project_id: str, request: LyricsLinesUpdate) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("workflow_type") == "midi":
        raise HTTPException(status_code=404, detail="MIDI 填词工作区不能修改歌词时间片段。")
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能增删歌词行。")

    with _connect() as connection:
        busy = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if busy:
        raise HTTPException(status_code=409, detail="请等当前试听或整曲任务结束后再增删歌词行。")

    duration = float(project["duration"])
    lines = sorted(request.lines, key=lambda line: (line.start, line.end))
    segments: list[dict[str, Any]] = []
    previous_end: float | None = None
    for index, line in enumerate(lines, start=1):
        start = float(line.start)
        end = float(line.end)
        if start < 0 or end > duration or end - start < 0.3:
            raise HTTPException(
                status_code=422,
                detail=f"第 {index} 行必须落在音频时长内，且至少有 0.30 秒。",
            )
        if previous_end is not None and start < previous_end - 0.01:
            raise HTTPException(
                status_code=422,
                detail=f"第 {index} 行与前一行时间重叠；请先为新句留出独立时间范围。",
            )
        if line.voice_reference_index is not None and line.voice_reference_index >= len(lines):
            raise HTTPException(status_code=422, detail=f"第 {index} 行的声纹参考句不存在。")
        segments.append(
            {
                "start": start,
                "end": end,
                "original": line.original.strip(),
                "edited": line.edited.strip(),
                "voice_reference_index": line.voice_reference_index,
            }
        )
        previous_end = end

    take_cache.remember(project)
    project["segments"] = segments
    project["latest_previews"] = {}
    final_invalidated = bool(project.get("last_generation") or project.get("vocal_draft") or project.get("voice_conversion"))
    project["last_generation"] = None
    project["vocal_draft"] = None
    project["voice_conversion"] = None
    _save_project(project)
    return {
        "segments": segments,
        "final_invalidated": final_invalidated,
    }


@app.put("/api/projects/{project_id}/timings")
def update_project_timings(project_id: str, request: TimingUpdate) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _update_project_timings_locked(project_id, request)


def _update_project_timings_locked(project_id: str, request: TimingUpdate) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="音轨准备完成后才能调整时间戳。")

    segments = project.get("segments", [])
    if len(request.starts) != len(segments):
        raise HTTPException(status_code=422, detail="时间戳数量必须与歌词句数一致。")
    if request.ends is not None and len(request.ends) != len(segments):
        raise HTTPException(status_code=422, detail="句尾时间数量必须与歌词句数一致。")

    starts = [float(value) for value in request.starts]
    duration = float(project["duration"])
    ends = (
        [float(value) for value in request.ends]
        if request.ends is not None
        else [*starts[1:], duration]
    )
    if any(not 0.0 <= start < duration for start in starts):
        raise HTTPException(status_code=422, detail="每句开始时间必须在音频范围内。")
    if any(right - left < 0.3 for left, right in zip(starts, starts[1:])):
        raise HTTPException(status_code=422, detail="相邻歌词起始时间必须递增，且至少间隔 0.30 秒。")
    if any(end > duration or end - start < 0.3 for start, end in zip(starts, ends)):
        raise HTTPException(status_code=422, detail="每句必须在音频范围内，并且至少保留 0.30 秒。")
    if any(end > next_start + 0.01 for end, next_start in zip(ends, starts[1:])):
        raise HTTPException(status_code=422, detail="歌词片段不能互相重叠；请缩短句尾或后移下一句。")

    changed_indices = [
        index
        for index, (segment, start, end) in enumerate(zip(segments, starts, ends))
        if abs(float(segment["start"]) - start) >= 0.005
        or abs(float(segment["end"]) - end) >= 0.005
    ]
    if not changed_indices:
        return {"starts": starts, "ends": ends, "invalidated_preview_indices": [], "final_invalidated": False}

    with _connect() as connection:
        busy = connection.execute(
            "SELECT kind FROM jobs WHERE project_id=? AND kind IN ('preview','generate_song','generate_line','finalize','postprocess_vocals','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if busy:
        raise HTTPException(status_code=409, detail="请等当前试听或整曲任务完成后再调整时间戳。")

    take_cache.remember(project)
    invalidated_preview_indices = set(changed_indices)
    invalidated_preview_indices.update(
        index for index, segment in enumerate(segments)
        if segment.get("voice_reference_index") in changed_indices
    )

    previews = project.setdefault("latest_previews", {})
    for index in invalidated_preview_indices:
        previews.pop(str(index), None)
    final_invalidated = bool(project.get("last_generation") or project.get("vocal_draft") or project.get("voice_conversion"))
    if final_invalidated:
        project["last_generation"] = None
        project["vocal_draft"] = None
        project["voice_conversion"] = None

    for index in changed_indices:
        segment = segments[index]
        segment["start"] = starts[index]
        segment["end"] = ends[index]
    _save_project(project)
    return {
        "starts": [row["start"] for row in segments],
        "ends": [row["end"] for row in segments],
        "changed_indices": changed_indices,
        "invalidated_preview_indices": sorted(invalidated_preview_indices),
        "final_invalidated": final_invalidated,
    }


@app.get("/api/projects/{project_id}/assets/{asset}")
def project_asset(project_id: str, asset: str) -> FileResponse:
    project = _load_project(project_id)
    if project.get("workflow_type") == "voice":
        source = _conversion_source(project)
        choices = {"voice-source": source[0]} if source else {}
    elif project.get("workflow_type") == "midi":
        choices = {"midi": Path(project["midi_path"])}
        if asset == "midi-vocals" and (source := _conversion_source(project)):
            choices["midi-vocals"] = source[0]
    else:
        choices = {
            "original": Path(project["original_path"]),
            "vocals": Path(project["session_dir"]) / "vocals.wav",
            "accompaniment": Path(project["session_dir"]) / "accompaniment.wav",
        }
        vocal_draft = project.get("vocal_draft") or {}
        if asset == "edited-vocals" and vocal_draft.get("path"):
            vocal_path = Path(vocal_draft["path"]).resolve()
            session_root = Path(project["session_dir"]).resolve()
            if vocal_path.is_relative_to(session_root):
                choices["edited-vocals"] = vocal_path
    if asset == "final" and project.get("last_generation"):
        choices["final"] = Path(project["last_generation"]["path"])
    if asset == "converted-vocals" and _public_conversion(project):
        choices[asset] = _converted_path(project)
    path = choices.get(asset)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="音频文件尚未生成。")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})


@app.get("/api/projects/{project_id}/lines/{index}/preview/original")
def original_line_preview(project_id: str, index: int) -> FileResponse:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="人声分离完成后才能试听原唱。")
    try:
        path = workflow.write_original_preview(project, index)
    except workflow.WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/projects/{project_id}/lines/{index}/preview/generated")
def generated_line_preview(project_id: str, index: int) -> FileResponse:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="人声分离完成后才能试听重唱。")
    if index < 0 or index >= len(project["segments"]):
        raise HTTPException(status_code=404, detail="所选歌词行不存在。")
    preview = project.get("latest_previews", {}).get(str(index))
    if not preview:
        raise HTTPException(status_code=404, detail="这句还没有重唱试听。")
    path = (Path(project["session_dir"]) / "previews" / preview["path"]).resolve()
    if not path.is_relative_to(Path(project["session_dir"]).resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="试听文件不存在。")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/projects/{project_id}/preview")
def request_preview(project_id: str, request: PreviewRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _request_preview_locked(project_id, request)


def _request_preview_locked(project_id: str, request: PreviewRequest) -> dict[str, Any]:
    project = _load_project(project_id)
    _check_engine(project, request)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="人声分离完成后才能试听。")
    if request.index >= len(project["segments"]):
        raise HTTPException(status_code=404, detail="所选歌词行不存在。")
    if not request.lyrics.strip():
        raise HTTPException(status_code=422, detail="重唱歌词不能为空。")
    with _connect() as connection:
        pending = connection.execute(
            "SELECT id,payload_json FROM jobs WHERE project_id=? AND kind='preview' AND status='queued' ORDER BY created_at DESC",
            (project_id,),
        ).fetchall()
        if len(pending) >= 4:
            raise HTTPException(status_code=429, detail="试听队列已满；等前面的试听完成后再试。")
    job_id = _create_job(
        project_id,
        "preview",
        {
            "index": request.index,
            "lyrics": request.lyrics.strip(),
            "steps": request.steps,
            "pitch_shift": request.pitch_shift,
        },
        priority=0,
        label=f"等待试听第 {request.index + 1} 句",
    )
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/projects/{project_id}/preview-aligned")
def request_aligned_preview(project_id: str, request: AlignedPreviewRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _request_aligned_preview_locked(project_id, request)


def _request_aligned_preview_locked(project_id: str, request: AlignedPreviewRequest) -> dict[str, Any]:
    project = _load_project(project_id)
    _check_engine(project, request)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="人声分离完成后才能试听。")
    if request.index >= len(project["segments"]):
        raise HTTPException(status_code=404, detail="所选歌词行不存在。")

    segment = project["segments"][request.index]
    line_start = float(segment["start"])
    line_end = float(segment["end"])
    chunks = [item.model_dump() for item in request.chunks]
    cursor = line_start
    for position, chunk in enumerate(chunks, start=1):
        start = float(chunk["start"])
        end = float(chunk["end"])
        if abs(start - cursor) > 0.02:
            raise HTTPException(status_code=422, detail=f"第 {position} 个分组未与前一段连续。")
        if end - start < 0.3 or end > line_end + 0.02:
            raise HTTPException(status_code=422, detail=f"第 {position} 个分组的时间范围无效。")
        cursor = end
    if abs(cursor - line_end) > 0.02:
        raise HTTPException(status_code=422, detail="分组必须连续覆盖整句，保留当前句子的起止边界。")

    with _connect() as connection:
        pending = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE project_id=? AND kind IN ('preview','aligned_preview') AND status IN ('queued','running')",
            (project_id,),
        ).fetchone()[0]
        if pending >= 4:
            raise HTTPException(status_code=429, detail="试听队列已满；等前面的试听完成后再试。")
    job_id = _create_job(
        project_id,
        "aligned_preview",
        {
            "index": request.index,
            "chunks": chunks,
            "steps": request.steps,
            "pitch_shift": request.pitch_shift,
        },
        priority=0,
        label=f"等待按音节分组试听第 {request.index + 1} 句",
    )
    return {"job_id": job_id, "status": "queued"}


@app.post("/api/projects/{project_id}/generate")
def request_song_generation(project_id: str, request: GenerateRequest) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _request_song_generation_locked(project_id, request)


def _request_song_generation_locked(
    project_id: str, request: GenerateRequest
) -> dict[str, Any]:
    project = _load_project(project_id)
    _check_engine(project, request)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="人声分离完成后才能生成整曲。")
    if not request.lines:
        raise HTTPException(status_code=422, detail="请先提供歌词行。")
    indexes = [line.index for line in request.lines]
    if len(indexes) != len(set(indexes)):
        raise HTTPException(status_code=422, detail="歌词行索引重复。")
    if any(index >= len(project["segments"]) for index in indexes):
        raise HTTPException(status_code=422, detail="歌词行索引超出范围。")
    takes = []
    for line in request.lines:
        lyrics = line.text.strip()
        if not lyrics:
            if project["segments"][line.index]["original"].strip():
                raise HTTPException(status_code=422, detail=f"第 {line.index + 1} 句重唱歌词不能为空。")
            continue
        takes.append({"index": line.index, "lyrics": lyrics})
    if not takes:
        raise HTTPException(status_code=422, detail="请先填写要重唱的歌词。")
    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('generate_song','postprocess_vocals','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="这个项目已有整曲任务在队列中或正在生成。")

    run_id = uuid.uuid4().hex
    run_dir = Path(project["session_dir"]) / "generations" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    take_cache.remember(project)
    pending = []
    for item in takes:
        index = item["index"]
        row = project["segments"][index]
        signature = take_cache.key(project, row, item["lyrics"], request.steps, request.pitch_shift)
        item.update(signature=signature, start=row["start"], end=row["end"])
        if request.force_regenerate or not take_cache.reuse(
            project, signature, run_dir / f"line_{index + 1:04d}.npy",
            take_cache.rewrite_frames(row, workflow.DEMUCS_SAMPLE_RATE),
        ):
            pending.append(item)
    reused = len(takes) - len(pending)
    manifest = {
        "run_id": run_id,
        "singing_engine": project.get("singing_engine", "plus"),
        "reused_lines": reused,
        "steps": request.steps,
        "pitch_shift": request.pitch_shift,
        "accompaniment_volume_percent": request.accompaniment_volume_percent,
        "normalize_vocals": request.normalize_vocals,
        "target_lufs": request.target_lufs,
        "denoise_strength": request.denoise_strength,
        # Existing manifests and clients use "changed" for the list of takes.
        "changed": takes,
    }
    (run_dir / "request.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for line in request.lines:
        project["segments"][line.index]["edited"] = line.text
    project["render_settings"].update(
        steps=request.steps, pitch_shift=request.pitch_shift, normalize_vocals=request.normalize_vocals,
        target_lufs=request.target_lufs, denoise_strength=request.denoise_strength,
        accompaniment_volume_percent=request.accompaniment_volume_percent,
    )
    project["vocal_draft"] = None
    project["last_generation"] = None
    project["voice_conversion"] = None
    _save_project(project)

    # Publish the whole batch together. Completion checks count the child
    # jobs, so the worker must never see only the first part of the song.
    with _connect() as connection:
        parent_id = _insert_job(
            connection, project_id, "generate_song", manifest, queueable=False,
            label=f"待重唱 {len(pending)} 句 · 复用 {reused} 句" if pending else f"等待拼接 {reused} 句",
        )
        if not pending:
            _insert_job(connection, project_id, "finalize", {"run_id": run_id},
                        parent_id=parent_id, priority=12, label="正在拼接已有唱句")
        for position, item in enumerate(pending, start=1):
            _insert_job(
                connection, project_id, "generate_line",
                {
                    "run_id": run_id,
                    "index": item["index"],
                    "signature": item["signature"],
                    "lyrics": item["lyrics"],
                    "steps": request.steps,
                    "pitch_shift": request.pitch_shift,
                    "position": position,
                    "total": len(pending),
                },
                parent_id=parent_id,
                label=f"等待第 {item['index'] + 1} 句",
            )
    _SCHEDULER.wake()
    return {"job_id": parent_id, "status": "queued", "changed_lines": len(pending),
            "reused_lines": reused, "total_lines": len(takes)}


@app.post("/api/projects/{project_id}/vocal-draft/postprocess")
def request_vocal_postprocess(
    project_id: str, request: VocalPostprocessRequest
) -> dict[str, str]:
    with _FINAL_MIX_LOCK:
        return _request_vocal_postprocess_locked(project_id, request)


def _request_vocal_postprocess_locked(
    project_id: str, request: VocalPostprocessRequest
) -> dict[str, str]:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能处理改词人声。")
    if project.get("legacy_voice"):
        raise HTTPException(status_code=409, detail="旧版人声使用了外部歌手，请先重新生成原唱人声。")
    draft = project.get("vocal_draft") or {}
    if not draft:
        raise HTTPException(status_code=409, detail="请先生成改词人声版。")
    run_id = str(draft.get("run_id", ""))
    run_dir = (_project_dir(project_id) / "generations" / run_id).resolve()
    raw_path = Path(draft.get("raw_path", "")).resolve()
    if not run_id or raw_path.parent != run_dir or not raw_path.is_file():
        raise HTTPException(status_code=409, detail="原始改词人声文件不存在，无法重新处理。")
    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('generate_song','generate_line','finalize','postprocess_vocals','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="请等待当前人声任务完成后再调整后处理。")

    # Keep the current mix available until the replacement stem succeeds.
    job_id = _create_job(
        project_id,
        "postprocess_vocals",
        {
            "run_id": run_id,
            "normalize_vocals": request.normalize_vocals,
            "target_lufs": request.target_lufs,
            "denoise_strength": request.denoise_strength,
        },
        priority=12,
        label="等待改词人声后处理",
    )
    return {"job_id": job_id, "status": "queued"}


def _mix_vocal_draft(project_id: str, accompaniment_volume_percent: int, use_converted: bool = False,
                     previous_conversion: dict[str, Any] | None = None,
                     use_full_song_accompaniment: bool = False) -> dict[str, Any]:
    with _FINAL_MIX_LOCK:
        return _mix_vocal_draft_locked(project_id, accompaniment_volume_percent, use_converted, previous_conversion,
                                       use_full_song_accompaniment)


def _mix_vocal_draft_locked(project_id: str, accompaniment_volume_percent: int, use_converted: bool = False,
                            previous_conversion: dict[str, Any] | None = None,
                            use_full_song_accompaniment: bool = False) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能合成整曲。")
    if project.get("legacy_voice"):
        raise HTTPException(status_code=409, detail="旧版人声使用了外部歌手，请先重新生成原唱人声。")
    draft = project.get("vocal_draft") or {}
    if draft and not draft.get("generated_only"):
        raise HTTPException(status_code=409, detail="旧版人声含有原唱，请先按时间轴重新拼接人声。")
    if not draft and not (use_converted and _public_conversion(project)):
        raise HTTPException(status_code=409, detail="请先生成并试听改词人声版。")
    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('generate_song','generate_line','finalize','postprocess_vocals','voice_conversion') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="请等待改词人声处理完成后再合成。")

    if use_converted and previous_conversion:
        vocal_path = Path(previous_conversion.get("converted_vocals_path", "")).resolve()
    else:
        vocal_path = _converted_path(project) if use_converted else Path(draft.get("path", "")).resolve()
    session_root = _project_dir(project_id).resolve()
    if not vocal_path.is_relative_to(session_root) or not vocal_path.is_file():
        raise HTTPException(status_code=404, detail="改词人声试听文件不存在。")
    draft_run_id = draft.get("run_id")
    draft_created_at = draft.get("created_at")
    output_name = f"yingmusic_edited_song_mix_{accompaniment_volume_percent}_{uuid.uuid4().hex[:8]}.wav"
    with _FINAL_MIX_LOCK:
        output_path = workflow.mix_vocal_stem(
            project,
            vocal_path,
            accompaniment_volume_percent,
            output_name,
            use_full_song_accompaniment=use_full_song_accompaniment,
        )

    latest_project = _load_project(project_id)
    latest_draft = latest_project.get("vocal_draft") or {}
    if latest_draft.get("run_id") != draft_run_id or latest_draft.get("created_at") != draft_created_at:
        output_path.unlink(missing_ok=True)
        raise HTTPException(status_code=409, detail="改词人声版已更新，请试听最新版本后再合成。")
    last_generation = {
        "path": str(output_path),
        "run_id": draft_run_id,
        "steps": int(draft.get("steps", 32)),
        "pitch_shift": int(draft.get("pitch_shift", 0)),
        "accompaniment_volume_percent": int(accompaniment_volume_percent),
        "use_full_song_accompaniment": use_full_song_accompaniment,
        "normalize_vocals": bool(draft.get("normalize_vocals", False)),
        "target_lufs": float(draft.get("target_lufs", -18.0)),
        "denoise_strength": int(draft.get("denoise_strength", 0)),
        "voice_converted": use_converted,
        "voice_conversion_id": ((previous_conversion.get("voice_conversion_id") if previous_conversion else
                                 (project.get("voice_conversion") or {}).get("id")) if use_converted else None),
        "converted_vocals_path": str(vocal_path) if use_converted else None,
        "changed_lines": int(draft.get("changed_lines", 0)),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
    }
    latest_project["last_generation"] = last_generation
    _save_project(latest_project)
    return {
        "last_generation": {
            key: last_generation[key]
            for key in (
                "steps",
                "pitch_shift",
                "accompaniment_volume_percent",
                "use_full_song_accompaniment",
                "normalize_vocals",
                "target_lufs",
                "denoise_strength",
                "voice_converted", "voice_conversion_id",
                "changed_lines",
                "created_at",
            )
        }
    }


@app.post("/api/projects/{project_id}/vocal-draft/mix")
def mix_vocal_draft(
    project_id: str, request: VocalMixRequest
) -> dict[str, Any]:
    return _mix_vocal_draft(project_id, request.accompaniment_volume_percent, request.use_converted,
                            use_full_song_accompaniment=request.use_full_song_accompaniment)


@app.post("/api/projects/{project_id}/remix")
def remix_generated_song(project_id: str, request: RemixRequest) -> dict[str, Any]:
    project = _load_project(project_id)
    if project.get("status") != "ready":
        raise HTTPException(status_code=409, detail="工作区准备完成后才能重新混音。")
    generation = project.get("last_generation")
    if not generation:
        raise HTTPException(status_code=409, detail="当前工作区还没有可重新混音的整曲。")
    full_song = (request.use_full_song_accompaniment if request.use_full_song_accompaniment is not None
                 else bool(generation.get("use_full_song_accompaniment", False)))
    if project.get("legacy_voice"):
        raise HTTPException(status_code=409, detail="旧版人声使用了外部歌手，请先重新生成原唱人声。")
    if project.get("vocal_draft") or generation.get("converted_vocals_path"):
        return _mix_vocal_draft(project_id, request.accompaniment_volume_percent, bool(generation.get("voice_converted")),
                                generation if generation.get("converted_vocals_path") else None, full_song)

    with _connect() as connection:
        active = connection.execute(
            "SELECT id FROM jobs WHERE project_id=? AND kind IN ('generate_song','generate_line','finalize') AND status IN ('queued','running') LIMIT 1",
            (project_id,),
        ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="请等当前整曲任务完成后再调整伴奏音量。")

    output_root = (Path(project["session_dir"]).resolve() / "generations").resolve()
    previous_path = Path(generation.get("path", "")).resolve()
    run_dir = previous_path.parent
    if run_dir.parent != output_root or not run_dir.is_dir() or previous_path.parent != run_dir:
        raise HTTPException(status_code=409, detail="找不到这首整曲对应的重唱片段，无法重新混音。")
    manifest_path = run_dir / "request.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        changed = manifest.get("changed")
        if not isinstance(changed, list) or not changed:
            raise ValueError("missing generated line manifest")
        for line in changed:
            index = int(line["index"])
            if index < 0 or index >= len(project.get("segments", [])):
                raise ValueError("line index outside current project")
            if not (run_dir / f"line_{index + 1:04d}.npy").is_file():
                raise ValueError("generated line audio missing")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=409, detail="重唱片段不完整，无法重新混音。") from exc

    volume = request.accompaniment_volume_percent
    output_name = f"yingmusic_edited_song_mix_{volume}_{uuid.uuid4().hex}.wav"
    with _FINAL_MIX_LOCK:
        output_path = workflow.finalize_song(
            project,
            run_dir,
            changed,
            volume,
            output_name,
            use_full_song_accompaniment=full_song,
        )

    with _LYRICS_DRAFT_SAVE_LOCK:
        latest_project = _load_project(project_id)
        latest_generation = latest_project.get("last_generation")
        if not latest_generation or Path(latest_generation.get("path", "")).resolve() != previous_path:
            output_path.unlink(missing_ok=True)
            raise HTTPException(status_code=409, detail="整曲版本已变化，请刷新后再调整伴奏音量。")
        latest_generation.update({
            "path": str(output_path),
            "run_id": manifest.get("run_id") or run_dir.name,
            "accompaniment_volume_percent": volume,
            "use_full_song_accompaniment": full_song,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        })
        _save_project(latest_project)
    return {
        "last_generation": {
            "steps": latest_generation.get("steps"),
            "pitch_shift": latest_generation.get("pitch_shift", 0),
            "accompaniment_volume_percent": volume,
            "use_full_song_accompaniment": full_song,
            "changed_lines": latest_generation.get("changed_lines"),
            "created_at": latest_generation["created_at"],
        }
    }


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _get_job(job_id)
    if not job or job["parent_id"]:
        raise HTTPException(status_code=404, detail="找不到任务。")
    return job


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str) -> StreamingResponse:
    job = _get_job(job_id)
    if not job or job["parent_id"]:
        raise HTTPException(status_code=404, detail="找不到任务。")

    async def stream_events():
        previous = None
        while True:
            snapshot = await asyncio.to_thread(_get_job, job_id)
            if snapshot is None:
                yield "event: error\ndata: {\"message\":\"任务已不存在\"}\n\n"
                return
            encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
            if encoded != previous:
                yield f"data: {encoded}\n\n"
                previous = encoded
            else:
                yield ": keep-alive\n\n"
            if snapshot["status"] in TERMINAL_STATES:
                return
            await asyncio.sleep(0.7)

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/projects/{project_id}/jobs")
def list_jobs(project_id: str) -> list[dict[str, Any]]:
    if not _project_row(project_id):
        raise HTTPException(status_code=404, detail="找不到这个项目。")
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE project_id=? AND parent_id IS NULL ORDER BY created_at DESC LIMIT 30",
            (project_id,),
        ).fetchall()
    return [_job_dict(row) for row in rows]


@app.get("/api/queue")
def queue_snapshot() -> list[dict[str, Any]]:
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE parent_id IS NULL ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, created_at DESC LIMIT 12"
        ).fetchall()
    return [_job_dict(row) for row in rows]


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    job = _get_job(job_id)
    if not job or job["parent_id"]:
        raise HTTPException(status_code=404, detail="找不到任务。")
    if job["status"] in TERMINAL_STATES:
        return job
    if job["kind"] == "generate_song":
        _update_job(job_id, cancel_requested=True)
        if job["status"] == "queued":
            with _connect() as connection:
                connection.execute(
                    "UPDATE jobs SET status='canceled',label='已取消',updated_at=? WHERE parent_id=? AND queueable=1 AND status='queued'",
                    (_now(), job_id),
                )
            _update_job(job_id, status="canceled", progress=1.0, label="整曲任务已取消", cancel_requested=True)
        else:
            _update_job(job_id, cancel_requested=True, label="将在当前句完成后停止")
    elif job["status"] == "queued":
        _update_job(job_id, status="canceled", progress=1.0, label="任务已取消")
    else:
        _update_job(job_id, cancel_requested=True, label="将在当前推理完成后停止")
    return _get_job(job_id) or job


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def frontend_root() -> Response:
    index = FRONTEND_DIST / "index.html"
    if not index.is_file():
        return HTMLResponse(
            "<h1>Song of Theseus 前端尚未构建</h1><p>请在 frontend 目录执行 npm install 和 npm run build。</p>",
            status_code=503,
        )
    return FileResponse(index)


@app.get("/{path:path}", include_in_schema=False)
def frontend_files(path: str) -> FileResponse:
    if path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found.")
    dist = FRONTEND_DIST.resolve()
    candidate = (dist / path).resolve()
    if candidate.is_relative_to(dist) and candidate.is_file():
        return FileResponse(candidate)
    index = dist / "index.html"
    if index.is_file():
        return FileResponse(index)
    raise HTTPException(status_code=404, detail="Frontend has not been built.")


def run_server() -> None:
    host = os.environ.get("YINGSTUDIO_HOST", "0.0.0.0")
    port = int(os.environ.get("YINGSTUDIO_PORT", "23253"))
    uvicorn.run(app, host=host, port=port, workers=1, log_level="info")

