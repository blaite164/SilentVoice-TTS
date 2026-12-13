"""ui/dialogs/system_dialogs.py — Частина модульної системи діалогів SilentVoice TTS."""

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
    QTextBrowser,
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
    open_in_explorer,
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
    _dlg_ns,
)


class AppUpdateDialog(QDialog):
    """Вікно перевірки та встановлення оновлень SilentVoice TTS (GitHub / GitLab Releases)."""

    check_finished = Signal(object, bool, str)
    download_progress = Signal(int, float, float)
    download_finished = Signal(str, str)
    notes_localized = Signal(int, str)

    def __init__(
        self,
        initial_release: Optional[Any] = None,
        on_quit_for_install: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        from core.updater import APP_VERSION, DEFAULT_GITHUB_REPO, DEFAULT_GITLAB_REPO

        self._release = initial_release
        self._on_quit_for_install = on_quit_for_install
        self._cancel_event = threading.Event()
        self._downloading = False
        self._launching = False
        self._checking = False
        self._downloaded_path: Optional[Path] = None
        self._notes_req_id = 0
        self._raw_notes = ""
        self._translated_notes = ""
        self._showing_original = False
        self._expanded_details: set[int] = set()
        self._current_notes_md = ""

        self.setWindowTitle(tr("update.dlg.title", "Оновлення SilentVoice TTS"))
        self.setMinimumWidth(720)
        self.setMinimumHeight(480)
        self.resize(780, 560)
        self.setStyleSheet(DIALOG_STYLESHEET)

        self.check_finished.connect(self._on_check_finished)
        self.download_progress.connect(self._on_download_progress)
        self.download_finished.connect(self._on_download_finished)
        self.notes_localized.connect(self._on_notes_localized)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        hdr = QLabel(f"🔄 {tr('update.dlg.title', 'Оновлення SilentVoice TTS')}")
        hdr.setObjectName("dialogTitle")
        lay.addWidget(hdr)

        ver_lbl = QLabel(tr("update.current_version", "Поточна версія: <b>v{version}</b>", version=APP_VERSION))
        ver_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
        lay.addWidget(ver_lbl)

        # Поле адреси репозиторію (зручно вставити свій GitHub або GitLab)
        repo_row = QHBoxLayout()
        repo_row.setSpacing(8)
        repo_lbl = QLabel(tr("update.dlg.repo_label", "Репозиторій (GitHub / GitLab):"))
        repo_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        repo_row.addWidget(repo_lbl)

        saved_repo = str(config.get("update_repo_url", "") or DEFAULT_GITHUB_REPO or DEFAULT_GITLAB_REPO).strip()
        self.repo_edit = QLineEdit(saved_repo)
        self.repo_edit.setPlaceholderText(
            tr(
                "update.dlg.repo_placeholder",
                "https://github.com/owner/SilentVoice or https://gitlab.com/owner/SilentVoice",
            )
        )
        self.repo_edit.editingFinished.connect(self._save_repo_url)
        repo_row.addWidget(self.repo_edit, 1)

        self.check_btn = QPushButton(tr("update.check_btn", "🔄 Перевірити оновлення"))
        self.check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.check_btn.clicked.connect(self.start_check)
        repo_row.addWidget(self.check_btn)
        lay.addLayout(repo_row)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.status_lbl.setStyleSheet("font-size: 13.5px; color: #E2E8F0; padding: 4px 0;")
        make_label_selectable(self.status_lbl)
        lay.addWidget(self.status_lbl)

        self.notes_translation_status = QLabel(
            tr("update.dlg.translating_notes", "⏳ Перекладаємо опис оновлення…")
        )
        self.notes_translation_status.setStyleSheet(
            "QLabel { color: #FFE08A; background-color: #3A2D12; border: 1px solid #8C6925; "
            "border-radius: 8px; font-size: 13px; font-weight: 700; padding: 7px 10px; }"
        )
        self.notes_translation_status.setVisible(False)
        lay.addWidget(self.notes_translation_status)

        self.notes_edit = QTextBrowser()
        self.notes_edit.setReadOnly(True)
        self.notes_edit.setOpenExternalLinks(False)
        self.notes_edit.setOpenLinks(False)
        self.notes_edit.anchorClicked.connect(self._on_notes_link_clicked)
        self.notes_edit.setMinimumHeight(260)
        self.notes_edit.setStyleSheet(
            "QTextBrowser { background-color: #181D2E; color: #E2E8F0; "
            "border: 1px solid #303A56; border-radius: 10px; padding: 10px 14px; font-size: 13.5px; }"
        )
        self.notes_edit.setPlaceholderText(
            tr(
                "update.dlg.notes_placeholder",
                "Тут з'явиться список змін (Release Notes) після перевірки релізу.",
            )
        )
        lay.addWidget(self.notes_edit, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(18)
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background: #141826; border: 1px solid #353E5C; border-radius: 8px; "
            "color: #F8FAFC; font-size: 11px; text-align: center; }"
            "QProgressBar::chunk { background: #635BFF; border-radius: 7px; }"
        )
        lay.addWidget(self.progress_bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.open_page_btn = QPushButton(tr("update.dlg.open_page_btn", "🌐 Відкрити сторінку релізу"))
        self.open_page_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_page_btn.setVisible(False)
        self.open_page_btn.clicked.connect(self._open_release_page)
        btn_row.addWidget(self.open_page_btn)

        self.toggle_notes_lang_btn = QPushButton(tr("update.dlg.show_original_btn", "🌐 Показати оригінал"))
        self.toggle_notes_lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_notes_lang_btn.setVisible(False)
        self.toggle_notes_lang_btn.clicked.connect(self._toggle_notes_original)
        btn_row.addWidget(self.toggle_notes_lang_btn)

        btn_row.addStretch(1)

        self.install_btn = QPushButton(tr("update.dlg.install_btn", "⚡ Оновити зараз (1 клік)"))
        self.install_btn.setObjectName("successBtn")
        self.install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_btn.setVisible(False)
        self.install_btn.clicked.connect(self._start_download_and_install)
        btn_row.addWidget(self.install_btn)

        self.close_btn = QPushButton(tr("dlg_005", "Закрити"))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.close_btn)
        lay.addLayout(btn_row)

        if self._release is not None:
            self._apply_release_ui(self._release, True)
        else:
            from core.updater import has_configured_update_sources

            if has_configured_update_sources() or self.repo_edit.text().strip():
                _dlg_ns().QTimer.singleShot(80, self.start_check)
            else:
                self.status_lbl.setText(
                    tr(
                        "update.err.not_configured",
                        "Адресу репозиторію GitHub або GitLab ще не вказано.",
                    )
                )

    def _save_repo_url(self) -> None:
        config.set("update_repo_url", self.repo_edit.text().strip())

    def start_check(self) -> None:
        if self._checking or self._downloading:
            return
        self._save_repo_url()
        custom_repo = self.repo_edit.text().strip()
        self._checking = True
        self._downloaded_path = None
        self.check_btn.setEnabled(False)
        self.install_btn.setVisible(False)
        self.open_page_btn.setVisible(False)
        self.toggle_notes_lang_btn.setVisible(False)
        self.status_lbl.setStyleSheet("font-size: 13.5px; color: #A5B4FC; padding: 4px 0;")
        self.status_lbl.setText(tr("update.dlg.checking", "⏳ Перевірка наявності оновлень..."))

        def _worker() -> None:
            from core.updater import check_for_updates

            try:
                rel, is_newer = check_for_updates(custom_source=custom_repo)
                self.check_finished.emit(rel, is_newer, "")
            except Exception as exc:
                self.check_finished.emit(None, False, str(exc))

        threading.Thread(target=_worker, daemon=True, name="UpdateChecker").start()

    def _on_check_finished(self, release: object, is_newer: bool, err: str) -> None:
        self._checking = False
        self.check_btn.setEnabled(True)
        if err:
            self.status_lbl.setStyleSheet("font-size: 13.5px; color: #FCA5A5; padding: 4px 0;")
            self.status_lbl.setText(f"⚠️ {err}")
            return
        self._release = release
        self._apply_release_ui(release, is_newer)

    def _set_notes_markdown(self, text: str, *, reset_details: bool = True) -> None:
        from core.updater import render_release_notes_html

        cleaned = str(text or "").strip()
        self._current_notes_md = cleaned
        if reset_details:
            self._expanded_details.clear()
        vbar = self.notes_edit.verticalScrollBar()
        scroll_pos = vbar.value() if (not reset_details and vbar is not None) else 0
        if not cleaned:
            self.notes_edit.setPlainText(
                tr("update.dlg.no_notes", "Опис змін для цього релізу не вказано.")
            )
            return
        try:
            rendered = render_release_notes_html(
                cleaned,
                expanded_details=self._expanded_details,
            )
            self.notes_edit.setHtml(rendered)
            if vbar is not None and not reset_details:
                vbar.setValue(min(scroll_pos, vbar.maximum()))
        except Exception:
            self.notes_edit.setPlainText(cleaned)

    def _on_notes_link_clicked(self, url: QUrl) -> None:
        href = url.toString().strip()
        if href.startswith("toggle-details:"):
            try:
                idx = int(href.split(":", 1)[1])
            except ValueError:
                return
            if idx in self._expanded_details:
                self._expanded_details.discard(idx)
            else:
                self._expanded_details.add(idx)
            self._set_notes_markdown(self._current_notes_md, reset_details=False)
            return
        if href.startswith(("http://", "https://")):
            confirm_and_open_external_url(self, href)

    def _update_notes_toggle_btn(self) -> None:
        has_diff = bool(
            self._raw_notes.strip()
            and self._translated_notes.strip()
            and self._translated_notes.strip() != self._raw_notes.strip()
        )
        self.toggle_notes_lang_btn.setVisible(has_diff)
        if not has_diff:
            return
        if self._showing_original:
            self.toggle_notes_lang_btn.setText(tr("update.dlg.translate_btn", "🌐 Перекласти"))
        else:
            self.toggle_notes_lang_btn.setText(tr("update.dlg.show_original_btn", "🌐 Показати оригінал"))

    def _toggle_notes_original(self) -> None:
        if not self._raw_notes.strip():
            return
        self._showing_original = not self._showing_original
        if self._showing_original:
            self._set_notes_markdown(self._raw_notes, reset_details=False)
        else:
            self._set_notes_markdown(self._translated_notes or self._raw_notes, reset_details=False)
        self._update_notes_toggle_btn()

    def _on_notes_localized(self, req_id: int, localized_text: str) -> None:
        if req_id != self._notes_req_id:
            return
        self.notes_translation_status.setVisible(False)
        candidate = str(localized_text or "").strip()
        if candidate and candidate != self._translated_notes.strip():
            self._translated_notes = candidate
            if not self._showing_original:
                self._set_notes_markdown(self._translated_notes, reset_details=False)
            self._update_notes_toggle_btn()

    def _apply_release_ui(self, release: Any, is_newer: bool) -> None:
        from core.updater import APP_VERSION, extract_release_notes_section, localize_release_notes

        if release is None:
            return
        notes = str(getattr(release, "notes", "") or "").strip()
        self._notes_req_id += 1
        req_id = self._notes_req_id
        ui_lang = get_ui_language()
        self._raw_notes = notes
        self._translated_notes = ""
        self._showing_original = False
        self.notes_translation_status.setVisible(False)

        if not notes:
            self._set_notes_markdown("", reset_details=True)
            self._update_notes_toggle_btn()
        else:
            preview_notes, already_localized = extract_release_notes_section(notes, ui_lang)
            self._translated_notes = preview_notes.strip()
            self._set_notes_markdown(preview_notes, reset_details=True)
            self._update_notes_toggle_btn()
            if not already_localized:
                self.notes_translation_status.setVisible(True)

                def _translate_worker() -> None:
                    translated = ""
                    try:
                        translated = localize_release_notes(notes, target_lang=ui_lang)
                    except Exception:
                        pass
                    self.notes_localized.emit(req_id, translated)

                threading.Thread(
                    target=_translate_worker,
                    daemon=True,
                    name="UpdateNotesTranslator",
                ).start()

        html_url = str(getattr(release, "html_url", "") or "").strip()
        self.open_page_btn.setVisible(bool(html_url))

        if is_newer:
            self.status_lbl.setStyleSheet("font-size: 13.5px; color: #4ADE80; padding: 4px 0;")
            self.status_lbl.setText(
                tr(
                    "update.dlg.available",
                    "🎉 Доступна нова версія: <b>v{new_ver}</b> (зараз: v{cur_ver}, джерело: {source})",
                    new_ver=release.version,
                    cur_ver=APP_VERSION,
                    source=release.source,
                )
            )
            self.install_btn.setVisible(bool(getattr(release, "installer_url", "")))
            self.install_btn.setEnabled(True)
        else:
            self.status_lbl.setStyleSheet("font-size: 13.5px; color: #38BDF8; padding: 4px 0;")
            self.status_lbl.setText(
                tr(
                    "update.dlg.up_to_date",
                    "✅ У вас встановлена найновіша версія програми (v{version}).",
                    version=APP_VERSION,
                )
            )
            self.install_btn.setVisible(False)

    def _open_release_page(self) -> None:
        url = str(getattr(self._release, "html_url", "") or "").strip()
        if url:
            confirm_and_open_external_url(self, url)

    def _start_download_and_install(self) -> None:
        if self._release is None or self._downloading or self._launching:
            return
        # Якщо інсталятор уже завантажено у цій сесії (наприклад, користувач скасував UAC) — запускаємо одразу
        if self._downloaded_path is not None and self._downloaded_path.is_file():
            self._launch_downloaded_installer(self._downloaded_path)
            return

        self._downloading = True
        self._cancel_event.clear()
        self.install_btn.setEnabled(False)
        self.check_btn.setEnabled(False)
        self.repo_edit.setEnabled(False)
        self.close_btn.setText(tr("ui.cancel_btn", "Скасувати"))
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.status_lbl.setStyleSheet("font-size: 13.5px; color: #A5B4FC; padding: 4px 0;")
        self.status_lbl.setText(
            tr(
                "update.dlg.connecting",
                "⏳ Підключення до сервера та початок завантаження оновлення...",
            )
        )

        rel = self._release

        def _worker() -> None:
            from core.updater import download_update_installer

            try:
                path = download_update_installer(
                    rel,
                    progress_cb=lambda pct, dl, tot: self.download_progress.emit(pct, dl, tot),
                    cancel_event=self._cancel_event,
                )
                self.download_finished.emit(str(path), "")
            except Exception as exc:
                self.download_finished.emit("", str(exc))

        threading.Thread(target=_worker, daemon=True, name="UpdateDownloader").start()

    def _on_download_progress(self, pct: int, dl_mb: float, tot_mb: float) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setStyleSheet("font-size: 13.5px; color: #E2E8F0; padding: 4px 0;")
        if tot_mb > 0:
            self.status_lbl.setText(
                tr(
                    "update.dlg.downloading",
                    "⬇️ Завантаження інсталятора: {dl:.1f} / {tot:.1f} МБ ({pct}%)",
                    dl=dl_mb,
                    tot=tot_mb,
                    pct=pct,
                )
            )
        else:
            self.status_lbl.setText(
                tr(
                    "update.dlg.downloading_unknown",
                    "⬇️ Завантаження інсталятора: {dl:.1f} МБ...",
                    dl=dl_mb,
                )
            )

    def _on_download_finished(self, file_path: str, err: str) -> None:
        self._downloading = False
        self.check_btn.setEnabled(True)
        self.repo_edit.setEnabled(True)
        self.close_btn.setText(tr("dlg_005", "Закрити"))
        if err:
            self.install_btn.setEnabled(True)
            self.progress_bar.setVisible(False)
            self.status_lbl.setStyleSheet("font-size: 13.5px; color: #FCA5A5; padding: 4px 0;")
            self.status_lbl.setText(f"⚠️ {err}")
            return

        installer_path = Path(file_path)
        self._downloaded_path = installer_path
        self._launch_downloaded_installer(installer_path)

    def _launch_downloaded_installer(self, installer_path: Path) -> None:
        if self._launching:
            return
        from core.updater import launch_update_installer

        self._launching = True
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.install_btn.setEnabled(False)
        self.check_btn.setEnabled(False)
        self.repo_edit.setEnabled(False)
        self.close_btn.setEnabled(False)
        self.status_lbl.setStyleSheet("font-size: 13.5px; color: #4ADE80; padding: 4px 0;")
        self.status_lbl.setText(
            tr(
                "update.dlg.launching_visible",
                "✅ Завантаження завершено! Запускаємо інсталятор — зараз відкриється вікно встановлення, а після завершення SilentVoice перезапуститься сам.",
            )
        )

        target_ver = str(getattr(self._release, "version", "") or "").strip()
        if target_ver:
            config.set("pending_update_target_version", target_ver)

        def _do_launch() -> bool:
            return bool(launch_update_installer(installer_path, silent=True))

        def _on_launch_done(launched: Any, err: str) -> None:
            self._launching = False
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.check_btn.setEnabled(True)
            self.repo_edit.setEnabled(True)
            self.close_btn.setEnabled(True)

            if err:
                config.set("pending_update_target_version", "")
                self.install_btn.setEnabled(True)
                self.status_lbl.setStyleSheet("font-size: 13.5px; color: #FCA5A5; padding: 4px 0;")
                self.status_lbl.setText(f"⚠️ {err}")
                return

            if bool(launched):
                self.accept()
                if self._on_quit_for_install is not None:
                    _dlg_ns().QTimer.singleShot(50, self._on_quit_for_install)
            else:
                config.set("pending_update_target_version", "")
                self.install_btn.setEnabled(True)
                self.status_lbl.setStyleSheet("font-size: 13.5px; color: #FBBF24; padding: 4px 0;")
                self.status_lbl.setText(
                    tr(
                        "update.dlg.uac_cancelled",
                        "⚠️ Запуск інсталятора скасовано (UAC). Файл оновлення вже завантажено — натисніть «Оновити зараз», щоб продовжити встановлення.",
                    )
                )

        run_in_background(self, _do_launch, _on_launch_done)

    def reject(self) -> None:
        if self._launching:
            return
        if self._downloading:
            self._cancel_event.set()
        super().reject()



class FFmpegInstallDialog(QDialog):
    """Вікно-пояснення при увімкненні швидкості / тону (Pitch) або custom-голосу, коли FFmpeg відсутній."""

    def __init__(self, parent: Optional[QWidget] = None, *, voice_is_custom: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ui.ffmpeg.dlg_title", "Потрібен FFmpeg"))
        self.setModal(True)
        self.setMinimumWidth(470)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        title = QLabel(tr("ui.ffmpeg.dlg_header", "🎬 Потрібен FFmpeg для зміни швидкості та тону"))
        title.setObjectName("dialogTitle")
        title.setWordWrap(True)
        lay.addWidget(title)

        body_text = (
            tr(
                "ui.ffmpeg.dlg_body_custom",
                "Ви обрали голос <b>Custom</b>, у якому за замовчуванням увімкнено зміну <b>швидкості</b> та <b>тону (Pitch)</b>.<br><br>"
                "Для чистої обробки голосу без металевих спотворень і артефактів потрібен <b>FFmpeg</b> (~114 МБ).<br>"
                "Без нього використовуватиметься спрощений резервний алгоритм.",
            )
            if voice_is_custom
            else tr(
                "ui.ffmpeg.dlg_body",
                "Ви увімкнули зміну <b>швидкості мовлення</b> або <b>тону голосу (Pitch)</b>.<br><br>"
                "Для чистого звучання без металевих спотворень і артефактів потрібен <b>FFmpeg</b> (~114 МБ).<br>"
                "Без нього використовуватиметься спрощений резервний алгоритм.",
            )
        )
        body = QLabel(body_text)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setStyleSheet("color: #E2E8F0; font-size: 13.5px; line-height: 1.45;")
        make_label_selectable(body)
        lay.addWidget(body)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        lay.addWidget(self.progress_bar)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        self.status_lbl.setVisible(False)
        lay.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        self.cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        self.install_btn = QPushButton(tr("ui.ffmpeg.dlg_install", "⬇️ Встановити"))
        self.install_btn.setProperty("class", "primaryBtn")
        self.install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_btn.clicked.connect(self._on_install_clicked)
        btn_row.addWidget(self.install_btn)
        lay.addLayout(btn_row)

        self._signals_connected = False
        self._connect_signals()

        if tts_manager.is_downloading(FFMPEG_ENGINE_ID):
            pct, msg = tts_manager.get_download_progress(FFMPEG_ENGINE_ID) or (
                1,
                tr("tts.dl.ffmpeg_preparing", "Підготовка до встановлення FFmpeg..."),
            )
            self._show_downloading_state(pct, msg)

    def _connect_signals(self) -> None:
        if self._signals_connected:
            return
        tts_manager.download_progress.connect(self._on_dl_progress)
        tts_manager.download_failed.connect(self._on_dl_failed)
        tts_manager.download_cancelled.connect(self._on_dl_cancelled)
        tts_manager.model_status_changed.connect(self._on_dl_status)
        self._signals_connected = True

    def _disconnect_signals(self) -> None:
        if not self._signals_connected:
            return
        for sig, slot in (
            (tts_manager.download_progress, self._on_dl_progress),
            (tts_manager.download_failed, self._on_dl_failed),
            (tts_manager.download_cancelled, self._on_dl_cancelled),
            (tts_manager.model_status_changed, self._on_dl_status),
        ):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._signals_connected = False

    def _show_downloading_state(self, pct: int, msg: str) -> None:
        self.install_btn.setEnabled(False)
        self.install_btn.setText(tr("ui_173", "⏳ Завантаження..."))
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(pct)
        self.status_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        self.status_lbl.setVisible(True)
        self.status_lbl.setText(msg)

    def _on_install_clicked(self) -> None:
        if _dlg_ns().is_ffmpeg_installed():
            self.accept()
            return
        self._show_downloading_state(1, tr("tts.dl.ffmpeg_preparing", "Підготовка до встановлення FFmpeg..."))
        tts_manager.install_ffmpeg()

    def _on_dl_progress(self, engine_id: str, pct: int, msg: str) -> None:
        if engine_id != FFMPEG_ENGINE_ID:
            return
        self._show_downloading_state(pct, msg)

    def _on_dl_failed(self, engine_id: str, err: str) -> None:
        if engine_id != FFMPEG_ENGINE_ID:
            return
        self.install_btn.setEnabled(True)
        self.install_btn.setText(tr("ui.ffmpeg.dlg_install", "⬇️ Встановити"))
        self.progress_bar.setVisible(False)
        self.status_lbl.setStyleSheet("color: #FCA5A5; font-size: 12.5px;")
        self.status_lbl.setVisible(True)
        self.status_lbl.setText(err)

    def _on_dl_cancelled(self, engine_id: str) -> None:
        if engine_id != FFMPEG_ENGINE_ID:
            return
        self.install_btn.setEnabled(True)
        self.install_btn.setText(tr("ui.ffmpeg.dlg_install", "⬇️ Встановити"))
        self.progress_bar.setVisible(False)
        self.status_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        self.status_lbl.setVisible(True)
        self.status_lbl.setText(tr("tts.dl.cancelled", "Завантаження скасовано"))

    def _on_dl_status(self, engine_id: str, installed: bool) -> None:
        if engine_id == FFMPEG_ENGINE_ID and installed:
            self.accept()

    def done(self, result: int) -> None:
        self._disconnect_signals()
        super().done(result)

    def reject(self) -> None:
        if tts_manager.is_downloading(FFMPEG_ENGINE_ID):
            tts_manager.cancel_download(FFMPEG_ENGINE_ID)
        super().reject()



DONATE_DONATELLO_URL = "https://donatello.to/B1M"



DONATE_KOFI_URL = "https://ko-fi.com/b1m164/tip"



DONATE_CRYPTO_URL = "https://b1m164.notion.site/Donate-via-cryptocurrency-3f6eff284d6780289505cfaa2b43f748"



DONATE_CRYPTO_RU_URL = "https://b1m164.notion.site/Donate-via-cryptocurrency-420eff284d6780d48d2be109f8065016?source=copy_link"



DONATE_TWITCH_URL = "https://www.twitch.tv/B1M_164"



class DonateDialog(QDialog):
    """Вікно підтримки проєкту з вибором способу донату залежно від мови інтерфейсу."""

    def __init__(self, parent: Optional[QWidget] = None, *, ui_lang: Optional[str] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("donate.dlg.title", "Підтримати SilentVoice"))
        self.setModal(True)
        self.setMinimumWidth(460)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lang = str(ui_lang if ui_lang is not None else get_ui_language() or "en").strip().lower()
        self.option_buttons: List[tuple[str, QPushButton]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(12)

        hdr = QLabel(tr("donate.dlg.header", "❤️ Підтримати розробку SilentVoice"))
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        desc = QLabel(
            tr(
                "donate.dlg.desc",
                "SilentVoice — безкоштовний проєкт. Якщо програма допомагає вам спілкуватися, грати чи стрімити, ви можете підтримати її розвиток:",
            )
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #CBD5E1; font-size: 13.5px; line-height: 1.45;")
        make_label_selectable(desc)
        lay.addWidget(desc)

        if lang == "ru":
            options = [
                (
                    tr("donate.opt.crypto_title", "🪙 Криптовалюта"),
                    tr("donate.opt.crypto_desc", "Підтримка в криптовалюті (працює з будь-якої країни)"),
                    DONATE_CRYPTO_RU_URL,
                ),
            ]
        else:
            options = [
                (
                    tr("donate.opt.donatello_title", "💳 Donatello — Банківська картка"),
                    tr("donate.opt.donatello_desc", "Оплата карткою Visa / Mastercard (Україна та міжнародні картки)"),
                    DONATE_DONATELLO_URL,
                ),
                (
                    tr("donate.opt.kofi_title", "☕ Ko-fi — PayPal"),
                    tr("donate.opt.kofi_desc", "Оплата через PayPal (зручно для підтримки з-за кордону)"),
                    DONATE_KOFI_URL,
                ),
                (
                    tr("donate.opt.crypto_title", "🪙 Криптовалюта"),
                    tr("donate.opt.crypto_desc", "Підтримка в криптовалюті (працює з будь-якої країни)"),
                    DONATE_CRYPTO_URL,
                ),
                (
                    tr("donate.opt.twitch_title", "💜 Twitch — Канал автора"),
                    tr("donate.opt.twitch_desc", "Підтримайте підпискою або заходьте на стрім (B1M_164)"),
                    DONATE_TWITCH_URL,
                ),
            ]

        for opt_title, opt_desc, opt_url in options:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #262C40; border: 1px solid #3B4463; border-radius: 10px; }"
            )
            c_lay = QHBoxLayout(card)
            c_lay.setContentsMargins(14, 12, 14, 12)
            c_lay.setSpacing(12)

            txt_col = QVBoxLayout()
            txt_col.setSpacing(3)
            lbl_t = QLabel(opt_title)
            lbl_t.setStyleSheet("color: #F8FAFC; font-size: 14px; font-weight: 700; border: none; background: transparent;")
            lbl_t.setWordWrap(True)
            txt_col.addWidget(lbl_t)

            lbl_d = QLabel(opt_desc)
            lbl_d.setStyleSheet("color: #94A3B8; font-size: 12.5px; border: none; background: transparent;")
            lbl_d.setWordWrap(True)
            txt_col.addWidget(lbl_d)
            c_lay.addLayout(txt_col, 1)

            open_btn = QPushButton(tr("donate.btn.open", "Відкрити →"))
            open_btn.setProperty("class", "primaryBtn")
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.setMinimumWidth(112)
            open_btn.clicked.connect(lambda _checked=False, u=opt_url: self._open_url(u))
            c_lay.addWidget(open_btn)

            lay.addWidget(card)
            self.option_buttons.append((opt_url, open_btn))

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("dlg_005", "Закрити"))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

    def _open_url(self, url: str) -> None:
        if confirm_and_open_external_url(self, url):
            self.accept()



class CrashReportDialog(QDialog):
    """Вікно після серйозного крашу або зависання з пакуванням логів у .zip та переходом на GitHub Issues."""

    def __init__(
        self,
        report_info: Dict[str, Any],
        data_dir: Path,
        crash_log_path: Path,
        logs_dir: Path,
        app_version: str,
        repo_url: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._report_info = dict(report_info or {})
        self._data_dir = Path(data_dir)
        self._crash_log_path = Path(crash_log_path)
        self._logs_dir = Path(logs_dir)
        self._app_version = str(app_version or "")
        self._repo_url = str(repo_url or "")
        self._zip_path: Optional[Path] = None

        kind = str(self._report_info.get("kind", "crash") or "crash")
        is_freeze = kind == "freeze"

        self.setWindowTitle(tr("crash_dlg.win_title", "Звіт про збій — SilentVoice"))
        self.setMinimumWidth(520)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        title_text = (
            tr("crash_dlg.title_freeze", "⚠️ Попередній запуск програми завис")
            if is_freeze
            else tr("crash_dlg.title_crash", "⚠️ Попередній запуск завершився аварійно")
        )
        title_lbl = QLabel(title_text)
        title_lbl.setObjectName("dialogTitle")
        title_lbl.setWordWrap(True)
        lay.addWidget(title_lbl)

        desc_lbl = QLabel(
            tr(
                "crash_dlg.desc",
                "SilentVoice зберіг діагностичні логи останнього збою. Якщо надішлете їх автору на GitHub, це допоможе швидко знайти й виправити проблему.",
            )
        )
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet("color: #CBD5E1; font-size: 13.5px; line-height: 1.45;")
        make_label_selectable(desc_lbl)
        lay.addWidget(desc_lbl)

        summary_card = QFrame()
        summary_card.setStyleSheet(
            "QFrame { background-color: #262C40; border: 1px solid #3B4463; border-radius: 10px; }"
        )
        s_lay = QVBoxLayout(summary_card)
        s_lay.setContentsMargins(14, 10, 14, 10)
        s_lay.setSpacing(6)

        ts_str = str(self._report_info.get("timestamp", "") or "")
        summary_raw = str(self._report_info.get("summary", "") or "").strip()
        meta_parts = []
        if ts_str:
            meta_parts.append(tr("crash_dlg.time", "Час: {time}").format(time=ts_str))
        if self._app_version:
            meta_parts.append(f"v{self._app_version.lstrip('v')}")
        if meta_parts:
            meta_lbl = QLabel(" · ".join(meta_parts))
            meta_lbl.setStyleSheet("color: #94A3B8; font-size: 12px; border: none; background: transparent;")
            s_lay.addWidget(meta_lbl)

        if summary_raw:
            sum_lbl = QLabel(summary_raw[:240])
            sum_lbl.setWordWrap(True)
            sum_lbl.setStyleSheet(
                "color: #F8FAFC; font-family: Consolas, monospace; font-size: 12px; border: none; background: transparent;"
            )
            s_lay.addWidget(sum_lbl)

        lay.addWidget(summary_card)

        privacy_lbl = QLabel(
            tr(
                "crash_dlg.privacy",
                "🔒 Приватність: до архіву додаються лише crash.log, лог тієї сесії та версія ОС. Файл config.json, API-ключі й сесії НЕ включаються, а ім'я користувача Windows маскується.",
            )
        )
        privacy_lbl.setWordWrap(True)
        privacy_lbl.setStyleSheet("color: #94A3B8; font-size: 12px; line-height: 1.4;")
        make_label_selectable(privacy_lbl)
        lay.addWidget(privacy_lbl)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet("color: #4ADE80; font-size: 12.5px; font-weight: 600;")
        self._status_lbl.setVisible(False)
        lay.addWidget(self._status_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.github_btn = QPushButton(tr("crash_dlg.btn_github", "🐛 Відправити на GitHub"))
        self.github_btn.setProperty("class", "primaryBtn")
        self.github_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.github_btn.clicked.connect(self._on_open_github)
        btn_row.addWidget(self.github_btn)

        self.zip_btn = QPushButton(tr("crash_dlg.btn_zip", "📂 Зберегти .zip"))
        self.zip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zip_btn.clicked.connect(self._on_open_zip_only)
        btn_row.addWidget(self.zip_btn)

        btn_row.addStretch(1)

        self.close_btn = QPushButton(tr("dlg_005", "Закрити"))
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.close_btn)

        lay.addLayout(btn_row)

    def _ensure_zip(self) -> Optional[Path]:
        if self._zip_path is not None and self._zip_path.exists():
            return self._zip_path
        try:
            from core.app_logger import build_crash_report_zip

            self._zip_path = build_crash_report_zip(
                data_dir=self._data_dir,
                crash_log_path=self._crash_log_path,
                logs_dir=self._logs_dir,
                report_info=self._report_info,
                app_version=self._app_version,
            )
            return self._zip_path
        except Exception as exc:
            self._status_lbl.setStyleSheet("color: #F87171; font-size: 12.5px; font-weight: 600;")
            self._status_lbl.setText(tr("crash_dlg.err_zip", "Не вдалося створити архів: {err}").format(err=exc))
            self._status_lbl.setVisible(True)
            return None

    def _reveal_in_explorer(self, path: Path) -> None:
        open_in_explorer(path, select_file=True, anchor_widget=self)

    def _on_open_zip_only(self) -> None:
        zp = self._ensure_zip()
        if zp is None:
            return
        self._reveal_in_explorer(zp)
        self._status_lbl.setStyleSheet("color: #4ADE80; font-size: 12.5px; font-weight: 600;")
        self._status_lbl.setText(
            tr("crash_dlg.zip_ready", "✅ Архів готовий: {name} — можете надіслати його автору.").format(name=zp.name)
        )
        self._status_lbl.setVisible(True)

    def _on_open_github(self) -> None:
        from core.app_logger import build_github_issue_url

        zp = self._ensure_zip()
        if zp is None:
            return
        url = build_github_issue_url(
            repo_url=self._repo_url,
            report_info=self._report_info,
            app_version=self._app_version,
            zip_name=zp.name,
        )
        if not confirm_and_open_external_url(self, url):
            return
        self._reveal_in_explorer(zp)
        self._status_lbl.setStyleSheet("color: #4ADE80; font-size: 12.5px; font-weight: 600;")
        self._status_lbl.setText(
            tr(
                "crash_dlg.github_opened",
                "✅ Відкрито GitHub і папку з {name}. Просто перетягніть цей .zip у вікно звіту!",
            ).format(name=zp.name)
        )
        self._status_lbl.setVisible(True)
