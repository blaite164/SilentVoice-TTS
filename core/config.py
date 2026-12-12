"""
core/config.py — Менеджер конфігурації додатку (JSON-збереження, дефолтні налаштування).
"""

from __future__ import annotations

import atexit
import copy
import json
import os
import threading
import time
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.secret_store import protect_config_dict, unprotect_config_dict

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
    DATA_DIR = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "SilentVoice"
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = BASE_DIR
    DATA_DIR = BASE_DIR / "data"

LOCALES_DIR = (BASE_DIR / "locales") if (BASE_DIR / "locales").exists() else (BUNDLE_DIR / "locales")
SAMPLES_DIR = (DATA_DIR / "samples") if (DATA_DIR / "samples").exists() else (BUNDLE_DIR / "data" / "samples")
ENGINES_DIR = DATA_DIR / "engines"
PHRASES_AUDIO_DIR = DATA_DIR / "phrases_audio"
REACTION_AUDIO_DIR = DATA_DIR / "reaction_audio"
TTS_CACHE_DIR = DATA_DIR / "tts_cache"
OBS_TEMPLATES_DIR = DATA_DIR / "obs_templates"
CONFIG_FILE = DATA_DIR / "config.json"

DEFAULT_QUICK_PHRASES: List[Dict[str, str]] = [
    {"id": "qp_1", "title": "Привіт", "text": "Привіт всім!", "hotkey": "Alt+1", "emoji": "👋"},
    {"id": "qp_2", "title": "Секунду", "text": "Секунду, зараз напишу.", "hotkey": "Alt+2", "emoji": "✍️"},
    {"id": "qp_3", "title": "Так / Згодна", "text": "Так, повністю згодна!", "hotkey": "Alt+3", "emoji": "👍"},
    {"id": "qp_4", "title": "Ні", "text": "Ні, дякую, не треба.", "hotkey": "Alt+4", "emoji": "🙅‍♀️"},
    {"id": "qp_5", "title": "Дякую", "text": "Дякую велике!", "hotkey": "Alt+5", "emoji": "❤️"},
    {"id": "qp_6", "title": "Допомога", "text": "Допоможіть мені, будь ласка!", "hotkey": "Alt+6", "emoji": "🆘"},
    {"id": "qp_7", "title": "Відійду", "text": "Я зараз відійду на хвилинку, скоро буду.", "hotkey": "Alt+7", "emoji": "☕"},
    {"id": "qp_8", "title": "Повернулась", "text": "Я вже тут, можемо продовжувати!", "hotkey": "Alt+8", "emoji": "✨"},
    {"id": "qp_9", "title": "Гарна гра", "text": "Гарна гра, всім дякую!", "hotkey": "Alt+9", "emoji": "🎮"},
    {"id": "qp_10", "title": "Йдемо вперед", "text": "Пішли вперед, я поруч!", "hotkey": "", "emoji": "🛡️"},
    {"id": "qp_11", "title": "Про програму", "text": "Я спілкуюся через програму озвучення тексту.", "hotkey": "", "emoji": "🔊"},
    {"id": "qp_12", "title": "Прощання", "text": "Бувайте, всім гарного вечора!", "hotkey": "", "emoji": "🌙"},
]

DEFAULT_QUICK_PHRASES_TRANSLATIONS: Dict[str, Dict[str, tuple]] = {
    "uk": {
        "qp_1": ("Привіт", "Привіт всім!"),
        "qp_2": ("Секунду", "Секунду, зараз напишу."),
        "qp_3": ("Так / Згодна", "Так, повністю згодна!"),
        "qp_4": ("Ні", "Ні, дякую, не треба."),
        "qp_5": ("Дякую", "Дякую велике!"),
        "qp_6": ("Допомога", "Допоможіть мені, будь ласка!"),
        "qp_7": ("Відійду", "Я зараз відійду на хвилинку, скоро буду."),
        "qp_8": ("Повернулась", "Я вже тут, можемо продовжувати!"),
        "qp_9": ("Гарна гра", "Гарна гра, всім дякую!"),
        "qp_10": ("Йдемо вперед", "Пішли вперед, я поруч!"),
        "qp_11": ("Про програму", "Я спілкуюся через програму озвучення тексту."),
        "qp_12": ("Прощання", "Бувайте, всім гарного вечора!"),
    },
    "en": {
        "qp_1": ("Hello", "Hello everyone!"),
        "qp_2": ("One sec", "One second, I'll type it now."),
        "qp_3": ("Yes / Agree", "Yes, I completely agree!"),
        "qp_4": ("No", "No, thank you, no need."),
        "qp_5": ("Thank you", "Thank you very much!"),
        "qp_6": ("Help", "Help me, please!"),
        "qp_7": ("BRB", "I'll step away for a minute, be right back."),
        "qp_8": ("I'm back", "I'm back now, we can continue!"),
        "qp_9": ("Good game", "Good game, thanks everyone!"),
        "qp_10": ("Let's go", "Let's move forward, I'm right here!"),
        "qp_11": ("About app", "I communicate using a text-to-speech program."),
        "qp_12": ("Goodbye", "Goodbye, have a great evening everyone!"),
    },
    "ru": {
        "qp_1": ("Привет", "Привет всем!"),
        "qp_2": ("Секунду", "Секунду, сейчас напишу."),
        "qp_3": ("Да / Согласна", "Да, полностью согласна!"),
        "qp_4": ("Нет", "Нет, спасибо, не нужно."),
        "qp_5": ("Спасибо", "Большое спасибо!"),
        "qp_6": ("Помощь", "Помогите мне, пожалуйста!"),
        "qp_7": ("Отойду", "Я сейчас отойду на минутку, скоро буду."),
        "qp_8": ("Вернулась", "Я уже тут, можем продолжать!"),
        "qp_9": ("Хорошая игра", "Хорошая игра, всем спасибо!"),
        "qp_10": ("Идём вперёд", "Пошли вперёд, я рядом!"),
        "qp_11": ("О программе", "Я общаюсь через программу озвучивания текста."),
        "qp_12": ("Прощание", "Пока, всем хорошего вечера!"),
    },
    "pl": {
        "qp_1": ("Cześć", "Cześć wszystkim!"),
        "qp_2": ("Sekundę", "Sekundę, zaraz napiszę."),
        "qp_3": ("Tak / Zgoda", "Tak, całkowicie się zgadzam!"),
        "qp_4": ("Nie", "Nie, dziękuję, nie trzeba."),
        "qp_5": ("Dziękuję", "Dziękuję bardzo!"),
        "qp_6": ("Pomoc", "Pomóżcie mi, proszę!"),
        "qp_7": ("Zaraz wracam", "Odejdę na minutkę, zaraz wrócę."),
        "qp_8": ("Wróciłem", "Już jestem, możemy kontynuować!"),
        "qp_9": ("Dobra gra", "Dobra gra, dzięki wszystkim!"),
        "qp_10": ("Naprzód", "Ruszajmy naprzód, jestem tuż obok!"),
        "qp_11": ("O programie", "Rozmawiam przez program do zamiany tekstu na mowę."),
        "qp_12": ("Pożegnanie", "Cześć, miłego wieczoru wszystkim!"),
    },
    "de": {
        "qp_1": ("Hallo", "Hallo zusammen!"),
        "qp_2": ("Sekunde", "Eine Sekunde, ich schreibe gleich."),
        "qp_3": ("Ja / Einverstanden", "Ja, da stimme ich voll zu!"),
        "qp_4": ("Nein", "Nein, danke, nicht nötig."),
        "qp_5": ("Danke", "Vielen Dank!"),
        "qp_6": ("Hilfe", "Helft mir bitte!"),
        "qp_7": ("Bin kurz weg", "Ich bin kurz weg, bin gleich zurück."),
        "qp_8": ("Wieder da", "Ich bin wieder da, wir können weitermachen!"),
        "qp_9": ("Gutes Spiel", "Gutes Spiel, danke an alle!"),
        "qp_10": ("Vorwärts", "Gehen wir vor, ich bin gleich neben euch!"),
        "qp_11": ("Über die App", "Ich kommuniziere über ein Text-zu-Sprache-Programm."),
        "qp_12": ("Tschüss", "Tschüss, euch allen einen schönen Abend!"),
    },
    "fr": {
        "qp_1": ("Salut", "Salut tout le monde !"),
        "qp_2": ("Une seconde", "Une seconde, j'écris tout de suite."),
        "qp_3": ("Oui / D'accord", "Oui, je suis tout à fait d'accord !"),
        "qp_4": ("Non", "Non, merci, ce n'est pas nécessaire."),
        "qp_5": ("Merci", "Merci beaucoup !"),
        "qp_6": ("Aide", "Aidez-moi, s'il vous plaît !"),
        "qp_7": ("Je reviens", "Je m'absente une minute, je reviens vite."),
        "qp_8": ("De retour", "Me revoilà, on peut continuer !"),
        "qp_9": ("Bonne partie", "Bonne partie, merci à tous !"),
        "qp_10": ("En avant", "Allons-y, je suis juste à côté !"),
        "qp_11": ("À propos", "Je communique via un programme de synthèse vocale."),
        "qp_12": ("Au revoir", "Au revoir, bonne soirée à tous !"),
    },
    "es": {
        "qp_1": ("Hola", "¡Hola a todos!"),
        "qp_2": ("Un segundo", "Un segundo, ahora escribo."),
        "qp_3": ("Sí / De acuerdo", "¡Sí, totalmente de acuerdo!"),
        "qp_4": ("No", "No, gracias, no hace falta."),
        "qp_5": ("Gracias", "¡Muchas gracias!"),
        "qp_6": ("Ayuda", "¡Ayúdenme, por favor!"),
        "qp_7": ("Ya vuelvo", "Me ausento un minuto, enseguida vuelvo."),
        "qp_8": ("Volví", "¡Ya estoy aquí, podemos continuar!"),
        "qp_9": ("Buena partida", "¡Buena partida, gracias a todos!"),
        "qp_10": ("Adelante", "¡Vamos adelante, estoy cerca!"),
        "qp_11": ("Sobre la app", "Me comunico mediante un programa de texto a voz."),
        "qp_12": ("Adiós", "¡Adiós, que tengan una buena noche!"),
    },
}


def _load_locale_quick_phrases(lang: str) -> Dict[str, tuple]:
    code = str(lang or "").strip().lower()
    if not code:
        return {}
    if code in DEFAULT_QUICK_PHRASES_TRANSLATIONS:
        return DEFAULT_QUICK_PHRASES_TRANSLATIONS[code]
    loc_file = DATA_DIR / "locales" / f"{code}.json"
    if not loc_file.exists():
        loc_file = LOCALES_DIR / f"{code}.json"
    if loc_file.exists():
        try:
            data = json.loads(loc_file.read_text(encoding="utf-8"))
            meta = data.get("_meta") if isinstance(data, dict) else None
            qp_map = meta.get("quick_phrases") if isinstance(meta, dict) else None
            if isinstance(qp_map, dict):
                parsed: Dict[str, tuple] = {}
                for qp_id, pair in qp_map.items():
                    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                        parsed[str(qp_id)] = (str(pair[0]), str(pair[1]))
                if parsed:
                    return parsed
        except Exception:
            pass
    return {}


def get_default_quick_phrases_for_lang(lang: str) -> List[Dict[str, str]]:
    """Повертає стандартний набір швидких фраз, перекладений на вказану мову (або EN за замовчуванням)."""
    tr_map = _load_locale_quick_phrases(lang) or DEFAULT_QUICK_PHRASES_TRANSLATIONS["en"]
    res: List[Dict[str, str]] = []
    for base in DEFAULT_QUICK_PHRASES:
        item = copy.deepcopy(base)
        qp_id = item["id"]
        if qp_id in tr_map:
            item["title"], item["text"] = tr_map[qp_id]
        res.append(item)
    return res

DEFAULT_CONFIG: Dict[str, Any] = {
    # 0. Мова інтерфейсу та перекладу помилок ("en", "uk", "pl", "de" тощо) + підтвердження при першому встановленні
    "app_language": "en",
    "ui_language": "en",
    "language_confirmed": False,
    "first_run_lang_checked": False,
    "first_run_help_shown": False,
    "skip_external_url_confirm": False,
    "voice_gender_filter": "both",
    "main_window_width": 0,
    "main_window_height": 0,
    "main_window_x": None,
    "main_window_y": None,
    "sidebar_hidden_sections": [],
    "sidebar_always_mini": False,

    # Обхід блокувань (вбудований авто-проксі та дзеркала для України та РФ)
    "use_download_bypass": True,
    "custom_proxy_url": "",
    "use_socks5_proxy": False,
    "socks5_proxy_url": "",
    "mtproxy_host": "",
    "mtproxy_port": 8888,
    "mtproxy_secret": "",
    "mtproxy_dc_id": 0,

    # 1. Активний (Головний) та Запасний TTS-движок і голос + індивідуальні налаштування DSP
    "active_engine": "",
    "active_voice": "",
    "fallback_engine": "",
    "fallback_voice": "",
    "speech_speed": 1.0,
    "split_sentences_enabled": True,
    "normalize_numbers_enabled": True,
    "word_replacements_enabled": True,
    "word_replacements": [],
    "voice_presets": [],
    "active_voice_preset_id": "",
    "ai_spellcheck_enabled": False,
    "ai_items": [],
    "ai_primary_id": "",
    "ai_fallback_id": "",
    "ai_spellcheck_prompt": "",
    "ai_spellcheck_prompts": {},
    "engine_dsp_settings": {},
    "qwen3_tts_ref_path": "",
    "qwen3_tts_ref_text": "",
    "qwen3_tts_quant": "q8",
    "zonos3_mini_ref_path": "",
    "omnivoice_ref_path": "",
    "omnivoice_ref_text": "",
    "omnivoice_ref_text_path": "",
    "omnivoice_quant": "Q8_0",
    "omnivoice_steps": 16,
    "omnivoice_mode": "clone",
    "omnivoice_denoise": True,
    "omnivoice_design_gender": "female",
    "omnivoice_design_age": "young adult",
    "omnivoice_design_pitch": "moderate pitch",
    "omnivoice_design_accent": "",
    "omnivoice_design_seed": 127144,
    "kokoro_82m_device": "gpu",
    "soprano_1_1_device": "gpu",
    "custom_clone_samples": {},

    # Онлайн-голоси (Edge за замовчуванням + список доданих користувачем API)
    "edge_tts_enabled": True,
    "edge_tts_last_check_ts": 0.0,
    "online_items": [],  # Список словників: {"id": "...", "provider": "google"|"elevenlabs"|"openai", "api_key": ""}

    # 2. Екранний текст
    "overlay_enabled": True,
    "overlay_style": "text_only",
    "overlay_draggable": False,
    "overlay_bg_opacity": 78,
    "overlay_elements_opacity": 30,
    "overlay_text_opacity": 100,
    "overlay_font_family": "Segoe UI",
    "overlay_font_size": 18,
    "overlay_outline_width": 3,
    "overlay_shadow_blur": 10,
    "overlay_text_color": "#FFFFFF",
    "overlay_bg_color": "#13151F",
    "overlay_border_color": "#7C5CFF",
    "overlay_x_offset": 0,
    "overlay_y_offset": 85,
    "overlay_screen_name": "",
    "overlay_max_width": 1120,
    "overlay_input_width": 560,
    "overlay_input_height": 136,
    "ocr_window_screen_name": "",
    "ocr_window_x_offset": 0,
    "ocr_window_y_offset": 140,
    "ocr_window_width": 0,
    "ocr_window_height": 0,
    "ocr_window_font_size": 18,
    "ocr_window_text_opacity": 100,
    "ocr_window_bg_opacity": 78,
    "ocr_window_elements_opacity": 30,
    "ocr_window_text_color": "#FFFFFF",
    "ocr_window_bg_color": "#13151F",
    "ocr_window_border_color": "#7C5CFF",
    "overlay_auto_hide_sec": 3.0,
    "hide_from_capture": False,

    # Twitch Chat integration (off by default)
    "twitch_enabled": False,
    "twitch_intercept_own": False,
    "twitch_read_viewers": False,
    "twitch_chat_read_all": False,
    "twitch_chat_command_prefix": "!!!",
    "twitch_chat_tts_engine": "",
    "twitch_chat_tts_voice": "",
    "twitch_chat_volume": 100,
    "twitch_chat_voice_rules": [],
    "twitch_viewer_filter": "all",
    "twitch_allowed_users": "",
    "twitch_ignored_users": "nightbot, streamelements, streamlabs, moobot, fossabot, wizebot",
    "twitch_read_format": "user_says",
    "twitch_ignore_commands": True,
    "twitch_ignore_links": True,
    "twitch_max_chars": 220,
    "twitch_user_cooldown_sec": 0,
    "twitch_max_queue": 5,
    "twitch_save_viewers_history": False,
    "twitch_chat_send_vbcable": False,
    "twitch_chat_send_vban": False,
    "twitch_chat_vban_mode": "same",
    "twitch_chat_vban_stream": "SilentChat",
    "twitch_username": "",
    "twitch_token": "",
    "twitch_channel": "",

    # Читання виділеного тексту та буфера обміну
    "selection_reader_enabled": False,
    "selection_reader_clipboard_fallback": True,
    "selection_reader_pause_on_own_speech": True,
    "selection_reader_tts_engine": "",
    "selection_reader_tts_voice": "",
    "selection_reader_strip_urls": True,

    # Розпізнавання тексту з екрана (OCR)
    "ocr_enabled": False,
    "ocr_auto_speak": False,
    "ocr_auto_speak_show_window": False,

    # 3. Субтитри OBS
    "obs_enabled": True,
    "obs_port": 8765,
    "obs_template_mode": "builtin",
    "obs_style": "text_only",
    "obs_font_family": "Montserrat",
    "obs_font_size": 24,
    "obs_text_opacity": 100,
    "obs_text_color": "#FFFFFF",
    "obs_outline_width": 3,
    "obs_shadow_blur": 10,
    "obs_shadow_enabled": True,
    "obs_bg_enabled": False,
    "obs_bg_color": "#13151F",
    "obs_border_color": "#7C5CFF",
    "obs_bg_opacity": 78,
    "obs_border_radius": 14,
    "obs_anim_style": "typewriter",
    "obs_animate_block": True,
    "obs_animate_motion_block": False,
    "obs_motion_effect": "none",
    "obs_anim_params": {},
    "obs_motion_params": {},
    "obs_show_live_typing": False,
    "obs_live_typing_mode": "typing_only",
    "obs_fade_sec": 3.5,
    "obs_show_cursor": False,
    "obs_cursor_char": "▌",
    "obs_cursor_color": "#9B82FF",
    "obs_top_fade": True,

    # 4. Хоткеї та Ввід
    "input_mode": "hook",
    "continuous_chat_mode": False,
    "hotkey_toggle_input": "Ctrl+Space",
    "hotkey_conversation_mode": "Ctrl+Shift+Space",
    "hotkey_send": "Enter",
    "hotkey_cancel": "Esc",
    "hotkey_stop_tts": "Alt+Shift+S",
    "hotkey_repeat_last": "Alt+Shift+R",
    "hotkey_toggle_game_mode": "Alt+Shift+G",
    "hotkey_read_selection": "Alt+Shift+X",
    "hotkey_ocr_screen": "Alt+Shift+Q",
    "hotkey_stop_chat_tts": "",
    "hotkey_toggle_chat_tts": "",
    "sound_feedback": True,
    "cancel_sound_enabled": True,
    "sound_feedback_volume": 100,
    "save_draft_on_close": True,
    "draft_keep_ttl_sec": 10,
    "auto_close_input_enabled": False,
    "auto_close_input_sec": 20,
    "game_mode_enabled": True,
    "game_emergency_cancel": True,
    "game_mouse_sensitivity": "low",
    "game_save_draft": True,
    "game_draft_ttl_sec": 20,

    # 5. Аудіо та Система
    "primary_output_device": "CABLE Input (VB-Audio Virtual Cable)",
    "primary_volume": 100,
    "secondary_enabled": True,
    "secondary_output_device": "",
    "secondary_volume": 85,
    "mic_passthrough_enabled": False,
    "mic_passthrough_device": "",
    "mic_passthrough_volume": 100,
    "audio_output_format": "auto",
    # VBAN network audio output (off by default)
    "vban_enabled": False,
    "vban_address": "",
    "vban_port": 6980,
    "vban_stream_name": "SilentVoice",
    "vban_volume": 100,
    "start_minimized": False,
    "minimize_to_tray_on_close": True,
    "autostart_windows": False,
    # За замовчуванням увімкнено через Windows UIPI: без прав адміністратора глобальний
    # перехват клавіатури (WH_KEYBOARD_LL) не працює поверх ігор/античітів, запущених
    # з підвищеними правами. Користувач може вимкнути цю опцію в налаштуваннях.
    "run_as_admin": True,
    "auto_check_updates": True,
    "update_repo_url": "",
    "skipped_update_version": "",

    # 6. Швидкі фрази, звукові команди та історія
    "quick_phrases": copy.deepcopy(DEFAULT_QUICK_PHRASES),
    "reaction_picker_style": "emoji_dock",
    "reaction_omnivoice_enabled": True,
    "reaction_commands": None,
    "reaction_whisper_seeded": False,
    "recent_phrases": [],
}


def _fast_config_copy(val: Any) -> Any:
    """Швидке незалежне копіювання JSON-сумісних словників і списків без витрат copy.deepcopy."""
    val_type = type(val)
    if val_type is dict:
        return {k: _fast_config_copy(v) for k, v in val.items()}
    if val_type is list:
        return [_fast_config_copy(x) for x in val]
    if val_type in (str, int, float, bool) or val is None:
        return val
    return copy.deepcopy(val)


class ConfigManager:
    """Потокобезпечний менеджер конфігурації з автозбереженням у JSON."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._io_lock = threading.Lock()
        self._save_timer: Optional[threading.Timer] = None
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        ENGINES_DIR.mkdir(parents=True, exist_ok=True)
        PHRASES_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        REACTION_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        self._data: Dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    @staticmethod
    def _backup_path_for(cfg_path: Path) -> Path:
        return cfg_path.with_name(cfg_path.name + ".bak")

    @staticmethod
    def _corrupted_path_for(cfg_path: Path) -> Path:
        return cfg_path.with_name(f"{cfg_path.stem}.corrupted{cfg_path.suffix}")

    @staticmethod
    def _atomic_write_text(target: Path, payload: str) -> None:
        tmp_file = target.with_name(f"{target.name}.{os.getpid()}_{threading.get_ident()}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_file.write_text(payload, encoding="utf-8")
            replaced = False
            for _ in range(3):
                try:
                    os.replace(tmp_file, target)
                    replaced = True
                    break
                except PermissionError:
                    time.sleep(0.02)
            if not replaced:
                target.write_text(payload, encoding="utf-8")
        finally:
            if tmp_file.exists():
                try:
                    tmp_file.unlink()
                except Exception:
                    pass

    @staticmethod
    def _merge_loaded_dict(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        raw_plain, needs_dpapi_migration = unprotect_config_dict(raw)
        merged = _fast_config_copy(DEFAULT_CONFIG)
        for k, v in raw_plain.items():
            merged[k] = v
        if isinstance(merged.get("online_items"), list):
            removed_online_ids = {
                f"online:{str(item.get('id', '')).strip()}"
                for item in merged["online_items"]
                if isinstance(item, dict) and str(item.get("provider", "")).strip().lower() == "gemini_tts"
            }
            if removed_online_ids:
                merged["online_items"] = [
                    item
                    for item in merged["online_items"]
                    if not (isinstance(item, dict) and str(item.get("provider", "")).strip().lower() == "gemini_tts")
                ]
                for key_name in ("active_engine", "fallback_engine"):
                    if str(merged.get(key_name, "")).strip() in removed_online_ids:
                        merged[key_name] = ""
        if isinstance(merged.get("ai_items"), list):
            removed_ai_ids = {
                str(item.get("id", "")).strip()
                for item in merged["ai_items"]
                if isinstance(item, dict) and str(item.get("provider", "")).strip().lower() == "groq"
            }
            if removed_ai_ids:
                kept_ai = [
                    item
                    for item in merged["ai_items"]
                    if not (isinstance(item, dict) and str(item.get("provider", "")).strip().lower() == "groq")
                ]
                merged["ai_items"] = kept_ai
                if str(merged.get("ai_primary_id", "")).strip() in removed_ai_ids:
                    merged["ai_primary_id"] = str(kept_ai[0].get("id", "")).strip() if kept_ai else ""
                if (
                    str(merged.get("ai_fallback_id", "")).strip() in removed_ai_ids
                    or str(merged.get("ai_fallback_id", "")).strip() == str(merged.get("ai_primary_id", "")).strip()
                ):
                    merged["ai_fallback_id"] = ""
        if "first_run_lang_checked" not in raw_plain and (
            bool(raw_plain.get("language_confirmed", False))
            or bool(str(raw_plain.get("ui_language", "")).strip())
            or bool(str(raw_plain.get("app_language", "")).strip())
        ):
            merged["first_run_lang_checked"] = True
        return merged, needs_dpapi_migration

    def load(self) -> None:
        with self._lock:
            cfg_path = CONFIG_FILE
            bak_path = self._backup_path_for(cfg_path)
            if not cfg_path.exists():
                if bak_path.is_file():
                    try:
                        bak_raw = json.loads(bak_path.read_text(encoding="utf-8"))
                        if isinstance(bak_raw, dict):
                            merged, _ = self._merge_loaded_dict(bak_raw)
                            self._data = merged
                            print(f"[Config] Відновлено налаштування з резервної копії {bak_path.name}")
                            self.save()
                            return
                    except Exception:
                        pass
                self.save()
                return
            try:
                raw_text = cfg_path.read_text(encoding="utf-8")
                raw = json.loads(raw_text)
                if not isinstance(raw, dict):
                    raise ValueError(f"Очікувався JSON-об'єкт dict, отримано {type(raw).__name__}")
                merged, needs_dpapi_migration = self._merge_loaded_dict(raw)
                self._data = merged
                if not bak_path.exists():
                    try:
                        self._atomic_write_text(bak_path, raw_text)
                    except Exception:
                        pass
                if needs_dpapi_migration:
                    self.save()
            except Exception as exc:
                print(f"[Config] Помилка читання {cfg_path.name}: {exc}")
                corrupt_path = self._corrupted_path_for(cfg_path)
                try:
                    if cfg_path.is_file():
                        broken_text = cfg_path.read_text(encoding="utf-8", errors="replace")
                        if broken_text.strip():
                            self._atomic_write_text(corrupt_path, broken_text)
                except Exception:
                    pass
                if bak_path.is_file():
                    try:
                        bak_text = bak_path.read_text(encoding="utf-8")
                        bak_raw = json.loads(bak_text)
                        if isinstance(bak_raw, dict):
                            merged, _ = self._merge_loaded_dict(bak_raw)
                            self._data = merged
                            self._atomic_write_text(cfg_path, bak_text)
                            print(f"[Config] Пошкоджений {cfg_path.name} відновлено з {bak_path.name}")
                    except Exception as bak_exc:
                        print(f"[Config] Не вдалося відновити з {bak_path.name}: {bak_exc}")

    def save(self) -> None:
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            disk_data = protect_config_dict(self._data)
            payload = json.dumps(disk_data, ensure_ascii=False, indent=2)
        with self._io_lock:
            cfg_path = CONFIG_FILE
            bak_path = self._backup_path_for(cfg_path)
            try:
                if cfg_path.is_file():
                    try:
                        prev_text = cfg_path.read_text(encoding="utf-8")
                        prev_obj = json.loads(prev_text)
                        if isinstance(prev_obj, dict):
                            self._atomic_write_text(bak_path, prev_text)
                    except Exception:
                        pass
                self._atomic_write_text(cfg_path, payload)
                if not bak_path.exists():
                    try:
                        self._atomic_write_text(bak_path, payload)
                    except Exception:
                        pass
            except Exception as exc:
                try:
                    cfg_path.parent.mkdir(parents=True, exist_ok=True)
                    cfg_path.write_text(payload, encoding="utf-8")
                except Exception:
                    print(f"[Config] Помилка збереження {cfg_path.name}: {exc}")

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if default is None and key in DEFAULT_CONFIG:
                default = DEFAULT_CONFIG[key]
            return self._data.get(key, default)

    def set(self, key: str, value: Any, auto_save: bool = True) -> None:
        with self._lock:
            self._data[key] = value
            if auto_save:
                self.save()

    def update(self, values: Dict[str, Any], auto_save: bool = True) -> None:
        with self._lock:
            changed = any(
                (k not in self._data) or isinstance(v, (dict, list, set)) or (self._data[k] != v)
                for k, v in values.items()
            )
            self._data.update(values)
            if auto_save and changed:
                self.save()

    def schedule_save(self, delay_sec: float = 0.22) -> None:
        """Відкладає запис JSON на диск (для плавного перетягування повзунків і вікон без фризів)."""
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
            timer = threading.Timer(max(0.05, float(delay_sec)), self.save)
            timer.daemon = True
            self._save_timer = timer
            timer.start()

    def flush_pending_save(self) -> None:
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
                self.save()

    def add_recent_phrase(self, text: str) -> List[str]:
        clean = text.strip()
        if not clean:
            return self.get("recent_phrases", [])
        with self._lock:
            recents: List[str] = list(self._data.get("recent_phrases", []))
            if clean in recents:
                recents.remove(clean)
            recents.insert(0, clean)
            recents = recents[:20]
            self._data["recent_phrases"] = recents
            self.save()
            return recents

    def get_subset(self, *keys: str) -> Dict[str, Any]:
        """Повертає швидкий ізольований зріз лише наявних у конфігурації ключів."""
        with self._lock:
            out: Dict[str, Any] = {}
            for key in keys:
                if key in self._data:
                    out[key] = _fast_config_copy(self._data[key])
            return out

    @property
    def data(self) -> Dict[str, Any]:
        with self._lock:
            return _fast_config_copy(self._data)


def sync_default_quick_phrases_for_lang(lang: str) -> bool:
    """
    Оновлює незмінені користувачем стандартні швидкі фрази (qp_1..qp_12) під обрану мову.
    Власні або відредаговані фрази користувача залишаються недоторканими.
    """
    code = str(lang or "").strip().lower() or "en"
    target_map = _load_locale_quick_phrases(code) or DEFAULT_QUICK_PHRASES_TRANSLATIONS["en"]

    # Збираємо всі відомі стандартні (title, text) для кожного qp_id (включно з локалями у locales/)
    known_by_id: Dict[str, set] = {b["id"]: {(b["title"], b["text"])} for b in DEFAULT_QUICK_PHRASES}
    for lang_map in DEFAULT_QUICK_PHRASES_TRANSLATIONS.values():
        for qid, pair in lang_map.items():
            known_by_id.setdefault(qid, set()).add(pair)
    for loc_dir in (LOCALES_DIR, DATA_DIR / "locales"):
        if loc_dir.exists():
            for lp in loc_dir.glob("*.json"):
                for qid, pair in _load_locale_quick_phrases(lp.stem).items():
                    known_by_id.setdefault(qid, set()).add(pair)

    phrases = list(config.get("quick_phrases", []))
    changed = False
    for p in phrases:
        qid = str(p.get("id", ""))
        if qid not in known_by_id or qid not in target_map:
            continue
        cur_pair = (str(p.get("title", "")), str(p.get("text", "")))
        if cur_pair in known_by_id[qid]:
            new_title, new_text = target_map[qid]
            if cur_pair != (new_title, new_text):
                p["title"] = new_title
                p["text"] = new_text
                changed = True
    if changed:
        config.set("quick_phrases", phrases)
    return changed


config = ConfigManager()
atexit.register(config.flush_pending_save)
