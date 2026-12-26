"""Regression coverage for the generated-only rewrite timeline."""

import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import server
import workflow


RATE = workflow.DEMUCS_SAMPLE_RATE


class RewriteQueueTests(unittest.TestCase):
    def test_same_lyrics_are_rendered_with_and_without_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identifier = "e" * 32
            folder = root / "sessions" / identifier
            folder.mkdir(parents=True)
            original = folder / "vocals.wav"
            sf.write(original, np.full((RATE * 3, 2), -0.5), RATE)
            project = {
                "id": identifier, "session_dir": str(folder), "status": "ready", "duration": 3,
                "original_path": str(original), "vocals_path": str(original),
                "prompt_path": str(original), "prompt_text": "one",
                "segments": [
                    {"start": i + 0.25, "end": i + 0.75, "original": word, "edited": word}
                    for i, word in enumerate(("one", "two", "three"))
                ],
            }
            self.assertIsNone(server._conversion_source(project))
            with (
                patch.object(server, "OUTPUT_ROOT", folder.parent),
                patch.object(server, "DATABASE_PATH", root / "test.sqlite3"),
                patch.object(workflow, "release_inference_gpu"),
                patch.object(workflow, "_run_plus_inference") as inference,
                TestClient(server.app) as client,
            ):
                server._save_project(project)
                with server._connect() as connection:
                    connection.execute(
                        "INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                        (identifier, str(folder), "ready", 3, server._now()),
                    )
                url = f"/api/projects/{identifier}"
                for middle in ("two", "replacement"):
                    with self.subTest(middle=middle):
                        words = ["one", middle, "three"]
                        changed = [0, 1, 2] if middle == "two" else [1]
                        inference.reset_mock()
                        inference.side_effect = [np.full((RATE // 2, 2), (i + 1) / 8) for i in changed]
                        result = client.post(f"{url}/generate", json={
                            "lines": [{"index": i, "text": word} for i, word in enumerate(words)],
                            "normalize_vocals": False,
                        })
                        self.assertEqual(result.status_code, 200, result.text)
                        self.assertEqual(result.json()["changed_lines"], len(changed))
                        self.assertEqual(result.json()["reused_lines"], 3 - len(changed))
                        deadline = time.monotonic() + 10
                        while True:
                            job = server._get_job(result.json()["job_id"])
                            if job["status"] in server.TERMINAL_STATES or time.monotonic() >= deadline:
                                break
                            time.sleep(0.05)
                        self.assertEqual(job["status"], "succeeded", job)
                        self.assertEqual((job["lines_done"], job["line_count"]), (len(changed), len(changed)))
                        self.assertEqual([call.args[2] for call in inference.call_args_list], [words[i] for i in changed])
                        saved = server._load_project(identifier)
                        self.assertEqual(saved["vocal_draft"]["changed_lines"], 3)
                        self.assertEqual(server._conversion_source(saved)[0], Path(saved["vocal_draft"]["path"]))
                        stem = client.get(f"{url}/assets/edited-vocals")
                        self.assertEqual(stem.status_code, 200)
                        rendered, rate = sf.read(io.BytesIO(stem.content), always_2d=True)
                        self.assertEqual(rate, RATE)
                        expected = np.zeros((RATE * 3, 2))
                        for i in range(3):
                            start = i * RATE + RATE // 4
                            expected[start:start + RATE // 2] = (i + 1) / 8
                        np.testing.assert_array_equal(rendered, expected)


class GeneratedStemTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run = self.root / "generations" / "test"
        self.run.mkdir(parents=True)
        self.project = {
            "session_dir": str(self.root), "duration": 3,
            "segments": [
                {"start": 0.25, "end": 0.75},
                {"start": 1.0, "end": 1.5},
                {"start": 2.0, "end": 2.5},
            ],
        }
        self.changed = [{"index": i, **self.project["segments"][i]} for i in (2, 0)]
        np.save(self.run / "line_0001.npy", np.tile([0.125, 0.25], (RATE // 2, 1)))
        np.save(self.run / "line_0003.npy", np.full(RATE // 2, -0.25))

    def test_only_generated_samples_including_edges(self):
        path = workflow.assemble_vocal_stem(self.project, self.run, self.changed)
        samples, rate = sf.read(path, always_2d=True)
        self.assertEqual(rate, RATE)
        expected = np.zeros((RATE * 3, 2))
        expected[RATE // 4:3 * RATE // 4] = [0.125, 0.25]
        expected[2 * RATE:5 * RATE // 2] = -0.25
        np.testing.assert_array_equal(samples, expected)
        processed = workflow.postprocess_vocal_stem(
            path, self.run, self.changed, normalize_vocals=True, target_lufs=-18,
            denoise_strength=50, output_name="processed.wav",
        )
        audio, _ = sf.read(processed, always_2d=True)
        self.assertFalse(np.any(audio[expected == 0]))

    def test_short_takes_leave_silence_and_long_takes_do_not_overrun(self):
        np.save(self.run / "line_0001.npy", np.full((100, 1), 0.25))
        np.save(self.run / "line_0003.npy", np.full((RATE, 2), 0.5))
        samples, _ = sf.read(workflow.assemble_vocal_stem(self.project, self.run, self.changed))
        self.assertFalse(np.any(samples[RATE // 4 + 100:2 * RATE]))
        self.assertFalse(np.any(samples[5 * RATE // 2:]))

    def test_overlap_blends_only_generated_voices(self):
        self.project["segments"][2] = {"start": 0.74, "end": 1.24}
        samples, _ = sf.read(workflow.assemble_vocal_stem(self.project, self.run, self.changed))
        overlap = samples[int(0.74 * RATE):int(0.75 * RATE), 0]
        self.assertTrue(np.all(np.diff(overlap) < 0))
        self.assertTrue(np.all((overlap > -0.25) & (overlap < 0.125)))
        self.assertEqual(samples[int(0.75 * RATE), 0], -0.25)

    def test_legacy_draft_is_reassembled_from_individual_takes(self):
        old = self.run / "old.wav"
        sf.write(old, np.full((3 * RATE, 2), 0.5), RATE)
        self.project["vocal_draft"] = {"run_id": "test", "raw_path": str(old), "path": str(old)}
        self.project["voice_conversion"] = {"source_version": str(old), "path": str(old)}
        self.assertIsNone(server._conversion_source(self.project))
        (self.run / "request.json").write_text(json.dumps({"changed": self.changed}), encoding="utf-8")
        task = {"id": "job", "project_id": "test", "payload": {
            "run_id": "test", "normalize_vocals": False, "target_lufs": -18, "denoise_strength": 0,
        }}
        with patch.object(server, "_load_project", return_value=self.project), \
                patch.object(server, "_project_dir", return_value=self.root), \
                patch.object(server, "_get_job", return_value={}), patch.object(server, "_update_job"):
            server.TaskScheduler()._postprocess_vocals(task)
        saved = json.loads((self.root / "project.json").read_text(encoding="utf-8"))
        self.assertTrue(saved["vocal_draft"]["generated_only"])
        self.assertIsNone(saved["voice_conversion"])
        for key in ("raw_path", "path"):
            samples, _ = sf.read(saved["vocal_draft"][key])
            self.assertFalse(np.any(samples[3 * RATE // 4:2 * RATE]))
        self.assertTrue(np.all(sf.read(old)[0] == 0.5))


if __name__ == "__main__":
    unittest.main()
