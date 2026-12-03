import copy
import sys
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from core.config import config
from core.text_normalizer import apply_word_replacements
from core.tts_manager import tts_manager


class WordReplacementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self) -> None:
        self._orig_data = copy.deepcopy(config._data)
        self._save_patch = patch.object(config, "save", return_value=None)
        self._save_patch.start()

    def tearDown(self) -> None:
        self._save_patch.stop()
        config._data = self._orig_data

    def test_whole_word_special_chars_single_pass_and_tag_protection(self) -> None:
        rules = [
            {"source": "afk", "target": "афека", "whole_word": True, "enabled": True},
            {"source": "gg", "target": "джі джі", "whole_word": True, "enabled": True},
            {"source": "C++", "target": "сі плюс плюс", "whole_word": True, "enabled": True},
            {"source": "whisper", "target": "віспер", "whole_word": True, "enabled": True},
            {"source": "а", "target": "а б", "whole_word": True, "enabled": True},
            {"source": "disabled_word", "target": "ніколи", "whole_word": True, "enabled": False},
        ]
        src = "[whisper] Привіт afk, egg, gg, C++, disabled_word, А!"
        out = apply_word_replacements(src, rules, enabled=True)
        # [whisper] всередині квадратних дужок захищено; egg не зачепило; А замінилось один раз
        self.assertEqual(out, "[whisper] Привіт афека, egg, джі джі, сі плюс плюс, disabled_word, а б!")
        # При вимкненому словнику нічого не міняється
        self.assertEqual(apply_word_replacements(src, rules, enabled=False), src)

    def test_longer_phrase_priority_and_substring_mode(self) -> None:
        rules = [
            {"source": "lol", "target": "лол", "whole_word": True, "enabled": True},
            {"source": "lol cat", "target": "кіт сміється", "whole_word": True, "enabled": True},
            {"source": "sub", "target": "саб", "whole_word": False, "enabled": True},
        ]
        out = apply_word_replacements("LOL cat, lol, submarine", rules, enabled=True)
        self.assertEqual(out, "кіт сміється, лол, сабmarine")

    def test_tts_manager_prepare_text_applies_replacements(self) -> None:
        config._data["app_language"] = "uk"
        config._data["normalize_numbers_enabled"] = True
        config._data["word_replacements_enabled"] = True
        config._data["word_replacements"] = [
            {"source": "afk", "target": "відійшов", "whole_word": True, "enabled": True},
        ]
        synth_txt = tts_manager._prepare_tts_synth_text("Я AFK 50%")
        self.assertIn("відійшов", synth_txt)
        self.assertNotIn("50%", synth_txt)

    def test_word_replacements_dialog_add_and_save(self) -> None:
        from ui.dialogs import WordReplacementsDialog

        config._data["word_replacements_enabled"] = True
        config._data["word_replacements"] = []
        dlg = WordReplacementsDialog()
        try:
            dlg.src_edit.setText("gg")
            dlg.dst_edit.setText("гарна гра")
            dlg.chk_whole.setChecked(True)
            dlg._on_add_or_update()

            dlg.test_input.setText("Всім gg!")
            self.assertIn("гарна гра", dlg.test_output_lbl.text())

            dlg._save_and_accept()
            saved = config.get("word_replacements", [])
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["source"], "gg")
            self.assertEqual(saved[0]["target"], "гарна гра")
        finally:
            dlg.close()
            dlg.deleteLater()
            QApplication.processEvents()

    def test_word_replacements_dialog_escapes_html_and_merges_duplicate_on_edit(self) -> None:
        from PySide6.QtWidgets import QLabel
        from ui.dialogs import WordReplacementsDialog

        config._data["word_replacements_enabled"] = True
        config._data["word_replacements"] = []
        dlg = WordReplacementsDialog()
        try:
            dlg.src_edit.setText("<3")
            dlg.dst_edit.setText("сердечко & любов")
            dlg._on_add_or_update()

            row0 = dlg.rules_list.itemWidget(dlg.rules_list.item(0))
            lbl0 = row0.findChild(QLabel)
            self.assertIsNotNone(lbl0)
            assert lbl0 is not None
            self.assertIn("&lt;3", lbl0.text())
            self.assertIn("&amp;", lbl0.text())

            dlg.src_edit.setText("brb")
            dlg.dst_edit.setText("скоро")
            dlg._on_add_or_update()
            self.assertEqual(len(dlg._rules), 2)

            # Edit rule #1 ("brb") and rename its source to existing "<3" -> must merge without duplicate
            dlg._edit_rule(1)
            dlg.src_edit.setText("<3")
            dlg.dst_edit.setText("серце")
            dlg._on_add_or_update()
            self.assertEqual(len(dlg._rules), 1)
            self.assertEqual(dlg._rules[0]["source"], "<3")
            self.assertEqual(dlg._rules[0]["target"], "серце")
        finally:
            dlg.close()
            dlg.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
