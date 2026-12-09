---
name: comfyui-to-st-plugin
description: >-
  将任意 ComfyUI API 工作流 JSON 转为符合 Script Toolbox（ST）Studio Plugin Contract v1.0 的热插拔插件。用于「ComfyUI 工作流转 ST 插件」「导入创意工坊」等请求，执行静态扫描、Gate 1 用户确认，生成中文 GUIDE.md 和 guide_steps，再用 verify_st_plugin.py 自动自检。Convert any ComfyUI API workflow JSON into a hot-pluggable Script Toolbox Studio plugin with static inspection, Gate 1 confirmation, a Chinese GUIDE.md and guide_steps, and automated verification via verify_st_plugin.py.
---

# ComfyUI 工作流转 Script Toolbox 插件

从本技能目录运行以下命令。将占位符替换为实际路径，路径含空格时加引号。

## Step 1 — 静态扫描工作流

```shell
python -B -X utf8 scripts/inspect_comfy_workflow.py <workflow.json>
```

- `format` 识别工作流格式，`can_generate_plugin` 表示能否继续生成。
- `input_candidates` 列出候选输入，`output_nodes` 列出识别出的输出节点。
- `required_models` 列出检测到的模型，`custom_node_classes` 列出自定义节点类，`warnings` 列出扫描警告。

若 `format == "ui_workflow"`，即 `can_generate_plugin == false` 的 UI 工作流，立即停止并向用户显示以下三步。仅在收到重新导出的 API JSON 并通过扫描后继续。

1. 打开 ComfyUI 设置（Settings）。
2. 开启 Dev Mode（开发模式）。
3. 使用 **Export (API Format)** 重新导出 JSON，再提交给我。

## Step 2 — 人工闸口 Gate 1（确认插件方案）

展示候选输入、输出节点、检测到的模型和自定义节点类，以及相关警告。按输出媒体推荐 `image_gallery`（图片）、`audio_deck`（音频）或 `video_review`（视频）。请用户在同一轮确认以下四项。

1. 插件 ID 与中文名称。ID 须满足 `^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$`。
2. 布局模式与展示界面。默认用单画布 `workbench`，多阶段可选 `pipeline`。展示界面选 `image_gallery`、`audio_deck` 或 `video_review`。
3. 暴露给前端的参数控件。逐项确认字段名、中文标签、默认值及适用的下拉选项、尺寸表和种子策略。
4. 导出目录路径。

**HARD STOP**　收到用户对四项的明确确认后，才落盘生成插件文件。

## Step 3 — 生成标准插件包

按已确认的方案将以下文件写入 `<plugin_dir>`。

| 文件 | 内容 |
| --- | --- |
| `adapter.py` | 从 `templates/generic_comfy_adapter.py` 复制。 |
| `workflow_api.json` | 原样保存已校验的 API 工作流。 |
| `workflow_map.json` | 写入 `schema_version: "1.0.0"`、`main_action`、`action_label`、`parameters`、`outputs` 和 `required_models`。每项参数须绑定工作流里确切的 `node_id` 与 `input_key`，并指定相应的 `transform`（`literal`、`seed_or_random`、`aspect_to_wh`、`upload_image`、`upload_audio` 或 `upload_video`）。依据实际输出节点填写 `outputs`。 |
| `studio.plugin.json` | 写入 `contract_version: "1.0.0"` 和 `"verification": {"offline_query": "st-json-v1"}`。`guide_steps` 写 1–8 条简短中文步骤。每个按钮均须绑定已实现的动作，界面使用中文标签，禁止裸英文 `label == id` 或幽灵按钮。 |
| `VERSION`、`SKILL.md` | 写入插件版本及中文使用说明，内容与实际方案一致。 |
| `GUIDE.md` | 以真实扫描结果为依据写详细中文手册，正文至少包含 200 个非空白汉字。 |

单工具 `workbench` 插件推荐默认声明可选模型槽位 `"model_roles": [{"id": "director", "label": "AI 提示词助手（可选）", "required": false}]`，以便用户直接在工作台内绑定 ST 文本 API 润色、扩写或按参考图反推提示词；宿主也会对未声明 `model_roles` 的 `workbench` 插件自动提供默认可选 `director` 槽位，未绑定时不影响原有手动填参与生成。

### 按钮去重与阶段洁净

- 阶段或顶层 `primary_actions` 不得重复 ID；第一项必须是当前阶段最核心的主操作。
- 卡片级动作（如 `select_take`、`select_voice_take`、`repair_image_zit`、单图/单镜重出）只能放在对应素材卡片，不得放进阶段底部 `primary_actions`。
- 多阶段 `pipeline` 的早期文档阶段仅提供本步文档和动作；不得泄露后续阶段的 `project.json`、编译配置或校验动作。仅在本阶段实际拥有配置文档或明确声明 `validate_project` 时提供检查。
- 宿主顶栏已内置 `素材架`、`绑定`、`使用指引`、`体检`，插件不再用独立 `artifact_shelf` 按钮重复展示；参数控件仍可使用 `artifact_picker` 从素材架选择。

`GUIDE.md` 必须包含以下四节。

1. **用途与简介**　说明适用场景、输入、产出和查看入口。
2. **参数说明**　逐项解释实际暴露的参数及其用法，包括适用的默认值、选项、尺寸或种子策略。
3. **模型与节点依赖**　按扫描结果列出模型和自定义节点类。某一类未检出时，如实说明。
4. **常见报错与排错指南**　结合扫描结果及已确认的参数、依赖和输出，说明如何定位问题并给出可执行的排查步骤。

## Step 4 — 自动化契约自检

```shell
python -B -X utf8 scripts/verify_st_plugin.py <plugin_dir> --skip-live-comfy
```

ComfyUI 正在运行时，可去掉 `--skip-live-comfy` 进行在线检查。根据脚本报告逐项说明 C01–C08 各自检查的内容、通过或失败状态，以及警告、跳过项和修复方法。解读时关注插件文件与版本、清单及动作布局、工作流与参数映射、输出与模型依赖、中文指南、适配器离线查询及适用的 ComfyUI 联通验证，具体编号与结果以脚本输出为准。

发现错误就修正并重跑。自检达到 **0 ERROR** 后，交付 `<plugin_dir>` 路径，用户可在 Script Toolbox 的 **创意工坊 → 导入本地插件** 中一键导入。

## Hard Rules / 铁律

- 任何参数注入都不得覆盖工作流已有的节点连线。
- 技能、插件和说明一律不得硬编码个人路径。技能资源使用相对路径。
- 生成结束后禁止自动调用 `stop_comfyui`。需要释放资源时只调用 `/free`。
- `GUIDE.md` 禁止编造扫描结果中没有的模型或节点，也不得保留 `TODO`、`TBD`、`待补充` 等占位内容。
- 按钮去重与阶段洁净为交付硬规则：`primary_actions` 无重复 ID、核心操作在首位，卡片专属动作不进入阶段底栏；早期文档阶段不暴露后续配置/编译/校验，不重复宿主顶栏入口。验证器对此类动作清单仅发非阻塞 `WARN`，不代表可忽略本规则。
