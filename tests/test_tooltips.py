import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from ui.dialogs import _GlobalToolTipController, _SmoothToolTipBubble, install_global_tooltips


class GlobalToolTipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_smooth_bubble_attributes_and_deterministic_size(self) -> None:
        bubble = _SmoothToolTipBubble()
        try:
            self.assertTrue(bubble.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
            self.assertTrue(bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
            self.assertTrue(bool(bubble.windowFlags() & Qt.WindowType.FramelessWindowHint))

            msg = "Завантажити та встановити цей TTS на комп'ютер"
            bubble.show_tip(msg, QPoint(200, 200))
            first_size = bubble.size()
            self.assertGreater(first_size.width(), 200)
            self.assertGreater(first_size.height(), 30)

            # Після показу короткої й довгої багаторядкової підказки повертається точний попередній розмір
            bubble.show_tip("Ок", QPoint(200, 200))
            short_size = bubble.size()
            self.assertLess(short_size.width(), first_size.width())

            long_msg = "Це дуже довга підказка, яка має коректно переноситися по ширині на кілька рядків " * 3
            bubble.show_tip(long_msg, QPoint(200, 200))
            long_size = bubble.size()
            self.assertLessEqual(long_size.width(), _SmoothToolTipBubble._MAX_TEXT_WIDTH + _SmoothToolTipBubble._PAD_X * 2 + 8)
            self.assertGreater(long_size.height(), first_size.height())

            bubble.show_tip(msg, QPoint(250, 250))
            self.assertEqual(bubble.size(), first_size)
        finally:
            bubble.close()

    def test_controller_blocks_native_tooltip_and_resets_full_delay_between_widgets(self) -> None:
        ctrl = _GlobalToolTipController(self.app)
        host = QWidget()
        lay = QVBoxLayout(host)
        btn_a = QPushButton("Встановити", host)
        btn_a.setToolTip("Завантажити та встановити цей TTS на комп'ютер")
        btn_b = QPushButton("Немає відеокарти", host)
        btn_b.setEnabled(False)
        btn_b.setToolTip("Для роботи цього рушія потрібна апаратна відеокарта (GPU).")
        lay.addWidget(btn_a)
        lay.addWidget(btn_b)
        host.show()
        try:
            # 1. Нативний QEvent.ToolTip блокується завжди
            tip_ev = QEvent(QEvent.Type.ToolTip)
            self.assertTrue(ctrl.eventFilter(btn_a, tip_ev))

            # 2. Вимкнена кнопка з явним setToolTip все одно резолвиться
            with mock.patch.object(QApplication, "widgetAt", return_value=btn_b):
                target, item_key, tip = ctrl._resolve_tooltip(btn_b, QPoint(10, 10))
            self.assertIs(target, btn_b)
            self.assertIsNone(item_key)
            self.assertIn("GPU", tip)

            # 3. Показ на першій кнопці -> перехід на другу негайно ховає першу підказку
            #    і заново запускає повну затримку (друга не з'являється одразу!)
            with mock.patch.object(QApplication, "widgetAt", return_value=btn_a):
                ctrl._handle_hover(btn_a, QPoint(20, 20))
            self.assertTrue(ctrl._delay_timer.isActive())
            ctrl._on_delay_timeout()
            self.assertIsNotNone(ctrl._bubble)
            assert ctrl._bubble is not None
            self.assertTrue(ctrl._bubble.isVisible())
            self.assertEqual(ctrl._bubble._label.text(), "Завантажити та встановити цей TTS на комп'ютер")

            with mock.patch.object(QApplication, "widgetAt", return_value=btn_b):
                ctrl._handle_hover(btn_b, QPoint(40, 80))

            self.assertFalse(ctrl._bubble.isVisible())
            self.assertTrue(ctrl._delay_timer.isActive())
            self.assertEqual(ctrl._delay_timer.interval(), _GlobalToolTipController.SHOW_DELAY_MS)
            self.assertIs(ctrl._pending_widget(), btn_b)

            # Після завершення повної затримки показується вже підказка другої кнопки
            ctrl._on_delay_timeout()
            self.assertTrue(ctrl._bubble.isVisible())
            self.assertEqual(ctrl._bubble._label.text(), "Для роботи цього рушія потрібна апаратна відеокарта (GPU).")

            # 4. Клік негайно ховає підказку й скасовує таймер
            press_ev = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPoint(5, 5),
                QPoint(40, 80),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            ctrl.eventFilter(btn_b, press_ev)
            self.assertFalse(ctrl._bubble.isVisible())
            self.assertFalse(ctrl._delay_timer.isActive())
        finally:
            ctrl.hide_tooltip()
            host.close()

    def test_install_global_tooltips_is_idempotent(self) -> None:
        c1 = install_global_tooltips(self.app)
        c2 = install_global_tooltips(self.app)
        self.assertIs(c1, c2)
        c1.hide_tooltip()


if __name__ == "__main__":
    unittest.main()
