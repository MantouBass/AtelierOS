---
name: moss-image-lab
description: 使用 ComfyUI 和 MOSS-Image-Spectrum 生成文生图，适用于影视定妆、国风人像、纪实摄影、风景概念图与动漫插画，成图可从 Script Toolbox 全局素材架复用。
---

# MOSS-Image-Spectrum 出图实验室

本插件遵循 Studio Plugin Contract v1.0，复用 AI Film Studio 的 MOSS 生图后端。工作台提供十套风格、八个 LoRA 选项、五种画幅和 1080p、2K、4K 三档分辨率，默认采用 `paxsinica_v3`、`none`、`16:9` 和 `1080p`。

填写画面提示词后可直接出图，按需绑定模型润色提示词。图片保存在 `ComfyUI/output/AI_Image_Lab/moss/`，画廊记录位于 `workspace_dir/<project_id>/gallery_manifest.json`，并由适配器同步至全局素材架。
