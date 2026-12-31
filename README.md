<a id="readme-top"></a>

<div align="center">
  <a href="https://github.com/Huddle-Up-Forge/song-of-theseus">
    <img src="./docs/assets/song-of-theseus-banner.jpg" alt="Song of Theseus — One of ILLUSIA's Creations" width="100%" />
  </a>
  <h1>Song of Theseus</h1>
  <p><strong>让每一句，重新开口。</strong></p>
  <p>A local-first singing and lyric editing workstation.</p>
  <p>
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-7467ef?style=flat-square" alt="AGPL-3.0-only" />
    <img src="https://img.shields.io/badge/inference-local-48a9a6?style=flat-square" alt="Local inference" />
    <img src="https://img.shields.io/badge/platform-Windows-5271d8?style=flat-square" alt="Windows" />
  </p>
  <p>
    <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a> · <a href="./README.zh-TW.md">繁體中文</a>
  </p>
  <p>
    <a href="#overview">Overview</a> · <a href="#features">Features</a> · <a href="#community">Community</a> · <a href="#quick-start">Quick start</a> · <a href="#documentation">Documentation</a> · <a href="#credits">Credits & license</a>
  </p>
</div>

<a id="overview"></a>

## Overview

Song of Theseus is a local-first workspace for rewriting sung lyrics while keeping the melody. Upload a song, edit lines one by one, use a MIDI melody as a guide, preview replacements, and render a complete track on your own machine.

The default singing engine is [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus). You can also install [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer). This repository contains the web workbench and its integration; model code and checkpoints are downloaded separately. The project is for inference and does not include training tools.

<a id="features"></a>

## Features

| Workflow | What you can do |
| --- | --- |
| 🎙️ Lyric rewriting | Separate the tracks, edit lyrics and timing, and preview each line using the original singer. The reference defaults to the corresponding line and can be changed to another line in the same song. |
| 🎼 MIDI lyric filling | Audition the melody and enter lyrics by phrase. MIDI has no original singer, so all phrases use a fixed base voice. |
| ✍️ Lyric recognition | Create an editable timestamped draft with local Whisper large-v3, or provide your own LRC. Recognition can mishear singing, so review the text and timing. |
| 🎧 Full-song rendering | Render all lyrics once. Edit a line or its timing and re-render just the affected phrases. Reuse dry preview takes and preserve silent gaps when joining the vocals. |
| 🎤 Voice conversion | Convert vocals from a rewrite, MIDI render, or standalone upload with a user-imported So-VITS-SVC 4.1 singer. Audition and mix with backing audio. |
| 💾 Local workspaces | Keep projects, lyric drafts, So-VITS-SVC models, and job history on your computer. |

**Edit lyrics → Render vocals → Change voice (optional) → Mix and export.** Plus or SoulX-Singer generates the vocal stem. Pick a different singer only in So-VITS-SVC. In the final step, choose the base or converted vocal, set the backing level and export the mix. Older projects with an external Plus singer need a fresh vocal render before conversion or mixing.

In **Settings & models**, install SoulX-Singer (about 3 GB, CUDA). You can also upload the official `model.pt` and `rmvpe.pt` separately or in a ZIP, then click Download to install the remaining runtime files. Use **Singing engine** above the workflow to switch per project. Each engine keeps its own takes and mixes. Edits are shared. SoulX follows the source pitch and estimates syllable boundaries in rewrite mode. MIDI mode reads note pitches and durations directly. Use a single melody track for best results.

Open **换声歌手库** (voice library) in the sidebar to install the optional runtime and ContentVec/RMVPE assets. Select the singer’s `.pth` weights and matching JSON configuration directly, or import a ZIP containing both. No training dataset or `train` section is needed. Conversion supports `vec768l12` and `vec256l9` models. Voice conversion uses the rendered phrase boundaries for rewrites and MIDI by default. It skips gaps and splits phrases longer than 12 seconds into overlapping windows. Fixed 4, 8 and 12 second windows remain available. The GPU queue runs one task at a time, releases singing and separation models before conversion, and frees conversion memory when the child process exits. Automatic mode can fall back to CPU when VRAM is low or exhausted. Open **Voice conversion** for standalone vocal and backing uploads. MIDI and standalone backing audio starts at time zero and can be mixed at an adjustable level.

<a id="community"></a>

## Community

Join the QQ group shared with [WebSpeak](https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak) for discussion. **Group number: `869500475`.**

<p align="center">
  <a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=yhumUMDD9PmyYFWdXWUb_x7hM5trFQY8&authKey=Pw3HBGT7GwMinTQnuFGfnpf0aRSzXOJKcAiujVP1%2BXMpjheAKrncTRivicBJxpjV&noverify=0&group_code=869500475">
    <img src="./docs/assets/webspeak-qq-group-qr.jpg" alt="QQ group 869500475 QR code" width="290" />
  </a>
  <br />QR code from the <a href="https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak">WebSpeak repository</a>.
</p>

<a id="quick-start"></a>

## Quick start

### Docker deployment

For NVIDIA GPU systems, download the [one-click deployment bundle](https://github.com/Huddle-Up-Forge/song-of-theseus/releases/download/deploy-latest/song-of-theseus-deploy.zip), extract it, and run `deploy.bat` on Windows or `deploy.sh` on Linux. The bundle includes the source and builds the container locally; the first build can take several minutes. The first launch opens the model setup screen; downloaded weights and workspaces stay in the bundle's `data/` folder.

See [Docker deployment details](deploy/README.md). GitHub Actions also publishes the GPU image to [GitHub Container Registry](https://ghcr.io/huddle-up-forge/song-of-theseus).

### Run from source on Windows

Set up the Python environments, CUDA-enabled PyTorch, and model checkpoints using [LOCAL_WINDOWS.md](LOCAL_WINDOWS.md) and the Plus upstream instructions:

1. Clone this repository and the official Plus checkout side by side:

   ```powershell
   git clone https://github.com/Huddle-Up-Forge/song-of-theseus.git
   git clone https://github.com/ASLP-lab/YingMusic-Singer-Plus.git ..\YingMusic-Singer-Plus
   ```

2. Run `run_local.bat` and open [http://127.0.0.1:23253](http://127.0.0.1:23253).

<a id="documentation"></a>

## Documentation

- [Windows setup and troubleshooting](LOCAL_WINDOWS.md)
- [Docker deployment bundle](deploy/README.md)
- [Third-party notices and license scope](THIRD_PARTY_NOTICES.md)
- [GNU AGPLv3-only license](LICENSE)

YingMusic-Singer-Plus, Whisper large-v3, and Demucs checkpoints are downloaded from their upstream sources in the model setup screen. Checkpoints and generated audio are not included in this repository or Docker image.

<a id="credits"></a>

## Credits & license

Thank you to the authors and maintainers of the models and tools used by this workbench:

- [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus), by Chunbo Hao, Junjie Zheng, Guobin Ma, Yuepeng Jiang, Huakang Chen, Wenjie Tian, Gongyu Chen, Zihao Chen, and Lei Xie, for lyric-controlled singing synthesis and melody-preserving editing.
- [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer), by Soul AI Lab, for melody and score control. See the [paper](https://arxiv.org/abs/2602.07803).
- [Demucs](https://github.com/facebookresearch/demucs) for vocal and accompaniment separation with `htdemucs`.
- [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) and [Whisper large-v3](https://huggingface.co/openai/whisper-large-v3) for local lyric transcription.
- YingMusic-Singer-Plus also acknowledges [F5-TTS](https://github.com/SWivid/F5-TTS), [Stable Audio](https://github.com/Stability-AI/stable-audio-tools), [SOME](https://github.com/openvpi/SOME), [DiffRhythm](https://github.com/ASLP-lab/DiffRhythm), [GTSinger](https://github.com/GTSinger/GTSinger), and [Emilia](https://github.com/open-mmlab/Emilia).

The original Song of Theseus application code in this repository is licensed under **GNU AGPLv3-only**. Separately downloaded model code and weights retain their upstream licenses; component sources and terms are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

If you use the singing model in research, please cite the upstream work:

```bibtex
@article{hao2026yingmusicsingerplus,
  title={YingMusic-Singer: Controllable Singing Voice Synthesis with Flexible Lyric Manipulation and Annotation-free Melody Guidance},
  author={Hao, Chunbo and Zheng, Junjie and Ma, Guobin and Jiang, Yuepeng and Chen, Huakang and Tian, Wenjie and Chen, Gongyu and Chen, Zihao and Xie, Lei},
  journal={arXiv preprint arXiv:2603.24589},
  year={2026}
}
```

<p align="right"><a href="#readme-top">Back to top ↑</a></p>
