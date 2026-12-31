"""CPU-only checks for SoulX timing, Chinese lyrics and model setup."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import model_assets
import soulx_assets
from soulx_runner import phonemes
from soulx_timing import REST, melody, score


class SoulXTests(unittest.TestCase):
    def test_melody_keeps_time_and_pause(self):
        f0 = np.zeros(150)
        f0[18:45] = 220
        f0[78:114] = 330
        wave = np.repeat((f0 > 0).astype(np.float32), 480)
        events = melody(["zh_a1", "zh_a2"], wave, f0)
        self.assertEqual(sum(row[1] for row in events), 150)
        self.assertEqual([row[0] for row in events], [REST, "zh_a1", REST, "zh_a2", REST])
        self.assertEqual([row[2] for row in events if row[3] == 2], [57, 64])
        with self.assertRaisesRegex(ValueError, "音高"):
            melody(["zh_a1"], wave, np.zeros_like(f0))
        with self.assertRaisesRegex(ValueError, "太密"):
            melody(["zh_a1"] * 51, wave, f0)

    def test_midi_rests_slurs_and_split_notes(self):
        notes = [[.1, .5, 60], [.5, .8, 62], [1, 1.8, 64]]
        events = score(["a", "b"], notes, 100)
        self.assertEqual(events, [(REST, 5, 0, 1), ("a", 20, 60, 2), ("a", 15, 62, 3),
                                  (REST, 10, 0, 1), ("b", 40, 64, 2), (REST, 10, 0, 1)])
        events = score(["a", "b", "c", "d"], notes, 100)
        self.assertEqual([row[2] for row in events if row[3] == 2], [60, 62, 64, 64])
        self.assertEqual(sum(row[1] for row in events), 100)
        with self.assertRaisesRegex(ValueError, "太短"):
            score(["a", "b"], [[0, .08, 65]], 10)

    def test_mixed_lyrics(self):
        vocab = {"zh_lu:4", "zh_nu:3", "en_K", "en_Y", "en_UW1"}
        with patch("soulx_runner.dictionary", return_value={"q": [["K", "Y", "UW1"]]}):
            self.assertEqual(phonemes("绿，女 Q", vocab), ["zh_lu:4", "zh_nu:3", "en_K-Y-UW1"])

    def test_optional_setup_and_invalid_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(model_assets, "SOULX_DIR", Path(folder)), \
                patch.object(model_assets, "MODEL_ROOT", Path(folder)), \
                patch.object(model_assets, "plus_model_ready", return_value=True), \
                patch.object(model_assets, "demucs_model_ready", return_value=True), \
                patch.object(model_assets, "whisper_model_ready", return_value=True):
            self.assertTrue(model_assets.setup_state()["ready"])
            self.assertFalse(model_assets.soulx_model_ready())
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                model_assets.install_uploaded_file("soulx", "model.pt", io.BytesIO(b"not a model"))
            self.assertFalse((Path(folder) / "model.pt").exists())
            self.assertIn("soulxsinger/config/soulxsinger.yaml", soulx_assets.SOURCE_FILES)
