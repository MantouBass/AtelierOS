# AtelierOS（工坊台）

<img src="./AtelierOS.png" alt="AtelierOS 标志" width="128">

面向 Windows 的本地 AI 创作工作台与热插拔工坊插件宿主，集中管理 7 款 ComfyUI 创作插件、内置导演/写词 Agent、全局素材架与本地/在线生成服务。

`atelier-os` · `v0.5.0` · [English](README_EN.md) · [操作手册](docs/USER_GUIDE.md) · [ComfyUI 模型与节点清单](docs/MODELS_AND_WORKFLOWS.md) · [v0.5.0 发布说明](docs/RELEASE_NOTES_v0.5.0.md)

---

## 核心模块

- **工坊插件宿主（Studio Plugin Host）** 支持热插拔本地创作插件与一键体检，并在「启动 / 设置」全局托管本机 ComfyUI 算力连接与一键启停。
- **内置导演与写词 Agent（Built-in Director & Prompt Agent）** 直接停靠在制作台与出图/配音工作台右侧，协同修改剧本与分镜提示词，支持拖入参考图、文档或本地文件夹作为上下文并一键采纳回写。
- **资产与产物架（Artifact Shelf）** 统一管理项目大厅、定妆图、音频母带与视频交付产物，并支持跨插件复用素材。
- **API 供应商管理（API Provider Manager）** 统一配置在线文本/视觉模型供应商（内置 11 套主流预设及自定义兼容端点）与连通测试。

---

## 随库附带的 7 款 ComfyUI 工坊插件（`plugins/`）

| 插件目录 | 名称 | 核心能力 | 详细指引 |
| :--- | :--- | :--- | :--- |
| [`plugins/ai-film-studio`](plugins/ai-film-studio) | 全自动 AI 影棚 | 6 闸门短片/长片流水线（剧本 → 分镜 → 出图/ZIT 修复 → VoxCPM2 试音配音 → H3 视频 → SeedVR2 / 剪映包） | [GUIDE.md](plugins/ai-film-studio/GUIDE.md) |
| [`plugins/ai-music-studio`](plugins/ai-music-studio) | YuE2 AI 音乐工坊 | 3 闸门写歌/翻唱/纯音乐 + VoxCPM2 48kHz 歌手试音 + Krea2 封面 + `-14 LUFS` 母带 | [GUIDE.md](plugins/ai-music-studio/GUIDE.md) |
| [`plugins/krea2-image-lab`](plugins/krea2-image-lab) | Krea2 极清出图实验室 | 10 款 Krea2 风格与 10 套 LoRA，支持 `two_pass` / `usd_upscale` 单画布出图 | [GUIDE.md](plugins/krea2-image-lab/GUIDE.md) |
| [`plugins/moss-image-lab`](plugins/moss-image-lab) | MOSS-Spectrum 出图实验室 | MOSS-Image-Spectrum 写实/国风/胶片/动漫 25 步与 8 步出图 | [GUIDE.md](plugins/moss-image-lab/GUIDE.md) |
| [`plugins/qwen21-image-lab`](plugins/qwen21-image-lab) | Qwen-Image-2.1 出图实验室 | 千问 2.1 八步极速生图、人像与动漫预设 | [GUIDE.md](plugins/qwen21-image-lab/GUIDE.md) |
| [`plugins/krea2-moss-dual-lab`](plugins/krea2-moss-dual-lab) | Krea2+MOSS 极致双采实验室 | Krea2 一采构图 + MOSS SFT 二采精修 + 可选 TTP 分块 SeedVR2 放大 | [GUIDE.md](plugins/krea2-moss-dual-lab/GUIDE.md) |
| [`plugins/voxcpm2-voice-studio`](plugins/voxcpm2-voice-studio) | VoxCPM2 48kHz 声优与配音工坊 | 纯正向声学捏声 3 选 1 试音、声优库归档与中文表演指令可控克隆配音 | [GUIDE.md](plugins/voxcpm2-voice-studio/GUIDE.md) |

> **ComfyUI 模型、工作流与 Custom Nodes 清单**：全部精确模型文件名与 `ComfyUI/models/` 存放路径请查阅 [docs/MODELS_AND_WORKFLOWS.md](docs/MODELS_AND_WORKFLOWS.md)。  
> 如果你也想把自己的 ComfyUI API 工作流转为热插拔工坊插件，可使用仓库附带的 [docs/skills/comfyui-to-st-plugin/](docs/skills/comfyui-to-st-plugin/SKILL.md)。

---

## Windows 便携 ZIP 使用

1. 在 GitHub Releases 下载并完整解压 `AtelierOS-0.5.0-win64-*.zip` 到一个独立文件夹。
2. 如需单独挂载插件包，也可下载解压 `AtelierOS-Studio-Plugins-0.5.0.zip`（或直接使用本仓库 `plugins/` 目录）。
3. 确认 Windows 已安装 Microsoft Edge WebView2 Runtime，双击解压文件夹中的 `AtelierOS.exe`。
4. 在「启动」页连接本机 ComfyUI（默认 `http://127.0.0.1:8188`），在「工坊中心 → 挂载本地目录」导入插件即可开始创作。详细操作说明见 [docs/USER_GUIDE.md](docs/USER_GUIDE.md)。

便携版用户数据与配置保存在解压目录下的 `runtime/` 中。

---

## 本地开发

### 快速启停

依赖安装完成后，双击仓库根目录的 `打开 AtelierOS.cmd` 启动，双击 `关闭 AtelierOS.cmd` 停止。也可在根目录运行 `npm start` 或 `npm run dev` 启动，运行 `npm stop` 停止。

### 从零搭建环境

安装 Python 3.12 和 Node.js 18 或更高版本，然后在仓库根目录打开 PowerShell。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
npm ci
Push-Location frontend
npm ci
Pop-Location
```

如需自定义端口或 ComfyUI 地址，将 `.env.example` 复制为 `.env`，再编辑所需配置。默认后端端口为 `17651`，前端端口为 `3068`，ComfyUI 地址为 `http://127.0.0.1:8188`。

```powershell
Copy-Item .env.example .env
```

在仓库根目录激活虚拟环境后，可用以下命令构建 Windows 便携版。

```powershell
python scripts/build_test_release.py --test-only
```

也可运行 `.\build_windows.ps1`。

---

## 许可证与致谢

AtelierOS 采用 MIT 许可证，基于上游 LumenX 开发，并保留其版权声明 `Copyright (c) 2026 Alibaba`。[MIT 许可证](LICENSE)
