"""Private worker. Load the pinned SoulX stack only inside this interpreter."""
from __future__ import annotations

import contextlib
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import traceback

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

import soulx_timing as timing

RATE = 24000
HOP = RATE // timing.FPS


@lru_cache(maxsize=1)
def dictionary():
    import cmudict
    return cmudict.dict()


def phonemes(text, vocab):
    import cn2an
    from pypinyin import lazy_pinyin, Style

    text = cn2an.transform(text, "an2cn")
    result = []
    for word in re.findall(r"[\u3400-\u9fff]+|[a-zA-Z]+(?:'[a-zA-Z]+)?", text):
        if word.isascii():
            words = [word] if word.lower() in dictionary() and not (word.isupper() and len(word) > 1) else word
            for part in words:
                sounds = dictionary().get(part.lower())
                if not sounds or any("en_" + phone not in vocab for phone in sounds[0]):
                    raise ValueError(f"SoulX 无法识别英文发音：{part}")
                result.append("en_" + "-".join(sounds[0]))
            continue
        for syllable in lazy_pinyin(word, style=Style.TONE3, neutral_tone_with_five=True):
            phone = "zh_" + syllable.replace("v", "u:")
            if phone not in vocab:
                stem = phone.rstrip("12345")
                phone = next((stem + tone for tone in "51234" if stem + tone in vocab), None)
            if not phone:
                raise ValueError(f"SoulX 无法识别发音：{syllable}，请换用同音字。")
            result.append(phone)
    if not result:
        raise ValueError("SoulX 需要中文或英文歌词。")
    return result


class Singer:
    def __init__(self, root):
        import torch
        from f0_extraction import RMVPE
        from omegaconf import OmegaConf
        from soulxsinger.models.soulxsinger import SoulXSinger
        from soulxsinger.utils.data_processor import DataProcessor

        if not torch.cuda.is_available():
            raise RuntimeError("SoulX-Singer 需要可用的 CUDA 显卡。")
        self.torch = torch
        code = root / "code/soulxsinger"
        self.processor = DataProcessor(HOP, RATE, str(code / "utils/phoneme/phone_set.json"), device="cuda")
        self.extractor = RMVPE(str(root / "rmvpe.pt"), is_half=False, device="cuda")
        self.model = SoulXSinger(OmegaConf.load(code / "config/soulxsinger.yaml"))
        self.model.load_state_dict(torch.load(root / "model.pt", weights_only=True, map_location="cpu")["state_dict"])
        self.model.eval().to("cuda")

    def analyze(self, path, frames=None):
        audio, rate = sf.read(path, dtype="float32", always_2d=True)
        wave = resample_poly(audio.mean(axis=1), RATE, rate)
        frames = frames or max(1, round(len(wave) / HOP))
        wave = np.pad(wave[:frames * HOP], (0, max(0, frames * HOP - len(wave))))
        wave *= 0.8 / max(0.01, float(np.abs(wave).max()))
        f0 = self.extractor.infer_from_audio(resample_poly(wave, 2, 3))
        return wave, f0[:frames * 2:2].astype(np.float32)

    def pack(self, events, f0=None):
        phones, lengths, pitches, types = zip(*events)
        seconds = [length / timing.FPS for length in lengths]
        seconds[-1] += 1e-6  # upstream truncates the floating-point sum to integer frames
        item = self.processor.preprocess(seconds, phones, pitches, types)
        if item["mel2note"].shape[1] != sum(lengths):
            raise ValueError("SoulX 音符时长与帧数不一致。")
        if f0 is not None:
            item["f0"] = self.torch.from_numpy(f0).unsqueeze(0).cuda()
        return item

    def render(self, request):
        torch = self.torch
        torch.manual_seed(request["seed"])
        vocab = self.processor.phone2idx
        phones = phonemes(request["lyrics"], vocab)
        frames = max(1, round(request["length"] * timing.FPS / request["rate"]))
        with torch.inference_mode():
            wave, f0 = self.analyze(request["reference"])
            ref_phones = phonemes(request["reference_text"], vocab)
            prompt = self.pack(timing.melody(ref_phones, wave, f0), f0)
            prompt["waveform"] = torch.from_numpy(wave).unsqueeze(0).cuda()
            if request.get("notes") is not None:
                mode = "score"
                events = timing.score(phones, request["notes"], frames)
                target = self.pack(events)
            else:
                mode = "melody"
                wave, f0 = self.analyze(request["guide"], frames)
                events = timing.melody(phones, wave, f0)
                target = self.pack(events, f0)
            out = self.model.infer({"prompt": prompt, "target": target}, auto_shift=False,
                                   pitch_shift=request["pitch_shift"], n_steps=request["steps"],
                                   cfg=3, control=mode, use_fp16=False)
            audio = out.flatten().float().cpu().numpy()
        cursor = 0
        for phone, length, _, _ in events:
            if phone == timing.REST and length > 8:
                left, right = cursor + 3 * HOP, cursor + (length - 3) * HOP
                audio[left - HOP:left] *= np.linspace(1, 0, HOP)
                audio[left:right] = 0
                audio[right:right + HOP] *= np.linspace(0, 1, HOP)
            cursor += length * HOP
        audio = resample_poly(audio, request["rate"], RATE)
        n = request["length"]
        audio = np.pad(audio[:n], (0, max(0, n - len(audio))))
        if not np.isfinite(audio).all() or np.max(np.abs(audio)) < 1e-6:
            raise RuntimeError("SoulX 输出为空或包含无效采样，请检查参考音频。")
        np.save(request["output"], audio.astype(np.float32), allow_pickle=False)


def main():
    root = Path(sys.argv[1]).resolve()
    sys.path[:0] = [str(root / "deps"), str(root / "code")]
    channel = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        singer = None
        for line in sys.stdin:
            try:
                if singer is None:
                    singer = Singer(root)
                singer.render(json.loads(line))
                result = {"ok": True}
            except Exception as exc:
                traceback.print_exc()
                result = {"error": str(exc) or type(exc).__name__}
            print(json.dumps(result), file=channel, flush=True)


if __name__ == "__main__":
    main()
