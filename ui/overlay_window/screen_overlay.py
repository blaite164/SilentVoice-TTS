"""ui/overlay_window/screen_overlay.py — Прозорий click-through оверлей тексту поверх ігор і програм."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRegion,
)
from PySide6.QtWidgets import QWidget

from core.i18n import tr
from core.omnivoice_tags import (
    OMNIVOICE_REACTION_TAGS,
    build_active_reaction_specs,
    build_all_configured_reaction_specs,
    extract_active_slash_query,
    format_tags_for_display,
    get_primary_slash_cmd,
    match_reaction_tags,
)
from core.win_api import apply_overlay_ex_styles, set_window_capture_excluded

from .common import (
    INTERACTIVE_TAG_HINT_MODES,
    TAG_HINT_MODES,
    TAG_HINT_MODE_LABELS,
    _split_emoji_runs,
    calc_screen_relative_offsets,
    config,
    resolve_screen_by_name,
)
from .tag_picker import OmniVoiceTagPickerPopup


class ScreenOverlayWindow(QWidget):
    """
    Click-through оверлей, який ніколи не забирає фокус у ігор.
    Коли користувач вмикає набір — з'являється лише ледь помітний індикатор,
    а при наборі — чистий красивий текст без фону (або з рамкою, якщо обрано в налаштуваннях).
    Підтримує перетягування мишкою в режимі налаштування позиції.
    """

    position_changed = Signal(int, int)       # (x_offset, y_offset)
    move_mode_changed = Signal(bool)          # Чи активний режим перетягування мишкою
    tag_picker_chosen = Signal(str)           # Обраний кліком тег OmniVoice (`[laughter]`)
    tag_picker_selection_changed = Signal(int)
    tag_picker_hwnd_changed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SilentVoice Overlay")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._mode: str = "idle"          # "typing" | "speaking" | "preview" | "move" | "idle"
        self._text: str = ""
        self._lang_code: str = "UA"
        self._cursor_visible: bool = True
        self._interactive_move: bool = False
        self._drag_start_pos: Optional[QPoint] = None
        self._win_start_pos: Optional[QPoint] = None
        self._last_box_rect: QRectF = QRectF()
        self._last_paint_rect: QRectF = QRectF()
        self._last_mask_rect: QRect = QRect()
        self._text_cache_key: Optional[tuple] = None
        self._text_cache_img: Optional[QImage] = None
        self._cached_rc_specs_key: Optional[tuple] = None
        self._cached_rc_specs: Optional[list] = None
        saved_picker_style = str(config.get("reaction_picker_style", "emoji_dock") or "emoji_dock").strip()
        self._tag_hint_style: str = saved_picker_style if saved_picker_style in TAG_HINT_MODES else "emoji_dock"
        self._tag_hint_selected_idx: int = 0
        self._tag_mode_toast_text: str = ""
        self._tag_mode_toast_timer = QTimer(self)
        self._tag_mode_toast_timer.setSingleShot(True)
        self._tag_mode_toast_timer.timeout.connect(self._clear_tag_mode_toast)

        self._tag_picker = OmniVoiceTagPickerPopup()
        self._tag_picker.tag_chosen.connect(self._on_tag_picker_chosen)
        self._tag_picker.selection_changed.connect(self._on_tag_picker_selection_changed)
        self._tag_picker.visibility_hwnd_changed.connect(self.tag_picker_hwnd_changed.emit)
        self._picker_sync_pending: bool = False
        self._picker_preview_active: bool = False
        self._picker_preview_timer = QTimer(self)
        self._picker_preview_timer.setSingleShot(True)
        self._picker_preview_timer.timeout.connect(self._end_picker_preview)

        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(500)
        self._cursor_timer.timeout.connect(self._toggle_cursor)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide_overlay)

        self.resize(960, 185)
        self.reposition()

    @staticmethod
    def get_tag_hint_mode_label(mode: str) -> str:
        return TAG_HINT_MODE_LABELS.get(mode, mode)

    def _on_tag_picker_chosen(self, tag: str) -> None:
        if self._picker_preview_active:
            self._end_picker_preview()
            return
        self.tag_picker_chosen.emit(tag)

    def _on_tag_picker_selection_changed(self, idx: int) -> None:
        self._tag_hint_selected_idx = max(0, int(idx))
        if not self._picker_preview_active:
            self.tag_picker_selection_changed.emit(self._tag_hint_selected_idx)

    def _clear_tag_mode_toast(self) -> None:
        self._tag_mode_toast_text = ""
        if self.isVisible():
            self.update()
        if self._tag_picker.isVisible() and not self._picker_preview_active:
            self._schedule_tag_picker_sync()

    def _end_picker_preview(self) -> None:
        if self._picker_preview_active and self._tag_picker.isVisible() and self._tag_picker.underMouse():
            self._picker_preview_timer.start(1400)
            return
        self._picker_preview_active = False
        self._picker_preview_timer.stop()
        if not (self.isVisible() and self._mode == "typing"):
            self._tag_picker.hide_picker()

    def set_tag_hint_style(self, style: str) -> str:
        clean = str(style or "emoji_dock").strip()
        self._tag_hint_style = clean if clean in TAG_HINT_MODES else "emoji_dock"
        if self.isVisible() and self._mode == "typing":
            self._schedule_tag_picker_sync()
        return self._tag_hint_style

    def preview_tag_picker_style(
        self,
        style: Optional[str] = None,
        *,
        duration_ms: int = 4000,
        anchor_global: Optional[QPoint] = None,
    ) -> None:
        """Показує живий попередній перегляд обраного стилю підказки команд."""
        if style is not None:
            self.set_tag_hint_style(style)
        ui_lang = str(config.get("app_language") or config.get("ui_language") or "uk")
        cfg_snap = (
            config.get_subset(
                "reaction_commands",
                "active_engine",
                "fallback_engine",
                "twitch_chat_tts_engine",
                "selection_reader_tts_engine",
                "reaction_omnivoice_enabled",
                "app_language",
                "ui_language",
            )
            if callable(getattr(config, "get_subset", None))
            else config.data
        )
        specs = build_active_reaction_specs(cfg_snap, ui_lang=ui_lang)
        if not specs:
            specs = build_all_configured_reaction_specs(cfg_snap, ui_lang=ui_lang)
        if not specs:
            specs = list(OMNIVOICE_REACTION_TAGS)

        if anchor_global is not None:
            top_pt = anchor_global
            bot_y = anchor_global.y() + 40
        else:
            self.reposition()
            g = self.geometry()
            top_pt = QPoint(g.x() + g.width() // 2, g.y() + g.height() - 62)
            bot_y = g.y() + g.height() - 10

        self._picker_preview_active = True
        self._tag_picker.sync_state(
            style=self._tag_hint_style,
            matches=specs,
            ui_lang=ui_lang,
            selected_idx=0,
            anchor_top_center=top_pt,
            anchor_bottom_y=bot_y,
            toast_text="",
        )
        self._picker_preview_timer.start(max(1200, int(duration_ms)))

    def set_tag_hint_selected_index(self, idx: int) -> None:
        self._tag_hint_selected_idx = max(0, int(idx))
        if self.isVisible() and self._mode == "typing":
            self.update()
            self._schedule_tag_picker_sync()

    def toggle_tag_hint_style(self) -> str:
        try:
            cur_i = TAG_HINT_MODES.index(self._tag_hint_style)
        except ValueError:
            cur_i = 0
        self._tag_hint_style = TAG_HINT_MODES[(cur_i + 1) % len(TAG_HINT_MODES)]
        config.set("reaction_picker_style", self._tag_hint_style)
        if self.isVisible() and self._mode == "typing":
            self._schedule_tag_picker_sync()
        return self._tag_hint_style

    def _schedule_tag_picker_sync(self) -> None:
        if self._picker_sync_pending:
            return
        self._picker_sync_pending = True
        QTimer.singleShot(0, self._sync_tag_picker)

    def _sync_tag_picker(self) -> None:
        self._picker_sync_pending = False
        if not self.isVisible() or self._mode != "typing":
            if not self._picker_preview_active:
                self._tag_picker.hide_picker()
            return
        self._picker_preview_active = False
        self._picker_preview_timer.stop()

        slash_state = extract_active_slash_query(self._text)
        if slash_state is None:
            self._tag_picker.hide_picker()
            return
        ui_lang = str(config.get("app_language") or config.get("ui_language") or "uk")
        cfg_snap = (
            config.get_subset(
                "reaction_commands",
                "active_engine",
                "fallback_engine",
                "twitch_chat_tts_engine",
                "selection_reader_tts_engine",
                "reaction_omnivoice_enabled",
                "app_language",
                "ui_language",
            )
            if callable(getattr(config, "get_subset", None))
            else config.data
        )
        active_specs = build_active_reaction_specs(cfg_snap, ui_lang=ui_lang)
        if not active_specs:
            self._tag_picker.hide_picker()
            return
        matches = match_reaction_tags(slash_state[1], ui_lang, specs=active_specs)
        if not matches:
            self._tag_picker.hide_picker()
            return

        style_cfg = str(config.get("reaction_picker_style", self._tag_hint_style) or self._tag_hint_style).strip()
        if style_cfg in TAG_HINT_MODES:
            self._tag_hint_style = style_cfg

        if not self._last_box_rect.isEmpty():
            top_local = QPoint(int(round(self._last_box_rect.center().x())), int(round(self._last_box_rect.top())))
            bot_local = QPoint(int(round(self._last_box_rect.center().x())), int(round(self._last_box_rect.bottom())))
        else:
            top_local = QPoint(self.width() // 2, self.height() - 56)
            bot_local = QPoint(self.width() // 2, self.height() - 8)
        anchor_top = self.mapToGlobal(top_local)
        anchor_bot = self.mapToGlobal(bot_local)

        self._tag_picker.sync_state(
            style=self._tag_hint_style,
            matches=matches,
            ui_lang=ui_lang,
            selected_idx=self._tag_hint_selected_idx,
            anchor_top_center=anchor_top,
            anchor_bottom_y=anchor_bot.y(),
            toast_text="",
        )

    @property
    def is_move_mode(self) -> bool:
        return self._interactive_move

    @property
    def is_draggable_now(self) -> bool:
        return self._interactive_move or bool(config.get("overlay_draggable", False)) or str(config.get("overlay_style", "text_only")) == "interactive_box"

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_flags()

    def _apply_win32_flags(self) -> None:
        hwnd = int(self.winId())
        # У режимі перетягування мишкою або у режимі «Інтерактивне вікно 1 (Рухома плашка)»
        # дозволяємо захоплення мишкою, щоб плашку можна було пересувати в будь-який момент
        draggable = self.is_draggable_now
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not draggable)
        if draggable:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()
        click_through = not draggable
        no_activate = not self._interactive_move
        apply_overlay_ex_styles(hwnd, click_through=click_through, no_activate=no_activate)
        excluded = bool(config.get("hide_from_capture", False))
        set_window_capture_excluded(hwnd, excluded)

    def set_interactive_move(self, enabled: bool) -> None:
        """
        Вмикає або вимикає режим ручного перетягування оверлею мишкою по екрану.
        Після вимкнення миттєво повертає WS_EX_TRANSPARENT (повний пропуск кліків для ігор).
        """
        self._interactive_move = enabled
        self._hide_timer.stop()

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not enabled)

        if enabled:
            self._tag_picker.hide_picker()
            self._mode = "move"
            self._text = tr(
                "overlay.drag_hint",
                "Перетягніть цей текст мишкою у зручне місце (Подвійний клік — зафіксувати)",
            )
            self._cursor_timer.stop()
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            self.reposition()
            self._show_cleanly()
            self.raise_()
        else:
            self.unsetCursor()
            self._apply_win32_flags()
            self.hide_overlay()

        self.move_mode_changed.emit(enabled)

    def update_capture_affinity(self) -> None:
        hwnd = int(self.winId())
        excluded = bool(config.get("hide_from_capture", False))
        set_window_capture_excluded(hwnd, excluded)
        self._tag_picker.update_capture_affinity()

    def closeEvent(self, event) -> None:
        self._tag_picker.hide_picker()
        self._tag_picker.close()
        super().closeEvent(event)

    def retranslate_ui(self) -> None:
        """Оновлює системні підказки оверлею при зміні мови інтерфейсу на льоту."""
        if self._mode == "move":
            self._text = tr(
                "overlay.drag_hint",
                "Перетягніть цей текст мишкою у зручне місце (Подвійний клік — зафіксувати)",
            )
            self.update()
        elif self._mode == "preview":
            self._text = tr(
                "overlay.preview_sample",
                "Привіт! Ось так виглядає ваш текст на екрані ✨ Так відображатимуться ваші повідомлення поверх ігор та програм: шрифт, розмір, кольори, тінь, обводка та плашка. Налаштуйте все під себе!",
            )
            self.update()
        elif self._mode == "typing":
            self.update()

    def reposition(self) -> None:
        screen = resolve_screen_by_name(str(config.get("overlay_screen_name", "") or ""))
        if not screen:
            return
        geom = screen.geometry()
        max_w_cfg = max(320, min(2400, int(config.get("overlay_max_width", 1120))))
        w = min(max(320, int(geom.width() - 40)), max_w_cfg)
        font_size = int(config.get("overlay_font_size", 18))
        h = max(185, int(font_size * 5.6) + 74)
        x_offset = int(config.get("overlay_x_offset", 0))
        y_offset = int(config.get("overlay_y_offset", 85))

        center_x = geom.x() + (geom.width() - w) // 2 + x_offset
        pos_y = geom.y() + geom.height() - h - y_offset

        # Обмежуємо в межах екрана
        clamped_x = max(geom.x() - w // 3, min(geom.x() + geom.width() - w * 2 // 3, center_x))
        clamped_y = max(geom.y() + 5, min(geom.y() + geom.height() - 60, pos_y))
        target_rect = QRect(clamped_x, clamped_y, w, h)
        if self.geometry() != target_rect:
            self.setGeometry(target_rect)

    def _show_cleanly(self) -> None:
        """Показує оверлей без миготіння попереднього кадру з кешу шарованого вікна Windows."""
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
            self._apply_win32_flags()
            self.repaint()
            self.setWindowOpacity(1.0)
        else:
            self._apply_win32_flags()
            self.repaint()

    def show_typing(self, text: str, lang_code: str = "") -> None:
        if self._interactive_move:
            self.set_interactive_move(False)
        self._hide_timer.stop()
        self._cursor_timer.stop()
        was_visible_typing = self.isVisible() and self._mode == "typing"
        if text != self._text:
            self._tag_hint_selected_idx = 0
        self._mode = "typing"
        self._text = text
        self._lang_code = lang_code
        if was_visible_typing:
            # Асинхронне коалесцоване оновлення без Win32-рефлагів та синхронного repaint на кожну клавішу
            self.update()
        else:
            self.reposition()
            self._show_cleanly()
        if self._tag_hint_style in INTERACTIVE_TAG_HINT_MODES or self._tag_picker.isVisible():
            self._schedule_tag_picker_sync()

    def show_speaking(self, text: str, duration_sec: float = 2.5) -> None:
        if self._interactive_move:
            self.set_interactive_move(False)
        self._tag_picker.hide_picker()
        self._cursor_timer.stop()
        self._cursor_visible = False
        self._mode = "speaking"
        self._text = text
        self.reposition()
        self._show_cleanly()

        auto_hide_sec = float(config.get("overlay_auto_hide_sec", 3.0))
        total_ms = int((max(0.5, duration_sec) + auto_hide_sec) * 1000)
        self._hide_timer.start(total_ms)

    def show_preview(self, sample_text: Optional[str] = None) -> None:
        """Показує тестовий вигляд оверлею під час налаштування повзунків."""
        if self._interactive_move:
            self.update()
            return
        self._tag_picker.hide_picker()
        self._cursor_timer.stop()
        self._cursor_visible = False
        self._mode = "preview"
        self._text = sample_text or tr(
            "overlay.preview_sample",
            "Привіт! Ось так виглядає ваш текст на екрані ✨ Так відображатимуться ваші повідомлення поверх ігор та програм: шрифт, розмір, кольори, тінь, обводка та плашка. Налаштуйте все під себе!",
        )
        self.reposition()
        self._show_cleanly()
        self._hide_timer.start(4000)

    def hide_overlay(self) -> None:
        if self._interactive_move:
            return
        self._tag_picker.hide_picker()
        self._cursor_timer.stop()
        self._hide_timer.stop()
        self._mode = "idle"
        self._text = ""
        self._tag_hint_selected_idx = 0
        self._last_box_rect = QRectF()
        self._last_paint_rect = QRectF()
        self._sync_drag_mask()
        if self.isVisible():
            self.repaint()
        self.hide()

    def _sync_drag_mask(self) -> None:
        """Обмежує область захоплення мишки виключно самою плашкою (та підказкою тегів), а не порожнім фоном навколо."""
        mask_src = self._last_paint_rect if not self._last_paint_rect.isEmpty() else self._last_box_rect
        if self.is_draggable_now and self.isVisible() and not mask_src.isEmpty():
            target = mask_src.toAlignedRect().adjusted(-3, -3, 3, 3)
            if target != self._last_mask_rect:
                self._last_mask_rect = target
                self.setMask(QRegion(target))
                # Перемальовуємо, щоб розширені лівий і правий краї плашки не лишалися обрізаними старою маскою
                self.update()
        else:
            if not self._last_mask_rect.isEmpty():
                self._last_mask_rect = QRect()
                self.clearMask()

    def _toggle_cursor(self) -> None:
        self._cursor_visible = not self._cursor_visible
        self.update()

    # ── Перетягування мишкою (у режимі налаштування або в режимі «Інтерактивне вікно 1 — Рухома плашка») ──

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self.is_draggable_now
            and event.button() == Qt.MouseButton.LeftButton
            and not self._last_box_rect.isEmpty()
            and self._last_box_rect.contains(event.position())
        ):
            self._drag_start_pos = event.globalPosition().toPoint()
            self._win_start_pos = self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_draggable_now and self._drag_start_pos is not None and self._win_start_pos is not None:
            delta = event.globalPosition().toPoint() - self._drag_start_pos
            new_pos = self._win_start_pos + delta
            self.move(new_pos)

            screen_name, x_off, y_off = calc_screen_relative_offsets(QRect(new_pos, self.size()))
            config.update(
                {
                    "overlay_screen_name": screen_name,
                    "overlay_x_offset": int(x_off),
                    "overlay_y_offset": int(y_off),
                },
                auto_save=False,
            )
            self.position_changed.emit(int(x_off), int(y_off))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.is_draggable_now and event.button() == Qt.MouseButton.LeftButton:
            if self._drag_start_pos is not None:
                config.schedule_save(0.15)
            self._drag_start_pos = None
            self._win_start_pos = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._interactive_move:
            self.set_interactive_move(False)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    # ── Малювання оверлею ──

    def paintEvent(self, event) -> None:
        if self._mode == "idle":
            self._last_box_rect = QRectF()
            self._last_paint_rect = QRectF()
            painter = QPainter(self)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
            painter.end()
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        style_mode = str(config.get("overlay_style", "text_only"))
        bg_opacity = int(config.get("overlay_bg_opacity", 78))
        text_opacity = int(config.get("overlay_text_opacity", 100))
        font_family = str(config.get("overlay_font_family", "Segoe UI"))
        font_size = int(config.get("overlay_font_size", 18))
        outline_width = int(config.get("overlay_outline_width", 3))
        shadow_blur = int(config.get("overlay_shadow_blur", 10))
        text_color_hex = str(config.get("overlay_text_color", "#FFFFFF"))
        bg_color_hex = str(config.get("overlay_bg_color", "#13151F"))
        border_color_hex = str(config.get("overlay_border_color", "#7C5CFF"))

        # Коли користувач щойно натиснув хоткей набору, але ще не почав писати:
        # у звичайному режимі — невеликий овал (22x8px);
        # у режимі «Рухома плашка» — компактна спокійна міні-капсула, щоб не відволікати увагу,
        # але її все одно можна було зручно перетягувати мишкою за саму плашку.
        if self._mode == "typing" and not self._text:
            if style_mode == "interactive_box":
                pill_w, pill_h = 68.0, 24.0
                pill_x = (self.width() - pill_w) / 2.0
                pill_y = self.height() - pill_h - 10.0
                pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)
                self._last_box_rect = pill_rect

                pill_bg = QColor(bg_color_hex)
                pill_bg.setAlpha(max(55, int(115 * (bg_opacity / 100.0))))
                pill_border = QColor(border_color_hex)
                pill_border.setAlpha(max(45, int(85 * (bg_opacity / 100.0))))
                painter.setBrush(pill_bg)
                painter.setPen(QPen(pill_border, 1.0))
                painter.drawRoundedRect(pill_rect, 12, 12)

                # Ненав'язливий овал готовності + ледь помітний маркер перетягування (⋮⋮)
                dot_col = QColor(border_color_hex)
                dot_col.setAlpha(int(140 * (text_opacity / 100.0)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(dot_col)
                painter.drawEllipse(QRectF(pill_x + 12.0, pill_y + 9.0, 14.0, 6.0))

                grip_col = QColor(203, 213, 225, int(95 * (text_opacity / 100.0)))
                painter.setBrush(grip_col)
                for col_i in range(3):
                    gx = pill_x + 33.0 + col_i * 6.0
                    painter.drawEllipse(QRectF(gx, pill_y + 8.5, 2.2, 2.2))
                    painter.drawEllipse(QRectF(gx, pill_y + 13.5, 2.2, 2.2))

                paint_rect = QRectF(pill_rect)
                if self._tag_mode_toast_text:
                    toast_r = self._paint_tag_mode_toast(
                        painter, pill_y, font_family, text_opacity, bg_color_hex, border_color_hex
                    )
                    if not toast_r.isEmpty():
                        paint_rect = paint_rect.united(toast_r)
                self._last_paint_rect = paint_rect

                painter.end()
                target_mask = paint_rect.toAlignedRect().adjusted(-3, -3, 3, 3)
                if target_mask != self._last_mask_rect:
                    QTimer.singleShot(0, self._sync_drag_mask)
                return
            if self.is_draggable_now:
                oval_w, oval_h = 22.0, 8.0
                px = (self.width() - oval_w) / 2.0
                py = self.height() - oval_h - 17.0
                hit_rect = QRectF(px - 8.0, py - 6.0, oval_w + 16.0, oval_h + 12.0)
                self._last_box_rect = hit_rect
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, 1))
                painter.drawRoundedRect(hit_rect, 8, 8)
                self._paint_subtle_ready_indicator(painter, text_opacity, border_color_hex)
                paint_rect = QRectF(hit_rect)
                if self._tag_mode_toast_text:
                    toast_r = self._paint_tag_mode_toast(
                        painter, py - 6.0, font_family, text_opacity, bg_color_hex, border_color_hex
                    )
                    if not toast_r.isEmpty():
                        paint_rect = paint_rect.united(toast_r)
                self._last_paint_rect = paint_rect
                painter.end()
                target_mask = paint_rect.toAlignedRect().adjusted(-3, -3, 3, 3)
                if target_mask != self._last_mask_rect:
                    QTimer.singleShot(0, self._sync_drag_mask)
                return
            self._last_box_rect = QRectF()
            self._last_paint_rect = QRectF()
            self._paint_subtle_ready_indicator(painter, text_opacity, border_color_hex)
            if self._tag_mode_toast_text:
                self._paint_tag_mode_toast(
                    painter, self.height() - 28.0, font_family, text_opacity, bg_color_hex, border_color_hex
                )
            painter.end()
            if not self._last_mask_rect.isEmpty():
                QTimer.singleShot(0, self._sync_drag_mask)
            return

        is_omnivoice = str(config.get("active_engine", "") or "").strip() == "omnivoice"
        display_text = self._text
        # Для довгого тексту беремо лише видимий хвіст, щоб розбиття та рендер завжди виконувались за O(1)
        if len(display_text) > 320:
            tail = display_text[-320:]
            sp = tail.find(" ")
            if 0 <= sp < 60:
                tail = tail[sp + 1 :]
            display_text = "… " + tail
        if self._mode in ("typing", "speaking") and display_text and "[" in display_text:
            ui_lang_cur = str(config.get("app_language") or config.get("ui_language") or "uk")
            rc_raw = config.get("reaction_commands")
            rc_key = (id(rc_raw), len(rc_raw) if isinstance(rc_raw, list) else -1, ui_lang_cur)
            if self._cached_rc_specs_key != rc_key or self._cached_rc_specs is None:
                cfg_snap = (
                    config.get_subset("reaction_commands", "app_language", "ui_language")
                    if callable(getattr(config, "get_subset", None))
                    else config.data
                )
                self._cached_rc_specs = build_all_configured_reaction_specs(cfg_snap, ui_lang=ui_lang_cur)
                self._cached_rc_specs_key = rc_key
            display_text = format_tags_for_display(display_text, specs=self._cached_rc_specs, ui_lang=ui_lang_cur)

        font = QFont(font_family, font_size, QFont.Weight.Bold)
        painter.setFont(font)
        fm = QFontMetrics(font)

        ow = float(max(0, min(8, outline_width)))
        max_box_w = self.width() - 36
        pad_x = int(math.ceil(ow + 16))
        pad_y = int(math.ceil(ow + 8))
        max_text_w = max(120, max_box_w - pad_x * 2)
        lines = self._wrap_text_lines(display_text, fm, max_text_w)
        line_h = fm.height() + max(0, int((ow - 2.0) * 1.4))
        max_line_w = max((fm.horizontalAdvance(ln) for ln in lines), default=0)

        box_w = max(220, min(max_box_w, max_line_w + pad_x * 2))
        box_h = min(self.height() - 10, len(lines) * line_h + pad_y * 2)

        box_x = (self.width() - box_w) / 2.0
        box_y = self.height() - box_h - 8
        box_rect = QRectF(box_x, box_y, box_w, box_h)
        self._last_box_rect = box_rect

        # Рамка перетягування у режимі налаштування позиції мишкою
        if self._mode == "move":
            move_bg = QColor(19, 21, 31, 210)
            painter.setBrush(move_bg)
            painter.setPen(QPen(QColor("#7C5CFF"), 2.0, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(box_rect, 14, 14)
        elif style_mode in ("boxed", "interactive_box"):
            # Режим «З рамкою і плашкою» або спокійний режим «Рухома плашка»
            is_interactive_box = style_mode == "interactive_box"
            bg_col = QColor(bg_color_hex)
            bg_scale = 0.78 if is_interactive_box else 1.0
            bg_col.setAlpha(int(255 * (bg_opacity / 100.0) * bg_scale))
            border_col = QColor(border_color_hex)
            border_col.setAlpha(
                max(50, int(115 * (bg_opacity / 100.0)))
                if is_interactive_box
                else max(90, int(220 * (bg_opacity / 100.0)))
            )

            painter.setBrush(bg_col)
            painter.setPen(QPen(border_col, 1.2 if is_interactive_box else 1.6))
            painter.drawRoundedRect(box_rect, 14, 14)
        elif self.is_draggable_now:
            # Невидима 1/255 альфа-зона в межах тексту, щоб Windows передавав кліки миші при перетягуванні без плашки
            painter.setBrush(QColor(0, 0, 0, 1))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(box_rect, 12, 12)

        # Малювання тексту
        painter.setFont(font)
        text_area = QRectF(box_x + pad_x * 0.5, box_y + 4, box_w - pad_x, box_h - 8)

        text_col = QColor(text_color_hex)
        eff_opacity = text_opacity
        text_col.setAlpha(int(255 * (eff_opacity / 100.0)))
        outline_col = QColor(0, 0, 0, int(235 * (eff_opacity / 100.0)))
        sh_col = QColor(0, 0, 0, int(145 * (eff_opacity / 100.0)))

        total_text_h = len(lines) * line_h
        start_y = text_area.y() + (text_area.height() - total_text_h) / 2.0 + fm.ascent()

        if ow > 3.5:
            # Для дуже товстої обводки (> 3.5 px) використовуємо векторний QPainterPath з RoundJoin,
            # але без повторного важкого strokePath для тіні. Результат кешується в QImage
            # без запікання eff_opacity — зміна прозорості тексту застосовується миттєво через painter.setOpacity.
            cache_key = (
                display_text,
                font_family,
                font_size,
                ow,
                shadow_blur,
                text_color_hex,
                int(box_w),
                int(box_h),
            )
            if self._text_cache_key != cache_key or self._text_cache_img is None:
                dpr = max(1.0, float(self.devicePixelRatioF()))
                cw = max(1, int(round(box_w)))
                ch = max(1, int(round(box_h)))
                img = QImage(int(round(cw * dpr)), int(round(ch * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
                img.setDevicePixelRatio(dpr)
                img.fill(Qt.GlobalColor.transparent)

                cp = QPainter(img)
                cp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                cp.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
                cp.setFont(font)

                local_start_y = (ch - total_text_h) / 2.0 + fm.ascent()
                path = QPainterPath()
                emoji_draws: list[tuple[float, float, str]] = []
                for i, line in enumerate(lines):
                    lw = fm.horizontalAdvance(line)
                    lx = (cw - lw) / 2.0
                    ly = local_start_y + i * line_h
                    for r_start, r_end, is_emoji in _split_emoji_runs(line):
                        seg = line[r_start:r_end]
                        sx = lx if r_start == 0 else lx + fm.horizontalAdvance(line[:r_start])
                        if is_emoji:
                            emoji_draws.append((sx, ly, seg))
                        else:
                            path.addText(QPointF(sx, ly), font, seg)

                full_text_col = QColor(text_color_hex)
                full_text_col.setAlpha(255)
                full_outline_col = QColor(0, 0, 0, 235)
                full_sh_col = QColor(0, 0, 0, 145)

                if shadow_blur > 0:
                    sh_off = max(1.5, min(4.0, shadow_blur / 5.0))
                    cp.save()
                    cp.translate(0.0, sh_off + ow * 0.4)
                    cp.fillPath(path, full_sh_col)
                    cp.restore()

                cp.strokePath(
                    path,
                    QPen(full_outline_col, ow * 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin),
                )
                cp.fillPath(path, full_text_col)
                if emoji_draws:
                    cp.setPen(full_text_col)
                    for sx, sy, seg in emoji_draws:
                        cp.drawText(QPointF(sx, sy), seg)
                cp.end()

                self._text_cache_key = cache_key
                self._text_cache_img = img

            if eff_opacity < 100:
                painter.save()
                painter.setOpacity(eff_opacity / 100.0)
                painter.drawImage(QPointF(box_x, box_y), self._text_cache_img)
                painter.restore()
            else:
                painter.drawImage(QPointF(box_x, box_y), self._text_cache_img)
        else:
            if ow > 2.0:
                # 12-точкове кільце через кеш гліфів шрифту: гладке як strokePath, але у ~5 разів швидше
                # (не гальмує UI при довгому утриманні клавіші)
                outline_offsets = tuple(
                    (math.cos(2.0 * math.pi * k / 12.0) * ow, math.sin(2.0 * math.pi * k / 12.0) * ow)
                    for k in range(12)
                )
            elif ow > 0:
                outline_offsets = (
                    (-ow, 0.0), (ow, 0.0), (0.0, -ow), (0.0, ow),
                    (-ow * 0.72, -ow * 0.72), (ow * 0.72, -ow * 0.72),
                    (-ow * 0.72, ow * 0.72), (ow * 0.72, ow * 0.72),
                )
            else:
                outline_offsets = ()

            for i, line in enumerate(lines):
                lw = fm.horizontalAdvance(line)
                lx = text_area.x() + (text_area.width() - lw) / 2.0
                ly = start_y + i * line_h
                segs = [
                    (lx if s == 0 else lx + fm.horizontalAdvance(line[:s]), line[s:e], is_em)
                    for s, e, is_em in _split_emoji_runs(line)
                ]

                # Color emoji fonts ignore the painter pen. Repainting them for
                # shadows/outlines creates smaller colored copies over the glyph.
                if shadow_blur > 0:
                    sh_off = max(1.5, min(4.0, shadow_blur / 5.0))
                    painter.setPen(sh_col)
                    for sx, seg, is_em in segs:
                        if not is_em:
                            painter.drawText(QPointF(sx, ly + sh_off + ow * 0.5), seg)

                if outline_offsets:
                    painter.setPen(outline_col)
                    for sx, seg, is_em in segs:
                        if not is_em:
                            for dx, dy in outline_offsets:
                                painter.drawText(QPointF(sx + dx, ly + dy), seg)

                painter.setPen(text_col)
                for sx, seg, is_em in segs:
                    if is_em and eff_opacity < 100:
                        painter.save()
                        painter.setOpacity(eff_opacity / 100.0)
                        painter.drawText(QPointF(sx, ly), seg)
                        painter.restore()
                    else:
                        painter.drawText(QPointF(sx, ly), seg)

        # Підказка звукових команд і реакцій (показується поки активний токен `/...`, `\...` або `|...`)
        paint_rect = QRectF(box_rect)
        hint_rect = QRectF()
        popup_handles_toast = False
        if self._mode == "typing":
            slash_state = extract_active_slash_query(self._text)
            if slash_state is not None:
                popup_handles_toast = True
                self._schedule_tag_picker_sync()
            elif self._tag_picker.isVisible() and not self._picker_preview_active:
                self._schedule_tag_picker_sync()

        if self._tag_mode_toast_text and not popup_handles_toast:
            toast_anchor_y = hint_rect.top() if not hint_rect.isEmpty() else box_y
            toast_r = self._paint_tag_mode_toast(
                painter, toast_anchor_y, font_family, text_opacity, bg_color_hex, border_color_hex
            )
            if not toast_r.isEmpty():
                paint_rect = paint_rect.united(toast_r)

        self._last_paint_rect = paint_rect
        if self.is_draggable_now:
            target_mask = paint_rect.toAlignedRect().adjusted(-3, -3, 3, 3)
            if target_mask != self._last_mask_rect:
                QTimer.singleShot(0, self._sync_drag_mask)
        elif not self._last_mask_rect.isEmpty():
            QTimer.singleShot(0, self._sync_drag_mask)

        painter.end()

    @staticmethod
    def _draw_outlined_text(
        painter: QPainter,
        x: float,
        y: float,
        text: str,
        font: QFont,
        fg_color: QColor,
        alpha_scale: float,
        outline_r: float = 1.35,
    ) -> None:
        painter.setFont(font)
        sh_col = QColor(0, 0, 0, int(135 * alpha_scale))
        painter.setPen(sh_col)
        painter.drawText(QPointF(x, y + 1.5), text)

        out_col = QColor(0, 0, 0, int(225 * alpha_scale))
        painter.setPen(out_col)
        d = outline_r * 0.72
        for dx, dy in (
            (-outline_r, 0.0), (outline_r, 0.0), (0.0, -outline_r), (0.0, outline_r),
            (-d, -d), (d, -d), (-d, d), (d, d),
        ):
            painter.drawText(QPointF(x + dx, y + dy), text)

        painter.setPen(fg_color)
        painter.drawText(QPointF(x, y), text)

    def _paint_omnivoice_tag_hint(
        self,
        painter: QPainter,
        anchor_y: float,
        font_family: str,
        base_font_size: int,
        text_opacity: int,
        bg_opacity: int,
        bg_color_hex: str,
        border_color_hex: str,
        query: str,
    ) -> QRectF:
        """
        Малює 1-рядкову підказку тегів OmniVoice прямо над текстом набору:
        - Варіант A (`"text"`): чистий текст із темною обводкою, без жодної рамки/плашки.
        - Варіант B (`"pill"`): тонка напівпрозора 1-рядкова капсула.
        """
        ui_lang = str(config.get("app_language") or config.get("ui_language") or "uk")
        matches = match_reaction_tags(query, ui_lang)
        if not matches:
            return QRectF()

        is_pill = self._tag_hint_style == "pill"
        is_emoji_row = self._tag_hint_style == "emoji_row"
        sel_idx = self._tag_hint_selected_idx % len(matches)
        alpha_scale = max(0.25, min(1.0, text_opacity / 100.0))

        hint_pt = max(10, min(13, int(round(base_font_size * 0.68))))
        font_norm = QFont(font_family, hint_pt + (2 if is_emoji_row else 0), QFont.Weight.DemiBold)
        font_sel = QFont(font_family, hint_pt + (1 if is_emoji_row else 0), QFont.Weight.Bold)
        font_tab = QFont(font_family, max(9, hint_pt - 2), QFont.Weight.DemiBold)

        fm_norm = QFontMetrics(font_norm)
        fm_sel = QFontMetrics(font_sel)
        fm_tab = QFontMetrics(font_tab)

        item_pad_x = 8.0 if is_pill else 3.0
        item_gap = 6.0 if is_pill else (11.0 if is_emoji_row else 13.0)
        outer_pad_x = 11.0 if is_pill else 6.0
        tab_label = "Tab" if is_pill else "· Tab"
        tab_w = float(fm_tab.horizontalAdvance(tab_label)) + (12.0 if is_pill else 4.0)
        tab_gap = 8.0 if is_pill else 12.0

        entries: list[tuple[int, str, str, float, float, float]] = []
        for idx, spec in enumerate(matches):
            cmd = "" if (is_emoji_row and idx != sel_idx) else get_primary_slash_cmd(spec, ui_lang)
            fm = fm_sel if idx == sel_idx else fm_norm
            ew = float(fm.horizontalAdvance(spec.emoji))
            cw = float(fm.horizontalAdvance(f" {cmd}")) if cmd else 0.0
            slot_w = ew + cw + item_pad_x * 2.0
            entries.append((idx, spec.emoji, cmd, ew, cw, slot_w))

        max_bar_w = max(200.0, float(self.width() - 36))
        avail_items_w = max_bar_w - outer_pad_x * 2.0 - tab_gap - tab_w

        # Якщо підказка ширша за оверлей — беремо вікно елементів навколо обраного тегу
        lo = sel_idx
        hi = sel_idx
        used_w = entries[sel_idx][5]
        while True:
            grew = False
            if hi + 1 < len(entries):
                cand = used_w + item_gap + entries[hi + 1][5]
                if cand <= avail_items_w:
                    hi += 1
                    used_w = cand
                    grew = True
            if lo - 1 >= 0:
                cand = used_w + item_gap + entries[lo - 1][5]
                if cand <= avail_items_w:
                    lo -= 1
                    used_w = cand
                    grew = True
            if not grew:
                break

        visible_entries = entries[lo : hi + 1]
        total_w = outer_pad_x * 2.0 + used_w + tab_gap + tab_w
        bar_h = max(24.0, float(fm_sel.height()) + (10.0 if is_pill else 6.0))
        bar_y = max(3.0, anchor_y - bar_h - (7.0 if is_pill else 5.0))
        bar_x = (self.width() - total_w) / 2.0
        bar_rect = QRectF(bar_x, bar_y, total_w, bar_h)

        if is_pill:
            pill_bg = QColor(bg_color_hex)
            eff_bg_alpha = max(145, min(225, int(195 * (0.45 + 0.55 * (bg_opacity / 100.0)))))
            pill_bg.setAlpha(int(eff_bg_alpha * alpha_scale))
            pill_brd = QColor(border_color_hex)
            pill_brd.setAlpha(int(135 * alpha_scale))
            painter.setBrush(pill_bg)
            painter.setPen(QPen(pill_brd, 1.1))
            painter.drawRoundedRect(bar_rect, bar_h / 2.0, bar_h / 2.0)

        baseline_y = bar_y + (bar_h - float(fm_sel.height())) / 2.0 + float(fm_sel.ascent())
        cur_x = bar_x + outer_pad_x

        for idx, emoji_s, cmd_s, ew, _cw, slot_w in visible_entries:
            is_sel = idx == sel_idx
            item_font = font_sel if is_sel else font_norm
            fm = fm_sel if is_sel else fm_norm
            cmd_with_sp = f" {cmd_s}"

            if is_pill:
                if is_sel:
                    chip_rect = QRectF(cur_x, bar_y + 3.0, slot_w, bar_h - 6.0)
                    chip_bg = QColor(border_color_hex)
                    chip_bg.setAlpha(int(90 * alpha_scale))
                    chip_brd = QColor(border_color_hex)
                    chip_brd.setAlpha(int(165 * alpha_scale))
                    painter.setBrush(chip_bg)
                    painter.setPen(QPen(chip_brd, 0.9))
                    painter.drawRoundedRect(chip_rect, (bar_h - 6.0) / 2.0, (bar_h - 6.0) / 2.0)

                fg = QColor(255, 255, 255, int(250 * alpha_scale)) if is_sel else QColor(215, 223, 236, int(208 * alpha_scale))
                painter.setFont(item_font)
                painter.setPen(fg)
                painter.drawText(QPointF(cur_x + item_pad_x, baseline_y), emoji_s)
                painter.drawText(QPointF(cur_x + item_pad_x + ew, baseline_y), cmd_with_sp)
            else:
                # Варіант A: емодзі малюється один раз (чітко в кольорі), а команда `/...` — з темною обводкою
                painter.setFont(item_font)
                painter.setPen(QColor(255, 255, 255, int(255 * alpha_scale)))
                painter.drawText(QPointF(cur_x + item_pad_x, baseline_y), emoji_s)

                if cmd_s:
                    fg = QColor(255, 255, 255, int(252 * alpha_scale)) if is_sel else QColor(226, 232, 240, int(196 * alpha_scale))
                    self._draw_outlined_text(
                        painter, cur_x + item_pad_x + ew, baseline_y, cmd_with_sp, item_font, fg, alpha_scale, outline_r=1.35
                    )

                if is_sel:
                    sp_w = float(fm.horizontalAdvance(" "))
                    ul_x = cur_x + item_pad_x + ew + sp_w
                    ul_w = max(14.0, float(fm.horizontalAdvance(cmd_s)))
                    ul_y = baseline_y + 3.0
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(0, 0, 0, int(175 * alpha_scale)))
                    painter.drawRoundedRect(QRectF(ul_x - 1.0, ul_y - 0.5, ul_w + 2.0, 3.0), 1.5, 1.5)
                    acc = QColor(border_color_hex)
                    acc.setAlpha(int(235 * alpha_scale))
                    painter.setBrush(acc)
                    painter.drawRoundedRect(QRectF(ul_x, ul_y, ul_w, 2.0), 1.0, 1.0)

            cur_x += slot_w + item_gap

        # Мітка `Tab` праворуч
        tab_x = bar_x + total_w - outer_pad_x - tab_w
        if is_pill:
            key_h = 16.0
            key_rect = QRectF(tab_x, bar_y + (bar_h - key_h) / 2.0, tab_w, key_h)
            painter.setBrush(QColor(255, 255, 255, int(22 * alpha_scale)))
            painter.setPen(QPen(QColor(255, 255, 255, int(55 * alpha_scale)), 0.8))
            painter.drawRoundedRect(key_rect, 4.5, 4.5)
            painter.setFont(font_tab)
            painter.setPen(QColor(196, 181, 253, int(230 * alpha_scale)))
            painter.drawText(key_rect, Qt.AlignmentFlag.AlignCenter, tab_label)
        else:
            tab_baseline = bar_y + (bar_h - float(fm_tab.height())) / 2.0 + float(fm_tab.ascent())
            self._draw_outlined_text(
                painter,
                tab_x + 2.0,
                tab_baseline,
                tab_label,
                font_tab,
                QColor(196, 181, 253, int(215 * alpha_scale)),
                alpha_scale,
                outline_r=1.2,
            )

        return bar_rect

    def _paint_tag_mode_toast(
        self,
        painter: QPainter,
        anchor_y: float,
        font_family: str,
        text_opacity: int,
        bg_color_hex: str,
        border_color_hex: str,
    ) -> QRectF:
        """Коротке спливаюче повідомлення на 1.8 с при перемиканні Numpad Ins (Варіант A ↔ Варіант B)."""
        if not self._tag_mode_toast_text:
            return QRectF()
        alpha_scale = max(0.35, min(1.0, text_opacity / 100.0))
        t_font = QFont(font_family, 10, QFont.Weight.DemiBold)
        fm = QFontMetrics(t_font)
        tw = float(fm.horizontalAdvance(self._tag_mode_toast_text))
        pill_w = tw + 18.0
        pill_h = max(20.0, float(fm.height()) + 6.0)
        pill_x = (self.width() - pill_w) / 2.0
        pill_y = max(2.0, anchor_y - pill_h - 5.0)
        rect = QRectF(pill_x, pill_y, pill_w, pill_h)

        bg = QColor(bg_color_hex)
        bg.setAlpha(int(205 * alpha_scale))
        brd = QColor(border_color_hex)
        brd.setAlpha(int(175 * alpha_scale))
        painter.setBrush(bg)
        painter.setPen(QPen(brd, 1.0))
        painter.drawRoundedRect(rect, pill_h / 2.0, pill_h / 2.0)

        painter.setFont(t_font)
        painter.setPen(QColor(226, 232, 240, int(245 * alpha_scale)))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._tag_mode_toast_text)
        return rect

    def _paint_subtle_ready_indicator(
        self,
        painter: QPainter,
        text_opacity: int,
        accent_hex: str,
    ) -> None:
        """
        Малює ледь помітний міні-овал (22x8 px) без фону й без миготіння,
        щоб було зрозуміло, що режим набору увімкнувся.
        """
        oval_w = 22.0
        oval_h = 8.0
        px = (self.width() - oval_w) / 2.0
        py = self.height() - oval_h - 17.0

        alpha_scale = text_opacity / 100.0
        shadow_col = QColor(0, 0, 0, int(90 * alpha_scale))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow_col)
        painter.drawEllipse(QRectF(px - 1.0, py - 1.0, oval_w + 2.0, oval_h + 2.0))

        oval_col = QColor(accent_hex)
        oval_col.setAlpha(int(135 * alpha_scale))
        painter.setBrush(oval_col)
        painter.drawEllipse(QRectF(px, py, oval_w, oval_h))

    @staticmethod
    def _wrap_text_lines(text: str, fm: QFontMetrics, max_width: int) -> list[str]:
        words = text.split(" ")
        lines: list[str] = []
        current = ""
        for w in words:
            if fm.horizontalAdvance(w) > max_width and len(w) > 1:
                if current:
                    lines.append(current)
                    current = ""
                part = ""
                for ch in w:
                    if fm.horizontalAdvance(part + ch) <= max_width or not part:
                        part += ch
                    else:
                        lines.append(part)
                        part = ch
                current = part
                continue
            cand = f"{current} {w}".strip() if current else w
            if fm.horizontalAdvance(cand) <= max_width or not current:
                current = cand
            else:
                lines.append(current)
                current = w
        if current:
            lines.append(current)
        return lines[-3:] if len(lines) > 3 else (lines or [""])
