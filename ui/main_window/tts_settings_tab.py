"""ui/main_window/tts_settings_tab.py — Вкладка «Усі налаштування TTS»: головний/запасний TTS, заміна слів, пресети голосу та DSP-картки."""

from __future__ import annotations

import html as _html
from typing import Dict, List, Optional

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.config import BUNDLE_DIR
from core.i18n import tr
from core.tts_manager import (
    ENGINE_SPECS,
    _resolve_dsp_key_and_defaults,
    get_engine_dsp_settings,
    save_engine_dsp_settings,
)

from ui.dialogs import (
    CollapsibleHeaderButton,
    DIALOG_STYLESHEET,
    HelpButton,
    WrappingRowLayout,
    _find_scroll_area_and_content,
    apply_emoji_button_icon,
    sync_collapsible_parent_layout,
    toggle_collapsible_widget,
)

from ._compat import config, tts_manager
from .styles import _fit_compact_action_btn
from .widgets import VoiceComboBox, _VoicePresetListWidget


class TtsSettingsTabMixin:
    """Вкладка «Усі налаштування TTS»: головний/запасний TTS, заміна слів, пресети голосу та DSP-картки."""

    def _build_tts_tab_all_settings(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # Картка 1: Вибір Головного та Запасного TTS
        routing_card = QFrame()
        routing_card.setProperty("class", "card")
        rc_lay = QVBoxLayout(routing_card)
        rc_lay.setContentsMargins(14, 12, 14, 12)
        rc_lay.setSpacing(10)

        rc_hdr = QHBoxLayout()
        rc_title = QLabel(tr("ui_195", "🎙️ Вибір Головного та Запасного голосу (TTS)"))
        rc_title.setProperty("class", "cardHeader")
        rc_hdr.addWidget(rc_title)
        rc_hdr.addWidget(
            HelpButton(
                tr("ui_196", "Для чого потрібен Головний та Запасний TTS?"),
                tr(
                    "ui_197",
                    "<b>Подвійний захист озвучки:</b><br><br>"
                    "• <b>Головний TTS</b> — голос, який звучить постійно.<br>"
                    "• <b>Запасний TTS</b> — автоматично підхоплює, якщо головний не спрацював (зник інтернет, помилка API або скінчився ліміт).<br><br>"
                    "<b>💡 Порада:</b> Якщо головний голос онлайн (Edge-TTS, ElevenLabs, OpenAI тощо), встановіть один локальний голос (напр. <b>Silero</b> або <b>Piper</b>) і поставте його як <b>Запасний TTS</b> — тоді ви ніколи не залишитесь без голосу.<br><br>"
                    "<i>Нижче для кожного вибраного TTS з'являються його власні налаштування звучання.</i>",
                ),
            )
        )
        rc_hdr.addStretch(1)
        rc_lay.addLayout(rc_hdr)

        r_grid = QGridLayout()
        r_grid.setHorizontalSpacing(10)
        r_grid.setVerticalSpacing(8)

        prim_lbl = QLabel(tr("ui_198", "<b>Головний TTS (основний):</b>"))
        r_grid.addWidget(prim_lbl, 0, 0)

        self.all_prim_eng_combo = VoiceComboBox()
        self.all_prim_eng_combo.setToolTip(tr("ui_199", "Основна система озвучки"))
        self.all_prim_eng_combo.currentIndexChanged.connect(self._on_all_prim_eng_changed)
        r_grid.addWidget(self.all_prim_eng_combo, 0, 1)

        self.all_prim_voice_combo = VoiceComboBox()
        self.all_prim_voice_combo.setToolTip(tr("ui_200", "Голос для основного TTS (Ж — жіночий, М — чоловічий)"))
        self.all_prim_voice_combo.currentIndexChanged.connect(self._on_all_prim_voice_changed)
        r_grid.addWidget(self.all_prim_voice_combo, 0, 2)

        self.all_prim_settings_btn = QPushButton()
        self.all_prim_settings_btn.setFixedSize(32, 32)
        self.all_prim_settings_btn.setStyleSheet("padding: 0px;")
        apply_emoji_button_icon(self.all_prim_settings_btn, "⚙️", 16)
        self.all_prim_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.all_prim_settings_btn.setToolTip(tr("tts.prim.settings_tip", "Додаткові налаштування вибраного рушія (OmniVoice / Azure)"))
        self.all_prim_settings_btn.clicked.connect(self._on_all_prim_settings_clicked)
        self.all_prim_settings_btn.setVisible(False)
        r_grid.addWidget(self.all_prim_settings_btn, 0, 3)

        fb_lbl = QLabel(tr("ui_201", "<b>Запасний TTS (при збої першого):</b>"))
        r_grid.addWidget(fb_lbl, 1, 0)

        self.all_fb_eng_combo = VoiceComboBox()
        self.all_fb_eng_combo.setToolTip(
            tr("ui_202", "Запасна система озвучки, яка автоматично увімкнеться, якщо основна дасть збій")
        )
        self.all_fb_eng_combo.currentIndexChanged.connect(self._on_all_fb_eng_changed)
        r_grid.addWidget(self.all_fb_eng_combo, 1, 1)

        self.all_fb_voice_combo = VoiceComboBox()
        self.all_fb_voice_combo.setToolTip(tr("ui_203", "Голос для запасного TTS (Ж — жіночий, М — чоловічий)"))
        self.all_fb_voice_combo.currentIndexChanged.connect(self._on_all_fb_voice_changed)
        r_grid.addWidget(self.all_fb_voice_combo, 1, 2)

        r_grid.setColumnStretch(1, 1)
        r_grid.setColumnStretch(2, 1)
        rc_lay.addLayout(r_grid)
        lay.addWidget(routing_card)

        # Компактний блок обробки тексту перед налаштуваннями звучання (DSP)
        split_card = QFrame()
        split_card.setProperty("class", "card")
        sp_card_lay = QVBoxLayout(split_card)
        sp_card_lay.setContentsMargins(14, 10, 14, 10)
        sp_card_lay.setSpacing(6)

        sp_lay = QHBoxLayout()
        sp_lay.setSpacing(8)
        self.chk_split_sentences = QCheckBox(tr("ui_204", "✂️ Розбивати текст на речення для озвучки (по крапках, ! та ?)"))
        self.chk_split_sentences.setChecked(bool(config.get("split_sentences_enabled", True)))
        self.chk_split_sentences.toggled.connect(lambda v: config.set("split_sentences_enabled", v))
        sp_lay.addWidget(self.chk_split_sentences)
        sp_lay.addWidget(
            HelpButton(
                tr("ui_206", "Розбиття тексту на речення"),
                tr(
                    "ui_207",
                    "<b>Як це працює?</b><br>"
                    "Довгий текст автоматично ділиться по крапках (<code>.</code>), знаках оклику (<code>!</code>) та питання (<code>?</code>), не розриваючи фрази по комах.<br><br>"
                    "• <b>Швидший старт:</b> перше речення звучить майже одразу, поки готуються наступні.<br>"
                    "• <b>Без обрізань:</b> локальні голоси стабільніше читають довгі тексти.<br>"
                    "• <b>Кращі субтитри:</b> у OBS текст з'являється акуратно по одному реченню.<br><br>"
                    "<i>Рекомендуємо тримати увімкненим.</i>",
                ),
            )
        )
        sp_lay.addStretch(1)
        sp_card_lay.addLayout(sp_lay)

        norm_lay = QHBoxLayout()
        norm_lay.setSpacing(8)
        self.chk_normalize_numbers = QCheckBox(tr("ui_208", "🔢 Перетворювати числа та знаки (%, $, °, №) у слова для озвучки"))
        self.chk_normalize_numbers.setChecked(bool(config.get("normalize_numbers_enabled", True)))
        self.chk_normalize_numbers.toggled.connect(lambda v: config.set("normalize_numbers_enabled", v))
        norm_lay.addWidget(self.chk_normalize_numbers)
        norm_lay.addWidget(
            HelpButton(
                tr("ui_210", "Перетворення чисел та знаків"),
                tr(
                    "ui_211",
                    "<b>Навіщо це?</b><br>"
                    "Деякі голоси (особливо локальні) плутаються в цифрах або пропускають символи на кшталт <code>%</code>, <code>$</code>, <code>€</code>, <code>₴</code>, <code>°C</code> чи <code>№</code>.<br><br>"
                    "• <b>В озвучку</b> число чи знак іде словами, щоб звучало правильно.<br>"
                    "• <b>На екрані, в OBS та історії</b> залишається оригінальний запис (напр. <code>Знижка 50%</code>).<br><br>"
                    "<i>Якщо голос уже сам читає числа добре — опцію можна вимкнути.</i>",
                ),
            )
        )
        norm_lay.addStretch(1)
        sp_card_lay.addLayout(norm_lay)

        wr_lay = QHBoxLayout()
        wr_lay.setSpacing(8)
        self.word_replacements_btn = QPushButton(tr("wr.btn", "📖 Словник"))
        self.word_replacements_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.word_replacements_btn.setToolTip(
            tr("wr.btn_tip", "Налаштувати словник замін вимови (ніки, сленг, скорочення)")
        )
        _fit_compact_action_btn(self.word_replacements_btn)
        self.word_replacements_btn.clicked.connect(self._open_word_replacements_dialog)
        wr_lay.addWidget(self.word_replacements_btn)

        self.word_replacements_status_lbl = QLabel("")
        self.word_replacements_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        wr_lay.addWidget(self.word_replacements_status_lbl)
        wr_lay.addWidget(
            HelpButton(
                tr("wr.help_title", "Словник змін вимови"),
                tr(
                    "wr.help_body",
                    "<b>Як це працює?</b><br>"
                    "Ви можете задати правила, як озвучувати окремі слова, нікнейми чи скорочення "
                    "(наприклад: <code>afk → афека</code>, <code>gg → джі джі</code>).<br><br>"
                    "• <b>У TTS</b> передається ваша заміна.<br>"
                    "• <b>На екрані, в історії та OBS</b> залишається оригінальний текст.",
                ),
            )
        )
        wr_lay.addStretch(1)
        sp_card_lay.addLayout(wr_lay)
        self._refresh_word_replacements_badge()

        lay.addWidget(split_card)

        # Контейнер картки налаштувань звучання (DSP) виключно для Головного TTS
        self.primary_dsp_layout = QVBoxLayout()
        self.primary_dsp_layout.setSpacing(10)
        lay.addLayout(self.primary_dsp_layout)

        # Згортувана картка «Пресети голосу» (завжди одразу під DSP Головного TTS і стосується тільки його)
        self.vp_card = QFrame()
        self.vp_card.setProperty("class", "card")
        vp_lay = QVBoxLayout(self.vp_card)
        vp_lay.setContentsMargins(16, 10, 16, 10)
        vp_lay.setSpacing(0)

        vp_hdr_row = QHBoxLayout()
        vp_hdr_row.setContentsMargins(0, 0, 0, 0)
        vp_hdr_row.setSpacing(8)

        self.vp_expand_btn = CollapsibleHeaderButton()
        self.vp_expand_btn.setCheckable(True)
        self.vp_expand_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.vp_expand_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.vp_expand_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.vp_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vp_expand_btn.setText(tr("vp.card.title", "Пресети голосу"))
        self.vp_expand_btn.setStyleSheet(
            "QToolButton { border: 0; background: transparent; color: #F1F5F9; "
            "font-size: 14px; font-weight: 700; padding: 4px; text-align: left; }"
            "QToolButton:hover { color: #A78BFA; }"
        )
        vp_hdr_row.addWidget(self.vp_expand_btn, 1)

        self.vp_status_badge = QLabel("")
        self.vp_status_badge.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        vp_hdr_row.addWidget(self.vp_status_badge)
        vp_hdr_row.addWidget(
            HelpButton(
                tr("vp.help_title", "Пресети голосу"),
                tr(
                    "vp.help_body",
                    "<b>Швидке перемикання профілів Головного TTS:</b><br><br>"
                    "Збережіть комбінацію <b>Головний TTS + голос + DSP</b> (і стиль/конструктор OmniVoice чи Azure) під своєю назвою, "
                    "щоб перемикатися в один клік або гарячою клавішею. Запасний TTS пресети не зачіпають.",
                ),
            )
        )
        vp_lay.addLayout(vp_hdr_row)

        self.vp_body = QWidget()
        self.vp_body.setMinimumWidth(0)
        vp_body_lay = QVBoxLayout(self.vp_body)
        vp_body_lay.setContentsMargins(0, 8, 0, 0)
        vp_body_lay.setSpacing(8)

        vp_top_row = WrappingRowLayout(h_spacing=8, v_spacing=6, expand_index=0, expand_min_width=90)
        vp_list_lbl = QLabel(tr("vp.list.label", "Список пресетів:"))
        vp_list_lbl.setProperty("class", "cardHeader")
        vp_list_lbl.setWordWrap(True)
        vp_list_lbl.setMinimumWidth(0)
        vp_top_row.addWidget(vp_list_lbl)

        self.vp_save_new_btn = QPushButton(tr("vp.btn.save_new", "+ Зберегти поточний"))
        self.vp_save_new_btn.setProperty("class", "primaryBtn")
        self.vp_save_new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vp_save_new_btn.setToolTip(tr("vp.btn.save_new_tip", "Зберегти поточний голос, DSP та параметри рушія як новий пресет"))
        _fit_compact_action_btn(self.vp_save_new_btn)
        self.vp_save_new_btn.clicked.connect(self._on_save_new_voice_preset)
        vp_top_row.addWidget(self.vp_save_new_btn)
        vp_body_lay.addLayout(vp_top_row)

        self.vp_empty_lbl = QLabel(
            tr("vp.list.empty", "Поки немає збережених пресетів. Натисніть «+ Зберегти поточний», щоб додати профіль Головного TTS.")
        )
        self.vp_empty_lbl.setWordWrap(True)
        self.vp_empty_lbl.setStyleSheet("color: #94A3B8; font-size: 12px; padding: 6px 2px;")
        vp_body_lay.addWidget(self.vp_empty_lbl)

        self.vp_list = _VoicePresetListWidget()
        self.vp_list.order_changed.connect(self._on_reorder_voice_presets)
        vp_body_lay.addWidget(self.vp_list)

        self.vp_body.setVisible(False)
        vp_lay.addWidget(self.vp_body)

        def _on_vp_expand_toggled(checked: bool) -> None:
            toggle_collapsible_widget(self.vp_expand_btn, self.vp_body, checked)
            if checked and self.vp_list.isVisible():
                QTimer.singleShot(0, self.vp_list.fit_rows_to_viewport)

        self.vp_expand_btn.toggled.connect(_on_vp_expand_toggled)
        lay.addWidget(self.vp_card)
        self._rebuild_voice_presets_ui()

        # Контейнер картки налаштувань звучання (DSP) для Запасного TTS (завжди нижче пресетів Головного TTS)
        self.fallback_dsp_layout = QVBoxLayout()
        self.fallback_dsp_layout.setSpacing(10)
        lay.addLayout(self.fallback_dsp_layout)

        lay.addStretch(1)

        scroll.setWidget(content)
        self._active_tts_scroll = scroll
        return scroll

    def _on_all_prim_eng_changed(self) -> None:
        eng_id = str(self.all_prim_eng_combo.currentData() or "")
        voices = tts_manager.get_voices_for_engine(eng_id)
        v_id = voices[0]["id"] if voices else ""
        self._select_engine_and_voice(eng_id, v_id)

    def _on_all_prim_voice_changed(self) -> None:
        v_id = str(self.all_prim_voice_combo.currentData() or "")
        if v_id:
            config.set("active_voice", v_id)
            if hasattr(self, "tts_voice_combo"):
                self.tts_voice_combo.blockSignals(True)
                idx = self.tts_voice_combo.findData(v_id)
                if idx >= 0:
                    self.tts_voice_combo.setCurrentIndex(idx)
                self.tts_voice_combo.blockSignals(False)
            self._refresh_status_banners()
            self._rebuild_dsp_settings_cards()
            tts_manager.schedule_smart_warmup(0.3, "voice_changed")
            cur_eng = str(config.get("active_engine", "")).strip()
            QTimer.singleShot(0, lambda e=cur_eng, v=v_id: self._maybe_prompt_ffmpeg_install(e, v, from_voice_switch=True))

    def _on_all_fb_eng_changed(self) -> None:
        fb_eng = str(self.all_fb_eng_combo.currentData() or "")
        voices = tts_manager.get_voices_for_engine(fb_eng) if fb_eng else []
        fb_voice = voices[0]["id"] if voices else ""
        config.update({"fallback_engine": fb_eng, "fallback_voice": fb_voice})
        self._sync_tts_page_selectors()
        if fb_eng:
            tts_manager.schedule_smart_warmup(0.5, "fallback_changed")
            QTimer.singleShot(0, lambda e=fb_eng, v=fb_voice: self._maybe_prompt_ffmpeg_install(e, v, from_voice_switch=True))

    def _on_all_fb_voice_changed(self) -> None:
        fb_v = str(self.all_fb_voice_combo.currentData() or "")
        config.set("fallback_voice", fb_v)
        self._rebuild_dsp_settings_cards()
        if fb_v:
            tts_manager.schedule_smart_warmup(0.8, "fallback_voice_changed")
            fb_eng = str(config.get("fallback_engine", "")).strip()
            QTimer.singleShot(0, lambda e=fb_eng, v=fb_v: self._maybe_prompt_ffmpeg_install(e, v, from_voice_switch=True))

    def _refresh_word_replacements_badge(self) -> None:
        if not hasattr(self, "word_replacements_btn"):
            return
        rules = config.get("word_replacements", [])
        active_cnt = sum(
            1 for r in (rules if isinstance(rules, list) else [])
            if isinstance(r, dict) and bool(r.get("enabled", True)) and str(r.get("source", "") or "").strip()
        )
        enabled = bool(config.get("word_replacements_enabled", True))
        if not hasattr(self, "word_replacements_status_lbl"):
            return
        if not enabled:
            self.word_replacements_status_lbl.setText(tr("wr.status.off", "Словник замін вимови (вимкнено)"))
        elif active_cnt > 0:
            self.word_replacements_status_lbl.setText(
                tr("wr.status.active", "Заміна слів перед озвученням (активних правил: {count})", count=active_cnt)
            )
        else:
            self.word_replacements_status_lbl.setText(tr("wr.status.empty", "Заміна слів, ніків та скорочень перед озвученням"))

    def _open_azure_settings_dialog(self, item_id: str) -> None:
        from ui.dialogs import AzureSettingsDialog

        dlg = AzureSettingsDialog(item_id, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._rebuild_online_cards()
            self._sync_tts_page_selectors()
            self._rebuild_dsp_settings_cards()

    def _on_all_prim_settings_clicked(self) -> None:
        eng_id = str(config.get("active_engine", "") or "").strip()
        if eng_id == "omnivoice":
            self._open_omnivoice_settings_dialog()
            return
        if eng_id.startswith("online:"):
            tag = eng_id.split(":", 1)[1]
            for item in config.get("online_items", []):
                if (
                    isinstance(item, dict)
                    and str(item.get("id", "")) == tag
                    and str(item.get("provider", "")) == "azure"
                    and self._is_azure_item_connected(item)
                ):
                    self._open_azure_settings_dialog(tag)
                    return

    def _sync_active_engine_settings_btn(self) -> None:
        if not hasattr(self, "all_prim_settings_btn"):
            return
        eng_id = str(config.get("active_engine", "") or "").strip()
        show = eng_id == "omnivoice"
        if not show and eng_id.startswith("online:"):
            tag = eng_id.split(":", 1)[1]
            show = any(
                isinstance(x, dict)
                and str(x.get("id", "")) == tag
                and self._is_azure_item_connected(x)
                for x in config.get("online_items", [])
            )
        self.all_prim_settings_btn.setVisible(show)

    def _open_word_replacements_dialog(self) -> None:
        from ui.dialogs import WordReplacementsDialog

        dlg = WordReplacementsDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_word_replacements_badge()

    def _ask_preset_name(self, title: str, label: str, default_text: str = "") -> Optional[str]:
        dlg = QInputDialog(self)
        dlg.setWindowTitle(title)
        dlg.setLabelText(label)
        dlg.setTextValue(default_text)
        dlg.setStyleSheet(DIALOG_STYLESHEET)
        dlg.setMinimumWidth(360)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        val = dlg.textValue().strip()
        return val or None

    def _rebuild_voice_presets_ui(self) -> None:
        if not hasattr(self, "vp_list"):
            return
        from core.voice_presets import list_voice_presets

        presets = list_voice_presets()
        active_pid = str(config.get("active_voice_preset_id", "") or "").strip()
        avail_list = tts_manager.get_available_active_engines()
        avail_titles = {str(a.get("id", "")): str(a.get("title", "")) for a in avail_list}
        avail_voice_names: Dict[tuple, str] = {}
        for a in avail_list:
            aid = str(a.get("id", ""))
            for v in (a.get("voices") or []):
                avail_voice_names[(aid, str(v.get("id", "")))] = str(v.get("name", "") or v.get("id", ""))
        for sid, spec in ENGINE_SPECS.items():
            for v in (spec.get("voices") or []):
                avail_voice_names.setdefault((sid, str(v.get("id", ""))), str(v.get("name", "") or v.get("id", "")))

        self.vp_list.clear()
        has_presets = bool(presets)
        if hasattr(self, "vp_empty_lbl"):
            self.vp_empty_lbl.setVisible(not has_presets)
        self.vp_list.setVisible(has_presets)

        for p in presets:
            pid = str(p.get("id", ""))
            pname = str(p.get("name", ""))
            eng = str(p.get("engine", ""))
            voice_id = str(p.get("voice", "") or "")
            apply_to_all = bool(p.get("apply_to_all", False))
            hk_str = str(p.get("hotkey", "") or "").strip()
            is_active = bool(active_pid and pid == active_pid)
            if apply_to_all:
                subtitle_txt = tr("vp.row.all_voices", "Усі голоси")
            else:
                eng_title = avail_titles.get(eng) or str((ENGINE_SPECS.get(eng) or {}).get("title") or eng)
                voice_name = avail_voice_names.get((eng, voice_id), "")
                if eng_title and voice_name:
                    subtitle_txt = f"{eng_title} · {voice_name}"
                else:
                    subtitle_txt = eng_title or voice_name

            li = QListWidgetItem()
            li.setData(Qt.ItemDataRole.UserRole, pid)
            li.setSizeHint(QSize(0, 44))

            row_w = QWidget()
            row_w.setObjectName("voicePresetRow")
            row_w.setMinimumWidth(0)
            row_w.setStyleSheet("QWidget#voicePresetRow { background: transparent; }")
            r_lay = QHBoxLayout(row_w)
            r_lay.setContentsMargins(8, 4, 8, 4)
            r_lay.setSpacing(5)

            grip = QLabel("⋮⋮")
            grip.setCursor(Qt.CursorShape.OpenHandCursor)
            grip.setToolTip(tr("rc.row.drag_tip", "Перетягніть мишкою, щоб змінити порядок"))
            grip.setStyleSheet("color: #64748B; font-size: 13px; font-weight: 700; padding: 0 2px;")
            r_lay.addWidget(grip)

            dot_lbl = QLabel("●" if is_active else "○")
            dot_lbl.setFixedWidth(16)
            dot_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            dot_lbl.setStyleSheet(
                "color: #4ADE80; font-size: 12px; background: transparent;"
                if is_active
                else "color: #64748B; font-size: 12px; background: transparent;"
            )
            r_lay.addWidget(dot_lbl)

            text_lbl = QLabel()
            text_lbl.setMinimumWidth(0)
            text_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            safe_name = _html.escape(pname)
            safe_sub = _html.escape(subtitle_txt)
            name_col = "#FFFFFF" if is_active else "#E2E8F0"
            if safe_sub:
                text_lbl.setText(
                    f"<span style='color:{name_col}; font-weight:700;'>{safe_name}</span> "
                    f"<span style='color:#94A3B8; font-size:12px;'>— {safe_sub}</span>"
                )
            else:
                text_lbl.setText(f"<span style='color:{name_col}; font-weight:700;'>{safe_name}</span>")
            tip_txt = f"{pname} — {subtitle_txt}" if subtitle_txt else pname
            if hk_str:
                tip_txt += f"  [{hk_str}]"
            text_lbl.setToolTip(tip_txt)
            r_lay.addWidget(text_lbl, 1)

            hk_lbl: Optional[QLabel] = None
            if hk_str:
                hk_lbl = QLabel(f"⌨ {hk_str}")
                hk_lbl.setToolTip(tr("vp.row.hotkey_bound_tip", "Бінд: {hk} (швидке перемикання пресету)", hk=hk_str))
                hk_lbl.setStyleSheet(
                    "font-size: 11px; font-weight: 600; color: #93C5FD; background: rgba(59,130,246,0.14); "
                    "border: 1px solid rgba(96,165,250,0.34); border-radius: 6px; padding: 2px 7px;"
                )
                r_lay.addWidget(hk_lbl)
            setattr(row_w, "_hk_badge", hk_lbl)

            apply_btn = QPushButton("✓")
            apply_btn.setFixedSize(28, 26)
            apply_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            apply_btn.setToolTip(
                tr("vp.btn.active_tip", "Активний пресет")
                if is_active
                else tr("vp.btn.apply_tip", "Застосувати пресет")
            )
            apply_btn.setStyleSheet(
                "QPushButton { padding: 0px; font-size: 13px; font-weight: 700; color: #FFFFFF; "
                "background: #10B981; border: 1px solid #34D399; border-radius: 6px; }"
                "QPushButton:hover { background: #059669; }"
                if is_active
                else "QPushButton { padding: 0px; font-size: 13px; font-weight: 700; color: #E2E8F0; "
                "background: #2D354E; border: 1px solid #635BFF; border-radius: 6px; }"
                "QPushButton:hover { background: #635BFF; color: #FFFFFF; border-color: #827BFF; }"
            )
            apply_btn.clicked.connect(lambda checked=False, _id=pid: self._apply_voice_preset_by_id(_id, from_hotkey=False))
            r_lay.addWidget(apply_btn)

            hk_btn = QPushButton("⌨")
            hk_btn.setFixedSize(26, 26)
            hk_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            hk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            hk_btn.setToolTip(
                tr("vp.row.hotkey_change_tip", "Змінити бінд ({hk})", hk=hk_str)
                if hk_str
                else tr("vp.row.hotkey_add_tip", "Призначити гарячу клавішу для швидкого перемикання")
            )
            hk_btn.setStyleSheet(
                "QPushButton { padding: 0px; font-size: 12px; color: #93C5FD; background: #22304A; border: 1px solid #3B82F6; border-radius: 6px; }"
                "QPushButton:hover { background: #2B3D5E; border-color: #60A5FA; }"
                if hk_str
                else "QPushButton { padding: 0px; font-size: 12px; border-radius: 6px; }"
            )
            hk_btn.clicked.connect(lambda checked=False, _id=pid: self._on_bind_voice_preset_hotkey(_id))
            r_lay.addWidget(hk_btn)

            overwrite_btn = QPushButton("↻")
            overwrite_btn.setFixedSize(26, 26)
            overwrite_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            overwrite_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            overwrite_btn.setToolTip(tr("vp.btn.update_tip", "Перезаписати налаштування цього пресету поточними параметрами Головного TTS"))
            overwrite_btn.setStyleSheet(
                "QPushButton { padding: 0px; font-size: 14px; font-weight: 700; color: #E2E8F0; border-radius: 6px; }"
                "QPushButton:hover { color: #FFFFFF; }"
            )
            overwrite_btn.clicked.connect(lambda checked=False, _id=pid: self._on_update_voice_preset(_id))
            r_lay.addWidget(overwrite_btn)

            edit_btn = QPushButton()
            edit_btn.setFixedSize(26, 26)
            edit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setIcon(QIcon(str(BUNDLE_DIR / "assets" / "edit.svg")))
            edit_btn.setIconSize(QSize(14, 14))
            edit_btn.setToolTip(tr("vp.btn.edit_tip", "Змінити назву та налаштування DSP"))
            edit_btn.setStyleSheet("padding: 0px; qproperty-iconSize: 14px 14px;")
            edit_btn.clicked.connect(lambda checked=False, _id=pid: self._on_edit_voice_preset(_id))
            r_lay.addWidget(edit_btn)

            del_btn = QPushButton()
            del_btn.setFixedSize(26, 26)
            del_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setIcon(QIcon(str(BUNDLE_DIR / "assets" / "delete.svg")))
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setToolTip(tr("vp.btn.delete", "Видалити"))
            del_btn.setStyleSheet("QPushButton { padding: 0px; text-align: center; }")
            del_btn.clicked.connect(lambda checked=False, _id=pid: self._on_delete_voice_preset(_id))
            r_lay.addWidget(del_btn)

            self.vp_list.addItem(li)
            self.vp_list.setItemWidget(li, row_w)
            if is_active:
                self.vp_list.setCurrentItem(li)

        if has_presets:
            vis_rows = max(1, min(5, self.vp_list.count()))
            self.vp_list.setFixedHeight(vis_rows * 50 + 12)
            self.vp_list.fit_rows_to_viewport()

        if hasattr(self, "vp_status_badge"):
            active_p = next((p for p in presets if str(p.get("id", "")) == active_pid), None) if active_pid else None
            if active_p:
                self.vp_status_badge.setText(str(active_p.get("name", "")))
                self.vp_status_badge.setStyleSheet("font-size: 12px; color: #4ADE80;")
            elif presets:
                self.vp_status_badge.setText(tr("vp.badge.count", "Збережено: {count}", count=len(presets)))
                self.vp_status_badge.setStyleSheet("font-size: 12px; color: #AAB4C8;")
            else:
                self.vp_status_badge.setText(tr("vp.badge.none", "Порожньо"))
                self.vp_status_badge.setStyleSheet("font-size: 12px; color: #AAB4C8;")

        if hasattr(self, "vp_expand_btn") and self.vp_expand_btn.isChecked():
            sync_collapsible_parent_layout(self.vp_body)

    def _get_vp_scroll_area(self) -> Optional[QScrollArea]:
        sa = getattr(self, "_active_tts_scroll", None)
        if isinstance(sa, QScrollArea):
            return sa
        if hasattr(self, "vp_card"):
            found, _ = _find_scroll_area_and_content(self.vp_card)
            return found
        return None

    def _restore_vp_scroll_pos(self, scroll_area: Optional[QScrollArea], saved_val: int) -> None:
        if scroll_area is None:
            return
        content = scroll_area.widget()
        if content is not None:
            try:
                c_lay = content.layout()
                if c_lay is not None:
                    c_lay.invalidate()
                    c_lay.activate()
                content.adjustSize()
            except RuntimeError:
                pass

        def _apply() -> None:
            try:
                sb = scroll_area.verticalScrollBar()
                sb.setValue(max(sb.minimum(), min(sb.maximum(), saved_val)))
            except RuntimeError:
                pass

        _apply()
        QTimer.singleShot(0, _apply)
        QTimer.singleShot(40, _apply)
        QTimer.singleShot(100, _apply)

    def _on_voice_preset_hotkey_triggered(self, pid: str) -> None:
        clean_pid = str(pid or "").strip()
        if clean_pid:
            self._apply_voice_preset_by_id(clean_pid, from_hotkey=True)

    def _apply_voice_preset_by_id(self, pid: str, *, from_hotkey: bool = False) -> None:
        from core.voice_presets import apply_voice_preset

        scroll_area = self._get_vp_scroll_area()
        saved_scroll = scroll_area.verticalScrollBar().value() if scroll_area is not None else 0
        # Забираємо фокус із віджетів, які будуть перестворені (інакше Qt при deleteLater()
        # перекидає фокус на перший контрол вгорі сторінки і QScrollArea прокручує її до 0).
        fw = QApplication.focusWidget()
        if fw is not None and hasattr(self, "vp_card"):
            try:
                fw.clearFocus()
            except RuntimeError:
                pass

        available = tts_manager.get_available_active_engines()
        ok, preset, reason = apply_voice_preset(pid, available_engines=available)
        if not ok:
            pname = str((preset or {}).get("name") or "")
            if reason == "engine_unavailable":
                err_txt = tr(
                    "vp.err.engine_unavailable",
                    "Рушій для пресету «{name}» зараз недоступний (не встановлений або не підтримує обрану мову).",
                    name=pname,
                )
                if from_hotkey:
                    self._on_status_changed(err_txt)
                else:
                    QMessageBox.warning(self, tr("vp.card.title", "Пресети голосу"), err_txt)
            config.set("active_voice_preset_id", "")
            self._rebuild_voice_presets_ui()
            self._restore_vp_scroll_pos(scroll_area, saved_scroll)
            return

        is_apply_all = bool((preset or {}).get("apply_to_all", False))
        target_eng = str((preset or {}).get("engine", "") or "")
        if scroll_area is not None:
            scroll_area.setUpdatesEnabled(False)
        try:
            if is_apply_all:
                self._rebuild_dsp_settings_cards()
                self._rebuild_voice_presets_ui()
            else:
                self._sync_tts_page_selectors()
                self._rebuild_dsp_settings_cards()
                if target_eng.startswith("online:"):
                    self._rebuild_online_cards()
                if target_eng in ("omnivoice", "qwen3_tts", "zonos3_mini"):
                    self._refresh_clone_card_ui(target_eng)
                self._refresh_status_banners()
                self._rebuild_voice_presets_ui()
        finally:
            if scroll_area is not None:
                scroll_area.setUpdatesEnabled(True)
                vp = scroll_area.viewport()
                if vp is not None:
                    vp.update()
        self._restore_vp_scroll_pos(scroll_area, saved_scroll)
        tts_manager.schedule_smart_warmup(0.25, "voice_preset_changed")
        if from_hotkey and preset:
            self._on_status_changed(
                tr("vp.status.switched", "Пресет голосу: {name}", name=str(preset.get("name", "")))
            )

    def _on_save_new_voice_preset(self) -> None:
        from core.voice_presets import list_voice_presets, save_new_voice_preset

        if not str(config.get("active_engine", "") or "").strip():
            QMessageBox.warning(
                self,
                tr("vp.card.title", "Пресети голосу"),
                tr("vp.err.no_active", "Спочатку оберіть активний Головний TTS та голос."),
            )
            return
        default_name = tr("vp.default_name", "Пресет #{num}", num=len(list_voice_presets()) + 1)
        name = self._ask_preset_name(
            tr("vp.save_new.title", "Новий пресет голосу"),
            tr("vp.save_new.prompt", "Назва пресету (напр. «Спокійний Discord»):"),
            default_name,
        )
        if not name:
            return
        save_new_voice_preset(name)
        self.keyboard_hook.update_from_config(config.data)
        self._rebuild_voice_presets_ui()

    def _on_update_voice_preset(self, pid: str = "") -> None:
        clean_pid = str(pid or "").strip()
        if not clean_pid:
            return
        from core.voice_presets import list_voice_presets, update_voice_preset_from_current

        cur_p = next((p for p in list_voice_presets() if str(p.get("id", "")) == clean_pid), None)
        pname = str((cur_p or {}).get("name", ""))
        if (
            QMessageBox.question(
                self,
                tr("common.confirm", "Підтвердження"),
                tr("vp.confirm_overwrite", "Перезаписати пресет «{name}» поточними налаштуваннями Головного TTS?", name=pname),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        update_voice_preset_from_current(clean_pid)
        self.keyboard_hook.update_from_config(config.data)
        self._rebuild_voice_presets_ui()

    def _on_bind_voice_preset_hotkey(self, pid: str) -> None:
        clean_pid = str(pid or "").strip()
        if not clean_pid:
            return
        from core.voice_presets import list_voice_presets, set_voice_preset_hotkey

        cur_p = next((p for p in list_voice_presets() if str(p.get("id", "")) == clean_pid), None)
        if not cur_p:
            return
        cur_hk = str(cur_p.get("hotkey", "") or "")
        pname = str(cur_p.get("name", ""))
        from ui.dialogs import HotkeyCaptureDialog

        dlg = HotkeyCaptureDialog(
            self.keyboard_hook,
            cur_hk,
            tr("vp.hotkey.dlg_title", "Бінд для пресету «{name}»", name=pname),
            self,
            exclude_key=f"voice_preset:{clean_pid}",
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.recorded_hotkey is not None:
            set_voice_preset_hotkey(clean_pid, dlg.recorded_hotkey.strip())
            self.keyboard_hook.update_from_config(config.data)
            self._rebuild_voice_presets_ui()

    def _on_edit_voice_preset(self, pid: str = "") -> None:
        clean_pid = str(pid or "").strip()
        if not clean_pid:
            return
        from core.voice_presets import list_voice_presets, update_voice_preset_details

        cur_p = next((p for p in list_voice_presets() if str(p.get("id", "")) == clean_pid), None)
        if not cur_p:
            return
        avail_engines = tts_manager.get_available_active_engines()
        avail_titles = {str(a.get("id", "")): str(a.get("title", "")) for a in avail_engines}
        eng = str(cur_p.get("engine", "") or "")
        eng_title = avail_titles.get(eng) or str((ENGINE_SPECS.get(eng) or {}).get("title") or eng)

        from ui.dialogs import VoicePresetEditDialog

        dlg = VoicePresetEditDialog(
            cur_p,
            engine_title=eng_title,
            available_engines=avail_engines,
            keyboard_hook=self.keyboard_hook,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        res = dlg.get_result()
        scroll_area, _ = _find_scroll_area_and_content(self.vp_card) if hasattr(self, "vp_card") else (None, None)
        saved_scroll = scroll_area.verticalScrollBar().value() if scroll_area is not None else 0
        update_voice_preset_details(
            clean_pid,
            name=res["name"],
            hotkey=res["hotkey"],
            apply_to_all=res["apply_to_all"],
            engine=res["engine"],
            voice=res["voice"],
            dsp=res["dsp"],
        )
        self.keyboard_hook.update_from_config(config.data)
        if str(config.get("active_voice_preset_id", "") or "").strip() == clean_pid:
            if not res["apply_to_all"]:
                self._apply_voice_preset_by_id(clean_pid, from_hotkey=False)
                return
            self._rebuild_dsp_settings_cards()
        self._rebuild_voice_presets_ui()
        self._restore_vp_scroll_pos(scroll_area, saved_scroll)

    def _on_delete_voice_preset(self, pid: str = "") -> None:
        clean_pid = str(pid or "").strip()
        if not clean_pid:
            return
        from core.voice_presets import delete_voice_preset, list_voice_presets

        cur_p = next((p for p in list_voice_presets() if str(p.get("id", "")) == clean_pid), None)
        pname = str((cur_p or {}).get("name", ""))
        if (
            QMessageBox.question(
                self,
                tr("common.confirm", "Підтвердження"),
                tr("vp.confirm_delete", "Видалити пресет голосу «{name}»?", name=pname),
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        delete_voice_preset(clean_pid)
        self.keyboard_hook.update_from_config(config.data)
        self._rebuild_voice_presets_ui()

    def _on_reorder_voice_presets(self, ordered_ids: List[str]) -> None:
        from core.voice_presets import reorder_voice_presets

        reorder_voice_presets(ordered_ids)
        self.keyboard_hook.update_from_config(config.data)
        self._rebuild_voice_presets_ui()

    def _rebuild_dsp_settings_cards(self) -> None:
        if not hasattr(self, "primary_dsp_layout") or not hasattr(self, "fallback_dsp_layout"):
            return
        self._primary_dsp_speed_slider = None
        self._primary_dsp_speed_label = None
        self._ffmpeg_ui_bars = [b for b in self._ffmpeg_ui_bars if b.get("scope") != "dsp"]
        for target_lay in (self.primary_dsp_layout, self.fallback_dsp_layout):
            while target_lay.count():
                item = target_lay.takeAt(0)
                w = item.widget() if item is not None else None
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()

        available = tts_manager.get_available_active_engines()
        title_map = {a["id"]: a["title"] for a in available}

        prim_eng = str(config.get("active_engine", "")).strip()
        prim_voice = str(config.get("active_voice", "")).strip()
        fb_eng = str(config.get("fallback_engine", "")).strip()
        fb_voice = str(config.get("fallback_voice", "")).strip()

        if prim_eng and prim_eng in title_map:
            prim_title = (
                tr("ui.dsp.title_primary_custom", "🎛️ Налаштування звучання (DSP custom) — Головний TTS: {title}", title=title_map[prim_eng])
                if prim_voice.endswith("::custom")
                else tr("ui_f_017", "🎛️ Налаштування звучання (DSP) — Головний TTS: {title}", title=title_map[prim_eng])
            )
            prim_card = self._create_engine_dsp_card(
                prim_eng,
                prim_title,
                voice_id=prim_voice,
            )
            self.primary_dsp_layout.addWidget(prim_card)
            prim_card.show()
        if fb_eng and fb_eng in title_map:
            # Якщо запасний TTS збігається з головним, використовуємо окремий ключ налаштувань або той самий
            fb_settings_key = f"fallback::{fb_eng}" if fb_eng == prim_eng else fb_eng
            fb_title = (
                tr("ui.dsp.title_fallback_custom", "🛡️ Налаштування звучання (DSP custom) — Запасний TTS: {title}", title=title_map[fb_eng])
                if fb_voice.endswith("::custom")
                else tr("ui_f_018", "🛡️ Налаштування звучання (DSP) — Запасний TTS: {title}", title=title_map[fb_eng])
            )
            fb_card = self._create_engine_dsp_card(
                fb_settings_key,
                fb_title,
                voice_id=fb_voice,
            )
            self.fallback_dsp_layout.addWidget(fb_card)
            fb_card.show()

    def _create_engine_dsp_card(self, engine_key: str, card_title: str, voice_id: str = "") -> QFrame:
        raw_eng_id = engine_key.split("::", 1)[-1]
        dsp = get_engine_dsp_settings(raw_eng_id, voice_id)

        card = QFrame()
        card.setProperty("class", "card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 12, 16, 12)
        c_lay.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_lbl = QLabel(card_title)
        hdr_lbl.setProperty("class", "cardHeader")
        hdr_row.addWidget(hdr_lbl)
        hdr_row.addWidget(
            HelpButton(
                tr("ui_232", "Пояснення налаштувань звучання простими словами"),
                tr(
                    "ui_233",
                    "<b>Коли працює?</b><br>"
                    "Обробка вмикається сама, щойно змінено хоча б один параметр нижче.<br><br>"
                    "• <b>Швидкість</b> — робить вимову швидшою (понад 1.00x) або повільнішою (нижче 1.00x) без спотворення тону.<br>"
                    "• <b>Тон (Вище / Нижче)</b> — у плюс (+) голос ніжніший і вищий, у мінус (-) — нижчий і глибший.<br>"
                    "• <b>Шумозаглушення</b> — прибирає металевий призвук і легке шипіння синтезатора.<br>"
                    "• <b>Пом'якшення «С / Ш / Щ»</b> — згладжує занадто різкі свистячі звуки.<br>"
                    "• <b>Студійний нойз-гейт</b> — прибирає фоновий гул у паузах між словами.<br><br>"
                    "<i>Якщо все звучить добре й так — нічого змінювати не потрібно.</i>",
                ),
            )
        )
        hdr_row.addStretch(1)

        reset_btn = QPushButton(tr("ui_234", "↺ Скинути"))
        reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hdr_row.addWidget(reset_btn)
        c_lay.addLayout(hdr_row)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(14)
        vol_lbl_title = QLabel(tr("tts.dsp.volume_label", "Гучність TTS"))
        vol_lbl_title.setStyleSheet("color: #E2E8F0; font-size: 13px; font-weight: 600;")
        sl_volume = QSlider(Qt.Orientation.Horizontal)
        sl_volume.setRange(0, 200)
        sl_volume.setValue(int(round(float(dsp.get("volume", 100)))))
        lbl_volume = QLabel(f"{sl_volume.value()}%")
        lbl_volume.setFixedWidth(64)
        lbl_volume.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        vol_row.addWidget(vol_lbl_title)
        vol_row.addWidget(sl_volume, 1)
        vol_row.addWidget(lbl_volume)
        c_lay.addLayout(vol_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)

        # 1. Швидкість мовлення (0.50x .. 2.00x)
        chk_speed = QCheckBox(tr("ui_241", "Швидкість мовлення"))
        chk_speed.setChecked(bool(dsp.get("speed_enabled", False)))
        sl_speed = QSlider(Qt.Orientation.Horizontal)
        sl_speed.setRange(50, 200)
        sl_speed.setValue(int(round(float(dsp.get("speed_rate", 1.00)) * 100)))
        lbl_speed = QLabel(f"{sl_speed.value() / 100.0:.2f}x")
        lbl_speed.setFixedWidth(64)
        lbl_speed.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(chk_speed, 0, 0)
        grid.addWidget(sl_speed, 0, 1)
        grid.addWidget(lbl_speed, 0, 2)

        # 2. Тон голосу (Pitch: -6.0 st .. +6.0 st)
        chk_pitch = QCheckBox(tr("ui_243", "Тон голосу — вище / нижче (Pitch)"))
        chk_pitch.setChecked(bool(dsp.get("pitch_enabled", False)))
        sl_pitch = QSlider(Qt.Orientation.Horizontal)
        sl_pitch.setRange(-60, 60)
        sl_pitch.setValue(int(round(float(dsp.get("pitch_steps", 0.0)) * 10)))
        lbl_pitch = QLabel(f"{sl_pitch.value() / 10.0:+.1f} st")
        lbl_pitch.setFixedWidth(64)
        lbl_pitch.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(chk_pitch, 1, 0)
        grid.addWidget(sl_pitch, 1, 1)
        grid.addWidget(lbl_pitch, 1, 2)

        # 3. Шумозаглушення (0% .. 100%)
        chk_denoise = QCheckBox(tr("ui_245", "Очищення шуму (Шумозаглушення)"))
        chk_denoise.setChecked(bool(dsp.get("denoise_enabled", False)))
        sl_denoise = QSlider(Qt.Orientation.Horizontal)
        sl_denoise.setRange(0, 100)
        sl_denoise.setValue(int(round(float(dsp.get("denoise_prop", 0.0)) * 100)))
        lbl_denoise = QLabel(f"{sl_denoise.value()}%")
        lbl_denoise.setFixedWidth(64)
        lbl_denoise.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(chk_denoise, 2, 0)
        grid.addWidget(sl_denoise, 2, 1)
        grid.addWidget(lbl_denoise, 2, 2)

        # 4. Пом'якшення шиплячих (-20.0 dB .. 0.0 dB)
        chk_deess = QCheckBox(tr("ui_247", "Пом'якшення шиплячих («С», «Ш»)"))
        chk_deess.setChecked(bool(dsp.get("deess_enabled", False)))
        sl_deess = QSlider(Qt.Orientation.Horizontal)
        sl_deess.setRange(-200, 0)
        sl_deess.setValue(int(round(float(dsp.get("deess_db", -6.0)) * 10)))
        lbl_deess = QLabel(f"{sl_deess.value() / 10.0:.1f} dB")
        lbl_deess.setFixedWidth(64)
        lbl_deess.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(chk_deess, 3, 0)
        grid.addWidget(sl_deess, 3, 1)
        grid.addWidget(lbl_deess, 3, 2)

        # 5. Студійний нойз-гейт (-80 dB .. -20 dB)
        chk_gate = QCheckBox(tr("ui_249", "Прибирати шум у паузах (Нойз-гейт)"))
        chk_gate.setChecked(bool(dsp.get("gate_enabled", False)))
        sl_gate = QSlider(Qt.Orientation.Horizontal)
        sl_gate.setRange(-80, -20)
        sl_gate.setValue(int(round(float(dsp.get("gate_db", -45.0)))))
        lbl_gate = QLabel(f"{sl_gate.value()} dB")
        lbl_gate.setFixedWidth(64)
        lbl_gate.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(chk_gate, 4, 0)
        grid.addWidget(sl_gate, 4, 1)
        grid.addWidget(lbl_gate, 4, 2)

        grid.setColumnStretch(1, 1)
        c_lay.addLayout(grid)

        ffmpeg_notice = self._create_ffmpeg_notice_widget(scope="dsp", show_when_installed=False)
        if ffmpeg_notice is not None:
            c_lay.addWidget(ffmpeg_notice)

        def _save_current_dsp() -> None:
            spd_val = round(sl_speed.value() / 100.0, 2)
            lbl_volume.setText(f"{sl_volume.value()}%")
            lbl_speed.setText(f"{spd_val:.2f}x")
            lbl_pitch.setText(f"{sl_pitch.value() / 10.0:+.1f} st")
            lbl_denoise.setText(f"{sl_denoise.value()}%")
            lbl_deess.setText(f"{sl_deess.value() / 10.0:.1f} dB")
            lbl_gate.setText(f"{sl_gate.value()} dB")
            any_fx = (
                chk_speed.isChecked()
                or chk_pitch.isChecked()
                or chk_denoise.isChecked()
                or chk_deess.isChecked()
                or chk_gate.isChecked()
            )
            save_engine_dsp_settings(
                raw_eng_id,
                {
                    "volume": sl_volume.value(),
                    "enabled": any_fx,
                    "speed_enabled": chk_speed.isChecked(),
                    "speed_rate": spd_val,
                    "pitch_enabled": chk_pitch.isChecked(),
                    "pitch_steps": round(sl_pitch.value() / 10.0, 1),
                    "denoise_enabled": chk_denoise.isChecked(),
                    "denoise_prop": round(sl_denoise.value() / 100.0, 2),
                    "deess_enabled": chk_deess.isChecked(),
                    "deess_db": round(sl_deess.value() / 10.0, 1),
                    "gate_enabled": chk_gate.isChecked(),
                    "gate_db": float(sl_gate.value()),
                },
                voice_id,
                deferred=True,
            )

        def _reset_current_dsp() -> None:
            scroll_area = self._get_vp_scroll_area()
            saved_scroll = scroll_area.verticalScrollBar().value() if scroll_area is not None else 0
            fw = QApplication.focusWidget()
            if fw is not None:
                try:
                    fw.clearFocus()
                except RuntimeError:
                    pass
            _, default_dsp = _resolve_dsp_key_and_defaults(raw_eng_id, voice_id)
            save_engine_dsp_settings(raw_eng_id, dict(default_dsp), voice_id)
            if scroll_area is not None:
                scroll_area.setUpdatesEnabled(False)
            try:
                self._rebuild_dsp_settings_cards()
            finally:
                if scroll_area is not None:
                    scroll_area.setUpdatesEnabled(True)
                    vp = scroll_area.viewport()
                    if vp is not None:
                        vp.update()
            self._restore_vp_scroll_pos(scroll_area, saved_scroll)

        def _on_speed_or_pitch_toggled(checked: bool) -> None:
            _save_current_dsp()
            if checked:
                QTimer.singleShot(
                    0,
                    lambda: self._maybe_prompt_ffmpeg_install(raw_eng_id, voice_id, from_voice_switch=False),
                )

        sl_volume.valueChanged.connect(lambda _: _save_current_dsp())
        chk_speed.toggled.connect(_on_speed_or_pitch_toggled)
        chk_pitch.toggled.connect(_on_speed_or_pitch_toggled)
        chk_denoise.toggled.connect(lambda _: _save_current_dsp())
        chk_deess.toggled.connect(lambda _: _save_current_dsp())
        chk_gate.toggled.connect(lambda _: _save_current_dsp())

        sl_speed.valueChanged.connect(lambda _: _save_current_dsp())
        sl_pitch.valueChanged.connect(lambda _: _save_current_dsp())
        sl_denoise.valueChanged.connect(lambda _: _save_current_dsp())
        sl_deess.valueChanged.connect(lambda _: _save_current_dsp())
        sl_gate.valueChanged.connect(lambda _: _save_current_dsp())
        reset_btn.clicked.connect(_reset_current_dsp)

        return card
