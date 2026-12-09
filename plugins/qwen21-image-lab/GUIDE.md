# Qwen-Image-2.1 极速出图实验室使用指南

## 用途简介

这是 Script Toolbox 中的独立文生图工作台，适合制作人物定妆、影视锚点、概念场景和动漫插画。填写画面提示词并选定参数后，可将任务提交到本机或已绑定的远程 ComfyUI。生成进度会显示在工作台，成图可在画廊查看，保存在 `ComfyUI/output/AI_Image_Lab/qwen21/`，并同步至全局「素材架」，供后续项目选用。

## 参数说明

画面提示词必填，可以写明主体数量、位置、景别、环境、光线和材质。负向提示词可留空，也可以填写希望排除的元素。默认风格 `turbo_8step` 适合快速试构图，`asian_portrait` 适合东亚写实人像，`realism_noctq` 强调真实光影与环境细节，`ray_art` 适用于电影概念图，`anime_2d` 适用于二维动漫插画。画幅支持 `16:9`、`9:16`、`1:1`、`3:4`、`4:3`，分辨率支持 1080p、2K 和 4K，实际像素尺寸随画幅变化。随机种子可留空，每次随机生成，也可填写非负整数，便于固定种子对照参数调整的效果。

## 模型与节点依赖

扩散模型按风格放在 `ComfyUI/models/diffusion_models/Qwen-image-2.1/` 或 `ComfyUI/models/diffusion_models/Qwen/`，风格配套 LoRA 放在 `ComfyUI/models/loras/Qwen_image/`。文本编码器使用 `ComfyUI/models/text_encoders/qwen3vl_8b_fp8_heretic.safetensors`，VAE 使用 `ComfyUI/models/vae/qwen_image_2.1_vae_bf16.safetensors`。4K 档使用 `ComfyUI/models/upscale_models/OmniSR_X2_DIV2K.safetensors`。执行端的工作流需要 `TextEncodeQwenImage21`、`QwenImage21Cache` 和 `SamplerCustomAdvanced` 等节点。

## 常见问题与排错

连接失败时，检查所选 ComfyUI 连接的地址、端口和服务状态。找不到模型或节点时，按报错中的名称检查实际执行端的文件和节点。使用远程配置时，在远程 ComfyUI 上核对依赖。遇到显存不足或 4K 放大报错时，可先用默认风格和 1080p 验证文生图链路，再检查高分辨率所需的放大模型。
