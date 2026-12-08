"""ui/dialogs/ai_and_guides.py — Частина модульної системи діалогів SilentVoice TTS."""

from __future__ import annotations

import copy
import random
import shutil
import socket
import sys
import threading
import time
import traceback
import weakref
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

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
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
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
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabBar,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.ai_corrector import (
    AI_PROVIDERS,
    _call_ai_item,
    fetch_ai_provider_models,
    get_ai_item_title,
    get_default_ai_prompt,
    get_effective_ai_prompt,
    get_last_ai_edit_result,
)
from core.config import BASE_DIR, BUNDLE_DIR, PHRASES_AUDIO_DIR, config
from core.local_llm import (
    LLAMA_MODEL_DIR,
    download_recommended_gguf,
    download_recommended_lmstudio_model,
    find_local_gguf_model,
    get_preferred_gguf_browse_dir,
    is_lmstudio_installed,
    list_lmstudio_models,
    prune_ollama_when_local_model_active,
    start_llama_cpp_server,
    start_lmstudio_model,
)
from core.i18n import (
    get_ui_language,
    list_available_ui_languages,
    set_ui_language,
    tr,
    translate_locale_file,
    translate_ui_prompt_texts,
)
from core.omnivoice_tts import CLONE_GUIDE_SAMPLE_TEXTS
from core.tts_manager import (
    FFMPEG_ENGINE_ID,
    get_clone_demo_samples,
    get_samples_for_engine,
    is_ffmpeg_installed,
    is_network_or_download_error,
    remove_custom_clone_sample,
    translate_error_message,
    tts_manager,
)
from core.win_api import KeyboardHookManager
from .common import (
    DIALOG_STYLESHEET,
    get_check_svg_qss_url,
    center_dialog_on_screen,
    _resolve_widget_screen,
    clamp_combo_popup_to_screen,
    _DialogCenterEventFilter,
    install_global_dialog_centering,
    CollapsibleHeaderButton,
    WrappingCheckBox,
    WrappingRowLayout,
    _find_scroll_area_and_content,
    _polish_widget_tree,
    _activate_layout_tree,
    _measure_widget_height_for_width,
    _CollapsibleClipHost,
    _ensure_collapsible_clip_host,
    sync_collapsible_parent_layout,
    _sync_collapsible_scroll_layout,
    toggle_collapsible_widget,
    InfoPopupDialog,
    LocalModelDownloadNoticeDialog,
    Qwen3QuantChoiceDialog,
    HelpButton,
    DialogComboBox,
    ElidedLabel,
    _SecretField,
    _SettingsComboBox,
    _ACTIVE_BG_BRIDGES,
    _AsyncTaskBridge,
    run_in_background,
    _create_secret_input_row,
    _render_qr_pixmap,
    confirm_external_url,
    confirm_and_open_external_url,
    make_label_selectable,
    _dlg_ns,
)
from .language_and_errors import LanguageConfirmDialog


class AICorrectorTestDialog(QDialog):
    """Test one configured LLM with the real spellcheck prompt and show before/after text."""

    result_ready = Signal(str, str, str, float)

    def __init__(self, item: Dict[str, Any], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._item = dict(item)
        self.setWindowTitle(tr("ai.test.title", "Перевірка LLM — {name}", name=get_ai_item_title(item)))
        self.resize(820, 560)
        self.setStyleSheet(DIALOG_STYLESHEET)
        self.result_ready.connect(self._show_result)
        root = QVBoxLayout(self)
        title = QLabel(tr("ai.test.heading", "Перевірте, як модель виправляє текст"))
        title.setObjectName("dialogTitle")
        make_label_selectable(title)
        root.addWidget(title)
        prompt_hint = QLabel(tr("ai.test.prompt_hint", "Приклад і ваш текст перевіряються з поточним промптом коректора орфографії."))
        prompt_hint.setWordWrap(True)
        prompt_hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        make_label_selectable(prompt_hint)
        root.addWidget(prompt_hint)
        self.last_meta = QLabel("")
        self.last_meta.setWordWrap(True)
        self.last_meta.setStyleSheet("color: #94A3B8; font-size: 12px;")
        make_label_selectable(self.last_meta)
        root.addWidget(self.last_meta)
        columns = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel(tr("ai.test.input", "Надісланий текст")))
        self.input_edit = QTextEdit()
        self.input_edit.setPlaceholderText(tr("ai.test.input_ph", "Введіть текст із помилками для перевірки"))
        left.addWidget(self.input_edit, 1)
        right = QVBoxLayout()
        right.addWidget(QLabel(tr("ai.test.output", "Результат редактора")))
        self.output_edit = QTextEdit()
        self.output_edit.setReadOnly(True)
        right.addWidget(self.output_edit, 1)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        root.addLayout(columns, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        make_label_selectable(self.status)
        root.addWidget(self.status)
        buttons = QHBoxLayout()
        self.example_button = QPushButton(tr("ai.test.example", "▶ Перевірити на прикладі"))
        self.example_button.clicked.connect(self._run_example)
        buttons.addWidget(self.example_button)
        self.manual_button = QPushButton(tr("ai.test.manual", "Перевірити мій текст"))
        self.manual_button.clicked.connect(self._run_manual)
        buttons.addWidget(self.manual_button)
        last_button = QPushButton(tr("ai.test.last", "Показати останнє повідомлення"))
        last_button.clicked.connect(self._show_last)
        buttons.addWidget(last_button)
        buttons.addStretch(1)
        close_button = QPushButton(tr("dlg_005", "Закрити"))
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        root.addLayout(buttons)
        self._show_last()

    def _run_example(self) -> None:
        self._run_text(tr("ai.test.example_text", "ghbdsn я вчора відправив файли але здається ти їх не отримав перевір будьласка і напиши мені до 18:30"))

    def _run_manual(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            self.status.setText(tr("ai.test.empty", "Спочатку введіть текст."))
            return
        self._run_text(text)

    def _run_text(self, text: str) -> None:
        self.input_edit.setPlainText(text)
        self.example_button.setEnabled(False)
        self.manual_button.setEnabled(False)
        self.status.setText(tr("ai.test.running", "Надсилаю запит до {name}…", name=get_ai_item_title(self._item)))
        prompt = get_effective_ai_prompt()

        def _worker() -> None:
            started_at = time.perf_counter()
            try:
                timeout = 180.0 if str(self._item.get("provider", "")) == "ollama" else 30.0
                output = _call_ai_item(self._item, text, prompt, timeout=timeout)
                self.result_ready.emit(text, output, "", time.perf_counter() - started_at)
            except Exception as exc:
                self.result_ready.emit(text, "", str(exc), time.perf_counter() - started_at)

        threading.Thread(target=_worker, daemon=True, name="AICorrectorTest").start()

    def _show_result(self, text: str, output: str, error: str, elapsed: float) -> None:
        self.example_button.setEnabled(True)
        self.manual_button.setEnabled(True)
        self.input_edit.setPlainText(text)
        self.output_edit.setPlainText(output or (text if error else ""))
        self.status.setText(
            tr("ai.test.error", "Помилка: {error}", error=error)
            if error
            else tr("ai.test.done", "Готово за {seconds:.1f} с. Порівняйте вхідний текст і результат праворуч.", seconds=elapsed)
        )

    def _show_last(self) -> None:
        last = get_last_ai_edit_result()
        if not last:
            self.last_meta.setText(tr("ai.test.no_last", "Ще немає попереднього результату AI-коректора."))
            return
        self.input_edit.setPlainText(str(last.get("input", "")))
        self.output_edit.setPlainText(str(last.get("output", "")))
        route = str(last.get("route", ""))
        provider = str(last.get("provider", ""))
        err = str(last.get("error", ""))
        self.last_meta.setText(
            tr("ai.test.last_meta", "Останній виклик: {provider} · маршрут: {route}{error}", provider=provider or "—", route=route or "—", error=f" · {err}" if err else "")
        )



class ApiGuideDialog(QDialog):
    """Покрокова інструкція для підключення конкретного онлайн-сервісу TTS."""

    @staticmethod
    def _build_guides() -> Dict[str, tuple[str, str, str, str]]:
        return {
            "google": (
                tr("dlg_006", "☁️ Як отримати API ключ для Google Cloud TTS"),
                tr(
                    "dlg_007",
                    "<b>1. Вхід та увімкнення API:</b>\n"
                    "• Перейдіть на <b>cloud.google.com/text-to-speech</b> (кнопка нижче), увійдіть у Google-акаунт і натисніть синю кнопку по центру.\n"
                    "• У верхньому пошуку введіть <b>text to speech</b>, оберіть <b>Cloud Text-to-Speech API</b> і натисніть синю кнопку <b>Enable (Увімкнути)</b>.\n\n"
                    "<b>2. Платіжний акаунт (Billing) — для безкоштовного ліміту:</b>\n"
                    "• Google попросить увімкнути білінг: натисніть <b>Enable billing → Create billing account</b>. Якщо проєкт ще не створений — створіть його.\n"
                    "• У формі оберіть: тип акаунта <b>Individual</b> (не Organization), податковий статус <b>Personal</b>, введіть ім'я, адресу та поштовий індекс міста.\n"
                    "• Прив'яжіть банківську картку — <b>на ній обов'язково має бути хоча б ~10 грн (або ~$1)</b> для тестової перевірки. Іноді форма поводиться дивно й просить увімкнути білінг / ввести дані вдруге — це нормально, просто натисніть <b>Enable</b> і підтвердіть ще раз.\n\n"
                    "<b>3. Створення API-ключа:</b>\n"
                    "• У меню зліва відкрийте <b>Credentials</b> (іконка ключика), зверху натисніть <b>+ Create Credentials → API key</b>.\n"
                    "• Введіть назву, нижче в <b>Select API</b> оберіть <b>Cloud Text-to-Speech API</b>, пролистайте вниз і натисніть <b>Create</b>.\n"
                    "• Скопіюйте ключ і вставте його в програмі в поле <b>API ключ</b> (збережеться автоматично).\n\n"
                    "<i>🛡️ У програмі увімкнено захист від перевищення безкоштовного ліміту — кошти з картки не спишуться. Щоб відкрити платні моделі, натисніть <b>💳 Перейти на платно</b> у блоці Google Cloud TTS.</i>",
                ),
                tr("dlg_008", "Відкрити Google Cloud TTS"),
                "https://cloud.google.com/text-to-speech",
            ),
            "elevenlabs": (
                tr("dlg_009", "🎙️ Як отримати API ключ для ElevenLabs"),
                tr(
                    "dlg_010",
                    "<b>1. Реєстрація та створення ключа:</b>\n"
                    "• Зайдіть на сайт <b>elevenlabs.io</b>, зареєструйтеся або увійдіть у свій акаунт і відкрийте розділ <b>API Keys</b> (кнопка нижче).\n"
                    "• Натисніть <b>Create Key</b> (Створити ключ) та введіть будь-яку назву.\n"
                    "• <b>Обов'язково</b> увімкніть потрібні дозволи для ключа:\n"
                    "  — <b>Text-to-Speech</b> → <code>Access</code> (Доступ)\n"
                    "  — <b>Voices</b> → <code>Read</code> (Читання)\n"
                    "  — <b>Voice Collections</b> → <code>Read</code> (Читання)\n"
                    "• Натисніть справа внизу <b>Create Key</b>, скопіюйте ключ і вставте його в програмі в поле <b>API ключ</b> (він збережеться автоматично).\n\n"
                    "<b>2. Тарифи, ліміти та моделі:</b>\n"
                    "• Натисніть на свою аватарку профілю → <b>Upgrade</b>, щоб переглянути залишок ліміту або обрати платний тариф.\n"
                    "• Окремої кнопки «перейти на платно» тут немає — у програмі одразу доступні моделі (<b>Flash</b>, <b>Turbo</b>, <b>Multilingual</b>). Для повсякденного озвучення найкраще підходить <b>Flash</b> (вона найшвидша та витрачає менше ліміту), а для максимальної якості — <b>Multilingual</b>.\n\n"
                    "<b>3. Автоматичне завантаження та вибір голосу:</b>\n"
                    "• Усі голоси з вашого розділу <b>My Voices</b> (зокрема додані з <b>Voices / Voice Library</b> кнопкою <b>Add to My Voices</b>, а також ваші <b>клоновані голоси</b>) автоматично підтягуються у список <b>Голос</b> після вводу ключа або натискання <b>🔄 Оновити голоси</b> — вписувати їхні ID вручну не обов'язково.\n"
                    "• Якщо хочете використати будь-який інший голос без додавання до акаунту: натисніть три крапки <b>...</b> біля голосу → <b>Copy Voice ID</b> і вставте в поле <b>ID голосу</b> в програмі (голоси із замочком можуть вимагати платного тарифу).",
                ),
                tr("dlg_011", "Відкрити ElevenLabs API Keys"),
                "https://elevenlabs.io/app/developers/api-keys",
            ),
            "openai": (
                tr("dlg_012", "🤖 Як отримати API ключ для OpenAI TTS"),
                tr(
                    "dlg_013",
                    "<b>1. Реєстрація та створення ключа:</b>\n"
                    "• Зайдіть на сайт <b>platform.openai.com</b> та увійдіть або зареєструйтеся.\n"
                    "• У меню зліва відкрийте <b>API keys</b> (або натисніть кнопку нижче), потім справа зверху натисніть <b>+ Create new secret key</b>.\n"
                    "• Введіть будь-яку назву, створіть ключ (починається на <code>sk-...</code>), скопіюйте його та вставте в поле <b>API ключ</b> у програмі (він збережеться автоматично).\n\n"
                    "<b>2. Оплата та баланс (важливо!):</b>\n"
                    "• У OpenAI API <b>немає безкоштовного тарифу</b> чи місячних підписок (навіть якщо у вас є ChatGPT Plus — це окремий сервіс).\n"
                    "• Тут діє оплата за фактом використання: відкрийте розділ <b>Billing</b> (кнопка <b>Go to billing</b>), прив'яжіть картку та поповніть баланс (зазвичай від $5) — без цього озвучення не працюватиме.\n\n"
                    "<b>3. Вибір моделі в програмі:</b>\n"
                    "• Оберіть потрібну модель у блоці OpenAI: <b>tts-1</b> (швидка й найдешевша), <b>tts-1-hd</b> (вища якість звуку) або <b>gpt-4o-mini-tts</b> (найновіша модель із природною інтонацією).",
                ),
                tr("dlg_014", "Відкрити OpenAI API Keys"),
                "https://platform.openai.com/api-keys",
            ),
            "fish_audio": (
                tr("dlg_015", "🐟 Як отримати API ключ та ID голосу для Fish Audio"),
                tr(
                    "dlg_016",
                    "<b>1. Реєстрація та ключ:</b>\n"
                    "• Зайдіть на сайт <b>fish.audio</b>, натисніть <b>Зареєструватися</b> (найпростіше через Google-акаунт).\n"
                    "• Перейдіть у розділ <b>API Keys</b> (кнопка нижче), натисніть справа зверху чорну кнопку <b>Створити API-ключ</b> (Create API Key), введіть будь-яку назву та натисніть <b>Створити</b>.\n"
                    "• Скопіюйте ключ та вставте його в програмі в поле <b>API ключ</b> (він збережеться автоматично).\n\n"
                    "<b>2. Кредити та платний режим:</b>\n"
                    "• Безкоштовно надається <b>8 000 кредитів</b>, які оновлюються щомісяця. Залишок та дату оновлення можна подивитися, натиснувши на свою аватарку справа зверху (там само через <b>Оновити</b> можна оформити підписку, наприклад на 250 000 кредитів/міс).\n"
                    "• Якщо ви оформили підписку і хочете використовувати платні моделі, натисніть у програмі кнопку <b>💳 Перейти на платно</b> (під кнопкою Гайд).\n\n"
                    "<b>3. Автоматичне завантаження голосів, клонування та ID голосу:</b>\n"
                    "• Ваші <b>створені та клоновані голоси</b> (з розділу <b>Мої голоси</b>, позначаються зірочкою ★), а також підбірка найкращих публічних голосів для обраної мови підтягуються у список автоматично після вводу ключа або натискання <b>🔄 Оновити голоси</b>.\n"
                    "• <b>Зверніть увагу щодо закладок:</b> API Fish Audio не віддає сторонні голоси з вкладки <b>«Закладки та лайки»</b>. Щоб використати будь-який інший голос із каталогу <b>fish.audio</b>, відкрийте його на сайті → натисніть <b>Копіювати ідентифікатор моделі</b> і вставте у поле <b>ID голосу</b> в програмі.\n"
                    "• <b>Важливо:</b> щоб доданий голос з'явився у списку, обов'язково оберіть відповідну для нього <b>мову</b> у списку справа (наприклад, для англійського голосу має бути обрана англійська мова, інакше він не відобразиться).",
                ),
                tr("dlg_017", "Відкрити Fish Audio API Keys"),
                "https://fish.audio/app/api-keys",
            ),
            "gemini_tts": (
                tr("dlg_018", "✨ Як отримати API ключ для Gemini TTS"),
                tr(
                    "dlg_019",
                    "<b>1. Вхід у Google AI Studio:</b>\n"
                    "• Зайдіть на сайт <b>aistudio.google.com</b>, натисніть <b>Get started</b> та увійдіть через свій Google-акаунт.\n"
                    "• Натисніть зліва знизу на іконку ключа (або відкрийте сторінку за кнопкою нижче).\n\n"
                    "<b>2. Створення проєкту (обов'язково, якщо ще немає):</b>\n"
                    "• У меню зліва відкрийте розділ <b>Проєкти</b> (Projects), натисніть справа зверху <b>Створити новий проєкт</b>, введіть будь-яку назву та натисніть <b>Створити</b>.\n\n"
                    "<b>3. Створення API-ключа:</b>\n"
                    "• Поверніться в розділ <b>API ключі</b> (API keys) на лівій панелі та натисніть справа зверху <b>Створити API ключ</b>.\n"
                    "• Введіть назву, у випадаючому списку знизу обов'язково оберіть ваш проєкт і натисніть <b>Створити ключ</b>.\n"
                    "• Скопіюйте ключ (починається на <code>AIza...</code>), вставте його в поле <b>API ключ</b> у програмі (він збережеться автоматично) та оберіть модель зі списку (за замовчуванням <b>gemini-2.5-flash-preview-tts</b>, працює на безкоштовному тарифі).",
                ),
                tr("dlg_020", "Відкрити Google AI Studio"),
                "https://aistudio.google.com/app/apikey",
            ),
            "azure": (
                tr("azure.guide.title", "☁️ Як отримати API ключ та регіон Microsoft Azure TTS"),
                tr(
                    "azure.guide.html",
                    "<b>1. Реєстрація безкоштовного акаунта Azure:</b>\n"
                    "• Натисніть кнопку нижче (<b>Відкрити Azure Speech Portal</b>). Якщо у вас ще немає акаунта Azure — прокрутіть трохи вниз, натисніть <b>Try Azure for free</b> (Спробувати Azure безкоштовно) та увійдіть в акаунт Microsoft.\n"
                    "• Заповніть анкету: країна, ім'я, прізвище, посада (обов'язкове поле — можна поставити <code>-</code>), пошта й телефон. Якщо є поле коду ПДВ/НДС — зніміть галочку зверху.\n"
                    "• Підтвердіть пошту кодом із листа (<b>Перевірити</b> → <b>Далі</b>). На кроці адреси заповніть обов'язкові поля (поштовий індекс — цифрами), поставте галочку згоди (рекламні не обов'язково) і натисніть <b>Далі</b>.\n"
                    "• Введіть дані картки для перевірки (за тариф <b>Free F0</b> гроші не списуються) та натисніть <b>Зареєструватися</b>. Якщо Azure запропонує вибір підписки — оберіть <b>Використовувати існуючу підписку</b> і перейдіть на <b>Home</b>.\n\n"
                    "<b>2. Створення ресурсу Speech service:</b>\n"
                    "• На сторінці <b>Home</b> натисніть <b>Create a resource</b> (Створити ресурс) і оберіть <b>Speech service</b> (Служби мовлення).\n"
                    "• На вкладці <b>Basics</b>: <b>Subscription</b> уже обрано; у <b>Resource group</b> натисніть <b>Create new</b> та задайте будь-яку назву; оберіть <b>Region</b> (напр. <code>eastus</code> або <code>westeurope</code>); у <b>Name</b> впишіть назву сервісу (напр. <code>SilentVoice</code>, самі цифри може не пропустити); у <b>Pricing tier</b> оберіть <b>Free F0</b> (до <b>500 000 символів/міс.</b> безкоштовно).\n"
                    "• Натисніть <b>Review + create</b> (Переглянути + створити) → <b>Create</b> і зачекайте завершення.\n\n"
                    "<b>3. Де взяти ключ і регіон:</b>\n"
                    "• На сторінці створення розгорніть <b>Deployment details</b> і натисніть на назву вашого ресурсу (або <b>Go to resource</b>).\n"
                    "• Натисніть посилання керування ключами або відкрийте зліва <b>Resource Management</b> (Управління ресурсами) → <b>Keys and Endpoint</b> (Ключі та кінцева точка).\n"
                    "• Скопіюйте <b>KEY 1</b> (Перший ключ) у поле <b>API ключ</b> у SilentVoice. У полі <b>Регіон</b> (за замовчуванням <code>eastus</code>) потрібний <b>Location/Region</b> можна як <b>обрати зі списку</b>, так і <b>вписати вручну</b>.\n\n"
                    "<b>4. Емоційні стилі (⚙️ Налаштування):</b>\n"
                    "• Після підключення ключа з'явиться кнопка <b>Налаштування</b>. Стилі озвучення (радість, сум, шепіт, злість тощо) підтримуються для <b>EN, DE, FR, ES</b> (голоси з позначкою ✨).",
                ),
                tr("azure.guide.btn", "Відкрити Azure Speech Portal"),
                "https://portal.azure.com/#create/Microsoft.CognitiveServicesSpeechServices",
            ),
            "deepgram": (
                tr("deepgram.guide.title", "⚡ Як отримати API ключ для Deepgram Aura-2"),
                tr(
                    "deepgram.guide.html",
                    "<b>1. Реєстрація та налаштування акаунта:</b>\n"
                    "• Натисніть кнопку нижче (<b>Відкрити Deepgram Console</b>) — відкриється сторінка створення акаунта.\n"
                    "• Увійдіть через <b>Google</b> (найшвидше), <b>GitHub</b> або введіть свою пошту вручну.\n"
                    "• На екрані <b>Let's personalize your experience</b> прокрутіть вниз і натисніть <b>Skip</b> (Пропустити) — анкету заповнювати не обов'язково.\n"
                    "• Далі з трьох варіантів оберіть центральний — <b>Text-to-Speech</b> (перетворення тексту в мовлення) та натисніть <b>Continue</b> (Продовжити).\n\n"
                    "<b>2. Створення API-ключа:</b>\n"
                    "• Відкриється сторінка <b>Text-to-Speech</b> із бонусом <b>$200</b> без прив'язки картки (цього вистачає приблизно на <b>6.6 млн символів</b>).\n"
                    "• Натисніть білу кнопку справа зверху — <b>Free API Key</b>.\n"
                    "• Введіть будь-яку назву ключа, у полі строку дії (<b>Expiration</b>) оберіть <b>Never</b> (без строку дії) — додаткові налаштування чіпати не потрібно — і натисніть <b>Create Key</b>.\n"
                    "• Скопіюйте ключ і вставте в поле <b>API ключ</b> у SilentVoice — голоси Aura-2 підтягнуться автоматично.\n\n"
                    "<b>3. Підтримувані мови:</b>\n"
                    "• Deepgram Aura-2 підтримує <b>EN, DE, ES, FR</b> та вирізняється дуже низькою затримкою озвучення.",
                ),
                tr("deepgram.guide.btn", "Відкрити Deepgram Console"),
                "https://console.deepgram.com/",
            ),
            "local_tts_api": (
                tr("local_tts.guide.title", "🖥️ Як підключити локальний TTS-сервер (OpenAI API)"),
                tr(
                    "local_tts.guide.html",
                    "<b>Працює повністю на вашому ПК без інтернету та платних ключів!</b>\n\n"
                    "<b>1. Запустіть будь-який OpenAI-сумісний TTS-сервер:</b>\n"
                    "• <b>Kokoro-FastAPI</b> — швидкі й природні голоси, адреса за замовчуванням <code>http://127.0.0.1:8880/v1</code>.\n"
                    "• <b>OpenedAI Speech</b> — запуск Piper/XTTS через OpenAI API, адреса <code>http://127.0.0.1:8000/v1</code>.\n"
                    "• <b>AllTalk TTS</b> або будь-який інший сервер із підтримкою <code>/v1/audio/speech</code>.\n\n"
                    "<b>2. Підключення в 2 кліки:</b>\n"
                    "• Оберіть ваш сервер у списку <b>Сервер</b> (адреса та модель підставляться автоматично) або впишіть свою адресу.\n"
                    "• Натисніть <b>🔄 Підключити</b> — SilentVoice сам знайде голоси та моделі й додасть їх у верхній список <b>Голос</b>.\n\n"
                    "<i>💡 Ключ доступу зазвичай не потрібен — вмикайте галочку «Сервер просить ключ доступу», лише якщо ви самі задали пароль/токен на сервері.</i>",
                ),
                tr("local_tts.guide.btn", "Відкрити Kokoro-FastAPI (GitHub)"),
                "https://github.com/remsky/Kokoro-FastAPI",
            ),
            "silero_bot": (
                tr("tg.guide.title", "🤖 Як підключити @silero_voice_bot через Telegram"),
                tr(
                    "tg.guide.html",
                    "<b>1. Підключення Telegram-акаунта:</b>\n"
                    "• У блоці <b>Silero Bot (Telegram)</b> натисніть <b>Підключити Telegram</b> — програма працюватиме з ботом через ваш акаунт.\n"
                    "• Увійдіть <b>по QR-коду</b> (Налаштування → Пристрої → Підключити пристрій) або за номером телефону. Якщо стоїть двофакторний захист (2FA), введіть свій пароль Telegram.\n"
                    "• За бажанням досвідчені користувачі можуть замінити стандартні API-ключі на власні (<code>my.telegram.org/apps</code>), але це не обов'язково.\n\n"
                    "<b>2. Ліміт та обов'язкова підписка на канал:</b>\n"
                    "• Безкоштовний ліміт у боті — близько <b>666 символів</b> (далі за потреби можна оформити недорогий тариф у самому боті).\n"
                    "• <b>Важливо:</b> у безкоштовному режимі бот може попросити підписатися на їхній новинний канал. Натисніть у програмі <b>🔊 Прослухати тест</b> — якщо підписка потрібна, бот надішле посилання на канал у Telegram.\n\n"
                    "<b>3. Додавання та вибір голосів:</b>\n"
                    "• Натисніть <b>+ Додати голос</b>: введіть код вручну або просто оберіть голос у Telegram-боті через кнопку <b>Вибрати голос</b> (фільтри → відкрити голос → <b>Обрати</b>) — він додасться в програму і вікно закриється автоматично.\n"
                    "• Якщо ви вже обрали голос у боті раніше — натисніть <b>🔄 З бота (/speaker)</b>, щоб підтягнути останній активний голос.",
                ),
                tr("tg.guide.btn", "Відкрити my.telegram.org/apps"),
                "https://my.telegram.org/apps",
            ),
        }

    def __init__(self, provider: Optional[str] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowTitle(tr("dlg_021", "Гайд — Налаштування API ключа"))
        self.setMinimumWidth(520)
        self.setMaximumWidth(620)
        self.setStyleSheet(DIALOG_STYLESHEET)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        guides = self._build_guides()
        providers_to_show = [provider] if (provider and (provider in guides or provider in AI_PROVIDERS)) else list(guides.keys())

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        cards_host = QWidget()
        cards_host.setStyleSheet("background: transparent;")
        cards_lay = QVBoxLayout(cards_host)
        cards_lay.setContentsMargins(0, 0, 2, 0)
        cards_lay.setSpacing(12)

        for prov_key in providers_to_show:
            if prov_key in guides:
                hdr_text, body_html, btn_label, url = guides[prov_key]
            else:
                spec = AI_PROVIDERS[prov_key]
                hdr_text = tr(f"ai.guide.{prov_key}.title", str(spec["guide_title"]))
                body_html = (
                    tr(
                        "ui_local_models_guide",
                        "Choose LM Studio to start one of its downloaded models automatically, or choose llama.cpp and select a .gguf file. SilentVoice installs the CPU server if needed, starts it, and connects. Use Other local API only for a server you already run.",
                    )
                    if prov_key == "local_api"
                    else tr(
                        "ui_local_models_ollama_guide",
                        "Install Ollama and download a model with the buttons in its card. For other local models, click ⋯ and choose LM Studio or a .gguf file; SilentVoice starts the server and connects automatically.",
                    )
                    if prov_key == "ollama"
                    else tr(f"ai.guide.{prov_key}.html", str(spec["guide_html"]))
                )
                btn_label = tr(f"ai.guide.{prov_key}.btn", str(spec["guide_btn"]))
                url = str(spec["guide_url"])
                extra_btn = None
                if "guide_models_btn" in spec and "guide_models_url" in spec:
                    extra_btn = (
                        tr(f"ai.guide.{prov_key}.models_btn", str(spec["guide_models_btn"])),
                        str(spec["guide_models_url"]),
                    )
            if prov_key in guides:
                extra_btn = None
            cards_lay.addWidget(
                self._make_card(
                    hdr_text,
                    body_html,
                    btn_label,
                    url,
                    extra_btn=extra_btn,
                    show_video_hint=(prov_key not in ("ollama", "local_api")),
                )
            )

        scroll.setWidget(cards_host)
        root.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("dlg_001", "Зрозуміло"))
        close_btn.setObjectName("primaryBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

        # Підбираємо комфортну висоту під вміст картки, не виходячи за межі екрана
        cards_host.adjustSize()
        hint_h = cards_host.sizeHint().height() + 92
        screen = QGuiApplication.primaryScreen()
        max_h = max(360, screen.availableGeometry().height() - 80) if screen is not None else 760
        self.resize(580, min(max(260, hint_h), max_h))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        center_dialog_on_screen(self)
        if not getattr(self, "_sv_centered_once", False):
            self._sv_centered_once = True
            _dlg_ns().QTimer.singleShot(0, lambda: center_dialog_on_screen(self))

    def _make_card(
        self,
        header_text: str,
        body_html: str,
        btn_label: Optional[str],
        url: Optional[str],
        extra_btn: Optional[tuple[str, str]] = None,
        show_video_hint: bool = True,
    ) -> QWidget:
        card = QWidget()
        card.setStyleSheet(
            "QWidget { background-color: #262C3D; border: 1px solid #38415C; border-radius: 12px; }"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        h_lbl = QLabel(header_text)
        h_lbl.setStyleSheet("border: none; background: transparent; color: #A5B4FC; font-size: 15px; font-weight: 700;")
        make_label_selectable(h_lbl)
        lay.addWidget(h_lbl)

        b_lbl = QLabel(body_html.replace("\n", "<br>"))
        b_lbl.setWordWrap(True)
        b_lbl.setTextFormat(Qt.TextFormat.RichText)
        b_lbl.setStyleSheet("border: none; background: transparent; color: #F1F5F9; font-size: 13px; line-height: 1.45;")
        make_label_selectable(b_lbl)
        lay.addWidget(b_lbl)

        if show_video_hint:
            yt_lbl = QLabel(
                tr(
                    "dlg.youtube_hint",
                    "💡 <i>Якщо щось незрозуміло або інтерфейс сайту оновився — просто знайдіть на YouTube короткий відео-гайд по налаштуванню цього сервісу.</i>",
                )
            )
            yt_lbl.setWordWrap(True)
            yt_lbl.setTextFormat(Qt.TextFormat.RichText)
            yt_lbl.setStyleSheet("border: none; background: transparent; color: #94A3B8; font-size: 12px;")
            make_label_selectable(yt_lbl)
            lay.addWidget(yt_lbl)

        if (btn_label and url) or extra_btn:
            row = QHBoxLayout()
            if btn_label and url:
                btn = QPushButton(f"🌐 {btn_label}")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _c=False, u=url: confirm_and_open_external_url(self, u))
                row.addWidget(btn)
            if extra_btn:
                extra_label, extra_url = extra_btn
                extra_link_btn = QPushButton(f"📚 {extra_label}")
                extra_link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                extra_link_btn.clicked.connect(lambda _c=False, u=extra_url: confirm_and_open_external_url(self, u))
                row.addWidget(extra_link_btn)
            row.addStretch(1)
            lay.addLayout(row)

        return card



class AISettingsDialog(QDialog):
    """Вікно налаштувань AI-коректора орфографії: увімкнення, головний/запасний сервіс та промпт."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("dlg_066", "⚙️ Налаштування AI Орфографії"))
        self.setMinimumWidth(560)
        self.setMaximumWidth(680)
        self.setStyleSheet(DIALOG_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        self.chk_enabled = QCheckBox(tr("dlg_067", "Увімкнути AI-коректор тексту перед відправкою в TTS та OBS"))
        self.chk_enabled.setChecked(bool(config.get("ai_spellcheck_enabled", False)))
        self.chk_enabled.setStyleSheet("font-weight: 600; color: #F1F5F9; font-size: 13.5px;")
        self.chk_enabled.setToolTip(
            tr("dlg_068", "Коли увімкнено, текст перед озвучкою та показом у OBS спершу виправляється через обраний AI-сервіс")
        )
        lay.addWidget(self.chk_enabled)

        form_card = QFrame()
        form_card.setObjectName("card")
        f_lay = QFormLayout(form_card)
        f_lay.setContentsMargins(14, 12, 14, 12)
        f_lay.setSpacing(10)

        ai_items = list(config.get("ai_items", []))

        self.primary_combo = DialogComboBox()
        self.primary_combo.setToolTip(tr("dlg_069", "Основний AI-сервіс, який першим отримує текст на виправлення"))
        self.primary_combo.addItem(tr("dlg_070", "— Не вибрано —"), "")
        for item in ai_items:
            self.primary_combo.addItem(get_ai_item_title(item), str(item.get("id", "")))
        cur_prim = str(config.get("ai_primary_id", ""))
        p_idx = self.primary_combo.findData(cur_prim)
        if p_idx >= 0:
            self.primary_combo.setCurrentIndex(p_idx)
        elif ai_items:
            self.primary_combo.setCurrentIndex(1)
        f_lay.addRow(tr("dlg_071", "Головний AI-сервіс:"), self.primary_combo)

        self.fallback_combo = DialogComboBox()
        self.fallback_combo.setToolTip(tr("dlg_072", "Резервний AI-сервіс на випадок, якщо головний не відповідає або вичерпано ліміт"))
        self.fallback_combo.addItem(tr("dlg_073", "Не використовувати"), "")
        for item in ai_items:
            self.fallback_combo.addItem(get_ai_item_title(item), str(item.get("id", "")))
        cur_fb = str(config.get("ai_fallback_id", ""))
        f_idx = self.fallback_combo.findData(cur_fb)
        if f_idx >= 0:
            self.fallback_combo.setCurrentIndex(f_idx)
        f_lay.addRow(tr("dlg_074", "Запасний AI-сервіс:"), self.fallback_combo)

        lay.addWidget(form_card)

        prompt_hdr = QHBoxLayout()
        prompt_lbl = QLabel(tr("dlg_075", "Системний промпт для мови:"))
        prompt_lbl.setStyleSheet("font-weight: 600; color: #E2E8F0;")
        prompt_hdr.addWidget(prompt_lbl)

        self._draft_prompts: Dict[str, str] = dict(config.get("ai_spellcheck_prompts", {}) or {})
        self._cur_prompt_lang = str(config.get("app_language", "uk")).strip().lower() or "uk"

        self.prompt_lang_combo = DialogComboBox()
        self.prompt_lang_combo.setToolTip(tr("dlg_076", "Оберіть мову, для якої налаштовується промпт"))
        for title, code in LanguageConfirmDialog.LANGUAGES:
            self.prompt_lang_combo.addItem(title, code)
        pl_idx = self.prompt_lang_combo.findData(self._cur_prompt_lang)
        if pl_idx >= 0:
            self.prompt_lang_combo.setCurrentIndex(pl_idx)
        self.prompt_lang_combo.currentIndexChanged.connect(self._on_prompt_lang_changed)
        prompt_hdr.addWidget(self.prompt_lang_combo)

        prompt_hdr.addWidget(
            HelpButton(
                tr("dlg_077", "Що таке системний промпт?"),
                tr(
                    "dlg_078",
                    "<b>Що це?</b><br>"
                    "Інструкція, за якою AI виправляє ваш текст (наприклад: прибирати помилки, ставити коми, не змінювати сленг).<br><br>"
                    "• Для кожної мови інтерфейсу зберігається <b>свій окремий промпт</b>.<br>"
                    "• Програма автоматично бере той промпт, який відповідає вибраній мові.<br><br>"
                    "<i>Якщо не знаєте, що писати — стандартний промпт уже налаштований оптимально.</i>",
                ),
            )
        )
        prompt_hdr.addStretch(1)
        reset_prompt_btn = QPushButton(tr("dlg_079", "↺ Скинути промпт"))
        reset_prompt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_prompt_btn.setToolTip(tr("dlg_080", "Повернути стандартний рекомендований промпт для обраної мови"))
        reset_prompt_btn.clicked.connect(self._on_reset_prompt_clicked)
        prompt_hdr.addWidget(reset_prompt_btn)
        lay.addLayout(prompt_hdr)

        self.prompt_edit = QTextEdit()
        self.prompt_edit.setMinimumHeight(165)
        self.prompt_edit.setToolTip(tr("dlg_081", "Інструкція, якою керується AI при виправленні вашого тексту"))
        self.prompt_edit.setPlainText(get_effective_ai_prompt(self._cur_prompt_lang))
        lay.addWidget(self.prompt_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton(tr("dlg_026", "Скасувати"))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton(tr("dlg_082", "💾 Зберегти"))
        save_btn.setObjectName("primaryBtn")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)

    def _stash_current_prompt_draft(self) -> None:
        raw = self.prompt_edit.toPlainText().strip()
        default_for_lang = get_default_ai_prompt(self._cur_prompt_lang).strip()
        if not raw or raw == default_for_lang:
            self._draft_prompts.pop(self._cur_prompt_lang, None)
        else:
            self._draft_prompts[self._cur_prompt_lang] = raw

    def _on_prompt_lang_changed(self) -> None:
        self._stash_current_prompt_draft()
        self._cur_prompt_lang = str(self.prompt_lang_combo.currentData() or "uk")
        custom = self._draft_prompts.get(self._cur_prompt_lang, "").strip()
        self.prompt_edit.setPlainText(custom or get_default_ai_prompt(self._cur_prompt_lang))

    def _on_reset_prompt_clicked(self) -> None:
        self._draft_prompts.pop(self._cur_prompt_lang, None)
        self.prompt_edit.setPlainText(get_default_ai_prompt(self._cur_prompt_lang))

    def _on_save(self) -> None:
        self._stash_current_prompt_draft()
        enabled = self.chk_enabled.isChecked()
        primary_id = str(self.primary_combo.currentData() or "")
        fallback_id = str(self.fallback_combo.currentData() or "")
        items = list(config.get("ai_items", []))
        primary_item = next(
            (x for x in items if isinstance(x, dict) and str(x.get("id", "")) == primary_id),
            None,
        )
        updates: Dict[str, Any] = {
            "ai_spellcheck_enabled": enabled,
            "ai_primary_id": primary_id,
            "ai_fallback_id": fallback_id,
            "ai_spellcheck_prompts": self._draft_prompts,
            "ai_spellcheck_prompt": "",
        }
        if enabled or (primary_item and str(primary_item.get("provider", "")) == "local_api"):
            preferred = primary_id if (primary_item and str(primary_item.get("provider", "")) == "local_api") else ""
            next_items, next_primary, next_fallback, removed_ids = prune_ollama_when_local_model_active(
                items,
                primary_id,
                fallback_id,
                preferred_local_id=preferred,
            )
            if removed_ids:
                updates["ai_items"] = next_items
                updates["ai_primary_id"] = next_primary
                updates["ai_fallback_id"] = next_fallback
        config.update(updates)
        self.accept()
