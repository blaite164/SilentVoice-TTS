"""
ui/ocr_overlay.py — Оверлей виділення області на всіх моніторах (DPI-точний для 100–200%+,
включно зі змішаним масштабом та 130%) та плаваюче вікно результату OCR.
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.tts_manager import tts_manager
from ui.dialogs.common import DIALOG_STYLESHEET, center_dialog_on_screen


def map_logical_rect_to_pixmap(
    sel_rect: QRect,
    widget_size: QSize,
    pixmap_size: QSize,
) -> QRect:
    """
    Точно переводить логічний прямокутник виділення у фізичні пікселі знімка.
    Коректно працює на дробових масштабах Windows (125%, 130%, 150%, 175%) та кількох моніторах.
    """
    if sel_rect.isNull() or widget_size.width() <= 0 or widget_size.height() <= 0:
        return QRect()
    if pixmap_size.width() <= 0 or pixmap_size.height() <= 0:
        return QRect()

    norm = sel_rect.normalized()
    sx = float(pixmap_size.width()) / float(widget_size.width())
    sy = float(pixmap_size.height()) / float(widget_size.height())

    x1 = int(round(norm.left() * sx))
    y1 = int(round(norm.top() * sy))
    x2 = int(round((norm.left() + norm.width()) * sx))
    y2 = int(round((norm.top() + norm.height()) * sy))

    bounds = QRect(0, 0, pixmap_size.width(), pixmap_size.height())
    mapped = QRect(x1, y1, max(1, x2 - x1), max(1, y2 - y1)).intersected(bounds)
    return mapped


class _MonitorSnipOverlay(QWidget):
    """Заморожений знімок одного монітора для виділення області рамкою."""

    captured = Signal(QImage, QRect)
    cancelled = Signal()

    def __init__(self, screen_geom: QRect, screenshot: QPixmap) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._screen_geom = QRect(screen_geom)
        self._pixmap = screenshot
        self._dragging = False
        self._origin = QPoint()
        self._current = QPoint()

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(self._screen_geom)

    def _selection_rect(self) -> QRect:
        if not self._dragging and self._origin == self._current:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawPixmap(self.rect(), self._pixmap)

        sel = self._selection_rect()
        overlay_path = QPainterPath()
        overlay_path.addRect(self.rect())
        if sel.width() >= 2 and sel.height() >= 2:
            hole = QPainterPath()
            hole.addRect(sel)
            mask_path = overlay_path.subtracted(hole)
        else:
            mask_path = overlay_path
        painter.fillPath(mask_path, QColor(10, 14, 24, 138))

        if sel.width() >= 2 and sel.height() >= 2:
            pen = QPen(QColor("#7C74FF"), 2.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel.adjusted(0, 0, -1, -1))

            phys = map_logical_rect_to_pixmap(sel, self.size(), self._pixmap.size())
            dim_text = f"{phys.width()} × {phys.height()}"
            font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(dim_text) + 14
            th = fm.height() + 6
            bx = max(8, min(self.width() - tw - 8, sel.left()))
            by = sel.top() - th - 6
            if by < 8:
                by = min(self.height() - th - 8, sel.bottom() + 6)
            badge_rect = QRect(bx, by, tw, th)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(24, 28, 44, 225))
            painter.drawRoundedRect(badge_rect, 6, 6)
            painter.setPen(QColor("#E2E8F0"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, dim_text)
        else:
            hint = tr(
                "ocr.overlay.hint",
                "Виділіть текст на екрані мишкою • Esc або ПКМ — скасувати",
            )
            font = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            pw = min(self.width() - 32, fm.horizontalAdvance(hint) + 32)
            ph = fm.height() + 14
            pill_rect = QRect((self.width() - pw) // 2, 18, pw, ph)
            painter.setPen(QPen(QColor(124, 116, 255, 190), 1.2))
            painter.setBrush(QColor(22, 26, 40, 232))
            painter.drawRoundedRect(pill_rect, 10, 10)
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, hint)

        painter.end()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            self.cancelled.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            self._dragging = True
            self._origin = pos
            self._current = pos
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current = event.position().toPoint()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._current = event.position().toPoint()
            sel = self._selection_rect()
            if sel.width() < 6 or sel.height() < 6:
                self._origin = QPoint()
                self._current = QPoint()
                self.update()
                event.accept()
                return
            phys_rect = map_logical_rect_to_pixmap(sel, self.size(), self._pixmap.size())
            if phys_rect.width() < 6 or phys_rect.height() < 6:
                self.cancelled.emit()
                event.accept()
                return
            cropped = self._pixmap.copy(phys_rect).toImage()
            cropped.setDevicePixelRatio(1.0)
            self.captured.emit(cropped, self._screen_geom)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ScreenOcrCoordinator(QObject):
    """Керує одночасним замороженим виділенням на всіх підключених моніторах."""

    region_captured = Signal(QImage, QRect)
    cancelled = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._overlays: List[_MonitorSnipOverlay] = []

    @property
    def is_active(self) -> bool:
        return bool(self._overlays)

    def cancel_active(self) -> None:
        overlays = list(self._overlays)
        self._overlays.clear()
        for ov in overlays:
            try:
                ov.blockSignals(True)
                ov.close()
            except Exception:
                pass

    def start_capture(self) -> bool:
        self.cancel_active()
        screens = list(QGuiApplication.screens())
        if not screens:
            return False

        created: List[_MonitorSnipOverlay] = []
        for scr in screens:
            pixmap = scr.grabWindow(0)
            if pixmap.isNull():
                continue
            ov = _MonitorSnipOverlay(scr.geometry(), pixmap)
            ov.captured.connect(self._on_overlay_captured)
            ov.cancelled.connect(self._on_overlay_cancelled)
            created.append(ov)

        if not created:
            return False

        self._overlays = created
        cursor_pos = QGuiApplication.primaryScreen()
        from PySide6.QtGui import QCursor

        cur_pt = QCursor.pos()
        focus_ov = created[0]
        for ov in created:
            ov.show()
            ov.setGeometry(ov._screen_geom)
            if ov._screen_geom.contains(cur_pt):
                focus_ov = ov
        focus_ov.raise_()
        focus_ov.activateWindow()
        focus_ov.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        _ = cursor_pos
        return True

    def _on_overlay_captured(self, img: QImage, screen_geom: QRect) -> None:
        self.cancel_active()
        self.region_captured.emit(img, screen_geom)

    def _on_overlay_cancelled(self) -> None:
        self.cancel_active()
        self.cancelled.emit()


class OcrResultDialog(QDialog):
    """Плаваюче вікно результату OCR з редагуванням, копіюванням та озвученням."""

    speak_requested = Signal(str)
    recapture_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint,
        )
        self.setWindowTitle(tr("ocr.dialog.title", "Розпізнавання з екрана (OCR)"))
        self.setMinimumSize(460, 300)
        self.resize(540, 360)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title_lbl = QLabel(tr("ocr.dialog.header", "📷 Розпізнаний текст"))
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 15px; font-weight: 700;")
        hdr.addWidget(title_lbl)
        hdr.addStretch(1)

        self.status_lbl = QLabel()
        self.status_lbl.setStyleSheet("color: #AAB4C8; font-size: 12px;")
        hdr.addWidget(self.status_lbl)
        lay.addLayout(hdr)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText(
            tr("ocr.dialog.placeholder", "Тут з'явиться розпізнаний текст...")
        )
        self.text_edit.setStyleSheet(
            "QPlainTextEdit { background-color: #1B1F2D; color: #F8FAFC; border: 1px solid #3D4663; "
            "border-radius: 9px; padding: 10px 12px; font-size: 13.5px; }"
            "QPlainTextEdit:focus { border: 1px solid #7C5CFF; }"
        )
        self.text_edit.installEventFilter(self)
        lay.addWidget(self.text_edit, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.speak_btn = QPushButton(tr("ocr.dialog.speak_btn", "🔊 Озвучити"))
        self.speak_btn.setObjectName("primaryBtn")
        self.speak_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speak_btn.clicked.connect(self._on_speak_clicked)
        btn_row.addWidget(self.speak_btn)

        self.stop_btn = QPushButton(tr("reader.stop_btn", "⏹ Зупинити"))
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(tts_manager.stop_selection_tts)
        btn_row.addWidget(self.stop_btn)

        self.copy_btn = QPushButton(tr("ocr.dialog.copy_btn", "📋 Копіювати"))
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.clicked.connect(self._on_copy_clicked)
        btn_row.addWidget(self.copy_btn)

        btn_row.addStretch(1)

        self.recapture_btn = QPushButton(tr("ocr.dialog.again_btn", "📷 Ще раз"))
        self.recapture_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recapture_btn.clicked.connect(self._on_recapture_clicked)
        btn_row.addWidget(self.recapture_btn)

        lay.addLayout(btn_row)
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(
            lambda: self.copy_btn.setText(tr("ocr.dialog.copy_btn", "📋 Копіювати"))
        )

    def _active_text(self) -> str:
        cursor = self.text_edit.textCursor()
        if cursor.hasSelection():
            sel = cursor.selectedText().replace("\u2029", "\n").strip()
            if sel:
                return sel
        return self.text_edit.toPlainText().strip()

    def set_loading(self) -> None:
        self.status_lbl.setText(tr("ocr.dialog.recognizing", "⏳ Розпізнавання..."))
        self.status_lbl.setStyleSheet("color: #A5B4FC; font-size: 12px;")
        self.text_edit.clear()
        self.speak_btn.setEnabled(False)
        self.copy_btn.setEnabled(False)

    def set_result(self, text: str, elapsed_ms: int = 0, error_msg: str = "") -> None:
        if error_msg:
            self.status_lbl.setText(tr("ocr.dialog.error_status", "⚠️ Помилка"))
            self.status_lbl.setStyleSheet("color: #FCA5A5; font-size: 12px;")
            self.text_edit.setPlainText(error_msg)
            self.speak_btn.setEnabled(False)
            self.copy_btn.setEnabled(bool(error_msg.strip()))
            return
        clean = str(text or "").strip()
        self.text_edit.setPlainText(clean)
        has_txt = bool(clean)
        self.speak_btn.setEnabled(has_txt)
        self.copy_btn.setEnabled(has_txt)
        if has_txt:
            self.status_lbl.setText(tr("ocr.dialog.ready_ms", "✓ Готово ({ms} мс)", ms=int(elapsed_ms)))
            self.status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px;")
        else:
            self.status_lbl.setText(tr("ocr.dialog.empty_status", "Текст не знайдено"))
            self.status_lbl.setStyleSheet("color: #FBBF24; font-size: 12px;")

    def show_on_screen(self, target_screen_geom: Optional[QRect] = None) -> None:
        if target_screen_geom is not None and not target_screen_geom.isNull():
            x = target_screen_geom.x() + max(0, (target_screen_geom.width() - self.width()) // 2)
            y = target_screen_geom.y() + max(0, (target_screen_geom.height() - self.height()) // 2)
            self.move(x, y)
        else:
            center_dialog_on_screen(self)
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_speak_clicked(self) -> None:
        txt = self._active_text()
        if txt:
            self.speak_requested.emit(txt)

    def _on_copy_clicked(self) -> None:
        txt = self._active_text()
        if not txt:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(txt)
        self.copy_btn.setText(tr("ocr.dialog.copied_btn", "✓ Скопійовано"))
        self._copy_reset_timer.start(1600)

    def _on_recapture_clicked(self) -> None:
        self.hide()
        self.recapture_requested.emit()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.text_edit and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self._on_speak_clicked()
                return True
        return super().eventFilter(obj, event)
