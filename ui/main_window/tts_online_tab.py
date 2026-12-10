"""ui/main_window/tts_online_tab.py — Вкладка онлайн-TTS, керування Telegram-ботом Silero та каталоги провайдерів (Edge, ElevenLabs, Fish, Google, Azure тощо)."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.tts_manager import (
    AZURE_REGIONS,
    ENGINE_SPECS,
    FISH_AUDIO_API_MODELS,
    LOCAL_TTS_API_PRESETS,
    ONLINE_PROVIDERS,
    is_azure_supported_for_lang,
    is_deepgram_supported_for_lang,
    is_online_provider_supported_for_lang,
)

from ui.dialogs import (
    HelpButton,
    make_label_selectable,
    open_non_modal_dialog,
)

from ._compat import config, run_in_background, tts_manager
from .styles import _fit_compact_action_btn
from .widgets import QComboBox, _TelegramConnectWidthSync


class TtsOnlineTabMixin:
    """Вкладка онлайн-TTS, керування Telegram-ботом Silero та каталоги провайдерів (Edge, ElevenLabs, Fish, Google, Azure тощо)."""

    def _build_tts_tab_online(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # Верхній рядок вибору онлайн-сервісу + кнопка "Додати"
        add_bar = QFrame()
        add_bar.setProperty("class", "card")
        ab_lay = QHBoxLayout(add_bar)
        ab_lay.setContentsMargins(14, 9, 14, 9)
        ab_lay.setSpacing(10)

        self.online_add_combo = QComboBox()
        self._populate_online_add_combo()
        ab_lay.addWidget(self.online_add_combo, 1)

        add_btn = QPushButton(tr("ui_131", "+ Додати"))
        add_btn.setProperty("class", "primaryBtn")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _fit_compact_action_btn(add_btn)
        add_btn.clicked.connect(self._on_add_online_provider)
        ab_lay.addWidget(add_btn)

        self.online_listen_btn = QPushButton(tr("ui_129", "🎧 Прослухати"))
        self.online_listen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.online_listen_btn.setToolTip(
            tr("online.samples.btn_tip", "Прослухати приклади голосів доступних онлайн TTS для обраної мови")
        )
        _fit_compact_action_btn(self.online_listen_btn)
        self.online_listen_btn.clicked.connect(self._open_online_voice_samples_dialog)
        ab_lay.addWidget(self.online_listen_btn)

        lay.addWidget(add_bar)
        lay.addWidget(self._create_socks5_bar())

        # Контейнер доданих карток онлайн-голосів
        self.online_cards_layout = QVBoxLayout()
        self.online_cards_layout.setSpacing(8)
        lay.addLayout(self.online_cards_layout)
        lay.addStretch(1)

        self._rebuild_online_cards()
        scroll.setWidget(content)
        return scroll

    def _rebuild_online_cards(self) -> None:
        if not hasattr(self, "online_cards_layout"):
            return
        while self.online_cards_layout.count():
            item = self.online_cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self._online_status_labels.clear()
        self._online_model_combos.clear()
        self._azure_settings_btns.clear()
        for k in list(self._engine_cards_ui.keys()):
            if k not in ENGINE_SPECS:
                self._engine_cards_ui.pop(k, None)
        online_items: List[Dict[str, Any]] = list(config.get("online_items", []))
        cur_app_lang = str(config.get("app_language", "en"))
        for item in online_items:
            item_id = str(item.get("id", ""))
            prov_key = str(item.get("provider", "google"))
            prov_spec = ONLINE_PROVIDERS.get(prov_key, ONLINE_PROVIDERS["google"])
            title_str = (
                "Google AI Studio (Gemini TTS)"
                if prov_key == "gemini_tts"
                else (
                    tr("local_tts.card.title", "Локальний TTS-сервер (OpenAI API)")
                    if prov_key == "local_tts_api"
                    else str(item.get("title", prov_spec["title"]))
                )
            )
            saved_key = str(item.get("api_key", ""))

            card = QFrame()
            card.setProperty("class", "card")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 10, 14, 10)
            c_lay.setSpacing(8)

            if prov_key == "edge":
                # Для Microsoft Edge-TTS немає поля ключа і немає гайду — тільки кнопки «Встановити» та «Видалити»
                is_installed = bool(item.get("installed", False))

                top_r = QHBoxLayout()
                top_r.setSpacing(8)

                t_lbl = QLabel(f"<b>{title_str}</b>")
                t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
                top_r.addWidget(t_lbl)
                top_r.addStretch(1)

                install_btn = QPushButton(tr("ui_133", "✅ Встановлено") if is_installed else tr("ui_134", "Встановити"))
                install_btn.setProperty("class", "primaryBtn")
                install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                install_btn.setEnabled(not is_installed)
                _fit_compact_action_btn(install_btn)
                install_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_install_online_edge(iid))
                top_r.addWidget(install_btn)

                del_btn = QPushButton(tr("ui_137", "Видалити"))
                del_btn.setProperty("class", "dangerBtn")
                del_btn.setMinimumWidth(96)
                del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                del_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_delete_online_item(iid))
                top_r.addWidget(del_btn)

                c_lay.addLayout(top_r)

                if is_installed:
                    edge_r = QHBoxLayout()
                    edge_r.setSpacing(8)
                    edge_fetch_btn = QPushButton(tr("ui_139", "🔄 Оновити голоси"))
                    edge_fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    edge_fetch_btn.clicked.connect(
                        lambda checked=False, iid=item_id, btn=edge_fetch_btn: self._start_fetch_provider_catalog(
                            iid, btn, silent=False
                        )
                    )
                    edge_r.addWidget(edge_fetch_btn)
                    e_cnt = len(list(item.get("custom_voices") or []))
                    edge_st = QLabel(
                        tr("ui_f_001", "🟢 Авто-пошук: знайдено {count} голосів", count=e_cnt) if e_cnt
                        else tr("ui_140", "⚪ Голоси оновляться автоматично")
                    )
                    edge_st.setStyleSheet("color: #94A3B8; font-size: 12px;")
                    self._online_status_labels[item_id] = edge_st
                    edge_r.addWidget(edge_st, 1)
                    c_lay.addLayout(edge_r)

                prog_bar = QProgressBar()
                prog_bar.setRange(0, 100)
                prog_bar.setValue(0)
                prog_bar.setVisible(False)
                c_lay.addWidget(prog_bar)

                prog_lbl = QLabel("")
                prog_lbl.setProperty("class", "muted")
                prog_lbl.setWordWrap(True)
                prog_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                prog_lbl.setVisible(False)
                c_lay.addWidget(prog_lbl)

                self._engine_cards_ui[item_id] = {
                    "progress": prog_bar,
                    "prog_label": prog_lbl,
                    "action_btn": install_btn,
                }
                self.online_cards_layout.addWidget(card)
                continue

            if not is_online_provider_supported_for_lang(prov_key, cur_app_lang):
                continue

            if prov_key == "silero_bot":
                self._build_silero_bot_card(c_lay, item, item_id, title_str)
                self.online_cards_layout.addWidget(card)
                continue

            if prov_key == "local_tts_api":
                top_r = QHBoxLayout()
                top_r.setSpacing(8)
                t_lbl = QLabel(f"<b>{title_str}</b>")
                t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
                top_r.addWidget(t_lbl)
                top_r.addStretch(1)

                guide_btn = QPushButton(tr("ui_141", "📘 Гайд"))
                guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                guide_btn.setToolTip(tr("local_tts.guide_tip", "Як підключити локальний TTS-сервер"))
                guide_btn.clicked.connect(
                    lambda checked=False, p=prov_key: open_non_modal_dialog(
                        self,
                        ("api_guide", p),
                        lambda prov=p: self._create_api_guide_dialog(prov),
                    )
                )
                top_r.addWidget(guide_btn)

                del_btn = QPushButton(tr("ui_137", "Видалити"))
                del_btn.setProperty("class", "dangerBtn")
                del_btn.setMinimumWidth(96)
                del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                del_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_delete_online_item(iid))
                top_r.addWidget(del_btn)
                c_lay.addLayout(top_r)

                local_form = QFormLayout()
                local_form.setContentsMargins(0, 0, 0, 0)
                local_form.setHorizontalSpacing(8)
                local_form.setVerticalSpacing(8)
                local_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                c_lay.addLayout(local_form)

                saved_url = str(item.get("base_url", prov_spec.get("default_base_url", "http://127.0.0.1:8880/v1")) or "").strip()
                saved_model = str(item.get("model", prov_spec.get("default_model", "kokoro")) or "").strip()

                preset_lbl = QLabel(tr("local_tts.card.preset_lbl", "Сервер:"))
                preset_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                preset_combo = QComboBox()
                preset_combo.setMinimumWidth(140)
                preset_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                matched_preset_idx = -1
                for idx_p, p_info in enumerate(LOCAL_TTS_API_PRESETS):
                    preset_combo.addItem(p_info["title"], p_info["id"])
                    if saved_url.rstrip("/") == p_info["base_url"].rstrip("/"):
                        matched_preset_idx = idx_p
                preset_combo.addItem(tr("local_tts.preset.custom", "Власна адреса"), "__custom__")
                preset_combo.setCurrentIndex(matched_preset_idx if matched_preset_idx >= 0 else preset_combo.count() - 1)
                local_form.addRow(preset_lbl, preset_combo)

                url_r = QHBoxLayout()
                url_r.setContentsMargins(0, 0, 0, 0)
                url_r.setSpacing(8)
                url_lbl = QLabel(tr("ui_local_api_url", "Адреса сервера:"))
                url_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                url_edit = QLineEdit(saved_url)
                url_edit.setMinimumWidth(120)
                url_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                url_edit.setPlaceholderText("http://127.0.0.1:8880/v1")
                url_edit.setToolTip(tr("local_tts.card.url_tip", "Адреса запущеного OpenAI-сумісного TTS-сервера (наприклад, http://127.0.0.1:8880/v1)"))
                url_r.addWidget(url_edit, 1)

                connect_btn = QPushButton(tr("local_tts.card.connect_btn", "🔄 Підключити"))
                connect_btn.setStyleSheet("padding: 7px 10px;")
                connect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                connect_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=connect_btn: self._start_fetch_provider_catalog(
                        iid, btn, silent=False
                    )
                )
                url_r.addWidget(connect_btn)
                local_form.addRow(url_lbl, url_r)

                mv_r = QHBoxLayout()
                mv_r.setContentsMargins(0, 0, 0, 0)
                mv_r.setSpacing(8)
                mod_lbl = QLabel(tr("ui_150", "Модель:"))
                mod_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                mod_combo = QComboBox()
                mod_combo.setEditable(True)
                mod_combo.setMinimumWidth(100)
                mod_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                local_models: List[str] = []
                for m_cand in [saved_model, *(item.get("available_models") or []), "kokoro", "tts-1"]:
                    ms = str(m_cand or "").strip()
                    if ms and ms not in local_models:
                        local_models.append(ms)
                for ms in local_models:
                    mod_combo.addItem(ms, ms)
                m_idx = mod_combo.findText(saved_model)
                if m_idx >= 0:
                    mod_combo.setCurrentIndex(m_idx)
                else:
                    mod_combo.setEditText(saved_model)
                mod_combo.currentTextChanged.connect(
                    lambda val, iid=item_id: self._on_online_item_field_changed(iid, "model", val.strip())
                )
                mv_r.addWidget(mod_combo, 1)

                cv_lbl = QLabel(tr("local_tts.card.voice_lbl", "Голос:"))
                cv_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                cv_tip = tr(
                    "local_tts.card.voice_tip",
                    "Необов'язково: зазвичай голоси підтягуються у верхній список «Голос». Введіть ID вручну, лише якщо сервер не віддає список голосів.",
                )
                cv_lbl.setToolTip(cv_tip)
                mv_r.addWidget(cv_lbl)

                cv_edit = QLineEdit(str(item.get("custom_voice", "")))
                cv_edit.setMinimumWidth(100)
                cv_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                cv_edit.setPlaceholderText(tr("local_tts.card.voice_ph", "Авто або ID голосу"))
                cv_edit.setToolTip(cv_tip)
                cv_edit.textChanged.connect(
                    lambda val, iid=item_id: (
                        self._on_online_item_field_changed(iid, "custom_voice", val.strip()),
                        self._sync_tts_page_selectors(),
                    )
                )
                mv_r.addWidget(cv_edit, 1)
                local_form.addRow(mod_lbl, mv_r)

                def _on_local_preset_changed(
                    _idx: int,
                    iid: str = item_id,
                    p_cb: QComboBox = preset_combo,
                    u_ed: QLineEdit = url_edit,
                    m_cb: QComboBox = mod_combo,
                ) -> None:
                    pid = str(p_cb.currentData() or "")
                    preset = next((p for p in LOCAL_TTS_API_PRESETS if p["id"] == pid), None)
                    if not preset:
                        return
                    u_ed.blockSignals(True)
                    u_ed.setText(preset["base_url"])
                    u_ed.blockSignals(False)
                    self._on_online_item_field_changed(iid, "base_url", preset["base_url"])
                    m_cb.blockSignals(True)
                    idx_m = m_cb.findText(preset["model"])
                    if idx_m >= 0:
                        m_cb.setCurrentIndex(idx_m)
                    else:
                        m_cb.setEditText(preset["model"])
                    m_cb.blockSignals(False)
                    self._on_online_item_field_changed(iid, "model", preset["model"])

                def _on_local_url_edited(
                    val: str,
                    iid: str = item_id,
                    p_cb: QComboBox = preset_combo,
                ) -> None:
                    clean_u = val.strip()
                    self._on_online_item_field_changed(iid, "base_url", clean_u)
                    found = next((i for i, p in enumerate(LOCAL_TTS_API_PRESETS) if p["base_url"].rstrip("/") == clean_u.rstrip("/")), -1)
                    p_cb.blockSignals(True)
                    p_cb.setCurrentIndex(found if found >= 0 else p_cb.count() - 1)
                    p_cb.blockSignals(False)

                preset_combo.currentIndexChanged.connect(_on_local_preset_changed)
                url_edit.textChanged.connect(_on_local_url_edited)

                key_checkbox = QCheckBox(tr("ui_local_api_key", "Сервер просить ключ доступу"))
                key_checkbox.setChecked(bool(saved_key))
                local_key_edit = QLineEdit(saved_key, card)
                local_key_edit.setMinimumWidth(120)
                local_key_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                local_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
                local_key_edit.setPlaceholderText(tr("ui_local_api_key_ph", "Вставте ключ доступу, якщо сервер його вимагає"))
                local_key_edit.textChanged.connect(
                    lambda val, iid=item_id: self._on_online_item_field_changed(iid, "api_key", val.strip())
                )

                def _toggle_local_tts_key(enabled: bool, edit: QLineEdit = local_key_edit) -> None:
                    edit.setVisible(enabled)
                    if not enabled:
                        edit.clear()

                key_checkbox.toggled.connect(_toggle_local_tts_key)
                local_form.addRow(key_checkbox, local_key_edit)
                local_key_edit.setVisible(bool(saved_key))

                c_cnt = len(list(item.get("custom_voices") or []))
                if c_cnt > 0 and self._online_catalog_connected.get(item_id, False):
                    l_st = tr("local_tts.status.connected", "🟢 Підключено: знайдено {count} голосів", count=c_cnt)
                elif c_cnt > 0:
                    l_st = tr("local_tts.status.cached", "🟢 Збережено {count} голосів (натисніть «🔄 Підключити» для оновлення)", count=c_cnt)
                else:
                    l_st = tr("local_tts.status.idle", "⚪ Запустіть локальний TTS-сервер і натисніть «🔄 Підключити»")
                st_lbl = QLabel(l_st)
                st_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
                st_lbl.setWordWrap(True)
                self._online_status_labels[item_id] = st_lbl
                c_lay.addWidget(st_lbl)

                self.online_cards_layout.addWidget(card)
                continue

            # Верхній рядок блоку (Google / ElevenLabs / OpenAI / Azure / Deepgram): Назва зліва, справа кнопки
            top_r = QHBoxLayout()
            top_r.setSpacing(8)

            t_lbl = QLabel(f"<b>{title_str}</b>")
            t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
            top_r.addWidget(t_lbl)
            top_r.addStretch(1)

            if prov_key == "azure":
                az_settings_btn = QPushButton(tr("omnivoice.settings_btn", "Налаштування"), card)
                az_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                az_settings_btn.setToolTip(
                    tr("azure.settings_btn_tip", "Стиль озвучення (радість, сум, шепіт тощо), виразність та інтонація SSML")
                )
                _fit_compact_action_btn(az_settings_btn)
                az_settings_btn.clicked.connect(lambda checked=False, iid=item_id: self._open_azure_settings_dialog(iid))
                self._azure_settings_btns[item_id] = az_settings_btn
                top_r.addWidget(az_settings_btn)
                az_settings_btn.setVisible(self._is_azure_item_connected(item))

            guide_btn = QPushButton(tr("ui_141", "📘 Гайд"))
            guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            guide_btn.setToolTip(tr("ui_f_002", "Як отримати API ключ для {title}", title=title_str))
            guide_btn.clicked.connect(
                lambda checked=False, p=prov_key: open_non_modal_dialog(
                    self,
                    ("api_guide", p),
                    lambda prov=p: self._create_api_guide_dialog(prov),
                )
            )
            top_r.addWidget(guide_btn)

            del_btn = QPushButton(tr("ui_137", "Видалити"))
            del_btn.setProperty("class", "dangerBtn")
            del_btn.setMinimumWidth(96)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_delete_online_item(iid))
            top_r.addWidget(del_btn)

            c_lay.addLayout(top_r)

            online_form = QFormLayout()
            online_form.setContentsMargins(0, 0, 0, 0)
            online_form.setHorizontalSpacing(8)
            online_form.setVerticalSpacing(8)
            online_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            c_lay.addLayout(online_form)

            # Нижній рядок блоку: Поле вводу API ключа (приховане) + кнопка "Показати"
            key_r = QHBoxLayout()
            key_r.setContentsMargins(0, 0, 0, 0)
            key_r.setSpacing(8)

            key_lbl = QLabel(tr("ui_143", "API ключ:"))
            key_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")

            key_edit = QLineEdit(saved_key)
            key_edit.setMinimumWidth(120)
            key_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            key_edit.setPlaceholderText(tr("ui_144", "Вставте ваш API ключ сюди..."))
            key_edit.textChanged.connect(lambda val, iid=item_id: self._on_online_item_key_changed(iid, val))
            key_r.addWidget(key_edit, 1)

            show_btn = QPushButton(tr("ui_145", "Показати"))
            show_btn.setMinimumWidth(96)
            show_btn.setCursor(Qt.CursorShape.PointingHandCursor)

            def _toggle_echo(checked: bool = False, edit: QLineEdit = key_edit, btn: QPushButton = show_btn) -> None:
                if edit.echoMode() == QLineEdit.EchoMode.Password:
                    edit.setEchoMode(QLineEdit.EchoMode.Normal)
                    btn.setText(tr("ui_146", "Сховати"))
                else:
                    edit.setEchoMode(QLineEdit.EchoMode.Password)
                    btn.setText(tr("ui_145", "Показати"))

            show_btn.clicked.connect(_toggle_echo)
            key_r.addWidget(show_btn)

            online_form.addRow(key_lbl, key_r)

            _compact_inline_btn_css = "padding: 7px 8px;"

            if prov_key == "fish_audio":
                fish_r = QHBoxLayout()
                fish_r.setContentsMargins(0, 0, 0, 0)
                fish_r.setSpacing(8)

                ref_lbl = QLabel(tr("ui_147", "ID голосу:"))
                ref_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                ref_tip = tr(
                    "ui_148",
                    "Необов’язкове поле. Вставте reference_id з fish.audio, якщо хочете використати конкретний голос. Якщо залишити порожнім, використається голос із верхнього списку «Голос».",
                )
                ref_lbl.setToolTip(ref_tip)

                ref_edit = QLineEdit(str(item.get("reference_id", "")))
                ref_edit.setMinimumWidth(100)
                ref_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                ref_edit.setPlaceholderText(tr("ui_149", "Необов’язково"))
                ref_edit.setToolTip(ref_tip)
                ref_edit.textChanged.connect(
                    lambda val, iid=item_id: self._on_online_item_field_changed(iid, "reference_id", val.strip())
                )
                fish_r.addWidget(ref_edit, 1)
                model_lbl = QLabel(tr("ui_150", "Модель:"))
                model_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                fish_r.addWidget(model_lbl)

                model_combo = QComboBox()
                model_combo.setMinimumWidth(100)
                model_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                for m_val in FISH_AUDIO_API_MODELS:
                    model_combo.addItem(m_val, m_val)
                model_combo.setEnabled(model_combo.count() > 0)
                cur_m = str(item.get("model", "s2.1-pro-free")).strip() or "s2.1-pro-free"
                if cur_m not in FISH_AUDIO_API_MODELS:
                    cur_m = "s2.1-pro-free"
                    self._on_online_item_field_changed(item_id, "model", cur_m)
                m_idx = model_combo.findData(cur_m)
                if m_idx >= 0:
                    model_combo.setCurrentIndex(m_idx)
                model_combo.currentIndexChanged.connect(
                    lambda _idx, iid=item_id, cb=model_combo: self._on_online_item_field_changed(
                        iid, "model", str(cb.currentData() or "s2.1-pro-free")
                    )
                )
                fish_r.addWidget(model_combo, 1)
                self._online_model_combos[item_id] = model_combo

                fetch_btn = QPushButton(tr("ui_139", "🔄 Оновити голоси"))
                fetch_btn.setStyleSheet(_compact_inline_btn_css)
                fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                fetch_btn.setToolTip(tr("ui_155", "Завантажити ваші та популярні голоси з Fish Audio у список голосів"))
                fetch_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=fetch_btn: self._start_fetch_provider_catalog(
                        iid, btn, silent=False
                    )
                )
                fish_r.addWidget(fetch_btn)


                online_form.addRow(ref_lbl, fish_r)

                fish_hint = QLabel(
                    tr("ui_158", "💡 Поле «ID голосу» можна не заповнювати — "
                    "програма сама підтягне голоси у верхній список «Голос» (або вставте туди свій reference_id з сайту fish.audio).")
                )
                fish_hint.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
                fish_hint.setWordWrap(True)
                make_label_selectable(fish_hint)
                c_lay.addWidget(fish_hint)

            if prov_key == "google":
                paid_enabled = bool(item.get("paid_enabled", False))
                g_row = QHBoxLayout()
                g_row.setContentsMargins(0, 0, 0, 0)
                g_row.setSpacing(8)

                g_mod_lbl = QLabel(tr("ui_150", "Модель:"))
                g_mod_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")

                g_mod_combo = QComboBox()
                g_mod_combo.setMinimumWidth(120)
                g_mod_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                google_connected = self._online_catalog_connected.get(item_id, False) and bool(saved_key.strip())
                custom_v = list(item.get("custom_voices") or [])
                base_models = ["Chirp 3: HD", "WaveNet", "Standard", "Neural2", "Polyglot", "Studio"]
                if google_connected and paid_enabled:
                    base_models.extend(["Chirp HD", "Journey", "News", "Casual"])
                if google_connected:
                    g_mod_combo.addItem(tr("ui_159", "Усі доступні"), "all")
                seen_models = set(base_models)
                for cv in custom_v if google_connected else []:
                    m_name = str(cv.get("model", "")).strip()
                    if not m_name:
                        continue
                    if not paid_enabled and not bool(cv.get("is_free", True)):
                        continue
                    if m_name not in seen_models:
                        seen_models.add(m_name)
                        base_models.append(m_name)

                if google_connected:
                    for m_name in base_models:
                        g_mod_combo.addItem(m_name, m_name)
                g_mod_combo.setEnabled(g_mod_combo.count() > 0)

                cur_gm = str(item.get("model_filter", "all")).strip() or "all"
                gm_idx = g_mod_combo.findData(cur_gm)
                if gm_idx >= 0:
                    g_mod_combo.setCurrentIndex(gm_idx)

                def _on_g_model_changed(_idx: int, iid: str = item_id, cb: QComboBox = g_mod_combo) -> None:
                    self._on_online_item_field_changed(iid, "model_filter", str(cb.currentData() or "all"))
                    self._sync_tts_page_selectors()

                g_mod_combo.currentIndexChanged.connect(_on_g_model_changed)
                g_row.addWidget(g_mod_combo, 1)
                self._online_model_combos[item_id] = g_mod_combo

                g_fetch_btn = QPushButton(tr("ui_160", "🔄 Знайти голоси (API)"))
                g_fetch_btn.setStyleSheet(_compact_inline_btn_css)
                g_fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                g_fetch_btn.setToolTip(
                    tr("ui_161", "Завантажити моделі й голоси Google Cloud TTS з урахуванням мови, статі та тарифу")
                )
                g_fetch_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=g_fetch_btn: self._on_fetch_google_voices(iid, btn)
                )
                g_row.addWidget(g_fetch_btn)

                paid_btn = QPushButton(
                    tr("ui_162", "✅ Платний режим (Neural2 / Studio)") if paid_enabled else tr("ui_157", "💳 Перейти на платно")
                )
                paid_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                if paid_enabled:
                    paid_btn.setStyleSheet(
                        "QPushButton { background-color: #7C2D12; color: #FED7AA; border: 1px solid #EA580C; "
                        "border-radius: 8px; padding: 7px 8px; font-weight: 600; }"
                        "QPushButton:hover { background-color: #9A3412; }"
                    )
                    paid_btn.setToolTip(tr("ui_163", "Платні моделі (Neural2, Studio, Chirp HD тощо) увімкнено. Натисніть, щоб повернутися до безкоштовних."))
                else:
                    paid_btn.setStyleSheet(
                        "QPushButton { background-color: #1E293B; color: #FBBF24; border: 1px solid #B45309; "
                        "border-radius: 8px; padding: 7px 8px; font-weight: 600; }"
                        "QPushButton:hover { background-color: #334155; }"
                    )
                    paid_btn.setToolTip(tr("ui_164", "Відкрити платні моделі Google Cloud (Neural2, Studio, Polyglot тощо)"))

                paid_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=g_fetch_btn: self._on_toggle_google_paid_mode(iid, btn)
                )
                g_row.addWidget(paid_btn)

                online_form.addRow(g_mod_lbl, g_row)

                if bool(saved_key.strip()) and len(custom_v) > 0:
                    from core.tts_manager import GOOGLE_FREE_SAFE_LIMITS, load_google_month_usage_map
                    usage_map = load_google_month_usage_map()
                    active_model_f = str(item.get("model_filter", "all")).strip()
                    show_fam = active_model_f if active_model_f in GOOGLE_FREE_SAFE_LIMITS else "Chirp 3: HD"
                    used_c = int(usage_map.get(show_fam, 0))
                    lim_c = int(GOOGLE_FREE_SAFE_LIMITS.get(show_fam, 950_000))
                    quota_lbl = QLabel(
                        tr("ui_f_003", "📊 Ліміт ({fam}, скидання 1-го числа): {used} / {lim} симв. (запас -50 000)", fam=show_fam, used=f"{used_c:,}", lim=f"{lim_c:,}")
                        + (tr("ui_165", " • Захист вимкнено (Платний режим)") if paid_enabled else tr("ui_166", " • Захист від перевищення увімкнено"))
                    )
                    quota_lbl.setStyleSheet("color: #A5B4FC; font-size: 11.5px;")
                    quota_lbl.setWordWrap(True)
                    c_lay.addWidget(quota_lbl)

            if prov_key in ("elevenlabs", "openai", "gemini_tts"):
                api_row = QHBoxLayout()
                api_row.setContentsMargins(0, 0, 0, 0)
                api_row.setSpacing(8)

                if prov_key == "elevenlabs":
                    el_ref_lbl = QLabel(tr("ui_147", "ID голосу:"))
                    el_ref_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                    el_ref_tip = tr(
                        "ui_el_ref_tip",
                        "Необов’язкове поле. Вставте Voice ID з elevenlabs.io (три крапки → Copy Voice ID), якщо хочете використати конкретний голос. Якщо залишити порожнім, використається голос із верхнього списку «Голос».",
                    )
                    el_ref_lbl.setToolTip(el_ref_tip)

                    el_ref_edit = QLineEdit(str(item.get("reference_id", "")))
                    el_ref_edit.setMinimumWidth(120)
                    el_ref_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    el_ref_edit.setPlaceholderText(tr("ui_el_ref_ph", "Необов’язково"))
                    el_ref_edit.setToolTip(el_ref_tip)
                    el_ref_edit.textChanged.connect(
                        lambda val, iid=item_id: self._on_online_item_field_changed(iid, "reference_id", val.strip())
                    )
                    api_row.addWidget(el_ref_edit, 1)

                m_lbl = QLabel(tr("ui_150", "Модель:"))
                m_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                if prov_key == "elevenlabs":
                    api_row.addWidget(m_lbl)

                m_combo = QComboBox()
                m_combo.setMinimumWidth(100 if prov_key == "elevenlabs" else 120)
                m_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                models_connected = self._online_catalog_connected.get(item_id, False) and bool(saved_key.strip())
                disc_models = list(item.get("available_models") or [])
                all_models = disc_models if models_connected else []
                for m_val in all_models:
                    m_combo.addItem(m_val, m_val)
                m_combo.setEnabled(m_combo.count() > 0)
                if prov_key == "elevenlabs" and "eleven_flash_v2_5" in all_models:
                    default_pick = "eleven_flash_v2_5"
                else:
                    default_pick = all_models[0] if all_models else ""
                cur_m = str(item.get("model", "")).strip() or default_pick
                m_idx = m_combo.findData(cur_m)
                if m_idx >= 0:
                    m_combo.setCurrentIndex(m_idx)
                m_combo.currentIndexChanged.connect(
                    lambda _idx, iid=item_id, cb=m_combo, dflt=(all_models[0] if all_models else ""): self._on_online_item_field_changed(
                        iid, "model", str(cb.currentData() or dflt)
                    )
                )
                api_row.addWidget(m_combo, 1)
                self._online_model_combos[item_id] = m_combo

                u_fetch_btn = QPushButton(tr("ui_139", "🔄 Оновити голоси"))
                u_fetch_btn.setStyleSheet(_compact_inline_btn_css)
                u_fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                u_fetch_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=u_fetch_btn: self._start_fetch_provider_catalog(
                        iid, btn, silent=False
                    )
                )
                api_row.addWidget(u_fetch_btn)
                online_form.addRow(el_ref_lbl if prov_key == "elevenlabs" else m_lbl, api_row)

                if prov_key == "elevenlabs":
                    el_hint = QLabel(
                        tr(
                            "ui_el_hint",
                            "💡 Поле «ID голосу» можна не заповнювати — програма сама підтягне голоси у верхній список «Голос» (або вставте туди свій Voice ID з сайту elevenlabs.io).",
                        )
                    )
                    el_hint.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
                    el_hint.setWordWrap(True)
                    make_label_selectable(el_hint)
                    c_lay.addWidget(el_hint)

            if prov_key == "azure":
                az_row = QHBoxLayout()
                az_row.setContentsMargins(0, 0, 0, 0)
                az_row.setSpacing(8)

                reg_lbl = QLabel(tr("azure.card.region_lbl", "Регіон:"))
                reg_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")

                reg_combo = QComboBox()
                reg_combo.setEditable(True)
                reg_combo.setMinimumWidth(130)
                reg_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                for reg_val in AZURE_REGIONS:
                    reg_combo.addItem(reg_val, reg_val)
                cur_reg = str(item.get("region", "eastus") or "eastus").strip().lower()
                reg_idx = reg_combo.findText(cur_reg, Qt.MatchFlag.MatchFixedString)
                if reg_idx >= 0:
                    reg_combo.setCurrentIndex(reg_idx)
                else:
                    reg_combo.setEditText(cur_reg)
                reg_combo.currentTextChanged.connect(
                    lambda val, iid=item_id: self._on_azure_region_changed(iid, val.strip().lower() or "eastus")
                )
                az_row.addWidget(reg_combo, 1)

                az_fetch_btn = QPushButton(tr("ui_139", "🔄 Оновити голоси"))
                az_fetch_btn.setStyleSheet(_compact_inline_btn_css)
                az_fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                az_fetch_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=az_fetch_btn: self._start_fetch_provider_catalog(
                        iid, btn, silent=False
                    )
                )
                az_row.addWidget(az_fetch_btn)
                online_form.addRow(reg_lbl, az_row)

            c_cnt = len(list(item.get("custom_voices") or []))
            if c_cnt > 0:
                st_text = tr("ui_f_004", "🟢 Авто-пошук: знайдено {count} голосів з API", count=c_cnt)
            elif str(item.get("api_key", "")).strip():
                st_text = tr("ui_167", "🟡 Очікується авто-пошук голосів з API...")
            else:
                st_text = tr("ui_168", "⚪ Введіть API ключ — програма сама знайде доступні голоси та моделі")
            if prov_key == "azure":
                cur_style = str(item.get("style", "") or "").strip()
                if cur_style:
                    try:
                        cur_deg = float(item.get("style_degree", 1.0) or 1.0)
                    except (TypeError, ValueError):
                        cur_deg = 1.0
                    st_text += tr("azure.card.style_suffix", " • 🎭 Стиль: {style} ({deg}x)", style=cur_style, deg=f"{cur_deg:.2f}")
                elif not self._is_azure_item_connected(item) and not str(item.get("api_key", "")).strip():
                    st_text = tr("azure.card.enter_key_hint", "⚪ Введіть API ключ і регіон Azure Speech — після підключення з'явиться кнопка «Налаштування» стилів")
            st_lbl = QLabel(st_text)
            st_lbl.setWordWrap(True)
            st_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self._online_status_labels[item_id] = st_lbl
            if prov_key == "deepgram":
                dg_row = QHBoxLayout()
                dg_row.setContentsMargins(0, 0, 0, 0)
                dg_row.setSpacing(8)
                dg_row.addWidget(st_lbl, 1)
                dg_fetch_btn = QPushButton(tr("ui_139", "🔄 Оновити голоси"))
                dg_fetch_btn.setStyleSheet(_compact_inline_btn_css)
                dg_fetch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                dg_fetch_btn.clicked.connect(
                    lambda checked=False, iid=item_id, btn=dg_fetch_btn: self._start_fetch_provider_catalog(
                        iid, btn, silent=False
                    )
                )
                dg_row.addWidget(dg_fetch_btn)
                c_lay.addLayout(dg_row)
            else:
                c_lay.addWidget(st_lbl)

            self.online_cards_layout.addWidget(card)

    def _on_install_online_edge(self, item_id: str) -> None:
        if not self._ensure_language_confirmed():
            return
        ui = self._engine_cards_ui.get(item_id)
        if ui:
            ui["progress"].setVisible(True)
            ui["progress"].setValue(5)
            ui["prog_label"].setVisible(True)
            ui["prog_label"].setText(tr("ui_169", "Підготовка до встановлення edge-tts..."))
            btn: QPushButton = ui["action_btn"]  # type: ignore
            btn.setEnabled(False)
            btn.setText(tr("ui_170", "⏳ Встановлення..."))
            _fit_compact_action_btn(btn)
        tts_manager.install_edge_tts_library(item_id)

    def _build_silero_bot_card(self, c_lay: QVBoxLayout, item: Dict[str, Any], item_id: str, title_str: str) -> None:
        """Будує картку налаштувань та керування @silero_voice_bot (аналогічно TtsSileroCard з TTSBard)."""
        from core.telegram_silero import is_telethon_installed, telegram_silero

        card = c_lay.parentWidget()
        tg_installed = is_telethon_installed()
        tg_status = telegram_silero.get_cached_status()
        session_saved = bool(tg_status.get("session_exists", False))
        connected = bool(tg_status.get("connected", False))
        user_info = tg_status.get("user") or {}

        # Верхній рядок: Назва + Гайд + Видалити
        top_r = QHBoxLayout()
        top_r.setSpacing(8)
        t_lbl = QLabel(f"<b>{title_str}</b>")
        t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
        top_r.addWidget(t_lbl)
        top_r.addStretch(1)

        guide_btn = QPushButton(tr("ui_141", "📘 Гайд"))
        guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        guide_btn.setToolTip(tr("tg.card.guide_tooltip", "Як отримати API ID/Hash і підключити @silero_voice_bot"))
        guide_btn.clicked.connect(
            lambda checked=False: open_non_modal_dialog(
                self,
                ("api_guide", "silero_bot"),
                lambda: self._create_api_guide_dialog("silero_bot"),
            )
        )
        top_r.addWidget(guide_btn)

        del_btn = QPushButton(tr("ui_137", "Видалити"))
        del_btn.setProperty("class", "dangerBtn")
        del_btn.setMinimumWidth(96)
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setToolTip(tr("tg.card.delete_tooltip", "Видалити Silero Bot (Telegram) зі списку"))
        del_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_delete_online_item(iid))
        top_r.addWidget(del_btn)
        c_lay.addLayout(top_r)

        guide_btn.ensurePolished()
        del_btn.ensurePolished()
        guide_width = guide_btn.sizeHint().width()
        delete_width = del_btn.sizeHint().width()

        if not tg_installed:
            inst_r = QHBoxLayout()
            inst_r.setSpacing(8)
            inst_lbl = QLabel(tr("tg.card.telethon_needed", "⚪ Для роботи з Telegram потрібна бібліотека Telethon"))
            inst_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
            inst_r.addWidget(inst_lbl, 1)

            inst_btn = QPushButton(tr("tg.card.install_telethon", "📦 Встановити Telethon"))
            inst_btn.setProperty("class", "primaryBtn")
            inst_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            inst_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_install_telethon(iid))
            inst_r.addWidget(inst_btn)
            c_lay.addLayout(inst_r)

            prog_bar = QProgressBar()
            prog_bar.setRange(0, 100)
            prog_bar.setValue(0)
            prog_bar.setVisible(False)
            c_lay.addWidget(prog_bar)

            prog_lbl = QLabel("")
            prog_lbl.setProperty("class", "muted")
            prog_lbl.setWordWrap(True)
            prog_lbl.setVisible(False)
            c_lay.addWidget(prog_lbl)

            self._engine_cards_ui[item_id] = {
                "progress": prog_bar,
                "prog_label": prog_lbl,
                "action_btn": inst_btn,
            }
            return

        # Статус підключення Telegram + кнопки Підключити / Перепідключити / Вийти
        conn_r = QHBoxLayout()
        conn_r.setSpacing(8)
        if connected:
            name_parts = [str(user_info.get("first_name") or "").strip(), str(user_info.get("last_name") or "").strip()]
            full_name = " ".join(p for p in name_parts if p).strip() or "Telegram"
            uname = str(user_info.get("username") or "").strip()
            disp = f"{full_name} (@{uname})" if uname else full_name
            conn_lbl = QLabel(tr("tg.card.connected_as", "🟢 Підключено: {user}", user=disp))
            conn_lbl.setStyleSheet("color: #34D399; font-size: 13px; font-weight: 600;")
            conn_r.addWidget(conn_lbl, 1)

            reconn_btn = QPushButton(tr("tg.card.reconnect", "🔄 Перепідключити"))
            reconn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reconn_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_silero_reconnect(iid))
            conn_r.addWidget(reconn_btn)

            logout_btn = QPushButton(tr("tg.card.sign_out", "Вийти"))
            logout_btn.setProperty("class", "dangerBtn")
            logout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            logout_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_silero_sign_out(iid))
            conn_r.addWidget(logout_btn)
        else:
            if self._silero_connecting:
                conn_lbl = QLabel(tr("tg.card.connecting", "⏳ Підключення до Telegram..."))
                conn_lbl.setStyleSheet("color: #A5B4FC; font-size: 13px; font-weight: 600;")
            else:
                conn_lbl = QLabel(
                    tr("tg.card.session_saved_disconnected", "🟡 Збережена сесія (не підключено)")
                    if session_saved
                    else tr("tg.card.not_connected", "⚪ Telegram не підключено")
                )
                conn_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
            conn_r.addWidget(conn_lbl, 1)

            if session_saved and telegram_silero.has_effective_credentials():
                reconn_btn = QPushButton(tr("tg.card.reconnect", "🔄 Перепідключити"))
                reconn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                reconn_btn.setEnabled(not self._silero_connecting)
                reconn_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_silero_reconnect(iid))
                conn_r.addWidget(reconn_btn)

            conn_btn = QPushButton(tr("tg.card.connect", "Підключити Telegram"))
            conn_btn.setProperty("class", "primaryBtn")
            conn_btn.setFixedWidth(guide_width + top_r.spacing() + delete_width)
            conn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            conn_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_silero_connect_dialog(iid))
            conn_r.addWidget(conn_btn)
        c_lay.addLayout(conn_r)
        if not connected:
            _TelegramConnectWidthSync(card, guide_btn, del_btn, conn_btn, top_r.spacing())

        if self._silero_error:
            err_lbl = QLabel(f"⚠️ {self._silero_error}")
            err_lbl.setWordWrap(True)
            err_lbl.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            c_lay.addWidget(err_lbl)

        proxy_r = QHBoxLayout()
        proxy_r.setSpacing(8)
        proxy_lbl = QLabel(tr("tg.card.proxy", "Проксі:"))
        proxy_lbl.setStyleSheet("color: #CBD5E1; font-size: 12.5px;")
        proxy_r.addWidget(proxy_lbl)
        proxy_combo = QComboBox()
        proxy_combo.setMinimumWidth(145)
        proxy_combo.addItem(tr("tg.card.proxy_none", "Ні"), "none")
        proxy_combo.addItem("SOCKS5", "socks5")
        proxy_combo.addItem("MTProxy", "mtproxy")
        proxy_mode = str(item.get("proxy_mode", "none") or "none").strip().lower()
        if proxy_mode == "auto":
            proxy_mode = "none"
            self._on_online_item_field_changed(item_id, "proxy_mode", proxy_mode)
        proxy_index = proxy_combo.findData(proxy_mode)
        proxy_combo.setCurrentIndex(proxy_index if proxy_index >= 0 else 0)
        proxy_combo.currentIndexChanged.connect(
            lambda _index, iid=item_id, cb=proxy_combo: self._on_silero_proxy_mode_changed(
                iid, str(cb.currentData() or "none")
            )
        )
        proxy_r.addWidget(proxy_combo)
        proxy_r.addStretch(1)
        c_lay.addLayout(proxy_r)

        if not connected:
            return

        # Рядок лімітів (/limits)
        lim_r = QHBoxLayout()
        lim_r.setSpacing(8)
        if self._silero_limits:
            v_lim = self._silero_limits.get("voices", "—")
            r_ts = self._silero_limits.get("reset_timestamp", "")
            lim_txt = tr("tg.card.limits_val", "📊 Ліміт символів: {voices}", voices=v_lim)
            if r_ts:
                lim_txt += tr("tg.card.limits_reset", " · оновлення {when}", when=r_ts)
        else:
            lim_txt = tr("tg.card.limits_empty", "📊 Ліміт символів: —")
        lim_lbl = QLabel(lim_txt)
        lim_lbl.setStyleSheet("color: #A5B4FC; font-size: 12.5px;")
        lim_r.addWidget(lim_lbl)
        lim_r.addWidget(
            HelpButton(
                tr("tg.card.limits_help_title", "Денний ліміт @silero_voice_bot"),
                tr(
                    "tg.card.limits_help_body",
                    "<b>Що це показує?</b><br>"
                    "Залишок безкоштовних озвучок і символів на сьогодні у боті @silero_voice_bot та час оновлення ліміту.<br><br>"
                    "• Ліміт прив'язаний до вашого Telegram-акаунту.<br>"
                    "• Натисніть <b>«🔄 Оновити ліміти»</b>, щоб побачити актуальний залишок.<br><br>"
                    "<i>Коли ліміт вичерпано, можна перемкнутися на Запасний TTS.</i>",
                ),
            )
        )
        lim_r.addStretch(1)

        lim_btn = QPushButton(tr("tg.card.refresh_limits", "🔄 Оновити ліміти"))
        lim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        lim_btn.setToolTip(tr("tg.card.refresh_limits_tip", "Запитати у бота актуальний залишок добового ліміту (/limits)"))
        lim_btn.clicked.connect(lambda checked=False, btn=lim_btn: self._on_silero_refresh_limits(btn))
        lim_r.addWidget(lim_btn)
        c_lay.addLayout(lim_r)

        # Рядок поточного голосу бота (/speaker) + додавання збережених голосів
        vh_r = QHBoxLayout()
        vh_r.setSpacing(8)
        cur_v = self._silero_current_voice
        if cur_v and cur_v.get("id"):
            v_str = tr("tg.card.cur_voice", "🎙️ Поточний голос бота: {id} ({name})", id=cur_v["id"], name=cur_v.get("name", cur_v["id"]))
        else:
            v_str = tr("tg.card.saved_voices_hdr", "🎙️ Збережені голоси @silero_voice_bot:")
        vh_lbl = QLabel(v_str)
        vh_lbl.setStyleSheet("color: #E2E8F0; font-size: 12.5px; font-weight: 600;")
        vh_lbl.setWordWrap(True)
        vh_r.addWidget(vh_lbl, 1)
        vh_r.addWidget(
            HelpButton(
                tr("tg.card.voices_help_title", "Голоси @silero_voice_bot"),
                tr(
                    "tg.card.voices_help_body",
                    "<b>Як керувати голосами бота:</b><br><br>"
                    "• <b>🔄 З бота (/speaker)</b> — підтягує голос, який зараз вибрано у вашому чаті з @silero_voice_bot.<br>"
                    "• <b>+ Додати голос</b> — додає інший голос за кодом (список кодів дивіться у бота командою <code>/speakers</code>, напр. <code>hamster_clerk</code>, <code>rene</code>, <code>baya</code>).<br>"
                    "• У списку нижче можна у 1 клік обрати активний голос або видалити зайві.",
                ),
            )
        )

        sync_v_btn = QPushButton(tr("tg.card.sync_bot_voice", "🔄 З бота (/speaker)"))
        sync_v_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sync_v_btn.setToolTip(tr("tg.card.sync_bot_voice_tip", "Підтягнути поточний активний голос із бота @silero_voice_bot"))
        sync_v_btn.clicked.connect(lambda checked=False, iid=item_id, btn=sync_v_btn: self._on_silero_refresh_voice(iid, btn))
        vh_r.addWidget(sync_v_btn)

        add_v_btn = QPushButton(tr("tg.card.add_voice", "+ Додати голос"))
        add_v_btn.setProperty("class", "primaryBtn")
        add_v_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_v_btn.setToolTip(tr("tg.card.add_voice_tip", "Додати голос @silero_voice_bot за кодом (напр. hamster_clerk, rene, baya)"))
        add_v_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_silero_add_voice(iid))
        vh_r.addWidget(add_v_btn)
        c_lay.addLayout(vh_r)

        saved_voices = list(item.get("saved_voices") or [])
        if saved_voices:
            sv_box = QFrame()
            sv_box.setObjectName("sileroVoicesBox")
            sv_box.setStyleSheet(
                "#sileroVoicesBox { background-color: #191E2D; border: 1px solid #2D354D; border-radius: 8px; }"
            )
            sv_lay = QVBoxLayout(sv_box)
            sv_lay.setContentsMargins(10, 8, 10, 8)
            sv_lay.setSpacing(6)

            sv_title = QLabel(tr("tg.card.saved_voices_list", "Збережені голоси для швидкого перемикання:"))
            sv_title.setStyleSheet("color: #94A3B8; font-size: 11.5px; font-weight: 600;")
            sv_lay.addWidget(sv_title)

            cur_bot_id = str((cur_v or {}).get("id", "")).strip().lower()
            for sv in saved_voices:
                vid = str(sv.get("id", "")).strip()
                if not vid:
                    continue
                vdesc = str(sv.get("description", "")).strip()
                vrow = QHBoxLayout()
                vrow.setSpacing(8)
                is_cur = vid.lower() == cur_bot_id
                prefix = "✅ " if is_cur else "• "
                vlbl = QLabel(f"{prefix}{vid}" + (f" ({vdesc})" if vdesc else ""))
                vlbl.setStyleSheet("color: #34D399; font-weight: 600;" if is_cur else "color: #CBD5E1;")
                vrow.addWidget(vlbl, 1)

                if is_cur:
                    use_btn = QPushButton(tr("tg.card.active_voice", "✓ Активний"))
                    use_btn.setEnabled(False)
                    use_btn.setToolTip(tr("tg.card.active_voice_tip", "Цей голос зараз активний у @silero_voice_bot"))
                    use_btn.setStyleSheet(
                        "QPushButton { background-color: #13392D; color: #34D399; border: 1px solid #1F6F54; "
                        "border-radius: 6px; padding: 4px 10px; font-weight: 600; }"
                    )
                else:
                    use_btn = QPushButton(tr("tg.card.use_voice", "Обрати"))
                    use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    use_btn.setToolTip(tr("tg.card.use_voice_tip", "Увімкнути цей голос у боті @silero_voice_bot"))
                    use_btn.clicked.connect(lambda checked=False, iid=item_id, vc=vid, btn=use_btn: self._on_silero_select_voice(iid, vc, btn))
                vrow.addWidget(use_btn)

                rm_btn = QPushButton(tr("tg.card.remove_voice", "Прибрати"))
                rm_btn.setProperty("class", "dangerBtn")
                rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                rm_btn.setToolTip(tr("tg.card.remove_voice_tip", "Прибрати цей голос зі списку збережених"))
                rm_btn.clicked.connect(lambda checked=False, iid=item_id, vc=vid: self._on_silero_remove_voice(iid, vc))
                vrow.addWidget(rm_btn)
                sv_lay.addLayout(vrow)

            c_lay.addWidget(sv_box)
        else:
            empty_lbl = QLabel(
                tr("tg.card.no_saved_voices", "Список голосів порожній — натисніть «🔄 З бота (/speaker)» або «+ Додати голос» (код виду hamster_clerk, rene, baya).")
            )
            empty_lbl.setWordWrap(True)
            empty_lbl.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
            c_lay.addWidget(empty_lbl)

    def _on_install_telethon(self, item_id: str) -> None:
        ui = self._engine_cards_ui.get(item_id)
        if ui:
            ui["progress"].setVisible(True)
            ui["progress"].setValue(10)
            ui["prog_label"].setVisible(True)
            ui["prog_label"].setText(tr("tg.dl.telethon_installing", "Встановлення бібліотеки Telethon..."))
            btn: QPushButton = ui["action_btn"]  # type: ignore
            btn.setEnabled(False)
        tts_manager.install_telethon_library(item_id)

    def _auto_connect_silero_bot(self) -> None:
        if hasattr(self, "_ensure_tts_tab_built"):
            self._ensure_tts_tab_built(1)
        if self._silero_connecting:
            return
        if str(config.get("app_language", "en")).strip().lower() != "ru":
            return
        from core.telegram_silero import is_telethon_installed, telegram_silero

        if telegram_silero.get_cached_status().get("connected"):
            return
        items = [x for x in config.get("online_items", []) if str(x.get("provider", "")) == "silero_bot"]
        if not items or not is_telethon_installed() or not telegram_silero.has_saved_session():
            return
        item = items[0]
        if not telegram_silero.has_effective_credentials():
            return

        self._silero_connecting = True
        self._rebuild_online_cards()

        def _done(res: Any, err: str) -> None:
            self._silero_connecting = False
            if err:
                print(f"[TelegramSilero] Auto-connect error: {err}")
                self._silero_error = err
            elif isinstance(res, dict) and res.get("connected"):
                self._silero_error = ""
                self._silero_fetch_initial_meta(str(item.get("id", "")))
            self._rebuild_online_cards()
            self._sync_tts_page_selectors()

        run_in_background(self, telegram_silero.connect_existing, _done)

    def _silero_fetch_initial_meta(self, item_id: str) -> None:
        from core.telegram_silero import telegram_silero

        def _done_limits(res: Any, _err: str) -> None:
            if isinstance(res, dict):
                self._silero_limits = res
                self._rebuild_online_cards()

        def _done_voice(res: Any, _err: str) -> None:
            if isinstance(res, dict) and res.get("id"):
                self._silero_current_voice = res
                self._ensure_silero_voice_saved(item_id, res["id"], res.get("name", ""))
                self._rebuild_online_cards()
                self._sync_tts_page_selectors()

        run_in_background(self, telegram_silero.get_limits, _done_limits)
        run_in_background(self, telegram_silero.get_current_voice_from_history, _done_voice)

    def _ensure_silero_voice_saved(self, item_id: str, voice_id: str, desc: str = "") -> None:
        vid = str(voice_id or "").strip().lower()
        if not vid:
            return
        items = list(config.get("online_items", []))
        changed = False
        for x in items:
            if str(x.get("id")) == item_id:
                sv = list(x.get("saved_voices") or [])
                if not any(str(v.get("id", "")).strip().lower() == vid for v in sv):
                    sv.append({"id": vid, "description": desc})
                    x["saved_voices"] = sv
                    changed = True
                break
        if changed:
            config.set("online_items", items)

    def _on_silero_connect_dialog(self, item_id: str) -> None:
        from ui.dialogs import TelegramAuthDialog

        dlg = TelegramAuthDialog(item_id, self)
        if dlg.exec() == TelegramAuthDialog.DialogCode.Accepted:
            self._silero_error = ""
            config.set("active_engine", f"online:{item_id}")
            self._silero_fetch_initial_meta(item_id)
            self._rebuild_online_cards()
            self._sync_tts_page_selectors()

    def _on_silero_reconnect(self, item_id: str) -> None:
        if self._silero_connecting:
            return
        from core.telegram_silero import telegram_silero

        self._silero_error = ""
        self._silero_connecting = True
        self._rebuild_online_cards()

        def _done(res: Any, err: str) -> None:
            self._silero_connecting = False
            if err:
                self._silero_error = err
            elif isinstance(res, dict) and res.get("connected"):
                self._silero_fetch_initial_meta(item_id)
            elif isinstance(res, dict) and res.get("state") == "auth_required":
                self._rebuild_online_cards()
                self._on_silero_connect_dialog(item_id)
                return
            self._rebuild_online_cards()
            self._sync_tts_page_selectors()

        run_in_background(self, telegram_silero.connect_existing, _done)

    def _on_silero_sign_out(self, item_id: str) -> None:
        ans = QMessageBox.question(
            self,
            tr("tg.card.sign_out_title", "Вийти з Telegram"),
            tr("tg.card.sign_out_confirm", "Завершити поточну Telegram-сесію та видалити локальний файл сесії?"),
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        from core.telegram_silero import telegram_silero

        def _done(_res: Any, err: str) -> None:
            self._silero_limits = None
            self._silero_current_voice = None
            self._silero_error = err or ""
            self._rebuild_online_cards()
            self._sync_tts_page_selectors()

        run_in_background(self, telegram_silero.sign_out, _done)

    def _on_silero_refresh_limits(self, btn: QPushButton) -> None:
        from core.telegram_silero import telegram_silero

        btn.setEnabled(False)

        def _done(res: Any, err: str) -> None:
            btn.setEnabled(True)
            if err:
                self._silero_error = err
            elif isinstance(res, dict):
                self._silero_error = ""
                self._silero_limits = res
            self._rebuild_online_cards()

        run_in_background(self, telegram_silero.get_limits, _done)

    def _on_silero_refresh_voice(self, item_id: str, btn: QPushButton) -> None:
        from core.telegram_silero import telegram_silero

        btn.setEnabled(False)

        def _done(res: Any, err: str) -> None:
            btn.setEnabled(True)
            if err:
                self._silero_error = err
            elif isinstance(res, dict) and res.get("id"):
                self._silero_error = ""
                self._silero_current_voice = res
                self._ensure_silero_voice_saved(item_id, res["id"], res.get("name", ""))
                self._sync_tts_page_selectors()
            self._rebuild_online_cards()

        run_in_background(self, telegram_silero.get_current_voice, _done)

    def _refresh_silero_ui_deferred(self) -> None:
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

    def _on_tg_bot_voice_detected(self, voice_id: str) -> None:
        vid = str(voice_id or "").strip().lower()
        if not vid:
            return
        items = [x for x in config.get("online_items", []) if str(x.get("provider", "")) == "silero_bot"]
        if not items:
            return
        item = items[0]
        item_id = str(item.get("id", ""))
        self._ensure_silero_voice_saved(item_id, vid, "")
        sv = next((v for v in (item.get("saved_voices") or []) if str(v.get("id", "")).lower() == vid), {})
        desc = str(sv.get("description") or "").strip()
        self._silero_current_voice = {"id": vid, "name": desc or vid}
        config.update({"active_engine": f"online:{item_id}", "active_voice": vid})
        active_dlg = getattr(self, "_active_silero_add_dlg", None)
        if active_dlg is not None:
            self._active_silero_add_dlg = None
            QTimer.singleShot(0, active_dlg.accept)
        QTimer.singleShot(0, self._refresh_silero_ui_deferred)

    def _on_silero_add_voice(self, item_id: str) -> None:
        from ui.dialogs import AddSileroVoiceDialog

        if not QDesktopServices.openUrl(QUrl("tg://resolve?domain=silero_voice_bot&startapp")):
            QDesktopServices.openUrl(QUrl("https://t.me/silero_voice_bot?startapp"))
        item = next((x for x in config.get("online_items", []) if str(x.get("id")) == item_id), {})
        existing = [str(v.get("id", "")) for v in (item.get("saved_voices") or [])]
        dlg = AddSileroVoiceDialog(existing, self)
        self._active_silero_add_dlg = dlg
        try:
            res_code = dlg.exec()
        finally:
            if getattr(self, "_active_silero_add_dlg", None) is dlg:
                self._active_silero_add_dlg = None
        if res_code == AddSileroVoiceDialog.DialogCode.Accepted and dlg.added_voice:
            vid = dlg.added_voice["id"]
            desc = dlg.added_voice.get("description", "")
            self._ensure_silero_voice_saved(item_id, vid, desc)
            self._silero_current_voice = {"id": vid, "name": desc or vid}
            config.update({"active_engine": f"online:{item_id}", "active_voice": vid})
            QTimer.singleShot(0, self._refresh_silero_ui_deferred)

    def _on_silero_select_voice(self, item_id: str, voice_code: str, btn: QPushButton) -> None:
        from core.telegram_silero import telegram_silero

        btn.setEnabled(False)

        def _done(res: Any, err: str) -> None:
            try:
                btn.setEnabled(True)
            except RuntimeError:
                pass
            if err:
                QMessageBox.warning(self, tr("common.error", "Помилка"), err)
                return
            ok, msg = res
            if not ok:
                QMessageBox.warning(self, tr("common.error", "Помилка"), msg)
                return
            item = next((x for x in config.get("online_items", []) if str(x.get("id")) == item_id), {})
            sv = next((v for v in (item.get("saved_voices") or []) if str(v.get("id", "")).lower() == msg.lower()), {})
            self._silero_current_voice = {"id": msg, "name": str(sv.get("description") or msg)}
            config.update({"active_engine": f"online:{item_id}", "active_voice": msg})
            QTimer.singleShot(0, self._refresh_silero_ui_deferred)

        run_in_background(self, lambda: telegram_silero.set_speaker(voice_code), _done)

    def _on_silero_remove_voice(self, item_id: str, voice_code: str) -> None:
        if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.delete_voice", "Точно прибрати цей голос зі списку?")) != QMessageBox.StandardButton.Yes:
            return
        items = list(config.get("online_items", []))
        for x in items:
            if str(x.get("id")) == item_id:
                x["saved_voices"] = [
                    v for v in (x.get("saved_voices") or [])
                    if str(v.get("id", "")).strip().lower() != voice_code.strip().lower()
                ]
                break
        config.set("online_items", items)
        QTimer.singleShot(0, self._refresh_silero_ui_deferred)

    def _open_online_voice_samples_dialog(self) -> None:
        from ui.dialogs import OnlineVoiceSamplesDialog

        initial_prov = str(self.online_add_combo.currentData() or "").strip() if hasattr(self, "online_add_combo") else ""
        OnlineVoiceSamplesDialog(self, initial_provider=initial_prov).exec()

    def _on_add_online_provider(self) -> None:
        prov_key = str(self.online_add_combo.currentData())
        prov_spec = ONLINE_PROVIDERS.get(prov_key)
        if not prov_spec:
            return
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        # Each online provider can be configured only once.
        if any(str(item.get("provider", "")).strip() == prov_key for item in items if isinstance(item, dict)):
            self._populate_online_add_combo()
            return

        base_title = prov_spec["title"]
        same_count = sum(1 for x in items if x.get("provider") == prov_key)
        title = base_title if same_count == 0 else f"{base_title} #{same_count + 1}"
        new_id = f"{prov_key}_{int(QTimer().remainingTime())}_{len(items) + 1}_{id(title) % 10000}"

        new_entry: Dict[str, Any] = {
            "id": new_id,
            "provider": prov_key,
            "title": title,
            "api_key": "",
        }
        if prov_key == "edge":
            new_entry["installed"] = False
        elif prov_key == "silero_bot":
            new_entry["saved_voices"] = []
            new_entry["proxy_mode"] = "socks5" if bool(config.get("use_socks5_proxy", False)) else "none"
        elif prov_key == "fish_audio":
            new_entry["model"] = "s2.1-pro-free"
            new_entry["available_models"] = list(FISH_AUDIO_API_MODELS)
        elif prov_key == "azure":
            new_entry["region"] = "eastus"
            new_entry["style"] = ""
            new_entry["style_degree"] = 1.0
            new_entry["role"] = ""
            new_entry["pitch_pct"] = 0
        elif prov_key == "local_tts_api":
            new_entry["base_url"] = str(prov_spec.get("default_base_url", "http://127.0.0.1:8880/v1"))
            new_entry["model"] = str(prov_spec.get("default_model", "kokoro"))
            new_entry["custom_voice"] = ""

        items.append(new_entry)
        config.set("online_items", items)
        if prov_key not in ("edge", "silero_bot"):
            config.set("active_engine", f"online:{new_id}")
        self._populate_online_add_combo()
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

    def _on_delete_online_item(self, item_id: str) -> None:
        all_items = list(config.get("online_items", []))
        removed = next((x for x in all_items if str(x.get("id")) == item_id), None)
        removed_title = (
            "Google AI Studio (Gemini TTS)"
            if removed and str(removed.get("provider", "")) == "gemini_tts"
            else (
                tr("local_tts.card.title", "Локальний TTS-сервер (OpenAI API)")
                if removed and str(removed.get("provider", "")) == "local_tts_api"
                else str((removed or {}).get("title", (removed or {}).get("provider", "")))
            )
        )
        if removed and QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.delete_service", "Точно видалити сервіс «{name}»?", name=removed_title)) != QMessageBox.StandardButton.Yes:
            return
        old_t = self._api_debounce_timers.pop(item_id, None)
        if old_t is not None:
            old_t.stop()
            old_t.deleteLater()
        self._online_catalog_connected.pop(item_id, None)
        self._azure_settings_btns.pop(item_id, None)
        items: List[Dict[str, Any]] = [x for x in all_items if str(x.get("id")) != item_id]
        config.set("online_items", items)
        self._populate_online_add_combo()
        if removed and removed.get("provider") == "silero_bot":
            from core.telegram_silero import telegram_silero
            run_in_background(self, telegram_silero.disconnect, lambda _r, _e: None)
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

    def _is_azure_item_connected(self, item: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(item, dict):
            return False
        item_id = str(item.get("id", "")).strip()
        if not item_id or str(item.get("provider", "")).strip() != "azure":
            return False
        if not str(item.get("api_key", "")).strip():
            return False
        return bool(self._online_catalog_connected.get(item_id, False) or item.get("custom_voices"))

    def _refresh_azure_settings_visibility(self, item_id: str) -> None:
        item = next((x for x in config.get("online_items", []) if isinstance(x, dict) and str(x.get("id", "")) == item_id), None)
        connected = self._is_azure_item_connected(item)
        btn = self._azure_settings_btns.get(item_id)
        if btn is not None:
            try:
                btn.setVisible(connected)
            except RuntimeError:
                pass
        self._sync_active_engine_settings_btn()

    def _schedule_online_catalog_debounce(self, item_id: str) -> None:
        st_lbl = self._online_status_labels.get(item_id)
        if st_lbl is not None:
            try:
                st_lbl.setText(tr("ui_171", "⏳ Автоматичний пошук голосів і моделей через API..."))
            except RuntimeError:
                pass
        old_t = self._api_debounce_timers.get(item_id)
        if old_t is not None:
            old_t.stop()
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(lambda iid=item_id: self._start_fetch_provider_catalog(iid, None, silent=True))
        self._api_debounce_timers[item_id] = t
        t.start(900)

    def _on_azure_region_changed(self, item_id: str, new_region: str) -> None:
        self._online_catalog_connected[item_id] = False
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        api_key = ""
        for x in items:
            if str(x.get("id")) == item_id:
                x["region"] = new_region
                x["custom_voices"] = []
                api_key = str(x.get("api_key", "")).strip()
                break
        config.set("online_items", items)
        self._refresh_azure_settings_visibility(item_id)
        if len(api_key) >= 12:
            self._schedule_online_catalog_debounce(item_id)

    def _on_online_item_key_changed(self, item_id: str, new_key: str) -> None:
        clean_key = new_key.strip()
        self._online_catalog_connected[item_id] = False
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        prov = ""
        for x in items:
            if str(x.get("id")) == item_id:
                prov = str(x.get("provider", "")).strip()
                x["api_key"] = clean_key
                x["available_models"] = []
                if prov == "azure":
                    x["custom_voices"] = []
                break
        config.set("online_items", items)
        if prov == "azure":
            self._refresh_azure_settings_visibility(item_id)
        combo = self._online_model_combos.get(item_id)
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
            combo.setEnabled(False)

        if len(clean_key) >= 12:
            self._schedule_online_catalog_debounce(item_id)
        else:
            st_lbl = self._online_status_labels.get(item_id)
            if st_lbl is not None:
                try:
                    if prov == "azure":
                        st_lbl.setText(tr("azure.card.enter_key_hint", "⚪ Введіть API ключ і регіон Azure Speech — після підключення з'явиться кнопка «Налаштування» стилів"))
                    else:
                        st_lbl.setText(tr("ui_228", "⚪ Введіть API ключ — список моделей підтягнеться автоматично"))
                except RuntimeError:
                    pass

    def _on_online_item_field_changed(self, item_id: str, field: str, value: Any) -> None:
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        for x in items:
            if str(x.get("id")) == item_id:
                x[field] = value
                break
        config.set("online_items", items)

    def _on_silero_proxy_mode_changed(self, item_id: str, mode: str) -> None:
        """Застосовує вибір проксі Silero та відкриває потрібні глобальні налаштування."""
        mode = str(mode or "none").strip().lower()
        if mode not in ("none", "socks5", "mtproxy"):
            mode = "none"
        self._on_online_item_field_changed(item_id, "proxy_mode", mode)

        if mode == "none":
            self._on_socks5_toggled(False)
            return
        if mode == "mtproxy":
            host = str(config.get("mtproxy_host", "") or "").strip()
            secret = str(config.get("mtproxy_secret", "") or "").strip()
            try:
                port = int(config.get("mtproxy_port", 8888) or 8888)
            except (TypeError, ValueError):
                port = 0
            if not host or not secret or not 1 <= port <= 65535:
                self._open_socks5_settings_dialog()
            return

        self._silero_socks5_settings_pending = True
        self._on_socks5_toggled(True)

    def _on_fetch_fish_audio_voices(self, item_id: str, btn: QPushButton) -> None:
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), None)
        api_key = str((item or {}).get("api_key", "")).strip()
        if not api_key:
            QMessageBox.warning(self, "Fish Audio API", tr("ui_172", "Спочатку введіть API ключ Fish Audio."))
            return

        btn.setEnabled(False)
        btn.setText(tr("ui_173", "⏳ Завантаження..."))

        def _worker() -> None:
            try:
                voices = tts_manager.fetch_fish_audio_voices(api_key)
                self._safe_emit(self.fish_voices_fetched, item_id, voices, "", btn)
            except Exception as exc:
                self._safe_emit(self.fish_voices_fetched, item_id, [], str(exc), btn)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_fish_voices_fetched(self, item_id: str, voices: object, err: str, btn: object) -> None:
        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(True)
                btn.setText(tr("ui_139", "🔄 Оновити голоси"))
            except RuntimeError:
                pass

        if err:
            QMessageBox.warning(self, "Fish Audio API", tr("ui_f_005", "Не вдалося завантажити голоси:\n{err}", err=err))
            return
        voice_list = list(voices) if isinstance(voices, list) else []
        if not voice_list:
            QMessageBox.information(self, "Fish Audio API", tr("ui_174", "Список голосів порожній."))
            return

        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        for x in items:
            if str(x.get("id")) == item_id:
                x["custom_voices"] = voice_list
                break
        config.set("online_items", items)
        self._sync_tts_page_selectors()
        QMessageBox.information(
            self,
            "Fish Audio API",
            tr("ui_f_006", "Завантажено {count} голосів. Вони вже доступні у випадаючому списку «Голос».", count=len(voice_list)),
        )

    def _on_fetch_google_voices(self, item_id: str, btn: QPushButton) -> None:
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), None)
        api_key = str((item or {}).get("api_key", "")).strip()
        if not api_key:
            QMessageBox.warning(self, "Google Cloud TTS API", tr("ui_175", "Спочатку введіть API ключ Google Cloud TTS."))
            return

        self._online_catalog_connected[item_id] = False
        for current in items:
            if str(current.get("id")) == item_id:
                current["available_models"] = []
                break
        config.set("online_items", items)
        combo = self._online_model_combos.get(item_id)
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
            combo.setEnabled(False)

        btn.setEnabled(False)
        btn.setText(tr("ui_176", "⏳ Пошук..."))

        def _worker() -> None:
            try:
                voices = tts_manager.fetch_google_cloud_voices(api_key)
                self._safe_emit(self.google_voices_fetched, item_id, voices, "", btn)
            except Exception as exc:
                self._safe_emit(self.google_voices_fetched, item_id, [], str(exc), btn)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_google_voices_fetched(self, item_id: str, voices: object, err: str, btn: object) -> None:
        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(True)
                btn.setText(tr("ui_160", "🔄 Знайти голоси (API)"))
            except RuntimeError:
                pass

        if err:
            self._online_catalog_connected[item_id] = False
            items = list(config.get("online_items", []))
            for current in items:
                if str(current.get("id")) == item_id:
                    current["available_models"] = []
                    break
            config.set("online_items", items)
            combo = self._online_model_combos.get(item_id)
            if combo is not None:
                combo.blockSignals(True)
                combo.clear()
                combo.blockSignals(False)
                combo.setEnabled(False)
            QMessageBox.warning(self, "Google Cloud TTS API", tr("ui_f_005", "Не вдалося завантажити голоси:\n{err}", err=err))
            return
        voice_list = list(voices) if isinstance(voices, list) else []
        self._online_catalog_connected[item_id] = True
        if not voice_list:
            self._rebuild_online_cards()
            QMessageBox.information(self, "Google Cloud TTS API", tr("ui_174", "Список голосів порожній."))
            return

        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        paid_enabled = False
        for x in items:
            if str(x.get("id")) == item_id:
                x["custom_voices"] = voice_list
                paid_enabled = bool(x.get("paid_enabled", False))
                break
        config.set("online_items", items)
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

        matched_count = len(tts_manager.get_voices_for_engine(f"online:{item_id}"))
        mode_note = (
            tr("ui_177", "Увімкнено платний режим (без блокування за лімітом, доступні також Chirp HD, Journey тощо).")
            if paid_enabled
            else tr("ui_178", "Увімкнено захист безкоштовного ліміту (запас -50 000 симв., скидання 1-го числа): "
                 "Chirp 3: HD / Neural2 / Polyglot / Studio — 950k, WaveNet / Standard — 3.95M.")
        )
        QMessageBox.information(
            self,
            "Google Cloud TTS API",
            tr("ui_f_007", "Отримано з API: {total} голосів.\nДоступно за поточними фільтрами (мова/стать/режим): {matched}.\n\n{mode_note}", total=len(voice_list), matched=matched_count, mode_note=mode_note),
        )

    def _on_toggle_google_paid_mode(self, item_id: str, fetch_btn: QPushButton) -> None:
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), None)
        if not item:
            return

        currently_paid = bool(item.get("paid_enabled", False))
        if not currently_paid:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(tr("ui_179", "Увімкнути платні моделі Google Cloud TTS?"))
            box.setText(
                tr("ui_180", "Ви збираєтесь вимкнути захист безкоштовного ліміту Google Cloud TTS "
                "та дозволити платне використання.")
            )
            box.setInformativeText(
                tr("ui_181", "⚠️ Застереження: у платному режимі програма НЕ зупинятиме озвучку при перевищенні "
                "безкоштовного місячного ліміту (1M / 4M символів), а також відкриє моделі без безкоштовного ліміту.\n\n"
                "Якщо до вашого Google Cloud акаунту прив'язана банківська картка (активний Billing), "
                "після вичерпання безкоштовного ліміту кошти списуватимуться з неї автоматично згідно з тарифами Google.\n\n"
                "Ви точно хочете перейти в платний режим?")
            )
            yes_btn = box.addButton(tr("ui_182", "Так, увімкнути платний режим"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("dlg_026", "Скасувати"), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() != yes_btn:
                return
            item["paid_enabled"] = True
        else:
            ans = QMessageBox.question(
                self,
                tr("ui_183", "Повернутися до безкоштовного режиму із захистом?"),
                tr("ui_184", "Увімкнути захист безкоштовного ліміту (блокування при досягненні 950k / 3.95M символів за місяць) "
                "та залишити лише моделі з безкоштовним лімітом (Chirp 3: HD, WaveNet, Standard, Neural2, Polyglot, Studio)?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            item["paid_enabled"] = False
            if str(item.get("model_filter", "all")) not in ("all", "Chirp 3: HD", "WaveNet", "Standard", "Neural2", "Polyglot", "Studio"):
                item["model_filter"] = "all"

        config.set("online_items", items)
        has_custom = bool(item.get("custom_voices"))
        has_key = bool(str(item.get("api_key", "")).strip())
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

        if item.get("paid_enabled") and has_key:
            self._start_fetch_provider_catalog(item_id, fetch_btn, silent=True)

    def _auto_sync_all_online_providers(self) -> None:
        """Автоматично підтягує доступні голоси й моделі для всіх підключених онлайн TTS API."""
        if hasattr(self, "_ensure_tts_tab_built"):
            self._ensure_tts_tab_built(1)
        cur_lang = str(config.get("app_language", "uk")).strip().lower() or "uk"
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        for item in items:
            item_id = str(item.get("id", "")).strip()
            prov = str(item.get("provider", "")).strip()
            if not item_id or not prov:
                continue
            if not is_online_provider_supported_for_lang(prov, cur_lang):
                continue
            needs_fish_lang_refresh = (prov == "fish_audio" and item.get("voices_lang") != cur_lang)
            if self._online_catalog_connected.get(item_id, False) and item.get("custom_voices") and not needs_fish_lang_refresh:
                continue
            if prov == "edge":
                if bool(item.get("installed", False)):
                    self._start_fetch_provider_catalog(item_id, None, silent=True)
            elif prov == "azure":
                if is_azure_supported_for_lang(cur_lang) and str(item.get("api_key", "")).strip():
                    self._start_fetch_provider_catalog(item_id, None, silent=True)
            elif prov == "deepgram":
                if is_deepgram_supported_for_lang(cur_lang) and str(item.get("api_key", "")).strip():
                    self._start_fetch_provider_catalog(item_id, None, silent=True)
            elif prov == "local_tts_api":
                if str(item.get("base_url", "")).strip():
                    self._start_fetch_provider_catalog(item_id, None, silent=True)
            elif str(item.get("api_key", "")).strip():
                self._start_fetch_provider_catalog(item_id, None, silent=True)

    def _start_fetch_provider_catalog(self, item_id: str, btn: Optional[QPushButton], silent: bool = False) -> None:
        items: List[Dict[str, Any]] = list(config.get("online_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), None)
        if not item:
            return
        prov = str(item.get("provider", "")).strip()
        api_key = str(item.get("api_key", "")).strip()
        base_url = str(item.get("base_url", "")).strip()
        if prov not in ("edge", "local_tts_api") and not api_key:
            if not silent:
                QMessageBox.warning(self, tr("ui_191", "Пошук голосів"), tr("ui_192", "Спочатку введіть API ключ."))
            return

        self._online_catalog_connected[item_id] = False
        for current in items:
            if str(current.get("id")) == item_id:
                if prov != "local_tts_api":
                    current["available_models"] = []
                break
        config.set("online_items", items)
        if prov == "azure":
            self._refresh_azure_settings_visibility(item_id)
        combo = self._online_model_combos.get(item_id)
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
            combo.setEnabled(False)

        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(False)
                btn.setText(tr("ui_176", "⏳ Пошук..."))
            except RuntimeError:
                pass
        st_lbl = self._online_status_labels.get(item_id)
        if st_lbl is not None:
            try:
                st_lbl.setText(
                    tr("local_tts.status.connecting", "⏳ Підключення до локального TTS-сервера...")
                    if prov == "local_tts_api"
                    else tr("ui_193", "⏳ Оновлення голосів і моделей через API...")
                )
            except RuntimeError:
                pass

        region_val = (
            str(item.get("region", "eastus") or "eastus").strip()
            if prov == "azure"
            else ""
        )

        def _worker() -> None:
            try:
                if prov == "azure":
                    catalog = tts_manager.fetch_provider_catalog(prov, api_key, region=region_val)
                elif prov == "local_tts_api":
                    catalog = tts_manager.fetch_provider_catalog(prov, api_key, base_url=base_url)
                else:
                    catalog = tts_manager.fetch_provider_catalog(prov, api_key)
                self._safe_emit(self.provider_catalog_fetched, item_id, catalog, "", btn, silent)
            except Exception as exc:
                self._safe_emit(self.provider_catalog_fetched, item_id, {}, str(exc), btn, silent)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_provider_catalog_fetched(
        self, item_id: str, catalog: object, err: str, btn: object, silent: bool
    ) -> None:
        items_pre = list(config.get("online_items", []))
        pre_prov = next((str(x.get("provider", "")) for x in items_pre if str(x.get("id")) == item_id), "")
        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(True)
                btn.setText(
                    tr("local_tts.card.connect_btn", "🔄 Підключити")
                    if pre_prov == "local_tts_api"
                    else tr("ui_139", "🔄 Оновити голоси")
                )
            except RuntimeError:
                pass

        if err:
            self._online_catalog_connected[item_id] = False
            items = list(config.get("online_items", []))
            provider = ""
            for item in items:
                if str(item.get("id")) == item_id:
                    provider = str(item.get("provider", ""))
                    if provider == "fish_audio":
                        item["available_models"] = list(FISH_AUDIO_API_MODELS)
                    elif provider != "local_tts_api":
                        item["available_models"] = []
                    if provider == "azure":
                        item["custom_voices"] = []
                    break
            config.set("online_items", items)
            if provider == "azure":
                self._refresh_azure_settings_visibility(item_id)
            combo = self._online_model_combos.get(item_id)
            if combo is not None:
                if provider == "fish_audio":
                    combo.setEnabled(True)
                else:
                    combo.blockSignals(True)
                    combo.clear()
                    combo.blockSignals(False)
                    combo.setEnabled(False)
            st_lbl = self._online_status_labels.get(item_id)
            if st_lbl is not None:
                try:
                    st_lbl.setText(
                        tr("local_tts.status.offline", "🔴 {err}", err=err[:110])
                        if provider == "local_tts_api"
                        else tr("ui_f_008", "🔴 Помилка API: {err}", err=err[:95])
                    )
                except RuntimeError:
                    pass
            if not silent:
                QMessageBox.warning(self, tr("ui_194", "Пошук голосів через API"), tr("ui_f_005", "Не вдалося завантажити голоси:\n{err}", err=err))
            return
        cat = catalog if isinstance(catalog, dict) else {}
        voice_list = list(cat.get("voices") or [])
        models_list = list(cat.get("models") or [])
        self._online_catalog_connected[item_id] = True

        items = list(config.get("online_items", []))
        cur_lang = str(config.get("app_language", "uk")).strip().lower() or "uk"
        prov = ""
        for x in items:
            if str(x.get("id")) == item_id:
                x["custom_voices"] = voice_list
                x["available_models"] = models_list
                prov = str(x.get("provider", ""))
                if models_list and prov in ("gemini_tts", "local_tts_api") and not str(x.get("model", "")).strip():
                    x["model"] = models_list[0]
                if prov == "fish_audio":
                    x["voices_lang"] = cur_lang
                break
        config.set("online_items", items)
        self._rebuild_online_cards()
        self._sync_tts_page_selectors()

        if not voice_list:
            if not silent:
                QMessageBox.information(self, tr("ui_191", "Пошук голосів"), tr("ui_174", "Список голосів порожній."))
            return

        if not silent:
            matched_count = len(tts_manager.get_voices_for_engine(f"online:{item_id}"))
            msg_title = (
                tr("local_tts.card.title", "Локальний TTS-сервер (OpenAI API)")
                if prov == "local_tts_api"
                else ONLINE_PROVIDERS.get(prov, {}).get("title", "TTS API")
            )
            QMessageBox.information(
                self,
                msg_title,
                tr("ui_f_009", "Знайдено {total} голосів через API.\nДоступно за поточними фільтрами (мова/стать/режим): {matched}.", total=len(voice_list), matched=matched_count),
            )
