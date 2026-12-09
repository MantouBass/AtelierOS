---
name: ai-music-studio
description: Three-gate AI music & album-cover studio powered by official built-in ComfyUI YuE2 nodes (Text-to-Music, SheetSage2 Audio Cover, editable ABC scores) + Krea2 dual-pass (two_pass only, no USD upscale) 1:1 album-cover generation + local OpenBMB/VoxCPM2 48kHz singer casting + post-selection L4 zero-shot singing voice-swap + local librosa/ffprobe QA + two-pass -14 LUFS FLAC/MP3 mastering with embedded cover art & lyrics. Song exports isolate under ComfyUI/output/AI_Music_Studio/<project_id>/. Use when the user asks to write/produce a song, instrumental OST, or cover song with YuE2 in ComfyUI.
---

# YuE2 Music Studio + VoxCPM2 48kHz · 3-Gate Pipeline

Zero standalone apps, zero extra servers, zero third-party YuE2 custom nodes. Music and cover rendering run through ComfyUI (`127.0.0.1:8188`) using official built-in nodes (`CheckpointLoaderSimple`, `YuE2GenerateABC`, `YuE2GenerateMusic`, `EmptyYuE2LatentAudio`, `KSampler`, `VAEDecodeAudio`, `AudioEncoderLoader`, `SheetSage2AudioToABC`, `SaveAudio`) and shares `start_comfyui.cmd` / `stop_comfyui.cmd` with `ai-film-studio`.

---

## Script Resolution (Works in Any Agent / Any CWD)

Always invoke scripts with ComfyUI's bundled Python:

```powershell
$PY      = "<COMFYUI_ROOT>\python_embeded\python.exe"
$RUN     = "<COMFYUI_ROOT>\.agents\skills\ai-music-studio\scripts\run_music_project.py"
$PROJECT = "<COMFYUI_ROOT>\ComfyUI\output\AI_Music_Studio\<project_id>\project.json"
```

Inspect installed YuE2 models & pluggable T2I cover backends at any time:

```powershell
& $PY -X utf8 $RUN --list-backends
```

### Dedicated ComfyUI Export Directory (`AI_Music_Studio`)
New projects keep their brief, project.json and typed outputs together in `ComfyUI/output/AI_Music_Studio/<project_id>/`. Legacy project files in `ComfyUI/user/default/yue2_projects/` remain readable in place. Only approved reference voices are shared via `ComfyUI/input/studio_voice_cast/`.
- `01_scores\` — ABC scores (`score.abc`, `last_generated.abc`, per-run `.abc`), `*_api_prompt.json`, `*_qa.json`
- `02_takes_raw\` — YuE2 raw rendered takes (`SaveAudio` writes directly here, zero duplicate copies)
- `03_cover_art\` — Album cover images (Krea2 `two_pass` `SaveImage` writes directly here, normalized to `album_cover.png`)
- `04_stems\` — L4 vocal/instrumental separation stem cache (`vocals.wav`, `instrumental.wav`)
- `05_voice_swap\` — singer `auditions/`, `<name>_LOCKED.wav` and L4 intermediate tracks (`*_vocals_vc.wav`, `*_raw_remix.wav`)
- `06_master\` — Final `-14` / `-16 LUFS` deliverables (`*_MASTER.flac` & `*_MASTER.mp3` with embedded cover & lyrics, both original and L4 voice-swapped masters)

### Installed ComfyUI Models (Native `.safetensors`)
- **Main Checkpoint** → `ComfyUI\models\checkpoints\`:
  - `yue2_3b_bf16.safetensors` *(installed default; full BF16 AR + NAR + Audio VAE)*
  - *(Also compatible with `yue2_3b_int8_convrot.safetensors`)*
- **Audio Cover / Transcription Encoder** → `ComfyUI\models\audio_encoders\`:
  - `sheetsage2_bf16.safetensors` *(installed)*
- **33 Native YuE2 LoRAs** → `ComfyUI\models\loras\yue2\` (indexed in `catalog.json`, chained via official ComfyUI `LoraLoader` with `strength_clip = ar_scale` and `strength_model = nar_scale`):
  - 15 style LoRAs (`yue2-instrumental`, `yue2-epic-trailer`, `yue2-industrial-rock`, `yue2-dreampop`, `yue2-sv-billie`, etc.)
  - 17 particle sliders (`yue2-slider-male`, `yue2-slider-female`, `yue2-slider-pop`, `yue2-slider-kpop`, `yue2-slider-lofi`, `yue2-slider-rnb`, `yue2-slider-metal`, etc.)
  - 1 optional NAR companion (`yue2-companion-nar-joint-v9`)

---

## Core Quality & Linter Rules (`--dry-run`, M1–M8)

1. **`M1` Model Readiness**: Verifies `yue2_3b_*.safetensors` in `ComfyUI/models/checkpoints/` (and `sheetsage2_*.safetensors` in `ComfyUI/models/audio_encoders/` when `mode == "cover"` without manual ABC). Prints exact Hugging Face URLs if missing.
2. **`M2` Rich English `style` Prompt + 4-Dim Vocal Persona**: Always write `style` in detailed English specifying **language + genre + 4-dim vocal anchor (register + timbre + delivery + dynamic arc, e.g. `deep hoarse bass-baritone, gravelly chest voice, barked staccato verses exploding into raw belted chorus`; NEVER rely on generic `male vocal`/`female vocal` alone!) + arrangement arc + mood + key + BPM**.
3. **`M3` Structured Lyrics, Clean Intro/Outro & Duration Budget (HARD ERROR on Boundary Lyrics)**:
   - Vocal modes (`text_to_music` / `cover`): Always structure lyrics with standard tags (`[Intro]`, `[Verse 1]`, `[Pre-Chorus]`, `[Chorus]`, `[Instrumental Break]`, `[Verse 2]`, `[Bridge]`, `[Outro]`). **HARD LINTER ERROR: Keep `[Intro]` and `[Outro]` pure instrumental (NO sung lines inside `[Intro]`/`[Outro]`)** — placing lyrics in `[Intro]`/`[Outro]` is blocked by default to prevent YuE2 boundary alignment drift, intro breath/sigh bleed, and improvised extra filler words at song end (override only via explicit `allow_boundary_lyrics: true` / `--allow-boundary-lyrics`). Keep total Mandarin length in the crisp sweet spot (~`260–420` CJK chars) and ensure `max_duration` has comfortable headroom (+35–50s).
   - Instrumental mode (`mode: "instrumental"`): Keep `lyrics` as section-tags-only (`[Intro]\n\n[Instrumental]\n\n[Outro]`) — NEVER put sung lines in instrumental mode. **Pure Instrumental Anti-Vocal Rules**: ① Always keep `{"name": "yue2-instrumental", "ar_scale": 0.85, "nar_scale": 0.0}` in `loras` (also auto-attached on render); ② Keep `style` purely focused on instruments, mood, key, and BPM with ONE concise `Instrumental, ..., no vocals` — **NEVER write negative vocal laundry lists (`no singing, no choir, no chanting, no humming, no spoken words, no vocal pads, no voice-like`)**, as repeating vocal words triggers vocal hallucination in YuE2; ③ On render, `run_yue2_comfy.py` automatically pre-checks generated ABC and strips any leaked `V: Vocal` notes to pure chord rests.
4. **`M4` Valid Editable ABC Score (Optional Anti-Cliché Skeleton)**: If providing manual `abc` or `abc_file` (from `--abc-only` or Agent-authored non-cliché chord/meter skeleton like `6/8` Phrygian or key-change Chorus), verify valid `X:` and `K:` headers.
5. **`M5` Cover Reference Audio**: For `mode: "cover"`, verify `reference_audio` exists (auto-staged into `ComfyUI/input/` on render).
6. **`M6` Clean Album Cover via Locked `krea2` (`two_pass` Only, ZERO Text)**: Cover prompts must NEVER request song titles, artist names, typography, or watermarks — 100% pure unobstructed `1:1` artwork. `ai-music-studio` locks album cover generation exclusively to **`krea2` (`▶▷Krea2-Lora双采极清USD放大.json`) in default `two_pass` (二采) mode ONLY** (`usd_upscale` disabled; `moss`/`qwen21`/`custom_workflow` disabled). Agent automatically selects the best Krea2 `style` and `lora_preset` for the song's genre.
7. **`M7` Mandarin Clarity Hard Guard & Multi-Seed Auditioning**:
   - Built-in `--preset`: **`standard`** *(default — 100% official crisp Mandarin articulation baseline: `abc_temp=0.70, top_k=30, rep=1.005, temp=1.0, cfg=1.0`)* | **`creative`** *(safe harmony-boost sweet spot: `abc_temp=0.82, top_k=50, rep=1.01, cfg=1.0`)* | **`wild_off`** *(disables ABC, official safe `cfg=1.02`)*. **HARD LINTER ERROR** if any vocal song sets `abc_temp > 0.88`, `abc_rep > 1.015`, or `cfg_scale > 1.05`!
   - **Prefer `--num-seeds 2 --batch-size 1`** over `num_seeds=1, batch_size=2`: distinct `lm_seed`s produce genuinely different melodies & vocal performances instead of NAR-only near-twins!
   - Built-in **ABC Singability Guard** automatically checks generated `V: Vocal` tracks for unsingable multi-octave glitches (`,,`/`''`) or overly sparse whole-bar collapses.
8. **`M8` Native ComfyUI LoRA Chain & Anti-Collapse Guard**: Supports `loras: [{ "name": "yue2-epic-trailer", "ar_scale": 0.45, "nar_scale": 0.35 }]` in `project.json` or repeatable `--lora id[:ar[:nar]]`. Avoid setting `yue2-slider-male`/`female` > `0.45` (pulls toward average voice); prefer micro-dose character LoRAs (`0.15–0.35`) for vocal coloring.

---

## Streamlined 3-Gate Human-in-the-Loop Workflow

> **CRITICAL**: Never auto-stop ComfyUI after rendering or mastering. Use `start_comfyui.cmd` / `stop_comfyui.cmd` strictly on explicit user command.

### Stage 1 → Gate ①: 音乐策划与词曲大纲 + 一次性拍板出曲参数 — **HARD STOP GATE ①**
1. Clarify with the user (if not already provided):
   - Creation mode: **`text_to_music`** (原创写歌) / **`cover`** (参考曲扒谱翻唱改编) / **`instrumental`** (纯音乐/影视配乐)
   - Theme, emotional arc, language, BPM & key, target duration
   - **4-Dim Vocal Persona Card (声线 4 维画像)** *(for vocal songs)*: ① 声部音区 + ② 声带质感 + ③ 咬字唱法 + ④ 主副歌情绪反差
   - **Anti-Cliché Rhythm & Harmony Plan (反套路拍号/调式规划)** & clean `1:1` album cover concept
2. Draft `01_song_brief.md` beside `project.json`.
3. **STOP (Gate ① — 合并原 Stage 2 审词曲与 Stage 4 参数确认)**: Present `01_song_brief.md` **together with one compact default render-settings block** so the user approves lyrics + settings in a single reply:
   - **抽卡策略**：默认 `num_seeds=2, batch_size=1`（2 个独立 `lm_seed` 真多谱对比）
   - **创造力预设**：默认 **`standard`**（官方最清晰中文吐字基线）｜可选 `creative` / `wild_off`
   - **扩散步数**：默认 `32`（精细可 `50`）
   - **专辑封面**：默认开启，锁定 **`krea2` 默认二采（`two_pass`，无 USD 放大）** 生成 `1:1` `1080p` 封面（Agent 按曲风自动匹配 `style` 与 `lora_preset`）

Run `--dry-run` (M1–M8) and optionally `--abc-only` to review the score. Confirm the mode, cover switch, steps, preset and independent seed count. For a vocal song continue to casting **before** rendering; instrumentals skip Gate ② automatically.

### Gate ②: 歌手试音定声（本地 OpenBMB/VoxCPM2 48kHz）— **STOP 等用户选声**

Describe resonance, texture and articulation in positive acoustic terms. Do not include negations or sigh/gasp directions. The default lyrical Mandarin reading exposes sustained vowels and register changes. Compare A 沉厚稳重、B 质感锋芒、C 松弛自然 with measured median F0, spectral centroid, duration and score; these are aids, not an automatic selection. The model loads once for the pool. Weights: `models/voxcpm/VoxCPM2`; HF/ModelScope caches: `models/voxcpm/_cache` on the portable drive.

```powershell
& $PY -X utf8 $RUN --project $PROJECT --singer-audition --singer-instruct "胸腔共鸣温暖，尾音舒展" --voice-name 岚 --audition-takes 3
# Optional: --voice-text "…" --voice-seed 42. Wait for the user's choice before locking.
& $PY -X utf8 $RUN --project $PROJECT --select-singer-take B --archive-singer 岚_暖声
```

Alternatively `--bind-singer <audio>` locks a measured local/shelf reference, or `--skip-singer` keeps YuE2's own voice. Selection creates `05_voice_swap/<name>_LOCKED.wav` and publishes a WAV/JSON pair to the shared cast directory. `--archive-singer <label>` can later archive a bound or selected singer. Decisions live under `project.json → singer_casting`.

After locking or skipping, render YuE2 takes (`--render`) and optionally the cover (`--cover-art`). A solo lock may supplement **only the submitted style**. For duets never replace the two-part direction with one singer's hint. Casting does not clone timbre at render time or modify the project's style. Gate ① also provides a direct-render shortcut when not casting.

**双槽位契约。** 纯音乐优先；否则显式 `vocal_mode: solo|duet` 优先于对 `style` / `lyrics` 的关键词识别。不要为了兼容旧项目而改写它。`--singer-slot lead`（默认）沿用顶层 `singer_casting`；`--singer-slot co_singer` 操作 `singer_casting.co_singer`。两个池的 Take 编号互不影响。读取导演的 `instruct` / `singer_instruct` 与 `sample_text` / `voice_text`；合唱可只锁一位，也可全局跳过定声。

```powershell
& $PY -X utf8 $RUN --project $PROJECT --singer-slot lead --bind-singer "uploads/主唱.wav"
& $PY -X utf8 $RUN --project $PROJECT --singer-slot co_singer --bind-singer "uploads/搭档.flac"
```

### Gate ③: 试听选轨 · L4 换声 · 母带封装 — **HARD STOP GATE ③**
Present the take paths, cover and QA (duration, BPM, integrated LUFS, True Peak and warnings). Confirm the winning **song** take before applying L4 (时机 1) or mastering it unchanged:
1. **定稿做母带封装（推荐，支持精准头尾裁切）**：选定满意的 Take（如第 1 版）→ 双通 FFmpeg `-14 LUFS` / `-1.0 dBTP` 标准化 + 尾段静音清理（可选 `--trim-start` / `--trim-end <秒>` + `--fade-out <秒>`）+ 嵌入专辑封面与歌词元数据，输出 `06_master\<id>_MASTER.flac` + `.mp3`：
   ```powershell
   & $PY -X utf8 $RUN --project $PROJECT --select 1 --master
   # 精准裁切尾段示例：
   & $PY -X utf8 $RUN --project $PROJECT --select 1 --master --trim-end 272 --fade-out 3.5
   ```
2. **时机 1 · L4 换声并封装**：选定成曲后分离干声与伴奏 → 以锁定歌手或显式参考音频运行 Seed-VC → 回混、封装。`auto` 按两者的中位 F0 推荐原调或严格升/降八度；阈值为 6.5 半音，测不到可靠 F0 时保留原调。可手动指定 `0` / `12` / `-12`，空间可选 `rock` / `dry` / `epic` / `hall`。换声动作已导出换声母带，不必再对原轨执行 `--master`。
   ```powershell
   & $PY -X utf8 $RUN --project $PROJECT --select 1 --swap-voice locked --vc-shift auto --vc-reverb rock
   & $PY -X utf8 $RUN --project $PROJECT --swap-voice "客席歌手.wav" --vc-shift -12 --target-lufs -16
   & $PY -X utf8 $RUN --project $PROJECT --swap-voice locked --co-swap-voice locked --swap-target duet_both
   & $PY -X utf8 $RUN --project $PROJECT --swap-voice "uploads/客席.wav" --swap-target high_register
   ```

   `all` 为 CLI 默认值，保留单声部路径。Studio 双人模式默认 `duet_both`：两份参考以中位 F0 配对，分界取几何均值并限于 165–245 Hz，缺可靠值时用 205 Hz。`low_register` / `high_register` 只替换指定音区，未选音区使用原始干声。约 350 ms 平滑、250 ms 短气口保持与 70 ms 交叉淡化用于交替声部，不是重叠人声身份分离器。两槽均可传项目相对 `uploads/...`：`locked` 优先相应锁定，`auto` 优先本步 `voice_ref_path` / `co_voice_ref_path` 再回退锁定。
3. **锁定乐谱重抽编曲/人声**：复用 `last_generated.abc`（或编辑后的 `score.abc`）仅换 `seed`/`style`：
   ```powershell
   & $PY -X utf8 $RUN --project $PROJECT --render --use-abc last_generated.abc --seed 123456
   ```
4. **改词/换风格重抽** 或 **换 Krea2 主模型/LoRA 单独重出封面**：
   ```powershell
   & $PY -X utf8 $RUN --project $PROJECT --cover-art --cover-style <landscape_art|raw_film_skin|anime_genesis|...> --cover-lora-preset <guofeng_classic,epic_cinematic_light|...>
   ```
5. **结束**（保留 ComfyUI 运行，绝不自动关闭）。
