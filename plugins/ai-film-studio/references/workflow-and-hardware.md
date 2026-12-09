# Workflow Architecture & Local Hardware Reference

**Execution host.** After Gate ② the director stops and hands `HANDOFF_TO_EXECUTOR.md` to **WorkBuddy** by default for local Stages 5–7 (Gates ③–⑥). Any MCP/Skill client with file and CLI access can use the same [`.agents/skills/` contract](./multi-agent-and-longfilm-guide.md). Resolve paths and preflight on the *receiving* host; the drive letter and hardware below describe this installation, not a client requirement. Voice design and cloning run in that host's portable Python using **OpenBMB/VoxCPM2 48kHz**; pointing the adapter at a different ComfyUI URL does not move speech inference there.

## 1. Node Graph Breakdown (`workflows/H3长视频最优工作流.json`, `v3.13.0`)

The optimal 10-node workflow is bundled directly inside `.agents/skills/ai-film-studio/workflows/H3长视频最优工作流.json` (and synced to `ComfyUI/user/default/workflows/H3长视频最优工作流.json`), centered on the updated `ComfyUI-MiniMaxH3-lanxi` + ComfyUI core native `ManualSigmas` / `CreateVideo` / `SaveVideo`:

```text
[2: UNETLoader (Cobijada Hybrid int8)] ──▶ [10: LoraLoaderModelOnly (pika_h3_flex_ref2va_v1, 1.0)]
                                                        │
                                                        ▼
[1: LanxiH3Studio]                       [9: ModelAttentionBackend (pytorch)]
   (segments_json, nvfp4 CLIP)                          │
        │                                               ▼
        │ LANXI_H3_SEGMENTS      [21: MiniMaxH3MemoryEfficientSageAttentionPatch]
        │                                               │
[33: ManualSigmas (6-step)] ────┐                       │
[43: LanxiH3LatentCache] ───────┤                       │
        ▼                       ▼                       ▼
                      [6: LanxiH3LongVideo (lcm, steps=6, drift_anchor=0.35, drift_lock=True)]
                         ├─ frames (IMAGE, 24fps) ──┐
                         └─ audio  (AUDIO) ─────────┴─▶ [65: CreateVideo (24fps, sRGB)] ──▶ [66: SaveVideo (mp4, h264)]
```
*(Notes: Redundant `PathchSageAttentionKJ`, legacy NSFW LoRAs, `RTXVideoSuperResolution`, and third-party `WASSaveVideo` are completely removed. Post-review upscaling is handled by `TE-Speed-SeedVR2` in Stage 7.3.)*

### Critical Source-Code Facts (`ComfyUI-MiniMaxH3-lanxi`)

1. **`LanxiH3Studio` (`gh/nodes.py` & `gh/long_video.py`)**:
   - `LanxiH3Studio.execute()` immediately delegates to `build_multi_plan(...)` and returns `LANXI_H3_SEGMENTS`.
   - All per-segment prompts, keyframes, reference images/videos/audios, RefMods, and per-segment LoRAs are read **exclusively** from `segments_json`. Top-level `prompt`, `prompt_override`, `first_frame`, and `ref_image_1..9` inputs on `LanxiH3Studio` are ignored in multi-segment execution.
   - To make a generated project visible inside the ComfyUI browser UI panel as well, both `segments_json` and `gh_state_json` (plus `properties.gh_h3_state`) must be updated together (`run_h3_8shot.py --save-ui-workflow` handles this automatically).

2. **`LanxiH3LongVideo` Latent Continuation (`gh/long_video.py`)**:
   - Frame alignment: H3 operates on a `17n + 5` pixel grid at 24 fps (`5n + 2` video latent tokens):
     - `4s` → `107` frames (`4.46s`)
     - `5s` → `124` frames (`5.17s`)
     - `6s` → `158` frames (`6.58s`)
     - `8s` → `192` frames (`8.00s`)
   - When `latent_continue: true`:
     - At the end of segment $k$, `_save_tail_latent` saves the last **`CARRY_TOKENS = 7` video latent tokens** (= **`CARRY_FRAMES = 22` pixel frames** = `0.917s`) and **`CARRY_AUDIO_STEPS = 36` audio latent steps** to `temp/lanxi_h3_latent_cache/tail_<sha1>_<seg>.pt`.
     - Before sampling segment $k+1$, `_carry_latent` places those 7 tokens + 36 audio steps at the start of segment $k+1$'s `av_latent`, setting `video_mask[..., :7] = context_noise` and `audio_mask[..., :36] = 0.0`.
     - After decoding segment $k+1$, the duplicated first `22` pixel frames and `22/24` seconds of audio are trimmed before concatenation.
   - **Recommended `drift_anchor`, `drift_lock` & `context_noise` for continuous sequences**:
     - `drift_anchor: 0.35` + `drift_lock: true` (closed-loop per-channel latent affine anchoring on newly generated tokens only; carried 7 seam tokens stay byte-identical with a 3-token ramp) prevents progressive darkening/saturation drift over 4–8 continuous segments.
     - `context_noise: 0.08` lets the sampler lightly clean carried facial/surface latents at each seam without breaking pose or motion continuity (audio remains strictly held at `0.0`; per-segment seeds auto-increment inside `LanxiH3LongVideo`).
     - Updated `run_long_video` generates `content_frames (17n) + CARRY_FRAMES (22)` and trims the 22 carried frames, preserving full nominal segment duration.

3. **Acceleration Stack (`H3长视频最优工作流.json` Turbo Profiles) vs Per-Segment LoRAs**:
   - In `H3长视频最优工作流.json` (and enforced automatically by `run_h3_8shot.py` / `run_project.py`):
     - Node `2` (`UNETLoader`): `Cobijada_H3_Hybrid_Uncensored_pruned_hybrid_int8_convrot_pruned.safetensors` (`weight_dtype: default`, natively supports I2VA / FL2VA / Ref2VA across shots in one project).
     - Default **`pika_flex` profile**: Node `10` `minimax_h3\pika_h3_flex_ref2va_v1_bf16.safetensors` (rank-128, 416 tensors, strength `1.0`) + Node `33` `ManualSigmas` (`1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0`) + `sampler_name="lcm"` + `steps=6` + `cfg=1.0`. Never stacks secondary turbo LoRAs (`step600`) on top of Pika Flex.
     - Legacy fallback **`--turbo-profile step600` (`--step600`)**: `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors` + `dual_clock_euler` + `native_flow` + `steps=8` (no `ManualSigmas`).
     - Unaccelerated **`--turbo-profile none` (`--no-step600`)**: no turbo LoRA + `dual_clock_euler` + `native_flow` + `steps=12`.
   - Up to **4 per-segment LoRAs** are also supported inside each segment's `"loras": [{"name": "...", "strength_model": 0.8}]` (applied to `MODEL` only on that specific segment!).

4. **`LanxiH3Studio.megapixels` (Node 1) & Native Resolution Table (No RTX VSR)**:
   - `LanxiH3Studio.megapixels`: Default **`1.0`** (override via `--megapixels <float>`). `RTXVideoSuperResolution` is no longer used in H3.
   - Exact formula in `ComfyUI-MiniMaxH3-lanxi/gh/nodes.py` (`calculate_canvas`): `area = megapixels * 1024 * 1024`, width/height rounded independently to multiples of `32`:
     - **`16:9` @ `1.0 MP`** → **`1376 × 768`** (long edge `1376`)
     - **`9:16` @ `1.0 MP`** → **`768 × 1376`** (long edge `1376`)
     - **`1:1` @ `1.0 MP`** → **`1024 × 1024`**
     - **`4:3` / `3:4` @ `1.0 MP`** → **`1184 × 896`** / **`896 × 1184`**
     - **`21:9` @ `1.0 MP`** → **`1568 × 672`**
   - **Mandatory Pre-Video Prompt**: Before running Stage 7.1, the agent MUST confirm `megapixels` (default `1.0`); `pika_flex` (`steps=6`, `lcm`, `ManualSigmas`, `drift_anchor=0.35`, `drift_lock=True`) is locked as default unless the user requests `--turbo-profile step600|none`.

5. **Post-Review Video Upscaling (`TE-Speed-SeedVR2 加速插件-提速100%.json` / `run_seedvr2_upscale.py`)**:
   - Graph: `[52: TESpeedSeedVR2Loader]` + `[56: VHS_LoadVideoPath]` + `[58: VHS_VideoInfoLoaded]` → `[60: TESpeedSeedVR2Integrated]` → `[57: VHS_VideoCombine]` (preserves original FPS and audio track).
   - Installed models (`ComfyUI/models/SEEDVR2/`): `seedvr2_ema_3b_fp8_e4m3fn.safetensors` + `ema_vae_fp16.safetensors`.
   - Recommended RTX 5070 Ti 16GB defaults for H3 `1.0 MP` (`1376×768` / `768×1376`):
     - `max_long_edge = 1920` → **`1920 × 1072`** (16:9) / **`1072 × 1920`** (9:16) (~1.4× crisp 1080p restoration; sweet spot for quality & VRAM; optional `2560` for 2K).
     - `steps = 1`, `processing_control_value = 0.0` (cache only effective when `steps > 1`), `mode = "balanced"`, `color_correction_method = "lab"`, `attention_backend = "sage"`.
     - `vae_tiling = "auto"`, `vae_tile_size = 512`, `vae_tile_overlap = 64`, `video_batch_size = 0` (auto up to 21f), `temporal_overlap = 1` (~4f crossfade), `vram_budget_gb = 0.0` (80% VRAM), `spatial_window_batch = 5`, `bitrate = 10` Mbps (`video/nvenc_h264-mp4`, `yuv420p`).

---

## 2. Local Hardware Profile & Presets

### Machine Specs (`<COMFYUI_ROOT>`)
- **GPU**: NVIDIA GeForce RTX 5070 Ti (**16 GB GDDR7**, Blackwell `sm_120`, native FP4/FP8/INT8 Tensor Cores)
- **CPU**: Intel Core Ultra 5 250K Plus (18 logical processors)
- **RAM**: **64 GB** physical memory (+ ~30 GB pagefile)
- **Runtime**: Python 3.14 (`python_embeded`), PyTorch `2.13.0+cu130`, Triton `3.7.1`, `sageattention`, `nvvfx 0.2.0`

### Built-in Presets in `run_h3_8shot.py`

| Preset | UNet (`UNETLoader`) | CLIP (`LanxiH3Studio`) | Video VAE | Steps | Notes |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **`5070ti_balanced`** *(Default)* | `Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors` (**19.53 GB**) | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` (**14.61 GB**) | `minimax_h3_video_vae_fp16.safetensors` (4.85 GB) | `12` | Best quality/RAM balance for 16GB VRAM + 64GB RAM; avoids pagefile thrashing from 31.7GB unpruned UNet. |
| **`5070ti_hybrid`** | `minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors` (**19.53 GB**) | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | `minimax_h3_video_vae_fp16.safetensors` | `8` | Great when mixing keyframes (`first_frame`/`last_frame`) and references (`images`) with `minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_resized_avg_rank_64_bf16.safetensors` LoRA. |
| **`5070ti_fast_vram`** | `minimax_h3_ref2va_pruned_w4a8_mixed.safetensors` (**10.96 GB**) | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | `minimax_h3_video_vae_int8_convrot.safetensors` (2.95 GB) | `8` | Lowest VRAM footprint (~11GB DiT fits in 16GB VRAM with minimal CPU offload) + 8-step Ref2V turbo LoRA. |
| **`workflow_original`** | `Minimax-h3_Singularity_ref2va_v1.3_int8.safetensors` (**31.67 GB**) | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | `minimax_h3_video_vae_fp16.safetensors` | `12` | Exact unpruned model from the saved workflow; ensure ≥35 GB free system RAM before running. |

> **Always keep `release_clip: true` and `free_between_segments: true`** on 16 GB VRAM so the 14.6 GB Qwen3-VL-32B encoder is unloaded before DiT sampling on each segment.

---

## 3. Per-Segment Media Limits & Tag Mapping Cheat Sheet

Each entry in `segments` (`1` to `8` entries) supports:
- `duration`: `2`–`30` (int seconds; `5` or `6` recommended)
- `first_frame` / `last_frame`: filename in `ComfyUI/input/` (or absolute path, which `run_h3_8shot.py` stages into `ComfyUI/input/` automatically)
- `images`: up to `6` image filenames/paths
- `videos`: up to `2` entries (`"clip.mp4"` or `{"name": "clip.mp4", "muted": false}`)
- `audios`: up to `3` entries (`"voice.wav"` or `{"name": "voice.wav", "trimStart": 0.0, "trimEnd": 5.0}`)
- `mods`: up to `8` RefMod entries (`{"name": "mod_name", "strength": 1.0, "count": 1}`)
- `loras`: up to `4` per-segment LoRAs (`{"name": "Motion_Repair.safetensors", "strength_model": 0.6}`)

**Prompt Tag Ordinals (per segment)**:
1. **`<Picture N>`**: `[first_frame]` (if present) + `[last_frame]` (if present) + `images[0..k]`
2. **`<Video N>`**: `mods[0..m]` + `videos[0..v]`
3. **`<Audio N>`**: unmuted `videos` soundtracks + `audios[0..a]`
4. **Dialogue**: `The young woman with a clear alto voice (S1) says: <d>[Chinese] 台词内容原文。</d>` (keep `(S1)`, `(S2)` speaker descriptions consistent across all 8 segments so H3 preserves vocal identity alongside the carried audio latent!).
