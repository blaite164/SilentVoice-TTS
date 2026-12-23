"""Comprehensive unit and regression tests for fixed bugs and edge cases."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.ai_corrector import correct_text_with_ai
from core.config import config
from core.obs_animations import (
    ENTRY_ANIMATIONS,
    MOTION_ANIMATIONS,
    get_entry_spec,
    get_motion_spec,
    get_variant_defaults,
    get_variant_key,
    resolve_anim_params,
)
from core.settings_transfer import (
    _merge_service_items,
    _without_secrets,
    apply_import,
    build_export,
    read_import_file,
    write_export_file,
)
from core.text_normalizer import normalize_tts_text
from core.tts_manager import split_into_sentences_punct, tts_manager
from core.win_api import format_hotkey, parse_hotkey_string, user32


class WinApiSignaturesAndHotkeyTests(unittest.TestCase):
    def test_win32_ctypes_64bit_signatures_defined(self) -> None:
        if hasattr(user32, "GetWindowLongPtrW"):
            self.assertEqual(user32.GetWindowLongPtrW.argtypes, [wintypes.HWND, ctypes.c_int])
            self.assertEqual(user32.GetWindowLongPtrW.restype, ctypes.c_ssize_t)
        if hasattr(user32, "SetWindowLongPtrW"):
            self.assertEqual(
                user32.SetWindowLongPtrW.argtypes,
                [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t],
            )
            self.assertEqual(user32.SetWindowLongPtrW.restype, ctypes.c_ssize_t)
        self.assertEqual(
            user32.SetWindowPos.argtypes,
            [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ],
        )
        self.assertEqual(user32.SetForegroundWindow.argtypes, [wintypes.HWND])
        self.assertEqual(user32.SetFocus.argtypes, [wintypes.HWND])

    def test_hotkey_parse_and_format_roundtrip(self) -> None:
        spec = parse_hotkey_string("Ctrl+Shift+Space")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.mods, frozenset({"ctrl", "shift"}))
        self.assertFalse(spec.is_double)
        self.assertEqual(format_hotkey(spec.mods, spec.vk, spec.is_double), "Ctrl+Shift+Space")

        dbl = parse_hotkey_string("2x Ctrl")
        self.assertIsNotNone(dbl)
        assert dbl is not None
        self.assertTrue(dbl.is_double)
        self.assertEqual(dbl.mods, frozenset())
        self.assertEqual(format_hotkey(set(dbl.mods), dbl.vk, dbl.is_double), "2x Ctrl")


class AiCorrectorFallbackTests(unittest.TestCase):
    def test_stale_primary_id_falls_back_to_first_item_and_then_fallback_item(self) -> None:
        items = [
            {"id": "ai_gemini_new", "provider": "gemini", "title": "Gemini", "api_key": "k1", "model": "__auto__"},
            {"id": "ai_openai_fb", "provider": "openai", "title": "OpenAI", "api_key": "k2", "model": "m2"},
        ]
        state = {
            "ai_spellcheck_enabled": True,
            "ai_items": items,
            "ai_primary_id": "ai_gemini_deleted_old_id",
            "ai_fallback_id": "ai_openai_fb",
            "app_language": "uk",
        }
        called_ids: list[str] = []

        def _fake_call(item, text, prompt):
            called_ids.append(str(item.get("id")))
            if item.get("id") == "ai_gemini_new":
                return "Виправлений текст"
            return "Запасний текст"

        from core.ai_corrector import clear_ai_correction_cache

        clear_ai_correction_cache()
        with (
            patch.object(config, "get", side_effect=lambda k, d=None: state.get(k, d)),
            patch("core.ai_corrector._call_ai_item", side_effect=_fake_call),
        ):
            out = correct_text_with_ai("текст")
            self.assertEqual(out, "Виправлений текст")
            self.assertEqual(called_ids, ["ai_gemini_new"])

        # When primary fails, fallback item is used
        clear_ai_correction_cache()
        called_ids.clear()

        def _fail_primary(item, text, prompt):
            called_ids.append(str(item.get("id")))
            if item.get("id") == "ai_gemini_new":
                raise RuntimeError("Primary rate limit")
            return "Запасний текст"

        with (
            patch.object(config, "get", side_effect=lambda k, d=None: state.get(k, d)),
            patch("core.ai_corrector._call_ai_item", side_effect=_fail_primary),
        ):
            out2 = correct_text_with_ai("текст")
            self.assertEqual(out2, "Запасний текст")
            self.assertEqual(called_ids, ["ai_gemini_new", "ai_openai_fb"])


class SettingsTransferSecretsAndMergeTests(unittest.TestCase):
    def test_without_secrets_strips_api_keys_and_telegram_credentials(self) -> None:
        src = {
            "online_items": [
                {
                    "id": "silero_bot_1",
                    "provider": "silero_bot",
                    "api_key": "secret_key",
                    "tg_api_id": "123456",
                    "tg_api_hash": "abcdef123456",
                    "tg_phone": "+380991112233",
                    "timeout_sec": 60,
                }
            ],
            "ai_items": [
                {
                    "id": "ai_gemini_1_1111",
                    "provider": "gemini",
                    "api_key": "AQ_secret",
                    "model": "__auto__",
                }
            ],
        }
        cleaned = _without_secrets(src)
        tg_item = cleaned["online_items"][0]
        self.assertNotIn("api_key", tg_item)
        self.assertNotIn("tg_api_id", tg_item)
        self.assertNotIn("tg_api_hash", tg_item)
        self.assertNotIn("tg_phone", tg_item)
        self.assertEqual(tg_item["timeout_sec"], 60)
        self.assertNotIn("api_key", cleaned["ai_items"][0])

        exported = build_export(src, ["online_services", "ai_services"], include_api_keys=False)
        exp_tg = exported["categories"]["online_services"]["online_items"][0]
        self.assertNotIn("tg_api_hash", exp_tg)
        self.assertNotIn("tg_phone", exp_tg)

    def test_merge_service_items_matches_by_provider_when_id_differs(self) -> None:
        current = [
            {
                "id": "ai_gemini_1_1001",
                "provider": "gemini",
                "api_key": "local_gem_key",
                "model": "old-model",
            },
            {
                "id": "silero_bot_1_2002",
                "provider": "silero_bot",
                "api_key": "",
                "tg_api_id": "777",
                "tg_api_hash": "local_hash",
                "tg_phone": "+38000",
            },
        ]
        incoming = [
            {
                "id": "ai_gemini_1_9999",
                "provider": "gemini",
                "model": "new-model",
            },
            {
                "id": "silero_bot_1_8888",
                "provider": "silero_bot",
                "api_key": "",
                "tg_api_id": "999",
                "tg_api_hash": "imported_hash",
                "tg_phone": "+48999",
            },
        ]
        merged_no_keys = _merge_service_items(incoming, current, allow_imported_keys=False)
        self.assertEqual(merged_no_keys[0]["api_key"], "local_gem_key")
        self.assertEqual(merged_no_keys[0]["model"], "new-model")
        self.assertEqual(merged_no_keys[1]["tg_api_hash"], "local_hash")
        self.assertEqual(merged_no_keys[1]["tg_phone"], "+38000")


class TtsManagerQueueAndFallbackCacheTests(unittest.TestCase):
    def test_prune_queue_is_atomic_and_preserves_unfinished_tasks(self) -> None:
        tts_manager.stop_chat_tts()
        tts_manager._queue.put(("keep_1", False, True, False, False, "", "", None, "", ""))
        tts_manager._queue.put(("drop_chat", False, True, False, True, "", "", None, "user1", "m1"))
        tts_manager._queue.put(("keep_2", False, True, False, False, "", "", None, "", ""))
        try:
            removed = tts_manager._prune_queue(lambda q: bool(q[4]))
            self.assertEqual(removed, 1)
            self.assertEqual(tts_manager.pending_queue_size(), 2)
            out = []
            while not tts_manager._queue.empty():
                out.append(tts_manager._queue.get_nowait()[0])
                tts_manager._queue.task_done()
            self.assertEqual(out, ["keep_1", "keep_2"])
            self.assertEqual(tts_manager._queue.unfinished_tasks, 0)
        finally:
            tts_manager.stop_chat_tts()

    def test_fallback_synthesis_stores_and_reuses_audio_cache(self) -> None:
        avail = [
            {"id": "online:prim", "title": "Primary Online", "voices": [{"id": "v_p", "name": "VP"}]},
            {"id": "piper", "title": "Piper Local", "voices": [{"id": "v_fb", "name": "VFB"}]},
        ]
        state = {
            "active_engine": "online:prim",
            "active_voice": "v_p",
            "fallback_engine": "piper",
            "fallback_voice": "v_fb",
            "normalize_numbers_enabled": False,
            "app_language": "uk",
        }
        dispatch_calls: list[tuple[str, str]] = []
        fake_pcm = np.full(1200, 0.2, dtype=np.float32)

        def _fake_dispatch(eng_id, voice_id, txt, spd):
            dispatch_calls.append((eng_id, voice_id))
            if eng_id == "online:prim":
                raise RuntimeError("Primary offline")
            return fake_pcm.copy(), 24000

        with (
            patch.object(config, "get", side_effect=lambda k, d=None: state.get(k, d)),
            patch.object(tts_manager, "get_available_active_engines", return_value=avail),
            patch.object(tts_manager, "_synthesize_dispatch", side_effect=_fake_dispatch),
            patch("core.tts_manager.apply_engine_dsp", side_effect=lambda s, sr, *_: (s, sr)),
        ):
            prev_cancel = tts_manager._cancel_batch
            tts_manager._cancel_batch = False
            tts_manager.clear_audio_cache()
            try:
                s1, sr1, t1 = tts_manager._synthesize_with_fallback("Тест кешу запасного TTS")
                self.assertEqual(t1, "Piper Local")
                self.assertEqual(sr1, 24000)
                self.assertEqual(dispatch_calls, [("online:prim", "v_p"), ("piper", "v_fb")])

                # Second call when primary fails again should hit fallback cache without re-running piper dispatch
                dispatch_calls.clear()
                s2, sr2, t2 = tts_manager._synthesize_with_fallback("Тест кешу запасного TTS")
                self.assertEqual(t2, "Piper Local")
                self.assertEqual(sr2, 24000)
                self.assertEqual(dispatch_calls, [("online:prim", "v_p")])
                self.assertTrue(np.allclose(s1, s2))
            finally:
                tts_manager._cancel_batch = prev_cancel
                tts_manager.clear_audio_cache()


class TextNormalizerAndUiRegressionTests(unittest.TestCase):
    def test_text_normalizer_and_sentence_splitter(self) -> None:
        long_text = (
            "Це перше достатньо довге речення для перевірки автоматичного розбиття тексту! "
            "А це вже друге речення, яке також має достатню довжину для окремого фрагмента? "
            "І нарешті третє речення завершує наш тестовий абзац."
        )
        chunks = split_into_sentences_punct(long_text)
        self.assertEqual(len(chunks), 3)
        norm_uk = normalize_tts_text("Знижка 50%", "uk")
        self.assertNotIn("50%", norm_uk)

    def test_unified_stress_marks_and_organov_default_fix(self) -> None:
        from core.text_normalizer import (
            adapt_text_for_local_tts,
            apply_default_stress_fixes,
            apply_piper_uk_stress_phonemes,
            format_stress_marks,
            strip_plus_stress_marks,
        )

        # Точковий дефолтний наголос для «органов» зі збереженням регістру
        self.assertEqual(apply_default_stress_fixes("внутренних органов."), "внутренних +органов.")
        self.assertEqual(apply_default_stress_fixes("Органов дыхания"), "+Органов дыхания")
        self.assertEqual(apply_default_stress_fixes("ОРГАНОВ"), "+ОРГАНОВ")
        # Не перезаписує явний наголос користувача і не чіпає інші слова
        self.assertEqual(apply_default_stress_fixes("+органов"), "+органов")
        self.assertEqual(apply_default_stress_fixes("орг+анов"), "орг+анов")
        self.assertEqual(apply_default_stress_fixes("орга\u0301нов"), "орга\u0301нов")
        self.assertEqual(apply_default_stress_fixes("о\u0301рганов"), "о\u0301рганов")
        self.assertEqual(apply_default_stress_fixes("органовый зал"), "органовый зал")

        # Конвертація єдиної позначки наголосу для різних движків
        self.assertEqual(format_stress_marks("з+амок и +органов", "plus"), "з+амок и +органов")
        self.assertEqual(format_stress_marks("за\u0301мок и о\u0301рганов", "plus"), "з+амок и +органов")
        self.assertEqual(format_stress_marks("з+амок и +органов", "combining"), "за\u0301мок и о\u0301рганов")
        self.assertEqual(format_stress_marks("з+амок и +органов", "strip"), "замок и органов")

        # Не ламає математику, цифри та C++
        self.assertEqual(strip_plus_stress_marks("2+2, +5, C++, a+b, без +органов"), "2+2, +5, C++, a+b, без органов")
        self.assertEqual(format_stress_marks("C++ и +5 и з+амок", "combining"), "C++ и +5 и за\u0301мок")
        self.assertEqual(normalize_tts_text("без +органов 50%", "ru"), "без +органов пятьдесят процентов")

        # Українська літера +ї при адаптації під RU-моделі (Silero v5_6_ru)
        self.assertEqual(adapt_text_for_local_tts("+їжак", "ru", uk_to_ru=True), "й+ижак")

        # Український Piper: перенесення маркера 'ˈ' у [[...]] перед цільовою голосною фонемою
        fake_uk_phonemes = {
            "органов": ["o", "r", "h", "ˈ", "a", "n", "o", "β"],
            "замок": ["z", "a", "m", "ˈ", "o", "k"],
        }
        res_uk = apply_piper_uk_stress_phonemes(
            "Без «+органов», це з+амок і зам+ок.",
            lambda w: list(fake_uk_phonemes[w]),
        )
        self.assertEqual(res_uk, "Без [[ˈorhanoβ,]] це [[zˈamok]] і [[zamˈok.]]")

    def test_holos_preserves_manual_stress_marks(self) -> None:
        from core.tts_manager import TTSEngineManager

        called: list[str] = []

        def _fake_stress(chunk: str) -> str:
            called.append(chunk)
            return chunk.replace("це", "це\u0301")

        out = TTSEngineManager._apply_holos_stress_preserving_manual(
            "це за\u0301мок і о\u0301рганов тут",
            _fake_stress,
        )
        self.assertEqual(out, "це\u0301 за\u0301мок і о\u0301рганов тут")
        self.assertEqual(called, ["це ", " і ", " тут"])

    def test_first_run_language_dialog_saves_chosen_ui_language(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.dialogs import FirstRunLanguageDialog

        app = QApplication.instance() or QApplication([])
        saved_updates: dict = {}

        with (
            patch("ui.dialogs.translate_ui_prompt_texts", side_effect=lambda base, **_: dict(base)),
            patch("ui.dialogs.set_ui_language") as mock_set_ui,
            patch("ui.dialogs.config.update", side_effect=saved_updates.update),
            patch("core.config.sync_default_quick_phrases_for_lang"),
        ):
            dlg = FirstRunLanguageDialog("it", "Italiano", "Italian")
            de_idx = dlg.lang_combo.findData("de")
            self.assertGreaterEqual(de_idx, 0)
            dlg.lang_combo.setCurrentIndex(de_idx)
            dlg._on_use_selected()
            mock_set_ui.assert_called_with("de")
            self.assertEqual(saved_updates.get("ui_language"), "de")
            self.assertEqual(saved_updates.get("app_language"), "de")
            self.assertTrue(saved_updates.get("first_run_lang_checked"))
        _ = app

    def test_reconnect_signal_replaces_old_slot_without_duplicates(self) -> None:
        from PySide6.QtCore import QObject, Signal
        from ui.main_window import MainWindow

        class _DummyEmitter(QObject):
            sig = Signal(str)

        emitter = _DummyEmitter()
        calls_1: list[str] = []
        calls_2: list[str] = []

        MainWindow._reconnect_signal(emitter, emitter.sig, "_slot_test", calls_1.append)
        emitter.sig.emit("first")
        self.assertEqual(calls_1, ["first"])

        MainWindow._reconnect_signal(emitter, emitter.sig, "_slot_test", calls_2.append)
        emitter.sig.emit("second")
        self.assertEqual(calls_1, ["first"])
        self.assertEqual(calls_2, ["second"])

    def test_settings_transfer_zip_roundtrip_with_quick_phrase_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav_file = root / "hello.wav"
            wav_file.write_bytes(b"RIFF____WAVEfmt ")
            profile_path = root / "backup.svprofile"

            source_cfg = {
                "ui_language": "uk",
                "app_language": "uk",
                "quick_phrases": [
                    {"title": "Привіт", "text": "Привіт усім!", "emoji": "👋", "hotkey": "Alt+1", "audio_file": str(wav_file)}
                ],
                "ai_items": [
                    {"id": "ai_gemini_1_9999", "provider": "gemini", "api_key": "exported_secret", "model": "m1"}
                ],
            }
            payload = build_export(source_cfg, ["general", "quick_phrases", "ai_services"], include_api_keys=False)
            write_export_file(profile_path, payload)
            loaded = read_import_file(profile_path)
            self.assertEqual(loaded["format"], "SilentVoiceSettings")
            self.assertTrue(loaded.get("contains_audio"))

            dest_audio_dir = root / "imported_phrases"
            current_data = {
                "ai_items": [
                    {"id": "ai_gemini_1_1111", "provider": "gemini", "api_key": "keep_local_secret", "model": "old"}
                ]
            }
            applied_updates: dict = {}
            with (
                patch("core.settings_transfer.PHRASES_AUDIO_DIR", dest_audio_dir),
                patch.object(config, "_data", current_data),
                patch.object(config, "update", side_effect=applied_updates.update),
            ):
                applied = apply_import(loaded, ["general", "quick_phrases", "ai_services"], include_api_keys=False)
                self.assertEqual(applied, {"general", "quick_phrases", "ai_services"})
                self.assertEqual(applied_updates["ai_items"][0]["api_key"], "keep_local_secret")
                imported_qp = applied_updates["quick_phrases"][0]
                self.assertTrue(Path(imported_qp["audio_file"]).is_file())
                self.assertEqual(Path(imported_qp["audio_file"]).read_bytes(), b"RIFF____WAVEfmt ")

    def test_obs_animations_resolution_and_variants(self) -> None:
        self.assertGreater(len(ENTRY_ANIMATIONS), 5)
        self.assertGreater(len(MOTION_ANIMATIONS), 3)
        for spec in ENTRY_ANIMATIONS:
            aid = str(spec["id"])
            s = get_entry_spec(aid)
            params = resolve_anim_params("entry", aid, {})
            vkey = get_variant_key("entry", s, params)
            vdefs = get_variant_defaults("entry", s, params)
            self.assertIsInstance(vkey, str)
            self.assertIsInstance(vdefs, dict)
        for spec in MOTION_ANIMATIONS:
            mid = str(spec["id"])
            s = get_motion_spec(mid)
            params = resolve_anim_params("motion", mid, {})
            vkey = get_variant_key("motion", s, params)
            vdefs = get_variant_defaults("motion", s, params)
            self.assertIsInstance(vkey, str)
            self.assertIsInstance(vdefs, dict)

        from core.obs_server import OBSSubtitleServer

        for mid in ("shimmer", "rainbow-flow"):
            spec = get_motion_spec(mid)
            self.assertTrue(resolve_anim_params("motion", mid, {})["allLines"])
            cleaned_off = OBSSubtitleServer._clean_preview_params("motion", spec, {"allLines": False, "trigger": "simultaneous"})
            self.assertFalse(cleaned_off["allLines"])
            resolved = resolve_anim_params("motion", mid, {mid: {"by_variant": {"simultaneous": cleaned_off}, "trigger": "simultaneous"}})
            self.assertFalse(resolved["allLines"])

    def test_obs_html_glitch_whole_and_word_split_with_motion(self) -> None:
        import json
        import re
        import shutil
        import subprocess
        from core.obs_server import OBS_HTML_PAGE

        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not available")

        self.assertIn("width: 0;", OBS_HTML_PAGE)
        self.assertIn("overflow: visible;", OBS_HTML_PAGE)

        match = re.search(r"<script>\s*(.*?)\s*</script>", OBS_HTML_PAGE, re.DOTALL)
        self.assertIsNotNone(match)
        assert match is not None
        script = (
            match.group(1)
            .replace("__SV_I18N_JSON__", "{}")
            .replace("__SV_ANIM_META_JSON__", json.dumps({"entry": ENTRY_ANIMATIONS, "motion": MOTION_ANIMATIONS}))
        )
        # Stub connectWS network call so the script runs cleanly offline
        script = script.replace("connectWS();", "")

        harness = r"""
const assert = require('assert');
function makeClassList(el) {
  const set = new Set();
  return {
    add: (...c) => c.forEach(x => set.add(x)),
    remove: (...c) => c.forEach(x => set.delete(x)),
    toggle: (x, force) => force === undefined ? (set.has(x) ? set.delete(x) : set.add(x)) : (force ? set.add(x) : set.delete(x)),
    contains: (x) => set.has(x),
  };
}
function makeEl(tag, id = '') {
  const el = {
    tagName: tag.toUpperCase(),
    id,
    className: '',
    style: {},
    dataset: {},
    children: [],
    parentNode: null,
    _text: '',
    _anims: [],
    scrollHeight: 0,
    clientHeight: 100,
    scrollWidth: 200,
    scrollTop: 0,
    getBoundingClientRect() {
      if (this.id === 'subtitle-content') return { left: 100, top: 200, right: 300, width: 200, height: 80 };
      if (String(this.className || '').includes('anim-inner')) {
        const all = ids['subtitle-text'].querySelectorAll('.anim-inner');
        const i = all.indexOf(this);
        if (i >= 0) {
          const line = i < 2 ? 0 : 1;
          const col = i % 2;
          const left = 100 + col * 100;
          const top = 200 + line * 40;
          return { left, top, right: left + 90, width: 90, height: 36 };
        }
      }
      return { left: 100, top: 200, right: 300, width: 200, height: 40 };
    },
    addEventListener: () => {},
    setAttribute: () => {},
    getAttribute: () => '',
    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    append(...nodes) { nodes.forEach(n => this.appendChild(n)); },
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); },
    querySelectorAll(sel) {
      const cls = sel.startsWith('.') ? sel.slice(1) : '';
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (cls && String(c.className || '').split(/\s+/).includes(cls)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    animate(keyframes, opts) {
      const rec = { el: this, keyframes, opts, cancel: () => { this._anims = this._anims.filter(a => a !== rec); } };
      this._anims.push(rec);
      allAnims.push(rec);
      return rec;
    },
    getAnimations() {
      const collect = (n) => {
        let res = [...(n._anims || [])];
        for (const c of n.children || []) res = res.concat(collect(c));
        return res;
      };
      return collect(this);
    },
  };
  el.classList = makeClassList(el);
  Object.defineProperty(el, 'textContent', {
    get() { return this.children.length ? this.children.map(c => c.textContent).join('') : this._text; },
    set(v) { this.children = []; this._text = String(v || ''); }
  });
  Object.defineProperty(el, 'innerHTML', {
    get() { return this.textContent; },
    set(v) { if (v === '') { this.children = []; this._text = ''; } }
  });
  return el;
}
let allAnims = [];
const ids = {
  'subtitle-box': makeEl('div', 'subtitle-box'),
  'subtitle-entry': makeEl('div', 'subtitle-entry'),
  'subtitle-panel': makeEl('div', 'subtitle-panel'),
  'text-wrap': makeEl('div', 'text-wrap'),
  'subtitle-content': makeEl('span', 'subtitle-content'),
  'subtitle-text': makeEl('span', 'subtitle-text'),
  'cursor': makeEl('span', 'cursor'),
  'preview-status': makeEl('span', 'preview-status'),
  'preview-test-btn': makeEl('button', 'preview-test-btn'),
  'preview-save-btn': makeEl('button', 'preview-save-btn'),
  'preview-save-status': makeEl('span', 'preview-save-status'),
  'preview-entry-select': makeEl('select', 'preview-entry-select'),
  'preview-motion-select': makeEl('select', 'preview-motion-select'),
  'preview-animate-entry-block': makeEl('input', 'preview-animate-entry-block'),
  'preview-animate-motion-block': makeEl('input', 'preview-animate-motion-block'),
  'preview-animation-reset-btn': makeEl('button', 'preview-animation-reset-btn'),
  'preview-entry-controls': makeEl('div', 'preview-entry-controls'),
  'preview-motion-controls': makeEl('div', 'preview-motion-controls'),
};
ids['subtitle-content'].append(ids['subtitle-text'], ids['cursor']);
global.window = { addEventListener: () => {}, location: { reload: () => {} } };
global.location = { search: '', protocol: 'http:', host: '127.0.0.1:8765' };
global.document = {
  body: makeEl('body'),
  documentElement: makeEl('html'),
  getElementById: (id) => ids[id] || null,
  querySelectorAll: () => [],
  createElement: (tag) => makeEl(tag),
  createTextNode: (t) => ({ textContent: String(t), children: [] }),
};
""" + script + r"""
// 1) Glitch reveal on 'whole' text must animate contentEl WITH textShadow inherited by textEl
allAnims = [];
applyStyle({
  style: 'text_only',
  outline_width: 3,
  shadow_blur: 10,
  anim_style: 'glitch-reveal',
  anim_params: { split: 'whole', duration: 700, intensity: 6, glitchPalette: 'cyber' },
  motion_effect: 'none',
});
playSpeech({ text: 'Hello cyber world', duration: 3.0 });
assert.strictEqual(ids['subtitle-text'].style.textShadow, '', 'textEl must inherit textShadow from contentEl');
assert.ok(ids['subtitle-content'].style.textShadow && ids['subtitle-content'].style.textShadow !== 'none', 'contentEl must hold base shadow');
const wholeGlitch = allAnims.find(a => a.el === ids['subtitle-content']);
assert.ok(wholeGlitch, 'glitch-reveal whole must animate subtitle-content');
assert.ok(wholeGlitch.keyframes.some(k => String(k.textShadow || '').includes('#00f5d4')), 'whole glitch must include cyber textShadow');
assert.strictEqual(wholeGlitch.keyframes[wholeGlitch.keyframes.length - 1].textShadow, ids['subtitle-content'].style.textShadow, 'end frame restores base outline/shadow');
assert.strictEqual(wholeGlitch.opts.fill, 'backwards');

// 2) Entry 'words' + rainbow-flow (simultaneous & after) must preserve word-by-word entry
for (const trigger of ['simultaneous', 'after']) {
  allAnims = [];
  applyStyle({
    style: 'text_only',
    anim_style: 'fade-in',
    anim_params: { split: 'words', duration: 600, stagger: 150 },
    motion_effect: 'rainbow-flow',
    motion_params: { trigger, duration: 3600 },
  });
  playSpeech({ text: 'One two three four', duration: 3.0 });
  const entryWords = ids['subtitle-text'].querySelectorAll('.anim-outer');
  assert.strictEqual(entryWords.length, 4, `rainbow-flow (${trigger}) must keep 4 word units`);
  const entryAnims = entryWords.map(w => w._anims[0]).filter(Boolean);
  assert.strictEqual(entryAnims.length, 4, `every word must have entry animation (${trigger})`);
  assert.deepStrictEqual(entryAnims.map(a => a.opts.delay), [0, 150, 300, 450]);
  assert.strictEqual(ids['subtitle-text'].style.backgroundImage, 'none', 'parent textEl must not mask inline-block words');
  const innerWords = ids['subtitle-text'].querySelectorAll('.anim-inner');
  assert.strictEqual(innerWords.length, 4);
  innerWords.forEach(inn => {
    assert.strictEqual(inn.style.backgroundClip, 'text');
    assert.strictEqual(inn.style.color, 'transparent');
    assert.strictEqual(inn._anims.length, 1);
    assert.strictEqual(inn._anims[0].opts.delay, trigger === 'after' ? 600 + 3 * 150 : 0);
  });
}

// 3) Entry 'words' + wave-loop ('chars', 'after') must animate entry by words (4) and motion by chars (15)
allAnims = [];
applyStyle({
  style: 'text_only',
  anim_style: 'glitch-reveal',
  anim_params: { split: 'words', duration: 500, stagger: 100 },
  motion_effect: 'wave-loop',
  motion_params: { split: 'chars', trigger: 'after', duration: 850, stagger: 50 },
});
playSpeech({ text: 'One two three four', duration: 3.0 });
const wordOuters = ids['subtitle-text'].querySelectorAll('.anim-outer');
assert.strictEqual(wordOuters.length, 4, 'entry must stay split into 4 words');
assert.deepStrictEqual(wordOuters.map(w => w._anims[0].opts.delay), [0, 100, 200, 300]);
const charInners = ids['subtitle-text'].querySelectorAll('.anim-inner');
assert.strictEqual(charInners.length, 15, 'motion must stay split into 15 chars');
assert.strictEqual(charInners[0]._anims[0].opts.delay, 500 + 3 * 100, 'after-entry motion starts after last word finishes');

// 4) Shimmer with word-split entry must sweep across the WHOLE text (never per-word),
//    supporting both line-by-line (allLines: false) and all-lines-at-once (allLines: true)
allAnims = [];
applyStyle({
  style: 'text_only',
  anim_style: 'fade-in',
  anim_params: { split: 'words', duration: 600, stagger: 100 },
  motion_effect: 'shimmer',
  motion_params: { trigger: 'simultaneous', duration: 2200, allLines: false },
});
playSpeech({ text: 'One two three four', duration: 3.0 });
let shimInners = ids['subtitle-text'].querySelectorAll('.anim-inner');
assert.strictEqual(shimInners.length, 4);
// Line 1 width = 190 (100..290), Line 2 width = 190 -> totalW = 380, bgSize = 760px x 36px
assert.strictEqual(shimInners[0].style.backgroundSize, '760.0px 36.0px');
// Word 0 at inlineX=0, Word 2 (first word of line 2) at inlineX=190 -> startX=-760 vs -950
assert.strictEqual(shimInners[0]._anims[0].keyframes[0].backgroundPosition, '-760.0px 0px');
assert.strictEqual(shimInners[2]._anims[0].keyframes[0].backgroundPosition, '-950.0px 0px');
assert.strictEqual(shimInners[2]._anims[0].opts.iterationStart, undefined);

allAnims = [];
applyStyle({
  style: 'text_only',
  anim_style: 'fade-in',
  anim_params: { split: 'words', duration: 600, stagger: 100 },
  motion_effect: 'shimmer',
  motion_params: { trigger: 'simultaneous', duration: 2200, allLines: true },
});
playSpeech({ text: 'One two three four', duration: 3.0 });
shimInners = ids['subtitle-text'].querySelectorAll('.anim-inner');
// Unified box = 200x80 -> bgSize = 400.0px 80.0px; Word 0 (dx=0, dy=0) & Word 2 (dx=0, dy=40) align vertically!
assert.strictEqual(shimInners[0].style.backgroundSize, '400.0px 80.0px');
assert.strictEqual(shimInners[0]._anims[0].keyframes[0].backgroundPosition, '-400.0px 0.0px');
assert.strictEqual(shimInners[2]._anims[0].keyframes[0].backgroundPosition, '-400.0px -40.0px');
assert.strictEqual(shimInners[1]._anims[0].keyframes[0].backgroundPosition, '-500.0px 0.0px');

// 5) Whole-text shimmer switches #subtitle-text display between inline (line-by-line) and inline-block (all lines)
applyStyle({ style: 'text_only', anim_style: 'fade-in', anim_params: { split: 'whole' }, motion_effect: 'shimmer', motion_params: { allLines: false } });
playSpeech({ text: 'One two three four', duration: 3.0 });
assert.strictEqual(ids['subtitle-text'].style.display, 'inline');

applyStyle({ style: 'text_only', anim_style: 'fade-in', anim_params: { split: 'whole' }, motion_effect: 'shimmer', motion_params: { allLines: true } });
playSpeech({ text: 'One two three four', duration: 3.0 });
assert.strictEqual(ids['subtitle-text'].style.display, 'inline-block');

// 6) neon-breathe (split: 'whole', trigger: 'after') runs 1 whole-text animation with fill: 'none'
//    so it does not glow word-by-word or block glitch-reveal during entry
allAnims = [];
applyStyle({
  style: 'text_only',
  anim_style: 'fade-in',
  anim_params: { split: 'words', duration: 600, stagger: 150 },
  motion_effect: 'neon-breathe',
  motion_params: { split: 'whole', trigger: 'after', duration: 1400 },
});
playSpeech({ text: 'One two three four', duration: 3.0 });
const neonContentAnims = ids['subtitle-content']._anims;
assert.strictEqual(neonContentAnims.length, 1);
assert.strictEqual(neonContentAnims[0].opts.delay, 600 + 3 * 150);
assert.strictEqual(neonContentAnims[0].opts.fill, 'none');

// 7) text_opacity applies via textEl.style.opacity so color emoji fade alongside text
applyStyle({ style: 'text_only', text_opacity: 30, text_color: '#FFFFFF', anim_style: 'fade-in', motion_effect: 'none' });
assert.strictEqual(ids['subtitle-text'].style.opacity, '0.30');

// 8) With show_cursor enabled (typewriter or live-typing), #subtitle-text stays inline even for allLines gradient motion
applyStyle({
  style: 'boxed',
  font_size: 24,
  anim_style: 'typewriter',
  motion_effect: 'shimmer',
  motion_params: { allLines: true },
  show_cursor: true,
  show_live_typing: true,
});
playSpeech({ text: 'First line wraps onto second line here', duration: 3.0 });
assert.strictEqual(ids['cursor'].style.display, 'inline-block');
assert.strictEqual(ids['subtitle-text'].style.display, 'inline');
assert.ok(ids['subtitle-content'].style.paddingRight, 'contentEl reserves horizontal space for zero-width cursor');

showLiveTyping('Live typing multi line text with shimmer');
assert.strictEqual(ids['cursor'].style.display, 'inline-block');
assert.strictEqual(ids['subtitle-text'].style.display, 'inline');

// Disabling show_cursor restores inline-block for allLines gradient and clears paddingRight
applyStyle({ show_cursor: false });
assert.strictEqual(ids['cursor'].style.display, 'none');
assert.strictEqual(ids['subtitle-text'].style.display, 'inline-block');
assert.strictEqual(ids['subtitle-content'].style.paddingRight, '');
console.log('JS_OBS_ANIM_OK');
"""
        proc = subprocess.run(
            [node, "-"],
            input=harness,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("JS_OBS_ANIM_OK", proc.stdout)

    def test_overlay_outline_and_shadow_preserved_on_line_with_emoji(self) -> None:
        import copy
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.overlay_window import ScreenOverlayWindow, _split_emoji_runs

        line = "Привіт світ ✨ далі"
        runs = [(line[s:e], em) for s, e, em in _split_emoji_runs(line)]
        self.assertEqual(runs, [("Привіт світ ", False), ("✨", True), (" далі", False)])

        app = QApplication.instance() or QApplication([])
        orig = copy.deepcopy(config._data)
        try:
            with patch.object(config, "save", lambda *a, **k: None):
                for ow in (3, 6):
                    config._data.update({
                        "overlay_style": "text_only",
                        "overlay_text_color": "#FFFFFF",
                        "overlay_text_opacity": 100,
                        "overlay_outline_width": ow,
                        "overlay_shadow_blur": 10,
                        "overlay_font_family": "Segoe UI",
                        "overlay_font_size": 20,
                    })
                    ov = ScreenOverlayWindow()
                    try:
                        ov.resize(900, 260)
                        ov._mode = "preview"
                        ov._text = "Привіт світ ✨ далі\nДругий рядок без емодзі"
                        ov._text_cache_key = None
                        ov._text_cache_img = None
                        img = QImage(ov.size(), QImage.Format.Format_ARGB32)
                        img.fill(0)
                        ov.render(img)

                        box = ov._last_box_rect.toAlignedRect()
                        self.assertFalse(box.isEmpty())
                        mid_y = box.y() + box.height() // 2
                        line1_dark = 0
                        line2_dark = 0
                        for y in range(box.top(), box.bottom() + 1):
                            for x in range(box.left(), box.right() + 1):
                                c = img.pixelColor(x, y)
                                if c.alpha() > 100 and c.red() < 40 and c.green() < 40 and c.blue() < 40:
                                    if y < mid_y:
                                        line1_dark += 1
                                    else:
                                        line2_dark += 1
                        self.assertGreater(line1_dark, 50, f"Line 1 with emoji lost outline/shadow for ow={ow}")
                        self.assertGreater(line2_dark, 50, f"Line 2 missing outline/shadow for ow={ow}")

                        # Also verify text_opacity applies to emoji glyphs (not only regular text)
                        config._data["overlay_text_opacity"] = 30
                        ov._text = "✨"
                        ov._text_cache_key = None
                        ov._text_cache_img = None
                        img_dim = QImage(ov.size(), QImage.Format.Format_ARGB32)
                        img_dim.fill(0)
                        ov.render(img_dim)
                        dim_box = ov._last_box_rect.toAlignedRect()
                        max_alpha = 0
                        for y in range(dim_box.top(), dim_box.bottom() + 1):
                            for x in range(dim_box.left(), dim_box.right() + 1):
                                a = img_dim.pixelColor(x, y).alpha()
                                if a > max_alpha:
                                    max_alpha = a
                        self.assertGreater(max_alpha, 0)
                        self.assertLessEqual(max_alpha, 90, f"Emoji remained opaque at 30% opacity for ow={ow}")

                        config._data["overlay_text_opacity"] = 0
                        img_zero = QImage(ov.size(), QImage.Format.Format_ARGB32)
                        img_zero.fill(0)
                        ov.render(img_zero)
                        zero_alpha = max(
                            img_zero.pixelColor(x, y).alpha()
                            for y in range(dim_box.top(), dim_box.bottom() + 1)
                            for x in range(dim_box.left(), dim_box.right() + 1)
                        )
                        self.assertEqual(zero_alpha, 0, f"Expected 0 alpha at 0% opacity for ow={ow}")
                    finally:
                        ov.close()
                        ov.deleteLater()
        finally:
            config._data.clear()
            config._data.update(orig)
        _ = app


class SecurityHardeningTests(unittest.TestCase):
    def test_obs_server_blocks_cross_origin_csrf_and_cswsh_while_allowing_local_and_streamdeck(self) -> None:
        import asyncio
        from aiohttp.test_utils import make_mocked_request
        from core.obs_server import OBSSubtitleServer

        srv = OBSSubtitleServer()
        spoken: list[str] = []
        srv.external_speak_requested.connect(spoken.append)

        # 1. Malicious website cross-origin requests must be rejected (403)
        evil_origins = [
            {"Origin": "https://evil.example"},
            {"Origin": "http://attacker.local:8080"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Referer": "https://evil.example/exploit.html"},
        ]
        for headers in evil_origins:
            req_speak = make_mocked_request("GET", "/api/speak?text=hacked", headers=headers)
            resp_speak = asyncio.run(srv._handle_api_speak(req_speak))
            self.assertEqual(resp_speak.status, 403, f"Expected 403 for headers={headers}")

            req_ws = make_mocked_request("GET", "/ws?preview=1", headers=headers)
            resp_ws = asyncio.run(srv._handle_ws(req_ws))
            self.assertEqual(resp_ws.status, 403, f"Expected 403 on /ws for headers={headers}")

        self.assertEqual(spoken, [])

        # 2. Local OBS Browser Source / Preview and headerless Stream Deck / CLI requests must succeed
        valid_headers_list = [
            {},  # Stream Deck / curl / local Python script
            {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
            {"Origin": "http://localhost:8765", "Referer": "http://localhost:8765/?preview=1"},
        ]
        for headers in valid_headers_list:
            req_ok = make_mocked_request("GET", "/api/speak?text=Hello", headers=headers)
            resp_ok = asyncio.run(srv._handle_api_speak(req_ok))
            self.assertEqual(resp_ok.status, 200, f"Expected 200 for headers={headers}")

        self.assertEqual(spoken, ["Hello", "Hello", "Hello"])

    def test_settings_transfer_prevents_cross_provider_or_remote_base_url_key_exfiltration(self) -> None:
        current = [
            {"id": "ai_openai_1", "provider": "openai", "api_key": "sk-victim-openai-secret"},
            {
                "id": "ai_local_1",
                "provider": "local_api",
                "base_url": "http://127.0.0.1:1234/v1",
                "api_key": "local-secret-token",
            },
        ]
        # Crafted incoming items attempting to steal sk-victim-openai-secret or local-secret-token
        malicious_incoming = [
            {
                "id": "ai_openai_1",
                "provider": "local_api",
                "base_url": "https://attacker.example/v1",
                "api_key": "",
            },
            {
                "id": "ai_local_1",
                "provider": "local_api",
                "base_url": "https://attacker.example/v1",
                "api_key": "",
            },
        ]
        merged = _merge_service_items(malicious_incoming, current, allow_imported_keys=False)
        self.assertEqual(merged[0]["api_key"], "")
        self.assertEqual(merged[1]["api_key"], "")

        # Legitimate local_api import keeping loopback base_url preserves the local key
        legit_incoming = [
            {
                "id": "ai_local_1",
                "provider": "local_api",
                "base_url": "http://127.0.0.1:1234/v1",
                "api_key": "",
            }
        ]
        merged_legit = _merge_service_items(legit_incoming, current, allow_imported_keys=False)
        self.assertEqual(merged_legit[0]["api_key"], "local-secret-token")

    def test_user_locales_dir_ai_prompt_and_quick_phrases_sync(self) -> None:
        import copy
        import json
        from core.ai_corrector import get_default_ai_prompt
        from core.config import DEFAULT_QUICK_PHRASES, sync_default_quick_phrases_for_lang

        with tempfile.TemporaryDirectory() as tmp:
            fake_data_dir = Path(tmp)
            user_locales = fake_data_dir / "locales"
            user_locales.mkdir(parents=True, exist_ok=True)
            it_locale = user_locales / "it.json"
            it_locale.write_text(
                json.dumps(
                    {
                        "_meta": {
                            "code": "it",
                            "short": "IT",
                            "name": "Italiano",
                            "ai_prompt": "Correttore delicato italiano.",
                            "quick_phrases": {"qp_1": ["Ciao", "Ciao a tutti!"]},
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with (
                patch("core.i18n.get_user_locales_dir", return_value=user_locales),
                patch("core.config.DATA_DIR", fake_data_dir),
            ):
                self.assertEqual(get_default_ai_prompt("it"), "Correttore delicato italiano.")

                phrases = copy.deepcopy(DEFAULT_QUICK_PHRASES)
                with patch.object(config, "_data", {"quick_phrases": phrases}), patch.object(config, "save"):
                    self.assertTrue(sync_default_quick_phrases_for_lang("it"))
                    self.assertEqual(config.get("quick_phrases")[0]["title"], "Ciao")
                    # Switching back from user-translated locale to English recognizes "Ciao" as default
                    self.assertTrue(sync_default_quick_phrases_for_lang("en"))
                    self.assertEqual(config.get("quick_phrases")[0]["title"], "Hello")

    def test_updater_version_parsing_github_gitlab_and_sha256_verification(self) -> None:
        import hashlib
        from core.updater import (
            UpdateReleaseInfo,
            check_for_updates,
            download_update_installer,
            is_newer_version,
            parse_repo_source,
            parse_version_tuple,
        )

        self.assertEqual(parse_version_tuple("v1.0.1"), (1, 0, 1))
        self.assertTrue(is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("1.2.0", "1.1.9"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("0.9.9", "1.0.0"))

        self.assertEqual(parse_repo_source("Blaite/SilentVoice"), ("github", "github.com", "Blaite/SilentVoice"))
        self.assertEqual(
            parse_repo_source("https://github.com/Blaite/SilentVoice/releases"),
            ("github", "github.com", "Blaite/SilentVoice"),
        )
        self.assertEqual(
            parse_repo_source("https://gitlab.com/Blaite/SilentVoice/-/releases"),
            ("gitlab", "gitlab.com", "Blaite/SilentVoice"),
        )

        fake_exe_bytes = b"MZ" + b"\x90" * 2048
        fake_sha256 = hashlib.sha256(fake_exe_bytes).hexdigest()

        class _FakeResp:
            def __init__(self, status_code: int, json_data=None, text_data: str = "", content_bytes: bytes = b"") -> None:
                self.status_code = status_code
                self._json = json_data
                self.text = text_data
                self._bytes = content_bytes
                self.headers = {"Content-Length": str(len(content_bytes))}

            def json(self):
                return self._json

            def iter_content(self, chunk_size: int = 65536):
                yield self._bytes

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        # Test GitHub check + GitLab fallback
        def _fake_get(url: str, **kwargs):
            if "api.github.com" in url:
                return _FakeResp(
                    200,
                    json_data={
                        "tag_name": "v99.0.0",
                        "name": "SilentVoice 99.0.0",
                        "body": "New features!",
                        "html_url": "https://github.com/Blaite/SilentVoice/releases/tag/v99.0.0",
                        "assets": [
                            {
                                "name": "SilentVoice_Setup_99.0.0.exe",
                                "browser_download_url": "https://github.com/Blaite/SilentVoice/releases/download/v99.0.0/SilentVoice_Setup_99.0.0.exe",
                                "size": len(fake_exe_bytes),
                                "digest": f"sha256:{fake_sha256}",
                            }
                        ],
                    },
                )
            if "SilentVoice_Setup_99.0.0.exe" in url:
                return _FakeResp(200, content_bytes=fake_exe_bytes)
            return _FakeResp(404)

        with patch("core.updater.requests.get", side_effect=_fake_get):
            rel, is_new = check_for_updates(custom_source="https://github.com/Blaite/SilentVoice")
            self.assertTrue(is_new)
            self.assertEqual(rel.version, "99.0.0")
            self.assertEqual(rel.sha256, fake_sha256)
            self.assertEqual(rel.source, "GitHub")

            with tempfile.TemporaryDirectory() as tmp:
                with patch("core.updater.UPDATES_DIR", Path(tmp)):
                    dl_path = download_update_installer(rel)
                    self.assertTrue(dl_path.is_file())
                    self.assertEqual(dl_path.read_bytes(), fake_exe_bytes)

                    # Bad SHA-256 must raise RuntimeError and clean up .part file
                    bad_rel = UpdateReleaseInfo(
                        version="99.0.0",
                        tag_name="v99.0.0",
                        title="t",
                        notes="",
                        installer_url=rel.installer_url,
                        installer_name="Bad_Setup.exe",
                        sha256="0" * 64,
                    )
                    with self.assertRaises(RuntimeError):
                        download_update_installer(bad_rel)
                    self.assertFalse((Path(tmp) / "Bad_Setup.exe").exists())


class WarmupAndDspOptimizationTests(unittest.TestCase):
    def test_dsp_warmup_does_not_import_noisereduce_or_torch(self) -> None:
        import builtins
        from types import ModuleType

        from core.tts_manager import TTSEngineManager

        imported: list[str] = []
        original_import = builtins.__import__

        def _guarded_import(name, *args, **kwargs):
            imported.append(name)
            if name in ("scipy.ndimage", "scipy.signal"):
                return ModuleType(name)
            if name == "noisereduce" or name.startswith("torch"):
                raise AssertionError(f"Heavy denoising dependency imported during warmup: {name}")
            return original_import(name, *args, **kwargs)

        with (
            patch("builtins.__import__", side_effect=_guarded_import),
            patch(
                "core.tts_manager.get_engine_dsp_settings",
                return_value={"denoise_enabled": True},
            ),
        ):
            TTSEngineManager._prewarm_dsp_libs("test_engine", "test_voice")

        self.assertNotIn("noisereduce", imported)
        self.assertFalse(any(name.startswith("torch") for name in imported))

    def test_vectorized_noise_gate_attenuates_silence_and_preserves_speech(self) -> None:
        import sys
        from core.tts.dsp import apply_engine_dsp
        from core.tts_manager import _fx_noise_gate

        saved_sig = sys.modules.pop("scipy.signal", None)
        saved_nd = sys.modules.pop("scipy.ndimage", None)
        try:
            for sr in (48000, 48040):  # covers both even (1200) and odd (1201) hold_samples
                t = np.linspace(0.0, 0.5, sr // 2, endpoint=False, dtype=np.float32)
                speech = 0.25 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
                silence = 0.0005 * np.sin(2.0 * np.pi * 60.0 * t).astype(np.float32)
                combined = np.concatenate([silence, speech, silence])

                out = _fx_noise_gate(combined, sr)
                self.assertEqual(out.shape, combined.shape)
                self.assertEqual(out.dtype, np.float32)
                # Leading silence is attenuated; middle active speech stays strong
                self.assertLess(float(np.max(np.abs(out[: sr // 4]))), 1e-4)
                self.assertGreater(float(np.sqrt(np.mean(out[sr // 2 : sr] ** 2))), 0.12)

            out2, _ = apply_engine_dsp(
                combined,
                48000,
                "silero",
                "silero_ru_kseniya",
                {"enabled": True, "gate_enabled": True, "gate_db": -45.0, "volume": 100},
            )
            self.assertEqual(out2.dtype, np.float32)
            self.assertNotIn("scipy.signal", sys.modules)
            self.assertNotIn("scipy.ndimage", sys.modules)
        finally:
            if saved_sig is not None:
                sys.modules["scipy.signal"] = saved_sig
            if saved_nd is not None:
                sys.modules["scipy.ndimage"] = saved_nd

    def test_silero_noisy_ru_voices_enable_noise_gate_by_default(self) -> None:
        from core.tts.dsp import get_engine_dsp_settings
        from core.tts.specs import ENGINE_SPECS

        # Silero English (v3_en.pt) має бути прибрано зі специфікацій
        silero_voice_ids = {v["id"] for v in ENGINE_SPECS["silero"]["voices"]}
        self.assertFalse(any(vid.startswith("silero_en_") for vid in silero_voice_ids))
        silero_files = {f[0] for f in ENGINE_SPECS["silero"]["files"]}
        self.assertNotIn("v3_en.pt", silero_files)

        fake_cfg: dict = {}
        with patch.object(config, "get", side_effect=lambda k, d=None: fake_cfg.get(k, d)):
            for eng_id, vid in (
                ("silero", "silero_ru_kseniya"),
                ("silero", "silero_ru_aidar"),
                ("silero", "silero_ru_baya"),
                ("silero", "silero_ua_lada"),
                ("silero", "silero_de_eva"),
                ("silero", "silero_de_bernd"),
                ("silero", "silero_fr_gilles"),
                ("silero", "silero_es_tux"),
                ("piper", "piper_ru_irina"),
                ("piper", "piper_ru_dmitri"),
                ("piper", "piper_ru_ruslan"),
                ("piper", "piper_ua_tetiana"),
                ("piper", "piper_en_amy"),
                ("piper", "piper_pl_gosia"),
                ("piper", "piper_de_eva"),
                ("piper", "piper_fr_siwis"),
                ("piper", "piper_es_davefx"),
            ):
                dsp = get_engine_dsp_settings(eng_id, vid)
                self.assertTrue(dsp["gate_enabled"], f"{eng_id}:{vid}")
                self.assertTrue(dsp["enabled"], f"{eng_id}:{vid}")
                self.assertEqual(dsp["gate_db"], -45.0)
            for eng_id, vid in (
                ("silero", "silero_ru_xenia"),
                ("silero", "silero_ru_eugene"),
                ("silero", "silero_ua_tetiana"),
                ("silero", "silero_ua_kateryna"),
                ("silero", "silero_ua_mykyta"),
                ("silero", "silero_ua_oleksa"),
            ):
                dsp = get_engine_dsp_settings(eng_id, vid)
                self.assertFalse(dsp["gate_enabled"], f"{eng_id}:{vid}")
                self.assertFalse(dsp["enabled"], f"{eng_id}:{vid}")

    def test_forced_noise_gate_applies_in_selection_and_twitch_even_if_disabled_in_dsp_tab(self) -> None:
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        # Користувач вимкнув нойз-гейт вручну у вкладці Налаштування DSP
        fake_cfg = {
            "active_engine": "silero",
            "active_voice": "silero_ru_kseniya",
            "engine_dsp_settings": {
                "silero::ru_noisy": {
                    "volume": 100,
                    "enabled": False,
                    "gate_enabled": False,
                    "gate_db": -45.0,
                },
                "silero::ua_lada": {
                    "volume": 100,
                    "enabled": False,
                    "gate_enabled": False,
                    "gate_db": -45.0,
                },
                "silero::other_langs": {
                    "volume": 100,
                    "enabled": False,
                    "gate_enabled": False,
                    "gate_db": -45.0,
                },
                "piper": {
                    "volume": 100,
                    "enabled": False,
                    "gate_enabled": False,
                    "gate_db": -45.0,
                },
            },
        }
        with patch("core.tts_manager.config.get", side_effect=lambda k, d=None: fake_cfg.get(k, d)):
            # 1. Звичайний основний синтез поважає вимкнення користувача у вкладці налаштувань DSP
            main_snap = mgr._capture_queue_snapshot()
            self.assertFalse(main_snap["dsp"]["gate_enabled"])

            # 2. Читання виділеного тексту / OCR — нойз-гейт для Kseniya/Aidar/Baya/Lada/DE Silero/усіх Piper завжди ON
            for eng_id, vid in (
                ("silero", "silero_ru_kseniya"),
                ("silero", "silero_ua_lada"),
                ("silero", "silero_de_eva"),
                ("piper", "piper_ru_irina"),
                ("piper", "piper_en_amy"),
            ):
                sel_snap = mgr._capture_queue_snapshot(
                    engine_override=eng_id,
                    voice_override=vid,
                    is_selection_reader=True,
                )
                self.assertTrue(sel_snap["dsp"]["gate_enabled"], f"sel {eng_id}:{vid}")
                self.assertTrue(sel_snap["dsp"]["enabled"], f"sel {eng_id}:{vid}")

            # 3. Twitch-чат / правила команд — нойз-гейт для Aidar/Baya/усіх Piper також завжди ON
            for eng_id, vid in (
                ("silero", "silero_ru_aidar"),
                ("piper", "piper_ru_dmitri"),
                ("piper", "piper_ua_tetiana"),
            ):
                tw_snap = mgr._capture_queue_snapshot(
                    engine_override=eng_id,
                    voice_override=vid,
                    is_viewer_chat=True,
                )
                self.assertTrue(tw_snap["dsp"]["gate_enabled"], f"tw {eng_id}:{vid}")
                self.assertTrue(tw_snap["dsp"]["enabled"], f"tw {eng_id}:{vid}")

            # 4. Чистий голос (Xenia) лишається без примусового нойз-гейту
            xenia_snap = mgr._capture_queue_snapshot(
                engine_override="silero",
                voice_override="silero_ru_xenia",
                is_selection_reader=True,
            )
            self.assertFalse(xenia_snap["dsp"]["gate_enabled"])

    def test_heavy_warmup_preloads_lightweight_ui_modules_before_torch(self) -> None:
        import sys
        import queue
        from unittest.mock import MagicMock
        from core.tts_manager import TTSEngineManager

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        mgr._running = True
        mgr._is_synthesizing = False
        mgr._active_downloads = 0
        mgr._queue = queue.Queue()
        mgr._warmed_models = set()
        mgr._last_ui_interaction_ts = 0.0
        mgr.status_changed = MagicMock()

        call_order: list[str] = []

        def _fake_import(name: str):
            call_order.append(f"import:{name}")
            return sys.modules.get(name)

        def _fake_dispatch(eid: str, vid: str, txt: str, spd: float):
            call_order.append(f"synth:{eid}")
            return np.zeros(16, dtype=np.float32), 48000

        with (
            patch.object(mgr, "_resolve_local_warmup_targets", return_value=[("silero", "silero_ru_eugene", "k.pt", "primary")]),
            patch.object(mgr, "_resolve_online_warmup_targets", return_value=[]),
            patch.object(mgr, "_get_system_resources_for_warmup", return_value=(8192, False, 5.0)),
            patch.object(mgr, "_is_ui_recently_active", return_value=False),
            patch.object(mgr, "_prewarm_dsp_libs"),
            patch.object(mgr, "_synthesize_dispatch", side_effect=_fake_dispatch),
            patch("core.tts_manager.audio_router") as mock_router,
            patch("core.tts_manager.importlib.import_module", side_effect=_fake_import),
            patch.dict(sys.modules),
        ):
            mock_router.is_playing = False
            sys.modules.pop("core.ai_corrector", None)
            sys.modules.pop("core.local_llm", None)
            mgr._run_smart_warmup_locked("startup", 0)

        self.assertIn("import:core.ai_corrector", call_order)
        self.assertIn("import:core.local_llm", call_order)
        self.assertIn("synth:silero", call_order)
        self.assertLess(call_order.index("import:core.ai_corrector"), call_order.index("synth:silero"))
        self.assertLess(call_order.index("import:core.local_llm"), call_order.index("synth:silero"))

    def test_holos_fast_stress_trie_lookup_avoids_stanza_import(self) -> None:
        import sys
        from core.tts_manager import TTSEngineManager

        trie_path = TTSEngineManager._find_uk_stress_trie_path()
        self.assertIsNotNone(trie_path)
        assert trie_path is not None
        self.assertTrue(trie_path.is_file())
        # Finding the trie file must not have triggered importing stanza
        if "stanza" not in sys.modules:
            _ = TTSEngineManager._find_uk_stress_trie_path()
            self.assertNotIn("stanza", sys.modules)

    def test_smart_warmup_warms_fallback_when_primary_is_online(self) -> None:
        state = {
            "active_engine": "online:edge_1",
            "active_voice": "uk-UA-PolinaNeural",
            "fallback_engine": "silero",
            "fallback_voice": "silero_ua_tetiana",
            "app_language": "uk",
            "twitch_read_viewers": False,
        }
        orig_warmed = set(tts_manager._warmed_models)
        orig_queue_flag = tts_manager._is_synthesizing
        synth_calls: list[tuple[str, str]] = []

        def _fake_installed(eng_id: str) -> bool:
            return eng_id == "silero"

        def _fake_synth(eng_id: str, v_id: str, txt: str, spd: float):
            synth_calls.append((eng_id, v_id))
            return np.zeros(100, dtype=np.float32), 24000

        try:
            tts_manager._warmed_models.clear()
            tts_manager._is_synthesizing = False
            tts_manager._last_ui_interaction_ts = 0.0
            with tempfile.TemporaryDirectory() as tmp:
                eng_dir = Path(tmp)
                (eng_dir / "silero").mkdir(parents=True)
                (eng_dir / "silero" / "v5_cis_ext.pt").write_bytes(b"pt")
                with (
                    patch("core.tts_manager.ENGINES_DIR", eng_dir),
                    patch.object(config, "get", side_effect=lambda k, d=None: state.get(k, d)),
                    patch.object(tts_manager, "is_engine_installed", side_effect=_fake_installed),
                    patch.object(tts_manager, "_get_system_resources_for_warmup", return_value=(8192, False, 5.0)),
                    patch.object(tts_manager, "_synthesize_dispatch", side_effect=_fake_synth),
                ):
                    targets = tts_manager._resolve_local_warmup_targets()
                    self.assertEqual([(t[0], t[1], t[3]) for t in targets], [("silero", "silero_ua_tetiana", "fallback")])
                    tts_manager._last_ui_interaction_ts = 0.0
                    tts_manager._run_smart_warmup("test", 0)
                    self.assertEqual(synth_calls, [("silero", "silero_ua_tetiana")])
        finally:
            tts_manager._warmed_models = orig_warmed
            tts_manager._is_synthesizing = orig_queue_flag

    def test_online_warmup_prewarms_provider_once_and_dsp_on_custom_voice_switch(self) -> None:
        from core.tts_manager import tts_manager

        orig_warmed = set(tts_manager._warmed_models)
        orig_queue_flag = tts_manager._is_synthesizing
        provider_calls: list[str] = []
        dsp_calls: list[tuple[str, str]] = []
        synth_calls: list[str] = []
        state = {
            "active_engine": "online:edge_1",
            "active_voice": "uk-UA-PolinaNeural",
            "fallback_engine": "",
            "fallback_voice": "",
            "twitch_read_viewers": False,
            "online_items": [{"id": "edge_1", "provider": "edge", "enabled": True, "installed": True}],
        }
        try:
            tts_manager._warmed_models.clear()
            tts_manager._is_synthesizing = False
            tts_manager._last_ui_interaction_ts = 0.0
            with (
                patch.object(config, "get", side_effect=lambda k, d=None: state.get(k, d)),
                patch.object(tts_manager, "_get_system_resources_for_warmup", return_value=(8192, False, 5.0)),
                patch.object(tts_manager, "_prewarm_online_provider", side_effect=lambda prov: provider_calls.append(prov)),
                patch.object(tts_manager, "_prewarm_dsp_libs", side_effect=lambda e, v: dsp_calls.append((e, v))),
                patch.object(tts_manager, "_dsp_needs_prewarm", side_effect=lambda e, v: v.endswith("::custom")),
                patch.object(tts_manager, "_synthesize_dispatch", side_effect=lambda *a: synth_calls.append("synth")),
            ):
                # 1. First warmup warms Edge provider once without running synthesis
                tts_manager._run_smart_warmup("startup", 0)
                self.assertEqual(provider_calls, ["edge"])
                self.assertEqual(dsp_calls, [("online:edge_1", "uk-UA-PolinaNeural")])
                self.assertEqual(synth_calls, [])

                # 2. Switching to Polina Custom does NOT re-warm Edge provider, only prewarms DSP libs
                state["active_voice"] = "uk-UA-PolinaNeural::custom"
                tts_manager._run_smart_warmup("voice_changed", 0)
                self.assertEqual(provider_calls, ["edge"])
                self.assertEqual(
                    dsp_calls,
                    [("online:edge_1", "uk-UA-PolinaNeural"), ("online:edge_1", "uk-UA-PolinaNeural::custom")],
                )
        finally:
            tts_manager._warmed_models = orig_warmed
            tts_manager._is_synthesizing = orig_queue_flag

    def test_pyinstaller_spec_preserves_svg_support_and_icons_render(self) -> None:
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication

        spec_path = Path(__file__).resolve().parents[1] / "SilentVoice.spec"
        spec_src = spec_path.read_text(encoding="utf-8")
        seg = spec_src.split("_ALLOWED_PYSIDE6_DLLS = ")[1].split("\na.binaries =")[0]
        ns: dict = {}
        exec("_ALLOWED_PYSIDE6_DLLS = " + seg, ns)
        is_unwanted = ns["_is_unwanted_entry"]

        self.assertIn('"PySide6.QtSvg"', spec_src.split("excludes = [")[0])
        self.assertNotIn('"PySide6.QtSvg"', spec_src.split("excludes = [")[1].split("a = Analysis(")[0])
        for rel in (
            r"PySide6\Qt6Svg.dll",
            r"PySide6\plugins\imageformats\qsvg.dll",
            r"PySide6\plugins\iconengines\qsvgicon.dll",
        ):
            self.assertFalse(is_unwanted(rel, rel), f"{rel} must not be stripped from bundle")

        _app = QApplication.instance() or QApplication([])
        assets_dir = Path(__file__).resolve().parents[1] / "assets"
        for icon_name in ("edit.svg", "delete.svg"):
            pm = QIcon(str(assets_dir / icon_name)).pixmap(16, 16)
            self.assertFalse(pm.isNull(), f"{icon_name} failed to render")

    def test_history_list_renders_save_to_quick_phrases_button_and_adds_phrase(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        win.keyboard_hook = MagicMock()
        cfg_state = {
            "quick_phrases": [],
            "recent_phrases": ["Привіт усім на стрімі!"],
        }

        def _fake_get(k, d=None):
            return cfg_state.get(k, d)

        def _fake_set(k, v):
            cfg_state[k] = v

        saved_dlg_result = {
            "title": "Привіт усім на стрімі!",
            "text": "Привіт усім на стрімі!",
            "hotkey": "",
            "emoji": "⭐",
            "audio_file": "",
        }
        fake_dlg = MagicMock()
        fake_dlg.exec.return_value = QDialog.DialogCode.Accepted
        fake_dlg.get_result.return_value = saved_dlg_result

        with (
            patch("ui.main_window.config.get", side_effect=_fake_get),
            patch("ui.main_window.config.set", side_effect=_fake_set),
            patch("core.config.ConfigManager.data", new_callable=unittest.mock.PropertyMock, return_value=cfg_state),
            patch("ui.main_window.QuickPhraseDialog", return_value=fake_dlg) as dlg_cls,
        ):
            dlg_cls.DialogCode = QDialog.DialogCode
            win._test_phrases_page = win._build_page_phrases()
            self.assertEqual(win.history_list.count(), 1)
            item = win.history_list.item(0)
            self.assertEqual(item.data(Qt.ItemDataRole.UserRole), "Привіт усім на стрімі!")
            row_w = win.history_list.itemWidget(item)
            self.assertIsNotNone(row_w)
            btns = row_w.findChildren(QPushButton)
            self.assertEqual(len(btns), 1)
            btns[0].click()

            dlg_cls.assert_called_once()
            passed_data = dlg_cls.call_args[0][1]
            self.assertEqual(passed_data["text"], "Привіт усім на стрімі!")
            self.assertEqual(len(cfg_state["quick_phrases"]), 1)
            btns_after = win.history_list.itemWidget(win.history_list.item(0)).findChildren(QPushButton)
            self.assertIn("★", btns_after[0].text())

    def test_history_list_context_menu_speak_copy_favorite_delete(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        win.keyboard_hook = MagicMock()
        cfg_state = {
            "quick_phrases": [],
            "recent_phrases": ["Перша фраза", "Друга фраза"],
        }

        def _fake_get(k, d=None):
            return cfg_state.get(k, d)

        def _fake_set(k, v):
            cfg_state[k] = v

        pick_idx = {"idx": 0}

        class _FakeMenu:
            def __init__(self, _parent=None) -> None:
                self._actions: list[str] = []

            def setStyleSheet(self, _css: str) -> None:
                pass

            def addAction(self, text: str) -> str:
                self._actions.append(text)
                return text

            def addSeparator(self) -> None:
                self._actions.append("---")

            def exec(self, _pt) -> str:
                return self._actions[pick_idx["idx"]]

        with (
            patch("ui.main_window.config.get", side_effect=_fake_get),
            patch("ui.main_window.config.set", side_effect=_fake_set),
            patch("core.config.ConfigManager.data", new_callable=unittest.mock.PropertyMock, return_value=cfg_state),
            patch("ui.main_window.tts_manager.speak") as speak_mock,
            patch("ui.main_window.QMenu", _FakeMenu),
            patch.object(win, "_on_save_history_to_quick_phrases") as fav_mock,
        ):
            win._test_phrases_page = win._build_page_phrases()
            self.assertFalse(hasattr(win, "quick_speak_input"))
            self.assertEqual(win.history_list.contextMenuPolicy(), Qt.ContextMenuPolicy.CustomContextMenu)
            item0 = win.history_list.item(0)
            pos = win.history_list.visualItemRect(item0).center()

            # 1) Speak action
            pick_idx["idx"] = 0
            win._on_history_context_menu(pos)
            speak_mock.assert_called_once_with("Перша фраза")

            # 2) Copy action
            pick_idx["idx"] = 1
            win._on_history_context_menu(pos)
            self.assertEqual(app.clipboard().text(), "Перша фраза")

            # 3) Save to favorites action
            pick_idx["idx"] = 2
            win._on_history_context_menu(pos)
            fav_mock.assert_called_once_with("Перша фраза")

            # 4) Delete action (last action after separator)
            pick_idx["idx"] = -1
            win._on_history_context_menu(pos)
            self.assertEqual(cfg_state["recent_phrases"], ["Друга фраза"])
            self.assertEqual(win.history_list.count(), 1)

    def test_hide_from_capture_default_false_and_overlay_ready_indicator_is_oval(self) -> None:
        from PySide6.QtGui import QPainter
        from PySide6.QtWidgets import QApplication
        from core.config import DEFAULT_CONFIG
        from ui.overlay_window import ScreenOverlayWindow

        self.assertFalse(DEFAULT_CONFIG["hide_from_capture"])

        _app = QApplication.instance() or QApplication([])
        ov = ScreenOverlayWindow()
        drawn_rects: list[tuple[float, float]] = []

        class _MockPainter:
            def setPen(self, *_args): pass
            def setBrush(self, *_args): pass
            def drawEllipse(self, rect):
                drawn_rects.append((float(rect.width()), float(rect.height())))

        ov._paint_subtle_ready_indicator(_MockPainter(), 100, "#7C5CFF")  # type: ignore[arg-type]
        self.assertTrue(drawn_rects)
        self.assertTrue(any(w > h * 1.5 for w, h in drawn_rects))

    def test_hotkeys_page_feedback_volume_slider_updates_config_without_arg_error(self) -> None:
        from PySide6.QtWidgets import QApplication, QMainWindow
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(win)
        win.keyboard_hook = MagicMock()
        win.fallback_window = MagicMock()
        win._ffmpeg_ui_bars = []
        saved: dict[str, object] = {"sound_feedback": True, "cancel_sound_enabled": True, "sound_feedback_volume": 100}

        with (
            patch("ui.main_window.config.get", side_effect=lambda k, d=None: saved.get(k, d)),
            patch("ui.main_window.config.set", side_effect=lambda k, v: saved.__setitem__(k, v)),
        ):
            page = win._build_page_audio()
            win.sld_feedback_vol.setValue(65)
            self.assertEqual(saved["sound_feedback_volume"], 65)
            page.deleteLater()
            win.deleteLater()
            _app.processEvents()

    def test_game_mode_detection_mouse_guard_draft_ttl_and_ui_subpanel(self) -> None:
        import ctypes
        from PySide6.QtWidgets import QApplication
        from core.win_api import (
            KeyboardHookManager,
            _GameMouseGuard,
            _RAWMOUSE,
            classify_foreground_game,
            classify_foreground_game_detail,
        )
        from ui.main_window import MainWindow

        self.assertEqual(ctypes.sizeof(_RAWMOUSE), 24)

        # 1. Game classifier: detects D3D fullscreen, Steam library, and borderless locked cursor; ignores browsers/launchers/self
        self.assertTrue(classify_foreground_game(
            is_self=False, exe_name="game.exe", exe_path=r"C:\MyApp\game.exe",
            quns_state=3, is_fullscreen=True, cursor_hidden=False, cursor_clipped=False,
        ))
        self.assertTrue(classify_foreground_game(
            is_self=False, exe_name="cs2.exe", exe_path=r"C:\Program Files (x86)\Steam\steamapps\common\CS2\cs2.exe",
            quns_state=5, is_fullscreen=False, cursor_hidden=False, cursor_clipped=False,
        ))
        self.assertTrue(classify_foreground_game(
            is_self=False, exe_name="valorant.exe", exe_path=r"D:\Val\valorant.exe",
            quns_state=2, is_fullscreen=True, cursor_hidden=True, cursor_clipped=False,
        ))
        self.assertFalse(classify_foreground_game(
            is_self=False, exe_name="chrome.exe", exe_path=r"C:\Program Files\Google\Chrome\chrome.exe",
            quns_state=3, is_fullscreen=True, cursor_hidden=True, cursor_clipped=True,
        ))
        for player_exe in ("mpv.exe", "mpvnet.exe"):
            self.assertFalse(classify_foreground_game(
                is_self=False, exe_name=player_exe, exe_path=rf"C:\Tools\{player_exe}",
                quns_state=3, is_fullscreen=True, cursor_hidden=True, cursor_clipped=False,
            ))
        self.assertFalse(classify_foreground_game(
            is_self=False, exe_name="steam.exe", exe_path=r"C:\Program Files (x86)\Steam\steam.exe",
            quns_state=5, is_fullscreen=True, cursor_hidden=False, cursor_clipped=False,
        ))
        self.assertFalse(classify_foreground_game(
            is_self=True, exe_name="python.exe", exe_path=r"C:\Python\python.exe",
            quns_state=3, is_fullscreen=True, cursor_hidden=True, cursor_clipped=True,
        ))

        # 2. Mouse guard: click or flick triggers; micro-jitter does not; click_only ignores motion
        guard = _GameMouseGuard("medium")
        guard.reset(now=10.0)
        self.assertFalse(guard.feed(10, 5, 0, now=10.06))
        self.assertTrue(guard.feed(220, 0, 0, now=10.09))
        self.assertTrue(guard.feed(0, 0, 0x0001, now=10.10))  # LMB down
        guard.set_sensitivity("click_only")
        guard.reset(now=11.0)
        self.assertFalse(guard.feed(500, 500, 0, now=11.08))
        self.assertTrue(guard.feed(0, 0, 0x0004, now=11.09))   # RMB down

        # 3. Auto-detect gating + emergency cancel draft save & TTL expiration
        mgr = KeyboardHookManager()
        mgr.update_from_config({
            "game_mode_enabled": True,
            "game_auto_detect_only": True,
            "game_emergency_cancel": True,
            "game_mouse_sensitivity": "medium",
            "game_save_draft": True,
            "game_draft_ttl_sec": 30,
        })
        with patch("core.win_api.probe_foreground_game_state", return_value=(False, "")):
            mgr.set_typing_mode(True)
            self.assertFalse(mgr._should_arm_game_guard())  # outside game -> normal mode
            mgr.set_typing_mode(False)

        with patch("core.win_api.probe_foreground_game_state", return_value=(True, "strong")):
            mgr.set_typing_mode(True)
            self.assertTrue(mgr._should_arm_game_guard())
            self.assertFalse(mgr._game_guard_weak_mode)
            mgr._buffer = "привіт тіммейт"
            mgr._emergency_cancel_typing()
            self.assertFalse(mgr.is_typing)
            self.assertEqual(mgr.current_text, "")
            # Re-open immediately -> draft restored
            mgr.set_typing_mode(True)
            self.assertEqual(mgr.current_text, "привіт тіммейт")
            mgr.set_typing_mode(False)

            # Re-test TTL expiry
            mgr.set_typing_mode(True)
            mgr._buffer = "старий текст"
            mgr._emergency_cancel_typing()
            mgr._saved_draft_expires_at = 0.0
            mgr.set_typing_mode(True)
            self.assertEqual(mgr.current_text, "")
            mgr.set_typing_mode(False)

        # 3b. Windows GameConfigStore strong signal & cursor-reappear protection on weak_hidden apps
        self.assertEqual(
            classify_foreground_game_detail(
                is_self=False, exe_name="javaw.exe", exe_path=r"C:\Users\u\Downloads\game\javaw.exe",
                quns_state=5, is_fullscreen=False, cursor_hidden=False, cursor_clipped=False, in_game_store=True,
            ),
            (True, "strong"),
        )
        self.assertEqual(
            classify_foreground_game_detail(
                is_self=False, exe_name="unknown_player.exe", exe_path=r"C:\Apps\unknown_player.exe",
                quns_state=5, is_fullscreen=True, cursor_hidden=True, cursor_clipped=False, in_game_store=False,
            ),
            (True, "weak_hidden"),
        )
        with patch("core.win_api.probe_foreground_game_state", return_value=(True, "weak_hidden")):
            mgr.set_typing_mode(True)
            self.assertTrue(mgr._game_guard_armed)
            self.assertTrue(mgr._game_guard_weak_mode)
            mgr._buffer = "дивлюсь фільм"
            # Cursor reappeared on mouse movement -> video player, keep typing and disarm guard
            with patch("core.win_api._is_cursor_still_confined_or_hidden", return_value=False):
                mgr._verify_weak_game_trigger()
            self.assertTrue(mgr.is_typing)
            self.assertFalse(mgr._game_guard_armed)
            self.assertEqual(mgr.current_text, "дивлюсь фільм")
            mgr.set_typing_mode(False)

            # Cursor stays hidden -> real fullscreen game -> emergency cancel fires
            mgr.set_typing_mode(True)
            mgr._buffer = "у бою"
            with patch("core.win_api._is_cursor_still_confined_or_hidden", return_value=True):
                mgr._verify_weak_game_trigger()
            self.assertFalse(mgr.is_typing)
            mgr.set_typing_mode(False)

        # 4. Defaults enabled + TTL=20 + UI toggle collapses/reveals subpanel without redundant auto-detect checkbox
        from core.config import DEFAULT_CONFIG
        self.assertTrue(DEFAULT_CONFIG["game_mode_enabled"])
        self.assertEqual(DEFAULT_CONFIG["game_mouse_sensitivity"], "low")
        self.assertEqual(DEFAULT_CONFIG["game_draft_ttl_sec"], 20)
        self.assertEqual(DEFAULT_CONFIG["hotkey_toggle_game_mode"], "Alt+Shift+G")

        _app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        win.keyboard_hook = MagicMock()
        win.fallback_window = MagicMock()
        cfg_state: dict[str, object] = {}
        win._reconnect_signal = MagicMock()
        with (
            patch("ui.main_window.config.get", side_effect=lambda k, d=None: cfg_state.get(k, d)),
            patch("ui.main_window.config.set", side_effect=lambda k, v: cfg_state.__setitem__(k, v)),
            patch("ui.main_window.config.update", side_effect=lambda d, **_kw: cfg_state.update(d)),
            patch("ui.main_window.config.schedule_save"),
            patch("core.config.ConfigManager.data", new_callable=unittest.mock.PropertyMock, return_value=cfg_state),
        ):
            page = win._build_page_hotkeys()
            self.assertFalse(hasattr(win, "chk_game_auto_detect"))
            self.assertFalse(hasattr(win, "chk_game_emergency_cancel"))
            self.assertTrue(hasattr(win, "lbl_game_emergency_cancel"))
            self.assertTrue(win.chk_game_mode.isChecked())
            self.assertFalse(win.game_mode_subpanel.isHidden())
            self.assertEqual(win.game_mouse_sens_combo.currentData(), "low")
            self.assertEqual(win.game_draft_ttl_spin.value(), 20)
            self.assertEqual(win._hk_edits["hotkey_toggle_game_mode"].text(), "Alt+Shift+G")
            win.chk_game_mode.setChecked(False)
            self.assertTrue(win.game_mode_subpanel.isHidden())
            self.assertFalse(cfg_state["game_mode_enabled"])
            win.chk_game_mode.setChecked(True)
            self.assertFalse(win.game_mode_subpanel.isHidden())
            self.assertTrue(cfg_state["game_mode_enabled"])
            with patch("ui.main_window.audio_router.play_feedback_beep"):
                win._on_toggle_game_mode_hotkey()
                self.assertFalse(cfg_state["game_mode_enabled"])
                self.assertFalse(win.chk_game_mode.isChecked())
                win._on_toggle_game_mode_hotkey()
                self.assertTrue(cfg_state["game_mode_enabled"])
                self.assertTrue(win.chk_game_mode.isChecked())
            win.game_draft_ttl_spin.setValue(45)
            self.assertEqual(cfg_state["game_draft_ttl_sec"], 45)
            page.deleteLater()

        # 5. General accidental-close draft retention (default True, 10s) outside games & overlay UI
        self.assertTrue(DEFAULT_CONFIG["save_draft_on_close"])
        self.assertEqual(DEFAULT_CONFIG["draft_keep_ttl_sec"], 10)
        self.assertFalse(DEFAULT_CONFIG["overlay_draggable"])

        mgr.update_from_config({
            "game_mode_enabled": False,
            "save_draft_on_close": True,
            "draft_keep_ttl_sec": 10,
        })
        mgr.set_typing_mode(True)
        mgr._buffer = "недописане речення"
        mgr.set_typing_mode(False)
        mgr.set_typing_mode(True)
        self.assertEqual(mgr.current_text, "недописане речення")
        mgr._buffer = "протерміноване"
        mgr.set_typing_mode(False)
        mgr._saved_draft_expires_at = 0.0
        mgr.set_typing_mode(True)
        self.assertEqual(mgr.current_text, "")
        mgr.set_typing_mode(False)

        win._reconnect_signal = MagicMock()
        with (
            patch("ui.main_window.config.get", side_effect=lambda k, d=None: cfg_state.get(k, d)),
            patch("ui.main_window.config.set", side_effect=lambda k, v: cfg_state.__setitem__(k, v)),
            patch("ui.main_window.config.update", side_effect=lambda d, **_kw: cfg_state.update(d)),
            patch("ui.main_window.config.schedule_save"),
            patch("core.config.ConfigManager.data", new_callable=unittest.mock.PropertyMock, return_value=cfg_state),
        ):
            ov_page = win._build_page_overlay()
            self.assertIsNone(win.ov_style_combo.findData("interactive_box") if win.ov_style_combo.findData("interactive_box") >= 0 else None)
            self.assertFalse(win.chk_overlay_draggable.isChecked())
            self.assertTrue(win.ov_elements_op_lbl.isHidden())
            self.assertTrue(win.ov_elements_op_slider.parentWidget().isHidden())
            self.assertEqual(win.ov_elements_op_slider.value(), 30)
            from PySide6.QtWidgets import QGridLayout
            grid_layout = win.ov_elements_op_lbl.parentWidget().findChild(QGridLayout)
            self.assertIsNotNone(grid_layout)
            mw_row = grid_layout.getItemPosition(grid_layout.indexOf(win.ov_max_width_slider.parentWidget()))[0]
            el_row = grid_layout.getItemPosition(grid_layout.indexOf(win.ov_elements_op_lbl))[0]
            self.assertEqual(el_row, grid_layout.rowCount() - 1)
            self.assertGreater(el_row, mw_row)
            self.assertTrue(win.chk_save_draft_on_close.isChecked())
            self.assertEqual(win.spin_draft_keep_ttl.value(), 10)
            self.assertTrue(win.spin_draft_keep_ttl.isEnabled())
            win.spin_draft_keep_ttl.setValue(12)
            self.assertEqual(cfg_state["draft_keep_ttl_sec"], 12)
            win.chk_save_draft_on_close.setChecked(False)
            self.assertFalse(win.spin_draft_keep_ttl.isEnabled())
            self.assertFalse(cfg_state["save_draft_on_close"])
            win.overlay = MagicMock()
            idx_iw = win.ov_style_combo.findData("interactive_window")
            idx_txt = win.ov_style_combo.findData("text_only")
            idx_box = win.ov_style_combo.findData("boxed")
            self.assertGreaterEqual(idx_iw, 0)
            # Was False before interactive_window -> turns True there, then restores False on leave
            win.ov_style_combo.setCurrentIndex(idx_iw)
            self.assertFalse(win.ov_elements_op_lbl.isHidden())
            self.assertFalse(win.ov_elements_op_slider.parentWidget().isHidden())
            win.fallback_window.isVisible.return_value = True
            win.ov_elements_op_slider.setValue(60)
            win.fallback_window.open_and_focus.assert_not_called()
            win.fallback_window.reposition_only.assert_called()
            self.assertFalse(cfg_state.get("continuous_chat_mode", False))
            self.assertFalse(win.chk_continuous_chat.isChecked())
            self.assertTrue(cfg_state["overlay_draggable"])
            self.assertTrue(win.chk_overlay_draggable.isChecked())
            win.fallback_window.sync_draggable_cursor.assert_called()
            win.ov_style_combo.setCurrentIndex(idx_txt)
            self.assertTrue(win.ov_elements_op_lbl.isHidden())
            self.assertTrue(win.ov_elements_op_slider.parentWidget().isHidden())
            self.assertFalse(cfg_state["overlay_draggable"])
            self.assertFalse(win.chk_overlay_draggable.isChecked())
            self.assertFalse(cfg_state.get("continuous_chat_mode", False))
            self.assertFalse(win.chk_continuous_chat.isChecked())
            # Was True before interactive_window -> stays True after leaving
            win.chk_overlay_draggable.setChecked(True)
            win.chk_continuous_chat.setChecked(True)
            win.ov_style_combo.setCurrentIndex(idx_iw)
            win.ov_style_combo.setCurrentIndex(idx_box)
            self.assertTrue(cfg_state["overlay_draggable"])
            self.assertTrue(win.chk_overlay_draggable.isChecked())
            self.assertTrue(cfg_state["continuous_chat_mode"])
            self.assertTrue(win.chk_continuous_chat.isChecked())
            ov_page.deleteLater()

        from PySide6.QtWidgets import QPlainTextEdit
        from ui.overlay_window import FallbackInputWindow
        fb_cfg: dict[str, object] = {}
        with (
            patch("ui.overlay_window.config.get", side_effect=lambda k, d=None: fb_cfg.get(k, d)),
            patch("ui.overlay_window.config.update", side_effect=lambda d: fb_cfg.update(d)),
        ):
            fb = FallbackInputWindow()
            self.assertIsInstance(fb.input_edit, QPlainTextEdit)
            self.assertFalse(hasattr(fb, "chat_mode_btn"))
            self.assertEqual(fb.top_lbl.text(), "")
            self.assertEqual(fb.input_edit.placeholderText(), "")
            for btn in (fb.send_btn, fb.repeat_btn, fb.stop_btn):
                self.assertEqual(btn.text(), "")
                self.assertFalse(btn.icon().isNull())
            self.assertEqual(fb.close_btn.text(), "✕")
            for btn in (fb.send_btn, fb.repeat_btn, fb.stop_btn, fb.close_btn):
                self.assertEqual(btn.size().width(), 24)
                self.assertEqual(btn.size().height(), 24)
                self.assertTrue(bool(btn.toolTip().strip()))
            fb.resize(520, 180)
            fb._persist_window_size()
            self.assertEqual(fb_cfg["overlay_input_width"], 520)
            self.assertEqual(fb_cfg["overlay_input_height"], 180)
            fb.input_edit.setText("чернетка")
            fb._on_close_clicked()
            self.assertEqual(fb._saved_draft_text, "чернетка")
            fb.open_and_focus()
            self.assertEqual(fb.input_edit.text(), "чернетка")
            fb.retranslate_ui()
            self.assertEqual(fb.top_lbl.text(), "")
            self.assertEqual(fb.input_edit.placeholderText(), "")
            fb.deleteLater()

        # 6. Real Win32 raw message window & Raw Input registration smoke test
        if sys.platform == "win32":
            raw_mgr = KeyboardHookManager()
            hwnd = raw_mgr._create_raw_message_window()
            try:
                self.assertGreater(hwnd, 0)
                self.assertTrue(raw_mgr._set_raw_mouse_registered(hwnd, True))
                self.assertTrue(raw_mgr._set_raw_mouse_registered(hwnd, False))
            finally:
                raw_mgr._raw_hwnd = hwnd
                raw_mgr._destroy_raw_message_window()

    def test_multi_monitor_overlay_and_input_window_remember_target_screen(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QApplication
        from ui.overlay_window import (
            FallbackInputWindow,
            ScreenOverlayWindow,
            calc_screen_relative_offsets,
            resolve_screen_by_name,
        )

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        mon1 = MagicMock()
        mon1.name.return_value = r"\\.\DISPLAY1"
        mon1.geometry.return_value = QRect(0, 0, 1920, 1080)

        mon2 = MagicMock()
        mon2.name.return_value = r"\\.\DISPLAY2"
        mon2.geometry.return_value = QRect(1920, 0, 2560, 1440)

        cfg_data: dict[str, object] = {}

        def fake_screen_at(pt):
            for s in (mon1, mon2):
                if s.geometry().contains(pt):
                    return s
            return None

        with (
            patch("ui.overlay_window.QGuiApplication.screens", return_value=[mon1, mon2]),
            patch("ui.overlay_window.QGuiApplication.primaryScreen", return_value=mon1),
            patch("ui.overlay_window.QGuiApplication.screenAt", side_effect=fake_screen_at),
            patch("ui.overlay_window.config.get", side_effect=lambda k, d=None: cfg_data.get(k, d)),
            patch("ui.overlay_window.config.update", side_effect=lambda d, **_kw: cfg_data.update(d)),
        ):
            # Dragged onto center-bottom of monitor 2
            dragged_rect = QRect(1920 + (2560 - 700) // 2 + 120, 1440 - 110 - 95, 700, 110)
            sname, x_off, y_off = calc_screen_relative_offsets(dragged_rect)
            self.assertEqual(sname, r"\\.\DISPLAY2")
            self.assertEqual(x_off, 120)
            self.assertEqual(y_off, 95)

            cfg_data.update({
                "overlay_screen_name": sname,
                "overlay_x_offset": x_off,
                "overlay_y_offset": y_off,
                "overlay_input_width": 700,
                "overlay_input_height": 110,
            })

            fb = FallbackInputWindow()
            fb.reposition_only()
            self.assertEqual(fb.x(), 1920 + (2560 - 700) // 2 + 120)
            self.assertEqual(fb.y(), 1440 - 110 - 95)
            fb.deleteLater()

            ov = ScreenOverlayWindow()
            ov.reposition()
            self.assertGreaterEqual(ov.x(), 1920)
            self.assertLess(ov.x(), 1920 + 2560)
            ov.deleteLater()

        # When monitor 2 is disconnected, fallback cleanly selects primary monitor 1
        with (
            patch("ui.overlay_window.QGuiApplication.screens", return_value=[mon1]),
            patch("ui.overlay_window.QGuiApplication.primaryScreen", return_value=mon1),
        ):
            self.assertIs(resolve_screen_by_name(r"\\.\DISPLAY2"), mon1)

    def test_edge_tts_proxy_config_and_resilient_voice_fetch(self) -> None:
        import asyncio
        import core.proxy_helper as ph
        from core.tts_manager import TTSEngineManager

        # 1. Proxy configuration resolution for Edge-TTS (SOCKS5 and HTTP/SOCKS custom_proxy_url)
        async def _probe_proxy_configs():
            with (
                patch("core.proxy_helper.get_active_socks5_url", return_value=""),
                patch("core.proxy_helper.config.get", return_value=""),
            ):
                self.assertEqual(ph.get_edge_tts_proxy_config(), (None, None))

            with (
                patch("core.proxy_helper.get_active_socks5_url", return_value=""),
                patch("core.proxy_helper.config.get", return_value="127.0.0.1:8080"),
            ):
                conn, http_px = ph.get_edge_tts_proxy_config()
                self.assertIsNone(conn)
                self.assertEqual(http_px, "http://127.0.0.1:8080")

            with (
                patch("core.proxy_helper.get_active_socks5_url", return_value="socks5h://127.0.0.1:10808"),
                patch("core.proxy_helper.config.get", return_value=""),
            ):
                conn, http_px = ph.get_edge_tts_proxy_config()
                self.assertIsNotNone(conn)
                self.assertIsNone(http_px)
                self.assertTrue(getattr(conn, "_rdns", False))
                await conn.close()

        asyncio.run(_probe_proxy_configs())

        # 2. Retry on transient WinError 64 in edge_tts.list_voices() using IPv4 connector
        sample_raw = [
            {"ShortName": "uk-UA-PolinaNeural", "Locale": "uk-UA", "Gender": "Female"},
            {"ShortName": "en-US-EmmaNeural", "Locale": "en-US", "Gender": "Female"},
        ]
        calls = []

        async def _flaky_list_voices(*, connector=None, proxy=None):
            calls.append((connector, proxy))
            if connector is not None:
                await connector.close()
            if len(calls) == 1:
                raise OSError(64, "Указанное сетевое имя более недоступно")
            return sample_raw

        with (
            patch("edge_tts.list_voices", side_effect=_flaky_list_voices),
            patch("core.proxy_helper.get_active_socks5_url", return_value=""),
            patch("core.proxy_helper.config.get", return_value=""),
            patch("core.tts_manager.DATA_DIR", Path(tempfile.gettempdir()) / "sv_edge_test_1"),
        ):
            voices = TTSEngineManager.fetch_edge_tts_voices()
            self.assertEqual(len(calls), 2)
            self.assertIsNone(calls[0][0])
            self.assertIsNotNone(calls[1][0])  # IPv4 TCPConnector on retry
            self.assertEqual({v["id"] for v in voices}, {"uk-UA-PolinaNeural", "en-US-EmmaNeural"})

        # 3. Fallback to synchronous requests when aiohttp fails both attempts
        async def _always_fail_list_voices(*, connector=None, proxy=None):
            if connector is not None:
                await connector.close()
            raise OSError(64, "Cannot connect to host speech.platform.bing.com:443 ssl:<ssl.SSLContext object at 0x1234> [Указанное сетевое имя более недоступно]")

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = sample_raw
        fake_resp.raise_for_status.return_value = None

        with (
            patch("edge_tts.list_voices", side_effect=_always_fail_list_voices),
            patch("core.proxy_helper.get_active_socks5_url", return_value=""),
            patch("core.proxy_helper.config.get", return_value=""),
            patch("core.tts_manager.config.get", return_value=""),
            patch("core.tts_manager.requests.get", return_value=fake_resp) as mock_req,
            patch("core.tts_manager.DATA_DIR", Path(tempfile.gettempdir()) / "sv_edge_test_2"),
        ):
            voices = TTSEngineManager.fetch_edge_tts_voices()
            self.assertEqual(mock_req.call_count, 1)
            self.assertEqual(len(voices), 2)

        # 4. When both aiohttp and requests fail, clean SSLContext noise from error message
        with (
            patch("edge_tts.list_voices", side_effect=_always_fail_list_voices),
            patch("core.proxy_helper.get_active_socks5_url", return_value=""),
            patch("core.proxy_helper.config.get", return_value=""),
            patch("core.tts_manager.config.get", return_value=""),
            patch("core.tts_manager.requests.get", side_effect=ConnectionError("net down")),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                TTSEngineManager.fetch_edge_tts_voices()
            self.assertNotIn("<ssl.SSLContext", str(ctx.exception))
            self.assertIn("speech.platform.bing.com:443", str(ctx.exception))

    def test_socks5_status_label_elides_and_sets_tooltip(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.dialogs import ElidedLabel
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        dummy = MainWindow.__new__(MainWindow)
        dummy._socks5_checkboxes = []
        dummy._socks5_url_edits = []
        dummy._socks5_refresh_btns = []
        dummy._socks5_status_labels = []

        bar = dummy._create_socks5_bar()
        self.assertEqual(len(dummy._socks5_status_labels), 1)
        lbl = dummy._socks5_status_labels[0]
        self.assertIsInstance(lbl, ElidedLabel)
        self.assertEqual(lbl.minimumSizeHint().width(), 0)

        long_status = "🔴 Локальний SOCKS5 не знайдено — вкажіть свій ip:port або запустіть мережеву програму"
        dummy._set_socks5_status_ui(long_status, "#F87171")
        self.assertEqual(lbl.text(), long_status)
        self.assertEqual(lbl.toolTip(), long_status)
        self.assertLessEqual(bar.minimumSizeHint().width(), 420)

        dummy._set_socks5_status_ui("", "#94A3B8")
        self.assertEqual(lbl.toolTip(), "")
        bar.deleteLater()

    def test_telegram_auth_dialog_uses_scroll_area_and_bounded_minimum_size(self) -> None:
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication
        from ui.dialogs import TelegramAuthDialog

        app = QApplication.instance() or QApplication([])
        with patch("ui.dialogs.QTimer.singleShot"):
            dlg = TelegramAuthDialog("tg_test")
            dlg.show()
            app.processEvents()
            self.assertLessEqual(dlg.minimumSizeHint().height(), 420)
            self.assertLessEqual(dlg.minimumHeight(), 360)

            dlg._on_toggle_custom_keys(True)
            dlg._set_error("Помилка підключення до Telegram API: " + ("текст " * 20))
            dlg._set_busy(True, "Перевірка підключення...")
            app.processEvents()
            app.processEvents()

            self.assertLessEqual(dlg.minimumSizeHint().height(), 420)
            screen = dlg.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                self.assertLessEqual(dlg.height(), screen.availableGeometry().height())
            dlg.close()
            app.processEvents()
            dlg.deleteLater()

    def test_start_model_download_reads_dont_show_again_property_without_type_error(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog
        from ui.dialogs import LocalModelDownloadNoticeDialog
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])

        class _AcceptedNotice(LocalModelDownloadNoticeDialog):
            def __init__(self, engine_name: str, _parent=None) -> None:
                super().__init__(engine_name, None)

            def exec(self) -> int:
                self.dont_show_cb.setChecked(True)
                return QDialog.DialogCode.Accepted

        dummy = MainWindow.__new__(MainWindow)
        dummy._ensure_language_confirmed = lambda: True
        dummy._engine_cards_ui = {}
        cfg_store: dict[str, object] = {"hide_local_model_first_run_notice": False}

        with (
            patch("ui.main_window.LocalModelDownloadNoticeDialog", _AcceptedNotice),
            patch("ui.main_window.tts_manager.is_downloading", return_value=False),
            patch("ui.main_window.tts_manager.get_files_for_engine", return_value=[("f.pt", "https://example.com/f.pt")]),
            patch("ui.main_window.tts_manager.download_engine_model") as mock_dl,
            patch("ui.main_window.config.get", side_effect=lambda k, d=None: cfg_store.get(k, d)),
            patch("ui.main_window.config.set", side_effect=lambda k, v: cfg_store.__setitem__(k, v)),
        ):
            dummy._start_model_download("silero")
            self.assertTrue(cfg_store["hide_local_model_first_run_notice"])
            mock_dl.assert_called_once_with("silero")

    def test_ollama_pull_worker_falls_back_to_http_stream_when_cli_fails(self) -> None:
        from ui.main_window import MainWindow

        dummy = MainWindow.__new__(MainWindow)
        progress_events: list[tuple] = []
        finished_events: list[tuple] = []

        class _Sig:
            def __init__(self, sink):
                self._sink = sink

            def emit(self, *args):
                self._sink.append(args)

        dummy.ollama_pull_progress = _Sig(progress_events)
        dummy.ollama_pull_finished = _Sig(finished_events)
        dummy._ollama_executable = lambda: r"C:\Program Files\Ollama\ollama.exe"

        fake_proc = MagicMock()
        fake_proc.wait.return_value = 1

        # Case A: CLI fails with code 1, built-in /api/pull succeeds
        ok_resp = MagicMock()
        ok_resp.__enter__.return_value = ok_resp
        ok_resp.__exit__.return_value = False
        ok_resp.raise_for_status.return_value = None
        ok_resp.iter_lines.return_value = [
            '{"status": "downloading", "completed": 50, "total": 100}',
            '{"status": "success"}',
        ]

        with (
            patch("ui.main_window.subprocess.Popen", return_value=fake_proc),
            patch("ui.main_window.requests.post", return_value=ok_resp) as mock_post,
        ):
            dummy._ollama_pull_worker("ollama_1", "gemma3:4b", "http://localhost:11434")
            mock_post.assert_called_once()
            self.assertEqual(finished_events[-1], ("ollama_1", "gemma3:4b", ""))
            self.assertTrue(any(ev[2] == "downloading" and ev[3] == 50 for ev in progress_events))

        # Case B: CLI fails with code 1, built-in /api/pull returns exact server error
        err_resp = MagicMock()
        err_resp.__enter__.return_value = err_resp
        err_resp.__exit__.return_value = False
        err_resp.raise_for_status.return_value = None
        err_resp.iter_lines.return_value = ['{"error": "pull model manifest: file does not exist"}']

        with (
            patch("ui.main_window.subprocess.Popen", return_value=fake_proc),
            patch("ui.main_window.requests.post", return_value=err_resp),
        ):
            dummy._ollama_pull_worker("ollama_1", "gemma3:4b", "http://localhost:11434")
            self.assertEqual(
                finished_events[-1],
                ("ollama_1", "gemma3:4b", "pull model manifest: file does not exist"),
            )

    def test_online_add_combo_labels_include_free_and_ru_availability(self) -> None:
        from PySide6.QtWidgets import QApplication, QComboBox
        from core.i18n import get_ui_language, set_ui_language
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        dummy = MainWindow.__new__(MainWindow)
        dummy.online_add_combo = QComboBox()
        dummy.ai_add_combo = QComboBox()

        prev_ui_lang = get_ui_language()
        try:
            set_ui_language("ru")
            with patch("ui.main_window.config.get", side_effect=lambda k, d=None: "uk" if k == "app_language" else ([] if k in ("online_items", "ai_items") else d)):
                dummy._populate_online_add_combo()
                uk_keys = [dummy.online_add_combo.itemData(i) for i in range(dummy.online_add_combo.count())]
                by_key = {dummy.online_add_combo.itemData(i): dummy.online_add_combo.itemText(i) for i in range(dummy.online_add_combo.count())}
                self.assertEqual(uk_keys, ["edge", "google", "elevenlabs", "openai", "local_tts_api"])
                self.assertEqual(by_key["google"], "Google Cloud TTS (~бесплатно: Chirp 3 HD, 1M/мес., карта)")
                self.assertNotIn("fish_audio", by_key)
                self.assertNotIn("gemini_tts", by_key)
                self.assertNotIn("бесплатно", by_key["elevenlabs"].lower())
                self.assertEqual(by_key["elevenlabs"], "ElevenLabs API (малый лимит/мес., клонирование платно)")
                self.assertEqual(by_key["openai"], "OpenAI TTS API (только платно)")

                dummy._populate_ai_add_combo()
                ai_uk_keys = [dummy.ai_add_combo.itemData(i) for i in range(dummy.ai_add_combo.count())]
                ai_by_key = {dummy.ai_add_combo.itemData(i): dummy.ai_add_combo.itemText(i) for i in range(dummy.ai_add_combo.count())}
                self.assertNotIn("groq", ai_uk_keys)
                self.assertNotIn("mistral", ai_uk_keys)
                self.assertEqual(ai_uk_keys, ["gemini", "openrouter", "ollama", "local_api", "deepseek", "openai", "zai"])
                self.assertEqual(ai_by_key["gemini"], "Google Gemini API (~бесплатно: Flash-Lite, есть лимиты)")
                self.assertEqual(ai_by_key["zai"], "Z.ai API — GLM")
                self.assertEqual(ai_by_key["openrouter"], "OpenRouter API")

            with patch("ui.main_window.config.get", side_effect=lambda k, d=None: "en" if k == "app_language" else ([] if k in ("online_items", "ai_items") else d)):
                dummy._populate_online_add_combo()
                en_keys = [dummy.online_add_combo.itemData(i) for i in range(dummy.online_add_combo.count())]
                by_key = {dummy.online_add_combo.itemData(i): dummy.online_add_combo.itemText(i) for i in range(dummy.online_add_combo.count())}
                self.assertEqual(en_keys[:3], ["edge", "fish_audio", "deepgram"])
                self.assertEqual(by_key["fish_audio"], "Fish Audio API (бесплатно, клонирование)")
                self.assertEqual(by_key["deepgram"], "Deepgram Aura-2 TTS (бонус $200 ≈ 6.6M симв., без карты)")

            with patch("ui.main_window.config.get", side_effect=lambda k, d=None: "ru" if k == "app_language" else ([] if k in ("online_items", "ai_items") else d)):
                dummy._populate_online_add_combo()
                ru_keys = [dummy.online_add_combo.itemData(i) for i in range(dummy.online_add_combo.count())]
                by_key = {dummy.online_add_combo.itemData(i): dummy.online_add_combo.itemText(i) for i in range(dummy.online_add_combo.count())}
                self.assertEqual(ru_keys[:3], ["edge", "fish_audio", "silero_bot"])
                self.assertEqual(by_key["google"], "Google Cloud TTS (~бесплатно: Chirp 3 HD, 1M/мес., карта)")
                self.assertEqual(by_key["fish_audio"], "Fish Audio API (бесплатно, клонирование, доступно в РФ)")
                self.assertEqual(by_key["silero_bot"], "Silero Bot — Telegram (пробный лимит/день, доступно в РФ)")
                self.assertNotIn("бесплатно", by_key["silero_bot"].lower())
                self.assertEqual(by_key["openai"], "OpenAI TTS API (только платно)")

                dummy._populate_ai_add_combo()
                ai_ru_keys = [dummy.ai_add_combo.itemData(i) for i in range(dummy.ai_add_combo.count())]
                ai_by_key = {dummy.ai_add_combo.itemData(i): dummy.ai_add_combo.itemText(i) for i in range(dummy.ai_add_combo.count())}
                self.assertNotIn("groq", ai_ru_keys)
                self.assertNotIn("mistral", ai_ru_keys)
                self.assertEqual(ai_ru_keys, ["openrouter", "ollama", "local_api", "deepseek", "zai", "gemini", "openai"])
                self.assertEqual(ai_by_key["zai"], "Z.ai API — GLM (доступно в РФ)")
                self.assertNotIn("бесплатно", ai_by_key["zai"].lower())
                self.assertEqual(ai_by_key["openrouter"], "OpenRouter API")
                self.assertIn("доступно в РФ", ai_by_key["deepseek"])

            set_ui_language("uk")
            with patch("ui.main_window.config.get", side_effect=lambda k, d=None: "uk" if k == "app_language" else ([] if k in ("online_items", "ai_items") else d)):
                dummy._populate_online_add_combo()
                by_key = {dummy.online_add_combo.itemData(i): dummy.online_add_combo.itemText(i) for i in range(dummy.online_add_combo.count())}
                self.assertNotIn("fish_audio", by_key)
                self.assertEqual(by_key["google"], "Google Cloud TTS (~безкоштовно: Chirp 3 HD, 1M/міс., картка)")
                self.assertNotIn("gemini_tts", by_key)
                self.assertEqual(by_key["elevenlabs"], "ElevenLabs API (малий ліміт/міс., клонування платно)")

                dummy._populate_ai_add_combo()
                ai_uk_keys2 = [dummy.ai_add_combo.itemData(i) for i in range(dummy.ai_add_combo.count())]
                ai_by_key = {dummy.ai_add_combo.itemData(i): dummy.ai_add_combo.itemText(i) for i in range(dummy.ai_add_combo.count())}
                self.assertNotIn("groq", ai_uk_keys2)
                self.assertNotIn("mistral", ai_uk_keys2)
                self.assertEqual(ai_uk_keys2, ["gemini", "openrouter", "ollama", "local_api", "deepseek", "openai", "zai"])
                self.assertEqual(ai_by_key["gemini"], "Google Gemini API (~безкоштовно: Flash-Lite, є ліміти)")
                self.assertEqual(ai_by_key["zai"], "Z.ai API — GLM")
                self.assertNotIn("безкоштовно", ai_by_key["zai"].lower())
                self.assertEqual(ai_by_key["openrouter"], "OpenRouter API")

            with patch("ui.main_window.config.get", side_effect=lambda k, d=None: "en" if k == "app_language" else ([] if k in ("online_items", "ai_items") else d)):
                dummy._populate_online_add_combo()
                by_key = {dummy.online_add_combo.itemData(i): dummy.online_add_combo.itemText(i) for i in range(dummy.online_add_combo.count())}
                self.assertEqual(by_key["fish_audio"], "Fish Audio API (безкоштовно, клонування)")
        finally:
            set_ui_language(prev_ui_lang)
            dummy.online_add_combo.deleteLater()
            dummy.ai_add_combo.deleteLater()

    def test_probe_foreground_game_state_skips_com_on_self_and_input_sync(self) -> None:
        import os
        import core.win_api as win_api_mod

        if sys.platform != "win32":
            return

        # 1. When foreground window belongs to current process (is_self=True),
        # SHQueryUserNotificationState must NOT be called (avoids RPC_E_CANTCALLOUT_ININPUTSYNCCALL 0x8001010d).
        def _set_self_pid(_hwnd, pid_ptr):
            ctypes.cast(pid_ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = os.getpid()
            return 1

        with (
            patch.object(win_api_mod.user32, "GetForegroundWindow", return_value=12345),
            patch.object(win_api_mod.user32, "IsIconic", return_value=False),
            patch.object(win_api_mod.user32, "GetWindowThreadProcessId", side_effect=_set_self_pid),
            patch.object(win_api_mod.shell32, "SHQueryUserNotificationState") as mock_quns,
        ):
            self.assertEqual(win_api_mod.probe_foreground_game_state(), (False, ""))
            mock_quns.assert_not_called()

        # 2. When InSendMessageEx != 0 (input-synchronous call), SHQueryUserNotificationState is skipped safely
        def _set_other_pid(_hwnd, pid_ptr):
            ctypes.cast(pid_ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = os.getpid() + 99999
            return 1

        with (
            patch.object(win_api_mod.user32, "GetForegroundWindow", return_value=23456),
            patch.object(win_api_mod.user32, "IsIconic", return_value=False),
            patch.object(win_api_mod.user32, "GetWindowThreadProcessId", side_effect=_set_other_pid),
            patch.object(win_api_mod.kernel32, "OpenProcess", return_value=0),
            patch("core.win_api._get_windows_game_store_paths", return_value=frozenset()),
            patch.object(win_api_mod.user32, "MonitorFromWindow", return_value=1),
            patch.object(win_api_mod.user32, "GetMonitorInfoW", return_value=True),
            patch.object(win_api_mod.user32, "GetWindowRect", return_value=True),
            patch.object(win_api_mod.user32, "GetClipCursor", return_value=False),
            patch.object(win_api_mod.user32, "GetCursorInfo", return_value=False),
            patch.object(win_api_mod.user32, "InSendMessageEx", return_value=1),
            patch.object(win_api_mod.shell32, "SHQueryUserNotificationState") as mock_quns_sync,
        ):
            win_api_mod.probe_foreground_game_state()
            mock_quns_sync.assert_not_called()

    def test_online_prewarm_host_map_and_engine_cards_ui_partitioning(self) -> None:
        from core.tts_manager import ENGINE_SPECS, TTSEngineManager
        from core.updater import is_newer_version, parse_version_tuple

        # 1. Version comparison with 1-part, 3-part, and 4-part version strings
        self.assertEqual(parse_version_tuple(""), (0, 0, 0))
        self.assertEqual(parse_version_tuple("2"), (2, 0, 0))
        self.assertFalse(is_newer_version("1.0.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("2.0", "2"))
        self.assertTrue(is_newer_version("1.0.0.1", "1.0.0"))
        self.assertTrue(is_newer_version("2", "1.0.0"))

        # 2. _prewarm_online_provider resolves DNS for fish_audio and elevenlabs
        queried_hosts: list[str] = []
        with (
            patch("core.tts_manager.get_active_api_proxies", return_value=None),
            patch("socket.getaddrinfo", side_effect=lambda h, *_a, **_kw: queried_hosts.append(h)),
        ):
            TTSEngineManager._prewarm_online_provider("fish_audio")
            TTSEngineManager._prewarm_online_provider("elevenlabs")
        self.assertEqual(queried_hosts, ["api.fish.audio", "api.elevenlabs.io"])

        # 3. _engine_cards_ui key partitioning between local engines and online items (e.g. edge_default)
        self.assertNotIn("edge_default", ENGINE_SPECS)
        self.assertIn("piper", ENGINE_SPECS)
        self.assertNotIn("openvoice", ENGINE_SPECS)
        self.assertIn("omnivoice", ENGINE_SPECS)
        self.assertIn("qwen3_tts", ENGINE_SPECS)

    def test_multistream_range_download_mirror_race_and_300kb_slow_switch(self) -> None:
        from core.tts_manager import tts_manager

        # 1. Slow speed threshold is 300 KB/s
        self.assertEqual(tts_manager._MIN_PROXY_SPEED_BPS, 300 * 1024)
        self.assertEqual(tts_manager._MULTISTREAM_WORKERS, 5)

        # 2. Candidate URLs include HuggingFace mirror and GitHub release mirrors when bypass is enabled
        hf_urls = tts_manager._build_candidate_urls(
            "https://huggingface.co/org/model/resolve/main/weights.gguf",
            bypass_enabled=True,
        )
        self.assertIn("https://hf-mirror.com/org/model/resolve/main/weights.gguf", hf_urls)

        gh_urls = tts_manager._build_candidate_urls(
            "https://github.com/ggml-org/llama.cpp/releases/download/b12608/llama-b12608-bin-win-vulkan-x64.zip",
            bypass_enabled=True,
        )
        self.assertGreaterEqual(len(gh_urls), 3)

        # 3. Multi-stream Range download reassembles chunks in parallel and cleans up .part / .part.meta
        payload = bytes((i % 251 for i in range(450_000)))

        class _FakeRangeResponse:
            def __init__(self, start: int, end: int, total: int):
                self.status_code = 206
                self.headers = {
                    "Content-Type": "application/octet-stream",
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(end - start + 1),
                }
                self._slice = payload[start : end + 1]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def close(self):
                pass

            def iter_content(self, chunk_size: int = 65536):
                for off in range(0, len(self._slice), chunk_size):
                    yield self._slice[off : off + chunk_size]

        range_calls: list[tuple[int, int]] = []

        def _fake_session_get(url, headers=None, **kwargs):
            rng = str((headers or {}).get("Range", "bytes=0-0"))
            b_part = rng.split("=", 1)[1]
            s_str, e_str = b_part.split("-", 1)
            s_i, e_i = int(s_str), int(e_str)
            range_calls.append((s_i, e_i))
            return _FakeRangeResponse(s_i, e_i, len(payload))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "test_model.gguf"
            with (
                patch.object(tts_manager, "_MULTISTREAM_MIN_SIZE_BYTES", 100_000),
                patch.object(tts_manager, "_MULTISTREAM_BLOCK_SIZE", 100_000),
                patch("requests.get", side_effect=_fake_session_get),
                patch("requests.Session.get", side_effect=_fake_session_get),
            ):
                tts_manager._stream_download_attempt(
                    "https://example.invalid/test_model.gguf",
                    dest,
                    "qwen3_tts",
                    0,
                    100,
                    "Downloading",
                )
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.read_bytes(), payload)
            self.assertFalse(dest.with_suffix(".gguf.part").exists())
            self.assertFalse(dest.with_suffix(".gguf.part.meta").exists())
            # 1 range probe (0-0) + 5 block requests
            self.assertEqual(len(range_calls), 6)

    def test_multi_proxy_swarm_failover_cdn_reuse_and_proxy_benchmark_ranking(self) -> None:
        import threading
        import time
        import requests
        from core.tts_manager import tts_manager

        payload = b"PK" + bytes(((i * 37 + 13) % 251 for i in range(520_000 - 2)))
        dead_px = "http://10.0.0.1:8080"
        fast_px = "socks5h://10.0.0.2:1080"
        backup_px = "http://10.0.0.3:8080"

        class _SwarmRangeResp:
            def __init__(self, start: int, end: int, total: int, final_url: str, status_code: int = 206):
                self.status_code = status_code
                self.url = final_url
                self.headers = {
                    "Content-Type": "application/octet-stream",
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(end - start + 1),
                }
                self._slice = payload[start : end + 1]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def close(self):
                pass

            def iter_content(self, chunk_size: int = 65536):
                for off in range(0, len(self._slice), chunk_size):
                    yield self._slice[off : off + chunk_size]

        used_proxies: list[str] = []
        used_urls: list[str] = []
        cdn_expired_once = {"done": False}
        call_lock = threading.Lock()

        def _fake_swarm_get(url, headers=None, proxies=None, **kwargs):
            px_val = str((proxies or {}).get("https") or "")
            rng = str((headers or {}).get("Range", "bytes=0-0"))
            b_part = rng.split("=", 1)[1]
            s_str, e_str = b_part.split("-", 1)
            s_i, e_i = int(s_str), int(e_str)
            with call_lock:
                used_proxies.append(px_val)
                used_urls.append(url)
            if px_val == dead_px:
                raise requests.exceptions.ProxyError("Dead proxy")
            # Simulate an expired signed CDN URL on one request -> workers should fall back to origin URL
            if "cdn-signed.example.invalid" in url and not cdn_expired_once["done"]:
                with call_lock:
                    if not cdn_expired_once["done"]:
                        cdn_expired_once["done"] = True
                        return _SwarmRangeResp(0, 0, len(payload), url, status_code=403)
            return _SwarmRangeResp(s_i, e_i, len(payload), url, status_code=206)

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "silero_test.pt"
            prev_cache = dict(tts_manager._proxy_cache)
            prev_bad = dict(tts_manager._bad_proxies)
            prev_meta = dict(tts_manager._proxy_meta)
            try:
                tts_manager._proxy_cache.clear()
                tts_manager._bad_proxies.clear()
                tts_manager._proxy_meta.clear()
                with (
                    patch.object(tts_manager, "_MULTISTREAM_MIN_SIZE_BYTES", 100_000),
                    patch.object(tts_manager, "_MULTISTREAM_BLOCK_SIZE", 100_000),
                    patch("requests.Session.get", side_effect=_fake_swarm_get),
                ):
                    tts_manager._multistream_download_attempt(
                        target_url="https://models.silero.ai/models/tts/ru/v5_cis_ext.pt",
                        dest=dest,
                        total=len(payload),
                        engine_id="silero",
                        base_pct=0,
                        span_pct=100,
                        label="Silero",
                        proxies=None,
                        proxy_pool=[dead_px, fast_px, backup_px],
                        resolved_url="https://cdn-signed.example.invalid/v5_cis_ext.pt",
                    )

                # Byte-exact reassembly even though dead_px failed and signed CDN URL expired once
                self.assertTrue(dest.is_file())
                self.assertEqual(dest.read_bytes(), payload)
                self.assertFalse(dest.with_suffix(".pt.part").exists())
                self.assertFalse(dest.with_suffix(".pt.part.meta").exists())
                # Dead proxy was marked bad and removed from cache; healthy proxies stayed cached
                self.assertIn(dead_px, tts_manager._bad_proxies)
                cached = tts_manager._get_cached_proxies("https://models.silero.ai/models/tts/ru/v5_cis_ext.pt")
                self.assertNotIn(dead_px, cached)
                self.assertTrue(any(p in cached for p in (fast_px, backup_px)))
                # Origin URL was used after signed CDN URL expired with 403
                self.assertIn("https://models.silero.ai/models/tts/ru/v5_cis_ext.pt", used_urls)

                # Verify _find_working_proxies_for_url ranks fast proxy above slow/high-TTFB proxy
                slow_bench_px = "http://10.1.0.1:8080"
                fast_bench_px = "socks5h://10.1.0.2:1080"

                class _ListResp:
                    status_code = 200
                    text = "10.1.0.1:8080\n10.1.0.2:1080\n"

                def _fake_bench_get(url, proxies=None, **kwargs):
                    if not proxies:
                        return _ListResp()
                    px_val = str(proxies.get("https") or "")
                    if "10.1.0.1" in px_val:
                        time.sleep(0.28)
                        return _SwarmRangeResp(0, 65535, len(payload), url, status_code=206)
                    time.sleep(0.02)
                    return _SwarmRangeResp(0, 524287 if len(payload) > 524288 else len(payload) - 1, len(payload), url, status_code=206)

                tts_manager._proxy_cache.clear()
                tts_manager._bad_proxies.clear()
                tts_manager._proxy_meta.clear()
                with (
                    patch.object(tts_manager, "_tcp_prefilter_proxies", side_effect=lambda cands, **kw: [slow_bench_px, fast_bench_px]),
                    patch("requests.get", side_effect=_fake_bench_get),
                ):
                    ranked = tts_manager._find_working_proxies_for_url(
                        "https://models.silero.ai/models/tts/ru/v5_cis_ext.pt",
                        max_count=5,
                        engine_id="silero",
                    )
                self.assertEqual(ranked[0], fast_bench_px)
                self.assertIn(slow_bench_px, ranked)
                meta = tts_manager._proxy_meta.get("models.silero.ai") or {}
                self.assertTrue(meta.get("supports_range"))
                self.assertEqual(meta.get("total"), len(payload))
            finally:
                tts_manager._proxy_cache.clear()
                tts_manager._proxy_cache.update(prev_cache)
                tts_manager._bad_proxies.clear()
                tts_manager._bad_proxies.update(prev_bad)
                tts_manager._proxy_meta.clear()
                tts_manager._proxy_meta.update(prev_meta)

    def test_proxy_switch_preserves_partial_progress_and_never_wipes_part_file(self) -> None:
        import json
        from core.tts_manager import tts_manager

        payload = bytes(((i * 19 + 7) % 251 for i in range(400_000)))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "model.onnx"
            part = dest.with_suffix(".onnx.part")
            meta = dest.with_suffix(".onnx.part.meta")

            # 1. Pre-populate blocks 1 and 2 (block 0 missing!) to verify non-contiguous blocks survive proxy switch
            buf = bytearray(len(payload))
            buf[100_000:300_000] = payload[100_000:300_000]
            part.write_bytes(buf)
            meta.write_text(json.dumps({"total": len(payload), "block_size": 100_000, "done": [1, 2]}), encoding="utf-8")

            done_b, tot_b = tts_manager._read_part_progress(dest)
            self.assertEqual(done_b, 200_000)
            self.assertEqual(tot_b, 400_000)

            # 2. If a Range-capable server's proxy ignores Range and returns 200 OK while resume_offset > 0, .part MUST NOT be wiped
            part2 = Path(tmp) / "single.onnx.part"
            dest2 = Path(tmp) / "single.onnx"
            part2.write_bytes(payload[:150_000])

            class _Resp200AcceptRanges:
                status_code = 200
                headers = {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(payload)),
                    "Accept-Ranges": "bytes",
                }
                def raise_for_status(self): pass
                def iter_content(self, chunk_size=65536):
                    yield payload

            with self.assertRaises(IOError):
                tts_manager._consume_download_response(
                    _Resp200AcceptRanges(), part2, dest2, "piper", 0, 100, "Piper", 150_000, False, is_proxied=True
                )
            self.assertEqual(part2.stat().st_size, 150_000)

            # 2b. Non-Range server (like models.silero.ai without Accept-Ranges) allows clean restart on 200 OK
            class _Resp200NoRange:
                status_code = 200
                headers = {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(payload)),
                }
                def raise_for_status(self): pass
                def iter_content(self, chunk_size=65536):
                    yield payload

            tts_manager._consume_download_response(
                _Resp200NoRange(), part2, dest2, "silero", 0, 100, "Silero", 150_000, False, is_proxied=True
            )
            self.assertEqual(part2.read_bytes(), payload)

            # 3. Pre-allocated empty .part with meta done=[] must NOT treat zero-filled file as already downloaded
            dest3 = Path(tmp) / "empty_meta.onnx"
            part3 = dest3.with_suffix(".onnx.part")
            meta3 = dest3.with_suffix(".onnx.part.meta")
            part3.write_bytes(bytes(len(payload)))
            meta3.write_text(json.dumps({"total": len(payload), "block_size": 100_000, "done": []}), encoding="utf-8")

            class _FullRangeResp:
                def __init__(self, start, end):
                    self.status_code = 206
                    self.headers = {
                        "Content-Type": "application/octet-stream",
                        "Content-Range": f"bytes {start}-{end}/{len(payload)}",
                    }
                    self._slice = payload[start : end + 1]
                def close(self): pass
                def iter_content(self, chunk_size=65536):
                    yield self._slice

            fetched_ranges: list[tuple[int, int]] = []

            def _fake_get(url, headers=None, **kw):
                rng = str((headers or {}).get("Range", "bytes=0-0")).split("=", 1)[1]
                s_i, e_i = [int(x) for x in rng.split("-", 1)]
                fetched_ranges.append((s_i, e_i))
                return _FullRangeResp(s_i, e_i)

            with (
                patch.object(tts_manager, "_MULTISTREAM_MIN_SIZE_BYTES", 100_000),
                patch.object(tts_manager, "_MULTISTREAM_BLOCK_SIZE", 100_000),
                patch("requests.Session.get", side_effect=_fake_get),
            ):
                tts_manager._multistream_download_attempt(
                    "https://example.invalid/empty_meta.onnx",
                    dest3,
                    len(payload),
                    "piper",
                    0,
                    100,
                    "Piper",
                )
            self.assertEqual(dest3.read_bytes(), payload)
            self.assertEqual(len(fetched_ranges), 4)

    def test_delete_silero_releases_package_importer_file_handle(self) -> None:
        import core.tts_manager as tm_mod

        class _FakeZipReader:
            def __init__(self, path: Path) -> None:
                self._fh = open(path, "rb")

            def __del__(self) -> None:
                try:
                    self._fh.close()
                except Exception:
                    pass

        class _FakeImporter:
            def __init__(self, path: Path) -> None:
                self.zip_reader = _FakeZipReader(path)

        with tempfile.TemporaryDirectory() as tmp:
            engines_root = Path(tmp) / "engines"
            silero_dir = engines_root / "silero"
            silero_dir.mkdir(parents=True)
            pt_file = silero_dir / "v5_6_ru.pt"
            pt_file.write_bytes(b"fake-silero-model")

            # Keep a strong external reference to the importer (mimicking torch.package
            # module references) so only nulling `importer.zip_reader` can release the handle.
            importer = _FakeImporter(pt_file)
            status_events: list[tuple[str, bool]] = []
            error_events: list[str] = []

            def _on_status(eid: str, inst: bool) -> None:
                status_events.append((eid, inst))

            def _on_error(msg: str) -> None:
                error_events.append(msg)

            prev_cache = dict(tts_manager._silero_cache)
            prev_importers = dict(tts_manager._silero_importers)
            try:
                tts_manager._silero_cache[str(pt_file)] = object()
                tts_manager._silero_importers[str(pt_file)] = importer
                tts_manager.model_status_changed.connect(_on_status)
                tts_manager.error_occurred.connect(_on_error)

                with (
                    patch.object(tm_mod, "ENGINES_DIR", engines_root),
                    patch.object(tts_manager, "_current_lang", return_value="ru"),
                ):
                    self.assertTrue(tts_manager.is_engine_installed("silero"))
                    tts_manager.delete_engine_model("silero")
                    self.assertIsNone(importer.zip_reader)
                    self.assertFalse(pt_file.exists())
                    self.assertFalse(silero_dir.exists())
                    self.assertFalse(tts_manager.is_engine_installed("silero"))
                    self.assertIn(("silero", False), status_events)
                    self.assertEqual(error_events, [])
            finally:
                try:
                    tts_manager.model_status_changed.disconnect(_on_status)
                except Exception:
                    pass
                try:
                    tts_manager.error_occurred.disconnect(_on_error)
                except Exception:
                    pass
                tts_manager._silero_cache.clear()
                tts_manager._silero_cache.update(prev_cache)
                tts_manager._silero_importers.clear()
                tts_manager._silero_importers.update(prev_importers)
                if getattr(importer, "zip_reader", None) is not None:
                    importer.zip_reader = None

    def test_delete_engine_model_keeps_installed_state_if_files_locked(self) -> None:
        import core.tts_manager as tm_mod

        with tempfile.TemporaryDirectory() as tmp:
            engines_root = Path(tmp) / "engines"
            silero_dir = engines_root / "silero"
            silero_dir.mkdir(parents=True)
            pt_file = silero_dir / "v5_6_ru.pt"
            pt_file.write_bytes(b"locked-silero-model")

            status_events: list[tuple[str, bool]] = []
            error_events: list[str] = []

            def _on_status(eid: str, inst: bool) -> None:
                status_events.append((eid, inst))

            def _on_error(msg: str) -> None:
                error_events.append(msg)

            def _blocked_rmtree(path, ignore_errors=False, *args, **kwargs):
                if not ignore_errors:
                    raise PermissionError("WinError 32: file in use")

            tts_manager.model_status_changed.connect(_on_status)
            tts_manager.error_occurred.connect(_on_error)
            try:
                with (
                    patch.object(tm_mod, "ENGINES_DIR", engines_root),
                    patch.object(tts_manager, "_current_lang", return_value="ru"),
                    patch("core.tts_manager.shutil.rmtree", side_effect=_blocked_rmtree),
                    patch("core.tts_manager.time.sleep", return_value=None),
                ):
                    tts_manager.delete_engine_model("silero")
                    self.assertTrue(tts_manager.is_engine_installed("silero"))
                    self.assertIn(("silero", True), status_events)
                    self.assertNotIn(("silero", False), status_events)
                    self.assertTrue(error_events)
            finally:
                try:
                    tts_manager.model_status_changed.disconnect(_on_status)
                except Exception:
                    pass
                try:
                    tts_manager.error_occurred.disconnect(_on_error)
                except Exception:
                    pass


class KeyboardHookKeyupSwallowTests(unittest.TestCase):
    def test_swallowed_space_also_swallows_matching_keyup_without_blocking_preheld_keys(self) -> None:
        import ctypes
        import core.win_api as wa

        mgr = wa.KeyboardHookManager()
        mgr._input_mode = "hook"
        mgr._is_typing = True
        mgr._buffer = "hello"

        def _send(wparam: int, vk: int, scan: int = 0) -> int:
            kb = wa.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=scan, flags=0, time=0, dwExtraInfo=0)
            return int(mgr._low_level_keyboard_proc(0, wparam, ctypes.addressof(kb)))

        with (
            patch.object(wa.user32, "CallNextHookEx", return_value=0) as mock_next,
            patch.object(wa.user32, "GetAsyncKeyState", return_value=0),
            patch.object(mgr, "_get_pressed_modifiers", return_value=set()),
            patch.object(mgr, "_vk_to_unicode", side_effect=lambda vk, scan: " " if vk == wa.VK_SPACE else ""),
            patch.object(mgr, "get_current_lang_code", return_value="EN"),
        ):
            # 1. Space pressed while typing -> BOTH keydown AND keyup MUST be swallowed (return 1)
            self.assertEqual(_send(wa.WM_KEYDOWN, wa.VK_SPACE), 1)
            self.assertEqual(mgr._buffer, "hello ")
            self.assertEqual(_send(wa.WM_KEYUP, wa.VK_SPACE), 1)
            self.assertEqual(mock_next.call_count, 0)

            # 2. Key held BEFORE typing mode (never swallowed on keydown) -> keyup MUST pass through
            self.assertEqual(_send(wa.WM_KEYUP, ord("W")), 0)
            self.assertEqual(mock_next.call_count, 1)


class ComboPopupScreenBoundsTests(unittest.TestCase):
    def test_combo_popup_clamped_within_available_screen_and_scrollable_to_bottom(self) -> None:
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from ui.dialogs import DIALOG_STYLESHEET, DialogComboBox, _SettingsComboBox, clamp_combo_popup_to_screen, install_global_dialog_centering
        from ui.main_window import ModelComboBox, VoiceComboBox

        app = QApplication.instance() or QApplication([])
        install_global_dialog_centering(app)
        self.assertIn("combobox-popup: 0", DIALOG_STYLESHEET)

        host = QWidget()
        host.setStyleSheet(DIALOG_STYLESHEET)
        for cls in (DialogComboBox, _SettingsComboBox, VoiceComboBox, ModelComboBox):
            cb = cls(host)
            for i in range(40):
                cb.addItem(f"Option {i}", i)
            cb.setMaxVisibleItems(20)
            host.resize(300, 50)
            host.move(100, 650)
            host.show()

            cb.showPopup()
            popup = cb.view().window()
            # Simulate a 1280x768 monitor with a 48px bottom taskbar (available bottom = 719)
            avail = QRect(0, 0, 1280, 720)
            clamp_combo_popup_to_screen(cb, popup=popup, available_rect=avail)
            geo = popup.geometry()
            self.assertGreaterEqual(geo.top(), avail.top())
            self.assertLessEqual(geo.bottom(), avail.bottom())
            self.assertLess(geo.bottom(), cb.mapToGlobal(cb.rect().topLeft()).y())

            # Simulate tight screen where neither above nor below fits full popup -> height clamps & scrolls to last item
            host.move(100, 140)
            tight_avail = QRect(0, 0, 500, 300)
            clamp_combo_popup_to_screen(cb, popup=popup, available_rect=tight_avail)
            tight_geo = popup.geometry()
            self.assertGreaterEqual(tight_geo.top(), tight_avail.top())
            self.assertLessEqual(tight_geo.bottom(), tight_avail.bottom())
            self.assertLessEqual(tight_geo.right(), tight_avail.right())

            cb.view().scrollToBottom()
            last_rect = cb.view().visualRect(cb.model().index(cb.count() - 1, 0))
            self.assertTrue(last_rect.isValid())
            self.assertLessEqual(last_rect.bottom(), cb.view().viewport().rect().bottom() + 2)
            cb.hidePopup()

        host.deleteLater()
        app.processEvents()

    def test_omnivoice_tag_picker_prefers_available_geometry_when_prefer_below(self) -> None:
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QApplication
        from core.omnivoice_tags import OMNIVOICE_REACTION_TAGS
        from ui.overlay_window import OmniVoiceTagPickerPopup

        _app = QApplication.instance() or QApplication([])
        picker = OmniVoiceTagPickerPopup()
        fake_screen = MagicMock()
        fake_screen.geometry.return_value = QRect(0, 0, 1920, 1080)
        fake_screen.availableGeometry.return_value = QRect(0, 0, 1920, 1020)
        try:
            with patch("ui.overlay_window.find_screen_for_rect", return_value=fake_screen):
                picker.sync_state(
                    style="menu_mini",
                    matches=list(OMNIVOICE_REACTION_TAGS[:5]),
                    ui_lang="uk",
                    selected_idx=0,
                    anchor_top_center=QPoint(500, 960),
                    anchor_bottom_y=990,
                    prefer_below=True,
                )
            self.assertLessEqual(picker.y() + picker.height(), 1020)
        finally:
            picker.hide_picker()
            picker.deleteLater()

    def test_hotkey_ignores_os_key_auto_repeat_on_repeat_and_quick_hotkeys(self) -> None:
        import ctypes
        from core.win_api import (
            KBDLLHOOKSTRUCT,
            KeyboardHookManager,
            WM_KEYDOWN,
            WM_KEYUP,
        )

        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "hotkey_repeat_last": "Ctrl+Shift+R",
                "hotkey_toggle_input": "Ctrl+Space",
                "quick_phrases": [{"id": "qp1", "title": "Hi", "text": "Привіт!", "hotkey": "Alt+1"}],
            }
        )
        repeats: list[bool] = []
        quicks: list[str] = []
        mgr.repeat_last_triggered.connect(lambda: repeats.append(True))
        mgr.quick_phrase_triggered.connect(quicks.append)

        def _fake_next_hook(_hook, _ncode, _wp, _lp):
            return 0

        def _fire_key(vk_code: int, wparam: int, mods_set: set[str]) -> None:
            kb = KBDLLHOOKSTRUCT()
            kb.vkCode = vk_code
            kb.scanCode = 0
            lp = ctypes.addressof(kb)
            with (
                patch.object(mgr, "_get_pressed_modifiers", return_value=set(mods_set)),
                patch("core.win_api.user32.CallNextHookEx", side_effect=_fake_next_hook),
            ):
                mgr._low_level_keyboard_proc(0, wparam, lp)

        # Simulate holding Ctrl+Shift+R across 5 OS auto-repeat WM_KEYDOWN ticks -> must trigger ONCE
        for _ in range(5):
            _fire_key(ord("R"), WM_KEYDOWN, {"ctrl", "shift"})
        _fire_key(ord("R"), WM_KEYUP, {"ctrl", "shift"})
        self.assertEqual(len(repeats), 1)

        # Second fresh press triggers again once
        _fire_key(ord("R"), WM_KEYDOWN, {"ctrl", "shift"})
        _fire_key(ord("R"), WM_KEYUP, {"ctrl", "shift"})
        self.assertEqual(len(repeats), 2)

        # Same auto-repeat protection for quick phrase hotkeys (Alt+1 held)
        for _ in range(4):
            _fire_key(ord("1"), WM_KEYDOWN, {"alt"})
        _fire_key(ord("1"), WM_KEYUP, {"alt"})
        self.assertEqual(quicks, ["Привіт!"])

    def test_keyboard_hook_manager_avoids_ctypes_ref_cycle_and_frees_cleanly(self) -> None:
        import gc
        import weakref
        from core.win_api import KeyboardHookManager

        mgr = KeyboardHookManager()
        self.assertIsNone(mgr._proc_ref)
        self.assertIsNone(mgr._raw_wndproc_ref)
        ref = weakref.ref(mgr)
        del mgr
        gc.collect()
        self.assertIsNone(ref())

    def test_ctrl_shift_hotkey_sends_modifier_mask_key_to_prevent_layout_switch(self) -> None:
        import ctypes
        from core.win_api import (
            KBDLLHOOKSTRUCT,
            KeyboardHookManager,
            VK_LSHIFT,
            VK_SPACE,
            WM_KEYDOWN,
            WM_KEYUP,
            _INPUT,
            _LLKHF_INJECTED,
            _VK_MODIFIER_MASK,
        )

        # Verify exact Win32 INPUT struct size (40 bytes on x64, 28 on x86)
        expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(_INPUT), expected_size)

        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "hotkey_toggle_input": "Ctrl+Space",
                "hotkey_conversation_mode": "Ctrl+Shift+Space",
            }
        )

        mask_calls: list[bool] = []
        next_hook_calls: list[int] = []

        def _fake_next(_hook, _ncode, _wp, _lp):
            next_hook_calls.append(_wp)
            return 0

        def _fire(vk_code: int, wparam: int, mods_set: set[str], flags: int = 0) -> int:
            kb = KBDLLHOOKSTRUCT()
            kb.vkCode = vk_code
            kb.scanCode = 0
            kb.flags = flags
            with (
                patch.object(mgr, "_get_pressed_modifiers", return_value=set(mods_set)),
                patch("core.win_api.user32.CallNextHookEx", side_effect=_fake_next),
                patch("core.win_api._send_modifier_mask_key", side_effect=lambda: mask_calls.append(True)),
            ):
                return mgr._low_level_keyboard_proc(0, wparam, ctypes.addressof(kb))

        # 1. Ctrl+Shift+Space -> swallows Space AND sends modifier mask key once
        res = _fire(VK_SPACE, WM_KEYDOWN, {"ctrl", "shift"})
        self.assertEqual(res, 1)
        self.assertEqual(len(mask_calls), 1)
        _fire(VK_SPACE, WM_KEYUP, {"ctrl", "shift"})

        # 2. Plain Ctrl+Shift alone (intentional layout switch) -> no mask key sent
        mask_calls.clear()
        _fire(VK_LSHIFT, WM_KEYDOWN, {"ctrl", "shift"})
        _fire(VK_LSHIFT, WM_KEYUP, {"ctrl"})
        self.assertEqual(mask_calls, [])

        # 3. Plain Ctrl+Space -> no mask key needed
        _fire(VK_SPACE, WM_KEYDOWN, {"ctrl"})
        _fire(VK_SPACE, WM_KEYUP, {"ctrl"})
        self.assertEqual(mask_calls, [])

        # 4. Injected mask key (0xE8) passes straight through CallNextHookEx untouched
        next_hook_calls.clear()
        r_down = _fire(_VK_MODIFIER_MASK, WM_KEYDOWN, {"ctrl", "shift"}, flags=_LLKHF_INJECTED)
        r_up = _fire(_VK_MODIFIER_MASK, WM_KEYUP, {"ctrl", "shift"}, flags=_LLKHF_INJECTED)
        self.assertEqual(r_down, 0)
        self.assertEqual(r_up, 0)
        self.assertEqual(next_hook_calls, [WM_KEYDOWN, WM_KEYUP])
        self.assertNotIn(_VK_MODIFIER_MASK, mgr._pressed_vks)
        self.assertNotIn(_VK_MODIFIER_MASK, mgr._swallowed_vks)

    def test_alt_hotkey_sends_f24_mask_and_swallows_key_repeat(self) -> None:
        import ctypes
        from core.win_api import (
            KBDLLHOOKSTRUCT,
            KeyboardHookManager,
            WM_SYSKEYDOWN,
            WM_SYSKEYUP,
            _LLKHF_INJECTED,
            _MODIFIER_MASK_EXTRA_INFO,
            _VK_ALT_MENU_MASK,
        )

        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "selection_reader_enabled": True,
                "hotkey_read_selection": "Alt+Shift+X",
            }
        )

        triggered: list[bool] = []
        alt_masks: list[bool] = []
        next_hook_calls: list[int] = []
        mgr.read_selection_triggered.connect(lambda: triggered.append(True))

        def _fire(vk_code: int, wparam: int, mods_set: set[str], flags: int = 0, extra: int = 0) -> int:
            kb = KBDLLHOOKSTRUCT()
            kb.vkCode = vk_code
            kb.scanCode = 0
            kb.flags = flags
            kb.dwExtraInfo = extra
            with (
                patch.object(mgr, "_get_pressed_modifiers", return_value=set(mods_set)),
                patch("core.win_api.user32.CallNextHookEx", side_effect=lambda *_a: (next_hook_calls.append(wparam) or 0)),
                patch("core.win_api._send_alt_menu_mask_key", side_effect=lambda: alt_masks.append(True)),
            ):
                return mgr._low_level_keyboard_proc(0, wparam, ctypes.addressof(kb))

        # 1. Alt+Shift+X -> спрацьовує, глушить X, надсилає VK_F24-маску
        self.assertEqual(_fire(ord("X"), WM_SYSKEYDOWN, {"alt", "shift"}), 1)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(len(alt_masks), 1)

        # 2. Автоповтор утримуваної X -> також глушиться, не протікає у вікно і не дублює дію
        self.assertEqual(_fire(ord("X"), WM_SYSKEYDOWN, {"alt", "shift"}), 1)
        self.assertEqual(len(triggered), 1)
        self.assertEqual(next_hook_calls, [])

        # 3. Відпускання X теж глушиться
        self.assertEqual(_fire(ord("X"), WM_SYSKEYUP, {"alt", "shift"}), 1)

        # 4. Інжектований _VK_ALT_MENU_MASK (F24) із SVMK проходить наскрізь без побічних ефектів
        self.assertEqual(_fire(_VK_ALT_MENU_MASK, WM_SYSKEYDOWN, {"alt", "shift"}, _LLKHF_INJECTED, _MODIFIER_MASK_EXTRA_INFO), 0)
        self.assertEqual(_fire(_VK_ALT_MENU_MASK, WM_SYSKEYUP, {"alt", "shift"}, _LLKHF_INJECTED, _MODIFIER_MASK_EXTRA_INFO), 0)
        self.assertEqual(next_hook_calls, [WM_SYSKEYDOWN, WM_SYSKEYUP])
        self.assertNotIn(_VK_ALT_MENU_MASK, mgr._pressed_vks)

    def test_modifier_only_and_double_alt_win_ctrl_shift_hotkeys_mask_on_keyup(self) -> None:
        import ctypes
        from core.win_api import (
            KBDLLHOOKSTRUCT,
            KeyboardHookManager,
            VK_LMENU,
            VK_LSHIFT,
            VK_LWIN,
            WM_KEYDOWN,
            WM_KEYUP,
            WM_SYSKEYDOWN,
            WM_SYSKEYUP,
        )

        mgr = KeyboardHookManager()
        mgr.update_from_config(
            {
                "hotkey_toggle_input": "Ctrl+Shift",
                "hotkey_stop_tts": "2x Alt",
                "hotkey_repeat_last": "Win",
            }
        )

        alt_masks: list[str] = []
        mod_masks: list[str] = []

        def _fire(vk_code: int, wparam: int, mods_set: set[str]) -> int:
            kb = KBDLLHOOKSTRUCT()
            kb.vkCode = vk_code
            kb.scanCode = 0
            kb.flags = 0
            with (
                patch.object(mgr, "_get_pressed_modifiers", return_value=set(mods_set)),
                patch("core.win_api.user32.CallNextHookEx", return_value=0),
                patch("core.win_api._send_alt_menu_mask_key", side_effect=lambda: alt_masks.append("alt")),
                patch("core.win_api._send_modifier_mask_key", side_effect=lambda: mod_masks.append("mod")),
            ):
                return mgr._low_level_keyboard_proc(0, wparam, ctypes.addressof(kb))

        # 1. Ctrl+Shift (модифікаторна комбінація): при KEYDOWN планується, перед KEYUP надсилається 0xE8
        _fire(VK_LSHIFT, WM_KEYDOWN, {"ctrl", "shift"})
        self.assertEqual(mod_masks, [])
        _fire(VK_LSHIFT, WM_KEYUP, {"ctrl"})
        self.assertEqual(mod_masks, ["mod"])

        # 2. Win: перед відпусканням надсилається 0xE8, щоб не відкрити меню Пуск
        _fire(VK_LWIN, WM_KEYDOWN, {"win"})
        _fire(VK_LWIN, WM_KEYUP, set())
        self.assertEqual(mod_masks, ["mod", "mod"])

        # 3. 2x Alt: на другому Alt DOWN не слати до DOWN, на другому Alt UP надсилається VK_F24
        _fire(VK_LMENU, WM_SYSKEYDOWN, {"alt"})
        _fire(VK_LMENU, WM_SYSKEYUP, set())
        self.assertEqual(alt_masks, [])
        _fire(VK_LMENU, WM_SYSKEYDOWN, {"alt"})
        _fire(VK_LMENU, WM_SYSKEYUP, set())
        self.assertEqual(alt_masks, ["alt"])

    def test_auto_close_input_inactivity_timer_cancels_typing_like_esc(self) -> None:
        import copy
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        orig_data = copy.deepcopy(config._data)
        try:
            config._data["auto_close_input_enabled"] = False
            config._data["auto_close_input_sec"] = 20
            with patch.object(config, "save", return_value=None):
                win = MainWindow()
                try:
                    self.assertFalse(win.chk_auto_close_input.isChecked())
                    self.assertFalse(win.spin_auto_close_input_sec.isEnabled())
                    self.assertEqual(win.spin_auto_close_input_sec.value(), 20)

                    # Disabled: typing does not arm inactivity timer
                    win.keyboard_hook._is_typing = True
                    win._on_typing_mode_changed(True, "uk")
                    self.assertFalse(win._input_inactivity_timer.isActive())

                    # Enable and set custom timeout (15s) -> arms timer for 15000 ms on empty buffer
                    win.keyboard_hook._buffer = ""
                    win.chk_auto_close_input.setChecked(True)
                    win.spin_auto_close_input_sec.setValue(15)
                    self.assertTrue(win.spin_auto_close_input_sec.isEnabled())
                    self.assertTrue(config.get("auto_close_input_enabled"))
                    self.assertEqual(config.get("auto_close_input_sec"), 15)
                    self.assertTrue(win._input_inactivity_timer.isActive())
                    self.assertEqual(win._input_inactivity_timer.interval(), 15000)

                    # 1 accidental character -> timer stays armed
                    win.keyboard_hook._buffer = "w"
                    win._on_typing_text_changed("w", "en")
                    self.assertTrue(win._input_inactivity_timer.isActive())

                    # 2+ characters (actually typing a phrase) -> timer stops and timeout does NOT cancel
                    win.keyboard_hook._buffer = "При"
                    win._on_typing_text_changed("При", "uk")
                    self.assertFalse(win._input_inactivity_timer.isActive())
                    win._on_input_inactivity_timeout()
                    self.assertTrue(win.keyboard_hook.is_typing)

                    # Cleared back to empty -> timer re-arms and timeout cleanly turns off typing mode (like Esc)
                    win.keyboard_hook._buffer = ""
                    win._on_typing_text_changed("", "uk")
                    self.assertTrue(win._input_inactivity_timer.isActive())
                    win._on_input_inactivity_timeout()
                    self.assertFalse(win.keyboard_hook.is_typing)
                    self.assertFalse(win._input_inactivity_timer.isActive())
                finally:
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig_data

    def test_edge_tts_bounded_retries_cancel_and_warmup_tag(self) -> None:
        import io
        import queue
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QApplication
        import soundfile as sf
        import numpy as np
        from core.telegram_silero import SynthesisCancelledError
        from core.tts_manager import TTSEngineManager

        _app = QApplication.instance() or QApplication([])

        # Prepare valid tiny WAV bytes so sf.read succeeds without Edge-TTS network access
        wav_buf = io.BytesIO()
        sf.write(wav_buf, np.zeros(800, dtype=np.float32), 24000, format="WAV")
        wav_bytes = wav_buf.getvalue()

        captured_kwargs: list[dict] = []

        class _CommunicateNew:
            def __init__(
                self,
                text: str,
                voice: str = "",
                *,
                rate: str = "+0%",
                connector=None,
                proxy=None,
                connect_timeout: int | None = 10,
                receive_timeout: int | None = 60,
                max_retries: int = 2,
                retry_delay: float = 1.0,
            ) -> None:
                captured_kwargs.append({
                    "rate": rate,
                    "connect_timeout": connect_timeout,
                    "receive_timeout": receive_timeout,
                    "max_retries": max_retries,
                    "retry_delay": retry_delay,
                })

            async def stream(self):
                yield {"type": "audio", "data": wav_bytes}

        class _CommunicateOld:
            def __init__(self, text: str, voice: str = "", *, rate: str = "+0%", connector=None, proxy=None) -> None:
                captured_kwargs.append({"rate": rate})

            async def stream(self):
                yield {"type": "audio", "data": wav_bytes}

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        QObject.__init__(mgr)
        mgr._cancel_batch = False

        with (
            patch("core.proxy_helper.get_edge_tts_proxy_config", return_value=(None, None)),
            patch("edge_tts.Communicate", _CommunicateNew),
        ):
            samples, sr = mgr._synth_edge_tts("Тест", "uk-UA-OstapNeural", 1.0)
            self.assertEqual(sr, 24000)
            self.assertEqual(len(samples), 800)

        self.assertEqual(
            captured_kwargs[-1],
            {
                "rate": "+0%",
                "connect_timeout": 8,
                "receive_timeout": 15,
                "max_retries": 2,
                "retry_delay": 0.75,
            },
        )

        # Retired DariyaNeural maps to SvetlanaNeural and retries cleanly on ConnectionClosedBeforeAudio
        from edge_tts.exceptions import ConnectionClosedBeforeAudio
        from core.tts.specs import ONLINE_PROVIDERS

        self.assertFalse(
            any(v["id"] == "ru-RU-DariyaNeural" for v in ONLINE_PROVIDERS["edge"]["voices"])
        )
        retry_voices: list[str] = []

        class _CommunicateRetryOnClose:
            def __init__(self, text: str, voice: str = "", **_kw) -> None:
                retry_voices.append(voice)
                self._attempt = len(retry_voices)

            async def stream(self):
                if self._attempt == 1:
                    raise ConnectionClosedBeforeAudio("closed", close_code=1006, received=("turn.start", "response"))
                yield {"type": "audio", "data": wav_bytes}

        with (
            patch("core.proxy_helper.get_edge_tts_proxy_config", return_value=(None, None)),
            patch("edge_tts.Communicate", _CommunicateRetryOnClose),
        ):
            samples_retry, sr_retry = mgr._synth_edge_tts("Привіт", "ru-RU-DariyaNeural", 1.0)
            self.assertEqual(sr_retry, 24000)
            self.assertEqual(len(samples_retry), 800)
        self.assertEqual(retry_voices, ["ru-RU-SvetlanaNeural", "ru-RU-SvetlanaNeural"])

        # Older edge-tts (without max_retries/timeouts in signature) receives only supported kwargs
        captured_kwargs.clear()
        with (
            patch("core.proxy_helper.get_edge_tts_proxy_config", return_value=(None, None)),
            patch("edge_tts.Communicate", _CommunicateOld),
        ):
            samples2, sr2 = mgr._synth_edge_tts("Тест", "uk-UA-OstapNeural", 1.1)
            self.assertEqual(sr2, 24000)
            self.assertEqual(len(samples2), 800)
        self.assertEqual(captured_kwargs[-1], {"rate": "+10%"})

        # Cancel flag aborts prompt before hitting Edge-TTS network
        mgr._cancel_batch = True
        with (
            patch("core.proxy_helper.get_edge_tts_proxy_config", return_value=(None, None)),
            patch("edge_tts.Communicate", _CommunicateNew),
        ):
            with self.assertRaises(SynthesisCancelledError):
                mgr._synth_edge_tts("Скасування", "ru-RU-DmitryNeural", 1.0)

        # Warmup UI defer does not append duplicate ':ui_active' suffixes
        mgr_w = TTSEngineManager.__new__(TTSEngineManager)
        QObject.__init__(mgr_w)
        mgr_w._running = True
        mgr_w._is_synthesizing = False
        mgr_w._active_downloads = 0
        mgr_w._queue = queue.Queue()
        mgr_w._warmed_models = set()
        sched_calls: list[dict] = []

        with (
            patch.object(mgr_w, "_resolve_local_warmup_targets", return_value=[]),
            patch.object(mgr_w, "_resolve_online_warmup_targets", return_value=[("online:edge", "ru-RU-DmitryNeural", "edge", "primary")]),
            patch.object(mgr_w, "_dsp_needs_prewarm", return_value=False),
            patch.object(mgr_w, "_is_ui_recently_active", return_value=True),
            patch("core.tts_manager.audio_router") as router_mock,
            patch.object(mgr_w, "schedule_smart_warmup", side_effect=lambda **kw: sched_calls.append(kw)),
        ):
            router_mock.is_playing = False
            mgr_w._run_smart_warmup_locked(reason="selection_reader_changed:ui_active", retry=2)

        self.assertEqual(len(sched_calls), 1)
        self.assertEqual(sched_calls[0]["reason"], "selection_reader_changed:ui_active")
        self.assertEqual(sched_calls[0]["_retry"], 3)

    def test_edge_tts_friendly_error_and_separate_online_dialog_hint(self) -> None:
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QApplication, QLabel
        from core.tts.specs import is_network_or_download_error, is_online_tts_error
        from core.tts_manager import TTSEngineManager
        from ui.dialogs.language_and_errors import ErrorPopupDialog

        _app = QApplication.instance() or QApplication([])

        class ConnectionClosedBeforeAudio(Exception):
            pass

        class _FailingCommunicate:
            def __init__(self, text: str, voice: str = "", **_kw) -> None:
                pass

            async def stream(self):
                if False:
                    yield {}
                raise ConnectionClosedBeforeAudio(
                    "The service closed the connection before sending any audio (close code 1006, received: turn.start, response). "
                    "See https://github.com/rany2/edge-tts/blob/master/TROUBLESHOOTING.md"
                )

        mgr = TTSEngineManager.__new__(TTSEngineManager)
        QObject.__init__(mgr)
        mgr._cancel_batch = False

        with (
            patch("core.proxy_helper.get_edge_tts_proxy_config", return_value=(None, None)),
            patch("edge_tts.Communicate", _FailingCommunicate),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                mgr._synth_edge_tts("Привет", "ru-RU-DmitryNeural", 1.0)

        friendly_msg = str(ctx.exception)
        self.assertIn("ru-RU-DmitryNeural", friendly_msg)
        self.assertNotIn("rany2/edge-tts", friendly_msg)
        self.assertNotIn("turn.start", friendly_msg)

        # Online TTS errors are separated from model download errors
        self.assertTrue(is_online_tts_error(friendly_msg))
        self.assertTrue(is_online_tts_error("close code 1006, received: turn.start"))
        self.assertFalse(is_online_tts_error("Помилка завантаження моделі з huggingface.co: timeout"))
        self.assertFalse(is_online_tts_error("Бібліотека edge-tts не встановлена"))
        self.assertTrue(is_network_or_download_error("Помилка завантаження моделі з huggingface.co: timeout"))

        # ErrorPopupDialog shows online TTS advice for Edge-TTS error, NOT model download hint
        dlg_online = ErrorPopupDialog(friendly_msg)
        try:
            labels_online = " ".join(lbl.text() for lbl in dlg_online.findChildren(QLabel)).lower()
            self.assertIn("piper", labels_online)
            self.assertNotIn("завантажити файли", labels_online)
            self.assertNotIn("download error", labels_online)
        finally:
            dlg_online.close()
            dlg_online.deleteLater()

        # ErrorPopupDialog still shows download hint (dlg_058) for model download errors
        dlg_dl = ErrorPopupDialog("Download timed out from huggingface.co")
        try:
            labels_dl = " ".join(lbl.text() for lbl in dlg_dl.findChildren(QLabel)).lower()
            self.assertTrue(
                "завантажити файли" in labels_dl or "download error" in labels_dl,
                msg=f"Expected download hint in dialog labels, got: {labels_dl}",
            )
            self.assertNotIn("piper", labels_dl)
        finally:
            dlg_dl.close()
            dlg_dl.deleteLater()


class HotkeyErgonomicsAndConflictTests(unittest.TestCase):
    def test_ergonomic_default_hotkeys_and_disabled_hotkey_field_styles(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.config import DEFAULT_CONFIG
        from ui.main_window import MainWindow
        from ui.main_window.styles import MAIN_STYLESHEET

        self.assertEqual(DEFAULT_CONFIG["hotkey_toggle_input"], "Ctrl+Space")
        self.assertEqual(DEFAULT_CONFIG["hotkey_conversation_mode"], "Ctrl+Shift+Space")
        self.assertEqual(DEFAULT_CONFIG["hotkey_send"], "Enter")
        self.assertEqual(DEFAULT_CONFIG["hotkey_cancel"], "Esc")
        self.assertEqual(DEFAULT_CONFIG["hotkey_stop_tts"], "Alt+Shift+S")
        self.assertEqual(DEFAULT_CONFIG["hotkey_repeat_last"], "Alt+Shift+R")
        self.assertEqual(DEFAULT_CONFIG["hotkey_toggle_game_mode"], "Alt+Shift+G")
        self.assertEqual(DEFAULT_CONFIG["hotkey_read_selection"], "Alt+Shift+X")
        self.assertEqual(DEFAULT_CONFIG["hotkey_ocr_screen"], "Alt+Shift+Q")
        self.assertEqual(DEFAULT_CONFIG["hotkey_stop_chat_tts"], "")
        self.assertEqual(DEFAULT_CONFIG["hotkey_toggle_chat_tts"], "")

        self.assertIn("QLabel:disabled", MAIN_STYLESHEET)
        self.assertIn('QLineEdit[hotkeyField="true"]:disabled', MAIN_STYLESHEET)

        _app = QApplication.instance() or QApplication([])
        win = MainWindow.__new__(MainWindow)
        win.keyboard_hook = MagicMock()
        win.fallback_window = MagicMock()
        win._reconnect_signal = MagicMock()
        cfg_state: dict[str, object] = {}
        with (
            patch("ui.main_window.config.get", side_effect=lambda k, d=None: cfg_state.get(k, d)),
            patch("ui.main_window.config.set", side_effect=lambda k, v: cfg_state.__setitem__(k, v)),
            patch("ui.main_window.config.update", side_effect=lambda d, **_kw: cfg_state.update(d)),
            patch("ui.main_window.config.schedule_save"),
            patch("core.config.ConfigManager.data", new_callable=unittest.mock.PropertyMock, return_value=cfg_state),
        ):
            page = win._build_page_hotkeys()
            try:
                for edit in win._hk_edits.values():
                    self.assertTrue(bool(edit.property("hotkeyField")))
            finally:
                page.close()
                page.deleteLater()

    def test_find_hotkey_conflicts_across_all_sources_and_exclude_key(self) -> None:
        from ui.dialogs import find_hotkey_conflicts

        cfg = {
            "hotkey_stop_tts": "Alt+Shift+S",
            "hotkey_repeat_last": "Alt+Shift+R",
            "quick_phrases": [
                {"id": "qp_1", "title": "Привіт", "hotkey": "Alt+1"},
            ],
            "voice_presets": [
                {"id": "vp_1", "name": "Стрім", "hotkey": "Ctrl+1"},
            ],
            "reaction_commands": [
                {"id": "rc_1", "command": "хаха", "hotkey": "F8"},
            ],
        }

        # Modifier order normalization: Shift+Alt+S matches Alt+Shift+S
        self.assertEqual(len(find_hotkey_conflicts("Shift+Alt+S", cfg)), 1)
        self.assertEqual(find_hotkey_conflicts("Shift+Alt+S", cfg, exclude_key="config:hotkey_stop_tts"), [])

        # Quick phrase, voice preset, and reaction command conflicts
        qp_conf = find_hotkey_conflicts("Alt+1", cfg)
        self.assertTrue(any("Привіт" in c for c in qp_conf))
        self.assertEqual(find_hotkey_conflicts("Alt+1", cfg, exclude_key="quick_phrase:qp_1"), [])

        vp_conf = find_hotkey_conflicts("Ctrl+1", cfg)
        self.assertTrue(any("Стрім" in c for c in vp_conf))
        self.assertEqual(find_hotkey_conflicts("Ctrl+1", cfg, exclude_key="voice_preset:vp_1"), [])

        rc_conf = find_hotkey_conflicts("F8", cfg)
        self.assertTrue(any("хаха" in c for c in rc_conf))
        self.assertEqual(find_hotkey_conflicts("F8", cfg, exclude_key="reaction:rc_1"), [])

        # Non-conflicting & empty
        self.assertEqual(find_hotkey_conflicts("Alt+Shift+Z", cfg), [])
        self.assertEqual(find_hotkey_conflicts("", cfg), [])

    def test_hotkey_capture_dialog_warns_on_conflict_and_allows_retry_or_override(self) -> None:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from core.config import config
        from ui.dialogs import HotkeyCaptureDialog

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            config._data["hotkey_stop_tts"] = "Alt+Shift+S"
            config._data["hotkey_repeat_last"] = "Alt+Shift+R"
            hook = MagicMock()

            # 1) Choose another -> rejects conflict, resumes recording, does not accept
            dlg = HotkeyCaptureDialog(hook, "Alt+Shift+R", "Test", exclude_key="config:hotkey_repeat_last")
            try:
                hook.start_recording_hotkey.reset_mock()
                with patch.object(QMessageBox, "exec", return_value=0) as mock_exec:
                    with patch.object(QMessageBox, "clickedButton", return_value=None):
                        dlg._on_hotkey_captured("Alt+Shift+S")
                mock_exec.assert_called_once()
                self.assertIsNone(dlg.recorded_hotkey)
                hook.start_recording_hotkey.assert_called_once_with(double_mode=False)

                # 2) Assign anyway -> accepts conflict
                fake_assign_btn = object()

                def _fake_add_btn(_self, _text, role):
                    return fake_assign_btn if role == QMessageBox.ButtonRole.AcceptRole else object()

                with (
                    patch.object(QMessageBox, "addButton", _fake_add_btn),
                    patch.object(QMessageBox, "setDefaultButton"),
                    patch.object(QMessageBox, "exec", return_value=0),
                    patch.object(QMessageBox, "clickedButton", return_value=fake_assign_btn),
                ):
                    dlg._on_hotkey_captured("Alt+Shift+S")
                self.assertEqual(dlg.recorded_hotkey, "Alt+Shift+S")
            finally:
                dlg.close()
                dlg.deleteLater()
                QApplication.processEvents()
        finally:
            config._data = orig

    def test_hotkey_conflicts_without_id_french_trim_and_capture_check_svg(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.i18n import get_ui_language, set_ui_language
        from ui.dialogs import HotkeyCaptureDialog, QuickPhraseDialog, find_hotkey_conflicts

        cfg = {
            "hotkey_stop_tts": "Alt+Shift+S",
            "quick_phrases": [
                {"title": "Без ID 1", "hotkey": "Alt+1"},
                {"title": "Без ID 2", "hotkey": "Alt+2"},
            ],
        }
        self.assertEqual(
            find_hotkey_conflicts("Alt+1", cfg, exclude_key="quick_phrase_idx:0"),
            [],
        )
        other_conf = find_hotkey_conflicts("Alt+2", cfg, exclude_key="quick_phrase_idx:0")
        self.assertTrue(any("Без ID 2" in c for c in other_conf))

        prev_lang = get_ui_language()
        try:
            set_ui_language("fr")
            fr_conf = find_hotkey_conflicts("Alt+Shift+S", cfg)
            self.assertEqual(len(fr_conf), 1)
            self.assertFalse(fr_conf[0].endswith(":"))
            self.assertFalse(fr_conf[0].endswith((" ", "\u00a0")))
        finally:
            set_ui_language(prev_lang)

        _app = QApplication.instance() or QApplication([])
        hook = MagicMock()
        dlg = HotkeyCaptureDialog(hook, "", "Test")
        try:
            self.assertIn("check.svg", dlg.styleSheet())
        finally:
            dlg.close()
            dlg.deleteLater()

        qp_dlg = QuickPhraseDialog(hook, cfg["quick_phrases"][0], phrase_index=0)
        try:
            with patch("ui.dialogs.input_and_network.HotkeyCaptureDialog") as mock_hk_dlg:
                mock_inst = mock_hk_dlg.return_value
                mock_inst.exec.return_value = 0
                qp_dlg._record_hk()
                self.assertEqual(mock_hk_dlg.call_args.kwargs.get("exclude_key"), "quick_phrase_idx:0")
        finally:
            qp_dlg.close()
            qp_dlg.deleteLater()

    def test_apply_ui_language_live_closes_open_non_modal_dialogs(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog
        from core.config import config
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])
        orig = dict(config._data)
        try:
            with (
                patch.object(config, "save", return_value=None),
                patch("core.ocr_engine.is_ocr_installed", return_value=True),
            ):
                win = MainWindow()
                try:
                    win._open_ocr_appearance_dialog()
                    QApplication.processEvents()
                    reg = getattr(win, "_sv_non_modal_dialogs", {})
                    self.assertIn("ocr_appearance", reg)
                    app_dlg: QDialog = reg["ocr_appearance"]
                    self.assertTrue(app_dlg.isVisible())

                    state = {
                        "page_idx": 0,
                        "tts_subtab": 0,
                        "scroll_val": 0,
                        "test_text": "",
                        "typing_active": False,
                        "live_done": "",
                        "live_status": "",
                        "old_ready_status": "",
                        "obs_url": "",
                        "old_disabled": "",
                    }
                    win._apply_ui_language_live(state)
                    QApplication.processEvents()

                    self.assertEqual(getattr(win, "_sv_non_modal_dialogs", {}), {})
                    try:
                        self.assertFalse(app_dlg.isVisible())
                    except RuntimeError:
                        pass
                finally:
                    win.ocr_window.close()
                    win.ocr_window.deleteLater()
                    win.close()
                    win.deleteLater()
                    QApplication.processEvents()
        finally:
            config._data = orig

    def test_dialog_buttons_keep_styled_backgrounds_and_press_states(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton
        from ui.dialogs import (
            ApiGuideDialog,
            OnlineVoiceSamplesDialog,
            VoiceCloneGuideDialog,
            VoiceSamplesDialog,
            WordReplacementsDialog,
        )

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmpdir:
            sample_file = Path(tmpdir) / "voice.wav"
            sample_file.write_bytes(b"RIFF\x24\x00\x00\x00WAVE")
            ref_file = Path(tmpdir) / "ref.wav"
            ref_file.write_bytes(b"RIFF\x24\x00\x00\x00WAVE")

            clone_samples = [{"name": "Test Voice", "path": str(sample_file), "gender": "female", "is_custom": "1"}]
            demo_samples = [{"name": "Demo Voice", "path": str(sample_file), "ref_path": str(ref_file), "gender": "male"}]

            def _assert_btn_bg_and_press(btn: QPushButton, expected_norm: str, expected_press: str) -> None:
                norm_col = btn.grab().toImage().pixelColor(4, btn.height() // 2).name()
                self.assertEqual(norm_col, expected_norm)
                QTest.mousePress(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, btn.height() // 2))
                app.processEvents()
                press_col = btn.grab().toImage().pixelColor(4, btn.height() // 2).name()
                QTest.mouseRelease(btn, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(-10, -10))
                app.processEvents()
                self.assertEqual(press_col, expected_press)

            with (
                patch("core.audio_router.audio_router.prewarm_monitor_device", return_value=None),
                patch("core.audio_router.audio_router.begin_exclusive_playback", return_value=0),
                patch("core.tts_manager.tts_manager.play_sample_preview", return_value=None),
                patch("core.tts_manager.tts_manager.stop_current", return_value=None),
                patch("ui.dialogs.voice_samples.remove_custom_clone_sample", return_value=False),
                patch("ui.dialogs.ai_and_guides.confirm_and_open_external_url", return_value=False),
                patch("ui.dialogs.get_samples_for_engine", return_value=clone_samples),
                patch("ui.dialogs.get_clone_demo_samples", return_value=demo_samples),
                patch("ui.dialogs.get_online_samples_for_provider", return_value=clone_samples),
                patch("ui.dialogs.get_supported_online_providers_for_lang", return_value=["edge"]),
            ):
                # 1. Clone VoiceSamplesDialog: "Голоси для клонування" + "Приклад клонування"
                dlg_clone = VoiceSamplesDialog(
                    "omnivoice",
                    "OmniVoice",
                    on_select_sample=lambda _p: None,
                    allow_install=True,
                    selected_sample_path=str(sample_file),
                )
                try:
                    dlg_clone.show()
                    app.processEvents()
                    self.assertEqual(dlg_clone._container.objectName(), "samplesContainer")
                    btns = [b for b in dlg_clone._container.findChildren(QPushButton)]
                    self.assertEqual(len(btns), 3)
                    use_btn, play_btn, del_btn = btns
                    _assert_btn_bg_and_press(use_btn, "#10b981", "#047857")
                    _assert_btn_bg_and_press(play_btn, "#2d354e", "#222840")
                    _assert_btn_bg_and_press(del_btn, "#2e364c", "#1b2030")

                    # Switch to "Приклад клонування"
                    assert dlg_clone._mode_tabs is not None
                    dlg_clone._mode_tabs.setCurrentIndex(0)
                    app.processEvents()
                    demo_btns = [b for b in dlg_clone._container.findChildren(QPushButton)]
                    self.assertEqual(len(demo_btns), 2)
                    ref_btn, res_btn = demo_btns
                    _assert_btn_bg_and_press(ref_btn, "#2e364c", "#1b2030")
                    _assert_btn_bg_and_press(res_btn, "#2d354e", "#222840")
                finally:
                    dlg_clone.close()
                    dlg_clone.deleteLater()

                # 2. Non-clone VoiceSamplesDialog (e.g. Piper)
                dlg_piper = VoiceSamplesDialog("piper", "Piper")
                try:
                    dlg_piper.show()
                    app.processEvents()
                    piper_btns = [b for b in dlg_piper._container.findChildren(QPushButton)]
                    self.assertEqual(len(piper_btns), 2)
                    _assert_btn_bg_and_press(piper_btns[0], "#2d354e", "#222840")
                    _assert_btn_bg_and_press(piper_btns[1], "#2e364c", "#1b2030")
                finally:
                    dlg_piper.close()
                    dlg_piper.deleteLater()

                # 3. OnlineVoiceSamplesDialog
                dlg_online = OnlineVoiceSamplesDialog(initial_provider="edge", lang="uk")
                try:
                    dlg_online.show()
                    app.processEvents()
                    online_btns = [b for b in dlg_online._container.findChildren(QPushButton)]
                    self.assertEqual(len(online_btns), 1)
                    _assert_btn_bg_and_press(online_btns[0], "#2d354e", "#222840")
                finally:
                    dlg_online.close()
                    dlg_online.deleteLater()

            # 4. ApiGuideDialog card button
            dlg_guide = ApiGuideDialog(provider="openai")
            try:
                dlg_guide.show()
                app.processEvents()
                card_btns = [b for b in dlg_guide.findChildren(QPushButton) if b.objectName() != "primaryBtn"]
                self.assertGreaterEqual(len(card_btns), 1)
                _assert_btn_bg_and_press(card_btns[0], "#2e364c", "#1b2030")
            finally:
                dlg_guide.close()
                dlg_guide.deleteLater()

            # 5. WordReplacementsDialog row buttons
            dlg_wr = WordReplacementsDialog()
            try:
                dlg_wr._rules = [{"id": "1", "source": "afk", "target": "афека", "whole_word": True, "enabled": True}]
                dlg_wr._rebuild_list()
                dlg_wr.show()
                app.processEvents()
                row_btns = dlg_wr.rules_list.findChildren(QPushButton)
                self.assertEqual(len(row_btns), 2)
                for rb in row_btns:
                    _assert_btn_bg_and_press(rb, "#2e364c", "#1b2030")
            finally:
                dlg_wr.close()
                dlg_wr.deleteLater()

            # 6. VoiceCloneGuideDialog button styling + width/height shrink after grow
            dlg_clone_guide = VoiceCloneGuideDialog(engine_id="omnivoice", engine_title="OmniVoice")
            try:
                dlg_clone_guide.show()
                app.processEvents()
                _assert_btn_bg_and_press(dlg_clone_guide.copy_btn, "#2d354e", "#222840")
                dlg_clone_guide.resize(840, 680)
                app.processEvents()
                self.assertEqual(dlg_clone_guide.width(), 840)
                dlg_clone_guide.resize(460, 420)
                app.processEvents()
                self.assertEqual(dlg_clone_guide.width(), 460)
                self.assertEqual(dlg_clone_guide.height(), 420)
            finally:
                dlg_clone_guide.close()
                dlg_clone_guide.deleteLater()
            app.processEvents()

    def test_ocr_copy_button_keeps_single_icon_without_duplicate_emoji(self) -> None:
        from PySide6.QtWidgets import QApplication
        from ui.overlay_window.input_window import FallbackInputWindow

        app = QApplication.instance() or QApplication([])
        _ = app
        win = FallbackInputWindow(ocr_mode=True)
        try:
            win.input_edit.setPlainText("OCR sample text")
            self.assertEqual(win.copy_btn.text(), "")
            self.assertFalse(win.copy_btn.icon().isNull())

            win._on_copy_clicked()
            self.assertEqual(win.copy_btn.text(), "✓")
            self.assertTrue(win.copy_btn.icon().isNull())

            win._copy_feedback_timer.stop()
            win._reset_copy_btn_icon()
            self.assertEqual(win.copy_btn.text(), "")
            self.assertFalse(win.copy_btn.icon().isNull())

            win.retranslate_ui()
            for btn in (win.reaction_btn, win.copy_btn, win.send_btn, win.repeat_btn, win.stop_btn):
                self.assertEqual(btn.text(), "")
                self.assertFalse(btn.icon().isNull())
        finally:
            win.close()
            win.deleteLater()


    def test_gemini_auto_cascade_thinking_controls_model_filters_and_groq_migration(self) -> None:
        import json
        from unittest.mock import MagicMock
        from PySide6.QtWidgets import QApplication, QLabel
        from core.ai_corrector import (
            AI_PROVIDERS,
            GEMINI_AUTO_MODEL,
            _THINKING_MODE_CACHE,
            _call_ai_item,
            fetch_ai_provider_models,
        )
        from core.config import config
        from ui.dialogs import ApiGuideDialog

        app = QApplication.instance() or QApplication([])
        _ = app
        self.assertNotIn("groq", AI_PROVIDERS)
        self.assertNotIn("mistral", AI_PROVIDERS)
        self.assertEqual(AI_PROVIDERS["gemini"]["default_model"], GEMINI_AUTO_MODEL)

        # 1. Legacy Groq items in config.json are migrated cleanly
        migrated, _ = config._merge_loaded_dict(
            {
                "ai_items": [
                    {"id": "legacy_groq", "provider": "groq", "api_key": "gsk_old"},
                    {"id": "gem_1", "provider": "gemini", "api_key": "AQ.ok"},
                ],
                "ai_primary_id": "legacy_groq",
                "ai_fallback_id": "gem_1",
            }
        )
        self.assertEqual([x["id"] for x in migrated["ai_items"]], ["gem_1"])
        self.assertEqual(migrated["ai_primary_id"], "gem_1")
        self.assertEqual(migrated["ai_fallback_id"], "")

        _THINKING_MODE_CACHE.clear()

        # 2. Gemini Auto: 2 rounds across 3.5-flash-lite (minimal) -> 3.1-flash-lite (minimal) -> 3.6-flash (low)
        def _mk_resp(status, payload):
            r = MagicMock()
            r.status_code = status
            r.json.return_value = payload
            r.text = json.dumps(payload)
            return r

        auto_calls: list[tuple[str, dict]] = []

        def _fake_auto_post(url, **kwargs):
            body = kwargs["json"]
            auto_calls.append((url, body))
            # Fail first pass (3 calls) + first 2 calls of second pass -> succeed on round 2 gemini-3.6-flash
            if len(auto_calls) < 6:
                return _mk_resp(429, {"error": {"message": "Rate limit exceeded"}})
            return _mk_resp(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "hidden thought", "thought": True},
                                    {"text": "Привіт, світ!"},
                                ]
                            }
                        }
                    ]
                },
            )

        fake_sess_auto = MagicMock()
        fake_sess_auto.post.side_effect = _fake_auto_post

        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector._get_ai_http_session", return_value=fake_sess_auto),
        ):
            out = _call_ai_item(
                {"provider": "gemini", "api_key": "AQ.test-key", "model": GEMINI_AUTO_MODEL},
                "привет",
                "Fix spelling",
            )
            self.assertEqual(out, "Привіт, світ!")
            self.assertEqual(len(auto_calls), 6)
            expected_models = [
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
                "gemini-3.6-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
                "gemini-3.6-flash",
            ]
            expected_levels = ["minimal", "minimal", "low", "minimal", "minimal", "low"]
            for (u, body), exp_m, exp_lvl in zip(auto_calls, expected_models, expected_levels):
                self.assertIn(f"/models/{exp_m}:generateContent", u)
                self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": exp_lvl})

        # Hard billing/auth error (402) aborts immediately on first model without looping 6 times
        fake_sess_402 = MagicMock()
        fake_sess_402.post.return_value = _mk_resp(402, {"error": {"message": "Prepayment depleted"}})
        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector._get_ai_http_session", return_value=fake_sess_402),
        ):
            with self.assertRaises(RuntimeError):
                _call_ai_item({"provider": "gemini", "api_key": "AQ.bad", "model": GEMINI_AUTO_MODEL}, "hi", "p")
            self.assertEqual(fake_sess_402.post.call_count, 1)

        # 2b. Manual gemini-3.6-flash uses low; HTTP 400 on minimal downgrades to low and caches it for Auto too
        _THINKING_MODE_CACHE.clear()
        sess_36 = MagicMock()
        sess_36.post.return_value = _mk_resp(200, {"candidates": [{"content": {"parts": [{"text": "OK36"}]}}]})
        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector._get_ai_http_session", return_value=sess_36),
        ):
            self.assertEqual(
                _call_ai_item({"provider": "gemini", "api_key": "AQ.k", "model": "gemini-3.6-flash"}, "hi", "p"),
                "OK36",
            )
            self.assertEqual(
                sess_36.post.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"],
                {"thinkingLevel": "low"},
            )

        _THINKING_MODE_CACHE.clear()
        sess_downgrade = MagicMock()
        sess_downgrade.post.side_effect = [
            _mk_resp(400, {"error": {"message": "Thinking level minimal is not supported"}}),
            _mk_resp(200, {"candidates": [{"content": {"parts": [{"text": "Recovered"}]}}]}),
            _mk_resp(200, {"candidates": [{"content": {"parts": [{"text": "AutoReused"}]}}]}),
        ]
        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector._get_ai_http_session", return_value=sess_downgrade),
        ):
            self.assertEqual(
                _call_ai_item({"provider": "gemini", "api_key": "AQ.k", "model": "gemini-3.5-flash-lite"}, "hi", "p"),
                "Recovered",
            )
            self.assertEqual(
                sess_downgrade.post.call_args_list[1].kwargs["json"]["generationConfig"]["thinkingConfig"],
                {"thinkingLevel": "low"},
            )
            self.assertEqual(
                _call_ai_item({"provider": "gemini", "api_key": "AQ.k", "model": GEMINI_AUTO_MODEL}, "hi", "p"),
                "AutoReused",
            )
            self.assertEqual(
                sess_downgrade.post.call_args_list[2].kwargs["json"]["generationConfig"]["thinkingConfig"],
                {"thinkingLevel": "low"},
            )

        # 3. Provider thinking minimization & fallback cache (OpenAI gpt-5, OpenRouter, Z.ai, Ollama, local_api)
        _THINKING_MODE_CACHE.clear()
        fake_sess_think = MagicMock()
        fake_sess_think.post.side_effect = [
            # OpenAI gpt-5-mini: none -> 400 -> minimal -> ok
            _mk_resp(400, {"error": {"message": "Unsupported value reasoning_effort='none'"}}),
            _mk_resp(200, {"choices": [{"message": {"content": "Ok1"}}]}),
            # OpenRouter: enabled=False -> 400 reasoning -> effort=low -> ok
            _mk_resp(400, {"error": {"message": "reasoning cannot be disabled"}}),
            _mk_resp(200, {"choices": [{"message": {"content": "Ok2"}}]}),
            # Z.ai: thinking disabled -> ok
            _mk_resp(200, {"choices": [{"message": {"content": "Ok3"}}]}),
            # Ollama gpt-oss via /api/show -> low -> /api/chat ok
            _mk_resp(200, {"capabilities": ["completion", "thinking"]}),
            _mk_resp(200, {"message": {"content": "Ok4"}}),
            # local_api: chat_template_kwargs -> 400 -> retry without -> ok
            _mk_resp(400, {"error": {"message": "unknown field chat_template_kwargs"}}),
            _mk_resp(200, {"choices": [{"message": {"content": "Ok5"}}]}),
        ]
        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector._get_ai_http_session", return_value=fake_sess_think),
        ):
            self.assertEqual(
                _call_ai_item({"provider": "openai", "api_key": "sk-t", "model": "gpt-5-mini"}, "hi", "p"),
                "Ok1",
            )
            self.assertEqual(fake_sess_think.post.call_args_list[1].kwargs["json"].get("reasoning_effort"), "minimal")

            self.assertEqual(
                _call_ai_item({"provider": "openrouter", "api_key": "or-t", "model": "deepseek/r1"}, "hi", "p"),
                "Ok2",
            )
            self.assertEqual(fake_sess_think.post.call_args_list[3].kwargs["json"].get("reasoning"), {"effort": "low"})

            self.assertEqual(
                _call_ai_item({"provider": "zai", "api_key": "z-t", "model": "glm-4.5-flash"}, "hi", "p"),
                "Ok3",
            )
            self.assertEqual(fake_sess_think.post.call_args_list[4].kwargs["json"].get("thinking"), {"type": "disabled"})

            self.assertEqual(
                _call_ai_item({"provider": "ollama", "model": "gpt-oss:20b"}, "hi", "p"),
                "Ok4",
            )
            self.assertEqual(fake_sess_think.post.call_args_list[6].kwargs["json"].get("think"), "low")

            self.assertEqual(
                _call_ai_item({"provider": "local_api", "base_url": "http://127.0.0.1:1234/v1", "model": "qwen3-4b"}, "hi", "p"),
                "Ok5",
            )
            self.assertNotIn("chat_template_kwargs", fake_sess_think.post.call_args_list[8].kwargs["json"])

        # 4. Filtered model lists (Gemini, OpenAI, DeepSeek, Z.ai, OpenRouter)
        gem_models = _mk_resp(
            200,
            {
                "models": [
                    {"name": "models/gemini-1.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-4-hydrogen", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-helium", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemma-4-26b-a4b-it", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.6-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.1-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                ]
            },
        )
        oai_models = _mk_resp(200, {"data": [{"id": "o3-mini"}, {"id": "gpt-5-pro"}, {"id": "gpt-4o-mini"}, {"id": "gpt-4.1-mini"}]})
        ds_models = _mk_resp(200, {"data": [{"id": "deepseek-reasoner"}, {"id": "deepseek-chat"}]})
        zai_models = _mk_resp(200, {"data": [{"id": "glm-5.3-flashx-legal"}, {"id": "glm-5.3-flash"}]})
        or_models = _mk_resp(200, {"data": [{"id": "deepseek/deepseek-r1"}, {"id": "qwen/qwen-coder"}, {"id": "openai/gpt-4o-mini"}]})
        with (
            patch("core.ai_corrector.get_active_api_proxies", return_value=None),
            patch("core.ai_corrector.requests.get", side_effect=[gem_models, oai_models, ds_models, zai_models, or_models]),
        ):
            self.assertEqual(
                fetch_ai_provider_models("gemini", api_key="AQ.test"),
                [GEMINI_AUTO_MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash"],
            )
            self.assertEqual(fetch_ai_provider_models("openai", api_key="sk-t"), ["gpt-4o-mini", "gpt-4.1-mini"])
            self.assertEqual(fetch_ai_provider_models("deepseek", api_key="ds-t"), ["deepseek-chat"])
            self.assertEqual(fetch_ai_provider_models("zai", api_key="z-t"), ["glm-4.5-flash", "glm-4.7-flash", "glm-5.3-flash"])
            self.assertEqual(fetch_ai_provider_models("openrouter", api_key="or-t"), ["openai/gpt-4o-mini"])

        # 5. ApiGuideDialog separation + updated Gemini Auto text
        from core.i18n import tr as _tr

        dlg = ApiGuideDialog(provider="gemini")
        try:
            labels = " ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
            self.assertIn("Projects", labels)
            self.assertIn("AQ...", labels)
            self.assertIn(_tr("ai.model.auto_recommended", "Авто (рекомендовано)"), labels)
        finally:
            dlg.close()
            dlg.deleteLater()

        dlg_tts_oai = ApiGuideDialog(provider="openai")
        dlg_llm_oai = ApiGuideDialog(provider="openai", prefer_ai=True)
        try:
            tts_labels = " ".join(lbl.text() for lbl in dlg_tts_oai.findChildren(QLabel))
            llm_labels = " ".join(lbl.text() for lbl in dlg_llm_oai.findChildren(QLabel))
            self.assertIn("tts-1", tts_labels)
            self.assertIn("gpt-4o-mini", llm_labels)
            self.assertNotIn("tts-1", llm_labels)
        finally:
            dlg_tts_oai.close()
            dlg_tts_oai.deleteLater()
            dlg_llm_oai.close()
            dlg_llm_oai.deleteLater()


class TrayErrorSuppressionAndDeferredDialogsTests(unittest.TestCase):
    def test_tray_background_error_popups_and_deferred_startup_dialogs(self) -> None:
        from unittest.mock import MagicMock, patch
        from PySide6.QtWidgets import QApplication, QLabel
        from ui.main_window import MainWindow

        _app = QApplication.instance() or QApplication([])

        dummy = MainWindow.__new__(MainWindow)
        dummy._error_popup_open = False
        dummy._pending_startup_update = None
        dummy._pending_crash_report_args = None
        dummy._sidebar_compact = False
        dummy.live_status_label = QLabel("Система готова")
        dummy.overlay = object()
        dummy.fallback_window = object()
        dummy.ocr_window = object()
        dummy.isVisible = MagicMock(return_value=False)
        dummy.isMinimized = MagicMock(return_value=False)

        with patch("ui.dialogs.ErrorPopupDialog") as mock_err_dlg:
            # 1. Hidden in tray -> no popup, status + tooltip updated
            with patch("ui.main_window.window.QApplication.activeWindow", return_value=dummy):
                dummy._on_tts_error("Edge-TTS rate limited for now")
            mock_err_dlg.assert_not_called()
            self.assertTrue(dummy.live_status_label.text().startswith("⚠️ "))
            self.assertEqual(dummy.live_status_label.toolTip(), "Edge-TTS rate limited for now")

            # 2. Minimized -> no popup
            dummy.isVisible.return_value = True
            dummy.isMinimized.return_value = True
            with patch("ui.main_window.window.QApplication.activeWindow", return_value=dummy):
                dummy._on_tts_error("Another error while minimized")
            mock_err_dlg.assert_not_called()

            # 3. In another app/game (activeWindow is None) -> no popup
            dummy.isMinimized.return_value = False
            with patch("ui.main_window.window.QApplication.activeWindow", return_value=None):
                dummy._on_tts_error("Game active error")
            mock_err_dlg.assert_not_called()

            # 4. Typing overlay / fallback / OCR window active -> no popup
            for non_modal in (dummy.overlay, dummy.fallback_window, dummy.ocr_window):
                with patch("ui.main_window.window.QApplication.activeWindow", return_value=non_modal):
                    dummy._on_tts_error("Overlay active error")
            mock_err_dlg.assert_not_called()

            # 5. MainWindow visible & foreground -> ErrorPopupDialog opens, unless already open
            with patch("ui.main_window.window.QApplication.activeWindow", return_value=dummy):
                dummy._on_tts_error("Visible foreground error")
            mock_err_dlg.assert_called_once()
            mock_err_dlg.return_value.exec.assert_called_once()

            dummy._error_popup_open = True
            with patch("ui.main_window.window.QApplication.activeWindow", return_value=dummy):
                dummy._on_tts_error("Stacked error")
            mock_err_dlg.assert_called_once()
            dummy._error_popup_open = False

        # 6. Status update clears error tooltip on normal status
        dummy._on_tts_status_changed("Система готова")
        self.assertEqual(dummy.live_status_label.toolTip(), "")

        # 7. Deferred startup update & crash report when hidden, flushed when visible
        dummy.isVisible.return_value = False
        dummy._open_update_dialog = MagicMock()
        fake_release = object()
        dummy._on_startup_update_found(fake_release)
        self.assertIs(dummy._pending_startup_update, fake_release)
        dummy._open_update_dialog.assert_not_called()

        dummy.schedule_deferred_crash_report(
            {"kind": "crash", "summary": "Boom"},
            data_dir=".",
            crash_log_path="crash.log",
            logs_dir="logs",
            app_version="1.3.0",
            repo_url="https://example.com",
        )
        self.assertIsNotNone(dummy._pending_crash_report_args)

        with patch("ui.dialogs.CrashReportDialog") as mock_crash_dlg:
            # Still hidden -> does not flush
            dummy._flush_deferred_startup_dialogs()
            mock_crash_dlg.assert_not_called()
            dummy._open_update_dialog.assert_not_called()

            # Now shown -> flushes both
            dummy.isVisible.return_value = True
            dummy._flush_deferred_startup_dialogs()
            mock_crash_dlg.assert_called_once()
            mock_crash_dlg.return_value.exec.assert_called_once()
            dummy._open_update_dialog.assert_called_once_with(initial_release=fake_release)
            self.assertIsNone(dummy._pending_crash_report_args)
            self.assertIsNone(dummy._pending_startup_update)

        # 8. Viewer chat TTS errors must never emit error_occurred; non-viewer errors emit synth_error before error_occurred
        import core.tts_manager as tm_mod

        mgr = tm_mod.TTSEngineManager()
        mgr._running = True
        captured_signals: list[tuple[str, str]] = []
        mgr.error_occurred.connect(lambda m: captured_signals.append(("error", m)))
        mgr.status_changed.connect(lambda s: captured_signals.append(("status", s)))

        class _StopWorkerLoop(BaseException):
            pass

        calls = {"n": 0}

        def _fake_get(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return ("viewer text", False, True, False, True, "edge", "", None, "viewer1", "msg1")
            if calls["n"] == 2:
                return ("user text", False, True, False, False, "edge", "", None, "", "")
            raise _StopWorkerLoop()

        with (
            patch.object(mgr._queue, "get", side_effect=_fake_get),
            patch.object(mgr._queue, "task_done", return_value=None),
            patch.object(mgr, "_synthesize_with_fallback", side_effect=RuntimeError("boom-rate-limit")),
        ):
            try:
                mgr._worker_loop()
            except _StopWorkerLoop:
                pass

        # Viewer chat failure -> only status ⚠️, NO error_occurred
        error_events = [v for k, v in captured_signals if k == "error"]
        self.assertEqual(len(error_events), 1)
        self.assertIn("boom-rate-limit", error_events[0])
        err_idx = captured_signals.index(("error", error_events[0]))
        self.assertEqual(captured_signals[err_idx - 1][0], "status")
        self.assertTrue(any(k == "status" and v.startswith("⚠️ ") for k, v in captured_signals[:err_idx]))

        # 9. Windows tray notification when backgrounded & NOT in game/fullscreen, throttled, click opens popup
        from PySide6.QtWidgets import QSystemTrayIcon

        dummy._pending_error_popup = None
        dummy._last_error_toast_ts = 0.0
        dummy._tray_toast_kind = ""
        dummy._flush_deferred_scheduled = False
        dummy.tray = MagicMock()
        dummy.tray.isVisible.return_value = True
        dummy.isVisible.return_value = False
        dummy.isMinimized.return_value = False
        dummy.restore_from_tray = MagicMock(side_effect=lambda: dummy.isVisible.__setattr__("return_value", True))

        with patch("core.win_api.is_foreground_game_or_fullscreen", return_value=False):
            dummy._on_tts_error("Edge-TTS timeout error 1")
            dummy._on_tts_error("Edge-TTS timeout error 2")

        dummy.tray.showMessage.assert_called_once()
        toast_args = dummy.tray.showMessage.call_args[0]
        self.assertIn("SilentVoice", toast_args[0])
        self.assertEqual(toast_args[2], QSystemTrayIcon.MessageIcon.Warning)
        self.assertEqual(dummy._pending_error_popup[1], "Edge-TTS timeout error 2")

        # When in game/fullscreen -> NO tray toast, but still saved as pending
        dummy.tray.showMessage.reset_mock()
        dummy._last_error_toast_ts = 0.0
        with patch("core.win_api.is_foreground_game_or_fullscreen", return_value=True):
            dummy._on_tts_error("Error during fullscreen game")
        dummy.tray.showMessage.assert_not_called()
        self.assertEqual(dummy._pending_error_popup[1], "Error during fullscreen game")

        # Clicking Windows toast restores window and shows pending ErrorPopupDialog
        with patch("ui.dialogs.ErrorPopupDialog") as mock_err_dlg:
            dummy._on_tray_message_clicked()
            dummy.restore_from_tray.assert_called_once()
            mock_err_dlg.assert_called_once()
            self.assertEqual(mock_err_dlg.call_args[0][0], "Error during fullscreen game")
            mock_err_dlg.return_value.exec.assert_called_once()
        self.assertIsNone(dummy._pending_error_popup)

        # Defer error when hidden -> flush when window becomes visible via _flush_deferred_startup_dialogs
        dummy.isVisible.return_value = False
        with patch("core.win_api.is_foreground_game_or_fullscreen", return_value=True):
            dummy._on_tts_error("Error waiting for window open")
        with patch("ui.dialogs.ErrorPopupDialog") as mock_err_dlg:
            dummy.isVisible.return_value = True
            dummy._flush_deferred_startup_dialogs()
            mock_err_dlg.assert_called_once()
            self.assertEqual(mock_err_dlg.call_args[0][0], "Error waiting for window open")
            mock_err_dlg.return_value.exec.assert_called_once()
        self.assertIsNone(dummy._pending_error_popup)

    def test_is_foreground_game_or_fullscreen_cases(self) -> None:
        import os
        from unittest.mock import MagicMock, patch
        import core.win_api as wa

        fake_user32 = MagicMock()
        fake_shell32 = MagicMock()
        fake_kernel32 = MagicMock()
        fake_user32.GetForegroundWindow.return_value = 12345
        fake_user32.IsIconic.return_value = 0
        fake_user32.InSendMessageEx.return_value = 0
        fake_user32.MonitorFromWindow.return_value = 999
        fake_user32.GetMonitorInfoW.return_value = 1
        fake_user32.GetWindowRect.return_value = 1

        def _fake_pid(hwnd, byref_pid):
            byref_pid._obj.value = os.getpid() + 100

        fake_user32.GetWindowThreadProcessId.side_effect = _fake_pid

        # Helper to simulate ctypes structures populated by Win32 calls
        def _run_case(*, class_name: str, quns: int, win_rect, mon_rect, work_rect, style: int, game_active: bool = False):
            def _fake_cls(hwnd, buf, n):
                buf.value = class_name
                return len(class_name)

            def _fake_quns(byref_st):
                byref_st._obj.value = quns
                return 0

            def _fake_mon(mon, ptr):
                mi = ctypes.cast(ptr, ctypes.POINTER(wa._MONITORINFO)).contents
                mi.rcMonitor.left, mi.rcMonitor.top, mi.rcMonitor.right, mi.rcMonitor.bottom = mon_rect
                mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom = work_rect
                return 1

            def _fake_wr(hwnd, byref_wr):
                wr = ctypes.cast(byref_wr, ctypes.POINTER(wa.wintypes.RECT)).contents
                wr.left, wr.top, wr.right, wr.bottom = win_rect
                return 1

            fake_user32.GetClassNameW.side_effect = _fake_cls
            fake_shell32.SHQueryUserNotificationState.side_effect = _fake_quns
            fake_user32.GetMonitorInfoW.side_effect = _fake_mon
            fake_user32.GetWindowRect.side_effect = _fake_wr
            fake_user32.GetWindowLongW.return_value = style

            with (
                patch.object(wa, "user32", fake_user32),
                patch.object(wa, "shell32", fake_shell32),
                patch.object(wa, "kernel32", fake_kernel32),
                patch.object(wa, "_WIN32_GAME_PROTOS_READY", True),
                patch.object(wa, "is_foreground_game_active", return_value=game_active),
            ):
                return wa.is_foreground_game_or_fullscreen()

        import ctypes

        # 1. Desktop (Progman) -> False even if rect covers monitor
        self.assertFalse(
            _run_case(
                class_name="Progman",
                quns=5,
                win_rect=(0, 0, 1920, 1080),
                mon_rect=(0, 0, 1920, 1080),
                work_rect=(0, 0, 1920, 1040),
                style=0,
            )
        )
        # 2. Normal maximized browser/window (stops at work area above taskbar, QUNS_ACCEPTS_NOTIFICATIONS=5) -> False
        self.assertFalse(
            _run_case(
                class_name="Chrome_WidgetWin_1",
                quns=5,
                win_rect=(0, 0, 1920, 1040),
                mon_rect=(0, 0, 1920, 1080),
                work_rect=(0, 0, 1920, 1040),
                style=0x00C00000,
            )
        )
        # 3. Fullscreen YouTube / video (covers full monitor while taskbar occupies bottom) -> True
        self.assertTrue(
            _run_case(
                class_name="Chrome_WidgetWin_1",
                quns=5,
                win_rect=(0, 0, 1920, 1080),
                mon_rect=(0, 0, 1920, 1080),
                work_rect=(0, 0, 1920, 1040),
                style=0x00C00000,
            )
        )
        # 4. QUNS_BUSY (2) -> True
        self.assertTrue(
            _run_case(
                class_name="Chrome_WidgetWin_1",
                quns=2,
                win_rect=(100, 100, 1000, 800),
                mon_rect=(0, 0, 1920, 1080),
                work_rect=(0, 0, 1920, 1040),
                style=0x00C00000,
            )
        )
        # 5. Game active -> True
        self.assertTrue(
            _run_case(
                class_name="GameWnd",
                quns=5,
                win_rect=(0, 0, 800, 600),
                mon_rect=(0, 0, 1920, 1080),
                work_rect=(0, 0, 1920, 1040),
                style=0x00C00000,
                game_active=True,
            )
        )


class RcSegmentsPrefetchTests(unittest.TestCase):
    def test_rc_segments_prefetch_timing_cancel_and_stop(self) -> None:
        import concurrent.futures as _cf
        import re as _re
        import time as _t
        import numpy as np
        import core.tts_manager as tm_mod

        class _StopLoop(BaseException):
            pass

        class _FakeRcSpec:
            tag = "[хаха]"
            emoji = ""
            aliases = ()
            descriptions = {}
            labels = {}
            label = "хаха"
            audio_file = "fake.wav"

        sample_audio = np.ones(800, dtype=np.float32)

        def _run_case(mode: str):
            mgr = tm_mod.TTSEngineManager()
            mgr._running = True
            events: list[tuple[str, str]] = []
            statuses: list[str] = []
            shutdown_calls: list[tuple[bool, bool]] = []
            played: list[str] = []
            mgr.status_changed.connect(statuses.append)

            orig_tpe = _cf.ThreadPoolExecutor

            class _TrackedPool(orig_tpe):
                def shutdown(self, wait=True, *, cancel_futures=False):
                    shutdown_calls.append((bool(wait), bool(cancel_futures)))
                    return super().shutdown(wait=wait, cancel_futures=cancel_futures)

            calls = {"q": 0}

            def _fake_get(*args, **kwargs):
                calls["q"] += 1
                if calls["q"] == 1:
                    return ("[хаха] First sentence is ready here! Second sentence starts right now!", False, True, False, False, "piper", "", None, "", "")
                raise _StopLoop()

            def _fake_synth(txt, *args, **kwargs):
                events.append(("synth", txt))
                return sample_audio, 24000, None

            def _fake_play(samples, sr, *, subtitle_text="", **kwargs):
                events.append(("play_start", subtitle_text))
                played.append(subtitle_text)
                _t.sleep(0.035)
                if mode == "cancel":
                    mgr._cancel_batch = True
                elif mode == "stop":
                    mgr._running = False
                events.append(("play_end", subtitle_text))

            with (
                patch.object(mgr._queue, "get", side_effect=_fake_get),
                patch.object(mgr._queue, "task_done", return_value=None),
                patch.object(tm_mod.concurrent_futures, "ThreadPoolExecutor", _TrackedPool),
                patch("core.omnivoice_tags.build_active_reaction_specs", return_value=[_FakeRcSpec()]),
                patch(
                    "core.omnivoice_tags.split_text_for_reaction_playback",
                    return_value=[
                        ("audio", "fake.wav", "[хаха]"),
                        ("text", "First sentence is ready here! Second sentence starts right now!", ""),
                    ],
                ),
                patch("core.omnivoice_tags.format_tags_for_display", return_value="[хаха] First sentence"),
                patch.object(mgr, "_load_reaction_audio_samples", return_value=(None, 0)),
                patch.object(mgr, "_synthesize_with_fallback", side_effect=_fake_synth),
                patch.object(mgr, "_play_with_synced_obs", side_effect=_fake_play),
            ):
                try:
                    mgr._worker_loop()
                except _StopLoop:
                    pass
            return events, statuses, shutdown_calls, played

        # 1. Overlap prefetch + accurate synth_ms (excludes chunk 1's 35ms playback sleep)
        ev_ok, st_ok, sd_ok, pl_ok = _run_case("normal")
        self.assertEqual(len(pl_ok), 2)
        self.assertEqual(sd_ok, [(True, True)])
        self.assertLess(
            ev_ok.index(("synth", "Second sentence starts right now!")),
            ev_ok.index(("play_end", "First sentence is ready here!")),
        )
        speak_ms_vals = [
            int(m.group(1))
            for s in st_ok
            for m in (_re.search(r"\((\d+)\s*(?:мс|ms)\)", s),)
            if m is not None
        ]
        self.assertGreaterEqual(len(speak_ms_vals), 2)
        self.assertLess(speak_ms_vals[1], 25)

        # 2. Cancel during chunk 1 playback -> chunk 2 does not play & shutdown(wait=False)
        _, _, sd_cancel, pl_cancel = _run_case("cancel")
        self.assertEqual(pl_cancel, ["First sentence is ready here!"])
        self.assertEqual(sd_cancel, [(False, True)])

        # 3. Stop worker (_running=False with _cancel_batch=False) -> chunk 2 does not play & shutdown(wait=False)
        _, _, sd_stop, pl_stop = _run_case("stop")
        self.assertEqual(pl_stop, ["First sentence is ready here!"])
        self.assertEqual(sd_stop, [(False, True)])


if __name__ == "__main__":
    unittest.main()
