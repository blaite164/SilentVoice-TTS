"""ui/main_window/hotkeys_overlay_page.py — Сторінки налаштування гарячих клавіш і вигляду/позиції тексту на екрані."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox as QtSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.win_api import set_window_capture_excluded

from ui.dialogs import (
    CollapsibleHeaderButton,
    HelpButton,
    WrappingCheckBox,
    confirm_and_open_external_url,
    make_label_selectable,
    toggle_collapsible_widget,
)

from ._compat import config, obs_server
from .styles import make_header_with_help
from .widgets import QComboBox, _modernize_child_spinboxes


class HotkeysOverlayPageMixin:
    """Сторінки налаштування гарячих клавіш і вигляду/позиції тексту на екрані."""

    DEFAULT_COLOR_VALUES: Dict[str, str] = {
        "overlay_text_color": "#FFFFFF",
        "overlay_bg_color": "#13151F",
        "overlay_border_color": "#7C5CFF",
        "obs_text_color": "#FFFFFF",
        "obs_bg_color": "#13151F",
        "obs_border_color": "#7C5CFF",
        "obs_cursor_color": "#9B82FF",
    }

    def _build_page_hotkeys(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(2, 2, 6, 6)
        lay.setSpacing(12)

        lay.addWidget(
            make_header_with_help(
                tr("ui_272", "⌨️ Клавіші для набору тексту та озвучки"),
                tr("ui_273", "Як працюють гарячі клавіші?"),
                tr(
                    "ui_274",
                    "<b>Працюють будь-де:</b> у дзвінках, браузері, документах та іграх.<br><br>"
                    "1. Натисніть клавішу набору (зараз: <code>{hk_toggle}</code>).<br>"
                    "2. Надрукуйте текст — він з'явиться внизу екрана без згортання поточної програми.<br>"
                    "3. Під час набору введіть <code>/</code>, <code>\\</code> або <code>|</code>, оберіть команду й натисніть <b>Tab</b> для швидкої вставки реакції чи звуку.<br>"
                    "4. Натисніть <b>{hk_send}</b> — фраза одразу озвучиться.<br><br>"
                    "<i>Щоб перепризначити будь-яку дію (напр. на <code>CapsLock</code> або <code>F1</code>), натисніть <b>«Змінити клавішу»</b>.</i>",
                ),
            )
        )

        # Таблиця основних гарячих клавіш
        hk_card = QFrame()
        hk_card.setProperty("class", "card")
        hk_lay = QVBoxLayout(hk_card)
        hk_lay.setContentsMargins(16, 14, 16, 14)
        hk_lay.setSpacing(10)

        hk_grid = QGridLayout()
        hk_grid.setHorizontalSpacing(14)
        hk_grid.setVerticalSpacing(9)

        self._hk_edits: Dict[str, QLineEdit] = {}
        hk_specs = [
            (
                "hotkey_toggle_input",
                tr("ui_275", "Почати або завершити набір тексту на екрані:"),
                "Ctrl+Space",
                tr("ui_276", "<b>Головна клавіша набору.</b><br>Натисніть будь-де на ПК, щоб почати друкувати фразу поверх поточної програми."),
            ),
            (
                "hotkey_conversation_mode",
                tr("ui_277", "Режим постійного спілкування (Діалог):"),
                "Ctrl+Shift+Space",
                tr("ui_278", "<b>Режим діалогу без пауз.</b><br>Після озвучення фрази рядок вводу не закривається — можна одразу писати наступну, доки самі не вимкнете режим."),
            ),
            (
                "hotkey_send",
                tr("ui_279", "Озвучити набраний текст:"),
                "Enter",
                tr("ui_280", "<b>Відправка на озвучку.</b><br>Натисніть після набору, щоб програма прочитала фразу вголос (і показала в OBS, якщо увімкнено)."),
            ),
            (
                "hotkey_cancel",
                tr("ui_281", "Скасувати набір (стерти і закрити):"),
                "Esc",
                tr("ui_282", "<b>Швидке скасування.</b><br>Очищає набраний текст і закриває рядок вводу без озвучення."),
            ),
            (
                "hotkey_stop_tts",
                tr("ui_283", "Миттєво зупинити голос:"),
                "Alt+Shift+S",
                tr("ui_284", "<b>Зупинка поточної озвучки.</b><br>1 натискання перериває те, що озвучується зараз (черга зберігається).<br>3 швидких натискання підряд очищають всю чергу."),
            ),
            (
                "hotkey_repeat_last",
                tr("ui_285", "Повторити останню сказану фразу:"),
                "Alt+Shift+R",
                tr("ui_286", "<b>Швидкий повтор.</b><br>Ще раз озвучує вашу останню сказану фразу без повторного набору."),
            ),
            (
                "hotkey_toggle_game_mode",
                tr("hk.toggle_game_mode", "Увімкнути / вимкнути ігровий режим:"),
                "Alt+Shift+G",
                tr("hk.toggle_game_mode_help", "<b>Швидке перемикання ігрового режиму.</b><br>Миттєво вмикає або вимикає ігровий автозахист прямо під час гри."),
            ),
            (
                "hotkey_read_selection",
                tr("hk.read_selection", "Озвучити виділений текст або буфер обміну:"),
                "Alt+Shift+X",
                tr("hk.read_selection_help", "<b>Читання тексту в будь-якій програмі.</b><br>Озвучує виділений мишкою текст без втрати буфера обміну, або читає останній скопійований текст із буфера, якщо нічого не виділено. Доступно, коли увімкнено «Читання тексту»."),
            ),
            (
                "hotkey_ocr_screen",
                tr("hk.ocr_screen", "Розпізнати текст із ділянки екрана (OCR):"),
                "Alt+Shift+Q",
                tr("hk.ocr_screen_help", "<b>Розпізнавання тексту з екрана (OCR).</b><br>Заморожує екран, дає обвести будь-який текст рамкою та відкриває вікно для копіювання чи озвучення. Доступно, коли увімкнено OCR."),
            ),
            (
                "hotkey_stop_chat_tts",
                tr("hk.stop_chat_tts", "Зупинити озвучку чату:"),
                "",
                tr("hk.stop_chat_tts_help", "<b>Зупинка озвучки чату.</b><br>Перериває поточну репліку з чату та очищає чергу чату (не перериває ваш власний голос). Доступно, коли увімкнено «Читати чат»."),
            ),
            (
                "hotkey_toggle_chat_tts",
                tr("hk.toggle_chat_tts", "Призупинити / увімкнути озвучку чату:"),
                "",
                tr("hk.toggle_chat_tts_help", "<b>Швидке вимкнення озвучки чату.</b><br>Тимчасово ставить озвучку глядачів на паузу або знову вмикає її. Доступно, коли увімкнено «Читати чат»."),
            ),
        ]
        self._chat_hotkey_widgets: List[QWidget] = []
        self._selection_hotkey_widgets: List[QWidget] = []
        self._ocr_hotkey_widgets: List[QWidget] = []
        for row_i, (cfg_key, label_text, default_hk, help_txt) in enumerate(hk_specs):
            is_chat_hk = cfg_key in ("hotkey_stop_chat_tts", "hotkey_toggle_chat_tts")
            is_selection_hk = cfg_key == "hotkey_read_selection"
            is_ocr_hk = cfg_key == "hotkey_ocr_screen"
            lbl_wrap = QHBoxLayout()
            lbl_wrap.setSpacing(6)
            lbl_w = QLabel(label_text)
            help_w = HelpButton(label_text.rstrip(":"), help_txt)
            lbl_wrap.addWidget(lbl_w)
            lbl_wrap.addWidget(help_w)
            lbl_wrap.addStretch(1)
            hk_grid.addLayout(lbl_wrap, row_i, 0)

            rst_btn = QPushButton("↺")
            rst_btn.setFixedSize(32, 32)
            rst_btn.setStyleSheet("padding: 0px; font-size: 15px; font-weight: 700;")
            rst_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rst_btn.clicked.connect(lambda checked=False, k=cfg_key, d=default_hk: self._reset_single_hotkey(k, d))
            hk_grid.addWidget(rst_btn, row_i, 1)

            edit = QLineEdit(str(config.get(cfg_key, default_hk)))
            edit.setReadOnly(True)
            edit.setFixedWidth(150)
            edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if is_chat_hk or cfg_key in ("hotkey_toggle_game_mode", "hotkey_read_selection", "hotkey_ocr_screen"):
                edit.setPlaceholderText(tr("hk.not_set", "Не призначено"))
            edit.setProperty("hotkeyField", True)
            self._hk_edits[cfg_key] = edit
            hk_grid.addWidget(edit, row_i, 2)

            rec_btn = QPushButton(tr("ui_287", "Змінити клавішу"))
            rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rec_btn.clicked.connect(lambda checked=False, k=cfg_key, lbl=label_text: self._record_config_hotkey(k, lbl))
            hk_grid.addWidget(rec_btn, row_i, 3)

            if is_chat_hk:
                self._chat_hotkey_widgets.extend([lbl_w, rst_btn, edit, rec_btn])
            elif is_selection_hk:
                self._selection_hotkey_widgets.extend([lbl_w, rst_btn, edit, rec_btn])
            elif is_ocr_hk:
                self._ocr_hotkey_widgets.extend([lbl_w, rst_btn, edit, rec_btn])

        hk_lay.addLayout(hk_grid)
        self.selection_hk_disabled_hint = QLabel(
            tr(
                "hk.selection_disabled_hint",
                "ℹ️ Увімкніть озвучення виділеного тексту у вкладці «Голос та Озвучка → Читання тексту», щоб комбінація запрацювала.",
            )
        )
        self.selection_hk_disabled_hint.setWordWrap(True)
        self.selection_hk_disabled_hint.setProperty("class", "muted")
        make_label_selectable(self.selection_hk_disabled_hint)
        hk_lay.addWidget(self.selection_hk_disabled_hint)
        self._refresh_selection_hotkey_availability()
        self.ocr_hk_disabled_hint = QLabel(
            tr(
                "hk.ocr_disabled_hint",
                "ℹ️ Увімкніть розпізнавання тексту з екрана (OCR) у вкладці «Голос та Озвучка → Читання тексту», щоб комбінація запрацювала.",
            )
        )
        self.ocr_hk_disabled_hint.setWordWrap(True)
        self.ocr_hk_disabled_hint.setProperty("class", "muted")
        make_label_selectable(self.ocr_hk_disabled_hint)
        hk_lay.addWidget(self.ocr_hk_disabled_hint)
        self._refresh_ocr_hotkey_availability()
        self.chat_hk_disabled_hint = QLabel(
            tr(
                "hk.chat_disabled_hint",
                "ℹ️ Кнопки керування озвучкою чату стають активними після увімкнення «Читати та озвучувати повідомлення глядачів» у вкладці «Голос та Озвучка → Чат Twitch».",
            )
        )
        self.chat_hk_disabled_hint.setWordWrap(True)
        self.chat_hk_disabled_hint.setProperty("class", "muted")
        make_label_selectable(self.chat_hk_disabled_hint)
        hk_lay.addWidget(self.chat_hk_disabled_hint)
        self._refresh_chat_hotkey_availability()
        lay.addWidget(hk_card)

        # Ігровий режим (автозахист від зависання в бою + чернетка)
        game_card = QFrame()
        game_card.setProperty("class", "card")
        g_lay = QVBoxLayout(game_card)
        g_lay.setContentsMargins(16, 12, 16, 12)
        g_lay.setSpacing(8)

        g_hdr = QHBoxLayout()
        self.chk_game_mode = WrappingCheckBox(
            tr("input.game_mode_chk", "🎮 Дозволити ігровий режим (автозахист у грі)")
        )
        self.chk_game_mode.setChecked(bool(config.get("game_mode_enabled", True)))
        self.chk_game_mode.setStyleSheet("font-weight: 700; color: #FFFFFF; font-size: 14px;")
        g_hdr.addWidget(self.chk_game_mode)
        g_hdr.addWidget(
            HelpButton(
                tr("input.game_mode_help_title", "Ігровий режим (захист у грі)"),
                tr(
                    "input.game_mode_help_body",
                    "<b>Навіщо це потрібно в іграх?</b><br>"
                    "Під час сліпого набору тексту програма перехоплює клавіші <code>WASD</code>, <code>Пробіл</code> та інші літери, щоб персонаж не бігав.<br><br>"
                    "• <b>У бою:</b> якщо на вас раптом вийшов ворог — клік миші (постріл/приціл) або різкий ривок прицілу миттєво вимикає набір і повертає керування в гру.<br>"
                    "• <b>Поза грою:</b> коли активні Discord, браузер чи робочий стіл, захист не спрацьовує й ввід працює звичайно.<br>"
                    "• <b>Чернетка:</b> недописану фразу можна автоматично зберегти на вказаний час і дописати після бою.<br><br>"
                    "<i>Поза набором тексту мишка не відстежується взагалі — жодного впливу на FPS, сенсу чи античіти.</i>",
                ),
            )
        )
        g_hdr.addStretch(1)
        g_lay.addLayout(g_hdr)

        self.game_mode_subpanel = QWidget()
        gsub_lay = QVBoxLayout(self.game_mode_subpanel)
        gsub_lay.setContentsMargins(18, 2, 0, 0)
        gsub_lay.setSpacing(8)

        self.lbl_game_emergency_cancel = QLabel(
            tr("input.game_emergency_cancel_chk", "⚡ Аварійне скасування набору при стрільбі або різкому русі миші")
        )
        self.lbl_game_emergency_cancel.setToolTip(
            tr("input.game_emergency_cancel_tip", "Миттєво вимикає перехоплення клавіатури при натисканні ЛКМ/ПКМ або швидкому ривку миші (Raw Input).")
        )
        self.lbl_game_emergency_cancel.setWordWrap(True)
        gsub_lay.addWidget(self.lbl_game_emergency_cancel)

        g_sens_row = QHBoxLayout()
        g_sens_row.setContentsMargins(20, 0, 0, 0)
        g_sens_row.setSpacing(10)
        self.game_mouse_sens_lbl = QLabel(tr("input.game_mouse_sens_lbl", "Чутливість ривка миші:"))
        self.game_mouse_sens_combo = QComboBox()
        for label, key in (
            (tr("input.game_sens_high", "Висока (спрацьовує на невеликий рух)"), "high"),
            (tr("input.game_sens_medium", "Середня"), "medium"),
            (tr("input.game_sens_low", "Низька (лише сильний ривок)"), "low"),
            (tr("input.game_sens_click", "Лише клік миші (ЛКМ / ПКМ)"), "click_only"),
        ):
            self.game_mouse_sens_combo.addItem(label, key)
        cur_gs = str(config.get("game_mouse_sensitivity", "low") or "low").strip().lower()
        gs_idx = self.game_mouse_sens_combo.findData(cur_gs)
        if gs_idx >= 0:
            self.game_mouse_sens_combo.setCurrentIndex(gs_idx)
        g_sens_row.addWidget(self.game_mouse_sens_lbl)
        g_sens_row.addWidget(self.game_mouse_sens_combo, 1)
        gsub_lay.addLayout(g_sens_row)

        g_draft_row = QHBoxLayout()
        g_draft_row.setContentsMargins(0, 0, 0, 0)
        g_draft_row.setSpacing(8)
        self.chk_game_save_draft = QCheckBox(
            tr("input.game_save_draft_chk", "💾 Зберігати недописаний текст як чернетку")
        )
        self.chk_game_save_draft.setToolTip(
            tr("input.game_save_draft_tip", "Якщо набір перервало в бою, недописаний текст повернеться при наступному відкритті набору протягом часу зберігання.")
        )
        self.chk_game_save_draft.setChecked(bool(config.get("game_save_draft", True)))
        g_draft_row.addWidget(self.chk_game_save_draft)

        self.game_draft_ttl_spin = QtSpinBox()
        self.game_draft_ttl_spin.setProperty("compactSpin", "true")
        self.game_draft_ttl_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.game_draft_ttl_spin.setRange(5, 300)
        self.game_draft_ttl_spin.setSuffix(tr("input.game_draft_ttl_suffix", " с"))
        self.game_draft_ttl_spin.setFixedSize(74, 26)
        self.game_draft_ttl_spin.setToolTip(tr("input.game_draft_ttl_lbl", "Таймер зберігання чернетки:"))
        self.game_draft_ttl_spin.setValue(max(5, min(300, int(config.get("game_draft_ttl_sec", 20) or 20))))
        g_draft_row.addWidget(self.game_draft_ttl_spin)
        g_draft_row.addStretch(1)
        gsub_lay.addLayout(g_draft_row)

        g_lay.addWidget(self.game_mode_subpanel)

        def _sync_and_save_game_mode() -> None:
            enabled = self.chk_game_mode.isChecked()
            draft_on = self.chk_game_save_draft.isChecked()
            self.game_mode_subpanel.setVisible(enabled)
            self.lbl_game_emergency_cancel.setEnabled(enabled)
            self.game_mouse_sens_lbl.setEnabled(enabled)
            self.game_mouse_sens_combo.setEnabled(enabled)
            self.game_draft_ttl_spin.setEnabled(enabled and draft_on)
            config.update({
                "game_mode_enabled": enabled,
                "game_emergency_cancel": True,
                "game_mouse_sensitivity": str(self.game_mouse_sens_combo.currentData() or "low"),
                "game_save_draft": draft_on,
                "game_draft_ttl_sec": int(self.game_draft_ttl_spin.value()),
            })
            self.keyboard_hook.update_from_config(config.data)

        self.chk_game_mode.toggled.connect(lambda _v: _sync_and_save_game_mode())
        self.game_mouse_sens_combo.currentIndexChanged.connect(lambda _i: _sync_and_save_game_mode())
        self.chk_game_save_draft.toggled.connect(lambda _v: _sync_and_save_game_mode())
        self.game_draft_ttl_spin.valueChanged.connect(lambda _v: _sync_and_save_game_mode())

        self.game_mode_subpanel.setVisible(self.chk_game_mode.isChecked())
        self.lbl_game_emergency_cancel.setEnabled(self.chk_game_mode.isChecked())
        self.game_mouse_sens_lbl.setEnabled(self.chk_game_mode.isChecked())
        self.game_mouse_sens_combo.setEnabled(self.chk_game_mode.isChecked())
        self.game_draft_ttl_spin.setEnabled(self.chk_game_mode.isChecked() and self.chk_game_save_draft.isChecked())
        lay.addWidget(game_card)

        lay.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _sync_interactive_window_options(self, enabled: bool) -> None:
        if enabled:
            self._pre_iw_draggable = bool(config.get("overlay_draggable", False))
            target_drag = True
        else:
            target_drag = bool(getattr(self, "_pre_iw_draggable", False))
        if hasattr(self, "chk_overlay_draggable"):
            self.chk_overlay_draggable.blockSignals(True)
            self.chk_overlay_draggable.setChecked(target_drag)
            self.chk_overlay_draggable.blockSignals(False)
        self._on_overlay_draggable_toggled(target_drag)

    def _on_continuous_chat_toggled(self, checked: bool) -> None:
        config.set("continuous_chat_mode", checked)
        self.keyboard_hook.update_from_config(config.data)
        self.fallback_window.set_continuous_mode(checked)

    def _refresh_chat_hotkey_availability(self) -> None:
        enabled = bool(config.get("twitch_read_viewers", False))
        tip = (
            ""
            if enabled
            else tr(
                "hk.chat_disabled_tip",
                "Недоступно, доки вимкнено читання чату у вкладці «Голос та Озвучка → Чат Twitch»",
            )
        )
        for w in getattr(self, "_chat_hotkey_widgets", []):
            w.setEnabled(enabled)
            w.setToolTip(tip)
        if hasattr(self, "chat_hk_disabled_hint"):
            self.chat_hk_disabled_hint.setVisible(not enabled)

    def _refresh_selection_hotkey_availability(self) -> None:
        enabled = bool(config.get("selection_reader_enabled", False))
        tip = (
            ""
            if enabled
            else tr(
                "hk.selection_disabled_tip",
                "Недоступно, доки функцію вимкнено у вкладці «Голос та Озвучка → Читання тексту»",
            )
        )
        for w in getattr(self, "_selection_hotkey_widgets", []):
            w.setEnabled(enabled)
            w.setToolTip(tip)
        if hasattr(self, "selection_hk_disabled_hint"):
            self.selection_hk_disabled_hint.setVisible(not enabled)

    def _refresh_ocr_hotkey_availability(self) -> None:
        enabled = bool(config.get("ocr_enabled", False))
        tip = (
            ""
            if enabled
            else tr(
                "hk.ocr_disabled_tip",
                "Недоступно, доки OCR вимкнено у вкладці «Голос та Озвучка → Читання тексту»",
            )
        )
        for w in getattr(self, "_ocr_hotkey_widgets", []):
            w.setEnabled(enabled)
            w.setToolTip(tip)
        if hasattr(self, "ocr_hk_disabled_hint"):
            self.ocr_hk_disabled_hint.setVisible(not enabled)

    def _refresh_reaction_commands_for_engine(self) -> None:
        if hasattr(self, "reaction_commands_card"):
            self.reaction_commands_card.rebuild_list()
        if hasattr(self, "fallback_window"):
            self.fallback_window.sync_reaction_button_visibility()
            if self.fallback_window.isVisible() and self.fallback_window._tag_picker.isVisible():
                self.fallback_window._sync_tag_picker()
        if hasattr(self, "ocr_window"):
            self.ocr_window.sync_reaction_button_visibility()
            if self.ocr_window.isVisible() and self.ocr_window._tag_picker.isVisible():
                self.ocr_window._sync_tag_picker()
        if hasattr(self, "test_voice_reaction_controller") and self.test_voice_reaction_controller._tag_picker.isVisible():
            self.test_voice_reaction_controller.sync_picker()
        if hasattr(self, "test_voice_reaction_controller") and self.test_voice_reaction_controller._tag_picker.isVisible():
            self.test_voice_reaction_controller.sync_picker()

    def _record_config_hotkey(
        self,
        cfg_key: str,
        label_text: str,
        *,
        from_reader_tab: bool = False,
        from_ocr_tab: bool = False,
    ) -> None:
        cur = str(config.get(cfg_key, ""))
        from ui.dialogs import HotkeyCaptureDialog

        dlg = HotkeyCaptureDialog(
            self.keyboard_hook,
            cur,
            label_text,
            self,
            exclude_key=f"config:{cfg_key}",
        )
        if dlg.exec() == HotkeyCaptureDialog.DialogCode.Accepted and dlg.recorded_hotkey is not None:
            config.set(cfg_key, dlg.recorded_hotkey)
            if cfg_key in self._hk_edits:
                self._hk_edits[cfg_key].setText(dlg.recorded_hotkey)
            if cfg_key == "hotkey_read_selection" and hasattr(self, "selection_reader_hk_edit"):
                self.selection_reader_hk_edit.setText(dlg.recorded_hotkey)
            if cfg_key == "hotkey_ocr_screen" and hasattr(self, "ocr_hk_edit"):
                self.ocr_hk_edit.setText(dlg.recorded_hotkey)
            if from_reader_tab and dlg.recorded_hotkey and hasattr(self, "selection_reader_enable_chk"):
                if not self.selection_reader_enable_chk.isChecked():
                    self.selection_reader_enable_chk.setChecked(True)
            if from_ocr_tab and dlg.recorded_hotkey and hasattr(self, "ocr_enable_chk"):
                if self.ocr_enable_chk.isEnabled() and not self.ocr_enable_chk.isChecked():
                    self.ocr_enable_chk.setChecked(True)
            self.keyboard_hook.update_from_config(config.data)
            self._refresh_status_banners()

    def _reset_single_hotkey(self, cfg_key: str, default_hk: str) -> None:
        if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.reset_hotkey", "Скинути цю клавішу до стандартного значення?")) != QMessageBox.StandardButton.Yes:
            return
        config.set(cfg_key, default_hk)
        if cfg_key in self._hk_edits:
            self._hk_edits[cfg_key].setText(default_hk)
        if cfg_key == "hotkey_read_selection" and hasattr(self, "selection_reader_hk_edit"):
            self.selection_reader_hk_edit.setText(default_hk)
        if cfg_key == "hotkey_ocr_screen" and hasattr(self, "ocr_hk_edit"):
            self.ocr_hk_edit.setText(default_hk)
        self.keyboard_hook.update_from_config(config.data)
        self._refresh_status_banners()

    def _build_page_overlay(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(2, 2, 6, 6)
        lay.setSpacing(10)

        lay.addWidget(
            make_header_with_help(
                tr("ui_297", "✨ Як виглядає ваш текст на екрані"),
                tr("ui_298", "Текст на екрані під час набору"),
                tr(
                    "ui_299",
                    "<b>Що ви бачите під час набору?</b><br>"
                    "Коли натискаєте <b>{hk_toggle}</b> і друкуєте фразу, текст показується поверх екрана (знизу за замовчуванням).<br><br>"
                    "• Показується лише чистий текст (фон можна налаштувати нижче).<br>"
                    "• Рядок вводу прозорий для кліків мишкою і не заважає іграм чи програмам.<br>"
                    "• Натисніть <b>«✥ Перемістити мишкою»</b>, щоб перетягнути текст у будь-яке зручне місце.",
                ),
            )
        )

        # Основна картка налаштувань вигляду тексту (ко)мпактна, все вміщується на одному екрані!)
        style_card = QFrame()
        style_card.setProperty("class", "card")
        s_lay = QVBoxLayout(style_card)
        s_lay.setContentsMargins(16, 12, 16, 12)
        s_lay.setSpacing(10)

        top_s_row = QHBoxLayout()
        top_s_row.addStretch(1)

        self.move_ov_btn = QPushButton(tr("ui_301", "✥ Перемістити мишкою"))
        self.move_ov_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.move_ov_btn.setToolTip(tr("ui_302", "Дозволяє взяти текст мишкою і перетягнути його в будь-яке місце екрана"))
        self.move_ov_btn.clicked.connect(self._on_toggle_overlay_move_mode)
        top_s_row.addWidget(self.move_ov_btn)

        preview_ov_btn = QPushButton(tr("ui_303", "👁 Показати приклад"))
        preview_ov_btn.setProperty("class", "primaryBtn")
        preview_ov_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        preview_ov_btn.clicked.connect(self._on_preview_overlay_clicked)
        top_s_row.addWidget(preview_ov_btn)
        s_lay.addLayout(top_s_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        grid.addWidget(QLabel(tr("ui_305", "Оформлення:")), 0, 0, Qt.AlignmentFlag.AlignTop)
        ov_style_wrap = QVBoxLayout()
        ov_style_wrap.setContentsMargins(0, 0, 0, 0)
        ov_style_wrap.setSpacing(6)
        self.ov_style_combo = QComboBox()
        self.ov_style_combo.addItem(tr("ui_306", "Тільки текст без фону (Рекомендовано)"), "text_only")
        self.ov_style_combo.addItem(tr("ui_307", "Текст на темній плашці з рамкою"), "boxed")
        self.ov_style_combo.addItem(tr("ui_309", "Активне вікно з полем для вводу та кнопками"), "interactive_window")
        cur_st = str(config.get("overlay_style", "text_only"))
        if cur_st == "interactive_box":
            cur_st = "boxed"
        st_idx = self.ov_style_combo.findData(cur_st)
        self.ov_style_combo.setCurrentIndex(st_idx if st_idx >= 0 else 0)
        self.ov_style_combo.currentIndexChanged.connect(self._on_overlay_setting_changed)
        ov_style_wrap.addWidget(self.ov_style_combo)

        self.chk_overlay_draggable = QCheckBox(tr("overlay.draggable_chk", "✥ Перетягувати вікно мишкою"))
        self.chk_overlay_draggable.setChecked(bool(config.get("overlay_draggable", False)))
        self.chk_overlay_draggable.setToolTip(
            tr(
                "overlay.draggable_tip",
                "Дозволяє в будь-який момент перетягувати мишкою текст, плашку чи активне вікно прямо по екрану.",
            )
        )
        self.chk_overlay_draggable.toggled.connect(self._on_overlay_draggable_toggled)
        ov_style_wrap.addWidget(self.chk_overlay_draggable)
        grid.addLayout(ov_style_wrap, 0, 1)

        grid.addWidget(QLabel(tr("ui_310", "Розмір букв:")), 1, 0)
        self.ov_font_slider = self._make_slider_row(
            grid, 1, 1, 8, 60, int(config.get("overlay_font_size", 18)), " px", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_311", "Яскравість (непрозорість) тексту:")), 2, 0)
        self.ov_txt_op_slider = self._make_slider_row(
            grid, 2, 1, 0, 100, int(config.get("overlay_text_opacity", 100)), " %", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_312", "Товщина темного контуру букв:")), 3, 0)
        self.ov_outline_slider = self._make_slider_row(
            grid, 3, 1, 0, 8, int(config.get("overlay_outline_width", 3)), " px", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_313", "Тінь під буквами:")), 4, 0)
        self.ov_shadow_slider = self._make_slider_row(
            grid, 4, 1, 0, 30, int(config.get("overlay_shadow_blur", 10)), " px", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_314", "Непрозорість фону (якщо з плашкою):")), 5, 0)
        self.ov_bg_op_slider = self._make_slider_row(
            grid, 5, 1, 0, 100, int(config.get("overlay_bg_opacity", 78)), " %", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_315", "Позиція вліво / вправо (X):")), 6, 0)
        self.ov_x_slider = self._make_slider_row(
            grid, 6, 1, -1000, 1000, int(config.get("overlay_x_offset", 0)), " px", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_316", "Висота від низу екрана (Y):")), 7, 0)
        self.ov_y_slider = self._make_slider_row(
            grid, 7, 1, 5, 1000, int(config.get("overlay_y_offset", 85)), " px", self._on_overlay_setting_changed
        )

        grid.addWidget(QLabel(tr("overlay.max_width", "Максимальна ширина тексту:")), 8, 0)
        self.ov_max_width_slider = self._make_slider_row(
            grid, 8, 1, 360, 1800, int(config.get("overlay_max_width", 1120)), " px", self._on_overlay_setting_changed
        )

        self.ov_elements_op_lbl = QLabel(tr("overlay.elements_opacity", "Прозорість вікна (крім фону):"))
        grid.addWidget(self.ov_elements_op_lbl, 9, 0)
        self.ov_elements_op_slider = self._make_slider_row(
            grid, 9, 1, 15, 100, int(config.get("overlay_elements_opacity", 30)), " %", self._on_overlay_setting_changed
        )

        s_lay.addLayout(grid)
        self._refresh_interactive_window_controls()

        # Кольори зліва, а кнопка «Скинути до стандартних» вирівняна до правого боку вікна
        bottom_row = QHBoxLayout()
        self.btn_ov_text_col = QPushButton(tr("ui_317", "🎨 Колір тексту"))
        self.btn_ov_text_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ov_text_col.clicked.connect(lambda: self._pick_color("overlay_text_color"))
        self.btn_ov_bg_col = QPushButton(tr("ui_318", "🎨 Колір плашки"))
        self.btn_ov_bg_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ov_bg_col.clicked.connect(lambda: self._pick_color("overlay_bg_color"))
        self.btn_ov_border_col = QPushButton(tr("ui_319", "🎨 Колір рамки"))
        self.btn_ov_border_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ov_border_col.clicked.connect(lambda: self._pick_color("overlay_border_color"))
        bottom_row.addWidget(self.btn_ov_text_col)
        bottom_row.addWidget(self.btn_ov_bg_col)
        bottom_row.addWidget(self.btn_ov_border_col)
        bottom_row.addStretch(1)

        reset_defaults_btn = QPushButton(tr("ui_320", "↺ Скинути до стандартних"))
        reset_defaults_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_defaults_btn.clicked.connect(self._on_reset_overlay_defaults)
        bottom_row.addWidget(reset_defaults_btn)

        s_lay.addLayout(bottom_row)
        lay.addWidget(style_card)

        # Додаткові опції: Приховати від OBS або запису екрана + Збереження чернетки при закритті
        extra_card = QFrame()
        extra_card.setProperty("class", "card")
        ex_col = QVBoxLayout(extra_card)
        ex_col.setContentsMargins(16, 10, 16, 10)
        ex_col.setSpacing(8)

        ex_lay = QHBoxLayout()
        ex_lay.setSpacing(8)

        self.chk_hide_from_capture = WrappingCheckBox(tr("ui_322", "Приховати від OBS або запису екрана"))
        self.chk_hide_from_capture.setChecked(bool(config.get("hide_from_capture", False)))
        self.chk_hide_from_capture.setToolTip(
            tr("ui_323", "Ви бачитимете набраний текст на своєму моніторі, але на стрімі в OBS чи записі екрана рядок вводу буде прихований")
        )
        self.chk_hide_from_capture.toggled.connect(self._on_hide_from_capture_toggled)
        ex_lay.addWidget(self.chk_hide_from_capture)
        ex_lay.addWidget(
            HelpButton(
                tr("ui_322", "Приховати від OBS або запису екрана"),
                tr(
                    "ui_324",
                    "<b>Коли це потрібно?</b><br>"
                    "Лише якщо ви стрімите або записуєте екран і не хочете, щоб глядачі бачили, як ви набираєте текст.<br><br>"
                    "• <b>Коли увімкнено:</b> на вашому моніторі набраний текст і рядок вводу видно, а на записі відео чи стрімі в OBS — ні.<br>"
                    "• <b>Готові субтитри</b> через Browser Source у розділі OBS показуватимуться як зазвичай.<br><br>"
                    "<i>Якщо ви не ведете запис або стріми — вмикати не потрібно.</i>",
                ),
            )
        )
        ex_lay.addStretch(1)
        ex_col.addLayout(ex_lay)

        self.chk_continuous_chat = WrappingCheckBox(
            tr("ui_293", "💬 Режим спілкування: не закривати вікно набору після Enter (написав → відправив → одразу пишеш далі)")
        )
        self.chk_continuous_chat.setToolTip(
            tr("ui_294", "Коли увімкнено, після відправки фрази (Enter) вікно залишається активним для наступного речення, доки ви знову не натиснете комбінацію клавіш або Esc")
        )
        self.chk_continuous_chat.setChecked(bool(config.get("continuous_chat_mode", False)))
        self.chk_continuous_chat.toggled.connect(self._on_continuous_chat_toggled)
        ex_col.addWidget(self.chk_continuous_chat)

        timed_grid = QGridLayout()
        timed_grid.setContentsMargins(0, 0, 0, 0)
        timed_grid.setHorizontalSpacing(8)
        timed_grid.setVerticalSpacing(8)
        timed_grid.setColumnStretch(3, 1)

        self.chk_save_draft_on_close = WrappingCheckBox(
            tr("overlay.save_draft_on_close_chk", "💾 Зберігати недописаний текст при закритті набору")
        )
        self.chk_save_draft_on_close.setChecked(bool(config.get("save_draft_on_close", True)))
        self.chk_save_draft_on_close.setToolTip(
            tr(
                "overlay.save_draft_on_close_tip",
                "Якщо випадково закрили набір без озвучення (Esc або хоткеєм), недописаний текст повернеться при повторному відкритті протягом вказаного часу.",
            )
        )
        timed_grid.addWidget(self.chk_save_draft_on_close, 0, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        timed_grid.addWidget(
            HelpButton(
                tr("overlay.save_draft_on_close_chk", "💾 Зберігати недописаний текст при закритті набору"),
                tr(
                    "overlay.save_draft_on_close_help",
                    "<b>Захист від випадкового закриття:</b><br>"
                    "Якщо ви не встигли дописати фразу та випадково закрили рядок вводу (<code>Esc</code>, хоткеєм або кнопкою), текст збережеться як тимчасова чернетка.<br><br>"
                    "При повторному відкритті в межах вказаних секунд праворуч недописаний текст автоматично повернеться, щоб не довелося вводити його наново.",
                ),
            ),
            0,
            1,
            Qt.AlignmentFlag.AlignVCenter,
        )
        self.spin_draft_keep_ttl = QtSpinBox()
        self.spin_draft_keep_ttl.setProperty("compactSpin", "true")
        self.spin_draft_keep_ttl.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin_draft_keep_ttl.setRange(1, 300)
        self.spin_draft_keep_ttl.setSuffix(tr("input.game_draft_ttl_suffix", " с"))
        self.spin_draft_keep_ttl.setFixedSize(74, 26)
        self.spin_draft_keep_ttl.setToolTip(
            tr("overlay.draft_keep_ttl_tip", "Скільки секунд зберігати недописаний текст після закриття")
        )
        self.spin_draft_keep_ttl.setValue(max(1, min(300, int(config.get("draft_keep_ttl_sec", 10) or 10))))
        timed_grid.addWidget(self.spin_draft_keep_ttl, 0, 2, Qt.AlignmentFlag.AlignVCenter)

        def _sync_general_draft_settings() -> None:
            on = self.chk_save_draft_on_close.isChecked()
            self.spin_draft_keep_ttl.setEnabled(on)
            config.update({
                "save_draft_on_close": on,
                "draft_keep_ttl_sec": int(self.spin_draft_keep_ttl.value()),
            })
            self.keyboard_hook.update_from_config(config.data)

        self.chk_save_draft_on_close.toggled.connect(lambda _v: _sync_general_draft_settings())
        self.spin_draft_keep_ttl.valueChanged.connect(lambda _v: _sync_general_draft_settings())
        self.spin_draft_keep_ttl.setEnabled(self.chk_save_draft_on_close.isChecked())

        self.chk_auto_close_input = WrappingCheckBox(
            tr("input.auto_close_chk", "⏱️ Автоматично вимикати режим вводу при бездіяльності")
        )
        self.chk_auto_close_input.setChecked(bool(config.get("auto_close_input_enabled", False)))
        self.chk_auto_close_input.setToolTip(
            tr(
                "input.auto_close_tip",
                "Якщо випадково увімкнули набір і поле порожнє (або введено не більше 1 символу), режим вводу автоматично закриється (як по Esc) через вказаний час.",
            )
        )
        timed_grid.addWidget(self.chk_auto_close_input, 1, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        timed_grid.addWidget(
            HelpButton(
                tr("input.auto_close_chk", "⏱️ Автоматично вимикати режим вводу при бездіяльності"),
                tr(
                    "input.auto_close_help",
                    "<b>Захист від випадкового запуску набору:</b><br>"
                    "Якщо ви випадково активували режим вводу та не помітили індикатор, програма автоматично натисне закриття (<code>Esc</code>) після вказаної кількості секунд бездіяльності.<br><br>"
                    "Спрацьовує <b>лише коли поле порожнє або введено не більше 1 символу</b> — якщо ви вже почали писати фразу (2+ символи), автозакриття не заважатиме.",
                ),
            ),
            1,
            1,
            Qt.AlignmentFlag.AlignVCenter,
        )
        self.spin_auto_close_input_sec = QtSpinBox()
        self.spin_auto_close_input_sec.setProperty("compactSpin", "true")
        self.spin_auto_close_input_sec.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin_auto_close_input_sec.setRange(5, 300)
        self.spin_auto_close_input_sec.setSuffix(tr("input.game_draft_ttl_suffix", " с"))
        self.spin_auto_close_input_sec.setFixedSize(74, 26)
        self.spin_auto_close_input_sec.setToolTip(
            tr("input.auto_close_sec_tip", "Через скільки секунд бездіяльності автоматично вимикати режим вводу")
        )
        self.spin_auto_close_input_sec.setValue(max(5, min(300, int(config.get("auto_close_input_sec", 20) or 20))))
        timed_grid.addWidget(self.spin_auto_close_input_sec, 1, 2, Qt.AlignmentFlag.AlignVCenter)
        ex_col.addLayout(timed_grid)

        def _sync_auto_close_input_settings() -> None:
            on = self.chk_auto_close_input.isChecked()
            self.spin_auto_close_input_sec.setEnabled(on)
            config.update({
                "auto_close_input_enabled": on,
                "auto_close_input_sec": int(self.spin_auto_close_input_sec.value()),
            })
            if on:
                self._arm_input_inactivity_timer()
            else:
                self._stop_input_inactivity_timer()

        self.chk_auto_close_input.toggled.connect(lambda _v: _sync_auto_close_input_settings())
        self.spin_auto_close_input_sec.valueChanged.connect(lambda _v: _sync_auto_close_input_settings())
        self.spin_auto_close_input_sec.setEnabled(self.chk_auto_close_input.isChecked())

        lay.addWidget(extra_card)

        # Інтеграція з чатом Twitch (без реєстрації на dev.twitch.tv)
        from core.twitch_chat import twitch_chat

        twitch_card = QFrame()
        twitch_card.setProperty("class", "card")
        tw_lay = QVBoxLayout(twitch_card)
        tw_lay.setContentsMargins(16, 10, 16, 10)
        tw_lay.setSpacing(0)

        tw_hdr_row = QHBoxLayout()
        tw_hdr_row.setContentsMargins(0, 0, 0, 0)
        self.twitch_expand_btn = CollapsibleHeaderButton()
        self.twitch_expand_btn.setCheckable(True)
        self.twitch_expand_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.twitch_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.twitch_expand_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.twitch_expand_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.twitch_expand_btn.setText(tr("twitch.card.title", "💬 Надсилання фраз у чат Twitch"))
        self.twitch_expand_btn.setStyleSheet(
            "QToolButton { border: 0; background: transparent; color: #F1F5F9; "
            "font-size: 14px; font-weight: 700; padding: 4px; text-align: left; }"
            "QToolButton:hover { color: #A78BFA; }"
        )
        tw_hdr_row.addWidget(self.twitch_expand_btn, 1)
        self.twitch_badge_lbl = QLabel()
        self.twitch_badge_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        self.twitch_badge_lbl.setVisible(False)
        tw_hdr_row.addWidget(self.twitch_badge_lbl)
        tw_lay.addLayout(tw_hdr_row)

        self.twitch_body = QWidget()
        self.twitch_body.setMinimumWidth(0)
        tw_body_lay = QVBoxLayout(self.twitch_body)
        tw_body_lay.setContentsMargins(0, 8, 0, 0)
        tw_body_lay.setSpacing(8)

        self.twitch_enable_chk = WrappingCheckBox(tr("twitch.enable", "Дублювати озвучені фрази в чат Twitch"))
        self.twitch_enable_chk.setChecked(bool(config.get("twitch_enabled", False)))
        tw_body_lay.addWidget(self.twitch_enable_chk)

        self.twitch_intercept_chk = WrappingCheckBox(
            tr("twitch.intercept_own", "Перехоплювати мої повідомлення з чату Twitch та озвучувати")
        )
        self.twitch_intercept_chk.setChecked(bool(config.get("twitch_intercept_own", False)))
        tw_body_lay.addWidget(self.twitch_intercept_chk)

        tw_help = QLabel(
            tr(
                "twitch.help",
                "Натисніть «Отримати токен», виберіть Bot Chat Token, увійдіть у Twitch і скопіюйте Access Token.",
            )
        )
        tw_help.setWordWrap(True)
        tw_help.setMinimumWidth(0)
        tw_help.setStyleSheet("color: #AAB4C8;")
        tw_body_lay.addWidget(tw_help)
        self.twitch_get_token_btn = QPushButton(tr("twitch.get_token", "🔑 Отримати токен (twitchtokengenerator.com)"))
        self.twitch_get_token_btn.clicked.connect(
            lambda: confirm_and_open_external_url(self, "https://twitchtokengenerator.com/")
        )
        tw_body_lay.addWidget(self.twitch_get_token_btn, 0, Qt.AlignmentFlag.AlignLeft)

        tw_form = QGridLayout()
        tw_form.setColumnStretch(1, 1)
        tw_form.addWidget(QLabel(tr("twitch.token", "Access Token:")), 0, 0)
        tw_tok_wrap = QHBoxLayout()
        tw_tok_wrap.setContentsMargins(0, 0, 0, 0)
        tw_tok_wrap.setSpacing(6)
        self.twitch_token_edit = QLineEdit(str(config.get("twitch_token", "")))
        self.twitch_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.twitch_token_edit.setPlaceholderText(tr("twitch.token_ph", "Вставте Access Token із twitchtokengenerator.com"))
        self.twitch_token_eye_btn = QToolButton()
        self.twitch_token_eye_btn.setFixedSize(32, 32)
        self.twitch_token_eye_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.twitch_token_eye_btn.setStyleSheet("padding: 0px; font-size: 15px;")
        self.twitch_token_eye_btn.setCheckable(True)
        self.twitch_token_eye_btn.setText("👁")
        self.twitch_token_eye_btn.toggled.connect(
            lambda shown: self.twitch_token_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
            )
        )
        tw_tok_wrap.addWidget(self.twitch_token_edit, 1)
        tw_tok_wrap.addWidget(self.twitch_token_eye_btn)
        tw_form.addLayout(tw_tok_wrap, 0, 1)

        tw_form.addWidget(QLabel(tr("twitch.channel", "Канал (необов'язково):")), 1, 0)
        self.twitch_channel_edit = QLineEdit(str(config.get("twitch_channel", "")))
        self.twitch_channel_edit.setPlaceholderText(tr("twitch.channel_ph", "Ваш канал (або вкажіть інший)"))
        tw_form.addWidget(self.twitch_channel_edit, 1, 1)
        tw_body_lay.addLayout(tw_form)

        tw_actions = QHBoxLayout()
        self.twitch_test_btn = QPushButton(tr("twitch.test", "Надіслати тест у чат"))
        self.twitch_status_lbl = QLabel()
        self.twitch_status_lbl.setWordWrap(True)
        self.twitch_status_lbl.setMinimumWidth(0)
        tw_actions.addWidget(self.twitch_test_btn)
        tw_actions.addStretch(1)
        tw_body_lay.addLayout(tw_actions)
        tw_body_lay.addWidget(self.twitch_status_lbl)

        self.twitch_body.setVisible(False)
        tw_lay.addWidget(self.twitch_body)

        def _toggle_twitch_body(checked: bool) -> None:
            toggle_collapsible_widget(self.twitch_expand_btn, self.twitch_body, checked)

        self.twitch_expand_btn.toggled.connect(_toggle_twitch_body)

        import weakref

        win_ref = weakref.ref(self)

        def _emit_twitch_status_safe(st: str, dtl: str) -> None:
            w = win_ref()
            if w is None:
                return
            try:
                w.twitch_status_changed.emit(st, dtl)
            except RuntimeError:
                pass

        def _emit_twitch_resolved_safe(u: str, c: str) -> None:
            w = win_ref()
            if w is None:
                return
            try:
                w.twitch_resolved.emit(u, c)
            except RuntimeError:
                pass

        self._reconnect_signal(self.twitch_status_changed, "_slot_twitch_status", self._apply_twitch_status_ui)
        twitch_chat.set_status_callback(_emit_twitch_status_safe)

        def _on_twitch_resolved(_user: str, chan: str) -> None:
            if chan and not self.twitch_channel_edit.text().strip():
                self.twitch_channel_edit.blockSignals(True)
                self.twitch_channel_edit.setText(chan)
                self.twitch_channel_edit.blockSignals(False)
                config.set("twitch_channel", chan)

        self._reconnect_signal(self.twitch_resolved, "_slot_twitch_resolved", _on_twitch_resolved)
        twitch_chat.set_resolved_callback(_emit_twitch_resolved_safe)

        self.twitch_enable_chk.toggled.connect(lambda _c: self._save_twitch_settings("overlay"))
        self.twitch_intercept_chk.toggled.connect(lambda _c: self._save_twitch_settings("overlay"))
        self.twitch_token_edit.editingFinished.connect(lambda: self._save_twitch_settings("overlay"))
        self.twitch_channel_edit.editingFinished.connect(lambda: self._save_twitch_settings("overlay"))
        self._sync_twitch_connection()

        def _on_twitch_test_finished(ok: bool, message: str) -> None:
            self.twitch_test_btn.setEnabled(True)
            self.twitch_status_lbl.setStyleSheet("color: #4ADE80;" if ok else "color: #F87171;")
            self.twitch_status_lbl.setText(message)

        self._reconnect_signal(self.twitch_test_finished, "_slot_twitch_test", _on_twitch_test_finished)

        def _send_twitch_test() -> None:
            self._save_twitch_settings("overlay")
            tok = self.twitch_token_edit.text().strip()
            chan = self.twitch_channel_edit.text().strip()
            if not tok:
                self.twitch_status_lbl.setStyleSheet("color: #FACC15;")
                self.twitch_status_lbl.setText(
                    tr("twitch.err.fill_fields", "Вставте Access Token Twitch.")
                )
                return
            self.twitch_test_btn.setEnabled(False)
            self.twitch_status_lbl.setStyleSheet("")
            self.twitch_status_lbl.setText(tr("twitch.testing", "Підключення та надсилання тесту..."))

            def _worker() -> None:
                try:
                    ok, clean_chan = twitch_chat.test_connection(
                        "",
                        tok,
                        chan,
                        test_message=tr("twitch.test_chat_msg", "SilentVoice: тест чату Twitch!"),
                    )
                    msg = tr("twitch.test_ok", "Тестове повідомлення надіслано в #{channel}.", channel=clean_chan)
                    self._safe_emit(self.twitch_test_finished, ok, msg)
                except Exception as exc:
                    msg = tr("twitch.test_fail", "Помилка: {error}", error=str(exc))
                    self._safe_emit(self.twitch_test_finished, False, msg)

            threading.Thread(target=_worker, daemon=True).start()

        self.twitch_test_btn.clicked.connect(_send_twitch_test)
        lay.addWidget(twitch_card)

        lay.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _make_slider_row(
        self,
        grid: QGridLayout,
        row: int,
        col: int,
        min_v: int,
        max_v: int,
        val: int,
        suffix: str,
        callback,
    ) -> QSlider:
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(min_v, max_v)
        slider.setSingleStep(1)
        slider.setPageStep(1)
        slider.setValue(val)
        val_lbl = QLabel(f"{val}{suffix}")
        fm = QFontMetrics(val_lbl.font())
        max_lbl_w = max(
            fm.horizontalAdvance(f"{min_v}{suffix}"),
            fm.horizontalAdvance(f"{max_v}{suffix}"),
        ) + 4
        val_lbl.setFixedWidth(max(36, max_lbl_w))
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        slider._val_lbl = val_lbl  # type: ignore[attr-defined]
        slider._val_suffix = suffix  # type: ignore[attr-defined]
        slider.valueChanged.connect(lambda v: (val_lbl.setText(f"{v}{suffix}"), callback()))
        h.addWidget(slider, 1)
        h.addWidget(val_lbl)
        grid.addWidget(wrap, row, col)
        return slider

    @staticmethod
    def _set_slider_silently(slider: QSlider, val: int) -> None:
        slider.blockSignals(True)
        slider.setValue(val)
        slider.blockSignals(False)
        lbl = getattr(slider, "_val_lbl", None)
        suffix = getattr(slider, "_val_suffix", "")
        if lbl is not None:
            lbl.setText(f"{slider.value()}{suffix}")

    def _on_preview_overlay_clicked(self) -> None:
        if str(self.ov_style_combo.currentData()) == "interactive_window":
            self.fallback_window.open_and_focus()
        else:
            self.overlay.show_preview()

    def _refresh_interactive_window_controls(self) -> None:
        if not hasattr(self, "ov_elements_op_lbl") or not hasattr(self, "ov_elements_op_slider"):
            return
        cur_style = str(
            self.ov_style_combo.currentData()
            if hasattr(self, "ov_style_combo")
            else config.get("overlay_style", "text_only")
        )
        is_iw = cur_style == "interactive_window"
        self.ov_elements_op_lbl.setVisible(is_iw)
        wrap = self.ov_elements_op_slider.parentWidget()
        if wrap is not None:
            wrap.setVisible(is_iw)

    def _on_overlay_setting_changed(self) -> None:
        prev_style = str(config.get("overlay_style", "text_only") or "text_only")
        new_style = str(self.ov_style_combo.currentData() or "text_only")
        new_input_mode = "fallback" if new_style == "interactive_window" else "hook"
        style_changed = prev_style != new_style
        config.update({
            "overlay_style": new_style,
            "input_mode": new_input_mode,
            "overlay_font_size": self.ov_font_slider.value(),
            "overlay_bg_opacity": self.ov_bg_op_slider.value(),
            "overlay_elements_opacity": self.ov_elements_op_slider.value() if hasattr(self, "ov_elements_op_slider") else int(config.get("overlay_elements_opacity", 30)),
            "overlay_text_opacity": self.ov_txt_op_slider.value(),
            "overlay_outline_width": self.ov_outline_slider.value(),
            "overlay_shadow_blur": self.ov_shadow_slider.value(),
            "overlay_x_offset": self.ov_x_slider.value(),
            "overlay_y_offset": self.ov_y_slider.value(),
            "overlay_max_width": self.ov_max_width_slider.value(),
        }, auto_save=style_changed)
        if not style_changed:
            config.schedule_save()
        if prev_style != "interactive_window" and new_style == "interactive_window":
            self._sync_interactive_window_options(True)
        elif prev_style == "interactive_window" and new_style != "interactive_window":
            self._sync_interactive_window_options(False)
        if style_changed:
            self._refresh_interactive_window_controls()
            self.keyboard_hook.update_from_config(config.data)

        is_dragging = any(
            s is not None and s.isSliderDown()
            for s in (
                self.ov_font_slider,
                self.ov_bg_op_slider,
                getattr(self, "ov_elements_op_slider", None),
                self.ov_txt_op_slider,
                self.ov_outline_slider,
                self.ov_shadow_slider,
                self.ov_x_slider,
                self.ov_y_slider,
                self.ov_max_width_slider,
            )
        )
        if is_dragging and not style_changed:
            timer = getattr(self, "_ov_preview_timer", None)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(16)
                timer.timeout.connect(self._flush_overlay_preview_update)
                self._ov_preview_timer = timer
            self._ov_preview_style = new_style
            if not timer.isActive():
                timer.start()
            return

        timer = getattr(self, "_ov_preview_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        self._apply_overlay_preview(new_style)

    def _flush_overlay_preview_update(self) -> None:
        style = getattr(self, "_ov_preview_style", str(config.get("overlay_style", "text_only") or "text_only"))
        self._apply_overlay_preview(style)

    def _apply_overlay_preview(self, style: str) -> None:
        self.fallback_window.apply_theme_from_config()
        if self.fallback_window.isVisible():
            self.fallback_window.reposition_only()
        if style != "interactive_window":
            self.overlay.reposition()
            if self.overlay.isVisible() and self.overlay._mode == "preview":
                self.overlay.update()
                self.overlay._hide_timer.start(4000)
            else:
                self.overlay.show_preview()

    def _on_overlay_draggable_toggled(self, checked: bool) -> None:
        config.set("overlay_draggable", bool(checked))
        if hasattr(self, "overlay"):
            self.overlay._apply_win32_flags()
            if self.overlay.isVisible():
                self.overlay._sync_drag_mask()
                self.overlay.update()
        if hasattr(self, "fallback_window"):
            self.fallback_window.sync_draggable_cursor()

    def _on_toggle_overlay_move_mode(self) -> None:
        new_state = not self.overlay.is_move_mode
        self.overlay.set_interactive_move(new_state)

    def _on_overlay_move_mode_changed(self, active: bool) -> None:
        if active:
            self.move_ov_btn.setText(tr("ui_325", "✅ Зафіксувати місце"))
            self.move_ov_btn.setProperty("class", "successBtn")
        else:
            self.move_ov_btn.setText(tr("ui_301", "✥ Перемістити мишкою"))
            self.move_ov_btn.setProperty("class", "")
        self.move_ov_btn.style().unpolish(self.move_ov_btn)
        self.move_ov_btn.style().polish(self.move_ov_btn)

    def _on_overlay_dragged(self, x_off: int, y_off: int) -> None:
        self._set_slider_silently(self.ov_x_slider, x_off)
        self._set_slider_silently(self.ov_y_slider, y_off)

    def _ask_reset_with_colors(self, default_colors: Dict[str, str]) -> Optional[bool]:
        """
        Якщо хоча б один колір відрізняється від стандартного, запитує:
        True = скинути усе, False = скинути усе крім кольорів, None = скасувати.
        Якщо всі кольори вже стандартні — одразу повертає True.
        """
        has_custom = any(
            str(config.get(k, d)).strip().upper() != d.upper()
            for k, d in default_colors.items()
        )
        if not has_custom:
            answer = QMessageBox.question(
                self,
                tr("ui.reset_colors_title", "Скидання налаштувань"),
                tr("ui.reset_defaults_confirm", "Скинути налаштування цього розділу до стандартних?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return True if answer == QMessageBox.StandardButton.Yes else None
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(tr("ui.reset_colors_title", "Скидання налаштувань"))
        box.setText(
            tr(
                "ui.reset_colors_msg",
                "Ви налаштували власні кольори. Скинути усе разом із кольорами чи залишити обрані кольори?",
            )
        )
        btn_all = box.addButton(tr("ui.reset_all_btn", "Скинути усе"), QMessageBox.ButtonRole.AcceptRole)
        btn_keep = box.addButton(tr("ui.reset_keep_colors_btn", "Скинути усе, крім кольорів"), QMessageBox.ButtonRole.ActionRole)
        btn_cancel = box.addButton(tr("ui.cancel_btn", "Скасувати"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_keep)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_all:
            return True
        if clicked == btn_keep:
            return False
        return None

    def _on_reset_overlay_defaults(self) -> None:
        ov_colors = {
            "overlay_text_color": "#FFFFFF",
            "overlay_bg_color": "#13151F",
            "overlay_border_color": "#7C5CFF",
        }
        reset_colors = self._ask_reset_with_colors(ov_colors)
        if reset_colors is None:
            return
        if self.overlay.is_move_mode:
            self.overlay.set_interactive_move(False)
        upd: Dict[str, Any] = {
            "overlay_style": "text_only",
            "overlay_draggable": False,
            "input_mode": "hook",
            "overlay_font_size": 18,
            "overlay_text_opacity": 100,
            "overlay_outline_width": 3,
            "overlay_shadow_blur": 10,
            "overlay_bg_opacity": 78,
            "overlay_elements_opacity": 30,
            "overlay_x_offset": 0,
            "overlay_y_offset": 85,
            "overlay_screen_name": "",
            "overlay_max_width": 1120,
            "overlay_input_width": 560,
            "overlay_input_height": 136,
        }
        if reset_colors:
            upd.update(ov_colors)
        config.update(upd)
        self.keyboard_hook.update_from_config(config.data)
        self.fallback_window.apply_theme_from_config()
        if self.fallback_window.isVisible():
            self.fallback_window._sync_window_size_and_theme_for_show()
        if hasattr(self, "chk_overlay_draggable"):
            self.chk_overlay_draggable.blockSignals(True)
            self.chk_overlay_draggable.setChecked(False)
            self.chk_overlay_draggable.blockSignals(False)

        self.ov_style_combo.blockSignals(True)
        self.ov_style_combo.setCurrentIndex(0)
        self.ov_style_combo.blockSignals(False)

        self._set_slider_silently(self.ov_font_slider, 18)
        self._set_slider_silently(self.ov_txt_op_slider, 100)
        self._set_slider_silently(self.ov_outline_slider, 3)
        self._set_slider_silently(self.ov_shadow_slider, 10)
        self._set_slider_silently(self.ov_bg_op_slider, 78)
        if hasattr(self, "ov_elements_op_slider"):
            self._set_slider_silently(self.ov_elements_op_slider, 30)
        self._refresh_interactive_window_controls()
        self._set_slider_silently(self.ov_x_slider, 0)
        self._set_slider_silently(self.ov_y_slider, 85)
        self._set_slider_silently(self.ov_max_width_slider, 1120)

        self.overlay.show_preview()

    def _pick_color(self, config_key: str, is_obs: bool = False) -> None:
        default_hex = self.DEFAULT_COLOR_VALUES.get(config_key, "#FFFFFF")
        cur = QColor(str(config.get(config_key, default_hex)))
        dlg = QColorDialog(cur, self)
        dlg.setWindowTitle(tr("ui_326", "Оберіть колір"))
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        _modernize_child_spinboxes(dlg)
        bb = dlg.findChild(QDialogButtonBox)
        if bb is not None:
            reset_btn = bb.addButton(
                tr("ui.color_reset_default", "↺ Стандартний колір"),
                QDialogButtonBox.ButtonRole.ResetRole,
            )
            reset_btn.clicked.connect(lambda: dlg.setCurrentColor(QColor(default_hex)))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            col = dlg.currentColor()
            if col.isValid():
                config.set(config_key, col.name())
                if is_obs:
                    obs_server.broadcast_style()
                else:
                    self.fallback_window.apply_theme_from_config()
                    self.overlay.show_preview()

    def _on_hide_from_capture_toggled(self, checked: bool) -> None:
        config.set("hide_from_capture", checked)
        self._apply_window_capture_protection()

    def _apply_window_capture_protection(self) -> None:
        # Захист від запису екрана / OBS діє виключно для вікон вводу тексту (оверлею та інтерактивного вікна),
        # головне вікно програми завжди залишається видимим.
        set_window_capture_excluded(int(self.winId()), False)
        self.overlay.update_capture_affinity()
        self.fallback_window.update_capture_affinity()
        if hasattr(self, "ocr_window"):
            self.ocr_window.update_capture_affinity()
