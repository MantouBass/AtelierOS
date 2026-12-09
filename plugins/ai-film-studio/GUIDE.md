# 全自动 AI 影棚（AI Film Studio）使用指引

## 用途简介

**全自动 AI 影棚** 是面向 ComfyUI 与 Script Toolbox 的 6 闸门 AI 短片/长片制片工作台，打通「剧本与中文台词表演谱 → 多引擎定妆锚点图 → VoxCPM2 48kHz 试音选角与可控克隆 → MiniMax H3 4 步加速分镜渲染 → SeedVR2 视频超分与 -16 LUFS 母带封装」全链路。所有项目产物自动隔离在 `ComfyUI/output/AI_Film_Studio/<project_id>/` 下，并自动导出至全局「素材架」。

## 快速上手（6 闸门流程）

- **项目大厅与输出目录**：在大厅点击「新建影视项目」创建新剧集，每张项目卡带支持点击删除按钮（二次确认清理本地项目文件夹）；进入项目后点顶栏「打开目录」直达默认保存路径 `ComfyUI/output/AI_Film_Studio/<project_id>/`（无需在 ST 设置页另配存储根目录）。
- **闸门 1 · 剧本与表演谱**：进入项目后，在右侧「导演协助」输入故事题材、角色与氛围，生成剧本、中文台词表演谱与《全集字数与时长核算表》（按 `3.3–3.6` 字/秒精算，单镜 `standalone` 建议 `≤42` 字、硬红线 `≤15s`），并标注每个场景机位朝向（避免 180° 轴线反转）及对白起声零滞后；审阅后点「采纳并直接保存」，满意后点右下角「确认本阶段，进入：分镜提示词与生图方案 →」。
- **闸门 2 · 分镜提示词与生图方案**：点「编译为可执行配置」把剧本自动编译到 `project.json` 并执行 Linter `0A–0K` 体检（含对白起声零滞后 `0I-5`、180° 空间轴线 `0J` 及全自动影视运镜防呆板校验 `0K`）；如有报错点「让 AI 修复当前校验错误」一键自修。系统自动附带 MOSS `paxsinica_v3` 纯手绘灰度 4/6/8 宫格分镜视觉预演（自动继承角色/场景族裔锚点、物理去色、按真实镜号标号），无需另选参数。随后确认生图引擎与清晰度，生成交接书并停下；接手的执行端按已批准参数点「批量生成定妆锚点图」。
- **闸门 3 · 定妆锚点图验收**：有宫格时先输出黑白预演；也支持一键先出黑白分镜（`--storyboard-only`），看完再生成高清定妆图。在画廊逐张放大验收角色四视图、场景与道具锚点图。局部瑕疵可点单图「ZIT 局部修图」，构图不满意可点「重出此图」。
- **闸门 4 · 试音选角与配音预合成**：点「生成试音池」（VoxCPM2 48kHz 3 选 1）对照角色定妆照试听 Take A/B/C，点「拍板此轨」锁角；全部锁角后点「预合成旁白与台词 WAV」自动完成配音与 H3 时长校准。
- **闸门 5 · 开拍前听音与分镜渲染**：逐句试听预合成音频（单句可重配），确认 `megapixels`（默认 `1.0`）后点底部「批量渲染 H3 分镜视频」。
- **闸门 6 · 分镜终审与最终交付**：在审片台核对每个分镜与尾帧衔接，先选画面放大档（`1080p` / `2K` / `不放大`），再二选一最终交付模式：**① FFmpeg 一步到位成片（`05_master/`，默认必带同名自动装载 ASS/SRT 字幕，可选转场与硬烧 `_SUB.mp4`）** 或 **② 导出跨电脑剪映交付包（`06_jianying_draft/`，含零依赖 `一键导入剪映.cmd` 与 `00_交付说明.md`，直接整包发同事双击导入剪映）**；交付卡片支持直接下载字幕/说明或一键打开 `05_master` / `06_jianying_draft` 目录。

## 换执行器或换电脑（闸门 ② 通过后）

**默认由 WorkBuddy 从 Gate ③ 接管 Stage 5–7 的本地执行**。导演把已验收的生图方案、项目相对路径、下一步命令和停点填进[交接模板](./references/HANDOFF_TO_EXECUTOR.md)，另存为项目内的 `HANDOFF_TO_EXECUTOR.md` 后停下。无需转发整段聊天记录。

WorkBuddy、豆包（Doubao）、Antigravity、ZCode、Codex、Claude Code、Cursor 等客户端，只要能直接或通过 MCP 读文件并执行命令，就能使用同一个 `.agents/skills/` CLI。换电脑时一并带上项目和所引用素材；在接收端按本机路径运行 `studio_adapter.py preflight`、`capabilities`、`projects`，用 `manifest` 核对闸门。每道闸门停下等验收，不自动关闭 ComfyUI。[命令、JSON 返回与错误处理](./references/multi-agent-and-longfilm-guide.md)。

## 参数说明

- **生图引擎（`image_backend`）**：
  - `MOSS-Image-Spectrum`：高写实、精准空间构图与长文排版控制，支持 `1080p`（默认）/ `2K` / `4K` 分辨率档。
  - `Krea 2 双采极清`：写实肤质、东亚人物与电影级光影，**无 `1080p/2K/4K` 选项**，仅提供原生双档：`默认二采（快/稳）`（`two_pass`，16:9 约 `1920x1088`）与 `二采 + USD 放大`（`usd_upscale`，16:9 约 `2880x1632`）。
  - `Qwen-Image 2.1`：复杂中文构图、国风与二次元表现优秀，支持 `1080p` / `2K` / `4K`。
- **配音与试音轨数（`audition_takes`）**：配音固定为 **OpenBMB/VoxCPM2 48kHz**，无需选择引擎。可选 1/2/3 轨，默认 3 轨（A/B/C 对比）；定角后用该角色声线克隆旁白与台词。
- **H3 视频画幅像素（`megapixels`）**：默认 `1.0 MP`（标准平衡）；快速预览可选 `0.75 MP`，追求更高细腻度可选 `1.25 MP`。其余 H3 核心参数（`pika_h3_flex_ref2va_v1` 6 步 `lcm` + 官方 `ManualSigmas` + 闭环漂移校正 `drift_anchor=0.35`）已锁定最佳实践。
- **最终交付模式（`upscale_preset` + `delivery_mode`）**：先选画面放大（`1080p` 推荐 / `2K` / `不放大`），再二选一最终交付：
  - `ffmpeg_master`（`05_master/`）：FFmpeg 一步到位成片（无损直拷 + 侧链闪避 + ADR 混响 + `-16 LUFS`），**默认必带同名装载版 ASS 字幕与 SRT 备份**；可选镜间转场（`无` / `柔和溶解` / `黑场淡入淡出`）与「额外硬烧 ASS 字幕版（`_SUB.mp4`，RTX `h264_nvenc` 加速）」。
  - `jianying_draft`（`06_jianying_draft/`）：不重复封装 MP4，生成便携相对路径映射的多轨明文剪映草稿（主视频轨保留 40% 原环境音 + 独立旁白轨 + 自动收拢进 `02_audio/bgm/` 的配乐轨 + 精准字幕轨）与 `一键导入剪映.cmd`，同事解压整包到任意盘符双击即可零丢素材导入。

## 依赖模型与节点清单

- **文生图模型**：`ComfyUI/models/diffusion_models/Krea2/`（Krea2 系列）、MOSS-Image / Qwen-Image 2.1 对应 UNet、Text Encoder 与 VAE，以及 `ComfyUI/models/upscale_models/OmniSR_X4_DIV2K.safetensors`（Krea2 USD 放大可选）。
- **语音合成模型**：`ComfyUI/models/voxcpm/VoxCPM2/`（OpenBMB VoxCPM2 48kHz 本地权重）。
- **视频生成与超分模型**：MiniMax H3 主模型 `Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors`、默认加速 LoRA `pika_h3_flex_ref2va_v1_bf16.safetensors`（兼容回退 `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors`），以及可选超分目录 `ComfyUI/models/SEEDVR2/`。
- **运行依赖**：本机或局域网 ComfyUI（默认 `127.0.0.1:8188`）、ComfyUI 便携 Python 与 FFmpeg。

## 常见问题与排错

- **体检提示 ComfyUI 未连接**：点击顶栏「体检」抽屉里的「手动启动本机 ComfyUI」等待上线，或检查「绑定」中的 ComfyUI 地址是否正确。本插件绝不会在任务结束后自动关闭 ComfyUI。
- **编译配置后出现校验报错**：错误信息会直接列出具体规则码（如 `0D`/`0F`/`0I`/`0I-5`/`0J`）或缺失字段名，直接点击右侧「让 AI 修复当前校验错误」即可自动补全并重新校验。
- **旁白镜出现人物张嘴或声线漂移**：确保纯旁白镜在分镜描述中明确所有出镜人物闭嘴，且声音人设卡 `instruct` 仅写纯正向音色词（禁止出现「轻叹/气声」及「不要/非XX腔」等负向词）。
- **显存紧张导致中途 OOM**：H3 渲染已默认开启分镜间自动 `/free` 释放显存；若 16GB 显存下高分辨率报错，可将 `megapixels` 降为 `0.75` 或先选择 `SeedVR2 1080p` 收尾。
