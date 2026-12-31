"""Use an isolated scheduler and synthetic clips for incremental render tests."""

import json
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import server
import svc_runner
import workflow

RATE = workflow.DEMUCS_SAMPLE_RATE


class IncrementalRenderTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.id = "f" * 32
        self.url = f"/api/projects/{self.id}"
        folder = root / "sessions" / self.id
        folder.mkdir(parents=True)
        self.folder = folder
        original = folder / "vocals.wav"
        sf.write(original, np.full((3 * RATE, 2), -0.25), RATE)
        run = folder / "generations" / "legacy"
        run.mkdir(parents=True)
        self.words = ["first", "second", "third"]
        rows = [{"start": i + .25, "end": i + .75, "original": word, "edited": word}
                for i, word in enumerate(self.words)]
        self.project = {
            "id": self.id, "session_dir": str(folder), "status": "ready", "duration": 3, "segments": rows,
            "original_path": str(original), "vocals_path": str(original), "accompaniment_path": str(original),
            "prompt_path": str(original), "prompt_text": "test",
            "vocal_draft": {"run_id": "legacy", "steps": 64, "pitch_shift": 0, "generated_only": True,
                            "path": str(run / "draft.wav"), "normalize_vocals": False},
        }
        for i in range(3):
            np.save(run / f"line_{i + 1:04d}.npy", np.full((RATE // 2, 2), (i + 1) / 8, np.float32))
        (run / "request.json").write_text(json.dumps({
            "changed": [{"index": i, "lyrics": word} for i, word in enumerate(self.words)]
        }), encoding="utf-8")
        stack.enter_context(patch.object(server, "OUTPUT_ROOT", folder.parent))
        stack.enter_context(patch.object(server, "DATABASE_PATH", root / "test.sqlite3"))
        stack.enter_context(patch.object(workflow, "release_inference_gpu"))
        self.infer = stack.enter_context(patch.object(workflow, "_run_plus_inference",
            return_value=np.full((RATE * 2, 2), 0.5, np.float32)))
        self.client = stack.enter_context(TestClient(server.app))
        server._save_project(self.project)
        with server._connect() as connection:
            connection.execute("INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                               (self.id, str(folder), "ready", 3, server._now()))

    def submit(self, url, data):
        response = self.client.post(url, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = server._get_job(response.json()["job_id"])
            if job["status"] in server.TERMINAL_STATES:
                break
            time.sleep(.03)
        self.assertEqual(job["status"], "succeeded", job)
        return response.json()

    def generate(self, count, **options):
        result = self.submit(self.url + "/generate", {
            "lines": [{"index": i, "text": word} for i, word in enumerate(self.words)],
            "steps": 64, "normalize_vocals": False, **options,
        })
        self.assertEqual((result["changed_lines"], result["reused_lines"]), (count, len(self.words) - count))
        return server._load_project(self.id)

    def plan(self, steps=64):
        return self.client.get(self.url + f"/render-plan?steps={steps}").json()["reusable"]

    def test_preview_uses_dry_audio_and_all_cache_hits_skip_inference(self):
        self.assertEqual(self.plan(), [0, 1, 2])
        self.words[1] = "edited"
        self.assertEqual(self.client.put(self.url + "/draft", json={"lyrics": self.words}).status_code, 200)
        self.assertEqual(self.client.get(self.url).json()["render_settings"]["steps"], 64)
        self.assertEqual(self.plan(), [0, 2])
        self.submit(self.url + "/preview", {"index": 1, "lyrics": "edited", "steps": 64})
        self.assertEqual(self.plan(), [0, 1, 2])
        self.assertEqual(self.plan(32), [])
        saved = self.generate(0)
        waveform, _ = sf.read(saved["vocal_draft"]["path"])
        self.assertEqual(waveform[RATE + RATE // 2, 0], 0.5)
        self.assertEqual(waveform[RATE // 2, 0], 0.125)
        self.assertEqual(waveform[2 * RATE + RATE // 2, 0], 0.375)
        self.generate(0, denoise_strength=10)
        self.assertEqual(self.infer.call_count, 1)
        self.generate(3, force_regenerate=True)
        self.assertEqual(self.infer.call_count, 4)
        self.assertEqual(sf.read(saved["vocal_draft"]["path"])[0][RATE // 2, 0], 0.125)

    def test_timing_and_reference_changes_and_missing_files(self):
        result = self.client.put(self.url + "/timings", json={
            "starts": [.25, 1.05, 2.25], "ends": [.75, 1.8, 2.75],
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.plan(), [0, 2])
        saved = self.generate(1)
        self.assertEqual([call.args[2] for call in self.infer.call_args_list], ["second"])
        self.assertEqual(server._conversion_ranges(saved)[1], (int(1.05 * RATE), int(1.8 * RATE)))
        self.assertEqual(self.client.get(self.url).json()["phrase_count"], 3)
        self.client.put(self.url + "/draft", json={"lyrics": self.words, "voice_reference_indices": [1, None, None]})
        self.assertEqual(self.plan(), [1, 2])
        self.generate(1)
        self.client.put(self.url + "/timings", json={"starts": [.25, 1.1, 2.25], "ends": [.75, 1.8, 2.75]})
        self.assertEqual(self.plan(), [2])
        saved = self.generate(2)
        run = self.folder / "generations" / saved["vocal_draft"]["run_id"]
        signature = json.loads((run / "request.json").read_text(encoding="utf-8"))["changed"][0]["signature"]
        (run.parent / ".takes" / f"{signature}.npy").unlink()
        self.assertEqual(self.plan(), [1, 2])
        self.generate(1)

    def test_old_plus_selection_cannot_leak_into_rewrites(self):
        profile_audio = self.folder / "voice_profile_external.wav"
        sf.write(profile_audio, np.full((RATE, 2), 0.75), RATE)
        self.project.update(
            source_prompt_path=self.project["vocals_path"], source_prompt_text="original",
            prompt_path=str(profile_audio), prompt_text="external",
            singer_profile={"id": "external", "name": "old"},
            latest_previews={"0": {"lyrics": "old"}},
            last_generation={"path": str(profile_audio), "steps": 64},
        )
        server._save_project(self.project)
        before = (self.folder / "project.json").read_bytes()
        response = self.client.get(self.url).json()
        self.assertTrue(response["legacy_voice"])
        self.assertNotIn("singer_profile", response)
        self.assertFalse(response["latest_previews"])
        self.assertEqual(self.plan(), [])
        self.assertEqual(self.client.get(self.url + "/assets/final").status_code, 200)
        self.assertEqual((self.folder / "project.json").read_bytes(), before)
        self.assertEqual(self.client.post(self.url + "/vocal-draft/mix", json={
            "accompaniment_volume_percent": 100,
        }).status_code, 409)
        self.assertIn(self.client.put(self.url + "/singer", json={"singer_id": "external"}).status_code, (404, 405))
        self.submit(self.url + "/preview", {"index": 0, "lyrics": "first", "steps": 64})
        saved = self.generate(2)
        self.assertFalse(saved.get("legacy_voice"))
        self.assertNotIn("singer_profile", saved)
        self.assertEqual([call.kwargs["ref_text"] for call in self.infer.call_args_list], self.words)
        for call in self.infer.call_args_list:
            ref = call.kwargs["ref_audio_path"]
            self.assertEqual(ref.parent, self.folder / "voice_references")
            self.assertAlmostEqual(float(sf.read(ref)[0].mean()), -0.25, places=4)
        self.assertEqual(self.plan(), [0, 1, 2])
        self.assertTrue(profile_audio.is_file())

    def test_short_reference_uses_song_fallback_and_never_external_audio(self):
        self.project.update(source_prompt_path=self.project["vocals_path"], source_prompt_text="original",
                            prompt_path="voice_profile_external.wav", prompt_text="external",
                            singer_profile={"id": "external"})
        self.project["segments"][0]["end"] = .35
        self.assertEqual(workflow._line_voice_reference(self.project, 0),
                         (Path(self.project["vocals_path"]), "original"))
        self.project["segments"][0]["voice_reference_index"] = 2
        self.assertEqual(workflow._line_voice_reference(self.project, 0)[1], "third")
        self.project.pop("source_prompt_path")
        self.project["segments"][0]["voice_reference_index"] = None
        with self.assertRaises(workflow.WorkflowError):
            workflow._line_voice_reference(self.project, 0)

    @patch.object(server.model_assets, "plus_model_ready", return_value=True)
    @patch.object(server.model_assets, "soulx_model_ready", return_value=True)
    def test_engine_round_trip_preserves_takes_and_checks_edits(self, soulx, plus):
        url = self.url + "/singing-engine"
        self.assertEqual(self.client.get(self.url).json()["singing_engine"], "plus")
        first = self.client.put(url, json={"engine": "soulx"}).json()
        self.assertEqual(first["singing_engine"], "soulx")
        self.assertIsNone(first["vocal_draft"])
        self.assertEqual(self.plan(), [])
        self.assertEqual(self.client.post(self.url + "/preview", json={
            "index": 1, "lyrics": "second", "singing_engine": "plus",
        }).status_code, 409)
        with patch.object(workflow, "_run_soulx_inference",
                          return_value=np.full((RATE // 2, 2), 0.35, np.float32)) as infer:
            self.submit(self.url + "/preview", {"index": 1, "lyrics": "second", "steps": 64})
            self.assertEqual(infer.call_args.kwargs["reference_text"], "second")
            self.assertEqual(self.plan(), [1])
            new = self.generate(2, singing_engine="soulx")
            self.assertEqual(infer.call_count, 3)
        self.infer.assert_not_called()
        previous = self.client.put(url, json={"engine": "plus"}).json()
        self.assertEqual(previous["vocal_draft"]["run_id"], "legacy")
        self.assertFalse(previous["latest_previews"])
        self.assertEqual(self.plan(), [0, 1, 2])
        restored = self.client.put(url, json={"engine": "soulx"}).json()
        self.assertEqual(restored["vocal_draft"]["run_id"], new["vocal_draft"]["run_id"])
        self.assertEqual(self.client.get(self.url + "/lines/1/preview/generated").status_code, 200)
        self.words[1] = "changed"
        self.client.put(self.url + "/draft", json={"lyrics": self.words})
        changed = self.client.put(url, json={"engine": "plus"}).json()
        self.assertIsNone(changed["vocal_draft"])
        self.assertEqual(self.plan(), [0, 2])

    def test_switch_rejects_uninstalled_engine_and_pending_jobs(self):
        url = self.url + "/singing-engine"
        with patch.object(server.model_assets, "soulx_model_ready", return_value=False):
            self.assertEqual(self.client.put(url, json={"engine": "soulx"}).status_code, 409)
        self.assertEqual(self.client.put(url, json={"engine": "other"}).status_code, 422)
        with patch.object(server.model_assets, "soulx_model_ready", return_value=True):
            job = server._create_job(self.id, "generate_song", {}, queueable=False, label="pending")
            self.assertEqual(self.client.put(url, json={"engine": "soulx"}).status_code, 409)
            server._update_job(job, status="canceled")
        self.assertEqual(self.client.get(self.url).json()["singing_engine"], "plus")

    def test_midi_preview_and_edit_reuse(self):
        rows = [{"index": i, "start": float(i), "end": float(i + 1), "lyrics": text}
                for i, text in enumerate(self.words)]
        self.project.update(workflow_type="midi", midi_path=str(self.folder / "melody.mid"),
                            selected_track_index=0, vocal_draft=None, singer_profile={"id": "old"},
                            prompt_path="voice_profile_external.wav", prompt_text="external")
        sf.write(self.folder / "voice_prompt_default.wav", np.full((RATE, 2), 0.2), RATE)
        server._save_project(self.project)
        url = f"/api/midi-projects/{self.id}"
        with patch.object(workflow, "midi_note_counts_for_ranges", side_effect=lambda _p, _t, ranges: [1] * len(ranges)), \
                patch.object(workflow, "_write_midi_section"), patch("pretty_midi.PrettyMIDI") as midi:
            midi.return_value.synthesize.return_value = np.zeros(RATE, np.float32)
            self.submit(url + "/preview", rows[1])
            self.submit(url + "/generate", {"lines": rows})
            self.assertEqual([call.args[2] for call in self.infer.call_args_list], ["second", "first", "third"])
            rows[1]["lyrics"] = "edited"
            self.submit(url + "/generate", {"lines": rows})
            self.assertEqual(self.infer.call_count, 4)
            self.assertEqual(self.infer.call_args.args[2], "edited")
            for call in self.infer.call_args_list:
                self.assertEqual(call.kwargs["ref_audio_path"], self.folder / "voice_prompt_default.wav")
                self.assertNotEqual(call.kwargs["ref_text"], "external")
            self.assertEqual(self.client.get(self.url + "/assets/midi-vocals").status_code, 200)
            ranges = server._conversion_ranges(server._load_project(self.id))
            self.assertEqual(ranges, [[0, RATE], [RATE, 2 * RATE], [2 * RATE, 3 * RATE]])
            with patch.object(server.model_assets, "soulx_model_ready", return_value=True), \
                    patch.object(server.model_assets, "plus_model_ready", return_value=True), \
                    patch.object(workflow, "_run_soulx_inference",
                                 return_value=np.full((RATE, 2), 0.2, np.float32)) as soulx:
                change = self.url + "/singing-engine"
                selected = self.client.put(change, json={"engine": "soulx"}).json()
                self.assertEqual(selected["singing_engine"], "soulx")
                self.assertIsNone(selected["last_generation"])
                self.submit(url + "/preview", {**rows[1], "singing_engine": "soulx"})
                self.submit(url + "/generate", {"lines": rows, "singing_engine": "soulx"})
                self.assertEqual(soulx.call_count, 3)
                self.assertIn("notes", soulx.call_args.kwargs)
                self.assertEqual(self.infer.call_count, 4)
                old = self.client.put(change, json={"engine": "plus"}).json()
                self.assertIsNotNone(old["last_generation"])
                self.assertEqual(self.client.get(self.url + "/assets/midi-vocals").status_code, 200)

    def test_conversion_uses_rendered_ranges_and_can_switch_to_fixed(self):
        saved = self.generate(0)
        model = {"id": "a" * 32, "name": "test", "speakers": {"speaker": 0}}
        request = {"voice_model_id": model["id"], "speaker": "speaker"}

        def convert(source, output, *args, **kwargs):
            output.write_bytes(source.read_bytes())
            return True

        with patch.object(server.voice_models, "load_model", return_value=model), \
                patch.object(server.svc_engine, "runtime_ready", return_value=True), \
                patch.object(server.svc_engine, "assets_ready", return_value=True), \
                patch.object(server.svc_engine, "run_conversion", side_effect=convert) as run:
            self.submit(self.url + "/voice-conversion", request)
            self.assertEqual(run.call_args.kwargs["phrase_ranges"], server._conversion_ranges(saved))
            self.assertEqual(self.client.get(self.url).json()["voice_conversion"]["chunk_mode"], "phrases")
            self.submit(self.url + "/voice-conversion", {**request, "chunk_mode": "fixed", "chunk_seconds": 4})
            self.assertFalse(run.call_args.kwargs.get("phrase_ranges"))
            self.assertEqual(self.client.get(self.url).json()["voice_conversion"]["chunk_mode"], "fixed")


class ConversionTimelineTests(unittest.TestCase):
    def test_isolate_phrases_with_resampling_and_chunk_long_lines(self):
        source = np.ones((17000, 2), dtype=np.float32)
        ranges = [(100, 600), (650, 2050), (2300, 16000)]
        sizes = []

        def convert(part):
            sizes.append(len(part))
            return np.ones_like(part) * 0.5

        output = svc_runner.convert_timeline(source, 1000, 1500, ranges, 4, convert, lambda *_: None)
        self.assertEqual(sizes[:2], [750, 2100])
        self.assertEqual(len(sizes), 4)
        self.assertLessEqual(max(sizes), 12 * 1500)
        self.assertEqual(len(output), len(source))
        for start, end in ((0, 100), (600, 650), (2050, 2300), (16000, 17000)):
            self.assertFalse(output[start:end].any())
        self.assertTrue(np.all(output[2310:15990] > .48))
        fixed = svc_runner.convert_timeline(source, 1000, 1000, None, 4, convert, lambda *_: None)
        np.testing.assert_allclose(fixed, .5, atol=1e-6)
