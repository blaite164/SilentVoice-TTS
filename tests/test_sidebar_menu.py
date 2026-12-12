import unittest
from unittest.mock import patch

try:
    import _test_env  # noqa: F401
except ImportError:
    import tests._test_env  # noqa: F401

from PySide6.QtCore import QPoint
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication

from core.config import config
from core.i18n import get_ui_language, set_ui_language
from ui.main_window import MainWindow


class SidebarContextMenuTests(unittest.TestCase):
    def _make_state_patches(self, initial: dict | None = None):
        state = {
            "online_items": [],
            "ai_items": [],
            "use_socks5_proxy": False,
            "obs_enabled": False,
            "auto_check_updates": False,
            "ai_spellcheck_enabled": False,
            "first_run_lang_checked": True,
            "first_run_help_shown": True,
            "sidebar_hidden_sections": [],
            "sidebar_always_mini": False,
        }
        if initial:
            state.update(initial)
        base_get = config.get

        def _fake_get(key, default=None):
            if key in state:
                return state[key]
            return base_get(key, default)

        def _fake_set(key, value):
            state[key] = value

        def _fake_update(data, **_kwargs):
            state.update(data)

        return state, _fake_get, _fake_set, _fake_update

    def test_context_menu_actions_and_section_visibility(self) -> None:
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        state, fake_get, fake_set, fake_update = self._make_state_patches()

        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                menu = win._build_sidebar_context_menu()
                try:
                    actions = menu.actions()
                    # 6 sections + 1 separator + 1 "always mini"
                    self.assertEqual(len(actions), 8)
                    self.assertTrue(actions[6].isSeparator())

                    section_actions = actions[:6]
                    for act in section_actions:
                        self.assertTrue(act.isCheckable())
                        self.assertTrue(act.isChecked())
                        self.assertTrue(act.isEnabled())

                    mini_act = actions[7]
                    self.assertTrue(mini_act.isCheckable())
                    self.assertFalse(mini_act.isChecked())
                    self.assertEqual(mini_act.data(), "always_mini")
                finally:
                    menu.deleteLater()

                # Hide current section ("tts", index 0) -> button hides and page switches to next visible ("phrases", 1)
                self.assertEqual(win.pages.currentIndex(), 0)
                win._toggle_sidebar_section("tts")
                self.assertEqual(state["sidebar_hidden_sections"], ["tts"])
                self.assertTrue(win.nav_buttons[0].isHidden())
                self.assertFalse(win.nav_buttons[1].isHidden())
                self.assertEqual(win.pages.currentIndex(), 1)

                # Hide 4 more sections, leaving only "audio" visible
                for key in ("phrases", "hotkeys", "overlay", "obs"):
                    win._toggle_sidebar_section(key)
                self.assertEqual(
                    state["sidebar_hidden_sections"],
                    ["tts", "phrases", "hotkeys", "overlay", "obs"],
                )
                self.assertEqual(win.pages.currentIndex(), 5)
                self.assertFalse(win.nav_buttons[5].isHidden())

                # Cannot hide the last remaining section ("audio")
                win._toggle_sidebar_section("audio")
                self.assertNotIn("audio", state["sidebar_hidden_sections"])
                self.assertFalse(win.nav_buttons[5].isHidden())

                menu2 = win._build_sidebar_context_menu()
                try:
                    acts2 = menu2.actions()
                    for act in acts2[:5]:
                        self.assertFalse(act.isChecked())
                        self.assertTrue(act.isEnabled())
                    self.assertTrue(acts2[5].isChecked())
                    self.assertFalse(acts2[5].isEnabled())
                finally:
                    menu2.deleteLater()

                # Show "tts" again
                win._toggle_sidebar_section("tts")
                self.assertFalse(win.nav_buttons[0].isHidden())
                self.assertNotIn("tts", state["sidebar_hidden_sections"])
            finally:
                win.close()
                win.deleteLater()

    def test_always_mini_mode_toggles_and_persists(self) -> None:
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        state, fake_get, fake_set, fake_update = self._make_state_patches()

        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                win.show()
                win.resize(1300, 820)
                app.processEvents()
                win._update_sidebar_compact_mode(force=True)
                app.processEvents()
                self.assertFalse(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 175)

                # Enable "always mini" even on a wide window
                win._set_sidebar_always_mini(True)
                app.processEvents()
                self.assertTrue(state["sidebar_always_mini"])
                self.assertTrue(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 44)

                # Resizing wide keeps mini mode active
                win.resize(1400, 840)
                app.processEvents()
                self.assertTrue(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 44)

                # Disable "always mini" on a wide window -> expands back to 175px
                win._set_sidebar_always_mini(False)
                app.processEvents()
                self.assertFalse(state["sidebar_always_mini"])
                self.assertFalse(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 175)

                # Narrow window still triggers responsive mini mode when always_mini is False
                win.resize(900, 820)
                app.processEvents()
                win._update_sidebar_compact_mode(force=True)
                app.processEvents()
                self.assertTrue(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 44)
            finally:
                win.close()
                win.deleteLater()

    def test_startup_restores_hidden_sections_and_always_mini_and_context_menu_propagation(self) -> None:
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        state, fake_get, fake_set, fake_update = self._make_state_patches(
            {
                "sidebar_hidden_sections": ["tts", "obs"],
                "sidebar_always_mini": True,
            }
        )

        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                win.show()
                win.resize(1300, 820)
                app.processEvents()
                self.assertTrue(win._sidebar_compact)
                self.assertEqual(win.right_sidebar.width(), 44)
                self.assertTrue(win.nav_buttons[0].isHidden())
                self.assertFalse(win.nav_buttons[1].isHidden())
                self.assertTrue(win.nav_buttons[4].isHidden())
                # Page 0 ("tts") is hidden -> starts on first visible page (1, "phrases")
                self.assertEqual(win.pages.currentIndex(), 1)

                # Verify right-clicking sidebar & child buttons invokes _on_sidebar_context_menu
                with patch.object(win, "_on_sidebar_context_menu") as mock_ctx:
                    for target in (
                        win.right_sidebar,
                        win.nav_buttons[1],
                        win.donate_btn,
                        win.toggle_typing_sidebar_btn,
                        win.sidebar_lang_combo,
                    ):
                        ev = QContextMenuEvent(
                            QContextMenuEvent.Reason.Mouse,
                            QPoint(4, 4),
                            target.mapToGlobal(QPoint(4, 4)),
                        )
                        QApplication.sendEvent(target, ev)
                    self.assertEqual(mock_ctx.call_count, 5)
            finally:
                win.close()
                win.deleteLater()

    def test_live_ui_language_switch_preserves_sidebar_state(self) -> None:
        app = QApplication.instance() or QApplication([])
        orig_ui = get_ui_language()
        state, fake_get, fake_set, fake_update = self._make_state_patches(
            {
                "ui_language": "uk",
                "app_language": "uk",
                "sidebar_hidden_sections": ["obs"],
                "sidebar_always_mini": True,
            }
        )
        try:
            set_ui_language("uk")
            with (
                patch.object(config, "get", side_effect=fake_get),
                patch.object(config, "set", side_effect=fake_set),
                patch.object(config, "update", side_effect=fake_update),
                patch.object(config, "schedule_save", lambda *a, **k: None),
                patch.object(config, "save", lambda *a, **k: None),
                patch("ui.main_window.obs_server.broadcast_style"),
            ):
                win = MainWindow()
                try:
                    en_idx = win.ui_lang_combo.findData("en")
                    self.assertGreaterEqual(en_idx, 0)
                    win.ui_lang_combo.setCurrentIndex(en_idx)
                    app.processEvents()
                    app.processEvents()

                    self.assertTrue(win._sidebar_compact)
                    self.assertEqual(win.right_sidebar.width(), 44)
                    self.assertTrue(win.nav_buttons[4].isHidden())
                    menu = win._build_sidebar_context_menu()
                    try:
                        self.assertEqual(menu.actions()[-1].text(), "Always mini")
                    finally:
                        menu.deleteLater()
                finally:
                    win.close()
                    win.deleteLater()
        finally:
            set_ui_language(orig_ui)

    def test_emoji_buttons_use_unclipped_qicons_in_mini_and_wide_modes(self) -> None:
        from ui.dialogs import apply_emoji_button_icon, make_emoji_icon
        from PySide6.QtWidgets import QPushButton

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        icon = make_emoji_icon("⏹", 18)
        self.assertFalse(icon.isNull())
        self.assertGreaterEqual(len(icon.availableSizes()), 1)

        btn = QPushButton()
        apply_emoji_button_icon(btn, "⏹", 18)
        self.assertEqual(btn.text(), "")
        self.assertFalse(btn.icon().isNull())

        state, fake_get, fake_set, fake_update = self._make_state_patches({"sidebar_always_mini": True})
        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                win.show()
                win.resize(1300, 820)
                app.processEvents()
                # Mini mode: icon-only buttons have empty text and non-null HiDPI QIcons
                self.assertTrue(win._sidebar_compact)
                self.assertEqual(win.stop_sound_btn.text(), "")
                self.assertFalse(win.stop_sound_btn.icon().isNull())
                self.assertEqual(win.toggle_typing_sidebar_btn.text(), "")
                self.assertFalse(win.toggle_typing_sidebar_btn.icon().isNull())
                self.assertEqual(win.donate_btn.text(), "")
                self.assertFalse(win.donate_btn.icon().isNull())
                for nav_btn in win.nav_buttons:
                    self.assertEqual(nav_btn.text(), "")
                    self.assertFalse(nav_btn.icon().isNull())
                    self.assertIn("text-align: center", nav_btn.styleSheet())

                # Wide mode: leading emoji is rendered as crisp QIcon beside label text
                win._set_sidebar_always_mini(False)
                app.processEvents()
                self.assertFalse(win._sidebar_compact)
                self.assertNotEqual(win.stop_sound_btn.text(), "")
                self.assertFalse(win.stop_sound_btn.icon().isNull())
                self.assertFalse(win.save_tts_audio_btn.icon().isNull())
                self.assertEqual(win.save_tts_audio_btn.text(), "")
            finally:
                win.close()
                win.deleteLater()

    def test_two_level_vertical_sidebar_adapts_to_height_and_hidden_sections(self) -> None:
        from PySide6.QtWidgets import QBoxLayout

        app = QApplication.instance() or QApplication([])
        state, fake_get, fake_set, fake_update = self._make_state_patches()
        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                win.show()
                # Tall window -> Level 0 (hint label visible, stacked buttons)
                win.resize(1300, 760)
                app.processEvents()
                win._update_sidebar_compact_mode(force=True)
                app.processEvents()
                self.assertEqual(win._sidebar_short_level, 0)
                self.assertFalse(win.sidebar_hk_label.isHidden())
                self.assertEqual(win._sb_ac_btns_row.direction(), QBoxLayout.Direction.TopToBottom)
                self.assertNotEqual(win.stop_sound_btn.text(), "")

                # Medium-short window (would touch filters with 2-line status reserve) -> Level 1 (hint hidden, buttons stacked)
                win.resize(1300, 560)
                app.processEvents()
                self.assertEqual(win._sidebar_short_level, 1)
                self.assertTrue(win.sidebar_hk_label.isHidden())
                self.assertEqual(win._sb_ac_btns_row.direction(), QBoxLayout.Direction.TopToBottom)
                self.assertNotEqual(win.stop_sound_btn.text(), "")

                # Very short window -> Level 2 (full-width equal buttons side-by-side in 1 row, elastic height 24..32; other buttons stay elastic)
                win.resize(1300, 460)
                app.processEvents()
                self.assertEqual(win._sidebar_short_level, 2)
                self.assertTrue(win.sidebar_hk_label.isHidden())
                self.assertEqual(win._sb_ac_btns_row.direction(), QBoxLayout.Direction.LeftToRight)
                self.assertEqual(win.stop_sound_btn.text(), "")
                self.assertEqual(win.toggle_typing_sidebar_btn.text(), "")
                self.assertGreater(win.stop_sound_btn.width(), 55)
                self.assertLessEqual(abs(win.stop_sound_btn.width() - win.toggle_typing_sidebar_btn.width()), 1)
                self.assertEqual(win.stop_sound_btn.height(), 32)
                self.assertEqual(win.toggle_typing_sidebar_btn.height(), 32)
                self.assertGreater(win.live_status_label.y(), win._sb_ac_btns_wrap.geometry().bottom())
                self.assertFalse(win.stop_sound_btn.icon().isNull())
                self.assertFalse(win.toggle_typing_sidebar_btn.icon().isNull())

                # At synced minimum height, buttons stay full-width, height flexes (24..32px), and 2-line status never overlaps
                win._on_tts_status_changed("⏳ Підготовка голосу (Silero TTS v5)...")
                app.processEvents()
                min_h = win.minimumHeight()
                win.resize(1300, min_h)
                app.processEvents()
                self.assertEqual(win._sidebar_short_level, 2)
                self.assertGreater(win.stop_sound_btn.width(), 55)
                self.assertLessEqual(abs(win.stop_sound_btn.width() - win.toggle_typing_sidebar_btn.width()), 1)
                self.assertGreaterEqual(win.stop_sound_btn.height(), 24)
                self.assertLessEqual(win.stop_sound_btn.height(), 32)
                self.assertTrue(win.live_status_label.isVisible())
                self.assertGreater(win.live_status_label.y(), win._sb_ac_btns_wrap.geometry().bottom())
                self.assertGreater(win._sb_action_card.y(), win._sb_filters_container.geometry().bottom())

                down_levels = []
                for h in range(650, min_h - 1, -5):
                    win.resize(1300, h)
                    app.processEvents()
                    down_levels.append(win._sidebar_short_level)
                self.assertEqual(down_levels, sorted(down_levels))

                up_levels = []
                for h in range(min_h, 652, 5):
                    win.resize(1300, h)
                    app.processEvents()
                    up_levels.append(win._sidebar_short_level)
                self.assertEqual(up_levels, sorted(up_levels, reverse=True))

                # Hiding 3 sections frees vertical space -> at h=560 Level 0 fits again
                for sec in ("hotkeys", "overlay", "obs"):
                    win._toggle_sidebar_section(sec)
                win.resize(1300, 560)
                app.processEvents()
                self.assertEqual(win._sidebar_short_level, 0)
                self.assertFalse(win.sidebar_hk_label.isHidden())
                self.assertEqual(win._sb_ac_btns_row.direction(), QBoxLayout.Direction.TopToBottom)
            finally:
                win.close()
                win.deleteLater()

    def test_initial_layout_buttons_settled_before_show(self) -> None:
        app = QApplication.instance() or QApplication([])
        state, fake_get, fake_set, fake_update = self._make_state_patches()
        with (
            patch.object(config, "get", side_effect=fake_get),
            patch.object(config, "set", side_effect=fake_set),
            patch.object(config, "update", side_effect=fake_update),
            patch.object(config, "schedule_save", lambda *a, **k: None),
            patch.object(config, "save", lambda *a, **k: None),
        ):
            win = MainWindow()
            try:
                pre_level = win._sidebar_short_level
                pre_nav = win.nav_buttons[0].size()
                pre_don = win.donate_btn.size()
                pre_stop = win.stop_sound_btn.size()
                pre_tog = win.toggle_typing_sidebar_btn.size()

                win.show()
                app.processEvents()

                self.assertEqual(win._sidebar_short_level, pre_level)
                self.assertEqual(win.nav_buttons[0].size(), pre_nav)
                self.assertEqual(win.donate_btn.size(), pre_don)
                self.assertEqual(win.stop_sound_btn.size(), pre_stop)
                self.assertEqual(win.toggle_typing_sidebar_btn.size(), pre_tog)
            finally:
                win.close()
                win.deleteLater()


if __name__ == "__main__":
    unittest.main()
