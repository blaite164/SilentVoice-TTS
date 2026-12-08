"""ui/overlay_window/tag_picker.py — Підказки звукових команд OmniVoice і контролер вводу реакцій."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable, Optional, Union

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QTextCursor,
    QWheelEvent,
)
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QWidget

from core.omnivoice_tags import (
    OmniVoiceTagSpec,
    backspace_trailing_omnivoice_tag,
    build_active_reaction_specs,
    complete_slash_command,
    expand_display_reaction_tokens,
    extract_active_slash_query,
    format_tags_for_display,
    get_primary_cmd_name,
    get_primary_slash_cmd,
    get_spec_display_label,
    get_tag_description,
    match_reaction_tags,
)
from core.win_api import apply_overlay_ex_styles, set_window_capture_excluded

from .common import (
    TAG_HINT_MODES,
    config,
    find_screen_for_rect,
    ov_attr,
)


class OmniVoiceTagPickerPopup(QWidget):
    """
    Нефокусне інтерактивне спливаюче віконце вибору тегів OmniVoice (без втрати фокусу в іграх/програмах):
    - `menu_v`: вертикальний список зі скролом та описами (як командна палітра).
    - `menu_h`: горизонтальна стрічка плиток зі скролом коліщатком.
    - `emoji_wheel`: компактне віконце на 3 великих смайлики з круговою прокруткою коліщатком і кліком.
    """

    tag_chosen = Signal(str)
    selection_changed = Signal(int)
    visibility_hwnd_changed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SilentVoice Tag Picker")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._style: str = "menu_mini"
        self._matches: list[OmniVoiceTagSpec] = []
        self._ui_lang: str = "uk"
        self._selected_idx: int = 0
        self._scroll_offset: int = 0
        self._hover_idx: Optional[int] = None
        self._hover_arrow: str = ""
        self._mouse_inside: bool = False
        self._scroll_revealed: bool = False
        self._scroll_reveal_timer = QTimer(self)
        self._scroll_reveal_timer.setSingleShot(True)
        self._scroll_reveal_timer.timeout.connect(self._on_scroll_reveal_timeout)
        self._toast_text: str = ""
        self._item_rects: list[tuple[int, QRectF]] = []
        self._left_arrow_rect: QRectF = QRectF()
        self._right_arrow_rect: QRectF = QRectF()

    def _on_scroll_reveal_timeout(self) -> None:
        self._scroll_revealed = False
        if self.isVisible():
            self.update()

    def _is_scrollbar_visible(self) -> bool:
        return self._mouse_inside or self._scroll_revealed

    def nativeEvent(self, eventType, message):
        # Гарантуємо MA_NOACTIVATE (3) на WM_MOUSEACTIVATE (0x0021), щоб клік по смайлику не забирав фокус
        try:
            if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if int(msg.message) == 0x0021:
                    return True, 3
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_flags()

    def _apply_win32_flags(self) -> None:
        hwnd = int(self.winId())
        apply_overlay_ex_styles(hwnd, click_through=False, no_activate=True)
        set_window_capture_excluded(hwnd, bool(config.get("hide_from_capture", False)))

    def update_capture_affinity(self) -> None:
        if self.isVisible():
            set_window_capture_excluded(int(self.winId()), bool(config.get("hide_from_capture", False)))

    def _header_height(self) -> float:
        return 22.0 if self._toast_text else 0.0

    def _compute_dimensions(self) -> tuple[int, int]:
        n = max(1, len(self._matches))
        hdr = int(self._header_height())
        if self._style == "menu_mini":
            vis = min(5, n)
            return 252, hdr + 3 + vis * 25
        if self._style == "menu_micro":
            vis = min(4, n)
            return 228, hdr + 3 + vis * 23
        if self._style == "menu_v_compact":
            vis = min(6, n)
            return 176, hdr + 8 + vis * 26
        if self._style == "emoji_grid":
            cols = min(4, n)
            rows = min(2, (n + 3) // 4)
            tile_w, tile_h, gap = 50, 44, 6
            w = max(210, 20 + cols * tile_w + max(0, cols - 1) * gap)
            h = hdr + 10 + rows * tile_h + max(0, rows - 1) * gap + 28
            return w, h
        # emoji_dock — чисті смайлики (або `[команда]`) без фонів; до 9 без стрілок, при >9 показуємо 8 зі стрілками ‹ ›
        vis_cap = self._dock_visible_capacity(n)
        vis_indices = self._visible_indices() or list(range(min(vis_cap, n)))
        font_family = str(config.get("overlay_font_family", "Segoe UI") or "Segoe UI")
        fm_txt = QFontMetrics(QFont(font_family, 11, QFont.Weight.Bold))
        total_slots = 0
        for idx in vis_indices:
            spec = self._matches[idx]
            if spec.emoji:
                total_slots += 38
            else:
                lbl = get_spec_display_label(spec, self._ui_lang)
                total_slots += max(44, int(fm_txt.horizontalAdvance(lbl)) + 16)
        arrow_pad = 56 if n > 9 else 0
        w = max(150, 32 + total_slots + arrow_pad + 12)
        return w, hdr + 66

    def _dock_visible_capacity(self, total: Optional[int] = None) -> int:
        n = len(self._matches) if total is None else int(total)
        return 8 if n > 9 else 9

    def _ensure_selected_visible(self) -> None:
        n = len(self._matches)
        if n <= 0:
            self._selected_idx = 0
            self._scroll_offset = 0
            return
        self._selected_idx %= n
        if self._style == "emoji_dock":
            vis_cap = self._dock_visible_capacity(n)
            max_off = max(0, n - vis_cap)
            self._scroll_offset = max(0, min(max_off, self._scroll_offset))
            if self._selected_idx < self._scroll_offset:
                self._scroll_offset = self._selected_idx
            elif self._selected_idx >= self._scroll_offset + vis_cap:
                self._scroll_offset = self._selected_idx - vis_cap + 1
            return
        if self._style == "emoji_grid":
            if n <= 8:
                self._scroll_offset = 0
            else:
                sel_row = self._selected_idx // 4
                max_row = max(0, ((n + 3) // 4) - 2)
                self._scroll_offset = max(0, min(max_row, self._scroll_offset))
                if sel_row < self._scroll_offset:
                    self._scroll_offset = sel_row
                elif sel_row >= self._scroll_offset + 2:
                    self._scroll_offset = sel_row - 1
            return
        if self._style == "emoji_wheel":
            if n <= 3:
                self._scroll_offset = 0
            else:
                vis_indices = [(self._scroll_offset + k) % n for k in range(3)]
                if self._selected_idx not in vis_indices:
                    self._scroll_offset = (self._selected_idx - 1) % n
            return
        vis = 5 if self._style == "menu_mini" else (6 if self._style == "menu_v_compact" else 4)
        max_off = max(0, n - vis)
        self._scroll_offset = max(0, min(max_off, self._scroll_offset))
        if self._selected_idx < self._scroll_offset:
            self._scroll_offset = self._selected_idx
        elif self._selected_idx >= self._scroll_offset + vis:
            self._scroll_offset = self._selected_idx - vis + 1

    def _visible_indices(self) -> list[int]:
        n = len(self._matches)
        if n <= 0:
            return []
        if self._style == "emoji_dock":
            vis_cap = self._dock_visible_capacity(n)
            start = max(0, min(max(0, n - vis_cap), self._scroll_offset))
            return list(range(start, min(n, start + vis_cap)))
        if self._style == "emoji_grid":
            start = self._scroll_offset * 4
            return list(range(start, min(n, start + 8)))
        if self._style == "emoji_wheel":
            if n <= 3:
                return list(range(n))
            return [(self._scroll_offset + k) % n for k in range(3)]
        vis = 5 if self._style == "menu_mini" else (6 if self._style == "menu_v_compact" else 4)
        start = max(0, min(max(0, n - vis), self._scroll_offset))
        return list(range(start, min(n, start + vis)))

    def _rebuild_hit_rects(self) -> None:
        self._item_rects = []
        self._left_arrow_rect = QRectF()
        self._right_arrow_rect = QRectF()
        vis_indices = self._visible_indices()
        if not vis_indices:
            return
        hdr = self._header_height()
        w = float(self.width())
        n = len(self._matches)

        if self._style in ("menu_mini", "menu_micro"):
            pad_top = hdr + 1.5
            row_h = 25.0 if self._style == "menu_mini" else 23.0
            for row_i, idx in enumerate(vis_indices):
                self._item_rects.append((idx, QRectF(1.0, pad_top + row_i * row_h, w - 2.0, row_h)))
            return

        if self._style == "menu_v_compact":
            pad_top = hdr + 4.0
            row_h = 26.0
            for row_i, idx in enumerate(vis_indices):
                self._item_rects.append((idx, QRectF(4.0, pad_top + row_i * row_h, w - 8.0, row_h)))
            return

        if self._style == "emoji_grid":
            tile_w, tile_h, gap = 50.0, 44.0, 6.0
            cols = min(4, len(vis_indices))
            grid_w = cols * tile_w + max(0, cols - 1) * gap
            start_x = (w - grid_w) / 2.0
            start_y = hdr + 8.0
            for pos_i, idx in enumerate(vis_indices):
                r, c = divmod(pos_i, 4)
                tx = start_x + c * (tile_w + gap)
                ty = start_y + r * (tile_h + gap)
                self._item_rects.append((idx, QRectF(tx, ty, tile_w, tile_h)))
            return

        # emoji_dock
        dock_y = hdr + 22.0
        dock_h = 42.0
        active_zoom_idx = self._hover_idx if self._hover_idx is not None else self._selected_idx
        font_family = str(config.get("overlay_font_family", "Segoe UI") or "Segoe UI")
        fm_txt = QFontMetrics(QFont(font_family, 11, QFont.Weight.Bold))
        widths: list[float] = []
        for idx in vis_indices:
            spec = self._matches[idx]
            is_act = idx == active_zoom_idx
            if spec.emoji:
                widths.append(46.0 if is_act else 36.0)
            else:
                lbl = get_spec_display_label(spec, self._ui_lang)
                base_w = max(44.0, float(fm_txt.horizontalAdvance(lbl)) + 14.0)
                widths.append(base_w + (8.0 if is_act else 0.0))
        has_arrows = n > 9
        arrow_w = 24.0
        arrow_gap = 4.0
        total_slots_w = sum(widths) + (2.0 * (arrow_w + arrow_gap) if has_arrows else 0.0)
        cur_x = (w - total_slots_w) / 2.0
        if has_arrows:
            self._left_arrow_rect = QRectF(cur_x, dock_y, arrow_w, dock_h)
            cur_x += arrow_w + arrow_gap
        for idx, sw in zip(vis_indices, widths):
            self._item_rects.append((idx, QRectF(cur_x, dock_y, sw, dock_h)))
            cur_x += sw
        if has_arrows:
            self._right_arrow_rect = QRectF(cur_x + arrow_gap, dock_y, arrow_w, dock_h)

    def sync_state(
        self,
        *,
        style: str,
        matches: list[OmniVoiceTagSpec],
        ui_lang: str,
        selected_idx: int,
        anchor_top_center: QPoint,
        anchor_bottom_y: int,
        toast_text: str = "",
        prefer_below: bool = False,
    ) -> None:
        if not matches:
            self.hide_picker()
            return

        old_tags = [m.tag for m in self._matches]
        new_tags = [m.tag for m in matches]
        style_changed = style != self._style
        if style_changed or old_tags != new_tags:
            self._scroll_offset = 0
            self._hover_idx = None
            self._hover_arrow = ""

        self._style = style
        self._matches = list(matches)
        self._ui_lang = ui_lang
        self._selected_idx = max(0, int(selected_idx)) % len(self._matches)
        self._toast_text = str(toast_text or "")
        self._ensure_selected_visible()

        w, h = self._compute_dimensions()
        if self.width() != w or self.height() != h:
            self.resize(w, h)
        self._rebuild_hit_rects()

        screen = ov_attr("find_screen_for_rect", find_screen_for_rect)(QRect(anchor_top_center.x() - 10, anchor_top_center.y() - 10, 20, 20))
        geom = (
            (screen.availableGeometry() if prefer_below else screen.geometry())
            if screen
            else QRect(0, 0, 1920, 1080)
        )
        px = anchor_top_center.x() - w // 2
        if prefer_below:
            py = anchor_bottom_y + 6
            if py + h > geom.y() + geom.height() - 6:
                py = anchor_top_center.y() - h - 8
        else:
            py = anchor_top_center.y() - h - 8
            if py < geom.y() + 6:
                py = anchor_bottom_y + 8
        px = max(geom.x() + 6, min(geom.x() + geom.width() - w - 6, px))
        py = max(geom.y() + 6, min(geom.y() + geom.height() - h - 6, py))
        if self.pos() != QPoint(px, py):
            self.move(px, py)

        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
            self._apply_win32_flags()
            self.raise_()
            self.repaint()
            self.setWindowOpacity(1.0)
            self.visibility_hwnd_changed.emit(int(self.winId()))
        else:
            self._apply_win32_flags()
            self.raise_()
            self.update()
            self.visibility_hwnd_changed.emit(int(self.winId()))

    def hide_picker(self) -> None:
        self._hover_idx = None
        self._hover_arrow = ""
        self._mouse_inside = False
        self._scroll_revealed = False
        self._scroll_reveal_timer.stop()
        if self.isVisible():
            self.hide()
        self.visibility_hwnd_changed.emit(0)

    def _sync_dock_width_after_scroll(self) -> None:
        if self._style != "emoji_dock" or not self._matches:
            return
        new_w, new_h = self._compute_dimensions()
        if new_w != self.width() or new_h != self.height():
            center_x = self.x() + self.width() // 2
            self.resize(new_w, new_h)
            self.move(max(0, center_x - new_w // 2), self.y())

    def _scroll_dock_window(self, step: int) -> None:
        n = len(self._matches)
        vis_cap = self._dock_visible_capacity(n)
        max_off = max(0, n - vis_cap)
        if max_off <= 0:
            return
        new_off = max(0, min(max_off, self._scroll_offset + step))
        if new_off == self._scroll_offset:
            return
        self._scroll_offset = new_off
        if self._selected_idx < self._scroll_offset:
            self._selected_idx = self._scroll_offset
        elif self._selected_idx >= self._scroll_offset + vis_cap:
            self._selected_idx = self._scroll_offset + vis_cap - 1
        self._sync_dock_width_after_scroll()
        self._rebuild_hit_rects()
        self.selection_changed.emit(self._selected_idx)
        self.update()

    def _step_scroll(self, step: int) -> None:
        n = len(self._matches)
        if n <= 1:
            return
        if self._style == "emoji_dock":
            self._selected_idx = (self._selected_idx + step) % n
            self._ensure_selected_visible()
            self._sync_dock_width_after_scroll()
        elif self._style == "emoji_grid":
            self._selected_idx = (self._selected_idx + step) % n
            self._ensure_selected_visible()
        elif self._style == "emoji_wheel":
            if n > 3:
                self._scroll_offset = (self._scroll_offset + step) % n
            self._selected_idx = (self._selected_idx + step) % n
        else:
            vis = 5 if self._style == "menu_mini" else (6 if self._style == "menu_v_compact" else 4)
            max_off = max(0, n - vis)
            self._selected_idx = max(0, min(n - 1, self._selected_idx + step))
            if max_off > 0:
                self._scroll_offset = max(0, min(max_off, self._scroll_offset + step))
                if self._selected_idx < self._scroll_offset:
                    self._scroll_offset = self._selected_idx
                elif self._selected_idx >= self._scroll_offset + vis:
                    self._scroll_offset = self._selected_idx - vis + 1
        self._scroll_revealed = True
        self._scroll_reveal_timer.start(850)
        self._rebuild_hit_rects()
        self.selection_changed.emit(self._selected_idx)
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        dy = event.angleDelta().y()
        if dy == 0:
            dy = event.angleDelta().x()
        if dy != 0:
            self._step_scroll(-1 if dy > 0 else 1)
            event.accept()
            return
        super().wheelEvent(event)

    def enterEvent(self, event) -> None:
        if not self._mouse_inside:
            self._mouse_inside = True
            self.update()
        super().enterEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._mouse_inside:
            self._mouse_inside = True
            self.update()
        pos = event.position()
        new_hover_arrow = ""
        if not self._left_arrow_rect.isEmpty() and self._left_arrow_rect.contains(pos):
            new_hover_arrow = "left"
        elif not self._right_arrow_rect.isEmpty() and self._right_arrow_rect.contains(pos):
            new_hover_arrow = "right"

        hit_idx: Optional[int] = None
        if not new_hover_arrow:
            for idx, rect in self._item_rects:
                if rect.contains(pos):
                    hit_idx = idx
                    break

        changed = False
        if new_hover_arrow != self._hover_arrow:
            self._hover_arrow = new_hover_arrow
            changed = True
        if hit_idx is not None and (hit_idx != self._hover_idx or hit_idx != self._selected_idx):
            self._hover_idx = hit_idx
            self._selected_idx = hit_idx
            if self._style == "emoji_dock":
                self._rebuild_hit_rects()
            self.selection_changed.emit(hit_idx)
            changed = True
        elif hit_idx is None and self._hover_idx is not None:
            self._hover_idx = None
            changed = True
        if changed:
            self.update()
        event.accept()

    def leaveEvent(self, event) -> None:
        had_state = self._mouse_inside or self._scroll_revealed or self._hover_idx is not None or bool(self._hover_arrow)
        self._mouse_inside = False
        self._scroll_revealed = False
        self._scroll_reveal_timer.stop()
        self._hover_idx = None
        self._hover_arrow = ""
        if had_state:
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if not self._left_arrow_rect.isEmpty() and self._left_arrow_rect.contains(pos):
                self._scroll_dock_window(-1) if self._style == "emoji_dock" else self._step_scroll(-1)
                event.accept()
                return
            if not self._right_arrow_rect.isEmpty() and self._right_arrow_rect.contains(pos):
                self._scroll_dock_window(1) if self._style == "emoji_dock" else self._step_scroll(1)
                event.accept()
                return
            for idx, rect in self._item_rects:
                if rect.contains(pos) and 0 <= idx < len(self._matches):
                    self.tag_chosen.emit(self._matches[idx].tag)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        if not self._matches:
            return
        self._rebuild_hit_rects()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        font_family = str(config.get("overlay_font_family", "Segoe UI") or "Segoe UI")
        border_hex = str(config.get("overlay_border_color", "#7C5CFF") or "#7C5CFF")
        accent = QColor(border_hex)
        w = float(self.width())
        h = float(self.height())
        hdr = self._header_height()
        n = len(self._matches)

        if self._style == "emoji_dock":
            self._paint_emoji_dock(painter, font_family, accent, w, h, hdr, n)
            painter.end()
            return

        outer = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        is_minimal_list = self._style in ("menu_mini", "menu_micro", "menu_v_compact")
        radius = 10.0 if self._style in ("menu_mini", "menu_micro") else (
            15.0 if self._style in ("emoji_wheel", "emoji_grid") else (13.0 if self._style == "menu_h" else 11.0)
        )
        bg_col = QColor(30, 31, 34, 244) if is_minimal_list else QColor(22, 24, 35, 238)
        brd_col = (
            QColor(255, 255, 255, 24)
            if is_minimal_list
            else QColor(accent.red(), accent.green(), accent.blue(), 110)
        )
        painter.setBrush(bg_col)
        painter.setPen(QPen(brd_col, 1.0))
        painter.drawRoundedRect(outer, radius, radius)

        if self._toast_text:
            hdr_font = QFont(font_family, 8 if is_minimal_list else 9, QFont.Weight.DemiBold)
            painter.setFont(hdr_font)
            painter.setPen(QColor(196, 181, 253, 235))
            painter.drawText(QRectF(8.0, 2.0, w - 16.0, hdr - 2.0), Qt.AlignmentFlag.AlignCenter, self._toast_text)
            painter.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
            painter.drawLine(QPointF(8.0, hdr), QPointF(w - 8.0, hdr))

        if self._style in ("menu_mini", "menu_micro"):
            self._paint_menu_v(painter, font_family, accent, w, h, hdr, n)
        elif self._style == "menu_v_compact":
            self._paint_menu_v_compact(painter, font_family, accent, w, h, hdr, n)
        elif self._style == "emoji_grid":
            self._paint_emoji_grid(painter, font_family, accent, w, h, hdr, n)
        else:
            self._paint_emoji_wheel(painter, font_family, accent, w, h, hdr, n)

        painter.end()

    def _paint_menu_v_compact(
        self,
        painter: QPainter,
        font_family: str,
        accent: QColor,
        w: float,
        h: float,
        hdr: float,
        n: int,
    ) -> None:
        emoji_font = QFont(font_family, 12)
        cmd_font = QFont(font_family, 10, QFont.Weight.DemiBold)
        tab_font = QFont(font_family, 8, QFont.Weight.DemiBold)

        for idx, rect in self._item_rects:
            spec = self._matches[idx]
            is_sel = idx == self._selected_idx
            if is_sel:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 66))
                painter.drawRoundedRect(rect, 7.0, 7.0)

            painter.setFont(emoji_font)
            painter.setPen(QColor(255, 255, 255) if spec.emoji else QColor(148, 163, 184))
            painter.drawText(QRectF(rect.left() + 9.0, rect.top(), 24.0, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, spec.emoji or "♪")

            cmd_s = get_primary_slash_cmd(spec, self._ui_lang)
            painter.setFont(cmd_font)
            painter.setPen(QColor(255, 255, 255) if is_sel else QColor(215, 223, 236))
            painter.drawText(QRectF(rect.left() + 36.0, rect.top(), rect.width() - 68.0, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, cmd_s)

            if is_sel:
                painter.setFont(tab_font)
                painter.setPen(QColor(196, 181, 253, 210))
                painter.drawText(QRectF(rect.right() - 32.0, rect.top(), 26.0, rect.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Tab")

        if n > 6 and self._is_scrollbar_visible():
            track_x = w - 6.8
            track_y = hdr + 6.0
            track_h = max(20.0, h - track_y - 6.0)
            thumb_h = max(18.0, track_h * (6.0 / float(n)))
            max_off = max(1, n - 6)
            frac = float(self._scroll_offset) / float(max_off)
            thumb_y = track_y + frac * (track_h - thumb_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 76))
            painter.drawRoundedRect(QRectF(track_x, thumb_y, 3.4, thumb_h), 1.7, 1.7)

    def _paint_emoji_grid(
        self,
        painter: QPainter,
        font_family: str,
        accent: QColor,
        w: float,
        h: float,
        hdr: float,
        n: int,
    ) -> None:
        emoji_norm = QFont(font_family, 17)
        emoji_sel = QFont(font_family, 20)
        for idx, rect in self._item_rects:
            spec = self._matches[idx]
            is_sel = idx == self._selected_idx
            if is_sel:
                painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 78))
                painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 190), 1.15))
            else:
                painter.setBrush(QColor(255, 255, 255, 9))
                painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 10.0, 10.0)
            if spec.emoji:
                painter.setFont(emoji_sel if is_sel else emoji_norm)
                painter.setPen(QColor(255, 255, 255))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, spec.emoji)
            else:
                lbl_font = QFont(font_family, 9 if is_sel else 8, QFont.Weight.Bold)
                fm_l = QFontMetrics(lbl_font)
                lbl = fm_l.elidedText(get_spec_display_label(spec, self._ui_lang), Qt.TextElideMode.ElideRight, int(rect.width() - 6.0))
                painter.setFont(lbl_font)
                painter.setPen(QColor(248, 250, 252) if is_sel else QColor(203, 213, 225))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, lbl)

        foot_y = h - 25.0
        painter.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
        painter.drawLine(QPointF(12.0, foot_y), QPointF(w - 12.0, foot_y))

        active_spec = self._matches[self._selected_idx % n]
        cmd_s = get_primary_slash_cmd(active_spec, self._ui_lang)
        desc_s = get_tag_description(active_spec, self._ui_lang)
        cap_font = QFont(font_family, 9, QFont.Weight.DemiBold)
        fm_cap = QFontMetrics(cap_font)
        caption = f"{cmd_s} · {desc_s}" if desc_s else cmd_s
        elided = fm_cap.elidedText(caption, Qt.TextElideMode.ElideRight, int(w - 20.0))
        painter.setFont(cap_font)
        painter.setPen(QColor(215, 223, 236, 235))
        painter.drawText(QRectF(10.0, foot_y + 2.0, w - 20.0, 20.0), Qt.AlignmentFlag.AlignCenter, elided)

        total_rows = (n + 3) // 4
        if total_rows > 2 and self._is_scrollbar_visible():
            track_x = w - 6.5
            track_y = hdr + 8.0
            track_h = max(20.0, foot_y - track_y - 4.0)
            thumb_h = max(18.0, track_h * (2.0 / float(total_rows)))
            max_row = max(1, total_rows - 2)
            frac = float(self._scroll_offset) / float(max_row)
            thumb_y = track_y + frac * (track_h - thumb_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 76))
            painter.drawRoundedRect(QRectF(track_x, thumb_y, 3.4, thumb_h), 1.7, 1.7)

    @staticmethod
    def _draw_clean_outlined(
        painter: QPainter,
        x: float,
        y: float,
        text: str,
        font: QFont,
        fg: QColor,
        outline_r: float = 1.35,
    ) -> None:
        painter.setFont(font)
        painter.setPen(QColor(0, 0, 0, 145))
        painter.drawText(QPointF(x, y + 1.4), text)
        painter.setPen(QColor(0, 0, 0, 230))
        d = outline_r * 0.72
        for dx, dy in (
            (-outline_r, 0.0), (outline_r, 0.0), (0.0, -outline_r), (0.0, outline_r),
            (-d, -d), (d, -d), (-d, d), (d, d),
        ):
            painter.drawText(QPointF(x + dx, y + dy), text)
        painter.setPen(fg)
        painter.drawText(QPointF(x, y), text)

    def _paint_emoji_dock(
        self,
        painter: QPainter,
        font_family: str,
        accent: QColor,
        w: float,
        h: float,
        hdr: float,
        n: int,
    ) -> None:
        # Тимчасовий підпис режиму при перемиканні Numpad Ins (чистий текст з обводкою)
        if self._toast_text:
            t_font = QFont(font_family, 8, QFont.Weight.DemiBold)
            fm_t = QFontMetrics(t_font)
            tx = (w - float(fm_t.horizontalAdvance(self._toast_text))) / 2.0
            ty = 2.0 + float(fm_t.ascent())
            self._draw_clean_outlined(painter, tx, ty, self._toast_text, t_font, QColor(196, 181, 253, 240), outline_r=1.15)

        dock_y = hdr + 22.0
        dock_h = 42.0
        # Невидима 1/255 альфа-смуга під рядом смайликів і стрілочками, щоб hover/колесо/клік не переривалися
        if self._item_rects:
            hit_left = (
                self._left_arrow_rect.left()
                if not self._left_arrow_rect.isEmpty()
                else self._item_rects[0][1].left()
            ) - 6.0
            hit_right = (
                self._right_arrow_rect.right()
                if not self._right_arrow_rect.isEmpty()
                else self._item_rects[-1][1].right()
            ) + 6.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 1))
            painter.drawRoundedRect(QRectF(hit_left, dock_y, hit_right - hit_left, dock_h), 16.0, 16.0)

        if not self._left_arrow_rect.isEmpty() and not self._right_arrow_rect.isEmpty():
            arrow_font = QFont(font_family, 18, QFont.Weight.Bold)
            fm_a = QFontMetrics(arrow_font)
            can_left = self._scroll_offset > 0
            can_right = (self._scroll_offset + len(self._item_rects)) < n
            for side, ar, glyph, can_go in (
                ("left", self._left_arrow_rect, "‹", can_left),
                ("right", self._right_arrow_rect, "›", can_right),
            ):
                gw = float(fm_a.horizontalAdvance(glyph))
                gx = ar.center().x() - gw / 2.0
                gy = dock_y + (dock_h - float(fm_a.height())) / 2.0 + float(fm_a.ascent()) - 2.0
                if not can_go:
                    col = QColor(180, 190, 210, 95)
                elif self._hover_arrow == side:
                    col = QColor(255, 255, 255, 255)
                else:
                    col = QColor(226, 232, 240, 232)
                self._draw_clean_outlined(painter, gx, gy, glyph, arrow_font, col, outline_r=1.35)

        emoji_norm = QFont(font_family, 15)
        emoji_sel = QFont(font_family, 20)
        active_idx = self._hover_idx if self._hover_idx is not None else self._selected_idx
        sel_center_x = w / 2.0

        txt_norm = QFont(font_family, 10, QFont.Weight.Bold)
        txt_sel = QFont(font_family, 12, QFont.Weight.Bold)
        for idx, rect in self._item_rects:
            spec = self._matches[idx]
            is_sel = idx == active_idx
            if is_sel:
                sel_center_x = rect.center().x()
            if spec.emoji:
                painter.setFont(emoji_sel if is_sel else emoji_norm)
                painter.setPen(QColor(255, 255, 255))
                draw_r = QRectF(rect.left(), dock_y - (4.0 if is_sel else 0.0), rect.width(), dock_h + (2.0 if is_sel else 0.0))
                painter.drawText(draw_r, Qt.AlignmentFlag.AlignCenter, spec.emoji)
            else:
                lbl = get_spec_display_label(spec, self._ui_lang)
                fnt = txt_sel if is_sel else txt_norm
                fm_b = QFontMetrics(fnt)
                bw = float(fm_b.horizontalAdvance(lbl))
                bx = rect.center().x() - bw / 2.0
                by = dock_y + (dock_h - float(fm_b.height())) / 2.0 + float(fm_b.ascent()) - (3.0 if is_sel else 0.0)
                fg_c = QColor(255, 255, 255, 252) if is_sel else QColor(220, 226, 238, 220)
                self._draw_clean_outlined(painter, bx, by, lbl, fnt, fg_c, outline_r=1.35)

        # Чистий напис зверху без фону (з темною обводкою, щоб читався на будь-якому фоні)
        active_spec = self._matches[active_idx % n]
        tip_text = (
            get_primary_cmd_name(active_spec, self._ui_lang)
            if active_spec.emoji
            else (get_tag_description(active_spec, self._ui_lang) or get_primary_cmd_name(active_spec, self._ui_lang))
        )
        tip_font = QFont(font_family, 9, QFont.Weight.Bold)
        fm_tip = QFontMetrics(tip_font)
        tip_w = float(fm_tip.horizontalAdvance(tip_text))
        tip_x = max(6.0, min(w - tip_w - 6.0, sel_center_x - tip_w / 2.0))
        tip_y = hdr + 3.0 + float(fm_tip.ascent())
        self._draw_clean_outlined(painter, tip_x, tip_y, tip_text, tip_font, QColor(255, 255, 255, 248), outline_r=1.35)

    def _paint_menu_v(
        self,
        painter: QPainter,
        font_family: str,
        accent: QColor,
        w: float,
        h: float,
        hdr: float,
        n: int,
    ) -> None:
        is_micro = self._style == "menu_micro"
        vis_limit = 4 if is_micro else 5
        emoji_font = QFont(font_family, 9 if is_micro else 10)
        cmd_font = QFont(font_family, 9 if is_micro else 9, QFont.Weight.DemiBold)
        desc_font = QFont(font_family, 8 if is_micro else 9)
        fm_cmd = QFontMetrics(cmd_font)
        fm_desc = QFontMetrics(desc_font)

        # Обрізаємо підсвітку активного рядка по закруглених кутах картки (точно як на скріні)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 9.5, 9.5)
        painter.save()
        painter.setClipPath(clip_path)

        show_scroll = (n > vis_limit) and self._is_scrollbar_visible()
        right_pad = 13.0 if show_scroll else 10.0

        for idx, rect in self._item_rects:
            spec = self._matches[idx]
            is_sel = idx == self._selected_idx
            if is_sel:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 20))
                painter.drawRect(rect)

            left_x = rect.left() + (8.0 if is_micro else 10.0)
            painter.setFont(emoji_font)
            painter.setPen(QColor(255, 255, 255) if spec.emoji else QColor(148, 163, 184))
            painter.drawText(
                QRectF(left_x, rect.top(), 18.0, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                spec.emoji or "♪",
            )

            cmd_name = get_primary_cmd_name(spec, self._ui_lang)
            cmd_x = left_x + 22.0
            cmd_w = float(fm_cmd.horizontalAdvance(cmd_name)) + 2.0
            painter.setFont(cmd_font)
            painter.setPen(QColor(238, 240, 244) if is_sel else QColor(220, 224, 232))
            painter.drawText(
                QRectF(cmd_x, rect.top(), cmd_w, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                cmd_name,
            )

            desc = get_tag_description(spec, self._ui_lang)
            desc_x = cmd_x + cmd_w + 7.0
            desc_w = max(24.0, rect.right() - desc_x - right_pad)
            elided = fm_desc.elidedText(desc, Qt.TextElideMode.ElideRight, int(desc_w))
            painter.setFont(desc_font)
            painter.setPen(QColor(154, 160, 172) if is_sel else QColor(134, 140, 152))
            painter.drawText(
                QRectF(desc_x, rect.top(), desc_w, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                elided,
            )

        painter.restore()

        # Тонкий повзунок прокрутки без фону — показується ТІЛЬКИ при наведенні мишки або під час прокрутки
        if show_scroll:
            track_x = w - 7.0
            track_y = hdr + 5.0
            track_h = max(18.0, h - track_y - 5.0)
            thumb_h = max(18.0, track_h * (float(vis_limit) / float(n)))
            max_off = max(1, n - vis_limit)
            frac = float(self._scroll_offset) / float(max_off)
            thumb_y = track_y + frac * (track_h - thumb_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 76))
            painter.drawRoundedRect(QRectF(track_x, thumb_y, 3.6, thumb_h), 1.8, 1.8)


class ReactionInputController(QObject):
    """
    Спільний контролер автопідказки звукових команд (`/`, `\\`, `|`), дружнього відображення (`😂` / `[команда]`),
    навігації (стрілки / Tab / Пробіл / Enter / Backspace / Esc) для `QPlainTextEdit` та `QLineEdit`.
    """

    def __init__(
        self,
        editor: Union[QLineEdit, QPlainTextEdit],
        *,
        anchor_widget: Optional[QWidget] = None,
        prefer_below: bool = True,
        manual_style: str = "menu_mini",
        manual_anchor_widget: Optional[QWidget] = None,
        hide_on_focus_out: bool = False,
        on_live_text_changed: Optional[Callable[[str], None]] = None,
        picker_parent: Optional[QWidget] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent or editor)
        self._editor = editor
        self._anchor_widget: QWidget = anchor_widget or editor
        self._prefer_below: bool = bool(prefer_below)
        self._manual_style: str = str(manual_style or "menu_mini")
        self._manual_anchor_widget: QWidget = manual_anchor_widget or self._anchor_widget
        self._hide_on_focus_out: bool = bool(hide_on_focus_out)
        self._on_live_text_changed = on_live_text_changed

        self._tag_picker = OmniVoiceTagPickerPopup(picker_parent)
        self._tag_picker.tag_chosen.connect(self._on_picker_chosen)
        self._tag_picker.selection_changed.connect(self._on_picker_selection_changed)

        self._tag_selected_idx: int = 0
        self._tag_navigated: bool = False
        self._picker_manual_open: bool = False
        self._tag_matches: list[OmniVoiceTagSpec] = []
        self._suppress_picker_sync: bool = False
        self._picked_tag_for_display: dict[str, str] = {}

        editor.installEventFilter(self)
        editor.textChanged.connect(self._on_editor_text_changed)
        editor.cursorPositionChanged.connect(self._on_editor_cursor_changed)

    @staticmethod
    def ui_lang() -> str:
        return str(config.get("app_language") or config.get("ui_language") or "uk").strip().lower() or "uk"

    def active_specs(self) -> list[OmniVoiceTagSpec]:
        return build_active_reaction_specs(config.data, ui_lang=self.ui_lang())

    def full_text(self) -> str:
        if isinstance(self._editor, QPlainTextEdit):
            return self._editor.toPlainText()
        return self._editor.text()

    @staticmethod
    def _py_to_utf16_offset(s: str, py_idx: int) -> int:
        clamped = max(0, min(len(s), int(py_idx)))
        return len(s[:clamped].encode("utf-16-le")) // 2

    @staticmethod
    def _utf16_to_py_offset(s: str, u16_idx: int) -> int:
        raw = s.encode("utf-16-le")
        byte_idx = max(0, min(len(raw), int(u16_idx) * 2))
        return len(raw[:byte_idx].decode("utf-16-le", errors="ignore"))

    def _raw_cursor_u16(self) -> int:
        if isinstance(self._editor, QPlainTextEdit):
            return int(self._editor.textCursor().position())
        return int(self._editor.cursorPosition())

    def _text_before_cursor(self) -> tuple[str, int, str]:
        txt = self.full_text()
        pos = self._utf16_to_py_offset(txt, self._raw_cursor_u16())
        return txt[:pos], pos, txt[pos:]

    def _replace_slice(self, start_pos: int, end_pos: int, text: str, *, move_forward: int = 0) -> None:
        full_txt = self.full_text()
        u16_start = self._py_to_utf16_offset(full_txt, start_pos)
        u16_end = self._py_to_utf16_offset(full_txt, end_pos)
        if isinstance(self._editor, QPlainTextEdit):
            cursor = self._editor.textCursor()
            cursor.setPosition(u16_start)
            cursor.setPosition(u16_end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(text)
            if move_forward:
                cursor.setPosition(cursor.position() + move_forward)
            self._editor.setTextCursor(cursor)
        else:
            self._editor.setSelection(u16_start, max(0, u16_end - u16_start))
            self._editor.insert(text)
            if move_forward:
                self._editor.setCursorPosition(self._editor.cursorPosition() + move_forward)

    def _format_tag_for_input(self, tag: str) -> str:
        clean_tag = str(tag or "").strip()
        if not clean_tag:
            return clean_tag
        specs = self.active_specs()
        lang = self.ui_lang()
        disp = format_tags_for_display(clean_tag, specs=specs or None, ui_lang=lang)
        if disp and disp != clean_tag:
            self._picked_tag_for_display[disp] = clean_tag
        return disp or clean_tag

    def _replace_range_with_tag(self, start_pos: int, end_pos: int, tag: str, after: str) -> None:
        disp = self._format_tag_for_input(tag)
        self._suppress_picker_sync = True
        try:
            if after.startswith(" "):
                self._replace_slice(start_pos, end_pos, disp, move_forward=1)
            else:
                self._replace_slice(start_pos, end_pos, f"{disp} ")
        finally:
            self._suppress_picker_sync = False

    def insert_tag(self, tag: str) -> None:
        """Вставляє дружнє позначення команди (емодзі або `[команда]`) у позицію курсора."""
        clean_tag = str(tag or "").strip()
        if not clean_tag:
            return
        disp = self._format_tag_for_input(clean_tag)
        self._suppress_picker_sync = True
        try:
            before, pos, after = self._text_before_cursor()
            sep = "" if (not before or before[-1].isspace()) else " "
            if after.startswith(" "):
                inserted = f"{sep}{disp}"
                inserted_u16_len = self._py_to_utf16_offset(inserted, len(inserted))
                self._replace_slice(pos, pos, inserted, move_forward=inserted_u16_len)
            else:
                self._replace_slice(pos, pos, f"{sep}{disp} ")
        finally:
            self._suppress_picker_sync = False

    def _replace_active_slash_with_selected(self, tag: str) -> None:
        clean_tag = str(tag or "").strip()
        if not clean_tag:
            return
        before, pos, after = self._text_before_cursor()
        parsed = extract_active_slash_query(before)
        if parsed is not None:
            self._replace_range_with_tag(len(parsed[0]), pos, clean_tag, after)
        else:
            self.insert_tag(clean_tag)

    def expand_for_submit(self, raw_text: str) -> str:
        return expand_display_reaction_tokens(
            raw_text,
            specs=self.active_specs(),
            ui_lang=self.ui_lang(),
            overrides=self._picked_tag_for_display,
        )

    def clear_picked_cache(self) -> None:
        self._picked_tag_for_display.clear()

    def close_picker(self) -> None:
        self._picker_manual_open = False
        self._tag_matches = []
        self._tag_selected_idx = 0
        self._tag_navigated = False
        self._tag_picker.hide_picker()

    def toggle_manual_picker(self) -> None:
        if self._tag_picker.isVisible() and self._picker_manual_open:
            self.close_picker()
        else:
            self._picker_manual_open = True
            self._tag_selected_idx = 0
            self._tag_navigated = False
            self.sync_picker()
        self._editor.setFocus()

    def _on_editor_text_changed(self, *_args) -> None:
        if self._on_live_text_changed is not None:
            self._on_live_text_changed(self.full_text())
        if self._suppress_picker_sync:
            return
        before, _pos, _after = self._text_before_cursor()
        if extract_active_slash_query(before) is not None:
            self._picker_manual_open = False
        elif self._picker_manual_open:
            self.close_picker()
            return
        self._tag_selected_idx = 0
        self._tag_navigated = False
        self.sync_picker()

    def _on_editor_cursor_changed(self, *_args) -> None:
        if self._suppress_picker_sync:
            return
        if not self._picker_manual_open:
            self.sync_picker()

    def sync_picker(self) -> None:
        host = self._anchor_widget
        if not host.isVisible():
            self._tag_picker.hide_picker()
            return
        specs = self.active_specs()
        if not specs:
            self.close_picker()
            return

        lang = self.ui_lang()
        before, _pos, _after = self._text_before_cursor()
        slash_state = extract_active_slash_query(before)
        if slash_state is not None:
            query = slash_state[1]
            self._picker_manual_open = False
        elif self._picker_manual_open:
            query = ""
        else:
            self._tag_matches = []
            self._tag_picker.hide_picker()
            return

        matches = match_reaction_tags(query, lang, specs=specs)
        if not matches:
            self._tag_matches = []
            self._tag_picker.hide_picker()
            return

        self._tag_matches = list(matches)
        self._tag_selected_idx %= len(self._tag_matches)
        if self._picker_manual_open:
            style_cfg = self._manual_style
            a_widget = self._manual_anchor_widget
            prefer_below = True
        else:
            style_cfg = str(config.get("reaction_picker_style", "emoji_dock") or "emoji_dock").strip()
            if style_cfg not in TAG_HINT_MODES:
                style_cfg = "emoji_dock"
            a_widget = self._anchor_widget
            prefer_below = self._prefer_below

        a_rect = a_widget.rect()
        anchor_top = a_widget.mapToGlobal(QPoint(a_rect.width() // 2, 0))
        anchor_bot = a_widget.mapToGlobal(QPoint(a_rect.width() // 2, a_rect.height()))
        self._tag_picker.sync_state(
            style=style_cfg,
            matches=self._tag_matches,
            ui_lang=lang,
            selected_idx=self._tag_selected_idx,
            anchor_top_center=anchor_top,
            anchor_bottom_y=anchor_bot.y(),
            toast_text="",
            prefer_below=prefer_below,
        )

    def _on_picker_chosen(self, tag: str) -> None:
        self._replace_active_slash_with_selected(tag)
        self.close_picker()
        self._editor.setFocus()

    def _on_picker_selection_changed(self, idx: int) -> None:
        self._tag_selected_idx = max(0, int(idx))
        self._tag_navigated = True

    def _backspace_trailing_display_or_tag(self, before: str, *, specs: list[OmniVoiceTagSpec], lang: str) -> Optional[str]:
        if not before:
            return None
        display_tokens: list[str] = []
        for spec in specs:
            disp = get_spec_display_label(spec, lang)
            if disp and disp != spec.tag:
                display_tokens.append(disp)
        for disp in self._picked_tag_for_display:
            if disp:
                display_tokens.append(disp)
        for tok in sorted(set(display_tokens), key=len, reverse=True):
            if before.endswith(tok):
                return before[: -len(tok)]
        return backspace_trailing_omnivoice_tag(before, specs=specs or None)

    def handle_key_press(self, event: QKeyEvent) -> bool:
        key = event.key()
        mods = event.modifiers()
        picker_visible = self._tag_picker.isVisible() and bool(self._tag_matches)

        if key == Qt.Key.Key_Escape and self._tag_picker.isVisible():
            self.close_picker()
            event.accept()
            return True

        if picker_visible and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            n = len(self._tag_matches)
            style_cfg = (
                self._manual_style
                if self._picker_manual_open
                else str(config.get("reaction_picker_style", "emoji_dock") or "emoji_dock").strip()
            )
            before, _pos, _after = self._text_before_cursor()
            slash_state = extract_active_slash_query(before)
            bare_trigger = slash_state is not None and not slash_state[1]
            horiz_style = style_cfg in ("emoji_dock", "emoji_grid")

            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                if n > 1:
                    delta = -1 if key == Qt.Key.Key_Up else 1
                    self._tag_selected_idx = (self._tag_selected_idx + delta) % n
                    self._tag_navigated = True
                    self.sync_picker()
                event.accept()
                return True

            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and (self._picker_manual_open or bare_trigger or horiz_style):
                if n > 1:
                    delta = -1 if key == Qt.Key.Key_Left else 1
                    self._tag_selected_idx = (self._tag_selected_idx + delta) % n
                    self._tag_navigated = True
                    self.sync_picker()
                event.accept()
                return True

            if key == Qt.Key.Key_Tab:
                chosen_tag = self._tag_matches[self._tag_selected_idx % n].tag
                self._replace_active_slash_with_selected(chosen_tag)
                self.close_picker()
                event.accept()
                return True

            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (mods & Qt.KeyboardModifier.ShiftModifier):
                if self._picker_manual_open or self._tag_navigated or bare_trigger:
                    chosen_tag = self._tag_matches[self._tag_selected_idx % n].tag
                    self._replace_active_slash_with_selected(chosen_tag)
                    self.close_picker()
                    event.accept()
                    return True

        if key == Qt.Key.Key_Space and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            specs = self.active_specs()
            if specs and not self._picker_manual_open:
                before, pos, after = self._text_before_cursor()
                exact = complete_slash_command(before, self.ui_lang(), exact_only=True, specs=specs)
                parsed = extract_active_slash_query(before)
                if exact is not None and parsed is not None:
                    tag_only = exact[len(parsed[0]):].strip()
                    self._replace_range_with_tag(len(parsed[0]), pos, tag_only, after)
                    self.close_picker()
                    event.accept()
                    return True

        if key == Qt.Key.Key_Backspace and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            before, pos, _after = self._text_before_cursor()
            specs = self.active_specs()
            trimmed = self._backspace_trailing_display_or_tag(before, specs=specs, lang=self.ui_lang())
            if trimmed is not None:
                self._replace_slice(len(trimmed), pos, "")
                event.accept()
                return True

        return False

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if watched is self._editor:
            etype = event.type()
            if etype == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
                if event.key() == Qt.Key.Key_Tab and self._tag_picker.isVisible() and self._tag_matches:
                    event.accept()
                    return True
            elif etype == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if self.handle_key_press(event):
                    return True
            elif etype == QEvent.Type.FocusOut and self._hide_on_focus_out:
                if self._tag_picker.isVisible():
                    focus_obj = QGuiApplication.focusObject()
                    focus_win = QGuiApplication.focusWindow()
                    picker_win = self._tag_picker.windowHandle()
                    if not (
                        self._tag_picker.underMouse()
                        or focus_obj is self._tag_picker
                        or (picker_win is not None and focus_win is picker_win)
                    ):
                        self.close_picker()
        return super().eventFilter(watched, event)
