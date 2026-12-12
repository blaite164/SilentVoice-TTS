"""ui/dialogs/language_and_errors.py — Частина модульної системи діалогів SilentVoice TTS."""

from __future__ import annotations

import copy
import random
import shutil
import socket
import sys
import threading
import time
import traceback
import weakref
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.ai_corrector import (
    AI_PROVIDERS,
    _call_ai_item,
    fetch_ai_provider_models,
    get_ai_item_title,
    get_default_ai_prompt,
    get_effective_ai_prompt,
    get_last_ai_edit_result,
)
from core.config import BASE_DIR, BUNDLE_DIR, PHRASES_AUDIO_DIR, config
from core.local_llm import (
    LLAMA_MODEL_DIR,
    download_recommended_gguf,
    download_recommended_lmstudio_model,
    find_local_gguf_model,
    get_preferred_gguf_browse_dir,
    is_lmstudio_installed,
    list_lmstudio_models,
    prune_ollama_when_local_model_active,
    start_llama_cpp_server,
    start_lmstudio_model,
)
from core.i18n import (
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
    translate_locale_file,
    translate_ui_prompt_texts,
)
from core.omnivoice_tts import CLONE_GUIDE_SAMPLE_TEXTS
from core.tts_manager import (
    FFMPEG_ENGINE_ID,
    get_clone_demo_samples,
    get_samples_for_engine,
    is_ffmpeg_installed,
    is_network_or_download_error,
    is_online_tts_error,
    remove_custom_clone_sample,
    translate_error_message,
    tts_manager,
)
from core.win_api import KeyboardHookManager
from .common import (
    DIALOG_STYLESHEET,
    get_check_svg_qss_url,
    center_dialog_on_screen,
    _resolve_widget_screen,
    clamp_combo_popup_to_screen,
    _DialogCenterEventFilter,
    install_global_dialog_centering,
    CollapsibleHeaderButton,
    WrappingCheckBox,
    WrappingRowLayout,
    _find_scroll_area_and_content,
    _polish_widget_tree,
    _activate_layout_tree,
    _measure_widget_height_for_width,
    _CollapsibleClipHost,
    _ensure_collapsible_clip_host,
    sync_collapsible_parent_layout,
    _sync_collapsible_scroll_layout,
    toggle_collapsible_widget,
    InfoPopupDialog,
    LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog,
    HelpButton,
    DialogComboBox,
    ElidedLabel,
    _SecretField,
    _SettingsComboBox,
    _ACTIVE_BG_BRIDGES,
    _AsyncTaskBridge,
    run_in_background,
    _create_secret_input_row,
    _render_qr_pixmap,
    make_label_selectable,
    _dlg_ns,
)


class ErrorPopupDialog(QDialog):
    """
    Універсальне вікно виведення помилок із перекладом на мову користувача.
    Якщо помилка пов'язана із завантаженням або інтернетом — додатково пояснює,
    що потрібно перевірити інтернет або налаштування мережевого підключення.
    """

    def __init__(
        self,
        error_text: str,
        title: str = tr("dlg_057", "Виникла помилка"),
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(500)
        self.setMaximumWidth(600)
        self.setStyleSheet(DIALOG_STYLESHEET)

        raw_text = str(error_text or "").strip()
        if not raw_text:
            tb_txt = traceback.format_exc()
            if tb_txt and "NoneType: None" not in tb_txt:
                raw_text = tb_txt.strip()
            else:
                raw_text = tr(
                    "dlg.err.empty_fallback",
                    "Виникла невідома помилка без текстового опису. Деталі записано у лог програми.",
                )
        translated = (translate_error_message(raw_text) or raw_text).strip() or raw_text
        self._full_text = translated
        is_online_err = is_online_tts_error(raw_text) or is_online_tts_error(translated)
        is_net_err = (not is_online_err) and (
            is_network_or_download_error(raw_text) or is_network_or_download_error(translated)
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        hdr = QLabel(f"⚠️ {title}")
        hdr.setObjectName("dialogTitle")
        hdr.setStyleSheet("color: #FCA5A5; font-size: 17px; font-weight: 700;")
        hdr.setWordWrap(True)
        make_label_selectable(hdr)
        lay.addWidget(hdr)

        # Поле з текстом помилки (переносить довгі рядки і не розтягує вікно)
        err_box = QTextEdit()
        err_box.setReadOnly(True)
        err_box.setPlainText(translated)
        err_box.setMinimumHeight(80)
        err_box.setMaximumHeight(135)
        err_box.setStyleSheet(
            "QTextEdit { background-color: #291E28; color: #FECACA; border: 1px solid #7F1D1D; "
            "border-radius: 9px; padding: 10px 12px; font-size: 13px; }"
        )
        lay.addWidget(err_box)

        # Показуємо відповідну підказку: окремо для онлайн-TTS та окремо для завантаження файлів моделей
        if is_online_err or is_net_err:
            hint_card = QFrame()
            hint_card.setStyleSheet(
                "QFrame { background-color: #232A3E; border: 1px solid #485685; border-radius: 10px; }"
            )
            h_lay = QVBoxLayout(hint_card)
            h_lay.setContentsMargins(14, 12, 14, 12)
            h_lay.setSpacing(8)

            if is_online_err:
                hint_text = tr(
                    "dlg.err.online_tts_hint",
                    "<b>🌐 Чому не спрацювало онлайн-озвучення?</b><br>"
                    "Зовнішній сервер голосу тимчасово недоступний, перевантажений або обмежив запити для вибраного голосу чи вашої мережі.<br><br>"
                    "<b>💡 Що робити:</b><br>"
                    "1. Спробуйте інший голос (наприклад, іншого диктора або мову) чи повторіть за хвилину.<br>"
                    "2. Увімкніть локальний голос (Piper або Silero) як <b>Запасний TTS</b>, щоб озвучення не зупинялося під час збоїв онлайн-сервісів.<br>"
                    "3. Якщо помилка не зникає, перевірте інтернет або проксі.",
                )
            else:
                hint_text = tr(
                    "dlg_058",
                    "<b>🌐 Чому виникла ця помилка при завантаженні?</b><br>"
                    "Програма автоматично спробувала завантажити файли напряму та через додаткові сервери й дзеркала, "
                    "але з'єднання все одно не вдалося.<br><br>"
                    "<b>💡 Що робити:</b><br>"
                    "1. Перевірте, чи є підключення до інтернету.<br>"
                    "2. Спробуйте іншу мережу або перевірте налаштування підключення на комп'ютері.",
                )
            hint_lbl = QLabel(hint_text)
            hint_lbl.setWordWrap(True)
            hint_lbl.setTextFormat(Qt.TextFormat.RichText)
            hint_lbl.setStyleSheet("border: none; background: transparent; color: #E2E8F0; font-size: 13px;")
            make_label_selectable(hint_lbl)
            h_lay.addWidget(hint_lbl)
            lay.addWidget(hint_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        copy_btn = QPushButton(tr("dlg_059", "📋 Скопіювати помилку"))
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(self._copy_error)
        btn_row.addWidget(copy_btn)

        btn_row.addStretch(1)

        ok_btn = QPushButton(tr("dlg_001", "Зрозуміло"))
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)

        lay.addLayout(btn_row)

    def _copy_error(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb:
            cb.setText(self._full_text)



class LanguageConfirmDialog(QDialog):
    """
    Діалог підтвердження мови для нового користувача перед першим встановленням голосів.
    Питає: «Ваша мова — Українська (UA)?» з кнопками «Так» та «Ні» і списком вибору мови.
    Якщо користувач натискає «Ні» — у цьому ж вікні червоним текстом з'являється підказка
    обрати свою мову зі списку та натиснути «Так».
    Після натискання «Так» зберігає app_language та language_confirmed = True,
    щоб більше ніколи не перепитувати.
    """

    LANGUAGES = [
        ("English (EN)", "en"),
        ("Deutsch (DE)", "de"),
        ("Español (ES)", "es"),
        ("Français (FR)", "fr"),
        ("Polski (PL)", "pl"),
        ("Русский (RU)", "ru"),
        ("Українська (UA)", "uk"),
    ]

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg_060", "Вибір мови — SilentVoice"))
        self.setMinimumWidth(460)
        self.setMaximumWidth(520)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        self.question_lbl = QLabel()
        self.question_lbl.setObjectName("dialogTitle")
        self.question_lbl.setWordWrap(True)
        self.question_lbl.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.question_lbl)

        desc_lbl = QLabel(
            tr(
                "dlg_061",
                "Голосові моделі та голоси при встановленні завантажуватимуться лише для обраної вами мови, "
                "щоб не займати зайве місце на комп'ютері.",
            )
        )
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
        make_label_selectable(desc_lbl)
        lay.addWidget(desc_lbl)

        self.red_warn_lbl = QLabel(tr("dlg_062", "Тоді оберіть свою мову зі списку нижче та натисніть «Так»!"))
        self.red_warn_lbl.setWordWrap(True)
        self.red_warn_lbl.setStyleSheet(
            "background-color: #3B1822; color: #FF6B6B; border: 1px solid #EF4444; "
            "border-radius: 8px; padding: 10px 12px; font-size: 14px; font-weight: 700;"
        )
        self.red_warn_lbl.setVisible(False)
        make_label_selectable(self.red_warn_lbl)
        lay.addWidget(self.red_warn_lbl)

        combo_row = QHBoxLayout()
        combo_row.setSpacing(10)
        combo_lbl = QLabel(tr("dlg_063", "<b>Оберіть мову:</b>"))
        combo_lbl.setStyleSheet("color: #F8FAFC; font-size: 14px;")
        combo_row.addWidget(combo_lbl)

        self.lang_combo = DialogComboBox()
        self.lang_combo.setStyleSheet(
            "QComboBox QAbstractItemView { background-color: #272D3F; color: #FFFFFF; "
            "selection-background-color: #635BFF; border: 1px solid #4A5578; }"
        )
        for title, code in self.LANGUAGES:
            self.lang_combo.addItem(title, code)

        cur_lang = str(config.get("app_language", "uk")).strip().lower()
        idx = self.lang_combo.findData(cur_lang)
        self.lang_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(self._update_question_text)
        combo_row.addWidget(self.lang_combo, 1)
        lay.addLayout(combo_row)

        self._update_question_text()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        self.no_btn = QPushButton(tr("dlg_064", "Ні"))
        self.no_btn.setMinimumWidth(110)
        self.no_btn.setMinimumHeight(36)
        self.no_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.no_btn.clicked.connect(self._on_no_clicked)
        btn_row.addWidget(self.no_btn)

        self.yes_btn = QPushButton(tr("dlg_065", "✅ Так"))
        self.yes_btn.setObjectName("primaryBtn")
        self.yes_btn.setMinimumWidth(130)
        self.yes_btn.setMinimumHeight(36)
        self.yes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.yes_btn.clicked.connect(self._on_yes_clicked)
        btn_row.addWidget(self.yes_btn)

        lay.addLayout(btn_row)

    def _update_question_text(self) -> None:
        lang_title = self.lang_combo.currentText()
        self.question_lbl.setText(tr("dlg_f_007", "🌐 Ваша мова — <span style='color:#A5B4FC;'>{lang_title}</span>?", lang_title=lang_title))

    def _on_no_clicked(self) -> None:
        self.red_warn_lbl.setVisible(True)
        self.lang_combo.set_error_highlight(True)
        self.lang_combo.setFocus()
        self.lang_combo.showPopup()

    def _on_yes_clicked(self) -> None:
        chosen_lang = str(self.lang_combo.currentData() or "uk")
        config.update({
            "app_language": chosen_lang,
            "language_confirmed": True,
        })
        self.accept()

    def selected_language(self) -> str:
        return str(self.lang_combo.currentData() or "uk")



class _SpinnerWidget(QWidget):
    """Плавна анімація завантаження (обертове градієнтне кільце) на час AI-перекладу."""

    def __init__(self, size: int = 44, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self.show()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._angle = (self._angle + 7) % 360
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pad = 5.0
        rect = QRectF(pad, pad, self.width() - 2 * pad, self.height() - 2 * pad)

        # Фонове кільце
        bg_pen = QPen(QColor("#2D334D"), 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(bg_pen)
        painter.drawEllipse(rect)

        # Градієнтна дуга, що обертається
        grad = QConicalGradient(rect.center(), -self._angle)
        grad.setColorAt(0.0, QColor("#38BDF8"))
        grad.setColorAt(0.45, QColor("#7C5CFF"))
        grad.setColorAt(1.0, QColor(124, 92, 255, 0))
        arc_pen = QPen(grad, 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(arc_pen)
        painter.drawArc(rect, -self._angle * 16, 250 * 16)



class _LocaleTranslateThread(QThread):
    """Фоновий потік для перекладу інтерфейсу частинами через Gemini API."""

    progress = Signal(int, int, str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, lang_code: str, native_name: str, english_name: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lang_code = lang_code
        self._native_name = native_name
        self._english_name = english_name
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            dest = translate_locale_file(
                target_lang=self._lang_code,
                target_native_name=self._native_name,
                target_english_name=self._english_name,
                progress_cb=lambda done, total, label: self.progress.emit(done, total, label),
                cancel_check=lambda: self._cancelled,
            )
            self.finished_ok.emit(str(dest))
        except Exception as exc:
            self.failed.emit(str(exc))



class FirstRunLanguageDialog(QDialog):
    """
    Діалог першого запуску, коли системна мова не входить до вбудованих перекладів.
    Питає (мовою користувача через швидкий переклад), чи це його мова,
    пропонує перекласти весь інтерфейс або обрати одну з вбудованих мов (за замовчуванням English).
    """

    TTS_SUPPORTED_LANGS = ("uk", "en", "pl", "de", "fr", "es", "ru")

    def __init__(self, sys_code: str, native_name: str, english_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._sys_code = str(sys_code or "en").strip().lower()
        self._native_name = native_name or english_name or self._sys_code.upper()
        self._english_name = english_name or self._native_name
        self._worker: Optional[_LocaleTranslateThread] = None

        base_texts = {
            "window_title": "Language Setup — SilentVoice",
            "question": f"Is your language {self._native_name} ({self._sys_code.upper()})?",
            "subtitle": (
                f"SilentVoice doesn't have a built-in {self._native_name} translation yet. "
                "We can automatically translate the entire interface into your language, "
                "or you can choose one of the built-in languages below:"
            ),
            "builtin_lbl": "Built-in languages:",
            "translate_btn": f"Translate interface ({self._native_name})",
            "use_selected_btn": "Use selected language",
            "translating_status": f"Translating interface into {self._native_name}...",
            "err_prefix": "Translation error",
        }
        self._t = _dlg_ns().translate_ui_prompt_texts(
            base_texts,
            target_lang=self._sys_code,
            target_english_name=self._english_name,
        )

        self.setWindowTitle(self._t["window_title"])
        self.setMinimumWidth(500)
        self.setMaximumWidth(720)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(14)

        self.question_lbl = QLabel(f"🌐 {self._t['question']}")
        self.question_lbl.setObjectName("dialogTitle")
        self.question_lbl.setWordWrap(True)
        lay.addWidget(self.question_lbl)

        self.sub_lbl = QLabel(self._t["subtitle"])
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px; line-height: 1.4;")
        lay.addWidget(self.sub_lbl)

        combo_row = QHBoxLayout()
        combo_row.setSpacing(10)
        combo_lbl = QLabel(f"<b>{self._t['builtin_lbl']}</b>")
        combo_lbl.setStyleSheet("color: #F8FAFC; font-size: 13px;")
        combo_row.addWidget(combo_lbl)

        self.lang_combo = DialogComboBox()
        self.lang_combo.setStyleSheet(
            "QComboBox QAbstractItemView { background-color: #272D3F; color: #FFFFFF; "
            "selection-background-color: #635BFF; border: 1px solid #4A5578; }"
        )
        for item in list_available_ui_languages():
            self.lang_combo.addItem(item["label"], item["code"])
        en_idx = self.lang_combo.findData("en")
        self.lang_combo.setCurrentIndex(en_idx if en_idx >= 0 else 0)
        combo_row.addWidget(self.lang_combo, 1)
        lay.addLayout(combo_row)

        # Панель красивої анімації під час перекладу
        self.loading_box = QFrame()
        self.loading_box.setStyleSheet(
            "QFrame { background-color: #1B1F32; border: 1px solid #353D5E; border-radius: 10px; }"
        )
        load_lay = QVBoxLayout(self.loading_box)
        load_lay.setContentsMargins(16, 14, 16, 14)
        load_lay.setSpacing(10)

        spin_row = QHBoxLayout()
        spin_row.setSpacing(12)
        self.spinner = _SpinnerWidget(40, self.loading_box)
        spin_row.addWidget(self.spinner)

        self.status_lbl = QLabel(self._t["translating_status"])
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #E2E8F0; font-size: 13px; font-weight: 600; border: none;")
        spin_row.addWidget(self.status_lbl, 1)
        load_lay.addLayout(spin_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background: #121524; border: 1px solid #2E344D; border-radius: 8px; "
            "color: #E2E8F0; font-size: 11px; text-align: center; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #7C5CFF, stop:1 #38BDF8); border-radius: 7px; }"
        )
        load_lay.addWidget(self.progress_bar)
        self.loading_box.setVisible(False)
        lay.addWidget(self.loading_box)

        self.error_lbl = QLabel("")
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setStyleSheet(
            "background-color: #3B1822; color: #FF8A8A; border: 1px solid #EF4444; "
            "border-radius: 8px; padding: 8px 12px; font-size: 12px;"
        )
        self.error_lbl.setVisible(False)
        lay.addWidget(self.error_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        self.translate_btn = QPushButton(f"✨ {self._t['translate_btn']}")
        self.translate_btn.setMinimumHeight(38)
        self.translate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_btn.clicked.connect(self._on_translate_clicked)
        btn_row.addWidget(self.translate_btn)

        self.use_btn = QPushButton(self._t["use_selected_btn"])
        self.use_btn.setObjectName("primaryBtn")
        self.use_btn.setDefault(True)
        self.use_btn.setMinimumHeight(38)
        self.use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.use_btn.clicked.connect(self._on_use_selected)
        btn_row.addWidget(self.use_btn)

        lay.addLayout(btn_row)

    def _on_use_selected(self) -> None:
        from core.config import sync_default_quick_phrases_for_lang
        chosen = str(self.lang_combo.currentData() or "en").strip().lower() or "en"
        _dlg_ns().set_ui_language(chosen)
        config.update({
            "ui_language": chosen,
            "app_language": chosen,
            "language_confirmed": True,
            "first_run_lang_checked": True,
        })
        sync_default_quick_phrases_for_lang(chosen)
        self.accept()

    def _on_translate_clicked(self) -> None:
        self.error_lbl.setVisible(False)
        self.lang_combo.setEnabled(False)
        self.use_btn.setEnabled(False)
        self.translate_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self.status_lbl.setText(self._t["translating_status"])
        self.loading_box.setVisible(True)
        self.spinner.start()

        self._worker = _LocaleTranslateThread(self._sys_code, self._native_name, self._english_name, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished_ok)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_progress(self, done: int, total: int, label: str) -> None:
        pct = int((done / max(total, 1)) * 100)
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(f"{self._t['translating_status']} ({label})")

    def _on_finished_ok(self, _dest_path: str) -> None:
        from core.config import sync_default_quick_phrases_for_lang
        self.spinner.stop()
        self.progress_bar.setValue(100)
        _dlg_ns().set_ui_language(self._sys_code)
        config.update({
            "ui_language": self._sys_code,
            "app_language": self._sys_code,
            "language_confirmed": True,
            "first_run_lang_checked": True,
        })
        sync_default_quick_phrases_for_lang(self._sys_code)
        self.accept()

    def _on_failed(self, err: str) -> None:
        self.spinner.stop()
        self.loading_box.setVisible(False)
        self.lang_combo.setEnabled(True)
        self.use_btn.setEnabled(True)
        self.translate_btn.setEnabled(True)
        self.error_lbl.setText(f"{self._t['err_prefix']}: {err}")
        self.error_lbl.setVisible(True)

    def reject(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)
        self.spinner.stop()
        if not bool(config.get("first_run_lang_checked", False)):
            _dlg_ns().set_ui_language("en")
            config.update({
                "ui_language": "en",
                "app_language": "en",
                "language_confirmed": True,
                "first_run_lang_checked": True,
            })
        super().reject()
