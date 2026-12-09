# MOSS-Image-Spectrum 出图实验室使用指南

## 用途简介

这是 Script Toolbox 中独立的 MOSS 文生图工作台，适合制作影视参考图、人物定妆、风景概念图和动漫插画。填写画面提示词并选择参数后，点击「立即生成 MOSS 图片」提交 ComfyUI。成图会显示在画廊，保存到 `ComfyUI/output/AI_Image_Lab/moss/`，并同步至全局「素材架」，方便在影棚或视频项目中选用。画廊记录位于 `workspace_dir/<project_id>/gallery_manifest.json`。

## 参数说明

正向提示词必填，适合按主体、构图、环境、光线与材质的顺序描述画面。负向提示词可以用来排除文字、水印、边框等元素。风格菜单提供十套预设，默认 `paxsinica_v3` 适合影视写实和国风人像，`turbo_8step` 适合快速试构图。LoRA 菜单提供八个选项，默认 `none` 沿用所选风格的内置配置。选中 `canon_real` 时，后端会按需追加触发词 `c2n0n`。画幅支持横屏、竖屏、方形及两种经典比例，分辨率可选 1080p、2K 和 4K，实际像素尺寸随画幅变化。种子留空时自动随机，固定种子可用于对比提示词调整的效果。画廊卡片可保留提示词及其余生图参数，换一个种子再生成一张。

## 模型与节点依赖

工作台复用 AI Film Studio 的 MOSS 后端。UNet 权重位于 `ComfyUI/models/diffusion_models/Moss_image/`，LoRA 位于 `ComfyUI/models/loras/Moss_image/`。默认文本编码器是 `qwen3.5_9b_int8_convrot.safetensors`，默认 VAE 是 `flux2-vae_small.safetensors`。常规风格使用 Spectrum 加速节点 `SpectrumMOSSImageAdaptive`、注意力与跳层引导节点，工作流也依赖 `easy cleanGpuUsed`。4K 档需要 `ComfyUI/models/upscale_models/OmniSR_X2_DIV2K.safetensors`，后端通过放大与缩放适配所选画幅。

## 常见问题与排错

体检显示 ComfyUI 未连接时，检查连接绑定的地址和端口。本机默认地址是 `http://127.0.0.1:8188`，可以在界面手动启动本机服务。体检只核对本机的 MOSS 模型目录，具体权重与节点需要在出图时报错后按名称核对。使用远程节点时，同时检查执行端的共享后端与模型解析配置，以及远程 ComfyUI 的节点和权重。遇到显存不足时，先用 1080p 和较少的 LoRA 配方验证生成链路。
