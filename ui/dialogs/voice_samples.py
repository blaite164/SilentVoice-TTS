"""ui/dialogs/voice_samples.py — Частина модульної системи діалогів SilentVoice TTS."""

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
    ONLINE_PROVIDERS,
    get_clone_demo_samples,
    get_online_samples_for_provider,
    get_samples_for_engine,
    get_supported_online_providers_for_lang,
    is_ffmpeg_installed,
    is_network_or_download_error,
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
    confirm_external_url,
    confirm_and_open_external_url,
    make_label_selectable,
    open_non_modal_dialog,
    _dlg_ns,
)


class VoiceSamplesDialog(QDialog):
    """
    Вікно зі списком доступних голосів для прослуховування конкретного TTS-движка.
    Для OmniVoice / Qwen3-TTS / ZONOS3-Mini додатково підтримує фільтр за мовами, статтю, гайд та кнопку вибору голосу.
    """

    _CLONE_ENGINES = ("omnivoice", "qwen3_tts", "zonos3_mini")
    _ENGINES_WITH_BUILTIN_AND_CLONE = ("zonos3_mini",)

    def __init__(
        self,
        engine_id: str,
        engine_title: str,
        parent: Optional[QWidget] = None,
        on_select_sample: Optional[Callable[[str], None]] = None,
        allow_install: bool = True,
        selected_sample_path: str = "",
        on_delete_sample: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._engine_id = engine_id
        self._engine_title = engine_title
        self._is_clone_engine = engine_id in self._CLONE_ENGINES
        self._on_select_sample = on_select_sample
        self._on_delete_sample = on_delete_sample
        self._allow_install = bool(allow_install)
        self._selected_norm = self._norm_path(selected_sample_path)
        self._install_buttons: List[tuple[str, QPushButton]] = []
        self._lang_combo: Optional[DialogComboBox] = None
        self._gender_combo: Optional[DialogComboBox] = None
        self._guide_btn: Optional[QPushButton] = None
        self._mode_tabs: Optional[QTabBar] = None
        self._active_tab_mode: str = "clone" if self._is_clone_engine else "model"

        cur_lang = str(config.get("app_language", "uk") or "uk").strip().lower()
        if cur_lang == "ua":
            cur_lang = "uk"
        self._target_lang = cur_lang

        self._all_samples: List[Dict[str, str]] = (
            _dlg_ns().get_samples_for_engine(engine_id, lang=cur_lang, gender="both")
            if self._is_clone_engine
            else _dlg_ns().get_samples_for_engine(engine_id, gender="both")
        )
        self._clone_demo_samples: List[Dict[str, str]] = (
            _dlg_ns().get_clone_demo_samples(engine_id, lang=cur_lang, gender="both")
            if self._is_clone_engine
            else []
        )
        self._model_samples: List[Dict[str, str]] = (
            _dlg_ns().get_samples_for_engine(engine_id, lang=cur_lang, gender="both", own_only=True)
            if engine_id in self._ENGINES_WITH_BUILTIN_AND_CLONE
            else []
        )
        has_named_model_voices = any(
            not Path(str(s.get("path", "") or "")).stem.lower().endswith("_default")
            for s in self._model_samples
        )
        self._has_model_tab = bool(self._is_clone_engine and has_named_model_voices)
        self._has_dual_tabs = bool(self._is_clone_engine)
        if self._is_clone_engine:
            if self._allow_install:
                # Якщо TTS уже встановлено — за замовчуванням завжди відкриваємо «Голоси для клонування»
                self._active_tab_mode = "clone"
            elif self._has_model_tab:
                # Якщо не встановлено і є власні голоси моделі (напр. ZONOS3-Mini) — «Голоси моделі»
                self._active_tab_mode = "model"
            else:
                # Інакше (не встановлено) — «Приклад клонування»
                self._active_tab_mode = "clone_demo"
        else:
            self._active_tab_mode = "model"

        self.setMinimumSize(520, 380)
        self.resize(580, 440)
        self.setStyleSheet(DIALOG_STYLESHEET)

        # Заздалегідь прогріваємо аудіопотік моніторингу у фоні, щоб перше натискання «▶» стартувало миттєво
        try:
            from core.audio_router import audio_router

            audio_router.prewarm_monitor_device()
        except Exception:
            pass

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        self._hdr_label = ElidedLabel("")
        self._hdr_label.setObjectName("dialogTitle")
        self._hdr_label.setToolTip("")
        hdr_row.addWidget(self._hdr_label, 1)

        if self._is_clone_engine:
            self._guide_btn = QPushButton(tr("ov.guide_btn", "📖 Гайд"))
            self._guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._guide_btn.setToolTip(tr("clone.guide_btn_tip", "Коротко про клонування голосу, де взяти зразки та готові тексти"))
            self._guide_btn.setStyleSheet("QPushButton { padding: 5px 11px; font-size: 12.5px; }")
            self._guide_btn.clicked.connect(
                lambda checked=False: open_non_modal_dialog(
                    self,
                    ("clone_guide", self._engine_id),
                    lambda: VoiceCloneGuideDialog(
                        self, engine_id=self._engine_id, engine_title=self._engine_title
                    ),
                )
            )
            hdr_row.addWidget(self._guide_btn)
        lay.addLayout(hdr_row)

        if self._has_dual_tabs:
            self._mode_tabs = QTabBar()
            self._mode_tabs.setExpanding(False)
            self._mode_tabs.setDrawBase(False)
            self._mode_tabs.setStyleSheet(
                "QTabBar::tab { background-color: #252B3D; color: #CBD5E1; border: 1px solid #38415C; "
                "border-radius: 8px; padding: 6px 14px; margin-right: 6px; font-size: 12.5px; font-weight: 600; }"
                "QTabBar::tab:hover { background-color: #30374F; color: #FFFFFF; }"
                "QTabBar::tab:selected { background-color: #635BFF; color: #FFFFFF; border-color: #827BFF; }"
            )
            if self._has_model_tab:
                idx_model = self._mode_tabs.addTab(tr("dlg.samples.tab_model", "Голоси моделі"))
                self._mode_tabs.setTabData(idx_model, "model")
            idx_demo = self._mode_tabs.addTab(tr("dlg.samples.tab_clone_demo", "Приклад клонування"))
            self._mode_tabs.setTabData(idx_demo, "clone_demo")
            idx_clone = self._mode_tabs.addTab(tr("dlg.samples.tab_clone", "Голоси для клонування"))
            self._mode_tabs.setTabData(idx_clone, "clone")
            default_tab_idx = 0
            for ti in range(self._mode_tabs.count()):
                if str(self._mode_tabs.tabData(ti) or "") == self._active_tab_mode:
                    default_tab_idx = ti
                    break
            self._mode_tabs.setCurrentIndex(default_tab_idx)
            self._mode_tabs.currentChanged.connect(self._on_mode_tab_changed)
            lay.addWidget(self._mode_tabs)

        filters_row = QHBoxLayout()
        filters_row.setSpacing(8)

        self._gender_combo = DialogComboBox()
        self._gender_combo.setMinimumWidth(135)
        self._gender_combo.addItem(tr("ui_103", "Всі голоси"), "both")
        self._gender_combo.addItem(tr("ui_104", "Жіночі"), "female")
        self._gender_combo.addItem(tr("ui_105", "Чоловічі"), "male")
        cur_gender = str(config.get("voice_gender_filter", "both") or "both").strip().lower()
        gen_idx = self._gender_combo.findData(cur_gender)
        self._gender_combo.setCurrentIndex(gen_idx if gen_idx >= 0 else 0)
        self._gender_combo.currentIndexChanged.connect(self._populate_samples_list)
        filters_row.addWidget(self._gender_combo)

        filters_row.addStretch(1)
        lay.addLayout(filters_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }"
        )

        self._container = QWidget()
        self._container.setObjectName("samplesContainer")
        self._container.setMinimumWidth(0)
        self._container.setStyleSheet("QWidget#samplesContainer { background: transparent; }")
        self._c_lay = QVBoxLayout(self._container)
        self._c_lay.setContentsMargins(12, 12, 12, 12)
        self._c_lay.setSpacing(8)

        self._sync_header_for_active_tab()
        self._populate_samples_list()

        scroll.setWidget(self._container)
        lay.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        stop_btn = QPushButton(tr("dlg_004", "⏹ Зупинити"))
        stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stop_btn.clicked.connect(self._stop_preview_playback)
        btn_row.addWidget(stop_btn)
        btn_row.addStretch(1)

        close_btn = QPushButton(tr("dlg_005", "Закрити"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

    def _sync_header_for_active_tab(self) -> None:
        is_clone_tab = self._active_tab_mode == "clone"
        is_demo_tab = self._active_tab_mode == "clone_demo"
        if is_clone_tab:
            self.setWindowTitle(
                tr("dlg.clone_voices.title", "Доступні голоси для клонування — {engine_title}", engine_title=self._engine_title)
            )
            self._hdr_label.setText(
                tr("dlg.clone_voices.header", "🎧 Доступні голоси для клонування: {engine_title}", engine_title=self._engine_title)
            )
        elif is_demo_tab:
            self.setWindowTitle(
                tr("dlg.clone_demo.title", "Приклад клонування — {engine_title}", engine_title=self._engine_title)
            )
            self._hdr_label.setText(
                tr("dlg.clone_demo.header", "🎧 Приклад клонування: {engine_title}", engine_title=self._engine_title)
            )
        else:
            self.setWindowTitle(tr("dlg_f_003", "Прослухати голоси — {engine_title}", engine_title=self._engine_title))
            self._hdr_label.setText(tr("dlg_f_004", "🎧 Доступні голоси: {engine_title}", engine_title=self._engine_title))
        if self._guide_btn is not None:
            self._guide_btn.setVisible(True)

    def _on_mode_tab_changed(self, idx: int) -> None:
        if self._mode_tabs is None:
            return
        mode = str(self._mode_tabs.tabData(idx) or "clone")
        if mode != self._active_tab_mode:
            self._active_tab_mode = mode
            self._sync_header_for_active_tab()
            self._populate_samples_list()

    def _stop_preview_playback(self) -> None:
        """Миттєво зупиняє поточне чи заплановане в черзі прослуховування зразка."""
        try:
            from core.audio_router import audio_router

            audio_router.begin_exclusive_playback()
        except Exception:
            pass
        tts_manager.stop_current()

    def done(self, result: int) -> None:
        self._stop_preview_playback()
        super().done(result)

    def _populate_samples_list(self) -> None:
        while self._c_lay.count():
            item = self._c_lay.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._install_buttons.clear()

        is_clone_tab = self._active_tab_mode == "clone"
        is_demo_tab = self._active_tab_mode == "clone_demo"
        if is_demo_tab:
            base_samples = list(self._clone_demo_samples)
        elif is_clone_tab or not self._is_clone_engine:
            base_samples = list(self._all_samples)
        else:
            base_samples = list(self._model_samples)
        gender_filter = str(self._gender_combo.currentData() or "both") if self._gender_combo is not None else "both"
        if gender_filter in ("female", "male"):
            samples = [s for s in base_samples if (s.get("gender") or "") in (gender_filter, "")]
        else:
            samples = list(base_samples)

        if not samples:
            if is_demo_tab and not base_samples:
                empty_text = tr(
                    "clone_demo.samples.empty_for_lang",
                    "Прикладів клонування для вашої мови поки що немає.\nДодайте аудіофайли (.wav, .mp3, .ogg, .flac) у data/samples/clone_demos/{engine_id}/{lang}/.",
                    engine_id=self._engine_id,
                    lang=self._target_lang or "uk",
                )
            elif is_clone_tab and not base_samples:
                empty_text = tr(
                    "clone.samples.empty_for_lang",
                    "Для вашої мови голосів поки що немає.\nДодайте аудіофайли (.wav, .mp3, .ogg, .flac) у data/samples/{engine_id}/{lang}/ або додайте голос через «📂 Обрати голос».\nДе взяти голоси — дивіться за кнопкою «📖 Гайд».",
                    engine_id="clone_voices",
                    lang=self._target_lang or "uk",
                )
            elif gender_filter in ("female", "male") and base_samples:
                empty_text = tr(
                    "clone.samples.empty_for_gender",
                    "Для обраного фільтра статі голосів поки що немає.",
                )
            elif is_clone_tab:
                empty_text = tr(
                    "clone.samples.empty_hint_langs",
                    "Папка прикладів {engine_title} поки порожня.\nДодайте аудіофайли (.wav, .mp3, .ogg, .flac) у data/samples/{engine_id}/<мова>/ (uk, en, ru, pl, de, fr, es).",
                    engine_title=self._engine_title,
                    engine_id="clone_voices",
                )
            else:
                empty_text = tr("dlg_002", "Список голосів для прослуховування поки що порожній.")
            empty_lbl = QLabel(empty_text)
            empty_lbl.setWordWrap(True)
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setStyleSheet("color: #94A3B8; font-size: 13px; padding: 40px 12px;")
            make_label_selectable(empty_lbl)
            self._c_lay.addWidget(empty_lbl, 1)
            return

        for item in samples:
            if is_demo_tab:
                self._add_clone_demo_block(item)
            else:
                self._add_sample_row(item, allow_select=is_clone_tab)
        self._c_lay.addStretch(1)
        self._refresh_install_buttons()

    def _add_clone_demo_block(self, item: Dict[str, str]) -> None:
        block = QFrame()
        block.setStyleSheet(
            "QFrame { background-color: #2E364D; border: 1px solid #414B6B; border-radius: 10px; }"
        )
        b_lay = QVBoxLayout(block)
        b_lay.setContentsMargins(12, 10, 12, 10)
        b_lay.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        gender = str(item.get("gender") or "").strip().lower()
        if gender in ("female", "male"):
            g_lbl = QLabel(tr("voice.gender_f", "Ж") if gender == "female" else tr("voice.gender_m", "М"))
            g_lbl.setFixedWidth(16)
            g_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            g_col = "#F472B6" if gender == "female" else "#38BDF8"
            g_lbl.setStyleSheet(f"border: none; background: transparent; color: {g_col}; font-weight: 700; font-size: 12px;")
            title_row.addWidget(g_lbl)

        name_lbl = ElidedLabel(item["name"])
        lbl_font = name_lbl.font()
        lbl_font.setBold(True)
        name_lbl.setFont(lbl_font)
        name_lbl.setStyleSheet("border: none; background: transparent; color: #FFFFFF; font-size: 13.5px;")
        title_row.addWidget(name_lbl, 1)
        b_lay.addLayout(title_row)

        btns_row = QHBoxLayout()
        btns_row.setSpacing(8)

        ref_path = str(item.get("ref_path") or "").strip()
        ref_btn = QPushButton(tr("dlg.clone_demo.play_ref", "▶ Референс (оригінал)"))
        ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ref_btn.setStyleSheet("QPushButton { padding: 6px 12px; font-size: 12.5px; }")
        if ref_path and Path(ref_path).is_file():
            ref_btn.clicked.connect(
                lambda checked=False, p=ref_path: tts_manager.play_sample_preview(p, monitor_only=True)
            )
        else:
            ref_btn.setEnabled(False)
        btns_row.addWidget(ref_btn, 1)

        res_btn = QPushButton(tr("dlg.clone_demo.play_result", "▶ Результат клонування"))
        res_btn.setObjectName("accentBtn")
        res_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        res_btn.setStyleSheet("QPushButton { padding: 6px 12px; font-size: 12.5px; }")
        res_btn.clicked.connect(
            lambda checked=False, p=item["path"]: tts_manager.play_sample_preview(p, monitor_only=True)
        )
        btns_row.addWidget(res_btn, 1)

        b_lay.addLayout(btns_row)
        self._c_lay.addWidget(block)

    def _add_sample_row(self, item: Dict[str, str], allow_select: bool = True) -> None:
        row_card = QFrame()
        row_card.setStyleSheet(
            "QFrame { background-color: #2E364D; border: 1px solid #414B6B; border-radius: 8px; }"
        )
        r_lay = QHBoxLayout(row_card)
        r_lay.setContentsMargins(12, 7, 10, 7)
        r_lay.setSpacing(6)

        gender = str(item.get("gender") or "").strip().lower()
        if gender in ("female", "male"):
            g_lbl = QLabel(tr("voice.gender_f", "Ж") if gender == "female" else tr("voice.gender_m", "М"))
            g_lbl.setFixedWidth(16)
            g_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            g_col = "#F472B6" if gender == "female" else "#38BDF8"
            g_lbl.setStyleSheet(f"border: none; background: transparent; color: {g_col}; font-weight: 700; font-size: 12px;")
            r_lay.addWidget(g_lbl)

        name_lbl = ElidedLabel(item["name"])
        lbl_font = name_lbl.font()
        lbl_font.setBold(True)
        name_lbl.setFont(lbl_font)
        name_lbl.setStyleSheet("border: none; background: transparent; color: #FFFFFF;")
        r_lay.addWidget(name_lbl, 1)

        if allow_select and self._on_select_sample is not None:
            use_btn = QPushButton()
            use_btn.setFixedSize(34, 28)
            use_btn.setStyleSheet("QPushButton { padding: 0px; font-size: 13px; }")
            norm_item = self._norm_path(item["path"])
            if self._allow_install:
                use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                use_btn.clicked.connect(lambda checked=False, p=item["path"]: self._choose_sample(p))
            else:
                use_btn.setEnabled(False)
                use_btn.setToolTip(
                    tr(
                        "clone.samples.install_required_tip",
                        "Спочатку встановіть {name}, щоб обрати цей голос",
                        name=self._engine_title,
                    )
                )
            self._install_buttons.append((norm_item, use_btn))
            r_lay.addWidget(use_btn)

        play_btn = QPushButton("▶")
        play_btn.setObjectName("accentBtn")
        play_btn.setFixedSize(34, 28)
        play_btn.setStyleSheet("QPushButton { padding: 0px; font-size: 13px; }")
        play_btn.setToolTip(tr("dlg_003", "▶ Прослухати"))
        play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        play_btn.clicked.connect(
            lambda checked=False, p=item["path"]: tts_manager.play_sample_preview(p, monitor_only=True)
        )
        r_lay.addWidget(play_btn)

        if item.get("is_custom") == "1":
            del_btn = QPushButton()
            del_btn.setFixedSize(28, 28)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setIcon(QIcon(str(BUNDLE_DIR / "assets" / "delete.svg")))
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setStyleSheet("QPushButton { padding: 0px; text-align: center; }")
            del_btn.setToolTip(tr("ov.samples.delete_custom_tip", "Видалити доданий голос"))
            del_btn.clicked.connect(lambda checked=False, p=item["path"]: self._delete_custom_sample(p))
            r_lay.addWidget(del_btn)

        self._c_lay.addWidget(row_card)

    def _delete_custom_sample(self, path_str: str) -> None:
        del_norm = self._norm_path(path_str)
        if del_norm and del_norm == self._selected_norm:
            self._stop_preview_playback()
            self._selected_norm = ""
        remove_custom_clone_sample(self._engine_id, path_str)
        self._all_samples = (
            _dlg_ns().get_samples_for_engine(self._engine_id, lang=self._target_lang, gender="both")
            if self._is_clone_engine
            else _dlg_ns().get_samples_for_engine(self._engine_id, gender="both")
        )
        if self._on_delete_sample is not None:
            self._on_delete_sample(path_str)
        self._populate_samples_list()

    @staticmethod
    def _norm_path(path_str: str) -> str:
        clean = str(path_str or "").strip()
        if not clean:
            return ""
        try:
            return str(Path(clean).resolve()).lower()
        except Exception:
            return clean.lower()

    def _choose_sample(self, path_str: str) -> None:
        if not self._allow_install or self._on_select_sample is None:
            return
        self._selected_norm = self._norm_path(path_str)
        self._on_select_sample(path_str)
        self._refresh_install_buttons()

    def _refresh_install_buttons(self) -> None:
        for norm_item, btn in self._install_buttons:
            is_selected = self._allow_install and bool(norm_item) and norm_item == self._selected_norm
            if is_selected:
                btn.setText("✅")
                btn.setToolTip(tr("ov.samples.selected_btn", "✓ Встановлено"))
                btn.setObjectName("successBtn")
            else:
                btn.setText("📥")
                if self._allow_install:
                    btn.setToolTip(tr("ov.samples.install_btn", "Встановити"))
                btn.setObjectName("")
            btn.style().unpolish(btn)
            btn.style().polish(btn)



class VoiceCloneGuideDialog(QDialog):
    """Короткий практичний гайд із клонування голосу та готові тексти під усі мови."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        engine_id: str = "omnivoice",
        engine_title: str = "OmniVoice",
    ) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle(
            tr("clone.guide.win_title", "Гайд по клонуванню голосу — {engine_title}", engine_title=engine_title)
        )
        self.setMinimumSize(460, 420)
        self.resize(580, 620)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr = QLabel(
            tr("clone.guide.header", "🎭 Як отримати найкращий голос для {engine_title}", engine_title=engine_title)
        )
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        make_label_selectable(hdr)
        lay.addWidget(hdr)

        scroll = QScrollArea()
        scroll.setObjectName("cloneGuideScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea#cloneGuideScroll { background: transparent; border: none; }")
        scroll.viewport().setObjectName("cloneGuideViewport")
        scroll.viewport().setStyleSheet("QWidget#cloneGuideViewport { background: transparent; }")

        scroll_host = QWidget()
        scroll_host.setObjectName("cloneGuideScrollHost")
        scroll_host.setMinimumWidth(0)
        scroll_host.setStyleSheet("QWidget#cloneGuideScrollHost { background: transparent; }")
        s_lay = QVBoxLayout(scroll_host)
        s_lay.setContentsMargins(0, 0, 4, 0)
        s_lay.setSpacing(12)

        body = QLabel(
            tr(
                "clone.guide.body",
                "<b>Що це робить:</b> {engine_title} озвучує текст одразу тембром і манерою з вибраного аудіофайлу.<br><br>"
                "<b>Де взяти файл голосу:</b><br>"
                "• Вирізати чистий фрагмент голосу з будь-якого відео чи запису з інтернету.<br>"
                "• Або зареєструватися на <b>ElevenLabs</b>, <b>Fish Audio</b> чи іншому схожому сервісі (дають безкоштовні кредити), обрати там голос, <b>вставити текст нижче</b> й скачати готовий файл.<br><br>"
                "<b>Як отримати найкращу якість файлу:</b><br>"
                "• <b>Тривалість:</b> 6–15 секунд (ідеально ~8–10 с).<br>"
                "• <b>Чистота:</b> один диктор, без музики, звуків гри, шуму чи відлуння.<br>"
                "• <b>Подача:</b> рівна природна гучність без шепоту, крику й перевантаження, із короткими паузами та різною інтонацією.",
                engine_title=engine_title,
            )
        )
        body.setWordWrap(True)
        body.setMinimumWidth(0)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setStyleSheet("color: #E2E8F0; font-size: 13px; line-height: 1.45;")
        make_label_selectable(body)
        s_lay.addWidget(body)

        prompt_card = QFrame()
        prompt_card.setStyleSheet(
            "QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }"
        )
        p_lay = QVBoxLayout(prompt_card)
        p_lay.setContentsMargins(14, 12, 14, 12)
        p_lay.setSpacing(10)

        lang_row = QHBoxLayout()
        lang_lbl = QLabel(tr("ov.guide.text_lbl", "Текст для запису / озвучення:"))
        lang_lbl.setStyleSheet("border: none; background: transparent; color: #FFFFFF; font-weight: 700;")
        make_label_selectable(lang_lbl)
        lang_row.addWidget(lang_lbl)
        lang_row.addStretch(1)

        self.lang_combo = DialogComboBox()
        self.lang_combo.setMinimumWidth(145)
        for code, title in (
            ("uk", "🇺🇦 Українська"),
            ("en", "🇺🇸 English"),
            ("ru", "🇷🇺 Русский"),
            ("pl", "🇵🇱 Polski"),
            ("de", "🇩🇪 Deutsch"),
            ("fr", "🇫🇷 Français"),
            ("es", "🇪🇸 Español"),
        ):
            self.lang_combo.addItem(title, code)
        cur_lang = str(config.get("app_language", "uk") or "uk").strip().lower()
        idx = self.lang_combo.findData(cur_lang)
        self.lang_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(self._on_lang_changed)
        lang_row.addWidget(self.lang_combo)
        p_lay.addLayout(lang_row)

        self.sample_text_edit = QTextEdit()
        self.sample_text_edit.setReadOnly(True)
        self.sample_text_edit.setMinimumHeight(80)
        self.sample_text_edit.setMaximumHeight(105)
        self.sample_text_edit.setStyleSheet(
            "QTextEdit { background-color: #1B2030; border: 1px solid #38415C; border-radius: 8px; color: #F8FAFC; padding: 8px; font-size: 13px; }"
        )
        p_lay.addWidget(self.sample_text_edit)

        copy_row = QHBoxLayout()
        self.copy_btn = QPushButton(tr("ov.guide.copy_btn", "📋 Скопіювати текст"))
        self.copy_btn.setObjectName("accentBtn")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.clicked.connect(self._copy_text)
        copy_row.addWidget(self.copy_btn)

        self.copy_status_lbl = QLabel("")
        self.copy_status_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-size: 12px;")
        copy_row.addWidget(self.copy_status_lbl, 1)
        p_lay.addLayout(copy_row)
        s_lay.addWidget(prompt_card)
        s_lay.addStretch(1)

        scroll.setWidget(scroll_host)
        lay.addWidget(scroll, 1)

        self._on_lang_changed()

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton(tr("dlg_005", "Закрити"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        lay.addLayout(close_row)

    def _on_lang_changed(self) -> None:
        code = str(self.lang_combo.currentData() or "uk")
        self.sample_text_edit.setPlainText(CLONE_GUIDE_SAMPLE_TEXTS.get(code, CLONE_GUIDE_SAMPLE_TEXTS["en"]))
        self.copy_status_lbl.setText("")

    def _copy_text(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self.sample_text_edit.toPlainText())
        self.copy_status_lbl.setText(tr("ov.guide.copied", "✓ Скопійовано в буфер обміну!"))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            _dlg_ns().QTimer.singleShot(0, lambda: center_dialog_on_screen(self))


class OmniVoiceSettingsDialog(QDialog):
    """Налаштування OmniVoice: Клонування (+ Whisper ASR), Конструктор голосу (Voice Design), кроки та шепіт."""

    _whisper_finished = Signal(str, str)
    _test_finished = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("omnivoice.dlg.title", "Налаштування OmniVoice"))
        self.setMinimumSize(560, 520)
        self.resize(600, 560)
        self.setStyleSheet(DIALOG_STYLESHEET)

        from core.omnivoice_tts import (
            OMNIVOICE_ACCENTS,
            OMNIVOICE_AGES,
            OMNIVOICE_GENDERS,
            OMNIVOICE_PITCHES,
            get_active_omnivoice_seed,
            is_omnivoice_installed,
            is_omnivoice_whisper_installed,
            normalize_omnivoice_mode,
            normalize_omnivoice_steps,
        )

        raw_ref = str(config.get("omnivoice_ref_path", "") or "").strip()
        self._ref_path: str = raw_ref if (raw_ref and Path(raw_ref).is_file()) else ""
        self._whisper_running: bool = False
        self._test_running: bool = False
        self._closed: bool = False
        self._whisper_finished.connect(self._on_whisper_done)
        self._test_finished.connect(self._on_test_done)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        hdr = QLabel(tr("omnivoice.dlg.header", "🎛️ Налаштування OmniVoice"))
        hdr.setObjectName("dialogTitle")
        hdr_row.addWidget(hdr, 1)

        guide_btn = QPushButton(tr("ov.guide_btn", "📖 Гайд"))
        guide_btn.setAutoDefault(False)
        guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        guide_btn.setToolTip(tr("clone.guide_btn_tip", "Коротко про клонування голосу, де взяти зразки та готові тексти"))
        guide_btn.setStyleSheet("QPushButton { padding: 5px 11px; font-size: 12.5px; }")
        guide_btn.clicked.connect(
            lambda checked=False: open_non_modal_dialog(
                self,
                ("clone_guide", "omnivoice"),
                lambda: VoiceCloneGuideDialog(
                    self, engine_id="omnivoice", engine_title="OmniVoice"
                ),
            )
        )
        hdr_row.addWidget(guide_btn)
        lay.addLayout(hdr_row)

        # --- 1. Режим голосу: Clone vs Voice Design ---
        mode_card = QFrame()
        mode_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        m_lay = QHBoxLayout(mode_card)
        m_lay.setContentsMargins(14, 10, 14, 10)
        m_lay.setSpacing(16)

        self.radio_clone = QRadioButton(tr("omnivoice.mode.clone", "🎤 Клонування голосу (з файлу)"))
        self.radio_design = QRadioButton(tr("omnivoice.mode.design", "✨ Конструктор голосу (без файлу)"))
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.radio_clone)
        self._mode_group.addButton(self.radio_design)
        cur_mode = normalize_omnivoice_mode()
        if cur_mode == "design":
            self.radio_design.setChecked(True)
        else:
            self.radio_clone.setChecked(True)
        self.radio_clone.toggled.connect(self._sync_mode_visibility)
        m_lay.addWidget(self.radio_clone)
        m_lay.addWidget(self.radio_design)
        m_lay.addStretch(1)
        lay.addWidget(mode_card)

        # --- 2. Панель клонування голосу ---
        self.clone_card = QFrame()
        self.clone_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        cl_lay = QVBoxLayout(self.clone_card)
        cl_lay.setContentsMargins(14, 12, 14, 12)
        cl_lay.setSpacing(8)

        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.ref_file_lbl = ElidedLabel("")
        self.ref_file_lbl.setStyleSheet("border: none; background: transparent;")
        file_row.addWidget(self.ref_file_lbl, 1)

        pick_btn = QPushButton(tr("ov.pick_file", "Обрати голос"))
        pick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pick_btn.clicked.connect(self._pick_ref_file)
        file_row.addWidget(pick_btn)
        cl_lay.addLayout(file_row)

        ref_txt_lbl = QLabel(tr("omnivoice.ref_text.label", "Текст того, що сказано у файлі (обов'язково для клонування):"))
        ref_txt_lbl.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-size: 12.5px;")
        cl_lay.addWidget(ref_txt_lbl)

        self.ref_text_edit = QTextEdit()
        self.ref_text_edit.setAcceptRichText(False)
        self.ref_text_edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.ref_text_edit.setFixedHeight(84)
        self.ref_text_edit.setPlaceholderText(
            tr(
                "omnivoice.ref_text.ph",
                "Введіть текст із файлу або залиште порожнім —\nпри озвучуванні спрацює авторозпізнавання Whisper",
            )
        )
        initial_ref_txt = ""
        if self._ref_path:
            initial_ref_txt = str(config.get("omnivoice_ref_text", "") or "").strip()
            if not initial_ref_txt:
                from core.omnivoice_tts import get_default_omnivoice_ref_text

                initial_ref_txt = get_default_omnivoice_ref_text(self._ref_path)
        self.ref_text_edit.setPlainText(initial_ref_txt)
        self.ref_text_edit.setStyleSheet(
            "QTextEdit { background-color: #1B2030; border: 1px solid #38415C; border-radius: 8px; color: #F8FAFC; padding: 6px; font-size: 12.5px; }"
        )
        cl_lay.addWidget(self.ref_text_edit)

        asr_row = QHBoxLayout()
        asr_row.setSpacing(8)
        self.whisper_btn = QPushButton(tr("omnivoice.whisper.btn", "✨ Розпізнати (Whisper)"))
        self.whisper_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.whisper_btn.setEnabled(is_omnivoice_whisper_installed())
        self.whisper_btn.clicked.connect(self._run_whisper_asr)
        asr_row.addWidget(self.whisper_btn)

        guide_txt_btn = QPushButton(tr("omnivoice.insert_guide_btn", "📋 Текст із гайду"))
        guide_txt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        guide_txt_btn.clicked.connect(self._insert_guide_sample_text)
        asr_row.addWidget(guide_txt_btn)

        self.asr_status_lbl = QLabel("")
        self.asr_status_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")
        asr_row.addWidget(self.asr_status_lbl, 1)
        cl_lay.addLayout(asr_row)
        lay.addWidget(self.clone_card)

        # --- 3. Панель конструктора голосу (Voice Design) ---
        self.design_card = QFrame()
        self.design_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        dg_lay = QVBoxLayout(self.design_card)
        dg_lay.setContentsMargins(14, 12, 14, 12)
        dg_lay.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)

        gender_labels = {
            "": tr("omnivoice.opt.auto", "Авто"),
            "female": tr("omnivoice.gender.female", "Жіночий"),
            "male": tr("omnivoice.gender.male", "Чоловічий"),
        }
        age_labels = {
            "": tr("omnivoice.opt.auto", "Авто"),
            "child": tr("omnivoice.age.child", "Дитина"),
            "teenager": tr("omnivoice.age.teenager", "Підліток"),
            "young adult": tr("omnivoice.age.young_adult", "Молодий"),
            "middle-aged": tr("omnivoice.age.middle_aged", "Середній"),
            "elderly": tr("omnivoice.age.elderly", "Літній"),
        }
        pitch_labels = {
            "": tr("omnivoice.opt.auto", "Авто"),
            "very low pitch": tr("omnivoice.pitch.very_low", "Дуже низький"),
            "low pitch": tr("omnivoice.pitch.low", "Низький"),
            "moderate pitch": tr("omnivoice.pitch.moderate", "Середній"),
            "high pitch": tr("omnivoice.pitch.high", "Високий"),
            "very high pitch": tr("omnivoice.pitch.very_high", "Дуже високий"),
        }
        accent_labels = {
            "": tr("omnivoice.accent.none", "Без акценту"),
            "american accent": "American (US)",
            "british accent": "British (UK)",
            "australian accent": "Australian",
            "canadian accent": "Canadian",
            "indian accent": "Indian",
            "chinese accent": "Chinese",
            "japanese accent": "Japanese",
            "korean accent": "Korean",
            "portuguese accent": "Portuguese",
            "russian accent": "Russian",
        }

        def _make_lbl(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-weight: 600;")
            return lbl

        self.gender_combo = DialogComboBox()
        for val in OMNIVOICE_GENDERS:
            self.gender_combo.addItem(gender_labels.get(val, val), val)
        self._select_combo_data(self.gender_combo, str(config.get("omnivoice_design_gender", "female") or ""))

        self.age_combo = DialogComboBox()
        for val in OMNIVOICE_AGES:
            self.age_combo.addItem(age_labels.get(val, val), val)
        self._select_combo_data(self.age_combo, str(config.get("omnivoice_design_age", "young adult") or ""))

        self.pitch_combo = DialogComboBox()
        for val in OMNIVOICE_PITCHES:
            self.pitch_combo.addItem(pitch_labels.get(val, val), val)
        self._select_combo_data(self.pitch_combo, str(config.get("omnivoice_design_pitch", "moderate pitch") or ""))

        self.accent_combo = DialogComboBox()
        for val in OMNIVOICE_ACCENTS:
            self.accent_combo.addItem(accent_labels.get(val, val), val)
        self._select_combo_data(self.accent_combo, str(config.get("omnivoice_design_accent", "") or ""))

        grid.addWidget(_make_lbl(tr("omnivoice.design.gender", "Стать:")), 0, 0)
        grid.addWidget(self.gender_combo, 0, 1)
        grid.addWidget(_make_lbl(tr("omnivoice.design.age", "Вік:")), 0, 2)
        grid.addWidget(self.age_combo, 0, 3)
        grid.addWidget(_make_lbl(tr("omnivoice.design.pitch", "Тембр:")), 1, 0)
        grid.addWidget(self.pitch_combo, 1, 1)
        grid.addWidget(_make_lbl(tr("omnivoice.design.accent", "Акцент (EN):")), 1, 2)
        grid.addWidget(self.accent_combo, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        dg_lay.addLayout(grid)

        seed_row = QHBoxLayout()
        seed_row.setSpacing(8)
        seed_row.addWidget(_make_lbl(tr("omnivoice.design.seed", "Seed голосу:")))
        self.seed_spin = QSpinBox()
        self.seed_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.seed_spin.setRange(0, 2_147_483_647)
        self.seed_spin.setValue(min(2_147_483_647, max(0, int(get_active_omnivoice_seed()))))
        self.seed_spin.setMinimumWidth(130)
        self.seed_spin.setMinimumHeight(33)
        seed_row.addWidget(self.seed_spin)

        rand_seed_btn = QPushButton(tr("omnivoice.design.new_seed", "🎲 Новий голос"))
        rand_seed_btn.setAutoDefault(False)
        rand_seed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rand_seed_btn.clicked.connect(lambda checked=False: self.seed_spin.setValue(random.randint(1, 2_147_483_647)))
        seed_row.addWidget(rand_seed_btn)
        seed_row.addStretch(1)
        dg_lay.addLayout(seed_row)
        lay.addWidget(self.design_card)

        # --- 4. Швидкість / Якість (кроки MaskGIT) + Шепіт + Denoise ---
        perf_card = QFrame()
        perf_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        pf_lay = QVBoxLayout(perf_card)
        pf_lay.setContentsMargins(14, 12, 14, 12)
        pf_lay.setSpacing(8)

        steps_row = QHBoxLayout()
        steps_row.setSpacing(10)
        steps_row.addWidget(_make_lbl(tr("omnivoice.steps.label", "Якість / швидкість (кроки):")))
        self.steps_combo = DialogComboBox()
        self.steps_combo.addItem(tr("omnivoice.steps.16", "⚡ Швидко — 16 кроків (рекомендовано)"), 16)
        self.steps_combo.addItem(tr("omnivoice.steps.24", "⚖️ Баланс — 24 кроки"), 24)
        self.steps_combo.addItem(tr("omnivoice.steps.32", "🎯 Макс. якість — 32 кроки"), 32)
        self.steps_combo.addItem(tr("omnivoice.steps.8", "🚀 Ультра-швидко — 8 кроків"), 8)
        cur_steps = normalize_omnivoice_steps()
        s_idx = self.steps_combo.findData(cur_steps)
        self.steps_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)
        steps_row.addWidget(self.steps_combo, 1)
        pf_lay.addLayout(steps_row)

        flags_row = QHBoxLayout()
        flags_row.setSpacing(16)
        self.denoise_chk = QCheckBox(tr("omnivoice.flag.denoise", "🔇 Очищення шуму (denoise)"))
        self.denoise_chk.setChecked(bool(config.get("omnivoice_denoise", True)))
        flags_row.addWidget(self.denoise_chk)
        flags_row.addStretch(1)
        pf_lay.addLayout(flags_row)

        hint_lbl = QLabel(tr("omnivoice.tags.hint", "💡 Теги реакцій прямо в тексті: [laughter] — сміх, [sigh] — зітхання"))
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")
        make_label_selectable(hint_lbl)
        pf_lay.addWidget(hint_lbl)
        lay.addWidget(perf_card)

        lay.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.test_btn = QPushButton(tr("omnivoice.test_btn", "🔊 Прослухати тест"))
        self.test_btn.setAutoDefault(False)
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.setEnabled(is_omnivoice_installed())
        self.test_btn.clicked.connect(self._run_voice_test)
        btn_row.addWidget(self.test_btn)

        self.test_status_lbl = QLabel("")
        self.test_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        btn_row.addWidget(self.test_status_lbl, 1)

        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setAutoDefault(False)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_041", "Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setDefault(True)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

        self._refresh_ref_label()
        self._sync_mode_visibility()

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: str) -> None:
        idx = combo.findData(value)
        combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _sync_mode_visibility(self) -> None:
        is_clone = self.radio_clone.isChecked()
        self.clone_card.setVisible(is_clone)
        self.design_card.setVisible(not is_clone)

    def _refresh_ref_label(self) -> None:
        if self._ref_path and Path(self._ref_path).is_file():
            self.ref_file_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-weight: 600;")
            self.ref_file_lbl.setText(tr("ov.ref_selected", "🎤 {name}", name=Path(self._ref_path).name))
            self.ref_file_lbl.setToolTip(self._ref_path)
        else:
            self.ref_file_lbl.setStyleSheet("border: none; background: transparent; color: #FBBF24;")
            missing = tr("ov.ref_missing", "⚠️ Оберіть або перетягніть аудіофайл")
            self.ref_file_lbl.setText(missing)
            self.ref_file_lbl.setToolTip("")

    def _pick_ref_file(self) -> None:
        start_dir = str(Path(self._ref_path).parent) if (self._ref_path and Path(self._ref_path).exists()) else ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("ov.pick_dlg_title", "Оберіть файл голосу для клонування"),
            start_dir,
            tr("ov.pick_dlg_filter", "Аудіофайли (*.wav *.mp3 *.ogg *.flac *.m4a);;Усі файли (*.*)"),
        )
        if not path or not Path(path).is_file():
            return
        from core.tts_manager import register_custom_clone_sample

        resolved = register_custom_clone_sample("omnivoice", path) or path
        self._ref_path = resolved
        self._refresh_ref_label()
        self.asr_status_lbl.setText("")

        # Auto-load cached transcript, sidecar .txt, or bundled guide text if available
        try:
            from core.omnivoice_tts import (
                get_bundled_clone_sample_guide_text,
                load_cached_ref_transcript,
                prepare_omnivoice_reference_wav,
            )

            _wav, digest = prepare_omnivoice_reference_wav(Path(resolved))
            cached = load_cached_ref_transcript(digest)
            if cached:
                self.ref_text_edit.setPlainText(cached)
                self.asr_status_lbl.setText(tr("omnivoice.whisper.cached", "✓ Текст завантажено з кешу"))
                return
            sidecar = Path(resolved).with_suffix(".txt")
            if sidecar.is_file():
                stxt = sidecar.read_text(encoding="utf-8", errors="ignore").strip()
                if stxt:
                    self.ref_text_edit.setPlainText(stxt)
                    return
            guide_txt = get_bundled_clone_sample_guide_text(resolved)
            if guide_txt:
                self.ref_text_edit.setPlainText(guide_txt)
                return
        except Exception:
            pass
        self.ref_text_edit.clear()

    def _insert_guide_sample_text(self) -> None:
        from core.omnivoice_tts import detect_bundled_clone_sample_lang

        detected_lang = detect_bundled_clone_sample_lang(self._ref_path)
        cur_lang = detected_lang or str(config.get("app_language", "uk") or "uk").strip().lower()
        if cur_lang == "ua":
            cur_lang = "uk"
        self.ref_text_edit.setPlainText(CLONE_GUIDE_SAMPLE_TEXTS.get(cur_lang, CLONE_GUIDE_SAMPLE_TEXTS["en"]))
        self.asr_status_lbl.setText("")

    def _run_whisper_asr(self) -> None:
        if self._whisper_running:
            return
        if not self._ref_path or not Path(self._ref_path).is_file():
            self.asr_status_lbl.setStyleSheet("border: none; background: transparent; color: #FBBF24; font-size: 12px;")
            self.asr_status_lbl.setText(tr("ov.ref_missing", "⚠️ Оберіть або перетягніть аудіофайл"))
            return

        self._whisper_running = True
        self.whisper_btn.setEnabled(False)
        self.asr_status_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")
        self.asr_status_lbl.setText(tr("omnivoice.whisper.running", "⏳ Розпізнавання голосу..."))
        ref_file = Path(self._ref_path)

        def _job() -> None:
            try:
                from core.omnivoice_tts import resolve_omnivoice_ref_text

                _wav, _digest, text = resolve_omnivoice_ref_text(ref_file, lang="auto", force_whisper=True)
                if not self._closed:
                    self._whisper_finished.emit(text, "")
            except Exception as exc:
                if not self._closed:
                    self._whisper_finished.emit("", str(exc))

        threading.Thread(target=_job, daemon=True).start()

    def _on_whisper_done(self, text: str, err: str) -> None:
        self._whisper_running = False
        if self._closed:
            return
        self.whisper_btn.setEnabled(True)
        if err:
            self.asr_status_lbl.setStyleSheet("border: none; background: transparent; color: #F87171; font-size: 12px;")
            self.asr_status_lbl.setText(err[:120])
            return
        self.ref_text_edit.setPlainText(text)
        self.asr_status_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-size: 12px;")
        self.asr_status_lbl.setText(tr("omnivoice.whisper.done", "✓ Текст розпізнано!"))

    def _run_voice_test(self) -> None:
        if self._test_running:
            return
        self.seed_spin.interpretText()
        mode = "design" if self.radio_design.isChecked() else "clone"
        ref_path = self._ref_path
        if mode == "clone" and (not ref_path or not Path(ref_path).is_file()):
            self.test_status_lbl.setStyleSheet("color: #FBBF24; font-size: 12px;")
            self.test_status_lbl.setText(tr("ov.ref_missing", "⚠️ Оберіть або перетягніть аудіофайл"))
            return
        ref_txt = self.ref_text_edit.toPlainText().strip()
        steps = int(self.steps_combo.currentData() or 16)
        denoise = bool(self.denoise_chk.isChecked())
        gender = str(self.gender_combo.currentData() or "")
        age = str(self.age_combo.currentData() or "")
        pitch = str(self.pitch_combo.currentData() or "")
        accent = str(self.accent_combo.currentData() or "")
        seed = int(self.seed_spin.value())

        cur_lang = str(config.get("app_language", "uk") or "uk").strip().lower()
        if cur_lang == "ua":
            cur_lang = "uk"
        test_phrases = {
            "uk": "Привіт! Це перевірка голосу.",
            "en": "Hello! This is a voice test.",
            "ru": "Привет! Это проверка голоса.",
            "pl": "Cześć! To jest test głosu.",
            "de": "Hallo! Das ist ein Stimmtest.",
            "fr": "Bonjour ! Ceci est un test de voix.",
            "es": "¡Hola! Esta es una prueba de voz.",
        }
        sample_phrase = test_phrases.get(cur_lang, test_phrases["en"])

        self._test_running = True
        self.test_btn.setEnabled(False)
        self.test_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.test_status_lbl.setText(tr("omnivoice.test_running", "⏳ Синтез..."))

        def _job() -> None:
            try:
                from core.audio_router import audio_router
                from core.omnivoice_tts import (
                    _omnivoice_server,
                    build_omnivoice_instruct,
                    normalize_omnivoice_lang_label,
                    prepare_omnivoice_reference_wav,
                    resolve_omnivoice_ref_text,
                )

                lang_label = normalize_omnivoice_lang_label(cur_lang)
                ref_wav: Optional[Path] = None
                ref_digest = ""
                eff_ref_txt = ""
                instruct = ""
                eff_seed: Optional[int] = None

                if mode == "clone" and ref_path and Path(ref_path).is_file():
                    if ref_txt:
                        ref_wav, ref_digest = prepare_omnivoice_reference_wav(Path(ref_path))
                        eff_ref_txt = ref_txt
                    else:
                        ref_wav, ref_digest, eff_ref_txt = resolve_omnivoice_ref_text(Path(ref_path), lang="auto")
                    instruct = ""
                else:
                    instruct = (
                        build_omnivoice_instruct(
                            gender=gender,
                            age=age,
                            pitch=pitch,
                            accent=accent,
                        )
                        or "female, young adult, moderate pitch"
                    )
                    eff_seed = seed

                if self._closed:
                    return
                samples, sr = _omnivoice_server.synthesize(
                    text=sample_phrase,
                    lang_label=lang_label,
                    ref_wav=ref_wav,
                    ref_digest=ref_digest,
                    ref_text=eff_ref_txt,
                    instruct=instruct,
                    seed=eff_seed,
                    steps=steps,
                    denoise=denoise,
                )
                if self._closed:
                    return
                gen = audio_router.begin_exclusive_playback()
                audio_router.play_samples(samples, sr, monitor_only=True, generation=gen)
                if not self._closed:
                    self._test_finished.emit("")
            except Exception as exc:
                if not self._closed:
                    self._test_finished.emit(str(exc))

        threading.Thread(target=_job, daemon=True).start()

    def _on_test_done(self, err: str) -> None:
        self._test_running = False
        if self._closed:
            return
        self.test_btn.setEnabled(True)
        if err:
            self.test_status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            self.test_status_lbl.setText(err[:90])
        else:
            self.test_status_lbl.setText("")

    def done(self, result: int) -> None:
        self._closed = True
        if self._test_running:
            try:
                from core.omnivoice_tts import cancel_omnivoice_synthesis

                cancel_omnivoice_synthesis()
            except Exception:
                pass
            try:
                from core.audio_router import audio_router

                audio_router.begin_exclusive_playback()
            except Exception:
                pass
        super().done(result)

    def _save_and_accept(self) -> None:
        self.seed_spin.interpretText()
        prev_ref = str(config.get("omnivoice_ref_path", "") or "").strip()
        prev_ref_txt = str(config.get("omnivoice_ref_text", "") or "").strip()
        mode = "design" if self.radio_design.isChecked() else "clone"
        config.set("omnivoice_mode", mode)
        config.set("omnivoice_ref_path", self._ref_path)
        ref_txt = self.ref_text_edit.toPlainText().strip()
        config.set("omnivoice_ref_text", ref_txt)
        config.set("omnivoice_ref_text_path", self._ref_path if ref_txt else "")
        config.set("omnivoice_steps", int(self.steps_combo.currentData() or 16))
        config.set("omnivoice_denoise", bool(self.denoise_chk.isChecked()))
        config.set("omnivoice_design_gender", str(self.gender_combo.currentData() or ""))
        config.set("omnivoice_design_age", str(self.age_combo.currentData() or ""))
        config.set("omnivoice_design_pitch", str(self.pitch_combo.currentData() or ""))
        config.set("omnivoice_design_accent", str(self.accent_combo.currentData() or ""))
        config.set("omnivoice_design_seed", int(self.seed_spin.value()))

        if str(config.get("active_engine", "") or "").strip() == "omnivoice":
            from core.omnivoice_tts import is_omnivoice_server_running

            ref_changed = (prev_ref != self._ref_path) or (prev_ref_txt != ref_txt)
            if not is_omnivoice_server_running() or ref_changed:
                tts_manager.schedule_smart_warmup(0.3, "omnivoice_settings_changed")
        self.accept()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            _dlg_ns().QTimer.singleShot(0, lambda: center_dialog_on_screen(self))


class _TwoRowProviderTabBar(QWidget):
    """Дворядна панель вкладок провайдерів без горизонтального скролу."""

    currentChanged = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(6)
        self._grid.setVerticalSpacing(6)
        self._buttons: List[QPushButton] = []
        self._tab_data: List[Any] = []
        self._current_index: int = -1

    def addTab(self, label: str, data: Any = None) -> int:
        idx = len(self._buttons)
        btn = QPushButton(label, self)
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setStyleSheet(
            "QPushButton { background-color: #252B3D; color: #CBD5E1; border: 1px solid #38415C; "
            "border-radius: 8px; padding: 6px 10px; font-size: 12.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #30374F; color: #FFFFFF; }"
            "QPushButton:checked { background-color: #635BFF; color: #FFFFFF; border-color: #827BFF; }"
        )
        btn.clicked.connect(lambda _checked=False, i=idx: self.setCurrentIndex(i))
        self._buttons.append(btn)
        self._tab_data.append(data)
        self._relayout()
        return idx

    def _relayout(self) -> None:
        while self._grid.count():
            self._grid.takeAt(0)
        n = len(self._buttons)
        if n == 0:
            return
        cols = (n + 1) // 2 if n > 4 else n
        for i, btn in enumerate(self._buttons):
            row = 0 if i < cols else 1
            col = i if i < cols else (i - cols)
            self._grid.addWidget(btn, row, col)

    def count(self) -> int:
        return len(self._buttons)

    def tabData(self, index: int) -> Any:
        if 0 <= index < len(self._tab_data):
            return self._tab_data[index]
        return None

    def setTabData(self, index: int, data: Any) -> None:
        if 0 <= index < len(self._tab_data):
            self._tab_data[index] = data

    def currentIndex(self) -> int:
        return self._current_index

    def setCurrentIndex(self, index: int) -> None:
        if not (0 <= index < len(self._buttons)):
            return
        changed = index != self._current_index
        self._current_index = index
        for i, btn in enumerate(self._buttons):
            btn.blockSignals(True)
            btn.setChecked(i == index)
            btn.blockSignals(False)
        if changed:
            self.currentChanged.emit(index)


class OnlineVoiceSamplesDialog(QDialog):
    """Вікно з вкладками під кожну доступну онлайн-TTS для прослуховування прикладів голосів."""

    _TAB_LABELS: Dict[str, str] = {
        "edge": "Edge-TTS",
        "google": "Google Cloud",
        "elevenlabs": "ElevenLabs",
        "openai": "OpenAI",
        "fish_audio": "Fish Audio",
        "azure": "Azure",
        "deepgram": "Deepgram",
        "silero_bot": "Silero Bot",
    }

    _MORE_VOICES_URLS: Dict[str, str] = {
        "google": "https://cloud.google.com/text-to-speech#demo",
        "elevenlabs": "https://elevenlabs.io/text-to-speech",
        "fish_audio": "https://fish.audio/discovery/",
        "azure": "https://speech.microsoft.com/portal/voicegallery",
        "deepgram": "https://playground.deepgram.com/text-to-speech",
        "silero_bot": "https://t.me/silero_voice_bot?startapp",
    }

    _FISH_LOCALIZED_PREFIXES = ("ru", "de", "es", "fr")

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        initial_provider: str = "",
        lang: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self._more_voices_btn: Optional[QPushButton] = None
        raw_lang = str(lang if lang is not None else (config.get("app_language", "uk") or "uk")).strip().lower()
        self._target_lang = "uk" if raw_lang == "ua" else (raw_lang or "uk")
        self._providers: List[str] = [
            p
            for p in _dlg_ns().get_supported_online_providers_for_lang(
                self._target_lang, include_local_server=False
            )
            if p != "openai"
        ]

        self.setWindowTitle(tr("online.samples.title", "Прослухати онлайн-голоси"))
        self.setMinimumSize(580, 420)
        self.resize(680, 480)
        self.setStyleSheet(DIALOG_STYLESHEET)

        try:
            from core.audio_router import audio_router

            audio_router.prewarm_monitor_device()
        except Exception:
            pass

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        lang_badge = "UA" if self._target_lang == "uk" else self._target_lang.upper()
        hdr_label = ElidedLabel(
            tr("online.samples.header", "🎧 Приклади онлайн-голосів ({lang})", lang=lang_badge)
        )
        hdr_label.setObjectName("dialogTitle")
        lay.addWidget(hdr_label)

        self._provider_tabs = _TwoRowProviderTabBar(self)
        init_idx = 0
        init_clean = str(initial_provider or "").strip().lower()
        for prov_key in self._providers:
            tab_lbl = self._TAB_LABELS.get(prov_key) or str(ONLINE_PROVIDERS.get(prov_key, {}).get("title", prov_key))
            t_idx = self._provider_tabs.addTab(tab_lbl, prov_key)
            if init_clean and prov_key == init_clean:
                init_idx = t_idx
        if self._provider_tabs.count() > 0:
            self._provider_tabs.setCurrentIndex(init_idx)
        self._provider_tabs.currentChanged.connect(self._on_provider_tab_changed)
        lay.addWidget(self._provider_tabs)

        filters_row = QHBoxLayout()
        filters_row.setSpacing(8)

        self._gender_combo = DialogComboBox()
        self._gender_combo.setMinimumWidth(135)
        self._gender_combo.addItem(tr("ui_103", "Всі голоси"), "both")
        self._gender_combo.addItem(tr("ui_104", "Жіночі"), "female")
        self._gender_combo.addItem(tr("ui_105", "Чоловічі"), "male")
        cur_gender = str(config.get("voice_gender_filter", "both") or "both").strip().lower()
        gen_idx = self._gender_combo.findData(cur_gender)
        self._gender_combo.setCurrentIndex(gen_idx if gen_idx >= 0 else 0)
        self._gender_combo.currentIndexChanged.connect(self._populate_samples_list)
        filters_row.addWidget(self._gender_combo)

        filters_row.addStretch(1)

        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        filters_row.addWidget(self._count_lbl)
        lay.addLayout(filters_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }"
        )
        self._container = QWidget()
        self._container.setObjectName("samplesContainer")
        self._container.setMinimumWidth(0)
        self._container.setStyleSheet("QWidget#samplesContainer { background: transparent; }")
        self._c_lay = QVBoxLayout(self._container)
        self._c_lay.setContentsMargins(12, 12, 12, 12)
        self._c_lay.setSpacing(8)
        scroll.setWidget(self._container)
        lay.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        stop_btn = QPushButton(tr("dlg_004", "⏹ Зупинити"))
        stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stop_btn.clicked.connect(self._stop_preview_playback)
        btn_row.addWidget(stop_btn)
        btn_row.addStretch(1)

        close_btn = QPushButton(tr("dlg_005", "Закрити"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._populate_samples_list()

    def current_provider(self) -> str:
        idx = self._provider_tabs.currentIndex()
        if idx < 0:
            return ""
        return str(self._provider_tabs.tabData(idx) or "").strip().lower()

    def _on_provider_tab_changed(self, _idx: int) -> None:
        self._stop_preview_playback()
        self._populate_samples_list()

    def _stop_preview_playback(self) -> None:
        """Миттєво зупиняє поточне чи заплановане в черзі прослуховування зразка."""
        try:
            from core.audio_router import audio_router

            audio_router.begin_exclusive_playback()
        except Exception:
            pass
        tts_manager.stop_current()

    def done(self, result: int) -> None:
        self._stop_preview_playback()
        super().done(result)

    def _get_more_voices_url(self, provider: str) -> str:
        prov = str(provider or "").strip().lower()
        if prov == "fish_audio":
            if self._target_lang in self._FISH_LOCALIZED_PREFIXES:
                return f"https://fish.audio/{self._target_lang}/discovery/"
            return "https://fish.audio/discovery/"
        return self._MORE_VOICES_URLS.get(prov, "")

    def _open_more_voices_url(self, provider: str, url: str) -> bool:
        if str(provider or "").strip().lower() == "silero_bot":
            def _open_silero() -> None:
                desk = _dlg_ns().QDesktopServices
                if desk.openUrl(QUrl("tg://resolve?domain=silero_voice_bot&startapp")):
                    return
                desk.openUrl(QUrl(url))

            return confirm_and_open_external_url(self, url, custom_opener=_open_silero)
        return confirm_and_open_external_url(self, url)

    def _add_more_voices_button(self, provider: str) -> None:
        url = self._get_more_voices_url(provider)
        if not url:
            self._more_voices_btn = None
            return
        btn = QPushButton(tr("online.samples.more_voices_btn", "🌐 Та інші голоси на сайті ↗"))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(url)
        btn.setStyleSheet(
            "QPushButton { background-color: #262E44; color: #CBD5E1; border: 1px dashed #4B587C; "
            "border-radius: 8px; padding: 8px 12px; font-size: 12.5px; font-weight: 600; }"
            "QPushButton:hover { background-color: #303A56; color: #FFFFFF; border-color: #635BFF; }"
        )
        btn.clicked.connect(lambda checked=False, p=provider, u=url: self._open_more_voices_url(p, u))
        self._more_voices_btn = btn
        self._c_lay.addWidget(btn)

    def _populate_samples_list(self) -> None:
        while self._c_lay.count():
            item = self._c_lay.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._more_voices_btn = None

        cur_prov = self.current_provider()
        if not cur_prov:
            self._count_lbl.setText("")
            return

        gender_filter = str(self._gender_combo.currentData() or "both")
        all_for_lang = _dlg_ns().get_online_samples_for_provider(cur_prov, lang=self._target_lang, gender="both")
        samples = (
            _dlg_ns().get_online_samples_for_provider(cur_prov, lang=self._target_lang, gender=gender_filter)
            if gender_filter in ("female", "male")
            else all_for_lang
        )
        prov_title = str(ONLINE_PROVIDERS.get(cur_prov, {}).get("title", cur_prov))
        self._count_lbl.setText(tr("online.samples.count", "Прикладів: {count}", count=len(samples)))

        if not samples:
            if gender_filter in ("female", "male") and all_for_lang:
                empty_text = tr(
                    "clone.samples.empty_for_gender",
                    "Для обраного фільтра статі голосів поки що немає.",
                )
            else:
                empty_text = tr(
                    "online.samples.empty_for_provider",
                    "Прикладів озвучення для {provider} ({lang}) поки що немає.\nВони з'являться після додавання аудіофайлів у data/samples/online/{provider_id}/{lang}/.",
                    provider=prov_title,
                    lang=self._target_lang,
                    provider_id=cur_prov,
                )
            empty_lbl = QLabel(empty_text)
            empty_lbl.setWordWrap(True)
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_lbl.setStyleSheet("color: #94A3B8; font-size: 13px; padding: 32px 12px 12px 12px;")
            make_label_selectable(empty_lbl)
            self._c_lay.addWidget(empty_lbl)
            self._add_more_voices_button(cur_prov)
            self._c_lay.addStretch(1)
            return

        for item in samples:
            self._add_sample_row(item)
        self._add_more_voices_button(cur_prov)
        self._c_lay.addStretch(1)

    def _add_sample_row(self, item: Dict[str, str]) -> None:
        row_card = QFrame()
        row_card.setStyleSheet(
            "QFrame { background-color: #2E364D; border: 1px solid #414B6B; border-radius: 8px; }"
        )
        r_lay = QHBoxLayout(row_card)
        r_lay.setContentsMargins(12, 7, 10, 7)
        r_lay.setSpacing(6)

        gender = str(item.get("gender") or "").strip().lower()
        if gender in ("female", "male"):
            g_lbl = QLabel(tr("voice.gender_f", "Ж") if gender == "female" else tr("voice.gender_m", "М"))
            g_lbl.setFixedWidth(16)
            g_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            g_col = "#F472B6" if gender == "female" else "#38BDF8"
            g_lbl.setStyleSheet(f"border: none; background: transparent; color: {g_col}; font-weight: 700; font-size: 12px;")
            r_lay.addWidget(g_lbl)

        name_lbl = ElidedLabel(item["name"])
        lbl_font = name_lbl.font()
        lbl_font.setBold(True)
        name_lbl.setFont(lbl_font)
        name_lbl.setStyleSheet("border: none; background: transparent; color: #FFFFFF;")
        r_lay.addWidget(name_lbl, 1)

        play_btn = QPushButton("▶")
        play_btn.setObjectName("accentBtn")
        play_btn.setFixedSize(34, 28)
        play_btn.setStyleSheet("QPushButton { padding: 0px; font-size: 13px; }")
        play_btn.setToolTip(tr("dlg_003", "▶ Прослухати"))
        play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        play_btn.clicked.connect(
            lambda checked=False, p=item["path"]: tts_manager.play_sample_preview(p, monitor_only=True)
        )
        r_lay.addWidget(play_btn)

        self._c_lay.addWidget(row_card)
