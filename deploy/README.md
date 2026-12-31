# Song of Theseus — Docker deployment

## Windows

1. Install Docker Desktop with the WSL 2 backend and start it.
2. Enable NVIDIA GPU support for Docker Desktop.
3. Extract the full deployment bundle and double-click `deploy.bat`. It builds the container from the included source; the first build may take several minutes.
4. Open [http://localhost:23253](http://localhost:23253). The first-run setup downloads model weights into `data/`.

The deployment folder can be downloaded from the [latest deployment bundle](https://github.com/Huddle-Up-Forge/song-of-theseus/releases/download/deploy-latest/song-of-theseus-deploy.zip). To stop the service, run `stop.bat`.

## Linux

Install Docker Compose and the NVIDIA Container Toolkit, extract the full deployment bundle, then run:

```sh
./deploy.sh
```

The model files, workspaces, and So-VITS-SVC voice library remain in the `data/` directory beside the Compose file. The deployment ZIP includes the application source and builds the container locally, so GHCR authentication is not required. Set `YINGSTUDIO_PORT` to use a different host port.

## Model sources

The setup page downloads YingMusic-Singer-Plus and Whisper large-v3 from their pinned Hugging Face revisions and htdemucs from its upstream checkpoint host. You can also upload local files from Settings. Model weights are stored in `data/models/` and are not part of this deployment bundle.

YingMusic-Singer-Plus is the default singing engine. To try SoulX-Singer, open **设置与模型** (Settings & models) and download **SoulX-Singer**. The installer fetches about 3 GB of weights, the inference code and isolated Python dependencies. You can also upload the official `model.pt` and `rmvpe.pt` separately or as a ZIP, then click Download to install the remaining files. The engine picker above the workflow saves the selection for each rewrite or MIDI project. Switching keeps the same lyrics and timing with separate vocal takes for each engine.

For optional voice conversion, open **换声歌手库** in the sidebar. Install So-VITS-SVC and its public weights, or upload the pinned public weights using the provided links. Import a singer’s `.pth` weights and matching JSON configuration directly or in a single ZIP. No training dataset is needed. Runtime files and public weights are stored under `data/models/`, and imported singer models under `data/voice-models/`. The conversion process shares the single GPU queue and exits after each job. Review [third-party notices](../THIRD_PARTY_NOTICES.md) for upstream terms.

The container includes the Song of Theseus source under AGPL-3.0-only and the pinned YingMusic-Singer-Plus inference source. Its upstream notices are included in the image and repository. Model weights are downloaded separately on first use.

## GPU support

- [Docker Compose GPU access](https://docs.docker.com/compose/how-tos/gpu-support/)
- [NVIDIA CUDA on WSL](https://docs.nvidia.com/cuda/wsl-user-guide/)
