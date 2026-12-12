"""ui/main_window/phrases_page.py — Сторінка швидких фраз та історії озвучення."""

from __future__ import annotations

from typing import Any, Dict, List

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.config import BUNDLE_DIR
from core.i18n import tr

from ui.dialogs import WrappingRowLayout

from ._compat import (
    QMenu,
    QuickPhraseDialog,
    config,
    tts_manager,
)
from .styles import make_header_with_help
from .widgets import VoiceComboBox, _QuickPhraseButton, _QuickPhraseScrollArea


class PhrasesPageMixin:
    """Сторінка швидких фраз та історії озвучення."""

    def _build_page_phrases(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(2, 2, 6, 6)
        lay.setSpacing(12)

        lay.addWidget(
            make_header_with_help(
                tr("ui_251", "💬 Швидкі фрази в 1 клік"),
                tr("ui_252", "Для чого потрібні швидкі фрази?"),
                tr(
                    "ui_253",
                    "<b>Миттєві відповіді в 1 клік:</b><br>"
                    "Зручно для фраз, які ви часто використовуєте («Привіт», «Секунду», «Дякую»).<br><br>"
                    "• <b>Мишкою:</b> натисніть картку фрази — програма одразу скаже її вголос.<br>"
                    "• <b>Клавішами:</b> натисніть призначену комбінацію (напр. <b>Alt+1</b>), навіть коли вікно згорнуте.<br>"
                    "• <b>Керування:</b> <b>«+ Додати фразу»</b> створює нову кнопку, а <b>«✎»</b> редагує наявну.",
                ),
            )
        )

        # Картка сітки швидких фраз
        qp_card = QFrame()
        qp_card.setProperty("class", "card")
        qp_lay = QVBoxLayout(qp_card)
        qp_lay.setContentsMargins(14, 12, 14, 12)
        qp_lay.setSpacing(10)

        qp_hdr_row = WrappingRowLayout(h_spacing=8, v_spacing=6, expand_index=0, expand_min_width=110)
        qp_title = QLabel(tr("ui_254", "Натисніть на фразу, щоб озвучити її:"))
        qp_title.setProperty("class", "cardHeader")
        qp_title.setWordWrap(True)
        qp_title.setMinimumWidth(0)
        qp_hdr_row.addWidget(qp_title)

        reset_qp_btn = QPushButton(tr("ui_255", "↺ Відновити стандартні"))
        reset_qp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_qp_btn.setToolTip(tr("ui_256", "Повернути стандартний набір швидких фраз"))
        reset_qp_btn.clicked.connect(self._on_reset_quick_phrases)
        qp_hdr_row.addWidget(reset_qp_btn)

        # Кнопка відкриває діалог із двома кнопками («Додати файлом» та «Записати»)
        add_qp_btn = QPushButton(tr("ui_257", "🎙️ Додати / Записати фразу"))
        add_qp_btn.setProperty("class", "primaryBtn")
        add_qp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_qp_btn.setToolTip(
            tr("ui_258", "Створити свою фразу: записати озвучку тексту у файл (щоб не переозвучувати щоразу) або додати звуковим файлом")
        )
        add_qp_btn.clicked.connect(lambda: self._on_add_quick_phrase(auto_pick_file=False))
        qp_hdr_row.addWidget(add_qp_btn)
        qp_lay.addLayout(qp_hdr_row)

        self.quick_phrases_scroll = _QuickPhraseScrollArea()
        self.quick_phrases_scroll.setWidgetResizable(True)
        self.quick_phrases_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.quick_phrases_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.quick_phrases_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        qp_container = QWidget()
        qp_container.setObjectName("scrollContent")
        self._qp_container_lay = QVBoxLayout(qp_container)
        self._qp_container_lay.setContentsMargins(0, 0, 0, 0)
        self._qp_container_lay.setSpacing(0)

        self.quick_phrases_grid = QGridLayout()
        self.quick_phrases_grid.setContentsMargins(0, 0, 0, 0)
        self.quick_phrases_grid.setSpacing(8)
        for col in range(3):
            self.quick_phrases_grid.setColumnStretch(col, 1)
        self._qp_container_lay.addLayout(self.quick_phrases_grid)
        self._qp_container_lay.addStretch(1)
        self.quick_phrases_scroll.setWidget(qp_container)
        qp_lay.addWidget(self.quick_phrases_scroll)
        lay.addWidget(qp_card)

        # Згортуваний блок звукових команд та реакцій (/ \ |) у стилі блоку VBAN
        from ui.reaction_commands import ReactionCommandsCard

        self.reaction_commands_card = ReactionCommandsCard(
            keyboard_hook=self.keyboard_hook,
            combo_cls=VoiceComboBox,
            defer_list=(QApplication.platformName() != "offscreen"),
        )
        self.reaction_commands_card.commands_changed.connect(self._on_reaction_commands_changed)
        self.reaction_commands_card.style_changed_preview.connect(self._on_reaction_style_preview)
        lay.addWidget(self.reaction_commands_card)

        # Додатковий блок: швидке озвучення довільного тексту та історія
        bottom_card = QFrame()
        bottom_card.setProperty("class", "card")
        b_lay = QVBoxLayout(bottom_card)
        b_lay.setContentsMargins(14, 12, 14, 12)
        b_lay.setSpacing(8)

        b_hdr = WrappingRowLayout(h_spacing=8, v_spacing=6, expand_index=0, expand_min_width=110)
        b_lbl = QLabel(tr("ui_259", "🕘 Історія озвучених фраз:"))
        b_lbl.setProperty("class", "cardHeader")
        b_lbl.setWordWrap(True)
        b_lbl.setMinimumWidth(0)
        b_hdr.addWidget(b_lbl)

        repeat_btn = QPushButton(tr("ui_265", "🔁 Повторити останнє"))
        repeat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        repeat_btn.clicked.connect(tts_manager.repeat_last)
        b_hdr.addWidget(repeat_btn)

        clear_hist_btn = QPushButton(tr("ui_260", "Очистити історію"))
        clear_hist_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_hist_btn.clicked.connect(self._on_clear_history)
        b_hdr.addWidget(clear_hist_btn)
        b_lay.addLayout(b_hdr)

        self.history_list = QListWidget()
        self.history_list.setMinimumHeight(200)
        self.history_list.setMaximumHeight(216)
        self.history_list.setStyleSheet(
            "QListWidget { background-color: #1B1F2D; border: 1px solid #38415E; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 2px 4px; border-radius: 5px; color: #E2E8F0; }"
            "QListWidget::item:hover { background-color: #2E364F; }"
        )
        self.history_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history_list.customContextMenuRequested.connect(self._on_history_context_menu)
        self.history_list.itemDoubleClicked.connect(
            lambda item: tts_manager.speak(str(item.data(Qt.ItemDataRole.UserRole) or item.text() or ""))
        )
        b_lay.addWidget(self.history_list)
        lay.addWidget(bottom_card)

        lay.addStretch(1)
        scroll.setWidget(content)

        self._rebuild_quick_phrases_grid()
        self._refresh_history_list()
        return scroll

    def _on_delete_history_item(self, row_index: int) -> None:
        recent = list(config.get("recent_phrases", []) or [])
        if 0 <= row_index < len(recent):
            recent.pop(row_index)
            config.set("recent_phrases", recent)
            self._refresh_history_list()

    def _on_history_context_menu(self, pos: QPoint) -> None:
        item = self.history_list.itemAt(pos)
        if item is None:
            return
        row_idx = self.history_list.row(item)
        text_val = str(item.data(Qt.ItemDataRole.UserRole) or item.text() or "").strip()
        if not text_val:
            return
        self.history_list.setCurrentItem(item)

        menu = QMenu(self.history_list)
        menu.setStyleSheet(
            "QMenu { background-color: #252A3B; color: #F8FAFC; border: 1px solid #3E4766; border-radius: 8px; padding: 6px; }"
            "QMenu::item { padding: 7px 16px; border-radius: 6px; }"
            "QMenu::item:selected { background-color: #635BFF; }"
            "QMenu::separator { height: 1px; background: #373F59; margin: 4px 6px; }"
        )
        act_speak = menu.addAction(tr("ui.history.ctx.speak", "🔊 Сказати"))
        act_copy = menu.addAction(tr("ui.history.ctx.copy", "📋 Копіювати"))
        act_fav = menu.addAction(tr("ui.history.save_btn", "⭐ В обране"))
        menu.addSeparator()
        act_del = menu.addAction(tr("ui.history.ctx.delete", "🗑 Видалити"))

        chosen = menu.exec(self.history_list.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_speak:
            tts_manager.speak(text_val)
        elif chosen == act_copy:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(text_val)
        elif chosen == act_fav:
            self._on_save_history_to_quick_phrases(text_val)
        elif chosen == act_del:
            self._on_delete_history_item(row_idx)

    def _rebuild_quick_phrases_grid(self) -> None:
        while self.quick_phrases_grid.count():
            item = self.quick_phrases_grid.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        phrases: List[Dict[str, str]] = config.get("quick_phrases", [])
        # Створюємо іконки один раз поза циклом замість повторного парсингу SVG для кожної плитки.
        edit_icon = QIcon(str(BUNDLE_DIR / "assets" / "edit.svg"))
        del_icon = QIcon(str(BUNDLE_DIR / "assets" / "delete.svg"))
        cols = 3
        max_visible_rows = 9
        max_cell_h = 0
        for idx, qp in enumerate(phrases):
            r, c = divmod(idx, cols)
            cell = QFrame()
            cell.setMinimumWidth(0)
            cell.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            cell.setStyleSheet(
                "QFrame { background-color: #2E354B; border: 1px solid #414B6B; border-radius: 10px; }"
                "QFrame:hover { border-color: #7C5CFF; background-color: #363F59; }"
            )
            c_lay = QHBoxLayout(cell)
            c_lay.setContentsMargins(8, 7, 6, 7)
            c_lay.setSpacing(4)

            emoji = qp.get("emoji", "💬")
            title = qp.get("title", tr("ui_268", "Фраза"))
            text = qp.get("text", "")
            hk = qp.get("hotkey", "")

            hk_badge = f" [{hk}]" if hk else ""
            has_audio = bool(qp.get("audio_file"))
            rec_badge = " 🎵" if has_audio else ""
            line1 = f"{emoji} {title}{hk_badge}{rec_badge}"
            play_btn = _QuickPhraseButton(line1, text)
            play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            play_btn.setToolTip(f"{line1}\n{text}" if text else line1)
            play_btn.setStyleSheet(
                "QPushButton { background: transparent; border: none; text-align: left; color: #FFFFFF; font-size: 12px; font-weight: 600; padding: 2px; }"
            )
            play_btn.clicked.connect(lambda checked=False, item_qp=qp: self._trigger_quick_phrase(item_qp))
            c_lay.addWidget(play_btn, 1)

            edit_btn = QPushButton()
            edit_btn.setFixedSize(24, 24)
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            # In a frozen onedir build, assets are stored under PyInstaller's
            # bundle directory (_internal), not beside the executable.
            edit_btn.setIcon(edit_icon)
            edit_btn.setIconSize(QSize(14, 14))
            edit_btn.setStyleSheet("padding: 0px; qproperty-iconSize: 14px 14px;")
            edit_btn.clicked.connect(lambda checked=False, i=idx: self._on_edit_quick_phrase(i))
            c_lay.addWidget(edit_btn)

            del_btn = QPushButton()
            del_btn.setFixedSize(24, 24)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setIcon(del_icon)
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setContentsMargins(0, 0, 0, 0)
            del_btn.setStyleSheet("QPushButton { padding: 0px; text-align: center; }")
            del_btn.clicked.connect(lambda checked=False, i=idx: self._on_delete_quick_phrase(i))
            c_lay.addWidget(del_btn, 0, Qt.AlignmentFlag.AlignCenter)

            self.quick_phrases_grid.addWidget(cell, r, c)
            play_btn.ensurePolished()
            cell.ensurePolished()
            max_cell_h = max(max_cell_h, cell.sizeHint().height())

        rows = (len(phrases) + cols - 1) // cols
        if rows <= 0:
            self.quick_phrases_scroll.setVisible(False)
            self.quick_phrases_scroll.setFixedHeight(0)
        else:
            needs_scroll = rows > max_visible_rows
            visible_rows = min(rows, max_visible_rows)
            spacing = max(0, self.quick_phrases_grid.verticalSpacing())
            target_h = visible_rows * max_cell_h + max(0, visible_rows - 1) * spacing + 2
            self._qp_container_lay.setContentsMargins(0, 0, 6 if needs_scroll else 0, 0)
            self.quick_phrases_scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded if needs_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.quick_phrases_scroll.setFixedHeight(target_h)
            self.quick_phrases_scroll.setVisible(True)

    def _trigger_quick_phrase(self, qp: Dict[str, Any]) -> None:
        tts_manager.speak_quick_phrase(qp)
        self._refresh_history_list()

    def _on_add_quick_phrase(self, auto_pick_file: bool = False) -> None:
        dlg = QuickPhraseDialog(self.keyboard_hook, None, self, auto_pick_file=auto_pick_file)
        if dlg.exec() == QuickPhraseDialog.DialogCode.Accepted:
            phrases = list(config.get("quick_phrases", []))
            phrases.append(dlg.get_result())
            config.set("quick_phrases", phrases)
            self.keyboard_hook.update_from_config(config.data)
            self._rebuild_quick_phrases_grid()
            self._refresh_history_list()

    def _on_save_history_to_quick_phrases(self, phrase_text: str) -> None:
        clean = str(phrase_text or "").strip()
        if not clean:
            return
        title_guess = clean if len(clean) <= 22 else (clean[:21].rstrip() + "…")
        init_data = {
            "title": title_guess,
            "text": clean,
            "hotkey": "",
            "emoji": "⭐",
            "audio_file": "",
        }
        dlg = QuickPhraseDialog(self.keyboard_hook, init_data, self)
        if dlg.exec() == QuickPhraseDialog.DialogCode.Accepted:
            phrases = list(config.get("quick_phrases", []))
            phrases.append(dlg.get_result())
            config.set("quick_phrases", phrases)
            self.keyboard_hook.update_from_config(config.data)
            self._rebuild_quick_phrases_grid()
            self._refresh_history_list()

    def _on_edit_quick_phrase(self, index: int) -> None:
        phrases = list(config.get("quick_phrases", []))
        if not (0 <= index < len(phrases)):
            return
        dlg = QuickPhraseDialog(self.keyboard_hook, phrases[index], self, phrase_index=index)
        if dlg.exec() == QuickPhraseDialog.DialogCode.Accepted:
            phrases[index] = dlg.get_result()
            config.set("quick_phrases", phrases)
            self.keyboard_hook.update_from_config(config.data)
            self._rebuild_quick_phrases_grid()
            self._refresh_history_list()

    def _on_delete_quick_phrase(self, index: int) -> None:
        phrases = list(config.get("quick_phrases", []))
        if 0 <= index < len(phrases):
            if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.delete_phrase", "Точно видалити цю швидку фразу?")) != QMessageBox.StandardButton.Yes:
                return
            phrases.pop(index)
            config.set("quick_phrases", phrases)
            self.keyboard_hook.update_from_config(config.data)
            self._rebuild_quick_phrases_grid()
            self._refresh_history_list()

    def _on_reset_quick_phrases(self) -> None:
        if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.reset_phrases", "Відновити стандартний набір швидких фраз?")) != QMessageBox.StandardButton.Yes:
            return
        from core.config import get_default_quick_phrases_for_lang
        cur_lang = str(config.get("app_language", "en")).strip().lower() or "en"
        config.set("quick_phrases", get_default_quick_phrases_for_lang(cur_lang))
        self.keyboard_hook.update_from_config(config.data)
        self._rebuild_quick_phrases_grid()
        self._refresh_history_list()

    def _refresh_history_list(self) -> None:
        if not hasattr(self, "history_list"):
            return
        self.history_list.clear()
        saved_texts = {
            str(qp.get("text", "") or "").strip().lower()
            for qp in (config.get("quick_phrases", []) or [])
            if isinstance(qp, dict)
        }
        for phrase in config.get("recent_phrases", []):
            text_val = str(phrase or "").strip()
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, text_val)

            row_w = QWidget()
            row_w.setObjectName("historyPhraseRow")
            row_w.setStyleSheet("QWidget#historyPhraseRow { background: transparent; }")
            row_lay = QHBoxLayout(row_w)
            row_lay.setContentsMargins(6, 2, 4, 2)
            row_lay.setSpacing(8)

            lbl = QLabel(text_val)
            lbl.setMinimumWidth(0)
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            lbl.setStyleSheet("background: transparent; border: none; color: #E2E8F0; font-size: 12px;")
            lbl.setToolTip(text_val)
            row_lay.addWidget(lbl, 1)

            already_saved = bool(text_val) and text_val.lower() in saved_texts
            btn_label = (
                tr("ui.history.saved_btn", "★ У швидких")
                if already_saved
                else tr("ui.history.save_btn", "⭐ В обране")
            )
            fav_btn = QPushButton(btn_label)
            fav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            fav_btn.setFixedHeight(22)
            fav_btn.setToolTip(
                tr("ui.history.save_tip", "Записати / додати цю фразу в «Швидкі фрази»")
            )
            if already_saved:
                fav_btn.setStyleSheet(
                    "QPushButton { background-color: #243831; color: #6EE7B7; border: 1px solid #34D399; "
                    "border-radius: 6px; padding: 1px 8px; font-size: 11px; font-weight: 600; }"
                    "QPushButton:hover { background-color: #2D4A3F; }"
                )
            else:
                fav_btn.setStyleSheet(
                    "QPushButton { background-color: #2B334D; color: #E2E8F0; border: 1px solid #445075; "
                    "border-radius: 6px; padding: 1px 8px; font-size: 11px; font-weight: 600; }"
                    "QPushButton:hover { background-color: #7C5CFF; border-color: #8B72FF; color: #FFFFFF; }"
                )
            fav_btn.clicked.connect(lambda checked=False, p=text_val: self._on_save_history_to_quick_phrases(p))
            row_lay.addWidget(fav_btn, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            item.setSizeHint(QSize(0, max(30, row_w.sizeHint().height() + 2)))
            self.history_list.addItem(item)
            self.history_list.setItemWidget(item, row_w)

    def _on_clear_history(self) -> None:
        if not config.get("recent_phrases", []):
            return
        if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.clear_history", "Точно очистити всю історію?")) != QMessageBox.StandardButton.Yes:
            return
        config.set("recent_phrases", [])
        self._refresh_history_list()
