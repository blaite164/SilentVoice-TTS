"""ui/dialogs/input_and_network.py — Частина модульної системи діалогів SilentVoice TTS."""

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
    QColorDialog,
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
from core.win_api import KeyboardHookManager, parse_hotkey_string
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


def find_hotkey_conflicts(
    hotkey_str: str,
    cfg_data: Dict[str, Any],
    *,
    exclude_key: str = "",
) -> List[str]:
    """Повертає список назв дій/елементів, для яких вже призначена комбінація `hotkey_str`."""
    clean_hk = str(hotkey_str or "").strip()
    if not clean_hk:
        return []
    target_spec = parse_hotkey_string(clean_hk)
    if target_spec is None:
        return []
    target_sig = (target_spec.mods, target_spec.vk, target_spec.is_double)

    def _matches(raw_hk: Any) -> bool:
        s = str(raw_hk or "").strip()
        if not s:
            return False
        other = parse_hotkey_string(s)
        return other is not None and (other.mods, other.vk, other.is_double) == target_sig

    conflicts: List[str] = []
    main_labels = (
        ("hotkey_toggle_input", tr("ui_275", "Почати або завершити набір тексту на екрані:").rstrip(": \u00a0")),
        ("hotkey_conversation_mode", tr("ui_277", "Режим постійного спілкування (Діалог):").rstrip(": \u00a0")),
        ("hotkey_send", tr("ui_279", "Озвучити набраний текст:").rstrip(": \u00a0")),
        ("hotkey_cancel", tr("ui_281", "Скасувати набір (стерти і закрити):").rstrip(": \u00a0")),
        ("hotkey_stop_tts", tr("ui_283", "Миттєво зупинити голос:").rstrip(": \u00a0")),
        ("hotkey_repeat_last", tr("ui_285", "Повторити останню сказану фразу:").rstrip(": \u00a0")),
        ("hotkey_toggle_game_mode", tr("hk.toggle_game_mode", "Увімкнути / вимкнути ігровий режим:").rstrip(": \u00a0")),
        ("hotkey_read_selection", tr("hk.read_selection", "Озвучити виділений текст або буфер обміну:").rstrip(": \u00a0")),
        ("hotkey_ocr_screen", tr("hk.ocr_screen", "Розпізнати текст із ділянки екрана (OCR):").rstrip(": \u00a0")),
        ("hotkey_stop_chat_tts", tr("hk.stop_chat_tts", "Зупинити озвучку чату:").rstrip(": \u00a0")),
        ("hotkey_toggle_chat_tts", tr("hk.toggle_chat_tts", "Призупинити / увімкнути озвучку чату:").rstrip(": \u00a0")),
    )
    for key, label in main_labels:
        if exclude_key == f"config:{key}":
            continue
        if _matches(cfg_data.get(key, "")):
            conflicts.append(label)

    for idx, item in enumerate(cfg_data.get("quick_phrases") or []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id", "") or "").strip()
        if (item_id and exclude_key == f"quick_phrase:{item_id}") or exclude_key == f"quick_phrase_idx:{idx}":
            continue
        if _matches(item.get("hotkey", "")):
            title = str(item.get("title") or item.get("text") or item_id or "...")
            conflicts.append(f"{tr('hk.conflict.quick_phrase', 'Швидка фраза')}: {title}")

    for item in cfg_data.get("voice_presets") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id", "") or "").strip()
        if pid and exclude_key == f"voice_preset:{pid}":
            continue
        if _matches(item.get("hotkey", "")):
            name = str(item.get("name") or pid or "...")
            conflicts.append(f"{tr('hk.conflict.voice_preset', 'Пресет голосу')}: {name}")

    for item in cfg_data.get("reaction_commands") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id", "") or "").strip()
        if cid and exclude_key == f"reaction:{cid}":
            continue
        if _matches(item.get("hotkey", "")):
            cmd_name = str(item.get("command") or item.get("title") or cid or "...")
            conflicts.append(f"{tr('hk.conflict.reaction', 'Звукова команда')}: {cmd_name}")

    return conflicts


class HotkeyCaptureDialog(QDialog):
    """Діалог запису будь-якої клавіші або комбінації."""

    def __init__(
        self,
        hook_manager: KeyboardHookManager,
        current_hotkey: str = "",
        title_label: str = tr("dlg_022", "Призначення клавіші"),
        parent: Optional[QWidget] = None,
        *,
        exclude_key: str = "",
    ) -> None:
        super().__init__(parent)
        self._hook = hook_manager
        self._current_hotkey = str(current_hotkey or "")
        self._exclude_key = str(exclude_key or "")
        self.recorded_hotkey: Optional[str] = None

        self.setWindowTitle(title_label)
        self.setFixedSize(460, 245)
        check_svg = get_check_svg_qss_url()
        self.setStyleSheet(
            DIALOG_STYLESHEET
            + f'QCheckBox::indicator:checked {{ image: url("{check_svg}"); }}'
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        lbl_title = QLabel(f"⌨️ {title_label}")
        lbl_title.setObjectName("dialogTitle")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lbl_title)

        lbl_hint = QLabel(
            tr(
                "dlg_023",
                "Натисніть потрібну клавішу чи комбінацію\n"
                "(напр.: Ctrl+Space, Ctrl+Alt, CapsLock)",
            )
        )
        lbl_hint.setWordWrap(True)
        lbl_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_hint.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        make_label_selectable(lbl_hint)
        lay.addWidget(lbl_hint)

        self.double_tap_chk = QCheckBox(tr("dlg.hk.double_tap", "Подвійне натискання (2x, напр. 2x Shift)"))
        self.double_tap_chk.setCursor(Qt.CursorShape.PointingHandCursor)
        self.double_tap_chk.setToolTip(
            tr("dlg.hk.double_tap_tip", "Натисніть клавішу 1 раз — запишеться подвійне натискання.")
        )
        is_cur_double = str(current_hotkey or "").strip().lower().startswith(("2x ", "2х ", "double"))
        self.double_tap_chk.setChecked(is_cur_double)
        self.double_tap_chk.toggled.connect(self._hook.set_recording_double)
        lay.addWidget(self.double_tap_chk, 0, Qt.AlignmentFlag.AlignCenter)

        self.preview_lbl = QLabel(current_hotkey or tr("dlg_024", "Очікую натискання клавіші..."))
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_lbl.setStyleSheet(
            "background-color: #262C3D; color: #C7D2FE; border: 2px dashed #7C5CFF; "
            "border-radius: 10px; padding: 10px; font-size: 17px; font-weight: 700;"
        )
        lay.addWidget(self.preview_lbl)

        btn_row = QHBoxLayout()
        clear_btn = QPushButton(tr("dlg_025", "Прибрати клавішу"))
        clear_btn.clicked.connect(self._on_clear)
        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

        self._hook_connected = True
        self._hook.hotkey_recorded.connect(self._on_hotkey_captured)
        self._hook.start_recording_hotkey(double_mode=self.double_tap_chk.isChecked())

    def _disconnect_hook(self) -> None:
        self._hook.stop_recording_hotkey()
        if self._hook_connected:
            self._hook_connected = False
            try:
                self._hook.hotkey_recorded.disconnect(self._on_hotkey_captured)
            except Exception:
                pass

    def _on_hotkey_captured(self, hk: str) -> None:
        conflicts = find_hotkey_conflicts(hk, config.data, exclude_key=self._exclude_key)
        if conflicts:
            targets = "\n".join(f"• {c}" for c in conflicts)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(tr("hk.conflict.title", "Конфлікт гарячої клавіші"))
            box.setText(
                tr(
                    "hk.conflict.msg",
                    "Комбінація «{hk}» вже призначена для:\n{targets}\n\nПризначити її все одно?",
                    hk=hk,
                    targets=targets,
                )
            )
            btn_other = box.addButton(
                tr("hk.conflict.choose_other", "Обрати іншу"),
                QMessageBox.ButtonRole.RejectRole,
            )
            btn_assign = box.addButton(
                tr("hk.conflict.assign_anyway", "Призначити все одно"),
                QMessageBox.ButtonRole.AcceptRole,
            )
            box.setDefaultButton(btn_other)
            box.exec()
            if box.clickedButton() is not btn_assign:
                self.preview_lbl.setText(self._current_hotkey or tr("dlg_024", "Очікую натискання клавіші..."))
                self._hook.start_recording_hotkey(double_mode=self.double_tap_chk.isChecked())
                return
        self.recorded_hotkey = hk
        self.preview_lbl.setText(hk)
        self.accept()

    def _on_clear(self) -> None:
        self._hook.stop_recording_hotkey()
        self.recorded_hotkey = ""
        self.accept()

    def closeEvent(self, event) -> None:
        self._disconnect_hook()
        super().closeEvent(event)

    def reject(self) -> None:
        self._disconnect_hook()
        super().reject()

    def accept(self) -> None:
        self._disconnect_hook()
        super().accept()



class QuickPhraseDialog(QDialog):
    """
    Діалог створення або редагування швидкої фрази.
    Має 2 основні кнопки створення звуку:
    1. «📁 Додати файлом» — прикріпити готовий звуковий файл (.wav, .mp3, .ogg, .flac) з ПК.
    2. «🎙️ Записати» — синтезувати введений текст активним голосом програми та зберегти у файл,
       щоб при кожному натисканні фраза відтворювалася миттєво без повторного переозвучування.
    """

    def __init__(
        self,
        hook_manager: KeyboardHookManager,
        phrase_data: Optional[Dict[str, str]] = None,
        parent: Optional[QWidget] = None,
        auto_pick_file: bool = False,
        phrase_index: Optional[int] = None,
    ) -> None:
        super().__init__(parent)
        self._hook = hook_manager
        self._phrase_index = phrase_index
        self._data = dict(
            phrase_data
            or {"title": "", "text": "", "hotkey": "", "emoji": "💬", "audio_file": ""}
        )
        self._initial_audio_file: str = str(self._data.get("audio_file", "")).strip()
        self._session_audio_files: set[str] = set()

        self.setWindowTitle(tr("dlg_027", "Швидка фраза"))
        self.setMinimumWidth(510)
        self.setMaximumWidth(560)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        header = QLabel(tr("dlg_028", "💬 Налаштування швидкої фрази"))
        header.setObjectName("dialogTitle")
        lay.addWidget(header)

        form = QFormLayout()
        form.setSpacing(10)

        top_row = QHBoxLayout()
        self.emoji_edit = QLineEdit(self._data.get("emoji", "💬"))
        self.emoji_edit.setFixedWidth(52)
        self.emoji_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_edit = QLineEdit(self._data.get("title", ""))
        self.title_edit.setPlaceholderText(tr("dlg_029", "Коротка назва кнопки (напр. Привіт)"))
        top_row.addWidget(self.emoji_edit)
        top_row.addWidget(self.title_edit, 1)
        form.addRow(tr("dlg_030", "Іконка і назва:"), top_row)

        self.text_edit = QTextEdit()
        self.text_edit.setPlainText(self._data.get("text", ""))
        self.text_edit.setPlaceholderText(
            tr("dlg_031", "Текст, який програма скаже вголос і запише у файл (щоб не переозвучувати щоразу)...")
        )
        self.text_edit.setFixedHeight(72)
        form.addRow(tr("dlg_032", "Текст озвучки:"), self.text_edit)

        # Блок із 2 кнопками: «📁 Додати файлом» та «🎙️ Записати»
        audio_card = QFrame()
        audio_card.setStyleSheet(
            "QFrame { background-color: #252B3E; border: 1px solid #3B4566; border-radius: 10px; }"
        )
        ac_lay = QVBoxLayout(audio_card)
        ac_lay.setContentsMargins(12, 10, 12, 10)
        ac_lay.setSpacing(8)

        audio_btn_row = QHBoxLayout()
        audio_btn_row.setSpacing(8)

        self.btn_add_file = QPushButton(tr("dlg_033", "📁 Додати файлом"))
        self.btn_add_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_file.setToolTip(tr("dlg_034", "Вибрати готовий аудіофайл (.wav, .mp3, .ogg) з комп'ютера"))
        self.btn_add_file.clicked.connect(self._on_pick_audio_file)
        audio_btn_row.addWidget(self.btn_add_file, 1)

        self.btn_record_tts = QPushButton(tr("dlg_035", "🎙️ Записати"))
        self.btn_record_tts.setObjectName("primaryBtn")
        self.btn_record_tts.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_record_tts.setToolTip(
            tr("dlg_036", "Озвучити введений вище текст вибраним голосом і зберегти у файл, щоб не переозвучувати постійно")
        )
        self.btn_record_tts.clicked.connect(self._on_record_tts_to_file)
        audio_btn_row.addWidget(self.btn_record_tts, 1)

        self.btn_preview_audio = QPushButton(tr("dlg_003", "▶ Прослухати"))
        self.btn_preview_audio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview_audio.clicked.connect(self._on_preview_saved_audio)
        audio_btn_row.addWidget(self.btn_preview_audio)

        ac_lay.addLayout(audio_btn_row)

        audio_status_row = QHBoxLayout()
        audio_status_row.setContentsMargins(0, 0, 0, 0)
        audio_status_row.setSpacing(8)

        self.audio_status_lbl = QLabel()
        self.audio_status_lbl.setWordWrap(True)
        self.audio_status_lbl.setStyleSheet("border: none; background: transparent; font-size: 12px;")
        audio_status_row.addWidget(self.audio_status_lbl, 1)

        self.btn_remove_audio = QPushButton()
        self.btn_remove_audio.setFixedSize(26, 26)
        self.btn_remove_audio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remove_audio.setIcon(QIcon(str(BUNDLE_DIR / "assets" / "delete.svg")))
        self.btn_remove_audio.setIconSize(QSize(15, 15))
        self.btn_remove_audio.setToolTip(tr("dlg.qp.remove_audio_tip", "Видалити прикріплений аудіофайл"))
        self.btn_remove_audio.setStyleSheet(
            "QPushButton { padding: 0px; text-align: center; background-color: #2E354B; "
            "border: 1px solid #414B6B; border-radius: 6px; }"
            "QPushButton:hover { background-color: #4A2736; border-color: #F87171; }"
        )
        self.btn_remove_audio.clicked.connect(self._on_remove_audio_file)
        audio_status_row.addWidget(
            self.btn_remove_audio,
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )

        ac_lay.addLayout(audio_status_row)

        lay.addLayout(form)
        lay.addWidget(audio_card)

        hk_row = QHBoxLayout()
        hk_lbl = QLabel(tr("dlg_038", "Гаряча клавіша:"))
        hk_row.addWidget(hk_lbl)
        self.hk_edit = QLineEdit(self._data.get("hotkey", ""))
        self.hk_edit.setReadOnly(True)
        self.hk_edit.setPlaceholderText(tr("dlg_039", "Не призначено (необов'язково)"))
        hk_btn = QPushButton(tr("dlg_040", "⌨️ Вибрати клавішу"))
        hk_btn.clicked.connect(self._record_hk)
        hk_row.addWidget(self.hk_edit, 1)
        hk_row.addWidget(hk_btn)
        lay.addLayout(hk_row)

        lay.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_b = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_b.clicked.connect(self.reject)
        save_b = QPushButton(tr("dlg_041", "Зберегти"))
        save_b.setObjectName("primaryBtn")
        save_b.clicked.connect(self._on_save)
        btns.addWidget(cancel_b)
        btns.addWidget(save_b)
        lay.addLayout(btns)

        self._refresh_audio_status()
        if auto_pick_file:
            _dlg_ns().QTimer.singleShot(100, self._on_pick_audio_file)

    def _refresh_audio_status(self) -> None:
        af = str(self._data.get("audio_file", "")).strip()
        exists = bool(af and Path(af).exists())
        self.btn_preview_audio.setVisible(exists)
        self.btn_remove_audio.setVisible(exists)
        if exists:
            self.audio_status_lbl.setText(tr("dlg_f_005", "✅ Прикріплено файл: <b>{filename}</b> (відтворюється миттєво з файлу)", filename=Path(af).name))
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-size: 12px;")
        else:
            self.audio_status_lbl.setText(
                tr("dlg_042", "ℹ️ Натисніть «🎙️ Записати», щоб озвучити текст і зберегти його у файл, або «📁 Додати файлом», щоб обрати свій звук.")
            )
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")

    def _on_pick_audio_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            tr("dlg_043", "Оберіть звуковий файл для швидкої фрази"),
            "",
            tr("dlg_044", "Аудіофайли (*.wav *.mp3 *.ogg *.flac);;Усі файли (*.*)"),
        )
        if not file_path:
            return
        src = Path(file_path)
        if not src.exists():
            return
        PHRASES_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        dest = PHRASES_AUDIO_DIR / f"file_{int(time.time() * 1000)}{src.suffix.lower()}"
        try:
            shutil.copy2(src, dest)
            self._data["audio_file"] = str(dest)
            self._session_audio_files.add(str(dest))
            if not self.title_edit.text().strip():
                self.title_edit.setText(src.stem[:24])
            if not self.text_edit.toPlainText().strip():
                self.text_edit.setPlainText(src.stem)
            self._refresh_audio_status()
        except Exception as exc:
            self.audio_status_lbl.setText(tr("dlg_f_006", "⚠️ Не вдалося скопіювати файл: {exc}", exc=exc))
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #F87171; font-size: 12px;")

    def _on_record_tts_to_file(self) -> None:
        text = self.text_edit.toPlainText().strip()
        if not text:
            self.audio_status_lbl.setText(tr("dlg_045", "⚠️ Спочатку напишіть текст у полі «Текст озвучки» вище!"))
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #F87171; font-size: 12px;")
            self.text_edit.setFocus()
            return

        self.btn_record_tts.setEnabled(False)
        self.btn_record_tts.setText(tr("dlg_046", "⏳ Запис у файл..."))
        self.audio_status_lbl.setText(tr("dlg_047", "⏳ Генеруємо голос та записуємо у звуковий файл..."))
        self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #A5B4FC; font-size: 12px;")
        QApplication.processEvents()

        PHRASES_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        dest = PHRASES_AUDIO_DIR / f"recorded_{int(time.time() * 1000)}.wav"
        ok, msg = tts_manager.synthesize_to_file(text, dest)
        self.btn_record_tts.setEnabled(True)
        self.btn_record_tts.setText(tr("dlg_035", "🎙️ Записати"))

        if ok:
            self._data["audio_file"] = msg
            self._session_audio_files.add(str(msg))
            if not self.title_edit.text().strip():
                self.title_edit.setText(text[:22])
            self._refresh_audio_status()
            tts_manager.play_sample_preview(msg, monitor_only=True)
        else:
            self.audio_status_lbl.setText(f"⚠️ {msg}")
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #F87171; font-size: 12px;")

    def _on_remove_audio_file(self) -> None:
        af = str(self._data.get("audio_file", "")).strip()
        try:
            from core.audio_router import audio_router

            audio_router.begin_exclusive_playback()
        except Exception:
            pass
        if af and af in self._session_audio_files and af != self._initial_audio_file:
            try:
                Path(af).unlink(missing_ok=True)
            except OSError:
                pass
            self._session_audio_files.discard(af)
        self._data["audio_file"] = ""
        self._refresh_audio_status()

    def _on_preview_saved_audio(self) -> None:
        af = str(self._data.get("audio_file", "")).strip()
        if af and Path(af).exists():
            tts_manager.play_sample_preview(af, monitor_only=True)

    def _record_hk(self) -> None:
        pid = str(self._data.get("id", "") or "").strip()
        if pid:
            exclude_key = f"quick_phrase:{pid}"
        elif self._phrase_index is not None:
            exclude_key = f"quick_phrase_idx:{self._phrase_index}"
        else:
            exclude_key = ""
        dlg = HotkeyCaptureDialog(
            self._hook,
            self.hk_edit.text(),
            tr("dlg_048", "Клавіша для швидкої фрази"),
            self,
            exclude_key=exclude_key,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.recorded_hotkey is not None:
            self.hk_edit.setText(dlg.recorded_hotkey)

    def _on_save(self) -> None:
        text = self.text_edit.toPlainText().strip()
        af = str(self._data.get("audio_file", "")).strip()
        if not text and not (af and Path(af).exists()):
            self.audio_status_lbl.setText(tr("dlg_049", "⚠️ Введіть текст для запису або додайте звуковий файл!"))
            self.audio_status_lbl.setStyleSheet("border: none; background: transparent; color: #F87171; font-size: 12px;")
            return

        title = self.title_edit.text().strip() or (text[:22] if text else Path(af).stem[:22])
        emoji = self.emoji_edit.text().strip() or "💬"
        self._data["title"] = title
        self._data["text"] = text or title
        self._data["emoji"] = emoji
        self._data["hotkey"] = self.hk_edit.text().strip()
        self.accept()

    def get_result(self) -> Dict[str, str]:
        return self._data



class ProxySettingsDialog(QDialog):
    """
    Просте вікно налаштування додаткових мережевих серверів і дзеркал.
    Створене для простого налаштування мережевого підключення.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg_051", "Мережеве підключення (Проксі та сервери)"))
        self.setMinimumWidth(490)
        self.setMaximumWidth(570)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        hdr = QLabel(tr("dlg_052", "🛡️ Налаштування мережевого підключення"))
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        info_lbl = QLabel(
            tr(
                "dlg_053",
                "Стабільність з’єднання із серверами завантаження може залежати від вашої мережі.<br><br>"
                "• Програма автоматично підбирає доступні дзеркала та додаткові сервери.<br>"
                "• За потреби можна вказати власну адресу SOCKS5 у полі нижче.",
            )
        )
        info_lbl.setWordWrap(True)
        info_lbl.setTextFormat(Qt.TextFormat.RichText)
        info_lbl.setStyleSheet(
            "background-color: #262C3D; border: 1px solid #38415C; border-radius: 10px; "
            "padding: 12px 14px; color: #F1F5F9; font-size: 13px; line-height: 1.45;"
        )
        make_label_selectable(info_lbl)
        lay.addWidget(info_lbl)

        self.chk_bypass = QCheckBox(
            tr("dlg_054", "Автоматично використовувати додаткові сервери, якщо основне з’єднання недоступне")
        )
        self.chk_bypass.setStyleSheet("color: #FFFFFF; font-size: 14px; font-weight: 700; padding: 4px 0px;")
        self.chk_bypass.setChecked(bool(config.get("use_download_bypass", True)))
        lay.addWidget(self.chk_bypass)

        custom_lbl = QLabel(tr("dlg_055", "Власний проксі-сервер (залиште порожнім для автоматичного режиму):"))
        custom_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        lay.addWidget(custom_lbl)

        self.proxy_edit = QLineEdit(str(config.get("custom_proxy_url", "")))
        self.proxy_edit.setPlaceholderText(tr("dlg_056", "Автоматично (або введіть http://ip:port)"))
        lay.addWidget(self.proxy_edit)

        btn_row = QHBoxLayout()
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

    def _on_save(self) -> None:
        config.set("use_download_bypass", self.chk_bypass.isChecked())
        config.set("custom_proxy_url", self.proxy_edit.text().strip())
        self.accept()



class Socks5SettingsDialog(QDialog):
    """Налаштування SOCKS5 і MTProxy для мережевих підключень."""

    test_finished = Signal(str, bool, str)
    socks5_saved = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("proxy.settings.title", "Налаштування проксі"))
        self.setMinimumWidth(570)
        self.setStyleSheet(
            DIALOG_STYLESHEET
            + "QFrame#proxyCard { background-color: #17191D; border: 1px solid #2C2F34; border-radius: 14px; }"
            + "QLabel#proxySectionTitle { font-size: 16px; font-weight: 700; color: #F1F3F5; border: none; }"
            + "QLabel.proxyFieldLabel { color: #AEB2B8; border: none; }"
            + "QLineEdit { background-color: #1B1F2D; color: #FFFFFF; border: 1px solid #3E4766; "
            + "border-radius: 8px; padding: 8px 8px; font-size: 13px; }"
        )
        self.test_finished.connect(self._on_test_finished)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(16)

        self.socks5_card = self._make_card(root, "SOCKS5")
        self._build_socks5_card(self.socks5_card)
        self.mtproxy_card = self._make_card(root, "MTProxy")
        self._build_mtproxy_card(self.mtproxy_card)
        self._update_test_buttons()

    def _make_card(self, parent_layout: QVBoxLayout, title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("proxyCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("proxySectionTitle")
        layout.addWidget(heading)
        parent_layout.addWidget(card)
        return card

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("class", "proxyFieldLabel")
        return label

    def _build_socks5_card(self, card: QFrame) -> None:
        layout = card.layout()
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.socks_host = QLineEdit()
        self.socks_port = QLineEdit()
        self.socks_login = QLineEdit()
        self.socks_login.setPlaceholderText(tr("proxy.settings.optional", "(необов’язково)"))
        self.socks_password = self._secret_field(tr("proxy.settings.optional", "(необов’язково)"))
        for row, left_label, left_edit, right_label, right_edit in (
            (0, tr("proxy.settings.host", "Хост"), self.socks_host, tr("proxy.settings.port", "Порт"), self.socks_port),
            (1, tr("proxy.settings.login", "Логін"), self.socks_login, tr("proxy.settings.password", "Пароль"), self.socks_password),
        ):
            grid.addWidget(self._field_label(left_label), row, 0)
            grid.addWidget(left_edit, row, 1)
            grid.addWidget(self._field_label(right_label), row, 2)
            grid.addWidget(right_edit, row, 3)
        layout.addLayout(grid)
        self.socks_test = self._button(tr("proxy.settings.test", "Тест"))
        self.socks_save = self._button(tr("dlg_041", "Зберегти"), primary=True)
        self.socks_test.clicked.connect(lambda: self._start_test("socks5"))
        self.socks_save.clicked.connect(self._save_socks5)
        for edit in (self.socks_host, self.socks_port, self.socks_login, self.socks_password.edit):
            edit.textChanged.connect(self._update_test_buttons)
        self._add_actions(layout, self.socks_test, self.socks_save)
        self._load_socks5()

    def _build_mtproxy_card(self, card: QFrame) -> None:
        layout = card.layout()
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.mtproxy_host = QLineEdit(str(config.get("mtproxy_host", "")))
        saved_port = int(config.get("mtproxy_port", 8888) or 8888)
        self.mtproxy_port = QLineEdit("" if saved_port == 8888 else str(saved_port))
        grid.addWidget(self._field_label(tr("proxy.settings.host", "Хост")), 0, 0)
        grid.addWidget(self.mtproxy_host, 0, 1)
        grid.addWidget(self._field_label(tr("proxy.settings.port", "Порт")), 0, 2)
        grid.addWidget(self.mtproxy_port, 0, 3)
        self.mtproxy_secret = self._secret_field()
        grid.addWidget(self._field_label(tr("proxy.settings.key", "Ключ")), 1, 0)
        grid.addWidget(self.mtproxy_secret, 1, 1, 1, 3)
        self.mtproxy_dc = _SettingsComboBox()
        self.mtproxy_dc.addItem(tr("proxy.settings.auto", "Авто"), 0)
        for dc_id in range(1, 6):
            self.mtproxy_dc.addItem(str(dc_id), dc_id)
        saved_dc = int(config.get("mtproxy_dc_id", 0) or 0)
        self.mtproxy_dc.setCurrentIndex(max(0, self.mtproxy_dc.findData(saved_dc)))
        self.mtproxy_dc.setFixedHeight(self.socks_host.sizeHint().height())
        self.mtproxy_dc.setFixedWidth(196)
        grid.addWidget(self._field_label("DC ID"), 2, 0)
        grid.addWidget(self.mtproxy_dc, 2, 1)
        layout.addLayout(grid)
        self.mtproxy_test = self._button(tr("proxy.settings.test", "Тест"))
        self.mtproxy_save = self._button(tr("dlg_041", "Зберегти"), primary=True)
        self.mtproxy_test.clicked.connect(lambda: self._start_test("mtproxy"))
        self.mtproxy_save.clicked.connect(self._save_mtproxy)
        for edit in (self.mtproxy_host, self.mtproxy_port, self.mtproxy_secret.edit):
            edit.textChanged.connect(self._update_test_buttons)
        self._add_actions(layout, self.mtproxy_test, self.mtproxy_save)
        self.mtproxy_secret.edit.setText(str(config.get("mtproxy_secret", "")))
        self._update_test_buttons()

    def _secret_field(self, placeholder: str = "") -> _SecretField:
        return _SecretField(placeholder)

    @staticmethod
    def _button(text: str, primary: bool = False) -> QPushButton:
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if primary:
            button.setObjectName("primaryBtn")
        return button

    @staticmethod
    def _add_actions(layout: QVBoxLayout, test: QPushButton, save: QPushButton) -> None:
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(test)
        row.addWidget(save)
        layout.addLayout(row)

    def _load_socks5(self) -> None:
        raw = str(config.get("socks5_proxy_url", "")).strip()
        if not raw:
            return
        try:
            parsed = urlsplit(raw if "://" in raw else f"socks5://{raw}")
            self.socks_host.setText(parsed.hostname or "")
            self.socks_port.setText(str(parsed.port or ""))
            self.socks_login.setText(unquote(parsed.username or ""))
            self.socks_password.edit.setText(unquote(parsed.password or ""))
        except Exception:
            self.socks_host.setText(raw)
        self._update_test_buttons()

    def _update_test_buttons(self, *_args: Any) -> None:
        self.socks_test.setEnabled(bool(
            self.socks_host.text().strip() or self.socks_port.text().strip()
            or self.socks_login.text().strip() or self.socks_password.edit.text()
        ))
        self.mtproxy_test.setEnabled(bool(
            self.mtproxy_host.text().strip() or self.mtproxy_secret.edit.text()
        ))

    def _socks5_url(self) -> str:
        host = self.socks_host.text().strip()
        if not host:
            return ""
        port = self.socks_port.text().strip() or "1080"
        host_part = f"[{host}]" if ":" in host and not host.startswith("[") else host
        auth = ""
        username = self.socks_login.text().strip()
        password = self.socks_password.edit.text()
        if username:
            auth = quote(username, safe="")
            if password:
                auth += ":" + quote(password, safe="")
            auth += "@"
        return f"socks5://{auth}{host_part}:{port}"

    def _save_socks5(self) -> None:
        port_text = self.socks_port.text().strip()
        if port_text and (not port_text.isdigit() or not 1 <= int(port_text) <= 65535):
            QMessageBox.warning(self, "SOCKS5", tr("proxy.settings.port_invalid", "Порт має бути від 1 до 65535."))
            return
        config.set("socks5_proxy_url", self._socks5_url())
        from core.proxy_helper import invalidate_socks5_cache
        invalidate_socks5_cache()
        self.socks5_saved.emit()
        QMessageBox.information(self, "SOCKS5", tr("proxy.settings.saved", "Налаштування збережено."))

    def _save_mtproxy(self) -> None:
        host = self.mtproxy_host.text().strip()
        port_text = self.mtproxy_port.text().strip() or "8888"
        secret = self.mtproxy_secret.edit.text().strip()
        if host and (not port_text.isdigit() or not 1 <= int(port_text) <= 65535):
            QMessageBox.warning(self, "MTProxy", tr("proxy.settings.port_invalid", "Порт має бути від 1 до 65535."))
            return
        if secret and (len(secret) < 24 or (len(secret) >= 32 and len(secret) % 2)):
            QMessageBox.warning(self, "MTProxy", tr("proxy.settings.secret_invalid", "Неправильний формат ключа MTProxy."))
            return
        config.set("mtproxy_host", host)
        config.set("mtproxy_port", int(port_text))
        config.set("mtproxy_secret", secret)
        config.set("mtproxy_dc_id", int(self.mtproxy_dc.currentData() or 0))
        QMessageBox.information(self, "MTProxy", tr("proxy.settings.saved", "Налаштування збережено."))

    def _start_test(self, mode: str) -> None:
        button = self.socks_test if mode == "socks5" else self.mtproxy_test
        button.setEnabled(False)
        button.setText(tr("proxy.settings.testing", "Тестування…"))
        if mode == "socks5":
            host = self.socks_host.text().strip()
            port = self.socks_port.text().strip() or "1080"
            url = self._socks5_url()
            if not host or not port.isdigit() or not 1 <= int(port) <= 65535:
                self.test_finished.emit(mode, False, tr("proxy.settings.host_port_required", "Вкажіть хост і коректний порт."))
                return
            worker = lambda: self._test_socks5(url)
        else:
            host = self.mtproxy_host.text().strip()
            port = self.mtproxy_port.text().strip() or "8888"
            secret = self.mtproxy_secret.edit.text().strip()
            if not host or not port.isdigit() or not 1 <= int(port) <= 65535 or not secret:
                self.test_finished.emit(mode, False, tr("proxy.settings.mtproxy_required", "Вкажіть хост, порт і ключ MTProxy."))
                return
            worker = lambda: self._test_mtproxy(host, int(port), secret)
        threading.Thread(target=lambda: self.test_finished.emit(mode, *worker()), daemon=True).start()

    @staticmethod
    def _test_socks5(url: str) -> tuple[bool, str]:
        try:
            from core.proxy_helper import _probe_socks5
            ok = _probe_socks5(url, timeout=(2.0, 3.0))
            return ok, "" if ok else tr("proxy.settings.test_failed", "З’єднання не вдалося.")
        except Exception as exc:
            return False, str(exc)

    @staticmethod
    def _test_mtproxy(host: str, port: int, secret: str) -> tuple[bool, str]:
        if len(secret) < 24 or (len(secret) >= 32 and len(secret) % 2):
            return False, tr("proxy.settings.secret_invalid", "Неправильний формат ключа MTProxy.")
        try:
            with socket.create_connection((host, port), timeout=4.0):
                return True, ""
        except Exception as exc:
            return False, str(exc)

    def _on_test_finished(self, mode: str, success: bool, details: str) -> None:
        button = self.socks_test if mode == "socks5" else self.mtproxy_test
        button.setEnabled(True)
        button.setText(tr("proxy.settings.test", "Тест"))
        title = "SOCKS5" if mode == "socks5" else "MTProxy"
        message = (
            tr("proxy.settings.test_success", "З’єднання успішне.")
            if success
            else details or tr("proxy.settings.test_failed", "З’єднання не вдалося.")
        )
        (QMessageBox.information if success else QMessageBox.warning)(self, title, message)


class OcrAppearanceDialog(QDialog):
    """Вікно налаштування оформлення, прозорості, кольорів і позиції вікна OCR."""

    DEFAULT_COLOR_VALUES: Dict[str, str] = {
        "ocr_window_text_color": "#FFFFFF",
        "ocr_window_bg_color": "#13151F",
        "ocr_window_border_color": "#7C5CFF",
    }

    def __init__(self, ocr_window: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._ocr_window = ocr_window
        self._preview_timer: Optional[QTimer] = None
        self._signal_connected = False

        self.setWindowTitle(tr("ocr.appearance.title", "🎨 Оформлення вікна OCR"))
        self.setModal(False)
        self.setMinimumWidth(620)
        check_svg = get_check_svg_qss_url()
        self.setStyleSheet(
            DIALOG_STYLESHEET
            + f'QCheckBox::indicator:checked {{ image: url("{check_svg}"); }}'
            + """
            QSlider::groove:horizontal {
                height: 6px;
                background: #1B1F2D;
                border-radius: 3px;
            }
            QSlider::sub-page:horizontal {
                background: #635BFF;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #FFFFFF;
                border: 2px solid #635BFF;
                width: 15px;
                height: 15px;
                margin: -5px 0;
                border-radius: 8px;
            }
            """
        )

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(18, 16, 18, 16)
        root_lay.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.addStretch(1)
        self.preview_btn = QPushButton(tr("ui_303", "👁 Показати приклад"))
        self.preview_btn.setObjectName("primaryBtn")
        self.preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_btn.clicked.connect(self._on_preview_clicked)
        top_row.addWidget(self.preview_btn)
        root_lay.addLayout(top_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        grid.addWidget(QLabel(tr("ui_310", "Розмір букв:")), 0, 0)
        self.font_slider = self._make_slider_row(
            grid, 0, 1, 10, 36, int(config.get("ocr_window_font_size", 18)), " px", self._on_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_311", "Яскравість (непрозорість) тексту:")), 1, 0)
        self.txt_op_slider = self._make_slider_row(
            grid, 1, 1, 0, 100, int(config.get("ocr_window_text_opacity", 100)), " %", self._on_setting_changed
        )

        grid.addWidget(QLabel(tr("ocr.appearance.bg_opacity", "Непрозорість фону:")), 2, 0)
        self.bg_op_slider = self._make_slider_row(
            grid, 2, 1, 0, 100, int(config.get("ocr_window_bg_opacity", 78)), " %", self._on_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_315", "Позиція вліво / вправо (X):")), 3, 0)
        self.x_slider = self._make_slider_row(
            grid, 3, 1, -1000, 1000, int(config.get("ocr_window_x_offset", 0)), " px", self._on_setting_changed
        )

        grid.addWidget(QLabel(tr("ui_316", "Висота від низу екрана (Y):")), 4, 0)
        self.y_slider = self._make_slider_row(
            grid, 4, 1, 5, 1000, int(config.get("ocr_window_y_offset", 140)), " px", self._on_setting_changed
        )

        grid.addWidget(QLabel(tr("overlay.elements_opacity", "Прозорість вікна (крім фону):")), 5, 0)
        self.el_op_slider = self._make_slider_row(
            grid, 5, 1, 15, 100, int(config.get("ocr_window_elements_opacity", 30)), " %", self._on_setting_changed
        )

        root_lay.addLayout(grid)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)
        self.btn_text_col = QPushButton(tr("ui_317", "🎨 Колір тексту"))
        self.btn_text_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_text_col.clicked.connect(lambda: self._pick_color("ocr_window_text_color"))
        bottom_row.addWidget(self.btn_text_col)

        self.btn_bg_col = QPushButton(tr("ui_318", "🎨 Колір плашки"))
        self.btn_bg_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bg_col.clicked.connect(lambda: self._pick_color("ocr_window_bg_color"))
        bottom_row.addWidget(self.btn_bg_col)

        self.btn_border_col = QPushButton(tr("ui_319", "🎨 Колір рамки"))
        self.btn_border_col.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_border_col.clicked.connect(lambda: self._pick_color("ocr_window_border_color"))
        bottom_row.addWidget(self.btn_border_col)

        bottom_row.addStretch(1)

        self.reset_btn = QPushButton(tr("ui_320", "↺ Скинути до стандартних"))
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._on_reset_defaults)
        bottom_row.addWidget(self.reset_btn)

        root_lay.addLayout(bottom_row)

        if self._ocr_window is not None and hasattr(self._ocr_window, "position_changed"):
            self._ocr_window.position_changed.connect(self._on_ocr_window_dragged)
            self._signal_connected = True

    def _make_slider_row(
        self,
        grid: QGridLayout,
        row: int,
        col: int,
        min_v: int,
        max_v: int,
        val: int,
        suffix: str,
        callback: Callable[[], None],
    ) -> QSlider:
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(min_v, max_v)
        slider.setSingleStep(1)
        slider.setPageStep(1)
        slider.setValue(max(min_v, min(max_v, int(val))))
        val_lbl = QLabel(f"{slider.value()}{suffix}")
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

    def _on_preview_clicked(self) -> None:
        if self._ocr_window is not None:
            self._ocr_window.show_ocr_preview()

    def _on_ocr_window_dragged(self, x_off: int, y_off: int) -> None:
        self._set_slider_silently(self.x_slider, int(x_off))
        self._set_slider_silently(self.y_slider, int(y_off))

    def _on_setting_changed(self) -> None:
        config.update(
            {
                "ocr_window_font_size": int(self.font_slider.value()),
                "ocr_window_text_opacity": int(self.txt_op_slider.value()),
                "ocr_window_bg_opacity": int(self.bg_op_slider.value()),
                "ocr_window_x_offset": int(self.x_slider.value()),
                "ocr_window_y_offset": int(self.y_slider.value()),
                "ocr_window_elements_opacity": int(self.el_op_slider.value()),
            },
            auto_save=False,
        )
        config.schedule_save()

        is_dragging = any(
            s.isSliderDown()
            for s in (
                self.font_slider,
                self.txt_op_slider,
                self.bg_op_slider,
                self.x_slider,
                self.y_slider,
                self.el_op_slider,
            )
        )
        if is_dragging:
            if self._preview_timer is None:
                self._preview_timer = QTimer(self)
                self._preview_timer.setSingleShot(True)
                self._preview_timer.setInterval(16)
                self._preview_timer.timeout.connect(self._apply_live_preview)
            if not self._preview_timer.isActive():
                self._preview_timer.start()
            return

        if self._preview_timer is not None and self._preview_timer.isActive():
            self._preview_timer.stop()
        self._apply_live_preview()

    def _apply_live_preview(self) -> None:
        w = self._ocr_window
        if w is None:
            return
        if not w.isVisible():
            w.show_ocr_preview()
            return
        w.apply_theme_from_config()
        w.sync_draggable_cursor()
        if not getattr(w, "_ocr_has_user_resize", False) and w._get_saved_ocr_custom_size() is None:
            tw, th = w._calc_ocr_size_for_text(w.input_edit.text())
            w._resize_without_persisting(tw, th)
        w.reposition_only()

    def _pick_color(self, config_key: str) -> None:
        default_hex = self.DEFAULT_COLOR_VALUES.get(config_key, "#FFFFFF")
        cur = QColor(str(config.get(config_key, default_hex)))
        dlg = QColorDialog(cur, self)
        dlg.setWindowTitle(tr("ui_326", "Оберіть колір"))
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        try:
            from ui.main_window.widgets import _modernize_child_spinboxes

            _modernize_child_spinboxes(dlg)
        except Exception:
            pass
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
                self._apply_live_preview()

    def _ask_reset_with_colors(self) -> Optional[bool]:
        has_custom = any(
            str(config.get(k, d)).strip().upper() != d.upper()
            for k, d in self.DEFAULT_COLOR_VALUES.items()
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
        box.addButton(tr("ui.cancel_btn", "Скасувати"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_keep)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_all:
            return True
        if clicked == btn_keep:
            return False
        return None

    def _on_reset_defaults(self) -> None:
        reset_colors = self._ask_reset_with_colors()
        if reset_colors is None:
            return
        upd: Dict[str, Any] = {
            "ocr_window_font_size": 18,
            "ocr_window_text_opacity": 100,
            "ocr_window_bg_opacity": 78,
            "ocr_window_elements_opacity": 30,
            "ocr_window_x_offset": 0,
            "ocr_window_y_offset": 140,
            "ocr_window_screen_name": "",
            "ocr_window_width": 0,
            "ocr_window_height": 0,
        }
        if reset_colors:
            upd.update(self.DEFAULT_COLOR_VALUES)
        config.update(upd)

        self._set_slider_silently(self.font_slider, 18)
        self._set_slider_silently(self.txt_op_slider, 100)
        self._set_slider_silently(self.bg_op_slider, 78)
        self._set_slider_silently(self.x_slider, 0)
        self._set_slider_silently(self.y_slider, 140)
        self._set_slider_silently(self.el_op_slider, 30)

        if self._ocr_window is not None:
            self._ocr_window._ocr_has_user_resize = False
            self._apply_live_preview()

    def _disconnect_ocr_signals(self) -> None:
        if self._preview_timer is not None and self._preview_timer.isActive():
            self._preview_timer.stop()
        if not self._signal_connected:
            return
        self._signal_connected = False
        if self._ocr_window is not None and hasattr(self._ocr_window, "position_changed"):
            try:
                self._ocr_window.position_changed.disconnect(self._on_ocr_window_dragged)
            except (TypeError, RuntimeError):
                pass

    def done(self, result: int) -> None:
        self._disconnect_ocr_signals()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._disconnect_ocr_signals()
        super().closeEvent(event)
