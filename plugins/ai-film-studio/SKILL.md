---
name: ai-film-studio
description: >-
  全自动 AI 影棚 (AI Film Studio) — Portable 6-gate AI short-film & long-film
  studio for ComfyUI with WorkBuddy as the recommended local executor: Gate 1 Approve screenplay + Chinese Line Direction
  (<=15s standalone vs >15s continuous splitting), Gate 2 Approve prompts + pick
  T2I engine (moss/qwen21 with 1080p/2k/4k vs krea2 with two_pass/usd_upscale
  ONLY, no 1080p/2k/4k) + DEFAULT split-brain handoff HARD STOP (export
  HANDOFF_TO_EXECUTOR.md for WorkBuddy or another compatible MCP/Skill client
  unless the user explicitly chooses to continue in the director session), Gate 3 Approve anchor images (or on-demand ZIT local repair / regen), Gate 4 Pick 1 of 3
  voice audition takes (OpenBMB/VoxCPM2 48kHz + librosa gate) -> auto
  pre-synth narration & dialogue_tts (VoxCPM2 48kHz Controllable Clone with
  parenthesized Chinese prosody_instruct + intensity-tiered F0 drift guard +
  contour QA + H3 duration calibration), Gate 5 Audition pre-synth audio &
  confirm megapixels=1.0 (skippable if user says direct-shoot or no-dialogue) ->
  render H3 clips & QA frames, Gate 6 Review clips & 1-click finish (1: SeedVR2
  1080p + master MP4, 2: SeedVR2 2K + master MP4, 3: direct master MP4; FFmpeg
  auto-ducking + ADR acoustic_space + -16 LUFS + optional --bgm). All ComfyUI
  exports isolate under ComfyUI/output/AI_Film_Studio/<project_id>/.
description_zh: >-
  全自动 AI 影棚（ai-film-studio v3.14.2）：ComfyUI 全链路自动化 AI 影视工坊，内置 `workflows/H3长视频最优工作流.json`（pika_flex 6 步 + drift_anchor=0.35），配音统一使用 OpenBMB/VoxCPM2 原生 48kHz，强化 Linter `0I-5/0I-6`（对白起声零滞后与话后闭唇）及 `0J`（180° 空间轴线与机位朝向一致）；内置 `0K` 全自动影视运镜与 MOSS `paxsinica_v3` 纯手绘灰度分镜（自动继承角色/场景族裔锚点、物理去色、多页 `seq_id` 防错号与防污染校验 `0A–0K`）。所有导出隔离至 ComfyUI\output\AI_Film_Studio\<剧本ID>\。严格执行：闸口①审剧本+中文台词表演导演谱 → 闸口②审提示词+生图引擎与清晰度拍板（MOSS/Qwen2.1 选 1080p/2k/4k 分辨率档；Krea2 无分辨率档，仅选默认二采 two_pass 或二采+USD放大 usd_upscale）+默认分脑交接硬停止（输出 HANDOFF_TO_EXECUTOR.md 与一键粘贴指令块，默认由 WorkBuddy 接管本地 Stage 5–7，亦可用兼容 MCP/Skill 的执行器，除非用户明说就在 AGY 跑）→ 闸口③审定妆图（通过/ZIT局部修复/整张重出）→ 闸口④听 VoxCPM2 3 选 1 试音池定角（自动连跑 VoxCPM2 48kHz 预合成与时长校准）→ 闸口⑤开拍前听成品台词并确认 megapixels（默认 1.0，支持顺口跳过）→ 闸口⑥终审分镜并一键收尾（1.放大1080p封装 / 2.放大2K封装 / 3.原版直封，严禁自动关闭 ComfyUI）。
compatibility: >-
  Client-independent .agents/skills/ CLI on the execution host, using its portable Python.
  WorkBuddy (recommended), 豆包（Doubao）, Antigravity, ZCode, Codex, Claude Code
  and Cursor can take over via local file/CLI tools, directly or through MCP.
---

# 全自动 AI 影棚（`ai-film-studio` v3.14.2）— Streamlined 6-Gate Human-in-the-Loop Production Pipeline

The director handles Gates ①–② (Stages 1–4). After Gate ② approval, export `HANDOFF_TO_EXECUTOR.md`, give the user the one-paste brief and **stop**. **WorkBuddy is recommended for local Stages 5–7 (Gates ③–⑥)**. Any compatible executor with filesystem and CLI tools can use the same handoff, including on another ComfyUI host. Continue in the director session only on explicit request.

- **Detailed references**:
  - H3 8-shot latent continuation & RTX 5070 Ti presets: [workflow-and-hardware.md](./references/workflow-and-hardware.md)
  - Pluggable T2I backends (`moss` + ZIT local repair, `krea2`, `qwen21`, `custom_workflow` & `1080p/2k/4k`): [image-backends-guide.md](./references/image-backends-guide.md)
  - Long-film splitting & WorkBuddy & portable executor/CLI contract: [multi-agent-and-longfilm-guide.md](./references/multi-agent-and-longfilm-guide.md)
  - 自动影视运镜、H3 短剧与 MOSS 黑白分镜（`0K-1`–`0K-6`）: [cinematography-and-camera-guide.md](./references/cinematography-and-camera-guide.md)

## Script Resolution (Works in Any Agent / Any CWD)

Resolve scripts relative to **this `SKILL.md` directory** (`<SKILL_DIR>/scripts/...`), and always run with ComfyUI's bundled Python:

```powershell
# Run from the receiving computer's ComfyUI portable root, or set COMFYUI_ROOT.
$ROOT = if ($env:COMFYUI_ROOT) { $env:COMFYUI_ROOT } else { (Get-Location).Path }
$PY = Join-Path $ROOT 'python_embeded/python.exe'
$SCRIPTS = Join-Path $ROOT '.agents/skills/ai-film-studio/scripts'
```

- Resolve `<project_dir>` on the receiving host with `studio_adapter.py projects` (`project_path`); the default is `<ROOT>/ComfyUI/output/AI_Film_Studio/<project_id>/`. Existing projects under `ComfyUI/user/default/h3_projects/` are also discoverable.
- Project exports: `<ROOT>/ComfyUI/output/AI_Film_Studio/<project_id>/` (`01_images/` / `02_audio/` / `03_clips_raw/` / `04_clips_upscaled/` / `05_master/` / `06_jianying_draft/`).
- `01_screenplay.md` — Stages 1 & 2 (screenplay + dynamic standalone/continuous split plan)
- `02_storyboard_prompts.md` — Stages 3 & 4 (human-readable prompt review table)
- `project.json` — Executable multi-sequence spec (validated by `--dry-run` Linter)
- `HANDOFF_TO_EXECUTOR.md` — Stage 4 deliverable: [portable execution brief template](./references/HANDOFF_TO_EXECUTOR.md) for WorkBuddy or another MCP/Skill executor (Stages 5–7); save the filled copy next to `project.json`
- `render_manifest.json` & `_qa_frames/` — Stages 5–7 checkpoint tracker & automatic start/mid/tail QA frames
- `workflows/H3长视频最优工作流.json` — Bundled optimal 10-node H3 UI workflow (`pika_h3_flex_ref2va_v1` 6-step `lcm`, `ManualSigmas`, `drift_anchor=0.35`, `drift_lock=True`, native `CreateVideo`/`SaveVideo`)

---

## Dynamic Sequence Splitting & Content-Driven Runtime Rules

1. **Content-Driven Runtime & Mandatory Speech-Rate Budget Audit (逐字精算语速与时长铁律)**:
   - Unless the user explicitly mandates an exact hard runtime in their request, **determine each episode/film's natural duration organically from the actual content density, exact spoken word count, and visual beats of the user's screenplay** — NEVER eyeball/guess total runtime or cram dense narration into too few shots!
   - **MANDATORY Pre-Gate-① Exact Character Count & Speech-Rate Formula**: Before presenting Gate ① (`01_screenplay.md`), you **MUST** count the exact CJK characters (excluding punctuation/tags) and English words of **every spoken shot** (`narration` & `dialogue_tts`) AND sum the full episode total, then calculate realistic duration using:
     - **纪录片 / 历史解说 / 沉稳旁白（默认基准）**: **`3.3–3.6` 字/秒**（含自然气口），单镜估算公式：`单镜推荐秒数 = ceil(有效汉字数 / 3.4 + 1.25)`（含 `0.35s` 起幅 + `0.90s` 尾留白；英文按 `2.2` 词/秒）。
     - **紧凑剧情对白 / 快节奏口播**: **`3.8–4.0` 字/秒**，单镜估算公式：`单镜推荐秒数 = ceil(有效汉字数 / 3.8 + 1.25)`。
   - **单镜 `standalone` 黄金字数与时长对照表（H3 15s 单镜硬上限 = `15.08s` 网格）**：
     | 规划 H3 单镜时长 | 推荐汉字数（沉稳旁白/解说） | 剧情对白上限 | 说明 |
     | :--- | :---: | :---: | :--- |
     | **`5–6s`** | `10–16` 字 | ≤ `18` 字 | 短句钩子、情绪爆发、转场切镜 |
     | **`7–9s`** | `17–26` 字 | ≤ `30` 字 | 常规叙事单镜（最自然留白） |
     | **`10–12s`** | `27–36` 字 | ≤ `40` 字 | 完整信息段落（推荐主力单镜） |
     | **`13–14s`** | `37–42` 字 | ≤ `44` 字 | **单镜安全上限**（强烈建议不超过 `42` 字） |
     | **`15s`（极限）** | ≤ `45` 字 | ≤ `45` 字 | **硬红线**：任何单段 **> 45 字**（或按语速测算 **> 15.08s**）在 `--dry-run` Linter `0E-TTS` 直接报错阻断！ |
   - **超长段强制拆分铁律（杜绝 49–71 字硬塞 12s 单镜）**：凡单段旁白/台词 **> 42 字**（或测算需时 **> 14s**），**严禁**塞进单个 `standalone` 镜，必须二选一：
     - **优先拆成 2+ 个 `standalone` 镜头切换**（按意群/视觉焦点拆成每镜 `20–38` 字、`7–12s`，画面节奏更丰富）；或
     - 确需一镜到底时改为 **`continuous` 多段潜空间续写**（`2–8` 段 × `5–6s`，确保净时长覆盖完整语音）。
2. **Default — Independent Scenes / Beats `≤ 15s` → `"mode": "standalone"` (`1` segment, `latent_continue: false`)**:
   - Every shot, establishing beat, dialogue exchange, or quick 1–2 shot unit that naturally completes within **`4–15s`** MUST be a `standalone` sequence with its exact dramatic duration (e.g., `5s`, `8s`, `10s`, `12s`, `15s`).
   - **It is 100% valid (and often cleaner!) for an entire script to consist purely of `standalone` sequences with zero `continuous` blocks** if the story flows naturally through normal editorial cuts. Never artificially invent a `continuous` block just for the sake of using latent continuation.
3. **Only When Story Needs an Unbroken Beat `> 15s` → `"mode": "continuous"` (`2–8` segments, `latent_continue: true`)**:
   - Use `continuous` **only** when a specific dramatic beat genuinely demands an unbroken long take, continuous tracking action, or uninterrupted performance longer than **`15s`** (where a single H3 shot cannot cover the duration).
   - Split that unbroken beat into **`2–8` latent-continued segments** of **`5–6s` each** with `"context_noise": 0.08` (`0.08–0.10`).
   - If a continuous scene exceeds `8` segments (~`38–45s`), break it at the most natural cut point (reverse angle / reaction cut) into two sequences.
   - **Segment count must match the narration length (anti dead-air rule)**: after Stage 6.5, `--audio-only` prints `[Tail-Slack]` if more than `2.0s` of silent video follows the last spoken word, and reports `min_segments_needed` and `phrase_windows_sec` (speech phrase windows on the clip clock). Use `min_segments_needed` segments (or lengthen the narration) and put each visual beat on its phrase window, otherwise H3 improvises in the dead tail (listeners open their mouths, characters turn around again) and beats drift away from the words. Standalone durations are now fractional 17n+5 grid steps (e.g. `8.71s`) so the tail after the last word stays `~1–1.7s`.

---

## Global Visual Asset Design Standard (`image_assets` Categories)

Every project organizes its T2I assets by explicit `"category"` in `project.json` (auto-handled by `run_t2i.py` / `run_project.py`). All assets must be **100% clean (zero labels, zero text annotations, zero borders/watermarks)**:

| Category (`"category"`) | Default Aspect & Size | Layout & Backdrop Standard | Anti-Snapback Rule in H3 Ref2VA |
| :--- | :--- | :--- | :--- |
| **`character`**（人物） | **`16:9`**（`2.0 MP`, `1888×1056`） | **四视图横向四等分（左→右）**：**左1** 人物面部/领口特写，**左2** 人物正视图（全身），**左3** 人物侧视图（全身），**左4** 人物背视图（全身）；统一柔和干净纯色/浅中性底，无文字标注 | **必须**抽象为 `<Subject M> is the character in <Picture N>...`；`retention_analysis` 明确写明仅提取五官/发型/360°服饰特征，**严禁**复现四视图分屏布局或底色 |
| **`scene`**（场景） | **与成片视频画幅一致**（如 `16:9` / `9:16`，`2.0 MP`） | 空镜无人物（`no people`），锁定时代建筑、地形、天光/夜景与色彩基调 | 抽象为 `<Subject M> is the environment in <Picture N>...` |
| **`prop`**（道具） | **`1:1`**（`1.0 MP`, `1024×1024`） | **反差纯色底居中高清特写**：深色/青铜/铁器/黑漆道具配柔和浅灰/米白纯色底；浅色/竹简/白帛/银饰道具配深炭灰/深青纯色底；红金漆器配冷调深灰蓝纯色底 | 抽象为 `<Subject M> is the prop in <Picture N>...`，忽略纯色背景 |
| **`vehicle`**（舟船/车驾，补充） | **`16:9`**（`2.0 MP`） | 45° 侧视角完整结构定型图（如三峡轻舟、牂牁商船、秦汉马车），确保跨镜头结构与材质一致 | 抽象为 `<Subject M>` |
| **`creature`** / **`creature_sheet`**（生物/坐骑，补充） | 主角级动物用 `16:9` 多视图；普通动物/坐骑用 `1:1` 反差底 | 锁定毛色、特征标记（如耳缺口、鞍具、品种体型） | 抽象为 `<Subject M>` |
| **`style_motif`**（风格/水墨母版，补充） | **与成片视频画幅一致**（`2.0 MP`） | 如“青绿水墨无字山河宣纸母版”，保证全系列水墨/动画转场笔触、纸纹与配色 100% 统一 | 作为风格/环境 `<Subject M>` 引用 |
| **`keyframe`**（关键构图母版，按需补充） | **与成片视频画幅一致**（`2.0 MP`） | 仅用于极高构图要求的名场面定调（无任何文字水印） | 可作纯 I2VA `first_frame` 或 Ref2VA 构图参考 |
| **声音锚点（可选）** | 5–10s 干净人声 `.wav` | 统一旁白（S0）或主角音色参考（放在 `segments[].audios` 作为 `<Audio 1>`，全程无配乐） | `audio_mode: "reference_only"` |

---

## 10 Ironclad H3 Quality & Anti-Snapback Rules (`--dry-run` Linter `0A–0K`)

Real-world H3 testing proved that sloppy Ref2VA prompts, unwanted AI BGM, or on-screen text clutter ruin post-production. **Always obey all 10 rules** (automatically checked by `run_project.py --dry-run`!):

1. **ZERO Background Music (`non_diegetic_music: N/A`) — MANDATORY**:
   - **Never** add background music / score / piano / strings / synth to any H3 prompt! Always write `non_diegetic_music: N/A`, and keep `detailed_description` & `overall_soundscape` strictly limited to spoken narration/dialogue (`<d>[Chinese] ...</d>`) and realistic diegetic ambient/action sound effects. (All music is added cleanly in post-editing.)
2. **ZERO Subtitles, Captions, Floating Text, or Visual Clutter — 100% Clean Frame**:
   - **Never** put subtitles, captions, title cards, floating dates/map labels, UI graphics, logos, or watermarks in either T2I anchor prompts or H3 video prompts! Even for historical/map transitions or 4-view character sheets, include **zero text labels** (`no text, no labels, no subtitles, no watermarks`).
3. **NEVER use standalone `<Picture N>` for characters/props/scenes in `subject_definitions` or `retention_analysis`**:
   - ❌ **WRONG** (tells H3 to treat `<Picture 2>` as a target frame to land on → causes 1:1 snap-back to the sheet/backdrop!):
     - `subject_definitions`: `<Picture 2> is <Subject 1>, the woman...`
     - `retention_analysis`: `<Picture 2> (character appearance): fully_preserved - ...`
   - ✅ **CORRECT** (abstracts identity into `<Subject M>` so H3 never copies the 4-view layout or solid prop backdrop):
     - `subject_definitions`: `<Subject 1> is the 26-year-old East Asian woman in <Picture 2>, with ...`
     - `retention_analysis`: `<Subject 1> (appears in [Shot 1]): fully_preserved - facial identity, hair, and 360-degree clothing details ONLY; ignore the multi-view sheet layout and solid background of <Picture 2>.`
   - Only use a standalone `<Picture N>` entry when `<Picture N>` is literally an opening/ending keyframe or exact composition reference.
4. **Follow Asset Category Standards (`character` 16:9 4-view, `scene` video-aspect, `prop` 1:1 contrasting solid bg)**:
   - Always tag each `image_assets` entry with `"category"` (`"character"`, `"scene"`, `"prop"`, `"vehicle"`, `"creature"`, `"style_motif"`, `"keyframe"`) so resolution defaults and Linter checks match automatically.
5. **Cross-Shot Mode Mixing OK; NEVER Mix Hybrid Inside the SAME Single Segment**:
   - **Across different shots/sequences in one project**: Freely mix pure **I2VA/FL2VA** (`first_frame` / `last_frame` only — ideal for exact composition/transition shots) and pure **Ref2VA** (`images` only — ideal for multi-character/scene reference shots).
   - **Inside the same single segment**: Never fill both `first_frame`/`last_frame` AND `images`/`videos`/`audios` together (Hybrid conflicts with Ref2VA weights & ComfyUI `PackedLayout`).
6. **NEVER end a segment with static freeze cues**:
   - Avoid `"settles on"`, `"frame holds"`, `"freezes"`, `"fade to black"` inside `detailed_description`. Always end every segment on **ongoing physical micro-motion + gentle continuous camera motion** right through the final frame.
7. **Narration-Only Shots = ALL Visible Characters/People Keep Mouths Completely Closed — MANDATORY (Enforced by `--dry-run` Linter!)**:
   - Whenever a video segment has **NO on-screen character dialogue and ONLY off-screen narration/voiceover (`(S0)` or external VoxCPM2 narration)**, **every person/character appearing anywhere on screen (protagonist, supporting cast, soldiers, background crowd) MUST keep their lips and mouths completely closed throughout the entire shot** (zero lip movement, zero talking).
   - You **MUST** explicitly write this in `detailed_description` (e.g., `All visible characters and people on screen keep their lips and mouths completely closed throughout the shot with zero lip movement...`). Missing this triggers a hard `--dry-run` Linter error!
8. **4-Layer Film-Grade Casting (`OpenBMB/VoxCPM2` 48kHz), Chinese Line Direction, `lock_source` Contract & Anti-Clone (`0D`/`0E`/`0F`/`0G`/`0H`/`0I`/`0J`, Enforced by Linter!)**:
   - **Chinese Line Direction & Prosody Arc (Gate ① & ②)**: Every spoken `dialogue_tts` / `narration` line MUST include a **concise pure-acoustic Chinese style instruction** (`prosody_instruct`, `<= 24` chars, e.g., `"语气笃定沉稳、节奏明快、尾音微扬"` — NEVER put nested parentheses `()（）`, pinyin annotations like `(zhòng)`, quoted script lines, or timing counts like `0.25秒` inside `prosody_instruct`, or VoxCPM2 will break out of control mode and read director notes aloud!), `prosody_arc` (`flat` / `crescendo` / `fall` / `snap`), `intensity` (`calm` / `dramatic` / `climax`), and dramatic Chinese cadence punctuation (`，` / `。` / `！` / `——`).
   - **6-Dim Visual Casting + 3-Take Audition Pool + Dual Acoustic Gate (`0F`)**: Every `voice_assets[]` entry (unless using `reuse_from`) MUST specify `id`, `role`, `save_as`, `instruct` (100% pure positive acoustic descriptors ONLY — NEVER sigh/breath/gasp/laughter cues `叹气`/`轻叹`/`气声`/`喘息` AND **NEVER Chinese negation clauses `非XXX腔`/`不要XXX`**), **`sample_text` (REQUIRED: an independent 6–10s neutral Chinese audition sentence ~25–42 chars for VoxCPM2 voice design, NEVER copy-pasted verbatim from the opening narration/dialogue!)**, `f0_range_hz`, and `casting_profile`. After Stage 5A visual approval, design fresh 48kHz voice masters via **`OpenBMB/VoxCPM2` (`ComfyUI/models/voxcpm/VoxCPM2`)** (`--voices-only --audition-takes 3` → user selects A/B/C via `--select-take`, optionally `--archive-voice`). Optional per-role `audition_modifiers` lets heroic/epic roles audition tailored acting directions. Local `librosa` checks F0 + brightness + ensemble separation (>=20Hz apart).
   - **Route-1 Unified Stage 6.5 (`narration` + `dialogue_tts`) on `VoxCPM2` Controllable Clone + Tiered F0 Drift Guard & Contour QA (`0D`)**: Pre-synthesize BOTH external `narration` AND on-screen `dialogue_tts` via **`VoxCPM2` Controllable Clone** (`reference_wav_path` + parenthesized `({prosody_instruct}){text}`, default `cfg_value=2.5`, `inference_timesteps=15`, native 48kHz; NEVER use parenthesized style tags with `prompt_wav_path` continuation mode!) BEFORE video rendering. Intensity-tiered F0 drift guard (`calm` ±25%, `dramatic` -32%/+48%, `climax` -32%/+85% so high-energy battle cries are never flattened!) + 3-segment YIN F0/RMS contour QA + `ffprobe` H3 `17n+5` calibration + padded `Dlg_*.wav` for H3 `lock_source`. NEVER mix `(S0)` narration and `(S1+)` dialogue in the same segment; omit `<d>` on external-narration shots.
   - **H3 `lock_source` Official Lip-Sync Contract (`0I`, `0I-5`, `0I-6`, HARD ERROR)**: Every `dialogue_tts` / `lock_source` shot MUST write `<Audio 1>: fully_copy` in `retention_analysis`, strictly `Preserve the source audio unchanged.` in `overall_soundscape`, keep speaker ID `(S1+)` OUTSIDE `<d>[Chinese]...</d>`, and include phoneme-level pause-closure lip-sync + multi-beat upper-body motion. Apply physical room feel in Stage 7.4 via `acoustic_space` instead of competing SFX in `overall_soundscape`.
     - **Zero-Lag Pre-Speech Blocking (`0I-5`, HARD ERROR)**: Because `lead_in_sec` defaults to `0.40s` (~frame `10`), NEVER stage multi-step silent pre-speech actions (`"first cups... lifts to ear... then lowers and says <d>"`) before `<d>` while `lead_in_sec < 1.2s`, or audio plays while character lips stay still! Either speak immediately with concurrent upper-body gesture, raise `dialogue_tts.lead_in_sec` to `1.5–2.5s`, or split silent reaction into a preceding shot.
     - **Post-Speech Speaker Lip-Closure (`0I-6`, WARNING)**: Explicitly state immediate lip closure after the final syllable for the speaker (`"After the final syllable, <Subject> closes lips cleanly..."`) plus closed-mouth listener to prevent unclosed parted-mouth drift in the silent tail.
   - **Scene-Anchor Camera Axis & 180° Spatial Consistency (`0J`, HARD ERROR)**: Label every `scene` anchor's explicit camera facing direction in Gate ①/② (e.g., `looking INTO shop doorway` vs reverse-angle `looking OUT from shop doorway down the alley`). When a character exits a landmark and walks away down a street, generate a **reverse-angle exterior `scene` anchor** looking AWAY from the doorway—NEVER reuse an inward-looking scene (with the doorway in background) while asking the character to turn "toward camera and distant shopfront" or walk away from camera back toward that landmark.
   - **Speech Budget (`0E` & `0E-TTS`) & Multi-Character Anti-Clone (`0G`/`0H`)**:
     - **External TTS (`narration` / `dialogue_tts`, `0E-TTS`, HARD ERROR)**: Every `standalone` (1-segment) shot MUST stay within H3's `15.08s` ceiling (`<= 42` CJK chars recommended, **HARD ERROR if estimated speech + `1.25s` breathing > `15.08s` (~`> 45–47` CJK chars)** — split into 2+ `standalone` cuts or use `continuous`!); and every sequence's planned H3 duration MUST NOT severely underestimate its spoken word count (HARD ERROR if H3 grid < fast-speech physical minimum `cjk/4.2 + en/2.6 + lead_in + 0.50s`).
     - **Native H3 Dialogue (`0E`)**: For uncalibrated native H3 `<d>` dialogue, `6s` clips MUST stay ≤12 CJK chars (`15–22` chars need `8–10s` `standalone` cuts).
     - **Multi-Character Anti-Clone (`0G`/`0H`)**: Whenever ≥2 character 4-view sheets appear in one segment, explicitly lock exact headcount, left/right placement, and anti-duplication; in `continuous` sequences, NEVER drop-and-reinsert a character sheet (`A→B→A+B`).
9. **Verify Subject IDs, Tail QA Frames & Living Handbook Sync**:
   - Every `<Subject M>` used in `summary` / `retention_analysis` / `detailed_description` MUST be defined in `subject_definitions`.
   - Stage 7 automatically extracts `_qa_frames/<seq>_tail2s_*.jpg` and `_end_*.jpg`; inspect tail frames before marking a sequence delivered!
   - **Living Doc Sync**: Any future modification to ComfyUI workflows, models, parameters, or pipeline stages MUST simultaneously update `<COMFYUI_ROOT>\全自动AI影棚工作流总览.md`.

10. **影视运镜防呆板与 H3 短剧自动调度（`0K-1`–`0K-6`）**：导演 Agent 按题材、情绪弧线与台词密度全自动决定景别、机位、运镜、视差和进阶路由，零额外用户提问。决策与英文句式见 [运镜手册](./references/cinematography-and-camera-guide.md)。
    - `0K-1` / `0K-2`：H3 原生 **Motion Type + Amplitude + Speed** 三元组前置到动作触发点；用近景遮挡与远景相对位移写出视差。要静止就明写 `Static Shot`；不要前 70% 无调度、只在段尾补 `drifts subtly`。
    - `0K-3`：单段硬拦截 `Dolly Zoom`、`Whip Pan`、`360° Orbit` 及单镜堆砌 ≥3 类互斥运镜轴；改拆稳定机位。`Arc Shot` 限 15°–35°，`Tracking Shot` 控中慢速。
    - `0K-4`：对话先以双人景定左右，再按台词动因编排 OTS → Reverse MCU → Hand/Prop BCU；沿 `0J` 的 180° 轴线同侧覆盖，不换边、不让前景挡住说话者的嘴。
    - `0K-5`：≥7s 旁白、空镜或动作镜自动路由原生多镜与声桥；`lock_source` 正脸对白保留完整发声与口型，不在句中切镜或用 `<scenetrans>` 割断台词，反应镜移到句后。
    - `0K-6`：MOSS `paxsinica_v3` 纯黑白手绘分镜只供预演，整张宫格和带镜号总览严禁进 H3；分镜自动继承项目角色/场景地域锚点并强制纸面线稿灰度输出（`R==G==B`）。极难构图才可用无字无框单格 `shot_XX.png`；`retention_analysis` 必标 `weak_reference`，彻底丢弃黑白线稿／素描质感，只保机位、景别和左右站位。

---

## Streamlined 6-Gate Workflow

### Stage 1 → Gate ①: 创作剧本并审定（含中文台词表演导演谱，`01_screenplay.md`） — **HARD STOP GATE ①** *(AGY / Director Agent)*
1. Analyze the user's story or draft screenplay (runtime, aspect ratio `9:16` / `16:9`, visual style, dialogue language). Ask clarifying questions only if key intent is ambiguous.
2. Write `01_screenplay.md` with logline, character bible (stable appearance + voice `(S1)`, `(S2)`), scene list, full dialogue beats with **Chinese Line Direction（中文台词表演导演谱：发声空间 / 句内情绪弧线 `flat|crescendo|fall|snap` / 烈度 `calm|dramatic|climax` / 气口标点与重音走势）**, and a **Dynamic Sequence Split & Word-Count Budget Table（《全集字数与时长核算表》）** listing for **every shot**: `有效字数` + `测算语音秒数（按 3.3–3.6 字/秒或对白语速）` + `规划 H3 秒数（含 ~1.25s 起落留白）` + `模式 (≤15s standalone / >15s continuous)` — plus a **bottom total row** verifying `全集总字数（100% 覆盖无遗漏）`、`纯语音总时长`、`含留白真实成片总时长`，and confirming **zero `standalone` shot exceeds `42–45` CJK chars / `15s`**!

   在同一张分镜核算表加入下列调度列。导演 Agent 自动逐镜编排，在表前写一句**全片运镜节奏总览**，不增加用户问题。例如：开场用平视双人景定左右，对白密处稳住同侧正反打，递信时借窗棂慢移揭出听者，尾拍静止等反应。

   | 镜号 | 有效字数 | 测算语音秒数 | 规划 H3 秒数（含留白） | 模式 | 镜头调度（景别/机位/运镜与动因/前景视差） |
   |---|---:|---:|---:|---|---|
   | S01（示例） | … | … | … | standalone | 平视中双人景；她递信时小幅慢横移，近处窗棂先滑出，远处听者的脸露出。 |
   | **合计** | 全集总字数（100% 覆盖） | 纯语音总时长 | 含留白真实成片总时长 | — | — |

3. **STOP (Gate ①)**: Present `01_screenplay.md` and the verified word-count & duration budget table. Wait for explicit user approval before writing prompts.

### Stage 3 → Gate ②: 生成提示词 + 审词并一次性拍板生图方案与交接方式 — **HARD STOP GATE ②** *(AGY / Director Agent)*
1. Design `image_assets` and **recommend ONE primary T2I engine (`moss` / `krea2` / `qwen21`) + rationale + per-asset checkpoint `style` & `lora_preset`** based on the screenplay's genre, characters, and landscapes (see [image-backends-guide.md](./references/image-backends-guide.md)). Fill every `voice_assets[]` item with non-empty `id`, `role`, `save_as`, pure-positive `instruct`, and **`sample_text` (6–10s Chinese audition sentence, required by `--dry-run`)**; fill every `dialogue_tts` / `narration` with `prosody_instruct`, `prosody_arc`, `intensity`, and `cfg_value` (default `2.5` for VoxCPM2).
   - **自动编译分镜预演**：写 `project.json` 时在 `image_assets` 自动生成 `category: "storyboard"` 条目。导演按镜数与 `16:9` / `9:16` 自动排 MOSS `paxsinica_v3` 纯手绘灰度 4/6/8 宫格，每格 `visual` 须显式写清人物族裔/年代服饰/场景锚点，并自动继承 `character`/`scene` 地域语境与防写实/欧美漂移负向词，计算等比 `panels` 与精确像素 `bbox`；分镜永锁 `moss` + `paxsinica_v3`（Spectrum 25步）+ `1080p` + 物理纯灰度输出。下列正片定妆引擎与清晰度选择（包括 `krea2` / `qwen21`）不覆盖分镜，也不为它另设选项。
2. Write `project.json` and human-readable `02_storyboard_prompts.md` obeying all Anti-Snapback & Audio Rules, then run mandatory offline validation with the `0A–0K` Linter (`--dry-run`) (**must pass with 0 errors**):
   ```powershell
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --dry-run
   ```
3. **STOP (Gate ② — 审词 + 生图方案 + 执行去向一次拍板)**: Present `02_storyboard_prompts.md`, the `--dry-run` report, and your **T2I Engine Recommendation** in ONE turn with **3 explicit choices**:
   - **① 文生图引擎三选一（`--image-backend`）**（Agent 给推荐，用户采纳或自行三选一）：
     - **`1`、`moss`** *(`MOSS-Image-Spectrum.json` — 25步加速 + 10 主模型 / 8 LoRA，古风/四视图/写实均衡；需搭配 ② 分辨率档)*
     - **`2`、`krea2`** *(`▶▷Krea2-Lora双采极清USD放大.json` — 10 主模型 / 10 LoRA，真人质感/电影柔光/风格 LoRA 极强；**无 `1080p/2k/4k` 分辨率选择**，只二选一：**默认二采 `two_pass`** [16:9 约 `1920×1088`] 或 **二采 + USD 放大 `usd_upscale`** [16:9 约 `2880×1632`])*
     - **`3`、`qwen21`** *(`YZ金鱼-Qwen_image_2.1-超强多合一.json` 8步纯文生图去反推版 + 5 预设，极速/中文语义/动漫优；需搭配 ② 分辨率档)*
   - **② 清晰度/分辨率确认（按引擎分流）**：
     - 选 **`moss`** 或 **`qwen21`** 时选定妆图分辨率（`--image-res`）：**`1`、`1080p`** *(默认)* ｜ **`2`、`2k`** ｜ **`3`、`4k`**；
     - 选 **`krea2`** 时**不选 `1080p/2k/4k`**，只二选一（`--krea2-mode`）：**`1`、`two_pass` 默认二采** *(快/稳)* ｜ **`2`、`usd_upscale` 二采 + USD 放大**。
   - **③ 后续 ComfyUI 执行方式（默认选 A：分脑交接并停下！）**：
     - **`A`（默认）**：将已验收的决策写入项目的 `HANDOFF_TO_EXECUTOR.md`，在聊天区给出一键交接块，**导演端立即 STOP，不提交任何 GPU 任务**。推荐用 **WorkBuddy** 接管本地 Stage 5–7；其他用户或电脑可用支持本地文件与 CLI 的 MCP/Skill 客户端运行同一契约，不必安装特定客户端或沿用导演会话。
     - **`B`（仅用户明确口令“就在 AGY 直接开跑”时）**：写完交接记录后才在 AGY 同会话直接启动 `--images-only`。
4. **DEFAULT HARD STOP ON HANDOFF (铁律防呆 + 标准一键交接块)**：只要用户在 Gate ② 确认通过但**没有明确说“就在 AGY 跑”**，AGY **一律默认执行 A**：写入完整 `HANDOFF_TO_EXECUTOR.md`（记录已拍板的生图引擎/模式/分辨率、固定 OpenBMB/VoxCPM2 48kHz、项目相对路径、CLI 参数与下一道验收点），在聊天区直接输出以下格式的**一键粘贴交接块**并**立即停下（STOP）**：
   ```text
   【多模型分脑执行提示】Stage 1–4 剧本、中文台词导演谱、提示词与 project.json 已全部定稿并通过 --dry-run（Linter 0A–0K，0 报错）。
   后续 Stage 5–7 默认推荐交给 WorkBuddy。本机或另一台电脑上的兼容 MCP/Skill 客户端也可读取同一交接书，经 .agents/skills/ CLI 从 Gate ③ 接手：

   请接管 ai-film-studio (v3.14.2) 项目 `<project_id>` 的执行阶段（Gates ③–⑥），阅读 `<project_dir>\HANDOFF_TO_EXECUTOR.md` 并严格遵守 4 道执行闸口（每道停下等我验收，严禁自动关闭 ComfyUI，严禁调用收费云端音频转文字）：
   - Project JSON: `<project_dir>\project.json`
   - 已确认生图方案: `moss/qwen21` 用 `--image-backend <moss|qwen21> --image-res <1080p|2k|4k>`；`krea2` 用 `--image-backend krea2 --krea2-mode <two_pass|usd_upscale>`（Krea2 无 `--image-res`）
   - 固定配音: `voxcpm2`（OpenBMB/VoxCPM2 原生 48kHz，`--voices-only --audition-takes 3` → `--audio-only --resume`）
   请先运行 studio_adapter.py preflight、capabilities、projects；核对本机项目和已批准参数后执行 Stage 5A，并在闸口 ③ 停下等我审图。
   ```
   *(If an Executor Agent receives a handoff that did NOT specify engine/resolution, ask that quick question before `--images-only`.)*

### Stage 5A → Gate ③: 批量定妆生图 → 审图确认 / ZIT 局部修复 / 整张重出 — **HARD STOP GATE ③** *(Executor Agent)*
1. Ensure local ComfyUI is running (`start_comfyui.cmd` / `start_comfyui.py` or `comfy_service.py status`).

   **分镜先行**：`image_assets` 中如有 `storyboard` 宫格，最先生成纯手绘黑白分镜预演（`paxsinica_v3` Spectrum 25步，约 20–25s/页，并物理转纯灰度防偏色），按真实 `seq_id` 输出无字单格 `01_images/storyboard/[{stem}_]shot_XX.png` 与带中文镜号的 `*_sheet.png`，再按已确认的正片参数生成高清定妆图。若只想先看镜头调度，可单独运行下列命令，随后再执行第 2 步；不新增必答闸口。

   ```powershell
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --storyboard-only
   ```

2. **Visual-First Casting**: generate all visual anchor images with the confirmed engine (`moss`/`qwen21` use `--image-res`; `krea2` uses `--krea2-mode` ONLY, no `--image-res`) (direct to `ComfyUI/output/AI_Film_Studio/<pid>/01_images/` & staged into `ComfyUI/input/`, auto-freeing VRAM via `/free`):
   ```powershell
   # MOSS / Qwen2.1（带分辨率档）：
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --images-only --image-backend <moss|qwen21> --image-res <1080p|2k|4k>
   # Krea2（仅二选一：two_pass 默认二采 / usd_upscale 二采+USD放大，无 --image-res）：
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --images-only --image-backend krea2 --krea2-mode <two_pass|usd_upscale>
   ```
3. **STOP (Gate ③)**: Present all generated anchor images to the user:
   - **① 全部通过** → 立即自动进入 Stage 5B 捏音色；
   - **② ZIT 局部修复**（默认关闭，仅局部细节崩坏如脸/手/器物时按需启用；不限原图由哪个引擎生成，自动备份原图）：
     ```powershell
     & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --repair-image "hero_anchor.png" --bbox "0.02,0.08,0.24,0.42" --repair-prompt "sharp natural eyes, realistic skin texture" --denoise 0.5
     # Or external mask PNG: --mask "<mask.png>"
     ```
   - **③ 整张重新生成（支持换引擎/模型重抽）**：
     ```powershell
     & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --images-only --only "hero_anchor.png" --image-backend <moss|krea2|qwen21> --image-res <1080p|2k|4k>
     ```

### Stage 5B → Gate ④: 看脸六维翻译 + VoxCPM2 48kHz 3 选 1 试音池定角 — **HARD STOP GATE ④** *(Executor Agent)*
*(Skip Gate ④ only if the project has no `voice_assets`.)*
1. Review approved character sheets and fill `voice_assets[].casting_profile` + `instruct` + **`sample_text` (6–10s Chinese audition sentence, required)** + `f0_range_hz` (+ optional role-tailored `audition_modifiers`) using **100% pure-positive acoustic descriptors ONLY** (NEVER sigh/breath cues, NEVER Chinese negation clauses like `非XXX腔`).
2. Generate 3-take 48kHz audition pool via **`OpenBMB/VoxCPM2` (`ComfyUI/models/voxcpm/VoxCPM2`)** + local `librosa` F0/brightness gate & >=20Hz ensemble separation:
   ```powershell
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --voices-only --audition-takes 3
   ```
3. **STOP (Gate ④)**: Present A/B/C takes alongside the approved character sheets:
   - User picks winning takes (`--select-take "char_a=A,char_b=C"`), optionally archives favorite voices (`--archive-voice`), or re-rolls a single voice (`--voices-only --only "<id>" --audition-takes 3`).
   - *(省事快捷口令：若用户在拍板音色时顺口说“定 B，直接默认 1.0 开拍”，可在 Stage 6.5 预合成后自动跳过 Gate ⑤ 直奔 Stage 7.1 渲染！)*

### Stage 6.5 → Gate ⑤: VoxCPM2 48kHz 可控克隆预合成台词/旁白 + 开拍前听音 & 确认画幅像素 — **HARD STOP GATE ⑤** *(Executor Agent)*
*(If the project has zero narration & zero `dialogue_tts`, OR user explicitly said "direct shoot" at Gate ④, skip Gate ⑤ and shoot directly at `megapixels=1.0`!)*
1. Immediately after Gate ④ approval, synthesize BOTH external `narration` AND Route-1 `dialogue_tts` via **`OpenBMB/VoxCPM2` 48kHz Controllable Clone** (`reference_wav_path` + parenthesized Chinese `prosody_instruct`, default `cfg_value=2.5`, `inference_timesteps=15` + intensity-tiered F0 drift guard + 3-segment YIN F0/RMS contour QA + `ffprobe` H3 `17n+5` auto-calibration + padded `Dlg_*.wav` for `lock_source`, auto-releasing VRAM afterward):
   ```powershell
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --audio-only --resume
   ```
2. **STOP (Gate ⑤ — 合并原 6.5 听音与 7.0 确认 `megapixels`)**: Present synthesized 48kHz dialogue/narration WAVs, prosody contour QA, and calibrated shot durations, and confirm the ONLY video parameter in one breath:
   - 试听成品台词/旁白（单条不满意可调整 `prosody_instruct`/`cfg_value` 后 `--audio-only --only "<seq_id>"` 重配）；
   - 顺带确认唯一视频参数 **`megapixels`（默认 `1.0`：`16:9` `1376×768` / `9:16` `768×1376`）** — 其余 `H3长视频最优工作流.json` 参数（`Cobijada int8` + `pika_h3_flex_ref2va_v1` 6步 `lcm` + 官方 `ManualSigmas` + 闭环漂移校正 `drift_anchor=0.35`，无 RTX 超分）全部锁定默认不再询问（兼容 `--turbo-profile step600|none`）。

### Stage 7.1 → Gate ⑥: 批量渲染分镜视频 → 终审分镜 + 一键收尾（放大 / 封装 / 结束） — **HARD STOP GATE ⑥** *(Executor Agent)*
1. **Batch render individual H3 clips** (never assemble before user review; append `--megapixels <val>` if changed at Gate ⑤):
   ```powershell
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --videos-only --resume --free-between-sequences
   ```
2. **STOP (Gate ⑥ — 合并原 7.2 / 7.3 / 7.4 多重停顿为一次总决策门)**: Present all rendered clips and `_qa_frames/*_tail2s_*.jpg` / `*_end_*.jpg` QA frames.
   - If any clip needs revision: edit `project.json` → `--dry-run` → `--videos-only --only "<seq_id>"` → re-submit until approved.
   - Once all clips pass, offer **two-way finish delivery choices** (after optional SeedVR2 `1080p` / `2k` / `none` upscale):
     1. **出口 A — FFmpeg 一步到位成片（`05_master/`）**：默认推荐，输出纯净主母带 `*_MASTER[_SEEDVR2].mp4` + **必带同名装载版 `.ass` 字幕与 `.srt` 备份**（播放器自动挂载、可随时开关；可选 `--subtitle-style cinema|douyin`、`--burn-subtitles` 硬烧 `_SUB.mp4`、`--transition none|fade|fadeblack`、`--bgm <song_id或路径>`）。
     2. **出口 B — 导出跨电脑剪映交付包（`06_jianying_draft/`，发同事后期剪辑/特效/合成）**：不重复封装 `05_master/`，生成含 `__PROJECT_ROOT__` 占位符的明文多轨剪映草稿（主视频轨保留 40% 环境音 + 独立旁白轨 + 自包含 `02_audio/bgm/` 配乐轨 + 精准字幕轨）与零依赖 Windows **`一键导入剪映.cmd`** 及 `00_交付说明.md`；同事解压整个 `<project_id>` 文件夹到任意盘符双击即可导入。
3. **Final Delivery Execution (`--assemble-only` OR `--export-jianying`)**:
   ```powershell
   # 可选：先批量 SeedVR2 超分（1080p 或 2k）：
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --upscale-only --resume --free-between-sequences --seedvr2-preset <1080p|2k>
   # 出口 A（FFmpeg 一步到位成片 + 必带同名 ASS 装载字幕，可选 --burn-subtitles / --transition fade|fadeblack / --bgm）：
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --assemble-only --subtitle-style cinema
   # 出口 B（导出跨电脑剪映交付包发同事，不重复封装 MP4，可选 --bgm）：
   & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project_dir>\project.json" --export-jianying --subtitle-style cinema
   ```
4. Deliver master MP4 path, ffprobe info, and `[Master Audio QA]` report.
   - **独立启动 / 关闭 ComfyUI（严禁自动关闭，仅在用户主动下令时执行）**：
     - 启动：`start_comfyui.cmd`（或 `scripts\start_comfyui.py`）
     - 关闭：`stop_comfyui.cmd`（或 `scripts\stop_comfyui.py`，先 `/free` 卸载显存再精准终止 ComfyUI）
