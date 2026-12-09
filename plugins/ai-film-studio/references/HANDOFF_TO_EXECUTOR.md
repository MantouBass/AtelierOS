# ai-film-studio 执行交接书

导演：Gate ② 经用户确认后填好各栏，将本文件保存到项目目录（与 `project.json` 同级），发出接管指令并停止，不提前提交任务。

| 交接项 | 已验收内容（用实际值替换） |
| --- | --- |
| 项目与契约 | 项目 ID：`<id>`；配置：`./project.json`；Skill 版本：`<VERSION>`；CLI 契约：`1.0.0` |
| 创作与校验 | 剧本：`./01_screenplay.md`；分镜：`./02_storyboard_prompts.md`；`--dry-run` 验收结果：`<结果>` |
| 生图决策 | 引擎、模式或分辨率、画幅、已定风格与 LoRA：`<实际参数>` |
| 素材与接续 | 随项目交付的输入与相对路径：`<清单>`；已完成项与产物：`<清单或无>` |
| 音频 | OpenBMB/VoxCPM2 48kHz；每角色试音轨数：`<1/2/3>`；已锁定角色/主轨：`<清单或无>` |
| 下一步 | `Stage 5A → Gate ③`（如续接，写实际停点）；本次已授权命令及参数：`<仅当前步骤>`；验收人：`<用户>` |

**给接收端的一键交接指令**（填好后复制）：

> 请接管项目 `<id>`。读取项目里的 `HANDOFF_TO_EXECUTOR.md`，按接收机本地路径定位 `.agents/skills/ai-film-studio/`；先用便携 Python `-X utf8` 执行 `scripts/studio_adapter.py` 的 `preflight`、`capabilities`、`projects`，确认版本、项目和素材，再用 `manifest --project <id> --stage gate3_anchors` 核对当前状态。若条件不符，报告缺项并停下；否则只执行表中已批准的一步，给我看产物。不要自动推进闸门或关闭 ComfyUI。

默认推荐 **WorkBuddy** 执行本地 Stage 5–7。其他用户或电脑上的豆包（Doubao）、Antigravity、ZCode、Codex、Claude Code、Cursor 等，只要具备本地文件和 CLI 工具（可经 MCP 桥接），使用相同的交接书和[无客户端依赖的 CLI 契约](./multi-agent-and-longfilm-guide.md)。若此文件已复制到项目，请在 Skill 的 `references/` 下查阅该指南。无需共享账号、聊天历史或密钥。

**人工停点**：③ 审定妆图 → ④ 试听定角 → ⑤ 听成品台词与旁白、确认开拍参数 → ⑥ 审分镜并选择交付方式。
