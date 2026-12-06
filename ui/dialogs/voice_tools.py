"""ui/dialogs/voice_tools.py — Діалоги налаштування словника вимови та параметрів голосу."""

from __future__ import annotations

import copy
import html
import re
import threading
import time
import weakref
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.config import config
from core.i18n import tr
from core.text_normalizer import apply_word_replacements
from .common import (
    DIALOG_STYLESHEET,
    DialogComboBox,
    HelpButton,
    center_dialog_on_screen,
    get_check_svg_qss_url,
)


def _safe_center_dialog(dlg_ref: "weakref.ReferenceType[QDialog]") -> None:
    dlg = dlg_ref()
    if dlg is None:
        return
    try:
        if dlg.isVisible():
            center_dialog_on_screen(dlg)
    except RuntimeError:
        pass


class WordReplacementsDialog(QDialog):
    """Модальний редактор користувацького словника замін вимови перед озвученням."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("wr.dlg.title", "Словник змін вимови"))
        self.setMinimumSize(600, 500)
        self.resize(640, 540)
        self.setStyleSheet(DIALOG_STYLESHEET)

        raw_rules = config.get("word_replacements", [])
        self._rules: List[Dict[str, Any]] = [
            {
                "id": str(r.get("id") or f"wr_{idx}_{int(time.time() * 1000)}"),
                "source": str(r.get("source", "") or ""),
                "target": str(r.get("target", "") or ""),
                "whole_word": bool(r.get("whole_word", True)),
                "enabled": bool(r.get("enabled", True)),
            }
            for idx, r in enumerate(raw_rules if isinstance(raw_rules, list) else [])
            if isinstance(r, dict) and str(r.get("source", "") or "").strip()
        ]
        self._editing_index: Optional[int] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        hdr = QLabel(tr("wr.dlg.header", "📖 Словник змін вимови"))
        hdr.setObjectName("dialogTitle")
        lay.addWidget(hdr)

        hint = QLabel(
            tr(
                "wr.dlg.hint",
                "На екрані, в історії та субтитрах OBS залишається написаний текст, "
                "а TTS вимовляє вашу заміну (ніки, сленг, скорочення, проблемні слова).",
            )
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94A3B8; font-size: 12.5px;")
        lay.addWidget(hint)

        self.chk_enabled = QCheckBox(tr("wr.dlg.enable", "Увімкнути автоматичну заміну слів перед озвученням"))
        self.chk_enabled.setChecked(bool(config.get("word_replacements_enabled", True)))
        self.chk_enabled.toggled.connect(self._update_preview)
        lay.addWidget(self.chk_enabled)

        # Картка додавання / редагування правила
        edit_card = QFrame()
        edit_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        ec_lay = QVBoxLayout(edit_card)
        ec_lay.setContentsMargins(12, 10, 12, 10)
        ec_lay.setSpacing(8)

        fields_row = QHBoxLayout()
        fields_row.setSpacing(8)

        self.src_edit = QLineEdit()
        self.src_edit.setPlaceholderText(tr("wr.dlg.src_ph", "Що замінити (напр. afk)"))
        fields_row.addWidget(self.src_edit, 1)

        arrow_lbl = QLabel("→")
        arrow_lbl.setStyleSheet("border: none; background: transparent; color: #A5B4FC; font-weight: 700; font-size: 14px;")
        fields_row.addWidget(arrow_lbl)

        self.dst_edit = QLineEdit()
        self.dst_edit.setPlaceholderText(tr("wr.dlg.dst_ph", "Як вимовити (напр. афека)"))
        fields_row.addWidget(self.dst_edit, 1)
        ec_lay.addLayout(fields_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(8)
        self.chk_whole = QCheckBox(tr("wr.dlg.whole_word", "Тільки ціле слово"))
        self.chk_whole.setChecked(True)
        self.chk_whole.setToolTip(
            tr("wr.dlg.whole_word_tip", "Щоб наприклад «gg» не змінювалось усередині іншого слова")
        )
        opts_row.addWidget(self.chk_whole)
        opts_row.addStretch(1)

        self.cancel_edit_btn = QPushButton(tr("wr.dlg.cancel_edit", "Скасувати правку"))
        self.cancel_edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_edit_btn.setVisible(False)
        self.cancel_edit_btn.clicked.connect(self._reset_editor)
        opts_row.addWidget(self.cancel_edit_btn)

        self.add_btn = QPushButton(tr("wr.dlg.add_btn", "+ Додати"))
        self.add_btn.setObjectName("primaryBtn")
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_btn.clicked.connect(self._on_add_or_update)
        opts_row.addWidget(self.add_btn)
        ec_lay.addLayout(opts_row)
        lay.addWidget(edit_card)

        self.src_edit.returnPressed.connect(self._on_add_or_update)
        self.dst_edit.returnPressed.connect(self._on_add_or_update)

        # Список правил
        self.rules_list = QListWidget()
        self.rules_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rules_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rules_list.setStyleSheet(
            "QListWidget { background-color: #1D2232; border: 1px solid #353E59; border-radius: 10px; padding: 4px; }"
            "QListWidget::item { background: transparent; border-radius: 8px; padding: 2px; }"
            "QListWidget::item:selected { background-color: #2B3450; }"
        )
        lay.addWidget(self.rules_list, 1)

        # Жива перевірка
        test_card = QFrame()
        test_card.setStyleSheet("QFrame { background-color: #202638; border: 1px solid #333C56; border-radius: 10px; }")
        tc_lay = QVBoxLayout(test_card)
        tc_lay.setContentsMargins(12, 8, 12, 8)
        tc_lay.setSpacing(6)

        test_in_row = QHBoxLayout()
        test_in_row.setSpacing(8)
        test_lbl = QLabel(tr("wr.dlg.test_label", "Перевірка:"))
        test_lbl.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-size: 12.5px; font-weight: 600;")
        test_in_row.addWidget(test_lbl)

        self.test_input = QLineEdit()
        self.test_input.setPlaceholderText(tr("wr.dlg.test_ph", "Введіть фразу для тесту (напр. Я зараз afk, gg)"))
        self.test_input.textChanged.connect(self._update_preview)
        test_in_row.addWidget(self.test_input, 1)
        tc_lay.addLayout(test_in_row)

        self.test_output_lbl = QLabel("")
        self.test_output_lbl.setWordWrap(True)
        self.test_output_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-size: 12.5px;")
        tc_lay.addWidget(self.test_output_lbl)
        lay.addWidget(test_card)

        # Кнопки діалогу
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setAutoDefault(False)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_041", "Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setAutoDefault(False)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

        self._rebuild_list()
        self._update_preview()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            dlg_ref = weakref.ref(self)
            QTimer.singleShot(0, lambda r=dlg_ref: _safe_center_dialog(r))

    def _reset_editor(self) -> None:
        self._editing_index = None
        self.src_edit.clear()
        self.dst_edit.clear()
        self.chk_whole.setChecked(True)
        self.add_btn.setText(tr("wr.dlg.add_btn", "+ Додати"))
        self.cancel_edit_btn.setVisible(False)

    def _on_add_or_update(self) -> None:
        src = self.src_edit.text().strip()
        dst = self.dst_edit.text().strip()
        if not src:
            QMessageBox.warning(self, tr("wr.dlg.title", "Словник змін вимови"), tr("wr.dlg.err_empty_src", "Введіть слово або вираз, який треба замінити."))
            self.src_edit.setFocus()
            return
        if not dst:
            QMessageBox.warning(self, tr("wr.dlg.title", "Словник змін вимови"), tr("wr.dlg.err_empty_dst", "Введіть, як TTS має вимовляти це слово."))
            self.dst_edit.setFocus()
            return

        whole = self.chk_whole.isChecked()
        for idx, r in enumerate(self._rules):
            if idx != self._editing_index and str(r.get("source", "")).strip().lower() == src.lower():
                r["source"] = src
                r["target"] = dst
                r["whole_word"] = whole
                r["enabled"] = True
                if self._editing_index is not None and 0 <= self._editing_index < len(self._rules):
                    self._rules.pop(self._editing_index)
                self._reset_editor()
                self._rebuild_list()
                self._update_preview()
                return

        if self._editing_index is not None and 0 <= self._editing_index < len(self._rules):
            self._rules[self._editing_index]["source"] = src
            self._rules[self._editing_index]["target"] = dst
            self._rules[self._editing_index]["whole_word"] = whole
        else:
            self._rules.append({
                "id": f"wr_{int(time.time() * 1000)}_{len(self._rules)}",
                "source": src,
                "target": dst,
                "whole_word": whole,
                "enabled": True,
            })

        self._reset_editor()
        self._rebuild_list()
        self._update_preview()

    def _edit_rule(self, index: int) -> None:
        if not (0 <= index < len(self._rules)):
            return
        rule = self._rules[index]
        self._editing_index = index
        self.src_edit.setText(str(rule.get("source", "")))
        self.dst_edit.setText(str(rule.get("target", "")))
        self.chk_whole.setChecked(bool(rule.get("whole_word", True)))
        self.add_btn.setText(tr("wr.dlg.update_btn", "💾 Оновити"))
        self.cancel_edit_btn.setVisible(True)
        self.src_edit.setFocus()

    def _delete_rule(self, index: int) -> None:
        if not (0 <= index < len(self._rules)):
            return
        self._rules.pop(index)
        if self._editing_index == index:
            self._reset_editor()
        elif self._editing_index is not None and self._editing_index > index:
            self._editing_index -= 1
        self._rebuild_list()
        self._update_preview()

    def _toggle_rule_enabled(self, index: int, state: bool) -> None:
        if 0 <= index < len(self._rules):
            self._rules[index]["enabled"] = bool(state)
            self._update_preview()

    def _rebuild_list(self) -> None:
        self.rules_list.clear()
        if not self._rules:
            empty_item = QListWidgetItem(
                tr("wr.dlg.empty", "Список порожній. Додайте перше правило вище (наприклад: afk → афека).")
            )
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.rules_list.addItem(empty_item)
            return

        whole_badge = tr("wr.dlg.badge_whole", "ціле слово")
        for idx, rule in enumerate(self._rules):
            item = QListWidgetItem()
            row_w = QWidget()
            row_w.setStyleSheet("background: transparent;")
            r_lay = QHBoxLayout(row_w)
            r_lay.setContentsMargins(6, 4, 6, 4)
            r_lay.setSpacing(8)

            chk = QCheckBox()
            chk.setChecked(bool(rule.get("enabled", True)))
            chk.toggled.connect(lambda val, i=idx: self._toggle_rule_enabled(i, val))
            r_lay.addWidget(chk)

            src = html.escape(str(rule.get("source", "")))
            dst = html.escape(str(rule.get("target", "")))
            txt = f"<b>{src}</b> → {dst}"
            if bool(rule.get("whole_word", True)):
                txt += f"  <span style='color:#94A3B8; font-size:11px;'>[{html.escape(whole_badge)}]</span>"
            lbl = QLabel(txt)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setStyleSheet("background: transparent; border: none; color: #E2E8F0; font-size: 13px;")
            lbl.setWordWrap(True)
            r_lay.addWidget(lbl, 1)

            edit_btn = QPushButton("✏️")
            edit_btn.setFixedSize(28, 28)
            edit_btn.setStyleSheet("padding: 0px; font-size: 12px;")
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setToolTip(tr("wr.dlg.edit_tip", "Редагувати правило"))
            edit_btn.clicked.connect(lambda checked=False, i=idx: self._edit_rule(i))
            r_lay.addWidget(edit_btn)

            del_btn = QPushButton("✕")
            del_btn.setProperty("class", "dangerBtn")
            del_btn.setFixedSize(28, 28)
            del_btn.setStyleSheet("padding: 0px; font-size: 12px; font-weight: 700;")
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip(tr("wr.dlg.del_tip", "Видалити правило"))
            del_btn.clicked.connect(lambda checked=False, i=idx: self._delete_rule(i))
            r_lay.addWidget(del_btn)

            item.setSizeHint(row_w.sizeHint())
            self.rules_list.addItem(item)
            self.rules_list.setItemWidget(item, row_w)

    def _update_preview(self) -> None:
        raw = self.test_input.text()
        if not raw.strip():
            self.test_output_lbl.setText(tr("wr.dlg.test_empty_out", "Озвучиться як: …"))
            return
        out = apply_word_replacements(raw, self._rules, enabled=self.chk_enabled.isChecked())
        self.test_output_lbl.setText(tr("wr.dlg.test_out", "Озвучиться як: {out}", out=out))

    def _save_and_accept(self) -> None:
        config.update({
            "word_replacements_enabled": bool(self.chk_enabled.isChecked()),
            "word_replacements": copy.deepcopy(self._rules),
        })
        self.accept()


_AZURE_STYLE_LABELS: Dict[str, tuple[str, str]] = {
    "normal": ("azure.style.normal", "Звичайний (без стилю)"),
    "cheerful": ("azure.style.cheerful", "Радісний / Бадьорий"),
    "sad": ("azure.style.sad", "Сумний"),
    "angry": ("azure.style.angry", "Злий / Сердитий"),
    "whispering": ("azure.style.whispering", "Шепіт"),
    "excited": ("azure.style.excited", "Схвильований"),
    "friendly": ("azure.style.friendly", "Дружній"),
    "shouting": ("azure.style.shouting", "Крик / Гучний"),
    "fearful": ("azure.style.fearful", "Наляканий"),
    "terrified": ("azure.style.terrified", "В паніці"),
    "calm": ("azure.style.calm", "Спокійний"),
    "empathetic": ("azure.style.empathetic", "Співчутливий"),
    "hopeful": ("azure.style.hopeful", "Підбадьорливий"),
    "gentle": ("azure.style.gentle", "Ніжний"),
    "serious": ("azure.style.serious", "Серйозний"),
    "unfriendly": ("azure.style.unfriendly", "Холодний"),
    "chat": ("azure.style.chat", "Розмовний"),
    "chat-casual": ("azure.style.chat_casual", "Невимушений"),
    "conversation": ("azure.style.conversation", "Жива розмова"),
    "newscast": ("azure.style.newscast", "Новинний диктор"),
    "newscast-casual": ("azure.style.newscast_casual", "Легкий новинний"),
    "newscast-formal": ("azure.style.newscast_formal", "Офіційний новинний"),
    "customerservice": ("azure.style.customerservice", "Підтримка / Ввічливий"),
    "assistant": ("azure.style.assistant", "Асистент"),
    "narration-professional": ("azure.style.narration_pro", "Професійний диктор"),
    "narration-relaxed": ("azure.style.narration_relaxed", "Спокійна розповідь"),
    "relieved": ("azure.style.relieved", "З полегшенням"),
    "shy": ("azure.style.shy", "Сором'язливий"),
    "funny": ("azure.style.funny", "Жартівливий"),
    "affectionate": ("azure.style.affectionate", "Теплий / Лагідний"),
}


class AzureSettingsDialog(QDialog):
    """Налаштування стилю, інтенсивності, ролі та SSML-інтонації для Microsoft Azure TTS."""

    _test_finished = Signal(str)

    def __init__(self, item_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._item_id = str(item_id or "").strip()
        self._test_running = False
        self._test_played = False
        self._closed = False
        self._test_finished.connect(self._on_test_done)

        self.setWindowTitle(tr("azure.dlg.title", "Налаштування Azure TTS"))
        self.setMinimumSize(540, 420)
        self.resize(580, 460)
        self.setStyleSheet(DIALOG_STYLESHEET)

        items = list(config.get("online_items", []))
        self._item = copy.deepcopy(next((x for x in items if isinstance(x, dict) and str(x.get("id", "")) == self._item_id), {}))
        self._voices_catalog = self._load_catalog_voices()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        hdr = QLabel(tr("azure.dlg.header", "🎛️ Налаштування Microsoft Azure TTS"))
        hdr.setObjectName("dialogTitle")
        hdr_row.addWidget(hdr, 1)

        guide_btn = QPushButton(tr("ov.guide_btn", "📖 Гайд"))
        guide_btn.setAutoDefault(False)
        guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        guide_btn.setStyleSheet("padding: 5px 11px; font-size: 12.5px;")
        guide_btn.clicked.connect(self._open_guide)
        hdr_row.addWidget(guide_btn)
        lay.addLayout(hdr_row)

        # Картка вибору голосу для перевірки / підбору стилю
        voice_card = QFrame()
        voice_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        vc_lay = QVBoxLayout(voice_card)
        vc_lay.setContentsMargins(14, 10, 14, 10)
        vc_lay.setSpacing(6)

        v_row = QHBoxLayout()
        v_row.setSpacing(8)
        v_lbl = QLabel(tr("azure.dlg.voice_lbl", "Голос:"))
        v_lbl.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-size: 13px; font-weight: 600;")
        v_row.addWidget(v_lbl)

        self.voice_combo = DialogComboBox()
        for v in self._voices_catalog:
            self.voice_combo.addItem(str(v.get("name") or v.get("id")), str(v.get("id")))
        cur_active_eng = str(config.get("active_engine", "") or "").strip()
        cur_active_voice = str(config.get("active_voice", "") or "").strip()
        if cur_active_eng == f"online:{self._item_id}" and cur_active_voice:
            idx = self.voice_combo.findData(cur_active_voice)
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        v_row.addWidget(self.voice_combo, 1)
        vc_lay.addLayout(v_row)

        self.voice_caps_lbl = QLabel("")
        self.voice_caps_lbl.setWordWrap(True)
        self.voice_caps_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")
        vc_lay.addWidget(self.voice_caps_lbl)
        lay.addWidget(voice_card)

        # Картка стилю, інтенсивності, ролі та висоти тону
        style_card = QFrame()
        style_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        st_form = QFormLayout(style_card)
        st_form.setContentsMargins(14, 12, 14, 12)
        st_form.setHorizontalSpacing(12)
        st_form.setVerticalSpacing(10)
        st_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def _lbl(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-size: 13px;")
            return lb

        self.style_combo = DialogComboBox()
        self.style_combo.currentIndexChanged.connect(self._sync_degree_enabled)
        st_form.addRow(_lbl(tr("azure.dlg.style_lbl", "Стиль озвучення:")), self.style_combo)

        deg_row = QHBoxLayout()
        deg_row.setSpacing(8)
        self.degree_slider = QSlider(Qt.Orientation.Horizontal)
        self.degree_slider.setRange(10, 200)
        self.degree_slider.setSingleStep(5)
        try:
            init_deg = int(round(float(self._item.get("style_degree", 1.0) or 1.0) * 100))
        except (TypeError, ValueError):
            init_deg = 100
        self.degree_slider.setValue(max(10, min(200, init_deg)))
        self.degree_val_lbl = QLabel(f"{self.degree_slider.value() / 100.0:.2f}x")
        self.degree_val_lbl.setMinimumWidth(46)
        self.degree_val_lbl.setStyleSheet("border: none; background: transparent; color: #E2E8F0; font-size: 12.5px;")
        self.degree_slider.valueChanged.connect(lambda val: self.degree_val_lbl.setText(f"{val / 100.0:.2f}x"))
        deg_row.addWidget(self.degree_slider, 1)
        deg_row.addWidget(self.degree_val_lbl)
        deg_reset_btn = QPushButton("↺")
        deg_reset_btn.setFixedSize(26, 26)
        deg_reset_btn.setStyleSheet("padding: 0px;")
        deg_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        deg_reset_btn.clicked.connect(lambda checked=False: self.degree_slider.setValue(100))
        deg_row.addWidget(deg_reset_btn)
        st_form.addRow(_lbl(tr("azure.dlg.degree_lbl", "Сила емоції:")), deg_row)

        self.role_lbl = _lbl(tr("azure.dlg.role_lbl", "Роль (персонаж):"))
        self.role_combo = DialogComboBox()
        st_form.addRow(self.role_lbl, self.role_combo)

        pitch_row = QHBoxLayout()
        pitch_row.setSpacing(8)
        self.pitch_slider = QSlider(Qt.Orientation.Horizontal)
        self.pitch_slider.setRange(-25, 25)
        try:
            init_pitch = int(self._item.get("pitch_pct", 0) or 0)
        except (TypeError, ValueError):
            init_pitch = 0
        self.pitch_slider.setValue(max(-25, min(25, init_pitch)))
        self.pitch_val_lbl = QLabel(f"{self.pitch_slider.value():+d}%")
        self.pitch_val_lbl.setMinimumWidth(46)
        self.pitch_val_lbl.setStyleSheet("border: none; background: transparent; color: #E2E8F0; font-size: 12.5px;")
        self.pitch_slider.valueChanged.connect(lambda val: self.pitch_val_lbl.setText(f"{val:+d}%"))
        pitch_row.addWidget(self.pitch_slider, 1)
        pitch_row.addWidget(self.pitch_val_lbl)
        pitch_reset_btn = QPushButton("↺")
        pitch_reset_btn.setFixedSize(26, 26)
        pitch_reset_btn.setStyleSheet("padding: 0px;")
        pitch_reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pitch_reset_btn.clicked.connect(lambda checked=False: self.pitch_slider.setValue(0))
        pitch_row.addWidget(pitch_reset_btn)
        st_form.addRow(_lbl(tr("azure.dlg.pitch_lbl", "Висота тону (SSML):")), pitch_row)

        lay.addWidget(style_card)
        lay.addStretch(1)

        # Кнопки внизу
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.test_btn = QPushButton(tr("omnivoice.test_btn", "🔊 Прослухати тест"))
        self.test_btn.setAutoDefault(False)
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.setEnabled(bool(str(self._item.get("api_key", "") or "").strip()) and self.voice_combo.count() > 0)
        self.test_btn.clicked.connect(self._run_test)
        btn_row.addWidget(self.test_btn)

        self.test_status_lbl = QLabel("")
        self.test_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        btn_row.addWidget(self.test_status_lbl, 1)

        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setAutoDefault(False)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_041", "Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setDefault(True)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

        self._initialized_voice_ui = False
        self._on_voice_changed()
        self._initialized_voice_ui = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            dlg_ref = weakref.ref(self)
            QTimer.singleShot(0, lambda r=dlg_ref: _safe_center_dialog(r))

    def _open_guide(self) -> None:
        from .ai_and_guides import ApiGuideDialog
        ApiGuideDialog("azure", self).exec()

    def _load_catalog_voices(self) -> List[Dict[str, Any]]:
        from core.tts_manager import ONLINE_PROVIDERS

        cur_lang = str(config.get("app_language", "en") or "en").strip().lower()
        gender_filter = str(config.get("voice_gender_filter", "both") or "both").strip().lower()
        raw_voices = list(self._item.get("custom_voices") or []) or list((ONLINE_PROVIDERS.get("azure") or {}).get("voices") or [])
        fallback_styles = {
            str(v.get("id", "")): (list(v.get("styles") or []), list(v.get("roles") or []))
            for v in ((ONLINE_PROVIDERS.get("azure") or {}).get("voices") or [])
        }
        filtered: List[Dict[str, Any]] = []
        for v in raw_voices:
            if not isinstance(v, dict):
                continue
            v_lang = str(v.get("lang", "") or "").strip().lower()
            if cur_lang and v_lang and v_lang != cur_lang:
                continue
            v_g = str(v.get("gender", "") or "").strip().lower()
            if gender_filter in ("female", "male") and v_g and v_g != gender_filter:
                continue
            item_v = dict(v)
            if not item_v.get("styles") and item_v.get("id") in fallback_styles:
                item_v["styles"], item_v["roles"] = fallback_styles[item_v["id"]]
            filtered.append(item_v)
        if not filtered:
            filtered = [dict(v) for v in ((ONLINE_PROVIDERS.get("azure") or {}).get("voices") or []) if isinstance(v, dict)]
        return filtered

    def _selected_voice_entry(self) -> Dict[str, Any]:
        vid = str(self.voice_combo.currentData() or "").strip()
        return next((v for v in self._voices_catalog if str(v.get("id", "")) == vid), {})

    @staticmethod
    def _format_style_label(style_id: str) -> str:
        key_tup = _AZURE_STYLE_LABELS.get(style_id)
        if key_tup:
            return f"{tr(key_tup[0], key_tup[1])} ({style_id})" if style_id != "normal" else tr(key_tup[0], key_tup[1])
        return style_id.replace("-", " ").title()

    def _on_voice_changed(self) -> None:
        v_entry = self._selected_voice_entry()
        styles = [str(s).strip() for s in (v_entry.get("styles") or []) if str(s).strip()]
        roles = [str(r).strip() for r in (v_entry.get("roles") or []) if str(r).strip()]

        if getattr(self, "_initialized_voice_ui", False):
            desired_style = str(self.style_combo.currentData() or "").strip()
            desired_role = str(self.role_combo.currentData() or "").strip()
        else:
            desired_style = str(self._item.get("style", "") or "").strip()
            desired_role = str(self._item.get("role", "") or "").strip()

        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItem(self._format_style_label("normal"), "")
        for s in styles:
            if s.lower() != "normal":
                self.style_combo.addItem(self._format_style_label(s), s)
        s_idx = self.style_combo.findData(desired_style)
        self.style_combo.setCurrentIndex(s_idx if s_idx >= 0 else 0)
        self.style_combo.setEnabled(bool(styles))
        self.style_combo.blockSignals(False)

        self.role_combo.blockSignals(True)
        self.role_combo.clear()
        self.role_combo.addItem(tr("azure.role.default", "За замовчуванням"), "")
        for r in roles:
            self.role_combo.addItem(r, r)
        r_idx = self.role_combo.findData(desired_role)
        self.role_combo.setCurrentIndex(r_idx if r_idx >= 0 else 0)
        self.role_lbl.setVisible(bool(roles))
        self.role_combo.setVisible(bool(roles))
        self.role_combo.blockSignals(False)

        if styles:
            self.voice_caps_lbl.setStyleSheet("border: none; background: transparent; color: #34D399; font-size: 12px;")
            self.voice_caps_lbl.setText(
                tr("azure.dlg.caps_styled", "✨ Доступно стилів для цього голосу: {count}", count=len(styles))
            )
        else:
            self.voice_caps_lbl.setStyleSheet("border: none; background: transparent; color: #FBBF24; font-size: 12px;")
            self.voice_caps_lbl.setText(
                tr("azure.dlg.caps_none", "Обраний голос не підтримує стилі (оберіть голос із позначкою ✨).")
            )
        self._sync_degree_enabled()

    def _sync_degree_enabled(self) -> None:
        has_style = bool(str(self.style_combo.currentData() or "").strip())
        self.degree_slider.setEnabled(has_style)

    def _run_test(self) -> None:
        if self._test_running:
            return
        vid = str(self.voice_combo.currentData() or "").strip()
        if not vid:
            return
        test_item = copy.deepcopy(self._item)
        test_item["style"] = str(self.style_combo.currentData() or "").strip()
        test_item["style_degree"] = round(self.degree_slider.value() / 100.0, 2)
        test_item["role"] = str(self.role_combo.currentData() or "").strip()
        test_item["pitch_pct"] = int(self.pitch_slider.value())

        cur_lang = str(config.get("app_language", "en") or "en").strip().lower()
        phrases = {
            "en": "Hello! This is an Azure expressive voice test.",
            "de": "Hallo! Das ist ein Azure Stimmtest.",
            "es": "¡Hola! Esta es una prueba de voz de Azure.",
            "fr": "Bonjour ! Ceci est un test de voix Azure.",
            "it": "Ciao! Questo è un test vocale Azure.",
            "pt": "Olá! Este é um teste de voz do Azure.",
            "ja": "こんにちは！Azure音声のテストです。",
            "ko": "안녕하세요! Azure 음성 테스트입니다.",
            "zh": "你好！这是 Azure 语音风格测试。",
            "hi": "नमस्ते! यह Azure आवाज़ परीक्षण है।",
        }
        phrase = phrases.get(cur_lang, phrases["en"])

        self._test_running = True
        self._test_played = True
        self.test_btn.setEnabled(False)
        self.test_status_lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.test_status_lbl.setText(tr("omnivoice.test_running", "⏳ Синтез..."))

        def _job() -> None:
            try:
                from core.audio_router import audio_router
                from core.tts_manager import tts_manager

                samples, sr = tts_manager._synth_azure(
                    phrase,
                    vid,
                    str(test_item.get("api_key", "") or ""),
                    1.0,
                    test_item,
                )
                if self._closed:
                    return
                gen = audio_router.begin_exclusive_playback()
                audio_router.play_samples(samples, sr, monitor_only=True, generation=gen)
                if not self._closed:
                    try:
                        self._test_finished.emit("")
                    except RuntimeError:
                        pass
            except Exception as exc:
                if not self._closed:
                    try:
                        self._test_finished.emit(str(exc))
                    except RuntimeError:
                        pass

        threading.Thread(target=_job, daemon=True).start()

    def _on_test_done(self, err: str) -> None:
        self._test_running = False
        if self._closed:
            return
        self.test_btn.setEnabled(True)
        if err:
            self.test_status_lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            self.test_status_lbl.setText(err[:90])
        else:
            self.test_status_lbl.setText("")

    def done(self, result: int) -> None:
        self._closed = True
        if self._test_played:
            try:
                from core.audio_router import audio_router

                audio_router.begin_exclusive_playback()
            except Exception:
                pass
        super().done(result)

    def _save_and_accept(self) -> None:
        items = copy.deepcopy(config.get("online_items", []))
        sel_style = str(self.style_combo.currentData() or "").strip()
        sel_deg = round(self.degree_slider.value() / 100.0, 2)
        sel_role = str(self.role_combo.currentData() or "").strip()
        sel_pitch = int(self.pitch_slider.value())
        for x in items:
            if isinstance(x, dict) and str(x.get("id", "")) == self._item_id:
                x["style"] = sel_style
                x["style_degree"] = sel_deg
                x["role"] = sel_role
                x["pitch_pct"] = sel_pitch
                break
        updates: Dict[str, Any] = {"online_items": items}
        chosen_vid = str(self.voice_combo.currentData() or "").strip()
        if chosen_vid and str(config.get("active_engine", "") or "").strip() == f"online:{self._item_id}":
            updates["active_voice"] = chosen_vid
        config.update(updates)
        self.accept()


class VoicePresetEditDialog(QDialog):
    """Вікно редагування пресету голосу: назва, гаряча клавіша та повні налаштування звучання (DSP)."""

    def __init__(
        self,
        preset: Dict[str, Any],
        *,
        engine_title: str = "",
        available_engines: Optional[List[Dict[str, Any]]] = None,
        keyboard_hook: Any = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        from core.tts.dsp import _resolve_dsp_key_and_defaults

        self._preset = copy.deepcopy(preset)
        self._engine_id = str(preset.get("engine", "") or "").strip()
        self._voice_id = str(preset.get("voice", "") or "").strip()
        self._engine_title_fallback = str(engine_title or "").strip()
        self._available_engines: List[Dict[str, Any]] = list(available_engines or [])
        self._hook = keyboard_hook
        self._hotkey = str(preset.get("hotkey", "") or "").strip()
        self._init_apply_to_all = bool(preset.get("apply_to_all", False))
        _, default_dsp = _resolve_dsp_key_and_defaults(self._engine_id, self._voice_id)
        self._default_dsp = dict(default_dsp)
        raw_dsp = preset.get("dsp") if isinstance(preset.get("dsp"), dict) else {}
        init_dsp = dict(self._default_dsp)
        init_dsp.update(raw_dsp)

        self.setWindowTitle(tr("vp.edit_dlg.title", "Редагувати пресет голосу"))
        self.setMinimumSize(560, 440)
        self.resize(620, 480)
        check_svg = get_check_svg_qss_url()
        self.setStyleSheet(
            DIALOG_STYLESHEET
            + f'QCheckBox::indicator:checked {{ image: url("{check_svg}"); }}'
            + f'QCheckBox::indicator:checked:disabled {{ image: url("{check_svg}"); }}'
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        hdr = QLabel(tr("vp.edit_dlg.title", "Редагувати пресет голосу"))
        hdr.setObjectName("dialogTitle")
        lay.addWidget(hdr)

        # Картка назви, гарячої клавіші та режиму застосування
        meta_card = QFrame()
        meta_card.setObjectName("vpMetaCard")
        meta_card.setStyleSheet("QFrame#vpMetaCard { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        meta_vlay = QVBoxLayout(meta_card)
        meta_vlay.setContentsMargins(14, 12, 14, 12)
        meta_vlay.setSpacing(8)

        meta_form = QFormLayout()
        meta_form.setContentsMargins(0, 0, 0, 0)
        meta_form.setHorizontalSpacing(12)
        meta_form.setVerticalSpacing(8)
        meta_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        def _form_lbl(txt: str) -> QLabel:
            lb = QLabel(txt)
            lb.setStyleSheet("border: none; background: transparent; color: #CBD5E1; font-size: 13px; font-weight: 600;")
            return lb

        self.name_edit = QLineEdit(str(preset.get("name", "") or ""))
        self.name_edit.setPlaceholderText(tr("vp.save_new.prompt", "Назва пресету (напр. «Спокійний Discord»):"))
        meta_form.addRow(_form_lbl(tr("vp.edit_dlg.name_lbl", "Назва:")), self.name_edit)

        hk_row = QHBoxLayout()
        hk_row.setSpacing(6)
        self.hk_btn = QPushButton()
        self.hk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hk_btn.setAutoDefault(False)
        self.hk_btn.setEnabled(self._hook is not None)
        self.hk_btn.clicked.connect(self._on_capture_hotkey)
        hk_row.addWidget(self.hk_btn, 1)

        self.hk_clear_btn = QPushButton("✕")
        self.hk_clear_btn.setFixedSize(30, 30)
        self.hk_clear_btn.setAutoDefault(False)
        self.hk_clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hk_clear_btn.setStyleSheet("padding: 0px; font-size: 12px;")
        self.hk_clear_btn.clicked.connect(self._on_clear_hotkey)
        hk_row.addWidget(self.hk_clear_btn)
        meta_form.addRow(_form_lbl(tr("vp.edit_dlg.hotkey_lbl", "Гаряча клавіша:")), hk_row)
        self._sync_hotkey_ui()
        meta_vlay.addLayout(meta_form)

        apply_all_row = QHBoxLayout()
        apply_all_row.setContentsMargins(0, 0, 0, 0)
        apply_all_row.setSpacing(6)
        self.chk_apply_to_all = QCheckBox(
            tr("vp.edit_dlg.apply_to_all", "Застосовувати до всіх голосів (тільки звукові ефекти)")
        )
        self.chk_apply_to_all.setChecked(self._init_apply_to_all)
        apply_all_help_html = tr(
            "vp.edit_dlg.apply_to_all_tip",
            "<b>Увімкнено:</b> пресет <b>не змінює</b> ваш поточний голос і сервіс озвучення — застосовуються лише гучність, швидкість, тон і фільтри до того голосу, який зараз обраний.<br>"
            "<i>Зручно для універсальних ефектів: наприклад, «Тихо», «Швидко» або «Нижчий голос».</i><br><br>"
            "<b>Вимкнено:</b> при виборі пресету програма перемикається на конкретний сервіс і голос, задані нижче, разом із цими ефектами.",
        )
        self.chk_apply_to_all.setToolTip(apply_all_help_html)
        apply_all_row.addWidget(self.chk_apply_to_all)
        apply_all_row.addWidget(
            HelpButton(
                tr("vp.edit_dlg.apply_to_all_help_title", "Як працює «Застосовувати до всіх голосів»"),
                apply_all_help_html,
            )
        )
        apply_all_row.addStretch(1)
        meta_vlay.addLayout(apply_all_row)

        self.target_box = QWidget()
        self.target_box.setObjectName("vpTargetBox")
        self.target_box.setStyleSheet("QWidget#vpTargetBox { background: transparent; border: none; }")
        target_form = QFormLayout(self.target_box)
        target_form.setContentsMargins(0, 4, 0, 0)
        target_form.setHorizontalSpacing(12)
        target_form.setVerticalSpacing(8)
        target_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.engine_combo = DialogComboBox()
        self.engine_combo.setMinimumHeight(34)
        self.engine_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.voice_combo = DialogComboBox()
        self.voice_combo.setMinimumHeight(34)
        self.voice_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        target_form.addRow(_form_lbl(tr("vp.edit_dlg.engine_lbl", "Сервіс / рушій:")), self.engine_combo)
        target_form.addRow(_form_lbl(tr("vp.edit_dlg.voice_lbl", "Голос:")), self.voice_combo)
        meta_vlay.addWidget(self.target_box)

        self._populate_engine_and_voice_combos()
        self.engine_combo.currentIndexChanged.connect(self._on_engine_combo_changed)
        self.chk_apply_to_all.toggled.connect(self._sync_target_visibility)

        lay.addWidget(meta_card)

        # Картка DSP — ідентичний блок «Налаштування звучання (DSP)»
        dsp_card = QFrame()
        dsp_card.setStyleSheet("QFrame { background-color: #252B3D; border: 1px solid #38415C; border-radius: 10px; }")
        c_lay = QVBoxLayout(dsp_card)
        c_lay.setContentsMargins(16, 12, 16, 12)
        c_lay.setSpacing(10)

        dsp_hdr_row = QHBoxLayout()
        self._dsp_hdr_lbl = QLabel(tr("vp.edit_dlg.dsp_header", "Налаштування звучання (DSP)"))
        self._dsp_hdr_lbl.setStyleSheet("border: none; background: transparent; color: #F1F5F9; font-size: 13.5px; font-weight: 700;")
        dsp_hdr_row.addWidget(self._dsp_hdr_lbl)
        dsp_hdr_row.addWidget(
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
        dsp_hdr_row.addStretch(1)

        reset_btn = QPushButton(tr("ui_234", "↺ Скинути"))
        reset_btn.setAutoDefault(False)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(self._reset_dsp_controls)
        dsp_hdr_row.addWidget(reset_btn)
        c_lay.addLayout(dsp_hdr_row)

        vol_row = QHBoxLayout()
        vol_row.setSpacing(14)
        vol_lbl_title = QLabel(tr("tts.dsp.volume_label", "Гучність TTS"))
        vol_lbl_title.setStyleSheet("border: none; background: transparent; color: #E2E8F0; font-size: 13px; font-weight: 600;")
        self.sl_volume = QSlider(Qt.Orientation.Horizontal)
        self.sl_volume.setRange(0, 200)
        self.lbl_volume = QLabel("")
        self.lbl_volume.setFixedWidth(64)
        self.lbl_volume.setStyleSheet("border: none; background: transparent; color: #E2E8F0;")
        self.lbl_volume.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        vol_row.addWidget(vol_lbl_title)
        vol_row.addWidget(self.sl_volume, 1)
        vol_row.addWidget(self.lbl_volume)
        c_lay.addLayout(vol_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)

        def _val_lbl() -> QLabel:
            lb = QLabel("")
            lb.setFixedWidth(64)
            lb.setStyleSheet("border: none; background: transparent; color: #E2E8F0;")
            lb.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            return lb

        self.chk_speed = QCheckBox(tr("ui_241", "Швидкість мовлення"))
        self.sl_speed = QSlider(Qt.Orientation.Horizontal)
        self.sl_speed.setRange(50, 200)
        self.lbl_speed = _val_lbl()
        grid.addWidget(self.chk_speed, 0, 0)
        grid.addWidget(self.sl_speed, 0, 1)
        grid.addWidget(self.lbl_speed, 0, 2)

        self.chk_pitch = QCheckBox(tr("ui_243", "Тон голосу — вище / нижче (Pitch)"))
        self.sl_pitch = QSlider(Qt.Orientation.Horizontal)
        self.sl_pitch.setRange(-60, 60)
        self.lbl_pitch = _val_lbl()
        grid.addWidget(self.chk_pitch, 1, 0)
        grid.addWidget(self.sl_pitch, 1, 1)
        grid.addWidget(self.lbl_pitch, 1, 2)

        self.chk_denoise = QCheckBox(tr("ui_245", "Очищення шуму (Шумозаглушення)"))
        self.sl_denoise = QSlider(Qt.Orientation.Horizontal)
        self.sl_denoise.setRange(0, 100)
        self.lbl_denoise = _val_lbl()
        grid.addWidget(self.chk_denoise, 2, 0)
        grid.addWidget(self.sl_denoise, 2, 1)
        grid.addWidget(self.lbl_denoise, 2, 2)

        self.chk_deess = QCheckBox(tr("ui_247", "Пом'якшення шиплячих («С», «Ш»)"))
        self.sl_deess = QSlider(Qt.Orientation.Horizontal)
        self.sl_deess.setRange(-200, 0)
        self.lbl_deess = _val_lbl()
        grid.addWidget(self.chk_deess, 3, 0)
        grid.addWidget(self.sl_deess, 3, 1)
        grid.addWidget(self.lbl_deess, 3, 2)

        self.chk_gate = QCheckBox(tr("ui_249", "Прибирати шум у паузах (Нойз-гейт)"))
        self.sl_gate = QSlider(Qt.Orientation.Horizontal)
        self.sl_gate.setRange(-80, -20)
        self.lbl_gate = _val_lbl()
        grid.addWidget(self.chk_gate, 4, 0)
        grid.addWidget(self.sl_gate, 4, 1)
        grid.addWidget(self.lbl_gate, 4, 2)

        grid.setColumnStretch(1, 1)
        c_lay.addLayout(grid)
        lay.addWidget(dsp_card)

        self.sl_volume.valueChanged.connect(lambda v: self.lbl_volume.setText(f"{v}%"))
        self.sl_speed.valueChanged.connect(lambda v: self.lbl_speed.setText(f"{v / 100.0:.2f}x"))
        self.sl_pitch.valueChanged.connect(lambda v: self.lbl_pitch.setText(f"{v / 10.0:+.1f} st"))
        self.sl_denoise.valueChanged.connect(lambda v: self.lbl_denoise.setText(f"{v}%"))
        self.sl_deess.valueChanged.connect(lambda v: self.lbl_deess.setText(f"{v / 10.0:.1f} dB"))
        self.sl_gate.valueChanged.connect(lambda v: self.lbl_gate.setText(f"{v} dB"))
        self._load_dsp_into_controls(init_dsp)
        self._sync_target_visibility()

        lay.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch(1)

        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setAutoDefault(False)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_041", "Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setDefault(True)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            dlg_ref = weakref.ref(self)
            QTimer.singleShot(0, lambda r=dlg_ref: _safe_center_dialog(r))

    def _sync_hotkey_ui(self) -> None:
        if self._hotkey:
            self.hk_btn.setText(f"⌨ {self._hotkey}")
            self.hk_clear_btn.setVisible(True)
        else:
            self.hk_btn.setText(tr("vp.row.hotkey_add_tip", "Призначити гарячу клавішу для швидкого перемикання"))
            self.hk_clear_btn.setVisible(False)

    def _on_capture_hotkey(self) -> None:
        if self._hook is None:
            return
        from .input_and_network import HotkeyCaptureDialog

        pname = self.name_edit.text().strip() or str(self._preset.get("name", ""))
        dlg = HotkeyCaptureDialog(
            self._hook,
            self._hotkey,
            tr("vp.hotkey.dlg_title", "Бінд для пресету «{name}»", name=pname),
            self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.recorded_hotkey is not None:
            self._hotkey = dlg.recorded_hotkey.strip()
            self._sync_hotkey_ui()

    def _on_clear_hotkey(self) -> None:
        self._hotkey = ""
        self._sync_hotkey_ui()

    def _load_dsp_into_controls(self, dsp: Dict[str, Any]) -> None:
        self.sl_volume.setValue(int(round(float(dsp.get("volume", 100)))))
        self.chk_speed.setChecked(bool(dsp.get("speed_enabled", False)))
        self.sl_speed.setValue(int(round(float(dsp.get("speed_rate", 1.0)) * 100)))
        self.chk_pitch.setChecked(bool(dsp.get("pitch_enabled", False)))
        self.sl_pitch.setValue(int(round(float(dsp.get("pitch_steps", 0.0)) * 10)))
        self.chk_denoise.setChecked(bool(dsp.get("denoise_enabled", False)))
        self.sl_denoise.setValue(int(round(float(dsp.get("denoise_prop", 0.0)) * 100)))
        self.chk_deess.setChecked(bool(dsp.get("deess_enabled", False)))
        self.sl_deess.setValue(int(round(float(dsp.get("deess_db", -6.0)) * 10)))
        self.chk_gate.setChecked(bool(dsp.get("gate_enabled", False)))
        self.sl_gate.setValue(int(round(float(dsp.get("gate_db", -45.0)))))
        self.lbl_volume.setText(f"{self.sl_volume.value()}%")
        self.lbl_speed.setText(f"{self.sl_speed.value() / 100.0:.2f}x")
        self.lbl_pitch.setText(f"{self.sl_pitch.value() / 10.0:+.1f} st")
        self.lbl_denoise.setText(f"{self.sl_denoise.value()}%")
        self.lbl_deess.setText(f"{self.sl_deess.value() / 10.0:.1f} dB")
        self.lbl_gate.setText(f"{self.sl_gate.value()} dB")

    def _reset_dsp_controls(self) -> None:
        self._load_dsp_into_controls(self._default_dsp)

    def _collect_dsp(self) -> Dict[str, Any]:
        any_fx = (
            self.chk_speed.isChecked()
            or self.chk_pitch.isChecked()
            or self.chk_denoise.isChecked()
            or self.chk_deess.isChecked()
            or self.chk_gate.isChecked()
        )
        return {
            "volume": self.sl_volume.value(),
            "enabled": any_fx,
            "speed_enabled": self.chk_speed.isChecked(),
            "speed_rate": round(self.sl_speed.value() / 100.0, 2),
            "pitch_enabled": self.chk_pitch.isChecked(),
            "pitch_steps": round(self.sl_pitch.value() / 10.0, 1),
            "denoise_enabled": self.chk_denoise.isChecked(),
            "denoise_prop": round(self.sl_denoise.value() / 100.0, 2),
            "deess_enabled": self.chk_deess.isChecked(),
            "deess_db": round(self.sl_deess.value() / 10.0, 1),
            "gate_enabled": self.chk_gate.isChecked(),
            "gate_db": float(self.sl_gate.value()),
        }

    def _on_save(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(
                self,
                tr("vp.edit_dlg.title", "Редагувати пресет голосу"),
                tr("vp.edit_dlg.err_empty_name", "Введіть назву пресету."),
            )
            self.name_edit.setFocus()
            return
        self.accept()

    def _populate_engine_and_voice_combos(self) -> None:
        self.engine_combo.blockSignals(True)
        self.engine_combo.clear()
        found_saved = False
        for eng in self._available_engines:
            eid = str(eng.get("id", "") or "").strip()
            etitle = str(eng.get("title", "") or eid).strip()
            if not eid:
                continue
            self.engine_combo.addItem(etitle, eid)
            if eid == self._engine_id:
                found_saved = True
        if self._engine_id and not found_saved:
            self.engine_combo.addItem(self._engine_title_fallback or self._engine_id, self._engine_id)
        idx = self.engine_combo.findData(self._engine_id)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        elif self.engine_combo.count() > 0:
            self.engine_combo.setCurrentIndex(0)
        self.engine_combo.blockSignals(False)
        self._populate_voice_combo_for_engine(
            str(self.engine_combo.currentData() or self._engine_id or "").strip(),
            preferred_voice=self._voice_id,
        )

    def _populate_voice_combo_for_engine(self, engine_id: str, preferred_voice: str = "") -> None:
        self.voice_combo.blockSignals(True)
        self.voice_combo.clear()
        eng_entry = next(
            (e for e in self._available_engines if str(e.get("id", "") or "").strip() == engine_id),
            None,
        )
        voices = list((eng_entry or {}).get("voices") or [])
        found_pref = False
        for v in voices:
            vid = str(v.get("id", "") or "").strip()
            vname = str(v.get("name", "") or vid).strip()
            if not vid:
                continue
            self.voice_combo.addItem(vname, vid)
            if vid == preferred_voice:
                found_pref = True
        if preferred_voice and not found_pref:
            self.voice_combo.addItem(preferred_voice, preferred_voice)
        idx = self.voice_combo.findData(preferred_voice)
        if idx >= 0:
            self.voice_combo.setCurrentIndex(idx)
        elif self.voice_combo.count() > 0:
            self.voice_combo.setCurrentIndex(0)
        self.voice_combo.blockSignals(False)

    def _on_engine_combo_changed(self, _idx: int) -> None:
        cur_eng = str(self.engine_combo.currentData() or "").strip()
        pref = self._voice_id if cur_eng == self._engine_id else ""
        self._populate_voice_combo_for_engine(cur_eng, preferred_voice=pref)
        self._update_dsp_header()

    def _update_dsp_header(self) -> None:
        base_title = tr("vp.edit_dlg.dsp_header", "Налаштування звучання (DSP)")
        if self.chk_apply_to_all.isChecked():
            self._dsp_hdr_lbl.setText(base_title)
        else:
            eng_txt = self.engine_combo.currentText().strip()
            self._dsp_hdr_lbl.setText(f"{base_title} — {eng_txt}" if eng_txt else base_title)

    def _sync_target_visibility(self, _checked: Optional[bool] = None) -> None:
        show_target = not self.chk_apply_to_all.isChecked()
        self.target_box.setVisible(show_target)
        self._update_dsp_header()
        lay = self.layout()
        if lay is not None:
            lay.activate()
        hint_h = max(480, self.sizeHint().height())
        if self.isVisible():
            self.resize(max(self.width(), 620), hint_h)
        else:
            self.resize(620, hint_h)

    def get_result(self) -> Dict[str, Any]:
        return {
            "name": self.name_edit.text().strip(),
            "hotkey": self._hotkey,
            "apply_to_all": self.chk_apply_to_all.isChecked(),
            "engine": str(self.engine_combo.currentData() or self._engine_id or "").strip(),
            "voice": str(self.voice_combo.currentData() or self._voice_id or "").strip(),
            "dsp": self._collect_dsp(),
        }
