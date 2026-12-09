# Pluggable Image Backends, Checkpoint/LoRA Selection & ZIT Repair Guide (`image_backends/`)

Both `ai-film-studio` (3-engine hot-swap: `moss`, `krea2`, `qwen21` + `custom_workflow`) and `ai-music-studio` (locked exclusively to `krea2` default `two_pass` mode) draw from the modular **Image Backend Registry** (`scripts/image_backends/`). **`moss` and `qwen21`** use the unified **`1080p` / `2k` / `4k`** resolution preset system (`--image-res`), whereas **`krea2` does NOT have `1080p/2k/4k` choices** — it selects purely between **`two_pass` (默认二采)** and **`usd_upscale` (二采 + USD 放大)** via `--krea2-mode`. Any film project using `moss_layout_draft` automatically flattens to prose when hot-swapped to `krea2` or `qwen21`!

---

## 1. Unified Resolution Presets (`--image-res` — for `moss` & `qwen21` ONLY)

| Preset | `16:9` Output | `9:16` Output | `1:1` Output | Execution Strategy (16GB RTX 5070 Ti Safe) |
| :--- | :---: | :---: | :---: | :--- |
| **`1080p`** *(Default)* | `1920 × 1088` | `1088 × 1920` | `1440 × 1440` | Native direct generation (~2.0 MP), fastest & ideal for H3 Ref2VA anchors |
| **`2k`** | `2560 × 1440` | `1440 × 2560` | `1920 × 1920` | Native 2K with automatic `VAEDecodeTiled` + VRAM-safe cache offloading |
| **`4k`** | `3840 × 2160` *(Qwen2.1: `2176`)* | `2160 × 3840` | `2880 × 2880` | `1080p` native base + `OmniSR_X2_DIV2K` 2× upscale + `lanczos` fit (zero OOM; or `krea2 --krea2-mode usd_upscale`) |

---

## 2. Screenplay-to-Engine & Model Routing Matrix (Agent Mandatory Reference)

At **Stage 3** and **Stage 5A.0 (Pre-T2I Engine Gate)**, Agent first recommends ONE primary engine (`moss` / `krea2` / `qwen21`) based on the script's dominant aesthetic (user may accept or pick any of the 3), and then routes per-asset `style` & `lora_preset`:

- **优先推荐 `moss`**：古装/历史/国风长剧、含复杂空间构图或需要精准四视图版面服从（支持 `moss_layout_draft`）、写实与国风均衡。
- **优先推荐 `krea2`**：追求顶级真人皮肤/电影质感、港风/胶片/史诗光影大场景、高度依赖风格 LoRA（`QuadView` / `古韵国风` / `MJ影视柔光` / `真实幻想`）的剧集；默认 **`two_pass` 二采**，极精大场景可选 **`usd_upscale`**。
- **优先推荐 `qwen21`**：需要极速出图（8 步 Turbo）、强中文语义理解、或现代/亚洲写实与 2D 动漫快速批量定妆。

| Script Scenario / Asset Type | `moss` Recipe (`style` + `lora_preset`) | `krea2` Recipe (`style` + `lora_preset`) | `qwen21` Recipe (`style`) |
| :--- | :--- | :--- | :--- |
| **古装/武侠/历史人物四视图** | `paxsinica_v3` 或 `sft_guanlan` + `guanlan` | `asian_portrait` + `quad_view,guofeng_classic` | `asian_portrait` 或 `turbo_8step` |
| **古风山水/雨夜茶肆/史诗大场景** | `sft_guanlan` 或 `moody_cinema` / `ray_art` | `landscape_art` 或 `cinematic_director` + `epic_cinematic_light` (古风加 `guofeng_classic`) | `ray_art` 或 `turbo_8step` |
| **现代/民国写实真人主角** | `refined_realism` 或 `dirty_realism` + `canon_real` / `ultra_real` | `asian_portrait` 或 `raw_film_skin` + `asian_hina_portrait` (时尚加 `ins_portrait`) | `asian_portrait` 或 `realism_noctq` |
| **年代剧/港风/文艺电影胶片感** | `moody_cinema` 或 `photographic` + `retro_film` | `raw_film_skin` + `mj_color_filter` | `realism_noctq` |
| **仙侠/奇幻/梦境概念场景** | `ray_art` 或 `paxsinica_v3` + `feverdream` | `beauty_aesthetic` + `fantasy_realism` (`0.55` 不锁脸) | `ray_art` |
| **高精度建筑/自然风光空镜** | `photographic` + `canon_real` (`c2n0n`) | `minimal_realism` 或 `landscape_art` + `epic_cinematic_light` | `turbo_8step` |
| **2D 动漫/国漫/番剧角色与场景** | `anime_oneobsession` | `anime_genesis` 或 `semi_anime` + `anime_illustration` | `anime_2d` |
| **精准文字/招牌/复杂四视图布局** | `sft_base` / `sft_guanlan` *(支持 `moss_layout_draft`)* | `cinematic_director` + `quad_view` | `turbo_8step` *(强中文排版)* |

---

## 3. Backend 1: `moss` (`MOSS-Image-Spectrum.json` — Default + On-Demand ZIT Repair)

- **Main Pipeline**: `ModelAttentionBackend("comfy kitchen attention")` → `SkipLayerGuidanceDiTSimple(single="22")` → `SpectrumMOSSImageAdaptive(7,1,1,2,2.0,0.5)` → `KSampler(25 steps, cfg=2.5, er_sde, simple)` → `VAEDecode` / `VAEDecodeTiled` → `easy cleanGpuUsed` → `SaveImage`.
- **10 Checkpoints (`style`)**: `paxsinica_v3` *(default)*, `sft_guanlan`, `sft_base`, `refined_realism`, `dirty_realism`, `photographic`, `moody_cinema`, `ray_art`, `anime_oneobsession`, `turbo_8step`.
- **8 Stackable LoRA Presets (`lora_preset`, comma-separated)**: `none`, `guanlan`, `retro_film`, `canon_real` *(auto-prepends trigger `c2n0n`)*, `ultra_real`, `feverdream`, `realism_slider`, `nice_portrait`.
- **On-Demand ZIT Local Detail Repair (OFF by default — Stage 5A Review Gate)**:
  ```powershell
  & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project.json>" --repair-image "char_shen_4view.png" --bbox "0.02,0.08,0.24,0.42" --repair-prompt "sharp natural eyes, clean skin" --denoise 0.5
  ```

---

## 4. Backend 2: `krea2` (`▶▷Krea2-Lora双采极清USD放大.json` — Dual-Pass Default / Optional USD Upscale, No `1080p/2k/4k`)

- **Modes (`--krea2-mode` / `krea2_mode` — Krea 2 ignores `--image-res`)**:
  - **`two_pass`** *(Default 默认二采)*: Native ~1MP Pass 1 → `LatentUpscaleBy(bicubic, 1.5x)` → Pass 2 refinement (`5 steps, cfg=1.0, euler/simple, denoise=0.5`) → `VAEDecode` (`16:9` → `1920×1088`, `9:16` → `1088×1920`, `1:1` → `1536×1536`).
  - **`usd_upscale`** *(Optional 二采 + USD 放大)*: Appends Stage 03 `UltimateSDUpscale` (`OmniSR_X4_DIV2K`, `upscale_by=1.5`, `4 steps`, `euler/simple`, `denoise=0.2`, `2×2` dynamic tile formula `(a*c+64*2)/2`) directly on top of Pass 2 (`16:9` → `2880×1632`, `9:16` → `1632×2880`, `1:1` → `2304×2304`) for ultra-crisp micro-details.
- **10 Checkpoints (`style`)**: `cinematic_director` *(default: serendipity_v30)*, `asian_portrait` *(intorealismAsian_v1)*, `raw_film_skin` *(moodyKrea2Mix_v8)*, `natural_camera` *(Softrealism)*, `beauty_aesthetic` *(AingmixKroma)*, `landscape_art` *(rayArtshoot_v5)*, `minimal_realism` *(kWALUAN_v08)*, `photo_flex` *(intorealism_v40)*, `semi_anime` *(kALUAN_v03)*, `anime_genesis` *(seeKrea2_genesis_v2)*.
- **10 LoRA Presets (`lora_preset`, comma-separated)**: `none`, `quad_view` *(QuadView 4-view turnaround)*, `guofeng_classic`, `epic_cinematic_light` *(MJ 影视柔光)*, `mj_color_filter`, `fantasy_realism` *(0.55 不锁脸)*, `asian_hina_portrait`, `charm_style`, `ins_portrait`, `anime_illustration`.
- **Example CLI**:
  ```powershell
  # Default 2-pass (two_pass) with Asian portrait + QuadView & Guofeng LoRAs
  & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project.json>" --images-only --image-backend krea2 --krea2-mode two_pass --image-style asian_portrait --lora-preset quad_view,guofeng_classic
  # Optional USD upscale mode (usd_upscale) for epic landscapes
  & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project.json>" --images-only --image-backend krea2 --krea2-mode usd_upscale --image-style landscape_art --lora-preset epic_cinematic_light
  ```

---

## 5. Backend 3: `qwen21` (`YZ金鱼-Qwen_image_2.1-超强多合一.json` — Pure T2I Only, No Reverse-Tagger)

- **Pipeline**: Extracts strictly the pure T2I branch (`UNETLoader` → optional `LoraLoaderModelOnly` → `QwenImage21Cache(auto, default)` → `TextEncodeQwenImage21` → `SamplerCustomAdvanced` with official 8-step Turbo `ManualSigmas`, `cfg=1.0`, `euler` → `VAEDecode` / `VAEDecodeTiled` → `easy cleanGpuUsed` → `SaveImage`). Completely strips `QwenImagePromptOptimizer` and all image-reference/reverse-tagger nodes.
- **5 Presets (`style`)**: `turbo_8step` *(default)*, `asian_portrait` *(Hina AsianMix v3)*, `realism_noctq` *(NoctQ v4 + 8step LoRA)*, `ray_art` *(RayQwen21 + 8step LoRA)*, `anime_2d` *(Nick 2Anime)*.
- **Example CLI**:
  ```powershell
  & $PY -X utf8 "$SCRIPTS\run_project.py" --project "<project.json>" --images-only --image-backend qwen21 --image-res 1080p --image-style asian_portrait
  ```

---

## 6. Backend 4: `custom_workflow` (Zero-Code Drop-in ComfyUI API JSON)

Point any asset to an exported ComfyUI `Save (API Format)` JSON with `backend: "custom_workflow"`, `workflow_json`, `prompt_node_id`, and `resolution: "1080p"|"2k"|"4k"`.
