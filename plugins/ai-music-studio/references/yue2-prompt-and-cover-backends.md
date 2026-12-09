# YuE2 提示词编写、ABC 乐谱与可替换文生图工作流指南

## 1. YuE2 英文 `style` 提示词黄金结构

YuE2 对高密度、具象化的英文编曲描述响应最好，建议按以下 6 要素组织（约 40–90 词）：

1. **语种与流派**：`Mandarin-language modern Chinese pop` / `Neo-Chinese poetic folk-rock` / `Dark symphonic industrial rock` / `Instrumental cinematic orchestral score, no vocals`
2. **人声画像**（纯音乐跳过）：性别 + 音色质感 + 唱法演进，例如 `warm expressive male vocal, intimate near-mic verses opening into soaring belted chorus`
3. **段落配器演进**：明确写清 Intro / Verse / Pre-Chorus / Chorus / Bridge 乐器变化，如 `opens with sparse guqin harmonics and bamboo xiao flute; verses over fingerpicked acoustic guitar; chorus explodes into sweeping strings, distorted guitars and deep taiko drums`
4. **情绪与空间制作感**：`melancholic yet heroic, wide cinematic studio mix with warm reverb tails`
5. **调式与速度（强烈建议）**：`in G minor resolving to B-flat major, 76 BPM`

---

## 2. 歌词排版与时长预算

- 标准分段标签：`[Intro]`、`[Verse 1]`、`[Pre-Chorus]`、`[Chorus]`、`[Instrumental Break]`、`[Verse 2]`、`[Bridge]`、`[Outro]`
- 段落之间空一行；中文句子内部可用空格做气口停顿（例如 `谁把孤帆系在 杨柳岸头`），YuE2 断句会更自然。
- **防截断时长估算**：
  - 抒情慢歌（65–85 BPM）：约 2.0–2.4 汉字/秒 + 30–40 秒前奏/间奏/尾奏
  - 中速流行（90–115 BPM）：约 2.6–3.2 汉字/秒 + 25 秒器乐段落
  - 摇滚/说唱（120+ BPM）：约 3.5–4.5 汉字/秒
  - `max_duration` 永远至少多留 **25–40 秒余量**（例如预计 3 分 30 秒的歌设为 `260`–`300`），YuE2 唱完会自动自然收尾，不会硬拖到上限。

---

## 3. 编辑与锁定 ABC 乐谱

1. 先单独出谱：`--abc-only`（原创模式调用 `YuE2GenerateABC`，翻唱模式调用 `SheetSage2AudioToABC`）→ 自动写入项目目录 `score.abc`。
2. 人工或 Agent 修改 `score.abc` 中的速度 `Q:1/4=92`、调号 `K:Em` 或和弦进行 `"Am"z16|"Bm"z16|`。
3. 正式渲染时传 `--render --use-abc score.abc`，即可 100% 锁定乐谱走向，只自由变换 `seed` 和 `style` 抽不同编曲与唱腔！

---

## 5. 反同质化实战手册（打破「默认声线」与「套路谱子」）

### 5.1 声线 4 维锚点词库（配合 `cfg_scale = 1.15–1.35`）
不要只写 `male vocal` / `female vocal`，按「声部音区 + 声带质感 + 咬字唱法 + 情绪反差」四维写死：

- **男声区分模板**：
  - 铁血糙汉战歌：`deep hoarse bass-baritone, throaty gravelly chest voice, barked declamatory verses exploding into raw strained rock belting`
  - 清冷古风侠客：`slender clear high tenor, light breathy head-voice transitions, poised restrained phrasing with crisp consonant attack`
  - 沧桑民谣烟嗓：`weathered smoky baritone, intimate near-mic spoken-sung delivery, slight raspy crack on sustained endings`
  - 极端金属撕吼：`aggressive distorted rock-metal vocal, gritty chest shouts alternating with fierce guttural screams`
- **女声区分模板**：
  - 冷冽暗黑御姐：`low smoky contralto, cool detached spoken-sung verses rising into sharp cutting belted chorus`
  - 戏腔古风清越：`crystalline agile soprano with bright Peking-opera falsetto ornamentations and delicate sliding pitch`
  - 慵懒耳边气声：`whispery close-mic breathy alto, hushed fragile phrasing, soft airy vocal tails`
  - 力量摇滚爆发：`powerful raspy rock mezzo-soprano, gritty overdrive chest belt with fearless stadium projection`

### 5.2 本机 LoRA 低剂量音色染色配方（中文防串外语安全区：`ar 0.15–0.28`, `nar 0.20–0.38`）
- **耳边暗黑气声女声**：`yue2-sv-billie` (`ar=0.22, nar=0.30`)
- **温暖厚重沙哑男中音**：`yue2-canzone-italiana` (`ar=0.20, nar=0.30`)
- **粗粝叙事游吟男声**：`yue2-folk-troubadour` (`ar=0.22, nar=0.28`)
- **烟熏丝滑女低音**：`yue2-quiet-storm` (`ar=0.22, nar=0.30`)
- **民族穿透力高亢女声合唱**：`yue2-bulgarian-voices` (`ar=0.18, nar=0.25`)
- **极端金属锋芒**：`yue2-melodic-death-metal` (`ar=0.25, nar=0.0`) 或 `yue2-slider-metal` (`ar=0.45, nar=0.0`)
- **注意**：`yue2-slider-male` / `yue2-slider-female` 建议**默认不挂**或不超过 `0.35`，避免把音色拉回“平均大众脸”。

### 5.3 三档创造力预设与真多谱抽卡
- **推荐真抽卡命令**（2 个独立 `lm_seed` 写出 2 套完全不同的旋律与唱法，告别 `batch_size=2` 同胎双胞胎）：
  ```powershell
  & $PY -X utf8 $RUN --project $PROJECT --render --preset creative --num-seeds 2 --batch-size 1
  ```
- **想彻底甩开 ABC 乐谱框架、追求更野生的摇滚/暗黑/说唱即兴律动**：
  ```powershell
  & $PY -X utf8 $RUN --project $PROJECT --render --preset wild_off --num-seeds 2 --batch-size 1
  ```
- **在 `project.json` 里为不同 seed 分配差异化声线方向**（`vocal_variants`）：
  ```json
  "num_seeds": 2,
  "batch_size": 1,
  "preset": "creative",
  "vocal_variants": [
    "Focus on deep hoarse bass-baritone with heavy rhythmic battle-chant phrasing",
    "Focus on soaring sharp high rock tenor with dramatic operatic breaks"
  ]
  ```

### 5.4 反套路 ABC 拍号与和声骨架模板（Stage 3 可直接写入 `score.abc`）
- **杀伐战歌 `6/8` 铁蹄拍 + 弗里吉亚杀气（`Dm → Eb → C → Dm`，终极副歌升全音至 `Em`）**：
  ```abc
  X:1
  T:War March Phrygian
  M:6/8
  L:1/8
  Q:3/8=78
  V: Vocal clef=treble name="Vocal Melody" snm="Vocal"
  V: Ins clef=treble name="Ins Melody" snm="Inst."
  K:Dm
  % intro
  V: Vocal
  "Dm"z6|"Eb"z6|"Dm"z6|"Eb"z6|
  V: Ins
  Z4|
  % verse
  V: Vocal
  "Dm"z6|"Eb"z6|"C"z6|"Dm"z6|
  "Dm"z6|"Gm"z6|"Eb"z6|"A7"z6|
  V: Ins
  Z8|
  % chorus
  V: Vocal
  "Dm"z6|"Bb"z6|"Eb"z6|"A7"z6|
  "Gm"z6|"Dm"z6|"Eb"z6|"Dm"z6|
  V: Ins
  Z8|
  ```
- **悬疑暗黑 `5/4` 不规则拍骨架**：把 `M:6/8` 改为 `M:5/4`、`L:1/8`、`z10|`，每小节 5 拍直接击碎 4/4 口水歌循环！

---

## 6. 专辑封面文生图配置（锁定 `krea2` 默认二采 `two_pass`）

`ai-music-studio` 的专辑封面生成已锁定专用工作流 **`krea2`（`▶▷Krea2-Lora双采极清USD放大.json`，仅启用默认二采 `two_pass`，关闭 `usd_upscale` 放大，不启用 `moss` / `qwen21` / `custom_workflow`）**，输出 `1:1` 无字纯画封面（默认 `1080p` = `1440×1440`）。

### 按曲风自动选配 Krea2 主模型（`style`）与 LoRA（`lora_preset`）

| 歌曲题材 / 曲风 | 推荐 `style` | 推荐 `lora_preset` |
| :--- | :--- | :--- |
| **古风 / 战歌 / 国潮摇滚** | `landscape_art` 或 `cinematic_director` | `guofeng_classic,epic_cinematic_light` |
| **城市民谣 / 独立摇滚 / 怀旧流行** | `raw_film_skin` 或 `natural_camera` | `mj_color_filter` |
| **史诗交响 / 影视纯音乐 OST** | `cinematic_director` 或 `landscape_art` | `epic_cinematic_light` |
| **奇幻 / 电子 / 梦核 / 赛博** | `beauty_aesthetic` | `fantasy_realism` |
| **ACG / 动漫主题曲 / 二次元** | `anime_genesis` 或 `semi_anime` | `anime_illustration` |
| **人像单曲封面（写实歌手氛围）** | `asian_portrait` 或 `raw_film_skin` | `asian_hina_portrait` 或 `ins_portrait` |

### `project.json` 封面字段标准模板

```json
"cover_art": {
  "enabled": true,
  "backend": "krea2",
  "krea2_mode": "two_pass",
  "style": "landscape_art",
  "lora_preset": "guofeng_classic,epic_cinematic_light",
  "resolution": "1080p",
  "aspect": "1:1",
  "save_as": "album_cover.png",
  "prompt": "Square atmospheric moody oil painting of a lone wooden boat under an autumn crescent moon, completely clean unobstructed artwork with no text, no watermark."
}
```

### 命令行快捷重抽封面
```powershell
& $PY -X utf8 $RUN --project $PROJECT --cover-art
# 临时切换主模型 / LoRA / 种子重抽（始终锁定 krea2 two_pass）：
& $PY -X utf8 $RUN --project $PROJECT --cover-art --cover-style raw_film_skin --cover-lora-preset mj_color_filter --cover-seed 20261130
```
