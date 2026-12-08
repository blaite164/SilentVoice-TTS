"""ui/dialogs/obs_and_transfer.py — Частина модульної системи діалогів SilentVoice TTS."""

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


class ObsAnimationSettingsDialog(QDialog):
    """Вікно індивідуальних налаштувань обраної OBS-анімації (появи або руху)."""

    def __init__(
        self,
        kind: str,
        anim_id: str,
        on_saved: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        from core.obs_animations import (
            get_entry_spec,
            get_motion_spec,
            get_variant_defaults,
            get_variant_key,
            resolve_anim_params,
        )

        self._kind = kind
        self._spec = get_entry_spec(anim_id) if kind == "entry" else get_motion_spec(anim_id)
        self._anim_id = str(self._spec["id"])
        self._cfg_key = "obs_anim_params" if kind == "entry" else "obs_motion_params"
        self._on_saved = on_saved
        self._get_variant_key = get_variant_key
        self._get_variant_defaults = get_variant_defaults

        stored = dict(config.get(self._cfg_key, {}) or {})
        self._orig_stored = copy.deepcopy(stored)
        self._tested = False
        raw_custom = stored.get(self._anim_id)
        self._by_variant: Dict[str, Dict[str, Any]] = (
            copy.deepcopy(raw_custom["by_variant"])
            if isinstance(raw_custom, dict) and isinstance(raw_custom.get("by_variant"), dict)
            else {}
        )
        self._params: Dict[str, Any] = resolve_anim_params(kind, self._anim_id, stored)
        self._cur_variant_key: str = get_variant_key(kind, self._spec, self._params)
        self._by_variant.setdefault(self._cur_variant_key, dict(self._params))
        self._sync_callbacks: List[Callable[[], None]] = []

        title_txt = tr(self._spec["i18n_key"], self._spec["name"])
        self.setWindowTitle(tr("obs.anim_dlg.title", "Налаштування анімації — {name}", name=title_txt))
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setMinimumWidth(460)
        self.setMaximumWidth(540)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        hdr = QLabel(f"✨ {title_txt}")
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        desc_lbl = QLabel(tr(f"{self._spec['i18n_key']}.desc", self._spec.get("description", "")))
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
        make_label_selectable(desc_lbl)
        lay.addWidget(desc_lbl)

        if self._anim_id in ("typewriter", "none"):
            info_text = (
                tr("obs.anim_dlg.typewriter_note", "Швидкість друкарської машинки автоматично синхронізується з аудіо озвучки.")
                if self._anim_id == "typewriter"
                else tr("obs.anim_dlg.none_note", "Оберіть анімацію руху у списку, щоб налаштувати її параметри.")
            )
            note = QLabel(info_text)
            note.setWordWrap(True)
            note.setStyleSheet(
                "background-color: #262C3D; border: 1px solid #38415C; border-radius: 10px; "
                "padding: 12px 14px; color: #E2E8F0; font-size: 13px;"
            )
            make_label_selectable(note)
            lay.addWidget(note)
            btn_row = QHBoxLayout()
            btn_row.addStretch(1)
            ok_btn = QPushButton(tr("dlg_001", "Зрозуміло"))
            ok_btn.setObjectName("primaryBtn")
            ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ok_btn.clicked.connect(self.accept)
            btn_row.addWidget(ok_btn)
            lay.addLayout(btn_row)
            return

        card = QFrame()
        card.setStyleSheet("QFrame { background-color: #22283A; border: 1px solid #38415C; border-radius: 10px; }")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        def _add_range(key: str, label: str, mn: float, mx: float, step: float, unit: str) -> QWidget:
            wrap = QWidget()
            w_lay = QVBoxLayout(wrap)
            w_lay.setContentsMargins(0, 0, 0, 0)
            w_lay.setSpacing(4)
            top = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setStyleSheet("border: none; background: transparent; color: #F1F5F9; font-size: 13px; font-weight: 600;")
            val_lbl = QLabel()
            val_lbl.setStyleSheet("border: none; background: transparent; color: #A5B4FC; font-size: 12px; font-weight: 700;")
            top.addWidget(lbl)
            top.addStretch(1)
            top.addWidget(val_lbl)
            w_lay.addLayout(top)

            scale = 1 if step >= 1 and float(step).is_integer() else max(1, round(1.0 / step))
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(round(mn * scale), round(mx * scale))
            slider.setSingleStep(1)
            slider.setPageStep(1)

            def _fmt(v: float) -> str:
                if scale == 1:
                    return f"{int(round(v))}{' ' + unit if unit and unit not in ('%', 'px', 'x', '°') else unit}"
                return f"{v:.2f}".rstrip("0").rstrip(".") + (f" {unit}" if unit and unit not in ("%", "px", "x", "°") else unit)

            def _sync() -> None:
                cur = float(self._params.get(key, mn))
                slider.blockSignals(True)
                slider.setValue(round(cur * scale))
                slider.blockSignals(False)
                val_lbl.setText(_fmt(cur))

            def _on_val(iv: int) -> None:
                v = round(iv / scale, 4) if scale > 1 else int(iv)
                self._params[key] = v
                val_lbl.setText(_fmt(float(v)))

            slider.valueChanged.connect(_on_val)
            _sync()
            self._sync_callbacks.append(_sync)
            w_lay.addWidget(slider)
            c_lay.addWidget(wrap)
            return wrap

        def _add_select(key: str, label: str, options: List[Dict[str, str]]) -> QWidget:
            wrap = QWidget()
            w_lay = QHBoxLayout(wrap)
            w_lay.setContentsMargins(0, 0, 0, 0)
            w_lay.setSpacing(10)
            lbl = QLabel(label)
            lbl.setStyleSheet("border: none; background: transparent; color: #F1F5F9; font-size: 13px; font-weight: 600;")
            combo = DialogComboBox()
            for opt in options:
                combo.addItem(tr(opt.get("i18n", ""), opt["label"]), opt["value"])

            def _sync() -> None:
                idx = combo.findData(self._params.get(key, options[0]["value"]))
                combo.blockSignals(True)
                combo.setCurrentIndex(idx if idx >= 0 else 0)
                combo.blockSignals(False)

            def _on_select_changed() -> None:
                # Зберігаємо значення попереднього режиму та перемикаємося на профіль нового
                self._by_variant[self._cur_variant_key] = dict(self._params)
                self._params[key] = combo.currentData()
                new_vkey = self._get_variant_key(self._kind, self._spec, self._params)
                self._cur_variant_key = new_vkey
                if new_vkey in self._by_variant:
                    loaded = dict(self._by_variant[new_vkey])
                    loaded[key] = combo.currentData()
                    self._params = loaded
                else:
                    self._params = self._get_variant_defaults(self._kind, self._spec, self._params)
                    self._by_variant[new_vkey] = dict(self._params)
                for fn in self._sync_callbacks:
                    fn()

            combo.currentIndexChanged.connect(_on_select_changed)
            _sync()
            self._sync_callbacks.append(_sync)
            w_lay.addWidget(lbl)
            w_lay.addWidget(combo, 1)
            c_lay.addWidget(wrap)
            return wrap

        def _add_checkbox(key: str, label: str) -> QWidget:
            chk = WrappingCheckBox(label)

            def _sync() -> None:
                chk.blockSignals(True)
                chk.setChecked(bool(self._params.get(key, False)))
                chk.blockSignals(False)

            def _on_toggled(checked: bool) -> None:
                self._params[key] = bool(checked)

            chk.toggled.connect(_on_toggled)
            _sync()
            self._sync_callbacks.append(_sync)
            c_lay.addWidget(chk)
            return chk

        if kind == "motion":
            _add_select(
                "trigger",
                tr("obs.ctrl.motion_trigger", "Запуск відносно появи:"),
                [
                    {"value": "after", "i18n": "obs.opt.trigger_after", "label": "Після появи тексту"},
                    {"value": "simultaneous", "i18n": "obs.opt.trigger_sim", "label": "Одночасно з появою"},
                    {"value": "only", "i18n": "obs.opt.trigger_only", "label": "Лише рух (без появи)"},
                ],
            )

        if kind == "entry":
            _add_range("duration", tr("obs.ctrl.duration", "Тривалість появи"), 150, 2500, 50, "ms")
        else:
            _add_range("duration", tr("obs.ctrl.motion_duration", "Тривалість циклу"), 600, 6000, 100, "ms")

        if self._spec.get("supports_split"):
            split_opts = [
                {"value": "whole", "i18n": "obs.opt.split_whole", "label": "Весь текст разом"},
                {"value": "words", "i18n": "obs.opt.split_words", "label": "По словах"},
                {"value": "chars", "i18n": "obs.opt.split_chars", "label": "По літерах"},
            ]
            split_row = _add_select("split", tr("obs.ctrl.split", "Поява елементів:"), split_opts)
            stagger_row = None
            if kind == "entry":
                stagger_row = _add_range("stagger", tr("obs.ctrl.stagger", "Інтервал між елементами"), 10, 200, 5, "ms")
            split_combo = split_row.findChild(QComboBox)

            def _update_stagger_vis() -> None:
                if stagger_row is None:
                    return
                is_whole = str(self._params.get("split", "whole")) == "whole"
                stagger_row.setVisible(not is_whole)

            if split_combo is not None:
                split_combo.currentIndexChanged.connect(_update_stagger_vis)
            self._sync_callbacks.append(_update_stagger_vis)
            _update_stagger_vis()

        for ctrl in self._spec.get("controls", []):
            if ctrl.get("type") == "select":
                _add_select(ctrl["key"], tr(ctrl.get("i18n", ""), ctrl["label"]) + ":", ctrl["options"])
            elif ctrl.get("type") == "checkbox":
                _add_checkbox(ctrl["key"], tr(ctrl.get("i18n", ""), ctrl["label"]))
            else:
                _add_range(
                    ctrl["key"],
                    tr(ctrl.get("i18n", ""), ctrl["label"]),
                    float(ctrl["min"]),
                    float(ctrl["max"]),
                    float(ctrl["step"]),
                    str(ctrl.get("unit", "")),
                )

        lay.addWidget(card)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton(tr("obs.anim_dlg.reset", "↺ Скинути"))
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._on_reset)
        btn_row.addWidget(reset_btn)

        test_btn = QPushButton(tr("obs.anim_dlg.test", "✨ Тест"))
        test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        test_btn.clicked.connect(self._on_test)
        btn_row.addWidget(test_btn)

        btn_row.addStretch(1)

        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_041", "Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

    def _on_reset(self) -> None:
        self._params = self._get_variant_defaults(self._kind, self._spec, self._params)
        self._by_variant[self._cur_variant_key] = dict(self._params)
        for fn in self._sync_callbacks:
            fn()

    def _apply_to_config(self, auto_save: bool = True) -> None:
        self._by_variant[self._cur_variant_key] = dict(self._params)
        stored = dict(config.get(self._cfg_key, {}) or {})
        entry: Dict[str, Any] = {"by_variant": copy.deepcopy(self._by_variant)}
        for k in ("split", "trigger"):
            if k in self._params:
                entry[k] = self._params[k]
        for ctrl in self._spec.get("controls", []):
            if ctrl.get("type") == "select" and ctrl["key"] in self._params:
                entry[ctrl["key"]] = self._params[ctrl["key"]]
        stored[self._anim_id] = entry
        config.set(self._cfg_key, stored, auto_save=auto_save)

    def _on_test(self) -> None:
        from core.obs_server import obs_server

        self._apply_to_config(auto_save=False)
        self._tested = True
        obs_server.broadcast_style()
        obs_server.broadcast_speech(
            tr(
                "obs.sample_text",
                "Привіт глядачам! Це перевірка субтитрів в OBS ✨ Так виглядатиме ваш текст на трансляції: шрифт, розмір, кольори, обводка та анімація появи. Налаштуйте все під свій стиль!",
            ),
            8.0,
            force=True,
        )

    def reject(self) -> None:
        if self._tested:
            from core.obs_server import obs_server

            config.set(self._cfg_key, self._orig_stored, auto_save=False)
            obs_server.broadcast_style()
        super().reject()

    def _on_save(self) -> None:
        self._apply_to_config(auto_save=True)
        if self._on_saved:
            self._on_saved()
        self.accept()



class SettingsTransferDialog(QDialog):
    """Choose which configuration categories to transfer."""

    CATEGORY_LABELS = {
        "general": "Мова та запуск програми",
        "appearance": "Вигляд екранного тексту",
        "voices": "Голос і вимова",
        "input": "Набір тексту та сигнали",
        "hotkeys": "Гарячі клавіші",
        "obs": "Субтитри OBS",
        "quick_phrases": "Швидкі фрази та їхні аудіофайли",
        "online_services": "Онлайн-голоси",
        "ai_services": "AI-коректор",
        "audio": "Гучність і мікшування звуку",
    }

    CATEGORY_DESCRIPTIONS = {
        "general": "Мова інтерфейсу, фільтр голосів і спосіб запуску програми.",
        "appearance": "Оформлення, розмір і розташування тексту на екрані; кольори та розмір головного вікна.",
        "voices": "Основний і запасний TTS, голоси, швидкість, вимова та обробка звуку.",
        "input": "Режим набору, безперервний діалог і сигнали початку та скасування.",
        "hotkeys": "Призначені клавіші для набору, озвучення, зупинки та інших дій.",
        "obs": "Підключення OBS, вигляд і анімація субтитрів, показ набору наживо.",
        "quick_phrases": "Збережені фрази, їхні комбінації клавіш і прикріплені аудіофайли.",
        "online_services": "Додані сервіси онлайн-озвучення та їхні параметри. API-ключі додаються окремою галочкою.",
        "ai_services": "Сервіси AI-коректора, основний і резервний сервіси та інструкції для виправлення тексту.",
        "audio": "Рівні гучності та мікшування мікрофона. Назви пристроїв прив'язані до цього ПК і не переносяться.",
    }

    def __init__(
        self,
        categories: list[str],
        *,
        include_api_keys_available: bool = True,
        mode: str = "export",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        is_import = mode == "import"
        self.setWindowTitle(tr("transfer.import.title", "Імпорт налаштувань") if is_import else tr("transfer.export.title", "Експорт налаштувань"))
        self.setMinimumWidth(530)
        self.setStyleSheet(DIALOG_STYLESHEET)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)

        title = QLabel(tr("transfer.import.heading", "Вибери, які розділи замінити з файлу") if is_import else tr("transfer.export.heading", "Вибери, що зберегти у файл"))
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        note = QLabel(
            tr(
                "transfer.import.note",
                "Постав галочки біля розділів, які потрібно замінити даними з файлу. Інші налаштування залишаться без змін. API-ключі вимкнені за замовчуванням.",
            )
            if is_import
            else tr(
                "transfer.export.note",
                "Постав галочки біля розділів, які потрібно включити у файл профілю. API-ключі вимкнені за замовчуванням.",
            )
        )
        note.setWordWrap(True)
        make_label_selectable(note)
        layout.addWidget(note)

        self.category_checks: Dict[str, QCheckBox] = {}
        content = QWidget()
        checks_layout = QVBoxLayout(content)
        checks_layout.setContentsMargins(0, 0, 0, 0)
        checks_layout.setSpacing(5)
        for key in self.CATEGORY_LABELS:
            if key not in categories:
                continue
            row = QWidget()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(0, 2, 0, 3)
            row_layout.setSpacing(1)
            checkbox = QCheckBox(self.category_label(key))
            checkbox.setChecked(True)
            self.category_checks[key] = checkbox
            row_layout.addWidget(checkbox)
            description = QLabel(
                tr(
                    f"transfer.category.{key}.description",
                    self.CATEGORY_DESCRIPTIONS[key],
                )
            )
            description.setWordWrap(True)
            description.setStyleSheet("color: #AAB4C8; font-size: 11px; margin-left: 25px;")
            make_label_selectable(description)
            row_layout.addWidget(description)
            checks_layout.addWidget(row)

        if self.category_checks:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(content)
            layout.addWidget(scroll, 1)

        api_label_key = "transfer.api_keys.import_label" if is_import else "transfer.api_keys.export_label"
        api_label_default = "Імпортувати API-ключі (конфіденційні дані)" if is_import else "Додати API-ключі до файлу (конфіденційні дані)"
        self.api_keys_checkbox = QCheckBox(tr(api_label_key, api_label_default))
        self.api_keys_checkbox.setChecked(False)
        self.api_keys_checkbox.setEnabled(include_api_keys_available)
        if not include_api_keys_available:
            self.api_keys_checkbox.setToolTip(tr("transfer.api_keys.none", "У цьому файлі немає API-ключів."))
        self.api_keys_checkbox.toggled.connect(self._on_api_keys_toggled)
        layout.addWidget(self.api_keys_checkbox)

        warning = QLabel(
            tr(
                "transfer.api_keys.import_note" if is_import else "transfer.api_keys.export_note",
                "Файл містить конфіденційні API-ключі. Після імпорту програма зможе звертатися до відповідних сервісів. Продовжуй лише якщо довіряєш файлу. Для перенесення ключів також потрібні налаштування цих сервісів."
                if is_import
                else "API-ключі дають доступ до ваших сервісів. Додавай їх у файл лише якщо одержувач має їм довіряти. Для перенесення ключів також потрібні налаштування відповідних онлайн- та AI-сервісів.",
            )
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #FBBF24;")
        make_label_selectable(warning)
        layout.addWidget(warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            tr("transfer.export.button", "Зберегти профіль") if not is_import else tr("transfer.import.button", "Продовжити")
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("transfer.cancel", "Скасувати"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_api_keys_toggled(self, enabled: bool) -> None:
        # Service definitions contain the credentials, so always include them
        # together when the user opts into transferring API keys.
        for key in ("online_services", "ai_services"):
            checkbox = self.category_checks.get(key)
            if checkbox is not None:
                if enabled:
                    checkbox.setChecked(True)
                checkbox.setEnabled(not enabled)

    def selected_categories(self) -> list[str]:
        return [key for key, checkbox in self.category_checks.items() if checkbox.isChecked()]

    @classmethod
    def category_label(cls, key: str) -> str:
        return tr(f"transfer.category.{key}.label", cls.CATEGORY_LABELS.get(key, key))

    def includes_api_keys(self) -> bool:
        return self.api_keys_checkbox.isChecked()
