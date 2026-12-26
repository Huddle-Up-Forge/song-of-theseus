"""Exercise voice workspaces without downloading weights or using CUDA."""

import io
import json
import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import server
import svc_engine
import workflow


def wav(seconds=2, rate=22050, amplitude=0.1):
    samples = amplitude * np.sin(2 * np.pi * 220 * np.arange(round(seconds * rate)) / rate)
    buffer = io.BytesIO()
    sf.write(buffer, samples, rate, format="WAV")
    return buffer.getvalue()


def model_config():
    return {
        "data": {"sampling_rate": 44100, "hop_length": 512},
        "model": {"speech_encoder": "vec768l12", "ssl_dim": 768, "n_speakers": 1,
                  "upsample_rates": [8, 8, 2, 2, 2]},
        "spk": {"test": 0},
    }


def model_zip():
    config = model_config()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config.json", json.dumps(config))
        archive.writestr("G_test.pth", b"0" * 1_000_000)
    return buffer.getvalue()


class MixChannelTests(unittest.TestCase):
    def test_mono_vocals_preserve_stereo_backing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vocal, backing, output = (root / name for name in ("vocal.wav", "backing.wav", "mix.wav"))
            sf.write(vocal, np.full(4410, 0.1), 44100, subtype="FLOAT")
            sf.write(backing, np.tile([0.2, -0.1], (4410, 1)), 44100, subtype="FLOAT")
            workflow.mix_midi_vocals(vocal, backing, output, 50)
            samples, rate = sf.read(output, always_2d=True)
            self.assertEqual(rate, 44100)
            self.assertEqual(samples.shape, (4410, 2))
            np.testing.assert_allclose(samples.mean(axis=0), [0.2, 0.05], atol=0.0001)
            output = workflow.mix_vocal_stem({"accompaniment_path": str(backing)}, vocal, 50)
            samples, _ = sf.read(output, always_2d=True)
            self.assertEqual(samples.shape, (4410, 2))
            np.testing.assert_allclose(samples.mean(axis=0), [0.2, 0.05], atol=0.0001)


class VoiceConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.patches = [patch.object(server, "OUTPUT_ROOT", root / "sessions"),
                        patch.object(server, "DATABASE_PATH", root / "test.sqlite3"),
                        patch.object(svc_engine, "VOICE_DIR", root / "voice-models"),
                        patch.object(svc_engine, "runtime_ready", return_value=True),
                        patch.object(svc_engine, "assets_ready", return_value=True),
                        patch.object(server.workflow, "release_inference_gpu")]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

        def convert(source, output, _model, _speaker, _semitones, _device, _chunk, progress, _canceled):
            progress(0.5, "testing")
            shutil.copyfile(source, output)
            return True

        conversion = patch.object(svc_engine, "run_conversion", side_effect=convert)
        conversion.start()
        self.addCleanup(conversion.stop)
        self.client = TestClient(server.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_import_pth_and_inference_only_json(self):
        config = model_config()
        model = config["model"]
        model["sampling_rate"] = 44100
        del config["data"], config["spk"], model["speech_encoder"]
        weights = b"x" * 1_050_000
        response = self.client.post("/api/voice-models", data={"name": "测试"}, files={
            "file": ("voice.pth", weights), "config": ("voice.json", json.dumps(config).encode("utf-8-sig")),
        })
        self.assertEqual(response.status_code, 200, response.text)
        metadata = response.json()
        self.assertEqual(metadata["encoder"], "vec768l12")
        self.assertEqual(metadata["speakers"], {"默认歌手": 0})
        folder = svc_engine.VOICE_DIR / metadata["id"]
        self.assertEqual((folder / "model.pth").read_bytes(), weights)
        saved = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, config)
        runtime = svc_engine.inference_config(saved)
        self.assertEqual(runtime["data"]["hop_length"], 512)
        self.assertEqual(runtime["data"]["filter_length"], 2048)
        self.assertEqual(runtime["train"]["segment_size"], 10240)
        self.assertEqual(runtime["spk"], metadata["speakers"])

    def test_full_config_does_not_require_training_files(self):
        config = model_config()
        config["train"] = {"epochs": 500}
        config["data"]["training_files"] = "missing.txt"
        config["model"].update(speech_encoder="vec256l9", n_speakers=4)
        del config["model"]["ssl_dim"]
        config["spk"]["second"] = 3
        runtime = svc_engine.inference_config(config)
        self.assertNotIn("training_files", runtime["data"])
        self.assertEqual(runtime["model"]["ssl_dim"], 256)
        self.assertEqual(runtime["spk"], config["spk"])
        self.assertEqual(runtime["model"]["sampling_rate"], 44100)

    def test_import_rejects_missing_or_incompatible_fields(self):
        for change, field in [
            (lambda c: c.pop("data"), "sampling_rate"),
            (lambda c: c["data"].update(hop_length=320), "hop_length"),
            (lambda c: c["model"].update(ssl_dim=256), "ssl_dim"),
            (lambda c: c.update(spk={}, model={**c["model"], "n_speakers": 2}), "spk"),
        ]:
            with self.subTest(field=field):
                config = model_config()
                change(config)
                result = self.client.post("/api/voice-models", data={"name": "test"}, files={
                    "file": ("test.pth", b"x" * 1_000_000), "config": ("config.json", json.dumps(config)),
                })
                self.assertEqual(result.status_code, 422, result.text)
                self.assertIn(field, result.json()["detail"])
                self.assertNotIn("train", result.json()["detail"])
        result = self.client.post("/api/voice-models", data={"name": "test"}, files={"file": ("test.pth", b"x")})
        self.assertEqual(result.status_code, 422)
        self.assertIn("JSON", result.json()["detail"])
        self.assertEqual(self.client.get("/api/voice-models").json(), [])

    def test_upload_convert_mix_duplicate(self):
        model = self.client.post("/api/voice-models", data={"name": "测试"},
                                 files={"file": ("model.zip", model_zip(), "application/zip")})
        self.assertEqual(model.status_code, 200, model.text)
        voice = self.client.post("/api/voice-projects", files={"file": ("voice.wav", wav(), "audio/wav")})
        self.assertEqual(voice.status_code, 200, voice.text)
        project = voice.json()["id"]
        self.assertEqual(self.client.get(f"/api/projects/{project}/assets/voice-source").status_code, 200)
        job = self.client.post(f"/api/projects/{project}/voice-conversion", json={
            "voice_model_id": model.json()["id"], "speaker": "test", "device": "cpu", "chunk_seconds": 4})
        self.assertEqual(job.status_code, 200, job.text)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = self.client.get(f"/api/voice-projects/{project}").json()
            if state["jobs"] and state["jobs"][0]["status"] in ("succeeded", "failed", "canceled"):
                break
            time.sleep(0.1)
        self.assertEqual(state["jobs"][0]["status"], "succeeded", state["jobs"])
        self.assertIsNotNone(state["voice_conversion"])
        self.assertEqual(self.client.get(f"/api/projects/{project}/assets/converted-vocals").status_code, 200)
        backing = self.client.post(f"/api/voice-projects/{project}/accompaniment",
                                   files={"file": ("backing.wav", wav(rate=44100), "audio/wav")})
        self.assertEqual(backing.status_code, 200, backing.text)
        mixed = self.client.post(f"/api/voice-projects/{project}/mix",
                                 json={"use_converted": True, "accompaniment_volume_percent": 50})
        self.assertEqual(mixed.status_code, 200, mixed.text)
        self.assertEqual(mixed.json()["last_generation"]["voice_conversion_id"], state["voice_conversion"]["id"])
        self.assertNotIn("path", mixed.json()["last_generation"])
        audio, rate = sf.read(io.BytesIO(self.client.get(f"/api/projects/{project}/assets/final").content))
        self.assertEqual(rate, 22050)
        self.assertEqual(len(audio), 44100)
        self.assertGreater(float(np.max(np.abs(audio))), 0.14)
        duplicate = self.client.post(f"/api/workspaces/{project}/duplicate")
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        copied = self.client.get(f"/api/voice-projects/{duplicate.json()['id']}").json()
        self.assertIsNone(copied["voice_conversion"])
        self.assertEqual(copied["accompaniment_name"], "backing.wav")
        self.assertEqual(self.client.delete(f"/api/voice-models/{model.json()['id']}").status_code, 200)

    def test_reject_bad_model_archive(self):
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("../config.json", "{}")
        result = self.client.post("/api/voice-models", data={"name": "test"},
                                  files={"file": ("bad.zip", bad.getvalue(), "application/zip")})
        self.assertEqual(result.status_code, 422)
        self.assertEqual(self.client.get("/api/voice-models").json(), [])

    def test_rewrite_and_midi_conversion_mix(self):
        model = self.client.post("/api/voice-models", data={"name": "test"},
                                 files={"file": ("model.zip", model_zip(), "application/zip")}).json()
        for kind in ("rewrite", "midi"):
            with self.subTest(kind=kind):
                identifier = ("a" if kind == "rewrite" else "b") * 32
                folder = server.OUTPUT_ROOT / identifier
                folder.mkdir(parents=True)
                source = folder / "vocals.wav"
                source.write_bytes(wav())
                backing = folder / "accompaniment.wav"
                backing.write_bytes(wav(amplitude=0.05))
                project = {"id": identifier, "workflow_type": kind, "session_dir": str(folder),
                           "status": "ready", "duration": 2, "segments": [], "created_at": server._now()}
                if kind == "rewrite":
                    project.update(original_path=str(source), vocals_path=str(source), accompaniment_path=str(backing))
                else:
                    project.update(midi_path=str(folder / "melody.mid"),
                                   midi_vocal_source={"path": str(source), "version": "v1"},
                                   midi_accompaniment={"path": str(backing), "name": "backing.wav"})
                server._save_project(project)
                with server._connect() as connection:
                    connection.execute("INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                                       (identifier, str(folder), "ready", 2, server._now()))
                result = self.client.post(f"/api/projects/{identifier}/voice-conversion", json={
                    "voice_model_id": model["id"], "speaker": "test", "device": "cpu"})
                self.assertEqual(result.status_code, 200, result.text)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    saved = server._load_project(identifier)
                    job = server._get_job(result.json()["job_id"])
                    if job and job["status"] in ("succeeded", "failed", "canceled"):
                        break
                    time.sleep(0.1)
                self.assertIsNotNone(saved.get("voice_conversion"))
                endpoint = f"/api/projects/{identifier}/vocal-draft/mix" if kind == "rewrite" else f"/api/midi-projects/{identifier}/mix"
                mixed = self.client.post(endpoint, json={"use_converted": True, "accompaniment_volume_percent": 50})
                self.assertEqual(mixed.status_code, 200, mixed.text)
                final = self.client.get(f"/api/projects/{identifier}/assets/final")
                self.assertEqual(final.status_code, 200)
                self.assertEqual(len(sf.read(io.BytesIO(final.content))[0]), 44100)
                if kind == "rewrite":
                    remix = self.client.post(f"/api/projects/{identifier}/remix", json={"accompaniment_volume_percent": 25})
                    self.assertEqual(remix.status_code, 200, remix.text)
                    self.assertEqual(remix.json()["last_generation"]["voice_conversion_id"], saved["voice_conversion"]["id"])


if __name__ == "__main__":
    unittest.main()
