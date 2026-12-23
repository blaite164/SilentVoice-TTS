"""ui/dialogs/common.py — Частина модульної системи діалогів SilentVoice TTS."""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import weakref
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextDocument,
    Qt as _QtGuiHelpers,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.config import BASE_DIR, BUNDLE_DIR, config
from core.i18n import tr

def _dlg_ns():
    """Повертає кореневий модуль пакета ui.dialogs для сумісності з mock.patch('ui.dialogs.X')."""
    return sys.modules.get("ui.dialogs") or sys.modules[__name__]


DIALOG_STYLESHEET = """
QDialog {
    background-color: #1E2330;
    color: #F8FAFC;
    font-family: 'Segoe UI', system-ui, sans-serif;
}
QLabel {
    color: #E2E8F0;
    font-size: 13px;
    selection-background-color: #635BFF;
    selection-color: #FFFFFF;
}
QLabel#dialogTitle {
    color: #FFFFFF;
    font-size: 17px;
    font-weight: 700;
}
QLineEdit, QTextEdit {
    background-color: #272D3F;
    color: #FFFFFF;
    border: 1px solid #3D4663;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 14px;
}
QLineEdit:focus, QTextEdit:focus {
    border: 1px solid #7C5CFF;
}
QComboBox, QSpinBox {
    background-color: #1B1F2D;
    color: #FFFFFF;
    border: 1px solid #3E4766;
    border-radius: 8px;
    padding: 6px 8px;
    font-size: 13px;
}
QComboBox:focus, QSpinBox:focus {
    border: 1px solid #7C5CFF;
}
QPushButton {
    background-color: #2E364C;
    color: #F8FAFC;
    border: 1px solid #434E6E;
    border-radius: 8px;
    padding: 7px 16px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #38425E;
    border-color: #7C5CFF;
}
QPushButton:pressed {
    background-color: #1B2030;
    border-color: #A5B4FC;
    padding-top: 8px;
    padding-bottom: 6px;
}
QPushButton:disabled {
    background-color: #252A38;
    color: #7C8499;
    border-color: #343B50;
}
QPushButton#primaryBtn {
    background-color: #635BFF;
    color: #FFFFFF;
    border: 1px solid #827BFF;
}
QPushButton#primaryBtn:hover {
    background-color: #5249F5;
    border-color: #A5B4FC;
}
QPushButton#primaryBtn:pressed {
    background-color: #453EC8;
    border-color: #C7D2FE;
}
QPushButton#primaryBtn:disabled {
    background-color: #343047;
    color: #8E91A7;
    border-color: #46445E;
}
QPushButton#successBtn {
    background-color: #10B981;
    color: #FFFFFF;
    border: 1px solid #34D399;
}
QPushButton#successBtn:hover {
    background-color: #059669;
    border-color: #6EE7B7;
}
QPushButton#successBtn:pressed {
    background-color: #047857;
    border-color: #A7F3D0;
}
QPushButton#accentBtn {
    background-color: #2D354E;
    color: #F8FAFC;
    border: 1px solid #635BFF;
}
QPushButton#accentBtn:hover {
    background-color: #3A4368;
    border-color: #8C85FF;
}
QPushButton#accentBtn:pressed {
    background-color: #222840;
    border-color: #A5B4FC;
}
QPushButton#accentBtn:disabled {
    background-color: #252A38;
    color: #7C8499;
    border-color: #343B50;
}
QCheckBox {
    color: #CBD5E1;
    font-size: 13px;
    spacing: 9px;
    padding: 2px 0;
}
QCheckBox:disabled {
    color: #6E7790;
}
QCheckBox#wrapCheckIndicator {
    spacing: 0px;
    padding: 0px;
    margin: 0px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #525E85;
    background-color: #1B1F2D;
}
QCheckBox::indicator:enabled:hover {
    border-color: #7C5CFF;
}
QCheckBox::indicator:checked {
    background-color: #635BFF;
    border-color: #A5B4FC;
}
QCheckBox::indicator:disabled {
    background-color: #252B3D;
    border: 1px solid #3A425B;
}
QCheckBox::indicator:checked:disabled {
    background-color: #3A3866;
    border-color: #4D4B80;
}
QComboBox {
    combobox-popup: 0;
}
QComboBox QAbstractItemView {
    background-color: #262B3D;
    color: #FFFFFF;
    selection-background-color: #635BFF;
    border: 1px solid #3E4766;
    outline: none;
}
QComboBox QLineEdit {
    background-color: transparent;
    color: #F8FAFC;
    border: none;
    border-radius: 0px;
    padding: 0px 4px;
}
"""



def get_check_svg_qss_url() -> str:
    """Повертає POSIX-шлях до SVG-галочки для QCheckBox::indicator:checked."""
    for cand in (BUNDLE_DIR / "assets" / "check.svg", BASE_DIR / "assets" / "check.svg"):
        if cand.is_file():
            return cand.as_posix()
    return (BUNDLE_DIR / "assets" / "check.svg").as_posix()


_EMOJI_ICON_CACHE: Dict[tuple[str, int], QIcon] = {}


def make_emoji_icon(emoji: str, icon_px: int = 18) -> QIcon:
    """Рендерить емоджі у високій роздільності без обрізання країв DirectWrite і повертає HiDPI QIcon."""
    clean_emoji = str(emoji or "").strip()
    size_px = max(8, int(icon_px))
    key = (clean_emoji, size_px)
    cached = _EMOJI_ICON_CACHE.get(key)
    if cached is not None and not cached.isNull():
        return QIcon(cached)

    src_dim = 96
    src = QPixmap(src_dim, src_dim)
    src.fill(Qt.GlobalColor.transparent)
    p = QPainter(src)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    font = QFont("Segoe UI Emoji")
    font.setPixelSize(64)
    p.setFont(font)
    p.drawText(QRect(0, 0, src_dim, src_dim), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, clean_emoji)
    p.end()

    img = src.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    raw = bytes(img.constBits())
    bpl = img.bytesPerLine()
    alpha_off = 3 if sys.byteorder == "little" else 0
    min_x, min_y = src_dim, src_dim
    max_x, max_y = -1, -1
    for y in range(src_dim):
        row = raw[y * bpl : y * bpl + src_dim * 4]
        alphas = row[alpha_off::4]
        if max(alphas) > 4:
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            for x, a in enumerate(alphas):
                if a > 4:
                    if x < min_x:
                        min_x = x
                    if x > max_x:
                        max_x = x

    if max_x >= min_x and max_y >= min_y:
        pad = 4
        x0 = max(0, min_x - pad)
        y0 = max(0, min_y - pad)
        x1 = min(src_dim - 1, max_x + pad)
        y1 = min(src_dim - 1, max_y + pad)
        w = x1 - x0 + 1
        h = y1 - y0 + 1
        side = max(w, h)
        square = QPixmap(side, side)
        square.fill(Qt.GlobalColor.transparent)
        p2 = QPainter(square)
        p2.drawPixmap((side - w) // 2, (side - h) // 2, src, x0, y0, w, h)
        p2.end()
    else:
        square = src

    icon = QIcon()
    for scale in (1.0, 1.25, 1.5, 2.0):
        px = max(1, round(size_px * scale))
        scaled = square.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(scale)
        icon.addPixmap(scaled)

    if QGuiApplication.instance() is not None:
        _EMOJI_ICON_CACHE[key] = icon
    return icon


def apply_emoji_button_icon(
    btn: QAbstractButton,
    emoji_or_text: str,
    icon_px: int = 16,
    *,
    split_leading: bool = False,
) -> None:
    """Встановлює на кнопку HiDPI-іконку емоджі без обрізання країв (опціонально відокремлюючи від тексту)."""
    raw_text = str(emoji_or_text or "")
    if split_leading:
        parts = raw_text.strip().split(" ", 1)
        if len(parts) == 2 and parts[0] and not any(ch.isalnum() for ch in parts[0]):
            btn.setIcon(make_emoji_icon(parts[0], icon_px))
            btn.setIconSize(QSize(icon_px, icon_px))
            btn.setText(parts[1].lstrip())
            return
        btn.setIcon(QIcon())
        btn.setText(raw_text)
        return
    btn.setText("")
    btn.setIcon(make_emoji_icon(raw_text, icon_px))
    btn.setIconSize(QSize(icon_px, icon_px))


def confirm_external_url(
    parent: Optional[QWidget],
    url: str,
    *,
    display_url: str = "",
) -> bool:
    """Показує запит підтвердження з адресою сайту перед переходом за зовнішнім посиланням."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return False
    if bool(config.get("skip_external_url_confirm", False)):
        return True
    shown_url = str(display_url or clean_url).strip()
    if len(shown_url) > 120 and "?" in shown_url:
        shown_url = shown_url.split("?", 1)[0]
    msg = QMessageBox(parent)
    msg.setWindowTitle(tr("common.open_url_title", "Перехід на сайт"))
    msg.setIcon(QMessageBox.Icon.Question)
    msg.setText(tr("common.open_url_confirm", "Ви хочете перейти на сайт?\n\n{url}", url=shown_url))
    check_svg = get_check_svg_qss_url()
    msg.setStyleSheet(
        DIALOG_STYLESHEET
        + f'QCheckBox::indicator:checked {{ image: url("{check_svg}"); }}'
    )
    remember_chk = QCheckBox(tr("common.open_url_remember", "Запам'ятати мій вибір"))
    remember_chk.setCursor(Qt.CursorShape.PointingHandCursor)
    msg.setCheckBox(remember_chk)
    open_btn = msg.addButton(tr("common.open_url_yes", "Перейти"), QMessageBox.ButtonRole.AcceptRole)
    msg.addButton(tr("common.cancel", "Скасувати"), QMessageBox.ButtonRole.RejectRole)
    msg.setDefaultButton(open_btn)
    msg.exec()
    accepted = msg.clickedButton() is open_btn
    if accepted and remember_chk.isChecked():
        config.set("skip_external_url_confirm", True)
    return accepted


class SmoothDragReorderListWidget(QListWidget):
    """
    Список із перетягуванням елементів і плавним автопрокручуванням як у браузері/Windows:
    працює біля верхнього/нижнього краю та навіть при відведенні курсора вище чи нижче списку,
    із помірною контрольованою швидкістю, щоб легко зупинитися в потрібному місці.
    """

    order_changed = Signal(list)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setAutoScroll(False)
        self.verticalScrollBar().setSingleStep(20)
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(25)
        self._drag_scroll_timer.timeout.connect(self._on_drag_scroll_tick)

    @staticmethod
    def _compute_drag_scroll_delta(local_y: int, vp_height: int, edge_zone: int = 36) -> int:
        if vp_height <= 0:
            return 0
        zone = min(edge_zone, max(12, vp_height // 4))
        if local_y < zone:
            if local_y >= 0:
                ratio = (zone - local_y) / float(zone)
                return -max(1, int(round(1.0 + ratio * 3.0)))
            over = min(1.0, (-local_y) / 90.0)
            return -int(round(4.0 + over * 2.0))
        if local_y > vp_height - zone:
            if local_y <= vp_height:
                ratio = (local_y - (vp_height - zone)) / float(zone)
                return max(1, int(round(1.0 + ratio * 3.0)))
            over = min(1.0, (local_y - vp_height) / 90.0)
            return int(round(4.0 + over * 2.0))
        return 0

    def _on_drag_scroll_tick(self) -> None:
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._drag_scroll_timer.stop()
            return
        vp = self.viewport()
        if vp is None:
            return
        local_pos = vp.mapFromGlobal(QCursor.pos())
        if local_pos.x() < -180 or local_pos.x() > vp.width() + 180:
            return
        delta = self._compute_drag_scroll_delta(local_pos.y(), vp.height())
        if delta == 0:
            return
        sb = self.verticalScrollBar()
        new_val = max(sb.minimum(), min(sb.maximum(), sb.value() + delta))
        if new_val != sb.value():
            sb.setValue(new_val)
            vp.update()

    def startDrag(self, supportedActions) -> None:
        self._drag_scroll_timer.start()
        try:
            super().startDrag(supportedActions)
        finally:
            self._drag_scroll_timer.stop()

    def dropEvent(self, event) -> None:
        self._drag_scroll_timer.stop()
        super().dropEvent(event)
        ordered_ids: List[str] = []
        for i in range(self.count()):
            it = self.item(i)
            if it is not None:
                cid = str(it.data(Qt.ItemDataRole.UserRole) or "")
                if cid:
                    ordered_ids.append(cid)
        if ordered_ids:
            self.order_changed.emit(ordered_ids)


def confirm_and_open_external_url(
    parent: Optional[QWidget],
    url: str,
    *,
    display_url: str = "",
    fallback_webbrowser: bool = False,
    custom_opener: Optional[Callable[[], None]] = None,
) -> bool:
    """Запитує підтвердження переходу на зовнішній сайт і відкриває посилання лише після згоди."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return False
    if not _dlg_ns().confirm_external_url(parent, clean_url, display_url=display_url):
        return False
    if custom_opener is not None:
        custom_opener()
        return True
    desk = _dlg_ns().QDesktopServices
    opened = bool(desk.openUrl(QUrl(clean_url)))
    if not opened and fallback_webbrowser:
        _dlg_ns().webbrowser.open(clean_url)
    return True



def center_dialog_on_screen(dlg: QDialog, *, adjust_size: bool = False) -> None:
    """Центрує діалогове вікно по центру активного екрана та гарантує, що воно не виходить за його межі."""
    try:
        if adjust_size:
            dlg.adjustSize()
        screen = None
        parent = dlg.parentWidget()
        if parent is not None:
            try:
                p_win = parent.window()
                if p_win is not None and p_win.windowHandle() is not None:
                    screen = p_win.windowHandle().screen()
                if screen is None and p_win is not None:
                    screen = QGuiApplication.screenAt(p_win.frameGeometry().center())
            except Exception:
                screen = None
        if screen is None:
            screen = dlg.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return

        avail = screen.availableGeometry()
        max_w = min(max(320, avail.width() - 32), max(1, dlg.maximumWidth()))
        max_h = min(max(240, avail.height() - 48), max(1, dlg.maximumHeight()))
        min_w = min(max_w, max(0, dlg.minimumWidth()))
        min_h = min(max_h, max(0, dlg.minimumHeight()))
        cur_w = max(min_w, min(dlg.width(), max_w))
        cur_h = max(min_h, min(dlg.height(), max_h))
        if cur_w != dlg.width() or cur_h != dlg.height():
            dlg.resize(cur_w, cur_h)

        fg = dlg.frameGeometry()
        frame_w = max(dlg.width(), fg.width())
        frame_h = max(dlg.height(), fg.height())
        tx = avail.left() + (avail.width() - frame_w) // 2
        ty = avail.top() + (avail.height() - frame_h) // 2
        tx = max(avail.left() + 8, min(tx, avail.right() - frame_w - 8))
        ty = max(avail.top() + 8, min(ty, avail.bottom() - frame_h - 8))
        dlg.move(tx, ty)
    except Exception:
        pass


def compute_centered_explorer_rect(
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    dpi: int = 96,
) -> tuple[int, int, int, int]:
    """Обчислює нормальний розмір і позицію вікна Провідника по центру робочої області монітора."""
    work_w = max(320, int(work_right) - int(work_left))
    work_h = max(240, int(work_bottom) - int(work_top))
    margin_x = min(64, max(16, work_w // 20))
    margin_y = min(64, max(16, work_h // 20))
    max_w = max(320, work_w - margin_x * 2)
    max_h = max(240, work_h - margin_y * 2)
    scale = max(1.0, float(dpi or 96) / 96.0)
    min_w = int(round(880 * scale))
    cap_w = int(round(1220 * scale))
    min_h = int(round(560 * scale))
    cap_h = int(round(800 * scale))
    target_w = min(max_w, max(min(min_w, max_w), min(cap_w, int(round(work_w * 0.68)))))
    target_h = min(max_h, max(min(min_h, max_h), min(cap_h, int(round(work_h * 0.72)))))
    target_x = int(work_left) + (work_w - target_w) // 2
    target_y = int(work_top) + (work_h - target_h) // 2
    return (target_x, target_y, target_w, target_h)


def _format_explorer_args(path: Path, *, select_file: bool) -> str:
    norm = os.path.normpath(str(path))
    if select_file:
        return f'/select,"{norm}"'
    return f'"{norm}"'


def open_in_explorer(
    path: Path | str,
    *,
    select_file: bool = False,
    anchor_widget: Optional[QWidget] = None,
) -> bool:
    """
    Відкриває файл або папку у Провіднику Windows через ShellExecuteW (без CREATE_NO_WINDOW
    і з правильним екрануванням шляхів із пробілами) та гарантує нормальний розмір
    і центрування вікна на моніторі навіть за нестандартного DPI-масштабу Windows.
    """
    target = Path(path)
    folder_dir = target.parent if select_file else target

    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32

            enum_cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = wintypes.HMONITOR
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = wintypes.HMONITOR
            user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            user32.EnumWindows.argtypes = [enum_cb_type, wintypes.LPARAM]
            user32.EnumWindows.restype = wintypes.BOOL
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsWindowVisible.restype = wintypes.BOOL
            user32.IsIconic.argtypes = [wintypes.HWND]
            user32.IsIconic.restype = wintypes.BOOL
            user32.IsZoomed.argtypes = [wintypes.HWND]
            user32.IsZoomed.restype = wintypes.BOOL
            user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetClassNameW.restype = ctypes.c_int
            user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            user32.GetWindowTextLengthW.restype = ctypes.c_int
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int
            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.GetWindowRect.restype = wintypes.BOOL
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.ShowWindow.restype = wintypes.BOOL
            user32.SetWindowPos.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            shell32.ShellExecuteW.argtypes = [
                wintypes.HWND,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                ctypes.c_int,
            ]
            shell32.ShellExecuteW.restype = wintypes.HINSTANCE

            anchor_hwnd = 0
            if anchor_widget is not None and QApplication.platformName() != "offscreen":
                try:
                    win = anchor_widget.window()
                    if win is not None and win.isVisible():
                        anchor_hwnd = int(win.winId())
                except Exception:
                    anchor_hwnd = 0

            hmon = user32.MonitorFromWindow(wintypes.HWND(anchor_hwnd), 2) if anchor_hwnd else None
            if not hmon:
                hmon = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)

            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            work_left, work_top, work_right, work_bottom = 0, 0, 1920, 1040
            if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                work_left = int(mi.rcWork.left)
                work_top = int(mi.rcWork.top)
                work_right = int(mi.rcWork.right)
                work_bottom = int(mi.rcWork.bottom)

            dpi_val = 96
            try:
                shcore = ctypes.windll.shcore
                shcore.GetDpiForMonitor.argtypes = [
                    wintypes.HMONITOR,
                    ctypes.c_int,
                    ctypes.POINTER(wintypes.UINT),
                    ctypes.POINTER(wintypes.UINT),
                ]
                shcore.GetDpiForMonitor.restype = ctypes.HRESULT
                dpi_x = wintypes.UINT(96)
                dpi_y = wintypes.UINT(96)
                if hmon and shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                    if dpi_x.value >= 72:
                        dpi_val = int(dpi_x.value)
            except Exception:
                dpi_val = 96

            tx, ty, tw, th = compute_centered_explorer_rect(
                work_left, work_top, work_right, work_bottom, dpi=dpi_val
            )

            def _get_class_name(hwnd_val: int) -> str:
                buf = ctypes.create_unicode_buffer(64)
                ln = user32.GetClassNameW(wintypes.HWND(hwnd_val), buf, 64)
                return buf.value[:ln] if ln > 0 else ""

            def _get_window_title(hwnd_val: int) -> str:
                ln = user32.GetWindowTextLengthW(wintypes.HWND(hwnd_val))
                if ln <= 0:
                    return ""
                buf = ctypes.create_unicode_buffer(ln + 1)
                copied = user32.GetWindowTextW(wintypes.HWND(hwnd_val), buf, ln + 1)
                return buf.value[:copied] if copied > 0 else ""

            def _list_explorer_hwnds(*, visible_only: bool) -> list[int]:
                found: list[int] = []

                @enum_cb_type
                def _cb(hwnd_val, _lp):
                    if hwnd_val:
                        h_int = int(hwnd_val)
                        if (not visible_only or user32.IsWindowVisible(wintypes.HWND(h_int))) and _get_class_name(h_int) == "CabinetWClass":
                            found.append(h_int)
                    return True

                user32.EnumWindows(_cb, 0)
                return found

            existing_hwnds = set(_list_explorer_hwnds(visible_only=False))
            args_str = _format_explorer_args(target, select_file=select_file)
            res = shell32.ShellExecuteW(None, "open", "explorer.exe", args_str, None, 1)
            if int(res or 0) > 32:
                folder_token = folder_dir.name.casefold()

                def _center_explorer_worker() -> None:
                    deadline = time.monotonic() + 3.0
                    started = time.monotonic()
                    target_hwnd = 0
                    is_new = False

                    while time.monotonic() < deadline:
                        visible_cabinets = _list_explorer_hwnds(visible_only=True)
                        for h_val in visible_cabinets:
                            if h_val not in existing_hwnds:
                                target_hwnd = h_val
                                is_new = True
                                break
                        if target_hwnd:
                            break
                        if (time.monotonic() - started) >= 0.45:
                            fg_raw = user32.GetForegroundWindow()
                            fg = int(fg_raw) if fg_raw else 0
                            if fg and user32.IsWindowVisible(wintypes.HWND(fg)) and _get_class_name(fg) == "CabinetWClass":
                                target_hwnd = fg
                                break
                            if folder_token:
                                for h_val in visible_cabinets:
                                    if folder_token in _get_window_title(h_val).casefold():
                                        target_hwnd = h_val
                                        break
                            if target_hwnd:
                                break
                        time.sleep(0.04)

                    if not target_hwnd:
                        return

                    hwnd_w = wintypes.HWND(target_hwnd)
                    rc = wintypes.RECT()
                    if not user32.GetWindowRect(hwnd_w, ctypes.byref(rc)):
                        return
                    cur_w = int(rc.right) - int(rc.left)
                    cur_h = int(rc.bottom) - int(rc.top)
                    is_iconic = bool(user32.IsIconic(hwnd_w))
                    is_zoomed = bool(user32.IsZoomed(hwnd_w))
                    outside_work = (
                        rc.right <= work_left + 80
                        or rc.left >= work_right - 80
                        or rc.bottom <= work_top + 80
                        or rc.top >= work_bottom - 80
                        or rc.left < work_left - 32
                        or rc.top < work_top - 32
                        or rc.right > work_right + 32
                        or rc.bottom > work_bottom + 32
                    )
                    should_reposition = (
                        is_new
                        or is_iconic
                        or not is_zoomed
                        or cur_w < 500
                        or cur_h < 350
                        or outside_work
                    )
                    if not should_reposition:
                        return

                    swp_flags = 0x0004 | 0x0020 | 0x0040  # SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW
                    if is_iconic or is_zoomed:
                        user32.ShowWindow(hwnd_w, 9)  # SW_RESTORE
                    user32.SetWindowPos(hwnd_w, wintypes.HWND(0), tx, ty, tw, th, swp_flags)
                    user32.SetForegroundWindow(hwnd_w)

                    time.sleep(0.18)
                    rc2 = wintypes.RECT()
                    if user32.GetWindowRect(hwnd_w, ctypes.byref(rc2)):
                        w2 = int(rc2.right) - int(rc2.left)
                        h2 = int(rc2.bottom) - int(rc2.top)
                        if (
                            abs(int(rc2.left) - tx) > 20
                            or abs(int(rc2.top) - ty) > 20
                            or abs(w2 - tw) > 20
                            or abs(h2 - th) > 20
                        ):
                            if user32.IsIconic(hwnd_w) or user32.IsZoomed(hwnd_w):
                                user32.ShowWindow(hwnd_w, 9)
                            user32.SetWindowPos(hwnd_w, wintypes.HWND(0), tx, ty, tw, th, swp_flags)

                threading.Thread(
                    target=_center_explorer_worker,
                    daemon=True,
                    name="ExplorerWindowCenterer",
                ).start()
                return True
        except Exception:
            pass

    return bool(_dlg_ns().QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder_dir))))



def _resolve_widget_screen(widget: QWidget):
    screen = None
    try:
        top_win = widget.window()
        if top_win is not None and top_win.windowHandle() is not None:
            screen = top_win.windowHandle().screen()
        if screen is None:
            center_pt = widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2))
            screen = QGuiApplication.screenAt(center_pt)
        if screen is None and top_win is not None:
            screen = QGuiApplication.screenAt(top_win.frameGeometry().center())
    except Exception:
        screen = None
    if screen is None:
        try:
            screen = widget.screen()
        except Exception:
            screen = None
    return screen or QGuiApplication.primaryScreen()



def clamp_combo_popup_to_screen(
    combo: QComboBox,
    popup: Optional[QWidget] = None,
    available_rect: Optional[QRect] = None,
) -> None:
    """Утримує випадаючий список QComboBox у межах доступної області екрана (не виходить за край і не заїжджає під панель завдань)."""
    try:
        view = combo.view()
        target = popup or (view.window() if view is not None else None)
        if target is None or target is combo.window():
            return

        avail = available_rect
        if avail is None:
            screen = _resolve_widget_screen(combo)
            if screen is None:
                return
            avail = screen.availableGeometry()
        if avail.isEmpty():
            return

        margin = 6
        avail_left = avail.left() + margin
        avail_right = avail.right() - margin
        avail_top = avail.top() + margin
        avail_bottom = avail.bottom() - margin
        avail_w = max(80, avail_right - avail_left + 1)
        avail_h = max(80, avail_bottom - avail_top + 1)

        combo_tl = combo.mapToGlobal(QPoint(0, 0))
        combo_rect = QRect(combo_tl, combo.size())

        cur_geo = target.geometry()
        desired_w = max(combo_rect.width(), cur_geo.width(), target.sizeHint().width())
        desired_h = cur_geo.height()
        if desired_h <= 0:
            desired_h = target.sizeHint().height()

        w = min(max(60, desired_w), avail_w)
        x_raw = cur_geo.x() if cur_geo.width() > 0 else combo_rect.left()
        x = max(avail_left, min(x_raw, avail_right - w + 1))

        space_below = avail_bottom - combo_rect.bottom()
        space_above = combo_rect.top() - avail_top
        desired_h = max(1, min(desired_h, avail_h))

        if desired_h <= space_below:
            h = desired_h
            y = combo_rect.bottom() + 1
        elif desired_h <= space_above:
            h = desired_h
            y = combo_rect.top() - h
        elif space_below >= space_above:
            h = max(min(desired_h, 60), space_below) if space_below > 0 else min(desired_h, avail_h)
            y = combo_rect.bottom() + 1
        else:
            h = max(min(desired_h, 60), space_above) if space_above > 0 else min(desired_h, avail_h)
            y = combo_rect.top() - h

        h = min(h, avail_h)
        y = max(avail_top, min(y, avail_bottom - h + 1))

        if target.minimumHeight() > h:
            target.setMinimumHeight(h)
        target.setMaximumHeight(avail_h)
        if target.minimumWidth() > w:
            target.setMinimumWidth(w)
        target.setMaximumWidth(avail_w)

        new_geo = QRect(x, y, w, h)
        if new_geo != cur_geo:
            target.setGeometry(new_geo)
            if view is not None:
                view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                view.updateGeometries()
                cur_idx = view.currentIndex()
                if cur_idx.isValid():
                    view.scrollTo(cur_idx)
    except Exception:
        pass



class _DialogCenterEventFilter(QObject):
    """Автоматично центрує діалоги та утримує випадаючі списки QComboBox у межах доступної області екрана."""

    @staticmethod
    def _deferred_center_dialog(dlg_ref: weakref.ReferenceType[QDialog]) -> None:
        w = dlg_ref()
        if w is None:
            return
        try:
            if w.isVisible():
                center_dialog_on_screen(w)
        except RuntimeError:
            pass

    @staticmethod
    def _deferred_clamp_popup(
        cb_ref: weakref.ReferenceType[QComboBox],
        popup_ref: weakref.ReferenceType[QWidget],
    ) -> None:
        cb = cb_ref()
        p = popup_ref()
        if cb is None or p is None:
            return
        try:
            if p.isVisible():
                clamp_combo_popup_to_screen(cb, popup=p)
        except RuntimeError:
            pass

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if (
            et == QEvent.Type.Show
            and not event.spontaneous()
            and isinstance(obj, QDialog)
            and not isinstance(obj, QFileDialog)
        ):
            dlg = obj
            center_dialog_on_screen(dlg)
            dlg_ref = weakref.ref(dlg)
            _dlg_ns().QTimer.singleShot(0, lambda r=dlg_ref: self._deferred_center_dialog(r))
        elif (
            et == QEvent.Type.Show
            and isinstance(obj, QWidget)
            and bool(obj.windowFlags() & Qt.WindowType.Popup)
        ):
            parent = obj.parentWidget()
            if isinstance(parent, QComboBox):
                clamp_combo_popup_to_screen(parent, popup=obj)
                cb_ref = weakref.ref(parent)
                popup_ref = weakref.ref(obj)
                _dlg_ns().QTimer.singleShot(0, lambda cr=cb_ref, pr=popup_ref: self._deferred_clamp_popup(cr, pr))
        return super().eventFilter(obj, event)



def install_global_dialog_centering(app: QApplication) -> None:
    """Підключає глобальне центрування всіх діалогових вікон на активному екрані."""
    if getattr(app, "_dialog_center_filter", None) is not None:
        return
    flt = _DialogCenterEventFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_dialog_center_filter", flt)


class _SmoothToolTipBubble(QWidget):
    """Глобальна підказка з прозорим фоном, гладким згладженим заокругленням і стабільним розміром."""

    _BORDER_RADIUS = 8.0
    _PAD_X = 14
    _PAD_Y = 10
    _MAX_TEXT_WIDTH = 420
    _BG_COLOR = QColor("#191D2B")
    _BORDER_COLOR = QColor("#635BFF")

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(self._PAD_X, self._PAD_Y, self._PAD_X, self._PAD_Y)
        lay.setSpacing(0)

        self._label = QLabel(self)
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        self._label.setFont(font)
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._label.setStyleSheet(
            "QLabel { background: transparent; border: none; color: #F8FAFC; "
            "font-family: 'Segoe UI', sans-serif; font-size: 13px; font-weight: 400; "
            "padding: 0px; margin: 0px; }"
        )
        lay.addWidget(self._label)

    def show_tip(self, text: str, global_pos: QPoint) -> None:
        cleaned = str(text or "").strip()
        if not cleaned:
            self.hide()
            return

        is_rich = bool(_QtGuiHelpers.mightBeRichText(cleaned))
        self._label.setTextFormat(Qt.TextFormat.RichText if is_rich else Qt.TextFormat.PlainText)

        doc = QTextDocument(self)
        doc.setDefaultFont(self._label.font())
        doc.setDocumentMargin(0.0)
        if is_rich:
            doc.setHtml(cleaned)
        else:
            doc.setPlainText(cleaned)

        ideal_w = max(1, math.ceil(doc.idealWidth()))
        if ideal_w > self._MAX_TEXT_WIDTH:
            self._label.setWordWrap(True)
            text_w = self._MAX_TEXT_WIDTH
            doc.setTextWidth(float(text_w))
        else:
            self._label.setWordWrap(False)
            text_w = ideal_w
            doc.setTextWidth(-1.0)

        text_h = max(1, math.ceil(doc.size().height()))
        box_w = text_w + 4
        box_h = text_h + 2
        self._label.setText(cleaned)
        self._label.setFixedSize(box_w, box_h)

        total_w = box_w + self._PAD_X * 2
        total_h = box_h + self._PAD_Y * 2
        self.setFixedSize(total_w, total_h)

        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
        else:
            avail = QRect(0, 0, 1920, 1080)

        margin = 8
        x = global_pos.x() + 12
        y = global_pos.y() + 20
        if x + total_w > avail.right() - margin:
            x = avail.right() - total_w - margin
        if x < avail.left() + margin:
            x = avail.left() + margin
        if y + total_h > avail.bottom() - margin:
            y = global_pos.y() - total_h - 10
        if y < avail.top() + margin:
            y = avail.top() + margin

        self.move(x, y)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self._BORDER_RADIUS, self._BORDER_RADIUS)
        painter.fillPath(path, self._BG_COLOR)
        painter.setPen(QPen(self._BORDER_COLOR, 1.25))
        painter.drawPath(path)


class _GlobalToolTipController(QObject):
    """Глобальний контролер підказок: перехоплює нативні QToolTip і тримає однакову затримку перед показом."""

    SHOW_DELAY_MS = 600
    DEFAULT_HIDE_MS = 12000
    MOVE_RESET_THRESHOLD = 6
    HIDE_CHECK_INTERVAL_MS = 180

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._bubble: Optional[_SmoothToolTipBubble] = None
        self._delay_timer = QTimer(self)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.timeout.connect(self._on_delay_timeout)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(self.hide_tooltip)

        self._hide_check_timer = QTimer(self)
        self._hide_check_timer.setInterval(self.HIDE_CHECK_INTERVAL_MS)
        self._hide_check_timer.timeout.connect(self._check_still_hovered)

        self._pending_widget: Optional[weakref.ref[QWidget]] = None
        self._pending_item_key: Optional[Tuple[int, int]] = None
        self._pending_pos: QPoint = QPoint()
        self._active_widget: Optional[weakref.ref[QWidget]] = None
        self._active_item_key: Optional[Tuple[int, int]] = None

    def _is_bubble_or_child(self, widget: Optional[QWidget]) -> bool:
        if widget is None or self._bubble is None:
            return False
        return widget is self._bubble or self._bubble.isAncestorOf(widget)

    def _resolve_tooltip(
        self,
        widget: Optional[QWidget],
        global_pos: QPoint,
    ) -> Tuple[Optional[QWidget], Optional[Tuple[int, int]], str]:
        at_cursor = QApplication.widgetAt(global_pos)
        target = at_cursor if (at_cursor is not None and not self._is_bubble_or_child(at_cursor)) else widget
        if target is None or self._is_bubble_or_child(target):
            return None, None, ""

        parent = target.parentWidget()
        if isinstance(parent, QAbstractItemView) and target is parent.viewport():
            idx = parent.indexAt(target.mapFromGlobal(global_pos))
            if idx.isValid():
                role_tip = idx.data(Qt.ItemDataRole.ToolTipRole)
                if isinstance(role_tip, str) and role_tip.strip():
                    return target, (idx.row(), idx.column()), role_tip.strip()

        cur: Optional[QWidget] = target
        while cur is not None:
            if self._is_bubble_or_child(cur):
                return None, None, ""
            tip = cur.toolTip().strip()
            if tip:
                return cur, None, tip
            if cur.isWindow():
                break
            cur = cur.parentWidget()
        return None, None, ""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if et == QEvent.Type.ToolTip:
            return True

        if et in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel,
            QEvent.Type.KeyPress,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.ApplicationDeactivate,
        ):
            self.hide_tooltip(cancel_pending=True)
            return False

        if isinstance(obj, QWidget) and not self._is_bubble_or_child(obj):
            if et in (QEvent.Type.Hide, QEvent.Type.Close, QEvent.Type.Leave):
                active = self._active_widget() if self._active_widget is not None else None
                pending = self._pending_widget() if self._pending_widget is not None else None
                if (
                    obj is active
                    or (active is not None and obj.isAncestorOf(active))
                    or obj is pending
                    or (pending is not None and obj.isAncestorOf(pending))
                ):
                    self.hide_tooltip(cancel_pending=True)
            elif et in (QEvent.Type.Enter, QEvent.Type.HoverMove, QEvent.Type.MouseMove):
                if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
                    self.hide_tooltip(cancel_pending=True)
                    return False
                gpos = QCursor.pos()
                self._handle_hover(obj, gpos)
        return False

    def _handle_hover(self, widget: QWidget, global_pos: QPoint) -> None:
        target, item_key, tip = self._resolve_tooltip(widget, global_pos)
        if target is None or not tip:
            self.hide_tooltip(cancel_pending=True)
            return

        active = self._active_widget() if self._active_widget is not None else None
        if (
            self._bubble is not None
            and self._bubble.isVisible()
            and active is target
            and self._active_item_key == item_key
        ):
            return

        if self._bubble is not None and self._bubble.isVisible():
            self.hide_tooltip(cancel_pending=False)

        pending = self._pending_widget() if self._pending_widget is not None else None
        if pending is target and self._pending_item_key == item_key and self._delay_timer.isActive():
            if (global_pos - self._pending_pos).manhattanLength() > self.MOVE_RESET_THRESHOLD:
                self._pending_pos = QPoint(global_pos)
                self._delay_timer.start(self.SHOW_DELAY_MS)
            return

        self._pending_widget = weakref.ref(target)
        self._pending_item_key = item_key
        self._pending_pos = QPoint(global_pos)
        self._delay_timer.start(self.SHOW_DELAY_MS)

    def _on_delay_timeout(self) -> None:
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return
        pending = self._pending_widget() if self._pending_widget is not None else None
        if pending is None or not pending.isVisible():
            return

        if QApplication.platformName() == "offscreen":
            gpos = QPoint(self._pending_pos)
            target: Optional[QWidget] = pending
            item_key = self._pending_item_key
            tip = pending.toolTip().strip()
        else:
            gpos = QCursor.pos()
            if (gpos - self._pending_pos).manhattanLength() > self.MOVE_RESET_THRESHOLD:
                self._pending_pos = QPoint(gpos)
                self._delay_timer.start(self.SHOW_DELAY_MS)
                return
            target, item_key, tip = self._resolve_tooltip(pending, gpos)
            if target is not pending or item_key != self._pending_item_key:
                return

        if target is None or not tip:
            return

        if self._bubble is None:
            self._bubble = _SmoothToolTipBubble()
        self._bubble.show_tip(tip, gpos)
        self._active_widget = weakref.ref(target)
        self._active_item_key = item_key

        duration = target.toolTipDuration()
        self._auto_hide_timer.start(duration if duration > 0 else self.DEFAULT_HIDE_MS)
        self._hide_check_timer.start()

    def _check_still_hovered(self) -> None:
        if self._bubble is None or not self._bubble.isVisible():
            self._hide_check_timer.stop()
            return
        active = self._active_widget() if self._active_widget is not None else None
        if active is None or not active.isVisible() or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self.hide_tooltip(cancel_pending=True)
            return
        if QApplication.platformName() != "offscreen":
            target, item_key, tip = self._resolve_tooltip(None, QCursor.pos())
            if target is not active or item_key != self._active_item_key or not tip:
                self.hide_tooltip(cancel_pending=True)

    def hide_tooltip(self, *, cancel_pending: bool = True) -> None:
        self._auto_hide_timer.stop()
        self._hide_check_timer.stop()
        if cancel_pending:
            self._delay_timer.stop()
            self._pending_widget = None
            self._pending_item_key = None
        self._active_widget = None
        self._active_item_key = None
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.hide()


def install_global_tooltips(app: QApplication) -> _GlobalToolTipController:
    """Підключає глобальні згладжені підказки зі сталим розміром і повною затримкою наведення."""
    existing = getattr(app, "_global_tooltip_controller", None)
    if existing is not None:
        return existing
    ctrl = _GlobalToolTipController(app)
    app.installEventFilter(ctrl)
    setattr(app, "_global_tooltip_controller", ctrl)
    return ctrl



class CollapsibleHeaderButton(QToolButton):
    """Заголовок згортуваної картки, який уміє стискатися під ширину вузького вікна."""

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), 120), hint.height())



class WrappingCheckBox(QWidget):
    """Чекбокс із перенесенням довгого тексту по рядках і повним API QCheckBox."""

    toggled = Signal(bool)
    stateChanged = Signal(int)

    _BASE_LABEL_CSS = (
        "background: transparent; border: none; color: #F1F5F9; "
        "font-size: 13px; padding: 0px; margin: 0px;"
    )
    _BOX_SIZE = 20
    _SPACING = 9

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._font_px: int = 13
        self._font_weight: int = 400
        self.setMinimumWidth(0)
        sp = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(self._SPACING)

        self._box = QCheckBox("")
        self._box.setObjectName("wrapCheckIndicator")
        self._box.setFixedSize(self._BOX_SIZE, self._BOX_SIZE)
        self._box.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._box.setCursor(Qt.CursorShape.PointingHandCursor)

        self._label = QLabel(text)
        self._label.setWordWrap(True)
        self._label.setMinimumWidth(0)
        self._label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        lsp = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        lsp.setHeightForWidth(True)
        self._label.setSizePolicy(lsp)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._label.setCursor(Qt.CursorShape.PointingHandCursor)
        self._label.setStyleSheet(f"QLabel {{ {self._BASE_LABEL_CSS} }}")
        self._label.installEventFilter(self)

        lay.addWidget(self._box, 0, Qt.AlignmentFlag.AlignTop)
        # Keep the label at its natural height when a neighboring widget makes
        # the row taller; otherwise wrapped checkbox text drifts vertically.
        lay.addWidget(self._label, 1, Qt.AlignmentFlag.AlignTop)

        self._box.toggled.connect(self.toggled.emit)
        self._box.stateChanged.connect(self.stateChanged.emit)

    def _effective_label_font(self) -> QFont:
        f = QFont(self._label.font())
        if not f.family():
            f.setFamily("Segoe UI")
        f.setPixelSize(max(10, self._font_px))
        if self._font_weight >= 700:
            f.setWeight(QFont.Weight.Bold)
        elif self._font_weight >= 600:
            f.setWeight(QFont.Weight.DemiBold)
        else:
            f.setWeight(QFont.Weight.Normal)
        return f

    def _single_line_text_size(self) -> QSize:
        fm = QFontMetrics(self._effective_label_font())
        txt = self._label.text() or ""
        br = fm.boundingRect(txt)
        w = max(fm.horizontalAdvance(txt), br.width()) + 10
        h = max(self._BOX_SIZE, fm.height() + 4)
        return QSize(w, h)

    def sizeHint(self) -> QSize:
        ts = self._single_line_text_size()
        return QSize(self._BOX_SIZE + self._SPACING + ts.width(), ts.height())

    def minimumSizeHint(self) -> QSize:
        ts = self._single_line_text_size()
        return QSize(0, ts.height())

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        ts = self._single_line_text_size()
        avail = max(1, int(width) - self._BOX_SIZE - self._SPACING)
        if avail >= ts.width():
            return ts.height()
        lh = self._label.heightForWidth(avail)
        return max(ts.height(), int(lh) if lh > 0 else ts.height())

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._label and event.type() == QEvent.Type.MouseButtonRelease:
            if hasattr(event, "button") and event.button() == Qt.MouseButton.LeftButton and self._box.isEnabled():
                if self._label.rect().contains(event.pos()):
                    self._box.click()
                    return True
        return super().eventFilter(obj, event)

    def isChecked(self) -> bool:
        return self._box.isChecked()

    def setChecked(self, checked: bool) -> None:
        self._box.setChecked(bool(checked))

    def checkState(self) -> Qt.CheckState:
        return self._box.checkState()

    def setCheckState(self, state: Qt.CheckState) -> None:
        self._box.setCheckState(state)

    def toggle(self) -> None:
        self._box.toggle()

    def click(self) -> None:
        self._box.click()

    def text(self) -> str:
        return self._label.text()

    def setText(self, text: str) -> None:
        self._label.setText(text)
        self.updateGeometry()

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self._box.setEnabled(enabled)
        self._label.setEnabled(enabled)

    def setToolTip(self, tip: str) -> None:
        super().setToolTip(tip)
        self._box.setToolTip(tip)
        self._label.setToolTip(tip)

    def setStyleSheet(self, style: str) -> None:
        self._font_px = 13
        self._font_weight = 400
        if style:
            import re as _re

            m_sz = _re.search(r"font-size\s*:\s*(\d+(?:\.\d+)?)\s*px", style, _re.IGNORECASE)
            if m_sz:
                self._font_px = max(10, round(float(m_sz.group(1))))
            m_wt = _re.search(r"font-weight\s*:\s*(\d+|bold)", style, _re.IGNORECASE)
            if m_wt:
                wt_raw = m_wt.group(1).lower()
                self._font_weight = 700 if wt_raw == "bold" else int(wt_raw)
        if style and "{" not in style:
            self._label.setStyleSheet(f"QLabel {{ {self._BASE_LABEL_CSS} {style} }}")
        else:
            self._label.setStyleSheet(f"QLabel {{ {self._BASE_LABEL_CSS} }}")
        self.updateGeometry()

    def blockSignals(self, block: bool) -> bool:
        self._box.blockSignals(block)
        return super().blockSignals(block)



class WrappingRowLayout(QLayout):
    """Адаптивний горизонтальний ряд: тримає елементи в один рядок і переносить при звуженні вікна."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        h_spacing: int = 8,
        v_spacing: int = 6,
        expand_index: int = -1,
        expand_min_width: int = 120,
    ) -> None:
        super().__init__(parent)
        self._items: List[Any] = []
        self._h_spacing = max(0, int(h_spacing))
        self._v_spacing = max(0, int(v_spacing))
        self._expand_index = int(expand_index)
        self._expand_min_width = max(40, int(expand_min_width))

    def __del__(self) -> None:
        while self._items:
            self.takeAt(0)

    def addItem(self, item: Any) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Any:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Any:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, max(1, int(width)), 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        left, top, right, bottom = self.getContentsMargins()
        max_w = 0
        max_h = 0
        for idx, item in enumerate(self._items):
            if item.isEmpty():
                continue
            sz = item.minimumSize()
            item_w = max(self._expand_min_width, sz.width()) if idx == self._expand_index else sz.width()
            max_w = max(max_w, item_w)
            max_h = max(max_h, sz.height())
        return QSize(max_w + left + right, max_h + top + bottom)

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        left, top, right, bottom = self.getContentsMargins()
        avail_w = max(1, rect.width() - left - right)
        rows: List[List[tuple[int, Any, int, int]]] = []
        cur_row: List[tuple[int, Any, int, int]] = []
        cur_w = 0

        for idx, item in enumerate(self._items):
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            req_w = (
                max(self._expand_min_width, item.minimumSize().width())
                if idx == self._expand_index
                else hint.width()
            )
            step = req_w if not cur_row else (self._h_spacing + req_w)
            if cur_row and (cur_w + step > avail_w):
                rows.append(cur_row)
                cur_row = [(idx, item, hint.width(), hint.height())]
                cur_w = req_w
            else:
                cur_row.append((idx, item, hint.width(), hint.height()))
                cur_w += step
        if cur_row:
            rows.append(cur_row)

        y = rect.y() + top
        for row_idx, row in enumerate(rows):
            used_w = sum(item_w for _, _, item_w, _ in row) + self._h_spacing * max(0, len(row) - 1)
            extra = avail_w - used_w
            widths: List[int] = [item_w for _, _, item_w, _ in row]
            expand_pos = next((pos for pos, (idx, _, _, _) in enumerate(row) if idx == self._expand_index), -1)
            if expand_pos >= 0:
                min_expand = max(self._expand_min_width, row[expand_pos][1].minimumSize().width())
                widths[expand_pos] = max(min_expand, widths[expand_pos] + extra)
            elif len(widths) == 1 and widths[0] > avail_w:
                widths[0] = avail_w

            row_h = 0
            x = rect.x() + left
            for pos, (_, item, _hint_w, hint_h) in enumerate(row):
                w = min(widths[pos], avail_w) if widths[pos] > avail_w else widths[pos]
                h = item.heightForWidth(w) if item.hasHeightForWidth() else hint_h
                row_h = max(row_h, h)
                widths[pos] = w

            for pos, (_, item, _, _) in enumerate(row):
                w = widths[pos]
                h = item.heightForWidth(w) if item.hasHeightForWidth() else item.sizeHint().height()
                if not test_only:
                    y_off = max(0, (row_h - h) // 2)
                    item.setGeometry(QRect(QPoint(x, y + y_off), QSize(w, h)))
                x += w + self._h_spacing

            y += row_h
            if row_idx + 1 < len(rows):
                y += self._v_spacing

        return max(1, (y - rect.y()) + bottom)



def _find_scroll_area_and_content(widget: Optional[QWidget]) -> tuple[Optional[QScrollArea], Optional[QWidget]]:
    """Знаходить найближчу QScrollArea та її внутрішній content-віджет, у якому лежить картка."""
    p = widget.parentWidget() if widget is not None else None
    while p is not None:
        gp = p.parentWidget()
        if gp is not None and isinstance(gp.parentWidget(), QScrollArea):
            return gp.parentWidget(), p
        p = gp
    return None, None



def _polish_widget_tree(widget: QWidget) -> None:
    """Прогріває стилі й метрики шрифтів перед першим обчисленням висоти вмісту."""
    try:
        widget.ensurePolished()
        for child in widget.findChildren(QWidget):
            child.ensurePolished()
    except RuntimeError:
        pass



def _activate_layout_tree(widget: QWidget) -> None:
    """Перераховує layout самого віджета та його піддерева після зміни ширини чи видимості."""
    lay = widget.layout()
    if lay is not None:
        lay.invalidate()
    for child in widget.findChildren(QWidget):
        c_lay = child.layout()
        if c_lay is not None:
            c_lay.invalidate()
        child.updateGeometry()
    if lay is not None:
        lay.activate()
    for child in widget.findChildren(QWidget):
        c_lay = child.layout()
        if c_lay is not None:
            c_lay.activate()
    widget.updateGeometry()



def _measure_widget_height_for_width(widget: QWidget, avail_w: int) -> int:
    """Обчислює потрібну висоту розкривного тіла для заданої ширини."""
    lay = widget.layout()
    w = max(120, int(avail_w))
    if lay is not None and lay.hasHeightForWidth():
        h = lay.heightForWidth(w)
    elif widget.hasHeightForWidth():
        h = widget.heightForWidth(w)
    else:
        h = widget.sizeHint().height()
        if lay is not None:
            h = max(h, lay.sizeHint().height())
    if lay is not None:
        h = max(h, lay.minimumSize().height())
    return max(1, int(h))



class _CollapsibleClipHost(QWidget):
    """Прозорий контейнер-шторка: під час анімації обрізає висоту, а в спокої транслює розмір body."""

    def __init__(self, body: QWidget, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._body = body
        setattr(self, "_is_collapsible_clip", True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def hasHeightForWidth(self) -> bool:
        return self._body.hasHeightForWidth() or (
            self._body.layout() is not None and self._body.layout().hasHeightForWidth()
        )

    def heightForWidth(self, width: int) -> int:
        if self.minimumHeight() == self.maximumHeight():
            return self.minimumHeight()
        return _measure_widget_height_for_width(self._body, max(width, self.minimumWidth()))

    def sizeHint(self) -> QSize:
        if self.minimumHeight() == self.maximumHeight():
            w = max(self.width(), self._body.sizeHint().width(), 1)
            return QSize(w, self.minimumHeight())
        w = self.width() if self.width() > 20 else max(self._body.sizeHint().width(), 1)
        return QSize(max(self._body.sizeHint().width(), 1), _measure_widget_height_for_width(self._body, w))

    def minimumSizeHint(self) -> QSize:
        if self.minimumHeight() == self.maximumHeight():
            return QSize(self._body.minimumSizeHint().width(), self.minimumHeight())
        lay = self._body.layout()
        min_sz = lay.minimumSize() if lay is not None else self._body.minimumSizeHint()
        return QSize(max(self._body.minimumSizeHint().width(), min_sz.width()), max(self._body.minimumSizeHint().height(), min_sz.height()))



def _ensure_collapsible_clip_host(
    body: QWidget,
) -> tuple[QWidget, Optional[QVBoxLayout], Optional[QWidget]]:
    """
    Обгортає `body` у прозорий кліпер з власним layout.
    Внутрішній layout `body` залишається завжди увімкненим, а шторка змінює
    тільки висоту кліпера — без розкиданого тексту при першому показі
    й без порожніх блоків при повторному відкритті.
    """
    parent = body.parentWidget()
    if parent is not None and bool(getattr(parent, "_is_collapsible_clip", False)):
        clip_lay = parent.layout()
        return parent, clip_lay if isinstance(clip_lay, QVBoxLayout) else None, parent.parentWidget()

    card = parent
    if card is not None:
        card_lay = card.layout()
        if isinstance(card_lay, QBoxLayout) and card_lay.indexOf(body) >= 0:
            clip = _CollapsibleClipHost(body, card)
            clip_lay = QVBoxLayout(clip)
            clip_lay.setContentsMargins(0, 0, 0, 0)
            clip_lay.setSpacing(0)
            was_visible = not body.isHidden()
            card_lay.replaceWidget(body, clip)
            clip_lay.addWidget(body)
            clip.setVisible(was_visible)
            return clip, clip_lay, card

    return body, None, card



def sync_collapsible_parent_layout(body: Optional[QWidget]) -> None:
    """Оновлює геометрію розкритої картки та QScrollArea після зміни контенту всередині."""
    if body is None:
        return
    parent = body.parentWidget()
    is_clip = parent is not None and bool(getattr(parent, "_is_collapsible_clip", False))
    clip = parent if is_clip else body
    card = clip.parentWidget() if is_clip else parent
    scroll_area, content = _find_scroll_area_and_content(clip)
    _activate_layout_tree(body)
    if clip is not body:
        clip_lay = clip.layout()
        if isinstance(clip_lay, QBoxLayout) and clip_lay.indexOf(body) >= 0:
            # Скидаємо внутрішній heightForWidth-кеш QWidgetItemV2 у Qt6,
            # який інакше зберігає застарілу висоту при тій самій ширині.
            old_body_it = clip_lay.takeAt(clip_lay.indexOf(body))
            if old_body_it is not None:
                del old_body_it
            clip_lay.addWidget(body)
            clip_lay.invalidate()
        clip.updateGeometry()
    if card is not None and isinstance(card.layout(), QBoxLayout):
        cbox = card.layout()
        idx = cbox.indexOf(clip)
        if idx >= 0:
            old_clip_it = cbox.takeAt(idx)
            if old_clip_it is not None:
                del old_clip_it
            cbox.insertWidget(idx, clip)
        card.updateGeometry()
    _sync_collapsible_scroll_layout(card, scroll_area, content, release_min_height=True)
    if clip is not body:
        clip_lay = clip.layout()
        if clip_lay is not None:
            clip_lay.activate()
    _activate_layout_tree(body)



def _sync_collapsible_scroll_layout(
    card: Optional[QWidget],
    scroll_area: Optional[QScrollArea],
    content: Optional[QWidget],
    *,
    release_min_height: bool = False,
) -> None:
    """
    Синхронно оновлює висоту `card` та `QScrollArea.widget()` в одному кроці,
    щоб картки ВИЩЕ за згортуваний блок не стискалися й не смикалися на жоден піксель.
    """
    if card is not None:
        card.updateGeometry()
        if card.layout() is not None:
            card.layout().invalidate()
            card.layout().activate()
    if content is None or scroll_area is None:
        return
    c_lay = content.layout()
    if c_lay is None:
        return
    c_lay.invalidate()
    vp = scroll_area.viewport()
    vp_w = max(1, vp.width())
    vp_h = max(1, vp.height())
    target_w = max(vp_w, c_lay.minimumSize().width())
    need_h = c_lay.heightForWidth(target_w) if c_lay.hasHeightForWidth() else c_lay.sizeHint().height()
    need_h = max(need_h, c_lay.minimumSize().height(), vp_h)
    content.setMinimumHeight(0 if release_min_height else need_h)
    content.resize(target_w, need_h)
    c_lay.activate()



def toggle_collapsible_widget(
    btn: Any,
    body: QWidget,
    expanded: bool,
    *,
    duration_ms: int = 210,
    on_collapsed: Optional[Callable[[], None]] = None,
) -> None:
    """Плавно розгортає або згортає тіло картки шторкою без ривків і обрізання елементів."""
    if btn is not None and hasattr(btn, "setArrowType"):
        btn.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    prev_anim = getattr(body, "_collapse_anim", None)
    if prev_anim is not None:
        try:
            prev_anim.stop()
            prev_anim.deleteLater()
        except Exception:
            pass
        setattr(body, "_collapse_anim", None)

    clip, clip_lay, card = _ensure_collapsible_clip_host(body)
    scroll_area, content = _find_scroll_area_and_content(clip)
    body_lay = body.layout()

    if expanded:
        avail_w = clip.width() if (clip.isVisible() and clip.width() > 20) else 0
        if avail_w <= 20 and card is not None and card.width() > 20:
            p_lay = card.layout()
            lm = p_lay.contentsMargins() if p_lay is not None else card.contentsMargins()
            avail_w = max(200, card.width() - lm.left() - lm.right())
        if avail_w <= 20 and scroll_area is not None:
            avail_w = max(200, scroll_area.viewport().width() - 40)
        avail_w = max(200, int(avail_w))

        start_h = max(0, int(clip.height())) if clip.isVisible() else 0

        if body_lay is not None:
            body_lay.setEnabled(True)
        body.setMinimumHeight(0)
        body.setMaximumHeight(16777215)

        if clip_lay is not None:
            # Тримаємо внутрішній layout `body` повністю активним, заморожуючи лише
            # висоту обгортки `clip` на час анімації.
            clip_lay.setEnabled(False)
            clip.setFixedHeight(start_h)
            clip.setVisible(True)
            body.setVisible(True)
            _polish_widget_tree(body)
            body.resize(avail_w, max(body.height(), 60))
            _activate_layout_tree(body)
            target_h = _measure_widget_height_for_width(body, avail_w)
            body.setGeometry(0, 0, avail_w, target_h)
            _activate_layout_tree(body)
            refined_h = _measure_widget_height_for_width(body, avail_w)
            if refined_h != target_h:
                target_h = refined_h
                body.setGeometry(0, 0, avail_w, target_h)
                _activate_layout_tree(body)
        else:
            body.setVisible(True)
            _polish_widget_tree(body)
            body.resize(avail_w, max(body.height(), 60))
            _activate_layout_tree(body)
            target_h = _measure_widget_height_for_width(body, avail_w)
            if body_lay is not None:
                body.resize(avail_w, target_h)
                _activate_layout_tree(body)
                body_lay.setEnabled(False)
            body.setFixedHeight(start_h)

        _sync_collapsible_scroll_layout(card, scroll_area, content)
    else:
        if not clip.isVisible():
            if clip_lay is not None:
                clip_lay.setEnabled(True)
            elif body_lay is not None:
                body_lay.setEnabled(True)
            body.setVisible(False)
            body.setMinimumHeight(0)
            body.setMaximumHeight(16777215)
            clip.setMinimumHeight(0)
            clip.setMaximumHeight(16777215)
            _sync_collapsible_scroll_layout(card, scroll_area, content, release_min_height=True)
            if on_collapsed is not None:
                on_collapsed()
            return
        start_h = max(0, int(clip.height()))
        target_h = 0
        if clip_lay is not None:
            clip_lay.setEnabled(False)
            cur_w = max(200, int(clip.width() or body.width()))
            hold_h = max(start_h, _measure_widget_height_for_width(body, cur_w))
            body.setGeometry(0, 0, cur_w, hold_h)
        elif body_lay is not None:
            body_lay.setEnabled(False)
        clip.setFixedHeight(start_h)
        _sync_collapsible_scroll_layout(card, scroll_area, content)

    if start_h == target_h or duration_ms <= 0:
        if clip_lay is not None:
            clip.setMinimumHeight(0)
            clip.setMaximumHeight(16777215)
            clip.setVisible(expanded)
            body.setVisible(expanded)
            clip_lay.setEnabled(True)
            clip_lay.invalidate()
            if expanded:
                _activate_layout_tree(body)
            clip_lay.activate()
            clip.updateGeometry()
        else:
            if body_lay is not None:
                body_lay.setEnabled(True)
                body_lay.invalidate()
            body.setMinimumHeight(0)
            body.setMaximumHeight(16777215)
            body.setVisible(expanded)
            if expanded:
                _activate_layout_tree(body)
        _sync_collapsible_scroll_layout(card, scroll_area, content, release_min_height=True)
        if not expanded and on_collapsed is not None:
            on_collapsed()
        return

    anim = QVariantAnimation(body)
    anim.setDuration(int(duration_ms))
    anim.setStartValue(int(start_h))
    anim.setEndValue(int(target_h))
    anim.setEasingCurve(QEasingCurve.Type.OutCubic if expanded else QEasingCurve.Type.InOutCubic)

    def _on_val(val: Any) -> None:
        try:
            clip.setFixedHeight(max(0, int(val)))
            if expanded and clip_lay is not None:
                cur_w = clip.width()
                if cur_w > 20 and abs(cur_w - body.width()) > 1:
                    new_h = max(target_h, _measure_widget_height_for_width(body, cur_w))
                    body.setGeometry(0, 0, cur_w, new_h)
                    _activate_layout_tree(body)
            _sync_collapsible_scroll_layout(card, scroll_area, content)
        except RuntimeError:
            pass

    def _on_done() -> None:
        try:
            if getattr(body, "_collapse_anim", None) is anim:
                setattr(body, "_collapse_anim", None)
            if expanded:
                if clip_lay is not None:
                    clip.setMinimumHeight(0)
                    clip.setMaximumHeight(16777215)
                    clip_lay.setEnabled(True)
                    clip_lay.invalidate()
                    _activate_layout_tree(body)
                    clip_lay.activate()
                    clip.updateGeometry()
                else:
                    if body_lay is not None:
                        body_lay.setEnabled(True)
                    body.setMinimumHeight(0)
                    body.setMaximumHeight(16777215)
                    _activate_layout_tree(body)
                _sync_collapsible_scroll_layout(card, scroll_area, content, release_min_height=True)
            else:
                clip.setVisible(False)
                body.setVisible(False)
                if clip_lay is not None:
                    clip.setMinimumHeight(0)
                    clip.setMaximumHeight(16777215)
                    clip_lay.setEnabled(True)
                    clip_lay.invalidate()
                    clip.updateGeometry()
                else:
                    if body_lay is not None:
                        body_lay.setEnabled(True)
                        body_lay.invalidate()
                    body.setMinimumHeight(0)
                    body.setMaximumHeight(16777215)
                body.updateGeometry()
                _sync_collapsible_scroll_layout(card, scroll_area, content, release_min_height=True)
                if on_collapsed is not None:
                    on_collapsed()
        except RuntimeError:
            pass

    anim.valueChanged.connect(_on_val)
    anim.finished.connect(_on_done)
    setattr(body, "_collapse_anim", anim)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)



def make_label_selectable(
    label: QLabel,
    *,
    allow_links: bool = True,
    ibeam_cursor: bool = True,
) -> QLabel:
    """Вмикає виділення й копіювання тексту мишею в QLabel-підказках."""
    flags = Qt.TextInteractionFlag.TextSelectableByMouse
    if allow_links:
        flags |= Qt.TextInteractionFlag.LinksAccessibleByMouse
    label.setTextInteractionFlags(flags)
    if ibeam_cursor:
        label.setCursor(Qt.CursorShape.IBeamCursor)
    return label


def close_registered_non_modal_dialogs(owner: Optional[QObject]) -> None:
    """Закриває всі зареєстровані немодальні підказки й гайди, прив'язані до вікна."""
    if owner is None:
        return
    registry = getattr(owner, "_sv_non_modal_dialogs", None)
    if not isinstance(registry, dict):
        return
    for dlg in list(registry.values()):
        try:
            dlg.close()
        except Exception:
            pass
    registry.clear()


def open_non_modal_dialog(
    owner: Optional[QObject],
    key: Any,
    factory: Callable[[], QDialog],
    *,
    on_reuse: Optional[Callable[[Any], None]] = None,
) -> QDialog:
    """
    Відкриває немодальне вікно підказки або гайду, не блокуючи головний UI.
    Якщо вікно з таким ключем уже відкрите — піднімає його на передній план.
    """
    registry: Optional[Dict[Any, QDialog]] = None
    if owner is not None:
        registry = getattr(owner, "_sv_non_modal_dialogs", None)
        if registry is None:
            registry = {}
            setattr(owner, "_sv_non_modal_dialogs", registry)
        existing = registry.get(key)
        if existing is not None:
            try:
                if existing.isVisible():
                    if on_reuse is not None:
                        on_reuse(existing)
                    existing.raise_()
                    existing.activateWindow()
                    return existing
            except RuntimeError:
                registry.pop(key, None)

    dlg = factory()
    dlg.setModal(False)
    dlg.setWindowModality(Qt.WindowModality.NonModal)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    if registry is not None:
        registry[key] = dlg

        def _cleanup(*_args) -> None:
            if registry is not None and registry.get(key) is dlg:
                registry.pop(key, None)

        dlg.finished.connect(_cleanup)
        dlg.destroyed.connect(_cleanup)

    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


class InfoPopupDialog(QDialog):
    """Просте та зрозуміле вікно пояснення функції при натисканні на кнопку (!)."""

    def __init__(self, title: str, explanation_html: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle(tr("dlg_f_001", "Підказка — {title}", title=title))
        self.setMinimumWidth(450)
        self.setMaximumWidth(550)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(14)

        self._hdr_label = QLabel(f"💡 {title}")
        self._hdr_label.setObjectName("dialogTitle")
        self._hdr_label.setWordWrap(True)
        self._hdr_label.setMaximumWidth(506)
        make_label_selectable(self._hdr_label)
        lay.addWidget(self._hdr_label)

        self._body_label = QLabel(explanation_html.replace("\n", "<br>"))
        self._body_label.setWordWrap(True)
        self._body_label.setMaximumWidth(506)
        self._body_label.setTextFormat(Qt.TextFormat.RichText)
        self._body_label.setStyleSheet(
            "background-color: #262C3D; border: 1px solid #38415C; border-radius: 10px; "
            "padding: 14px 16px; color: #F1F5F9; font-size: 14px; line-height: 1.48;"
        )
        make_label_selectable(self._body_label)
        lay.addWidget(self._body_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        ok_btn = QPushButton(tr("dlg_001", "Зрозуміло"))
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        lay.addLayout(btn_row)
        self.resize(520, 320)

    def set_content(self, title: str, explanation_html: str) -> None:
        self.setWindowTitle(tr("dlg_f_001", "Підказка — {title}", title=title))
        self._hdr_label.setText(f"💡 {title}")
        self._body_label.setText(explanation_html.replace("\n", "<br>"))
        self.adjustSize()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self, adjust_size=True)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            _dlg_ns().QTimer.singleShot(0, lambda: center_dialog_on_screen(self, adjust_size=True))



class LocalModelDownloadNoticeDialog(QDialog):
    """Попередження перед завантаженням локальної моделі про можливий тривалий перший запуск."""

    def __init__(self, engine_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg.local_notice.title", "Підготовка локальної моделі"))
        self.setMinimumWidth(460)
        self.setMaximumWidth(560)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(14)

        hdr = QLabel("⏳ " + tr("dlg.local_notice.header", "Перший запуск голосу займає 10–40 секунд ({name})", name=engine_name))
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        make_label_selectable(hdr)
        lay.addWidget(hdr)

        body_text = tr(
            "dlg.local_notice.body",
            "<b>Не дивуйтесь, якщо перша фраза думатиме довго!</b><br><br>"
            "• <b>Чому так:</b> щоразу після відкриття програми цьому голосу потрібно <b>10–40 секунд</b>, щоб підготуватись до роботи (найкраще це помітно одразу після встановлення).<br>"
            "• <b>А далі — швидко:</b> вже з <b>2-ї фрази</b> і до самого закриття програми озвучка триває всього <b>1–2 секунди</b>.<br>"
            "• <b>Надалі це рідко відчутно:</b> SilentVoice зазвичай сам підвантажує голос у фоні одразу після старту, тож чекати доведеться лише якщо почати говорити в перші секунди.<br><br>"
            "<i>Тож якщо перша фраза довго генерується — зачекайте й обов’язково спробуйте другу.</i>",
        )
        body = QLabel(body_text)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setStyleSheet(
            "background-color: #262C3D; border: 1px solid #38415C; border-radius: 10px; "
            "padding: 14px 16px; color: #F1F5F9; font-size: 14px; line-height: 1.48;"
        )
        make_label_selectable(body)
        lay.addWidget(body)

        self.dont_show_cb = QCheckBox(tr("dlg.local_notice.dont_show", "Більше не показувати це повідомлення"))
        self.dont_show_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.dont_show_cb)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton(tr("dlg.local_notice.cancel", "Скасувати"))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        ok_btn = QPushButton(tr("dlg.local_notice.continue", "Завантажити"))
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)

        lay.addLayout(btn_row)

    @property
    def dont_show_again(self) -> bool:
        return self.dont_show_cb.isChecked()



class Qwen3QuantChoiceDialog(QDialog):
    """Вибір моделі (ZONOS3-Mini або Qwen3-TTS 1.7B Q8), якщо на ПК менше 9 ГБ відеопам'яті."""

    def __init__(self, vram_gb: Optional[float], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg.qwen_quant.title", "Вибір GPU-моделі TTS"))
        self.setMinimumWidth(480)
        self.setMaximumWidth(580)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(14)

        if vram_gb is not None and vram_gb > 0:
            vram_rounded = round(float(vram_gb)) if abs(float(vram_gb) - round(float(vram_gb))) <= 0.35 else round(float(vram_gb), 1)
            vram_label = f"{int(vram_rounded)}" if isinstance(vram_rounded, int) or float(vram_rounded).is_integer() else f"{vram_rounded:.1f}"
            hdr_text = "🚀 " + tr(
                "dlg.qwen_quant.header_vram",
                "Виявлено менше 9 ГБ відеопам’яті (~{vram} ГБ VRAM)",
                vram=vram_label,
            )
        else:
            hdr_text = "🚀 " + tr(
                "dlg.qwen_quant.header_unknown",
                "Оберіть GPU-модель TTS для вашої відеокарти",
            )
        hdr = QLabel(hdr_text)
        hdr.setObjectName("dialogTitle")
        hdr.setWordWrap(True)
        make_label_selectable(hdr)
        lay.addWidget(hdr)

        body_text = tr(
            "dlg.qwen_quant.body",
            "<b>Яку модель ви хочете встановити?</b><br><br>"
            "• <b>ZONOS3-Mini</b> — менше використання відеопам’яті (<b>~2.5 ГБ VRAM</b>) та швидший старт мовлення.<br>"
            "• <b>Qwen3-TTS 1.7B (Q8)</b> — краща якість голосу, але більше використання відеопам’яті (<b>~3.5 ГБ VRAM</b>).<br><br>"
            "<i>Якщо у вас менше 9 ГБ відеопам’яті й ви плануєте грати в ігри паралельно з програмою, "
            "Qwen3-TTS (Q8) може не залишити достатньо відеопам’яті для гри.</i>",
        )
        body = QLabel(body_text)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setStyleSheet(
            "background-color: #262C3D; border: 1px solid #38415C; border-radius: 10px; "
            "padding: 14px 16px; color: #F1F5F9; font-size: 14px; line-height: 1.48;"
        )
        make_label_selectable(body)
        lay.addWidget(body)

        radio_style = (
            "QRadioButton { background-color: #202636; border: 1px solid #38415C; border-radius: 9px; "
            "padding: 10px 12px; color: #F8FAFC; font-size: 13px; font-weight: 600; spacing: 10px; }"
            "QRadioButton:hover { border-color: #635BFF; background-color: #262D42; }"
            "QRadioButton:checked { border-color: #7C5CFF; background-color: #2B2F4A; }"
        )
        self._group = QButtonGroup(self)

        self.radio_zonos3 = QRadioButton(
            tr("dlg.qwen_quant.opt_zonos3", "ZONOS3-Mini — менше відеопам’яті (~2.5 ГБ VRAM, рекомендовано для ігор)")
        )
        self.radio_zonos3.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio_zonos3.setStyleSheet(radio_style)
        self.radio_zonos3.setChecked(True)
        self._group.addButton(self.radio_zonos3)
        lay.addWidget(self.radio_zonos3)

        self.radio_q8 = QRadioButton(
            tr("dlg.qwen_quant.opt_q8", "Qwen3-TTS 1.7B (Q8) — краща якість (~3.5 ГБ VRAM)")
        )
        self.radio_q8.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio_q8.setStyleSheet(radio_style)
        self._group.addButton(self.radio_q8)
        lay.addWidget(self.radio_q8)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        cancel_btn = QPushButton(tr("dlg.local_notice.cancel", "Скасувати"))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        ok_btn = QPushButton(tr("dlg.qwen_quant.install", "Встановити"))
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)

        lay.addLayout(btn_row)

    @property
    def selected_engine(self) -> str:
        return "qwen3_tts" if self.radio_q8.isChecked() else "zonos3_mini"



class HelpButton(QPushButton):
    """
    Кругла кнопка зі знаком оклику (!) в кружечку.
    При наведенні показує коротку підказку, а при натисканні відкриває просте пояснення.
    """

    def __init__(self, title: str, explanation: str, parent: Optional[QWidget] = None) -> None:
        super().__init__("!", parent)
        self._title = title
        self._explanation = explanation
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_tooltip()
        self.setStyleSheet(
            """
            QPushButton {
                background-color: #333C57;
                color: #C7D2FE;
                border: 1px solid #52608A;
                border-radius: 10px;
                font-size: 11px;
                font-weight: 800;
                padding: 0px;
            }
            QPushButton:hover {
                background-color: #635BFF;
                color: #FFFFFF;
                border-color: #827BFF;
            }
            """
        )
        self.clicked.connect(self.show_help)

    def _resolved_explanation(self) -> str:
        txt = self._explanation
        replacements = {
            "{hk_toggle}": str(config.get("hotkey_toggle_input", "Ctrl+Space")),
            "{hk_conversation}": str(config.get("hotkey_conversation_mode", "Ctrl+Shift+Space")),
            "{hk_send}": str(config.get("hotkey_send", "Enter")),
            "{hk_cancel}": str(config.get("hotkey_cancel", "Esc")),
            "{hk_stop}": str(config.get("hotkey_stop_tts", "Alt+Shift+S")),
            "{hk_repeat}": str(config.get("hotkey_repeat_last", "Alt+Shift+R")),
        }
        for k, v in replacements.items():
            if k in txt:
                txt = txt.replace(k, v)
        return txt

    def _refresh_tooltip(self) -> None:
        resolved = self._resolved_explanation()
        plain_tip = (
            resolved.replace("<br/>", "\n")
            .replace("<br />", "\n")
            .replace("<br>", "\n")
            .replace("<b>", "")
            .replace("</b>", "")
            .replace("<i>", "")
            .replace("</i>", "")
            .replace("<code>", "")
            .replace("</code>", "")
        )
        self.setToolTip(tr("dlg_f_002", "{title}\n\n{plain_tip}\n\n(Натисніть, щоб прочитати детальніше)", title=self._title, plain_tip=plain_tip))

    def enterEvent(self, event) -> None:
        self._refresh_tooltip()
        super().enterEvent(event)

    def show_help(self) -> None:
        """Відкриває немодальне вікно з повним поясненням, не блокуючи головний UI."""
        owner = self.window() if self.parentWidget() is not None else None
        tracker: QObject = owner if owner is not None else self
        open_non_modal_dialog(
            tracker,
            ("help_button", id(self)),
            lambda: InfoPopupDialog(self._title, self._resolved_explanation(), owner),
            on_reuse=lambda d: d.set_content(self._title, self._resolved_explanation()),
        )

    def _show_help(self) -> None:
        self.show_help()



class DialogComboBox(QComboBox):
    """Охайний випадаючий список для діалогових вікон у єдиному стилі з головним вікном."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._error_border = False
        self.setMinimumHeight(33)

    def set_error_highlight(self, enabled: bool) -> None:
        self._error_border = enabled
        self.update()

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
        if self._error_border:
            border_col = QColor("#EF4444")
            pen_w = 2.0
        elif self.hasFocus() or self.underMouse():
            border_col = QColor("#7C5CFF")
            pen_w = 1.0
        else:
            border_col = QColor("#3E4766")
            pen_w = 1.0

        painter.setBrush(QColor("#1B1F2D"))
        painter.setPen(QPen(border_col, pen_w))
        painter.drawRoundedRect(rect, 8, 8)

        arrow_w = 22
        content_rect = rect.adjusted(10, 0, -(arrow_w + 3), 0)
        painter.setPen(QColor("#F8FAFC"))
        painter.setFont(self.font())
        fm = painter.fontMetrics()
        elided = fm.elidedText(self.currentText(), Qt.TextElideMode.ElideRight, max(12, content_rect.width()))
        painter.drawText(content_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        x_div = rect.right() - arrow_w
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



class ElidedLabel(QLabel):
    """Мітка в один рядок, яка обрізає занадто довгий текст із `...` без розтягування контейнера."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if text:
            self.setToolTip(text)

    def minimumSizeHint(self) -> QSize:
        sh = super().minimumSizeHint()
        return QSize(0, sh.height())

    def sizeHint(self) -> QSize:
        sh = super().sizeHint()
        return QSize(min(180, sh.width()), sh.height())

    def setText(self, text: str) -> None:
        super().setText(text)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(self.palette().color(self.foregroundRole()))
        elided = painter.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, max(10, self.width()))
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        painter.end()



class _SecretField(QLineEdit):
    def __init__(self, placeholder: str = "") -> None:
        super().__init__()
        self.edit = self
        self.setEchoMode(QLineEdit.EchoMode.Password)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self._eye_action = self.addAction(self._eye_icon(False), QLineEdit.ActionPosition.TrailingPosition)
        self._eye_action.setCheckable(True)
        self._eye_action.triggered.connect(self._toggle_visibility)
        self._update_eye_tooltip(False)
        self._set_eye_button_cursor()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._set_eye_button_cursor()

    def _set_eye_button_cursor(self) -> None:
        for button in self.findChildren(QToolButton):
            if button.defaultAction() is self._eye_action:
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                break

    @staticmethod
    def _eye_icon(visible: bool) -> QIcon:
        pixmap = QPixmap(20, 20)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#B8BEC7"), 1.8))
        eye = QPainterPath()
        eye.moveTo(1.5, 10)
        eye.cubicTo(5.5, 4.2, 14.5, 4.2, 18.5, 10)
        eye.cubicTo(14.5, 15.8, 5.5, 15.8, 1.5, 10)
        painter.drawPath(eye)
        painter.drawEllipse(QRectF(7.5, 7.5, 5, 5))
        if not visible:
            painter.drawLine(3.5, 16.5, 16.5, 3.5)
        painter.end()
        return QIcon(pixmap)

    def _toggle_visibility(self, visible: bool) -> None:
        self.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._eye_action.setIcon(self._eye_icon(visible))
        self._update_eye_tooltip(visible)

    def _update_eye_tooltip(self, visible: bool) -> None:
        key = "proxy.settings.hide_secret" if visible else "proxy.settings.show_secret"
        fallback = "Приховати пароль" if visible else "Показати пароль"
        self._eye_action.setToolTip(tr(key, fallback))



def paint_combobox_dropdown_chevron(widget: QComboBox, drop_width: float) -> None:
    """Малює стрілку-шеврон у правій кнопці розкриття комбобокса."""
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(
        QPen(
            QColor("#F8FAFC" if widget.underMouse() else "#C7D2FE"),
            2.0,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    cx = widget.width() - drop_width / 2
    cy = widget.height() / 2
    chevron = QPainterPath()
    chevron.moveTo(cx - 4.5, cy - 2.0)
    chevron.lineTo(cx, cy + 2.5)
    chevron.lineTo(cx + 4.5, cy - 2.0)
    painter.drawPath(chevron)
    painter.end()


class _SettingsComboBox(QComboBox):
    """Компактний список з окремою правою кнопкою-стрілкою."""

    _DROP_WIDTH = 36

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QComboBox { combobox-popup: 0; background-color: #1B1F2D; color: #F8FAFC; border: 1px solid #3E4766; "
            "border-radius: 8px; padding: 6px 8px; font-size: 13px; }"
            "QComboBox:focus { border: 1px solid #3E4766; }"
            "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 36px; "
            "border-left: 1px solid #323A54; border-top-right-radius: 8px; border-bottom-right-radius: 8px; "
            "background-color: transparent; }"
            "QComboBox::drop-down:hover { background-color: #23283B; }"
            "QComboBox::down-arrow { image: none; width: 0px; height: 0px; }"
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        paint_combobox_dropdown_chevron(self, self._DROP_WIDTH)

    def showPopup(self) -> None:
        super().showPopup()
        clamp_combo_popup_to_screen(self)



_ACTIVE_BG_BRIDGES: dict[int, "_AsyncTaskBridge"] = {}



class _AsyncTaskBridge(QObject):
    """Передає результат фонової задачі назад у головний потік Qt."""

    finished = Signal(object, str)



def run_in_background(
    parent: Optional[QObject],
    fn: Callable[[], Any],
    on_done: Callable[[Any, str], None],
) -> None:
    """
    Запускає fn() у фоновому потоці та безпечно викликає on_done(result, error) у GUI-потоці.
    Утримує сильне посилання на QObject-міст виключно на головному потоці (через _ACTIVE_BG_BRIDGES),
    а у фоновий потік передає weakref — це запобігає race condition у shiboken6.abi3.dll!releaseWrapper.
    """
    try:
        from shiboken6 import isValid as _qt_is_valid
    except Exception:
        def _qt_is_valid(_obj: Any) -> bool:
            return True

    bridge = _AsyncTaskBridge(parent)
    bridge_id = id(bridge)
    _ACTIVE_BG_BRIDGES[bridge_id] = bridge
    state_lock = threading.Lock()
    destroyed = False

    def _on_destroyed(*_args: Any) -> None:
        nonlocal destroyed
        with state_lock:
            destroyed = True
            _removed = _ACTIVE_BG_BRIDGES.pop(bridge_id, None)
        del _removed

    def _cleanup_and_deliver(res: Any, err: str) -> None:
        try:
            parent_ok = parent is None or _qt_is_valid(parent)
            if not destroyed and parent_ok and _qt_is_valid(bridge):
                on_done(res, err)
        finally:
            with state_lock:
                _removed = _ACTIVE_BG_BRIDGES.pop(bridge_id, None)
            del _removed
            try:
                if _qt_is_valid(bridge):
                    bridge.deleteLater()
            except Exception:
                pass

    bridge.destroyed.connect(_on_destroyed)
    if parent is not None:
        try:
            parent.destroyed.connect(_on_destroyed)
        except Exception:
            pass
    bridge.finished.connect(_cleanup_and_deliver, Qt.ConnectionType.QueuedConnection)
    bridge_ref = weakref.ref(bridge)

    def _worker() -> None:
        res: Any = None
        err = ""
        try:
            res = fn()
        except Exception as exc:
            err = str(exc)
        with state_lock:
            if destroyed:
                return
            b = bridge_ref()
            if b is None or not _qt_is_valid(b):
                return
            try:
                b.finished.emit(res, err)
            except RuntimeError:
                pass
            finally:
                b = None

    threading.Thread(target=_worker, daemon=True).start()



def _create_secret_input_row(
    placeholder: str,
    initial_value: str = "",
    parent: Optional[QWidget] = None,
) -> tuple[QWidget, QLineEdit]:
    """Створює рядок із прихованим полем вводу та кнопкою «Показати / Сховати»."""
    row_w = QWidget(parent)
    lay = QHBoxLayout(row_w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)

    edit = QLineEdit(initial_value)
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setPlaceholderText(placeholder)
    lay.addWidget(edit, 1)

    btn = QPushButton(tr("ui_145", "Показати"))
    btn.setMinimumWidth(86)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _toggle() -> None:
        if edit.echoMode() == QLineEdit.EchoMode.Password:
            edit.setEchoMode(QLineEdit.EchoMode.Normal)
            btn.setText(tr("ui_146", "Сховати"))
        else:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            btn.setText(tr("ui_145", "Показати"))

    btn.clicked.connect(_toggle)
    lay.addWidget(btn)
    return row_w, edit



def _render_qr_pixmap(url: str, size: int = 212) -> QPixmap:
    """Рендерить URL авторизації Telegram (tg://login?token=...) у чіткий QPixmap QR-коду."""
    from core.telegram_silero import ensure_qrcode_installed

    ensure_qrcode_installed()
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=1,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    img = QImage(n, n, QImage.Format.Format_RGB32)
    white = QColor(255, 255, 255).rgb()
    dark = QColor(15, 23, 42).rgb()
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            img.setPixel(x, y, dark if cell else white)
    return QPixmap.fromImage(img).scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
