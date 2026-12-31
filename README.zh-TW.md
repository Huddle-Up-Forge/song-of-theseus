<a id="readme-top"></a>

<div align="center">
  <a href="https://github.com/Huddle-Up-Forge/song-of-theseus">
    <img src="./docs/assets/song-of-theseus-banner.jpg" alt="Song of Theseus — One of ILLUSIA's Creations" width="100%" />
  </a>
  <h1>Song of Theseus</h1>
  <p><strong>讓每一句，重新開口。</strong></p>
  <p>以本機為優先的歌聲與歌詞編輯工作台。</p>
  <p>
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-7467ef?style=flat-square" alt="AGPL-3.0-only" />
    <img src="https://img.shields.io/badge/inference-local-48a9a6?style=flat-square" alt="本機推理" />
    <img src="https://img.shields.io/badge/平台-Windows-5271d8?style=flat-square" alt="Windows" />
  </p>
  <p>
    <a href="./README.md">English</a> · <a href="./README.zh-CN.md">简体中文</a> · <a href="./README.zh-TW.md">繁體中文</a>
  </p>
  <p>
    <a href="#overview">專案介紹</a> · <a href="#features">功能</a> · <a href="#community">交流群</a> · <a href="#quick-start">快速開始</a> · <a href="#documentation">文件</a> · <a href="#credits">致謝與授權</a>
  </p>
</div>

<a id="overview"></a>

## 專案介紹

Song of Theseus 是一套以本機為優先的歌聲與歌詞編輯工作台。上傳歌曲後，可以逐句修改歌詞、調整句子時間、用 MIDI 旋律輔助填詞、試聽替換片段，並在本機合成整首歌曲。

預設歌聲引擎為 [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus)，也可選用 [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer)。本儲存庫包含網頁工作台及其串接程式碼；模型程式碼和權重需另行下載。本專案僅提供推理，不包含訓練工具。

<a id="features"></a>

## 功能

| 工作流程 | 功能說明 |
| --- | --- |
| 🎙️ 逐句改唱 | 分離音軌，逐句改詞、校準時間和對照試聽。重唱預設參考本句原唱，也能在試聽面板選擇同一首歌的其他原唱片段。 |
| 🎼 MIDI 填詞 | 匯入 MIDI，試聽旋律並按樂句填詞。MIDI 沒有原唱，所有樂句共用固定基礎音色。 |
| ✍️ 歌詞辨識 | 使用本機 Whisper large-v3 產生帶時間戳的可編輯草稿，也可直接上傳 LRC。自動辨識可能誤聽演唱，請檢查歌詞和時間。 |
| 🎧 整曲生成 | 首次重唱全部歌詞。改詞或調整時間後，只重唱受影響的句子並重新拼接。可直接沿用試聽時產生的乾聲，句間保持靜音。 |
| 🎤 歌手音色轉換 | 改唱、MIDI 生成後轉換整軌人聲，或在獨立工作區上傳人聲，試聽後與伴奏合成。支援匯入 So-VITS-SVC 4.1 歌手模型。 |
| 💾 本機工作區 | 在本機保存專案、歌詞草稿、換聲模型和工作歷史。 |

**逐句編輯 → 生成人聲 → 歌手換聲（選用）→ 混音匯出**。Plus 或 SoulX-Singer 負責重唱，目標歌手只在 So-VITS-SVC 中選擇。混音時可選基礎人聲或換聲結果，調整伴奏音量後匯出。曾選用外部 Plus 歌手的舊專案須先重新生成人聲，才能換聲或混音。

在 **设置与模型**（設定與模型）安裝 SoulX-Singer（約 3 GB，需要 CUDA）。也可先上傳官方 `model.pt` 和 `rmvpe.pt` 或含兩者的 ZIP，再點選下載補齊執行檔案。在製作流程上方切換 **歌聲引擎**，每個工作區會記住選擇。兩套引擎共用歌詞與時間軸，各自快取唱句及成品。改唱時 SoulX 跟隨原唱音高，逐字時長由程式估算。MIDI 填詞直接使用音符和時值，建議選擇單音旋律軌。

在左側開啟 **换声歌手库**（換聲歌手庫），安裝選用的執行環境和 ContentVec、RMVPE 公共權重。網路不通時可從頁面連結下載並手動上傳。直接選擇歌手的 `.pth` 權重和對應的 JSON 設定檔，或上傳包含兩者的 ZIP。支援 `vec768l12` 和 `vec256l9`，無需訓練資料集或 `train` 設定。改唱和 MIDI 換聲預設沿用生成時的分句，跳過句間空白。超過 12 秒的長句會在句內分段銜接。也可切換為固定 4、8 或 12 秒分段。GPU 佇列單路執行，轉換前釋放生成和分離模型，轉換結束後子程序結束並釋放顯示記憶體。自動模式顯示記憶體不足時可改用 CPU。左側 **人聲轉換** 可單獨上傳人聲和伴奏。MIDI 與獨立工作區的伴奏從檔案起點對齊，可調整音量後合成。

<a id="community"></a>

## 交流群

歡迎加入與 [WebSpeak](https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak) 共用的 QQ 群交流。**群號：`869500475`。**

<p align="center">
  <a href="http://qm.qq.com/cgi-bin/qm/qr?_wv=1027&k=yhumUMDD9PmyYFWdXWUb_x7hM5trFQY8&authKey=Pw3HBGT7GwMinTQnuFGfnpf0aRSzXOJKcAiujVP1%2BXMpjheAKrncTRivicBJxpjV&noverify=0&group_code=869500475">
    <img src="./docs/assets/webspeak-qq-group-qr.jpg" alt="QQ群 869500475 QR code" width="290" />
  </a>
  <br />二維碼來自 <a href="https://github.com/EchoSixHIYA/WebSpeak-client-for-TeamSpeak">WebSpeak 儲存庫</a>。
</p>

<a id="quick-start"></a>

## 快速開始

### Docker 部署

NVIDIA 顯示卡使用者可下載[一鍵部署套件](https://github.com/Huddle-Up-Forge/song-of-theseus/releases/download/deploy-latest/song-of-theseus-deploy.zip)，完整解壓縮後在 Windows 點擊 `deploy.bat`，或在 Linux 執行 `deploy.sh`。套件包含原始碼並會在本機建置容器，首次建置可能需要幾分鐘。首次啟動會開啟模型設定頁；權重與工作區會保存在部署資料夾中的 `data/`。

詳見 [Docker 部署說明](deploy/README.md)。GitHub Actions 也會建置 GPU 映像並發布到 [GitHub Container Registry](https://ghcr.io/huddle-up-forge/song-of-theseus)。

### 從原始碼在 Windows 執行

依照 [LOCAL_WINDOWS.md](LOCAL_WINDOWS.md) 與 Plus 上游說明設定 Python 環境、CUDA 版 PyTorch 和模型權重：

1. 複製本儲存庫，並將官方 Plus 專案放在旁邊：

   ```powershell
   git clone https://github.com/Huddle-Up-Forge/song-of-theseus.git
   git clone https://github.com/ASLP-lab/YingMusic-Singer-Plus.git ..\YingMusic-Singer-Plus
   ```

2. 執行 `run_local.bat`，然後開啟 [http://127.0.0.1:23253](http://127.0.0.1:23253)。

<a id="documentation"></a>

## 文件

- [Windows 環境設定與疑難排解](LOCAL_WINDOWS.md)
- [Docker 部署套件](deploy/README.md)
- [第三方聲明與授權範圍](THIRD_PARTY_NOTICES.md)
- [GNU AGPLv3-only 授權條款](LICENSE)

YingMusic-Singer-Plus、Whisper large-v3 和 Demucs 權重會在模型設定頁從上游來源下載。本儲存庫和 Docker 映像均不包含模型權重或生成音訊。

<a id="credits"></a>

## 致謝與授權

感謝以下模型與工具的作者及維護者：

- [YingMusic-Singer-Plus](https://github.com/ASLP-lab/YingMusic-Singer-Plus)，作者 Chunbo Hao、Junjie Zheng、Guobin Ma、Yuepeng Jiang、Huakang Chen、Wenjie Tian、Gongyu Chen、Zihao Chen 和 Lei Xie，為本專案提供改詞演唱與旋律保持能力。
- [SoulX-Singer](https://github.com/Soul-AILab/SoulX-Singer)，由 Soul AI Lab 開發，提供原唱音高引導與 MIDI 樂譜演唱。參見[論文](https://arxiv.org/abs/2602.07803)。
- [Demucs](https://github.com/facebookresearch/demucs)，用於 `htdemucs` 人聲與伴奏分離。
- [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) 和 [Whisper large-v3](https://huggingface.co/openai/whisper-large-v3)，用於本機歌詞辨識。
- YingMusic-Singer-Plus 上游另致謝 [F5-TTS](https://github.com/SWivid/F5-TTS)、[Stable Audio](https://github.com/Stability-AI/stable-audio-tools)、[SOME](https://github.com/openvpi/SOME)、[DiffRhythm](https://github.com/ASLP-lab/DiffRhythm)、[GTSinger](https://github.com/GTSinger/GTSinger) 和 [Emilia](https://github.com/open-mmlab/Emilia)。

本儲存庫中的 Song of Theseus 原創應用程式碼採用 **GNU AGPLv3-only**。模型程式碼與權重沿用各自上游授權；元件來源與授權列於 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

如在研究中使用歌聲模型，請引用上游論文：

```bibtex
@article{hao2026yingmusicsingerplus,
  title={YingMusic-Singer: Controllable Singing Voice Synthesis with Flexible Lyric Manipulation and Annotation-free Melody Guidance},
  author={Hao, Chunbo and Zheng, Junjie and Ma, Guobin and Jiang, Yuepeng and Chen, Huakang and Tian, Wenjie and Chen, Gongyu and Chen, Zihao and Xie, Lei},
  journal={arXiv preprint arXiv:2603.24589},
  year={2026}
}
```

<p align="right"><a href="#readme-top">返回頂部 ↑</a></p>
