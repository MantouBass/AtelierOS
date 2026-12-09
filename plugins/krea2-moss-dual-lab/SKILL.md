---
name: krea2-moss-dual-lab
description: 在 Script Toolbox 中使用 ComfyUI 进行 Krea2 一采和 MOSS SFT Refiner 二采，支持可选的 SeedVR2 + TTP 分块放大，成图可从全局素材架复用。
---

# Krea2+MOSS 极致双采实验室

本插件遵循 Studio Plugin Contract v1.0。Krea2 一采建立构图、主体和光线，MOSS SFT Refiner 二采细化纹理与影调。两次采样可分别选择模型风格和 LoRA 配方，也可在双采后追加 SeedVR2 + TTP 分块放大。

填写画面提示词后，默认以 16:9、1080p 生成双采图片。工作台支持本机或远程 ComfyUI。成图保存在 `ComfyUI/output/AI_Image_Lab/krea2_moss/`，可从画廊查看，也会同步至全局「素材架」。
