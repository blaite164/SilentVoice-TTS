"""ui/main_window/widgets.py — Кастомні віджети, комбобокси, спінбокси та контейнери головного вікна."""

from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox as QtComboBox,
    QDoubleSpinBox as QtDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox as QtSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr

from ui.dialogs import SmoothDragReorderListWidget, clamp_combo_popup_to_screen


GENDER_ROLE = Qt.ItemDataRole.UserRole + 10


class VoiceGenderDelegate(QStyledItemDelegate):
    """Малює елементи випадаючого списку з кольоровою позначкою статі: Ж (рожева) або М (синя)."""

    def paint(self, painter: QPainter, option, index) -> None:
        opt = option
        self.initStyleOption(opt, index)
        gender = str(index.data(GENDER_ROLE) or "")
        text = str(opt.text or "")

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if opt.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(opt.rect, QColor("#635BFF"))
        elif opt.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(opt.rect, QColor("#363F59"))
        else:
            painter.fillRect(opt.rect, QColor("#252B3D"))

        r = opt.rect.adjusted(8, 0, -8, 0)
        badge_w = 18 if gender in ("female", "male") else 0

        max_text_w = max(16, r.width() - (badge_w + 5 if badge_w else 0))
        painter.setPen(QColor("#F8FAFC"))
        painter.setFont(opt.font)
        fm = painter.fontMetrics()
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max_text_w)
        text_rect = r.adjusted(0, 0, -(badge_w + 5) if badge_w else 0, 0)
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        if gender in ("female", "male"):
            letter = tr("voice.gender_f", "Ж") if gender == "female" else tr("voice.gender_m", "М")
            color = QColor("#F472B6") if gender == "female" else QColor("#38BDF8")
            b_font = QFont(opt.font)
            b_font.setBold(True)
            painter.setFont(b_font)
            painter.setPen(color)
            drawn_w = min(max_text_w, fm.horizontalAdvance(elided))
            badge_x = r.left() + drawn_w + 6
            badge_rect = r.adjusted(badge_x - r.left(), 0, 0, 0)
            painter.drawText(badge_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), letter)

        painter.restore()


class VoiceComboBox(QtComboBox):
    """Сучасний випадаючий список без стандартної сірої кнопки Windows, з підтримкою позначок 'Ж' (рожева) та 'М' (синя)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setItemDelegate(VoiceGenderDelegate(self))
        self.setMinimumHeight(33)
        self.setMinimumWidth(0)
        self.setSizeAdjustPolicy(QtComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)

    def add_gender_item(self, text: str, data, gender: str = "") -> None:
        self.addItem(text, data)
        idx = self.count() - 1
        self.setItemData(idx, gender, GENDER_ROLE)

    def wheelEvent(self, event) -> None:
        event.ignore()

    def showPopup(self) -> None:
        super().showPopup()
        clamp_combo_popup_to_screen(self)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = self.rect().adjusted(1, 1, -1, -1)
        le = self.lineEdit()
        is_focused = self.hasFocus() or (le is not None and le.hasFocus())
        border_col = QColor("#7C5CFF") if (is_focused or self.underMouse()) else QColor("#3E4766")
        painter.setBrush(QColor("#1B1F2D"))
        painter.setPen(QPen(border_col, 1.0))
        painter.drawRoundedRect(rect, 8, 8)

        is_compact = self.width() <= 64
        arrow_w = 14 if is_compact else 22

        if not self.isEditable():
            idx = self.currentIndex()
            full_text = self.currentText()
            gender = str(self.itemData(idx, GENDER_ROLE) or "") if idx >= 0 else ""

            content_rect = rect.adjusted(6 if is_compact else 10, 0, -(arrow_w + 3), 0)
            badge_w = 16 if gender in ("female", "male") else 0
            max_text_w = max(12, content_rect.width() - (badge_w + 5 if badge_w else 0))

            painter.setPen(QColor("#F8FAFC"))
            painter.setFont(self.font())
            fm = painter.fontMetrics()
            elided = fm.elidedText(full_text, Qt.TextElideMode.ElideRight, max_text_w)
            painter.drawText(content_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

            if gender in ("female", "male"):
                letter = tr("voice.gender_f", "Ж") if gender == "female" else tr("voice.gender_m", "М")
                color = QColor("#F472B6") if gender == "female" else QColor("#38BDF8")
                b_font = QFont(self.font())
                b_font.setBold(True)
                painter.setFont(b_font)
                painter.setPen(color)
                drawn_w = min(max_text_w, fm.horizontalAdvance(elided))
                badge_rect = content_rect.adjusted(drawn_w + 5, 0, 0, 0)
                painter.drawText(badge_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), letter)

        # Охайна роздільна лінія та стрілочка справа
        x_div = rect.right() - arrow_w
        if not is_compact:
            painter.setPen(QPen(QColor("#323A54"), 1.0))
            painter.drawLine(x_div, rect.top() + 5, x_div, rect.bottom() - 5)

        arrow_col = QColor("#C7D2FE") if self.underMouse() else QColor("#94A3B8")
        cx = x_div + arrow_w / 2.0
        cy = rect.top() + rect.height() / 2.0
        chev = QPainterPath()
        chev.moveTo(cx - 3.6, cy - 1.8)
        chev.lineTo(cx, cy + 2.2)
        chev.lineTo(cx + 3.6, cy - 1.8)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(arrow_col, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(chev)
        painter.end()


class ModelComboBox(QtComboBox):
    """Editable model selector with a wide, clearly visible drop-down button."""

    _DROP_WIDTH = 44

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet(
            "QComboBox { combobox-popup: 0; }"
            "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; "
            "width: 44px; border-left: 1px solid #323A54; "
            "border-top-right-radius: 8px; border-bottom-right-radius: 8px; background-color: #23283B; }"
            "QComboBox::drop-down:hover { background-color: #384263; }"
            "QComboBox::down-arrow { image: none; width: 0px; height: 0px; }"
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(
            QPen(
                QColor("#F8FAFC" if self.underMouse() else "#C7D2FE"),
                2.0,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        cx = self.width() - self._DROP_WIDTH / 2
        cy = self.height() / 2
        chevron = QPainterPath()
        chevron.moveTo(cx - 4.5, cy - 2.0)
        chevron.lineTo(cx, cy + 2.5)
        chevron.lineTo(cx + 4.5, cy - 2.0)
        painter.drawPath(chevron)
        painter.end()

    def showPopup(self) -> None:
        super().showPopup()
        clamp_combo_popup_to_screen(self)


def _paint_spinbox_arrows(widget: QWidget, hover_part: int) -> None:
    """Малює акуратні сучасні кнопки збільшення/зменшення для числових полів без застарілих 3D-рамок Windows."""
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    w = widget.width()
    h = widget.height()
    btn_w = 24
    x_div = w - btn_w - 1
    mid_y = h // 2

    # Фон області кнопок справа, щоб стандартні кнопки ніколи не проглядали
    bg_rect = QRect(x_div, 2, btn_w - 1, h - 4)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#23283B"))
    painter.drawRoundedRect(bg_rect, 6, 6)

    up_rect = QRect(x_div + 1, 2, btn_w - 3, mid_y - 2)
    down_rect = QRect(x_div + 1, mid_y, btn_w - 3, h - mid_y - 2)

    if hover_part == 1:
        painter.setBrush(QColor("#384263"))
        painter.drawRoundedRect(up_rect, 4, 4)
    elif hover_part == 2:
        painter.setBrush(QColor("#384263"))
        painter.drawRoundedRect(down_rect, 4, 4)

    painter.setPen(QPen(QColor("#38415E"), 1.0))
    painter.drawLine(x_div, 3, x_div, h - 3)
    painter.drawLine(x_div + 2, mid_y, w - 3, mid_y)

    cx = up_rect.center().x() + 0.5
    up_cy = up_rect.center().y() + 0.5
    dn_cy = down_rect.center().y() + 0.5

    up_path = QPainterPath()
    up_path.moveTo(cx - 3.5, up_cy + 1.8)
    up_path.lineTo(cx, up_cy - 1.8)
    up_path.lineTo(cx + 3.5, up_cy + 1.8)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor("#FFFFFF") if hover_part == 1 else QColor("#CBD5E1"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(up_path)

    dn_path = QPainterPath()
    dn_path.moveTo(cx - 3.5, dn_cy - 1.8)
    dn_path.lineTo(cx, dn_cy + 1.8)
    dn_path.lineTo(cx + 3.5, dn_cy - 1.8)
    painter.setPen(QPen(QColor("#FFFFFF") if hover_part == 2 else QColor("#CBD5E1"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(dn_path)
    painter.end()


class ModernSpinBox(QtSpinBox):
    """Числове поле без старих 3D-кнопок Windows, з сучасними векторними стрілками ▴ / ▾."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setMouseTracking(True)
        self.setMinimumHeight(33)
        self.setMinimumWidth(92)
        self.setStyleSheet("padding-right: 26px;")
        self._hover_part = 0  # 0 = none, 1 = up, 2 = down

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        _paint_spinbox_arrows(self, self._hover_part)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if pos.x() >= self.width() - 25:
            part = 1 if pos.y() < self.height() / 2 else 2
        else:
            part = 0
        if part != self._hover_part:
            self._hover_part = part
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_part != 0:
            self._hover_part = 0
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().x() >= self.width() - 25:
            if event.position().y() < self.height() / 2:
                self.stepUp()
            else:
                self.stepDown()
            event.accept()
            self.update()
            return
        super().mousePressEvent(event)


class ModernDoubleSpinBox(QtDoubleSpinBox):
    """Дробове числове поле (напр. 1.00x) без старих 3D-кнопок Windows, з векторними стрілками ▴ / ▾."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setMouseTracking(True)
        self.setMinimumHeight(33)
        self.setMinimumWidth(96)
        self.setStyleSheet("padding-right: 26px;")
        self._hover_part = 0

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        _paint_spinbox_arrows(self, self._hover_part)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if pos.x() >= self.width() - 25:
            part = 1 if pos.y() < self.height() / 2 else 2
        else:
            part = 0
        if part != self._hover_part:
            self._hover_part = part
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_part != 0:
            self._hover_part = 0
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().x() >= self.width() - 25:
            if event.position().y() < self.height() / 2:
                self.stepUp()
            else:
                self.stepDown()
            event.accept()
            self.update()
            return
        super().mousePressEvent(event)


QComboBox = VoiceComboBox
QSpinBox = ModernSpinBox
QDoubleSpinBox = ModernDoubleSpinBox


class _TabScrollArrowButton(QToolButton):
    """Повністю прозора кнопка-стрілка прокрутки вкладок без фону та рамки."""

    def __init__(self, direction: str, parent=None) -> None:
        super().__init__(parent)
        self._direction = direction
        self.setFixedSize(22, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("background: transparent; border: none; padding: 0px;")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self.isDown():
            color = QColor("#8A84FF")
        elif self.underMouse():
            color = QColor("#FFFFFF")
        else:
            color = QColor("#CBD5E1")
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        path = QPainterPath()
        if self._direction == "left":
            path.moveTo(cx + 2.5, cy - 4.5)
            path.lineTo(cx - 2.5, cy)
            path.lineTo(cx + 2.5, cy + 4.5)
        else:
            path.moveTo(cx - 2.5, cy - 4.5)
            path.lineTo(cx + 2.5, cy)
            path.lineTo(cx - 2.5, cy + 4.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        )
        painter.drawPath(path)
        painter.end()


class _TabStripScrollArea(QScrollArea):
    """Горизонтальна смуга вкладок із прокруткою коліщатком миші без видимих скролбарів."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(36)
        self.setObjectName("tabStripScroll")
        self.setStyleSheet("QScrollArea#tabStripScroll { background: transparent; border: none; }")
        self.viewport().setObjectName("tabStripViewport")
        self.viewport().setStyleSheet("QWidget#tabStripViewport { background: transparent; }")

    def wheelEvent(self, event) -> None:
        hbar = self.horizontalScrollBar()
        if hbar.maximum() > 0:
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta:
                hbar.setValue(max(0, min(hbar.maximum(), hbar.value() - int(delta * 0.5))))
                event.accept()
                return
        super().wheelEvent(event)


class ScrollableTabWidget(QWidget):
    """Вкладки з окремими прозорими стрілками прокрутки зліва і справа, які ховаються на краях."""

    currentChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tab_buttons: List[QPushButton] = []
        self._current_index: int = -1
        self._updating_arrows: bool = False
        self._drag_armed: bool = False
        self._drag_active: bool = False
        self._drag_origin_global_x: float = 0.0
        self._drag_start_scroll: int = 0
        self._drag_source_btn: Optional[QPushButton] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(0, 0, 0, 0)
        bar_row.setSpacing(2)
        self._bar_row = bar_row

        self._scroll_left_btn = _TabScrollArrowButton("left", self)
        self._scroll_left_btn.setToolTip(tr("ui.tabs.scroll_left", "Прокрутити вкладки вліво"))
        self._scroll_left_btn.clicked.connect(lambda: self._scroll_tabs(-1))
        self._scroll_left_btn.hide()
        bar_row.addWidget(self._scroll_left_btn)

        self._tab_scroll = _TabStripScrollArea(self)
        self._tab_strip = QWidget(self._tab_scroll)
        self._tab_strip.setObjectName("tabStripContainer")
        self._tab_strip.setStyleSheet("QWidget#tabStripContainer { background: transparent; }")
        self._tab_strip_layout = QHBoxLayout(self._tab_strip)
        self._tab_strip_layout.setContentsMargins(0, 0, 0, 0)
        self._tab_strip_layout.setSpacing(4)
        self._tab_strip_layout.addStretch(1)
        self._tab_scroll.setWidget(self._tab_strip)
        bar_row.addWidget(self._tab_scroll, 1)

        self._scroll_right_btn = _TabScrollArrowButton("right", self)
        self._scroll_right_btn.setToolTip(tr("ui.tabs.scroll_right", "Прокрутити вкладки вправо"))
        self._scroll_right_btn.clicked.connect(lambda: self._scroll_tabs(1))
        self._scroll_right_btn.hide()
        bar_row.addWidget(self._scroll_right_btn)
        root.addLayout(bar_row)

        pane = QFrame(self)
        pane.setObjectName("scrollTabPane")
        pane_lay = QVBoxLayout(pane)
        pane_lay.setContentsMargins(0, 0, 0, 0)
        pane_lay.setSpacing(0)
        self._stack = QStackedWidget(pane)
        pane_lay.addWidget(self._stack)
        root.addWidget(pane, 1)

        hbar = self._tab_scroll.horizontalScrollBar()
        hbar.rangeChanged.connect(lambda _min, _max: self._update_scroll_buttons())
        hbar.valueChanged.connect(lambda _val: self._update_scroll_buttons())
        self._tab_scroll.viewport().installEventFilter(self)
        self._tab_strip.installEventFilter(self)

    def _tabs_total_width(self) -> int:
        if not self._tab_buttons:
            return 0
        spacing = max(0, self._tab_strip_layout.spacing())
        total = 0
        for btn in self._tab_buttons:
            btn.ensurePolished()
            total += btn.sizeHint().width()
        total += spacing * max(0, len(self._tab_buttons) - 1)
        return total

    def _update_scroll_buttons(self) -> None:
        if self._updating_arrows:
            return
        self._updating_arrows = True
        try:
            hbar = self._tab_scroll.horizontalScrollBar()
            full_w = self.width()
            content_w = self._tabs_total_width()
            if full_w <= 0 or content_w <= full_w:
                if self._scroll_left_btn.isVisible():
                    self._scroll_left_btn.setVisible(False)
                if self._scroll_right_btn.isVisible():
                    self._scroll_right_btn.setVisible(False)
                if hbar.value() != 0:
                    hbar.setValue(0)
                return

            arrow_slot = self._scroll_right_btn.width() + max(0, self._bar_row.spacing())
            max_one_arrow = max(1, content_w - max(1, full_w - arrow_slot))
            val = hbar.value()

            if val <= 0:
                show_left, show_right = False, True
            elif val >= max_one_arrow:
                show_left, show_right = True, False
            else:
                show_left, show_right = True, True

            if self._scroll_left_btn.isVisible() != show_left:
                self._scroll_left_btn.setVisible(show_left)
            if self._scroll_right_btn.isVisible() != show_right:
                self._scroll_right_btn.setVisible(show_right)
        finally:
            self._updating_arrows = False

    def _scroll_tabs(self, direction: int) -> None:
        hbar = self._tab_scroll.horizontalScrollBar()
        step = max(140, min(240, int(self._tab_scroll.viewport().width() * 0.55)))
        if direction > 0:
            target = min(hbar.maximum(), hbar.value() + step)
        else:
            target = max(0, hbar.value() - step)
        hbar.setValue(target)
        self._update_scroll_buttons()

    def addTab(self, widget: QWidget, label: str) -> int:
        idx = self._stack.addWidget(widget)
        btn = QPushButton(label, self._tab_strip)
        btn.setProperty("class", "scrollTabBtn")
        btn.setProperty("active", "false")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        btn.setFixedHeight(36)
        btn.installEventFilter(self)
        btn.clicked.connect(lambda _checked=False, i=idx: self.setCurrentIndex(i))
        self._tab_strip_layout.insertWidget(self._tab_strip_layout.count() - 1, btn)
        self._tab_buttons.append(btn)
        if self._current_index < 0:
            self.setCurrentIndex(0)
        QTimer.singleShot(0, self._update_scroll_buttons)
        return idx

    def count(self) -> int:
        return self._stack.count()

    def currentIndex(self) -> int:
        return self._current_index

    def currentWidget(self) -> Optional[QWidget]:
        return self._stack.currentWidget()

    def widget(self, idx: int) -> Optional[QWidget]:
        return self._stack.widget(idx)

    def tabText(self, idx: int) -> str:
        if 0 <= idx < len(self._tab_buttons):
            return self._tab_buttons[idx].text()
        return ""

    def setTabText(self, idx: int, label: str) -> None:
        if 0 <= idx < len(self._tab_buttons):
            self._tab_buttons[idx].setText(label)
            QTimer.singleShot(0, self._update_scroll_buttons)

    def setCurrentIndex(self, idx: int) -> None:
        if not (0 <= idx < self._stack.count()):
            return
        changed = idx != self._current_index
        self._current_index = idx
        self._stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._tab_buttons):
            want = "true" if i == idx else "false"
            if btn.property("active") != want:
                btn.setProperty("active", want)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self._tab_scroll.ensureWidgetVisible(self._tab_buttons[idx], 16, 0)
        self._update_scroll_buttons()
        if changed:
            self.currentChanged.emit(idx)

    def setCurrentWidget(self, widget: QWidget) -> None:
        idx = self._stack.indexOf(widget)
        if idx >= 0:
            self.setCurrentIndex(idx)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_scroll_buttons()
        QTimer.singleShot(0, self._update_scroll_buttons)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_scroll_buttons()
        QTimer.singleShot(0, self._update_scroll_buttons)

    def _reset_drag_state(self) -> Tuple[bool, Optional[QPushButton]]:
        was_drag = self._drag_active
        src_btn = self._drag_source_btn
        self._drag_armed = False
        self._drag_active = False
        self._drag_source_btn = None
        self._tab_scroll.viewport().unsetCursor()
        if src_btn is not None:
            src_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if was_drag:
                src_btn.setDown(False)
        return was_drag, src_btn

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._tab_scroll.viewport() or obj is self._tab_strip or obj in self._tab_buttons:
            et = event.type()
            if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if self._tab_scroll.horizontalScrollBar().maximum() > 0:
                    self._drag_armed = True
                    self._drag_active = False
                    self._drag_origin_global_x = float(event.globalPosition().x())
                    self._drag_start_scroll = int(self._tab_scroll.horizontalScrollBar().value())
                    self._drag_source_btn = obj if isinstance(obj, QPushButton) else None
                return False
            if et == QEvent.Type.MouseMove and self._drag_armed:
                if not (event.buttons() & Qt.MouseButton.LeftButton):
                    self._reset_drag_state()
                    return False
                dx = float(event.globalPosition().x()) - self._drag_origin_global_x
                if not self._drag_active and abs(dx) >= 6.0:
                    self._drag_active = True
                    if self._drag_source_btn is not None:
                        self._drag_source_btn.setDown(False)
                        self._drag_source_btn.setCursor(Qt.CursorShape.ClosedHandCursor)
                    self._tab_scroll.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                if self._drag_active:
                    hbar = self._tab_scroll.horizontalScrollBar()
                    target = max(0, min(hbar.maximum(), int(round(self._drag_start_scroll - dx))))
                    hbar.setValue(target)
                    self._update_scroll_buttons()
                    return True
            if et == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and self._drag_armed:
                was_drag, _ = self._reset_drag_state()
                if was_drag:
                    return True
                return False
        return super().eventFilter(obj, event)


class _NativeSpinBoxModernizer(QObject):
    """Перетворює вбудовані Qt-спінбокси (наприклад, у QColorDialog) на сучасні з векторними стрілками."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if not isinstance(obj, (QtSpinBox, QtDoubleSpinBox)):
            return False
        et = event.type()
        if et == QEvent.Type.Paint:
            obj.removeEventFilter(self)
            QApplication.sendEvent(obj, event)
            obj.installEventFilter(self)
            _paint_spinbox_arrows(obj, int(obj.property("_sv_hover") or 0))
            return True
        if et == QEvent.Type.MouseMove:
            pos = event.position()
            part = (1 if pos.y() < obj.height() / 2 else 2) if pos.x() >= obj.width() - 25 else 0
            if part != int(obj.property("_sv_hover") or 0):
                obj.setProperty("_sv_hover", part)
                obj.update()
        elif et == QEvent.Type.Leave:
            if int(obj.property("_sv_hover") or 0) != 0:
                obj.setProperty("_sv_hover", 0)
                obj.update()
        elif et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if event.position().x() >= obj.width() - 25:
                if event.position().y() < obj.height() / 2:
                    obj.stepUp()
                else:
                    obj.stepDown()
                obj.update()
                return True
        return False


def _modernize_child_spinboxes(root: QWidget) -> None:
    flt = _NativeSpinBoxModernizer(root)
    for sp in root.findChildren(QAbstractSpinBox):
        if isinstance(sp, (ModernSpinBox, ModernDoubleSpinBox)):
            continue
        sp.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        sp.setMouseTracking(True)
        sp.setMinimumHeight(30)
        sp.setStyleSheet("padding-right: 26px;")
        sp.installEventFilter(flt)


class _VoicePresetListWidget(SmoothDragReorderListWidget):
    """Список пресетів голосу з перетягуванням та плавним автоскролом."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setSpacing(3)
        self.setStyleSheet(
            "QListWidget { background-color: #1B1F2D; border: 1px solid #38415E; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { background-color: #262C3F; border: 1px solid #38415E; border-radius: 8px; margin: 1px 0px; }"
            "QListWidget::item:selected { border-color: #7C5CFF; background-color: #2D354E; }"
            "QListWidget::item:hover { border-color: #5B6791; }"
        )

    def sizeHint(self) -> QSize:
        return QSize(220, max(54, self.minimumHeight()))

    def minimumSizeHint(self) -> QSize:
        return QSize(180, max(54, self.minimumHeight()))

    def fit_rows_to_viewport(self) -> None:
        vp_w = self.viewport().width()
        if vp_w <= 20:
            return
        sp = max(0, int(self.spacing()))
        fallback_w = max(20, vp_w - sp * 2)
        compact_badges = fallback_w < 440
        for i in range(self.count()):
            it = self.item(i)
            if it is None:
                continue
            w = self.itemWidget(it)
            if w is None:
                continue
            hk_badge = getattr(w, "_hk_badge", None)
            if hk_badge is not None:
                hk_badge.setVisible(not compact_badges)
            rect = self.visualItemRect(it)
            target_w = max(20, rect.width() - 2) if rect.width() > 22 else max(20, fallback_w - 2)
            target_h = max(20, rect.height() - 4) if rect.height() > 24 else (it.sizeHint().height() or 44)
            w.resize(target_w, target_h)
            lay = w.layout()
            if lay is not None:
                lay.invalidate()
                lay.activate()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.fit_rows_to_viewport)

    def updateGeometries(self) -> None:
        super().updateGeometries()
        self.fit_rows_to_viewport()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_rows_to_viewport()


class _QuickPhraseButton(QPushButton):
    """Дворядокова кнопка швидкої фрази, яка скорочує текст під ширину колонки без горизонтального скролу."""

    def __init__(self, line1: str, line2: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._line1 = line1
        self._line2 = line2
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._update_elided_text()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        h = fm.lineSpacing() * 2 + 10
        return QSize(180, max(38, h))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elided_text()

    def _update_elided_text(self) -> None:
        avail_w = max(40, self.width() - 8) if self.width() > 20 else 220
        fm = QFontMetrics(self.font())
        el1 = fm.elidedText(self._line1, Qt.TextElideMode.ElideRight, avail_w)
        el2 = fm.elidedText(self._line2, Qt.TextElideMode.ElideRight, avail_w)
        super().setText(f"{el1}\n{el2}" if el2 else el1)


class _QuickPhraseScrollArea(QScrollArea):
    """Внутрішня область прокрутки сітки 3×9: при ≤9 рядках прокручує сторінку, при >9 — сам блок."""

    def wheelEvent(self, event) -> None:
        sb = self.verticalScrollBar()
        if self.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff or sb.maximum() <= 0:
            event.ignore()
            return
        dy = event.angleDelta().y()
        if (dy > 0 and sb.value() <= sb.minimum()) or (dy < 0 and sb.value() >= sb.maximum()):
            event.ignore()
            return
        super().wheelEvent(event)


class _NoWheelWidgetFilter(QObject):
    """Блокує зміну значення числового поля коліщатком і передає прокрутку сторінці."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel and isinstance(obj, QWidget):
            event.ignore()
            parent = obj.parentWidget()
            while parent is not None:
                if isinstance(parent, QAbstractScrollArea):
                    QApplication.sendEvent(parent.viewport(), event)
                    break
                parent = parent.parentWidget()
            return True
        return False


class _TelegramConnectWidthSync(QObject):
    """Match the Telegram button to the rendered buttons in the row above."""

    def __init__(self, card: QFrame, guide_btn: QPushButton, delete_btn: QPushButton,
                 connect_btn: QPushButton, spacing: int):
        super().__init__(card)
        self._card = card
        self._guide_btn = guide_btn
        self._delete_btn = delete_btn
        self._connect_btn = connect_btn
        self._spacing = spacing
        card.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._card and event.type() in (
            QEvent.Type.Show,
            QEvent.Type.Resize,
            QEvent.Type.LayoutRequest,
        ):
            QTimer.singleShot(0, self._sync_width)
        return super().eventFilter(watched, event)

    def _sync_width(self) -> None:
        if not self._card.isVisible():
            return
        guide_width = self._guide_btn.width()
        delete_width = self._delete_btn.width()
        if guide_width > 0 and delete_width > 0:
            self._connect_btn.setFixedWidth(guide_width + self._spacing + delete_width)


def _disable_wheel_scroll(widget: QWidget) -> None:
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    flt = _NoWheelWidgetFilter(widget)
    widget.installEventFilter(flt)
    le = widget.findChild(QLineEdit)
    if le is not None:
        le.installEventFilter(flt)


class _VoiceDropCard(QFrame):
    """Card supporting drag-and-drop selection of a reference voice audio file."""

    _AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".m4a")

    def __init__(self, on_file_dropped, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_file_dropped = on_file_dropped
        self.setAcceptDrops(True)

    @classmethod
    def _first_audio_url(cls, mime_data) -> str:
        if mime_data is None or not mime_data.hasUrls():
            return ""
        for url in mime_data.urls():
            local = url.toLocalFile()
            if local and local.lower().endswith(cls._AUDIO_EXTS):
                return local
        return ""

    def dragEnterEvent(self, event) -> None:
        if self._first_audio_url(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        path = self._first_audio_url(event.mimeData())
        if path:
            event.acceptProposedAction()
            self._on_file_dropped(path)
            return
        super().dropEvent(event)


class CreditsFlowLayout(QLayout):
    """Lay out credits in one left-aligned row, or two rows when space is short."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(10)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        margins = self.contentsMargins()
        available = max(0, width - margins.left() - margins.right())
        sizes = [item.sizeHint() for item in self._items]
        if not sizes:
            return margins.top() + margins.bottom()
        one_row_width = sum(size.width() for size in sizes) + self.spacing() * (len(sizes) - 1)
        if available >= one_row_width:
            content_height = max(size.height() for size in sizes)
        else:
            content_height = max(sizes[0].height(), sizes[1].height()) + self.spacing() + sizes[2].height()
        return margins.top() + content_height + margins.bottom()

    def sizeHint(self) -> QSize:
        margins = self.contentsMargins()
        sizes = [item.sizeHint() for item in self._items]
        return QSize(
            margins.left() + sum(size.width() for size in sizes) + self.spacing() * max(0, len(sizes) - 1) + margins.right(),
            margins.top() + max((size.height() for size in sizes), default=0) + margins.bottom(),
        )

    def minimumSize(self) -> QSize:
        margins = self.contentsMargins()
        sizes = [item.minimumSize() for item in self._items]
        if len(sizes) >= 3:
            width = max(sizes[0].width() + sizes[1].width() + self.spacing(), sizes[2].width())
        else:
            width = sum(size.width() for size in sizes) + self.spacing() * max(0, len(sizes) - 1)
        height = max((size.height() for size in sizes), default=0)
        return QSize(margins.left() + width + margins.right(), margins.top() + height + margins.bottom())

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        if not self._items:
            return
        margins = self.contentsMargins()
        x = rect.x() + margins.left()
        y = rect.y() + margins.top()
        available = rect.width() - margins.left() - margins.right()
        sizes = [item.sizeHint() for item in self._items]
        one_row_width = sum(size.width() for size in sizes) + self.spacing() * (len(sizes) - 1)
        if available >= one_row_width:
            for item, size in zip(self._items, sizes):
                item.setGeometry(QRect(x, y, size.width(), size.height()))
                x += size.width() + self.spacing()
        else:
            first_height = max(sizes[0].height(), sizes[1].height())
            for item, size in zip(self._items[:2], sizes[:2]):
                item.setGeometry(QRect(x, y, size.width(), size.height()))
                x += size.width() + self.spacing()
            self._items[2].setGeometry(
                QRect(rect.x() + margins.left(), y + first_height + self.spacing(), sizes[2].width(), sizes[2].height())
            )


class _AudioDivider(QFrame):
    """Тонкий роздільник із дробовою товщиною лінії для блоку звуку."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(3)
        self.setStyleSheet("background: transparent; border: none; margin-top: 2px; margin-bottom: 2px;")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor("#323B52"))
        pen.setWidthF(1.5)
        painter.setPen(pen)
        y = self.height() / 2.0
        painter.drawLine(QPointF(0.0, y), QPointF(float(self.width()), y))
