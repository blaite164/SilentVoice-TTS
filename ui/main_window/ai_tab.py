"""ui/main_window/ai_tab.py — Вкладка AI-редактора тексту, керування Ollama, llama.cpp / LM Studio та провайдерами ШІ."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox as QtComboBox,
    QDialog,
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
from core.lazy_import import lazy_module

from ui.dialogs import HelpButton, apply_emoji_button_icon, make_label_selectable, open_non_modal_dialog

from ._compat import (
    LocalModelsDialog,
    config,
    requests,
    subprocess,
)
from .styles import OLLAMA_RECOMMENDED_MODELS, _fit_compact_action_btn
from .widgets import ModelComboBox, QComboBox

_ai_corrector = lazy_module("core.ai_corrector")
_local_llm = lazy_module("core.local_llm")


class _LazyAiProviders:
    """Лінивий проксі-словник для `core.ai_corrector.AI_PROVIDERS`."""

    def __getitem__(self, key):
        return _ai_corrector.AI_PROVIDERS[key]

    def get(self, key, default=None):
        return _ai_corrector.AI_PROVIDERS.get(key, default)

    def __contains__(self, key) -> bool:
        return key in _ai_corrector.AI_PROVIDERS

    def __iter__(self):
        return iter(_ai_corrector.AI_PROVIDERS)

    def __len__(self) -> int:
        return len(_ai_corrector.AI_PROVIDERS)

    def keys(self):
        return _ai_corrector.AI_PROVIDERS.keys()

    def values(self):
        return _ai_corrector.AI_PROVIDERS.values()

    def items(self):
        return _ai_corrector.AI_PROVIDERS.items()


AI_PROVIDERS = _LazyAiProviders()


def fetch_ai_provider_models(*args, **kwargs):
    return _ai_corrector.fetch_ai_provider_models(*args, **kwargs)


def get_ai_item_title(*args, **kwargs):
    return _ai_corrector.get_ai_item_title(*args, **kwargs)


def normalize_ollama_model_name(*args, **kwargs):
    return _ai_corrector.normalize_ollama_model_name(*args, **kwargs)


def ollama_model_family_key(*args, **kwargs):
    return _ai_corrector.ollama_model_family_key(*args, **kwargs)


def prune_ollama_when_local_model_active(*args, **kwargs):
    return _local_llm.prune_ollama_when_local_model_active(*args, **kwargs)


def start_llama_cpp_server(*args, **kwargs):
    return _local_llm.start_llama_cpp_server(*args, **kwargs)


def start_lmstudio_model(*args, **kwargs):
    return _local_llm.start_lmstudio_model(*args, **kwargs)


class AiTabMixin:
    """Вкладка AI-редактора тексту, керування Ollama, llama.cpp / LM Studio та провайдерами ШІ."""

    def _build_tts_tab_ai_spellcheck(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # Швидкий перемикач увімкнення AI-орфографії прямо на вкладці
        self.chk_ai_spellcheck = QCheckBox(tr("dlg_067", "Увімкнути AI-коректор тексту перед відправкою в TTS та OBS"))
        self.chk_ai_spellcheck.setChecked(bool(config.get("ai_spellcheck_enabled", False)))
        self.chk_ai_spellcheck.setStyleSheet("font-weight: 700; color: #F8FAFC; font-size: 13px; padding: 2px 4px;")
        self.chk_ai_spellcheck.toggled.connect(self._on_ai_spellcheck_toggled)
        lay.addWidget(self.chk_ai_spellcheck)

        # Верхній рядок вибору AI-сервісу + "+ Додати" + кнопка налаштувань "⚙️"
        add_bar = QFrame()
        add_bar.setProperty("class", "card")
        ab_lay = QHBoxLayout(add_bar)
        ab_lay.setContentsMargins(14, 9, 14, 9)
        ab_lay.setSpacing(8)

        self.ai_add_combo = QComboBox()
        self._populate_ai_add_combo()
        ab_lay.addWidget(self.ai_add_combo, 1)

        add_btn = QPushButton(tr("ui_131", "+ Додати"))
        add_btn.setProperty("class", "primaryBtn")
        add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        _fit_compact_action_btn(add_btn)
        add_btn.clicked.connect(self._on_add_ai_provider)
        ab_lay.addWidget(add_btn)

        settings_btn = QPushButton()
        settings_btn.setFixedWidth(42)
        apply_emoji_button_icon(settings_btn, "⚙️", 16)
        settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        settings_btn.clicked.connect(self._open_ai_settings_dialog)
        ab_lay.addWidget(settings_btn)

        ab_lay.addWidget(
            HelpButton(
                tr("ui_215", "Як працює AI Орфографія?"),
                tr(
                    "ui_216",
                    "<b>Що робить?</b><br>"
                    "Автоматично виправляє помилки, розділові знаки та переплутану розкладку (напр. <code>ghbdsn</code> → <code>привіт</code>) <b>перед озвученням і показом в OBS</b>.<br><br>"
                    "<b>Як налаштувати:</b><br>"
                    "1. Оберіть провайдера (для старту без картки — <b>Google Gemini</b> або локальну <b>Ollama</b>) та натисніть <b>+ Додати</b>.<br>"
                    "2. Вставте API-ключ (інструкція є в кнопці <b>📘 Гайд</b>).<br>"
                    "3. Увімкніть галочку <b>«AI Орфографія»</b> (або натисніть <b>⚙️</b>, щоб обрати головний/запасний сервіс і промпт).<br><br>"
                    "<i>Якщо текст не потребує виправлень — просто вимкніть галочку.</i>",
                ),
            )
        )

        lay.addWidget(add_bar)
        lay.addWidget(self._create_socks5_bar())

        self.ai_status_banner = QLabel("")
        self.ai_status_banner.setWordWrap(True)
        self.ai_status_banner.setStyleSheet("padding: 4px 8px; font-size: 12.5px;")
        make_label_selectable(self.ai_status_banner)
        lay.addWidget(self.ai_status_banner)

        self.ai_cards_layout = QVBoxLayout()
        self.ai_cards_layout.setSpacing(8)
        lay.addLayout(self.ai_cards_layout)
        lay.addStretch(1)

        self._prune_ollama_if_local_model_active(rebuild=False)
        self._rebuild_ai_cards()
        self._refresh_ai_status_banner()
        scroll.setWidget(content)
        return scroll

    def _refresh_ai_status_banner(self) -> None:
        if not hasattr(self, "ai_status_banner"):
            return
        enabled = bool(config.get("ai_spellcheck_enabled", False))
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        if not enabled:
            self.ai_status_banner.setText(tr("ui_217", "ℹ️ AI-коректор вимкнено. Додайте сервіс і увімкніть його через кнопку ⚙️."))
            self.ai_status_banner.setStyleSheet("color: #94A3B8; padding: 2px 6px; font-size: 12.5px;")
            return
        if not items:
            self.ai_status_banner.setText(tr("ui_218", "⚠️ AI-коректор увімкнено, але не додано жодного сервісу."))
            self.ai_status_banner.setStyleSheet("color: #FBBF24; padding: 2px 6px; font-size: 12.5px;")
            return
        prim_id = str(config.get("ai_primary_id", "")).strip()
        fb_id = str(config.get("ai_fallback_id", "")).strip()
        prim_item = next((x for x in items if str(x.get("id")) == prim_id), items[0])
        fb_item = next((x for x in items if str(x.get("id")) == fb_id), None) if fb_id else None
        prim_title = get_ai_item_title(prim_item)
        fb_part = tr("ui_f_010", " • Запасний: <b>{title}</b>", title=get_ai_item_title(fb_item)) if fb_item else ""
        self.ai_status_banner.setText(tr("ui_f_011", "✅ Активний AI-коректор: <b>{prim_title}</b>{fb_part}", prim_title=prim_title, fb_part=fb_part))
        self.ai_status_banner.setStyleSheet("color: #34D399; padding: 2px 6px; font-size: 12.5px;")

    def _cleanup_ollama_item_state(self, removed_ids: List[str]) -> None:
        for old_id in removed_ids:
            old_t = self._ai_debounce_timers.pop(old_id, None)
            if old_t is not None:
                old_t.stop()
                old_t.deleteLater()
            self._ollama_connections.pop(old_id, None)
            self._ollama_model_pull_active.pop(old_id, None)
            self._ollama_download_widgets.pop(old_id, None)

    def _prune_ollama_if_local_model_active(
        self,
        *,
        preferred_local_id: str = "",
        rebuild: bool = False,
    ) -> bool:
        items = list(config.get("ai_items", []))
        next_items, next_primary, next_fallback, removed_ids = prune_ollama_when_local_model_active(
            items,
            str(config.get("ai_primary_id", "") or ""),
            str(config.get("ai_fallback_id", "") or ""),
            preferred_local_id=preferred_local_id,
        )
        if not removed_ids:
            return False
        self._cleanup_ollama_item_state(removed_ids)
        config.update({
            "ai_items": next_items,
            "ai_primary_id": next_primary,
            "ai_fallback_id": next_fallback,
        })
        self._populate_ai_add_combo()
        if rebuild:
            self._rebuild_ai_cards()
        self._refresh_ai_status_banner()
        return True

    def _on_ai_spellcheck_toggled(self, checked: bool) -> None:
        config.set("ai_spellcheck_enabled", bool(checked))
        if checked and not str(config.get("ai_primary_id", "")).strip():
            items = list(config.get("ai_items", []))
            if items:
                config.set("ai_primary_id", str(items[0].get("id", "")))
        if checked:
            self._prune_ollama_if_local_model_active(rebuild=True)
            self._ensure_ollama_server()
            self._start_saved_local_llm_servers()
        self._refresh_ai_status_banner()

    def _start_saved_local_llm_servers(self) -> None:
        if hasattr(self, "_ensure_tts_tab_built"):
            self._ensure_tts_tab_built(3)
        if not bool(config.get("ai_spellcheck_enabled", False)) or self._local_llm_restore_in_progress:
            return
        items = [
            dict(item) for item in config.get("ai_items", [])
            if isinstance(item, dict)
            and str(item.get("provider", "")) == "local_api"
            and (
                (str(item.get("managed_backend", "")) == "llama_cpp" and str(item.get("model_path", "")).strip())
                or (str(item.get("managed_backend", "")) == "lmstudio" and str(item.get("model", "")).strip())
            )
        ]
        if not items:
            return
        self._local_llm_restore_in_progress = True

        def _worker() -> None:
            try:
                for item in items:
                    try:
                        if str(item.get("managed_backend", "")) == "lmstudio":
                            _, models = start_lmstudio_model(str(item.get("model", "")))
                        else:
                            raw_url = str(item.get("base_url", "")).strip()
                            port = urlparse(raw_url).port if raw_url else None
                            _, models = start_llama_cpp_server(str(item["model_path"]), port=port)
                        self._safe_emit(self.ai_models_fetched, str(item.get("id", "")), models, "", None, True)
                    except Exception as exc:
                        print(f"[LocalLLM] Could not restart saved local model: {exc}", file=sys.stderr, flush=True)
                        self._safe_emit(self.ai_models_fetched, str(item.get("id", "")), [], str(exc), None, True)
            finally:
                self._safe_emit(self.local_llm_restore_finished)

        threading.Thread(target=_worker, daemon=True, name="RestoreLocalLLMServers").start()

    def _on_local_llm_restore_finished(self) -> None:
        self._local_llm_restore_in_progress = False

    @staticmethod
    def _is_ollama_server_running() -> bool:
        try:
            with socket.create_connection(("127.0.0.1", 11434), timeout=0.6):
                return True
        except OSError:
            return False

    def _ensure_ollama_server(self) -> None:
        if hasattr(self, "_ensure_tts_tab_built"):
            self._ensure_tts_tab_built(3)
        items = [x for x in config.get("ai_items", []) if isinstance(x, dict)]
        if not any(str(x.get("provider", "")).strip() == "ollama" for x in items):
            return
        if self._ollama_start_in_progress or self._ollama_executable() is None:
            return
        self._ollama_start_in_progress = True

        def _start_or_detect() -> None:
            ready = self._is_ollama_server_running()
            if not ready:
                executable = self._ollama_executable()
                if executable:
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    try:
                        subprocess.Popen(
                            [executable, "serve"],
                            creationflags=flags,
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except Exception:
                        pass
                    for _ in range(30):
                        if self._is_ollama_server_running():
                            ready = True
                            break
                        threading.Event().wait(0.5)
            self._safe_emit(self.ollama_server_ready, ready)

        threading.Thread(target=_start_or_detect, daemon=True).start()

    def _on_ollama_server_ready(self, ready: bool) -> None:
        self._ollama_start_in_progress = False
        ollama_items = [
            item for item in config.get("ai_items", [])
            if str(item.get("provider", "")) == "ollama"
        ]
        if ready:
            for item in ollama_items:
                self._start_fetch_ai_models(str(item.get("id", "")), None, silent=True)
        else:
            for item in ollama_items:
                status = self._ai_status_labels.get(str(item.get("id", "")))
                if status is not None:
                    status.setText(tr("ui_ollama_start_failed", "⚠️ Не вдалося запустити Ollama. Перевірте встановлення."))

    def _open_ai_settings_dialog(self) -> None:
        from ui.dialogs import AISettingsDialog

        dlg = AISettingsDialog(self)
        if dlg.exec():
            remaining_ids = {
                str(x.get("id", "")) for x in config.get("ai_items", []) if isinstance(x, dict)
            }
            stale_ids = [
                iid for iid in set(self._ollama_connections) | set(self._ollama_download_widgets)
                if iid not in remaining_ids
            ]
            self._cleanup_ollama_item_state(stale_ids)
            self._populate_ai_add_combo()
            self._rebuild_ai_cards()
            enabled = bool(config.get("ai_spellcheck_enabled", False))
            if hasattr(self, "chk_ai_spellcheck"):
                self.chk_ai_spellcheck.blockSignals(True)
                self.chk_ai_spellcheck.setChecked(enabled)
                self.chk_ai_spellcheck.blockSignals(False)
            if enabled:
                self._prune_ollama_if_local_model_active(rebuild=True)
                self._ensure_ollama_server()
                self._start_saved_local_llm_servers()
            self._refresh_ai_status_banner()

    def _rebuild_ai_cards(self) -> None:
        if not hasattr(self, "ai_cards_layout"):
            return
        while self.ai_cards_layout.count():
            item = self.ai_cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self._ai_status_labels.clear()
        self._ai_model_combos.clear()
        self._ollama_model_buttons.clear()
        self._ollama_install_buttons.clear()
        self._ai_test_buttons.clear()
        self._ollama_download_widgets.clear()
        ai_items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        for item in ai_items:
            item_id = str(item.get("id", ""))
            prov_key = str(item.get("provider", "gemini"))
            spec = AI_PROVIDERS.get(prov_key, AI_PROVIDERS["gemini"])
            title_str = get_ai_item_title(item)
            saved_key = str(item.get("api_key", ""))
            saved_model = str(item.get("model", spec["default_model"]))

            card = QFrame()
            card.setProperty("class", "card")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 10, 14, 10)
            c_lay.setSpacing(8)

            top_r = QHBoxLayout()
            top_r.setSpacing(8)
            t_lbl = QLabel(f"<b>{title_str}</b>")
            t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
            top_r.addWidget(t_lbl)
            top_r.addStretch(1)

            if prov_key in ("ollama", "local_api"):
                local_models_btn = QPushButton("…")
                local_models_btn.setMinimumWidth(44)
                local_models_btn.setMinimumHeight(33)
                local_models_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                local_models_btn.setToolTip(tr("ui_local_models_tooltip", "Підключити інші локальні моделі з ПК"))
                local_models_btn.clicked.connect(lambda checked=False: self._open_local_models_dialog())
                top_r.addWidget(local_models_btn)

            guide_btn = QPushButton(tr("ui_141", "📘 Гайд"))
            guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            guide_btn.setToolTip(tr("ui_f_012", "Як отримати API ключ / підключити {title}", title=title_str))
            guide_btn.clicked.connect(
                lambda checked=False, p=prov_key: open_non_modal_dialog(
                    self,
                    ("ai_api_guide", p),
                    lambda prov=p: self._create_api_guide_dialog(prov, prefer_ai=True),
                )
            )
            top_r.addWidget(guide_btn)

            del_btn = QPushButton(tr("ui_137", "Видалити"))
            del_btn.setProperty("class", "dangerBtn")
            del_btn.setMinimumWidth(96)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip(tr("ui_219", "Видалити цей AI-сервіс зі списку"))
            del_btn.clicked.connect(lambda checked=False, iid=item_id: self._on_delete_ai_item(iid))
            top_r.addWidget(del_btn)
            c_lay.addLayout(top_r)

            ai_form = QFormLayout()
            ai_form.setContentsMargins(0, 0, 0, 0)
            ai_form.setHorizontalSpacing(8)
            ai_form.setVerticalSpacing(8)
            ai_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

            if spec.get("needs_key", True):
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

                def _on_ai_key_changed(val: str, iid: str = item_id) -> None:
                    cleaned = val.strip()
                    self._on_ai_item_field_changed(iid, "api_key", cleaned)
                    if len(cleaned) >= 12:
                        st_lbl = self._ai_status_labels.get(iid)
                        if st_lbl is not None:
                            st_lbl.setText(tr("ui_171", "⏳ Автоматичний пошук голосів і моделей через API..."))
                        t = self._ai_debounce_timers.get(iid)
                        if t is None:
                            t = QTimer(self)
                            t.setSingleShot(True)
                            t.timeout.connect(lambda i=iid: self._start_fetch_ai_models(i, None, silent=True))
                            self._ai_debounce_timers[iid] = t
                        t.start(900)
                    else:
                        st_lbl = self._ai_status_labels.get(iid)
                        if st_lbl is not None:
                            st_lbl.setText(tr("ui_228", "⚪ Введіть API ключ — список моделей підтягнеться автоматично"))

                key_edit.textChanged.connect(_on_ai_key_changed)
                key_r.addWidget(key_edit, 1)

                show_btn = QPushButton(tr("ui_145", "Показати"))
                show_btn.setMinimumWidth(96)
                show_btn.setCursor(Qt.CursorShape.PointingHandCursor)

                def _toggle_ai_echo(checked: bool = False, edit: QLineEdit = key_edit, btn: QPushButton = show_btn) -> None:
                    if edit.echoMode() == QLineEdit.EchoMode.Password:
                        edit.setEchoMode(QLineEdit.EchoMode.Normal)
                        btn.setText(tr("ui_146", "Сховати"))
                    else:
                        edit.setEchoMode(QLineEdit.EchoMode.Password)
                        btn.setText(tr("ui_145", "Показати"))

                show_btn.clicked.connect(_toggle_ai_echo)
                key_r.addWidget(show_btn)
                ai_form.addRow(key_lbl, key_r)
            elif prov_key == "ollama":
                ollama_r = QHBoxLayout()
                ollama_r.setContentsMargins(0, 0, 0, 0)
                ollama_r.setSpacing(8)
                ollama_status = QLabel(tr("ui_ollama_local", "Локальний сервер: http://localhost:11434"))
                ollama_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
                ollama_r.addWidget(ollama_status, 1)
                install_ollama_btn = QPushButton(tr("ui_ollama_install", "⬇ Встановити Ollama"))
                install_ollama_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                install_ollama_btn.clicked.connect(
                    lambda checked=False, iid=item_id: self._manage_ollama_install(iid, remove=False)
                )
                ollama_r.addWidget(install_ollama_btn)
                remove_ollama_btn = QPushButton(tr("ui_ollama_remove", "🗑 Видалити Ollama"))
                remove_ollama_btn.setProperty("class", "dangerBtn")
                remove_ollama_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                remove_ollama_btn.clicked.connect(
                    lambda checked=False, iid=item_id: self._manage_ollama_install(iid, remove=True)
                )
                ollama_r.addWidget(remove_ollama_btn)
                c_lay.addLayout(ollama_r)
                install_progress = QProgressBar()
                install_progress.setRange(0, 100)
                install_progress.setValue(0)
                install_progress.setVisible(False)
                c_lay.addWidget(install_progress)
                install_status = QLabel("")
                install_status.setStyleSheet("color: #CBD5E1; font-size: 12px;")
                install_status.setWordWrap(True)
                install_status.setVisible(False)
                c_lay.addWidget(install_status)
                install_cancel_btn = QPushButton(tr("tts.dl.cancel_btn", "✕ Скасувати"))
                install_cancel_btn.setProperty("class", "dangerBtn")
                install_cancel_btn.setVisible(False)
                install_cancel_btn.clicked.connect(self._ollama_download_cancel.set)
                c_lay.addWidget(install_cancel_btn)
                self._ollama_download_widgets[item_id] = {
                    "progress": install_progress,
                    "status": install_status,
                    "cancel": install_cancel_btn,
                }
                if self._ollama_download_active and getattr(self, "_ollama_install_item_id", "") == item_id:
                    install_progress.setVisible(True)
                    install_status.setVisible(True)
                    install_cancel_btn.setVisible(True)
                self._ollama_install_buttons[item_id] = (install_ollama_btn, remove_ollama_btn)
                self._refresh_ollama_install_buttons(item_id)
            elif prov_key == "local_api":
                managed_backend = str(item.get("managed_backend", "")).strip()
                is_managed_local = managed_backend in ("lmstudio", "llama_cpp")
                if not is_managed_local:
                    url_lbl = QLabel(tr("ui_local_api_url", "Адреса сервера:"))
                    url_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")
                    url_edit = QLineEdit(str(item.get("base_url", spec.get("default_base_url", ""))))
                    url_edit.setMinimumWidth(120)
                    url_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    url_edit.setPlaceholderText(str(spec.get("default_base_url", "http://localhost:1234/v1")))
                    url_edit.setToolTip(tr("ui_local_api_url_tip", "Адреса локального API-сервера з його налаштувань."))
                    url_edit.textChanged.connect(
                        lambda val, iid=item_id: self._on_ai_item_field_changed(iid, "base_url", val.strip())
                    )
                    ai_form.addRow(url_lbl, url_edit)

                if not is_managed_local or saved_key:
                    key_checkbox = QCheckBox(tr("ui_local_api_key", "Сервер просить ключ доступу"))
                    key_checkbox.setChecked(bool(saved_key))
                    local_key_edit = QLineEdit(saved_key, card)
                    local_key_edit.setMinimumWidth(120)
                    local_key_edit.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    local_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
                    local_key_edit.setPlaceholderText(tr("ui_local_api_key_ph", "Вставте ключ доступу, якщо сервер його вимагає"))
                    local_key_edit.textChanged.connect(
                        lambda val, iid=item_id: self._on_ai_item_field_changed(iid, "api_key", val.strip())
                    )

                    def _toggle_local_api_key(enabled: bool, edit: QLineEdit = local_key_edit) -> None:
                        edit.setVisible(enabled)
                        if not enabled:
                            edit.clear()

                    key_checkbox.toggled.connect(_toggle_local_api_key)
                    ai_form.addRow(key_checkbox, local_key_edit)
                    local_key_edit.setVisible(bool(saved_key))

            mod_r = QHBoxLayout()
            mod_r.setContentsMargins(0, 0, 0, 0)
            mod_r.setSpacing(8)
            mod_lbl = QLabel(tr("ui_150", "Модель:"))
            mod_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px;")

            # Ollama's model selector is editable. Use the native Qt combo here:
            # VoiceComboBox custom-paints its arrow, which makes the small drop-down
            # hit area awkward next to the line editor.
            mod_combo = ModelComboBox() if prov_key == "ollama" else QComboBox()
            mod_combo.setMinimumWidth(120)
            mod_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            mod_combo.setEditable(prov_key == "ollama")
            if prov_key == "ollama":
                mod_combo.setMaxVisibleItems(12)
                mod_combo.setInsertPolicy(QtComboBox.InsertPolicy.NoInsert)
                mod_combo.setCompleter(None)
            mod_combo.setToolTip(
                tr(
                    "ui_ollama_model_tip",
                    "Оберіть модель зі списку або вставте назву з тегом зі сторінки бібліотеки Ollama.",
                )
                if prov_key == "ollama"
                else tr("ui_223", "Оберіть AI-модель зі списку для виправлення тексту")
            )
            avail_models = [str(m).strip() for m in (item.get("available_models") or []) if str(m).strip()]
            model_choices: List[str] = []
            if prov_key == "ollama":
                if self._ollama_connections.get(item_id, False):
                    for cand in [*OLLAMA_RECOMMENDED_MODELS, *avail_models]:
                        if cand and cand not in model_choices:
                            model_choices.append(cand)
            elif (
                self._ai_provider_connected.get(item_id, False)
                and (not spec.get("needs_key", True) or bool(saved_key.strip()))
            ):
                model_choices = list(avail_models)
                auto_mid = str(getattr(_ai_corrector, "GEMINI_AUTO_MODEL", "__auto__"))
                if prov_key == "gemini" and model_choices and auto_mid not in model_choices:
                    model_choices.insert(0, auto_mid)
            if prov_key == "ollama":
                installed_models = set(avail_models)
                installed_model_keys = {normalize_ollama_model_name(model_name) for model_name in installed_models}
                choice_keys: set[str] = set()
                for model_name in model_choices:
                    model_key = normalize_ollama_model_name(model_name)
                    if not model_key or model_key in choice_keys:
                        continue
                    choice_keys.add(model_key)
                    installed_label = tr("ui_ollama_model_installed", "встановлено")
                    label = f"{model_name} ({installed_label})" if model_key in installed_model_keys else model_name
                    mod_combo.addItem(label, model_name)
            elif prov_key == "gemini":
                auto_mid = str(getattr(_ai_corrector, "GEMINI_AUTO_MODEL", "__auto__"))
                auto_label = tr("ai.model.auto_recommended", "Авто (рекомендовано)")
                for model_name in model_choices:
                    mod_combo.addItem(auto_label if model_name == auto_mid else model_name, model_name)
            else:
                mod_combo.addItems(model_choices)
            if model_choices:
                wanted_model = next(
                    (
                        choice for choice in model_choices
                        if (
                            normalize_ollama_model_name(choice) == normalize_ollama_model_name(saved_model)
                            if prov_key == "ollama"
                            else choice == saved_model
                        )
                    ),
                    model_choices[0],
                )
                if prov_key in ("ollama", "gemini"):
                    idx = mod_combo.findData(wanted_model)
                    mod_combo.setCurrentIndex(idx if idx >= 0 else 0)
                else:
                    mod_combo.setCurrentText(wanted_model)
            mod_combo.setEnabled(bool(model_choices))
            mod_combo.currentTextChanged.connect(
                lambda _text, iid=item_id, cb=mod_combo: self._on_ai_item_field_changed(
                    iid, "model", self._selected_ai_model(cb)
                )
            )
            self._ai_model_combos[item_id] = mod_combo
            mod_r.addWidget(mod_combo, 1)
            test_btn = QPushButton(tr("ai.test.open", "Перевірити"))
            test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            test_btn.setToolTip(tr("ai.test.tooltip", "Перевірити вибрану модель на прикладі або власному тексті"))
            test_btn.clicked.connect(lambda checked=False, iid=item_id: self._open_ai_test_dialog(iid))
            self._ai_test_buttons[item_id] = test_btn
            mod_r.addWidget(test_btn)
            mod_combo.currentTextChanged.connect(lambda _text, iid=item_id: self._refresh_ai_test_button(iid))
            self._refresh_ai_test_button(item_id)

            refresh_mod_btn = QPushButton(tr("ui_224", "🔄 Оновити моделі"))
            refresh_mod_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            refresh_mod_btn.clicked.connect(
                lambda checked=False, iid=item_id, b=refresh_mod_btn: self._start_fetch_ai_models(iid, b, silent=False)
            )
            mod_r.addWidget(refresh_mod_btn)
            if prov_key == "ollama":
                pull_model_btn = QPushButton(tr("ui_ollama_pull", "⬇ Завантажити модель"))
                pull_model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                pull_model_btn.clicked.connect(
                    lambda checked=False, iid=item_id, cb=mod_combo: self._pull_ollama_model(
                        iid, self._selected_ai_model(cb)
                    )
                )
                mod_r.addWidget(pull_model_btn)
                self._ollama_model_buttons[item_id] = pull_model_btn
                mod_combo.currentTextChanged.connect(
                    lambda _text, iid=item_id: self._refresh_ollama_model_button(iid)
                )
                self._refresh_ollama_model_button(item_id)
                self._refresh_ai_test_button(item_id)
            ai_form.addRow(mod_lbl, mod_r)
            c_lay.addLayout(ai_form)

            if prov_key == "ollama" and not self._ollama_connections.get(item_id, False):
                st_text = tr("ui_ollama_disconnected", "⚪ Ollama не підключена — список моделей з’явиться після підключення")
            elif prov_key == "local_api" and not avail_models:
                if (
                    str(item.get("managed_backend", "")).strip() == "lmstudio"
                    and not bool(config.get("ai_spellcheck_enabled", False))
                ):
                    st_text = tr(
                        "ui_local_api_lmstudio_disabled",
                        "⚪ AI Орфографію вимкнено. Увімкніть її — SilentVoice запустить вибрану модель LM Studio автоматично.",
                    )
                elif str(item.get("managed_backend", "")).strip() == "lmstudio":
                    st_text = tr(
                        "ui_local_api_lmstudio_offline",
                        "⚪ LM Studio не відповідає. Відкрийте її та увімкніть Local Server, потім натисніть «Оновити моделі».",
                    )
                else:
                    st_text = tr("ui_local_api_disconnected", "⚪ Запустіть локальний API-сервер і натисніть «Оновити моделі»")
            elif avail_models:
                st_text = tr("ui_f_014", "🟢 Завантажено моделей: {count}", count=len(avail_models))
            elif saved_key.strip():
                st_text = tr("ui_227", "⚪ Натисніть 'Оновити моделі' для завантаження списку з API")
            else:
                st_text = tr("ui_228", "⚪ Введіть API ключ — список моделей підтягнеться автоматично")
            st_lbl = QLabel(st_text)
            st_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
            self._ai_status_labels[item_id] = st_lbl
            c_lay.addWidget(st_lbl)

            self.ai_cards_layout.addWidget(card)

    def _refresh_ai_test_button(self, item_id: str) -> None:
        btn = self._ai_test_buttons.get(item_id)
        combo = self._ai_model_combos.get(item_id)
        if btn is None or combo is None:
            return
        item = next((x for x in config.get("ai_items", []) if str(x.get("id", "")) == item_id), {})
        provider = str(item.get("provider", ""))
        spec = AI_PROVIDERS.get(provider, {})
        selected_model = self._selected_ai_model(combo)
        has_model = bool(selected_model)
        if provider == "ollama":
            installed_models = {
                normalize_ollama_model_name(str(model).strip())
                for model in item.get("available_models", [])
                if str(model).strip()
            }
            ready = (
                bool(self._ollama_connections.get(item_id, False))
                and has_model
                and normalize_ollama_model_name(selected_model) in installed_models
            )
        elif provider == "local_api":
            ready = bool(str(item.get("base_url", "")).strip()) and has_model
        else:
            ready = has_model and (not spec.get("needs_key", True) or bool(str(item.get("api_key", "")).strip()))
        btn.setVisible(ready)

    def _create_api_guide_dialog(self, provider_key: str, *, prefer_ai: bool = False):
        from ui.dialogs import ApiGuideDialog

        return ApiGuideDialog(provider_key, self, prefer_ai=prefer_ai)

    def _open_ai_test_dialog(self, item_id: str) -> None:
        from ui.dialogs import AICorrectorTestDialog

        item = next((dict(x) for x in config.get("ai_items", []) if str(x.get("id", "")) == item_id), None)
        if item:
            AICorrectorTestDialog(item, self).exec()

    _OLLAMA_EXE_CACHE_TTL_SEC = 8.0
    _ollama_exe_cache: Optional[Tuple[float, Optional[str]]] = None

    @classmethod
    def _invalidate_ollama_exe_cache(cls) -> None:
        cls._ollama_exe_cache = None

    @classmethod
    def _ollama_executable(cls, *, allow_path_scan: bool = True) -> Optional[str]:
        now = time.monotonic()
        cached = cls._ollama_exe_cache
        if cached is not None and (now - cached[0]) < cls._OLLAMA_EXE_CACHE_TTL_SEC:
            return cached[1]
        for candidate in (
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
            os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Ollama", "ollama.exe"),
        ):
            if candidate and os.path.isfile(candidate):
                cls._ollama_exe_cache = (now, candidate)
                return candidate
        if not allow_path_scan:
            return None
        executable = shutil.which("ollama")
        if executable:
            cls._ollama_exe_cache = (now, executable)
            return executable
        cls._ollama_exe_cache = (now, None)
        return None

    def _refresh_ollama_install_buttons(self, item_id: str) -> None:
        buttons = self._ollama_install_buttons.get(item_id)
        if not buttons:
            return
        install_btn, remove_btn = buttons
        is_offscreen = QApplication.platformName() == "offscreen"
        try:
            exe_path = self._ollama_executable(allow_path_scan=is_offscreen)
        except TypeError:
            exe_path = self._ollama_executable()
        installed = exe_path is not None
        if not is_offscreen and not installed and not getattr(self, "_ollama_bg_probe_scheduled", False):
            self._ollama_bg_probe_scheduled = True

            def _probe_path() -> None:
                found = self._ollama_executable(allow_path_scan=True)
                if found is not None:
                    try:
                        QTimer.singleShot(0, self, self._refresh_all_ollama_install_buttons)
                    except Exception:
                        pass

            threading.Thread(target=_probe_path, daemon=True, name="OllamaExeProbe").start()
        install_btn.setVisible(not installed)
        remove_btn.setVisible(installed)

    def _refresh_all_ollama_install_buttons(self) -> None:
        for item_id in tuple(self._ollama_install_buttons):
            self._refresh_ollama_install_buttons(item_id)

    def _manage_ollama_install(self, item_id: str, remove: bool) -> None:
        self._invalidate_ollama_exe_cache()
        if remove:
            fallback_url = QUrl("ms-settings:appsfeatures")
            fallback_message = tr(
                "ui_ollama_remove_manual",
                "Відкрийте «Встановлені програми», знайдіть Ollama та виберіть «Видалити».",
            )
        else:
            self._download_ollama_installer(item_id)
            return
        QMessageBox.information(self, tr("ui_ollama_terminal", "Ollama"), fallback_message)
        if not QDesktopServices.openUrl(fallback_url):
            QMessageBox.information(
                self,
                tr("ui_ollama_terminal", "Ollama"),
                f"{fallback_message}\n\n{fallback_url.toString()}",
            )

    def _download_ollama_installer(self, item_id: str) -> None:
        if self._ollama_download_active:
            return
        self._ollama_download_active = True
        self._ollama_download_cancel.clear()
        self._ollama_install_item_id = item_id
        ui = self._ollama_download_widgets.get(item_id, {})
        if isinstance(ui.get("progress"), QProgressBar):
            ui["progress"].setValue(0)
            ui["progress"].setVisible(True)
        if isinstance(ui.get("status"), QLabel):
            ui["status"].setText(tr("ui_ollama_download_start", "Завантаження офіційного інсталятора Ollama…"))
            ui["status"].setVisible(True)
        if isinstance(ui.get("cancel"), QPushButton):
            ui["cancel"].setVisible(True)
        threading.Thread(target=self._ollama_installer_worker, daemon=True, name="OllamaInstallerDownload").start()

    def _ollama_installer_worker(self) -> None:
        installer_path = os.path.join(tempfile.gettempdir(), "OllamaSetup.exe")
        part_path = installer_path + ".part"
        known_total: int = 0
        proxies = None
        custom_proxy = str(config.get("custom_proxy_url", "") or "").strip()
        if custom_proxy:
            proxy_url = custom_proxy if "://" in custom_proxy else f"http://{custom_proxy}"
            proxies = {"http": proxy_url, "https": proxy_url}
        else:
            from core.proxy_helper import get_active_api_proxies
            proxies = get_active_api_proxies()

        try:
            while not self._ollama_download_cancel.is_set():
                offset = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                headers = {"User-Agent": "SilentVoice", "Accept-Encoding": "identity"}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                try:
                    with requests.get("https://ollama.com/download/OllamaSetup.exe", headers=headers, proxies=proxies, stream=True, timeout=(15, 30), allow_redirects=True) as response:
                        if offset and response.status_code == 200:
                            offset = 0
                        elif response.status_code not in (200, 206):
                            response.raise_for_status()
                        content_len = int(response.headers.get("Content-Length", "0") or 0)
                        content_range = response.headers.get("Content-Range", "")
                        total = int(content_range.rsplit("/", 1)[-1]) if "/" in content_range else content_len + offset
                        if total > 0:
                            known_total = total
                        mode = "ab" if offset and response.status_code == 206 else "wb"
                        done = offset if mode == "ab" else 0
                        with open(part_path, mode) as out:
                            for chunk in response.iter_content(chunk_size=1024 * 1024):
                                if self._ollama_download_cancel.is_set():
                                    raise InterruptedError(tr("ui_ollama_download_cancelled", "Завантаження скасовано"))
                                if chunk:
                                    out.write(chunk)
                                    done += len(chunk)
                                    if total:
                                        self._safe_emit(self.ollama_installer_progress, min(99, int(done * 100 / total)))
                    if total and os.path.getsize(part_path) < total:
                        raise IOError(tr("ui_ollama_download_incomplete", "Завантаження перервалося до отримання всього файлу"))
                    os.replace(part_path, installer_path)
                    self._safe_emit(self.ollama_installer_finished, installer_path, "")
                    return
                except InterruptedError:
                    raise
                except Exception:
                    # Keep the partial file and retry with HTTP Range after the connection returns.
                    partial_size = os.path.getsize(part_path) if os.path.exists(part_path) else 0
                    if known_total > 0:
                        self._safe_emit(self.ollama_installer_progress, min(99, int(partial_size * 100 / known_total)))
                    for _ in range(10):
                        if self._ollama_download_cancel.wait(1.0):
                            raise InterruptedError(tr("ui_ollama_download_cancelled", "Завантаження скасовано"))
            raise InterruptedError(tr("ui_ollama_download_cancelled", "Завантаження скасовано"))
        except Exception as exc:
            self._safe_emit(self.ollama_installer_finished, "", str(exc))

    def _on_ollama_installer_progress(self, percent: int) -> None:
        ui = self._ollama_download_widgets.get(getattr(self, "_ollama_install_item_id", ""), {})
        try:
            bar = ui.get("progress")
            if isinstance(bar, QProgressBar):
                bar.setValue(percent)
            status = ui.get("status")
            if isinstance(status, QLabel):
                status.setText(tr("ui_ollama_download_progress", "Завантаження інсталятора Ollama… {percent}%", percent=percent))
        except RuntimeError:
            pass

    def _on_ollama_installer_finished(self, path: str, error: str) -> None:
        self._invalidate_ollama_exe_cache()
        self._ollama_download_active = False
        ui = self._ollama_download_widgets.get(getattr(self, "_ollama_install_item_id", ""), {})
        try:
            if isinstance(ui.get("progress"), QProgressBar):
                ui["progress"].setVisible(False)
            if isinstance(ui.get("cancel"), QPushButton):
                ui["cancel"].setVisible(False)
            if isinstance(ui.get("status"), QLabel):
                ui["status"].setText(error or tr("ui_ollama_download_done", "Інсталятор завантажено. Запускаємо…"))
                ui["status"].setVisible(True)
        except RuntimeError:
            pass
        if error:
            QMessageBox.warning(self, tr("ui_ollama_install", "Встановлення Ollama"), error)
            return
        try:
            QMessageBox.information(
                self,
                tr("ui_ollama_install", "Встановлення Ollama"),
                tr("ui_ollama_run_installer", "Інсталятор завантажено. Після натискання OK відкриється його вікно для встановлення Ollama."),
            )
            os.startfile(path)
            self._poll_ollama_install_status(getattr(self, "_ollama_install_item_id", ""))
        except Exception as exc:
            QMessageBox.warning(self, tr("ui_ollama_install", "Встановлення Ollama"), str(exc))

    def _poll_ollama_install_status(self, item_id: str, attempts_left: int = 60) -> None:
        self._refresh_ollama_install_buttons(item_id)
        if self._ollama_executable() is not None or attempts_left <= 0:
            return
        QTimer.singleShot(2000, lambda iid=item_id, n=attempts_left - 1: self._poll_ollama_install_status(iid, n))

    def _refresh_ollama_model_button(self, item_id: str) -> None:
        button = self._ollama_model_buttons.get(item_id)
        combo = self._ai_model_combos.get(item_id)
        if button is None or combo is None:
            return
        items = list(config.get("ai_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), {})
        installed = {
            normalize_ollama_model_name(str(model).strip())
            for model in item.get("available_models", [])
            if str(model).strip()
        }
        selected = self._selected_ai_model(combo)
        connected = self._ollama_connections.get(item_id, False)
        button.setVisible(bool(connected and selected and normalize_ollama_model_name(selected) not in installed))

    @staticmethod
    def _selected_ai_model(combo: QComboBox) -> str:
        index = combo.currentIndex()
        if index >= 0 and combo.currentText() == combo.itemText(index):
            return str(combo.currentData() or combo.currentText()).strip()
        return combo.currentText().strip()

    def _pull_ollama_model(self, item_id: str, model: str) -> None:
        model = str(model).strip()
        if not model:
            return
        if item_id in self._ollama_model_pull_active:
            return
        item = next(
            (x for x in config.get("ai_items", []) if str(x.get("id", "")) == item_id),
            None,
        )
        if not item or str(item.get("provider", "")) != "ollama":
            return
        if not self._ollama_connections.get(item_id, False):
            QMessageBox.information(
                self,
                tr("ui_ollama_pull", "Завантажити модель"),
                tr("ui_ollama_connect_hint", "Спочатку підключіться до Ollama та оновіть список моделей."),
            )
            return
        base_url = str(item.get("base_url", "") or "http://localhost:11434").strip().rstrip("/")
        self._ollama_model_pull_active[item_id] = model
        button = self._ollama_model_buttons.get(item_id)
        if button is not None:
            button.setEnabled(False)
            button.setText(tr("ui_ollama_pull_running", "⏳ Завантаження…"))
        status = self._ai_status_labels.get(item_id)
        if status is not None:
            status.setText(tr("ui_ollama_pull_starting", "Починаємо завантажувати {model}…", model=model))
        threading.Thread(
            target=self._ollama_pull_worker,
            args=(item_id, model, base_url),
            daemon=True,
            name=f"OllamaPull-{item_id}",
        ).start()

    def _ollama_pull_worker(self, item_id: str, model: str, base_url: str) -> None:
        error = ""
        saw_success = False
        try:
            parsed_url = urlparse(base_url)
            executable = self._ollama_executable()
            safe_cli_model = re.fullmatch(r"[A-Za-z0-9._:/+-]+", model) is not None
            if executable and safe_cli_model and parsed_url.hostname in ("localhost", "127.0.0.1", "::1"):
                self._safe_emit(
                    self.ollama_pull_progress,
                    item_id,
                    model,
                    tr(
                        "ui_ollama_pull_terminal",
                        "Командне вікно відкрито.",
                    ),
                    0,
                    0,
                )
                env = os.environ.copy()
                env["OLLAMA_HOST"] = base_url
                comspec = os.environ.get("COMSPEC", "cmd.exe")
                command = f'"{comspec}" /d /c ""{executable}" pull {model}"'
                process = subprocess.Popen(
                    command,
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                    close_fds=True,
                    env=env,
                )
                exit_code = process.wait()
                cli_error = ""
                if exit_code != 0:
                    cli_error = tr(
                        "ui_ollama_cli_exit",
                        "Командне вікно Ollama завершилося з кодом {code}.",
                        code=exit_code,
                    )
                else:
                    response = requests.get(f"{base_url}/api/tags", timeout=15)
                    response.raise_for_status()
                    installed_names = {
                        normalize_ollama_model_name(str(entry.get("name", "")))
                        for entry in response.json().get("models", [])
                        if isinstance(entry, dict)
                    }
                    if normalize_ollama_model_name(model) in installed_names:
                        self._safe_emit(self.ollama_pull_finished, item_id, model, "")
                        return
                    cli_error = tr(
                        "ui_ollama_pull_incomplete",
                        "Сервер завершив передачу без підтвердження успішного встановлення моделі.",
                    )
                # Резервний перехід на вбудований HTTP-потік /api/pull: показує прогрес і точну помилку
                self._safe_emit(
                    self.ollama_pull_progress,
                    item_id,
                    model,
                    tr("ui_ollama_pull_working", "обробка"),
                    0,
                    0,
                )
            else:
                cli_error = ""

            with requests.post(
                f"{base_url}/api/pull",
                json={"model": model, "stream": True},
                stream=True,
                timeout=(15, None),
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        continue
                    if event.get("error"):
                        raise RuntimeError(str(event["error"]))
                    status = str(event.get("status", ""))
                    completed = int(event.get("completed", 0) or 0)
                    total = int(event.get("total", 0) or 0)
                    self._safe_emit(self.ollama_pull_progress, item_id, model, status, completed, total)
                    if status.casefold() == "success":
                        saw_success = True
            if not saw_success:
                error = tr(
                    "ui_ollama_pull_incomplete",
                    "Сервер завершив передачу без підтвердження успішного встановлення моделі.",
                )
        except Exception as exc:
            error = str(exc) or locals().get("cli_error", "")
        self._safe_emit(self.ollama_pull_finished, item_id, model, error)

    def _on_ollama_pull_progress(
        self, item_id: str, model: str, status: str, completed: int, total: int
    ) -> None:
        label = self._ai_status_labels.get(item_id)
        if label is None:
            return
        if total > 0:
            done_mb = completed / (1024 * 1024)
            total_mb = total / (1024 * 1024)
            percent = min(100, round(completed * 100 / total))
            label.setText(
                tr(
                    "ui_ollama_pull_progress",
                    "⬇ {model}: {status} — {percent}% ({done} / {total} МБ поточного файлу)",
                    model=model,
                    status=status or tr("ui_ollama_pull_working", "обробка"),
                    percent=percent,
                    done=f"{done_mb:.0f}",
                    total=f"{total_mb:.0f}",
                )
            )
        else:
            label.setText(
                tr(
                    "ui_ollama_pull_status",
                    "⬇ {model}: {status}",
                    model=model,
                    status=status or tr("ui_ollama_pull_working", "обробка"),
                )
            )

    def _on_ollama_pull_finished(self, item_id: str, model: str, error: str) -> None:
        active_model = self._ollama_model_pull_active.pop(item_id, "")
        button = self._ollama_model_buttons.get(item_id)
        if button is not None:
            button.setEnabled(True)
            button.setText(tr("ui_ollama_pull", "⬇ Завантажити модель"))
        label = self._ai_status_labels.get(item_id)
        if error:
            if label is not None:
                label.setText(tr("ui_ollama_pull_failed", "🔴 Не вдалося встановити {model}: {error}", model=model, error=error))
            self._refresh_ollama_model_button(item_id)
            return
        if label is not None:
            label.setText(tr("ui_ollama_pull_verifying", "Перевіряємо, чи {model} готова до використання…", model=model))
        # Ollama's pull stream sends `success` only after the model is fully available.
        if active_model:
            self._start_fetch_ai_models(item_id, None, silent=True)

    def _open_local_models_dialog(self) -> None:
        dialog = LocalModelsDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        local_item = next(
            (
                item for item in items
                if str(item.get("provider", "")) == "local_api"
                and str(item.get("base_url", "")).rstrip("/") == dialog.server_url.rstrip("/")
            ),
            None,
        )
        if local_item is None:
            spec = AI_PROVIDERS["local_api"]
            item_id = f"ai_local_api_{len(items) + 1}_{id(dialog) % 10000}"
            item_title = f"{tr('ai.prov.local_api.title', spec['title'])} — {dialog.backend_title}"
            local_item = {
                "id": item_id,
                "provider": "local_api",
                "title": item_title,
                "api_key": dialog.api_key,
                "base_url": dialog.server_url,
                "model": dialog.selected_model,
                "available_models": list(dialog.available_models),
                "managed_backend": dialog.managed_backend,
                "model_path": dialog.model_path,
            }
            items.append(local_item)
        else:
            item_id = str(local_item.get("id", ""))
            local_item.update(
                {
                    "api_key": dialog.api_key,
                    "base_url": dialog.server_url,
                    "model": dialog.selected_model,
                    "available_models": list(dialog.available_models),
                    "managed_backend": dialog.managed_backend,
                    "model_path": dialog.model_path,
                }
            )

        candidate_primary = (
            item_id
            if (dialog.use_as_primary or not str(config.get("ai_primary_id", "")).strip())
            else str(config.get("ai_primary_id", "")).strip()
        )
        next_items, next_primary, next_fallback, removed_ids = prune_ollama_when_local_model_active(
            items,
            candidate_primary,
            str(config.get("ai_fallback_id", "") or ""),
            preferred_local_id=item_id,
        )
        self._cleanup_ollama_item_state(removed_ids)
        config.update({
            "ai_items": next_items,
            "ai_primary_id": next_primary,
            "ai_fallback_id": next_fallback,
        })
        self._ai_provider_connected[item_id] = True
        self._populate_ai_add_combo()
        self._rebuild_ai_cards()
        self._refresh_ai_status_banner()

    def _on_add_ai_provider(self) -> None:
        prov_key = str(self.ai_add_combo.currentData())
        if prov_key == "local_api":
            self._open_local_models_dialog()
            return
        spec = AI_PROVIDERS.get(prov_key)
        if not spec:
            return
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        if any(str(item.get("provider", "")).strip() == prov_key for item in items if isinstance(item, dict)):
            self._populate_ai_add_combo()
            return
        same_count = sum(1 for x in items if x.get("provider") == prov_key)
        base_title = (
            tr(f"ai.prov.{prov_key}.title", spec["title"])
            if prov_key in ("ollama", "local_api") else spec["title"]
        )
        title = base_title if same_count == 0 else f"{base_title} #{same_count + 1}"
        new_id = f"ai_{prov_key}_{len(items) + 1}_{id(title) % 10000}"

        new_entry: Dict[str, Any] = {
            "id": new_id,
            "provider": prov_key,
            "title": title,
            "api_key": "",
            "model": spec["default_model"],
        }
        if prov_key == "local_api":
            new_entry["base_url"] = str(spec.get("default_base_url", "http://localhost:1234/v1"))
        items.append(new_entry)
        config.set("ai_items", items)
        self._populate_ai_add_combo()
        if not str(config.get("ai_primary_id", "")).strip():
            config.set("ai_primary_id", new_id)
        self._rebuild_ai_cards()
        self._refresh_ai_status_banner()
        if prov_key in ("ollama", "local_api"):
            self._start_fetch_ai_models(new_id, None, silent=True)

    def _on_delete_ai_item(self, item_id: str) -> None:
        all_items = list(config.get("ai_items", []))
        removed = next((x for x in all_items if str(x.get("id")) == item_id), None)
        if removed is None:
            return
        if QMessageBox.question(
            self,
            tr("common.confirm", "Підтвердження"),
            tr(
                "confirm.delete_service",
                "Точно видалити сервіс «{name}»?",
                name=str(removed.get("title", removed.get("provider", ""))),
            ),
        ) != QMessageBox.StandardButton.Yes:
            return

        old_t = self._ai_debounce_timers.pop(item_id, None)
        if old_t is not None:
            old_t.stop()
            old_t.deleteLater()
        items = [x for x in all_items if str(x.get("id")) != item_id]
        updates: Dict[str, Any] = {"ai_items": items}
        if str(config.get("ai_primary_id", "")) == item_id:
            updates["ai_primary_id"] = str(items[0].get("id", "")) if items else ""
        if str(config.get("ai_fallback_id", "")) == item_id:
            updates["ai_fallback_id"] = ""
        config.update(updates)
        self._populate_ai_add_combo()
        self._rebuild_ai_cards()
        self._refresh_ai_status_banner()

    def _on_ai_item_field_changed(self, item_id: str, field: str, value: Any) -> None:
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        for x in items:
            if str(x.get("id")) == item_id:
                x[field] = value
                if field in ("api_key", "base_url"):
                    x["available_models"] = []
                break
        config.set("ai_items", items)
        if field in ("api_key", "base_url"):
            self._ai_provider_connected[item_id] = False
            combo = self._ai_model_combos.get(item_id)
            if combo is not None:
                combo.blockSignals(True)
                combo.clear()
                combo.blockSignals(False)
                combo.setEnabled(False)
        self._refresh_ai_test_button(item_id)

    def _auto_sync_all_ai_providers(self) -> None:
        """Автоматично підтягує список моделей для підключених AI-провайдерів."""
        if hasattr(self, "_ensure_tts_tab_built"):
            self._ensure_tts_tab_built(3)
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        for item in items:
            item_id = str(item.get("id", "")).strip()
            prov = str(item.get("provider", "")).strip()
            if not item_id or not prov:
                continue
            spec = AI_PROVIDERS.get(prov, {})
            if not spec.get("needs_key", True) or str(item.get("api_key", "")).strip():
                self._start_fetch_ai_models(item_id, None, silent=True)

    def _start_fetch_ai_models(self, item_id: str, btn: Optional[QPushButton], silent: bool = False) -> None:
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        item = next((x for x in items if str(x.get("id")) == item_id), None)
        if not item:
            return
        prov = str(item.get("provider", "gemini")).strip()
        spec = AI_PROVIDERS.get(prov, AI_PROVIDERS["gemini"])
        api_key = str(item.get("api_key", "")).strip()
        base_url = str(item.get("base_url", "")).strip()
        self._ai_provider_connected[item_id] = False
        item["available_models"] = []
        config.set("ai_items", items)
        combo = self._ai_model_combos.get(item_id)
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
            combo.setEnabled(False)
        if spec.get("needs_key", True) and not api_key:
            if not silent:
                QMessageBox.warning(self, tr("ui_229", "Пошук AI моделей"), tr("ui_192", "Спочатку введіть API ключ."))
            return

        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(False)
                btn.setText(tr("ui_176", "⏳ Пошук..."))
            except RuntimeError:
                pass
        st_lbl = self._ai_status_labels.get(item_id)
        if st_lbl is not None:
            try:
                st_lbl.setText(tr("ui_230", "⏳ Завантаження списку моделей через API..."))
            except RuntimeError:
                pass

        def _worker() -> None:
            try:
                models = fetch_ai_provider_models(prov, api_key, base_url)
                self._safe_emit(self.ai_models_fetched, item_id, models, "", btn, silent)
            except Exception as exc:
                self._safe_emit(self.ai_models_fetched, item_id, [], str(exc), btn, silent)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ai_models_fetched(
        self, item_id: str, models: object, err: str, btn: object, silent: bool
    ) -> None:
        if isinstance(btn, QPushButton):
            try:
                btn.setEnabled(True)
                btn.setText(tr("ui_224", "🔄 Оновити моделі"))
            except RuntimeError:
                pass

        st_lbl = self._ai_status_labels.get(item_id)
        if err:
            failed_item = next(
                (x for x in config.get("ai_items", []) if str(x.get("id")) == item_id),
                {},
            )
            failed_provider = str(failed_item.get("provider", ""))
            self._ai_provider_connected[item_id] = False
            items = list(config.get("ai_items", []))
            for current in items:
                if str(current.get("id")) == item_id:
                    current["available_models"] = []
                    break
            config.set("ai_items", items)
            combo = self._ai_model_combos.get(item_id)
            if combo is not None:
                combo.blockSignals(True)
                combo.clear()
                combo.blockSignals(False)
                combo.setEnabled(False)
            if failed_provider == "ollama":
                self._ollama_connections[item_id] = False
                items = list(config.get("ai_items", []))
                for item in items:
                    if str(item.get("id")) == item_id:
                        item["available_models"] = []
                        break
                config.set("ai_items", items)
                combo = self._ai_model_combos.get(item_id)
                if combo is not None:
                    combo.blockSignals(True)
                    combo.clear()
                    combo.blockSignals(False)
                self._refresh_ollama_model_button(item_id)
                self._refresh_ai_test_button(item_id)
                if st_lbl is not None:
                    st_lbl.setText(tr("ui_ollama_disconnected", "⚪ Ollama не підключена — список моделей з’явиться після підключення"))
                if not silent:
                    QMessageBox.information(self, tr("ui_229", "Пошук AI моделей"), tr("ui_ollama_connect_hint", "Не вдалося підключитися до Ollama. Переконайтеся, що вона встановлена й запущена."))
                return
            if failed_provider == "local_api" and any(
                marker in err.casefold()
                for marker in (
                    "connection refused",
                    "actively refused",
                    "failed to establish a new connection",
                    "max retries exceeded",
                    "timed out",
                )
            ):
                managed_backend = str(failed_item.get("managed_backend", "")).strip()
                failed_base_url = str(failed_item.get("base_url", "")).casefold()
                err_lower = err.casefold()
                is_lm_studio = (
                    managed_backend == "lmstudio"
                    or "127.0.0.1:1234" in failed_base_url
                    or "localhost:1234" in failed_base_url
                    or "port=1234" in err_lower
                    or "localhost:1234" in err_lower
                    or "127.0.0.1:1234" in err_lower
                )
                if is_lm_studio:
                    if managed_backend == "lmstudio" and not bool(config.get("ai_spellcheck_enabled", False)):
                        status_text = tr(
                            "ui_local_api_lmstudio_disabled",
                            "⚪ AI Орфографію вимкнено. Увімкніть її — SilentVoice запустить вибрану модель LM Studio автоматично.",
                        )
                        dialog_text = ""
                    else:
                        status_text = tr(
                            "ui_local_api_lmstudio_offline",
                            "⚪ LM Studio не відповідає. Відкрийте її та увімкніть Local Server, потім натисніть «Оновити моделі».",
                        )
                        dialog_text = tr(
                            "ui_local_api_lmstudio_offline_dialog",
                            "Не вдалося з’єднатися з LM Studio. Переконайтеся, що програма запущена й Local Server увімкнений, а потім спробуйте ще раз.",
                        )
                else:
                    status_text = tr(
                        "ui_local_api_server_offline",
                        "⚪ Локальний сервер не відповідає. Запустіть його та натисніть «Оновити моделі».",
                    )
                    dialog_text = status_text[2:] if status_text.startswith("⚪ ") else status_text
                if st_lbl is not None:
                    try:
                        st_lbl.setText(status_text)
                    except RuntimeError:
                        pass
                if not silent and dialog_text:
                    QMessageBox.information(self, tr("ui_229", "Пошук AI моделей"), dialog_text)
                return
            if st_lbl is not None:
                try:
                    st_lbl.setText(tr("ui_f_008", "🔴 Помилка API: {err}", err=err[:95]))
                except RuntimeError:
                    pass
            if not silent:
                QMessageBox.warning(self, tr("ui_229", "Пошук AI моделей"), tr("ui_f_015", "Не вдалося завантажити моделі:\n{err}", err=err))
            return
        model_list = [str(m).strip() for m in (models if isinstance(models, list) else []) if str(m).strip()]
        active_pull = self._ollama_model_pull_active.get(item_id)
        if active_pull:
            active_key = normalize_ollama_model_name(active_pull)
            model_list = [m for m in model_list if normalize_ollama_model_name(m) != active_key]
        items: List[Dict[str, Any]] = list(config.get("ai_items", []))
        self._ai_provider_connected[item_id] = True
        saved_model = ""
        default_model = ""
        auto_mid = str(getattr(_ai_corrector, "GEMINI_AUTO_MODEL", "__auto__"))
        for x in items:
            if str(x.get("id")) == item_id:
                prov = str(x.get("provider", "gemini"))
                if prov == "gemini" and model_list and auto_mid not in model_list:
                    model_list.insert(0, auto_mid)
                x["available_models"] = model_list
                if prov == "ollama":
                    self._ollama_connections[item_id] = True
                default_model = str(AI_PROVIDERS.get(prov, AI_PROVIDERS["gemini"])["default_model"])
                saved_model = str(x.get("model", "")).strip() or default_model
                if prov != "ollama" and model_list and saved_model not in model_list:
                    saved_model = model_list[0]
                    x["model"] = saved_model
                ollama_choice_keys = {
                    normalize_ollama_model_name(name)
                    for name in (*OLLAMA_RECOMMENDED_MODELS, *model_list)
                }
                if prov == "ollama" and normalize_ollama_model_name(saved_model) not in ollama_choice_keys:
                    saved_model = OLLAMA_RECOMMENDED_MODELS[0]
                    x["model"] = saved_model
                if not str(x.get("model", "")).strip() and model_list:
                    x["model"] = model_list[0]
                    saved_model = model_list[0]
                break
        config.set("ai_items", items)

        combo = self._ai_model_combos.get(item_id)
        if combo is not None:
            try:
                cur_txt = self._selected_ai_model(combo) or saved_model
                choices: List[str] = []
                provider = str(next((x.get("provider", "") for x in items if str(x.get("id")) == item_id), ""))
                candidates = (
                    [*([cur_txt] if any(normalize_ollama_model_name(cur_txt) == normalize_ollama_model_name(name) for name in (*OLLAMA_RECOMMENDED_MODELS, *model_list)) else []), *OLLAMA_RECOMMENDED_MODELS, *model_list]
                    if provider == "ollama"
                    else list(model_list)
                )
                for cand in candidates:
                    if cand and (
                        normalize_ollama_model_name(cand) not in {normalize_ollama_model_name(choice) for choice in choices}
                        if provider == "ollama"
                        else cand not in choices
                    ):
                        choices.append(cand)
                combo.blockSignals(True)
                combo.clear()
                if provider == "ollama":
                    installed_model_keys = {normalize_ollama_model_name(name) for name in model_list}
                    installed_label = tr("ui_ollama_model_installed", "встановлено")
                    for model_name in choices:
                        model_key = normalize_ollama_model_name(model_name)
                        label = f"{model_name} ({installed_label})" if model_key in installed_model_keys else model_name
                        combo.addItem(label, model_name)
                    selected_model = next(
                        (choice for choice in choices if normalize_ollama_model_name(choice) == normalize_ollama_model_name(cur_txt)),
                        choices[0],
                    )
                    combo.setCurrentIndex(combo.findData(selected_model))
                elif provider == "gemini":
                    auto_label = tr("ai.model.auto_recommended", "Авто (рекомендовано)")
                    for model_name in choices:
                        combo.addItem(auto_label if model_name == auto_mid else model_name, model_name)
                    if cur_txt and choices:
                        selected_model = cur_txt if cur_txt in choices else choices[0]
                        idx = combo.findData(selected_model)
                        combo.setCurrentIndex(idx if idx >= 0 else 0)
                else:
                    combo.addItems(choices)
                    if cur_txt and choices:
                        combo.setCurrentText(cur_txt if cur_txt in choices else choices[0])
                combo.setEnabled(bool(choices))
                combo.blockSignals(False)
                if provider == "ollama":
                    self._refresh_ollama_model_button(item_id)
                self._refresh_ai_test_button(item_id)
            except RuntimeError:
                pass

        if st_lbl is not None:
            try:
                if self._ollama_connections.get(item_id, False):
                    family_count = len({ollama_model_family_key(model) for model in model_list if ollama_model_family_key(model)})
                    st_lbl.setText(tr("ui_ollama_connected", "🟢 Ollama підключена • встановлено сімейств моделей: {count}", count=family_count))
                else:
                    st_lbl.setText(tr("ui_f_016", "🟢 Завантажено моделей: {count}", count=len(model_list)))
            except RuntimeError:
                pass

        if not silent and not model_list:
            QMessageBox.information(self, tr("ui_229", "Пошук AI моделей"), tr("ui_231", "Список моделей порожній."))
