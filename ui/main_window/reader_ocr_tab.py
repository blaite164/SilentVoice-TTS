"""ui/main_window/reader_ocr_tab.py — Вкладка читання виділеного тексту та розпізнавання тексту з екрана (OCR)."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Dict

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr

from ui.dialogs import HelpButton, OcrAppearanceDialog, make_label_selectable, open_non_modal_dialog

from ._compat import config, tts_manager
from .styles import _fit_compact_action_btn
from .widgets import QComboBox


class ReaderOcrTabMixin:
    """Вкладка читання виділеного тексту та розпізнавання тексту з екрана (OCR)."""

    def _build_tts_tab_selection_reader(self) -> QWidget:
        """Вкладка налаштувань озвучення виділеного тексту в будь-якій програмі та з буфера обміну."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # 1. Основні налаштування та гаряча клавіша
        enable_card = QFrame()
        enable_card.setProperty("class", "card")
        en_lay = QVBoxLayout(enable_card)
        en_lay.setContentsMargins(14, 12, 14, 12)
        en_lay.setSpacing(8)

        en_hdr = QHBoxLayout()
        en_title = QLabel(tr("reader.card.title", "📖 Озвучення виділеного тексту та буфера"))
        en_title.setProperty("class", "cardHeader")
        en_hdr.addWidget(en_title)
        en_hdr.addWidget(
            HelpButton(
                tr("reader.help.title", "Як працює озвучення виділеного тексту?"),
                tr(
                    "reader.help.body",
                    "<b>Озвучення тексту в будь-якій програмі:</b> у браузері, документах, месенджерах чи редакторах.<br><br>"
                    "1. Виділіть текст мишкою й натисніть призначену комбінацію клавіш.<br>"
                    "2. Програма зчитає виділення <b>без перезапису вашого буфера обміну</b> (існуючі дані та скопійовані файли не втратяться).<br>"
                    "3. Якщо нічого не виділено — озвучиться останній текст із буфера обміну (можна вимкнути нижче).<br><br>"
                    "<i>Озвучення не змінює OBS-субтитри, не проганяється через AI-орфографію та миттєво зупиняється клавішею стоп.</i>",
                ),
            )
        )
        en_hdr.addStretch(1)

        self.selection_reader_status_lbl = QLabel()
        self.selection_reader_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        en_hdr.addWidget(self.selection_reader_status_lbl)
        en_lay.addLayout(en_hdr)

        self.selection_reader_enable_chk = QCheckBox(
            tr("reader.enable_chk", "Увімкнути озвучення виділеного тексту та буфера за клавішею")
        )
        self.selection_reader_enable_chk.setChecked(bool(config.get("selection_reader_enabled", False)))
        en_lay.addWidget(self.selection_reader_enable_chk)

        hk_row = QHBoxLayout()
        hk_row.setContentsMargins(24, 2, 0, 2)
        hk_row.setSpacing(8)
        hk_lbl_text = tr("reader.hotkey_lbl", "Гаряча клавіша читання:")
        hk_row.addWidget(QLabel(hk_lbl_text))
        hk_row.addStretch(1)

        sr_rst_btn = QPushButton("↺")
        sr_rst_btn.setFixedSize(32, 32)
        sr_rst_btn.setStyleSheet("padding: 0px; font-size: 15px; font-weight: 700;")
        sr_rst_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sr_rst_btn.clicked.connect(lambda: self._reset_single_hotkey("hotkey_read_selection", "Alt+Shift+X"))
        hk_row.addWidget(sr_rst_btn)

        self.selection_reader_hk_edit = QLineEdit(str(config.get("hotkey_read_selection", "Alt+Shift+X")))
        self.selection_reader_hk_edit.setReadOnly(True)
        self.selection_reader_hk_edit.setFixedWidth(150)
        self.selection_reader_hk_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.selection_reader_hk_edit.setPlaceholderText(tr("hk.not_set", "Не призначено"))
        self.selection_reader_hk_edit.setProperty("hotkeyField", True)
        hk_row.addWidget(self.selection_reader_hk_edit)

        sr_rec_btn = QPushButton(tr("ui_287", "Змінити клавішу"))
        sr_rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sr_rec_btn.clicked.connect(
            lambda: self._record_config_hotkey("hotkey_read_selection", hk_lbl_text, from_reader_tab=True)
        )
        hk_row.addWidget(sr_rec_btn)
        en_lay.addLayout(hk_row)

        self.selection_reader_clip_fallback_chk = QCheckBox(
            tr("reader.clip_fallback_chk", "Якщо нічого не виділено — озвучувати останнє скопійоване з буфера обміну")
        )
        self.selection_reader_clip_fallback_chk.setChecked(bool(config.get("selection_reader_clipboard_fallback", True)))
        en_lay.addWidget(self.selection_reader_clip_fallback_chk)

        self.selection_reader_pause_on_own_chk = QCheckBox(
            tr("reader.pause_on_own_chk", "Призупиняти читання, коли я озвучую свій текст (продовжити після моєї фрази)")
        )
        self.selection_reader_pause_on_own_chk.setChecked(bool(config.get("selection_reader_pause_on_own_speech", True)))
        en_lay.addWidget(self.selection_reader_pause_on_own_chk)

        self.selection_reader_strip_urls_chk = QCheckBox(
            tr("reader.strip_urls_chk", "Видаляти посилання (http / www) перед озвученням")
        )
        self.selection_reader_strip_urls_chk.setChecked(bool(config.get("selection_reader_strip_urls", True)))
        en_lay.addWidget(self.selection_reader_strip_urls_chk)

        hk_stop_cur = str(config.get("hotkey_stop_tts", "Alt+Shift+S") or "Alt+Shift+S")
        self.selection_reader_audio_note = QLabel(
            tr(
                "reader.audio_note",
                "Озвучення йде у ваші звичайні аудіоканали без AI-коректора, субтитрів OBS і чату Twitch. Поточне читання можна зупинити клавішею зупинки голосу ({hk_stop}).",
                hk_stop=hk_stop_cur,
            )
        )
        self.selection_reader_audio_note.setWordWrap(True)
        self.selection_reader_audio_note.setProperty("class", "muted")
        make_label_selectable(self.selection_reader_audio_note)
        en_lay.addWidget(self.selection_reader_audio_note)
        lay.addWidget(enable_card)

        # 2. Розпізнавання тексту з екрана (OCR)
        ocr_card = QFrame()
        ocr_card.setProperty("class", "card")
        ocr_lay = QVBoxLayout(ocr_card)
        ocr_lay.setContentsMargins(14, 12, 14, 12)
        ocr_lay.setSpacing(8)

        ocr_hdr = QHBoxLayout()
        ocr_title = QLabel(tr("ocr.card.title", "📷 Розпізнавання тексту з екрана (OCR)"))
        ocr_title.setProperty("class", "cardHeader")
        ocr_hdr.addWidget(ocr_title)
        ocr_hdr.addWidget(
            HelpButton(
                tr("ocr.help.title", "Як працює розпізнавання тексту з екрана?"),
                tr(
                    "ocr.help.body",
                    "<b>Офлайн OCR (PP-OCRv5):</b> розпізнає текст із будь-якої ділянки екрана (ігри, картинки, відео, меню, спливаючі підказки).<br><br>"
                    "1. Натисніть гарячу клавішу OCR та обведіть потрібну область мишкою (підтримуються всі монітори та будь-який масштаб Windows, напр. 130%).<br>"
                    "2. Українська, російська, англійська та ще 30+ мов розпізнаються <b>навіть упереміш в одному рядку</b> без підміни літер.<br>"
                    "3. Відкриється вікно, де текст можна відредагувати, скопіювати або одразу озвучити (вигляд налаштовується кнопкою «Оформлення вікна»).",
                ),
            )
        )
        ocr_hdr.addStretch(1)

        self.ocr_status_lbl = QLabel()
        self.ocr_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        ocr_hdr.addWidget(self.ocr_status_lbl)
        ocr_lay.addLayout(ocr_hdr)

        self.ocr_enable_chk = QCheckBox(
            tr("ocr.enable_chk", "Увімкнути розпізнавання тексту з екрана за клавішею")
        )
        self.ocr_enable_chk.setChecked(bool(config.get("ocr_enabled", False)))
        ocr_lay.addWidget(self.ocr_enable_chk)

        ocr_hk_row = QHBoxLayout()
        ocr_hk_row.setContentsMargins(24, 2, 0, 2)
        ocr_hk_row.setSpacing(8)
        ocr_hk_lbl_text = tr("ocr.hotkey_lbl", "Гаряча клавіша OCR:")
        ocr_hk_lbl = QLabel(ocr_hk_lbl_text)
        ocr_hk_row.addWidget(ocr_hk_lbl)
        ocr_hk_row.addStretch(1)

        ocr_rst_btn = QPushButton("↺")
        ocr_rst_btn.setFixedSize(32, 32)
        ocr_rst_btn.setStyleSheet("padding: 0px; font-size: 15px; font-weight: 700;")
        ocr_rst_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ocr_rst_btn.clicked.connect(lambda: self._reset_single_hotkey("hotkey_ocr_screen", "Alt+Shift+Q"))
        ocr_hk_row.addWidget(ocr_rst_btn)

        self.ocr_hk_edit = QLineEdit(str(config.get("hotkey_ocr_screen", "Alt+Shift+Q")))
        self.ocr_hk_edit.setReadOnly(True)
        self.ocr_hk_edit.setFixedWidth(150)
        self.ocr_hk_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ocr_hk_edit.setPlaceholderText(tr("hk.not_set", "Не призначено"))
        self.ocr_hk_edit.setProperty("hotkeyField", True)
        ocr_hk_row.addWidget(self.ocr_hk_edit)

        self.ocr_rec_btn = QPushButton(tr("ui_287", "Змінити клавішу"))
        self.ocr_rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ocr_rec_btn.clicked.connect(
            lambda: self._record_config_hotkey("hotkey_ocr_screen", ocr_hk_lbl_text, from_ocr_tab=True)
        )
        ocr_hk_row.addWidget(self.ocr_rec_btn)
        self._ocr_tab_hk_widgets = [ocr_hk_lbl, ocr_rst_btn, self.ocr_hk_edit, self.ocr_rec_btn]
        self._ocr_tab_hk_btns = [ocr_rst_btn, self.ocr_rec_btn]
        ocr_lay.addLayout(ocr_hk_row)

        self.ocr_auto_speak_chk = QCheckBox(
            tr("ocr.auto_speak_chk", "🔊 Автоматично озвучувати розпізнаний текст")
        )
        self.ocr_auto_speak_chk.setChecked(bool(config.get("ocr_auto_speak", False)))
        ocr_lay.addWidget(self.ocr_auto_speak_chk)

        self.ocr_auto_speak_show_win_wrap = QWidget()
        ocr_sub_lay = QHBoxLayout(self.ocr_auto_speak_show_win_wrap)
        ocr_sub_lay.setContentsMargins(24, 0, 0, 0)
        ocr_sub_lay.setSpacing(0)
        self.ocr_auto_speak_show_win_chk = QCheckBox(
            tr("ocr.auto_speak_show_window_chk", "Відкривати вікно OCR при автоозвученні")
        )
        self.ocr_auto_speak_show_win_chk.setChecked(bool(config.get("ocr_auto_speak_show_window", False)))
        ocr_sub_lay.addWidget(self.ocr_auto_speak_show_win_chk)
        ocr_lay.addWidget(self.ocr_auto_speak_show_win_wrap)

        ocr_act_row = QHBoxLayout()
        ocr_act_row.setSpacing(8)

        self.ocr_capture_now_btn = QPushButton(tr("ocr.capture_now_btn", "📷 Виділити текст на екрані"))
        self.ocr_capture_now_btn.setObjectName("primaryBtn")
        self.ocr_capture_now_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ocr_capture_now_btn.clicked.connect(self._start_ocr_capture)
        ocr_act_row.addWidget(self.ocr_capture_now_btn)

        self.ocr_appearance_btn = QPushButton(tr("ocr.appearance_btn", "🎨 Оформлення вікна"))
        self.ocr_appearance_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ocr_appearance_btn.clicked.connect(self._open_ocr_appearance_dialog)
        ocr_act_row.addWidget(self.ocr_appearance_btn)

        ocr_act_row.addStretch(1)

        self.ocr_action_btn = QPushButton(tr("ocr.install_btn", "📥 Встановити OCR (~37 МБ)"))
        self.ocr_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _fit_compact_action_btn(self.ocr_action_btn)
        self.ocr_action_btn.clicked.connect(self._on_ocr_install_or_delete_clicked)
        ocr_act_row.addWidget(self.ocr_action_btn)

        self.ocr_cancel_dl_btn = QPushButton(tr("tts.dl.cancel_btn", "✕ Скасувати"))
        self.ocr_cancel_dl_btn.setProperty("class", "dangerBtn")
        self.ocr_cancel_dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _fit_compact_action_btn(self.ocr_cancel_dl_btn)
        self.ocr_cancel_dl_btn.setVisible(False)
        self.ocr_cancel_dl_btn.clicked.connect(self._on_ocr_cancel_download_clicked)
        ocr_act_row.addWidget(self.ocr_cancel_dl_btn)
        ocr_lay.addLayout(ocr_act_row)

        self.ocr_prog_bar = QProgressBar()
        self.ocr_prog_bar.setRange(0, 100)
        self.ocr_prog_bar.setValue(0)
        self.ocr_prog_bar.setFixedHeight(8)
        self.ocr_prog_bar.setTextVisible(False)
        self.ocr_prog_bar.setVisible(False)
        ocr_lay.addWidget(self.ocr_prog_bar)

        self.ocr_prog_label = QLabel("")
        self.ocr_prog_label.setProperty("class", "muted")
        self.ocr_prog_label.setVisible(False)
        ocr_lay.addWidget(self.ocr_prog_label)

        lay.addWidget(ocr_card)

        # 3. Голос для читання
        voice_card = QFrame()
        voice_card.setProperty("class", "card")
        vc_lay = QVBoxLayout(voice_card)
        vc_lay.setContentsMargins(14, 12, 14, 12)
        vc_lay.setSpacing(8)

        vc_title = QLabel(tr("reader.voice_title", "🎙️ Голос для читання"))
        vc_title.setProperty("class", "cardHeader")
        vc_lay.addWidget(vc_title)

        vc_grid = QGridLayout()
        vc_grid.setColumnStretch(1, 1)
        vc_grid.setSpacing(8)

        vc_grid.addWidget(QLabel(tr("reader.tts_engine_lbl", "TTS для читання:")), 0, 0)
        self.selection_reader_engine_combo = QComboBox()
        vc_grid.addWidget(self.selection_reader_engine_combo, 0, 1)

        self.selection_reader_voice_lbl = QLabel(tr("reader.tts_voice_lbl", "Голос для читання:"))
        self.selection_reader_voice_combo = QComboBox()
        vc_grid.addWidget(self.selection_reader_voice_lbl, 1, 0)
        vc_grid.addWidget(self.selection_reader_voice_combo, 1, 1)
        vc_lay.addLayout(vc_grid)
        lay.addWidget(voice_card)

        # 3. Останні прочитані фрагменти
        feed_card = QFrame()
        feed_card.setProperty("class", "card")
        feed_lay = QVBoxLayout(feed_card)
        feed_lay.setContentsMargins(14, 12, 14, 12)
        feed_lay.setSpacing(8)

        feed_hdr = QHBoxLayout()
        feed_title = QLabel(tr("reader.feed_title", "📜 Останні прочитані фрагменти"))
        feed_title.setProperty("class", "cardHeader")
        feed_hdr.addWidget(feed_title)
        feed_hdr.addStretch(1)

        clear_read_btn = QPushButton(tr("reader.clear_feed", "Очистити"))
        clear_read_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_read_btn.clicked.connect(lambda: self.selection_reader_feed.clear())
        feed_hdr.addWidget(clear_read_btn)
        feed_lay.addLayout(feed_hdr)

        self.selection_reader_feed = QListWidget()
        self.selection_reader_feed.setMinimumHeight(130)
        self.selection_reader_feed.setMaximumHeight(200)
        self.selection_reader_feed.setStyleSheet(
            "QListWidget { background-color: #1B1F2D; border: 1px solid #38415E; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 4px 6px; border-radius: 5px; color: #E2E8F0; }"
        )
        self.selection_reader_feed.itemDoubleClicked.connect(
            lambda item: self._speak_selection_reader_text(
                str(item.data(Qt.ItemDataRole.UserRole) or ""),
                str(item.data(Qt.ItemDataRole.UserRole + 1) or "selection"),
            )
        )
        feed_lay.addWidget(self.selection_reader_feed)
        lay.addWidget(feed_card)
        lay.addStretch(1)

        self._apply_selection_reader_status_ui()
        self._refresh_selection_reader_voice_selectors()
        self.selection_reader_enable_chk.toggled.connect(lambda _c: self._save_selection_reader_settings())
        self.selection_reader_clip_fallback_chk.toggled.connect(lambda _c: self._save_selection_reader_settings())
        self.selection_reader_pause_on_own_chk.toggled.connect(lambda _c: self._save_selection_reader_settings())
        self.selection_reader_strip_urls_chk.toggled.connect(lambda _c: self._save_selection_reader_settings())
        self.selection_reader_engine_combo.currentIndexChanged.connect(self._on_selection_reader_engine_changed)
        self.selection_reader_voice_combo.currentIndexChanged.connect(lambda _i: self._save_selection_reader_settings())

        self._refresh_ocr_ui_state()
        self.ocr_enable_chk.toggled.connect(lambda _c: self._save_ocr_settings())
        self.ocr_auto_speak_chk.toggled.connect(lambda _c: self._save_ocr_settings())
        self.ocr_auto_speak_show_win_chk.toggled.connect(lambda _c: self._save_ocr_settings())

        scroll.setWidget(content)
        return scroll

    def _apply_selection_reader_status_ui(self) -> None:
        if not hasattr(self, "selection_reader_status_lbl"):
            return
        enabled = (
            self.selection_reader_enable_chk.isChecked()
            if hasattr(self, "selection_reader_enable_chk")
            else bool(config.get("selection_reader_enabled", False))
        )
        if enabled:
            self.selection_reader_status_lbl.setText(tr("reader.status.on", "🟢 Увімкнено"))
            self.selection_reader_status_lbl.setStyleSheet("font-size: 12px; color: #4ADE80;")
        else:
            self.selection_reader_status_lbl.setText(tr("reader.status.off", "⚪ Вимкнено"))
            self.selection_reader_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")

    def _refresh_selection_reader_voice_selectors(self) -> None:
        if not hasattr(self, "selection_reader_engine_combo"):
            return
        available = tts_manager.get_available_active_engines()
        cur_eng = str(config.get("selection_reader_tts_engine", "") or "").strip()
        cur_voice = str(config.get("selection_reader_tts_voice", "") or "").strip()
        if not cur_eng:
            cur_eng = str(config.get("active_engine", "") or "").strip()
            cur_voice = str(config.get("active_voice", "") or "").strip()

        self.selection_reader_engine_combo.blockSignals(True)
        self.selection_reader_engine_combo.clear()
        if not available:
            if cur_eng or cur_voice:
                config.update({"selection_reader_tts_engine": "", "selection_reader_tts_voice": ""})
            self.selection_reader_engine_combo.addItem(tr("twitch.read.no_tts", "Немає доступних TTS"), "")
            self.selection_reader_engine_combo.blockSignals(False)
            self._populate_voice_combo_for_engine(self.selection_reader_voice_combo, "", "")
            self.selection_reader_voice_lbl.setVisible(False)
            self.selection_reader_voice_combo.setVisible(False)
            return

        eng_idx = 0
        for i, entry in enumerate(available):
            self.selection_reader_engine_combo.addItem(entry["title"], entry["id"])
            if entry["id"] == cur_eng:
                eng_idx = i
        self.selection_reader_engine_combo.setCurrentIndex(eng_idx)
        sel_eng = str(self.selection_reader_engine_combo.currentData() or "")
        self.selection_reader_engine_combo.blockSignals(False)

        sel_voice = self._populate_voice_combo_for_engine(
            self.selection_reader_voice_combo, sel_eng, cur_voice, ignore_gender_filter=True
        )
        self.selection_reader_voice_lbl.setVisible(True)
        self.selection_reader_voice_combo.setVisible(True)
        if sel_eng != str(config.get("selection_reader_tts_engine", "") or "").strip() or sel_voice != str(
            config.get("selection_reader_tts_voice", "") or ""
        ).strip():
            config.update({
                "selection_reader_tts_engine": sel_eng,
                "selection_reader_tts_voice": sel_voice,
            })

    def _on_selection_reader_engine_changed(self) -> None:
        sel_eng = str(self.selection_reader_engine_combo.currentData() or "")
        self._populate_voice_combo_for_engine(
            self.selection_reader_voice_combo,
            sel_eng,
            str(config.get("selection_reader_tts_voice", "") or ""),
            ignore_gender_filter=True,
        )
        has_eng = bool(sel_eng)
        self.selection_reader_voice_lbl.setVisible(has_eng)
        self.selection_reader_voice_combo.setVisible(has_eng)
        self._save_selection_reader_settings()

    def _save_selection_reader_settings(self, *_args: Any) -> None:
        if not hasattr(self, "selection_reader_enable_chk"):
            return
        enabled = self.selection_reader_enable_chk.isChecked()
        sel_eng = str(self.selection_reader_engine_combo.currentData() or "")
        sel_voice = str(self.selection_reader_voice_combo.currentData() or "") if sel_eng else ""
        updates: Dict[str, Any] = {
            "selection_reader_enabled": enabled,
            "selection_reader_clipboard_fallback": self.selection_reader_clip_fallback_chk.isChecked(),
            "selection_reader_pause_on_own_speech": self.selection_reader_pause_on_own_chk.isChecked(),
            "selection_reader_tts_engine": sel_eng,
            "selection_reader_tts_voice": sel_voice,
            "selection_reader_strip_urls": self.selection_reader_strip_urls_chk.isChecked(),
        }
        prev_enabled = bool(config.get("selection_reader_enabled", False))
        config.update(updates)
        self._apply_selection_reader_status_ui()
        self._refresh_selection_hotkey_availability()
        if hasattr(self, "keyboard_hook"):
            self.keyboard_hook.update_from_config(config.data)
        reading_active = enabled or bool(config.get("ocr_enabled", False))
        if reading_active and (not prev_enabled or sel_eng or bool(config.get("ocr_enabled", False))):
            tts_manager.schedule_smart_warmup(0.6, "selection_reader_changed")

    def _append_selection_reader_feed(self, source: str, text: str) -> None:
        if not hasattr(self, "selection_reader_feed"):
            return
        ts = time.strftime("%H:%M:%S")
        if source == "clipboard":
            badge = "📋"
            src_lbl = tr("reader.source.clipboard", "Буфер")
        elif source == "ocr":
            badge = "📷"
            src_lbl = tr("reader.source.ocr", "Екран (OCR)")
        else:
            badge = "📌"
            src_lbl = tr("reader.source.selection", "Виділення")
        preview = text if len(text) <= 130 else (text[:127].rstrip() + "...")
        item = QListWidgetItem(f"[{ts}] {badge} {src_lbl}: {preview}")
        item.setData(Qt.ItemDataRole.UserRole, text)
        item.setData(Qt.ItemDataRole.UserRole + 1, source)
        self.selection_reader_feed.insertItem(0, item)
        while self.selection_reader_feed.count() > 40:
            self.selection_reader_feed.takeItem(self.selection_reader_feed.count() - 1)

    def _speak_selection_reader_text(self, cleaned_text: str, source: str = "selection") -> None:
        text = str(cleaned_text or "").strip()
        if not text:
            return
        eng_ovr = str(config.get("selection_reader_tts_engine", "") or "").strip()
        voice_ovr = str(config.get("selection_reader_tts_voice", "") or "").strip() if eng_ovr else ""

        self._append_selection_reader_feed(source, text)
        if hasattr(self, "live_status_label"):
            self.live_status_label.setText(
                tr("reader.status.reading_clip", "📋 Озвучення тексту з буфера обміну...")
                if source == "clipboard"
                else tr("reader.status.reading_sel", "📖 Озвучення виділеного тексту...")
            )
        tts_manager.speak(
            text,
            save_history=False,
            skip_spellcheck=True,
            mirror_twitch=False,
            broadcast_obs=False,
            update_last_spoken=False,
            is_selection_reader=True,
            engine_override=eng_ovr,
            voice_override=voice_ovr,
        )

    def _on_read_selection_hotkey(self) -> None:
        if not bool(config.get("selection_reader_enabled", False)):
            return
        with self._selection_capture_lock:
            if self._selection_capture_busy:
                return
            self._selection_capture_busy = True

        allow_fallback = bool(config.get("selection_reader_clipboard_fallback", True))

        def _capture_worker() -> None:
            raw_text, source = "", ""
            try:
                from core.selection_reader import capture_selected_or_clipboard_text

                raw_text, source = capture_selected_or_clipboard_text(allow_clipboard_fallback=allow_fallback)
            except Exception as exc:
                print(f"[SelectionReader] Capture error: {exc}", file=sys.stderr)
            finally:
                with self._selection_capture_lock:
                    self._selection_capture_busy = False
                try:
                    self.selection_reader_captured.emit(raw_text, source)
                except RuntimeError:
                    pass

        threading.Thread(target=_capture_worker, daemon=True).start()

    def _on_selection_reader_captured(self, raw_text: str, source: str) -> None:
        if not raw_text or not raw_text.strip():
            if hasattr(self, "live_status_label"):
                self.live_status_label.setText(
                    tr("reader.status.empty", "ℹ️ Не знайдено виділеного тексту або тексту в буфері обміну.")
                )
            return
        from core.selection_reader import clean_selection_text

        cleaned = clean_selection_text(
            raw_text,
            strip_urls=bool(config.get("selection_reader_strip_urls", True)),
            max_chars=0,
        )
        if not cleaned:
            if hasattr(self, "live_status_label"):
                self.live_status_label.setText(
                    tr("reader.status.filtered_empty", "ℹ️ Після фільтрації текст виявився порожнім (лише посилання).")
                )
            return
        self._speak_selection_reader_text(cleaned, source or "selection")

    def _open_ocr_appearance_dialog(self) -> None:
        open_non_modal_dialog(
            self,
            "ocr_appearance",
            lambda: OcrAppearanceDialog(getattr(self, "ocr_window", None), self),
        )

    def _refresh_ocr_ui_state(self) -> None:
        if not hasattr(self, "ocr_status_lbl"):
            return
        from core.ocr_engine import is_ocr_installed

        installed = is_ocr_installed()
        busy = bool(getattr(self, "_ocr_download_busy", False))

        if not installed:
            was_enabled = bool(config.get("ocr_enabled", False)) or (
                hasattr(self, "ocr_enable_chk") and self.ocr_enable_chk.isChecked()
            )
            if hasattr(self, "ocr_enable_chk"):
                self.ocr_enable_chk.blockSignals(True)
                self.ocr_enable_chk.setChecked(False)
                self.ocr_enable_chk.blockSignals(False)
                self.ocr_enable_chk.setEnabled(False)
                self.ocr_enable_chk.setCursor(Qt.CursorShape.ArrowCursor)
                self.ocr_enable_chk.setToolTip(
                    tr("ocr.enable_not_installed_tip", "Спочатку встановіть OCR")
                )
            if was_enabled:
                config.set("ocr_enabled", False)
                if hasattr(self, "_refresh_ocr_hotkey_availability"):
                    self._refresh_ocr_hotkey_availability()
                if hasattr(self, "keyboard_hook"):
                    self.keyboard_hook.update_from_config(config.data)
            if hasattr(self, "ocr_auto_speak_chk"):
                self.ocr_auto_speak_chk.setVisible(False)
            if hasattr(self, "ocr_auto_speak_show_win_wrap"):
                self.ocr_auto_speak_show_win_wrap.setVisible(False)
            if hasattr(self, "ocr_appearance_btn"):
                self.ocr_appearance_btn.setVisible(False)
                self.ocr_appearance_btn.setEnabled(False)
        else:
            if hasattr(self, "ocr_enable_chk"):
                self.ocr_enable_chk.setEnabled(not busy)
                self.ocr_enable_chk.setCursor(
                    Qt.CursorShape.ArrowCursor if busy else Qt.CursorShape.PointingHandCursor
                )
                self.ocr_enable_chk.setToolTip("")
            if hasattr(self, "ocr_auto_speak_chk"):
                self.ocr_auto_speak_chk.setVisible(True)
                self.ocr_auto_speak_chk.setEnabled(not busy)
                show_sub = self.ocr_auto_speak_chk.isChecked()
            else:
                show_sub = bool(config.get("ocr_auto_speak", False))
            if hasattr(self, "ocr_auto_speak_show_win_wrap"):
                self.ocr_auto_speak_show_win_wrap.setVisible(show_sub)
            if hasattr(self, "ocr_auto_speak_show_win_chk"):
                self.ocr_auto_speak_show_win_chk.setEnabled(not busy)
            if hasattr(self, "ocr_appearance_btn"):
                self.ocr_appearance_btn.setVisible(not busy)
                self.ocr_appearance_btn.setEnabled(not busy)

        hk_active = installed and not busy
        hk_tip = "" if installed else tr("ocr.enable_not_installed_tip", "Спочатку встановіть OCR")
        for w in getattr(self, "_ocr_tab_hk_widgets", []):
            w.setEnabled(hk_active)
            w.setToolTip(hk_tip)
        for btn in getattr(self, "_ocr_tab_hk_btns", []):
            btn.setCursor(Qt.CursorShape.PointingHandCursor if hk_active else Qt.CursorShape.ArrowCursor)

        enabled = bool(self.ocr_enable_chk.isChecked()) if hasattr(self, "ocr_enable_chk") else bool(config.get("ocr_enabled", False))

        if not installed:
            self.ocr_status_lbl.setText(tr("ocr.status.not_installed", "📦 Не встановлено"))
            self.ocr_status_lbl.setStyleSheet("font-size: 12px; color: #FBBF24;")
        elif enabled:
            self.ocr_status_lbl.setText(tr("reader.status.on", "🟢 Увімкнено"))
            self.ocr_status_lbl.setStyleSheet("font-size: 12px; color: #4ADE80;")
        else:
            self.ocr_status_lbl.setText(tr("reader.status.off", "⚪ Вимкнено"))
            self.ocr_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")

        self.ocr_capture_now_btn.setVisible(installed and not busy)
        self.ocr_capture_now_btn.setEnabled(installed and not busy)

        self.ocr_action_btn.setVisible(not busy)
        if installed:
            self.ocr_action_btn.setText(tr("ocr.delete_btn", "🗑️ Видалити OCR"))
            self.ocr_action_btn.setProperty("class", "dangerBtn")
            _fit_compact_action_btn(self.ocr_action_btn)
            self._sync_ocr_action_btn_size()
            QTimer.singleShot(0, self._sync_ocr_action_btn_size)
        else:
            self.ocr_action_btn.setMinimumWidth(0)
            self.ocr_action_btn.setMaximumWidth(16777215)
            self.ocr_action_btn.setText(tr("ocr.install_btn", "📥 Встановити OCR (~37 МБ)"))
            self.ocr_action_btn.setProperty("class", "primaryBtn")
            _fit_compact_action_btn(self.ocr_action_btn)

        self.ocr_cancel_dl_btn.setVisible(busy)
        self.ocr_prog_bar.setVisible(busy)
        self.ocr_prog_label.setVisible(busy)

    def _sync_ocr_action_btn_size(self) -> None:
        if not hasattr(self, "ocr_action_btn") or not hasattr(self, "ocr_rec_btn"):
            return
        from core.ocr_engine import is_ocr_installed

        if is_ocr_installed() and not getattr(self, "_ocr_download_busy", False):
            self.ocr_action_btn.setMinimumWidth(0)
            self.ocr_action_btn.setMaximumWidth(16777215)
            self.ocr_rec_btn.ensurePolished()
            self.ocr_action_btn.ensurePolished()
            target_w = max(
                self.ocr_rec_btn.sizeHint().width(),
                self.ocr_action_btn.sizeHint().width(),
            )
            if target_w > 0:
                self.ocr_action_btn.setFixedWidth(target_w)

    def _save_ocr_settings(self, *_args: Any) -> None:
        if not hasattr(self, "ocr_enable_chk"):
            return
        prev_enabled = bool(config.get("ocr_enabled", False))
        enabled = self.ocr_enable_chk.isChecked() if self.ocr_enable_chk.isEnabled() else False
        updates: dict[str, Any] = {"ocr_enabled": enabled}
        if hasattr(self, "ocr_auto_speak_chk"):
            updates["ocr_auto_speak"] = self.ocr_auto_speak_chk.isChecked()
        if hasattr(self, "ocr_auto_speak_show_win_chk"):
            updates["ocr_auto_speak_show_window"] = self.ocr_auto_speak_show_win_chk.isChecked()
        config.update(updates)
        self._refresh_ocr_ui_state()
        self._refresh_ocr_hotkey_availability()
        if hasattr(self, "keyboard_hook"):
            self.keyboard_hook.update_from_config(config.data)
        if enabled and not prev_enabled:
            tts_manager.schedule_smart_warmup(0.6, "ocr_enabled_changed")

    def _on_ocr_install_or_delete_clicked(self) -> None:
        from core.ocr_engine import delete_ocr_models, is_ocr_installed, ocr_engine

        if self._ocr_download_busy:
            return
        if is_ocr_installed():
            msg = tr("ocr.confirm.delete", "Видалити файли розпізнавання тексту (OCR) із комп'ютера?")
            if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), msg) != QMessageBox.StandardButton.Yes:
                return
            self._ocr_request_seq += 1
            ocr_engine.unload()
            delete_ocr_models("all")
            if hasattr(self, "ocr_window") and self.ocr_window.isVisible():
                self.ocr_window.hide_instantly_for_capture()
            reg = getattr(self, "_sv_non_modal_dialogs", None)
            if isinstance(reg, dict):
                app_dlg = reg.pop("ocr_appearance", None)
                if app_dlg is not None:
                    try:
                        app_dlg.close()
                    except Exception:
                        pass
            self._refresh_ocr_ui_state()
            return

        self._ocr_download_busy = True
        cancel_ev = threading.Event()
        self._ocr_download_cancel = cancel_ev
        self.ocr_prog_bar.setValue(0)
        self.ocr_prog_label.setText(tr("ocr.dl.preparing", "Підготовка до завантаження OCR..."))
        self._refresh_ocr_ui_state()

        def _dl_worker() -> None:
            from core.ocr_engine import install_ocr_models

            ok = False
            err_msg = ""
            try:
                install_ocr_models(
                    pack="all",
                    on_progress=lambda p, lbl: self.ocr_install_progress.emit(int(p), str(lbl)),
                    cancel_event=cancel_ev,
                )
                ok = True
            except Exception as exc:
                err_msg = "" if cancel_ev.is_set() else str(exc)
            finally:
                try:
                    self.ocr_install_finished.emit(ok, "all", err_msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_dl_worker, daemon=True).start()

    def _on_ocr_cancel_download_clicked(self) -> None:
        if self._ocr_download_cancel is not None:
            self._ocr_download_cancel.set()

    def _on_ocr_install_progress(self, pct: int, label: str) -> None:
        if not hasattr(self, "ocr_prog_bar"):
            return
        self.ocr_prog_bar.setValue(max(0, min(100, int(pct))))
        if label:
            self.ocr_prog_label.setText(f"{pct}% • {label}")

    def _on_ocr_install_finished(self, ok: bool, pack: str, err_msg: str) -> None:
        _ = pack
        self._ocr_download_busy = False
        self._ocr_download_cancel = None
        if ok and hasattr(self, "ocr_enable_chk"):
            self.ocr_enable_chk.setEnabled(True)
            if not self.ocr_enable_chk.isChecked():
                self.ocr_enable_chk.setChecked(True)
        self._refresh_ocr_ui_state()
        if not ok and err_msg:
            clean_err = str(err_msg).strip()
            print(f"[OCR Download Error] {clean_err}", file=sys.stderr, flush=True)
            if hasattr(self, "live_status_label"):
                self.live_status_label.setText(f"⚠️ {clean_err[:55]}")
                self.live_status_label.setToolTip(clean_err)
            notifier = getattr(self, "notify_error_or_defer", None)
            if callable(notifier):
                notifier(err_msg, tr("ocr.dl.error_title", "Помилка завантаження"))
            else:
                can_popup = getattr(self, "_is_foreground_for_popups", None)
                if callable(can_popup) and can_popup():
                    from ui.dialogs import ErrorPopupDialog

                    ErrorPopupDialog(err_msg, tr("ocr.dl.error_title", "Помилка завантаження"), self).show()

    def _ensure_ocr_coordinator(self):
        if self._ocr_coordinator is None:
            from ui.ocr_overlay import ScreenOcrCoordinator

            coord = ScreenOcrCoordinator(self)
            coord.region_captured.connect(self._on_ocr_region_captured)
            coord.cancelled.connect(self._on_ocr_capture_cancelled)
            self._ocr_coordinator = coord
        return self._ocr_coordinator

    def _on_ocr_screen_hotkey(self) -> None:
        from core.ocr_engine import is_ocr_installed

        if not bool(config.get("ocr_enabled", False)) or not is_ocr_installed():
            return
        self._start_ocr_capture()

    @staticmethod
    def _should_open_ocr_window() -> bool:
        if not bool(config.get("ocr_auto_speak", False)):
            return True
        return bool(config.get("ocr_auto_speak_show_window", False))

    def _start_ocr_capture(self) -> None:
        from core.ocr_engine import is_ocr_installed

        if self._ocr_capture_busy and self._ocr_coordinator is not None and self._ocr_coordinator.is_active:
            return
        self._ocr_capture_busy = False
        if not is_ocr_installed():
            if getattr(self, "_ocr_install_prompt_open", False):
                return
            self._ocr_install_prompt_open = True
            try:
                ans = QMessageBox.question(
                    self,
                    tr("ocr.card.title", "📷 Розпізнавання тексту з екрана (OCR)"),
                    tr(
                        "ocr.prompt.install",
                        "Файли розпізнавання тексту (OCR, ~37 МБ) ще не встановлено.\nВстановити їх зараз?",
                    ),
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self._on_ocr_install_or_delete_clicked()
            finally:
                self._ocr_install_prompt_open = False
            return

        self._ocr_request_seq += 1
        if hasattr(self, "ocr_window") and self.ocr_window.isVisible():
            self.ocr_window.hide_instantly_for_capture()

        coord = self._ensure_ocr_coordinator()
        self._ocr_capture_busy = True
        if not coord.start_capture():
            self._ocr_capture_busy = False

    def _on_ocr_capture_cancelled(self) -> None:
        self._ocr_capture_busy = False

    def _on_ocr_region_captured(self, qimg: Any, screen_geom: Any) -> None:
        self._ocr_capture_busy = False
        self._ocr_last_screen_geom = screen_geom
        req_id = self._ocr_request_seq
        if self._should_open_ocr_window():
            self.ocr_window.open_for_ocr_loading()
        elif hasattr(self, "live_status_label"):
            self.live_status_label.setText(tr("ocr.dialog.recognizing", "⏳ Розпізнавання..."))

        def _ocr_worker() -> None:
            from core.ocr_engine import ocr_engine

            text = ""
            elapsed_ms = 0
            err_msg = ""
            try:
                text, elapsed_ms = ocr_engine.recognize_qimage(qimg)
            except Exception as exc:
                err_msg = str(exc)
            finally:
                try:
                    self.ocr_recognition_finished.emit(req_id, text, int(elapsed_ms), err_msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_ocr_worker, daemon=True).start()

    def _on_ocr_recognition_finished(self, req_id: int, text: str, elapsed_ms: int, err_msg: str) -> None:
        if req_id != self._ocr_request_seq:
            return
        auto_speak = bool(config.get("ocr_auto_speak", False))
        open_window = self._should_open_ocr_window()
        if open_window:
            self.ocr_window.set_ocr_result(text, elapsed_ms, err_msg)
        if auto_speak:
            clean_err = str(err_msg or "").strip()
            clean_text = str(text or "").strip()
            if clean_err:
                if not open_window and hasattr(self, "live_status_label"):
                    self.live_status_label.setText(f"⚠️ {clean_err}")
            elif clean_text:
                self._on_ocr_dialog_speak_requested(clean_text)
            elif not open_window and hasattr(self, "live_status_label"):
                self.live_status_label.setText(tr("ocr.dialog.empty_status", "Текст не знайдено"))

    def _on_ocr_dialog_speak_requested(self, raw_text: str) -> None:
        from core.selection_reader import clean_selection_text

        cleaned = clean_selection_text(
            raw_text,
            strip_urls=bool(config.get("selection_reader_strip_urls", True)),
            max_chars=0,
        )
        if not cleaned:
            return
        self._last_ocr_spoken_text = cleaned
        self._speak_selection_reader_text(cleaned, "ocr")

    def _on_ocr_stop_requested(self) -> None:
        tts_manager.stop_selection_tts()
        tts_manager.stop_current()

    def _on_ocr_repeat_requested(self) -> None:
        if self._last_ocr_spoken_text:
            self._speak_selection_reader_text(self._last_ocr_spoken_text, "ocr")
            return
        tts_manager.repeat_last()
