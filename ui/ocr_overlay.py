"""
ui/ocr_overlay.py — Оверлей виділення області на всіх моніторах (DPI-точний для 100–200%+,
включно зі змішаним масштабом та 130%).
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from core.i18n import tr
from core.win_api import bring_window_topmost, restore_foreground_hwnd, set_window_transitions_disabled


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

    def __init__(self, screen_geom: QRect, screenshot: QPixmap, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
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

    def closeEvent(self, event) -> None:
        if not self.signalsBlocked():
            self.cancelled.emit()
        super().closeEvent(event)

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
        ordered = [ov for ov in overlays if ov.parent() is not None] + [
            ov for ov in overlays if ov.parent() is None
        ]
        for ov in ordered:
            try:
                ov.blockSignals(True)
                ov.hide()
                ov.close()
            except Exception:
                pass

    def start_capture(self) -> bool:
        self.cancel_active()
        try:
            from core.ocr_engine import ocr_engine

            ocr_engine.prewarm_async()
        except Exception:
            pass

        screens = list(QGuiApplication.screens())
        if not screens:
            return False

        captures: List[tuple[QRect, QPixmap]] = []
        for scr in screens:
            pixmap = scr.grabWindow(0)
            if pixmap.isNull():
                continue
            captures.append((scr.geometry(), pixmap))

        if not captures:
            return False

        # Закриваємо відкриті контекстні меню / списки / підказки уже ПІСЛЯ знімка екрана,
        # щоб вони не перехоплювали кліки миші та клавіші поверх оверлею виділення.
        for _ in range(16):
            popup = QApplication.activePopupWidget()
            if popup is None:
                break
            try:
                popup.close()
            except Exception:
                break
        QToolTip.hideText()

        cur_pt = QCursor.pos()
        focus_idx = 0
        for idx, (geom, _pm) in enumerate(captures):
            if geom.contains(cur_pt):
                focus_idx = idx
                break

        focus_geom, focus_pm = captures[focus_idx]
        focus_ov = _MonitorSnipOverlay(focus_geom, focus_pm, parent=None)
        focus_ov.setWindowModality(Qt.WindowModality.ApplicationModal)
        focus_ov.captured.connect(self._on_overlay_captured)
        focus_ov.cancelled.connect(self._on_overlay_cancelled)

        created: List[_MonitorSnipOverlay] = []
        for idx, (geom, pm) in enumerate(captures):
            if idx == focus_idx:
                continue
            ov = _MonitorSnipOverlay(geom, pm, parent=focus_ov)
            ov.captured.connect(self._on_overlay_captured)
            ov.cancelled.connect(self._on_overlay_cancelled)
            created.append(ov)
        created.append(focus_ov)

        self._overlays = created
        show_order = [focus_ov, *[ov for ov in created if ov is not focus_ov]]
        for ov in show_order:
            try:
                set_window_transitions_disabled(int(ov.winId()), True)
            except Exception:
                pass
            ov.show()
            ov.setGeometry(ov._screen_geom)
        for ov in created:
            try:
                bring_window_topmost(int(ov.winId()))
            except Exception:
                pass
        focus_ov.raise_()
        try:
            restore_foreground_hwnd(int(focus_ov.winId()))
        except Exception:
            pass
        focus_ov.activateWindow()
        focus_ov.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        return True

    def _on_overlay_captured(self, img: QImage, screen_geom: QRect) -> None:
        self.cancel_active()
        self.region_captured.emit(img, screen_geom)

    def _on_overlay_cancelled(self) -> None:
        self.cancel_active()
        self.cancelled.emit()
