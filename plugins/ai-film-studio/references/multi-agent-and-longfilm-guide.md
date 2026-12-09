# Long-Film Splitting & Cross-Agent / Multi-Model Split-Brain Guide (v3.12.0)

## 1. Splitting Long Scripts (e.g., 5 Minutes / 300s)

`LanxiH3LongVideo` has an 8-segment cap per node run, and MiniMax H3 performs best on single segments of **4–15 seconds**. For long films (1–5+ minutes), do **not** force everything into one continuous block—mix two sequence modes inside `project.json`'s `"sequences"` array:

| Mode | Segments | `latent_continue` | When to Use | Duration Math |
| :--- | :---: | :---: | :--- | :--- |
| **`standalone`** | `1` | `false` | Independent scenes, hard cuts,空镜/转场, isolated dialogue/narration shots (`≤ 42` CJK chars recommended; **hard ceiling `≤ 45` chars / `15.08s`**) | `100%` of H3 `17n+5` aligned length (`5s`→`5.17s`, `8s`→`8.00s`, `12s`→`12.25s`, `15s`→`15.08s`) |
| **`continuous`** | `2–8` | `true` | Continuous actions, uninterrupted tracking shots, or unbroken spoken beats `> 45` CJK chars / `> 15s` (e.g., `D+E+F+G = 4 × 5s`) | Seg 1 full length + Segs 2..N minus `22` carried frames (`0.92s` each). E.g. `4×5s` = `17.92s` net; `5+6+5+6` = `20.75s` net; `4×6s` = `23.58s` net |

### Mandatory Speech-Rate & Per-Shot Character Budgeting (Gate ① + Linter `0E-TTS`)
Never eyeball episode duration from rough shot counts! Always count exact CJK characters per shot before Gate ①:
- **Documentary / narrative voiceover**: **`3.3–3.6` CJK chars/s** + `1.25s` lead-in/tail breathing (`ceil(chars / 3.4 + 1.25)`).
- **Brisk dialogue**: **`3.8–4.0` CJK chars/s** + `1.25s` breathing (`ceil(chars / 3.8 + 1.25)`).
- **Single-shot hard ceiling**: Any `standalone` shot exceeding `42` CJK chars is tight; exceeding **`15.08s` estimated needed time (~`> 45–47` CJK chars)** is blocked by `--dry-run` Linter `[0E-TTS]`. Always split 50–70 char paragraphs into 2+ `standalone` shots (`20–38` chars / `7–12s` each) or switch to `continuous`.

### Why This Solves 5-Minute Production Cleanly
1. **No Quality Drift Across Hard Cuts**: Standalone clips reset the latent cache (`reset_tail_cache: true`) so Scene B never bleeds lighting or motion from Scene A.
2. **Identity Still Locked Everywhere**: All standalone and continuous sequences can share the same staged MOSS character anchors (`"images": ["char_hero.png"]`).
3. **Checkpoint & Selective Re-Render**: Each sequence renders to its own MP4 and is logged immediately in `render_manifest.json`. If Sequence 14 fails or needs a tweak in a 30-sequence 5-minute film, re-run only `--only seq_14` and then `--assemble-only` (FFmpeg stitches all sequences in seconds!).

---

## 2. Gate ② handoff: WorkBuddy first, any compatible executor

The director owns Stages 1–4. After the user approves Gate ②, write **`HANDOFF_TO_EXECUTOR.md` next to `project.json`**, provide the one-paste brief and **stop before GPU work**. [Blank handoff](./HANDOFF_TO_EXECUTOR.md). Use project-relative paths, the validated skill version, confirmed image plan and next approval point. Never rely on chat history or a director account. Only an explicit user request keeps execution in the director session.

**WorkBuddy is the recommended local executor for Stages 5–7, starting with Gate ③.** WorkBuddy、豆包（Doubao）、Antigravity、ZCode、Codex、Claude Code、Cursor or another compatible MCP/Skill client may take over when equipped with authorized local file access and a CLI tool. The client invokes the same `.agents/skills/` scripts directly or through its MCP bridge: no vendor SDK, global skill install, extra daemon or client-specific API key is part of the handoff. Actual generation still requires the receiving host's ComfyUI, nodes, models, portable Python and FFmpeg. Speech uses local **OpenBMB/VoxCPM2 48kHz**, not a remote ComfyUI speech workflow.

### Receiver CLI contract (Windows PowerShell)

On another machine, copy the approved project files and referenced inputs with relative paths intact. Open **that machine's** ComfyUI portable root (or set `COMFYUI_ROOT`). Do not reuse a sender's drive letter. Use an adapter `--workspace-dir <parent>` **before** the subcommand if the project is not in a discovered directory.

```powershell
$root = if ($env:COMFYUI_ROOT) { $env:COMFYUI_ROOT } else { (Get-Location).Path }
$py = Join-Path $root 'python_embeded/python.exe'
$adapter = Join-Path $root '.agents/skills/ai-film-studio/scripts/studio_adapter.py'
& $py -X utf8 $adapter preflight
& $py -X utf8 $adapter capabilities
& $py -X utf8 $adapter projects
& $py -X utf8 $adapter manifest --project '<project_id>' --stage gate3_anchors
```

- Queries return one UTF-8 JSON object. Match `plugin_id`, `plugin_version` and `contract_version`; resolve the project via `project_path`. Check the preflight details and the manifest's gate/action state. If paths, models or approved choices are missing, **ask**, do not substitute an engine or enqueue work.
- To execute an approved action, call `run --project <id> --action <id_from_capabilities> --params-file <utf8_json_file>` on the same adapter (`--params-json` for a small object). Parse stdout as JSON Lines; inspect the final `result` and exit code. Nonzero means stop and report. The handoff may instead give the equivalent `run_project.py --project <path>` CLI arguments. Read back `manifest` for review, not a guessed output path.

## 3. Execution and approval boundaries

| Stage | Executor does | Stop for the user |
| :--- | :--- | :--- |
| 5A / Gate ③ | Generate the already approved anchor image plan. | Review images; regenerate or repair only the requested anchors. |
| 5B / Gate ④ | Design 1–3 VoxCPM2 voice takes per role. | Audition and select the master before cloning. |
| 6.5 / Gate ⑤ | Clone speech at 48kHz, calibrate durations, present the WAVs. | Confirm speech and megapixels before video rendering. |
| 7 / Gate ⑥ | Render the approved shots and present clips and QA frames. | Confirm review and delivery choice; **never automatically stop ComfyUI**. |
