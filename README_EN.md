# AtelierOS

<img src="./AtelierOS.png" alt="AtelierOS logo" width="128">

A Windows-ready local AI creative workstation and hot-pluggable Studio Plugin Host for managing 7 ComfyUI creative plugins, built-in Director & Prompt Agents, project assets, and local/online generation services.

`atelier-os` · `v0.5.0` · [简体中文](README.md) · [User Guide (ZH)](docs/USER_GUIDE.md) · [ComfyUI Models & Workflows (ZH)](docs/MODELS_AND_WORKFLOWS.md) · [Release Notes v0.5.0](docs/RELEASE_NOTES_v0.5.0.md)

---

## Core Modules

- **Studio Plugin Host** mounts hot-pluggable local creative plugins with preflight verification and manages global ComfyUI compute profiles and one-click start/stop.
- **Built-in Director & Prompt Agent** docks directly inside workbenches to refine screenplays and image/audio prompts, accepting dragged reference images, documents, or local folders as context.
- **Artifact Shelf & Project Hub** organizes projects, anchor turnarounds, cover art, 48kHz voice masters, and final video deliverables for cross-plugin reuse.
- **API Provider Manager** configures online LLM/vision providers (11 built-in presets plus custom OpenAI/Gemini/Anthropic compatible endpoints) with one-click connectivity tests.

---

## Bundled ComfyUI Studio Plugins (`plugins/`)

| Plugin Directory | Name | Capabilities | Guide |
| :--- | :--- | :--- | :--- |
| [`plugins/ai-film-studio`](plugins/ai-film-studio) | AI Film Studio | 6-gate short/long film pipeline (Screenplay -> Prompts & Grayscale Storyboard -> MOSS/Krea2/Qwen2.1 & ZIT Repair -> VoxCPM2 48kHz Casting/Dubbing -> MiniMax H3 -> SeedVR2 / `-16 LUFS` Master or Jianying Draft) | [GUIDE.md](plugins/ai-film-studio/GUIDE.md) |
| [`plugins/ai-music-studio`](plugins/ai-music-studio) | YuE2 AI Music Studio | 3-gate song/instrumental/cover studio powered by native ComfyUI YuE2 + VoxCPM2 48kHz singer audition + Krea2 cover + `-14 LUFS` mastering | [GUIDE.md](plugins/ai-music-studio/GUIDE.md) |
| [`plugins/krea2-image-lab`](plugins/krea2-image-lab) | Krea2 Image Lab | 10 Krea2 style models + 10 LoRA recipes with `two_pass` and `usd_upscale` | [GUIDE.md](plugins/krea2-image-lab/GUIDE.md) |
| [`plugins/moss-image-lab`](plugins/moss-image-lab) | MOSS-Spectrum Image Lab | MOSS-Image-Spectrum photoreal, Chinese aesthetics, film, and anime presets | [GUIDE.md](plugins/moss-image-lab/GUIDE.md) |
| [`plugins/qwen21-image-lab`](plugins/qwen21-image-lab) | Qwen-Image-2.1 Lab | 8-step turbo Qwen-Image-2.1 portrait, realism, and anime image generation | [GUIDE.md](plugins/qwen21-image-lab/GUIDE.md) |
| [`plugins/krea2-moss-dual-lab`](plugins/krea2-moss-dual-lab) | Krea2 + MOSS Dual Lab | Two-stage Krea2 + MOSS SFT refinement with optional TTP tiled SeedVR2 upscaling | [GUIDE.md](plugins/krea2-moss-dual-lab/GUIDE.md) |
| [`plugins/voxcpm2-voice-studio`](plugins/voxcpm2-voice-studio) | VoxCPM2 48kHz Voice Studio | Positive acoustic 3-take voice audition, reusable voice cast archive, and controllable Chinese prosody cloning | [GUIDE.md](plugins/voxcpm2-voice-studio/GUIDE.md) |

> **Exact ComfyUI Models, Folders & Custom Nodes**: See [docs/MODELS_AND_WORKFLOWS.md](docs/MODELS_AND_WORKFLOWS.md) for every `.safetensors` / `.pth` / `.gguf` / `.onnx` filename and its `ComfyUI/models/` location.  
> To convert your own ComfyUI API workflow JSON into an AtelierOS studio plugin, check [docs/skills/comfyui-to-st-plugin/](docs/skills/comfyui-to-st-plugin/SKILL.md).

---

## Windows Portable ZIP Usage

1. Download and extract the entire `AtelierOS-0.5.0-win64-*.zip` from GitHub Releases into a dedicated folder.
2. Optionally extract `AtelierOS-Studio-Plugins-0.5.0.zip` (or use `plugins/` from this repository).
3. Ensure Microsoft Edge WebView2 Runtime is installed on Windows, then double-click `AtelierOS.exe`.
4. Connect local ComfyUI (default `http://127.0.0.1:8188`) and mount plugin directories under **Workshop Center**.

Portable data stays in the `runtime/` directory inside the extracted folder.

---

## Local Development

### Quick Launch on Windows

Once dependencies are installed, double-click `打开 AtelierOS.cmd` in the repository root to start AtelierOS and `关闭 AtelierOS.cmd` to stop it. From the root, you can also run `npm start` or `npm run dev` to start, and `npm stop` to stop.

### Fresh Environment Setup

Install Python 3.12 and Node.js 18 or later, then open PowerShell in the repository root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
npm ci
Push-Location frontend
npm ci
Pop-Location
```

To customize ports or the ComfyUI URL, copy `.env.example` to `.env` and edit as needed (defaults: backend `17651`, frontend `3068`, ComfyUI `http://127.0.0.1:8188`).

```powershell
Copy-Item .env.example .env
```

To build the Windows portable package from an active virtual environment:

```powershell
python scripts/build_test_release.py --test-only
```

You can also run `.\build_windows.ps1`.

---

## License and Attribution

AtelierOS is licensed under MIT and builds on LumenX, whose original copyright notice is `Copyright (c) 2026 Alibaba`. [MIT License](LICENSE)
