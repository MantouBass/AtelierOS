# Krea2+MOSS 极致双采实验室使用指南

## 用途简介

这是 Script Toolbox 中的双采文生图工作台，适合制作影视参考图、人物定妆、风景概念图和动漫插画。Pass 1 由 Krea2 建立构图、主体和光线，Pass 2 用 MOSS SFT Refiner 细化一采结果的材质、纹理与影调。启用放大模式后，Pass 3 由 TTP 对二采结果分块，再用 SeedVR2 放大并拼合。最终成图可在画廊查看，保存在 `ComfyUI/output/AI_Image_Lab/krea2_moss/`，并同步至全局「素材架」。

## 参数说明

画面提示词必填，可以依次描述主体、构图、环境、光线和材质。负向提示词可选，用于排除水印、文字或边框等元素。工作台也支持绑定可选的提示词润色模型。画幅可选 16:9、9:16、1:1、3:4 和 4:3，双采分辨率支持 1080p 和 2K，默认采用 16:9 和 1080p。

一采默认用 Krea2 Turbo，搭配 MJ 影视柔光和 MJ 风格滤镜。二采默认用官方 MOSS SFT，搭配狂热梦境和复古电影胶片。两个阶段均可切换模型风格，也可将各自的 LoRA 配方设为 `none`。二采降噪范围为 0.15 至 0.65，步长为 0.02，默认 0.36。降低降噪可多保留一采画面，提高降噪会给二采更多调整空间。默认放大模式为「Krea2+MOSS 极致双采」，需要进一步放大时选「双采 + TTP 分块 SeedVR2 极清放大」。随机种子可留空，固定种子有助于比较风格、配方或降噪的调整效果。

## 模型与节点依赖

在所连接的 ComfyUI 上准备 `Krea2/` 下的一采模型、`Krea2-功能/` 下的 Krea2 LoRA，以及 `Moss_image/` 下的二采模型与 MOSS LoRA。启用第三遍放大时还需准备 `SEEDVR2/` 下的 SeedVR2 权重。本机和远程配置均以执行出图的 ComfyUI 实例所识别的模型目录为准。

双采工作流依赖 `ConditioningKrea2Rebalance`、`ImageResize+`、`easy imageSize` 和 `easy cleanGpuUsed`。可选放大链路依赖 `TTP_Tile_image_size`、`TTP_Image_Tile_Batch`、`TTP_Image_Assy`、`SeedVR2LoadVAEModel`、`SeedVR2LoadDiTModel` 和 `SeedVR2VideoUpscaler`。

## 常见问题与排错

提交失败时，先核对工作台绑定的 ComfyUI 地址和端口。若报错提示缺少节点或权重，请在实际执行任务的实例上按报错名称核对节点注册情况、模型子目录和文件名。显存不足时，可先用 1080p 双采验证出图，再试 2K 或分块放大。二采改变了主体轮廓或构图时，可以固定种子并调低二采降噪，方便对比调整前后的图片。
