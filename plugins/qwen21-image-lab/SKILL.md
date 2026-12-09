---
name: qwen21-image-lab
description: 使用 ComfyUI 和 Qwen-Image-2.1 八步预设生成影视锚点、人像、概念场景与动漫插画，成图可从 Script Toolbox 全局素材架复用。
---

# Qwen-Image-2.1 极速出图实验室

本插件遵循 Studio Plugin Contract v1.0，复用 AI Film Studio 的 Qwen-Image-2.1 文生图后端。工作台提供五套风格、五种画幅与 1080p、2K、4K 三档分辨率，默认选用 `turbo_8step`、`16:9` 和 `1080p`。

填写画面提示词后即可生成，按需绑定模型润色提示词。成图保存在 `ComfyUI/output/AI_Image_Lab/qwen21/`，并同步至全局「素材架」。
