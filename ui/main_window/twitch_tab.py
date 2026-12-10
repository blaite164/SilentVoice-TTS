"""ui/main_window/twitch_tab.py — Вкладка читання чату Twitch та синхронізації звукових команд / реакцій."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.config import BUNDLE_DIR
from core.i18n import tr

from ui.dialogs import make_label_selectable

from ._compat import audio_router, config, tts_manager
from .widgets import QComboBox, QSpinBox, _disable_wheel_scroll


class TwitchTabMixin:
    """Вкладка читання чату Twitch та синхронізації звукових команд / реакцій."""

    def _build_tts_tab_twitch_chat(self) -> QWidget:
        """Вкладка налаштувань читання чату Twitch (хто, як, фільтри та жива стрічка)."""
        self._twitch_user_last_spoken: Dict[str, float] = {}
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        # 1. Підключення та основні перемикачі читання
        enable_card = QFrame()
        enable_card.setProperty("class", "card")
        en_lay = QVBoxLayout(enable_card)
        en_lay.setContentsMargins(14, 12, 14, 12)
        en_lay.setSpacing(8)

        en_hdr = QHBoxLayout()
        en_title = QLabel(tr("twitch.read.title", "💬 Читання чату Twitch у голос"))
        en_title.setProperty("class", "cardHeader")
        en_hdr.addWidget(en_title)
        en_hdr.addStretch(1)

        self.twitch_tab_status_lbl = QLabel()
        self.twitch_tab_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        en_hdr.addWidget(self.twitch_tab_status_lbl)

        open_conn_btn = QPushButton(tr("twitch.read.open_conn", "⚙️ Токен і канал"))
        open_conn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_conn_btn.clicked.connect(self._open_twitch_connection_settings)
        en_hdr.addWidget(open_conn_btn)
        en_lay.addLayout(en_hdr)

        self.twitch_read_viewers_chk = QCheckBox(
            tr("twitch.read.viewers_enable", "Читати та озвучувати повідомлення глядачів у чаті")
        )
        self.twitch_read_viewers_chk.setChecked(bool(config.get("twitch_read_viewers", False)))
        en_lay.addWidget(self.twitch_read_viewers_chk)

        self.twitch_chat_intercept_chk = QCheckBox(
            tr("twitch.intercept_own", "Перехоплювати мої повідомлення з чату Twitch та озвучувати")
        )
        self.twitch_chat_intercept_chk.setChecked(bool(config.get("twitch_intercept_own", False)))
        en_lay.addWidget(self.twitch_chat_intercept_chk)

        en_note = QLabel(
            tr(
                "twitch.read.note",
                "Для роботи потрібен Access Token у розділі «✨ Текст на екран/чат» → «Надсилання фраз у чат Twitch».",
            )
        )
        en_note.setWordWrap(True)
        en_note.setProperty("class", "muted")
        make_label_selectable(en_note)
        en_lay.addWidget(en_note)
        lay.addWidget(enable_card)

        # 1.5. Команда запуску, голос за замовчуванням і голоси за командами
        self._twitch_chat_paused = False
        self._twitch_voice_rule_widgets: List[Dict[str, Any]] = []

        voice_card = QFrame()
        voice_card.setProperty("class", "card")
        vc_lay = QVBoxLayout(voice_card)
        vc_lay.setContentsMargins(14, 12, 14, 12)
        vc_lay.setSpacing(8)

        vc_title = QLabel(tr("twitch.read.voice_title", "🎯 Команда запуску, голос і гучність чату"))
        vc_title.setProperty("class", "cardHeader")
        vc_lay.addWidget(vc_title)

        self.twitch_chat_read_all_chk = QCheckBox(
            tr("twitch.read.read_all", "Озвучувати всі повідомлення (без команди)")
        )
        self.twitch_chat_read_all_chk.setChecked(bool(config.get("twitch_chat_read_all", False)))
        vc_lay.addWidget(self.twitch_chat_read_all_chk)

        self.twitch_chat_prefix_row = QWidget()
        pfx_lay = QHBoxLayout(self.twitch_chat_prefix_row)
        pfx_lay.setContentsMargins(24, 0, 0, 0)
        pfx_lay.setSpacing(8)
        pfx_lay.addWidget(QLabel(tr("twitch.read.prefix_lbl", "Команда для озвучки:")))
        self.twitch_chat_prefix_edit = QLineEdit(str(config.get("twitch_chat_command_prefix", "!!!") or "!!!"))
        self.twitch_chat_prefix_edit.setFixedWidth(130)
        self.twitch_chat_prefix_edit.setPlaceholderText("!!! / !t")
        pfx_lay.addWidget(self.twitch_chat_prefix_edit)
        pfx_hint = QLabel(tr("twitch.read.prefix_hint", "Напр.: «!!! привіт» або «!t привіт»"))
        pfx_hint.setProperty("class", "muted")
        make_label_selectable(pfx_hint)
        pfx_lay.addWidget(pfx_hint, 1)
        vc_lay.addWidget(self.twitch_chat_prefix_row)

        vc_grid = QGridLayout()
        vc_grid.setColumnStretch(1, 1)
        vc_grid.setSpacing(8)

        vc_grid.addWidget(QLabel(tr("twitch.read.tts_engine_lbl", "TTS для чату:")), 0, 0)
        self.twitch_chat_engine_combo = QComboBox()
        vc_grid.addWidget(self.twitch_chat_engine_combo, 0, 1)

        self.twitch_chat_voice_lbl = QLabel(tr("twitch.read.tts_voice_lbl", "Голос для чату:"))
        self.twitch_chat_voice_combo = QComboBox()
        vc_grid.addWidget(self.twitch_chat_voice_lbl, 1, 0)
        vc_grid.addWidget(self.twitch_chat_voice_combo, 1, 1)

        vc_grid.addWidget(QLabel(tr("twitch.read.volume_lbl", "Гучність озвучки чату:")), 2, 0)
        self.twitch_chat_vol_slider = self._make_slider_row(
            vc_grid,
            2,
            1,
            0,
            200,
            int(config.get("twitch_chat_volume", 100)),
            " %",
            lambda: self._save_twitch_settings("chat_tab"),
        )
        vc_lay.addLayout(vc_grid)

        rules_hdr = QHBoxLayout()
        rules_hdr.setContentsMargins(0, 6, 0, 0)
        rules_hdr.setSpacing(8)
        rules_title = QLabel(tr("twitch.read.rules_title", "🎭 Окремі голоси за командами (напр. !t, !1t):"))
        rules_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #E2E8F0;")
        rules_hdr.addWidget(rules_title)
        rules_hdr.addStretch(1)
        add_rule_btn = QPushButton(tr("twitch.read.add_rule", "+ Додати команду-голос"))
        add_rule_btn.setProperty("class", "primaryBtn")
        add_rule_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        add_rule_btn.clicked.connect(self._on_add_twitch_voice_rule)
        rules_hdr.addWidget(add_rule_btn)
        vc_lay.addLayout(rules_hdr)

        rules_hint = QLabel(
            tr(
                "twitch.read.rules_hint",
                "Кожна команда може запускати свій TTS, голос і гучність (працює навіть коли «Озвучувати всі повідомлення» увімкнено).",
            )
        )
        rules_hint.setWordWrap(True)
        rules_hint.setProperty("class", "muted")
        make_label_selectable(rules_hint)
        vc_lay.addWidget(rules_hint)

        self.twitch_voice_rules_lay = QVBoxLayout()
        self.twitch_voice_rules_lay.setContentsMargins(0, 2, 0, 0)
        self.twitch_voice_rules_lay.setSpacing(6)
        vc_lay.addLayout(self.twitch_voice_rules_lay)
        lay.addWidget(voice_card)

        # 2. Хто може бути озвучений
        who_card = QFrame()
        who_card.setProperty("class", "card")
        who_lay = QVBoxLayout(who_card)
        who_lay.setContentsMargins(14, 12, 14, 12)
        who_lay.setSpacing(8)

        who_title = QLabel(tr("twitch.read.who_title", "👤 Хто (фільтр користувачів)"))
        who_title.setProperty("class", "cardHeader")
        who_lay.addWidget(who_title)

        who_grid = QGridLayout()
        who_grid.setColumnStretch(1, 1)
        who_grid.setSpacing(8)

        who_grid.addWidget(QLabel(tr("twitch.read.who_lbl", "Читати повідомлення від:")), 0, 0)
        self.twitch_viewer_filter_combo = QComboBox()
        for label, key in (
            (tr("twitch.read.filter.all", "Усі глядачі чату"), "all"),
            (tr("twitch.read.filter.subs_vips_mods", "Підписники, VIP і модератори"), "subscribers_vips_mods"),
            (tr("twitch.read.filter.vips_mods", "Тільки VIP і модератори"), "vips_mods"),
            (tr("twitch.read.filter.whitelist", "Лише зі списку дозволених"), "whitelist"),
        ):
            self.twitch_viewer_filter_combo.addItem(label, key)
        cur_filter = str(config.get("twitch_viewer_filter", "all") or "all")
        f_idx = self.twitch_viewer_filter_combo.findData(cur_filter)
        if f_idx >= 0:
            self.twitch_viewer_filter_combo.setCurrentIndex(f_idx)
        who_grid.addWidget(self.twitch_viewer_filter_combo, 0, 1)

        self.twitch_allowed_lbl = QLabel(tr("twitch.read.allowed_lbl", "Дозволені ніки:"))
        self.twitch_allowed_edit = QLineEdit(str(config.get("twitch_allowed_users", "")))
        self.twitch_allowed_edit.setPlaceholderText(tr("twitch.read.allowed_ph", "user1, user2 (через кому)"))
        who_grid.addWidget(self.twitch_allowed_lbl, 1, 0)
        who_grid.addWidget(self.twitch_allowed_edit, 1, 1)

        who_grid.addWidget(QLabel(tr("twitch.read.ignored_lbl", "Ігнорувати ботів / ніки:")), 2, 0)
        self.twitch_ignored_edit = QLineEdit(
            str(config.get("twitch_ignored_users", "nightbot, streamelements, streamlabs, moobot, fossabot, wizebot"))
        )
        self.twitch_ignored_edit.setPlaceholderText("nightbot, streamelements, moobot...")
        who_grid.addWidget(self.twitch_ignored_edit, 2, 1)
        who_lay.addLayout(who_grid)
        lay.addWidget(who_card)

        # 3. Як читати та обмеження
        how_card = QFrame()
        how_card.setProperty("class", "card")
        how_lay = QVBoxLayout(how_card)
        how_lay.setContentsMargins(14, 12, 14, 12)
        how_lay.setSpacing(8)

        how_title = QLabel(tr("twitch.read.how_title", "🗣️ Як читати та фільтри тексту"))
        how_title.setProperty("class", "cardHeader")
        how_lay.addWidget(how_title)

        how_grid = QGridLayout()
        how_grid.setColumnStretch(1, 1)
        how_grid.setSpacing(8)

        how_grid.addWidget(QLabel(tr("twitch.read.format_lbl", "Формат озвучення:")), 0, 0)
        self.twitch_read_format_combo = QComboBox()
        for label, key in (
            (tr("twitch.read.fmt.user_says", "«Нік каже: текст»"), "user_says"),
            (tr("twitch.read.fmt.user_colon", "«Нік: текст»"), "user_colon"),
            (tr("twitch.read.fmt.text_only", "Тільки текст повідомлення"), "text_only"),
        ):
            self.twitch_read_format_combo.addItem(label, key)
        cur_fmt = str(config.get("twitch_read_format", "user_says") or "user_says")
        fmt_idx = self.twitch_read_format_combo.findData(cur_fmt)
        if fmt_idx >= 0:
            self.twitch_read_format_combo.setCurrentIndex(fmt_idx)
        how_grid.addWidget(self.twitch_read_format_combo, 0, 1)

        how_grid.addWidget(QLabel(tr("twitch.read.max_chars_lbl", "Макс. символів (0 = без ліміту):")), 1, 0)
        self.twitch_max_chars_spin = QSpinBox()
        self.twitch_max_chars_spin.setRange(0, 500)
        self.twitch_max_chars_spin.setSingleStep(20)
        self.twitch_max_chars_spin.setValue(int(config.get("twitch_max_chars", 220) or 0))
        _disable_wheel_scroll(self.twitch_max_chars_spin)
        how_grid.addWidget(self.twitch_max_chars_spin, 1, 1)

        cooldown_lbl = QLabel(tr("twitch.read.cooldown_lbl", "Пауза на одного глядача (сек):"))
        cooldown_tip = tr(
            "twitch.read.cooldown_tip",
            "Мінімальна пауза (у секундах) між озвученими повідомленнями від одного й того ж глядача.\n"
            "Захищає від спаму в черзі одним користувачем; 0 — без паузи.",
        )
        cooldown_lbl.setToolTip(cooldown_tip)
        how_grid.addWidget(cooldown_lbl, 2, 0)
        self.twitch_cooldown_spin = QSpinBox()
        self.twitch_cooldown_spin.setRange(0, 120)
        self.twitch_cooldown_spin.setToolTip(cooldown_tip)
        self.twitch_cooldown_spin.setValue(int(config.get("twitch_user_cooldown_sec", 0) or 0))
        _disable_wheel_scroll(self.twitch_cooldown_spin)
        how_grid.addWidget(self.twitch_cooldown_spin, 2, 1)

        how_grid.addWidget(QLabel(tr("twitch.read.max_queue_lbl", "Макс. черга повідомлень чату:")), 3, 0)
        self.twitch_max_queue_spin = QSpinBox()
        self.twitch_max_queue_spin.setRange(1, 20)
        self.twitch_max_queue_spin.setValue(max(1, int(config.get("twitch_max_queue", 5) or 5)))
        _disable_wheel_scroll(self.twitch_max_queue_spin)
        how_grid.addWidget(self.twitch_max_queue_spin, 3, 1)
        how_lay.addLayout(how_grid)

        self.twitch_ignore_cmds_chk = QCheckBox(
            tr("twitch.read.ignore_cmds", "Ігнорувати команди чату (починаються з ! або /)")
        )
        self.twitch_ignore_cmds_chk.setChecked(bool(config.get("twitch_ignore_commands", True)))
        how_lay.addWidget(self.twitch_ignore_cmds_chk)

        self.twitch_ignore_links_chk = QCheckBox(
            tr("twitch.read.ignore_links", "Не читати повідомлення з посиланнями (http / www)")
        )
        self.twitch_ignore_links_chk.setChecked(bool(config.get("twitch_ignore_links", True)))
        how_lay.addWidget(self.twitch_ignore_links_chk)

        self.twitch_save_viewers_hist_chk = QCheckBox(
            tr("twitch.read.save_history", "Зберігати повідомлення глядачів в історію фраз")
        )
        self.twitch_save_viewers_hist_chk.setChecked(bool(config.get("twitch_save_viewers_history", False)))
        how_lay.addWidget(self.twitch_save_viewers_hist_chk)
        lay.addWidget(how_card)

        # 3.5. Аудіо-маршрут для чату глядачів (VB-Cable та VBAN)
        route_card = QFrame()
        route_card.setProperty("class", "card")
        rt_lay = QVBoxLayout(route_card)
        rt_lay.setContentsMargins(14, 12, 14, 12)
        rt_lay.setSpacing(8)

        rt_title = QLabel(tr("twitch.read.audio_title", "🔊 Звук чату: OBS, Discord та VBAN"))
        rt_title.setProperty("class", "cardHeader")
        rt_lay.addWidget(rt_title)

        self.twitch_chat_vbcable_chk = QCheckBox(
            tr("twitch.read.send_vbcable", "Передавати озвучку чату у VB-Cable (щоб чули в Discord / іграх)")
        )
        self.twitch_chat_vbcable_chk.setChecked(bool(config.get("twitch_chat_send_vbcable", False)))
        rt_lay.addWidget(self.twitch_chat_vbcable_chk)

        raw_vm = str(config.get("twitch_chat_vban_mode", "same") or "same").strip().lower()
        send_vban_cfg = config.get("twitch_chat_send_vban", None)
        vban_chat_enabled = (raw_vm in ("same", "separate")) if send_vban_cfg is None else bool(send_vban_cfg)
        self.twitch_chat_vban_chk = QCheckBox(
            tr("twitch.read.send_vban", "Передавати озвучку чату у VBAN (через локальну мережу)")
        )
        self.twitch_chat_vban_chk.setChecked(vban_chat_enabled)
        rt_lay.addWidget(self.twitch_chat_vban_chk)

        rt_grid = QGridLayout()
        rt_grid.setColumnStretch(1, 1)
        rt_grid.setSpacing(8)

        self.twitch_chat_vban_mode_lbl = QLabel(tr("twitch.read.vban_mode_lbl", "VBAN для чату глядачів:"))
        rt_grid.addWidget(self.twitch_chat_vban_mode_lbl, 0, 0)
        self.twitch_chat_vban_combo = QComboBox()
        for label, key in (
            (tr("twitch.read.vban.same", "Основний (у той самий потік)"), "same"),
            (tr("twitch.read.vban.separate", "В окремий потік VBAN"), "separate"),
        ):
            self.twitch_chat_vban_combo.addItem(label, key)
        cur_vm = raw_vm if raw_vm in ("same", "separate") else "same"
        vm_idx = self.twitch_chat_vban_combo.findData(cur_vm)
        if vm_idx >= 0:
            self.twitch_chat_vban_combo.setCurrentIndex(vm_idx)
        rt_grid.addWidget(self.twitch_chat_vban_combo, 0, 1)

        self.twitch_chat_vban_stream_lbl = QLabel(tr("twitch.read.vban_stream_lbl", "Назва окремого потоку:"))
        self.twitch_chat_vban_stream_edit = QLineEdit(
            str(config.get("twitch_chat_vban_stream", "SilentChat") or "SilentChat")
        )
        self.twitch_chat_vban_stream_edit.setMaxLength(16)
        self.twitch_chat_vban_stream_edit.setPlaceholderText("SilentChat")
        rt_grid.addWidget(self.twitch_chat_vban_stream_lbl, 1, 0)
        rt_grid.addWidget(self.twitch_chat_vban_stream_edit, 1, 1)
        rt_lay.addLayout(rt_grid)

        rt_note = QLabel(
            tr(
                "twitch.read.audio_note",
                "Коли VB-Cable вимкнено, чат чуєте лише ви в навушниках та OBS (через звук робочого столу), а співрозмовники в Discord — ні.",
            )
        )
        rt_note.setWordWrap(True)
        rt_note.setProperty("class", "muted")
        make_label_selectable(rt_note)
        rt_lay.addWidget(rt_note)
        lay.addWidget(route_card)

        # 4. Жива стрічка чату
        feed_card = QFrame()
        feed_card.setProperty("class", "card")
        feed_lay = QVBoxLayout(feed_card)
        feed_lay.setContentsMargins(14, 12, 14, 12)
        feed_lay.setSpacing(8)

        feed_hdr = QHBoxLayout()
        feed_title = QLabel(tr("twitch.read.feed_title", "📜 Жива стрічка чату"))
        feed_title.setProperty("class", "cardHeader")
        feed_hdr.addWidget(feed_title)
        feed_hdr.addStretch(1)

        sample_btn = QPushButton(tr("twitch.read.test_sample", "🔊 Тест фрази"))
        sample_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sample_btn.clicked.connect(self._test_twitch_reader_sample)
        feed_hdr.addWidget(sample_btn)

        skip_btn = QPushButton(tr("twitch.read.skip", "⏭️ Пропустити"))
        skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        skip_btn.clicked.connect(tts_manager.stop_current)
        feed_hdr.addWidget(skip_btn)

        clear_feed_btn = QPushButton(tr("twitch.read.clear_feed", "Очистити"))
        clear_feed_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_feed_btn.clicked.connect(lambda: self.twitch_live_feed.clear())
        feed_hdr.addWidget(clear_feed_btn)
        feed_lay.addLayout(feed_hdr)

        self.twitch_live_feed = QListWidget()
        self.twitch_live_feed.setMinimumHeight(140)
        self.twitch_live_feed.setMaximumHeight(200)
        self.twitch_live_feed.setStyleSheet(
            "QListWidget { background-color: #1B1F2D; border: 1px solid #38415E; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 3px 6px; border-radius: 5px; color: #E2E8F0; }"
        )
        feed_lay.addWidget(self.twitch_live_feed)
        lay.addWidget(feed_card)
        lay.addStretch(1)

        self._update_twitch_allowed_row()
        self._update_twitch_command_row()
        self._refresh_twitch_chat_voice_selectors()
        if hasattr(self, "keyboard_hook"):
            self.keyboard_hook.update_from_config(config.data)
        self._rebuild_twitch_voice_rules()
        self.twitch_read_viewers_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_intercept_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_read_all_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_prefix_edit.editingFinished.connect(lambda: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_engine_combo.currentIndexChanged.connect(self._on_twitch_chat_engine_changed)
        self.twitch_chat_voice_combo.currentIndexChanged.connect(lambda _i: self._save_twitch_settings("chat_tab"))
        self.twitch_viewer_filter_combo.currentIndexChanged.connect(lambda _i: self._save_twitch_settings("chat_tab"))
        self.twitch_allowed_edit.editingFinished.connect(lambda: self._save_twitch_settings("chat_tab"))
        self.twitch_ignored_edit.editingFinished.connect(lambda: self._save_twitch_settings("chat_tab"))
        self.twitch_read_format_combo.currentIndexChanged.connect(lambda _i: self._save_twitch_settings("chat_tab"))
        self.twitch_max_chars_spin.valueChanged.connect(lambda _v: self._save_twitch_settings("chat_tab"))
        self.twitch_cooldown_spin.valueChanged.connect(lambda _v: self._save_twitch_settings("chat_tab"))
        self.twitch_max_queue_spin.valueChanged.connect(lambda _v: self._save_twitch_settings("chat_tab"))
        self.twitch_ignore_cmds_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_ignore_links_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_save_viewers_hist_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_vbcable_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_vban_chk.toggled.connect(lambda _c: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_vban_combo.currentIndexChanged.connect(lambda _i: self._save_twitch_settings("chat_tab"))
        self.twitch_chat_vban_stream_edit.editingFinished.connect(lambda: self._save_twitch_settings("chat_tab"))

        scroll.setWidget(content)
        return scroll

    def _update_twitch_allowed_row(self) -> None:
        if hasattr(self, "twitch_viewer_filter_combo"):
            is_wl = str(self.twitch_viewer_filter_combo.currentData() or "") == "whitelist"
            self.twitch_allowed_lbl.setVisible(is_wl)
            self.twitch_allowed_edit.setVisible(is_wl)
        if hasattr(self, "twitch_chat_vban_combo"):
            is_vban_on = self.twitch_chat_vban_chk.isChecked() if hasattr(self, "twitch_chat_vban_chk") else True
            is_sep = str(self.twitch_chat_vban_combo.currentData() or "") == "separate"
            if hasattr(self, "twitch_chat_vban_mode_lbl"):
                self.twitch_chat_vban_mode_lbl.setVisible(is_vban_on)
            self.twitch_chat_vban_combo.setVisible(is_vban_on)
            self.twitch_chat_vban_stream_lbl.setVisible(is_vban_on and is_sep)
            self.twitch_chat_vban_stream_edit.setVisible(is_vban_on and is_sep)

    def _update_twitch_command_row(self) -> None:
        if not hasattr(self, "twitch_chat_read_all_chk"):
            return
        self.twitch_chat_prefix_row.setVisible(not self.twitch_chat_read_all_chk.isChecked())

    def _populate_voice_combo_for_engine(
        self,
        combo: QComboBox,
        engine_id: str,
        selected_voice: str = "",
        *,
        ignore_gender_filter: bool = False,
    ) -> str:
        combo.blockSignals(True)
        combo.clear()
        voices = (
            tts_manager.get_voices_for_engine(engine_id, ignore_gender_filter=ignore_gender_filter)
            if engine_id
            else []
        )
        chosen_idx = 0
        for i, v in enumerate(voices):
            combo.add_gender_item(v["name"], v["id"], str(v.get("gender", "")))
            if v["id"] == selected_voice:
                chosen_idx = i
        out_voice = ""
        if voices:
            combo.setCurrentIndex(chosen_idx)
            out_voice = str(combo.currentData() or "")
        combo.blockSignals(False)
        return out_voice

    def _refresh_twitch_chat_voice_selectors(self) -> None:
        if not hasattr(self, "twitch_chat_engine_combo"):
            return
        available = tts_manager.get_available_active_engines()
        cur_eng = str(config.get("twitch_chat_tts_engine", "") or "").strip()
        cur_voice = str(config.get("twitch_chat_tts_voice", "") or "").strip()

        self.twitch_chat_engine_combo.blockSignals(True)
        self.twitch_chat_engine_combo.clear()
        if not available:
            if cur_eng or cur_voice:
                config.update({"twitch_chat_tts_engine": "", "twitch_chat_tts_voice": ""})
            self.twitch_chat_engine_combo.addItem(tr("twitch.read.no_tts", "Немає доступних TTS"), "")
            self.twitch_chat_engine_combo.blockSignals(False)
            self._populate_voice_combo_for_engine(self.twitch_chat_voice_combo, "", "")
            self.twitch_chat_voice_lbl.setVisible(False)
            self.twitch_chat_voice_combo.setVisible(False)
            if hasattr(self, "twitch_voice_rules_lay"):
                self._rebuild_twitch_voice_rules()
            return

        eng_idx = 0
        for i, entry in enumerate(available):
            self.twitch_chat_engine_combo.addItem(entry["title"], entry["id"])
            if entry["id"] == cur_eng:
                eng_idx = i
        self.twitch_chat_engine_combo.setCurrentIndex(eng_idx)
        sel_eng = str(self.twitch_chat_engine_combo.currentData() or "")
        self.twitch_chat_engine_combo.blockSignals(False)

        sel_voice = self._populate_voice_combo_for_engine(
            self.twitch_chat_voice_combo, sel_eng, cur_voice, ignore_gender_filter=True
        )
        self.twitch_chat_voice_lbl.setVisible(True)
        self.twitch_chat_voice_combo.setVisible(True)
        if sel_eng != cur_eng or sel_voice != cur_voice:
            config.update({"twitch_chat_tts_engine": sel_eng, "twitch_chat_tts_voice": sel_voice})

        if hasattr(self, "twitch_voice_rules_lay"):
            self._rebuild_twitch_voice_rules()

    def _on_twitch_chat_engine_changed(self) -> None:
        sel_eng = str(self.twitch_chat_engine_combo.currentData() or "")
        self._populate_voice_combo_for_engine(
            self.twitch_chat_voice_combo,
            sel_eng,
            str(config.get("twitch_chat_tts_voice", "") or ""),
            ignore_gender_filter=True,
        )
        has_eng = bool(sel_eng)
        self.twitch_chat_voice_lbl.setVisible(has_eng)
        self.twitch_chat_voice_combo.setVisible(has_eng)
        self._save_twitch_settings("chat_tab")

    def _rebuild_twitch_voice_rules(self) -> None:
        if not hasattr(self, "twitch_voice_rules_lay"):
            return
        while self.twitch_voice_rules_lay.count():
            item = self.twitch_voice_rules_lay.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        self._twitch_voice_rule_widgets = []

        rules: List[Dict[str, Any]] = [
            dict(r) for r in config.get("twitch_chat_voice_rules", []) if isinstance(r, dict)
        ]
        if not rules:
            empty_lbl = QLabel(
                tr(
                    "twitch.read.rules_empty",
                    "Поки не додано окремих команд — використовується голос за замовчуванням вище.",
                )
            )
            empty_lbl.setWordWrap(True)
            empty_lbl.setProperty("class", "muted")
            self.twitch_voice_rules_lay.addWidget(empty_lbl)
            return

        available = tts_manager.get_available_active_engines()
        for idx, rule in enumerate(rules):
            row_card = QFrame()
            row_card.setStyleSheet(
                "QFrame { background-color: #1B1F2D; border: 1px solid #38415E; border-radius: 10px; }"
                "QFrame:hover { border-color: #635BFF; }"
            )
            r_lay = QHBoxLayout(row_card)
            r_lay.setContentsMargins(10, 8, 8, 8)
            r_lay.setSpacing(6)

            cmd_edit = QLineEdit(str(rule.get("command", "!1t") or ""))
            cmd_edit.setFixedWidth(74)
            cmd_edit.setPlaceholderText("!1t")
            cmd_edit.setToolTip(tr("twitch.read.rule_cmd_tip", "Префікс команди в чаті (напр. !t, !1t, !!!)"))
            r_lay.addWidget(cmd_edit)

            eng_combo = QComboBox()
            eng_combo.setMinimumWidth(145)
            if not available:
                eng_combo.addItem(tr("twitch.read.use_active_tts", "Активний голос"), "")
            else:
                for entry in available:
                    eng_combo.addItem(entry["title"], entry["id"])
                cur_e = str(rule.get("engine_id", "") or "")
                e_idx = eng_combo.findData(cur_e)
                if e_idx >= 0:
                    eng_combo.setCurrentIndex(e_idx)
            r_lay.addWidget(eng_combo)

            voice_combo = QComboBox()
            sel_e = str(eng_combo.currentData() or "")
            self._populate_voice_combo_for_engine(
                voice_combo, sel_e, str(rule.get("voice_id", "") or ""), ignore_gender_filter=True
            )
            r_lay.addWidget(voice_combo, 1)

            vol_spin = QSpinBox()
            vol_spin.setRange(0, 200)
            vol_spin.setSingleStep(10)
            vol_spin.setSuffix("%")
            vol_spin.setFixedWidth(78)
            vol_spin.setValue(max(0, min(200, int(rule.get("volume", 100)))))
            vol_spin.setToolTip(tr("twitch.read.rule_vol_tip", "Гучність для цієї команди (%)"))
            _disable_wheel_scroll(vol_spin)
            r_lay.addWidget(vol_spin)

            del_btn = QPushButton()
            del_btn.setFixedSize(26, 26)
            del_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setIcon(QIcon(str(BUNDLE_DIR / "assets" / "delete.svg")))
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setStyleSheet("QPushButton { padding: 0px; text-align: center; }")
            del_btn.clicked.connect(lambda checked=False, i=idx: self._on_delete_twitch_voice_rule(i))
            r_lay.addWidget(del_btn)

            def _on_rule_eng_change(_i: int, ec=eng_combo, vc=voice_combo) -> None:
                self._populate_voice_combo_for_engine(vc, str(ec.currentData() or ""), "", ignore_gender_filter=True)
                self._commit_twitch_voice_rules()

            cmd_edit.editingFinished.connect(self._commit_twitch_voice_rules)
            eng_combo.currentIndexChanged.connect(_on_rule_eng_change)
            voice_combo.currentIndexChanged.connect(lambda _i: self._commit_twitch_voice_rules())
            vol_spin.valueChanged.connect(lambda _v: self._commit_twitch_voice_rules())

            self._twitch_voice_rule_widgets.append(
                {"cmd": cmd_edit, "eng": eng_combo, "voice": voice_combo, "vol": vol_spin}
            )
            self.twitch_voice_rules_lay.addWidget(row_card)

    def _commit_twitch_voice_rules(self) -> None:
        collected: List[Dict[str, Any]] = []
        for row in getattr(self, "_twitch_voice_rule_widgets", []):
            cmd = row["cmd"].text().strip()
            eng = str(row["eng"].currentData() or "")
            voice = str(row["voice"].currentData() or "")
            vol = int(row["vol"].value())
            collected.append({"command": cmd, "engine_id": eng, "voice_id": voice, "volume": vol})
        config.set("twitch_chat_voice_rules", collected)

    def _on_add_twitch_voice_rule(self) -> None:
        rules = [dict(r) for r in config.get("twitch_chat_voice_rules", []) if isinstance(r, dict)]
        existing = {str(r.get("command", "")).strip().lower() for r in rules}
        idx = 1
        while f"!{idx}t" in existing:
            idx += 1
        available = tts_manager.get_available_active_engines()
        def_eng = str(config.get("twitch_chat_tts_engine", "") or config.get("active_engine", "")).strip()
        if not def_eng and available:
            def_eng = str(available[0]["id"])
        voices = tts_manager.get_voices_for_engine(def_eng, ignore_gender_filter=True) if def_eng else []
        def_voice = str(voices[0]["id"]) if voices else ""
        rules.append(
            {
                "command": f"!{idx}t",
                "engine_id": def_eng,
                "voice_id": def_voice,
                "volume": int(config.get("twitch_chat_volume", 100)),
            }
        )
        config.set("twitch_chat_voice_rules", rules)
        self._rebuild_twitch_voice_rules()

    def _on_delete_twitch_voice_rule(self, index: int) -> None:
        rules = [dict(r) for r in config.get("twitch_chat_voice_rules", []) if isinstance(r, dict)]
        if 0 <= index < len(rules):
            rules.pop(index)
            config.set("twitch_chat_voice_rules", rules)
            self._rebuild_twitch_voice_rules()

    def _open_twitch_connection_settings(self) -> None:
        self.switch_page(3)
        if hasattr(self, "twitch_expand_btn") and not self.twitch_expand_btn.isChecked():
            self.twitch_expand_btn.setChecked(True)

    def _apply_twitch_status_ui(self, state: str, detail: str) -> None:
        enabled = bool(
            (hasattr(self, "twitch_enable_chk") and self.twitch_enable_chk.isChecked())
            or (hasattr(self, "twitch_intercept_chk") and self.twitch_intercept_chk.isChecked())
            or (hasattr(self, "twitch_chat_intercept_chk") and self.twitch_chat_intercept_chk.isChecked())
            or (hasattr(self, "twitch_read_viewers_chk") and self.twitch_read_viewers_chk.isChecked())
        )
        if not enabled:
            if hasattr(self, "twitch_badge_lbl"):
                self.twitch_badge_lbl.setVisible(False)
                self.twitch_badge_lbl.setText("")
            if hasattr(self, "twitch_tab_status_lbl"):
                self.twitch_tab_status_lbl.setText(tr("twitch.status.off", "⚪ Вимкнено"))
                self.twitch_tab_status_lbl.setStyleSheet("font-size: 12px; color: #AAB4C8;")
            return

        if state == "connected":
            txt = tr("twitch.status.connected", "🟢 Підключено (#{channel})", channel=detail)
            col = "#4ADE80"
        elif state == "connecting":
            txt = tr("twitch.status.connecting", "🟡 Підключення...")
            col = "#FACC15"
        elif state == "error":
            txt = tr("twitch.status.error", "🔴 Помилка підключення")
            col = "#F87171"
            if detail and hasattr(self, "twitch_status_lbl"):
                self.twitch_status_lbl.setStyleSheet("color: #F87171;")
                self.twitch_status_lbl.setText(tr("twitch.test_fail", "Помилка: {error}", error=detail))
        else:
            tok_missing = not str(config.get("twitch_token", "")).strip()
            txt = (
                tr("twitch.status.no_token", "🟡 Потрібен Access Token")
                if tok_missing
                else tr("twitch.status.off", "⚪ Вимкнено")
            )
            col = "#FACC15" if tok_missing else "#AAB4C8"

        if hasattr(self, "twitch_badge_lbl"):
            self.twitch_badge_lbl.setVisible(True)
            self.twitch_badge_lbl.setText(txt)
            self.twitch_badge_lbl.setStyleSheet(f"font-size: 12px; color: {col};")
        if hasattr(self, "twitch_tab_status_lbl"):
            self.twitch_tab_status_lbl.setText(txt)
            self.twitch_tab_status_lbl.setStyleSheet(f"font-size: 12px; color: {col};")

    def _sync_twitch_connection(self) -> None:
        from core.twitch_chat import twitch_chat

        enabled = bool(self.twitch_enable_chk.isChecked()) if hasattr(self, "twitch_enable_chk") else bool(config.get("twitch_enabled", False))
        intercept = bool(self.twitch_intercept_chk.isChecked()) if hasattr(self, "twitch_intercept_chk") else bool(config.get("twitch_intercept_own", False))
        read_viewers = bool(self.twitch_read_viewers_chk.isChecked()) if hasattr(self, "twitch_read_viewers_chk") else bool(config.get("twitch_read_viewers", False))
        tok = self.twitch_token_edit.text().strip() if hasattr(self, "twitch_token_edit") else str(config.get("twitch_token", "")).strip()
        chan = self.twitch_channel_edit.text().strip() if hasattr(self, "twitch_channel_edit") else str(config.get("twitch_channel", "")).strip()

        if (enabled or intercept or read_viewers) and tok:
            try:
                twitch_chat.configure(
                    enabled,
                    "",
                    tok,
                    chan,
                    intercept_own=intercept,
                    read_viewers=read_viewers,
                )
                st, dtl = twitch_chat.status
                self._apply_twitch_status_ui(st, dtl)
            except ValueError as exc:
                twitch_chat.configure(False, "", "", "", intercept_own=False, read_viewers=False)
                self._apply_twitch_status_ui("error", str(exc))
        else:
            twitch_chat.configure(False, "", "", "", intercept_own=False, read_viewers=False)
            self._apply_twitch_status_ui("disconnected", "")
            if (enabled or intercept or read_viewers) and hasattr(self, "twitch_status_lbl"):
                self.twitch_status_lbl.setStyleSheet("color: #FACC15;")
                self.twitch_status_lbl.setText(tr("twitch.err.fill_fields", "Вставте Access Token Twitch."))

    def _save_twitch_settings(self, source: str = "overlay", *_args: Any) -> None:
        if source == "chat_tab" and hasattr(self, "twitch_chat_intercept_chk") and hasattr(self, "twitch_intercept_chk"):
            val = self.twitch_chat_intercept_chk.isChecked()
            if self.twitch_intercept_chk.isChecked() != val:
                self.twitch_intercept_chk.blockSignals(True)
                self.twitch_intercept_chk.setChecked(val)
                self.twitch_intercept_chk.blockSignals(False)
        elif source == "overlay" and hasattr(self, "twitch_intercept_chk") and hasattr(self, "twitch_chat_intercept_chk"):
            val = self.twitch_intercept_chk.isChecked()
            if self.twitch_chat_intercept_chk.isChecked() != val:
                self.twitch_chat_intercept_chk.blockSignals(True)
                self.twitch_chat_intercept_chk.setChecked(val)
                self.twitch_chat_intercept_chk.blockSignals(False)

        self._update_twitch_allowed_row()
        self._update_twitch_command_row()
        updates: Dict[str, Any] = {}
        if hasattr(self, "twitch_enable_chk"):
            updates["twitch_enabled"] = self.twitch_enable_chk.isChecked()
        if hasattr(self, "twitch_intercept_chk"):
            updates["twitch_intercept_own"] = self.twitch_intercept_chk.isChecked()
        elif hasattr(self, "twitch_chat_intercept_chk"):
            updates["twitch_intercept_own"] = self.twitch_chat_intercept_chk.isChecked()
        if hasattr(self, "twitch_token_edit"):
            updates["twitch_token"] = self.twitch_token_edit.text().strip()
        if hasattr(self, "twitch_channel_edit"):
            updates["twitch_channel"] = self.twitch_channel_edit.text().strip()
        if hasattr(self, "twitch_read_viewers_chk"):
            read_viewers_on = self.twitch_read_viewers_chk.isChecked()
            if not read_viewers_on:
                self._twitch_chat_paused = False
            updates["twitch_read_viewers"] = read_viewers_on
            updates["twitch_chat_read_all"] = self.twitch_chat_read_all_chk.isChecked()
            updates["twitch_chat_command_prefix"] = self.twitch_chat_prefix_edit.text().strip()
            updates["twitch_chat_tts_engine"] = str(self.twitch_chat_engine_combo.currentData() or "")
            updates["twitch_chat_tts_voice"] = str(self.twitch_chat_voice_combo.currentData() or "")
            updates["twitch_chat_volume"] = int(self.twitch_chat_vol_slider.value())
            updates["twitch_viewer_filter"] = str(self.twitch_viewer_filter_combo.currentData() or "all")
            updates["twitch_allowed_users"] = self.twitch_allowed_edit.text().strip()
            updates["twitch_ignored_users"] = self.twitch_ignored_edit.text().strip()
            updates["twitch_read_format"] = str(self.twitch_read_format_combo.currentData() or "user_says")
            updates["twitch_max_chars"] = int(self.twitch_max_chars_spin.value())
            updates["twitch_user_cooldown_sec"] = int(self.twitch_cooldown_spin.value())
            updates["twitch_max_queue"] = int(self.twitch_max_queue_spin.value())
            updates["twitch_ignore_commands"] = self.twitch_ignore_cmds_chk.isChecked()
            updates["twitch_ignore_links"] = self.twitch_ignore_links_chk.isChecked()
            updates["twitch_save_viewers_history"] = self.twitch_save_viewers_hist_chk.isChecked()
            updates["twitch_chat_send_vbcable"] = self.twitch_chat_vbcable_chk.isChecked()
            updates["twitch_chat_send_vban"] = self.twitch_chat_vban_chk.isChecked()
            updates["twitch_chat_vban_mode"] = str(self.twitch_chat_vban_combo.currentData() or "same")
            vban_chat_name = self.twitch_chat_vban_stream_edit.text().strip()[:16] or "SilentChat"
            updates["twitch_chat_vban_stream"] = vban_chat_name
        if updates:
            config.update(updates)
        if "twitch_read_viewers" in updates:
            self.keyboard_hook.update_from_config(config.data)
            self._refresh_chat_hotkey_availability()
        if bool(config.get("twitch_read_viewers", False)) and (
            "twitch_read_viewers" in updates or "twitch_chat_tts_engine" in updates or "twitch_chat_tts_voice" in updates
        ):
            tts_manager.schedule_smart_warmup(0.6, "twitch_changed")
        if hasattr(self, "twitch_status_lbl"):
            self.twitch_status_lbl.setText("")
        self._sync_twitch_connection()

    def _on_toggle_chat_tts_hotkey(self) -> None:
        if not bool(config.get("twitch_read_viewers", False)):
            return
        self._twitch_chat_paused = not getattr(self, "_twitch_chat_paused", False)
        if self._twitch_chat_paused:
            tts_manager.stop_chat_tts()
            msg = tr("twitch.read.paused", "🔇 Озвучку чату призупинено")
            self._append_twitch_feed("⏸️", "SilentVoice", msg)
        else:
            msg = tr("twitch.read.resumed", "🔊 Озвучку чату відновлено")
            self._append_twitch_feed("▶️", "SilentVoice", msg)
        if hasattr(self, "live_status_label"):
            self.live_status_label.setText(msg)

    def _on_toggle_game_mode_hotkey(self) -> None:
        new_state = not bool(config.get("game_mode_enabled", True))
        if hasattr(self, "chk_game_mode"):
            self.chk_game_mode.setChecked(new_state)
        else:
            config.set("game_mode_enabled", new_state)
            self.keyboard_hook.update_from_config(config.data)
        audio_router.play_feedback_beep("start" if new_state else "cancel")
        if hasattr(self, "live_status_label"):
            msg = (
                tr("game_mode.enabled_status", "🛡️ Ігровий режим увімкнено")
                if new_state
                else tr("game_mode.disabled_status", "🛡️ Ігровий режим вимкнено")
            )
            self.live_status_label.setText(msg)

    def _on_reaction_commands_changed(self) -> None:
        """Оновлює активні звукові команди у хуку клавіатури та оверлеї після редагування списку."""
        if hasattr(self, "keyboard_hook"):
            self.keyboard_hook.update_from_config(config.data)
        if hasattr(self, "overlay") and self.overlay.isVisible():
            self.overlay.update()
        if hasattr(self, "fallback_window"):
            self.fallback_window.sync_reaction_button_visibility()
            if self.fallback_window.isVisible() and self.fallback_window._tag_picker.isVisible():
                self.fallback_window._sync_tag_picker()
        if hasattr(self, "ocr_window"):
            self.ocr_window.sync_reaction_button_visibility()
            if self.ocr_window.isVisible() and self.ocr_window._tag_picker.isVisible():
                self.ocr_window._sync_tag_picker()
        if hasattr(self, "test_voice_reaction_controller") and self.test_voice_reaction_controller._tag_picker.isVisible():
            self.test_voice_reaction_controller.sync_picker()

    def _on_reaction_style_preview(self, style: str) -> None:
        """Показує живий попередній перегляд обраного стилю підказки команд поверх екрана."""
        if hasattr(self, "overlay"):
            self.overlay.preview_tag_picker_style(style)
        if hasattr(self, "fallback_window") and self.fallback_window.isVisible() and self.fallback_window._tag_picker.isVisible():
            self.fallback_window._sync_tag_picker()
        if hasattr(self, "ocr_window") and self.ocr_window.isVisible() and self.ocr_window._tag_picker.isVisible():
            self.ocr_window._sync_tag_picker()

    def _on_reaction_hotkey_triggered(self, tag: str) -> None:
        """Вставляє звукову команду за біндом у відкрите вікно вводу."""
        if hasattr(self, "fallback_window") and self.fallback_window.isVisible():
            self.fallback_window.insert_reaction_tag(tag)

    def _append_twitch_feed(self, icon: str, author: str, text: str, note: str = "") -> None:
        if not hasattr(self, "twitch_live_feed"):
            return
        ts = time.strftime("%H:%M")
        suffix = f" ({note})" if note else ""
        self.twitch_live_feed.insertItem(0, f"[{ts}] {icon} {author}: {text}{suffix}")
        while self.twitch_live_feed.count() > 120:
            self.twitch_live_feed.takeItem(self.twitch_live_feed.count() - 1)

    def _test_twitch_reader_sample(self) -> None:
        from core.twitch_chat import TwitchChatMessage, evaluate_chat_message

        sample = TwitchChatMessage(
            username="viewer",
            display_name=tr("twitch.read.sample_viewer", "Глядач"),
            text=tr("twitch.read.sample_text", "Привіт! Класний стрім!"),
            channel=str(config.get("twitch_channel", "stream") or "stream"),
            is_own=False,
            is_mod=True,
            is_vip=True,
            is_subscriber=True,
        )
        spoken, _, _ = evaluate_chat_message(
            sample,
            read_own=True,
            read_viewers=True,
            viewer_filter="all",
            ignore_commands=False,
            ignore_links=False,
            read_format=str(config.get("twitch_read_format", "user_says") or "user_says"),
            max_chars=int(config.get("twitch_max_chars", 220) or 0),
            say_template=tr("twitch.read.template_says", "{user} каже: {text}"),
            read_all=True,
        )
        if spoken:
            self._append_twitch_feed("🔊", sample.display_name, sample.text, tr("twitch.read.test_badge", "тест"))
            tts_manager.speak(
                spoken,
                save_history=False,
                skip_spellcheck=True,
                mirror_twitch=False,
                is_viewer_chat=True,
                engine_override=str(config.get("twitch_chat_tts_engine", "") or ""),
                voice_override=str(config.get("twitch_chat_tts_voice", "") or ""),
                volume_override=int(config.get("twitch_chat_volume", 100)),
            )

    def _on_twitch_chat_message(self, msg: Any) -> None:
        from core.twitch_chat import TwitchChatMessage, evaluate_chat_message

        if not isinstance(msg, TwitchChatMessage):
            return
        read_own = bool(config.get("twitch_intercept_own", False))
        read_viewers = bool(config.get("twitch_read_viewers", False))
        if not msg.is_own and getattr(self, "_twitch_chat_paused", False):
            return

        spoken, reason, matched_rule = evaluate_chat_message(
            msg,
            read_own=read_own,
            read_viewers=read_viewers,
            viewer_filter=str(config.get("twitch_viewer_filter", "all") or "all"),
            allowed_users=str(config.get("twitch_allowed_users", "")),
            ignored_users=str(config.get("twitch_ignored_users", "")),
            ignore_commands=bool(config.get("twitch_ignore_commands", True)),
            ignore_links=bool(config.get("twitch_ignore_links", True)),
            read_format=str(config.get("twitch_read_format", "user_says") or "user_says"),
            max_chars=int(config.get("twitch_max_chars", 220) or 0),
            say_template=tr("twitch.read.template_says", "{user} каже: {text}"),
            read_all=bool(config.get("twitch_chat_read_all", False)),
            command_prefix=str(config.get("twitch_chat_command_prefix", "!!!") or ""),
            voice_rules=list(config.get("twitch_chat_voice_rules", [])),
        )
        if spoken is None:
            if not msg.is_own and read_viewers and reason != "disabled":
                self._append_twitch_feed("🔇", msg.display_name, msg.text, reason)
            return

        if not msg.is_own:
            cooldown = max(0, int(config.get("twitch_user_cooldown_sec", 0) or 0))
            now = time.monotonic()
            if cooldown > 0:
                last_ts = self._twitch_user_last_spoken.get(msg.username, 0.0)
                if (now - last_ts) < cooldown:
                    self._append_twitch_feed("🔇", msg.display_name, msg.text, tr("twitch.read.skip_cd", "пауза"))
                    return
            max_q = max(1, int(config.get("twitch_max_queue", 5) or 5))
            if tts_manager.pending_queue_size() >= max_q:
                self._append_twitch_feed("🔇", msg.display_name, msg.text, tr("twitch.read.skip_queue", "черга"))
                return
            self._twitch_user_last_spoken[msg.username] = now
            rule_note = str(matched_rule.get("command", "")) if matched_rule else ""
            self._append_twitch_feed("🔊", msg.display_name, msg.text, rule_note)

            eng_ovr = (
                str(matched_rule.get("engine_id", "") or "")
                if matched_rule
                else str(config.get("twitch_chat_tts_engine", "") or "")
            )
            voice_ovr = (
                str(matched_rule.get("voice_id", "") or "")
                if matched_rule
                else str(config.get("twitch_chat_tts_voice", "") or "")
            )
            vol_ovr = (
                int(matched_rule.get("volume", 100))
                if matched_rule
                else int(config.get("twitch_chat_volume", 100))
            )
            tts_manager.speak(
                spoken,
                save_history=bool(config.get("twitch_save_viewers_history", False)),
                skip_spellcheck=True,
                mirror_twitch=False,
                is_viewer_chat=True,
                engine_override=eng_ovr,
                voice_override=voice_ovr,
                volume_override=vol_ovr,
                chat_user=msg.username,
                chat_msg_id=msg.msg_id,
            )
            return

        self._append_twitch_feed("🔊", f"{msg.display_name} ({tr('twitch.read.you', 'ви')})", msg.text)
        tts_manager.speak(spoken, save_history=True, mirror_twitch=False)

    def _on_twitch_moderation(self, event_type: str, target_user: str, target_msg_id: str) -> None:
        dropped = tts_manager.cancel_chat_by_moderation(event_type, target_user, target_msg_id)
        if dropped > 0:
            who = target_user or tr("twitch.read.chat", "чат")
            self._append_twitch_feed(
                "🚫",
                who,
                tr("twitch.read.moderated", "повідомлення видалено/таймаут модератором"),
            )
