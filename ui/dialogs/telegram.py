"""ui/dialogs/telegram.py — Частина модульної системи діалогів SilentVoice TTS."""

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
    confirm_and_open_external_url,
    make_label_selectable,
    _dlg_ns,
)


class TelegramAuthDialog(QDialog):
    """Авторизація в Telegram (QR-код або телефон + API ID/Hash → код → пароль 2FA) для @silero_voice_bot."""

    MAX_QR_AUTO_REFRESH = 3

    def __init__(self, item_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        from core.telegram_silero import load_default_api_credentials

        self._item_id = item_id
        self._busy = False
        self._closed = False
        self._qr_gen_id = 0
        self._qr_auto_retries = 0
        self._qr_remaining_sec = 0
        self._smart_pasting = False

        self.setWindowTitle(tr("tg.auth.title", "Підключення Telegram (@silero_voice_bot)"))
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        max_w = max(360, avail.width() - 32) if avail is not None else 900
        max_h = max(360, avail.height() - 48) if avail is not None else 800
        self.setMinimumSize(min(480, max_w), min(360, max_h))
        self.setMaximumSize(max_w, max_h)
        self.setStyleSheet(DIALOG_STYLESHEET)

        item = next((x for x in config.get("online_items", []) if str(x.get("id")) == item_id), {})
        self._proxy_mode = str(item.get("proxy_mode", "none") or "none").strip().lower()
        self._proxy_url = ""

        saved_item_id = str(item.get("tg_api_id", "") or "").strip()
        saved_item_hash = str(item.get("tg_api_hash", "") or "").strip()
        def_id, def_hash, _def_src = load_default_api_credentials()
        self._has_default_keys = bool(def_id > 0 and def_hash)
        if saved_item_id == str(def_id) and saved_item_hash == def_hash:
            saved_item_id = ""
            saved_item_hash = ""
        self._has_custom_override = bool(saved_item_id and saved_item_hash)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        self.err_lbl = QLabel("")
        self.err_lbl.setWordWrap(True)
        self.err_lbl.setVisible(False)
        self.err_lbl.setStyleSheet(
            "background-color: #450A0A; color: #FCA5A5; border: 1px solid #991B1B; "
            "border-radius: 6px; padding: 8px 10px; font-size: 12.5px;"
        )
        root.addWidget(self.err_lbl)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._scroll.viewport().setObjectName("tgAuthScrollViewport")
        self._scroll.viewport().setStyleSheet("QWidget#tgAuthScrollViewport { background: transparent; }")

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget { background: transparent; }")
        self._scroll.setWidget(self.stack)
        root.addWidget(self._scroll, 1)

        # Крок 0: Вибір способу входу (QR-код або Телефон) + API-ключі
        p_cred = QWidget()
        c_lay = QVBoxLayout(p_cred)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(10)

        # Перемикач режиму: QR-код | За номером телефону
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self.btn_mode_qr = QPushButton(tr("tg.auth.tab_qr", "📷 Вхід по QR-коду"))
        self.btn_mode_qr.setCheckable(True)
        self.btn_mode_qr.setChecked(True)
        self.btn_mode_qr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_qr.clicked.connect(lambda: self._switch_auth_mode("qr"))

        self.btn_mode_phone = QPushButton(tr("tg.auth.tab_phone", "📱 За номером телефону"))
        self.btn_mode_phone.setCheckable(True)
        self.btn_mode_phone.setChecked(False)
        self.btn_mode_phone.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode_phone.clicked.connect(lambda: self._switch_auth_mode("phone"))

        tab_css = (
            "QPushButton { background-color: #262C3D; color: #CBD5E1; border: 1px solid #38415C; "
            "border-radius: 8px; padding: 7px 12px; font-weight: 600; }"
            "QPushButton:checked { background-color: #5B53F6; color: #FFFFFF; border-color: #7C5CFF; }"
        )
        self.btn_mode_qr.setStyleSheet(tab_css)
        self.btn_mode_phone.setStyleSheet(tab_css)
        mode_row.addWidget(self.btn_mode_qr, 1)
        mode_row.addWidget(self.btn_mode_phone, 1)
        c_lay.addLayout(mode_row)

        # Блок API ID / API Hash (прихований під спойлер, якщо вже є стандартні/збережені ключі програми)
        if self._has_default_keys and not self._has_custom_override:
            def_row = QHBoxLayout()
            def_row.setSpacing(8)
            def_badge = QLabel(tr("tg.auth.using_default_keys", "✅ Використовуються стандартні API-ключі програми"))
            def_badge.setStyleSheet("color: #34D399; font-size: 12px; font-weight: 600;")
            def_badge.setWordWrap(True)
            def_row.addWidget(def_badge, 1)

            self.btn_toggle_custom_keys = QPushButton(tr("tg.auth.custom_keys_btn", "⚙️ Свої API-ключі"))
            self.btn_toggle_custom_keys.setCheckable(True)
            self.btn_toggle_custom_keys.setChecked(False)
            self.btn_toggle_custom_keys.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_toggle_custom_keys.clicked.connect(self._on_toggle_custom_keys)
            def_row.addWidget(self.btn_toggle_custom_keys)
            c_lay.addLayout(def_row)
        else:
            self.btn_toggle_custom_keys = None

        self.api_box = QFrame()
        self.api_box.setObjectName("apiBox")
        self.api_box.setStyleSheet(
            "#apiBox { background-color: #202536; border: 1px solid #333C57; border-radius: 8px; }"
        )
        api_lay = QVBoxLayout(self.api_box)
        api_lay.setContentsMargins(12, 10, 12, 10)
        api_lay.setSpacing(8)

        hint_lbl = QLabel(
            tr(
                "tg.auth.credentials_hint_smart",
                "Вставте <b>API ID</b> та <b>API Hash</b> з <a href='https://my.telegram.org/apps' style='color:#60A5FA;'>my.telegram.org/apps</a> "
                "(можна вставити скопійований блок цілком — поля заповняться самі).",
            )
        )
        hint_lbl.setOpenExternalLinks(False)
        hint_lbl.linkActivated.connect(lambda u: confirm_and_open_external_url(self, u))
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px; border: none; background: transparent;")
        make_label_selectable(hint_lbl, ibeam_cursor=False)
        api_lay.addWidget(hint_lbl)

        api_form = QFormLayout()
        api_form.setSpacing(6)
        id_w, self.api_id_edit = _create_secret_input_row("12345678", saved_item_id, self.api_box)
        hash_w, self.api_hash_edit = _create_secret_input_row("0123456789abcdef...", saved_item_hash, self.api_box)
        self.api_id_edit.textChanged.connect(lambda val: self._try_smart_paste(val))
        self.api_hash_edit.textChanged.connect(lambda val: self._try_smart_paste(val))
        api_form.addRow(tr("tg.auth.api_id", "API ID:"), id_w)
        api_form.addRow(tr("tg.auth.api_hash", "API Hash:"), hash_w)
        api_lay.addLayout(api_form)

        self.chk_remember_app_keys = QCheckBox(
            tr("tg.auth.remember_app_keys", "💾 Запам'ятати ці API-ключі локально (щоб не вводити при наступних входах)")
        )
        self.chk_remember_app_keys.setChecked(True)
        self.chk_remember_app_keys.setStyleSheet("color: #CBD5E1; font-size: 11.5px; border: none; background: transparent;")
        api_lay.addWidget(self.chk_remember_app_keys)

        self.api_box.setVisible(not (self._has_default_keys and not self._has_custom_override))
        c_lay.addWidget(self.api_box)

        # Під-стек: 0 = QR-код, 1 = Номер телефону
        self.mode_stack = QStackedWidget()
        c_lay.addWidget(self.mode_stack)

        # Під-сторінка QR
        p_qr = QWidget()
        qr_lay = QVBoxLayout(p_qr)
        qr_lay.setContentsMargins(0, 4, 0, 0)
        qr_lay.setSpacing(10)

        qr_frame = QFrame()
        qr_frame.setStyleSheet(
            "QFrame { background-color: #FFFFFF; border-radius: 12px; padding: 6px; }"
        )
        qrf_lay = QVBoxLayout(qr_frame)
        qrf_lay.setContentsMargins(8, 8, 8, 8)
        qrf_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.qr_img_lbl = QLabel(tr("tg.auth.qr_placeholder", "Натисніть «Показати QR-код»"))
        self.qr_img_lbl.setFixedSize(216, 216)
        self.qr_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_img_lbl.setWordWrap(True)
        self.qr_img_lbl.setStyleSheet("color: #334155; font-size: 12.5px; font-weight: 600; background: #FFFFFF;")
        qrf_lay.addWidget(self.qr_img_lbl)

        qr_wrap = QHBoxLayout()
        qr_wrap.addStretch(1)
        qr_wrap.addWidget(qr_frame)
        qr_wrap.addStretch(1)
        qr_lay.addLayout(qr_wrap)

        qr_steps = QLabel(
            tr(
                "tg.auth.qr_steps",
                "1. Відкрийте <b>Telegram</b> на телефоні → <b>Налаштування → Пристрої</b>.<br>"
                "2. Натисніть <b>Підключити пристрій</b> і наведіть камеру на QR-код.",
            )
        )
        qr_steps.setWordWrap(True)
        qr_steps.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_steps.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        make_label_selectable(qr_steps)
        qr_lay.addWidget(qr_steps)

        qr_btn_row = QHBoxLayout()
        self.qr_countdown_lbl = QLabel("")
        self.qr_countdown_lbl.setStyleSheet("color: #A5B4FC; font-size: 12px;")
        qr_btn_row.addWidget(self.qr_countdown_lbl, 1)

        self.btn_refresh_qr = QPushButton(tr("tg.auth.refresh_qr", "🔄 Показати / Оновити QR"))
        self.btn_refresh_qr.setObjectName("primaryBtn")
        self.btn_refresh_qr.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh_qr.clicked.connect(self._on_refresh_qr_clicked)
        qr_btn_row.addWidget(self.btn_refresh_qr)
        qr_lay.addLayout(qr_btn_row)
        self.mode_stack.addWidget(p_qr)

        # Під-сторінка Номер телефону
        p_phone = QWidget()
        ph_lay = QVBoxLayout(p_phone)
        ph_lay.setContentsMargins(0, 6, 0, 0)
        ph_lay.setSpacing(10)

        ph_form = QFormLayout()
        ph_form.setSpacing(8)
        phone_w, self.phone_edit = _create_secret_input_row("+380991234567", str(item.get("tg_phone", "")), p_phone)
        ph_form.addRow(tr("tg.auth.phone", "Телефон:"), phone_w)
        ph_lay.addLayout(ph_form)

        row0 = QHBoxLayout()
        row0.addStretch(1)
        self.btn_req_code = QPushButton(tr("tg.auth.request_code", "Надіслати код"))
        self.btn_req_code.setObjectName("primaryBtn")
        self.btn_req_code.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_req_code.clicked.connect(self._on_request_code)
        row0.addWidget(self.btn_req_code)
        ph_lay.addLayout(row0)
        self.mode_stack.addWidget(p_phone)

        self.stack.addWidget(p_cred)

        # Крок 1: Код підтвердження
        p_code = QWidget()
        k_lay = QVBoxLayout(p_code)
        k_lay.setContentsMargins(0, 0, 0, 0)
        k_lay.setSpacing(10)

        code_hint = QLabel(tr("tg.auth.code_hint", "Введіть код підтвердження, який надійшов у ваш Telegram (або SMS):"))
        code_hint.setWordWrap(True)
        code_hint.setStyleSheet("color: #CBD5E1; font-size: 13px;")
        make_label_selectable(code_hint)
        k_lay.addWidget(code_hint)

        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("12345")
        self.code_edit.returnPressed.connect(self._on_submit_code)
        k_lay.addWidget(self.code_edit)

        row1 = QHBoxLayout()
        btn_back = QPushButton(tr("tg.auth.back", "Назад"))
        btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_back.clicked.connect(lambda: self._go_step(0))
        row1.addWidget(btn_back)
        row1.addStretch(1)
        self.btn_sign_in = QPushButton(tr("tg.auth.sign_in", "Увійти"))
        self.btn_sign_in.setObjectName("primaryBtn")
        self.btn_sign_in.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sign_in.clicked.connect(self._on_submit_code)
        row1.addWidget(self.btn_sign_in)
        k_lay.addLayout(row1)
        self.stack.addWidget(p_code)

        # Крок 2: Пароль двофакторної аутентифікації (2FA)
        p_pw = QWidget()
        pw_lay = QVBoxLayout(p_pw)
        pw_lay.setContentsMargins(0, 0, 0, 0)
        pw_lay.setSpacing(10)

        pw_hint = QLabel(tr("tg.auth.password_hint", "На акаунті увімкнено двофакторний захист (2FA). Введіть хмарний пароль Telegram:"))
        pw_hint.setWordWrap(True)
        pw_hint.setStyleSheet("color: #CBD5E1; font-size: 13px;")
        make_label_selectable(pw_hint)
        pw_lay.addWidget(pw_hint)

        pw_w, self.password_edit = _create_secret_input_row(tr("tg.auth.password_placeholder", "Пароль 2FA"), "", p_pw)
        self.password_edit.returnPressed.connect(self._on_submit_password)
        pw_lay.addWidget(pw_w)

        row2 = QHBoxLayout()
        btn_pw_back = QPushButton(tr("tg.auth.back", "Назад"))
        btn_pw_back.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pw_back.clicked.connect(lambda: self._go_step(0))
        row2.addWidget(btn_pw_back)
        row2.addStretch(1)
        self.btn_check_pw = QPushButton(tr("tg.auth.verify_password", "Підтвердити пароль"))
        self.btn_check_pw.setObjectName("primaryBtn")
        self.btn_check_pw.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_pw.clicked.connect(self._on_submit_password)
        row2.addWidget(self.btn_check_pw)
        pw_lay.addLayout(row2)
        self.stack.addWidget(p_pw)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.status_lbl.setVisible(False)
        root.addWidget(self.status_lbl)

        self._qr_timer = QTimer(self)
        self._qr_timer.setInterval(1000)
        self._qr_timer.timeout.connect(self._on_qr_tick)
        self._size_sync_timer = QTimer(self)
        self._size_sync_timer.setSingleShot(True)
        self._size_sync_timer.timeout.connect(self._sync_dialog_size)
        self._sync_dialog_size()

        # Якщо API-ключі вже доступні — одразу запускаємо QR-код автоматично
        if self._resolve_dialog_api_creds() is not None:
            _dlg_ns().QTimer.singleShot(60, self._start_qr_flow)

    def _try_smart_paste(self, raw_val: str) -> None:
        if self._smart_pasting:
            return
        from core.telegram_silero import parse_telegram_app_credentials

        aid, ahash = parse_telegram_app_credentials(raw_val)
        if aid and ahash:
            self._smart_pasting = True
            try:
                self.api_id_edit.setText(str(aid))
                self.api_hash_edit.setText(ahash)
            finally:
                self._smart_pasting = False

    def _sync_dialog_size(self) -> None:
        if self._closed:
            return
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        max_w = max(360, avail.width() - 32) if avail is not None else 900
        max_h = max(360, avail.height() - 48) if avail is not None else 800

        lay = self.layout()
        if lay is not None:
            lay.activate()
            margins = lay.contentsMargins()
            spacing = max(0, lay.spacing())
        else:
            margins = self.contentsMargins()
            spacing = 10

        cur_page = self.stack.currentWidget()
        page_sh = cur_page.sizeHint() if cur_page is not None else self.stack.sizeHint()
        avail_lbl_w = max(320, max(self.minimumWidth(), self.width()) - margins.left() - margins.right())
        extra_h = margins.top() + margins.bottom()
        if self.err_lbl.isVisible():
            extra_h += max(self.err_lbl.sizeHint().height(), self.err_lbl.heightForWidth(avail_lbl_w)) + spacing
        if self.status_lbl.isVisible():
            extra_h += max(self.status_lbl.sizeHint().height(), self.status_lbl.heightForWidth(avail_lbl_w)) + spacing

        target_w = min(max_w, max(self.minimumWidth(), page_sh.width() + margins.left() + margins.right() + 18))
        target_h = min(max_h, max(self.minimumHeight(), page_sh.height() + extra_h + 6))
        if self.width() != target_w or self.height() != target_h:
            self.resize(target_w, target_h)

    def _schedule_sync_dialog_size(self) -> None:
        self._size_sync_timer.start(0)

    def _on_toggle_custom_keys(self, checked: bool) -> None:
        self.api_box.setVisible(bool(checked))
        self._schedule_sync_dialog_size()

    def _resolve_dialog_api_creds(self) -> Optional[tuple[int, str]]:
        from core.telegram_silero import load_default_api_credentials

        id_s = self.api_id_edit.text().strip()
        h_s = self.api_hash_edit.text().strip()
        if id_s.isdigit() and int(id_s) > 0 and h_s:
            return int(id_s), h_s
        if not (self.btn_toggle_custom_keys and self.btn_toggle_custom_keys.isChecked()):
            def_id, def_hash, _ = load_default_api_credentials()
            if def_id > 0 and def_hash:
                return def_id, def_hash
        return None

    def _validate_and_get_api_creds(self) -> Optional[tuple[int, str]]:
        creds = self._resolve_dialog_api_creds()
        if creds is not None:
            return creds
        id_s = self.api_id_edit.text().strip()
        if not id_s.isdigit():
            if not self.api_box.isVisible():
                self.api_box.setVisible(True)
            self.api_id_edit.setFocus()
            self._set_error(tr("tg.auth.err_api_id", "API ID має бути цілим числом (отримайте на my.telegram.org)."))
            return None
        if not self.api_hash_edit.text().strip():
            if not self.api_box.isVisible():
                self.api_box.setVisible(True)
            self.api_hash_edit.setFocus()
            self._set_error(tr("tg.auth.err_api_hash", "Введіть API Hash з my.telegram.org."))
            return None
        return int(id_s), self.api_hash_edit.text().strip()

    def _cancel_qr_wait(self) -> None:
        self._qr_gen_id += 1
        self._qr_timer.stop()
        self.qr_countdown_lbl.setText("")
        from core.telegram_silero import telegram_silero

        telegram_silero.cancel_qr_login()

    def _switch_auth_mode(self, mode: str) -> None:
        self._set_error("")
        is_qr = mode == "qr"
        self.btn_mode_qr.setChecked(is_qr)
        self.btn_mode_phone.setChecked(not is_qr)
        self.mode_stack.setCurrentIndex(0 if is_qr else 1)
        if not is_qr:
            self._cancel_qr_wait()
            self._set_busy(False, "")
        else:
            if self._resolve_dialog_api_creds() is not None:
                self._start_qr_flow()
        self._schedule_sync_dialog_size()

    def _on_qr_tick(self) -> None:
        if self._qr_remaining_sec > 0:
            self._qr_remaining_sec -= 1
            self.qr_countdown_lbl.setText(
                tr("tg.auth.qr_waiting_sec", "⏳ Очікування сканування ({sec} с)...", sec=self._qr_remaining_sec)
            )

    def _on_refresh_qr_clicked(self) -> None:
        self._qr_auto_retries = 0
        self._start_qr_flow()

    def _start_qr_flow(self) -> None:
        if self._closed:
            return
        creds = self._validate_and_get_api_creds()
        if creds is None:
            return
        api_id, api_hash = creds
        self._cancel_qr_wait()
        gen_id = self._qr_gen_id
        self._qr_auto_retries = 0
        self._set_error("")
        self.btn_refresh_qr.setEnabled(False)
        self.qr_countdown_lbl.setText(tr("tg.auth.qr_generating", "⏳ Генерація QR-коду..."))
        from core.telegram_silero import telegram_silero

        def _worker() -> Dict[str, Any]:
            res = telegram_silero.start_qr_login(api_id, api_hash, self._proxy_mode, self._proxy_url)
            if str(res.get("state")) == "qr_ready":
                # Підготуємо qrcode завчасно у фоновому потоці
                from core.telegram_silero import ensure_qrcode_installed

                ensure_qrcode_installed()
            return res

        run_in_background(self, _worker, lambda res, err: self._on_qr_started(gen_id, res, err))

    def _on_qr_started(self, gen_id: int, res: Any, err: str) -> None:
        if self._closed or gen_id != self._qr_gen_id:
            return
        self.btn_refresh_qr.setEnabled(True)
        if err:
            self._qr_timer.stop()
            self.qr_countdown_lbl.setText("")
            self._set_error(err)
            return

        st = str((res or {}).get("state", ""))
        if st == "connected":
            self._finish_connected()
            return

        if st == "qr_ready":
            url = str((res or {}).get("url", "") or "")
            exp_sec = int((res or {}).get("expires_in", 30) or 30)
            try:
                pix = _render_qr_pixmap(url, 212)
                self.qr_img_lbl.setPixmap(pix)
            except Exception as exc:
                self._set_error(str(exc))
                return

            self._qr_remaining_sec = exp_sec
            self.qr_countdown_lbl.setText(
                tr("tg.auth.qr_waiting_sec", "⏳ Очікування сканування ({sec} с)...", sec=exp_sec)
            )
            self._qr_timer.start()
            from core.telegram_silero import telegram_silero

            run_in_background(
                self,
                lambda: telegram_silero.wait_qr_login(timeout_sec=float(exp_sec + 2)),
                lambda wres, werr: self._on_qr_wait_done(gen_id, wres, werr),
            )

    def _on_qr_wait_done(self, gen_id: int, res: Any, err: str) -> None:
        if self._closed or gen_id != self._qr_gen_id:
            return
        self._qr_timer.stop()
        if err:
            self.qr_countdown_lbl.setText("")
            self._set_error(err)
            return

        st = str((res or {}).get("state", ""))
        if st == "connected":
            self._finish_connected()
            return
        if st == "password_required":
            self._save_credentials_to_config()
            self._go_step(2)
            self.password_edit.setFocus()
            return
        if st == "cancelled":
            return
        if st == "qr_expired":
            if self._qr_auto_retries < self.MAX_QR_AUTO_REFRESH:
                self._qr_auto_retries += 1
                from core.telegram_silero import telegram_silero

                self.qr_countdown_lbl.setText(tr("tg.auth.qr_refreshing", "🔄 Оновлення QR-коду..."))
                run_in_background(
                    self,
                    telegram_silero.recreate_qr_login,
                    lambda rres, rerr: self._on_qr_started(gen_id, rres, rerr),
                )
            else:
                self.qr_countdown_lbl.setText(
                    tr("tg.auth.qr_expired_hint", "⌛ QR-код застарів. Натисніть «Показати / Оновити QR».")
                )

    def _set_error(self, msg: str) -> None:
        self.err_lbl.setText(msg)
        self.err_lbl.setVisible(bool(msg))
        self._schedule_sync_dialog_size()

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for btn in (self.btn_req_code, self.btn_sign_in, self.btn_check_pw, self.btn_refresh_qr):
            btn.setEnabled(not busy)
        self.status_lbl.setText(status_text)
        self.status_lbl.setVisible(bool(status_text))
        self._schedule_sync_dialog_size()

    def _go_step(self, idx: int) -> None:
        self._set_error("")
        if idx != 0:
            self._qr_timer.stop()
        self.stack.setCurrentIndex(idx)
        self._schedule_sync_dialog_size()

    def _save_credentials_to_config(self) -> None:
        from core.telegram_silero import save_default_api_credentials

        id_txt = self.api_id_edit.text().strip()
        hash_txt = self.api_hash_edit.text().strip()
        phone_txt = self.phone_edit.text().strip()

        items = list(config.get("online_items", []))
        for x in items:
            if str(x.get("id")) == self._item_id:
                if phone_txt:
                    x["tg_phone"] = phone_txt
                if id_txt and hash_txt:
                    x["tg_api_id"] = id_txt
                    x["tg_api_hash"] = hash_txt
                break
        config.set("online_items", items)

        if id_txt.isdigit() and int(id_txt) > 0 and hash_txt and self.chk_remember_app_keys.isChecked():
            save_default_api_credentials(int(id_txt), hash_txt)

    def _finish_connected(self) -> None:
        self._save_credentials_to_config()
        self._closed = True
        self._qr_timer.stop()
        self.accept()

    def _on_request_code(self) -> None:
        if self._busy:
            return
        self._cancel_qr_wait()
        creds = self._validate_and_get_api_creds()
        if creds is None:
            return
        api_id, api_hash = creds
        phone = self.phone_edit.text().strip()
        if not phone:
            self._set_error(tr("tg.auth.err_phone", "Введіть номер телефону Telegram."))
            return

        self._set_error("")
        self._set_busy(True, tr("tg.auth.connecting", "Підключення до Telegram та запит коду..."))
        from core.telegram_silero import telegram_silero

        run_in_background(
            self,
            lambda: telegram_silero.start_auth(phone, api_id, api_hash, self._proxy_mode, self._proxy_url),
            self._on_auth_step_done,
        )

    def _on_submit_code(self) -> None:
        if self._busy:
            return
        code = self.code_edit.text().strip()
        if not code:
            self._set_error(tr("tg.auth.err_code", "Введіть код підтвердження."))
            return
        self._set_error("")
        self._set_busy(True, tr("tg.auth.signing_in", "Перевірка коду..."))
        from core.telegram_silero import telegram_silero

        run_in_background(self, lambda: telegram_silero.submit_code(code), self._on_auth_step_done)

    def _on_submit_password(self) -> None:
        if self._busy:
            return
        pw = self.password_edit.text()
        if not pw.strip():
            self._set_error(tr("tg.auth.err_password", "Введіть пароль 2FA."))
            return
        self._set_error("")
        self._set_busy(True, tr("tg.auth.checking_pw", "Перевірка пароля 2FA..."))
        from core.telegram_silero import telegram_silero

        run_in_background(self, lambda: telegram_silero.submit_password(pw), self._on_auth_step_done)

    def _on_auth_step_done(self, res: Any, err: str) -> None:
        if self._closed:
            return
        self._set_busy(False, "")
        if err:
            self._set_error(err)
            return
        st = str((res or {}).get("state", ""))
        if st == "connected":
            self._finish_connected()
        elif st == "code_required":
            self._save_credentials_to_config()
            self._go_step(1)
            self.code_edit.setFocus()
        elif st == "password_required":
            self._go_step(2)
            self.password_edit.setFocus()

    def reject(self) -> None:
        self._closed = True
        self._cancel_qr_wait()
        super().reject()

    def closeEvent(self, event) -> None:
        self._closed = True
        self._cancel_qr_wait()
        super().closeEvent(event)



class AddSileroVoiceDialog(QDialog):
    """Діалог додавання коду голосу @silero_voice_bot з перевіркою через /speaker <code>."""

    def __init__(self, existing_ids: list[str], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._existing = {x.strip().lower() for x in existing_ids if x}
        self._busy = False
        self.added_voice: Optional[Dict[str, str]] = None

        self.setWindowTitle(tr("tg.voice.add_title", "Додати голос @silero_voice_bot"))
        self.setMinimumWidth(410)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        hint = QLabel(
            tr(
                "tg.voice.add_hint",
                "Введіть код голосу з бота @silero_voice_bot (наприклад <code>hamster_clerk</code>, <code>rene</code>, <code>baya</code>). "
                "Бот перевірить код через <code>/speaker</code>.",
            )
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        make_label_selectable(hint)
        lay.addWidget(hint)

        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText(tr("tg.voice.code_placeholder", "Код голосу (наприклад hamster_clerk)"))
        self.code_edit.returnPressed.connect(self._on_add)
        lay.addWidget(self.code_edit)

        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText(tr("tg.voice.desc_placeholder", "Назва / опис (необов'язково, напр. Хомяки)"))
        self.desc_edit.returnPressed.connect(self._on_add)
        lay.addWidget(self.desc_edit)

        self.err_lbl = QLabel("")
        self.err_lbl.setWordWrap(True)
        self.err_lbl.setVisible(False)
        self.err_lbl.setStyleSheet(
            "background-color: #450A0A; color: #FCA5A5; border: 1px solid #991B1B; "
            "border-radius: 6px; padding: 8px 10px; font-size: 12px;"
        )
        lay.addWidget(self.err_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        self.add_btn = QPushButton(tr("tg.voice.add_btn", "Додати"))
        self.add_btn.setObjectName("primaryBtn")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._on_add)
        btn_row.addWidget(self.add_btn)
        lay.addLayout(btn_row)

    def _on_add(self) -> None:
        if self._busy:
            return
        raw_code = self.code_edit.text().strip()
        if raw_code.lower().startswith("/speaker"):
            raw_code = raw_code[len("/speaker"):].strip()
        code = raw_code.lstrip("/").strip().lower()
        if not code:
            self.err_lbl.setText(tr("tg.voice.err_empty", "Введіть код голосу."))
            self.err_lbl.setVisible(True)
            return
        if code in self._existing:
            self.err_lbl.setText(tr("tg.voice.err_dup", "Голос «{code}» уже додано до списку.", code=code))
            self.err_lbl.setVisible(True)
            return

        self._busy = True
        self.add_btn.setEnabled(False)
        self.add_btn.setText(tr("tg.voice.checking", "Перевірка..."))
        self.err_lbl.setVisible(False)
        desc = self.desc_edit.text().strip()
        from core.telegram_silero import telegram_silero

        def _done(res: Any, err: str) -> None:
            self._busy = False
            self.add_btn.setEnabled(True)
            self.add_btn.setText(tr("tg.voice.add_btn", "Додати"))
            if err:
                self.err_lbl.setText(err)
                self.err_lbl.setVisible(True)
                return
            ok, msg = res
            if not ok:
                self.err_lbl.setText(msg)
                self.err_lbl.setVisible(True)
                return
            self.added_voice = {"id": msg, "description": desc}
            self.accept()

        run_in_background(self, lambda: telegram_silero.set_speaker(code, force=True), _done)
