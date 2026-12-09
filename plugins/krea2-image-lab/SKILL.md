---
name: krea2-image-lab
description: Standalone single-canvas Krea 2 dual-pass (two_pass / usd_upscale) ultra-clear image generation workbench plugin for Script Toolbox & ComfyUI. Zero gates, 10 Krea2 style checkpoints, 10 LoRA recipes, native two_pass or usd_upscale modes (no 1080p/2k/4k preset), auto-exported to global Artifact Shelf for downstream film/video plugins.
---

# Krea2 极清出图实验室 (Standalone Workbench Plugin)

本插件是遵循 **Studio Plugin Contract v1.0** 的独立单工具插件（`layout_mode: "workbench"`，无闸门进度条），直接复用 ComfyUI 原生 `▶▷Krea2-Lora双采极清USD放大.json` 工作流与已安装的 10 套 Krea2 主模型、10 套功能/风格 LoRA。

## 提示词写作要点（供可选 AI 润色模型参考）
- 优先使用精准自然语言英文描述：**主体外貌与服装材质 + 姿态与景别 + 场景空间与层次 + 主光/逆光/色温氛围 + 镜头质感（如 50mm anamorphic film still, natural skin pores）**。
- 避免堆砌无意义的画质标签，避免在纯画面中引入文字/水印/边框（需要纯视觉画面时写明 `completely clean unobstructed image, zero text, zero watermark`）。
- 角色四视图可使用 `lora_preset: "quad_view"` + `aspect: "16:9"`；古风写实推荐 `asian_portrait` / `beauty_aesthetic` + `guofeng_classic`；史诗场景推荐 `landscape_art` + `epic_cinematic_light`。

## 输出目录隔离
- 生成图统一隔离输出至 `ComfyUI/output/AI_Image_Lab/krea2/`，画廊元数据记录于 `ComfyUI/user/default/krea2_lab/default_gallery/gallery_manifest.json`，所有成品自动导出至 ST 全局素材架（`ArtifactShelf`），可供 `ai-film-studio` 或未来独立视频插件直接点选为参考图。
