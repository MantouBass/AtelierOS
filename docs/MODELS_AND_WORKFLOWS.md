# AtelierOS 工坊插件与 ComfyUI 模型 / 节点清单（v0.5.0）

本文档整理自 `plugins/` 下全部 7 款官方适配工坊插件的实际脚本与工作流定义，列出每个环节使用的**精确模型文件名**、`ComfyUI/models/` 对应存放目录、必需的 **ComfyUI Custom Nodes** 与可选第三方音频依赖，便于在其他电脑部署或补齐模型文件。

> [!NOTE]
> - 仓库 `plugins/` 中已移除所有本机绝对路径与个人配置，运行脚本会自动按 `COMFYUI_ROOT` 环境变量、父级目录或当前工作目录定位本机 ComfyUI。
> - `ai-music-studio` 的 L4 零样本演唱换声依赖第三方仓库 `python-audio-separator` 与 `seed-vc`（总计约 188 MB），未打包入源码仓库，见下文第 4 节安装方式。

---

## 1. 7 款内置工坊插件总览

| 插件 ID (`plugins/<id>`) | 名称 | 核心能力 | 主要依赖引擎 | 使用指引 |
| :--- | :--- | :--- | :--- | :--- |
| `ai-film-studio` | 全自动 AI 影棚 | 6 闸门短片/长片流水线（剧本 → 分镜提示词 → 锚点出图/ZIT 局部修复 → VoxCPM2 试音配音 → H3 渲染 → SeedVR2 超分/FFmpeg 混音或剪映包导出） | ComfyUI + MOSS / Krea2 / Qwen2.1 + MiniMax H3 + SeedVR2 + VoxCPM2 | [GUIDE.md](../plugins/ai-film-studio/GUIDE.md) |
| `ai-music-studio` | YuE2 全自动 AI 音乐工坊 | 3 闸门歌曲/纯音乐/翻唱制作（词曲 → VoxCPM2 歌手试音/归档 → YuE2 出曲 → 可选 L4 演唱换声 + -14 LUFS 母带 + Krea2 封面） | ComfyUI 原生 YuE2 / SheetSage2 + Krea2 + VoxCPM2 + 可选 seed-vc | [GUIDE.md](../plugins/ai-music-studio/GUIDE.md) |
| `krea2-image-lab` | Krea2 极清出图实验室 | 10 款 Krea2 模型风格 + 10 套 LoRA + 二采（`two_pass`）与 USD 放大（`usd_upscale`）单画布出图 | ComfyUI + Krea 2 | [GUIDE.md](../plugins/krea2-image-lab/GUIDE.md) |
| `moss-image-lab` | MOSS-Image-Spectrum 出图实验室 | MOSS-Spectrum 写实/国风/胶片/动漫生图 | ComfyUI + MOSS-Image-Spectrum | [GUIDE.md](../plugins/moss-image-lab/GUIDE.md) |
| `qwen21-image-lab` | Qwen-Image-2.1 极速出图实验室 | 千问 2.1 八步极速生图与人像/动漫预设 | ComfyUI + Qwen-Image-2.1 | [GUIDE.md](../plugins/qwen21-image-lab/GUIDE.md) |
| `krea2-moss-dual-lab` | Krea2+MOSS 极致双采实验室 | Krea2 一采构图 + MOSS SFT 二采精修 + 可选 TTP 分块 SeedVR2 极清放大 | ComfyUI + Krea 2 + MOSS + SeedVR2 GGUF | [GUIDE.md](../plugins/krea2-moss-dual-lab/GUIDE.md) |
| `voxcpm2-voice-studio` | VoxCPM2 48kHz 声优与配音工坊 | 纯正向声学描述 3 选 1 试音池、声优库归档与中文表演指令可控克隆配音 | 本地 OpenBMB/VoxCPM2 48kHz（可选 ComfyUI `/free` 显存调度） | [GUIDE.md](../plugins/voxcpm2-voice-studio/GUIDE.md) |

---

## 2. 图像生成引擎模型清单

### A. MOSS-Image-Spectrum（`moss-image-lab` / `ai-film-studio`）

| 类别 | `ComfyUI/models/` 相对目录 | 模型文件名 | 说明 |
| :--- | :--- | :--- | :--- |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `moss_image_sft_int8_convrot.safetensors` | 官方 MOSS SFT 基础模型 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-PaxSinica_V3_int8_convrot-25步★★★★.safetensors` | 默认分镜与国风手绘/写实推荐 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss_Turbo-winpic_v1_int8-8步★★.safetensors` | 8 步极速预览 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-dirtyMossV2_int8_convrot-25步★★★★.safetensors` | 质感写实风 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-Moody-Mix-V6_int8_convrot-25步★★★.safetensors` | 情绪光影风 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-OneObsession_MOSS_BASE_v1-INT8-25步动漫★★★★.safetensors` | 动漫插画风 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-Photographic_sftInt810_int8-25步★★★.safetensors` | 摄影写实风 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-RayArtshoot_v1.2_int8_convrot-25步★★★.safetensors` | 人像摄影风 |
| Diffusion / UNet | `diffusion_models/Moss_image/` | `Moss-绮真RefinedRealism_v3050steps_int8-25步★★★.safetensors` | 细腻写实风 |
| LoRA | `loras/Moss_image/` | `KOOK-MOSS-SFT-观澜.safetensors` | 国风观澜 LoRA |
| LoRA | `loras/Moss_image/` | `复古电影胶片TJFilm Style_Moss_V1.safetensors` | 复古胶片质感 |
| LoRA | `loras/Moss_image/` | `狂热梦境（0.8-1.2）feverdream-epoch-07.safetensors` | 氛围梦境质感 |
| LoRA | `loras/Moss_image/` | `佳能超现实0.7 canon_moss 触发词c2n0n.safetensors` | 纪实相机质感 |
| LoRA | `loras/Moss_image/` | `好女孩0.6 nicegirls_v2_moss.safetensors` | 人像美化 |
| LoRA | `loras/Moss_image/` | `真实感滑块-2+4.5  PornMaster_Moss_Realism_slider_V1.safetensors` | 写实滑块 LoRA |
| LoRA | `loras/Moss_image/` | `超现实  ultra_real_moss_v2.safetensors` | 超现实增强 |
| Text Encoder | `text_encoders/` | `qwen3.5_9b_int8_convrot.safetensors` | 默认编码器（可选 `qwen3.5_9b_bf16.safetensors` / `qwen3.5_9b_ultra_uncensored_heretic_int8_convrot.safetensors`） |
| VAE | `vae/` | `flux2-vae_small.safetensors` | 默认 VAE（可选 `flux2-vae.safetensors`） |
| Upscale | `upscale_models/` | `OmniSR_X2_DIV2K.safetensors` | 2K/4K 放大使用 |
| ZIT 局部修复（可选） | `diffusion_models/z_image/` | `ZiT-超越真实BEYOND REALITY-V30.safetensors` | 搭配 `text_encoders/qwen_3_4b.safetensors` 与 `vae/ae.safetensors`（用于 `ai-film-studio` `--repair-image`） |

### B. Krea 2（`krea2-image-lab` / `ai-film-studio` / `ai-music-studio` 封面 / `krea2-moss-dual-lab` 一采）

| 类别 | `ComfyUI/models/` 相对目录 | 模型文件名 | 说明 |
| :--- | :--- | :--- | :--- |
| Diffusion / UNet | `diffusion_models/Krea2/` | `krea2_turbo_fp8_scaled.safetensors` | Krea2 Turbo FP8 原配（双采一采默认） |
| Diffusion / UNet | `diffusion_models/Krea2/` | `krea2_turbo_int8_convrot.safetensors` | Krea2 Turbo INT8 极速 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-serendipity_v30_int8_convrot.safetensors` | 通用写实摄影 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-intorealismAsian_krea2_v1_int8_convrot.safetensors` | 亚洲写实人像 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-intorealismKrea2_v40_int8_convrot.safetensors` | 电影写实综合 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-moodyKrea2Mix_v8_int8_convrot.safetensors` | 情绪质感电影风 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-rayArtshoot_v5_int8_convrot.safetensors` | 人像光影风 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-seeKrea2_genesis_v2_int8_convrot.safetensors` | 场景建筑概念 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-kALUAN_v03INT8_int8.safetensors` | 通用艺术写实 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-kWALUAN_v08INT8_int8.safetensors` | 质感融合版 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-AingmixKrea2Kroma_v10_int8_convrot-★★★真实唯美高清.safetensors` | 真实唯美高清 |
| Diffusion / UNet | `diffusion_models/Krea2/` | `Krea2-日常相机Softrealism_v10_int8-★★★★真实高清.safetensors` | 日常相机高清 |
| LoRA | `loras/Krea2-功能/` | `Krea2-四视图QuadView_krea2_v1.safetensors` | 影视角色 4 视图设定 |
| LoRA | `loras/Krea2-功能/` | `krea2_古韵国风优化版本.safetensors` | 古风/仙侠/历史 |
| LoRA | `loras/Krea2-功能/` | `Krea2-亚洲hina_krea2Turbo_lora_tqd_v4.0.safetensors` | 亚洲审美增强 |
| LoRA | `loras/Krea2-功能/` | `GPT_Image_2_Anime_Illustration_Style12138_c1-st6000.safetensors` | 动漫插画风格 |
| LoRA | `loras/Krea2-功能/` | `Kook_Krea-2-真实幻想（推荐lora权重0.5-0.7，0.5不锁脸，0.7锁脸）.safetensors` | 真实幻想 |
| LoRA | `loras/Krea2-功能/` | `krea2-Cc-MJ-影视柔光（权重0.8-1.2人物柔光滤镜，史诗场景都可以出）.safetensors` | 影视柔光滤镜 |
| LoRA | `loras/Krea2-功能/` | `krea2-Cc-MJ-风格滤镜（单独使用时权重0.5-1.0，搭配使用建议权重1.0-1.1）      .safetensors` | MJ 风格滤镜（注意原文件名前后空格） |
| LoRA | `loras/Krea2-功能/` | `krea2-Cc-Ins风-人像（权重0.7-1.2，网红人像，肢体动作美观）.safetensors` | 人像姿态增强 |
| LoRA | `loras/Krea2-功能/` | `krea2-Cc风情万种-风格（权重0.5-1.0）.safetensors` | 氛围风格 |
| Text Encoder | `text_encoders/` | `qwen3vl_4b_fp8_scaled.safetensors` | Krea2 编码器 |
| VAE | `vae/` | `qwen_image_vae.safetensors` | Krea2 VAE |
| Upscale | `upscale_models/` | `OmniSR_X4_DIV2K.safetensors` / `OmniSR_X2_DIV2K.safetensors` | USD 放大使用 |

### C. Krea2 + MOSS 极致双采放大（`krea2-moss-dual-lab`）
- **一采**：Krea2 系列（`krea2_turbo_fp8_scaled.safetensors` / `krea2_turbo_int8_convrot.safetensors` + `qwen3vl_4b_fp8_scaled.safetensors` + `qwen_image_vae.safetensors` + Krea2 功能 LoRA）
- **二采**：MOSS SFT 系列（`moss_image_sft_int8_convrot.safetensors` / 观澜 / 绮真等 + `qwen3.5_9b_int8_convrot.safetensors` + `flux2-vae_small.safetensors` + MOSS LoRA）
- **可选 TTP 分块 SeedVR2 极清放大**：`ComfyUI/models/SEEDVR2/seedvr2_ema_7b-Q8_K_M.gguf` + `ComfyUI/models/SEEDVR2/ema_vae_fp16.safetensors`（或同在 VAE 搜索目录）

### D. Qwen-Image-2.1（`qwen21-image-lab` / `ai-film-studio`）

| 类别 | `ComfyUI/models/` 相对目录 | 模型文件名 | 说明 |
| :--- | :--- | :--- | :--- |
| Diffusion / UNet | `diffusion_models/Qwen-image-2.1/` | `qwen-image-2.1-turbo-int8_convrot.safetensors` | 8 步极速默认主模型 |
| Diffusion / UNet | `diffusion_models/Qwen/` | `Qwen21-noctQUncensoredRealismBuiltOn_v40Base_int8_convrot.safetensors` | 写实人像预设 |
| Diffusion / UNet | `diffusion_models/Qwen/` | `Qwen21-rayQwen21_v1_int8_convrot.safetensors` | 艺术光影预设 |
| LoRA | `loras/Qwen_image/` | `Qwen-Image-2.1-LR-8step-lora-r128.safetensors` | 8 步加速必挂 LoRA |
| LoRA | `loras/Qwen_image/` | `Qwen21-亚洲hina_QwenImage2.1_asianMix_Lora_v3.0-rank64.safetensors` | 亚洲人像审美 LoRA |
| LoRA | `loras/Qwen_image/` | `Qwen21-任转漫Nick_2anime_QwenImage2.1.safetensors` | 动漫风格 LoRA |
| Text Encoder | `text_encoders/` | `qwen3vl_8b_fp8_heretic.safetensors` | 编码器（可选 `qwen3vl_8b_int8_convrot.safetensors`） |
| VAE | `vae/` | `qwen_image_2.1_vae_bf16.safetensors` | Qwen 2.1 VAE |
| Upscale | `upscale_models/` | `OmniSR_X2_DIV2K.safetensors` | 2K/4K 放大使用 |

---

## 3. 视频生成与视频超分模型清单（`ai-film-studio`）

对应插件内捆绑工作流：[H3长视频最优工作流.json](../plugins/ai-film-studio/workflows/H3长视频最优工作流.json)

| 环节 | `ComfyUI/models/` 相对目录 | 模型文件名 | 说明 |
| :--- | :--- | :--- | :--- |
| MiniMax H3 UNet | `diffusion_models/Minimax_H3/` | `Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors` | 默认锁定主模型；兼容可选 `Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors`、`minimax_h3_ref2va_pruned_w4a8_mixed.safetensors` |
| MiniMax H3 CLIP | `text_encoders/` | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | 默认（可选 `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`） |
| MiniMax H3 LoRA | `loras/minimax_h3/` | `pika_h3_flex_ref2va_v1_bf16.safetensors` | 默认 6 步 LCM 加速 LoRA；兼容可选 `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors` |
| MiniMax H3 VAE | `vae/` | `minimax_h3_video_vae_fp16.safetensors`、`minimax_h3_audio_vae_fp32.safetensors` | 视频 VAE（可选 `minimax_h3_video_vae_int8_convrot.safetensors`）与音频 VAE |
| H3 Latent Upscaler | `latent_upscale_models/` | `minimax_h3_latent_upscaler_3d_fp16.safetensors` | 潜空间放大模型 |
| TE-Speed-SeedVR2 超分 | `SEEDVR2/` | `seedvr2_ema_3b_fp8_e4m3fn.safetensors`、`ema_vae_fp16.safetensors` | 1080p / 2K 视频超分放大 |

---

## 4. 语音与音乐模型清单（`voxcpm2-voice-studio` / `ai-film-studio` / `ai-music-studio`）

| 环节 | 存放目录 | 模型/依赖名称 | 说明 |
| :--- | :--- | :--- | :--- |
| **VoxCPM2 48kHz 语音设计/克隆** | `ComfyUI/models/voxcpm/VoxCPM2/` | OpenBMB/VoxCPM2 官方权重（`model.safetensors` + `audiovae.pth` 及配置） | Python 环境需安装 `voxcpm` 与 `librosa` |
| **YuE2 音乐生成** | `ComfyUI/models/checkpoints/` | `yue2_3b_bf16.safetensors` | 默认主力（可选 `yue2_3b_int8_convrot.safetensors`） |
| **YuE2 翻唱 / 音频编码** | `ComfyUI/models/audio_encoders/` | `sheetsage2_bf16.safetensors` | Cover / SheetSage2 音频分析编码器 |
| **YuE2 风格 LoRA（可选）** | `ComfyUI/models/loras/yue2/` | `*.safetensors` | 放入即自动扫描 |
| **L4 演唱换声权重（可选）** | `ComfyUI/models/voice_swap/` | `UVR-MDX-NET-Voc_FT.onnx`、`DiT_seed_v2_uvit_whisper_base_f0_44k_bigvgan_pruned_ft_ema_v2.pth`、`campplus_cn_common.bin`、`rmvpe.pt` | `ai-music-studio` `--swap-voice` 人声分离与 F0 零样本音色替换 |

### `ai-music-studio` 换声外部开源依赖安装说明（未入库 `vendor/`）
`ai-music-studio` 的基础写歌/翻唱仅依赖 **ComfyUI 原生 YuE2 节点**，无需额外节点或 `vendor/`。如需使用 L4 零样本演唱换声（`--swap-voice`），请将以下两个开源项目安装到 ComfyUI Python 环境或克隆至 `plugins/ai-music-studio/vendor/`：
- `python-audio-separator`（对应目录 `vendor/python-audio-separator`）
- `seed-vc`（对应目录 `vendor/seed-vc`）

---

## 5. ComfyUI Custom Nodes 节点依赖汇总

| 节点包名 (`ComfyUI/custom_nodes/`) | 所需插件 | 核心作用 |
| :--- | :--- | :--- |
| **ComfyUI 核心原生** | 全系列、`ai-music-studio`、`qwen21-image-lab` | `nodes_yue2.py`、`nodes_audio_encoder.py`、`nodes_qwen.py`、`ManualSigmas`、`CreateVideo`、`SaveVideo` |
| `ComfyUI-Spectrum-MOSS` | `moss-image-lab`、`krea2-moss-dual-lab`、`ai-film-studio` | `SpectrumMOSSImageAdaptive`、`SkipLayerGuidanceDiTSimple` |
| `ComfyUI_UltimateSDUpscale` | `krea2-image-lab`、`ai-film-studio` | Krea2 USD 放大（`UltimateSDUpscale`） |
| `ComfyUI-Easy-Use` | 生图全系列 | `easy cleanGpuUsed` 显存清理 |
| `ComfyUI-MiniMaxH3-lanxi` | `ai-film-studio` | `LanxiH3Studio`、`LanxiH3LongVideo`、`LanxiH3LatentCache` |
| `ComfyUI-KJNodes` | `ai-film-studio` | `MiniMaxH3MemoryEfficientSageAttentionPatch` |
| `ComfyUI-TE-Speed-SeedVR2` | `ai-film-studio`、`krea2-moss-dual-lab` | `TESpeedSeedVR2Loader`、`TESpeedSeedVR2Integrated` |
| `ComfyUI-VideoHelperSuite` | `ai-film-studio` | `VHS_LoadVideoPath`、`VHS_VideoCombine`、`VHS_VideoInfoLoaded` |
| `Goohaitools-comfyui` / `ComfyUI-WD14-Tagger` / `ComfyUI_Comfyroll_CustomNodes` | `ai-film-studio`（仅 ZIT 局部修复） | `GH_MaskCropV2`、`GH_CropRestore`、`WD14Tagger|pysssss`、`CR Prompt Text` |

---

## 6. 音视频基础工具

- **FFmpeg / FFprobe**：`ai-film-studio`（混音、双通 `-16 LUFS` 标准化、字幕压制、抽 QA 帧）与 `ai-music-studio`（`-14 LUFS` FLAC/MP3 母带与封面嵌入）需要 `ffmpeg` 与 `ffprobe`。桌面便携版已内置精简 `bin/ffmpeg.exe`；独立运行插件时建议将完整版 FFmpeg 放入系统 `PATH` 或 ComfyUI 便携根目录的 `ffmpeg-8.0.1-full_build/bin/`。
