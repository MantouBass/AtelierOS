# AtelierOS（工坊台）操作手册（v0.5.0）

**AtelierOS** 是一款面向 Windows 的本地 AI 创作工作台与工坊插件宿主，将本地 **ComfyUI 算力**、**VoxCPM2 本地语音引擎** 与 **在线大模型 API** 统一整合在一个紧凑工作台内，所有项目与产物均保存在你自己的电脑磁盘上。

---

## 1. 运行环境要求

- **操作系统**：Windows 10 / 11（64 位）
- **桌面运行依赖**：Microsoft Edge WebView2 Runtime（Windows 11 默认自带）
- **本地算力后端**：ComfyUI（推荐便携版；按需部署所需模型与节点，详见 [ComfyUI 工作流与模型清单](./MODELS_AND_WORKFLOWS.md)）
- **在线大模型 API（可选）**：用于内置导演 Agent、提示词润色或图像反推

---

## 2. 安装与启动方式

### 方式 A：Windows 便携版（推荐，开箱即用）
1. 前往 GitHub Releases 下载最新 `AtelierOS-0.5.0-win64-*.zip`。
2. **完整解压**到一个独立文件夹（例如 `D:\Apps\AtelierOS\`），双击 `AtelierOS.exe`。
3. 所有配置文件、数据库、缓存和日志都会存放在解压同级目录的 `runtime/` 下；**不要只复制 `.exe`**，也不要跳过 `_internal/`。

### 方式 B：从源码运行
1. 安装 Python 3.12 与 Node.js 18+。
2. 在仓库根目录执行：
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements-dev.lock
   npm ci
   Push-Location frontend; npm ci; Pop-Location
   ```
3. 双击 `打开 AtelierOS.cmd`（或运行 `npm start`）启动，使用完毕运行 `关闭 AtelierOS.cmd`（或 `npm stop`）。

---

## 3. 首次使用三步配置

### 第一步：连接与启停本机 ComfyUI
1. 启动软件进入 **「启动」** 页，右侧「引擎与服务实时状态」卡片会自动探测本地服务（核心后台 `:17651`、ComfyUI `:8188`、VoxCPM2 48kHz）。
2. 如需修改 ComfyUI 地址或设置一键启停命令，点击 **「配置 / 检查 ComfyUI」**（或在顶部导航进入 **「设置 → ComfyUI 与保存位置」**）：
   - 填写本地/局域网 ComfyUI URL（默认 `http://127.0.0.1:8188`）。
   - 配置 ComfyUI 根目录后，可在「启动」页直接点击 **「启动 ComfyUI」/「关闭 ComfyUI」**，无需在外部反复切换黑框窗口。
3. 配置好全局 ComfyUI 后，**所有已挂载及后续新增的工坊插件都会自动复用这组 ComfyUI 连接**。

### 第二步：挂载工坊插件（支持仓库自带的 7 款插件）
1. 进入 **「工坊中心」**，点击 **「挂载本地目录」**（或批量扫描）。
2. 如果你使用本仓库源码，选择 `plugins/` 下的任意插件目录（若使用独立便携包，可下载 Release 中的 `AtelierOS-Studio-Plugins-0.5.0.zip` 解压后挂载）：
   - `ai-film-studio`（全自动 AI 影棚）
   - `ai-music-studio`（YuE2 全自动 AI 音乐工坊）
   - `krea2-image-lab`（Krea2 极清出图实验室）
   - `moss-image-lab`（MOSS-Image-Spectrum 出图实验室）
   - `qwen21-image-lab`（Qwen-Image-2.1 极速出图实验室）
   - `krea2-moss-dual-lab`（Krea2+MOSS 极致双采实验室）
   - `voxcpm2-voice-studio`（VoxCPM2 48kHz 声优与配音工坊）
3. 在「设置 → API 供应商」配置好在线模型后，进入插件只需通过 **「绑定」** 指定要使用的在线文本/视觉模型（支持 DeepSeek、Kimi、智谱 GLM、通义千问、火山方舟、OpenAI 等 11 套主流预设及自定义 OpenAI/Gemini/Anthropic 兼容端点），点击「测试连接」验证通过即可。

---

## 4. 核心工作区使用指南

### 4.1 制作台与内置「导演 / 写词 Agent」
- **多阶段闸门型插件**（如 `ai-film-studio`、`ai-music-studio`）：
  - 顶部阶段轨展示全部闸门进度，按步骤推进并人工确认，不跳步乱跑 GPU。
  - **导演协助面板**：宽屏（`>=1280px`）自动停靠右侧，支持拖动上下分栏条自由调整编辑区/对话区比例，也支持拖入或粘贴参考图片、文本/表格/文档甚至选择本地文件夹路径让导演读取。
  - 导演回复包含完整文稿或配置片段时，点击 **「采纳并直接保存」** / **「填入草稿」** 即可回写左侧当前步骤文档。
- **单画布实验室型插件**（4 款出图工坊 + VoxCPM2 声优工坊）：
  - **左侧**：模型、LoRA、比例、分辨率、种子等核心参数栏（支持拖拽或折叠）。
  - **中间**：画廊/试音结果区 + 底部可拖动高度的 **提示词创作台**，每张图片卡片保留模型标签与种子，支持一键 **「重绘同款」**、单张对比与删除。
  - **右侧（宽屏三栏）**：**AI 写词 / Agent 侧栏**默认与中间提示词框对齐高度，支持上下拖动分界线放大对话区，支持拖入参考图反推提示词、一键回填提示词框。

### 4.2 项目大厅与全局素材架
- **项目大厅**：按紧凑卡片展示当前插件的全部项目，支持一键新建、切换或打开项目本地目录。
- **全局素材架（Artifact Shelf）**：点击顶栏工具区 **「素材架」**，可跨插件浏览已生成的定妆图、封面图、声优母带与视频产物；例如 `voxcpm2-voice-studio` 归档的声优可直接被 `ai-film-studio` / `ai-music-studio` 复用，`krea2-image-lab` 生成的定调图可直接交给影棚或音乐封面使用。

---

## 5. 导出自己的 ComfyUI 工作流为插件

仓库 [docs/skills/comfyui-to-st-plugin/](../docs/skills/comfyui-to-st-plugin/SKILL.md) 随附标准转换工具：
- `inspect_comfy_workflow.py`：静态扫描任意 ComfyUI API 工作流 JSON 的可调节参数节点。
- `verify_st_plugin.py`：一键自检插件 `studio.plugin.json`、适配器协议与语法规范。

---

## 6. 常见问题排查

1. **升级便携版会丢失我的项目和 API Key 吗？**
   - 用户项目、`output/`、已挂载插件记录与本地保存的 API 密钥都在 `runtime/` 内。更新时请保留原 `runtime/`，不要跨机器直接复制加密保险库文件。
2. **启动页提示 `ComfyUI 离线` 或 `找不到模型`？**
   - 检查本机 ComfyUI 是否已启动且端口与设置一致（默认 `http://127.0.0.1:8188`）。
   - 对照 [ComfyUI 工作流与模型清单](./MODELS_AND_WORKFLOWS.md) 确认对应插件所需的 UNet / CLIP / VAE / LoRA 文件名与存放目录一致。
3. **如何查看运行日志排错？**
   - 桌面端启动与运行时日志位于 `runtime/logs/desktop.log`，也可在软件内「设置 → 关于 / 状态」查看实时诊断路径。
