from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.omnivoice_tags import (
    OMNIVOICE_ALL_OFFICIAL_TAGS,
    OMNIVOICE_REACTION_TAGS,
    backspace_trailing_omnivoice_tag,
    build_active_reaction_specs,
    complete_slash_command,
    expand_omnivoice_tags,
    extract_active_slash_query,
    format_tags_for_display,
    get_default_reaction_commands,
    get_spec_display_label,
    get_tag_description,
    is_reaction_item_playable,
    match_reaction_tags,
    replace_active_slash_with_tag,
    sanitize_reaction_command_name,
    split_text_for_reaction_playback,
    strip_omnivoice_tags,
)


class OmniVoiceTagsLogicTests(unittest.TestCase):
    def test_extract_active_slash_backslash_pipe_queries(self) -> None:
        self.assertEqual(extract_active_slash_query("/"), ("", ""))
        self.assertEqual(extract_active_slash_query("\\"), ("", ""))
        self.assertEqual(extract_active_slash_query("|"), ("", ""))
        self.assertEqual(extract_active_slash_query("/с"), ("", "с"))
        self.assertEqual(extract_active_slash_query("Привіт \\зі"), ("Привіт ", "зі"))
        self.assertEqual(extract_active_slash_query("Привіт |вау"), ("Привіт ", "вау"))
        self.assertEqual(extract_active_slash_query("Привіт 😂\\"), ("Привіт 😂", ""))
        self.assertEqual(extract_active_slash_query("😮‍💨/с"), ("😮‍💨", "с"))
        self.assertEqual(extract_active_slash_query("[дзвінок]|"), ("[дзвінок]", ""))
        self.assertIsNone(extract_active_slash_query("Привіт /сміх "))
        self.assertIsNone(extract_active_slash_query("Привіт \\сміх "))
        self.assertIsNone(extract_active_slash_query("1/2"))
        self.assertIsNone(extract_active_slash_query(r"C:\Users\test"))
        self.assertIsNone(extract_active_slash_query("foo|bar"))
        self.assertIsNone(extract_active_slash_query("https://example.com/path"))
        self.assertIsNone(extract_active_slash_query("Привіт"))

    def test_match_reaction_tags_multilingual_and_descriptions(self) -> None:
        all_tags = match_reaction_tags("", "uk")
        self.assertEqual(len(all_tags), len(OMNIVOICE_REACTION_TAGS))
        for spec in all_tags:
            for lang in ("uk", "en", "ru", "de", "es", "fr", "pl"):
                self.assertTrue(get_tag_description(spec, lang))
        self.assertEqual(match_reaction_tags("с", "uk")[0].tag, "[laughter]")
        self.assertEqual(match_reaction_tags("взд", "ru")[0].tag, "[sigh]")
        self.assertEqual(match_reaction_tags("lol", "uk")[0].tag, "[laughter]")
        self.assertEqual(match_reaction_tags("wow", "en")[0].tag, "[surprise-wa]")
        self.assertEqual(match_reaction_tags("хмф", "uk")[0].tag, "[dissatisfaction-hnn]")
        self.assertEqual(match_reaction_tags("zzzz_none", "uk"), [])

    def test_complete_and_replace_slash_commands(self) -> None:
        self.assertEqual(complete_slash_command("Ого /с", "uk"), "Ого [laughter] ")
        self.assertEqual(complete_slash_command("Ого \\с", "uk"), "Ого [laughter] ")
        self.assertEqual(complete_slash_command("Ого |с", "uk"), "Ого [laughter] ")
        self.assertEqual(complete_slash_command("\\", "uk", selected_index=1), "[sigh] ")
        self.assertEqual(
            complete_slash_command("Привіт \\сміх", "uk", exact_only=True),
            "Привіт [laughter] ",
        )
        self.assertEqual(
            replace_active_slash_with_tag("Привіт |зі", "[sigh]"),
            "Привіт [sigh] ",
        )
        self.assertIsNone(complete_slash_command("Привіт /с", "uk", exact_only=True))
        self.assertIsNone(complete_slash_command("Привіт |", "uk", exact_only=True))

    def test_backspace_trailing_tag_atomic(self) -> None:
        self.assertEqual(backspace_trailing_omnivoice_tag("Привіт [laughter]"), "Привіт ")
        self.assertEqual(backspace_trailing_omnivoice_tag("[dissatisfaction-hnn]"), "")
        self.assertIsNone(backspace_trailing_omnivoice_tag("Привіт [laughter] "))
        self.assertIsNone(backspace_trailing_omnivoice_tag("Привіт [custom]"))

    def test_expand_and_strip_and_display(self) -> None:
        self.assertEqual(
            expand_omnivoice_tags(r"Привіт /сміх, \зітх та |вау! 1/2 C:\сміх a|вау https://site.ua/сміх"),
            r"Привіт [laughter], [sigh] та [surprise-wa]! 1/2 C:\сміх a|вау https://site.ua/сміх",
        )
        for tag in OMNIVOICE_ALL_OFFICIAL_TAGS:
            self.assertEqual(strip_omnivoice_tags(f"Привіт {tag}, тест"), "Привіт, тест")
        self.assertEqual(
            format_tags_for_display("Привіт [laughter] ну добре [sigh]"),
            "Привіт 😂 ну добре 😮‍💨",
        )

    def test_custom_sound_commands_playability_display_and_splitting(self) -> None:
        self.assertEqual(sanitize_reaction_command_name(r" \ХаХа! "), "хаха")

        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "haha.wav"
            wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")

            item_no_file = {
                "id": "rc_custom_1",
                "command": "хаха",
                "aliases": ["хаха"],
                "display": "",
                "description": "Мій сміх",
                "audio_file": "",
                "omnivoice_tag": "",
                "enabled": True,
            }
            item_with_file = dict(item_no_file, audio_file=str(wav))
            item_ov_builtin = get_default_reaction_commands("uk")[0]

            # Правило галочки: без файлу і без OmniVoice — не можна увімкнути
            self.assertFalse(is_reaction_item_playable(item_no_file, omnivoice_enabled=True))
            self.assertFalse(is_reaction_item_playable(item_no_file, omnivoice_enabled=False))
            self.assertTrue(is_reaction_item_playable(item_with_file, omnivoice_enabled=False))
            self.assertTrue(is_reaction_item_playable(item_ov_builtin, omnivoice_enabled=True))
            self.assertFalse(is_reaction_item_playable(item_ov_builtin, omnivoice_enabled=False))

            cfg = {
                "app_language": "uk",
                "active_engine": "edge_tts",
                "reaction_omnivoice_enabled": True,
                "reaction_commands": [item_no_file, item_with_file, item_ov_builtin],
            }
            # На Edge TTS активна лише кастомна команда з файлом (без вбудованих OmniVoice)
            edge_specs = build_active_reaction_specs(cfg, engine_id="edge_tts")
            self.assertEqual([s.tag for s in edge_specs], ["[хаха]"])
            self.assertEqual(get_spec_display_label(edge_specs[0], "uk"), "[хаха]")

            # Автодоповнення \хаха + Пробіл -> [хаха] , атомарне видалення Backspace
            self.assertEqual(
                complete_slash_command("Привіт \\хаха", "uk", exact_only=True, specs=edge_specs),
                "Привіт [хаха] ",
            )
            self.assertEqual(
                format_tags_for_display("Привіт [хаха] друже", specs=edge_specs, ui_lang="uk"),
                "Привіт [хаха] друже",
            )
            self.assertEqual(
                backspace_trailing_omnivoice_tag("Привіт [хаха]", specs=edge_specs),
                "Привіт ",
            )

            # Розбиття речення на текст + прикріплений звук для будь-якого TTS
            segs_edge = split_text_for_reaction_playback(
                "Привіт [хаха] як справи [sigh]",
                edge_specs,
                is_omnivoice_engine=False,
                ui_lang="uk",
            )
            self.assertEqual(
                segs_edge,
                [
                    ("text", "Привіт", ""),
                    ("audio", str(wav), "[хаха]"),
                    ("text", "як справи", ""),
                ],
            )

            # На OmniVoice активні і власна команда з файлом, і вбудований OmniVoice-тег
            ov_specs = build_active_reaction_specs(cfg, engine_id="omnivoice")
            self.assertEqual([s.tag for s in ov_specs], ["[хаха]", "[laughter]"])
            segs_ov = split_text_for_reaction_playback(
                "Привіт \\хаха [laughter] ну ок",
                ov_specs,
                is_omnivoice_engine=True,
                ui_lang="uk",
            )
            self.assertEqual(
                segs_ov,
                [
                    ("text", "Привіт", ""),
                    ("audio", str(wav), "[хаха]"),
                    ("text", "[laughter] ну ок", ""),
                ],
            )

            # Якщо галочка вимкнена — команда приховується навіть при наявному файлі
            cfg_off = dict(cfg, reaction_commands=[dict(item_with_file, enabled=False)])
            self.assertEqual(build_active_reaction_specs(cfg_off, engine_id="edge_tts"), [])

    def test_localized_defaults_multi_aliases_fast_prefix_and_lang_sync(self) -> None:
        from core.omnivoice_tags import (
            parse_reaction_command_aliases,
            sync_default_reaction_commands_for_lang,
        )

        # Кожна мова має власну природну першу команду (укр/рос -> хаха, en/de/fr/pl -> haha, es -> jaja)
        self.assertEqual(get_default_reaction_commands("uk")[0]["command"], "хаха")
        self.assertEqual(get_default_reaction_commands("ru")[0]["command"], "хаха")
        self.assertEqual(get_default_reaction_commands("en")[0]["command"], "haha")
        self.assertEqual(get_default_reaction_commands("es")[0]["command"], "jaja")
        self.assertIn("ахаха", get_default_reaction_commands("uk")[0]["aliases"])
        self.assertIn("хах", get_default_reaction_commands("uk")[0]["aliases"])

        # Введення кількох команд через кому / крапку з комою / пробіл
        self.assertEqual(
            parse_reaction_command_aliases(r" \хаха, ахаха; /ахах  хах "),
            ["хаха", "ахаха", "ахах", "хах"],
        )

        # Міграція старих англійських/сміх налаштувань під українську зі збереженням файлу, бінду й власних синонімів
        old_cfg = {
            "reaction_commands": [
                {
                    "id": "rc_laughter",
                    "command": "laugh",
                    "aliases": ["laugh", "mycustomlol"],
                    "display": "😂",
                    "description": "Natural laughter",
                    "audio_file": "my.mp3",
                    "omnivoice_tag": "[laughter]",
                    "hotkey": "Alt+1",
                    "enabled": True,
                },
            ]
        }
        synced = sync_default_reaction_commands_for_lang(old_cfg, "uk")
        self.assertIsNotNone(synced)
        assert synced is not None
        self.assertEqual(synced[0]["command"], "хаха")
        self.assertEqual(synced[0]["description"], "Живий сміх")
        self.assertEqual(synced[0]["audio_file"], "my.mp3")
        self.assertEqual(synced[0]["hotkey"], "Alt+1")
        self.assertIn("mycustomlol", synced[0]["aliases"])
        self.assertIn("ахаха", synced[0]["aliases"])

        # Швидкий друк: однозначний префікс 2+ символи завершується вже по Пробілу
        self.assertEqual(complete_slash_command("Привіт \\зіт", "uk", exact_only=True), "Привіт [sigh] ")
        self.assertEqual(complete_slash_command("Привіт \\хах", "uk", exact_only=True), "Привіт [laughter] ")
        self.assertEqual(complete_slash_command("Привіт \\аха", "uk", exact_only=True), "Привіт [laughter] ")
        # Але 1 символ не завершується випадково
        self.assertIsNone(complete_slash_command("Привіт \\с", "uk", exact_only=True))

    def test_ai_spellcheck_preserves_reaction_tokens(self) -> None:
        from core.ai_corrector import correct_text_with_ai
        from core.config import config

        fake_cfg = {
            "ai_spellcheck_enabled": True,
            "ai_primary_id": "p1",
            "ai_fallback_id": "",
            "ai_items": [{"id": "p1", "provider": "gemini", "title": "MockAI"}],
            "ui_language": "uk",
            "reaction_commands": [
                {
                    "id": "rc_custom_haha",
                    "command": "хаха",
                    "aliases": ["хаха", "ахах"],
                    "display": "",
                    "description": "",
                    "audio_file": "",
                    "omnivoice_tag": "",
                    "hotkey": "",
                    "enabled": True,
                }
            ],
        }

        def _get(k: str, d=None):
            return fake_cfg.get(k, d)

        with patch.object(config, "_data", fake_cfg), patch.object(config, "get", side_effect=_get):
            # 1. Один виклик AI, модель зберігає ⟪T0⟫ -> відновлення оригінального тегу
            with patch("core.ai_corrector._call_ai_item", return_value="Привіт ⟪T0⟫ як справи?") as mock_ai:
                out = correct_text_with_ai("привыт [laughter] як справы")
                self.assertEqual(out, "Привіт [laughter] як справи?")
                self.assertEqual(mock_ai.call_count, 1)

            # 2. Якщо модель зіпсувала маркер -> автоматичний пофрагментний фолбек зберігає всі теги
            calls: list[str] = []

            def _bad_then_part(_item, text_arg, _prompt):
                calls.append(text_arg)
                if "⟪T0⟫" in text_arg:
                    return "Привіт як справи"  # модель видалила маркер!
                return text_arg.replace("привыт", "Привіт").replace("справы", "справи")

            with patch("core.ai_corrector._call_ai_item", side_effect=_bad_then_part):
                out2 = correct_text_with_ai("привыт \\хаха як справы")
                self.assertEqual(out2, "Привіт [хаха] як справи")

            # 3. Якщо у фразі ТІЛЬКИ команда без слів -> AI взагалі не викликається
            with patch("core.ai_corrector._call_ai_item") as mock_skip:
                out3 = correct_text_with_ai("[laughter]")
                self.assertEqual(out3, "[laughter]")
                mock_skip.assert_not_called()

    def test_inline_whisper_command_omnivoice_only_visibility_and_segments(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from core.omnivoice_tags import (
            OMNIVOICE_WHISPER_ID,
            OMNIVOICE_WHISPER_TAG,
            build_default_whisper_command,
            is_omnivoice_whisper_command_visible,
            propagate_whisper_across_chunks,
            split_omnivoice_whisper_segments,
            strip_whisper_tags,
        )
        from ui.reaction_commands import ReactionCommandsCard

        # Локалізація шепоту для всіх мов
        self.assertEqual(build_default_whisper_command("uk")["command"], "шепіт")
        self.assertEqual(build_default_whisper_command("ru")["command"], "шёпот")
        self.assertEqual(build_default_whisper_command("en")["command"], "whisper")
        self.assertEqual(build_default_whisper_command("de")["command"], "flüster")
        self.assertEqual(build_default_whisper_command("es")["command"], "susurro")
        self.assertEqual(build_default_whisper_command("fr")["command"], "chuchot")
        self.assertEqual(build_default_whisper_command("pl")["command"], "szept")

        from core.tts_manager import split_into_sentences_punct

        # Розбиття на сегменти шепоту (увімк без крапки / увімк+вимк / одинарний на межі речення / парний через речення)
        self.assertEqual(
            split_omnivoice_whisper_segments("Привіт [whisper] це секрет"),
            [("Привіт", False), ("це секрет", True)],
        )
        self.assertEqual(
            split_omnivoice_whisper_segments("Привіт [whisper] тихо, там ворог [whisper] пішли!"),
            [("Привіт", False), ("тихо, там ворог", True), ("пішли!", False)],
        )
        self.assertEqual(
            split_omnivoice_whisper_segments(
                "[sigh] Теперь этот голос [laughter] будет говорить за меня. [whisper] Представляете? А как."
            ),
            [
                ("[sigh] Теперь этот голос [laughter] будет говорить за меня.", False),
                ("Представляете?", True),
                ("А как.", False),
            ],
        )
        self.assertEqual(
            propagate_whisper_across_chunks(["Привіт!", "[whisper] Тихо.", "Тут ворог.", "[whisper] Пішли!"]),
            ["Привіт!", "[whisper] Тихо.", "[whisper] Тут ворог.", "Пішли!"],
        )
        self.assertEqual(
            propagate_whisper_across_chunks(["Ок.", "[whisper] Представляете?", "А как."]),
            ["Ок.", "[whisper] Представляете?", "А как."],
        )
        self.assertEqual(
            split_into_sentences_punct(
                "[sigh] Теперь этот голос [laughter] будет говорить за меня. [whisper] Представляете? А как."
            ),
            [
                "[sigh] Теперь этот голос [laughter] будет говорить за меня.",
                "[whisper] Представляете?",
                "А как.",
            ],
        )
        self.assertEqual(split_into_sentences_punct("Ок. [whisper] Да? Ні."), ["Ок.", "[whisper] Да?", "Ні."])
        self.assertEqual(split_into_sentences_punct("Ок. Да? Ні."), ["Ок. Да? Ні."])
        self.assertEqual(strip_whisper_tags("Привіт [whisper] тихо"), "Привіт тихо")
        self.assertEqual(format_tags_for_display("Привіт [whisper] тихо"), "Привіт 🤫 тихо")
        self.assertEqual(backspace_trailing_omnivoice_tag("Привіт [whisper]"), "Привіт ")

        # Видимість у списку та підказці ТІЛЬКИ коли увімкнено OmniVoice
        base_cmds = get_default_reaction_commands("uk")
        cfg_ov_on = {
            "ui_language": "uk",
            "active_engine": "omnivoice",
            "reaction_omnivoice_enabled": True,
            "reaction_commands": base_cmds,
            "reaction_whisper_seeded": True,
        }
        cfg_edge = dict(cfg_ov_on, active_engine="edge_tts")
        cfg_ov_off = dict(cfg_ov_on, reaction_omnivoice_enabled=False)

        self.assertTrue(is_omnivoice_whisper_command_visible(cfg_ov_on))
        self.assertFalse(is_omnivoice_whisper_command_visible(cfg_edge))
        self.assertFalse(is_omnivoice_whisper_command_visible(cfg_ov_off))

        self.assertIn(OMNIVOICE_WHISPER_TAG, [s.tag for s in build_active_reaction_specs(cfg_ov_on)])
        self.assertNotIn(OMNIVOICE_WHISPER_TAG, [s.tag for s in build_active_reaction_specs(cfg_edge)])
        self.assertNotIn(OMNIVOICE_WHISPER_TAG, [s.tag for s in build_active_reaction_specs(cfg_ov_off)])

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        cur_cfg = dict(cfg_edge)
        with patch.object(config, "_data", cur_cfg), patch.object(
            config, "get", side_effect=lambda k, d=None: cur_cfg.get(k, d)
        ), patch.object(config, "set", side_effect=lambda k, v, auto_save=True: cur_cfg.__setitem__(k, v)):
            card = ReactionCommandsCard()
            try:
                ids_edge = [card.cmd_list.item(i).data(0x0100) for i in range(card.cmd_list.count())]
                self.assertNotIn(OMNIVOICE_WHISPER_ID, ids_edge)

                cur_cfg["active_engine"] = "omnivoice"
                card.rebuild_list()
                ids_ov = [card.cmd_list.item(i).data(0x0100) for i in range(card.cmd_list.count())]
                self.assertIn(OMNIVOICE_WHISPER_ID, ids_ov)

                cur_cfg["reaction_omnivoice_enabled"] = False
                card.rebuild_list()
                ids_off = [card.cmd_list.item(i).data(0x0100) for i in range(card.cmd_list.count())]
                self.assertNotIn(OMNIVOICE_WHISPER_ID, ids_off)

                # Мова дефолтного списку команд береться з фільтра мов (app_language), а не ui_language
                cur_cfg["app_language"] = "pl"
                self.assertEqual(card._ui_lang(), "pl")
            finally:
                card.close()
                card.deleteLater()

        # У діалозі редагування шепоту не можна прикріпити аудіофайл
        from ui.reaction_commands import ReactionCommandDialog

        w_item = build_default_whisper_command("uk")
        w_dlg = ReactionCommandDialog(w_item, omnivoice_enabled=True)
        try:
            self.assertTrue(w_dlg.btn_pick_file.isHidden())
            self.assertTrue(w_dlg.btn_preview_file.isHidden())
            self.assertTrue(w_dlg.btn_clear_file.isHidden())
            w_dlg._data["audio_file"] = "ignored.wav"
            w_dlg._on_save()
            self.assertEqual(w_dlg.get_result().get("audio_file"), "")
        finally:
            w_dlg.close()
            w_dlg.deleteLater()

        # Перехресна мова та `ё`/`е` + `шопот`: має працювати навіть коли фільтр мови `uk`, а друкують `\шёпот` або `\шопот`
        specs_uk = build_active_reaction_specs(cfg_ov_on, engine_id="omnivoice", ui_lang="uk")
        for variant in (r"\шёпот", r"\шепот", r"\шопот", r"\шепіт", r"\whisper"):
            self.assertEqual(
                complete_slash_command(f"пиривет меня звыть {variant}", "uk", exact_only=True, specs=specs_uk),
                "пиривет меня звыть [whisper] ",
                msg=f"complete_slash_command failed for {variant}",
            )
            self.assertEqual(
                expand_omnivoice_tags(f"пиривет меня звыть {variant} Дима", specs=specs_uk, ui_lang="uk"),
                "пиривет меня звыть [whisper] Дима",
                msg=f"expand_omnivoice_tags failed for {variant}",
            )


class TypingUndoRedoTests(unittest.TestCase):
    def test_keyboard_hook_undo_redo_ctrl_z_and_ctrl_y(self) -> None:
        from core.win_api import KeyboardHookManager

        hook = KeyboardHookManager()
        self.assertFalse(hasattr(hook, "test_tag_hint_mode_toggled"))
        hook._is_typing = True
        hook._buffer = ""
        hook._reset_undo_history()

        # Введення слова + вставка тегу + очищення + Undo/Redo
        hook._push_undo_snapshot("type", force=True)
        hook._buffer = "Привіт "
        hook._push_undo_snapshot("tag", force=True)
        hook._buffer = "Привіт [хаха] "
        hook._push_undo_snapshot("clear", force=True)
        hook._buffer = ""

        self.assertTrue(hook.undo_typing())
        self.assertEqual(hook._buffer, "Привіт [хаха] ")
        self.assertTrue(hook.undo_typing())
        self.assertEqual(hook._buffer, "Привіт ")
        self.assertTrue(hook.undo_typing())
        self.assertEqual(hook._buffer, "")
        self.assertFalse(hook.undo_typing())

        self.assertTrue(hook.redo_typing())
        self.assertEqual(hook._buffer, "Привіт ")
        self.assertTrue(hook.redo_typing())
        self.assertEqual(hook._buffer, "Привіт [хаха] ")
        self.assertTrue(hook.redo_typing())
        self.assertEqual(hook._buffer, "")
        self.assertFalse(hook.redo_typing())

    def test_reaction_hotkey_binds_in_hook_and_fallback_window(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.win_api import KeyboardHookManager
        from ui.overlay_window import FallbackInputWindow

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        hook = KeyboardHookManager()
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "laugh.wav"
            wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            cfg = {
                "app_language": "uk",
                "active_engine": "edge_tts",
                "input_mode": "hook",
                "overlay_style": "text_only",
                "reaction_omnivoice_enabled": False,
                "reaction_commands": [
                    {
                        "id": "rc_bound",
                        "command": "хаха",
                        "aliases": ["хаха"],
                        "display": "",
                        "description": "Сміх",
                        "audio_file": str(wav),
                        "omnivoice_tag": "",
                        "hotkey": "Alt+1",
                        "enabled": True,
                    },
                    {
                        "id": "rc_disabled_bind",
                        "command": "бум",
                        "aliases": ["бум"],
                        "display": "💥",
                        "description": "",
                        "audio_file": "",
                        "omnivoice_tag": "",
                        "hotkey": "Alt+2",
                        "enabled": True,
                    },
                ],
            }
            hook.update_from_config(cfg)
            # Лише команда з файлом отримує активний бінд
            self.assertEqual(len(hook._reaction_hotkeys), 1)
            self.assertEqual(hook._reaction_hotkeys[0][1], "[хаха]")

            # Поза режимом набору бінд не спрацьовує
            hook._is_typing = False
            self.assertFalse(hook.trigger_reaction_hotkey("[хаха]"))

            # У режимі набору (оверлей) вставляється прямо в буфер із підтримкою Ctrl+Z
            hook._is_typing = True
            hook._buffer = "Привіт"
            hook._reset_undo_history()
            self.assertTrue(hook.trigger_reaction_hotkey("[хаха]"))
            self.assertEqual(hook._buffer, "Привіт [хаха] ")
            self.assertTrue(hook.undo_typing())
            self.assertEqual(hook._buffer, "Привіт")

            # У режимі вікна вводу (fallback) шле сигнал, і FallbackInputWindow вставляє в курсор
            received: list[str] = []
            hook.reaction_hotkey_triggered.connect(received.append)
            hook._input_mode = "fallback"
            self.assertTrue(hook.trigger_reaction_hotkey("[хаха]"))
            self.assertEqual(received, ["[хаха]"])

            fw = FallbackInputWindow()
            try:
                fw.input_edit.setPlainText("Ого")
                fw.input_edit.end()
                fw.insert_reaction_tag("[хаха]")
                self.assertEqual(fw.input_edit.toPlainText(), "Ого [хаха] ")
            finally:
                fw.close()
                fw.deleteLater()


class OverlayTagHintPaintTests(unittest.TestCase):
    def test_overlay_cycles_all_five_modes_and_renders_picker(self) -> None:
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication

        from core.config import config
        from ui.overlay_window import ScreenOverlayWindow, TAG_HINT_MODES

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        ov = ScreenOverlayWindow()
        try:
            seen_modes = [ov._tag_hint_style]
            for _ in range(len(TAG_HINT_MODES)):
                seen_modes.append(ov.toggle_tag_hint_style())
            self.assertEqual(len(set(seen_modes[:-1])), len(TAG_HINT_MODES))
            self.assertEqual(seen_modes[-1], seen_modes[0])

            with patch.object(
                config,
                "get",
                side_effect=lambda k, d=None: {
                    "active_engine": "omnivoice",
                    "app_language": "uk",
                    "overlay_style": "text_only",
                    "overlay_font_size": 18,
                    "overlay_outline_width": 3,
                    "overlay_shadow_blur": 10,
                    "overlay_text_opacity": 100,
                    "overlay_bg_opacity": 78,
                    "overlay_enabled": True,
                    "reaction_omnivoice_enabled": True,
                }.get(k, d),
            ):
                ov._mode = "typing"
                ov._text = "Привіт [laughter] \\"
                matches = match_reaction_tags("", "uk")
                for mode in (
                    "menu_mini",
                    "menu_micro",
                    "menu_v_compact",
                    "emoji_grid",
                    "emoji_dock",
                ):
                    ov._tag_picker.sync_state(
                        style=mode,
                        matches=matches,
                        ui_lang="uk",
                        selected_idx=0,
                        anchor_top_center=QPoint(500, 600),
                        anchor_bottom_y=650,
                        toast_text=f"Test {mode}",
                    )
                    ov._tag_picker._step_scroll(1)
                    pimg = QImage(ov._tag_picker.size(), QImage.Format.Format_ARGB32_Premultiplied)
                    pimg.fill(0)
                    ov._tag_picker.render(pimg)

                ov.preview_tag_picker_style("menu_mini", duration_ms=1500)
                self.assertTrue(ov._picker_preview_active)
                ov._end_picker_preview()
                ov._tag_picker.hide_picker()
        finally:
            ov.close()
            ov.deleteLater()

    def test_reaction_commands_card_locked_checkbox_and_reorder(self) -> None:
        from PySide6.QtWidgets import QApplication, QCheckBox

        from core.config import config
        from ui.reaction_commands import ReactionCommandsCard

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "clip.wav"
            wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            fake_cfg: dict = {
                "app_language": "uk",
                "active_engine": "edge_tts",
                "reaction_picker_style": "emoji_dock",
                "reaction_omnivoice_enabled": False,
                "reaction_commands": [
                    {
                        "id": "rc_a",
                        "command": "безфайлу",
                        "aliases": ["безфайлу"],
                        "display": "",
                        "description": "",
                        "audio_file": "",
                        "omnivoice_tag": "",
                        "enabled": True,
                    },
                    {
                        "id": "rc_b",
                        "command": "хаха",
                        "aliases": ["хаха"],
                        "display": "",
                        "description": "Сміх",
                        "audio_file": str(wav),
                        "omnivoice_tag": "",
                        "enabled": True,
                    },
                ],
            }

            def _get(k: str, d=None):
                return fake_cfg.get(k, d)

            def _set(k: str, v, auto_save: bool = True):
                fake_cfg[k] = v

            with patch.object(config, "_data", fake_cfg), patch.object(config, "get", side_effect=_get), patch.object(
                config, "set", side_effect=_set
            ):
                card = ReactionCommandsCard()
                try:
                    # Згорнуто за замовчуванням, як у блоці VBAN
                    self.assertTrue(card.body.isHidden())
                    self.assertEqual(card.cmd_list.count(), 2)

                    # Перший рядок без файлу -> галочка заблокована й знята
                    w0 = card.cmd_list.itemWidget(card.cmd_list.item(0))
                    chk0 = w0.findChild(QCheckBox)
                    self.assertIsNotNone(chk0)
                    assert chk0 is not None
                    self.assertFalse(chk0.isEnabled())
                    self.assertFalse(chk0.isChecked())

                    # Другий рядок із файлом -> галочка активна й увімкнена
                    w1 = card.cmd_list.itemWidget(card.cmd_list.item(1))
                    chk1 = w1.findChild(QCheckBox)
                    self.assertIsNotNone(chk1)
                    assert chk1 is not None
                    self.assertTrue(chk1.isEnabled())
                    self.assertTrue(chk1.isChecked())

                    # Перетягування змінює порядок у конфігу (і зберігає прихований rc_whisper)
                    card._on_order_changed(["rc_b", "rc_a"])
                    self.assertEqual([x["id"] for x in fake_cfg["reaction_commands"]], ["rc_b", "rc_a", "rc_whisper"])
                finally:
                    card.close()
                    card.deleteLater()

    def test_collapsible_animation_zero_jump_for_widgets_above(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QToolButton, QVBoxLayout, QWidget

        from ui.dialogs import toggle_collapsible_widget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        content = QWidget()
        c_lay = QVBoxLayout(content)
        c_lay.setSpacing(12)

        above = QFrame()
        above.setMinimumHeight(260)
        al = QVBoxLayout(above)
        al.addWidget(QLabel("Above"))
        c_lay.addWidget(above)

        card = QFrame()
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 10, 16, 10)
        card_lay.setSpacing(0)
        btn = QToolButton()
        btn.setCheckable(True)
        card_lay.addWidget(btn)
        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 8, 0, 0)
        inner = QFrame()
        inner.setFixedHeight(240)
        b_lay.addWidget(inner)
        body.setVisible(False)
        card_lay.addWidget(body)
        c_lay.addWidget(card)

        below = QFrame()
        below.setMinimumHeight(260)
        c_lay.addWidget(below)
        c_lay.addStretch(1)

        scroll.setWidget(content)
        scroll.resize(700, 520)
        scroll.show()
        app.processEvents()
        try:
            ref_above = above.geometry().getRect()
            ref_card_y = card.geometry().y()
            toggle_collapsible_widget(btn, body, True, duration_ms=200)
            app.processEvents()
            self.assertEqual(above.geometry().getRect(), ref_above)
            self.assertEqual(card.geometry().y(), ref_card_y)

            anim = getattr(body, "_collapse_anim", None)
            self.assertIsNotNone(anim)
            assert anim is not None
            for t_ms in (20, 100, 180, 220):
                anim.setCurrentTime(t_ms)
                app.processEvents()
                self.assertEqual(above.geometry().getRect(), ref_above)
                self.assertEqual(card.geometry().y(), ref_card_y)
        finally:
            scroll.close()
            scroll.deleteLater()

    def test_hook_typing_coalescing_and_enter_slash_selection(self) -> None:
        import threading
        from PySide6.QtWidgets import QApplication
        from core.win_api import KeyboardHookManager

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        hook = KeyboardHookManager()
        hook.update_from_config(
            {
                "app_language": "ru",
                "active_engine": "omnivoice",
                "reaction_omnivoice_enabled": True,
                "reaction_commands": get_default_reaction_commands("ru"),
            }
        )
        received: list[str] = []
        hook.typing_text_changed.connect(lambda txt, _lang: received.append(txt))

        # 1. Крос-потоковий потік автоповтору "оооо..." зливається в 1 оновлення з найсвіжішим текстом
        def _bg_spam() -> None:
            for n in range(1, 41):
                hook._emit_typing_text("о" * n, "RU")

        th = threading.Thread(target=_bg_spam)
        th.start()
        th.join()
        app.processEvents()
        self.assertEqual(received, ["о" * 40])

        # 2. Enter при голому `\` або після навігації в меню вставляє обрану команду замість відправки голого `\`
        hook._is_typing = True
        hook._buffer = "шопот \\"
        hook._slash_selected_idx = 0
        hook._slash_navigated = False
        self.assertTrue(hook._try_complete_slash_on_enter())
        self.assertEqual(hook._buffer, "шопот [laughter] ")

        # Навігація стрілками/мишкою на конкретний пункт + Enter теж вставляє обраний тег
        hook._buffer = "привет \\ш"
        hook.set_slash_selected_index(0)
        self.assertTrue(hook._try_complete_slash_on_enter())
        self.assertEqual(hook._buffer, "привет [whisper] ")

        # Якщо користувач сам додрукував команду без навігації — Enter відправляє одразу (повертає False)
        hook._buffer = "привет \\хаха"
        hook._slash_navigated = False
        self.assertFalse(hook._try_complete_slash_on_enter())

    def test_quick_phrase_dialog_remove_audio_button_visibility_and_action(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.win_api import KeyboardHookManager
        from ui.dialogs import QuickPhraseDialog

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        hook = KeyboardHookManager()

        # 1. Без прикріпленого файлу кнопки «Прослухати» та «Видалити» приховані
        dlg_empty = QuickPhraseDialog(hook)
        try:
            self.assertTrue(dlg_empty.btn_preview_audio.isHidden())
            self.assertTrue(dlg_empty.btn_remove_audio.isHidden())
        finally:
            dlg_empty.close()
            dlg_empty.deleteLater()

        # 2. З прикріпленим файлом кнопка видалення показана справа від тексту й під «Прослухати»,
        # і при натисканні очищує `audio_file` (не видаляючи початковий файл до збереження)
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "phrase.wav"
            wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            dlg = QuickPhraseDialog(
                hook,
                {"title": "Тест", "text": "Привіт", "hotkey": "", "emoji": "💬", "audio_file": str(wav)},
            )
            dlg.show()
            app.processEvents()
            try:
                self.assertFalse(dlg.btn_preview_audio.isHidden())
                self.assertFalse(dlg.btn_remove_audio.isHidden())
                # Кнопка видалення має бути справа від тексту статусу та нижче за кнопку «Прослухати»
                self.assertGreater(dlg.btn_remove_audio.geometry().left(), dlg.audio_status_lbl.geometry().left())
                self.assertGreater(dlg.btn_remove_audio.geometry().top(), dlg.btn_preview_audio.geometry().top())

                dlg.btn_remove_audio.click()
                self.assertEqual(dlg.get_result().get("audio_file"), "")
                self.assertTrue(dlg.btn_preview_audio.isHidden())
                self.assertTrue(dlg.btn_remove_audio.isHidden())
                # Оригінальний файл ще на диску на випадок «Скасувати»
                self.assertTrue(wav.exists())

                # А тимчасовий файл, доданий у цій сесії, при видаленні прибирається і з диска
                tmp_wav = Path(td) / "session_rec.wav"
                tmp_wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
                dlg._data["audio_file"] = str(tmp_wav)
                dlg._session_audio_files.add(str(tmp_wav))
                dlg._refresh_audio_status()
                self.assertFalse(dlg.btn_remove_audio.isHidden())
                dlg.btn_remove_audio.click()
                self.assertEqual(dlg.get_result().get("audio_file"), "")
                self.assertFalse(tmp_wav.exists())
            finally:
                dlg.close()
                dlg.deleteLater()

    def test_collapsible_reopen_preserves_child_layout_and_syncs_after_resize(self) -> None:
        import time
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget
        from ui.dialogs import (
            CollapsibleHeaderButton,
            WrappingCheckBox,
            WrappingRowLayout,
            toggle_collapsible_widget,
        )

        app = QApplication.instance() or QApplication([])
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        c_lay = QVBoxLayout(content)

        card = QFrame()
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 10, 16, 10)
        card_lay.setSpacing(0)
        btn = CollapsibleHeaderButton()
        btn.setCheckable(True)
        btn.setText("Передача звуку на інший пристрій та довгий заголовок блоку")
        card_lay.addWidget(btn)

        body = QWidget()
        b_lay = QVBoxLayout(body)
        b_lay.setContentsMargins(0, 8, 0, 0)
        b_lay.setSpacing(8)
        chk = WrappingCheckBox("Надсилати голос через локальну мережу на інший пристрій у тій самій мережі")
        b_lay.addWidget(chk)
        help_lbl = QLabel(
            "На іншому пристрої потрібен VBAN-приймач. Обидва пристрої мають бути в одній Wi-Fi або локальній мережі."
        )
        help_lbl.setWordWrap(True)
        b_lay.addWidget(help_lbl)
        actions = WrappingRowLayout(h_spacing=8, v_spacing=6)
        actions.addWidget(QPushButton("Надіслати тестовий звук"))
        actions.addWidget(QPushButton("Перевірити зв'язок"))
        b_lay.addLayout(actions)
        status_lbl = QLabel("Готово до підключення")
        status_lbl.setWordWrap(True)
        b_lay.addWidget(status_lbl)
        body.setVisible(False)
        card_lay.addWidget(body)
        c_lay.addWidget(card)
        c_lay.addStretch(1)

        scroll.setWidget(content)
        scroll.resize(760, 520)
        scroll.show()
        app.processEvents()

        def _spin(ms: int = 80) -> None:
            t0 = time.monotonic()
            while (time.monotonic() - t0) * 1000 < ms:
                app.processEvents()
                time.sleep(0.005)

        try:
            # 1-е відкриття: одразу немає розкиданого тексту шириною 640px
            toggle_collapsible_widget(btn, body, True, duration_ms=30)
            app.processEvents()
            self.assertEqual(help_lbl.width(), body.width())
            _spin()
            self.assertGreater(body.height(), 90)
            self.assertEqual(status_lbl.width(), body.width())
            self.assertGreater(status_lbl.geometry().y(), chk.geometry().bottom())

            # Згортання -> 2-ге відкриття: вміст НЕ пустий, висота й геометрія збережені
            toggle_collapsible_widget(btn, body, False, duration_ms=30)
            _spin()
            self.assertTrue(body.isHidden())

            toggle_collapsible_widget(btn, body, True, duration_ms=30)
            _spin()
            self.assertFalse(body.isHidden())
            self.assertGreater(body.height(), 90)
            self.assertGreater(card.height(), body.height())
            self.assertTrue(status_lbl.isVisible())
            self.assertEqual(help_lbl.width(), body.width())

            # Звуження вікна: картка й усе тіло підлаштовуються під нову ширину без виходу за межі
            scroll.resize(440, 520)
            _spin(40)
            self.assertLessEqual(card.width(), scroll.viewport().width())
            self.assertLessEqual(body.width(), card.width())
            self.assertEqual(help_lbl.width(), body.width())
            self.assertGreater(body.height(), status_lbl.geometry().bottom() - 1)
        finally:
            scroll.close()
            scroll.deleteLater()

    def test_reaction_commands_card_adapts_to_narrow_window_and_list_changes(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget
        from core.config import config
        from ui.dialogs import toggle_collapsible_widget
        from ui.reaction_commands import ReactionCommandsCard

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "clip.wav"
            wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
            fake_cfg: dict = {
                "app_language": "uk",
                "active_engine": "omnivoice",
                "reaction_picker_style": "emoji_dock",
                "reaction_omnivoice_enabled": True,
                "reaction_commands": [
                    {
                        "id": "rc_1",
                        "command": "хаха",
                        "aliases": ["хаха"],
                        "display": "😂",
                        "description": "Сміх",
                        "audio_file": str(wav),
                        "omnivoice_tag": "[laughter]",
                        "hotkey": "Alt+1",
                        "enabled": True,
                    },
                    {
                        "id": "rc_2",
                        "command": "зітх",
                        "aliases": ["зітх"],
                        "display": "😮‍💨",
                        "description": "Зітхання",
                        "audio_file": str(wav),
                        "omnivoice_tag": "[sigh]",
                        "hotkey": "",
                        "enabled": True,
                    },
                ],
            }

            with (
                patch.object(config, "_data", fake_cfg),
                patch.object(config, "get", side_effect=lambda k, d=None: fake_cfg.get(k, d)),
                patch.object(config, "set", side_effect=lambda k, v, auto_save=True: fake_cfg.__setitem__(k, v)),
            ):
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                content = QWidget()
                c_lay = QVBoxLayout(content)
                card = ReactionCommandsCard()
                c_lay.addWidget(card)
                c_lay.addStretch(1)
                scroll.setWidget(content)
                scroll.resize(780, 560)
                scroll.show()
                app.processEvents()
                try:
                    self.assertLess(card.minimumSizeHint().width(), 420)
                    card.expand_btn.blockSignals(True)
                    card.expand_btn.setChecked(True)
                    card.expand_btn.blockSignals(False)
                    toggle_collapsible_widget(card.expand_btn, card.body, True, duration_ms=0)
                    app.processEvents()

                    scroll.resize(460, 560)
                    app.processEvents()
                    app.processEvents()
                    vp_w = scroll.viewport().width()
                    self.assertLessEqual(card.width(), vp_w)
                    self.assertLessEqual(card.body.width(), vp_w)
                    self.assertLessEqual(card.cmd_list.width(), vp_w)
                    row0 = card.cmd_list.itemWidget(card.cmd_list.item(0))
                    self.assertIsNotNone(row0)
                    assert row0 is not None
                    self.assertLessEqual(row0.width(), card.cmd_list.viewport().width())
                    before_count = card.cmd_list.count()

                    # Після додавання нової команди висота тіла оновлюється без обрізання списку
                    fake_cfg["reaction_commands"].append(
                        {
                            "id": "rc_3",
                            "command": "ого",
                            "aliases": ["ого"],
                            "display": "😲",
                            "description": "Здивування",
                            "audio_file": str(wav),
                            "omnivoice_tag": "",
                            "hotkey": "",
                            "enabled": True,
                        }
                    )
                    card.rebuild_list()
                    app.processEvents()
                    self.assertEqual(card.cmd_list.count(), before_count + 1)
                    self.assertGreaterEqual(card.body.height(), card.cmd_list.geometry().bottom())
                finally:
                    scroll.close()
                    scroll.deleteLater()

    def test_omnivoice_checkbox_disabled_unless_omnivoice_is_main_engine(self) -> None:
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.reaction_commands import ReactionCommandsCard

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        cur_cfg: dict = {
            "app_language": "uk",
            "active_engine": "qwen3_tts",
            "reaction_omnivoice_enabled": True,
            "reaction_commands": get_default_reaction_commands("uk"),
            "reaction_whisper_seeded": True,
        }
        with (
            patch.object(config, "_data", cur_cfg),
            patch.object(config, "get", side_effect=lambda k, d=None: cur_cfg.get(k, d)),
            patch.object(config, "set", side_effect=lambda k, v, auto_save=True: cur_cfg.__setitem__(k, v)),
        ):
            card = ReactionCommandsCard()
            try:
                self.assertFalse(card.omnivoice_chk.isEnabled())
                self.assertFalse(card.omnivoice_chk.isChecked())
                card._on_omnivoice_toggled(True)
                self.assertFalse(card.omnivoice_chk.isEnabled())
                self.assertFalse(card.omnivoice_chk.isChecked())

                cur_cfg["active_engine"] = "omnivoice"
                card.rebuild_list()
                self.assertTrue(card.omnivoice_chk.isEnabled())
                self.assertTrue(card.omnivoice_chk.isChecked())

                card._on_omnivoice_toggled(False)
                self.assertFalse(cur_cfg["reaction_omnivoice_enabled"])
                self.assertTrue(card.omnivoice_chk.isEnabled())
                self.assertFalse(card.omnivoice_chk.isChecked())

                cur_cfg["active_engine"] = "piper"
                card.rebuild_list()
                self.assertFalse(card.omnivoice_chk.isEnabled())
                self.assertFalse(card.omnivoice_chk.isChecked())
            finally:
                card.close()
                card.deleteLater()

    def test_fallback_input_window_supports_slash_picker_and_reaction_button(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication
        from core.config import config
        from ui.overlay_window import FallbackInputWindow

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        cur_cfg: dict = {
            "app_language": "uk",
            "active_engine": "omnivoice",
            "reaction_omnivoice_enabled": True,
            "reaction_picker_style": "emoji_dock",
            "reaction_commands": get_default_reaction_commands("uk"),
            "reaction_whisper_seeded": True,
            "overlay_input_width": 640,
            "overlay_input_height": 110,
            "save_draft_on_close": False,
        }
        with (
            patch.object(config, "_data", cur_cfg),
            patch.object(config, "get", side_effect=lambda k, d=None: cur_cfg.get(k, d)),
            patch.object(config, "set", side_effect=lambda k, v, auto_save=True: cur_cfg.__setitem__(k, v)),
        ):
            win = FallbackInputWindow()
            cancelled: list[bool] = []
            submitted: list[str] = []
            win.cancelled.connect(lambda: cancelled.append(True))
            win.text_submitted.connect(submitted.append)
            try:
                win.move(200, 200)
                win.show()
                win.sync_reaction_button_visibility()
                self.assertFalse(win.reaction_btn.isHidden())

                # 1) Typing `/` opens configured picker above window; real Qt `Tab` event inserts `😂` without changing focus
                win.input_edit.setText("Привіт /ха")
                win.input_edit.end(False)
                app.processEvents()
                self.assertTrue(win._tag_picker.isVisible())
                self.assertEqual(win._tag_picker._style, "emoji_dock")
                self.assertGreater(len(win._tag_matches), 0)
                self.assertFalse(win.input_edit.focusNextPrevChild(True))

                app.sendEvent(
                    win.input_edit,
                    QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"),
                )
                app.sendEvent(
                    win.input_edit,
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"),
                )
                app.processEvents()
                self.assertEqual(win.input_edit.text(), "Привіт 😂 ")
                self.assertFalse(win._tag_picker.isVisible())

                # 1b) Adding 2nd consecutive tag via `\` + Tab works after UTF-16 surrogate emoji
                win.input_edit.insertPlainText("\\зіт")
                app.processEvents()
                self.assertTrue(win._tag_picker.isVisible())
                app.sendEvent(
                    win.input_edit,
                    QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"),
                )
                app.sendEvent(
                    win.input_edit,
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"),
                )
                app.processEvents()
                self.assertEqual(win.input_edit.text(), "Привіт 😂 😮‍💨 ")
                self.assertEqual(win._reaction_ctrl.expand_for_submit(win.input_edit.text()), "Привіт [laughter] [sigh] ")

                # 2) Space after exact/unique command inserts ZWJ emoji `😮‍💨`; Backspace deletes `😮‍💨` atomically
                win.input_edit.setText("\\зіт")
                win.input_edit.end(False)
                app.processEvents()
                self.assertTrue(win._tag_picker.isVisible())
                sp_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ")
                win.input_edit.keyPressEvent(sp_ev)
                self.assertEqual(win.input_edit.text(), "😮‍💨 ")

                bs1 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier)
                win.input_edit.keyPressEvent(bs1)
                self.assertEqual(win.input_edit.text(), "😮‍💨")
                bs2 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier)
                win.input_edit.keyPressEvent(bs2)
                self.assertEqual(win.input_edit.text(), "")

                # 3) Reaction button `🎭` ALWAYS opens `menu_mini` directly BELOW the button even if `emoji_dock` is configured
                win.input_edit.setText("Тест")
                win.input_edit.end(False)
                win.reaction_btn.click()
                self.assertTrue(win._tag_picker.isVisible())
                self.assertTrue(win._picker_manual_open)
                self.assertEqual(win._tag_picker._style, "menu_mini")
                btn_bottom = win.reaction_btn.mapToGlobal(win.reaction_btn.rect().bottomLeft()).y()
                self.assertGreaterEqual(win._tag_picker.y(), btn_bottom)

                # First Esc closes picker only
                esc1 = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
                win.input_edit.keyPressEvent(esc1)
                self.assertFalse(win._tag_picker.isVisible())
                self.assertTrue(win.isVisible())
                self.assertEqual(cancelled, [])

                # Clicking an item inserts friendly display token and expands back to canonical `[laughter]` on submit
                win.reaction_btn.click()
                self.assertTrue(win._tag_picker.isVisible())
                win._tag_picker.tag_chosen.emit("[laughter]")
                self.assertEqual(win.input_edit.text(), "Тест 😂 ")
                self.assertFalse(win._tag_picker.isVisible())
                win._on_submit()
                self.assertEqual(submitted, ["Тест [laughter]"])

                # Custom command without emoji displays as `[команда]`
                cur_cfg["reaction_commands"].append(
                    {
                        "id": "rc_custom_no_emoji",
                        "command": "дзвінок",
                        "aliases": ["дзвінок"],
                        "display": "",
                        "description": "",
                        "audio_file": "dummy.wav",
                        "omnivoice_tag": "",
                        "hotkey": "",
                        "enabled": True,
                    }
                )
                win.show()
                win.input_edit.setText("Ого")
                win.input_edit.end(False)
                win.insert_reaction_tag("[дзвінок]")
                self.assertEqual(win.input_edit.text(), "Ого [дзвінок] ")

                # No active reactions hides `🎭` button
                cur_cfg["active_engine"] = "piper"
                cur_cfg["reaction_commands"] = []
                win.sync_reaction_button_visibility()
                self.assertTrue(win.reaction_btn.isHidden())
            finally:
                win.close()
                win.deleteLater()

    def test_emoji_dock_shows_nine_without_arrows_and_eight_with_clickable_arrows_over_nine(self) -> None:
        from PySide6.QtCore import QEvent, QPoint, Qt
        from PySide6.QtGui import QImage, QMouseEvent
        from PySide6.QtWidgets import QApplication
        from core.omnivoice_tags import OmniVoiceTagSpec
        from ui.overlay_window import OmniVoiceTagPickerPopup

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        specs_9 = [
            OmniVoiceTagSpec(
                id=f"sp_{i}",
                tag=f"[tag{i}]",
                emoji="😀",
                primary_cmds={"uk": f"t{i}", "en": f"t{i}"},
                descriptions={"uk": f"d{i}", "en": f"d{i}"},
                aliases=(f"t{i}",),
            )
            for i in range(9)
        ]
        specs_11 = specs_9 + [
            OmniVoiceTagSpec(
                id=f"sp_{i}",
                tag=f"[tag{i}]",
                emoji="😎",
                primary_cmds={"uk": f"t{i}", "en": f"t{i}"},
                descriptions={"uk": f"d{i}", "en": f"d{i}"},
                aliases=(f"t{i}",),
            )
            for i in range(9, 11)
        ]

        picker = OmniVoiceTagPickerPopup()
        try:
            # 1) Up to 9 commands -> all 9 shown, no arrows
            picker.sync_state(
                style="emoji_dock",
                matches=specs_9,
                ui_lang="uk",
                selected_idx=0,
                anchor_top_center=QPoint(500, 600),
                anchor_bottom_y=650,
            )
            self.assertEqual(len(picker._item_rects), 9)
            self.assertTrue(picker._left_arrow_rect.isEmpty())
            self.assertTrue(picker._right_arrow_rect.isEmpty())

            # 2) > 9 commands -> 8 shown + clickable left & right arrows
            picker.sync_state(
                style="emoji_dock",
                matches=specs_11,
                ui_lang="uk",
                selected_idx=0,
                anchor_top_center=QPoint(500, 600),
                anchor_bottom_y=650,
            )
            self.assertEqual(len(picker._item_rects), 8)
            self.assertFalse(picker._left_arrow_rect.isEmpty())
            self.assertFalse(picker._right_arrow_rect.isEmpty())
            self.assertEqual(picker._scroll_offset, 0)

            right_pt = picker._right_arrow_rect.center()
            app.sendEvent(
                picker,
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    right_pt,
                    right_pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            self.assertEqual(picker._scroll_offset, 1)
            self.assertEqual([idx for idx, _ in picker._item_rects], list(range(1, 9)))

            left_pt = picker._left_arrow_rect.center()
            app.sendEvent(
                picker,
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    left_pt,
                    left_pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )
            self.assertEqual(picker._scroll_offset, 0)

            pimg = QImage(picker.size(), QImage.Format.Format_ARGB32_Premultiplied)
            pimg.fill(0)
            picker.render(pimg)
        finally:
            picker.hide_picker()
            picker.close()
            picker.deleteLater()

    def test_reaction_input_controller_qlineedit_multiple_tags_utf16_and_backspace(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication, QLineEdit
        from core.config import config
        from ui.overlay_window import ReactionInputController

        app = QApplication.instance() or QApplication([])
        cur_cfg = {
            "app_language": "uk",
            "tts_engine": "omnivoice",
            "active_engine": "omnivoice",
            "reaction_picker_style": "menu_mini",
            "reaction_commands": get_default_reaction_commands("uk"),
            "reaction_whisper_seeded": True,
        }
        with (
            patch.object(config, "_data", cur_cfg),
            patch.object(config, "get", side_effect=lambda k, d=None: cur_cfg.get(k, d)),
            patch.object(config, "set", side_effect=lambda k, v, auto_save=True: cur_cfg.__setitem__(k, v)),
        ):
            edit = QLineEdit()
            ctrl = ReactionInputController(
                edit,
                anchor_widget=edit,
                prefer_below=True,
                hide_on_focus_out=True,
            )
            try:
                edit.move(200, 150)
                edit.resize(420, 32)
                edit.show()
                app.processEvents()

                # Insert 1st tag in the middle of an existing sentence before trailing text
                edit.setText("Привет! Теперь этот голос будет говорить за меня.")
                edit.setCursorPosition(8)
                edit.insert("\\")
                app.processEvents()
                self.assertTrue(ctrl._tag_picker.isVisible())
                self.assertGreaterEqual(ctrl._tag_picker.y(), edit.mapToGlobal(edit.rect().bottomLeft()).y())
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"))
                app.processEvents()
                self.assertEqual(edit.text(), "Привет! 😂 Теперь этот голос будет говорить за меня.")

                # Insert 2nd tag immediately after 1st emoji (via mouse selection)
                edit.insert("/зіт")
                app.processEvents()
                self.assertTrue(ctrl._tag_picker.isVisible())
                ctrl._tag_picker.tag_chosen.emit("[sigh]")
                app.processEvents()
                self.assertEqual(edit.text(), "Привет! 😂 😮\u200d💨 Теперь этот голос будет говорить за меня.")

                # Remove space after ZWJ emoji and insert 3rd trigger right after emoji without space
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
                edit.insert("|")
                app.processEvents()
                self.assertTrue(ctrl._tag_picker.isVisible())
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t"))
                app.processEvents()
                self.assertEqual(edit.text(), "Привет! 😂 😮\u200d💨😂 Теперь этот голос будет говорить за меня.")
                self.assertEqual(
                    ctrl.expand_for_submit(edit.text()),
                    "Привет! [laughter] [sigh][laughter] Теперь этот голос будет говорить за меня.",
                )

                # Atomic backspace deletes trailing surrogate pair + ZWJ emoji cleanly mid-sentence
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
                self.assertEqual(edit.text(), "Привет! 😂 😮\u200d💨Теперь этот голос будет говорить за меня.")
                app.sendEvent(edit, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
                self.assertEqual(edit.text(), "Привет! 😂 Теперь этот голос будет говорить за меня.")
            finally:
                ctrl.close_picker()
                edit.close()
                edit.deleteLater()


if __name__ == "__main__":
    unittest.main()
