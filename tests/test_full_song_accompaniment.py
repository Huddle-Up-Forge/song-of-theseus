"""Verify continuous backing and the rewrite mixing API without GPU inference."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import server
import workflow


class FullSongAccompanimentTests(unittest.TestCase):
    def test_residual_and_mix_preserve_intervals_and_stereo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rate = workflow.DEMUCS_SAMPLE_RATE
            time = np.arange(rate * 3, dtype=np.float32) / rate
            vocals = np.repeat((0.12 * np.sin(2 * np.pi * 220 * time))[:, None], 2, axis=1)
            backing = np.stack((0.1 * np.sin(2 * np.pi * 330 * time),
                                0.08 * np.sin(2 * np.pi * 440 * time)), axis=1)
            sf.write(root / "original.wav", vocals + backing, rate, subtype="FLOAT")
            sf.write(root / "vocals.wav", vocals, rate, subtype="FLOAT")
            sf.write(root / "standard.wav", backing * 0.5, rate, subtype="FLOAT")
            sf.write(root / "edited.wav", vocals, rate, subtype="FLOAT")
            project = {"session_dir": str(root), "original_path": str(root / "original.wav"),
                       "vocals_path": str(root / "vocals.wav"), "accompaniment_path": str(root / "standard.wav")}
            residual = workflow.full_song_accompaniment(project)
            samples, sample_rate = sf.read(residual, always_2d=True)
            self.assertEqual(sample_rate, rate)
            np.testing.assert_allclose(samples, backing, atol=0.00001)
            output = workflow.mix_vocal_stem(project, root / "edited.wav", 50,
                                             use_full_song_accompaniment=True)
            mixed, _ = sf.read(output, always_2d=True)
            np.testing.assert_allclose(mixed, vocals + backing * 0.5, atol=0.0001)
            self.assertEqual(workflow.full_song_accompaniment(project), residual)

    def test_api_persists_mode_and_remix_can_switch_back(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identifier = "c" * 32
            folder = root / "sessions" / identifier
            folder.mkdir(parents=True)
            rate = workflow.DEMUCS_SAMPLE_RATE
            for name, value in (("original.wav", 0.3), ("vocals.wav", 0.1),
                                ("backing.wav", 0.15), ("edited.wav", 0.2)):
                sf.write(folder / name, np.full((rate * 2, 2), value), rate, subtype="FLOAT")
            project = {"id": identifier, "session_dir": str(folder), "status": "ready", "duration": 2,
                       "segments": [], "original_path": str(folder / "original.wav"),
                       "vocals_path": str(folder / "vocals.wav"), "accompaniment_path": str(folder / "backing.wav"),
                       "vocal_draft": {"path": str(folder / "edited.wav"), "run_id": "test", "created_at": "now",
                                       "generated_only": True}}
            with patch.object(server, "OUTPUT_ROOT", root / "sessions"), patch.object(server, "DATABASE_PATH", root / "db.sqlite3"):
                with TestClient(server.app) as client:
                    server._save_project(project)
                    with server._connect() as connection:
                        connection.execute("INSERT INTO projects(id,session_dir,status,duration,created_at) VALUES(?,?,?,?,?)",
                                           (identifier, str(folder), "ready", 2, server._now()))
                    result = client.post(f"/api/projects/{identifier}/vocal-draft/mix", json={
                        "use_full_song_accompaniment": True, "accompaniment_volume_percent": 100})
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertTrue(client.get(f"/api/projects/{identifier}").json()["last_generation"]["use_full_song_accompaniment"])
                    result = client.post(f"/api/projects/{identifier}/remix", json={
                        "use_full_song_accompaniment": False, "accompaniment_volume_percent": 50})
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertFalse(result.json()["last_generation"]["use_full_song_accompaniment"])


if __name__ == "__main__":
    unittest.main()
