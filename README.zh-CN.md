<a id="readme-top"></a>

<div align="center">
  <a href="https://github.com/Huddle-Up-Forge/song-of-theseus">
    <img src="./docs/assets/song-of-theseus-banner.jpg" alt="Song of Theseus — One of ILLUSIA's Creations" width="100%" />
  </a>
  <h1>Song of Theseus</h1>
  <p><strong>让每一句，重新开口。</strong></p>
  <p>本地优先的歌声与歌词编辑工作台。</p>
  <p>
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-7467ef?style=flat-square" alt="AGPL-3.0-only" />
    <img src="https://img.shields.io/badge/inference-local-48a9a6?style=flat-square" alt="本机推理" />
    <img src="https://img.shields.io/badge/平台-Windows-5271d8?style=flat-square" alt="Windows" />
  </p>
  <p>
    <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a> · <a href="./README.zh-TW.md">繁體中文</a>
  </p>
  <p>
    <a href="#overview">项目介绍</a> · <a href="#features">功能</a> · <a href="#community">交流群</a> · <a href="#quick-start">快速开始</a> · <a href="#documentation">文档</a> · <a href="#credits">致谢与许可</a>
  </p>
</div>

<a id="overview"></a>

## 项目介绍

Song of Theseus 是一款本地优先的歌声与歌词编辑工作台。上传歌曲后，可以逐句修改歌词、调整句子时间点、用 MIDI 旋律辅助填词、试听替换片段，并在本机拼接整曲。

默认歌声引擎为 [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus)，也可选用 [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer)。本仓库包含网页工作台及其接入代码；模型代码和权重需要另行下载。本项目只提供推理，不包含训练工具。

<a id="features"></a>

## 功能

| 工作流程 | 功能说明 |
| --- | --- |
| 🎙️ 逐句改唱 | 分离音轨，逐句改词、校准时间和对比试听。重唱默认参考本句原唱，也可以在试听面板选择同一首歌的其他原唱片段。 |
| 🎼 MIDI 填词 | 导入 MIDI，试听旋律并按乐句填词。MIDI 没有原唱，所有乐句共用固定基础音色。 |
| ✍️ 歌词识别 | 使用本机 Whisper large-v3 生成带时间戳的可编辑草稿，也可直接上传 LRC。自动识别可能误听演唱，请检查歌词和时间点。 |
| 🎧 整曲生成 | 首次重唱全部歌词。改词或调整时间后，选择「补唱并拼接」只重唱受影响的句子。替换试听的干声可以直接复用，句间保持静音。 |
| 🎤 歌手音色转换 | 改唱、MIDI 生成后转换整轨人声，或在独立工作区上传人声，试听后与伴奏合成。支持导入 So-VITS-SVC 4.1 歌手模型。 |
| 💾 本地工作区 | 在本机保存项目、歌词草稿、换声模型和任务历史。 |

**逐句编辑 → 生成人声 → 歌手换声（可选）→ 混音导出**。Plus 或 SoulX-Singer 负责重唱，目标歌手只在 So-VITS-SVC 中选择。混音时可选基础人声或换声结果，调整伴奏音量后导出。曾选用外部 Plus 歌手的旧工程需先重新生成人声，才能换声或混音。

在 **设置与模型** 中安装 SoulX-Singer（约 3 GB，需要 CUDA）。也可先上传官方 `model.pt` 和 `rmvpe.pt` 或含两者的 ZIP，再点下载补齐运行文件。在制作流程上方切换 **歌声引擎**，每个工作区单独记忆选择。两套引擎共用歌词和时间轴，各自缓存唱句和成品。改唱时 SoulX 跟随原唱音高，逐字时长由程序估算。MIDI 填词直接使用音符和时值，建议选单音旋律轨。

在左侧打开 **换声歌手库**，安装可选的运行环境和 ContentVec、RMVPE 公共权重。网络不通时可从页面链接下载并手动上传。直接选择歌手的 `.pth` 权重和配套 JSON 配置，或上传包含两者的 ZIP。支持 `vec768l12` 和 `vec256l9`，无需训练数据集或 `train` 配置。改唱和 MIDI 换声默认沿用生成时的分句，跳过句间空白。超过 12 秒的长句会在句内分段衔接。也可切换到固定 4、8 或 12 秒分片。GPU 队列单路运行，转换前释放生成和分离模型，转换结束后子进程退出释放显存。自动模式显存不足时可回退到 CPU。左侧 **人声转换** 可单独上传人声和伴奏。MIDI 与独立工作区的伴奏从文件起点对齐，可调节音量后合成。

<a id="community"></a>

## 交流群

欢迎加入与 [WebSpeak](https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak) 共用的 QQ 群交流。**群号：`869500475`。**

<p align="center">
  <a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=yhumUMDD9PmyYFWdXWUb_x7hM5trFQY8&authKey=Pw3HBGT7GwMinTQnuFGfnpf0aRSzXOJKcAiujVP1%2BXMpjheAKrncTRivicBJxpjV&noverify=0&group_code=869500475">
    <img src="./docs/assets/webspeak-qq-group-qr.jpg" alt="QQ群 869500475 二维码" width="290" />
  </a>
  <br />二维码来自 <a href="https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak">WebSpeak 仓库</a>。
</p>

<a id="quick-start"></a>

## 快速开始

### Docker 部署

NVIDIA 显卡用户可下载[一键部署包](https://github.com/Huddle-Up-Forge/song-of-theseus/releases/download/deploy-latest/song-of-theseus-deploy.zip)，完整解压后在 Windows 双击 `deploy.bat`，或在 Linux 运行 `deploy.sh`。部署包包含源码并会在本机编译容器，首次编译可能需要几分钟。首次启动会打开模型设置页；下载的权重和工作区保存在部署包旁边的 `data/` 目录。

详见 [Docker 部署说明](deploy/README.md)。GitHub Actions 也会构建 GPU 镜像并发布至 [GitHub Container Registry](https://ghcr.io/huddle-up-forge/song-of-theseus)。

### Windows 源码运行

按 [LOCAL_WINDOWS.md](LOCAL_WINDOWS.md) 和 Plus 上游说明配置 Python 环境、CUDA 版 PyTorch 与模型权重：

1. 克隆本仓库，并将官方 Plus 项目放到旁边：

   ```powershell
   git clone https://github.com/Huddle-Up-Forge/song-of-theseus.git
   git clone https://github.com/ASLP-lab/YingMusic-Singer-Plus.git ..\YingMusic-Singer-Plus
   ```

2. 运行 `run_local.bat`，然后访问 [http://127.0.0.1:23253](http://127.0.0.1:23253)。

<a id="documentation"></a>

## 文档

- [Windows 环境配置与故障排查](LOCAL_WINDOWS.md)
- [Docker 部署包](deploy/README.md)
- [第三方声明与许可证范围](THIRD_PARTY_NOTICES.md)
- [GNU AGPLv3-only 许可证](LICENSE)

YingMusic-Singer-Plus、Whisper large-v3 和 Demucs 权重会在模型设置页从上游来源下载。本仓库和 Docker 镜像均不包含模型权重或生成音频。

<a id="credits"></a>

## 致谢与许可

感谢以下模型和工具的作者及维护者：

- [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus)，作者 Chunbo Hao、Junjie Zheng、Guobin Ma、Yuepeng Jiang、Huakang Chen、Wenjie Tian、Gongyu Chen、Zihao Chen 和 Lei Xie，为本项目提供改词演唱与旋律保持能力。
- [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer)，由 Soul AI Lab 开发，提供原唱音高引导与 MIDI 乐谱演唱。参见[论文](https://arxiv.org/abs/2602.07803)。
- [Demucs](https://github.com/facebookresearch/demucs)，用于 `htdemucs` 人声与伴奏分离。
- [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) 和 [Whisper large-v3](https://huggingface.co/openai/whisper-large-v3)，用于本机歌词识别。
- YingMusic-Singer-Plus 上游还致谢 [F5-TTS](https://github.com/SWivid/F5-TTS)、[Stable Audio](https://github.com/Stability-AI/stable-audio-tools)、[SOME](https://github.com/openvpi/SOME)、[DiffRhythm](https://github.com/ASLP-lab/DiffRhythm)、[GTSinger](https://github.com/GTSinger/GTSinger) 和 [Emilia](https://github.com/open-mmlab/Emilia)。

本仓库中的 Song of Theseus 原创应用代码采用 **GNU AGPLv3-only**。另行下载的模型代码和权重沿用各自上游许可证；组件来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

如在研究中使用歌声模型，请引用上游论文：

```bibtex
@article{hao2026yingmusicsingerplus,
  title={YingMusic-Singer: Controllable Singing Voice Synthesis with Flexible Lyric Manipulation and Annotation-free Melody Guidance},
  author={Hao, Chunbo and Zheng, Junjie and Ma, Guobin and Jiang, Yuepeng and Chen, Huakang and Tian, Wenjie and Chen, Gongyu and Chen, Zihao and Xie, Lei},
  journal={arXiv preprint arXiv:2603.24589},
  year={2026}
}
```

<p align="right"><a href="#readme-top">返回顶部 ↑</a></p>
