"""ui/main_window/tts_local_tab.py — Вкладка локальних TTS-рушіїв, вибір голосу, клонування голосу, завантаження моделей та FFmpeg-попередження."""

from __future__ import annotations

import html as _html
import os
from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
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
    ENGINE_SPECS,
    FFMPEG_ENGINE_ID,
    register_custom_clone_sample,
)

from ui.dialogs import (
    ElidedLabel,
    HelpButton,
    apply_emoji_button_icon,
)
from ui.overlay_window import ReactionInputController

from ._compat import (
    LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog,
    config,
    get_discrete_gpu_vram_gb,
    has_hardware_gpu,
    is_ffmpeg_installed,
    run_in_background,
    tts_manager,
)
from .styles import _fit_compact_action_btn, make_header_with_help, wrap_long_tokens
from .widgets import (
    QComboBox,
    ScrollableTabWidget,
    VoiceComboBox,
    _VoiceDropCard,
)


class TtsLocalTabMixin:
    """Вкладка локальних TTS-рушіїв, вибір голосу, клонування голосу, завантаження моделей та FFmpeg-попередження."""

    def _build_page_tts(self, defer_hidden: bool = False) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 4, 2)
        lay.setSpacing(10)

        header = make_header_with_help(
            tr("ui_087", "🎙️ Голос та Озвучка"),
            tr("ui_114", "Налаштування голосу (TTS)"),
            tr(
                "ui_115",
                "<b>Як влаштований вибір голосів:</b><br>"
                "Угорі у блоці <b>«Ваш активний голос»</b> показуються лише готові до роботи голоси.<br><br>"
                "• <b>Локальні-голоси</b> — офлайн-голоси (працюють без інтернету). Завантажуються у 1 клік, можна попередньо прослухати.<br>"
                "• <b>Онлайн-голоси</b> — безкоштовний Edge-TTS або сервіси за API-ключем (OpenAI, ElevenLabs, Google Cloud, Fish Audio) чи Telegram-бот.<br><br>"
                "<i>Найпростіший старт без налаштувань — безкоштовний Edge-TTS або локальний голос Piper / Silero.</i>",
            ),
        )
        lay.addWidget(header)

        # Верхній блок активного голосу + швидка перевірка
        active_card = QFrame()
        active_card.setProperty("class", "cardHighlight")
        ac_lay = QVBoxLayout(active_card)
        ac_lay.setContentsMargins(14, 10, 14, 10)
        ac_lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        row1.addWidget(QLabel(tr("ui_116", "<b>Ваш активний голос:</b>")))

        self.tts_engine_combo = QComboBox()
        self.tts_engine_combo.setToolTip(tr("ui_117", "Список встановлених TTS"))
        self.tts_engine_combo.setMinimumWidth(190)
        self.tts_engine_combo.currentIndexChanged.connect(self._on_tts_page_engine_changed)
        row1.addWidget(self.tts_engine_combo, 1)

        self.tts_voice_combo = VoiceComboBox()
        self.tts_voice_combo.setToolTip(tr("ui_118", "Виберіть голос обраного TTS (Ж — жіночий, М — чоловічий)"))
        self.tts_voice_combo.setMinimumWidth(190)
        self.tts_voice_combo.currentIndexChanged.connect(self._on_tts_page_voice_changed)
        row1.addWidget(self.tts_voice_combo, 1)

        self.save_tts_audio_btn = QPushButton()
        self.save_tts_audio_btn.setFixedSize(36, 32)
        self.save_tts_audio_btn.setStyleSheet("padding: 0px;")
        apply_emoji_button_icon(self.save_tts_audio_btn, "💾", 17)
        self.save_tts_audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_tts_audio_btn.setToolTip(
            tr("tts.save_audio_tooltip", "Згенерувати та записати вписаний текст у .wav файл (вибрати куди зберегти)")
        )
        self.save_tts_audio_btn.clicked.connect(self._on_save_tts_audio_clicked)
        row1.addWidget(self.save_tts_audio_btn)
        ac_lay.addLayout(row1)

        # Рядок для швидкої перевірки голосу прямо тут
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.test_voice_input = QLineEdit()
        self.test_voice_input.setPlaceholderText(tr("ui_119", "Напишіть сюди будь-яку фразу для перевірки вибраного голосу..."))
        self.test_voice_input.setText(self._get_default_test_phrase())
        self.test_voice_reaction_controller = ReactionInputController(
            self.test_voice_input,
            anchor_widget=self.test_voice_input,
            prefer_below=True,
            hide_on_focus_out=True,
        )
        self.test_voice_input.returnPressed.connect(self._on_test_voice_clicked)
        row2.addWidget(self.test_voice_input, 1)

        test_voice_btn = QPushButton(tr("ui_121", "🔊 Прослухати тест"))
        test_voice_btn.setProperty("class", "primaryBtn")
        test_voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        test_voice_btn.clicked.connect(self._on_test_voice_clicked)
        row2.addWidget(test_voice_btn)
        ac_lay.addLayout(row2)

        lay.addWidget(active_card)

        # Нижня частина: 6 вкладок (Локальні-голоси / Онлайн-голоси / Усі налаштування / AI Орфографія / Читання тексту / Чат Twitch)
        self.tts_tabs = ScrollableTabWidget()
        self.tts_tabs.addTab(self._build_tts_tab_models(), tr("ui_123", "💻 Локальні-голоси"))
        self._deferred_tts_tabs: Dict[int, Tuple[QWidget, str]] = {}
        self._tts_tabs_deferred_connected = False
        deferred_tabs = (
            (1, "_build_tts_tab_online", tr("ui_124", "🌐 Онлайн-голоси")),
            (2, "_build_tts_tab_all_settings", tr("ui_125", "⚙️ Усі налаштування")),
            (3, "_build_tts_tab_ai_spellcheck", tr("ui_126", "🪄 AI Орфографія")),
            (4, "_build_tts_tab_selection_reader", tr("ui_tts_tab_reader", "📖 Читання тексту")),
            (5, "_build_tts_tab_twitch_chat", tr("ui_tts_tab_twitch", "💬 Чат Twitch")),
        )
        if defer_hidden:
            for t_idx, builder_name, tab_title in deferred_tabs:
                host = QWidget()
                host_lay = QVBoxLayout(host)
                host_lay.setContentsMargins(0, 0, 0, 0)
                host_lay.setSpacing(0)
                self.tts_tabs.addTab(host, tab_title)
                self._deferred_tts_tabs[t_idx] = (host, builder_name)
            self.tts_tabs.currentChanged.connect(self._on_tts_tab_changed)
            self._tts_tabs_deferred_connected = True
        else:
            for _t_idx, builder_name, tab_title in deferred_tabs:
                self.tts_tabs.addTab(getattr(self, builder_name)(), tab_title)
        lay.addWidget(self.tts_tabs, 1)

        self._sync_tts_page_selectors()
        return page

    def _on_tts_tab_changed(self, idx: int) -> None:
        tts_manager.notify_ui_interaction()
        self._ensure_tts_tab_built(idx, sync_selectors=True)

    def _ensure_tts_tab_built(self, idx: int, *, sync_selectors: bool = True) -> bool:
        pending = getattr(self, "_deferred_tts_tabs", None)
        if not pending or idx not in pending:
            return False
        host, builder_name = pending.pop(idx)
        tab_widget = getattr(self, builder_name)()
        host_lay = host.layout()
        if host_lay is not None:
            host_lay.addWidget(tab_widget)
        if sync_selectors:
            if idx == 1 and hasattr(self, "_populate_online_add_combo"):
                self._populate_online_add_combo()
            elif idx == 2:
                prev_flag = getattr(self, "_building_initial_ui", False)
                self._building_initial_ui = True
                try:
                    self._sync_tts_page_selectors()
                finally:
                    self._building_initial_ui = prev_flag
                if hasattr(self, "_rebuild_voice_presets_ui"):
                    self._rebuild_voice_presets_ui()
            elif idx == 3 and hasattr(self, "_populate_ai_add_combo"):
                self._populate_ai_add_combo()
            elif idx == 4 and hasattr(self, "_refresh_selection_reader_voice_selectors"):
                self._refresh_selection_reader_voice_selectors()
            elif idx == 5 and hasattr(self, "_refresh_twitch_chat_voice_selectors"):
                self._refresh_twitch_chat_voice_selectors()
        return True

    def _on_test_voice_clicked(self) -> None:
        txt = self.test_voice_input.text().strip() or self._get_default_test_phrase()
        txt = self.test_voice_reaction_controller.expand_for_submit(txt)
        tts_manager.speak(txt, save_history=False, skip_spellcheck=True)

    def _on_save_tts_audio_clicked(self) -> None:
        txt = self.test_voice_input.text().strip() if hasattr(self, "test_voice_input") else ""
        if hasattr(self, "test_voice_reaction_controller"):
            txt = self.test_voice_reaction_controller.expand_for_submit(txt)
        if not txt:
            QMessageBox.information(
                self,
                tr("tts.save_audio_title", "Зберегти озвучку"),
                tr("tts.err.enter_text_record", "Введіть текст для запису озвучки."),
            )
            if hasattr(self, "test_voice_input"):
                self.test_voice_input.setFocus()
            return

        from pathlib import Path
        desktop_dir = Path.home() / "Desktop"
        init_dir = desktop_dir if desktop_dir.exists() else Path.home()
        dest_str, _ = QFileDialog.getSaveFileName(
            self,
            tr("tts.save_audio_dialog", "Зберегти озвучку у WAV-файл"),
            str(init_dir / "voice_output.wav"),
            "WAV Audio (*.wav)",
        )
        if not dest_str:
            return
        dest_path = Path(dest_str)
        if dest_path.suffix.lower() != ".wav":
            dest_path = dest_path.with_suffix(".wav")

        self.save_tts_audio_btn.setEnabled(False)
        self.save_tts_audio_btn.setText("⏳")
        self.live_status_label.setText(tr("tts.save_audio_generating", "💾 Генерація аудіофайлу..."))

        def _worker():
            return tts_manager.synthesize_to_file(txt, dest_path)

        def _done(res: Any, err: str) -> None:
            self.save_tts_audio_btn.setEnabled(True)
            self.save_tts_audio_btn.setText("💾")
            can_popup = getattr(self, "_is_foreground_for_popups", None)
            show_popup = bool(can_popup()) if callable(can_popup) else True
            notifier = getattr(self, "notify_error_or_defer", None)
            if err:
                err_txt = str(err).strip()
                self.live_status_label.setText(tr("tts.status.synth_error", "Помилка синтезу"))
                self.live_status_label.setToolTip(err_txt)
                if callable(notifier):
                    notifier(err_txt, tr("common.error", "Помилка"))
                elif show_popup:
                    QMessageBox.warning(self, tr("common.error", "Помилка"), str(err))
                return
            ok, info = res if isinstance(res, tuple) and len(res) == 2 else (False, "")
            if ok:
                self.live_status_label.setToolTip("")
                self.live_status_label.setText(tr("tts.save_audio_done", "✅ Файл збережено: {name}", name=dest_path.name))
                if show_popup:
                    QMessageBox.information(
                        self,
                        tr("tts.save_audio_title", "Зберегти озвучку"),
                        tr("tts.save_audio_success", "Озвучений текст успішно збережено:\n{path}", path=str(info)),
                    )
            else:
                info_txt = str(info).strip()
                self.live_status_label.setText(tr("tts.status.synth_error", "Помилка синтезу"))
                self.live_status_label.setToolTip(info_txt)
                if callable(notifier):
                    notifier(info_txt, tr("common.error", "Помилка"))
                elif show_popup:
                    QMessageBox.warning(self, tr("common.error", "Помилка"), str(info))

        run_in_background(self, _worker, _done)

    def _build_tts_tab_models(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.local_models_layout = QVBoxLayout()
        self.local_models_layout.setSpacing(8)
        lay.addLayout(self.local_models_layout)
        lay.addStretch(1)

        self._rebuild_local_engine_cards()
        scroll.setWidget(content)
        return scroll

    def _rebuild_local_engine_cards(self) -> None:
        if not hasattr(self, "local_models_layout"):
            return
        while self.local_models_layout.count():
            item = self.local_models_layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        for k in list(self._engine_cards_ui.keys()):
            if k in ENGINE_SPECS:
                self._engine_cards_ui.pop(k, None)

        visible_engines = tts_manager.get_visible_local_engines()
        if not visible_engines:
            empty_lbl = QLabel(
                tr("ui_128", "Для обраної мови локальні моделі не передбачені — скористайтеся вкладкою «🌐 Онлайн-голоси» (Microsoft Edge-TTS, Google, ElevenLabs або OpenAI).")
            )
            empty_lbl.setWordWrap(True)
            empty_lbl.setStyleSheet("color: #94A3B8; font-size: 13px; padding: 18px;")
            self.local_models_layout.addWidget(empty_lbl)

        clone_gguf_min_vram = {
            "omnivoice": 2.0,
            "qwen3_tts": 4.0,
            "zonos3_mini": 4.0,
        }
        engine_vram_hints = {
            "omnivoice": "1",
            "zonos3_mini": "2.5",
            "qwen3_tts": "3.5",
        }
        has_gpu = has_hardware_gpu()
        vram_gb = get_discrete_gpu_vram_gb() if has_gpu else None
        for spec in visible_engines:
            eng_id = spec["id"]
            installed = tts_manager.is_engine_installed(eng_id)
            is_clone_gguf = eng_id in clone_gguf_min_vram
            min_vram_gb = clone_gguf_min_vram.get(eng_id)
            if min_vram_gb is not None and not installed and has_gpu and vram_gb is not None and vram_gb < min_vram_gb:
                continue

            card = (
                _VoiceDropCard(lambda p, eid=eng_id: self._set_clone_ref_file(eid, p))
                if is_clone_gguf
                else QFrame()
            )
            card.setProperty("class", "card")
            c_lay = QVBoxLayout(card)
            c_lay.setContentsMargins(14, 10, 14, 10)
            c_lay.setSpacing(6)

            top_r = QHBoxLayout()
            top_r.setSpacing(8)

            card_title = (
                tr(f"tts.title.{eng_id}", str(spec["title"]))
                if is_clone_gguf
                else str(spec["title"])
            )
            t_lbl = QLabel(f"<b>{card_title}</b>")
            t_lbl.setStyleSheet("color: #FFFFFF; font-size: 14px;")
            top_r.addWidget(t_lbl)

            size_txt = tr(f"tts.size.{eng_id}", str(spec["size_label"]))
            vram_gb_str = engine_vram_hints.get(eng_id)
            if vram_gb_str is not None:
                vram_txt = tr("tts.vram.gb", "VRAM ~{gb} ГБ", gb=vram_gb_str)
                meta_lbl = QLabel(
                    f"<span>{_html.escape(size_txt)}</span><br>"
                    f"<span style='color:#64748B;font-size:10.5px;'>{_html.escape(vram_txt)}</span>"
                )
            else:
                meta_lbl = QLabel(size_txt)
            meta_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            meta_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            top_r.addWidget(meta_lbl)
            top_r.addStretch(1)

            listen_btn = QPushButton(tr("ui_129", "🎧 Прослухати"))
            listen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            listen_btn.setToolTip(tr("ui_130", "Відкрити список доступних голосів для прослуховування"))
            _fit_compact_action_btn(listen_btn)
            if is_clone_gguf:
                listen_btn.clicked.connect(
                    lambda checked=False, eid=eng_id, title=str(spec["title"]): self._open_voice_samples_dialog(
                        eid,
                        title,
                        clone_picker=True,
                    )
                )
            else:
                listen_btn.clicked.connect(
                    lambda checked=False, eid=eng_id, title=spec["title"]: self._open_voice_samples_dialog(eid, str(title))
                )
            top_r.addWidget(listen_btn)

            action_btn = QPushButton()
            action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            _fit_compact_action_btn(action_btn)
            action_btn.clicked.connect(lambda checked=False, eid=eng_id: self._on_local_engine_action_clicked(eid))
            top_r.addWidget(action_btn)

            cancel_btn = QPushButton(tr("tts.dl.cancel_btn", "✕ Скасувати"))
            cancel_btn.setProperty("class", "dangerBtn")
            cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            _fit_compact_action_btn(cancel_btn)
            cancel_btn.setVisible(False)
            cancel_btn.clicked.connect(lambda checked=False, eid=eng_id: self._on_cancel_model_download_clicked(eid))
            top_r.addWidget(cancel_btn)

            c_lay.addLayout(top_r)

            clone_ui: Dict[str, Any] = {}
            if is_clone_gguf:
                clone_ui = self._build_llama_tts_clone_opts(eng_id, str(spec["title"]), c_lay)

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

            card_entry: Dict[str, Any] = {
                "meta_label": meta_lbl,
                "progress": prog_bar,
                "prog_label": prog_lbl,
                "action_btn": action_btn,
                "cancel_btn": cancel_btn,
                "listen_btn": listen_btn,
            }
            card_entry.update(clone_ui)
            self._engine_cards_ui[eng_id] = card_entry
            self._update_engine_card_state(eng_id, installed)
            if tts_manager.is_downloading(eng_id):
                pct, label = self._download_ui_state.get(
                    eng_id,
                    tts_manager.get_download_progress(eng_id) or (1, tr("ui_411", "Підготовка до встановлення...")),
                )
                self._on_model_download_progress(eng_id, pct, label)
            self.local_models_layout.addWidget(card)

    def _build_llama_tts_clone_opts(self, eng_id: str, eng_title: str, parent_layout: QVBoxLayout) -> Dict[str, Any]:
        """Додає панель статусу файлу клонування, кнопку додавання голосу та транскрипт (для Qwen3-TTS)."""
        opts_widget = QWidget()
        opts_v = QVBoxLayout(opts_widget)
        opts_v.setContentsMargins(0, 2, 0, 0)
        opts_v.setSpacing(6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        ref_lbl = ElidedLabel("")
        row.addWidget(ref_lbl, 1)

        clear_ref_btn = QPushButton("✕")
        clear_ref_btn.setProperty("class", "dangerBtn")
        clear_ref_btn.setFixedSize(28, 28)
        clear_ref_btn.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        clear_ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_ref_btn.setToolTip(tr("llama_tts.clear_ref_tip", "Скинути вибраний файл і використовувати стандартний голос"))
        clear_ref_btn.clicked.connect(lambda checked=False, eid=eng_id: self._clear_clone_ref_file(eid))
        row.addWidget(clear_ref_btn)

        choose_ref_btn = QPushButton(tr("ov.pick_file", "Обрати голос"))
        choose_ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_ref_btn.setToolTip(
            tr("ov.pick_file_tip", "Оберіть або перетягніть .wav/.mp3/.ogg файл зразка голосу для клонування")
        )
        _fit_compact_action_btn(choose_ref_btn)
        choose_ref_btn.clicked.connect(lambda checked=False, eid=eng_id: self._pick_clone_ref_file(eid))
        row.addWidget(choose_ref_btn)

        settings_btn: Optional[QPushButton] = None
        if eng_id == "omnivoice":
            settings_btn = QPushButton(tr("omnivoice.settings_btn", "Налаштування"))
            settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            settings_btn.setToolTip(
                tr("omnivoice.settings_btn_tip", "Режим клонування / конструктора голосу, текст референсу, кроки (16/32) та шепіт")
            )
            _fit_compact_action_btn(settings_btn)
            settings_btn.clicked.connect(self._open_omnivoice_settings_dialog)
            row.addWidget(settings_btn)

        opts_v.addLayout(row)

        parent_layout.addWidget(opts_widget)
        res: Dict[str, Any] = {
            "opts_widget": opts_widget,
            "ref_lbl": ref_lbl,
            "clear_ref_btn": clear_ref_btn,
            "choose_ref_btn": choose_ref_btn,
        }
        if settings_btn is not None:
            res["settings_btn"] = settings_btn
        return res

    def _open_voice_samples_dialog(self, engine_id: str, title: str, *, clone_picker: bool = False) -> None:
        from ui.dialogs import VoiceSamplesDialog

        if clone_picker:
            VoiceSamplesDialog(
                engine_id,
                title,
                self,
                on_select_sample=lambda p, e=engine_id: self._set_clone_ref_file(e, p),
                allow_install=tts_manager.is_engine_installed(engine_id),
                selected_sample_path=str(config.get(f"{engine_id}_ref_path", "") or ""),
                on_delete_sample=lambda _p, e=engine_id: self._on_clone_sample_deleted(e),
            ).exec()
        else:
            VoiceSamplesDialog(engine_id, title, self).exec()

    def _open_omnivoice_settings_dialog(self) -> None:
        from ui.dialogs import OmniVoiceSettingsDialog

        dlg = OmniVoiceSettingsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_clone_card_ui("omnivoice")

    def _pick_clone_ref_file(self, engine_id: str) -> None:
        ref_key = f"{engine_id}_ref_path"
        cur = str(config.get(ref_key, "") or "").strip()
        start_dir = os.path.dirname(cur) if cur and os.path.exists(cur) else ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("ov.pick_dlg_title", "Оберіть файл голосу для клонування"),
            start_dir,
            tr("ov.pick_dlg_filter", "Аудіофайли (*.wav *.mp3 *.ogg *.flac *.m4a);;Усі файли (*.*)"),
        )
        if path:
            self._set_clone_ref_file(engine_id, path)

    def _set_clone_ref_file(self, engine_id: str, path: str) -> None:
        clean = str(path or "").strip()
        if not clean or not os.path.isfile(clean):
            return
        prev_ref = str(config.get(f"{engine_id}_ref_path", "") or "").strip()
        resolved = register_custom_clone_sample(engine_id, clean) or clean
        config.set(f"{engine_id}_ref_path", resolved)
        if engine_id == "omnivoice":
            config.set("omnivoice_mode", "clone")
            if prev_ref != resolved:
                from core.omnivoice_tts import get_default_omnivoice_ref_text

                auto_txt = get_default_omnivoice_ref_text(resolved)
                config.set("omnivoice_ref_text", auto_txt)
                config.set("omnivoice_ref_text_path", resolved if auto_txt else "")
            if str(config.get("active_engine", "") or "").strip() == "omnivoice":
                tts_manager.schedule_smart_warmup(0.2, "omnivoice_ref_changed")
        self._refresh_clone_card_ui(engine_id)

    def _on_clone_sample_deleted(self, engine_id: str) -> None:
        refreshed: set[str] = set()
        for eid in (engine_id, "omnivoice", "qwen3_tts", "zonos3_mini"):
            if eid and eid not in refreshed and eid in self._engine_cards_ui:
                refreshed.add(eid)
                self._refresh_clone_card_ui(eid)

    def _clear_clone_ref_file(self, engine_id: str) -> None:
        config.set(f"{engine_id}_ref_path", "")
        if engine_id == "omnivoice":
            config.set("omnivoice_ref_text", "")
            config.set("omnivoice_ref_text_path", "")
        self._refresh_clone_card_ui(engine_id)

    def _refresh_clone_card_ui(self, engine_id: str) -> None:
        ui = self._engine_cards_ui.get(engine_id)
        if not ui:
            return
        installed = tts_manager.is_engine_installed(engine_id)
        listen_btn = ui.get("listen_btn")
        if isinstance(listen_btn, QPushButton):
            listen_btn.setVisible(True)
        choose_btn = ui.get("choose_ref_btn")
        if isinstance(choose_btn, QPushButton):
            choose_btn.setVisible(installed)
        opts_w = ui.get("opts_widget")
        if isinstance(opts_w, QWidget):
            opts_w.setVisible(installed)
        ref_path = str(config.get(f"{engine_id}_ref_path", "") or "").strip()
        has_ref = bool(ref_path and os.path.isfile(ref_path))
        clear_btn = ui.get("clear_ref_btn")
        if isinstance(clear_btn, QPushButton):
            clear_btn.setVisible(installed and has_ref)
        ref_lbl = ui.get("ref_lbl")
        if isinstance(ref_lbl, QLabel):
            if engine_id == "omnivoice":
                from core.omnivoice_tts import (
                    format_omnivoice_design_summary_localized,
                    normalize_omnivoice_mode,
                    normalize_omnivoice_steps,
                )

                ov_mode = normalize_omnivoice_mode()
                ov_steps = normalize_omnivoice_steps()
                ov_whisper = ""
                if ov_mode == "clone" and has_ref:
                    name = os.path.basename(ref_path)
                    ref_lbl.setStyleSheet("color: #34D399; font-size: 12px;")
                    ref_lbl.setText(
                        tr(
                            "omnivoice.card.clone_status",
                            "🎤 {name} · {steps} кр.{whisper}",
                            name=name,
                            steps=ov_steps,
                            whisper=ov_whisper,
                        )
                    )
                    ref_lbl.setToolTip(ref_path)
                else:
                    instruct_loc = format_omnivoice_design_summary_localized()
                    ref_lbl.setStyleSheet("color: #60A5FA; font-size: 12px;")
                    design_txt = tr(
                        "omnivoice.card.design_status",
                        "✨ Конструктор голосу ({instruct}) · {steps} кр.",
                        instruct=instruct_loc,
                        steps=ov_steps,
                    )
                    ref_lbl.setText(design_txt)
                    ref_lbl.setToolTip(design_txt)
            elif has_ref:
                name = os.path.basename(ref_path)
                ref_lbl.setStyleSheet("color: #34D399; font-size: 12px;")
                ref_lbl.setText(tr("ov.ref_selected", "🎤 {name}", name=name))
                ref_lbl.setToolTip(ref_path)
            else:
                ref_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
                default_text = tr("llama_tts.ref_default", "🎙️ Стандартний голос (без клонування)")
                ref_lbl.setText(default_text)
                ref_lbl.setToolTip(default_text)

    def _select_engine_and_voice(self, engine_id: str, voice_id: str) -> None:
        config.update({"active_engine": engine_id, "active_voice": voice_id})
        self._sync_tts_page_selectors()
        self._refresh_status_banners()
        tts_manager.schedule_smart_warmup(0.2, "engine_changed")
        QTimer.singleShot(0, lambda e=engine_id, v=voice_id: self._maybe_prompt_ffmpeg_install(e, v, from_voice_switch=True))

    def _sync_tts_page_selectors(self) -> None:
        if not hasattr(self, "tts_engine_combo"):
            return

        available = tts_manager.get_available_active_engines()
        self.tts_engine_combo.blockSignals(True)
        self.tts_voice_combo.blockSignals(True)

        self.tts_engine_combo.clear()
        self.tts_voice_combo.clear()

        if not available:
            config.update({"active_engine": "", "active_voice": "", "fallback_engine": "", "fallback_voice": ""})
            self.tts_engine_combo.blockSignals(False)
            self.tts_voice_combo.blockSignals(False)
            if hasattr(self, "all_prim_eng_combo"):
                self.all_prim_eng_combo.clear()
                self.all_prim_voice_combo.clear()
                self.all_fb_eng_combo.clear()
                self.all_fb_voice_combo.clear()
                self.all_fb_voice_combo.setVisible(False)
            self._rebuild_dsp_settings_cards()
            self._refresh_selection_reader_voice_selectors()
            self._refresh_twitch_chat_voice_selectors()
            self._refresh_reaction_commands_for_engine()
            if hasattr(self, "keyboard_hook"):
                self.keyboard_hook.update_from_config(config.data)
            return

        cur_eng = str(config.get("active_engine", ""))
        eng_idx = 0
        for i, entry in enumerate(available):
            self.tts_engine_combo.addItem(entry["title"], entry["id"])
            if entry["id"] == cur_eng:
                eng_idx = i

        self.tts_engine_combo.setCurrentIndex(eng_idx)
        active_eng = str(self.tts_engine_combo.currentData() or "")

        voices = tts_manager.get_voices_for_engine(active_eng)
        cur_v = str(config.get("active_voice", ""))
        v_idx = 0
        for i, v in enumerate(voices):
            self.tts_voice_combo.add_gender_item(v["name"], v["id"], str(v.get("gender", "")))
            if v["id"] == cur_v:
                v_idx = i

        active_voice = ""
        if voices:
            self.tts_voice_combo.setCurrentIndex(v_idx)
            active_voice = str(self.tts_voice_combo.currentData() or "")

        config.update({"active_engine": active_eng, "active_voice": active_voice})
        self.tts_engine_combo.blockSignals(False)
        self.tts_voice_combo.blockSignals(False)

        # Синхронізація вкладки «Усі налаштування» (Головний TTS, Запасний TTS та картки DSP)
        if hasattr(self, "all_prim_eng_combo"):
            self.all_prim_eng_combo.blockSignals(True)
            self.all_prim_voice_combo.blockSignals(True)
            self.all_fb_eng_combo.blockSignals(True)
            self.all_fb_voice_combo.blockSignals(True)

            self.all_prim_eng_combo.clear()
            self.all_prim_voice_combo.clear()
            self.all_fb_eng_combo.clear()
            self.all_fb_voice_combo.clear()

            for entry in available:
                self.all_prim_eng_combo.addItem(entry["title"], entry["id"])
            self.all_prim_eng_combo.setCurrentIndex(eng_idx)

            for v in voices:
                self.all_prim_voice_combo.add_gender_item(v["name"], v["id"], str(v.get("gender", "")))
            if voices:
                self.all_prim_voice_combo.setCurrentIndex(v_idx)

            self.all_fb_eng_combo.addItem(tr("ui_410", "Не використовувати (Вимкнено)"), "")
            cur_fb_eng = str(config.get("fallback_engine", "")).strip()
            fb_eng_idx = 0
            for i, entry in enumerate(available, start=1):
                self.all_fb_eng_combo.addItem(entry["title"], entry["id"])
                if entry["id"] == cur_fb_eng:
                    fb_eng_idx = i
            self.all_fb_eng_combo.setCurrentIndex(fb_eng_idx)
            active_fb_eng = str(self.all_fb_eng_combo.currentData() or "")

            fb_voices = tts_manager.get_voices_for_engine(active_fb_eng) if active_fb_eng else []
            cur_fb_v = str(config.get("fallback_voice", "")).strip()
            fb_v_idx = 0
            for i, v in enumerate(fb_voices):
                self.all_fb_voice_combo.add_gender_item(v["name"], v["id"], str(v.get("gender", "")))
                if v["id"] == cur_fb_v:
                    fb_v_idx = i
            active_fb_voice = ""
            if fb_voices:
                self.all_fb_voice_combo.setCurrentIndex(fb_v_idx)
                active_fb_voice = str(self.all_fb_voice_combo.currentData() or "")

            self.all_fb_voice_combo.setVisible(bool(active_fb_eng))
            config.update({"fallback_engine": active_fb_eng, "fallback_voice": active_fb_voice})

            self.all_prim_eng_combo.blockSignals(False)
            self.all_prim_voice_combo.blockSignals(False)
            self.all_fb_eng_combo.blockSignals(False)
            self.all_fb_voice_combo.blockSignals(False)
            self._rebuild_dsp_settings_cards()

        self._refresh_selection_reader_voice_selectors()
        self._refresh_twitch_chat_voice_selectors()
        self._refresh_reaction_commands_for_engine()
        self._sync_active_engine_settings_btn()
        if not getattr(self, "_building_initial_ui", False):
            self._rebuild_voice_presets_ui()
            if hasattr(self, "keyboard_hook"):
                self.keyboard_hook.update_from_config(config.data)

    def _on_tts_page_engine_changed(self) -> None:
        eng_id = str(self.tts_engine_combo.currentData() or "")
        voices = tts_manager.get_voices_for_engine(eng_id)
        v_id = voices[0]["id"] if voices else ""
        self._select_engine_and_voice(eng_id, v_id)

    def _on_tts_page_voice_changed(self) -> None:
        v_id = self.tts_voice_combo.currentData()
        if v_id:
            config.set("active_voice", str(v_id))
            if hasattr(self, "all_prim_voice_combo"):
                self.all_prim_voice_combo.blockSignals(True)
                idx = self.all_prim_voice_combo.findData(str(v_id))
                if idx >= 0:
                    self.all_prim_voice_combo.setCurrentIndex(idx)
                self.all_prim_voice_combo.blockSignals(False)
            self._refresh_status_banners()
            self._rebuild_dsp_settings_cards()
            tts_manager.schedule_smart_warmup(0.3, "voice_changed")
            cur_eng = str(config.get("active_engine", "")).strip()
            QTimer.singleShot(0, lambda e=cur_eng, v=str(v_id): self._maybe_prompt_ffmpeg_install(e, v, from_voice_switch=True))

    def _on_local_engine_action_clicked(self, engine_id: str) -> None:
        if tts_manager.is_downloading(engine_id):
            return
        if tts_manager.is_engine_installed(engine_id):
            spec = ENGINE_SPECS.get(engine_id, {})
            if QMessageBox.question(self, tr("common.confirm", "Підтвердження"), tr("confirm.delete_model", "Точно видалити модель «{name}» із комп’ютера?", name=str(spec.get("title", engine_id)))) != QMessageBox.StandardButton.Yes:
                return
            tts_manager.delete_engine_model(engine_id)
        else:
            self._start_model_download(engine_id)

    def _start_model_download(self, engine_id: str) -> None:
        if tts_manager.is_downloading(engine_id):
            return
        if not self._ensure_language_confirmed():
            return
        spec = ENGINE_SPECS.get(engine_id, {})
        if "files" in spec and not tts_manager.get_files_for_engine(engine_id):
            return
        if not bool(config.get("hide_local_model_first_run_notice", False)):
            engine_name = str(spec.get("title") or spec.get("name") or engine_id)
            dlg = LocalModelDownloadNoticeDialog(engine_name, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            if dlg.dont_show_again:
                config.set("hide_local_model_first_run_notice", True)
        if engine_id == "qwen3_tts":
            from core.llama_tts import should_prompt_qwen3_quant_for_vram

            vram_gb = get_discrete_gpu_vram_gb()
            if should_prompt_qwen3_quant_for_vram(vram_gb):
                q_dlg = Qwen3QuantChoiceDialog(vram_gb, self)
                if q_dlg.exec() != QDialog.DialogCode.Accepted:
                    return
                chosen_engine = str(getattr(q_dlg, "selected_engine", "qwen3_tts") or "qwen3_tts").strip()
                if chosen_engine == "zonos3_mini":
                    engine_id = "zonos3_mini"
                    if tts_manager.is_downloading(engine_id) or tts_manager.is_engine_installed(engine_id):
                        return
                else:
                    config.set("qwen3_tts_quant", "q8")
            else:
                config.set("qwen3_tts_quant", "q8")
        ui = self._engine_cards_ui.get(engine_id)
        if ui:
            ui["progress"].setVisible(True)
            ui["progress"].setValue(1)
            ui["prog_label"].setVisible(True)
            ui["prog_label"].setText(tr("ui_411", "Підготовка до встановлення..."))
            btn: QPushButton = ui["action_btn"]  # type: ignore
            c_btn = ui.get("cancel_btn")
            if isinstance(c_btn, QPushButton):
                btn.setVisible(False)
                c_btn.setEnabled(True)
                c_btn.setVisible(True)
            else:
                btn.setEnabled(False)
                btn.setText(tr("ui_173", "⏳ Завантаження..."))
        tts_manager.download_engine_model(engine_id)

    def _on_cancel_model_download_clicked(self, engine_id: str) -> None:
        ui = self._engine_cards_ui.get(engine_id)
        if ui:
            c_btn = ui.get("cancel_btn")
            if isinstance(c_btn, QPushButton):
                c_btn.setEnabled(False)
            lbl_w = ui.get("prog_label")
            if isinstance(lbl_w, QLabel):
                lbl_w.setText(tr("tts.dl.cancelling", "Скасування завантаження..."))
        tts_manager.cancel_download(engine_id)

    def _update_engine_card_state(self, engine_id: str, installed: bool) -> None:
        ui = self._engine_cards_ui.get(engine_id)
        if not ui:
            return
        ui["progress"].setVisible(False)
        ui["prog_label"].setVisible(False)
        c_btn = ui.get("cancel_btn")
        if isinstance(c_btn, QPushButton):
            c_btn.setVisible(False)
            c_btn.setEnabled(True)
        btn: QPushButton = ui["action_btn"]  # type: ignore
        btn.setVisible(True)
        if installed:
            btn.setEnabled(True)
            btn.setText(tr("ui_137", "Видалити"))
            btn.setProperty("class", "dangerBtn")
            btn.setToolTip(tr("ui_412", "Видалити цей TTS з комп'ютера"))
        elif engine_id in ("omnivoice", "qwen3_tts", "zonos3_mini") and not has_hardware_gpu():
            btn.setEnabled(False)
            btn.setText(tr("tts.no_gpu_btn", "Немає відеокарти"))
            btn.setProperty("class", "")
            btn.setToolTip(tr("tts.no_gpu_tip", "Для роботи цього рушія потрібна апаратна відеокарта (GPU)."))
        else:
            btn.setEnabled(True)
            btn.setText(tr("ui_134", "Встановити"))
            btn.setProperty("class", "primaryBtn")
            btn.setToolTip(tr("ui_413", "Завантажити та встановити цей TTS на комп'ютер"))
        _fit_compact_action_btn(btn)
        if engine_id in ("omnivoice", "qwen3_tts", "zonos3_mini"):
            self._refresh_clone_card_ui(engine_id)

    def _create_ffmpeg_notice_widget(self, scope: str, *, show_when_installed: bool = False) -> Optional[QFrame]:
        installed = is_ffmpeg_installed()
        downloading = tts_manager.is_downloading(FFMPEG_ENGINE_ID)
        if installed and not show_when_installed and not downloading:
            return None

        box = QFrame()
        box.setProperty("class", "cardHighlight" if scope == "system" else "card")
        if scope == "dsp":
            box.setStyleSheet(
                "QFrame { background-color: rgba(251, 191, 36, 0.08); border: 1px solid rgba(251, 191, 36, 0.35); border-radius: 8px; }"
            )

        lay = QVBoxLayout(box)
        lay.setContentsMargins(14 if scope == "system" else 10, 10 if scope == "system" else 8, 14 if scope == "system" else 10, 10 if scope == "system" else 8)
        lay.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        status_lbl = QLabel()
        status_lbl.setWordWrap(True)
        top_row.addWidget(status_lbl, 1)

        top_row.addWidget(
            HelpButton(
                tr("ui.ffmpeg.help_title", "Навіщо потрібен FFmpeg?"),
                tr(
                    "ui.ffmpeg.help_body",
                    "<b>Чистий звук при зміні швидкості та тону (Pitch):</b><br>"
                    "Коли FFmpeg встановлено, програма змінює швидкість і висоту голосу через фільтр <code>asetrate/atempo</code> без металевих спотворень.<br><br>"
                    "• Якщо FFmpeg не знайдено в системі, використовується спрощений резервний алгоритм.<br>"
                    "• Натисніть <b>«Встановити FFmpeg»</b> — програма автоматично завантажить <code>ffmpeg.exe</code> у локальну папку <code>data/engines/ffmpeg</code> (~114 МБ).",
                ),
            )
        )

        install_btn = QPushButton(tr("ui.ffmpeg.install_btn", "⬇️ Встановити FFmpeg"))
        install_btn.setProperty("class", "primaryBtn")
        install_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        install_btn.setToolTip(tr("ui.ffmpeg.install_tip", "Автоматично завантажити та встановити FFmpeg для чистої зміни швидкості й тону голосу"))
        install_btn.clicked.connect(tts_manager.install_ffmpeg)
        top_row.addWidget(install_btn)

        cancel_btn = QPushButton("✕")
        cancel_btn.setProperty("class", "dangerBtn")
        cancel_btn.setFixedSize(30, 28)
        cancel_btn.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setToolTip(tr("ui.ffmpeg.cancel_tip", "Скасувати завантаження"))
        cancel_btn.clicked.connect(lambda: tts_manager.cancel_download(FFMPEG_ENGINE_ID))
        cancel_btn.setVisible(False)
        top_row.addWidget(cancel_btn)
        lay.addLayout(top_row)

        prog_bar = QProgressBar()
        prog_bar.setRange(0, 100)
        prog_bar.setFixedHeight(8)
        prog_bar.setTextVisible(False)
        prog_bar.setVisible(False)
        lay.addWidget(prog_bar)

        prog_lbl = QLabel()
        prog_lbl.setWordWrap(True)
        prog_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        prog_lbl.setVisible(False)
        lay.addWidget(prog_lbl)

        entry = {
            "scope": scope,
            "box": box,
            "status_lbl": status_lbl,
            "install_btn": install_btn,
            "cancel_btn": cancel_btn,
            "progress": prog_bar,
            "prog_label": prog_lbl,
        }
        self._ffmpeg_ui_bars.append(entry)
        self._apply_ffmpeg_bar_state(entry, installed=installed, downloading=downloading)
        return box

    def _apply_ffmpeg_bar_state(
        self,
        entry: Dict[str, Any],
        *,
        installed: bool,
        downloading: bool,
        progress: Optional[Tuple[int, str]] = None,
        error_text: str = "",
        cancelled: bool = False,
    ) -> None:
        status_lbl = entry["status_lbl"]
        install_btn = entry["install_btn"]
        cancel_btn = entry["cancel_btn"]
        prog_bar = entry["progress"]
        prog_lbl = entry["prog_label"]

        if installed and not downloading:
            status_lbl.setText(tr("ui.ffmpeg.status_ok", "✅ FFmpeg встановлено (чиста зміна швидкості та тону голосу)"))
            status_lbl.setStyleSheet("color: #34D399; font-weight: 700; font-size: 13px;")
            install_btn.setVisible(False)
            cancel_btn.setVisible(False)
            prog_bar.setVisible(False)
            prog_lbl.setVisible(False)
            return

        status_lbl.setText(
            tr(
                "ui.ffmpeg.status_missing",
                "⚠️ FFmpeg не встановлено — без нього швидкість і тон (Pitch) працюють через спрощений алгоритм",
            )
        )
        status_lbl.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 12.5px;")
        install_btn.setVisible(True)

        if downloading:
            pct, msg = progress or tts_manager.get_download_progress(FFMPEG_ENGINE_ID) or (1, tr("tts.dl.ffmpeg_preparing", "Підготовка до встановлення FFmpeg..."))
            install_btn.setVisible(False)
            cancel_btn.setVisible(True)
            cancel_btn.setEnabled(True)
            prog_bar.setVisible(True)
            prog_bar.setValue(pct)
            prog_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px;")
            prog_lbl.setVisible(True)
            prog_lbl.setText(wrap_long_tokens(msg))
            return
        if error_text:
            install_btn.setEnabled(True)
            install_btn.setText(tr("ui.ffmpeg.install_btn", "⬇️ Встановити FFmpeg"))
            cancel_btn.setVisible(False)
            prog_bar.setVisible(False)
            prog_lbl.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            prog_lbl.setVisible(True)
            prog_lbl.setText(wrap_long_tokens(error_text))
            return
        if cancelled:
            install_btn.setEnabled(True)
            install_btn.setText(tr("ui.ffmpeg.install_btn", "⬇️ Встановити FFmpeg"))
            cancel_btn.setVisible(False)
            prog_bar.setVisible(False)
            prog_lbl.setStyleSheet("color: #CBD5E1; font-size: 12px;")
            prog_lbl.setVisible(True)
            prog_lbl.setText(tr("tts.dl.cancelled", "Завантаження скасовано"))
            return

        install_btn.setEnabled(True)
        install_btn.setText(tr("ui.ffmpeg.install_btn", "⬇️ Встановити FFmpeg"))
        cancel_btn.setVisible(False)
        prog_bar.setVisible(False)
        prog_lbl.setVisible(False)

    def _on_model_download_progress(self, engine_id: str, pct: int, label: str) -> None:
        self._download_ui_state[engine_id] = (pct, label)
        if engine_id == "ocr_pack":
            self._on_ocr_install_progress(pct, label)
            return
        if engine_id == FFMPEG_ENGINE_ID:
            for entry in self._ffmpeg_ui_bars:
                self._apply_ffmpeg_bar_state(entry, installed=False, downloading=True, progress=(pct, label))
            self.live_status_label.setText(f"FFmpeg: {pct}%")
            return
        ui = self._engine_cards_ui.get(engine_id)
        if ui:
            ui["progress"].setVisible(True)
            ui["progress"].setValue(pct)
            if tts_manager.is_downloading(engine_id):
                btn: QPushButton = ui["action_btn"]  # type: ignore
                c_btn = ui.get("cancel_btn")
                if isinstance(c_btn, QPushButton):
                    btn.setVisible(False)
                    c_btn.setVisible(True)
                else:
                    btn.setEnabled(False)
                    btn.setText(tr("ui_173", "⏳ Завантаження..."))
            lbl_w: QLabel = ui["prog_label"]  # type: ignore
            lbl_w.setStyleSheet("color: #CBD5E1; font-size: 12px;")
            lbl_w.setVisible(True)
            lbl_w.setText(wrap_long_tokens(label))

    def _on_model_download_failed(self, engine_id: str, err_msg: str) -> None:
        self._download_ui_state.pop(engine_id, None)
        if engine_id == FFMPEG_ENGINE_ID:
            for entry in self._ffmpeg_ui_bars:
                self._apply_ffmpeg_bar_state(entry, installed=False, downloading=False, error_text=err_msg)
            return
        ui = self._engine_cards_ui.get(engine_id)
        if ui:
            ui["progress"].setVisible(False)
            c_btn = ui.get("cancel_btn")
            if isinstance(c_btn, QPushButton):
                c_btn.setVisible(False)
                c_btn.setEnabled(True)
            lbl_w: QLabel = ui["prog_label"]  # type: ignore
            lbl_w.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            lbl_w.setVisible(True)
            lbl_w.setText(wrap_long_tokens(err_msg))
            btn: QPushButton = ui["action_btn"]  # type: ignore
            btn.setVisible(True)
            btn.setEnabled(True)
            btn.setText(tr("ui_134", "Встановити"))
            btn.setProperty("class", "primaryBtn")
            _fit_compact_action_btn(btn)

    def _on_model_download_cancelled(self, engine_id: str) -> None:
        self._download_ui_state.pop(engine_id, None)
        if engine_id == FFMPEG_ENGINE_ID:
            for entry in self._ffmpeg_ui_bars:
                self._apply_ffmpeg_bar_state(entry, installed=False, downloading=False, cancelled=True)
            return
        ui = self._engine_cards_ui.get(engine_id)
        if ui:
            ui["progress"].setVisible(False)
            c_btn = ui.get("cancel_btn")
            if isinstance(c_btn, QPushButton):
                c_btn.setVisible(False)
                c_btn.setEnabled(True)
            lbl_w: QLabel = ui["prog_label"]  # type: ignore
            lbl_w.setStyleSheet("color: #CBD5E1; font-size: 12px;")
            lbl_w.setVisible(True)
            lbl_w.setText(tr("tts.dl.cancelled", "Завантаження скасовано"))
            btn: QPushButton = ui["action_btn"]  # type: ignore
            btn.setVisible(True)
            btn.setEnabled(True)
            btn.setText(tr("ui_134", "Встановити"))
            btn.setProperty("class", "primaryBtn")
            _fit_compact_action_btn(btn)

    def _on_model_status_changed(self, engine_id: str, installed: bool) -> None:
        self._download_ui_state.pop(engine_id, None)
        if engine_id.startswith("online:"):
            self._download_ui_state.pop(engine_id.split(":", 1)[1], None)
        if engine_id == FFMPEG_ENGINE_ID:
            for entry in self._ffmpeg_ui_bars:
                if entry.get("scope") == "system":
                    self._apply_ffmpeg_bar_state(entry, installed=installed, downloading=False)
            self._rebuild_dsp_settings_cards()
            if installed:
                self.live_status_label.setText(tr("ui.ffmpeg.status_ok_short", "✅ FFmpeg встановлено"))
            return
        if engine_id.startswith("online:"):
            self._rebuild_online_cards()
        else:
            self._update_engine_card_state(engine_id, installed)
        if installed and engine_id != FFMPEG_ENGINE_ID:
            avail_ids = {str(a.get("id", "")) for a in tts_manager.get_available_active_engines()}
            if not engine_id.startswith("online:") or engine_id in avail_ids:
                config.set("active_engine", engine_id)
        self._sync_tts_page_selectors()
        if installed:
            tts_manager.schedule_smart_warmup(0.2, "post_install")
