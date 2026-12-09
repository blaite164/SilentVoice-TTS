"""ui/main_window/obs_page.py — Сторінка налаштування OBS Browser Source і власних HTML/CSS/JS шаблонів субтитрів."""

from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox as QtSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr

from ui.dialogs import HelpButton, WrappingCheckBox, make_label_selectable, open_in_explorer

from ._compat import config, obs_server
from .styles import make_header_with_help
from .widgets import QComboBox


class ObsPageMixin:
    """Сторінка налаштування OBS Browser Source і власних HTML/CSS/JS шаблонів субтитрів."""

    def _build_page_obs(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("scrollContent")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(2, 2, 6, 6)
        lay.setSpacing(10)

        lay.addWidget(
            make_header_with_help(
                tr("ui_327", "🎬 Субтитри для OBS Studio"),
                tr("ui_328", "Для чого потрібен цей розділ?"),
                tr(
                    "ui_329",
                    "<b>Субтитри для глядачів на стрімі:</b><br>"
                    "Виводить озвучені фрази як красиві анімовані субтитри прямо поверх трансляції в <b>OBS Studio</b>.<br><br>"
                    "<b>Як додати за 3 кроки:</b><br>"
                    "1. Натисніть <b>«📋 Копіювати посилання для OBS»</b> нижче.<br>"
                    "2. В OBS додайте джерело <b>«Браузер» (Browser Source)</b> і вставте посилання.<br>"
                    "3. Вкажіть розмір <b>1200 × 200 px</b> (стандартні 800×600 занадто вузькі) і поставте рамку внизу сцени.<br><br>"
                    "<i>Якщо ви не користуєтесь OBS — цей розділ можна не чіпати.</i>",
                ),
            )
        )

        srv_card = QFrame()
        srv_card.setProperty("class", "cardHighlight")
        srv_lay = QVBoxLayout(srv_card)
        srv_lay.setContentsMargins(16, 12, 16, 12)
        srv_lay.setSpacing(10)

        r1 = QHBoxLayout()
        self.chk_obs_enabled = QCheckBox(tr("ui_330", "Увімкнути субтитри для OBS"))
        self.chk_obs_enabled.setChecked(bool(config.get("obs_enabled", True)))
        self.chk_obs_enabled.toggled.connect(self._on_obs_enabled_toggled)
        r1.addWidget(self.chk_obs_enabled)
        r1.addStretch(1)

        r1.addWidget(QLabel(tr("ui_331", "Порт:")))
        self.obs_port_spin = QtSpinBox()
        self.obs_port_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.obs_port_spin.setRange(1024, 65535)
        self.obs_port_spin.setValue(int(config.get("obs_port", 8765)))
        r1.addWidget(self.obs_port_spin)

        restart_srv_btn = QPushButton(tr("ui_332", "🔄 Оновити порт"))
        restart_srv_btn.clicked.connect(self._on_obs_restart_port)
        r1.addWidget(restart_srv_btn)
        srv_lay.addLayout(r1)

        r2 = QHBoxLayout()
        self.obs_url_edit = QLineEdit(obs_server.browser_source_url)
        self.obs_url_edit.setReadOnly(True)
        r2.addWidget(self.obs_url_edit, 1)

        copy_url_btn = QPushButton(tr("ui_333", "📋 Копіювати посилання для OBS"))
        copy_url_btn.setProperty("class", "primaryBtn")
        copy_url_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_url_btn.clicked.connect(self._copy_obs_url)
        r2.addWidget(copy_url_btn)

        open_browser_btn = QPushButton(tr("ui_334", "🌐 Перевірити в браузері"))
        open_browser_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_browser_btn.clicked.connect(self._open_obs_browser_preview)
        r2.addWidget(open_browser_btn)
        srv_lay.addLayout(r2)
        obs_size_hint = QLabel(
            tr(
                "obs.size_hint",
                "💡 Рекомендований розмір у налаштуваннях OBS (Браузер): 1200 × 200 px (ширина 1200, висота 200; стандартні 800×600 занадто вузькі та зависокі).",
            )
        )
        obs_size_hint.setWordWrap(True)
        obs_size_hint.setStyleSheet("color: #A5B4FC; font-size: 12px;")
        make_label_selectable(obs_size_hint)
        srv_lay.addWidget(obs_size_hint)
        lay.addWidget(srv_card)

        # Блок вибору шаблону OBS (вбудовані стилі або власний HTML/CSS)
        from core.obs_server import ensure_custom_obs_templates

        tpl_card = QFrame()
        tpl_card.setProperty("class", "card")
        tpl_lay = QVBoxLayout(tpl_card)
        tpl_lay.setContentsMargins(16, 12, 16, 12)
        tpl_lay.setSpacing(8)

        tpl_hdr = QLabel(tr("obs.tpl.title", "🧩 Шаблон субтитрів OBS (готовий або власний):"))
        tpl_hdr.setProperty("class", "cardHeader")
        tpl_lay.addWidget(tpl_hdr)

        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(8)
        tpl_row.addWidget(QLabel(tr("obs.tpl.mode_lbl", "Режим:")))
        self.obs_template_mode_combo = QComboBox()
        self.obs_template_mode_combo.currentIndexChanged.connect(self._on_obs_template_mode_changed)
        tpl_row.addWidget(self.obs_template_mode_combo, 1)

        self.obs_tpl_list_refresh_btn = QPushButton("↻")
        self.obs_tpl_list_refresh_btn.setFixedSize(32, 32)
        self.obs_tpl_list_refresh_btn.setStyleSheet("padding: 0px; font-size: 15px;")
        self.obs_tpl_list_refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_tpl_list_refresh_btn.setToolTip(tr("obs.tpl.refresh_list_tip", "Оновити список шаблонів із папки"))
        self.obs_tpl_list_refresh_btn.clicked.connect(self._refresh_obs_template_modes)
        tpl_row.addWidget(self.obs_tpl_list_refresh_btn)
        tpl_lay.addLayout(tpl_row)

        tpl_btns = QHBoxLayout()
        tpl_btns.setSpacing(8)
        self.obs_tpl_open_btn = QPushButton(tr("obs.tpl.open_dir", "📂 Відкрити папку шаблонів"))
        self.obs_tpl_open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_tpl_open_btn.clicked.connect(self._open_obs_templates_folder)
        tpl_btns.addWidget(self.obs_tpl_open_btn)

        self.obs_tpl_reload_btn = QPushButton(tr("obs.tpl.reload", "🔄 Оновити OBS"))
        self.obs_tpl_reload_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_tpl_reload_btn.clicked.connect(self._reload_obs_custom_template)
        tpl_btns.addWidget(self.obs_tpl_reload_btn)

        self.obs_tpl_reset_btn = QPushButton(tr("obs.tpl.reset", "↺ Скинути власний шаблон"))
        self.obs_tpl_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_tpl_reset_btn.clicked.connect(self._reset_obs_custom_template)
        tpl_btns.addWidget(self.obs_tpl_reset_btn)
        tpl_btns.addStretch(1)
        tpl_lay.addLayout(tpl_btns)

        self.obs_custom_hint_lbl = QLabel("")
        self.obs_custom_hint_lbl.setWordWrap(True)
        self.obs_custom_hint_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.obs_custom_hint_lbl.setProperty("class", "muted")
        make_label_selectable(self.obs_custom_hint_lbl)
        tpl_lay.addWidget(self.obs_custom_hint_lbl)
        self._refresh_obs_template_modes()
        lay.addWidget(tpl_card)

        st_card = QFrame()
        st_card.setProperty("class", "card")
        st_lay = QVBoxLayout(st_card)
        st_lay.setContentsMargins(16, 12, 16, 12)
        st_lay.setSpacing(10)

        top_st = QHBoxLayout()
        st_hdr = QLabel(tr("ui_335", "Оформлення субтитрів у OBS:"))
        st_hdr.setProperty("class", "cardHeader")
        top_st.addWidget(st_hdr)
        top_st.addStretch(1)

        test_obs_btn = QPushButton(tr("ui_336", "✨ Показати тестовий субтитр в OBS"))
        test_obs_btn.setProperty("class", "primaryBtn")
        test_obs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        test_obs_btn.clicked.connect(
            lambda: obs_server.broadcast_speech(
                tr("obs.sample_text", "Привіт глядачам! Це перевірка субтитрів в OBS ✨ Так виглядатиме ваш текст на трансляції: шрифт, розмір, кольори, обводка та анімація появи. Налаштуйте все під свій стиль!"),
                8.0,
                force=True,
            )
        )
        top_st.addWidget(test_obs_btn)
        st_lay.addLayout(top_st)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)

        grid.addWidget(QLabel(tr("ui_305", "Оформлення:")), 0, 0)
        self.obs_style_combo = QComboBox()
        self.obs_style_combo.addItem(tr("ui_306", "Тільки текст без фону (Рекомендовано)"), "text_only")
        self.obs_style_combo.addItem(tr("ui_307", "Текст на темній плашці з рамкою"), "boxed")
        cur_obs_st = config.get("obs_style", "text_only")
        self.obs_style_combo.setCurrentIndex(0 if cur_obs_st == "text_only" else 1)
        self.obs_style_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        grid.addWidget(self.obs_style_combo, 0, 1)

        grid.addWidget(QLabel(tr("ui_338", "Анімація появи:")), 1, 0)
        anim_row = QHBoxLayout()
        anim_row.setContentsMargins(0, 0, 0, 0)
        anim_row.setSpacing(6)
        self.obs_anim_combo = QComboBox()
        from core.obs_animations import ENTRY_ANIMATIONS, MOTION_ANIMATIONS

        for anim in ENTRY_ANIMATIONS:
            self.obs_anim_combo.addItem(tr(anim["i18n_key"], anim["name"]), anim["id"])
        cur_anim = str(config.get("obs_anim_style", "typewriter"))
        idx_a = self.obs_anim_combo.findData(cur_anim)
        self.obs_anim_combo.setCurrentIndex(idx_a if idx_a >= 0 else 0)
        self.obs_anim_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        anim_row.addWidget(self.obs_anim_combo, 1)
        self.obs_anim_settings_btn = QPushButton("⚙")
        self.obs_anim_settings_btn.setFixedSize(32, 32)
        self.obs_anim_settings_btn.setStyleSheet("padding: 0px; font-size: 15px;")
        self.obs_anim_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_anim_settings_btn.clicked.connect(lambda: self._open_obs_anim_settings("entry"))
        anim_row.addWidget(self.obs_anim_settings_btn)
        grid.addLayout(anim_row, 1, 1)

        grid.addWidget(QLabel(tr("ui_345", "Жива анімація (рух тексту):")), 2, 0)
        motion_row = QHBoxLayout()
        motion_row.setContentsMargins(0, 0, 0, 0)
        motion_row.setSpacing(6)
        self.obs_motion_combo = QComboBox()
        for mot in MOTION_ANIMATIONS:
            self.obs_motion_combo.addItem(tr(mot["i18n_key"], mot["name"]), mot["id"])
        cur_motion = str(config.get("obs_motion_effect", "none"))
        idx_m = self.obs_motion_combo.findData(cur_motion)
        self.obs_motion_combo.setCurrentIndex(idx_m if idx_m >= 0 else 0)
        self.obs_motion_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        motion_row.addWidget(self.obs_motion_combo, 1)
        self.obs_motion_settings_btn = QPushButton("⚙")
        self.obs_motion_settings_btn.setFixedSize(32, 32)
        self.obs_motion_settings_btn.setStyleSheet("padding: 0px; font-size: 15px;")
        self.obs_motion_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.obs_motion_settings_btn.clicked.connect(lambda: self._open_obs_anim_settings("motion"))
        motion_row.addWidget(self.obs_motion_settings_btn)
        grid.addLayout(motion_row, 2, 1)

        grid.addWidget(QLabel(tr("ui_353", "Шрифт:")), 3, 0)
        self.obs_font_combo = QComboBox()
        for f_name in ["Montserrat", "Inter", "Rubik", "Segoe UI", "Arial"]:
            self.obs_font_combo.addItem(f_name, f_name)
        self.obs_font_combo.setCurrentText(str(config.get("obs_font_family", "Montserrat")))
        self.obs_font_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        grid.addWidget(self.obs_font_combo, 3, 1)

        grid.addWidget(QLabel(tr("ui_310", "Розмір букв:")), 4, 0)
        self.obs_size_slider = self._make_slider_row(
            grid, 4, 1, 8, 60, int(config.get("obs_font_size", 24)), " px", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("ui_311", "Яскравість (непрозорість) тексту:")), 5, 0)
        self.obs_txt_op_slider = self._make_slider_row(
            grid, 5, 1, 0, 100, int(config.get("obs_text_opacity", 100)), " %", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("ui_312", "Товщина темного контуру букв:")), 6, 0)
        self.obs_outline_slider = self._make_slider_row(
            grid, 6, 1, 0, 8, int(config.get("obs_outline_width", 3)), " px", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("ui_313", "Тінь під буквами:")), 7, 0)
        self.obs_shadow_slider = self._make_slider_row(
            grid, 7, 1, 0, 30, int(config.get("obs_shadow_blur", 10)), " px", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("ui_314", "Непрозорість фону (якщо з плашкою):")), 8, 0)
        self.obs_bg_op_slider = self._make_slider_row(
            grid, 8, 1, 0, 100, int(config.get("obs_bg_opacity", 78)), " %", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("obs.border_radius", "Заокруглення кутів блоку (якщо з плашкою):")), 9, 0)
        self.obs_border_radius_slider = self._make_slider_row(
            grid, 9, 1, 0, 40, int(config.get("obs_border_radius", 14)), " px", self._on_obs_style_changed
        )

        grid.addWidget(QLabel(tr("ui_354", "Символ курсора (мігання):")), 10, 0)
        self.obs_cursor_combo = QComboBox()
        self.obs_cursor_combo.addItem(tr("ui_355", "▌ (блок)"), "▌")
        self.obs_cursor_combo.addItem(tr("ui_356", "| (риска)"), "|")
        self.obs_cursor_combo.addItem(tr("ui_357", "▮ (вузький блок)"), "▮")
        self.obs_cursor_combo.addItem(tr("ui_358", "_ (підкреслення)"), "_")
        cur_cursor = str(config.get("obs_cursor_char", "▌"))
        idx_cur = self.obs_cursor_combo.findData(cur_cursor)
        if idx_cur >= 0:
            self.obs_cursor_combo.setCurrentIndex(idx_cur)
        self.obs_cursor_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        grid.addWidget(self.obs_cursor_combo, 10, 1)

        st_lay.addLayout(grid)

        self.chk_obs_animate_block = WrappingCheckBox(
            tr("obs.animate_block", "Анімувати блок разом із текстом")
        )
        self.chk_obs_animate_block.setChecked(bool(config.get("obs_animate_block", True)))
        self.chk_obs_animate_block.toggled.connect(self._on_obs_style_changed)
        st_lay.addWidget(self.chk_obs_animate_block)

        self.chk_obs_animate_motion_block = WrappingCheckBox(
            tr("obs.animate_motion_block", "Застосовувати рух також до самого блоку")
        )
        self.chk_obs_animate_motion_block.setChecked(bool(config.get("obs_animate_motion_block", False)))
        self.chk_obs_animate_motion_block.toggled.connect(self._on_obs_style_changed)
        st_lay.addWidget(self.chk_obs_animate_motion_block)

        self.chk_obs_cursor = WrappingCheckBox(tr("ui_359", "Показувати мигаючий курсор під час друку"))
        self.chk_obs_cursor.setChecked(bool(config.get("obs_show_cursor", False)))
        self.chk_obs_cursor.toggled.connect(self._on_obs_style_changed)
        st_lay.addWidget(self.chk_obs_cursor)

        self.chk_obs_top_fade = WrappingCheckBox(tr("ui_360", "Плавне затухання тексту зверху (красиве розмиття при довгому тексті)"))
        self.chk_obs_top_fade.setChecked(bool(config.get("obs_top_fade", True)))
        self.chk_obs_top_fade.toggled.connect(self._on_obs_style_changed)
        st_lay.addWidget(self.chk_obs_top_fade)

        live_row = QHBoxLayout()
        live_row.setContentsMargins(0, 0, 0, 0)
        live_row.setSpacing(8)
        self.chk_obs_live = WrappingCheckBox(tr("ui_361", "Показувати букви в OBS одразу під час набору (ще до натискання Enter)"))
        self.chk_obs_live.setToolTip(tr("obs.live_checkbox_tooltip", "Показує набраний текст в OBS ще до натискання Enter."))
        self.chk_obs_live.setChecked(bool(config.get("obs_show_live_typing", False)))
        self.chk_obs_live.toggled.connect(self._on_obs_style_changed)
        live_row.addWidget(self.chk_obs_live)
        live_row.addWidget(
            HelpButton(
                tr("obs.live_help_title", "Показ набору в OBS наживо"),
                tr(
                    "obs.live_help_body",
                    "<b>Що робить ця опція?</b><br>"
                    "Глядачі на стрімі в OBS бачать текст одразу, поки ви його друкуєте.<br><br>"
                    "• <b>Якщо галочку вимкнено:</b> субтитри в OBS з'являються лише після натискання <b>Enter</b> (під час озвучки).<br>"
                    "• <b>Показувати ввод в OBS та Enter:</b> букви видно в OBS під час друку, а після <b>Enter</b> з'являється фінальний субтитр під час озвучки.<br>"
                    "• <b>Показувати тільки ввод:</b> в OBS видно лише сам набір тексту; після натискання <b>Enter</b> або <b>Esc</b> рядок плавно зникає і не показується повторно.<br><br>"
                    "<i>Оберіть потрібний режим у списку під галочкою.</i>",
                ),
            )
        )
        live_row.addStretch(1)
        st_lay.addLayout(live_row)

        live_mode_row = QHBoxLayout()
        live_mode_row.setContentsMargins(26, 0, 0, 0)
        live_mode_row.setSpacing(10)
        self.obs_live_mode_lbl = QLabel(tr("obs.live_mode_label", "Режим:"))
        live_mode_row.addWidget(self.obs_live_mode_lbl)

        self.obs_live_mode_combo = QComboBox()
        self.obs_live_mode_combo.addItem(tr("obs.live_mode_both", "Показувати ввод в OBS та Enter"), "typing_and_enter")
        self.obs_live_mode_combo.addItem(tr("obs.live_mode_only", "Показувати тільки ввод"), "typing_only")
        cur_live_mode = str(config.get("obs_live_typing_mode", "typing_only"))
        idx_lm = self.obs_live_mode_combo.findData(cur_live_mode)
        self.obs_live_mode_combo.setCurrentIndex(idx_lm if idx_lm >= 0 else 0)
        self.obs_live_mode_combo.currentIndexChanged.connect(self._on_obs_style_changed)
        live_mode_row.addWidget(self.obs_live_mode_combo, 1)
        st_lay.addLayout(live_mode_row)
        self.obs_live_mode_lbl.setVisible(self.chk_obs_live.isChecked())
        self.obs_live_mode_combo.setVisible(self.chk_obs_live.isChecked())

        c_row = QHBoxLayout()
        b_col1 = QPushButton(tr("ui_317", "🎨 Колір тексту"))
        b_col1.setCursor(Qt.CursorShape.PointingHandCursor)
        b_col1.clicked.connect(lambda: self._pick_color("obs_text_color", is_obs=True))
        b_col2 = QPushButton(tr("ui_318", "🎨 Колір плашки"))
        b_col2.setCursor(Qt.CursorShape.PointingHandCursor)
        b_col2.clicked.connect(lambda: self._pick_color("obs_bg_color", is_obs=True))
        b_col3 = QPushButton(tr("ui_319", "🎨 Колір рамки"))
        b_col3.setCursor(Qt.CursorShape.PointingHandCursor)
        b_col3.clicked.connect(lambda: self._pick_color("obs_border_color", is_obs=True))
        b_col4 = QPushButton(tr("ui_362", "🎨 Колір курсора"))
        b_col4.setCursor(Qt.CursorShape.PointingHandCursor)
        b_col4.clicked.connect(lambda: self._pick_color("obs_cursor_color", is_obs=True))
        c_row.addWidget(b_col1)
        c_row.addWidget(b_col2)
        c_row.addWidget(b_col3)
        c_row.addWidget(b_col4)
        c_row.addStretch(1)

        reset_obs_btn = QPushButton(tr("ui_320", "↺ Скинути до стандартних"))
        reset_obs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_obs_btn.clicked.connect(self._on_reset_obs_defaults)
        c_row.addWidget(reset_obs_btn)
        st_lay.addLayout(c_row)

        lay.addWidget(st_card)
        lay.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _on_obs_enabled_toggled(self, checked: bool) -> None:
        config.set("obs_enabled", checked)
        if checked:
            obs_server.start(int(config.get("obs_port", 8765)))
        else:
            obs_server.stop()

    def _on_obs_restart_port(self) -> None:
        new_port = int(self.obs_port_spin.value())
        config.set("obs_port", new_port)
        obs_server.restart(new_port)

    def _refresh_obs_template_modes(self) -> None:
        from core.obs_server import list_custom_obs_templates

        if not hasattr(self, "obs_template_mode_combo"):
            return
        cur_mode = str(config.get("obs_template_mode", "builtin") or "builtin").strip()
        self.obs_template_mode_combo.blockSignals(True)
        self.obs_template_mode_combo.clear()
        self.obs_template_mode_combo.addItem(tr("obs.tpl.builtin", "🎨 Вбудовані стилі SilentVoice"), "builtin")
        self.obs_template_mode_combo.addItem(tr("obs.tpl.custom", "🛠️ Власний шаблон (HTML + CSS)"), "custom")
        for entry in list_custom_obs_templates():
            self.obs_template_mode_combo.addItem(entry["label"], entry["mode"])
        idx = self.obs_template_mode_combo.findData(cur_mode)
        if idx < 0:
            cur_mode = "builtin"
            idx = 0
        self.obs_template_mode_combo.setCurrentIndex(idx)
        self.obs_template_mode_combo.blockSignals(False)
        self._update_obs_template_controls_state(cur_mode)

    def _update_obs_template_controls_state(self, mode: str) -> None:
        from core.config import OBS_TEMPLATES_DIR
        from core.obs_server import BLAITE_CUSTOM_TEST_NAME

        is_custom = mode == "custom" or mode.startswith("custom:")
        self.obs_custom_hint_lbl.setVisible(is_custom)
        self.obs_tpl_open_btn.setVisible(is_custom)
        self.obs_tpl_reload_btn.setVisible(is_custom)
        can_reset = mode in ("custom", f"custom:{BLAITE_CUSTOM_TEST_NAME}")
        self.obs_tpl_reset_btn.setVisible(can_reset)
        if mode.startswith("custom:"):
            stem = mode.split(":", 1)[1].strip()
            html_name, css_name = f"{stem}.html", f"{stem}.css"
        else:
            html_name, css_name = "index.html", "style.css"
        self.obs_custom_hint_lbl.setText(
            tr(
                "obs.tpl.hint_named",
                "Редагуйте <b>{html}</b> (<code>/ws</code> і <code>{css_tag}</code>) та <b>{css}</b> у папці:<br><code>{path}</code><br>Можна також додати будь-які власні <b>Назва.html</b> + <b>Назва.css</b> (знак <code>_</code> у списку замінюється на пробіл) і натиснути <b>«🔄 Оновити OBS»</b>.",
                html=html_name,
                css=css_name,
                css_tag="{{CSS}}",
                path=str(OBS_TEMPLATES_DIR),
            )
        )

    def _on_obs_template_mode_changed(self) -> None:
        from core.obs_server import ensure_custom_obs_templates

        mode = str(self.obs_template_mode_combo.currentData() or "builtin")
        if mode == "custom" or mode.startswith("custom:"):
            ensure_custom_obs_templates()
        config.set("obs_template_mode", mode)
        self._update_obs_template_controls_state(mode)
        obs_server.broadcast_reload()

    def _open_obs_templates_folder(self) -> None:
        from core.obs_server import ensure_custom_obs_templates

        tpl_dir = ensure_custom_obs_templates()
        open_in_explorer(tpl_dir, select_file=False, anchor_widget=self)

    def _reload_obs_custom_template(self) -> None:
        self._refresh_obs_template_modes()
        obs_server.broadcast_reload()
        self.live_status_label.setText(tr("obs.tpl.reloaded", "Шаблон OBS оновлено!"))

    def _reset_obs_custom_template(self) -> None:
        from core.obs_server import BLAITE_CUSTOM_TEST_NAME, ensure_custom_obs_templates

        mode = str(self.obs_template_mode_combo.currentData() or "custom")
        is_blaite = mode == f"custom:{BLAITE_CUSTOM_TEST_NAME}"
        html_name = f"{BLAITE_CUSTOM_TEST_NAME}.html" if is_blaite else "index.html"
        css_name = f"{BLAITE_CUSTOM_TEST_NAME}.css" if is_blaite else "style.css"
        ans = QMessageBox.question(
            self,
            tr("common.confirm", "Підтвердження"),
            tr(
                "obs.tpl.reset_confirm_named",
                "Перезаписати {html} та {css} початковим шаблоном?",
                html=html_name,
                css=css_name,
            ),
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        ensure_custom_obs_templates(
            overwrite=True,
            reset_name=BLAITE_CUSTOM_TEST_NAME if is_blaite else "index",
        )
        obs_server.broadcast_reload()
        self.live_status_label.setText(tr("obs.tpl.reset_done", "Власний шаблон скинуто до стартового."))

    def _copy_obs_url(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb:
            cb.setText(obs_server.browser_source_url)
            self.live_status_label.setText(tr("ui_364", "Посилання OBS скопійовано!"))

    def _open_obs_browser_preview(self) -> None:
        if not self.chk_obs_enabled.isChecked():
            self.chk_obs_enabled.setChecked(True)
        url = obs_server.browser_source_url
        if not url:
            port = int(config.get("obs_port", 8765))
            obs_server.start(port)
            url = f"http://127.0.0.1:{port}/"
        sep = "&" if "?" in url else "?"
        QDesktopServices.openUrl(QUrl(f"{url}{sep}preview=1"))

    def _open_obs_anim_settings(self, kind: str) -> None:
        from ui.dialogs import ObsAnimationSettingsDialog

        anim_id = str(
            (self.obs_anim_combo.currentData() if kind == "entry" else self.obs_motion_combo.currentData())
            or ("typewriter" if kind == "entry" else "none")
        )
        prev = getattr(self, "_obs_anim_dlg", None)
        if prev is not None:
            try:
                prev.close()
            except Exception:
                pass
        dlg = ObsAnimationSettingsDialog(
            kind=kind,
            anim_id=anim_id,
            on_saved=obs_server.broadcast_style,
            parent=self,
        )
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda: setattr(self, "_obs_anim_dlg", None))
        self._obs_anim_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_obs_style_changed(self) -> None:
        obs_style = str(self.obs_style_combo.currentData() or "text_only")
        config.update({
            "obs_style": obs_style,
            "obs_bg_enabled": obs_style == "boxed",
            "obs_anim_style": self.obs_anim_combo.currentData(),
            "obs_animate_block": self.chk_obs_animate_block.isChecked(),
            "obs_animate_motion_block": self.chk_obs_animate_motion_block.isChecked(),
            "obs_motion_effect": str(self.obs_motion_combo.currentData() or "none"),
            "obs_font_family": self.obs_font_combo.currentData(),
            "obs_font_size": self.obs_size_slider.value(),
            "obs_text_opacity": self.obs_txt_op_slider.value(),
            "obs_outline_width": self.obs_outline_slider.value(),
            "obs_shadow_blur": self.obs_shadow_slider.value(),
            "obs_shadow_enabled": self.obs_shadow_slider.value() > 0,
            "obs_bg_opacity": self.obs_bg_op_slider.value(),
            "obs_border_radius": self.obs_border_radius_slider.value(),
            "obs_show_live_typing": self.chk_obs_live.isChecked(),
            "obs_live_typing_mode": str(self.obs_live_mode_combo.currentData() or "typing_only"),
            "obs_show_cursor": self.chk_obs_cursor.isChecked(),
            "obs_cursor_char": str(self.obs_cursor_combo.currentData() or "▌"),
            "obs_top_fade": self.chk_obs_top_fade.isChecked(),
        })
        if hasattr(self, "obs_live_mode_combo"):
            live_on = self.chk_obs_live.isChecked()
            self.obs_live_mode_combo.setVisible(live_on)
            self.obs_live_mode_lbl.setVisible(live_on)
            if not live_on:
                obs_server.broadcast_clear_live_typing()
        obs_server.broadcast_style()

    def _on_reset_obs_defaults(self) -> None:
        obs_colors = {
            "obs_text_color": "#FFFFFF",
            "obs_bg_color": "#13151F",
            "obs_border_color": "#7C5CFF",
            "obs_cursor_color": "#9B82FF",
        }
        reset_colors = self._ask_reset_with_colors(obs_colors)
        if reset_colors is None:
            return
        upd: Dict[str, Any] = {
            "obs_template_mode": "builtin",
            "obs_style": "text_only",
            "obs_bg_enabled": False,
            "obs_anim_style": "typewriter",
            "obs_animate_block": True,
            "obs_animate_motion_block": False,
            "obs_motion_effect": "none",
            "obs_font_family": "Montserrat",
            "obs_font_size": 24,
            "obs_text_opacity": 100,
            "obs_outline_width": 3,
            "obs_shadow_blur": 10,
            "obs_shadow_enabled": True,
            "obs_bg_opacity": 78,
            "obs_border_radius": 14,
            "obs_show_live_typing": False,
            "obs_live_typing_mode": "typing_only",
            "obs_show_cursor": False,
            "obs_cursor_char": "▌",
            "obs_top_fade": True,
        }
        if reset_colors:
            upd.update(obs_colors)
        config.update(upd)
        if hasattr(self, "obs_template_mode_combo"):
            prev_mode = str(self.obs_template_mode_combo.currentData() or "builtin")
            self.obs_template_mode_combo.blockSignals(True)
            self.obs_template_mode_combo.setCurrentIndex(0)
            self.obs_template_mode_combo.blockSignals(False)
            self._update_obs_template_controls_state("builtin")
            if prev_mode == "custom" or prev_mode.startswith("custom:"):
                obs_server.broadcast_reload()
        self.obs_style_combo.blockSignals(True)
        self.obs_style_combo.setCurrentIndex(0)
        self.obs_style_combo.blockSignals(False)

        self.obs_anim_combo.blockSignals(True)
        self.obs_anim_combo.setCurrentIndex(0)
        self.obs_anim_combo.blockSignals(False)

        self.obs_motion_combo.blockSignals(True)
        self.obs_motion_combo.setCurrentIndex(0)
        self.obs_motion_combo.blockSignals(False)

        self.chk_obs_animate_block.blockSignals(True)
        self.chk_obs_animate_block.setChecked(True)
        self.chk_obs_animate_block.blockSignals(False)

        self.chk_obs_animate_motion_block.blockSignals(True)
        self.chk_obs_animate_motion_block.setChecked(False)
        self.chk_obs_animate_motion_block.blockSignals(False)

        self.obs_font_combo.blockSignals(True)
        self.obs_font_combo.setCurrentText("Montserrat")
        self.obs_font_combo.blockSignals(False)

        self._set_slider_silently(self.obs_size_slider, 24)
        self._set_slider_silently(self.obs_txt_op_slider, 100)
        self._set_slider_silently(self.obs_outline_slider, 3)
        self._set_slider_silently(self.obs_shadow_slider, 10)
        self._set_slider_silently(self.obs_bg_op_slider, 78)
        self._set_slider_silently(self.obs_border_radius_slider, 14)

        self.chk_obs_live.blockSignals(True)
        self.chk_obs_live.setChecked(False)
        self.chk_obs_live.blockSignals(False)

        self.obs_live_mode_combo.blockSignals(True)
        self.obs_live_mode_combo.setCurrentIndex(self.obs_live_mode_combo.findData("typing_only"))
        self.obs_live_mode_combo.setVisible(False)
        self.obs_live_mode_lbl.setVisible(False)
        self.obs_live_mode_combo.blockSignals(False)
        obs_server.broadcast_clear_live_typing()

        self.obs_cursor_combo.blockSignals(True)
        self.obs_cursor_combo.setCurrentIndex(0)
        self.obs_cursor_combo.blockSignals(False)

        self.chk_obs_cursor.blockSignals(True)
        self.chk_obs_cursor.setChecked(False)
        self.chk_obs_cursor.blockSignals(False)

        self.chk_obs_top_fade.blockSignals(True)
        self.chk_obs_top_fade.setChecked(True)
        self.chk_obs_top_fade.blockSignals(False)

        obs_server.broadcast_style()

    def _on_obs_preview_settings_saved(self, saved: Dict[str, Any]) -> None:
        combo_values = (
            ("obs_style_combo", saved.get("style")),
            ("obs_anim_combo", saved.get("anim_style")),
            ("obs_motion_combo", saved.get("motion_effect")),
        )
        for attr, value in combo_values:
            combo = getattr(self, attr, None)
            if combo is None:
                continue
            index = combo.findData(value)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)

        for attr, key in (
            ("chk_obs_animate_block", "animate_block"),
            ("chk_obs_animate_motion_block", "animate_motion_block"),
        ):
            checkbox = getattr(self, attr, None)
            if checkbox is not None:
                checkbox.blockSignals(True)
                checkbox.setChecked(bool(saved.get(key, False)))
                checkbox.blockSignals(False)

        dlg = getattr(self, "_obs_anim_dlg", None)
        if dlg is not None:
            dlg.close()

    def _on_obs_server_status(self, running: bool, port: int, url: str) -> None:
        if hasattr(self, "obs_url_edit"):
            self.obs_url_edit.setText(url if running else tr("ui_442", "Вимкнено"))
