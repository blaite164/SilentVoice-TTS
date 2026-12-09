"""ui/overlay_window/input_window.py — Плаваюче інтерактивне вікно вводу та режим OCR-результату."""

from __future__ import annotations

import math
import time
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.omnivoice_tags import OmniVoiceTagSpec
from core.win_api import (
    bring_window_topmost,
    get_foreground_hwnd,
    restore_foreground_hwnd,
    set_window_capture_excluded,
    set_window_transitions_disabled,
)

from .common import (
    calc_screen_relative_offsets,
    config,
    resolve_screen_by_name,
)
from .tag_picker import ReactionInputController


class _ExpandingInputEdit(QPlainTextEdit):
    """Багаторядкове поле вводу, яке масштабується під розмір вікна; Enter озвучує, Shift+Enter переносить рядок."""

    returnPressed = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setTabChangesFocus(True)
        self.on_key_press_intercept: Optional[Callable[[QKeyEvent], bool]] = None
        self.on_block_tab_focus: Optional[Callable[[], bool]] = None

    def focusNextPrevChild(self, next_child: bool) -> bool:
        if self.on_block_tab_focus is not None and self.on_block_tab_focus():
            return False
        return super().focusNextPrevChild(next_child)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, value: str) -> None:
        self.setPlainText(value)

    def end(self, _mark: bool = False) -> None:
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.on_key_press_intercept is not None and self.on_key_press_intercept(event):
            return
        if event.key() == Qt.Key.Key_Escape:
            win = self.window()
            if win is not None:
                win.keyPressEvent(event)
                return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            event.accept()
            self.returnPressed.emit()
            return
        super().keyPressEvent(event)


class FallbackInputWindow(QWidget):
    """
    Інтерактивне вікно 2 — активне вікно з полем вводу та кнопками керування.
    Відкривається одразу з активним фокусом у полі вводу (можна одразу писати),
    підтримує перетягування, зміну розміру за краї/кути зі збереженням розмірів та режим спілкування.
    """

    _RESIZE_MARGIN = 7
    _DEFAULT_INPUT_WIDTH = 560
    _DEFAULT_INPUT_HEIGHT = 136
    _OCR_LOADING_WIDTH = 420
    _OCR_LOADING_HEIGHT = 116

    text_submitted = Signal(str)
    cancelled = Signal()
    open_state_changed = Signal(bool)
    position_changed = Signal(int, int)
    stop_requested = Signal()
    repeat_requested = Signal()
    live_text_changed = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None, ocr_mode: bool = False) -> None:
        super().__init__(parent)
        self._ocr_mode: bool = bool(ocr_mode)
        self.setWindowTitle("SilentVoice OCR Input" if self._ocr_mode else "SilentVoice Interactive Input")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 100)
        self._prev_hwnd: int = 0
        self._continuous_mode: bool = False
        self._drag_start_pos: Optional[QPoint] = None
        self._win_start_pos: Optional[QPoint] = None
        self._resize_edges: str = ""
        self._resize_start_pos: Optional[QPoint] = None
        self._resize_start_geom: Optional[QRect] = None
        self._suppress_size_save: bool = False
        self._ocr_has_user_resize: bool = False
        self._saved_draft_text: str = ""
        self._saved_draft_expires_at: float = 0.0
        self._last_theme_key: Optional[tuple] = None
        self._last_edit_theme_key: Optional[tuple] = None
        self._last_el_op: Optional[int] = None
        self._bg_paint_color = QColor(19, 21, 31, 199)
        self._border_paint_color = QColor(124, 92, 255, 135)

        self._size_save_timer = QTimer(self)
        self._size_save_timer.setSingleShot(True)
        self._size_save_timer.setInterval(150)
        self._size_save_timer.timeout.connect(self._persist_window_size)

        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(25)
        self._focus_timer.timeout.connect(self._apply_delayed_focus)

        self._copy_feedback_timer = QTimer(self)
        self._copy_feedback_timer.setSingleShot(True)
        self._copy_feedback_timer.setInterval(1200)
        self._copy_feedback_timer.timeout.connect(self._reset_copy_btn_icon)

        self.container = QWidget(self)
        self.container.setObjectName("fallbackContainer")
        self.container.setMouseTracking(True)

        lay = QVBoxLayout(self.container)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)

        # Верхній рядок: порожня зона перетягування + компактні квадратні іконки керування
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(5)

        self.top_lbl = QLabel("", self.container)
        self.top_lbl.setMouseTracking(True)
        self.top_lbl.setCursor(Qt.CursorShape.SizeAllCursor)
        top_row.addWidget(self.top_lbl, 1)

        def _make_top_btn(icon: str, obj_name: str, tip: str, slot) -> QPushButton:
            btn = QPushButton(icon, self.container)
            btn.setObjectName(obj_name)
            btn.setFixedSize(24, 24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            top_row.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
            return btn

        self.reaction_btn = _make_top_btn(
            "🎭",
            "toolBtn",
            tr("overlay.reaction_btn_tooltip", "Звукові команди та реакції (/ \\ | • Tab — вставити)"),
            self._on_reaction_btn_clicked,
        )
        self.copy_btn = _make_top_btn(
            "📋",
            "toolBtn",
            tr("ocr.window.copy_tooltip", "Скопіювати текст (або виділену частину)"),
            self._on_copy_clicked,
        )
        speak_tip = (
            tr("ocr.window.speak_tooltip", "Озвучити текст (або виділену частину) (Enter)")
            if self._ocr_mode
            else tr("overlay.speak_tooltip", "Озвучити написаний текст (Enter)")
        )
        self.send_btn = _make_top_btn("🔊", "sendBtn", speak_tip, self._on_submit)
        self.repeat_btn = _make_top_btn("🔁", "toolBtn", tr("overlay.repeat_tooltip", "Повторити останню озвучену фразу"), self._on_repeat_clicked)
        self.stop_btn = _make_top_btn("🛑", "toolBtn", tr("overlay.stop_tooltip", "Зупинити поточну фразу. Три швидкі кліки очистять усю чергу."), self._on_stop_clicked)
        self.close_btn = _make_top_btn("✕", "closeBtn", tr("overlay.close_tooltip", "Закрити вікно (Esc)"), self._on_close_clicked)

        lay.addLayout(top_row)
        self.copy_btn.setVisible(self._ocr_mode)

        # Основна область: багаторядкове масштабоване поле вводу на всю ширину й висоту
        self.input_edit = _ExpandingInputEdit(self.container)
        self._reaction_ctrl = ReactionInputController(
            self.input_edit,
            anchor_widget=self,
            prefer_below=False,
            manual_style="menu_mini",
            manual_anchor_widget=self.reaction_btn,
            hide_on_focus_out=False,
            on_live_text_changed=self.live_text_changed.emit,
            picker_parent=self if self._ocr_mode else None,
            parent=self,
        )
        self._tag_picker = self._reaction_ctrl._tag_picker
        self.input_edit.on_key_press_intercept = self._reaction_ctrl.handle_key_press
        self.input_edit.on_block_tab_focus = (
            lambda: self._reaction_ctrl._tag_picker.isVisible() and bool(self._reaction_ctrl._tag_matches)
        )
        self.input_edit.returnPressed.connect(self._on_submit)
        lay.addWidget(self.input_edit, 1)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.addWidget(self.container)

        if self._ocr_mode:
            saved_ocr_size = self._get_saved_ocr_custom_size()
            if saved_ocr_size is not None:
                self._resize_without_persisting(*saved_ocr_size)
            else:
                self._resize_without_persisting(self._OCR_LOADING_WIDTH, self._OCR_LOADING_HEIGHT)
        else:
            raw_w = int(config.get("overlay_input_width", self._DEFAULT_INPUT_WIDTH) or self._DEFAULT_INPUT_WIDTH)
            raw_h = int(config.get("overlay_input_height", self._DEFAULT_INPUT_HEIGHT) or self._DEFAULT_INPUT_HEIGHT)
            w, h = self._clamp_normal_size(raw_w, raw_h)
            self._resize_without_persisting(w, h)
        # Статичні стилі кнопок і контейнера встановлюються один раз, щоб повзунки вигляду не перепарсювали QSS усього дерева
        self.container.setStyleSheet(
            """
            QWidget#fallbackContainer {
                background: transparent;
                border: none;
            }
            QLabel {
                color: rgba(203, 213, 225, 210);
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#sendBtn {
                background-color: rgba(99, 91, 255, 170);
                color: #FFFFFF;
                border: 1px solid rgba(129, 123, 255, 150);
                border-radius: 6px;
                padding: 0px;
                font-size: 12px;
                font-weight: 700;
                text-align: center;
            }
            QPushButton#sendBtn:hover {
                background-color: rgba(117, 110, 255, 220);
            }
            QPushButton#toolBtn {
                background-color: rgba(46, 53, 75, 150);
                color: #E2E8F0;
                border: 1px solid rgba(69, 80, 115, 130);
                border-radius: 6px;
                padding: 0px;
                font-size: 12px;
                font-weight: 600;
                text-align: center;
            }
            QPushButton#toolBtn:hover {
                background-color: rgba(58, 67, 94, 210);
                border-color: rgba(124, 92, 255, 200);
                color: #FFFFFF;
            }
            QPushButton#closeBtn {
                background-color: rgba(58, 36, 48, 150);
                color: #FCA5A5;
                border: 1px solid rgba(110, 50, 68, 130);
                border-radius: 6px;
                padding: 0px 0px 1px 0px;
                font-size: 12px;
                font-weight: 700;
                text-align: center;
            }
            QPushButton#closeBtn:hover {
                background-color: rgba(153, 27, 27, 220);
                color: #FFFFFF;
            }
            """
        )
        self.apply_theme_from_config()
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.container.installEventFilter(self)
        self.top_lbl.installEventFilter(self)

    @staticmethod
    def _set_widget_opacity(widget: QWidget, opacity: float) -> None:
        eff = widget.graphicsEffect()
        if not isinstance(eff, QGraphicsOpacityEffect):
            eff = QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(eff)
        eff.setOpacity(opacity)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        painter.setBrush(self._bg_paint_color)
        painter.setPen(QPen(self._border_paint_color, 2.0))
        painter.drawRoundedRect(rect, 12.0, 12.0)
        painter.end()

    def apply_theme_from_config(self) -> None:
        if self._ocr_mode:
            bg_hex = str(config.get("ocr_window_bg_color", "#13151F"))
            border_hex = str(config.get("ocr_window_border_color", "#7C5CFF"))
            text_hex = str(config.get("ocr_window_text_color", "#FFFFFF"))
            font_sz = max(10, min(36, int(config.get("ocr_window_font_size", 18))))
            bg_op = max(0, min(100, int(config.get("ocr_window_bg_opacity", 78))))
            text_op = max(0, min(100, int(config.get("ocr_window_text_opacity", 100))))
            el_op = max(15, min(100, int(config.get("ocr_window_elements_opacity", 100))))
        else:
            bg_hex = str(config.get("overlay_bg_color", "#13151F"))
            border_hex = str(config.get("overlay_border_color", "#7C5CFF"))
            text_hex = str(config.get("overlay_text_color", "#FFFFFF"))
            font_sz = max(14, min(28, int(config.get("overlay_font_size", 18))))
            bg_op = max(0, min(100, int(config.get("overlay_bg_opacity", 78))))
            text_op = max(0, min(100, int(config.get("overlay_text_opacity", 100))))
            el_op = max(15, min(100, int(config.get("overlay_elements_opacity", 30))))
        theme_key = (bg_hex, border_hex, text_hex, font_sz, bg_op, text_op, el_op)
        if theme_key == self._last_theme_key:
            return
        self._last_theme_key = theme_key
        el_alpha = el_op / 100.0

        bg_col = QColor(bg_hex)
        bg_col.setAlpha(int(255 * bg_op / 100.0))
        brd_col = QColor(border_hex)
        brd_col.setAlpha(int(180 * el_alpha))
        if bg_col != self._bg_paint_color or brd_col != self._border_paint_color:
            self._bg_paint_color = bg_col
            self._border_paint_color = brd_col
            self.update()

        edit_key = (text_hex, font_sz, text_op, el_op)
        if edit_key != self._last_edit_theme_key:
            self._last_edit_theme_key = edit_key
            txt_col = QColor(text_hex)
            txt_alpha = int(255 * (text_op / 100.0) * el_alpha)
            rgba_txt = f"rgba({txt_col.red()}, {txt_col.green()}, {txt_col.blue()}, {txt_alpha})"
            edit_bg_alpha = int(145 * el_alpha)
            edit_brd_alpha = int(115 * el_alpha)
            edit_focus_alpha = int(185 * el_alpha)
            self.input_edit.setStyleSheet(
                f"""
                QPlainTextEdit {{
                    background-color: rgba(20, 24, 38, {edit_bg_alpha});
                    color: {rgba_txt};
                    border: 1px solid rgba(124, 92, 255, {edit_brd_alpha});
                    border-radius: 8px;
                    padding: 6px 10px;
                    font-size: {font_sz}px;
                    font-weight: 600;
                }}
                QPlainTextEdit:focus {{
                    border: 1.5px solid rgba(138, 132, 255, {edit_focus_alpha});
                }}
                QScrollBar:vertical {{
                    width: 6px;
                    background: transparent;
                    margin: 2px 0px;
                }}
                QScrollBar::handle:vertical {{
                    background: rgba(148, 163, 184, 110);
                    border-radius: 3px;
                    min-height: 20px;
                }}
                QScrollBar::handle:vertical:hover {{
                    background: rgba(124, 92, 255, 190);
                }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                    height: 0px;
                    background: transparent;
                }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                    background: transparent;
                }}
                """
            )

        if self.input_edit.graphicsEffect() is not None:
            self.input_edit.setGraphicsEffect(None)
        if el_op != self._last_el_op:
            self._last_el_op = el_op
            for widget in (self.reaction_btn, self.copy_btn, self.send_btn, self.repeat_btn, self.stop_btn, self.close_btn):
                self._set_widget_opacity(widget, el_alpha)
        self._update_continuous_ui()

    def retranslate_ui(self) -> None:
        """Оновлює всі тексти і підказки інтерактивного вікна вводу при зміні мови інтерфейсу на льоту."""
        self.reaction_btn.setText("🎭")
        self.reaction_btn.setToolTip(tr("overlay.reaction_btn_tooltip", "Звукові команди та реакції (/ \\ | • Tab — вставити)"))
        self.copy_btn.setText("📋")
        self.copy_btn.setToolTip(tr("ocr.window.copy_tooltip", "Скопіювати текст (або виділену частину)"))
        self.send_btn.setText("🔊")
        self.send_btn.setToolTip(
            tr("ocr.window.speak_tooltip", "Озвучити текст (або виділену частину) (Enter)")
            if self._ocr_mode
            else tr("overlay.speak_tooltip", "Озвучити написаний текст (Enter)")
        )
        self.repeat_btn.setText("🔁")
        self.repeat_btn.setToolTip(tr("overlay.repeat_tooltip", "Повторити останню озвучену фразу"))
        self.stop_btn.setText("🛑")
        self.stop_btn.setToolTip(tr("overlay.stop_tooltip", "Зупинити поточну фразу. Три швидкі кліки очистять усю чергу."))
        self.close_btn.setText("✕")
        self.close_btn.setToolTip(tr("overlay.close_tooltip", "Закрити вікно (Esc)"))
        self.input_edit.setPlaceholderText("")
        self._update_continuous_ui()

    def set_continuous_mode(self, enabled: bool) -> None:
        self._continuous_mode = enabled
        self._update_continuous_ui()

    def _update_continuous_ui(self) -> None:
        if not self._ocr_mode:
            self.top_lbl.setText("")

    def _apply_delayed_focus(self) -> None:
        if self.isVisible():
            self.activateWindow()
            self.input_edit.setFocus()

    def _reset_copy_btn_icon(self) -> None:
        self.copy_btn.setText("📋")

    def _selected_or_all_text(self) -> str:
        cursor = self.input_edit.textCursor()
        if cursor.hasSelection():
            sel = cursor.selectedText().replace("\u2029", "\n").strip()
            if sel:
                return sel
        return self.input_edit.text().strip()

    def _on_copy_clicked(self) -> None:
        txt = self._selected_or_all_text()
        if txt:
            cb = QGuiApplication.clipboard()
            if cb is not None:
                cb.setText(txt)
            self.copy_btn.setText("✓")
            self._copy_feedback_timer.start()
        self.input_edit.setFocus()

    def _on_repeat_clicked(self) -> None:
        self.repeat_requested.emit()
        self.input_edit.setFocus()

    def _on_stop_clicked(self) -> None:
        self.stop_requested.emit()
        self.input_edit.setFocus()

    def _on_close_clicked(self) -> None:
        self.close_and_restore_focus()
        self.cancelled.emit()

    def _screen_cfg_key(self) -> str:
        return "ocr_window_screen_name" if self._ocr_mode else "overlay_screen_name"

    def _x_offset_cfg_key(self) -> str:
        return "ocr_window_x_offset" if self._ocr_mode else "overlay_x_offset"

    def _y_offset_cfg_key(self) -> str:
        return "ocr_window_y_offset" if self._ocr_mode else "overlay_y_offset"

    def _width_cfg_key(self) -> str:
        return "ocr_window_width" if self._ocr_mode else "overlay_input_width"

    def _height_cfg_key(self) -> str:
        return "ocr_window_height" if self._ocr_mode else "overlay_input_height"

    def _default_y_offset(self) -> int:
        return 140 if self._ocr_mode else 85

    def _is_draggable(self) -> bool:
        if self._ocr_mode:
            return bool(config.get("ocr_window_draggable", True))
        return bool(config.get("overlay_draggable", False))

    def _get_saved_ocr_custom_size(self) -> Optional[tuple[int, int]]:
        w = int(config.get("ocr_window_width", 0) or 0)
        h = int(config.get("ocr_window_height", 0) or 0)
        if w > 0 and h > 0:
            return self._clamp_normal_size(w, h)
        return None

    def reposition_only(self) -> None:
        """Оновлює позицію вікна за збереженим екраном і зміщенням без крадіжки фокусу чи стирання тексту."""
        screen = resolve_screen_by_name(str(config.get(self._screen_cfg_key(), "") or ""))
        if not screen:
            return
        geom = screen.geometry()
        x_offset = int(config.get(self._x_offset_cfg_key(), 0) or 0)
        y_offset = int(config.get(self._y_offset_cfg_key(), self._default_y_offset()))
        x = geom.x() + (geom.width() - self.width()) // 2 + x_offset
        y = geom.y() + geom.height() - self.height() - y_offset
        clamped_x = max(geom.x() + 5, min(geom.x() + geom.width() - self.width() - 5, x))
        clamped_y = max(geom.y() + 5, min(geom.y() + geom.height() - self.height() - 5, y))
        target_pos = QPoint(clamped_x, clamped_y)
        if self.pos() != target_pos:
            self.move(target_pos)
        if self._tag_picker.isVisible():
            self._sync_tag_picker()

    @property
    def _tag_matches(self) -> list[OmniVoiceTagSpec]:
        return self._reaction_ctrl._tag_matches

    @property
    def _picker_manual_open(self) -> bool:
        return self._reaction_ctrl._picker_manual_open

    def sync_reaction_button_visibility(self) -> None:
        if hasattr(self, "reaction_btn"):
            self.reaction_btn.setVisible(bool(self._reaction_ctrl.active_specs()))

    def _close_tag_picker(self) -> None:
        self._reaction_ctrl.close_picker()

    def _on_reaction_btn_clicked(self) -> None:
        self._reaction_ctrl.toggle_manual_picker()

    def _sync_tag_picker(self) -> None:
        self._reaction_ctrl.sync_picker()

    def _resolve_target_screen_avail(self) -> QRect:
        screen = resolve_screen_by_name(str(config.get(self._screen_cfg_key(), "") or ""))
        if screen is not None:
            for attr in ("availableGeometry", "geometry"):
                getter = getattr(screen, attr, None)
                if callable(getter):
                    rect = getter()
                    if isinstance(rect, QRect) and rect.width() > 0 and rect.height() > 0:
                        return rect
        return QRect(0, 0, 1440, 900)

    def _clamp_normal_size(self, w: int, h: int) -> tuple[int, int]:
        avail = self._resolve_target_screen_avail()
        max_w = max(self.minimumWidth(), min(960, int(avail.width() * 0.72)))
        max_h = max(self.minimumHeight(), min(460, int(avail.height() * 0.55)))
        cw = max(self.minimumWidth(), min(max_w, int(w)))
        ch = max(self.minimumHeight(), min(max_h, int(h)))
        return cw, ch

    def _resize_without_persisting(self, w: int, h: int) -> None:
        self._suppress_size_save = True
        try:
            if self.width() != w or self.height() != h:
                self.resize(w, h)
            if self._size_save_timer.isActive():
                self._size_save_timer.stop()
        finally:
            self._suppress_size_save = False

    def _calc_ocr_size_for_text(self, text: str) -> tuple[int, int]:
        avail = self._resolve_target_screen_avail()
        min_w = 380
        max_w = max(460, min(640, int(avail.width() * 0.48)))
        min_h = 124
        max_h = max(220, min(400, int(avail.height() * 0.48)))
        clean = str(text or "").strip()
        if not clean:
            return min(self._OCR_LOADING_WIDTH, max_w), min_h

        font = QFont(self.input_edit.font())
        font_sz = max(10, min(36, int(config.get("ocr_window_font_size", 18))))
        font.setPixelSize(font_sz)
        font.setWeight(QFont.Weight.DemiBold)
        chrome_w = 62
        chrome_h = 72
        metrics = QFontMetrics(font)
        longest_px = max((metrics.horizontalAdvance(ln) for ln in clean.splitlines()), default=0)
        target_w = max(min_w, min(max_w, longest_px + chrome_w))

        doc = QTextDocument()
        doc.setDefaultFont(font)
        doc.setDocumentMargin(4.0)
        doc.setPlainText(clean)
        doc.setTextWidth(float(max(120, target_w - chrome_w)))
        doc_h = int(math.ceil(doc.size().height()))
        target_h = max(min_h, min(max_h, doc_h + chrome_h))
        return target_w, target_h

    def _sync_window_size_and_theme_for_show(self) -> None:
        if not self._ocr_mode:
            raw_w = int(config.get("overlay_input_width", self._DEFAULT_INPUT_WIDTH) or self._DEFAULT_INPUT_WIDTH)
            raw_h = int(config.get("overlay_input_height", self._DEFAULT_INPUT_HEIGHT) or self._DEFAULT_INPUT_HEIGHT)
            w, h = self._clamp_normal_size(raw_w, raw_h)
            self._resize_without_persisting(w, h)
        self.apply_theme_from_config()
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.reposition_only()

    def open_and_focus(self, continuous: Optional[bool] = None) -> None:
        self._prev_hwnd = get_foreground_hwnd()
        self._focus_timer.stop()
        if continuous is not None:
            self._continuous_mode = continuous
        else:
            self._continuous_mode = bool(config.get("continuous_chat_mode", False))
        self._sync_window_size_and_theme_for_show()

        self._reaction_ctrl.clear_picked_cache()
        self.input_edit.clear()
        draft = ""
        if bool(config.get("save_draft_on_close", True)) and self._saved_draft_text and time.monotonic() <= self._saved_draft_expires_at:
            draft = self._saved_draft_text
        self._saved_draft_text = ""
        self._saved_draft_expires_at = 0.0
        if draft:
            self.input_edit.setText(draft)
            self.input_edit.end(False)
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
            self.repaint()
            self.setWindowOpacity(1.0)
        else:
            self.setWindowOpacity(1.0)
            self.repaint()
        restore_foreground_hwnd(hwnd)
        self.raise_()
        self.activateWindow()
        self.input_edit.setFocus()
        self._focus_timer.start()

    def show_ocr_preview(self) -> None:
        """Показує немодальний приклад вікна OCR для налаштування оформлення й позиції."""
        if not self._ocr_mode:
            return
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._reset_copy_btn_icon()
        self.apply_theme_from_config()
        self.copy_btn.setEnabled(True)
        self.send_btn.setEnabled(True)
        self.top_lbl.setText("")
        sample = tr(
            "ocr.window.preview_sample",
            "Привіт! Ось так виглядатиме вікно розпізнаного тексту (OCR).\n"
            "Ви можете змінити шрифт, кольори, прозорість або перетягнути його мишкою.",
        )
        if not self.isVisible() or not self.input_edit.text().strip():
            self.input_edit.setText(sample)
        saved_ocr_size = self._get_saved_ocr_custom_size()
        if saved_ocr_size is not None:
            tw, th = saved_ocr_size
        else:
            tw, th = self._calc_ocr_size_for_text(self.input_edit.text() or sample)
        self._resize_without_persisting(tw, th)
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.reposition_only()

        self._reset_ocr_modality_on_hide()
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        bring_window_topmost(hwnd)
        self.repaint()
        self.raise_()
        self._sync_tag_picker()
        self.open_state_changed.emit(True)

    def _sync_ocr_modality_for_show(self) -> None:
        if not self._ocr_mode or self.isVisible():
            return
        active_modal = QApplication.activeModalWidget()
        want = (
            Qt.WindowModality.ApplicationModal
            if (active_modal is not None and active_modal is not self)
            else Qt.WindowModality.NonModal
        )
        if self.windowModality() != want:
            self.setWindowModality(want)

    def _reset_ocr_modality_on_hide(self) -> None:
        if self._ocr_mode and self.windowModality() != Qt.WindowModality.NonModal:
            self.setWindowModality(Qt.WindowModality.NonModal)

    def hide_instantly_for_capture(self) -> None:
        """Миттєво прибирає вікно з екрана й апаратно виключає його із захвату без DWM-анімації."""
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._close_tag_picker()
        if self.testAttribute(Qt.WidgetAttribute.WA_WState_Created) or self.isVisible():
            hwnd = int(self.winId())
            set_window_transitions_disabled(hwnd, True)
            set_window_capture_excluded(hwnd, True)
        self.setWindowOpacity(0.0)
        self.hide()
        self._reset_ocr_modality_on_hide()
        self.open_state_changed.emit(False)

    def open_for_ocr_loading(self) -> None:
        """Відкриває OCR-вікно у стилі активного вікна вводу з індикатором розпізнавання."""
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._reset_copy_btn_icon()
        self.copy_btn.setEnabled(False)
        self.send_btn.setEnabled(False)
        saved_ocr_size = self._get_saved_ocr_custom_size()
        if saved_ocr_size is not None:
            self._resize_without_persisting(*saved_ocr_size)
        else:
            avail = self._resolve_target_screen_avail()
            load_w = min(self._OCR_LOADING_WIDTH, max(self.minimumWidth(), int(avail.width() * 0.42)))
            load_h = self._OCR_LOADING_HEIGHT
            self._resize_without_persisting(load_w, load_h)
        self._sync_window_size_and_theme_for_show()
        self._reaction_ctrl.clear_picked_cache()
        self.input_edit.clear()
        self.top_lbl.setText(tr("ocr.dialog.recognizing", "⏳ Розпізнавання..."))

        self._sync_ocr_modality_for_show()
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        bring_window_topmost(hwnd)
        self.repaint()
        restore_foreground_hwnd(hwnd)
        self.raise_()
        self.activateWindow()
        self.input_edit.setFocus()
        self._focus_timer.start()

    def show_ocr_preview(self) -> None:
        """Показує немодальний приклад вікна OCR для налаштування оформлення й позиції."""
        if not self._ocr_mode:
            return
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._reset_copy_btn_icon()
        self.apply_theme_from_config()
        self.copy_btn.setEnabled(True)
        self.send_btn.setEnabled(True)
        self.top_lbl.setText("")
        sample = tr(
            "ocr.window.preview_sample",
            "Привіт! Ось так виглядатиме вікно розпізнаного тексту (OCR).\n"
            "Ви можете змінити шрифт, кольори, прозорість або перетягнути його мишкою.",
        )
        if not self.isVisible() or not self.input_edit.text().strip():
            self.input_edit.setText(sample)
        saved_ocr_size = self._get_saved_ocr_custom_size()
        if saved_ocr_size is not None:
            tw, th = saved_ocr_size
        else:
            tw, th = self._calc_ocr_size_for_text(self.input_edit.text() or sample)
        self._resize_without_persisting(tw, th)
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.reposition_only()

        self._reset_ocr_modality_on_hide()
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        bring_window_topmost(hwnd)
        self.repaint()
        self.raise_()
        self._sync_tag_picker()
        self.open_state_changed.emit(True)

    def set_ocr_result(self, text: str, elapsed_ms: int = 0, error: str = "") -> None:
        """Підставляє розпізнаний текст (або помилку/порожній статус) в OCR-вікно."""
        _ = elapsed_ms
        self.apply_theme_from_config()
        self.copy_btn.setEnabled(True)
        self.send_btn.setEnabled(True)
        err = str(error or "").strip()
        clean = str(text or "").strip()
        if err:
            self.top_lbl.setText(tr("ocr.dialog.error_status", "⚠️ Помилка"))
            self.input_edit.setText(err)
        elif clean:
            self.top_lbl.setText("")
            self.input_edit.setText(clean)
            self.input_edit.end(False)
        else:
            self.top_lbl.setText(tr("ocr.dialog.empty_status", "Текст не знайдено"))
            self.input_edit.clear()

        saved_ocr_size = self._get_saved_ocr_custom_size()
        if saved_ocr_size is not None:
            tw, th = saved_ocr_size
        else:
            tw, th = self._calc_ocr_size_for_text(err if err else clean)
        self._resize_without_persisting(tw, th)
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.reposition_only()

        self._sync_ocr_modality_for_show()
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        bring_window_topmost(hwnd)
        self.repaint()
        restore_foreground_hwnd(hwnd)
        self.raise_()
        self.activateWindow()
        self.input_edit.setFocus()
        self._focus_timer.start()

    def show_ocr_preview(self) -> None:
        """Показує немодальний приклад вікна OCR для налаштування оформлення й позиції."""
        if not self._ocr_mode:
            return
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._reset_copy_btn_icon()
        self.apply_theme_from_config()
        self.copy_btn.setEnabled(True)
        self.send_btn.setEnabled(True)
        self.top_lbl.setText("")
        sample = tr(
            "ocr.window.preview_sample",
            "Привіт! Ось так виглядатиме вікно розпізнаного тексту (OCR).\n"
            "Ви можете змінити шрифт, кольори, прозорість або перетягнути його мишкою.",
        )
        if not self.isVisible() or not self.input_edit.text().strip():
            self.input_edit.setText(sample)
        saved_ocr_size = self._get_saved_ocr_custom_size()
        if saved_ocr_size is not None:
            tw, th = saved_ocr_size
        else:
            tw, th = self._calc_ocr_size_for_text(self.input_edit.text() or sample)
        self._resize_without_persisting(tw, th)
        self.sync_draggable_cursor()
        self.sync_reaction_button_visibility()
        self.reposition_only()

        self._reset_ocr_modality_on_hide()
        hwnd = int(self.winId())
        set_window_transitions_disabled(hwnd, True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        bring_window_topmost(hwnd)
        self.repaint()
        self.raise_()

    def update_capture_affinity(self) -> None:
        if self.isVisible():
            set_window_capture_excluded(int(self.winId()), bool(config.get("hide_from_capture", False)))
        self._tag_picker.update_capture_affinity()

    def close_and_restore_focus(self, save_draft: bool = True) -> None:
        self._continuous_mode = False
        self._focus_timer.stop()
        self._copy_feedback_timer.stop()
        self._close_tag_picker()
        if self._size_save_timer.isActive():
            self._size_save_timer.stop()
        if (not self._ocr_mode) or self._ocr_has_user_resize:
            self._persist_window_size()
        cur_txt = self.input_edit.text()
        if (not self._ocr_mode) and save_draft and bool(config.get("save_draft_on_close", True)) and cur_txt.strip():
            ttl = max(1, min(300, int(config.get("draft_keep_ttl_sec", 10) or 10)))
            self._saved_draft_text = cur_txt
            self._saved_draft_expires_at = time.monotonic() + float(ttl)
        else:
            self._saved_draft_text = ""
            self._saved_draft_expires_at = 0.0
        if self._ocr_mode:
            self.top_lbl.setText("")
            self._reset_copy_btn_icon()
        self.input_edit.clear()
        if self.isVisible():
            self.repaint()
        self.hide()
        self.open_state_changed.emit(False)
        if self._prev_hwnd:
            QTimer.singleShot(30, lambda: restore_foreground_hwnd(self._prev_hwnd))

    def _expand_text_for_submit(self, raw_text: str) -> str:
        return self._reaction_ctrl.expand_for_submit(raw_text)

    def _on_submit(self) -> None:
        if self._ocr_mode:
            raw_text = self._selected_or_all_text()
            text = self._expand_text_for_submit(raw_text) if raw_text else ""
            if text:
                self.text_submitted.emit(text)
            self.input_edit.setFocus()
            return

        raw_text = self.input_edit.text().strip()
        text = self._expand_text_for_submit(raw_text) if raw_text else ""
        is_cont = self._continuous_mode or bool(config.get("continuous_chat_mode", False))
        if is_cont:
            self._close_tag_picker()
            self._reaction_ctrl.clear_picked_cache()
            self._saved_draft_text = ""
            self._saved_draft_expires_at = 0.0
            self.input_edit.clear()
            self.input_edit.setFocus()
            if text:
                self.text_submitted.emit(text)
            return

        self.close_and_restore_focus(save_draft=False)
        self._reaction_ctrl.clear_picked_cache()
        if text:
            self.text_submitted.emit(text)
        else:
            self.cancelled.emit()

    def insert_reaction_tag(self, tag: str) -> None:
        """Вставляє дружнє позначення команди (емодзі або `[команда]`) у позицію курсора поля вводу."""
        self._reaction_ctrl.insert_tag(tag)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self._tag_picker.isVisible():
                self._close_tag_picker()
                event.accept()
                return
            self.close_and_restore_focus()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)

    # ── Перетягування та зміна розміру вікна зі збереженням позиції та габаритів ──

    def _persist_window_size(self) -> None:
        config.update({
            self._width_cfg_key(): int(self.width()),
            self._height_cfg_key(): int(self.height()),
        })

    def _emit_position_from_current_pos(self) -> None:
        screen_name, x_off, y_off = calc_screen_relative_offsets(self.geometry())
        config.update(
            {
                self._screen_cfg_key(): screen_name,
                self._x_offset_cfg_key(): int(x_off),
                self._y_offset_cfg_key(): int(y_off),
            },
            auto_save=False,
        )
        self.position_changed.emit(int(x_off), int(y_off))

    def _hit_test_edges(self, local_pos: QPoint) -> str:
        m = self._RESIZE_MARGIN
        edges = ""
        if local_pos.y() <= m:
            edges += "t"
        elif local_pos.y() >= self.height() - m:
            edges += "b"
        if local_pos.x() <= m:
            edges += "l"
        elif local_pos.x() >= self.width() - m:
            edges += "r"
        return edges

    @staticmethod
    def _cursor_for_edges(edges: str) -> Optional[Qt.CursorShape]:
        if edges in ("tl", "br"):
            return Qt.CursorShape.SizeFDiagCursor
        if edges in ("tr", "bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if edges in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        if edges in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        return None

    def sync_draggable_cursor(self) -> None:
        draggable = self._is_draggable()
        self.top_lbl.setCursor(Qt.CursorShape.SizeAllCursor if draggable else Qt.CursorShape.ArrowCursor)

    def _update_hover_cursor(self, global_pos: QPoint) -> None:
        edges = self._hit_test_edges(self.mapFromGlobal(global_pos))
        cur = self._cursor_for_edges(edges)
        if cur is not None:
            self.setCursor(cur)
            self.container.setCursor(cur)
            self.top_lbl.setCursor(cur)
        else:
            self.unsetCursor()
            self.container.unsetCursor()
            self.sync_draggable_cursor()

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if watched in (getattr(self, "container", None), getattr(self, "top_lbl", None)) and isinstance(event, QMouseEvent):
            etype = event.type()
            if etype == QEvent.Type.MouseMove and not self._resize_edges and self._drag_start_pos is None:
                self._update_hover_cursor(event.globalPosition().toPoint())
            elif etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                gpos = event.globalPosition().toPoint()
                edges = self._hit_test_edges(self.mapFromGlobal(gpos))
                if edges:
                    self._resize_edges = edges
                    self._resize_start_pos = gpos
                    self._resize_start_geom = self.geometry()
                    return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._suppress_size_save:
            if self._ocr_mode:
                if self._resize_edges:
                    self._ocr_has_user_resize = True
                    self._size_save_timer.start()
            else:
                self._size_save_timer.start()
        if self._tag_picker.isVisible():
            self._sync_tag_picker()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._tag_picker.isVisible():
            self._sync_tag_picker()

    def hideEvent(self, event) -> None:
        self._close_tag_picker()
        self._reset_ocr_modality_on_hide()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._close_tag_picker()
        self._tag_picker.close()
        super().closeEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            gpos = event.globalPosition().toPoint()
            edges = self._hit_test_edges(self.mapFromGlobal(gpos))
            if edges:
                self._resize_edges = edges
                self._resize_start_pos = gpos
                self._resize_start_geom = self.geometry()
            elif self._is_draggable():
                self._drag_start_pos = gpos
                self._win_start_pos = self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        gpos = event.globalPosition().toPoint()
        if self._resize_edges and self._resize_start_pos is not None and self._resize_start_geom is not None:
            delta = gpos - self._resize_start_pos
            g = QRect(self._resize_start_geom)
            min_w, min_h = self.minimumWidth(), self.minimumHeight()
            if "l" in self._resize_edges:
                new_left = min(g.right() - min_w + 1, g.left() + delta.x())
                g.setLeft(new_left)
            if "r" in self._resize_edges:
                new_right = max(g.left() + min_w - 1, g.right() + delta.x())
                g.setRight(new_right)
            if "t" in self._resize_edges:
                new_top = min(g.bottom() - min_h + 1, g.top() + delta.y())
                g.setTop(new_top)
            if "b" in self._resize_edges:
                new_bottom = max(g.top() + min_h - 1, g.bottom() + delta.y())
                g.setBottom(new_bottom)
            self.setGeometry(g)
            self._emit_position_from_current_pos()
            event.accept()
            return
        if self._drag_start_pos is not None and self._win_start_pos is not None:
            delta = gpos - self._drag_start_pos
            self.move(self._win_start_pos + delta)
            self._emit_position_from_current_pos()
            event.accept()
            return
        self._update_hover_cursor(gpos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._resize_edges:
                if self._ocr_mode:
                    self._ocr_has_user_resize = True
                if self._size_save_timer.isActive():
                    self._size_save_timer.stop()
                self._persist_window_size()
            elif self._drag_start_pos is not None:
                config.schedule_save(0.15)
            self._resize_edges = ""
            self._resize_start_pos = None
            self._resize_start_geom = None
            self._drag_start_pos = None
            self._win_start_pos = None
            event.accept()
            return
        super().mouseReleaseEvent(event)
