# Krea2 极清出图实验室使用指引

## 用途简介

**Krea2 极清出图实验室** 是独立无闸门单画布极清生图工作台，基于 ComfyUI 原生 `▶▷Krea2-Lora双采极清USD放大.json` 双采流程，内置 10 套 Krea2 风格主模型与 10 套人像/古风/四视图/影视柔光 LoRA 配方。成图自动隔离保存在 `ComfyUI/output/AI_Image_Lab/krea2/` 并同步写入全局「素材架」，供影视工坊与视频工具一键调用。

## 快速上手

- **步骤 1 · 填写或 AI 辅助生成提示词**：在左侧填写「画面提示词」（支持中英混合，默认纯净无字无水印）；也可先在顶栏「绑定」中为本工作台绑定任意 ST 文本/多模态 API，再点顶栏「AI 助手」或参数区「AI 写词」，结合当前已选主模型/LoRA/画幅一键润色扩写、中译英或上传参考图反推提示词并直接回填参数框。
- **步骤 2 · 选择主模型、画幅与清晰度模式**：选好最契合题材的「Krea2 主模型风格」与「Krea2 LoRA 配方」，再点选「画面比例」（如 `16:9 横屏`、`9:16 竖屏`、`1:1 方形`）与「清晰度模式」（默认选 `默认二采（快/稳）`；需要极致微纹理时选 `二采 + USD 极清放大`）。
- **步骤 3 · 生成、查看目录与再抽**：点「立即生成 Krea2 图片」直连本机 ComfyUI 出图，成图立即展示在右侧画廊并默认保存于 `ComfyUI/output/AI_Image_Lab/krea2/`（点顶栏「打开目录」可直达，无需另配存储根目录），支持放大查看、「同参数换种子再抽一张」及自动同步进全局「素材架」供影棚调用。

## 参数说明

- **Krea2 主模型风格（10 套实装模型）**：
  - `cinematic_director`（`serendipity_v30`）：默认推荐，强镜头调度、空间深度与高 LoRA 兼容性。
  - `asian_portrait`（`intorealismAsian_v1`）：东亚写实人物首选，辨识度高。
  - `raw_film_skin`（`moodyKrea2Mix_v8`）：RAW 胶片质感，强化皮肤毛孔、发丝与衣料纹理。
  - `natural_camera`（`Softrealism_v10`）：日常真实相机抓拍与现代都市人像/室内。
  - `beauty_aesthetic`（`AingmixKrea2Kroma_v10`）：古风/言情/唯美光影人像与诗意场景。
  - `landscape_art`（`rayArtshoot_v5`）：史诗风景、宏大环境构图与概念艺术。
  - `minimal_realism`（`kWALUAN_v08`）：极简纯净写实基底，叠加风格 LoRA 稳定。
  - `photo_flex`（`intorealismKrea2_v40`）：通用写实，兼顾人物、场景与道具。
  - `semi_anime`（`kALUAN_v03`）：半写实立体光影动漫风。
  - `anime_genesis`（`seeKrea2_genesis_v2`）：纯 2D 二次元番剧插画与角色立绘。
- **Krea2 LoRA 配方（10 套实装配方）**：
  - `none`（纯净主模型）、`quad_view`（角色四视图设定表专用）、`guofeng_classic`（古韵国风优化）、`epic_cinematic_light`（MJ 影视柔光）、`mj_color_filter`（高级电影色彩滤镜）、`fantasy_realism`（真实幻想 0.55 不锁脸）、`asian_hina_portrait`（亚洲精细人像 Hina v4）、`charm_style`（风情唯美氛围）、`ins_portrait`（现代时尚人像）、`anime_illustration`（二次元精细插画）。
- **清晰度模式（`krea2_mode`，无 `1080p/2K/4K` 选项）**：
  - `two_pass`（默认二采）：原生 ~1MP 一采 → `1.5x` 潜空间二采精修，16:9 输出 `1920x1088`、9:16 输出 `1088x1920`、1:1 输出 `1536x1536`，16GB 显存单张约 20–30 秒。
  - `usd_upscale`（二采 + USD 极清放大）：在二采基础上追加 Stage 03 `UltimateSDUpscale`（`OmniSR_X4_DIV2K` 分块 1.5x 精修），16:9 输出 `2880x1632`、1:1 输出 `2304x2304`，细节极锐利但耗时更长。
- **随机种子（`seed`）**：留空自动随机；填入具体正整数可复现构图，方便微调提示词对比。

## 依赖模型与节点清单

- **核心基础权重**：`ComfyUI/models/text_encoders/qwen3vl_4b_fp8_scaled.safetensors`（CLIP）与 `ComfyUI/models/vae/qwen_image_vae.safetensors`（VAE）。
- **主模型与 LoRA 目录**：`ComfyUI/models/diffusion_models/Krea2/`（10 套 Krea2 UNet 主模型）及 `ComfyUI/models/loras/Krea2-功能/`（10 套 Krea2 功能与风格 LoRA）。
- **可选 USD 放大模型与节点**：开启 `usd_upscale` 时需要 `ComfyUI/models/upscale_models/OmniSR_X4_DIV2K.safetensors` 与 ComfyUI `UltimateSDUpscale` 节点。

## 常见问题与排错

- **顶栏体检提示 ComfyUI 未连接**：点击顶栏「体检」抽屉里的「手动启动本机 ComfyUI」启动服务；生图完成后会自动调用 `/free` 释放显存，但绝不会自动关闭 ComfyUI。
- **提示找不到某个主模型或 LoRA 文件**：点击顶栏「体检」查看 `krea2_models` / `krea2_loras` 检测数量，并核对 `ComfyUI/models/diffusion_models/Krea2/` 与 `ComfyUI/models/loras/Krea2-功能/` 中对应 `.safetensors` 文件是否存在。
- **USD 放大模式报错或显存不足**：先切换回 `默认二采（快/稳）` 验证基础链路是否正常，确认 `UltimateSDUpscale` 节点和 `OmniSR_X4_DIV2K.safetensors` 已正确安装。
- **提示词写得很短效果偏平**：建议补充主体外观、镜头景别、光线方向与材质细节，或搭配 `epic_cinematic_light` / `mj_color_filter` LoRA 增强电影质感。
