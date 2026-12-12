import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
import core.kokoro_onnx_tts as kokoro_onnx_tts
import core.llama_tts as llama_tts
from core.tts_manager import ENGINE_SPECS, tts_manager


class NewLocalTtsModelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        original_get = config.get
        isolated_startup_values = {
            "online_items": [],
            "ai_items": [],
            "use_socks5_proxy": False,
            "obs_enabled": False,
            "auto_check_updates": False,
            "ai_spellcheck_enabled": False,
            "first_run_lang_checked": True,
            "first_run_help_shown": True,
        }

        def _isolated_config_get(key, default=None):
            if key in isolated_startup_values:
                return isolated_startup_values[key]
            return original_get(key, default)

        cls._startup_config_patcher = patch.object(config, "get", side_effect=_isolated_config_get)
        cls._startup_config_patcher.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._startup_config_patcher.stop()
        super().tearDownClass()

    def test_visible_local_engines_include_new_models_for_supported_languages(self) -> None:
        expected_by_lang = {
            "en": {"piper", "kokoro_82m", "soprano_1_1", "omnivoice", "zonos3_mini", "qwen3_tts"},
            "uk": {"piper", "silero", "holos", "omnivoice", "zonos3_mini"},
            "ru": {"piper", "silero", "teratts", "omnivoice", "zonos3_mini", "qwen3_tts"},
            "de": {"piper", "silero", "omnivoice", "zonos3_mini", "qwen3_tts"},
            "es": {"piper", "silero", "omnivoice", "zonos3_mini", "qwen3_tts"},
            "fr": {"piper", "silero", "omnivoice", "zonos3_mini", "qwen3_tts"},
            "pl": {"piper", "omnivoice", "zonos3_mini"},
        }
        for lang, expected in expected_by_lang.items():
            with patch.object(tts_manager, "_current_lang", return_value=lang):
                ids = {item["id"] for item in tts_manager.get_visible_local_engines()}
            self.assertEqual(ids, expected, f"Language {lang}: got {ids}, expected {expected}")
            self.assertNotIn("pocket_tts", ids)
            self.assertNotIn("supertonic3", ids)

    def test_llama_engine_install_checks_and_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "llama_tts"
            rt.mkdir()
            z_dir = root / "zonos3_mini"
            k_dir = root / "kokoro_82m"
            s_dir = root / "soprano_1_1"
            q_dir = root / "qwen3_tts"
            for d in (z_dir, k_dir, s_dir, q_dir):
                d.mkdir()

            with (
                patch.object(llama_tts, "LLAMA_TTS_EXE", rt / "llama-tts.exe"),
                patch.object(llama_tts, "LLAMA_TTS_SERVER_EXE", rt / "llama-server.exe"),
                patch.object(llama_tts, "LLAMA_TTS_READY_MARKER", rt / "ready.marker"),
                patch.object(llama_tts, "ZONOS3_DIR", z_dir),
                patch.object(llama_tts, "KOKORO_DIR", k_dir),
                patch.object(llama_tts, "SOPRANO_DIR", s_dir),
                patch.object(llama_tts, "QWEN3_TTS_DIR", q_dir),
            ):
                (rt / "llama-tts.exe").write_bytes(b"exe")
                (rt / "llama-server.exe").write_bytes(b"srv")
                (rt / "ready.marker").write_text("vulkan-ok", encoding="utf-8")

                self.assertFalse(llama_tts.is_any_llama_tts_installed())

                (z_dir / llama_tts.ZONOS3_MODEL_FILE).write_bytes(b"z")
                (z_dir / llama_tts.ZONOS3_MMPROJ_FILE).write_bytes(b"zm")
                self.assertTrue(llama_tts.is_zonos3_installed())
                self.assertTrue(llama_tts.is_any_llama_tts_installed())

                (k_dir / llama_tts.KOKORO_MODEL_FILE).write_bytes(b"k")
                (k_dir / llama_tts.KOKORO_MMPROJ_FILE).write_bytes(b"km")
                self.assertTrue(llama_tts.is_kokoro_installed())

                self.assertFalse(llama_tts.is_soprano_installed())
                (s_dir / llama_tts.SOPRANO_MODEL_FILE).write_bytes(b"s")
                (s_dir / llama_tts.SOPRANO_MMPROJ_FILE).write_bytes(b"sm")
                self.assertTrue(llama_tts.is_soprano_installed())

                dl_z = llama_tts.get_llama_engine_downloads("zonos3_mini")
                dl_k = llama_tts.get_llama_engine_downloads("kokoro_82m")
                dl_s = llama_tts.get_llama_engine_downloads("soprano_1_1")
                self.assertEqual(len(dl_z), 2)
                self.assertEqual(len(dl_k), 2)
                self.assertEqual(len(dl_s), 2)
                self.assertIn("Soprano-1.1-80M-Q8_0.gguf", dl_s[0][0])

    def test_synthesize_llama_tts_for_kokoro_zonos3_and_soprano(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            pcm_44k = np.linspace(-0.2, 0.2, 4410, dtype=np.float32)
            fake_resp_44k = MagicMock()
            fake_resp_44k.status_code = 200
            fake_resp_44k.headers = {"Content-Type": "audio/pcm;rate=44100;encoding=float;bits=32"}
            fake_resp_44k.content = pcm_44k.astype("<f4").tobytes()

            pcm_24k = np.linspace(-0.2, 0.2, 2400, dtype=np.float32)
            fake_resp_24k = MagicMock()
            fake_resp_24k.status_code = 200
            fake_resp_24k.headers = {"Content-Type": "audio/pcm;rate=24000;encoding=float;bits=32"}
            fake_resp_24k.content = pcm_24k.astype("<f4").tobytes()

            pcm_32k = np.linspace(-0.2, 0.2, 3200, dtype=np.float32)
            fake_resp_32k = MagicMock()
            fake_resp_32k.status_code = 200
            fake_resp_32k.headers = {"Content-Type": "audio/pcm;rate=32000;encoding=float;bits=32"}
            fake_resp_32k.content = pcm_32k.astype("<f4").tobytes()

            # 1) ZONOS3 built-in voice (no ref) + native speed
            cfg_no_ref = {"zonos3_mini_ref_path": ""}
            with (
                patch.object(llama_tts, "_REF_WAV_CACHE_DIR", root / "ref_cache"),
                patch.object(llama_tts, "has_hardware_gpu", return_value=True),
                patch.object(llama_tts._qwen3_server, "ensure_started", return_value=54330),
                patch.object(llama_tts.config, "get", side_effect=lambda k, d=None: cfg_no_ref.get(k, d)),
                patch.object(llama_tts._qwen3_server._session, "post", return_value=fake_resp_44k) as mock_post,
            ):
                audio, sr = llama_tts.synthesize_llama_tts(
                    "zonos3_mini", "Hello world", lang="en", voice="Savannah_en-American_F_1", speed=1.15
                )
            self.assertEqual(sr, 44100)
            self.assertEqual(len(audio), len(pcm_44k))
            self.assertEqual(mock_post.call_args.kwargs["json"]["voice"], "Savannah_en-American_F_1")
            self.assertEqual(mock_post.call_args.kwargs["json"]["lang"], "en")
            self.assertAlmostEqual(mock_post.call_args.kwargs["json"]["speed"], 1.15, places=2)

            # 1b) ZONOS3 cloning: keeps 24kHz ref WAV and preserves lang="uk" (no EN number normalization)
            ref_44k = root / "ref_44k.wav"
            sf.write(str(ref_44k), np.zeros(44100, dtype=np.float32), 44100)
            cfg_with_ref = {"zonos3_mini_ref_path": str(ref_44k)}
            with (
                patch.object(llama_tts, "_REF_WAV_CACHE_DIR", root / "ref_cache"),
                patch.object(llama_tts, "has_hardware_gpu", return_value=True),
                patch.object(llama_tts._qwen3_server, "ensure_started", return_value=54330),
                patch.object(llama_tts.config, "get", side_effect=lambda k, d=None: cfg_with_ref.get(k, d)),
                patch.object(llama_tts._qwen3_server._session, "post", return_value=fake_resp_44k) as mock_post,
            ):
                audio_u, sr_u = llama_tts.synthesize_llama_tts("zonos3_mini", "У 2026 році", lang="uk")
            self.assertEqual(sr_u, 44100)
            self.assertEqual(len(audio_u), len(pcm_44k))
            self.assertEqual(mock_post.call_args.kwargs["data"]["lang"], "uk")
            self.assertNotIn("speed", mock_post.call_args.kwargs["data"])
            sent_ref_bytes = mock_post.call_args.kwargs["files"]["speaker_ref"][1]
            import io
            _, sent_sr = sf.read(io.BytesIO(sent_ref_bytes), dtype="float32")
            self.assertEqual(sent_sr, 24000)

            # 2) Kokoro British voice -> en-gb, no n_predict, GPU-only, native speed
            with (
                patch.object(llama_tts, "has_hardware_gpu", return_value=False),
                patch.object(llama_tts._qwen3_server, "ensure_started", return_value=54331) as mock_start_k,
                patch.object(llama_tts._qwen3_server._session, "post", return_value=fake_resp_24k) as mock_post,
            ):
                audio_k, sr_k = llama_tts.synthesize_llama_tts(
                    "kokoro_82m", "Hello there", lang="en", voice="bf_emma", speed=1.2
                )
            self.assertEqual(sr_k, 24000)
            self.assertEqual(len(audio_k), len(pcm_24k))
            self.assertEqual(mock_start_k.call_args.args[0], "gpu")
            self.assertEqual(mock_post.call_args.kwargs["json"]["voice"], "bf_emma")
            self.assertEqual(mock_post.call_args.kwargs["json"]["lang"], "en-gb")
            self.assertAlmostEqual(mock_post.call_args.kwargs["json"]["speed"], 1.2, places=2)
            self.assertNotIn("n_predict", mock_post.call_args.kwargs["json"])

            # 3) Soprano-1.1-80M -> 32kHz, automatic GPU when hardware GPU present, CPU otherwise
            with (
                patch.object(llama_tts, "has_hardware_gpu", return_value=False),
                patch.object(llama_tts._qwen3_server, "ensure_started", return_value=54332) as mock_start_s_cpu,
                patch.object(llama_tts._qwen3_server._session, "post", return_value=fake_resp_32k) as mock_post,
            ):
                audio_s, sr_s = llama_tts.synthesize_llama_tts("soprano_1_1", "Hello world!", lang="en")
            self.assertEqual(sr_s, 32000)
            self.assertEqual(len(audio_s), len(pcm_32k))
            self.assertEqual(mock_start_s_cpu.call_args.args[0], "cpu")
            self.assertEqual(mock_post.call_args.kwargs["json"]["input"], "Hello world!")
            self.assertAlmostEqual(mock_post.call_args.kwargs["json"]["temperature"], 0.3, places=2)
            self.assertNotIn("lang", mock_post.call_args.kwargs["json"])
            self.assertNotIn("voice", mock_post.call_args.kwargs["json"])
            self.assertNotIn("n_predict", mock_post.call_args.kwargs["json"])

            with (
                patch.object(llama_tts, "has_hardware_gpu", return_value=True),
                patch.object(llama_tts._qwen3_server, "ensure_started", return_value=54333) as mock_start_s_gpu,
                patch.object(llama_tts._qwen3_server._session, "post", return_value=fake_resp_32k),
            ):
                llama_tts.synthesize_llama_tts("soprano_1_1", "Hello GPU!", lang="en")
            self.assertEqual(mock_start_s_gpu.call_args.args[0], "gpu")

            with patch.object(llama_tts, "has_hardware_gpu", return_value=False):
                self.assertEqual(llama_tts.resolve_soprano_device(), "cpu")

    def test_local_tts_text_adaptation_for_llama_and_kokoro(self) -> None:
        from core.text_normalizer import adapt_text_for_local_tts

        def _has_cyrillic(value: str) -> bool:
            return any("а" <= ch.lower() <= "я" or ch.lower() in "іїєґёъыэ" for ch in value)

        # Soprano-1.1 і Kokoro-82M (GPU) завжди транслітерують кирилицю у латиницю
        for engine_id, lang, voice in (
            ("soprano_1_1", "uk", ""),
            ("kokoro_82m", "uk", "af_heart"),
        ):
            adapted_text = llama_tts._resolve_llama_call_params(engine_id, "Привіт світ!", lang, voice)[0]
            self.assertEqual(adapted_text, adapt_text_for_local_tts("Привіт світ!", "en"))
            self.assertIn("pryvit", adapted_text.lower())
            self.assertFalse(_has_cyrillic(adapted_text))

        # Zonos-v0.1 адаптує скрипт під вибрану мову, а українську лишає без транслітерації
        with patch.object(llama_tts, "_resolve_optional_ref_wav", return_value=None):
            zonos_en = llama_tts._resolve_llama_call_params("zonos3_mini", "Привіт світ!", "en", "")[0]
            zonos_uk = llama_tts._resolve_llama_call_params("zonos3_mini", "Привіт світ!", "uk", "")[0]
        self.assertEqual(zonos_en, adapt_text_for_local_tts("Привіт світ!", "en"))
        self.assertFalse(_has_cyrillic(zonos_en))
        self.assertEqual(zonos_uk, "Привіт світ!")

        # Kokoro-82M (CPU ONNX) транслітерує кирилицю перед фонімізацією espeak
        engine = kokoro_onnx_tts.KokoroOnnxEngine()
        engine._voices = {"af_heart": np.zeros((2, 256), dtype=np.float32)}
        seen_chunks: list[str] = []

        def _fake_tok(chunk: str, _lang: str) -> list[int]:
            seen_chunks.append(chunk)
            return [1, 2, 3]

        with (
            patch.object(engine, "_ensure_loaded_locked", return_value=None),
            patch.object(engine, "_text_to_token_ids_locked", side_effect=_fake_tok),
            patch.object(engine, "_infer_ids_locked", return_value=np.ones(16, dtype=np.float32)),
        ):
            engine.synthesize("Привіт світ!", voice="af_heart")
        self.assertEqual(seen_chunks, [adapt_text_for_local_tts("Привіт світ!", "en")])
        self.assertFalse(_has_cyrillic(" ".join(seen_chunks)))

        # Qwen3-TTS адаптує текст під мову синтезу (і не латинізує без потреби, коли lang='ru')
        pcm_24k = np.zeros(120, dtype=np.float32)
        with (
            patch.object(llama_tts, "is_qwen3_tts_installed", return_value=True),
            patch.object(llama_tts, "_resolve_qwen3_reference", return_value=(None, "ref text")),
            patch.object(llama_tts._qwen3_server, "synthesize", return_value=(pcm_24k, 24000)) as mock_qwen_synth,
            patch.object(llama_tts._qwen3_server, "synthesize_stream", return_value=iter([(pcm_24k, 24000)])) as mock_qwen_stream,
        ):
            llama_tts.synthesize_qwen3_tts("Привіт світ!", lang="en")
            self.assertEqual(mock_qwen_synth.call_args.args[0], adapt_text_for_local_tts("Привіт світ!", "en"))
            llama_tts.synthesize_qwen3_tts("Привіт світ!", lang="ru")
            self.assertEqual(
                mock_qwen_synth.call_args.args[0],
                adapt_text_for_local_tts("Привіт світ!", "ru", uk_to_ru=True),
            )
            list(llama_tts.synthesize_qwen3_tts_stream("Привіт світ!", lang="en"))
            self.assertEqual(mock_qwen_stream.call_args.args[0], adapt_text_for_local_tts("Привіт світ!", "en"))

    def test_zonos3_stream_plan_resolves_speaker(self) -> None:
        with (
            patch.object(tts_manager, "is_engine_installed", side_effect=lambda eid: eid == "zonos3_mini"),
            patch.object(tts_manager, "_current_lang", return_value="en"),
            patch("core.tts_manager.get_engine_dsp_settings", return_value={}),
        ):
            plan = tts_manager._resolve_qwen3_stream_plan(
                "Hello world", engine_override="zonos3_mini", voice_override="zonos3_en_imogen"
            )
        self.assertIsNotNone(plan)
        assert plan is not None
        self.assertEqual(plan["primary_id"], "zonos3_mini")
        self.assertEqual(plan["speaker"], "Imogen_en-British_F_1")

    def test_engine_specs_contain_new_gguf_models_only(self) -> None:
        for eid in ("kokoro_82m", "soprano_1_1", "zonos3_mini"):
            self.assertIn(eid, ENGINE_SPECS)
            self.assertGreater(len(ENGINE_SPECS[eid]["voices"]), 0)
        self.assertNotIn("pocket_tts", ENGINE_SPECS)
        self.assertNotIn("supertonic3", ENGINE_SPECS)

    def test_kokoro_gpu_vs_cpu_onnx_selection_and_synthesis(self) -> None:
        self.assertEqual(kokoro_onnx_tts.normalize_espeak_ipa_for_kokoro("tʃdʒeɪoʊ"), "ʧʤAO")
        chunks = kokoro_onnx_tts.split_kokoro_text("Sentence one. " * 30, max_chars=80)
        self.assertGreater(len(chunks), 2)
        long_no_punct = " ".join(["word"] * 120)
        soft_chunks = kokoro_onnx_tts.split_kokoro_text(long_no_punct, max_chars=80)
        self.assertGreater(len(soft_chunks), 3)
        self.assertTrue(all(len(c) <= 80 for c in soft_chunks))

        # Verify real piper EspeakPhonemizer accepts both US ("en-us") and British ("en") voices
        from piper.phonemize_espeak import ESPEAK_DATA_DIR, EspeakPhonemizer

        real_ph = EspeakPhonemizer(ESPEAK_DATA_DIR)
        self.assertTrue(real_ph.phonemize("en-us", "Hello world"))
        self.assertTrue(real_ph.phonemize("en", "Hello world"))

        with tempfile.TemporaryDirectory() as tmp:
            onnx_dir = Path(tmp) / "kokoro_onnx"
            onnx_dir.mkdir(parents=True)
            with patch.object(kokoro_onnx_tts, "KOKORO_ONNX_DIR", onnx_dir):
                self.assertFalse(kokoro_onnx_tts.is_kokoro_onnx_installed())

                (onnx_dir / kokoro_onnx_tts.KOKORO_ONNX_MODEL_FILE).write_bytes(b"onnx")
                (onnx_dir / kokoro_onnx_tts.KOKORO_ONNX_CONFIG_FILE).write_text(
                    json.dumps({"vocab": {"h": 1, "ə": 2, "l": 3, "O": 4, "!": 5}}),
                    encoding="utf-8",
                )
                np.savez(
                    str(onnx_dir / kokoro_onnx_tts.KOKORO_ONNX_VOICES_FILE),
                    af_heart=np.ones((16, 1, 256), dtype=np.float32),
                    bf_emma=np.ones((16, 1, 256), dtype=np.float32),
                )
                # np.savez appends .npz if suffix isn't .npz; rename to exact voices-v1.0.bin
                npz_written = onnx_dir / f"{kokoro_onnx_tts.KOKORO_ONNX_VOICES_FILE}.npz"
                if npz_written.is_file():
                    npz_written.replace(onnx_dir / kokoro_onnx_tts.KOKORO_ONNX_VOICES_FILE)
                self.assertTrue(kokoro_onnx_tts.is_kokoro_onnx_installed())

                # Automatic device resolution: GPU when hardware GPU present, CPU otherwise
                with patch.object(llama_tts, "has_hardware_gpu", return_value=False):
                    self.assertEqual(llama_tts.resolve_kokoro_device(), "cpu")
                    self.assertTrue(tts_manager.is_engine_installed("kokoro_82m"))
                with patch.object(llama_tts, "has_hardware_gpu", return_value=True):
                    self.assertEqual(llama_tts.resolve_kokoro_device(), "gpu")

                # Warmup target and audio cache key distinguish GPU vs CPU automatically
                with (
                    patch.object(llama_tts, "has_hardware_gpu", return_value=False),
                    patch.object(tts_manager, "_current_lang", return_value="en"),
                ):
                    cpu_target = tts_manager._resolve_local_target_for("kokoro_82m", "kokoro_af_heart")
                    cpu_cache_key = tts_manager._build_audio_cache_key("Hello", "kokoro_82m", "kokoro_af_heart")
                with patch.object(llama_tts, "has_hardware_gpu", return_value=True):
                    gpu_cache_key = tts_manager._build_audio_cache_key("Hello", "kokoro_82m", "kokoro_af_heart")
                self.assertIsNotNone(cpu_target)
                assert cpu_target is not None
                self.assertEqual(cpu_target[2], "kokoro_82m:cpu")
                self.assertNotEqual(cpu_cache_key, gpu_cache_key)

                # Mock ORT + EspeakPhonemizer synthesis
                fake_inp = MagicMock()
                fake_inp.name = "tokens"
                fake_sess = MagicMock()
                fake_sess.get_inputs.return_value = [fake_inp]
                fake_sess.run.return_value = [np.linspace(-0.2, 0.2, 2400, dtype=np.float32)]

                fake_ort = MagicMock()
                fake_ort.SessionOptions.return_value = MagicMock()
                fake_ort.InferenceSession.return_value = fake_sess

                fake_ph = MagicMock()
                fake_ph.phonemize.return_value = [["h", "ə", "l", "o", "ʊ", "!"]]
                fake_pe_mod = MagicMock()
                fake_pe_mod.ESPEAK_DATA_DIR = Path(tmp)
                fake_pe_mod.EspeakPhonemizer.return_value = fake_ph

                eng = kokoro_onnx_tts.KokoroOnnxEngine()
                with patch.dict("sys.modules", {"onnxruntime": fake_ort, "piper.phonemize_espeak": fake_pe_mod}):
                    wav, sr = eng.synthesize("Hello!", voice="af_heart", speed=1.15)
                    self.assertEqual(fake_ph.phonemize.call_args.args[0], "en-us")
                    # British voice must use espeak "en" (not invalid "en-gb")
                    wav_uk, sr_uk = eng.synthesize("Hello!", voice="bf_emma", speed=1.0)
                    self.assertEqual(fake_ph.phonemize.call_args.args[0], "en")
                    self.assertEqual(sr_uk, 24000)
                    self.assertEqual(len(wav_uk), 2400)
                    # Unspeakable text (0 phonemes) must raise RuntimeError cleanly
                    fake_ph.phonemize.return_value = [[]]
                    with self.assertRaises(RuntimeError):
                        eng.synthesize("...", voice="af_heart")
                self.assertEqual(sr, 24000)
                self.assertEqual(len(wav), 2400)
                feeds = fake_sess.run.call_args.args[1]
                self.assertIn("tokens", feeds)
                eng.unload()

    def test_all_internal_imports_resolve(self) -> None:
        """Статично перевіряє, що кожен `from core.* / ui.* import <sym>` реально існує."""
        import ast

        root = Path(__file__).resolve().parent.parent
        py_files = [root / "main.py"] + sorted((root / "core").rglob("*.py")) + sorted((root / "ui").rglob("*.py"))
        exports: dict[str, set[str]] = {}
        for f in py_files:
            mod_name = ".".join(f.relative_to(root).with_suffix("").parts)
            if mod_name.endswith(".__init__"):
                mod_name = mod_name[: -len(".__init__")]
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
            names: set[str] = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            names.add(t.id)
                        elif isinstance(t, (ast.Tuple, ast.List)):
                            for elt in t.elts:
                                if isinstance(elt, ast.Name):
                                    names.add(elt.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    names.add(node.target.id)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for a in node.names:
                        names.add(a.asname or a.name.split(".")[0])
                elif isinstance(node, (ast.If, ast.Try)):
                    for sub in ast.walk(node):
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                            names.add(sub.name)
                        elif isinstance(sub, ast.Assign):
                            for t in sub.targets:
                                if isinstance(t, ast.Name):
                                    names.add(t.id)
                        elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                            names.add(sub.target.id)
            exports[mod_name] = names

        broken: list[str] = []
        for f in py_files:
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module in exports:
                    for a in node.names:
                        if a.name != "*" and a.name not in exports[node.module]:
                            broken.append(f"{f.name}:{node.lineno}: from {node.module} import {a.name}")
        self.assertEqual(broken, [], f"Broken internal imports: {broken}")

    def test_local_engine_cards_listen_clone_buttons_and_device_dropdown_rules(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.dialogs import VoiceSamplesDialog
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        orig_data = dict(config._data)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                samples_root = Path(tmp) / "samples"
                (samples_root / "clone_voices" / "en").mkdir(parents=True)
                (samples_root / "clone_voices" / "en" / "CloneVoice.mp3").write_bytes(b"c")
                (samples_root / "clone_demos" / "omnivoice" / "en").mkdir(parents=True)
                (samples_root / "clone_demos" / "omnivoice" / "en" / "CloneVoice.ogg").write_bytes(b"o")
                (samples_root / "clone_demos" / "qwen3_tts" / "en").mkdir(parents=True)
                (samples_root / "clone_demos" / "qwen3_tts" / "en" / "CloneVoice.ogg").write_bytes(b"q")
                (samples_root / "clone_demos" / "zonos3_mini" / "en").mkdir(parents=True)
                (samples_root / "clone_demos" / "zonos3_mini" / "en" / "CloneVoice.ogg").write_bytes(b"d")
                (samples_root / "zonos3_mini" / "en").mkdir(parents=True)
                (samples_root / "zonos3_mini" / "en" / "zonos3_en_savannah.ogg").write_bytes(b"z")
                (samples_root / "zonos3_mini" / "ru").mkdir(parents=True)
                (samples_root / "zonos3_mini" / "ru" / "zonos3_ru_default.ogg").write_bytes(b"z")
                (samples_root / "clone_demos" / "zonos3_mini" / "ru").mkdir(parents=True)
                (samples_root / "clone_demos" / "zonos3_mini" / "ru" / "Mita Ж.ogg").write_bytes(b"d")

                with (
                    patch("core.tts_manager.SAMPLES_DIR", samples_root),
                    patch("core.tts_manager.config.get", side_effect=lambda k, d=None: "en" if k == "app_language" else ("both" if k == "voice_gender_filter" else d)),
                    patch("ui.dialogs.config.get", side_effect=lambda k, d=None: "en" if k == "app_language" else ("both" if k == "voice_gender_filter" else d)),
                ):
                    for eid, title in (("omnivoice", "OmniVoice"), ("qwen3_tts", "Qwen3-TTS 1.7B")):
                        dlg_clone = VoiceSamplesDialog(
                            eid,
                            title,
                            on_select_sample=lambda _p: None,
                            allow_install=False,
                        )
                        self.assertTrue(dlg_clone._is_clone_engine)
                        self.assertIsNone(dlg_clone._lang_combo)
                        self.assertIsNotNone(dlg_clone._mode_tabs)
                        assert dlg_clone._mode_tabs is not None
                        self.assertEqual(dlg_clone._mode_tabs.count(), 2)
                        self.assertEqual(dlg_clone._mode_tabs.currentIndex(), 0)
                        self.assertEqual(dlg_clone._mode_tabs.tabData(0), "clone_demo")
                        self.assertEqual(dlg_clone._mode_tabs.tabData(1), "clone")
                        self.assertEqual(dlg_clone._active_tab_mode, "clone_demo")
                        self.assertEqual(len(dlg_clone._clone_demo_samples), 1)
                        self.assertTrue(dlg_clone._clone_demo_samples[0]["ref_path"].endswith("CloneVoice.mp3"))
                        self.assertEqual(len(dlg_clone._install_buttons), 0)
                        self.assertIsNotNone(dlg_clone._guide_btn)
                        assert dlg_clone._guide_btn is not None
                        self.assertFalse(dlg_clone._guide_btn.isHidden())
                        dlg_clone._mode_tabs.setCurrentIndex(1)
                        self.assertEqual(dlg_clone._active_tab_mode, "clone")
                        self.assertEqual(len(dlg_clone._install_buttons), 1)
                        self.assertFalse(dlg_clone._guide_btn.isHidden())
                        dlg_clone.close()
                        dlg_clone.deleteLater()

                    # ZONOS3-Mini: tab 0 = "model", tab 1 = "clone_demo", tab 2 = "clone"
                    dlg_z = VoiceSamplesDialog(
                        "zonos3_mini",
                        "ZONOS3-Mini",
                        on_select_sample=lambda _p: None,
                        allow_install=False,
                    )
                    self.assertIsNone(dlg_z._lang_combo)
                    self.assertIsNotNone(dlg_z._mode_tabs)
                    assert dlg_z._mode_tabs is not None
                    self.assertEqual(dlg_z._mode_tabs.count(), 3)
                    self.assertEqual(dlg_z._mode_tabs.currentIndex(), 0)
                    self.assertEqual(dlg_z._mode_tabs.tabData(0), "model")
                    self.assertEqual(dlg_z._mode_tabs.tabData(1), "clone_demo")
                    self.assertEqual(dlg_z._mode_tabs.tabData(2), "clone")
                    self.assertEqual(dlg_z._active_tab_mode, "model")
                    self.assertEqual(len(dlg_z._install_buttons), 0)
                    assert dlg_z._guide_btn is not None
                    self.assertFalse(dlg_z._guide_btn.isHidden())
                    title_model = dlg_z.windowTitle()
                    hdr_model = dlg_z._hdr_label.text()
                    dlg_z._mode_tabs.setCurrentIndex(1)
                    self.assertEqual(dlg_z._active_tab_mode, "clone_demo")
                    self.assertEqual(len(dlg_z._clone_demo_samples), 1)
                    self.assertEqual(len(dlg_z._install_buttons), 0)
                    self.assertFalse(dlg_z._guide_btn.isHidden())
                    dlg_z._mode_tabs.setCurrentIndex(2)
                    self.assertEqual(dlg_z._active_tab_mode, "clone")
                    self.assertFalse(dlg_z._guide_btn.isHidden())
                    self.assertNotEqual(dlg_z.windowTitle(), title_model)
                    self.assertNotEqual(dlg_z._hdr_label.text(), hdr_model)
                    dlg_z.close()
                    dlg_z.deleteLater()

                # ZONOS3-Mini on lang with only *_default (ru): hide 'model' tab -> tab 0 = 'clone_demo', tab 1 = 'clone'
                with (
                    patch("core.tts_manager.SAMPLES_DIR", samples_root),
                    patch("core.tts_manager.config.get", side_effect=lambda k, d=None: "ru" if k == "app_language" else ("both" if k == "voice_gender_filter" else d)),
                    patch("ui.dialogs.config.get", side_effect=lambda k, d=None: "ru" if k == "app_language" else ("both" if k == "voice_gender_filter" else d)),
                ):
                    dlg_z_ru = VoiceSamplesDialog(
                        "zonos3_mini",
                        "ZONOS3-Mini",
                        on_select_sample=lambda _p: None,
                        allow_install=False,
                    )
                    self.assertIsNotNone(dlg_z_ru._mode_tabs)
                    assert dlg_z_ru._mode_tabs is not None
                    self.assertEqual(dlg_z_ru._mode_tabs.count(), 2)
                    self.assertEqual(dlg_z_ru._mode_tabs.tabData(0), "clone_demo")
                    self.assertEqual(dlg_z_ru._mode_tabs.tabData(1), "clone")
                    self.assertEqual(dlg_z_ru._active_tab_mode, "clone_demo")
                    dlg_z_ru.close()
                    dlg_z_ru.deleteLater()

            # 1) PC WITHOUT GPU: ZONOS3 & Qwen3 stay visible (disabled 'No GPU', listen btn still visible)
            with (
                patch.object(config, "save", lambda *a, **k: None),
                patch("ui.main_window.has_hardware_gpu", return_value=False),
                patch("ui.main_window.get_discrete_gpu_vram_gb", return_value=None),
                patch("core.llama_tts.has_hardware_gpu", return_value=False),
                patch.object(tts_manager, "is_engine_installed", side_effect=lambda eid: eid in ("kokoro_82m", "soprano_1_1")),
            ):
                config._data["app_language"] = "en"
                win = MainWindow()
                try:
                    for eid in ("omnivoice", "zonos3_mini", "qwen3_tts"):
                        self.assertIn(eid, win._engine_cards_ui)
                        ui = win._engine_cards_ui[eid]
                        self.assertFalse(ui["listen_btn"].isHidden())
                        self.assertFalse(ui["action_btn"].isEnabled())
                        self.assertNotIn("recommended_badge", ui)
                    for eid in ("kokoro_82m", "soprano_1_1"):
                        ui = win._engine_cards_ui[eid]
                        self.assertFalse(ui["listen_btn"].isHidden())
                        self.assertNotIn("device_combo", ui)
                    self.assertNotIn("openvoice", win._engine_cards_ui)
                finally:
                    win.close()
                    win.deleteLater()

            # 2) PC WITH GPU < 4 GB VRAM (2–3 GB): ZONOS3 & Qwen3 are hidden, OmniVoice (>= 2 GB) is shown
            for vram in (2.0, 3.0):
                with (
                    patch.object(config, "save", lambda *a, **k: None),
                    patch("ui.main_window.has_hardware_gpu", return_value=True),
                    patch("ui.main_window.get_discrete_gpu_vram_gb", return_value=vram),
                    patch("core.llama_tts.has_hardware_gpu", return_value=True),
                    patch.object(tts_manager, "is_engine_installed", return_value=False),
                ):
                    config._data["app_language"] = "en"
                    win = MainWindow()
                    try:
                        self.assertNotIn("zonos3_mini", win._engine_cards_ui)
                        self.assertNotIn("qwen3_tts", win._engine_cards_ui)
                        self.assertIn("omnivoice", win._engine_cards_ui)
                        ov_meta = win._engine_cards_ui["omnivoice"]["meta_label"].text()
                        self.assertIn("1.2", ov_meta)
                        self.assertIn("VRAM ~1", ov_meta)
                        piper_meta = win._engine_cards_ui["piper"]["meta_label"].text()
                        self.assertIn("125", piper_meta)
                        self.assertNotIn("VRAM", piper_meta)
                        kokoro_meta = win._engine_cards_ui["kokoro_82m"]["meta_label"].text()
                        self.assertIn("340", kokoro_meta)
                        self.assertNotIn("VRAM", kokoro_meta)
                        soprano_meta = win._engine_cards_ui["soprano_1_1"]["meta_label"].text()
                        self.assertIn("140", soprano_meta)
                        self.assertNotIn("VRAM", soprano_meta)
                    finally:
                        win.close()
                        win.deleteLater()

            # 2b) PC WITH GPU < 2 GB VRAM: OmniVoice is hidden as well
            with (
                patch.object(config, "save", lambda *a, **k: None),
                patch("ui.main_window.has_hardware_gpu", return_value=True),
                patch("ui.main_window.get_discrete_gpu_vram_gb", return_value=1.5),
                patch("core.llama_tts.has_hardware_gpu", return_value=True),
                patch.object(tts_manager, "is_engine_installed", return_value=False),
            ):
                config._data["app_language"] = "en"
                win = MainWindow()
                try:
                    self.assertNotIn("zonos3_mini", win._engine_cards_ui)
                    self.assertNotIn("qwen3_tts", win._engine_cards_ui)
                    self.assertNotIn("omnivoice", win._engine_cards_ui)
                finally:
                    win.close()
                    win.deleteLater()

            # 3) PC WITH GPU >= 3 GB VRAM (8 GB & 16 GB): both shown with listen btn, no Recommended badges
            for vram in (8.0, 16.0):
                with (
                    patch.object(config, "save", lambda *a, **k: None),
                    patch("ui.main_window.has_hardware_gpu", return_value=True),
                    patch("ui.main_window.get_discrete_gpu_vram_gb", return_value=vram),
                    patch("core.llama_tts.has_hardware_gpu", return_value=True),
                    patch.object(tts_manager, "is_engine_installed", return_value=False),
                ):
                    config._data["app_language"] = "en"
                    win = MainWindow()
                    try:
                        for eid in ("zonos3_mini", "qwen3_tts", "kokoro_82m", "soprano_1_1", "omnivoice"):
                            ui = win._engine_cards_ui[eid]
                            self.assertFalse(ui["listen_btn"].isHidden())
                            self.assertNotIn("recommended_badge", ui)
                            self.assertNotIn("device_combo", ui)
                    finally:
                        win.close()
                        win.deleteLater()
        finally:
            config._data.clear()
            config._data.update(orig_data)
            tts_manager.shutdown()
        _ = app

    def test_blaite_easter_egg_dialog_and_credit_link(self) -> None:
        import threading
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from ui.theme_canvas import (
            AlexxaEasterEggDialog,
            HEIGHT,
            WIDTH,
            _EasterEggAudioPlayer,
            get_easter_egg_audio_path,
        )
        from core.fx.wing_shader import (
            BlaiteEasterEggDialog,
            HEIGHT as BLEITE_H,
            WIDTH as BLEITE_W,
        )
        from ui.effects.horizon_view import (
            DedProgerEasterEggDialog,
            HEIGHT as BH_H,
            WIDTH as BH_W,
        )
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        assert app is not None

        # 0) All three easter egg OGG audio assets exist and stream chunks cleanly with mocked OutputStream
        for audio_name in (
            "assets/ambient_pulse.ogg",
            "ui/resources/breeze_pad.ogg",
            "core/presets/deep_field.ogg",
        ):
            audio_path = get_easter_egg_audio_path(audio_name)
            self.assertIsNotNone(audio_path, f"Missing audio asset: {audio_name}")
            assert audio_path is not None
            self.assertTrue(audio_path.is_file())

            wrote_ev = threading.Event()
            aborted = {"called": False}

            class _FakeStream:
                latency = 0.09

                def __init__(self, ev: threading.Event, abort_flag: dict[str, bool]) -> None:
                    self._wrote_ev = ev
                    self._aborted = abort_flag

                def start(self) -> None:
                    pass

                def write(self, data) -> None:
                    if data is not None and len(data) > 0:
                        self._wrote_ev.set()

                def abort(self) -> None:
                    self._aborted["called"] = True

                def stop(self) -> None:
                    pass

                def close(self) -> None:
                    pass

            player = _EasterEggAudioPlayer(audio_path, start_delay_sec=0.0, audio_filename=audio_name)
            self.assertIsNone(player.get_playback_time())
            with patch.object(player, "_open_stream", return_value=_FakeStream(wrote_ev, aborted)):
                self.assertTrue(player.start())
                self.assertTrue(wrote_ev.wait(timeout=2.0))
                import time as _t
                deadline = _t.monotonic() + 1.0
                pt = player.get_playback_time()
                while pt is None and _t.monotonic() < deadline:
                    _t.sleep(0.01)
                    pt = player.get_playback_time()
                self.assertIsNotNone(pt)
                self.assertGreaterEqual(pt, 0.0)
                player.stop()
                self.assertTrue(aborted["called"])

        default_path = get_easter_egg_audio_path()
        assert default_path is not None
        player_default = _EasterEggAudioPlayer(default_path)
        self.assertEqual(player_default._start_delay_sec, 1.0)
        with (
            patch("core.audio_router.resolve_secondary_output_targets", return_value=[8]),
            patch("core.audio_router.resolve_default_output_device_index", return_value=8),
            patch("core.audio_router.resolve_non_cable_speaker_indices", return_value=[8, 10]),
        ):
            self.assertEqual(player_default._pick_local_output_devices(), [8, 10])

        # 1a) alexxa69419 dialog («Eye -> Heart») renders all phases and stops timer on close
        dlg = AlexxaEasterEggDialog(enable_audio=False)
        try:
            self.assertEqual(dlg.width(), WIDTH)
            self.assertEqual(dlg.height(), HEIGHT)
            self.assertTrue(dlg._timer.isActive())
            for sample_t in (0.0, 5.0, 18.0, 32.0, 50.5):
                dlg._canvas.render_frame(sample_t)
            self.assertEqual(dlg._canvas._frame_buf.shape, (HEIGHT, WIDTH, 4))
            self.assertTrue(bool((dlg._canvas._frame_buf[..., 3] == 255).all()))
        finally:
            dlg.reject()
            self.assertFalse(dlg._timer.isActive())
            dlg.deleteLater()

        # 1b) Blaite dialog («Yin-Yang Wings») renders cleanly and exposes ui/resources/breeze_pad.ogg
        dlg_b = BlaiteEasterEggDialog(enable_audio=False)
        try:
            self.assertEqual(dlg_b.width(), BLEITE_W)
            self.assertEqual(dlg_b.height(), BLEITE_H)
            self.assertEqual(dlg_b._audio_player._audio_filename, "ui/resources/breeze_pad.ogg")
            for sample_t in (0.0, 6.0, 12.0, 22.0):
                dlg_b._canvas.render_frame(sample_t)
            self.assertEqual(dlg_b._canvas._frame_bufs[0].shape, (BLEITE_H, BLEITE_W, 4))
            self.assertTrue(bool((dlg_b._canvas._frame_bufs[dlg_b._canvas._latest_idx][..., 3] == 255).all()))
        finally:
            dlg_b.reject()
            dlg_b.deleteLater()

        # 1c) DedProger dialog («Black Hole») renders cleanly and exposes core/presets/deep_field.ogg
        dlg_d = DedProgerEasterEggDialog(enable_audio=False)
        try:
            self.assertEqual(dlg_d.width(), 720)
            self.assertEqual(dlg_d.height(), 720)
            self.assertEqual(dlg_d._audio_player._audio_filename, "core/presets/deep_field.ogg")
            for sample_t in (0.0, 4.0, 16.9, 25.0):
                dlg_d._canvas.render_frame(sample_t)
            self.assertEqual(dlg_d._canvas._frame_bufs[0].shape, (BH_H, BH_W, 4))
            self.assertTrue(bool((dlg_d._canvas._frame_bufs[dlg_d._canvas._latest_idx][..., 3] == 255).all()))
        finally:
            dlg_d.reject()
            dlg_d.deleteLater()

        # 2) MainWindow credit labels have clickable links for Blaite, DedProger, and alexxa69419
        win = MainWindow()
        try:
            checks = [
                (win._creator_credit_lbl, "blaite_easter_egg", "Blaite", "_open_blaite_easter_egg"),
                (win._tester_credit_lbl, "dedproger_easter_egg", "DedProger", "_open_dedproger_easter_egg"),
                (win._inspired_credit_lbl, "alexxa_easter_egg", "alexxa69419", "_open_alexxa_easter_egg"),
            ]
            for lbl, href, nick, slot_name in checks:
                self.assertIn(f'href="{href}"', lbl.text())
                self.assertIn(nick, lbl.text())
                lbl.linkHovered.emit(href)
                self.assertEqual(lbl.cursor().shape(), Qt.CursorShape.BitmapCursor)
                self.assertGreaterEqual(lbl.cursor().pixmap().width(), 40)
                lbl.linkHovered.emit("")
                self.assertEqual(lbl.cursor().shape(), Qt.CursorShape.ArrowCursor)

                # Hovering over the prefix stays ArrowCursor; hovering slightly near the nick triggers '?'
                from PySide6.QtCore import QEvent, QPointF
                from PySide6.QtGui import QMouseEvent

                lbl.resize(lbl.sizeHint())
                nick_rect = lbl._nick_hot_rect()
                prefix_pt = QPointF(float(max(2, nick_rect.left() - 12)), float(nick_rect.center().y()))
                near_nick_pt = QPointF(float(nick_rect.left() + 2), float(nick_rect.center().y()))

                app.sendEvent(
                    lbl,
                    QMouseEvent(
                        QEvent.Type.MouseMove,
                        prefix_pt,
                        prefix_pt,
                        Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                self.assertEqual(lbl.cursor().shape(), Qt.CursorShape.ArrowCursor)

                app.sendEvent(
                    lbl,
                    QMouseEvent(
                        QEvent.Type.MouseMove,
                        near_nick_pt,
                        near_nick_pt,
                        Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                    ),
                )
                self.assertEqual(lbl.cursor().shape(), Qt.CursorShape.BitmapCursor)

                app.sendEvent(lbl, QEvent(QEvent.Type.Leave))
                self.assertEqual(lbl.cursor().shape(), Qt.CursorShape.ArrowCursor)

                with patch.object(win, slot_name) as mock_open:
                    app.sendEvent(
                        lbl,
                        QMouseEvent(
                            QEvent.Type.MouseButtonRelease,
                            prefix_pt,
                            prefix_pt,
                            Qt.MouseButton.LeftButton,
                            Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier,
                        ),
                    )
                    mock_open.assert_not_called()

                    lbl.linkActivated.emit(href)
                    mock_open.assert_called_once()
                    app.sendEvent(
                        lbl,
                        QMouseEvent(
                            QEvent.Type.MouseButtonRelease,
                            near_nick_pt,
                            near_nick_pt,
                            Qt.MouseButton.LeftButton,
                            Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier,
                        ),
                    )
                    self.assertEqual(mock_open.call_count, 2)

            # 3) Opening easter eggs is non-modal (does not block MainWindow) and reuses existing window per nick
            win._open_blaite_easter_egg()
            win._open_dedproger_easter_egg()
            win._open_alexxa_easter_egg()
            eggs = getattr(win, "_easter_egg_dialogs", {})
            self.assertEqual(set(eggs.keys()), {"blaite", "dedproger", "alexxa"})
            first_alexxa = eggs["alexxa"]
            for egg in eggs.values():
                self.assertFalse(egg.isModal())
                self.assertEqual(egg.windowModality(), Qt.WindowModality.NonModal)
                self.assertTrue(egg.isVisible())
            win._open_alexxa_easter_egg()
            self.assertIs(eggs["alexxa"], first_alexxa)
            for egg in list(eggs.values()):
                egg.close()
            app.processEvents()
        finally:
            win.close()
            win.deleteLater()

    def test_llama_idle_timeout_does_not_kill_active_request(self) -> None:
        mgr = llama_tts._Qwen3ServerManager()
        mgr._active_user_requests = 1
        with (
            patch.object(mgr, "_is_qwen3_selected_in_config", return_value=False),
            patch.object(mgr, "stop") as mock_stop,
            patch.object(mgr, "_reset_idle_timer") as mock_reset,
        ):
            mgr._on_idle_timeout()
            mock_stop.assert_not_called()
            mock_reset.assert_called_once()

    def test_main_window_always_opens_with_default_size(self) -> None:
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow, calculate_default_window_width

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        base_get = config.get

        def _fake_get(key, default=None):
            if key == "main_window_width":
                return 987
            if key == "main_window_height":
                return 512
            if key in ("main_window_x", "main_window_y"):
                return None
            return base_get(key, default)

        with patch.object(config, "get", side_effect=_fake_get), patch.object(config, "update") as mock_update:
            win = MainWindow()
            try:
                screen_obj = QGuiApplication.primaryScreen()
                if screen_obj is not None:
                    avail_geo = screen_obj.availableGeometry()
                    screen_w = int(screen_obj.geometry().width() or avail_geo.width())
                    expected_w = min(calculate_default_window_width(screen_w), max(540, avail_geo.width() - 24))
                    expected_h = min(740, max(380, avail_geo.height() - 48))
                else:
                    expected_w = calculate_default_window_width(1920)
                    expected_h = 740

                self.assertEqual(win.width(), expected_w)
                self.assertEqual(win.height(), expected_h)
                self.assertEqual(win.ov_txt_op_slider.minimum(), 0)
                self.assertEqual(win.obs_txt_op_slider.minimum(), 0)

                win.resize(900, 500)
                mock_update.reset_mock()
                win._save_main_window_geometry()
                mock_update.assert_called_once()
                saved_payload = mock_update.call_args[0][0]
                self.assertEqual(saved_payload["main_window_width"], 0)
                self.assertEqual(saved_payload["main_window_height"], 0)
                self.assertIn("main_window_x", saved_payload)
                self.assertIn("main_window_y", saved_payload)
            finally:
                win.close()
                win.deleteLater()

    def test_main_window_history_updates_on_speak_and_page_switch(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        recents: list[str] = ["Стартова фраза"]
        base_get = config.get

        def _fake_get(key, default=None):
            if key == "recent_phrases":
                return list(recents)
            return base_get(key, default)

        def _fake_add_recent(text: str):
            clean = text.strip()
            if clean in recents:
                recents.remove(clean)
            recents.insert(0, clean)
            return list(recents)

        with (
            patch.object(config, "get", side_effect=_fake_get),
            patch.object(config, "add_recent_phrase", side_effect=_fake_add_recent),
            patch.object(tts_manager._queue, "put") as mock_put,
        ):
            win = MainWindow()
            try:
                self.assertEqual(win.history_list.count(), 1)

                tts_manager.speak("Друга фраза з тесту")
                app.processEvents()
                mock_put.assert_called_once()
                self.assertEqual(win.history_list.count(), 2)
                self.assertEqual(win.history_list.item(0).data(0x0100), "Друга фраза з тесту")

                recents.insert(0, "Оновлено ззовні")
                win.switch_page(1)
                self.assertEqual(win.history_list.count(), 3)
                self.assertEqual(win.history_list.item(0).data(0x0100), "Оновлено ззовні")
            finally:
                win.close()
                win.deleteLater()

    def test_live_ui_language_switch_and_sidebar_language_switch(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.i18n import get_ui_language, set_ui_language
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        orig_ui = get_ui_language()
        orig_data = dict(config._data)
        state = {"ui_language": "uk", "app_language": "uk", "first_run_lang_checked": True}
        base_get = config.get

        def _fake_get(k, d=None):
            if k in state:
                return state[k]
            return base_get(k, d)

        def _fake_set(k, v):
            state[k] = v

        def _fake_update(d, **_kw):
            state.update(d)

        try:
            set_ui_language("uk")
            with (
                patch.object(config, "get", side_effect=_fake_get),
                patch.object(config, "set", side_effect=_fake_set),
                patch.object(config, "update", side_effect=_fake_update),
                patch.object(config, "schedule_save", lambda *a, **k: None),
                patch.object(config, "save", lambda *a, **k: None),
                patch("ui.main_window.obs_server.broadcast_style"),
                patch.object(tts_manager, "schedule_smart_warmup"),
            ):
                win = MainWindow()
                try:
                    uk_title = win.windowTitle()
                    win.switch_page(5)
                    en_idx = win.ui_lang_combo.findData("en")
                    self.assertGreaterEqual(en_idx, 0)
                    win.ui_lang_combo.setCurrentIndex(en_idx)
                    app.processEvents()
                    app.processEvents()

                    self.assertEqual(get_ui_language(), "en")
                    self.assertEqual(state["ui_language"], "en")
                    self.assertNotEqual(win.windowTitle(), uk_title)
                    self.assertEqual(win.ui_lang_combo.currentData(), "en")
                    self.assertEqual(win.pages.currentIndex(), 5)

                    de_idx = win.sidebar_lang_combo.findData("de")
                    self.assertGreaterEqual(de_idx, 0)
                    win.sidebar_lang_combo.setCurrentIndex(de_idx)
                    app.processEvents()
                    self.assertEqual(state["app_language"], "de")
                    self.assertEqual(get_ui_language(), "en")
                finally:
                    win.close()
                    win.deleteLater()
                    app.processEvents()
        finally:
            config._data = orig_data
            set_ui_language(orig_ui)

    def test_custom_clone_samples_sorted_first(self) -> None:
        from core.tts.specs import get_samples_for_engine

        with tempfile.TemporaryDirectory() as tmp:
            samples_root = Path(tmp) / "samples"
            lang_dir = samples_root / "clone_voices" / "uk"
            lang_dir.mkdir(parents=True)
            (lang_dir / "anna_f.ogg").write_bytes(b"a")
            (lang_dir / "ivan_m.ogg").write_bytes(b"i")
            custom_file = lang_dir / "zeta_custom.wav"
            custom_file.write_bytes(b"z")

            custom_map = {"clone_voices": [{"path": str(custom_file), "lang": "uk"}]}

            def _fake_get(k, d=None):
                if k == "app_language":
                    return "uk"
                if k == "voice_gender_filter":
                    return "both"
                if k == "custom_clone_samples":
                    return custom_map
                return d

            with (
                patch("core.tts_manager.SAMPLES_DIR", samples_root),
                patch("core.tts_manager.config.get", side_effect=_fake_get),
            ):
                both = get_samples_for_engine("omnivoice", lang="uk", gender="both")
                self.assertEqual([s["name"] for s in both], ["Zeta Custom", "Anna F", "Ivan M"])
                self.assertEqual(both[0]["is_custom"], "1")

                fem = get_samples_for_engine("omnivoice", lang="uk", gender="female")
                self.assertEqual([s["name"] for s in fem], ["Zeta Custom", "Anna F"])

                male = get_samples_for_engine("omnivoice", lang="uk", gender="male")
                self.assertEqual([s["name"] for s in male], ["Zeta Custom", "Ivan M"])

            # Custom sample with same filename as bundled voice must not be shadowed
            alt_dir = Path(tmp) / "user_samples" / "clone_voices" / "uk"
            alt_dir.mkdir(parents=True)
            same_name_custom = alt_dir / "anna_f.ogg"
            same_name_custom.write_bytes(b"custom_anna")
            custom_map_dup = {"clone_voices": [{"path": str(same_name_custom), "lang": "uk"}]}

            def _fake_get_dup(k, d=None):
                if k == "app_language":
                    return "uk"
                if k == "voice_gender_filter":
                    return "both"
                if k == "custom_clone_samples":
                    return custom_map_dup
                return d

            with (
                patch("core.tts_manager.SAMPLES_DIR", samples_root),
                patch("core.tts_manager.config.get", side_effect=_fake_get_dup),
            ):
                both_dup = get_samples_for_engine("omnivoice", lang="uk", gender="both")
                self.assertEqual(both_dup[0]["is_custom"], "1")
                self.assertEqual(Path(both_dup[0]["path"]).resolve(), same_name_custom.resolve())
                self.assertEqual(sum(1 for s in both_dup if s["file_name"] == "anna_f.ogg"), 2)

            # Removing active custom sample also clears omnivoice_ref_text and omnivoice_ref_text_path
            from core.tts.specs import remove_custom_clone_sample

            state = {
                "custom_clone_samples": {"clone_voices": [{"path": str(custom_file), "lang": "uk"}]},
                "omnivoice_ref_path": str(custom_file),
                "omnivoice_ref_text": "cached ref transcript",
                "omnivoice_ref_text_path": str(custom_file),
                "qwen3_tts_ref_path": str(custom_file),
            }

            with (
                patch("core.tts_manager.SAMPLES_DIR", samples_root),
                patch("core.tts_manager.config.get", side_effect=lambda k, d=None: state.get(k, d)),
                patch("core.tts_manager.config.set", side_effect=lambda k, v: state.__setitem__(k, v)),
                patch("core.tts_manager.config.update", side_effect=lambda d: state.update(d)),
            ):
                remove_custom_clone_sample("qwen3_tts", str(custom_file))
                self.assertEqual(state["omnivoice_ref_path"], "")
                self.assertEqual(state["omnivoice_ref_text"], "")
                self.assertEqual(state["omnivoice_ref_text_path"], "")
                self.assertEqual(state["qwen3_tts_ref_path"], "")


if __name__ == "__main__":
    unittest.main()
