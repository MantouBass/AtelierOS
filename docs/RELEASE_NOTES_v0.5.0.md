# AtelierOS v0.5.0

面向 Windows 的本地 AI 创作工作台与热插拔 ComfyUI 工坊插件宿主（影视 / 音乐 / 出图 / 声优一体化）。  
A Windows-ready local AI creative workstation & hot-pluggable ComfyUI Studio Plugin Host.

---

## 本次发布亮点 · Highlights

- **全局 ComfyUI 算力托管与一键启停优化**：在「启动」与「设置」一次配置本机 ComfyUI，全部分装/新增工坊插件自动继承使用；清理冗余子进程环境变量、缩短本地端口探测等待，冷/热启动更快更稳。
- **7 款即装即用工坊插件全量收录（随仓库 `plugins/` 与独立插件包发布）**：
  - `ai-film-studio`（v3.14.2）：6 闸门全自动 AI 影棚（剧本与中文表演谱 → 提示词与黑白分镜预演 → 三引擎出图 & ZIT 局部修复 → VoxCPM2 48kHz 试音选角 → MiniMax H3 渲染 → SeedVR2 超分 & FFmpeg 双通 `-16 LUFS` 混音 / 剪映草稿交付）。
  - `ai-music-studio`（v1.1.0）：YuE2 原生 3 闸门 AI 音乐与专辑封面工坊。
  - `krea2-image-lab`、`moss-image-lab`、`qwen21-image-lab`、`krea2-moss-dual-lab`：4 款独立图像实验室（涵盖 Krea2 双采与 USD 放大、MOSS Spectrum、Qwen 2.1 八步极速、Krea2 一采 + MOSS 二采 + TTP SeedVR2 分块放大）。
  - `voxcpm2-voice-studio`：VoxCPM2 48kHz 声优捏声 3 选 1 试音池、声优库归档与可控克隆配音工坊。
- **内置导演 / 写词 Agent & 精准紧凑三栏工作台**：移除独立外部助手页，转为各插件工作台内置协同 Agent；宽屏默认三栏停靠、支持上下拖拽调整编辑区/对话区比例、拖入参考图/文档/文件夹，卡片按钮与全屏排版全面收紧优化。
- **完整本地模型与节点清单**：新增 [docs/MODELS_AND_WORKFLOWS.md](https://github.com/MantouBass/AtelierOS/blob/main/docs/MODELS_AND_WORKFLOWS.md) 与 [docs/USER_GUIDE.md](https://github.com/MantouBass/AtelierOS/blob/main/docs/USER_GUIDE.md)，明确每个插件使用的模型文件名、存放目录与节点依赖。

---

## 下载与校验 · Downloads & Checksums

| 文件 | 说明 | SHA-256 |
| :--- | :--- | :--- |
| `AtelierOS-0.5.0-win64-20261209-104122.zip` | Windows 64 位空白便携整包（含 `AtelierOS.exe` 与运行依赖，解压即用） | `bd7fa2948148349e93f6ce8ed37eb6b18f58f6271f1c0e378ec2fd9485cc2844` |
| `AtelierOS-0.5.0-win64-20261209-104122.sha256` | 便携整包 SHA-256 校验文件 | — |
| `AtelierOS-Studio-Plugins-0.5.0.zip` | 7 款 ComfyUI 工坊插件整合包（含《模型与节点清单》与《操作手册》） | `4b277ef319b0440c83717d7e60c6206c0adb686d5bc53875d567e8a895a7b3b1` |
| `AtelierOS-Studio-Plugins-0.5.0.sha256` | 插件整合包 SHA-256 校验文件 | — |

### 快速使用
1. 下载并完整解压 `AtelierOS-0.5.0-win64-20261209-104122.zip` 与 `AtelierOS-Studio-Plugins-0.5.0.zip` 到独立目录。
2. 确认本机已安装 Microsoft Edge WebView2 Runtime 与 ComfyUI，双击 `AtelierOS.exe`。
3. 在「启动 / 设置」配置本机 ComfyUI 地址（默认 `http://127.0.0.1:8188`），在「工坊中心 → 挂载本地目录」导入解压出来的插件文件夹即可开始创作。

> 注：`ai-music-studio` 的 L4 零样本演唱换声（`--swap-voice`）需按《模型与节点清单》额外安装开源依赖 `python-audio-separator` 与 `seed-vc`，基础 YuE2 出曲与歌手试音开箱即可使用。
