"""Wave 1 CPU regression tests. All audio, caches and cast exports stay in a disposable workspace."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import music_config as mc
import run_music_project as cli
import voice_swap as vs
import studio_adapter as adapter
import numpy as np
import soundfile as sf


def setUpModule():
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    cache = stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT))
    stack.enter_context(patch.dict(os.environ, NUMBA_CACHE_DIR=cache, TEMP=cache, TMP=cache))


class Wave1(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=ROOT)))
        stack.enter_context(patch.object(mc, "MUSIC_OUTPUT_DIR", self.tmp / "output"))
        stack.enter_context(patch.object(vs, "STUDIO_CAST_LIBRARY_DIR", self.tmp / "cast"))
        self.project = self.tmp / "project.json"
        self.spec = dict(project_id="isolated", mode="text_to_music", style="original folk")
        self.save()

    def save(self):
        self.project.write_text(json.dumps(self.spec), encoding="utf-8")

    def run_cli(self, *args):
        with patch.object(sys, "argv", ["run_music_project", "--project", str(self.project), *args]), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(), 0)
        self.spec = json.loads(self.project.read_text(encoding="utf-8"))
        return self.spec.get("singer_casting", {})

    def test_local_loader_contract(self):
        model = SimpleNamespace(tts_model=SimpleNamespace(sample_rate=48000))
        constructor = Mock(return_value=model)
        module = SimpleNamespace(VoxCPM=constructor)
        with patch.dict(os.environ), patch.dict(sys.modules, voxcpm=module), patch.object(vs, "VOXCPM2_CACHE_DIR", self.tmp), \
             patch.object(vs, "validate_voxcpm2_models", return_value=self.tmp), patch.object(vs, "check_comfy_online", return_value=True), \
             patch.object(vs, "free_comfy_vram") as free:
            self.assertEqual(vs._load_voxcpm2_model("localhost", 1234), (model, 48000))
            free.assert_called_once_with("localhost", 1234)
            constructor.assert_called_once_with(voxcpm_model_path=str(self.tmp), zipenhancer_model_path=None,
                                                enable_denoiser=False, optimize=False, device="cuda")
            for var in ("HF_HOME", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "MODELSCOPE_CACHE"):
                self.assertTrue(Path(os.environ[var]).is_relative_to(self.tmp))

    def test_prompt_and_octave_boundaries(self):
        with patch.object(vs, "_load_voxcpm2_model", side_effect=AssertionError("unexpected model load")):
            for word in ("不要", "禁止", "不是", "非少年腔", "无播音腔", "避免", "切忌", "轻叹", "叹气", "喘息", "抽气", "哽咽"):
                with self.subTest(word=word), self.assertRaises(ValueError):
                    vs.design_singer_auditions_voxcpm2(instruct=word, voice_name="test", project_id="test", out_dir=self.tmp)
        for semitones, expected in ((-6.5, -12), (-6.499, 0), (0, 0), (6.499, 0), (6.5, 12), (18, 12)):
            self.assertEqual(vs.recommend_vc_shift(195, 195 * 2**(semitones / 12)), expected)
        for invalid in (None, 0, -1, float("nan"), float("inf")):
            self.assertEqual(vs.recommend_vc_shift(100, invalid), 0)
        self.assertEqual([vs._register(f)[0] for f in (144.9, 145, 185, 235, 235.1)],
                         ["低沉男中低音", "温暖男中高音", "醇厚女中音", "醇厚女中音", "清亮女高音"])

    def test_audition_select_bind_archive_skip(self):
        # Synthetic voiced audio, not a model inference. Exercise the real WAV codec, trim, pYIN and centroid.
        sr = 48000
        model = Mock()
        tone = (.25 * np.sin(2 * np.pi * 205 * np.arange(sr) / sr)).astype(np.float32)
        model.generate.return_value = np.pad(tone, (sr, sr))
        with patch.object(vs, "_load_voxcpm2_model", return_value=(model, sr)) as load, \
             patch.object(vs, "_unload_voxcpm2_model") as unload, patch.object(vs, "_seed_voxcpm2") as seed:
            cast = self.run_cli("--singer-audition", "--singer-instruct", "共鸣厚实", "--voice-name", "青岚", "--voice-seed", "0")
            load.assert_called_once(); unload.assert_called_once_with(model)
            self.assertEqual([c.args[0] for c in seed.call_args_list], [0, 1, 2])
            self.assertEqual(model.generate.call_count, 3)
        self.assertEqual([t["take"] for t in cast["takes"]], list("ABC"))
        for t in cast["takes"]:
            wav = Path(t["wav_path"])
            self.assertEqual((wav.parent.name, wav.name, sf.info(wav).samplerate), ("auditions", f"青岚_take{t['take']}.wav", sr))
            self.assertTrue(1.35 < t["duration_sec"] < 1.45)
            self.assertAlmostEqual(t["f0_median_hz"], 205, delta=3)
            self.assertTrue(t["centroid_hz"] > 0 and t["score"] > 0)
        locked = self.run_cli("--select-singer-take", "B")["locked_voice"]
        self.assertEqual(Path(locked["wav_path"]).name, "青岚_LOCKED.wav")
        self.assertEqual(Path(locked["archive_wav"]).read_bytes(), Path(cast["takes"][1]["wav_path"]).read_bytes())
        self.assertEqual(json.loads(Path(locked["archive_json"]).read_text("utf-8"))["register_hint"], "醇厚女中音")
        src = self.tmp / "shelf.flac"; sf.write(src, tone, sr)
        bound = self.run_cli("--bind-singer", str(src))["locked_voice"]
        info = sf.info(bound["wav_path"])
        # FFmpeg writes WAVE_FORMAT_EXTENSIBLE for 24-bit PCM; this is a real WAV container.
        self.assertIn(info.format, ("WAV", "WAVEX"))
        self.assertEqual((info.subtype, info.samplerate), ("PCM_24", 48000))
        self.assertTrue(bound["english_vocal_hint"])
        rec = self.run_cli("--archive-singer", "shared")["locked_voice"]
        self.assertEqual(Path(rec["archive_json"]).with_suffix(".wav"), Path(rec["archive_wav"]))
        skipped = self.run_cli("--skip-singer")
        self.assertTrue(skipped["skipped"] and not skipped["locked_voice"])

    def test_render_offline_reports_manual_recovery(self):
        argv = ["run_music_project", "--project", str(self.project), "--render", "--host", "localhost", "--port", "8188"]
        with patch.object(sys, "argv", argv), patch.object(cli, "lint_project", return_value=([], [], {})), \
             patch.object(cli, "check_comfy_online", return_value=False), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(), 1)
        self.assertIn("[ERROR] ComfyUI is not running at http://localhost:8188.", err.getvalue())
        self.assertIn("Start it manually with start_comfyui.cmd before running GPU stages.", err.getvalue())
        self.assertIn("本机 ComfyUI 尚未启动", err.getvalue())

    def test_hint_on_submitted_cfg_only(self):
        self.spec.update(singer_casting={"locked_voice": {"english_vocal_hint": "warm baritone-tenor vocal"}},
                         vocal_variants=[{"style": "alternate folk"}]); self.save()
        def lint(*a, **kw):
            return [], [], dict(mode=self.spec["mode"], ckpt_name="offline", audio_encoder_name=None, reference_audio_path=None)
        with patch.object(cli, "execute_yue2_render", return_value=dict(takes=[], elapsed_sec=0)) as submit, \
             patch.object(cli, "lint_project", side_effect=lint), patch.object(cli, "check_comfy_online", return_value=True):
            self.run_cli("--render", "--no-free")
            self.assertEqual(submit.call_args.args[0]["style"], "alternate folk, warm baritone-tenor vocal")
            self.assertEqual(self.spec["style"], "original folk")
            self.spec["mode"] = "instrumental"; self.save(); self.run_cli("--render", "--no-free")
            self.assertNotIn("vocal", submit.call_args.args[0]["style"])

    def test_swap_cli_uses_locked_or_explicit_path(self):
        song, locked, alternate = (self.tmp / (name + ".wav") for name in ("song", "locked", "other"))
        for path in (song, locked, alternate):
            path.touch()
        self.spec.update(selected_take=str(song), singer_casting={"locked_voice": {"wav_path": str(locked)}})
        self.save()
        output = dict(elapsed_sec=0, orig_vocal_f0_hz=100, ref_voice_f0_hz=100, swapped_vocal_f0_hz=100,
                      master_flac="simulated", master_mp3="simulated",
                      qa=dict(duration_sec=1, integrated_lufs=-14, true_peak_dbtp=-1, status="OK"))
        with patch.object(vs, "run_voice_swap_pipeline", return_value=output) as swap, patch.object(cli, "lint_project", return_value=([], [], {})):
            for args in ([], ["locked"], ["auto"], [str(alternate), "--vc-shift", "-12"]):
                self.run_cli("--swap-voice", *args)
                kwargs = swap.call_args.kwargs
                self.assertEqual(kwargs["source_audio"], song)
                self.assertEqual(kwargs["target_voice"], str(alternate if len(args) > 1 else locked))
                self.assertEqual(kwargs["semi_tone_shift"], -12 if len(args) > 1 else "auto")

    def test_swap_auto_uses_dry_vocal_stem(self):
        source, vocal, inst, ref = (self.tmp / (name + ".wav") for name in ("song", "dry", "band", "singer"))
        source.touch(); ref.touch()
        def probe(p): return {"f0_median_hz": {vocal: dry_hz, ref: ref_hz, self.tmp / "master_vocals_vc.wav": None}[p]}
        with patch.object(vs, "check_comfy_online", return_value=False), patch.object(vs, "probe_voice_profile", side_effect=probe), \
             patch.object(vs, "separate_vocals_bs_roformer", return_value=(vocal, inst)), \
             patch.object(vs, "convert_singing_seed_vc") as convert, patch.object(vs, "remix_and_master_voice_swap", return_value={}):
            for dry_hz, ref_hz, request, expected in (
                (100, 205, "auto", 12), (240, 100, "auto", -12), (180, 95, "auto", 0),
                (280, 600, "auto", 0), (100, 205, 0, 0), (180, 95, -12, -12),
            ):
                result = vs.run_voice_swap_pipeline(source, ref, self.tmp, "master", semi_tone_shift=request)
                self.assertEqual(convert.call_args.kwargs["semi_tone_shift"], expected)
                self.assertEqual(result["semi_tone_shift"], expected)


    def run_action(self, action, params, expected=0):
        args = SimpleNamespace(project=str(self.project), workspace_dir=str(self.tmp), action=action,
                               params_json=json.dumps(params))
        with redirect_stdout(io.StringIO()) as out:
            code = adapter.cmd_run(args)
        result = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual(code, expected, result)
        self.assertEqual((result["ok"], result["exit_code"]), (expected == 0, expected))
        return result

    def manifest(self, stage=""):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(adapter.cmd_manifest(SimpleNamespace(project=str(self.project), stage=stage,
                                                                 workspace_dir=str(self.tmp))), 0)
        return json.loads(out.getvalue())

    def test_gate2_primary_actions_keep_upload_binding(self):
        manifest = json.loads((ROOT / "studio.plugin.json").read_bytes())
        gate = next(stage for stage in manifest["stages"] if stage["id"] == "gate2_singer_audition")
        self.assertEqual(gate["primary_actions"], ["audition_singer", "render_music_and_cover", "skip_singer"])
        ref = next(control for control in gate["controls"] if control["name"] == "singer_ref_path")
        self.assertEqual(ref["upload_action"], "bind_singer_voice")

    def test_duet_detection_and_style_protection(self):
        for key in ("style", "lyrics"):
            for text in ("DuEt", "dual vocals", "MALE + FEMALE", "男女", "合唱", "对唱"):
                with self.subTest(key=key, text=text):
                    self.assertEqual(cli.detect_vocal_mode({key: text}), "duet")
        self.assertEqual(cli.detect_vocal_mode({"lyrics": "duet", "vocal_mode": "solo"}), "solo")
        self.assertEqual(cli.detect_vocal_mode({"mode": "instrumental", "vocal_mode": "duet"}), "instrumental")
        self.assertEqual(cli.detect_vocal_mode({"style": "female singer"}), "solo")
        self.assertEqual(cli.detect_vocal_mode({}), "solo")
        lead = {"locked_voice": {"english_vocal_hint": "warm baritone-tenor vocal"}}
        co = {"locked_voice": {"english_vocal_hint": "bright soprano vocal"}}
        for cast in ({}, lead, {"co_singer": co}, {**lead, "co_singer": co}, {"skipped": True}):
            cfg = {"style": "quartet backing, intimate male + female duet"}
            spec = {**cfg, "singer_casting": cast}
            cli._align_singer_register(cfg, spec)
            self.assertEqual(cfg["style"], spec["style"])
        for cast in ({}, lead, {"co_singer": co}):
            cfg = {"style": "acoustic folk"}
            cli._align_singer_register(cfg, {"vocal_mode": "duet", "singer_casting": cast})
            self.assertEqual(cfg["style"], "acoustic folk")

    def test_create_approve_mode_and_optional_auto_detection(self):
        self.assertTrue(self.run_action("create_project", dict(project_id="test-duo", title="Test", vocal_mode="duet"))["ok"])
        self.assertEqual(json.loads((self.tmp / "test-duo" / "project.json").read_bytes())["vocal_mode"], "duet")
        self.spec["lyrics"] = "男女对唱"
        self.save()
        before = self.project.read_bytes()
        self.assertEqual(self.manifest()["surfaces"]["parameter_form"]["defaults"]["vocal_mode"], "duet")
        self.assertEqual(self.project.read_bytes(), before)
        self.run_action("approve_gate", {"vocal_mode": "solo"})
        self.assertEqual(json.loads(self.project.read_bytes())["vocal_mode"], "solo")
        cards = self.manifest()["surfaces"]["audio_deck"]["auditions"]
        self.assertEqual([c["slot"] for c in cards], ["lead"])

    def test_duet_uploads_cards_gate_states_and_clears(self):
        assets = self.tmp / "uploads"
        assets.mkdir()
        paths = {}
        for i, key in enumerate(("reference_audio", "singer_ref_path", "co_singer_ref_path", "voice_ref_path", "co_voice_ref_path")):
            paths[key] = assets / (key + ".wav")
            sf.write(paths[key], np.full(2048, 0.05 * (i + 1)), 44100)
        rel = lambda key: paths[key].relative_to(self.tmp).as_posix()
        self.spec.update(mode="cover", style="folk duet", reference_audio=rel("reference_audio"),
                         singer_casting={"singer_instruct": "主唱声学词", "voice_text": "主唱试音词", "co_singer":
                                       {"singer_instruct": "搭档声学词", "voice_text": "搭档试音词"}})
        self.save()
        self.run_action("approve_gate", {"vocal_mode": "duet"})
        g2, g3 = "gate2_singer_audition", "gate3_audition_master"
        profile = dict(f0_median_hz=160, register_hint="mid", english_vocal_hint="warm tenor")

        def casting_subprocess(argv, *_):
            self.run_cli(*argv[argv.index("--project") + 2:])
            return 0

        def gate(expected):
            enabled = self.manifest(g2)["action_states"]["render_music_and_cover"]["enabled"]
            self.assertEqual(enabled, expected)
            with patch.object(adapter, "_stream_subprocess", return_value=0) as render:
                self.run_action("render_music_and_cover", {"stage": g2}, 0 if expected else 2)
                self.assertEqual(render.called, expected)

        actions = (("bind_singer_voice", "singer_ref_path"), ("bind_co_singer_voice", "co_singer_ref_path"),
                   ("bind_voice_ref", "voice_ref_path"), ("bind_co_voice_ref", "co_voice_ref_path"))
        gate(False)
        with patch.object(vs, "probe_voice_profile", return_value=profile), \
             patch.object(adapter, "_stream_subprocess", side_effect=casting_subprocess):
            # Deliberately give the wrong UI selector: each upload belongs to its own field.
            self.run_action("bind_co_singer_voice", {"co_singer_ref_path": rel("co_singer_ref_path"),
                                                    "singer_slot": "lead", "singer_name": "Shared"})
            gate(True)  # co-only is sufficient, not merely a green UI button
            self.run_action("bind_singer_voice", {"singer_ref_path": rel("singer_ref_path"),
                                                 "singer_slot": "co_singer", "singer_name": "Shared"})
        gate(True)
        data = json.loads(self.project.read_bytes())
        cast = data["singer_casting"]
        a, b = (Path(c["locked_voice"]["wav_path"]) for c in (cast, cast["co_singer"]))
        self.assertNotEqual(a, b)
        self.assertEqual(a.read_bytes(), paths["singer_ref_path"].read_bytes())
        self.assertEqual(b.read_bytes(), paths["co_singer_ref_path"].read_bytes())
        for c, takepath in ((cast, a), (cast["co_singer"], b)):
            c["takes"] = [{"take": "A", "label": "A", "wav_path": str(takepath)}]
        data["rendered_takes"] = [{"file": rel("reference_audio"), "seed_index": 1}]
        self.spec = data
        self.save()
        for act, key in actions[2:]:
            result = self.run_action(act, {key: rel(key)})
            self.assertTrue(result["refresh_manifest"])
            self.assertEqual(json.loads(self.project.read_bytes())[key], rel(key))

        for stage in (g2, g3):
            m = self.manifest(stage)
            form = m["surfaces"]["parameter_form"]
            self.assertEqual(form["defaults"]["vocal_mode"], "duet")
            self.assertEqual((form["defaults"]["singer_voice_instruct"], form["defaults"]["singer_sample_text"]),
                             ("主唱声学词", "主唱试音词"))
            self.assertEqual(form["file_previews"], {k: {"name": v.name, "path": str(v)} for k, v in paths.items()})
            cards = m["surfaces"]["audio_deck"]["auditions"]
            if stage == g2:
                self.assertEqual([c["slot"] for c in cards], ["lead", "co_singer"])
                for c, locked in zip(cards, (a, b)):
                    self.assertEqual(c["active_wav"], str(locked))
                    for action in [*c["actions"], *c["takes"][0]["actions"]]:
                        self.assertEqual(action["params"]["singer_slot"], c["slot"])
                self.assertEqual(cards[1]["actions"][0]["params"]["singer_sample_text"], "搭档试音词")
            else:
                self.assertEqual([c["role"] for c in cards], ["song_takes"])
        with patch.object(adapter, "_stream_subprocess", return_value=0) as dispatch:
            self.run_action("swap_voice", {})
            argv = dispatch.call_args.args[0]
            self.assertEqual(argv[argv.index("--swap-target")+1], "duet_both")
            for flag, key in (("--swap-voice", "voice_ref_path"), ("--co-swap-voice", "co_voice_ref_path")):
                self.assertEqual(Path(argv[argv.index(flag)+1]), paths[key])
        # Clearing an override (even with active locks) clears just its control / preview.
        for act, key in actions[2:]:
            self.assertTrue(self.run_action(act, {key: ""})["refresh_manifest"])
            self.assertNotIn(key, self.manifest(g3)["surfaces"]["parameter_form"]["file_previews"])
        for act, key in reversed(actions[:2]):
            self.assertTrue(self.run_action(act, {key: ""})["refresh_manifest"])
            self.assertNotIn(key, self.manifest(g2)["surfaces"]["parameter_form"]["file_previews"])
            gate(key == "co_singer_ref_path")  # first lead-only, then no locks
        for act, key in actions:
            self.assertTrue(self.run_action(act, {key: ""})["refresh_manifest"])  # idempotent
        self.assertTrue(all(p.is_file() for p in paths.values()))
        with patch.object(adapter, "_stream_subprocess", side_effect=casting_subprocess):
            self.run_action("skip_singer", {"singer_slot": "co_singer"})
        gate(True)  # skip works without either lock

    def test_duet_cli_references_and_slot_aliases(self):
        uploads = self.tmp / "uploads"
        uploads.mkdir()
        for name in ("song", "lead", "co", "new_lead", "new_co"):
            (uploads / (name + ".wav")).touch()
        self.spec.update(vocal_mode="duet", selected_take="uploads/song.wav",
                         voice_ref_path="uploads/new_lead.wav", co_voice_ref_path="uploads/new_co.wav",
                         singer_casting={"locked_voice": {"wav_path": "uploads/lead.wav"},
                                         "co_singer": {"locked_voice": {"wav_path": "uploads/co.wav"},
                                                       "singer_instruct": "搭档声学词", "voice_text": "搭档试音词"}})
        self.save()
        result = dict(elapsed_sec=0, orig_vocal_f0_hz=100, ref_voice_f0_hz=120, swapped_vocal_f0_hz=122,
                      master_flac="mock", master_mp3="mock", qa=dict(duration_sec=1, integrated_lufs=-14,
                                                                   true_peak_dbtp=-1, status="OK"))
        with patch.object(vs, "run_voice_swap_pipeline", return_value=result) as swap, \
             patch.object(cli, "lint_project", return_value=([], [], {})):
            for request, names in (("locked", ("lead", "co")), ("auto", ("new_lead", "new_co"))):
                self.run_cli("--swap-voice", request, "--co-swap-voice", request, "--swap-target", "duet_both")
                kw = swap.call_args.kwargs
                self.assertEqual(kw["source_audio"], uploads / "song.wav")
                self.assertEqual(kw["swap_target"], "duet_both")
                self.assertEqual((kw["target_voice"], kw["co_target_voice"]),
                                 tuple(str(uploads / (n + ".wav")) for n in names))
        with patch.object(vs, "design_singer_auditions_voxcpm2", return_value={"takes": []}) as design:
            cast = self.run_cli("--singer-slot", "co_singer", "--singer-audition")
            self.assertEqual((design.call_args.kwargs["instruct"], design.call_args.kwargs["sample_text"]),
                             ("搭档声学词", "搭档试音词"))
            self.assertEqual(cast["locked_voice"]["wav_path"], "uploads/lead.wav")
            self.assertEqual(cast["co_singer"]["takes"], [])


    def test_gate3_sheet_panel_and_headings(self):
        scores_dir = mc.MUSIC_OUTPUT_DIR / "isolated" / "01_scores"
        scores_dir.mkdir(parents=True)
        manual, planned = self.tmp / "score.abc", self.tmp / "planned.abc"
        generated, last = scores_dir / "seed.abc", scores_dir / "last_generated.abc"
        for path in (manual, planned, generated, last):
            path.write_text(f"X:1\\nT:{path.stem}", encoding="utf-8")
        self.spec.update(title="合唱", lyrics="第一句", abc="A" * 66000, abc_file=planned.name,
                         rendered_takes=[{"abc_path": str(manual)}, {"abc_path": str(generated), "seed_index": 7},
                                         {"abc_path": str(generated)}, {"abc_path": "absent.abc"}])
        self.save()

        def deck(stage="gate3_audition_master"):
            return self.manifest(stage)["surfaces"]["audio_deck"]

        d = deck()
        self.assertEqual(d["auditions_heading"], "① 生成曲目多 Seed 试听轨（点击「选定此轨」作为母带 / 换声源轨）")
        self.assertEqual(d["tracks_heading"], "② 已封装母带 / L4 换声成品（FLAC / MP3）")
        self.assertEqual((d["auditions_count_label"], d["tracks_count_label"]), ("成曲", "母带"))
        panel = d["sheet_panel"]
        self.assertEqual((panel["title"], panel["lyrics"], panel["style"]), ("合唱", "第一句", "original folk"))
        self.assertEqual([(e["id"], e["path"]) for e in panel["scores"]],
                         [("custom_abc", str(manual)), ("take_2_abc", str(generated))])
        self.assertEqual(panel["scores"][1]["label"], "Seed 7 曲谱 (seed.abc)")
        self.assertEqual(panel["scores"][1]["content"], generated.read_text(encoding="utf-8"))
        for stage in ("gate1_brief_params", "gate2_singer_audition"):
            self.assertEqual(set(deck(stage)), {"auditions", "tracks"})

        del self.spec["rendered_takes"]
        self.save()
        manual.unlink()
        self.assertEqual(deck()["sheet_panel"]["scores"][0]["path"], str(planned))
        planned.unlink()
        inline, = deck()["sheet_panel"]["scores"]
        self.assertEqual((inline["id"], inline["path"], inline["content"]), ("custom_abc", None, "A" * 65536))
        del self.spec["abc"]
        self.save()
        fallback, = deck()["sheet_panel"]["scores"]
        self.assertEqual((fallback["id"], fallback["path"]), ("last_generated_abc", str(last)))
        last.unlink()
        self.assertEqual(deck()["sheet_panel"]["scores"], [])

    def delete_card_asset(self, item):
        button, = (a for a in item["actions"] if a["id"] == "delete_asset")
        self.assertEqual(button["variant"], "danger")
        self.assertTrue(button["confirm"])
        reply = self.run_action("delete_asset", button["params"])
        self.assertTrue(reply["refresh_manifest"] and reply["refresh_projects"])
        return json.loads(self.project.read_text(encoding="utf-8"))

    def test_delete_cover_song_and_masters(self):
        out = mc.MUSIC_OUTPUT_DIR / "isolated"
        out.mkdir(parents=True)
        cover, song, other, abc, flac, mp3 = (out / n for n in ("cover.png", "one.wav", "two.wav", "both.abc", "A.flac", "A.mp3"))
        sw = {k: str(out / n) for k, n in (("master_flac", "B.flac"), ("master_mp3", "B.mp3"),
                                           ("raw_remix_wav", "raw.wav"), ("vocals_vc_wav", "vc.wav"))}
        for p in (cover, song, other, abc, flac, mp3, *map(Path, sw.values())):
            p.touch()
        self.spec.update(cover_art={"prompt": "保留"}, cover_art_output=cover.name, selected_take=str(song),
                         rendered_takes=[{"filename": p.name, "file": str(p), "abc_path": str(abc)} for p in (song, other)],
                         master_output={"master_flac": str(flac), "master_mp3": str(mp3)}, voice_swaps=[sw])
        self.save()
        manifest = self.manifest("gate3_audition_master")
        self.assertTrue(manifest["action_states"]["delete_asset"]["enabled"])
        surfaces = manifest["surfaces"]
        state = self.delete_card_asset(surfaces["image_gallery"]["items"][0])
        self.assertNotIn("cover_art_output", state)
        self.assertFalse(cover.exists())
        card, = self.manifest("gate3_audition_master")["surfaces"]["image_gallery"]["items"]
        self.assertEqual((card["id"], card["status"], card["path"], card["prompt"]), ("album_cover", "pending", None, "保留"))
        self.assertEqual([a["id"] for a in card["actions"]], ["render_cover"])

        deck = surfaces["audio_deck"]
        state = self.delete_card_asset(deck["auditions"][0]["takes"][0])
        self.assertNotIn("selected_take", state)
        self.assertEqual([r["file"] for r in state["rendered_takes"]], [str(other)])
        self.assertFalse(song.exists())
        self.assertTrue(other.is_file() and abc.is_file())
        self.run_action("delete_asset", {"asset_type": "song_take", "index": 1, "filename": song.name}, 2)
        self.assertTrue(other.is_file())
        master, swap = deck["tracks"]
        state = self.delete_card_asset(swap)
        self.assertEqual(state["voice_swaps"], [])
        self.assertFalse(any(Path(path).exists() for path in sw.values()))
        self.assertTrue(flac.is_file() and mp3.is_file())
        state = self.delete_card_asset(master)
        self.assertNotIn("master_output", state)
        self.assertFalse(flac.exists() or mp3.exists())
        self.assertEqual(self.manifest("gate3_audition_master")["surfaces"]["audio_deck"]["tracks"], [])

    def test_delete_singer_take_unlocks_only_its_slot(self):
        out = mc.MUSIC_OUTPUT_DIR / "isolated"
        out.mkdir(parents=True)
        lead, a, b, lock, archive = (out / n for n in ("lead.wav", "A.wav", "B.wav", "locked.wav", "archive.wav"))
        for p in (lead, a, b, lock, archive):
            p.touch()
        self.spec.update(vocal_mode="duet", singer_casting={
            "takes": [{"take": "A", "wav_path": str(lead)}], "selected_take": "A", "locked_voice": {"wav_path": str(lead)},
            "co_singer": {"takes": [{"take": c, "wav_path": str(p)} for c, p in (("A", a), ("B", b))],
                          "selected_take": "A", "locked_voice": {"wav_path": str(lock), "archive_wav": str(archive)}}})
        self.save()
        cards = self.manifest("gate2_singer_audition")["surfaces"]["audio_deck"]["auditions"]
        one, two = next(card for card in cards if card["slot"] == "co_singer")["takes"]
        state = self.delete_card_asset(two)["singer_casting"]
        self.assertEqual(state["co_singer"]["selected_take"], "A")
        self.assertTrue(a.is_file() and lock.is_file() and not b.exists())
        state = self.delete_card_asset(one)["singer_casting"]
        self.assertEqual(state["co_singer"]["takes"], [])
        self.assertNotIn("selected_take", state["co_singer"])
        self.assertNotIn("locked_voice", state["co_singer"])
        self.assertFalse(a.exists() or lock.exists())
        self.assertTrue(lead.is_file() and archive.is_file())
        self.assertEqual(state["selected_take"], "A")

    def test_delete_asset_rejects_paths_outside_owned_roots(self):
        self.project = self.tmp / "project" / "project.json"
        self.project.parent.mkdir()
        victim = self.tmp / "external.png"
        victim.write_bytes(b"unchanged")
        for raw in (str(victim), "../external.png"):
            with self.subTest(path=raw):
                self.spec.update(cover_art_output=raw)
                self.save()
                self.run_action("delete_asset", {"asset_type": "cover_art"})
                self.assertNotIn("cover_art_output", json.loads(self.project.read_bytes()))
                self.assertEqual(victim.read_bytes(), b"unchanged")
        self.spec.update(project_id="..", cover_art_output=str(victim))
        self.save()
        before = self.project.read_bytes()
        self.run_action("delete_asset", {"asset_type": "cover_art"}, 2)
        self.assertEqual(self.project.read_bytes(), before)
        self.assertEqual(victim.read_bytes(), b"unchanged")

    def test_estimate_song_split_hz(self):
        for low, high, expected in ((180, 220, 199.0), (80, 140, 185.0), (350, 500, 300.0)):
            pitch = np.r_[np.full(51, high), np.nan, 0, 64, 851, np.inf, np.full(50, low)]
            self.assertEqual(vs._estimate_song_split_hz(pitch), expected)
        for pitch in (np.full(30, np.nan), np.full(45, 220.0), np.r_[np.full(18, 180), 300]):
            self.assertEqual(vs._estimate_song_split_hz(pitch, 212.5), 212.5)

    def test_stabilize_singing_f0(self):
        raw = np.r_[0., np.full(20, 200.), 0., np.nan, 1., np.full(10, 320.), 0.]
        raw[6] = 700
        raw[10:12] = 0
        before = raw.copy()
        out = vs._stabilize_singing_f0(raw)
        self.assertEqual(out.dtype, np.float32)
        np.testing.assert_array_equal(raw, before)
        np.testing.assert_allclose(out[1:21], 200, rtol=1e-5)
        np.testing.assert_array_equal(out[21:24], raw[21:24])  # A 30 ms rest is not bridged.
        np.testing.assert_allclose(out[24:-1], 320, rtol=1e-5)
        self.assertEqual((out[0], out[-1]), (0, 0))
        for source, expected in (([100, 0, 400], [100, 200, 400]),
                                 ([100, 0, 0, 800], [100, 200, 400, 800])):
            np.testing.assert_allclose(vs._stabilize_singing_f0(np.array(source)), expected, rtol=1e-5)

    def test_prepare_reference_audio(self):
        sr = 1000
        ref = np.zeros(5 * sr, dtype=np.float32)
        ref[:600] = .5
        ref[1900:2500] = -.5
        with patch.object(vs.librosa.effects, "split", return_value=np.array([[100, 300], [320, 500], [2000, 2400]])) as split:
            packed = vs._prepare_reference_audio(ref, sr)
            split.assert_called_once_with(ref, top_db=28, frame_length=1024, hop_length=256)
            # Padding merges the first pair; the 440-sample phrases share one 20-sample join.
            self.assertEqual(len(packed), 2 * 440 - 20)
            np.testing.assert_array_equal(packed[:420], ref[80:500])
            np.testing.assert_array_equal(packed[440:], ref[2000:2420])
            self.assertTrue(np.all(np.diff(packed[420:440]) < 0))
            np.testing.assert_array_equal(vs._prepare_reference_audio(ref, sr, .6), packed[:600])
        with patch.object(vs.librosa.effects, "split", return_value=[]) as split:
            np.testing.assert_array_equal(vs._prepare_reference_audio(ref[:sr], sr, .3), ref[:300])
            split.assert_not_called()
            np.testing.assert_array_equal(vs._prepare_reference_audio(ref, sr, .3), ref[:300])

    def test_long_register_mask_rejects_subsecond_switch(self):
        sr = 1000
        dry = np.zeros(10 * sr, dtype=np.float32)
        pitch = np.full(501, 170.0)
        pitch[120:165] = 320.0  # 900 ms: survives the median but not the phrase-duration check.
        pitch[300:] = 320.0
        low, high = vs._build_register_split_masks(dry, 225.0, sr, frame_f0=pitch)
        self.assertTrue(np.all(low[:5 * sr] == 1))
        self.assertTrue(np.all(high[7 * sr:] == 1))
        np.testing.assert_array_equal(low + high, np.ones_like(dry))

    def test_register_masks_hold_consonants_reject_pitch_spikes_and_crossfade(self):
        sr = 44100
        y = np.zeros(2 * sr, dtype=np.float32)
        pitch = np.full(101, 130.0)
        pitch[15] = 380.0  # one errant frame must not switch voice
        pitch[38:50] = np.nan  # 240 ms breath before the next singer
        pitch[50:] = 300.0
        with patch.object(vs.librosa, "pyin", return_value=(pitch, np.isfinite(pitch), None)) as pyin:
            low, high = vs._build_register_split_masks(y, 205, sr=sr)
        pyin.assert_called_once()
        self.assertEqual(low.shape, y.shape)
        np.testing.assert_array_equal(low + high, np.ones_like(y))
        self.assertTrue(np.all(low[:int(.95*sr)] == 1))
        self.assertTrue(np.all(high[int(1.04*sr):] == 1))
        self.assertLess(np.max(abs(np.diff(low))), .001)
        self.assertAlmostEqual(np.count_nonzero((low > 0) & (low < 1)) / sr, .07, delta=.003)
        empty_pitch = np.full_like(pitch, np.nan)
        lo, hi = vs._build_register_split_masks(y, 205, frame_f0=empty_pitch)
        self.assertTrue((lo == 1).all() and not hi.any())

    def test_register_pipeline_pairs_reversed_refs_and_preserves_other_vocal(self):
        sr = 44100
        orig = (.12 * np.sin(2*np.pi*170*np.arange(2*sr)/sr)).astype(np.float32)
        song, vocal, inst, lead, co = (self.tmp / (n + ".wav") for n in ("song", "dry", "inst", "high", "low"))
        for path in (song, inst, lead, co):
            path.touch()
        sf.write(vocal, orig, sr, subtype="FLOAT")
        # Lead has the *higher* target F0; its slot must not force it onto the low stem.
        frequencies = {lead: 400.0, co: 100.0}
        pitch = np.r_[np.full(50, 180.0), np.full(51, 220.0)]
        split = round(float(np.sqrt(180.0 * 220.0)), 1)
        low, high = vs._build_register_split_masks(orig, split, sr, frame_f0=pitch)
        calls = []

        def convert(**kw):
            ref = kw["target_voice_wav"]
            signal, rate = sf.read(kw["vocals_wav"])
            self.assertEqual(rate, sr)
            self.assertEqual(len(signal), len(orig))
            self.assertEqual(kw["vocals_wav"], vocal)
            np.testing.assert_array_equal(signal, orig)
            calls.append((ref, kw["semi_tone_shift"]))
            sf.write(kw["out_wav"], np.full(len(orig), .35 if ref == lead else -.25), sr, subtype="FLOAT")
            return kw["out_wav"]

        with patch.object(vs, "check_comfy_online", return_value=False), \
             patch.object(vs, "separate_vocals_bs_roformer", return_value=(vocal, inst)), \
             patch.object(vs, "probe_voice_profile", side_effect=lambda p: {"f0_median_hz": frequencies.get(p)}), \
             patch.object(vs, "_register_pitch", return_value=pitch), \
             patch.object(vs, "convert_singing_seed_vc", side_effect=convert), \
             patch.object(vs, "remix_and_master_voice_swap", return_value={"master_flac": "mock"}) as master:
            for target, expected_calls, expected in (
                ("duet_both", [(co, 0), (lead, 12)], -.25*low + .35*high),
                ("low_register", [(co, 0)], -.25*low + orig*high),
                ("high_register", [(lead, 12)], orig*low + .35*high),
            ):
                with self.subTest(target=target):
                    calls.clear()
                    res = vs.run_voice_swap_pipeline(song, lead, self.tmp, target, co_target_voice=co, swap_target=target)
                    self.assertEqual((res["swap_target"], res["split_hz"], res["co_reference_voice"]),
                                     (target, split, str(co)))
                    self.assertEqual(res["master_flac"], "mock")
                    self.assertEqual(calls, expected_calls)
                    self.assertEqual(master.call_args.kwargs["instrumental_wav"], inst)
                    audio, rate = sf.read(master.call_args.kwargs["converted_vocals_wav"])
                    self.assertEqual(rate, sr)
                    np.testing.assert_allclose(audio, expected, atol=2e-7, rtol=0)
            with self.assertRaisesRegex(ValueError, "co_target_voice"):
                vs.run_voice_swap_pipeline(song, lead, self.tmp, "invalid", swap_target="duet_both")
        for a, b, expected in ((None, 300, 205), (100, None, 205), (None, None, 205),
                               (80, 120, 165), (300, 400, 245)):
            self.assertEqual(vs._register_targets((lead, a), (co, b))[0], expected)


if __name__ == "__main__":
    unittest.main()
