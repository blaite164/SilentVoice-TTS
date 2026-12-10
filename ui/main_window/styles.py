"""ui/main_window/styles.py — QSS-стилізація головного вікна, іконка та базові UI-утиліти."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from core.config import BASE_DIR, BUNDLE_DIR

from ui.dialogs import HelpButton


CARD_ACTION_BTN_WIDTH = 110

OLLAMA_RECOMMENDED_MODELS = [
    "gemma3:4b",
    "qwen2.5:3b-instruct",
    "qwen3.5:4b",
    "qwen3.5:9b",
]

DEFAULT_WINDOW_WIDTH_RATIO = 1247.0 / 1920.0


def calculate_default_window_width(screen_width: int) -> int:
    """Обчислює базову ширину вікна пропорційно до ширини екрана (1247 при 1920)."""
    return max(540, round(max(1, int(screen_width)) * DEFAULT_WINDOW_WIDTH_RATIO))


MAIN_STYLESHEET = """
QMainWindow, QWidget#centralRoot {
    background-color: #1E2230;
    color: #F8FAFC;
    font-family: 'Segoe UI', system-ui, sans-serif;
}
QScrollArea {
    background: transparent;
    border: none;
}
QWidget#scrollContent {
    background: transparent;
}
/* Права панель навігації (компактна, зі справжніми кнопками без нижньої тіні) */
QFrame#rightSidebar {
    background-color: #252A3B;
    border-left: 1px solid #363E57;
}
QPushButton.navBtn {
    background-color: #2E354B;
    color: #E2E8F0;
    border: 1px solid #414B69;
    border-radius: 10px;
    padding: 9px 11px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
}
QPushButton.navBtn:hover {
    background-color: #38415C;
    border-color: #6366F1;
    color: #FFFFFF;
}
QPushButton.navBtn[active="true"] {
    background-color: #635BFF;
    color: #FFFFFF;
    border: 1px solid #8A84FF;
    font-weight: 700;
}
/* Картки */
QFrame.card {
    background-color: #262B3D;
    border: 1px solid #373F59;
    border-radius: 12px;
}
QFrame.cardHighlight {
    background-color: #2A3047;
    border: 1px solid #55589C;
    border-radius: 12px;
}
QLabel {
    selection-background-color: #635BFF;
    selection-color: #FFFFFF;
}
QLabel:disabled {
    color: #6E7790;
}
QLabel.sectionTitle {
    color: #FFFFFF;
    font-size: 19px;
    font-weight: 700;
}
QLabel.sectionSub {
    color: #CBD5E1;
    font-size: 13px;
}
QLabel.cardHeader {
    color: #FFFFFF;
    font-size: 14px;
    font-weight: 700;
}
QLabel.muted {
    color: #CBD5E1;
    font-size: 12px;
}
/* Поля вводу та селектори */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #1B1F2D;
    color: #FFFFFF;
    border: 1px solid #3E4766;
    border-radius: 8px;
    padding: 6px 8px;
    font-size: 13px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid #7C5CFF;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    background-color: #202536;
    color: #6E7790;
    border: 1px solid #32394E;
}
QLineEdit[hotkeyField="true"] {
    font-weight: 700;
    color: #C7D2FE;
}
QLineEdit[hotkeyField="true"]:disabled {
    background-color: #202536;
    color: #6E7790;
    border: 1px solid #32394E;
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
/* Стандартні кнопки */
QPushButton {
    background-color: #30374F;
    color: #F8FAFC;
    border: 1px solid #454F70;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #3B4461;
    border-color: #6A76A3;
}
QPushButton:disabled {
    background-color: #252A38;
    color: #7C8499;
    border: 1px solid #343B50;
}
QPushButton.primaryBtn {
    background-color: #635BFF;
    color: #FFFFFF;
    border: 1px solid #827BFF;
    font-weight: 700;
}
QPushButton.primaryBtn:hover {
    background-color: #5249F5;
}
QPushButton.successBtn {
    background-color: #10B981;
    color: #FFFFFF;
    border: 1px solid #34D399;
    font-weight: 700;
}
QPushButton.successBtn:hover {
    background-color: #059669;
}
QPushButton.dangerBtn {
    background-color: #422631;
    color: #FCA5A5;
    border: 1px solid #7F394B;
}
QPushButton.dangerBtn:hover {
    background-color: #592E3D;
}
QPushButton[compactAction="true"] {
    padding: 7px 6px;
}
QLabel:disabled {
    color: #64748B;
}
QLineEdit:disabled {
    background-color: #161925;
    color: #64748B;
    border-color: #2B324A;
}
QPushButton:disabled {
    background-color: #232838;
    color: #64748B;
    border-color: #323952;
}
/* Повзунки */
QSlider::groove:horizontal {
    height: 6px;
    background: #1B1F2D;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #635BFF;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 2px solid #635BFF;
    width: 15px;
    height: 15px;
    margin: -5px 0;
    border-radius: 8px;
}
/* Чекбокси */
QCheckBox {
    color: #F1F5F9;
    font-size: 13px;
    spacing: 9px;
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
    border-color: #827BFF;
}
QCheckBox::indicator:disabled {
    background-color: #252B3D;
    border: 1px solid #3A425B;
}
QCheckBox::indicator:checked:disabled {
    background-color: #3A3866;
    border-color: #4D4B80;
}
/* Вкладки всередині розділу Голосів */
QTabWidget::pane {
    border: 1px solid #373F59;
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
    border-bottom-left-radius: 10px;
    border-bottom-right-radius: 10px;
    background-color: #222738;
    top: -1px;
}
QTabBar::tab {
    background-color: #2A3045;
    color: #CBD5E1;
    border: 1px solid #3B4463;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 8px 14px;
    margin-right: 4px;
    font-size: 13px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #635BFF;
    color: #FFFFFF;
    border-color: #827BFF;
}
QFrame#scrollTabPane {
    border: 1px solid #373F59;
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
    border-bottom-left-radius: 10px;
    border-bottom-right-radius: 10px;
    background-color: #222738;
}
QPushButton.scrollTabBtn {
    background-color: #2A3045;
    color: #CBD5E1;
    border: 1px solid #3B4463;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 8px 14px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton.scrollTabBtn:hover {
    background-color: #353D58;
    color: #FFFFFF;
    border-color: #54608A;
}
QPushButton.scrollTabBtn[active="true"] {
    background-color: #635BFF;
    color: #FFFFFF;
    border: 1px solid #827BFF;
    border-bottom: none;
    font-weight: 700;
}
QProgressBar {
    background-color: #1B1F2D;
    border: 1px solid #38415E;
    border-radius: 6px;
    text-align: center;
    color: #FFFFFF;
    font-size: 11px;
    font-weight: 700;
    height: 15px;
}
QProgressBar::chunk {
    background-color: #635BFF;
    border-radius: 5px;
}
QToolTip {
    background-color: #191D2B;
    color: #F8FAFC;
    border: 1px solid #635BFF;
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 12px;
}
"""


def _fit_compact_action_btn(btn: QPushButton) -> None:
    """Уніфікує ширину кнопок дій на картках зі збереженням стандартної висоти та шрифту."""
    btn.setProperty("compactAction", "true")
    btn.setMinimumWidth(CARD_ACTION_BTN_WIDTH)
    st = btn.style()
    if st is not None:
        st.unpolish(btn)
        st.polish(btn)


def _find_app_icon_path() -> Optional[str]:
    for cand in (
        BUNDLE_DIR / "assets" / "icon.ico",
        BASE_DIR / "assets" / "icon.ico",
    ):
        if cand.exists():
            return str(cand)
    return None


_CACHED_APP_ICON: Optional[QIcon] = None


def create_app_icon() -> QIcon:
    """Повертає багаторозмірну іконку додатку для панелі задач Windows, вікна та трею."""
    global _CACHED_APP_ICON
    if _CACHED_APP_ICON is not None and not _CACHED_APP_ICON.isNull() and QGuiApplication.instance() is not None:
        return QIcon(_CACHED_APP_ICON)

    ico_path = _find_app_icon_path()
    if ico_path:
        ico = QIcon(ico_path)
        if not ico.isNull():
            if QGuiApplication.instance() is not None:
                _CACHED_APP_ICON = ico
            return ico

    icon = QIcon()
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(sz, sz)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        scale = sz / 64.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#635BFF"))
        margin = max(1.0, 4.0 * scale)
        p.drawRoundedRect(margin, margin, sz - 2 * margin, sz - 2 * margin, 16.0 * scale, 16.0 * scale)
        pen = QPen(QColor("#FFFFFF"), max(1.5, 4.5 * scale), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        bars = [(16, 26, 38), (24, 18, 46), (32, 12, 52), (40, 20, 44), (48, 26, 38)]
        for x, y1, y2 in bars:
            p.drawLine(int(round(x * scale)), int(round(y1 * scale)), int(round(x * scale)), int(round(y2 * scale)))
        p.end()
        icon.addPixmap(pix)
    if QGuiApplication.instance() is not None:
        _CACHED_APP_ICON = icon
    return icon


def wrap_long_tokens(text: str, chunk: int = 38) -> str:
    """Додає невидимі точки переносу у довгі суцільні слова/URL, щоб QLabel завжди переносив їх по рядках."""
    out_words: List[str] = []
    for word in text.split(" "):
        if len(word) > chunk:
            pieces = [word[i : i + chunk] for i in range(0, len(word), chunk)]
            out_words.append("\u200b".join(pieces))
        else:
            out_words.append(word)
    return " ".join(out_words)


def make_header_with_help(title_text: str, help_title: str, help_body: str) -> QWidget:
    """Створює заголовок розділу або блоку разом із круглою кнопкою підказки (!)."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    lbl = QLabel(title_text)
    lbl.setProperty("class", "sectionTitle")
    lay.addWidget(lbl)
    lay.addWidget(HelpButton(help_title, help_body))
    lay.addStretch(1)
    return w
