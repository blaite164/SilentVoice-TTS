"""ui/main_window/audio_system_page.py — Сторінка аудіомаршрутизації, VBAN, проксі/SOCKS5, оновлень, діагностики та зміни мови."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import QPoint, QRect, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox as QtSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from core.config import DATA_DIR
from core.i18n import (
    get_locales_dir,
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
)
from core.win_api import (
    is_autostart_enabled,
    is_running_as_admin,
    restart_as_admin,
    set_windows_autostart,
)

from ui.dialogs import (
    CollapsibleHeaderButton,
    ElidedLabel,
    HelpButton,
    WrappingCheckBox,
    WrappingRowLayout,
    apply_emoji_button_icon,
    make_label_selectable,
    open_in_explorer,
    sync_collapsible_parent_layout,
    toggle_collapsible_widget,
)

from ._compat import (
    audio_router,
    check_vbcable_installed,
    config,
    get_core_audio_active_all_device_names,
    get_input_devices,
    get_output_devices,
    obs_server,
    subprocess,
)
from .styles import make_header_with_help
from .widgets import CreditsFlowLayout, QComboBox, _AudioDivider


class AudioSystemPageMixin:
    """Сторінка аудіомаршрутизації, VBAN, проксі/SOCKS5, оновлень, діагностики та зміни мови."""

    def _build_page_audio(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(2, 2, 6, 6)
        lay.setSpacing(10)

        lay.addWidget(
            make_header_with_help(
                tr("ui_365", "🔊 Налаштування звуку та системи"),
                tr("ui_366", "Як зробити так, щоб інші люди чули вашу озвучку?"),
                tr(
                    "ui_367",
                    "<b>Як працює звук у програмі:</b><br>"
                    "Щоб голос чули у Discord, іграх чи дзвінках, звук подається через віртуальний перехідник <b>VB-Cable</b>.<br><br>"
                    "• <b>Канал 1 (Для інших):</b> сюди йде голос для співрозмовників (<code>CABLE Input</code>). У Discord чи грі оберіть мікрофоном <code>CABLE Output</code>.<br>"
                    "• <b>Канал 2 (Для себе):</b> сюди звук іде у ваші навушники чи колонки, щоб ви самі чули озвучку.",
                ),
            )
        )

        # Картка VB-Cable
        vb_card = QFrame()
        vb_card.setProperty("class", "cardHighlight")
        vb_lay = QVBoxLayout(vb_card)
        vb_lay.setContentsMargins(14, 10, 14, 10)
        vb_lay.setSpacing(6)

        vb_row = QHBoxLayout()
        vb_row.setSpacing(8)
        self.vbcable_status_lbl = QLabel()
        self.vbcable_status_lbl.setProperty("class", "cardHeader")
        self.vbcable_status_lbl.setWordWrap(True)
        self.vbcable_status_lbl.setMinimumWidth(0)
        vb_row.addWidget(self.vbcable_status_lbl, 1)

        vb_row.addWidget(
            HelpButton(
                tr("ui_368", "Що таке VB-Cable (Віртуальний мікрофон)?"),
                tr(
                    "ui_369",
                    "<b>Простими словами:</b><br>"
                    "Windows не дозволяє одній програмі напряму «говорити» у ваш мікрофон.<br><br>"
                    "• <b>VB-Cable</b> створює віртуальний мікрофон.<br>"
                    "• SilentVoice передає озвучку в нього, а Discord, Skype чи ігри бачать це як ваш звичайний мікрофон.",
                ),
            )
        )

        self.install_vb_btn = QPushButton(tr("ui_370", "⬇️ Встановити віртуальний мікрофон"))
        self.install_vb_btn.setProperty("class", "primaryBtn")
        self.install_vb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_vb_btn.setToolTip(tr("ui_371", "Автоматично скачати та встановити безкоштовний драйвер VB-Cable"))
        self.install_vb_btn.clicked.connect(self._on_install_vbcable)
        vb_row.addWidget(self.install_vb_btn)
        vb_lay.addLayout(vb_row)
        lay.addWidget(vb_card)

        ffmpeg_sys_card = self._create_ffmpeg_notice_widget(scope="system", show_when_installed=True)
        if ffmpeg_sys_card is not None:
            lay.addWidget(ffmpeg_sys_card)

        # Картка каналів звуку
        out_card = QFrame()
        out_card.setProperty("class", "card")
        out_lay = QVBoxLayout(out_card)
        out_lay.setContentsMargins(16, 12, 16, 12)
        out_lay.setSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)

        section_hdr_style = "font-weight: 600; color: #F1F5F9; font-size: 13.5px;"

        def _make_divider() -> QFrame:
            return _AudioDivider()

        # --- Блок 1: Канал 1 (Для інших) ---
        ch1_hdr_row = QHBoxLayout()
        ch1_hdr = QLabel(tr("ui_374", "🎙️ Канал 1 — Для інших (Віртуальний мікрофон)"))
        ch1_hdr.setStyleSheet(section_hdr_style)
        ch1_hdr.setWordWrap(True)
        ch1_hdr.setMinimumWidth(0)
        ch1_hdr_row.addWidget(ch1_hdr, 1)
        ch1_hdr_row.addWidget(
            HelpButton(
                tr("ui_374", "Канал 1 — Для інших (Віртуальний мікрофон)"),
                tr(
                    "ui_375",
                    "Основний вивід голосу програми для співрозмовників у Discord, дзвінках або іграх.\n"
                    "Оберіть CABLE Input (VB-Audio Virtual Cable), щоб інші чули озвучку, або «Вимкнено (Off)».",
                ),
            )
        )
        grid.addLayout(ch1_hdr_row, 0, 0, 1, 2)

        ch1_dev_lbl = QLabel(tr("ui_376", "Пристрій для інших:"))
        ch1_dev_lbl.setToolTip(tr("ui_377", "Пристрій, у який програма передає озвучку для інших людей (зазвичай CABLE Input)"))
        grid.addWidget(ch1_dev_lbl, 1, 0)
        self.primary_dev_combo = QComboBox()
        self.primary_dev_combo.setMinimumWidth(0)
        self.primary_dev_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.primary_dev_combo.setMinimumContentsLength(10)
        self.primary_dev_combo.setToolTip(tr("ui_378", "Оберіть CABLE Input (VB-Audio Virtual Cable), щоб звук ішов у віртуальний мікрофон, або Off"))
        self.primary_dev_combo.currentIndexChanged.connect(self._on_audio_devices_changed)
        grid.addWidget(self.primary_dev_combo, 1, 1)

        ch1_vol_lbl = QLabel(tr("ui_379", "Гучність для інших (%):"))
        grid.addWidget(ch1_vol_lbl, 2, 0)
        self.prim_vol_slider = self._make_slider_row(
            grid,
            2,
            1,
            0,
            200,
            int(config.get("primary_volume", 100)),
            " %",
            lambda: self._on_audio_volume_changed("primary_volume", self.prim_vol_slider.value()),
        )

        grid.addWidget(_make_divider(), 3, 0, 1, 2)

        # --- Блок 2: Канал 2 (Для себе) ---
        self.chk_secondary = WrappingCheckBox(tr("ui_382", "🎧 Канал 2 — Також слухати озвучку у своїх навушниках / колонках"))
        self.chk_secondary.setStyleSheet(section_hdr_style)
        self.chk_secondary.setChecked(bool(config.get("secondary_enabled", True)))
        self.chk_secondary.toggled.connect(self._on_audio_devices_changed)
        grid.addWidget(self.chk_secondary, 4, 0, 1, 2)

        ch2_dev_lbl = QLabel(tr("ui_384", "Ваші навушники або колонки:"))
        grid.addWidget(ch2_dev_lbl, 5, 0)
        self.secondary_dev_combo = QComboBox()
        self.secondary_dev_combo.setMinimumWidth(0)
        self.secondary_dev_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.secondary_dev_combo.setMinimumContentsLength(10)
        self.secondary_dev_combo.currentIndexChanged.connect(self._on_audio_devices_changed)
        grid.addWidget(self.secondary_dev_combo, 5, 1)

        ch2_vol_lbl = QLabel(tr("ui_387", "Гучність для себе (%):"))
        grid.addWidget(ch2_vol_lbl, 6, 0)
        self.sec_vol_slider = self._make_slider_row(
            grid,
            6,
            1,
            0,
            200,
            int(config.get("secondary_volume", 85)),
            " %",
            lambda: self._on_audio_volume_changed("secondary_volume", self.sec_vol_slider.value()),
        )

        grid.addWidget(_make_divider(), 7, 0, 1, 2)

        # --- )Блок 3: Мікшування фізичного мікрофона ---
        mic_hdr = QHBoxLayout()
        mic_hdr.setSpacing(6)
        self.chk_mic_passthrough = WrappingCheckBox(tr("ui_390", "🎤 Мікшувати мій мікрофон у Канал 1 (для Discord / ігор)"))
        self.chk_mic_passthrough.setStyleSheet(section_hdr_style)
        self.chk_mic_passthrough.setChecked(bool(config.get("mic_passthrough_enabled", False)))
        self.chk_mic_passthrough.toggled.connect(self._on_audio_devices_changed)
        mic_hdr.addWidget(self.chk_mic_passthrough)
        mic_hdr.addWidget(
            HelpButton(
                tr("ui_392", "Навіщо мікшувати свій мікрофон у Канал 1?"),
                tr(
                    "ui_393",
                    "<b>Коли це потрібно?</b><br>"
                    "Коли у Discord чи грі вибрано мікрофон <code>CABLE Output</code>, співрозмовники за замовчуванням чують лише голос програми.<br><br>"
                    "• <b>Коли увімкнено:</b> програма в реальному часі додає до каналу ще й ваш <b>справжній голос із фізичного мікрофона</b>.<br>"
                    "• У результаті інші чують <b>і вас, і TTS-озвучку одночасно</b> через один мікрофон.<br><br>"
                    "<i>Якщо ви взагалі не говорите у фізичний мікрофон — залишайте вимкненим.</i>",
                ),
            )
        )
        mic_hdr.addStretch(1)
        grid.addLayout(mic_hdr, 8, 0, 1, 2)

        mic_dev_lbl = QLabel(tr("ui_394", "Ваш мікрофон:"))
        grid.addWidget(mic_dev_lbl, 9, 0)
        self.mic_dev_combo = QComboBox()
        self.mic_dev_combo.setMinimumWidth(0)
        self.mic_dev_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mic_dev_combo.setMinimumContentsLength(10)
        self.mic_dev_combo.currentIndexChanged.connect(self._on_audio_devices_changed)
        grid.addWidget(self.mic_dev_combo, 9, 1)

        mic_vol_lbl = QLabel(tr("ui_397", "Гучність мікрофона (%):"))
        grid.addWidget(mic_vol_lbl, 10, 0)
        self.mic_vol_slider = self._make_slider_row(
            grid,
            10,
            1,
            0,
            200,
            int(config.get("mic_passthrough_volume", 100)),
            " %",
            lambda: self._on_audio_volume_changed("mic_passthrough_volume", self.mic_vol_slider.value()),
        )

        grid.addWidget(_make_divider(), 11, 0, 1, 2)

        sound_row = QHBoxLayout()
        sound_row.setContentsMargins(0, 0, 0, 0)
        sound_row.setSpacing(18)

        self.chk_sound_feedback = WrappingCheckBox(
            tr("ui_295", "Звуковий сигнал при початку набору тексту")
        )
        self.chk_sound_feedback.setToolTip(
            tr("ui_296", "Вмикає або вимикає сигнал у навушниках на початку набору тексту")
        )
        self.chk_sound_feedback.setChecked(bool(config.get("sound_feedback", True)))
        sound_row.addWidget(self.chk_sound_feedback)

        self.chk_cancel_sound = WrappingCheckBox(
            tr("input.cancel_sound_chk", "Звуковий сигнал при скасуванні вводу")
        )
        self.chk_cancel_sound.setToolTip(
            tr("input.cancel_sound_tooltip", "Вмикає або вимикає сигнал у навушниках при скасуванні або виході з режиму набору (Esc або повторне натискання хоткею)")
        )
        self.chk_cancel_sound.setChecked(bool(config.get("cancel_sound_enabled", True)))
        sound_row.addWidget(self.chk_cancel_sound)
        sound_row.addStretch(1)
        grid.addLayout(sound_row, 12, 0, 1, 2)

        fb_vol_row = QWidget()
        fb_grid = QGridLayout(fb_vol_row)
        fb_grid.setContentsMargins(0, 2, 0, 0)
        fb_grid.setHorizontalSpacing(8)
        fb_grid.setColumnStretch(1, 1)
        fb_grid.addWidget(
            QLabel(tr("input.sound_feedback_volume_lbl", "Гучність звукових сигналів (початок / скасування):")),
            0,
            0,
        )
        self.sld_feedback_vol = self._make_slider_row(
            fb_grid,
            0,
            1,
            0,
            200,
            int(config.get("sound_feedback_volume", 100)),
            "%",
            lambda: config.set("sound_feedback_volume", int(self.sld_feedback_vol.value())),
        )
        btn_test_beep = QPushButton("▶")
        btn_test_beep.setFixedSize(28, 26)
        btn_test_beep.setStyleSheet("padding: 0px; font-size: 12px;")
        btn_test_beep.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_test_beep.setToolTip(tr("input.sound_feedback_test_tip", "Перевірити гучність звукового сигналу"))
        btn_test_beep.clicked.connect(
            lambda: audio_router.play_feedback_beep("start" if config.get("sound_feedback", True) else "cancel")
        )
        fb_grid.addWidget(btn_test_beep, 0, 2)
        grid.addWidget(fb_vol_row, 13, 0, 1, 2)

        def _sync_feedback_vol_row() -> None:
            fb_vol_row.setEnabled(self.chk_sound_feedback.isChecked() or self.chk_cancel_sound.isChecked())

        self.chk_sound_feedback.toggled.connect(lambda v: (config.set("sound_feedback", v), _sync_feedback_vol_row()))
        self.chk_cancel_sound.toggled.connect(lambda v: (config.set("cancel_sound_enabled", v), _sync_feedback_vol_row()))
        _sync_feedback_vol_row()

        out_lay.addLayout(grid)
        lay.addWidget(out_card)

        # Optional network output (collapsed by default).
        from core.vban import VbanHealthMonitor, send_test as send_vban_test

        if getattr(self, "_vban_health_monitor", None) is None:
            self._vban_health_monitor = VbanHealthMonitor(
                on_change=lambda st, rsn, dtl: self.vban_health_changed.emit(st, rsn, dtl),
            )
        vban_card = QFrame()
        vban_card.setProperty("class", "card")
        vban_lay = QVBoxLayout(vban_card)
        vban_lay.setContentsMargins(16, 10, 16, 10)
        vban_lay.setSpacing(0)
        vban_hdr_row = QHBoxLayout()
        vban_hdr_row.setContentsMargins(0, 0, 0, 0)
        self.vban_expand_btn = CollapsibleHeaderButton()
        self.vban_expand_btn.setCheckable(True)
        self.vban_expand_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.vban_expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vban_expand_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.vban_expand_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.vban_expand_btn.setText(tr("audio.vban.title", "Передача звуку на інший пристрій (VBAN)"))
        self.vban_expand_btn.setStyleSheet(
            "QToolButton { border: 0; background: transparent; color: #F1F5F9; "
            "font-size: 14px; font-weight: 700; padding: 4px; text-align: left; }"
            "QToolButton:hover { color: #A78BFA; }"
        )
        vban_hdr_row.addWidget(self.vban_expand_btn, 1)
        self.vban_health_badge = QLabel()
        self.vban_health_badge.setStyleSheet("font-size: 12px; color: #AAB4C8;")
        self.vban_health_badge.setVisible(False)
        vban_hdr_row.addWidget(self.vban_health_badge)
        vban_lay.addLayout(vban_hdr_row)
        self.vban_body = QWidget()
        self.vban_body.setMinimumWidth(0)
        vban_body_lay = QVBoxLayout(self.vban_body)
        vban_body_lay.setContentsMargins(0, 8, 0, 0)
        vban_body_lay.setSpacing(8)
        self.vban_enable_chk = WrappingCheckBox(tr("audio.vban.enable", "Надсилати голос через локальну мережу"))
        self.vban_enable_chk.setChecked(bool(config.get("vban_enabled", False)))
        vban_body_lay.addWidget(self.vban_enable_chk)
        vban_help = QLabel(tr("audio.vban.help", "На іншому пристрої потрібен VBAN-приймач. Обидва пристрої мають бути в одній Wi-Fi або локальній мережі."))
        vban_help.setWordWrap(True)
        vban_help.setMinimumWidth(0)
        vban_help.setStyleSheet("color: #AAB4C8;")
        vban_body_lay.addWidget(vban_help)
        vban_form = QGridLayout()
        vban_form.setColumnStretch(1, 1)
        vban_form.addWidget(QLabel(tr("audio.vban.address", "IP пристрою-приймача:")), 0, 0)
        self.vban_address_edit = QLineEdit(str(config.get("vban_address", "")))
        self.vban_address_edit.setMinimumWidth(0)
        self.vban_address_edit.setPlaceholderText("192.168.1.20")
        vban_form.addWidget(self.vban_address_edit, 0, 1)
        vban_form.addWidget(QLabel(tr("audio.vban.port", "Порт:")), 1, 0)
        self.vban_port_spin = QtSpinBox()
        self.vban_port_spin.setMinimumWidth(0)
        self.vban_port_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.vban_port_spin.setRange(1, 65535)
        self.vban_port_spin.setValue(int(config.get("vban_port", 6980) or 6980))
        vban_form.addWidget(self.vban_port_spin, 1, 1)
        vban_form.addWidget(QLabel(tr("audio.vban.stream", "Назва потоку:")), 2, 0)
        saved_vban_name = str(config.get("vban_stream_name", "SilentVoice") or "SilentVoice")
        self.vban_stream_edit = QLineEdit(saved_vban_name)
        self.vban_stream_edit.setMinimumWidth(0)
        self.vban_stream_edit.setMaxLength(16)
        vban_form.addWidget(self.vban_stream_edit, 2, 1)
        vban_form.addWidget(QLabel(tr("audio.vban.volume", "Гучність VBAN (%):")), 3, 0)
        self.vban_vol_slider = self._make_slider_row(
            vban_form, 3, 1, 0, 200, int(config.get("vban_volume", 100)), " %", lambda: None
        )
        vban_body_lay.addLayout(vban_form)
        vban_actions = WrappingRowLayout(h_spacing=8, v_spacing=6)
        self.vban_test_btn = QPushButton(tr("audio.vban.test", "Надіслати тестовий звук"))
        self.vban_stop_btn = QPushButton(tr("audio.vban.stop", "Зупинити тест"))
        self.vban_stop_btn.setVisible(False)
        self.vban_ping_btn = QPushButton(tr("audio.vban.ping", "Перевірити зв'язок"))
        self.vban_status_lbl = QLabel()
        self.vban_status_lbl.setWordWrap(True)
        self.vban_status_lbl.setMinimumWidth(0)
        vban_actions.addWidget(self.vban_test_btn)
        vban_actions.addWidget(self.vban_stop_btn)
        vban_actions.addWidget(self.vban_ping_btn)
        vban_body_lay.addLayout(vban_actions)
        vban_body_lay.addWidget(self.vban_status_lbl)
        self.vban_body.setVisible(False)
        vban_lay.addWidget(self.vban_body)

        def _apply_vban_health_ui(state: str, reason: str, detail: str) -> None:
            enabled = self.vban_enable_chk.isChecked() and bool(self.vban_address_edit.text().strip())
            if not enabled:
                self.vban_health_badge.setVisible(False)
                self.vban_health_badge.setText("")
                return
            self.vban_health_badge.setVisible(True)
            if state == "alive":
                text = (
                    tr("audio.vban.health_ok", "🟢 Приймач доступний ({detail})", detail=detail)
                    if detail
                    else tr("audio.vban.health_ok_simple", "🟢 Приймач доступний")
                )
                color = "#4ADE80"
            elif state == "failed" and reason == "local_socket":
                text = tr("audio.vban.health_local_port", "🟡 Порт 6980 зайнятий локально")
                color = "#FACC15"
            elif state == "failed":
                text = tr("audio.vban.health_fail", "🔴 Приймач не відповідає")
                color = "#F87171"
            else:
                text = tr("audio.vban.health_unknown", "⚪ Перевірка приймача...")
                color = "#AAB4C8"
            self.vban_health_badge.setText(text)
            self.vban_health_badge.setStyleSheet(f"font-size: 12px; color: {color};")

        self._reconnect_signal(self.vban_health_changed, "_slot_vban_health", _apply_vban_health_ui)

        def _sync_vban_health_monitor() -> None:
            enabled = self.vban_enable_chk.isChecked()
            address = self.vban_address_edit.text().strip()
            port = self.vban_port_spin.value()
            if enabled and address:
                try:
                    self._vban_health_monitor.set_target(address, port, interval_secs=15.0)
                    st, rsn, dtl = self._vban_health_monitor.state
                    _apply_vban_health_ui(st, rsn, dtl)
                except ValueError:
                    self._vban_health_monitor.set_target(None)
                    self.vban_health_badge.setVisible(False)
            else:
                self._vban_health_monitor.set_target(None)
                self.vban_health_badge.setVisible(False)

        def _toggle_vban_body(checked: bool) -> None:
            toggle_collapsible_widget(self.vban_expand_btn, self.vban_body, checked)
            if not checked and self._vban_test_stop_event is not None:
                self._vban_test_stop_event.set()
        self.vban_expand_btn.toggled.connect(_toggle_vban_body)

        def _save_vban_settings(*_args: Any) -> None:
            config.update({
                "vban_enabled": self.vban_enable_chk.isChecked(),
                "vban_address": self.vban_address_edit.text().strip(),
                "vban_port": self.vban_port_spin.value(),
                "vban_stream_name": self.vban_stream_edit.text().strip() or "SilentVoice",
                "vban_volume": self.vban_vol_slider.value(),
            })
            _sync_vban_health_monitor()
        self.vban_enable_chk.toggled.connect(_save_vban_settings)
        self.vban_address_edit.editingFinished.connect(_save_vban_settings)
        self.vban_port_spin.valueChanged.connect(_save_vban_settings)
        self.vban_stream_edit.editingFinished.connect(_save_vban_settings)
        self.vban_vol_slider.valueChanged.connect(
            lambda v: self._on_audio_volume_changed("vban_volume", int(v))
        )
        _sync_vban_health_monitor()

        prev_stop_ev = getattr(self, "_vban_test_stop_event", None)
        if prev_stop_ev is not None:
            prev_stop_ev.set()
        self._vban_test_stop_event: Optional[threading.Event] = None
        def _stop_vban_test() -> None:
            if self._vban_test_stop_event is not None:
                self._vban_test_stop_event.set()
                self.vban_stop_btn.setEnabled(False)
        self.vban_stop_btn.clicked.connect(_stop_vban_test)

        def _on_vban_test_finished(message: str) -> None:
            self.vban_status_lbl.setText(message)
            self.vban_test_btn.setEnabled(True)
            self.vban_stop_btn.setEnabled(True)
            self.vban_stop_btn.setVisible(False)
            self._vban_test_stop_event = None
            if self.vban_expand_btn.isChecked():
                sync_collapsible_parent_layout(self.vban_body)

        self._reconnect_signal(self.vban_test_finished, "_slot_vban_test", _on_vban_test_finished)

        def _send_vban_test() -> None:
            _save_vban_settings()
            address = self.vban_address_edit.text().strip()
            port = self.vban_port_spin.value()
            stream_name = self.vban_stream_edit.text().strip() or "SilentVoice"
            stop_event = threading.Event()
            self._vban_test_stop_event = stop_event
            self.vban_test_btn.setEnabled(False)
            self.vban_stop_btn.setEnabled(True)
            self.vban_stop_btn.setVisible(True)
            self.vban_status_lbl.setStyleSheet("")
            self.vban_status_lbl.setText(tr("audio.vban.sending", "Тестовий сигнал передається. Натисніть Connect у приймачі."))
            if self.vban_expand_btn.isChecked():
                sync_collapsible_parent_layout(self.vban_body)
            def _worker() -> None:
                try:
                    init_gain = max(0.0, min(2.0, float(config.get("vban_volume", 100)) / 100.0))
                    send_vban_test(
                        address,
                        port,
                        stream_name,
                        stop_event,
                        gain=init_gain,
                    )
                    message = tr("audio.vban.stopped", "Тест зупинено.")
                except Exception as exc:
                    message = tr("audio.vban.failed", "Не вдалося надіслати: {error}", error=str(exc))
                self._safe_emit(self.vban_test_finished, message)
            threading.Thread(target=_worker, daemon=True).start()
        self.vban_test_btn.clicked.connect(_send_vban_test)

        def _on_vban_ping_finished(message: str, color: str) -> None:
            self.vban_status_lbl.setText(message)
            self.vban_status_lbl.setStyleSheet(f"color: {color};" if color else "")
            self.vban_ping_btn.setEnabled(True)
            if self.vban_expand_btn.isChecked():
                sync_collapsible_parent_layout(self.vban_body)

        self._reconnect_signal(self.vban_ping_finished, "_slot_vban_ping", _on_vban_ping_finished)

        def _ping_vban() -> None:
            _save_vban_settings()
            address = self.vban_address_edit.text().strip()
            port = self.vban_port_spin.value()
            self.vban_ping_btn.setEnabled(False)
            self.vban_status_lbl.setStyleSheet("")
            self.vban_status_lbl.setText(tr("audio.vban.pinging", "Перевірка приймача..."))
            if self.vban_expand_btn.isChecked():
                sync_collapsible_parent_layout(self.vban_body)
            def _worker() -> None:
                try:
                    status, reply, err_detail = self._vban_health_monitor.probe_once_sync(address, port, timeout=1.0)
                    if status == "alive":
                        detail = (
                            f"{reply.application_name} {reply.version_str}".strip()
                            if reply is not None and reply.application_name
                            else f"{address}:{port}"
                        )
                        msg = tr("audio.vban.ping_ok", "Приймач відповів: {detail}", detail=detail)
                        col = "#4ADE80"
                    elif status == "local_socket":
                        msg = tr("audio.vban.ping_local_port", "Локальний UDP-порт 6980 зайнятий (можливо, приймач запущено на цьому ж ПК).")
                        col = "#FACC15"
                    else:
                        msg = tr("audio.vban.ping_fail", "Приймач не відповів на PING0 (перевірте IP, порт {port} та брандмауер).", port=port)
                        col = "#F87171"
                except Exception as exc:
                    msg = tr("audio.vban.failed", "Не вдалося надіслати: {error}", error=str(exc))
                    col = "#F87171"
                self._safe_emit(self.vban_ping_finished, msg, col)
            threading.Thread(target=_worker, daemon=True).start()
        self.vban_ping_btn.clicked.connect(_ping_vban)
        lay.addWidget(vban_card)

        # Системні налаштування
        sys_card = QFrame()
        sys_card.setProperty("class", "card")
        sys_lay = QVBoxLayout(sys_card)
        sys_lay.setContentsMargins(16, 12, 16, 12)
        sys_lay.setSpacing(8)

        sys_hdr = QHBoxLayout()
        sys_title = QLabel(tr("ui_400", "<b>⚙️ Робота програми у Windows:</b>"))
        sys_title.setProperty("class", "cardHeader")
        sys_hdr.addWidget(sys_title)
        sys_hdr.addWidget(
            HelpButton(
                tr("ui_401", "Робота у фоновому режимі та права Адміністратора"),
                tr(
                    "ui_402",
                    "<b>Дві важливі системні функції:</b><br><br>"
                    "• <b>Згортання в трей:</b> натискання <code>[✕]</code> не закриває програму, а ховає її біля годинника Windows — гарячі клавіші продовжують працювати.<br>"
                    "• <b>Права Адміністратора:</b> деякі ігри запускаються з підвищеними правами й блокують клавіші звичайних програм. Якщо набір не спрацьовує в грі — перезапустіть програму від імені Адміністратора кнопкою нижче.",
                ),
            )
        )
        sys_hdr.addStretch(1)
        sys_lay.addLayout(sys_hdr)

        ui_lang_row = QHBoxLayout()
        ui_lang_row.setSpacing(8)
        ui_lang_lbl = QLabel(tr("sys.ui_lang_label", "🌐 Мова інтерфейсу:"))
        ui_lang_lbl.setStyleSheet("color: #CBD5E1; font-size: 13px; font-weight: 600;")
        ui_lang_row.addWidget(ui_lang_lbl)

        self.ui_lang_combo = QComboBox()
        self.ui_lang_combo.setMinimumWidth(190)
        for loc_item in list_available_ui_languages():
            self.ui_lang_combo.addItem(loc_item["label"], loc_item["code"])
        cfg_ui_lang = str(config.get("ui_language", "") or "").strip().lower()
        effective_ui = cfg_ui_lang or get_ui_language()
        ui_idx = self.ui_lang_combo.findData(effective_ui)
        self.ui_lang_combo.setCurrentIndex(ui_idx if ui_idx >= 0 else 0)
        self.ui_lang_combo.currentIndexChanged.connect(self._on_ui_lang_changed)
        ui_lang_row.addWidget(self.ui_lang_combo)

        open_loc_btn = QPushButton(tr("sys.open_locales_btn", "📂 Папка перекладів"))
        open_loc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_loc_btn.clicked.connect(self._open_locales_folder)
        ui_lang_row.addWidget(open_loc_btn)
        ui_lang_row.addStretch(1)
        sys_lay.addLayout(ui_lang_row)

        self.chk_autostart = WrappingCheckBox(tr("ui_403", "Запускати автоматично при ввімкненні комп'ютера"))
        self.chk_autostart.setChecked(is_autostart_enabled())
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        sys_lay.addWidget(self.chk_autostart)

        self.chk_close_to_tray = WrappingCheckBox(tr("ui_404", "При закритті вікна [✕] залишати програму працювати біля годинника (у треї)"))
        self.chk_close_to_tray.setChecked(bool(config.get("minimize_to_tray_on_close", True)))
        self.chk_close_to_tray.toggled.connect(lambda v: config.set("minimize_to_tray_on_close", v))
        sys_lay.addWidget(self.chk_close_to_tray)

        self.chk_start_min = WrappingCheckBox(tr("ui_405", "При запуску одразу ховати вікно в трей"))
        self.chk_start_min.setChecked(bool(config.get("start_minimized", False)))
        self.chk_start_min.toggled.connect(lambda v: config.set("start_minimized", v))
        sys_lay.addWidget(self.chk_start_min)

        self.chk_run_as_admin = WrappingCheckBox(tr("ui_406", "Завжди запускати від імені Адміністратора (потрібно для деяких ігор)"))
        self.chk_run_as_admin.setChecked(bool(config.get("run_as_admin", True)))
        self.chk_run_as_admin.toggled.connect(self._on_run_as_admin_toggled)
        sys_lay.addWidget(self.chk_run_as_admin)

        admin_row = QHBoxLayout()
        admin_ok = is_running_as_admin()
        admin_lbl = QLabel(
            tr("ui_407", "✅ Запущено з правами Адміністратора")
            if admin_ok
            else tr("ui_408", "ℹ️ Якщо гарячі клавіші не спрацьовують у якійсь програмі — перезапустіть з правами Адміністратора:")
        )
        admin_lbl.setWordWrap(True)
        make_label_selectable(admin_lbl)
        admin_row.addWidget(admin_lbl, 1)

        if not admin_ok:
            admin_btn = QPushButton(tr("ui_409", "🛡️ Перезапустити як Адміністратор"))
            admin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            admin_btn.clicked.connect(self._on_restart_admin)
            admin_row.addWidget(admin_btn)
        sys_lay.addLayout(admin_row)

        diag_row = QHBoxLayout()
        export_diag_btn = QPushButton(tr("diag.export.btn", "🩺 Зберегти діагностику (.zip)"))
        export_diag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_diag_btn.setToolTip(
            tr(
                "diag.export.tooltip",
                "Збирає останні логи в безпечний .zip для баг-репорту (без config.json і API-ключів).",
            )
        )
        export_diag_btn.clicked.connect(self._export_diagnostics_zip)
        open_logs_btn = QPushButton(tr("diag.open_logs_btn", "📂 Папка логів"))
        open_logs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_logs_btn.clicked.connect(self._open_logs_folder)
        diag_row.addWidget(export_diag_btn)
        diag_row.addWidget(open_logs_btn)
        diag_row.addStretch(1)
        sys_lay.addLayout(diag_row)

        lay.addWidget(sys_card)

        transfer_card = QFrame()
        transfer_card.setProperty("class", "card")
        transfer_lay = QVBoxLayout(transfer_card)
        transfer_lay.setContentsMargins(16, 12, 16, 12)
        transfer_lay.setSpacing(8)
        transfer_title = QLabel(tr("transfer.section.title", "📦 Перенесення налаштувань"))
        transfer_title.setProperty("class", "cardHeader")
        transfer_lay.addWidget(transfer_title)
        transfer_desc = QLabel(tr(
            "transfer.section.description",
            "Створи профіль, щоб перенести вибрані налаштування на інший комп’ютер або відновити їх із резервної копії.",
        ))
        transfer_desc.setWordWrap(True)
        transfer_desc.setMinimumWidth(0)
        transfer_lay.addWidget(transfer_desc)
        transfer_buttons = QHBoxLayout()
        export_settings_btn = QPushButton(tr("transfer.export.open", "📤 Експортувати налаштування"))
        export_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        export_settings_btn.clicked.connect(self._export_settings_profile)
        import_settings_btn = QPushButton(tr("transfer.import.open", "📥 Імпортувати налаштування"))
        import_settings_btn.setProperty("class", "primaryBtn")
        import_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        import_settings_btn.clicked.connect(self._import_settings_profile)
        transfer_buttons.addWidget(export_settings_btn)
        transfer_buttons.addWidget(import_settings_btn)
        transfer_buttons.addStretch(1)
        transfer_lay.addLayout(transfer_buttons)
        lay.addWidget(transfer_card)

        from core.updater import APP_VERSION

        update_card = QFrame()
        update_card.setProperty("class", "card")
        update_lay = QVBoxLayout(update_card)
        update_lay.setContentsMargins(16, 12, 16, 12)
        update_lay.setSpacing(8)

        update_top = QHBoxLayout()
        update_title = QLabel(tr("update.section.title", "🔄 Оновлення програми"))
        update_title.setProperty("class", "cardHeader")
        update_top.addWidget(update_title)
        update_top.addStretch(1)
        ver_badge = QLabel(tr("update.current_version", "Поточна версія: <b>v{version}</b>", version=APP_VERSION))
        ver_badge.setStyleSheet("color: #A5B4FC; font-size: 12.5px;")
        update_top.addWidget(ver_badge)
        update_lay.addLayout(update_top)

        update_row = QHBoxLayout()
        self.chk_auto_updates = WrappingCheckBox(
            tr("update.auto_check", "Автоматично перевіряти наявність оновлень при запуску")
        )
        self.chk_auto_updates.setChecked(bool(config.get("auto_check_updates", True)))
        self.chk_auto_updates.toggled.connect(lambda v: config.set("auto_check_updates", bool(v)))
        update_row.addWidget(self.chk_auto_updates, 1)

        check_upd_btn = QPushButton(tr("update.check_btn", "🔄 Перевірити оновлення"))
        check_upd_btn.setProperty("class", "primaryBtn")
        check_upd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        check_upd_btn.clicked.connect(lambda: self._open_update_dialog())
        update_row.addWidget(check_upd_btn)
        update_lay.addLayout(update_row)
        lay.addWidget(update_card)

        credits_card = QFrame()
        credits_card.setProperty("class", "cardHighlight")
        credits_lay = QVBoxLayout(credits_card)
        credits_lay.setContentsMargins(16, 13, 16, 13)
        credits_lay.setSpacing(10)

        credits_title = QLabel(tr("audio.credits.title", "✨ Створення та тестування"))
        credits_title.setProperty("class", "cardHeader")
        credits_lay.addWidget(credits_title)

        credit_pill_style = (
            "background-color: #202638; color: #EEF2FF; border: 1px solid #5B6396; "
            "border-radius: 9px; padding: 8px 13px; font-size: 13.5px;"
        )

        def _get_question_cursor() -> QCursor:
            cached = getattr(self, "_question_mark_cursor", None)
            if isinstance(cached, QCursor):
                return cached
            size = 44
            pm = QPixmap(size, size)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            q_font = QFont("Segoe UI", 28, QFont.Weight.Black)
            q_path = QPainterPath()
            q_path.addText(0.0, 0.0, q_font, "?")
            br = q_path.boundingRect()
            q_path.translate((size - br.width()) * 0.5 - br.left(), (size - br.height()) * 0.5 - br.top())
            painter.setPen(QPen(QColor("#0B1020"), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawPath(q_path)
            painter.end()
            cur = QCursor(pm, size // 2, size // 2)
            self._question_mark_cursor = cur
            return cur

        def _make_credit_pill(prefix: str, nick: str, href: str, slot_name: str) -> QLabel:
            class _CreditPillLabel(QLabel):
                def __init__(self, text: str, pfx_html: str) -> None:
                    super().__init__(text)
                    self._pfx_html = pfx_html
                    self._link_fired = False
                    self._link_hovered = False
                    self._nick_bounds: Optional[Tuple[float, float]] = None
                    self.setMouseTracking(True)

                def _measure_nick_x(self) -> Tuple[float, float]:
                    if self._nick_bounds is None:
                        self.ensurePolished()
                        d_pfx = QTextDocument()
                        d_pfx.setDefaultFont(self.font())
                        d_pfx.setDocumentMargin(0)
                        d_pfx.setHtml(self._pfx_html)
                        d_full = QTextDocument()
                        d_full.setDefaultFont(self.font())
                        d_full.setDocumentMargin(0)
                        d_full.setHtml(self.text())
                        self._nick_bounds = (float(d_pfx.idealWidth()), float(d_full.idealWidth()))
                    return self._nick_bounds

                def _nick_hot_rect(self) -> QRect:
                    pfx_w, full_w = self._measure_nick_x()
                    cr = self.contentsRect()
                    left = int(round(cr.left() + pfx_w - 6.0))
                    right = min(self.width(), int(round(cr.left() + full_w + 6.0)))
                    top = max(0, cr.top() - 4)
                    bottom = min(self.height(), cr.bottom() + 4)
                    return QRect(left, top, max(1, right - left), max(1, bottom - top))

                def _update_hover_cursor(self, pos: Optional[QPoint] = None) -> None:
                    in_zone = self._link_hovered or (pos is not None and self._nick_hot_rect().contains(pos))
                    self.setCursor(_get_question_cursor() if in_zone else Qt.CursorShape.ArrowCursor)

                def enterEvent(self, event) -> None:
                    super().enterEvent(event)
                    pos = event.position().toPoint() if hasattr(event, "position") else None
                    self._update_hover_cursor(pos)

                def mouseMoveEvent(self, event) -> None:
                    super().mouseMoveEvent(event)
                    self._update_hover_cursor(event.position().toPoint())

                def leaveEvent(self, event) -> None:
                    self._link_hovered = False
                    super().leaveEvent(event)
                    self.setCursor(Qt.CursorShape.ArrowCursor)

                def mouseReleaseEvent(self, event) -> None:
                    self._link_fired = False
                    super().mouseReleaseEvent(event)
                    if (
                        not self._link_fired
                        and event.button() == Qt.MouseButton.LeftButton
                        and self._nick_hot_rect().contains(event.position().toPoint())
                    ):
                        getattr(main_win, slot_name)()

            main_win = self
            pfx_html = f"{prefix}: "
            lbl = _CreditPillLabel(
                f"{pfx_html}"
                f"<a href=\"{href}\" style=\"color: #EEF2FF; text-decoration: none;\"><b>{nick}</b></a>",
                pfx_html,
            )
            lbl.setStyleSheet(credit_pill_style)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse)
            lbl.setOpenExternalLinks(False)
            lbl.setFocusPolicy(Qt.FocusPolicy.NoFocus)

            def _on_link_hover(link: str, w: _CreditPillLabel = lbl) -> None:
                w._link_hovered = bool(link)
                pos = w.mapFromGlobal(QCursor.pos()) if w.underMouse() else None
                w._update_hover_cursor(pos)

            def _on_link_activate(_href: str = "", w: _CreditPillLabel = lbl) -> None:
                w._link_fired = True
                getattr(main_win, slot_name)()

            lbl.linkHovered.connect(_on_link_hover)
            lbl.linkActivated.connect(_on_link_activate)
            return lbl

        creator_lbl = _make_credit_pill(
            f"✍️ {tr('audio.credits.created_by', 'Створив')}",
            "Blaite",
            "blaite_easter_egg",
            "_open_blaite_easter_egg",
        )
        self._creator_credit_lbl = creator_lbl
        tester_lbl = _make_credit_pill(
            f"🧪 {tr('audio.credits.tested_by', 'Протестував')}",
            "DedProger",
            "dedproger_easter_egg",
            "_open_dedproger_easter_egg",
        )
        self._tester_credit_lbl = tester_lbl
        inspired_lbl = _make_credit_pill(
            f"💡 {tr('audio.credits.inspired_by', 'Надихнула на створення')}",
            "alexxa69419",
            "alexxa_easter_egg",
            "_open_alexxa_easter_egg",
        )
        self._inspired_credit_lbl = inspired_lbl
        credits_people = QWidget()
        credits_policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        credits_policy.setHeightForWidth(True)
        credits_people.setSizePolicy(credits_policy)
        credits_people_layout = CreditsFlowLayout(credits_people)
        credits_people_layout.setSpacing(10)
        credits_people_layout.addWidget(creator_lbl)
        credits_people_layout.addWidget(tester_lbl)
        credits_people_layout.addWidget(inspired_lbl)
        credits_lay.addWidget(credits_people)
        lay.addWidget(credits_card)

        lay.addStretch(1)
        scroll.setWidget(content)

        if hasattr(self, "audio_devices_probed") and not getattr(self, "_audio_probe_connected", False):
            self.audio_devices_probed.connect(self._on_audio_devices_probed)
            self._audio_probe_connected = True

        if QApplication.platformName() == "offscreen":
            self._last_core_audio_devices: Tuple[Tuple[str, ...], Tuple[str, ...]] = get_core_audio_active_all_device_names()
            self._populate_audio_devices()
        else:
            self._last_core_audio_devices = ((), ())
            QTimer.singleShot(25, self._start_audio_device_probe)
        if not hasattr(self, "_audio_dev_poll_timer"):
            self._audio_dev_poll_timer = QTimer(self)
            self._audio_dev_poll_timer.setInterval(2500)
            self._audio_dev_poll_timer.timeout.connect(self._poll_audio_device_changes)
            self._audio_dev_poll_timer.start()
        return scroll

    def _start_audio_device_probe(self, refresh_backend: bool = False) -> None:
        """Асинхронно збирає список аудіопристроїв і статус VB-Cable у фоновому потоці без фризу UI."""
        if getattr(self, "_quit_in_progress", False):
            return
        if getattr(self, "_audio_probe_busy", False):
            if refresh_backend:
                self._audio_probe_pending_refresh = True
            return
        self._audio_probe_busy = True

        def _worker() -> None:
            snapshot = None
            try:
                if refresh_backend:
                    audio_router.refresh_devices()
                live_devs = get_core_audio_active_all_device_names()
                vb_ok, vb_name = check_vbcable_installed()
                devices = get_output_devices()
                in_devices = get_input_devices()
                snapshot = (live_devs, vb_ok, vb_name, devices, in_devices)
            except Exception:
                snapshot = None
            if not getattr(self, "_quit_in_progress", False):
                self._safe_emit(self.audio_devices_probed, snapshot)

        threading.Thread(target=_worker, daemon=True, name="StartupAudioProbe").start()

    def _on_audio_devices_probed(self, snapshot: object) -> None:
        self._audio_probe_busy = False
        pending_refresh = bool(getattr(self, "_audio_probe_pending_refresh", False))
        self._audio_probe_pending_refresh = False
        if isinstance(snapshot, tuple) and len(snapshot) == 5 and not getattr(self, "_quit_in_progress", False):
            self._populate_audio_devices(_preprobed=snapshot)
        if pending_refresh and not getattr(self, "_quit_in_progress", False):
            self._start_audio_device_probe(refresh_backend=True)

    def _poll_audio_device_changes(self) -> None:
        """Автоматично підхоплює підключення/відключення навушників і мікрофонів, коли відкрита вкладка звуку."""
        if not self.isVisible() or not hasattr(self, "pages") or self.pages.currentIndex() != 5:
            return
        if audio_router.is_playing:
            return
        live = get_core_audio_active_all_device_names()
        if (live[0] or live[1]) and live != getattr(self, "_last_core_audio_devices", ((), ())):
            self._last_core_audio_devices = live
            self._start_audio_device_probe(refresh_backend=True)

    def _populate_audio_devices(self, refresh_backend: bool = False, _preprobed: Optional[Any] = None) -> None:
        if isinstance(_preprobed, tuple) and len(_preprobed) == 5:
            live_devs, vb_ok, vb_name, devices, in_devices = _preprobed
        else:
            if refresh_backend:
                audio_router.refresh_devices()
            live_devs = get_core_audio_active_all_device_names()
            vb_ok, vb_name = check_vbcable_installed()
            devices = get_output_devices()
            in_devices = get_input_devices()
        if live_devs[0] or live_devs[1]:
            self._last_core_audio_devices = live_devs
        if hasattr(self, "install_vb_btn"):
            self.install_vb_btn.setVisible(not vb_ok)
        if vb_ok:
            self.vbcable_status_lbl.setText(tr("ui_f_020", "✅ Віртуальний мікрофон підключено ({vb_name})", vb_name=vb_name))
            self.vbcable_status_lbl.setStyleSheet("color: #34D399; font-weight: 700; font-size: 13px;")
        else:
            self.vbcable_status_lbl.setText(tr("ui_414", "⚠️ Віртуальний мікрофон (VB-Cable) ще не встановлено"))
            self.vbcable_status_lbl.setStyleSheet("color: #FBBF24; font-weight: 700; font-size: 13px;")

        cur_prim = str(config.get("primary_output_device", ""))
        cur_sec = str(config.get("secondary_output_device", ""))
        cur_mic = str(config.get("mic_passthrough_device", ""))

        self.primary_dev_combo.blockSignals(True)
        self.secondary_dev_combo.blockSignals(True)
        self.mic_dev_combo.blockSignals(True)
        self.primary_dev_combo.clear()
        self.secondary_dev_combo.clear()
        self.mic_dev_combo.clear()

        self.primary_dev_combo.addItem(tr("ui_415", "🔇 Вимкнено (Off)"), "__off__")
        self.secondary_dev_combo.addItem(tr("ui_417", "Стандартні навушники / колонки Windows"), "")

        prim_idx = 0
        sec_idx = 0
        cable_input_pos: Optional[int] = None
        cable_input_name = ""
        # У списку Каналу 1 піднімаємо CABLE Input на перше місце (одразу після «Вимкнено»),
        # щоб при наявності дублікатів на кшталт "Speakers (3- VB-Audio Virtual Cable)"
        # користувач і автовибір завжди бачили правильний CABLE Input першим.
        primary_devices = sorted(
            devices,
            key=lambda d: (0 if "cable input" in str(d["name"]).lower() else 1),
        )
        for pos, d in enumerate(primary_devices, start=1):
            d_name = str(d["name"])
            d_low = d_name.lower()
            self.primary_dev_combo.addItem(d_name, d_name)
            if cable_input_pos is None and "cable input" in d_low:
                cable_input_pos = pos
                cable_input_name = d_name
            if cur_prim and cur_prim != "__off__" and (
                d_low == cur_prim.lower()
                or ("cable input" in cur_prim.lower() and "cable input" in d_low)
            ):
                prim_idx = pos
        for pos, d in enumerate(devices, start=1):
            d_name = str(d["name"])
            self.secondary_dev_combo.addItem(d_name, d_name)
            if cur_sec and d_name.lower() == cur_sec.lower():
                sec_idx = pos

        # Якщо користувач щойно встановив VB-Cable — автоматично перемикаємо Канал 1
        # на CABLE Input, щойно пристрій з'явиться в системі.
        if getattr(self, "_auto_select_vbcable_on_appear", False) and cable_input_pos is not None:
            prim_idx = cable_input_pos
            config.set("primary_output_device", cable_input_name)
            self._auto_select_vbcable_on_appear = False
        # За замовчуванням обираємо CABLE Input (VB-Audio Virtual Cable);
        # якщо його немає або пристрій не знайдено — лишаємо «Вимкнено (Off)» (ніколи не стандартні динаміки).
        elif cur_prim != "__off__":
            if prim_idx == 0 and not cur_prim and cable_input_pos is not None:
                prim_idx = cable_input_pos
                config.set("primary_output_device", cable_input_name)
            elif prim_idx == 0:
                config.set("primary_output_device", "__off__")

        self.primary_dev_combo.setCurrentIndex(prim_idx)
        self.secondary_dev_combo.setCurrentIndex(sec_idx)

        self.mic_dev_combo.addItem(tr("ui_418", "Стандартний мікрофон Windows"), "")
        mic_idx = 0
        for m_pos, d in enumerate(in_devices, start=1):
            d_name = str(d["name"])
            self.mic_dev_combo.addItem(d_name, d_name)
            if cur_mic and d_name.lower() == cur_mic.lower():
                mic_idx = m_pos
        self.mic_dev_combo.setCurrentIndex(mic_idx)

        prim_is_off = self.primary_dev_combo.currentData() == "__off__"
        self.prim_vol_slider.setEnabled(not prim_is_off)
        mic_active_ui = self.chk_mic_passthrough.isChecked() and not prim_is_off
        self.mic_dev_combo.setEnabled(mic_active_ui)
        self.mic_vol_slider.setEnabled(mic_active_ui)

        self.primary_dev_combo.blockSignals(False)
        self.secondary_dev_combo.blockSignals(False)
        self.mic_dev_combo.blockSignals(False)
        audio_router.sync_mic_passthrough()

    def _on_audio_volume_changed(self, key: str, value: int) -> None:
        """Миттєво оновлює гучність у пам'яті для аудіопотоків без фризів диска й PortAudio."""
        config.set(key, max(0, min(200, int(value))), auto_save=False)
        config.schedule_save(0.22)

    def _on_audio_devices_changed(self) -> None:
        prim_val = str(self.primary_dev_combo.currentData() or "__off__")
        prim_is_off = prim_val == "__off__"
        self.prim_vol_slider.setEnabled(not prim_is_off)
        mic_active_ui = self.chk_mic_passthrough.isChecked() and not prim_is_off
        self.mic_dev_combo.setEnabled(mic_active_ui)
        self.mic_vol_slider.setEnabled(mic_active_ui)
        config.update({
            "primary_output_device": prim_val,
            "primary_volume": self.prim_vol_slider.value(),
            "secondary_enabled": self.chk_secondary.isChecked(),
            "secondary_output_device": self.secondary_dev_combo.currentData() or "",
            "secondary_volume": self.sec_vol_slider.value(),
            "mic_passthrough_enabled": self.chk_mic_passthrough.isChecked(),
            "mic_passthrough_device": self.mic_dev_combo.currentData() or "",
            "mic_passthrough_volume": self.mic_vol_slider.value(),
        })
        audio_router.sync_mic_passthrough()

    def _on_install_vbcable(self) -> None:
        self.install_vb_btn.setEnabled(False)
        self.install_vb_btn.setText(tr("ui_173", "⏳ Завантаження..."))

        def _cb(pct: int, msg: str):
            _ = msg
            if not getattr(self, "_quit_in_progress", False):
                self._safe_emit(self.vbcable_progress, int(pct))

        def _work():
            from core.audio_router import download_and_install_vbcable

            ok, msg = download_and_install_vbcable(_cb)
            if not getattr(self, "_quit_in_progress", False):
                self._safe_emit(self.vbcable_finished, bool(ok), str(msg))

        threading.Thread(target=_work, daemon=True).start()

    def _on_vbcable_done(self, ok: bool, msg: str) -> None:
        self.install_vb_btn.setEnabled(True)
        self.install_vb_btn.setText(tr("ui_370", "⬇️ Встановити віртуальний мікрофон"))
        if ok and str(config.get("primary_output_device", "")).strip() in ("", "__off__"):
            self._auto_select_vbcable_on_appear = True
        self._populate_audio_devices(refresh_backend=True)
        can_popup = getattr(self, "_is_foreground_for_popups", None)
        show_popup = bool(can_popup()) if callable(can_popup) else True
        if ok:
            if hasattr(self, "live_status_label"):
                self.live_status_label.setToolTip("")
            if show_popup:
                QMessageBox.information(self, tr("ui_419", "Віртуальний мікрофон VB-Cable"), msg)
        else:
            clean_msg = str(msg or "").strip()
            if hasattr(self, "live_status_label"):
                self.live_status_label.setText(f"⚠️ {clean_msg[:55]}")
                self.live_status_label.setToolTip(clean_msg)
            if hasattr(self, "chk_download_bypass"):
                self.chk_download_bypass.setChecked(bool(config.get("use_download_bypass", True)))
            notifier = getattr(self, "notify_error_or_defer", None)
            if callable(notifier):
                notifier(clean_msg or msg, tr("ui_420", "Помилка встановлення VB-Cable"))
            elif show_popup:
                from ui.dialogs import ErrorPopupDialog

                ErrorPopupDialog(msg, tr("ui_420", "Помилка встановлення VB-Cable"), self).exec()

    def _open_proxy_settings_dialog(self) -> None:
        from ui.dialogs import ProxySettingsDialog

        dlg = ProxySettingsDialog(self)
        if dlg.exec() == ProxySettingsDialog.DialogCode.Accepted:
            if hasattr(self, "chk_download_bypass"):
                self.chk_download_bypass.setChecked(bool(config.get("use_download_bypass", True)))

    def _create_socks5_bar(self) -> QFrame:
        """Компактний непомітний рядок для увімкнення SOCKS5-проксі та відображення статусу."""
        bar = QFrame()
        bar.setStyleSheet(
            "QFrame { background-color: rgba(30, 35, 52, 0.45); border: 1px solid #2D344C; border-radius: 8px; }"
        )
        top_row = QHBoxLayout(bar)
        top_row.setContentsMargins(10, 4, 10, 4)
        top_row.setSpacing(8)

        enabled = bool(config.get("use_socks5_proxy", False))
        chk = QCheckBox(tr("ui_421", "Використовувати SOCKS5"))
        chk.setChecked(enabled)
        chk.setToolTip(
            tr("ui_422", "Увімкніть, якщо OpenAI, Gemini або ElevenLabs недоступні у вашому регіоні.\n"
            "Програма направить запити через локальний мережевий сервіс або вказаний SOCKS5-проксі.")
        )
        chk.setStyleSheet("font-weight: 500; font-size: 12px; color: #CBD5E1; border: none; background: transparent;")
        top_row.addWidget(chk)
        self._socks5_checkboxes.append(chk)

        chk.toggled.connect(self._on_socks5_toggled)

        init_status = tr("ui_429", "🟡 Пошук проксі...") if enabled else ""
        status_lbl = ElidedLabel(init_status)
        status_lbl.setToolTip(init_status)
        status_lbl.setStyleSheet(
            "color: #FBBF24; font-size: 11.5px; font-weight: 600; border: none; background: transparent;"
            if enabled
            else "color: #94A3B8; font-size: 11.5px; border: none; background: transparent;"
        )
        top_row.addWidget(status_lbl, 1)
        self._socks5_status_labels.append(status_lbl)

        top_row.addWidget(
            HelpButton(
                tr("ui_427", "Що таке SOCKS5 і коли він потрібен?"),
                tr("ui_428", "<b>Коли це потрібно?</b><br>"
                "Якщо онлайн-сервіси OpenAI, Gemini, ElevenLabs чи Fish Audio недоступні у вашому регіоні.<br><br>"
                "• <b>Якщо системне мережеве підключення вже налаштоване</b>, ця опція може бути не потрібна.<br><br>"
                "• <b>Використовуєте V2Ray / v2rayN / Hiddify / Nekoray / Nekobox / Clash / Tor у режимі локального проксі?</b> Поставте галочку <b>«Використовувати SOCKS5»</b> і залиште адресу порожньою — програма спробує знайти порт автоматично.<br><br>"
                "• <b>Маєте окремий SOCKS5-сервер?</b> Поставте галочку та впишіть адресу (наприклад: <code>127.0.0.1:10808</code> або <code>логін:пароль@ip:port</code>).<br><br>"
                "<i>Якщо все працює напряму — просто не вмикайте цю опцію.</i>"),
            )
        )

        settings_btn = QPushButton()
        settings_btn.setFixedSize(30, 28)
        apply_emoji_button_icon(settings_btn, "⚙️", 16)
        settings_btn.setStyleSheet(
            "QPushButton { padding: 0px; border: 1px solid transparent; background: transparent; }"
            "QPushButton:hover { background-color: rgba(96, 165, 250, 0.16); border: 1px solid #52627D; border-radius: 6px; }"
            "QPushButton:pressed { background-color: rgba(96, 165, 250, 0.28); }"
        )
        settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        settings_btn.setToolTip(tr("ui_435", "Відкрити налаштування"))
        settings_btn.clicked.connect(self._open_socks5_settings_dialog)
        top_row.addWidget(settings_btn)

        return bar

    def _open_socks5_settings_dialog(self) -> None:
        from ui.dialogs import Socks5SettingsDialog

        dlg = Socks5SettingsDialog(self)
        dlg.socks5_saved.connect(self._on_socks5_settings_saved)
        dlg.exec()

    def _on_socks5_settings_saved(self) -> None:
        if bool(config.get("use_socks5_proxy", False)):
            self._start_socks5_probe()

    def _set_socks5_status_ui(self, text: str, color: str) -> None:
        for lbl in self._socks5_status_labels:
            lbl.setText(text)
            lbl.setToolTip(text)
            lbl.setStyleSheet(f"color: {color}; font-size: 11.5px; font-weight: 600; border: none; background: transparent;")

    def _sync_socks5_url_value(self, raw_text: Optional[str]) -> None:
        if raw_text is None:
            return
        val = raw_text.strip()
        if str(config.get("socks5_proxy_url", "")) != val:
            from core.proxy_helper import invalidate_socks5_cache

            config.set("socks5_proxy_url", val)
            invalidate_socks5_cache()

    def _on_socks5_toggled(self, checked: bool, raw_url: Optional[str] = None) -> None:
        if raw_url is not None:
            self._sync_socks5_url_value(raw_url)
        config.set("use_socks5_proxy", bool(checked))
        for chk in self._socks5_checkboxes:
            if chk.isChecked() != checked:
                chk.blockSignals(True)
                chk.setChecked(checked)
                chk.blockSignals(False)
        if not checked:
            self._set_socks5_status_ui("", "#94A3B8")
            return
        self._start_socks5_probe()

    def _on_socks5_refresh_clicked(self, raw_url: Optional[str] = None) -> None:
        from core.proxy_helper import invalidate_socks5_cache

        self._sync_socks5_url_value(raw_url)
        invalidate_socks5_cache()
        if not bool(config.get("use_socks5_proxy", False)):
            self._on_socks5_toggled(True, raw_url)
        else:
            self._start_socks5_probe()

    def _start_socks5_probe(self) -> None:
        self._set_socks5_status_ui(tr("ui_431", "🟡 Пошук / перевірка проксі..."), "#FBBF24")
        threading.Thread(target=self._socks5_probe_worker, daemon=True).start()

    def _socks5_probe_worker(self) -> None:
        from core.proxy_helper import ensure_socks5_proxy_ready

        ok, msg = ensure_socks5_proxy_ready()
        self._safe_emit(self.socks5_status_changed, ok, msg)

    def _on_socks5_probe_done(self, ok: bool, msg: str) -> None:
        if bool(getattr(self, "_silero_socks5_settings_pending", False)):
            self._silero_socks5_settings_pending = False
            if not ok and bool(config.get("use_socks5_proxy", False)):
                self._open_socks5_settings_dialog()
        if not bool(config.get("use_socks5_proxy", False)):
            self._set_socks5_status_ui(tr("ui_430", "Статус: вимкнено"), "#94A3B8")
            return
        if ok:
            self._set_socks5_status_ui(f"🟢 {msg}", "#4ADE80")
        else:
            self._set_socks5_status_ui(f"🔴 {msg}", "#F87171")

    def _on_autostart_toggled(self, checked: bool) -> None:
        config.set("autostart_windows", checked)
        set_windows_autostart(checked)

    def _on_run_as_admin_toggled(self, checked: bool) -> None:
        config.set("run_as_admin", checked)
        if checked and not is_running_as_admin():
            reply = QMessageBox.question(
                self,
                tr("ui_432", "Права Адміністратора"),
                tr("ui_433", "Перезапустити програму з правами Адміністратора прямо зараз?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._on_restart_admin()

    def _on_restart_admin(self) -> None:
        app = QApplication.instance()
        rel = app.property("_release_instance_lock") if app is not None else None
        if callable(rel):
            try:
                rel()
            except Exception:
                pass
        if restart_as_admin():
            self.force_quit_app()

    def _show_easter_egg_dialog(self, key: str, dialog_cls: Any) -> Any:
        """Відкриває вікно пасхалки немодально, щоб не блокувати головне вікно."""
        dialogs = getattr(self, "_easter_egg_dialogs", None)
        if dialogs is None:
            dialogs = {}
            self._easter_egg_dialogs = dialogs

        existing = dialogs.get(key)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return existing
            except RuntimeError:
                dialogs.pop(key, None)

        dlg = dialog_cls(None)
        dlg.setModal(False)
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        try:
            center_pt = self.frameGeometry().center()
            dlg.move(center_pt.x() - dlg.width() // 2, center_pt.y() - dlg.height() // 2)
        except Exception:
            pass
        dialogs[key] = dlg

        def _cleanup(*_args) -> None:
            if dialogs.get(key) is dlg:
                dialogs.pop(key, None)

        dlg.finished.connect(_cleanup)
        dlg.destroyed.connect(_cleanup)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg

    def _open_blaite_easter_egg(self) -> None:
        """Відкриває анімацію при натисканні на нік Blaite."""
        from core.fx.wing_shader import BlaiteEasterEggDialog

        self._show_easter_egg_dialog("blaite", BlaiteEasterEggDialog)

    def _open_dedproger_easter_egg(self) -> None:
        """Відкриває анімацію при натисканні на нік DedProger."""
        from ui.effects.horizon_view import DedProgerEasterEggDialog

        self._show_easter_egg_dialog("dedproger", DedProgerEasterEggDialog)

    def _open_alexxa_easter_egg(self) -> None:
        """Відкриває анімацію при натисканні на нік alexxa69419."""
        from ui.theme_canvas import AlexxaEasterEggDialog

        self._show_easter_egg_dialog("alexxa", AlexxaEasterEggDialog)

    def _open_update_dialog(self, initial_release: Optional[Any] = None) -> None:
        from ui.dialogs import AppUpdateDialog

        dlg = AppUpdateDialog(
            initial_release=initial_release,
            on_quit_for_install=self.force_quit_app,
            parent=self,
        )
        dlg.exec()

    def _auto_check_for_updates_on_startup(self) -> None:
        if not bool(config.get("auto_check_updates", True)):
            return
        from core.updater import check_for_updates, has_configured_update_sources

        if not has_configured_update_sources():
            return

        def _worker() -> None:
            try:
                rel, is_newer = check_for_updates(timeout=8.0)
                if is_newer and rel is not None:
                    self._safe_emit(self.startup_update_found, rel)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="StartupUpdateCheck").start()

    def _on_startup_update_found(self, release: object) -> None:
        if release is None:
            return
        if not self.isVisible() or self.isMinimized():
            self._pending_startup_update = release
            return
        self._open_update_dialog(initial_release=release)

    def _check_post_update_notice(self) -> None:
        target_ver = str(config.get("pending_update_target_version", "") or "").strip()
        if not target_ver:
            return
        config.set("pending_update_target_version", "")
        from core.updater import APP_VERSION, is_newer_version

        if is_newer_version(target_ver, APP_VERSION):
            return
        try:
            self.live_status_label.setText(
                tr("update.completed_status", "✅ Оновлено до версії v{version}", version=APP_VERSION)
            )
        except Exception:
            pass
        try:
            if getattr(self, "tray", None) is not None and self.tray.isVisible():
                self._tray_toast_kind = "update_done"
                self.tray.showMessage(
                    "SilentVoice TTS",
                    tr(
                        "update.completed_toast",
                        "Оновлення успішно завершено! Встановлено версію v{version}.",
                        version=APP_VERSION,
                    ),
                    QSystemTrayIcon.MessageIcon.Information,
                    6000,
                )
        except Exception:
            pass

    def _export_settings_profile(self) -> None:
        from core.settings_transfer import (
            CATEGORY_KEYS as TRANSFER_CATEGORIES,
            build_export as build_settings_export,
            write_export_file as write_settings_export,
        )
        from ui.dialogs import SettingsTransferDialog

        dialog = SettingsTransferDialog(list(TRANSFER_CATEGORIES), mode="export", parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        categories = dialog.selected_categories()
        include_api_keys = dialog.includes_api_keys()
        if not categories:
            QMessageBox.information(
                self,
                tr("transfer.export.title", "Експорт налаштувань"),
                tr("transfer.select_category", "Вибери хоча б один розділ."),
            )
            return
        if include_api_keys:
            answer = QMessageBox.warning(
                self,
                tr("transfer.api_keys.export_title", "Додати API-ключі до файлу?"),
                tr("transfer.api_keys.export_warning", "У файлі будуть API-ключі. Будь-хто, хто матиме доступ до файлу, зможе їх скопіювати та використовувати для доступу до ваших сервісів. Продовжити лише якщо довіряєш одержувачу?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("transfer.export.file_dialog_title", "Save settings profile"),
            "SilentVoice_settings.svprofile",
            tr("transfer.export.file_filter", "SilentVoice profile (*.svprofile);;ZIP archive (*.zip)"),
        )
        if not path:
            return
        try:
            payload = build_settings_export(config.data, categories, include_api_keys)
            write_settings_export(path, payload)
        except Exception as exc:
            QMessageBox.critical(self, tr("transfer.export.error_title", "Export failed"), str(exc))
            return
        QMessageBox.information(
            self,
            tr("transfer.export.success_title", "Export complete"),
            tr("transfer.export.success_message", "Settings profile saved to:\n{path}", path=path),
        )

    def _import_settings_profile(self) -> None:
        from core.settings_transfer import (
            CATEGORY_KEYS as TRANSFER_CATEGORIES,
            apply_import as apply_settings_import,
            read_import_file as read_settings_import,
        )

        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("transfer.import.file_dialog_title", "Open settings profile"),
            "",
            tr("transfer.import.file_filter", "SilentVoice profile (*.svprofile *.zip);;Older JSON file (*.json)"),
        )
        if not path:
            return
        try:
            payload = read_settings_import(path)
        except Exception as exc:
            QMessageBox.critical(self, tr("transfer.import.open_error_title", "Could not open file"), str(exc))
            return

        available = [key for key in TRANSFER_CATEGORIES if key in payload.get("categories", {})]
        has_api_keys = bool(payload.get("contains_api_keys", False))
        from ui.dialogs import SettingsTransferDialog

        dialog = SettingsTransferDialog(
            available,
            include_api_keys_available=has_api_keys,
            mode="import",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        categories = dialog.selected_categories()
        include_api_keys = dialog.includes_api_keys()
        if not categories and not include_api_keys:
            QMessageBox.information(
                self,
                tr("transfer.import.title", "Імпорт налаштувань"),
                tr("transfer.select_category", "Вибери хоча б один розділ."),
            )
            return
        names = [SettingsTransferDialog.category_label(key) for key in categories]
        if include_api_keys:
            names.append(tr("transfer.api_keys.short", "API-ключі"))
        answer = QMessageBox.question(
            self,
            tr("transfer.import.confirm_title", "Застосувати налаштування?"),
            tr("transfer.import.confirm_body", "Ці розділи буде замінено даними з файлу:\n\n{sections}\n\nІнші розділи залишаться без змін. Продовжити?", sections="\n".join(f"• {name}" for name in names)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if include_api_keys:
            answer = QMessageBox.warning(
                self,
                tr("transfer.api_keys.import_title", "Імпорт API-ключів"),
                tr("transfer.api_keys.import_warning", "Файл містить API-ключі. Після імпорту програма зможе використовувати їх для запитів до відповідних сервісів. Продовжити лише якщо довіряєш цьому файлу?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        try:
            applied = apply_settings_import(payload, categories, include_api_keys)
        except Exception as exc:
            QMessageBox.critical(self, tr("transfer.import.apply_error_title", "Could not apply settings"), str(exc))
            return
        if not applied:
            QMessageBox.information(
                self,
                tr("transfer.import.title", "Import settings"),
                tr("transfer.import.empty", "The file has no selected sections to import."),
            )
            return

        answer = QMessageBox.information(
            self,
            tr("transfer.import.done_title", "Settings imported"),
            tr("transfer.import.done_message", "The profile was saved. Restart SilentVoice to apply all imported settings, including voices, OBS, and keyboard shortcuts.\n\nRestart now?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._restart_after_settings_import()

    def _restart_after_settings_import(self) -> None:
        app = QApplication.instance()
        release_lock = app.property("_release_instance_lock") if app is not None else None
        if callable(release_lock):
            try:
                release_lock()
            except Exception:
                pass
        if getattr(sys, "frozen", False):
            command = [sys.executable, *sys.argv[1:]]
        else:
            command = [sys.executable, os.path.abspath(sys.argv[0]), *sys.argv[1:]]
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            subprocess.Popen(command, cwd=os.getcwd(), close_fds=True, creationflags=flags)
        except Exception as exc:
            QMessageBox.warning(self, tr("transfer.restart.error_title", "Could not restart"), str(exc))
            return
        self.force_quit_app()

    def _open_locales_folder(self) -> None:
        loc_dir = get_locales_dir()
        loc_dir.mkdir(parents=True, exist_ok=True)
        try:
            if not open_in_explorer(loc_dir, select_file=False, anchor_widget=self):
                raise RuntimeError("Could not open locales folder")
        except Exception as exc:
            QMessageBox.warning(self, tr("common.error", "Помилка"), str(exc))

    def _open_logs_folder(self) -> None:
        logs_dir = DATA_DIR / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        try:
            if not open_in_explorer(logs_dir, select_file=False, anchor_widget=self):
                raise RuntimeError("Could not open logs folder")
        except Exception as exc:
            QMessageBox.warning(self, tr("common.error", "Помилка"), str(exc))

    def _export_diagnostics_zip(self) -> None:
        from datetime import datetime
        from core.app_logger import build_diagnostics_zip
        from core.updater import APP_VERSION

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        default_name = str(DATA_DIR / f"SilentVoice_diagnostics_{stamp}.zip")
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("diag.export.dialog_title", "Зберегти діагностичний архів"),
            default_name,
            tr("diag.export.file_filter", "ZIP archive (*.zip)"),
        )
        if not path:
            return
        try:
            saved = build_diagnostics_zip(
                data_dir=DATA_DIR,
                crash_log_path=DATA_DIR / "crash.log",
                logs_dir=DATA_DIR / "logs",
                app_version=APP_VERSION,
                output_path=Path(path),
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                tr("diag.export.error_title", "Не вдалося зберегти діагностику"),
                str(exc),
            )
            return
        QMessageBox.information(
            self,
            tr("diag.export.success_title", "Діагностику збережено"),
            tr(
                "diag.export.success_message",
                "Безпечний архів логів збережено (без config.json і API-ключів):\n{path}",
                path=str(saved),
            ),
        )

    def _schedule_live_ui_language(self, new_lang: str) -> bool:
        """Зберігає поточний стан інтерфейсу і планує живу перебудову UI на новій мові."""
        self._ensure_all_deferred_ui_built()
        norm_lang = str(new_lang or "").strip().lower() or "uk"
        if norm_lang == get_ui_language():
            return False

        state = {
            "old_test_default": tr("ui_120", "Привіт! Тепер цей голос говоритиме замість мене."),
            "old_ready_status": tr("ui_113", "Система готова"),
            "old_disabled": tr("ui_442", "Вимкнено"),
            "test_text": self.test_voice_input.text() if hasattr(self, "test_voice_input") else "",
            "live_done": self.live_done_label.text() if hasattr(self, "live_done_label") else "",
            "live_status": self.live_status_label.text() if hasattr(self, "live_status_label") else "",
            "obs_url": self.obs_url_edit.text() if hasattr(self, "obs_url_edit") else "",
            "page_idx": self.pages.currentIndex() if hasattr(self, "pages") else 0,
            "tts_subtab": self.tts_tabs.currentIndex() if hasattr(self, "tts_tabs") else 0,
            "typing_active": bool(self.keyboard_hook.is_typing),
        }
        cur_w = self.pages.currentWidget() if hasattr(self, "pages") else None
        state["scroll_val"] = cur_w.verticalScrollBar().value() if isinstance(cur_w, QScrollArea) else 0

        set_ui_language(norm_lang)
        try:
            # Оновлюємо мову вже відкритої сторінки субтитрів OBS / попереднього перегляду в браузері
            obs_server.broadcast_style()
        except Exception:
            pass
        # Відкладаємо перебудову на наступний тік циклу подій, щоб поточний сигнал QComboBox коректно завершився
        QTimer.singleShot(0, lambda s=state: self._apply_ui_language_live(s))
        return True

    def _on_ui_lang_changed(self) -> None:
        raw_choice = self.ui_lang_combo.currentData()
        selected_lang = str(raw_choice or "").strip().lower()
        target_lang = selected_lang or "en"
        config.set("ui_language", target_lang)
        if target_lang == get_ui_language():
            return
        self._schedule_live_ui_language(target_lang)

    def _apply_ui_language_live(self, state: Dict[str, Any]) -> None:
        """Перебудовує інтерфейс на новій мові на льоту без перезапуску програми."""
        reg = getattr(self, "_sv_non_modal_dialogs", None)
        if isinstance(reg, dict) and reg:
            for dlg in list(reg.values()):
                try:
                    dlg.close()
                except Exception:
                    pass
            reg.clear()
        self.setUpdatesEnabled(False)
        try:
            for timer in list(self._api_debounce_timers.values()) + list(self._ai_debounce_timers.values()):
                timer.stop()
                timer.deleteLater()

            self._engine_cards_ui.clear()
            self._ffmpeg_ui_bars.clear()
            self._api_debounce_timers.clear()
            self._online_status_labels.clear()
            self._ai_debounce_timers.clear()
            self._ai_status_labels.clear()
            self._ai_model_combos.clear()
            self._ollama_model_buttons.clear()
            self._ollama_install_buttons.clear()
            self._ai_test_buttons.clear()
            self._ollama_download_widgets.clear()
            self._socks5_checkboxes.clear()
            self._socks5_status_labels.clear()
            self._primary_dsp_speed_slider = None
            self._primary_dsp_speed_label = None

            self.setWindowTitle(tr("ui_084", "SilentVoice — Озвучення тексту для спілкування на ПК"))
            self._build_ui()

            if hasattr(self, "tts_tabs"):
                sub_idx = int(state.get("tts_subtab", 0))
                if 0 <= sub_idx < self.tts_tabs.count():
                    self.tts_tabs.setCurrentIndex(sub_idx)

            page_idx = int(state.get("page_idx", 0))
            if hasattr(self, "pages") and 0 <= page_idx < self.pages.count():
                self.switch_page(page_idx)

            test_text = str(state.get("test_text", ""))
            if hasattr(self, "test_voice_input") and test_text and test_text not in self._all_default_test_phrases():
                self.test_voice_input.setText(test_text)

            live_done = str(state.get("live_done", "")).strip()
            if hasattr(self, "live_done_label") and live_done:
                self.live_done_label.setText(live_done)
                self.live_done_label.setVisible(not getattr(self, "_sidebar_compact", False))

            live_status = str(state.get("live_status", ""))
            if hasattr(self, "live_status_label") and live_status and live_status != state.get("old_ready_status", ""):
                self.live_status_label.setText(live_status)

            if hasattr(self, "obs_url_edit") and state.get("obs_url") == state.get("old_disabled"):
                self.obs_url_edit.setText(tr("ui_442", "Вимкнено"))

            self._update_typing_sidebar_btn(bool(state.get("typing_active", False)))
            self._refresh_status_banners()
            self._rebuild_tray_menu()
            self.overlay.retranslate_ui()
            self.fallback_window.retranslate_ui()
            if hasattr(self, "ocr_window"):
                self.ocr_window.retranslate_ui()
        finally:
            self.setUpdatesEnabled(True)

        scroll_val = int(state.get("scroll_val", 0))
        if scroll_val > 0 and hasattr(self, "pages"):
            def _restore_scroll() -> None:
                w = self.pages.currentWidget()
                if isinstance(w, QScrollArea):
                    w.verticalScrollBar().setValue(scroll_val)

            QTimer.singleShot(0, _restore_scroll)

        if bool(config.get("use_socks5_proxy", False)):
            self._start_socks5_probe()
