"""
core/ocr_engine.py — Офлайн багатомовний OCR екрана на базі PP-OCRv5 (ONNX Runtime).

Працює без нових pip-залежностей (через onnxruntime + numpy + scipy + PySide6.QtGui):
- `base` (~21 МБ): детектор рядків `PP-OCRv5_mobile_det` + розпізнавач `eslav`
  (українська, російська, білоруська, болгарська, англійська та цифри в одному проході)
  + офіційний розпізнавач `latin` (860 символів: польська, чеська, турецька, німецька, французька, іспанська тощо).
- `cjk` (~16.7 МБ): китайська (спрощена/традиційна), японська (включно з вертикальним `tategaki`) та англійська.
- `extra` (~45 МБ, опційно/ліниво): арабська (`arabic` з RTL-нормалізацією), корейська (`korean`),
  гінді/деванагарі (`devanagari`), тайська (`thai`) та грецька (`greek`).
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import unicodedata

from core.config import ENGINES_DIR
from core.lazy_import import lazy_module

np = lazy_module("numpy")


OCR_MODELS_DIR = ENGINES_DIR / "ocr"

_BASE_MODEL_FILES: Tuple[Tuple[str, str, int, str], ...] = (
    (
        "ppocrv5_mobile_det.onnx",
        "https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det_onnx/resolve/main/inference.onnx",
        4_826_518,
        "PP-OCRv5 Detector",
    ),
    (
        "eslav_rec.onnx",
        "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/eslav/rec.onnx",
        7_870_092,
        "East Slavic + EN OCR",
    ),
    (
        "eslav_dict.txt",
        "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/eslav/dict.txt",
        1_663,
        "East Slavic + EN Dict",
    ),
    (
        "latin_rec.onnx",
        "https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        8_042_023,
        "Latin Multilingual OCR",
    ),
    (
        "latin_inference.yml",
        "https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        6_817,
        "Latin Multilingual Dict",
    ),
)

_CJK_MODEL_FILES: Tuple[Tuple[str, str, int, str], ...] = (
    (
        "cjk_rec.onnx",
        "https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        16_534_782,
        "CJK + EN OCR",
    ),
    (
        "cjk_inference.yml",
        "https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        148_345,
        "CJK + EN Dict",
    ),
)

_EXTRA_MODEL_FILES: Tuple[Tuple[str, str, int, str], ...] = (
    (
        "arabic_rec.onnx",
        "https://huggingface.co/PaddlePaddle/arabic_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        7_998_947,
        "Arabic OCR",
    ),
    (
        "arabic_inference.yml",
        "https://huggingface.co/PaddlePaddle/arabic_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        6_165,
        "Arabic Dict",
    ),
    (
        "korean_rec.onnx",
        "https://huggingface.co/PaddlePaddle/korean_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        13_418_787,
        "Korean OCR",
    ),
    (
        "korean_inference.yml",
        "https://huggingface.co/PaddlePaddle/korean_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        96_039,
        "Korean Dict",
    ),
    (
        "devanagari_rec.onnx",
        "https://huggingface.co/PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        7_912_311,
        "Devanagari OCR",
    ),
    (
        "devanagari_inference.yml",
        "https://huggingface.co/PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        5_027,
        "Devanagari Dict",
    ),
    (
        "thai_rec.onnx",
        "https://huggingface.co/PaddlePaddle/th_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        7_891_015,
        "Thai OCR",
    ),
    (
        "thai_inference.yml",
        "https://huggingface.co/PaddlePaddle/th_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        4_667,
        "Thai Dict",
    ),
    (
        "greek_rec.onnx",
        "https://huggingface.co/PaddlePaddle/el_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx",
        7_808_735,
        "Greek OCR",
    ),
    (
        "greek_inference.yml",
        "https://huggingface.co/PaddlePaddle/el_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml",
        3_317,
        "Greek Dict",
    ),
)

_ALL_MODEL_FILES: Tuple[Tuple[str, str, int, str], ...] = (
    _BASE_MODEL_FILES + _CJK_MODEL_FILES + _EXTRA_MODEL_FILES
)

_OCR_FILE_SHA256: Dict[str, str] = {
    "ppocrv5_mobile_det.onnx": "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d",
    "eslav_rec.onnx": "dc6bf0e855247decce214ba6dae5bc135fa0ad725a5918a7fcfb59fad6c9cdee",
    "eslav_dict.txt": "3e95f1581557162870cacdba5af91a4c6be2890710d395b0c3c7578e7ee5e6eb",
    "latin_rec.onnx": "7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498",
    "latin_inference.yml": "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84",
    "cjk_rec.onnx": "da72dc72ca4dc220df0dfde68c1dedc31c58d3e76a25871122e5056227d50092",
    "cjk_inference.yml": "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e",
    "arabic_rec.onnx": "799113ebf267fbe742deb99eb36e8d42c9ddc5291ceacf92add41b4d52a59110",
    "arabic_inference.yml": "21368419e6c016c31db55d316d59e11c128e1913e6e6fe10287084710043d3a6",
    "korean_rec.onnx": "92f0b7785e64fc9090106a241cf4c1eb97472824558272751b88a2a4476d3a08",
    "korean_inference.yml": "f757fa1c40e99edcf27e9cce879b93eb2a51fa46f5ef39095689b8c37dd75998",
    "devanagari_rec.onnx": "cb789212ce96c69d3e74728ae4309d179281d68cb3945d0616b67cafab41c986",
    "devanagari_inference.yml": "9bd172dd26440c8ce94d1cde5d5baea6aefdc7cf3c5c8492e0beedef656d4e54",
    "thai_rec.onnx": "27618be66018f8598ac0a526a593f9f1cebf794e7eded93428e8fb016e537f5f",
    "thai_inference.yml": "f6ba7fefc38ca1ff398ddafa75d67d16e0b3757c4e6c833adffee98a981766c9",
    "greek_rec.onnx": "2acf17fcaea2bc81b878e311e6263b8885f48bb03796f75f9f30ed3242bbaa6d",
    "greek_inference.yml": "17d85b2fe2d2f24cd4ab07bcbc33e0c126859b956ced36e281dc65e2d0c1f0bf",
}

_YML_DICT_PACKS: Tuple[str, ...] = ("latin", "cjk", "arabic", "korean", "devanagari", "thai", "greek")
_EXTRA_SCRIPT_PACKS: Tuple[str, ...] = ("arabic", "korean", "devanagari", "thai", "greek")


# Візуально тотожні символи між кирилицею та латиницею для постобробки змішаних слів
_LAT_TO_CYR: Dict[str, str] = {
    "A": "А",
    "B": "В",
    "C": "С",
    "E": "Е",
    "H": "Н",
    "I": "І",
    "K": "К",
    "M": "М",
    "O": "О",
    "P": "Р",
    "T": "Т",
    "X": "Х",
    "a": "а",
    "c": "с",
    "e": "е",
    "i": "і",
    "o": "о",
    "p": "р",
    "x": "х",
    "y": "у",
}
_CYR_TO_LAT: Dict[str, str] = {v: k for k, v in _LAT_TO_CYR.items()}

_CYRILLIC_CHAR_RE = re.compile(r"[\u0400-\u04FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF]")
_LATIN_DIACRITIC_RE = re.compile(r"[\u00C0-\u024F\u1E00-\u1EFF]")
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")
_CJK_FULLWIDTH_RE = re.compile(
    r"[\u3000-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF\uFE30-\uFE4F\uFF00-\uFFEF]"
)
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_KOREAN_CHAR_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]")
_DEVANAGARI_CHAR_RE = re.compile(r"[\u0900-\u097F]")
_THAI_CHAR_RE = re.compile(r"[\u0E00-\u0E7F]")
_GREEK_CHAR_RE = re.compile(r"[\u0370-\u03FF\u1F00-\u1FFF]")
_EMBEDDED_LTR_RUN_RE = re.compile(r"[A-Za-z0-9]+(?:[./:-][A-Za-z0-9]+)*")
_WORD_SPAN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0400-\u04FF]+")
_HOMOGLYPH_SPAN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0400-\u04FF0-9]+")
_MIXED_ELLIPSIS_RE = re.compile(r"\.+\u2026|\u2026\.+")
_FOUR_DOT_ELLIPSIS_RE = re.compile(r"(?<=[\w\)\]\"'»”’])\.{4}(?=\s|$)")
_TRAILING_TWO_DOT_RE = re.compile(r"(?<=[\w\)\]\"'»”’])\.\.(?=$)")
_HOTKEY_LOWER_KEY_RE = re.compile(
    r"(?i)\b(?:Ctrl|Shift|Alt|Win|Cmd|Super|Meta|Option)\b"
    r"(?:\s*\+\s*(?:Ctrl|Shift|Alt|Win|Cmd|Super|Meta|Option))*\s*\+\s*(?P<key>[a-z])\b"
)
_RTL_BRACKET_MAP = str.maketrans("()[]{}<>«»", ")(][}{><»«")
_DET_MEAN: Any = None
_DET_STD: Any = None


def _get_det_mean_std() -> Tuple[Any, Any]:
    global _DET_MEAN, _DET_STD
    if _DET_MEAN is None or _DET_STD is None:
        _DET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
        _DET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)
    return _DET_MEAN, _DET_STD


@dataclass
class OcrLineBox:
    """Один розпізнаний фрагмент рядка в координатах зображення."""

    x1: int
    y1: int
    x2: int
    y2: int
    text: str = ""
    conf: float = 0.0
    pack: str = ""
    line_h: int = 0
    angle_deg: float = 0.0


class _DetectedBox(tuple):
    """4-кортеж `(x1, y1, x2, y2)` із кроп-даними та точними межами `layout_box` для верстки."""

    crop: Optional[np.ndarray]
    angle_deg: float
    is_rotated: bool
    layout_box: Optional[Tuple[int, int, int, int]]
    layout_h: int

    def __new__(
        cls,
        coords: Tuple[int, int, int, int],
        *,
        crop: Optional[np.ndarray] = None,
        angle_deg: float = 0.0,
        is_rotated: bool = False,
        layout_box: Optional[Tuple[int, int, int, int]] = None,
        layout_h: int = 0,
    ) -> "_DetectedBox":
        obj = super().__new__(cls, coords)
        obj.crop = crop
        obj.angle_deg = float(angle_deg)
        obj.is_rotated = bool(is_rotated)
        obj.layout_box = layout_box
        obj.layout_h = int(layout_h)
        return obj


def is_ocr_pack_installed(pack: str, models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено окремий пакет розпізнавання OCR."""
    root = models_dir or OCR_MODELS_DIR
    name = str(pack or "").strip().lower()
    if not name:
        return False
    onnx_path = root / f"{name}_rec.onnx"
    if not (onnx_path.is_file() and onnx_path.stat().st_size > 0):
        return False
    dict_path = root / f"{name}_dict.txt"
    yml_path = root / f"{name}_inference.yml"
    return (dict_path.is_file() and dict_path.stat().st_size > 0) or (
        yml_path.is_file() and yml_path.stat().st_size > 0
    )


def is_ocr_base_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено базовий пакет OCR (детектор + eslav + latin)."""
    root = models_dir or OCR_MODELS_DIR
    det_path = root / "ppocrv5_mobile_det.onnx"
    return (
        det_path.is_file()
        and det_path.stat().st_size > 0
        and is_ocr_pack_installed("eslav", root)
        and is_ocr_pack_installed("latin", root)
    )


def is_ocr_cjk_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено додатковий пакет азійських мов (CJK)."""
    return is_ocr_pack_installed("cjk", models_dir)


def is_ocr_extra_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлені додаткові скрипти (arabic, korean, devanagari, thai, greek)."""
    root = models_dir or OCR_MODELS_DIR
    return all(is_ocr_pack_installed(pack, root) for pack in _EXTRA_SCRIPT_PACKS)


def is_ocr_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено основний набір OCR-моделей (базовий + CJK)."""
    return is_ocr_base_installed(models_dir) and is_ocr_cjk_installed(models_dir)


def compute_file_sha256(path: Path) -> str:
    """Обчислює SHA-256 файлу потоково без завантаження всього файлу в пам'ять."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def verify_ocr_file_sha256(path: Path, expected_sha256: Optional[str] = None) -> bool:
    """Перевіряє, чи існує непорожній файл OCR і чи збігається його SHA-256."""
    if not path.is_file():
        return False
    try:
        if path.stat().st_size <= 0:
            return False
    except OSError:
        return False
    expected = (
        expected_sha256 if expected_sha256 is not None else _OCR_FILE_SHA256.get(path.name, "")
    ).strip().lower()
    if not expected:
        return True
    try:
        return compute_file_sha256(path) == expected
    except OSError:
        return False


def verify_ocr_models_integrity(models_dir: Optional[Path] = None) -> Tuple[bool, List[str]]:
    """Перевіряє SHA-256 усіх файлів моделей OCR і повертає `(ok, invalid_filenames)`."""
    root = models_dir or OCR_MODELS_DIR
    bad: List[str] = []
    for fname, _, _, _ in _ALL_MODEL_FILES:
        if not verify_ocr_file_sha256(root / fname, _OCR_FILE_SHA256.get(fname, "")):
            bad.append(fname)
    return len(bad) == 0, bad


def _extract_yaml_character_dict(yml_text: str) -> List[str]:
    """Витягує список символів із `character_dict:` у YAML без зовнішньої залежності PyYAML."""
    chars: List[str] = []
    in_dict = False
    base_indent = 0
    for raw_line in yml_text.splitlines():
        stripped = raw_line.strip()
        if not in_dict:
            if stripped.startswith("character_dict:"):
                in_dict = True
                base_indent = len(raw_line) - len(raw_line.lstrip(" "))
            continue
        if not stripped:
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent < base_indent or (not stripped.startswith("-") and ":" in stripped):
            break
        if not stripped.startswith("-"):
            continue
        val = stripped[1:].strip()
        if not val:
            chars.append(" ")
            continue
        if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
            chars.append(val[1:-1].replace("''", "'"))
        elif len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            inner = val[1:-1]
            chars.append(inner.replace('\\"', '"').replace("\\\\", "\\"))
        else:
            chars.append(val)
    return chars


def _load_dict_chars(dict_path: Path, yml_fallback: Optional[Path] = None) -> List[str]:
    if yml_fallback is not None and yml_fallback.is_file() and yml_fallback.stat().st_size > 0:
        chars = _extract_yaml_character_dict(yml_fallback.read_text(encoding="utf-8", errors="replace"))
        if chars:
            existing: List[str] = []
            if dict_path.is_file() and dict_path.stat().st_size > 0:
                existing = [
                    line.rstrip("\r\n")
                    for line in dict_path.read_text(encoding="utf-8", errors="replace").splitlines()
                ]
            if existing != chars:
                try:
                    dict_path.write_text("\n".join(chars) + "\n", encoding="utf-8")
                except OSError:
                    pass
            return chars
    if dict_path.is_file() and dict_path.stat().st_size > 0:
        return [line.rstrip("\r\n") for line in dict_path.read_text(encoding="utf-8", errors="replace").splitlines()]
    return []


def _download_ocr_file_direct(
    url: str,
    dest: Path,
    approx_size: int,
    base_pct: int,
    span_pct: int,
    label: str,
    on_progress: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    expected_sha256: Optional[str] = None,
) -> bool:
    """Швидке пряме завантаження невеликих OCR-файлів (ONNX/словники) з перевіркою SHA-256."""
    import requests
    from core.tts_manager import get_active_api_proxies

    candidates = [url]
    if url.startswith("https://huggingface.co/"):
        candidates.append("https://hf-mirror.com/" + url[len("https://huggingface.co/") :])

    expected = (
        expected_sha256 if expected_sha256 is not None else _OCR_FILE_SHA256.get(dest.name, "")
    ).strip().lower()
    proxies = get_active_api_proxies()
    part_path = dest.with_name(dest.name + ".part")
    meta_path = dest.with_name(dest.name + ".part.meta")
    for p_stale in (part_path, meta_path):
        try:
            if p_stale.exists():
                p_stale.unlink()
        except OSError:
            pass
    for cand_url in candidates:
        for attempt in range(2):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("OCR download cancelled")
            try:
                with requests.get(
                    cand_url,
                    stream=True,
                    timeout=(20, 45),
                    proxies=proxies,
                    allow_redirects=True,
                    headers={"User-Agent": "SilentVoiceTTS/1.0"},
                ) as resp:
                    if resp.status_code != 200:
                        if attempt == 0:
                            time.sleep(0.8)
                        continue
                    total = int(resp.headers.get("Content-Length") or 0) or max(1, approx_size)
                    written = 0
                    last_emit = 0.0
                    hasher = hashlib.sha256()
                    with open(part_path, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=65536):
                            if cancel_event is not None and cancel_event.is_set():
                                raise RuntimeError("OCR download cancelled")
                            if not chunk:
                                continue
                            f.write(chunk)
                            hasher.update(chunk)
                            written += len(chunk)
                            now = time.monotonic()
                            if on_progress is not None and (now - last_emit >= 0.12 or written >= total):
                                last_emit = now
                                frac = min(1.0, float(written) / float(max(1, total)))
                                pct = min(99, base_pct + int(round(span_pct * frac)))
                                on_progress(pct, label)
                    if written <= 0:
                        continue
                    if expected and hasher.hexdigest().lower() != expected:
                        try:
                            if part_path.exists():
                                part_path.unlink()
                        except OSError:
                            pass
                        continue
                    part_path.replace(dest)
                    return True
            except Exception as exc:
                try:
                    if part_path.exists():
                        part_path.unlink()
                except OSError:
                    pass
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("OCR download cancelled") from exc
                if attempt == 0:
                    time.sleep(0.8)
    return False


def install_ocr_models(
    pack: str = "all",
    on_progress: Optional[Callable[[int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    models_dir: Optional[Path] = None,
) -> None:
    """Завантажує ONNX-моделі OCR (спершу напряму/дзеркалом, при блокуванні — через проксі-пул)."""
    from core.tts_manager import tts_manager

    root = models_dir or OCR_MODELS_DIR
    root.mkdir(parents=True, exist_ok=True)
    if pack == "cjk":
        specs = _CJK_MODEL_FILES
    elif pack == "base":
        specs = _BASE_MODEL_FILES
    elif pack == "extra":
        specs = _EXTRA_MODEL_FILES
    else:
        specs = _ALL_MODEL_FILES
    total_bytes = max(1, sum(size for _, _, size, _ in specs))
    done_bytes = 0

    for idx, (fname, url, approx_size, label) in enumerate(specs):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("OCR download cancelled")
        dest = root / fname
        expected_sha = _OCR_FILE_SHA256.get(fname, "")
        if dest.is_file() and dest.stat().st_size > 0 and verify_ocr_file_sha256(dest, expected_sha):
            done_bytes += approx_size
            if on_progress is not None:
                on_progress(min(99, int(done_bytes * 100 / total_bytes)), label)
            continue
        base_pct = int(done_bytes * 100 / total_bytes)
        span_pct = max(1, int(approx_size * 100 / total_bytes))
        if on_progress is not None:
            on_progress(base_pct, label)
        ok_direct = _download_ocr_file_direct(
            url=url,
            dest=dest,
            approx_size=approx_size,
            base_pct=base_pct,
            span_pct=span_pct,
            label=label,
            on_progress=on_progress,
            cancel_event=cancel_event,
            expected_sha256=expected_sha,
        )
        if not ok_direct:
            tts_manager._download_url_with_progress(
                url=url,
                dest=dest,
                engine_id="ocr_pack",
                base_pct=base_pct,
                span_pct=span_pct,
                label=label,
                cancel_event=cancel_event,
            )
            if not verify_ocr_file_sha256(dest, expected_sha):
                try:
                    if dest.exists():
                        dest.unlink()
                except OSError:
                    pass
                raise RuntimeError(f"OCR file checksum mismatch: {fname}")
        done_bytes += approx_size
        if on_progress is not None:
            on_progress(min(99 if idx + 1 < len(specs) else 100, int(done_bytes * 100 / total_bytes)), label)

    for yml_pack in _YML_DICT_PACKS:
        yml_path = root / f"{yml_pack}_inference.yml"
        if yml_path.is_file() and yml_path.stat().st_size > 0:
            _load_dict_chars(root / f"{yml_pack}_dict.txt", yml_fallback=yml_path)
    if on_progress is not None:
        on_progress(100, "OK")


def delete_ocr_models(pack: str = "all", models_dir: Optional[Path] = None) -> None:
    """Видаляє локальні файли моделей OCR."""
    root = models_dir or OCR_MODELS_DIR
    if not root.exists():
        return
    names: List[str] = []
    if pack in ("all", "base"):
        names.extend(f for f, _, _, _ in _BASE_MODEL_FILES)
        names.append("latin_dict.txt")
    if pack in ("all", "cjk"):
        names.extend(f for f, _, _, _ in _CJK_MODEL_FILES)
        names.append("cjk_dict.txt")
    if pack in ("all", "extra"):
        names.extend(f for f, _, _, _ in _EXTRA_MODEL_FILES)
        names.extend(f"{p}_dict.txt" for p in _EXTRA_SCRIPT_PACKS)
    for fname in names:
        p = root / fname
        try:
            if p.is_file():
                p.unlink()
        except OSError:
            pass
    try:
        if root.exists() and not any(root.iterdir()):
            root.rmdir()
    except OSError:
        pass


def qimage_to_bgr_array(qimg: Any) -> np.ndarray:
    """Конвертує Qt QImage у безперервний BGR uint8 numpy-масив з урахуванням bytesPerLine."""
    from PySide6.QtGui import QImage

    if not isinstance(qimg, QImage) or qimg.isNull():
        return np.zeros((0, 0, 3), dtype=np.uint8)
    rgb = qimg.convertToFormat(QImage.Format.Format_RGB888)
    w = rgb.width()
    h = rgb.height()
    if w <= 0 or h <= 0:
        return np.zeros((0, 0, 3), dtype=np.uint8)
    stride = rgb.bytesPerLine()
    raw = bytes(rgb.constBits())
    expected = h * stride
    if len(raw) < expected:
        return np.zeros((0, 0, 3), dtype=np.uint8)
    arr = np.frombuffer(raw[:expected], dtype=np.uint8).reshape((h, stride))
    arr_rgb = arr[:, : w * 3].reshape((h, w, 3))
    return np.ascontiguousarray(arr_rgb[:, :, ::-1])


def _resize_bgr_qimage(bgr: np.ndarray, new_w: int, new_h: int) -> np.ndarray:
    """Якісно масштабує BGR-масив через QImage.SmoothTransformation без OpenCV/Pillow."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    h, w = bgr.shape[:2]
    if w <= 0 or h <= 0 or (w == new_w and h == new_h):
        return bgr
    rgb = np.ascontiguousarray(bgr[:, :, ::-1])
    qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
    scaled = qimg.scaled(
        max(1, int(new_w)),
        max(1, int(new_h)),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return qimage_to_bgr_array(scaled)


def _min_area_rect_from_mask(
    sub_mask: np.ndarray,
    x0: int,
    y0: int,
    scale_x: float,
    scale_y: float,
) -> Optional[Tuple[np.ndarray, np.ndarray, float, float, float, float, float]]:
    """Знаходить мінімальний за площею повернутий прямокутник для бінарної маски в координатах кадру."""
    from scipy import ndimage
    from scipy.spatial import ConvexHull

    eroded = ndimage.binary_erosion(sub_mask)
    edge = sub_mask & (~eroded)
    ys, xs = np.where(edge)
    if len(xs) < 3:
        ys, xs = np.where(sub_mask)
    if len(xs) < 3:
        return None

    pts = np.column_stack(((xs + x0 + 0.5) * scale_x, (ys + y0 + 0.5) * scale_y))
    try:
        hull = ConvexHull(pts)
        hpts = pts[hull.vertices]
    except Exception:
        return None
    n = len(hpts)
    if n < 3:
        return None

    best_area = float("inf")
    best: Optional[Tuple[np.ndarray, np.ndarray, float, float, float, float]] = None
    for i in range(n):
        edge_vec = hpts[(i + 1) % n] - hpts[i]
        elen = float(math.hypot(edge_vec[0], edge_vec[1]))
        if elen < 1e-6:
            continue
        u = edge_vec / elen
        v = np.array([-u[1], u[0]], dtype=np.float64)
        pu = hpts @ u
        pv = hpts @ v
        u_min, u_max = float(pu.min()), float(pu.max())
        v_min, v_max = float(pv.min()), float(pv.max())
        area = (u_max - u_min) * (v_max - v_min)
        if area < best_area:
            best_area = area
            best = (u, v, u_min, u_max, v_min, v_max)
    if best is None:
        return None

    u, v, u_min, u_max, v_min, v_max = best
    if (v_max - v_min) > (u_max - u_min):
        u, v = v, -u
        pu = hpts @ u
        pv = hpts @ v
        u_min, u_max = float(pu.min()), float(pu.max())
        v_min, v_max = float(pv.min()), float(pv.max())

    if abs(u[0]) >= abs(u[1]):
        if u[0] < 0:
            u = -u
            v = -v
            u_min, u_max = -u_max, -u_min
            v_min, v_max = -v_max, -v_min
    else:
        if u[1] < 0:
            u = -u
            v = -v
            u_min, u_max = -u_max, -u_min
            v_min, v_max = -v_max, -v_min

    if (u[0] * v[1] - u[1] * v[0]) < 0:
        v = -v
        v_min, v_max = -v_max, -v_min

    angle_deg = math.degrees(math.atan2(u[1], u[0]))
    return u, v, u_min, u_max, v_min, v_max, angle_deg


def _warp_quad_bgr(
    padded_bgr: np.ndarray,
    corners: np.ndarray,
    dst_w: int,
    dst_h: int,
    bg_bgr: Tuple[int, int, int] = (255, 255, 255),
) -> np.ndarray:
    """Вирівнює повернутий чотирикутник у горизонтальний BGR-кроп через `QtGui.QTransform.quadToQuad`."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF, QTransform

    h, w = padded_bgr.shape[:2]
    tw = max(8, min(4096, int(dst_w)))
    th = max(8, min(1024, int(dst_h)))
    if h <= 0 or w <= 0 or len(corners) != 4:
        return np.zeros((0, 0, 3), dtype=np.uint8)

    rgb = np.ascontiguousarray(padded_bgr[:, :, ::-1])
    src_img = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
    src_poly = QPolygonF([QPointF(float(p[0]), float(p[1])) for p in corners])
    dst_poly = QPolygonF(
        [
            QPointF(0.0, 0.0),
            QPointF(float(tw), 0.0),
            QPointF(float(tw), float(th)),
            QPointF(0.0, float(th)),
        ]
    )
    tx = QTransform()
    if not QTransform.quadToQuad(src_poly, dst_poly, tx):
        return np.zeros((0, 0, 3), dtype=np.uint8)

    out = QImage(tw, th, QImage.Format.Format_RGB888)
    out.fill(QColor(int(bg_bgr[2]), int(bg_bgr[1]), int(bg_bgr[0])))
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setTransform(tx)
    painter.drawImage(0, 0, src_img)
    painter.end()
    return qimage_to_bgr_array(out)


def _try_fit_circle_kasa(pts_x: np.ndarray, pts_y: np.ndarray) -> Optional[Tuple[float, float]]:
    """Підганяє коло за центрованим алгебраїчним методом Каси (без втрати точності на великих координатах)."""
    n = len(pts_x)
    if n < 3:
        return None
    mx = float(pts_x.mean())
    my = float(pts_y.mean())
    u = pts_x - mx
    v = pts_y - my
    z = (u * u) + (v * v)
    s_uu = float(np.dot(u, u))
    s_vv = float(np.dot(v, v))
    s_uv = float(np.dot(u, v))
    s_uz = float(np.dot(u, z))
    s_vz = float(np.dot(v, z))
    det = (s_uu * s_vv) - (s_uv * s_uv)
    if abs(det) < 1e-6:
        return None
    cx = mx + (((s_vv * s_uz) - (s_uv * s_vz)) / (2.0 * det))
    cy = my + (((s_uu * s_vz) - (s_uv * s_uz)) / (2.0 * det))
    return cx, cy


def _try_unwarp_arc_crop(
    padded_bgr: np.ndarray,
    points_xy: np.ndarray,
) -> Optional[Tuple[np.ndarray, float]]:
    """
    Вирівнює дугоподібний або круговий текст уздовж локальної осьової лінії в горизонтальний BGR-кроп.
    Повертає `(unwarped_crop, measured_glyph_height)` або `None`, якщо контур недостатньо вигнутий.
    """
    if padded_bgr is None or padded_bgr.ndim != 3:
        return None
    src_h, src_w = padded_bgr.shape[:2]
    if points_xy is None or len(points_xy) < 60 or src_w < 16 or src_h < 16:
        return None
    if (int(padded_bgr.max()) - int(padded_bgr.min())) < 24:
        return None

    pts_x = points_xy[:, 0].astype(np.float64)
    pts_y = points_xy[:, 1].astype(np.float64)
    fitted = _try_fit_circle_kasa(pts_x, pts_y)
    if fitted is None:
        return None
    cx, cy = fitted

    dists = np.hypot(pts_x - cx, pts_y - cy)
    angles = np.arctan2(pts_y - cy, pts_x - cx)

    # Дві ітерації уточнення центра за 48 рівнозваженими кутовими секторами (захист від зсуву нерівномірної щільності літер).
    refit_bins = 48
    bin_width = (2.0 * math.pi) / refit_bins
    for _ in range(2):
        bin_x: List[float] = []
        bin_y: List[float] = []
        for b_idx in range(refit_bins):
            a0 = -math.pi + (b_idx * bin_width)
            a1 = a0 + bin_width
            in_bin = (angles >= a0) & (angles < a1)
            if int(np.count_nonzero(in_bin)) >= 8:
                bin_mid_r = float(np.median(dists[in_bin]))
                a_mid = 0.5 * (a0 + a1)
                bin_x.append(cx + (bin_mid_r * math.cos(a_mid)))
                bin_y.append(cy + (bin_mid_r * math.sin(a_mid)))
        if len(bin_x) < 6:
            break
        refit = _try_fit_circle_kasa(np.asarray(bin_x, dtype=np.float64), np.asarray(bin_y, dtype=np.float64))
        if refit is None:
            break
        new_cx, new_cy = refit
        new_dists = np.hypot(pts_x - new_cx, pts_y - new_cy)
        new_r = float(np.percentile(new_dists, 50))
        if new_r < 15.0 or new_r > 2000.0:
            break
        cx, cy = new_cx, new_cy
        dists = new_dists
        angles = np.arctan2(pts_y - cy, pts_x - cx)

    r_mid = float(np.percentile(dists, 50))
    if r_mid < 15.0 or r_mid > 2000.0:
        return None

    sorted_angles = np.sort(angles)
    two_pi = 2.0 * math.pi
    next_angles = np.empty_like(sorted_angles)
    next_angles[:-1] = sorted_angles[1:]
    next_angles[-1] = sorted_angles[0] + two_pi
    gaps = next_angles - sorted_angles
    max_gap_idx = int(np.argmax(gaps))
    a_start = float(sorted_angles[(max_gap_idx + 1) % len(sorted_angles)])
    shifted = np.mod(angles - a_start, two_pi)

    a_lo = float(np.percentile(shifted, 0.5))
    a_hi = float(np.percentile(shifted, 99.5))
    a_span = a_hi - a_lo
    a_span_deg = math.degrees(a_span)
    if a_span_deg < 30.0 or a_span_deg > 300.0:
        return None

    center_below = cy > float(pts_y.mean())
    n_bins = max(10, min(60, int((a_span * r_mid) / 6.0)))
    bin_step = a_span / float(n_bins)
    radial_tol = max(14.0, r_mid * 0.18)

    bin_thicks: List[float] = []
    bin_mids: List[float] = []
    raw_path_samples: List[Tuple[float, float, int]] = []
    for k in range(n_bins):
        b0 = a_lo + (k * bin_step)
        b1 = b0 + bin_step
        dk = dists[(shifted >= b0) & (shifted <= b1)]
        if len(dk) < 5:
            continue
        text_band = dk[np.abs(dk - r_mid) <= radial_tol]
        if len(text_band) < 5:
            continue
        r_lo = float(np.percentile(text_band, 5))
        r_hi = float(np.percentile(text_band, 95))
        bin_thicks.append(r_hi - r_lo)
        bin_mids.append(0.5 * (r_lo + r_hi))
        raw_path_samples.append((a_start + (0.5 * (b0 + b1)), float(np.percentile(text_band, 50)), len(text_band)))

    if len(bin_thicks) < 4:
        return None

    cnts_sorted = sorted(s[2] for s in raw_path_samples)
    med_cnt = cnts_sorted[len(cnts_sorted) // 2]
    dense_samples = [(ang, rad) for ang, rad, cnt in raw_path_samples if cnt >= max(8, int(med_cnt * 0.25))]
    path_samples = dense_samples if len(dense_samples) >= 4 else [(ang, rad) for ang, rad, _cnt in raw_path_samples]

    bin_thicks.sort()
    bin_mids.sort()
    med_thick = bin_thicks[len(bin_thicks) // 2]
    ref_thick = bin_thicks[int(0.75 * (len(bin_thicks) - 1))]
    r_mid = bin_mids[len(bin_mids) // 2]
    full_glyph_h = float(np.percentile(dists, 95) - np.percentile(dists, 5))
    measured_glyph_h = min(max(full_glyph_h, med_thick), ref_thick * 1.35)
    if a_span_deg >= 90.0:
        measured_glyph_h = min(measured_glyph_h, float(src_h) * 0.12)

    patch_half_h = measured_glyph_h * 0.75
    sagitta = r_mid * (1.0 - math.cos(min(a_span, math.pi) * 0.5))
    if med_thick < 4.0 or med_thick > r_mid * 0.75 or sagitta < max(6.0, med_thick * 0.35):
        return None

    half_h = max(10.0, min(min(r_mid * 0.80, 180.0), patch_half_h * 1.15))
    pad_distance = measured_glyph_h * 0.8
    out_h = max(32, min(256, int(round(2.0 * half_h * 1.5))))

    path_samples.sort(key=lambda item: item[0], reverse=(not center_below))
    smoothed_radii: List[float] = []
    for i in range(len(path_samples)):
        nearby = sorted(path_samples[j][1] for j in range(max(0, i - 2), min(len(path_samples), i + 3)))
        smoothed_radii.append(nearby[len(nearby) // 2])

    center_line = np.array(
        [
            [cx + (r * math.cos(theta)), cy + (r * math.sin(theta))]
            for (theta, _), r in zip(path_samples, smoothed_radii)
        ],
        dtype=np.float64,
    )
    if len(center_line) < 2:
        return None

    diffs = np.diff(center_line, axis=0)
    seg_lens = np.hypot(diffs[:, 0], diffs[:, 1])
    path_dists = np.concatenate([np.zeros(1, dtype=np.float64), np.cumsum(seg_lens)])
    path_length = float(path_dists[-1])
    if path_length <= 1.0:
        return None

    unwarp_length = path_length + (2.0 * pad_distance)
    out_w = max(48, min(2048, int(round(unwarp_length * 1.5))))

    ux_distances = ((np.arange(out_w, dtype=np.float64) / float(max(1, out_w - 1))) * unwarp_length) - pad_distance
    end_idx = np.clip(np.searchsorted(path_dists, ux_distances, side="left"), 1, len(center_line) - 1)
    start_idx = end_idx - 1
    seg_den = np.maximum(0.001, path_dists[end_idx] - path_dists[start_idx])
    t = (ux_distances - path_dists[start_idx]) / seg_den
    dx = center_line[end_idx, 0] - center_line[start_idx, 0]
    dy = center_line[end_idx, 1] - center_line[start_idx, 1]
    tang_len = np.maximum(0.001, np.hypot(dx, dy))

    col_cx = center_line[start_idx, 0] + (t * dx)
    col_cy = center_line[start_idx, 1] + (t * dy)
    col_nx = -(dy / tang_len)
    col_ny = dx / tang_len

    v_vals = -1.0 + ((2.0 * np.arange(out_h, dtype=np.float64)) / float(max(1, out_h - 1)))
    sx = np.clip(col_cx[None, :] + (v_vals[:, None] * half_h * col_nx[None, :]), 0.0, float(src_w - 1))
    sy = np.clip(col_cy[None, :] + (v_vals[:, None] * half_h * col_ny[None, :]), 0.0, float(src_h - 1))

    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    x1 = np.minimum(x0 + 1, src_w - 1)
    y1 = np.minimum(y0 + 1, src_h - 1)
    fx = (sx - x0)[:, :, None]
    fy = (sy - y0)[:, :, None]

    w00 = (1.0 - fx) * (1.0 - fy)
    w10 = fx * (1.0 - fy)
    w01 = (1.0 - fx) * fy
    w11 = fx * fy

    interp = (
        padded_bgr[y0, x0] * w00
        + padded_bgr[y0, x1] * w10
        + padded_bgr[y1, x0] * w01
        + padded_bgr[y1, x1] * w11
    )
    out_bgr = np.clip(np.rint(interp), 0, 255).astype(np.uint8)
    return np.ascontiguousarray(out_bgr), float(measured_glyph_h)


def _ctc_decode_with_spans(logits: np.ndarray, chars: Sequence[str]) -> Tuple[str, float, List[Tuple[int, int]]]:
    """Декодує CTC-логіти у `(text, mean_conf, char_time_spans)` для точного вирівнювання слів."""
    if logits.ndim != 2 or logits.shape[0] == 0 or logits.shape[1] <= 1:
        return "", 0.0, []
    if np.all(logits >= 0.0) and np.all(logits <= 1.001) and np.all(np.abs(np.sum(logits, axis=1) - 1.0) < 0.05):
        probs = logits
    else:
        row_max = np.max(logits, axis=1, keepdims=True)
        probs = np.exp(logits - row_max)
        probs = probs / np.maximum(np.sum(probs, axis=1, keepdims=True), 1e-12)

    indices = np.argmax(probs, axis=1)
    confs = probs[np.arange(len(indices)), indices]
    n_classes = int(probs.shape[1])
    n_chars = len(chars)
    out_chars: List[str] = []
    sel_confs: List[float] = []
    spans: List[Tuple[int, int]] = []
    prev_idx = -1

    for t_step, (idx_raw, conf_raw) in enumerate(zip(indices, confs)):
        idx = int(idx_raw)
        if idx > 0 and idx != prev_idx:
            char_pos = idx - 1
            if 0 <= char_pos < n_chars:
                ch = chars[char_pos]
            elif idx == n_classes - 1 and n_classes >= n_chars + 2:
                ch = " "
            else:
                ch = ""
            if ch:
                out_chars.append(ch)
                sel_confs.append(float(conf_raw))
                spans.append((t_step, t_step + 1))
        elif idx > 0 and idx == prev_idx and spans:
            spans[-1] = (spans[-1][0], t_step + 1)
        prev_idx = idx

    raw = "".join(out_chars)
    l_trim = len(raw) - len(raw.lstrip())
    r_trim = len(raw) - len(raw.rstrip())
    end_pos = len(raw) - r_trim if r_trim > 0 else len(raw)
    text = raw[l_trim:end_pos]
    trimmed_spans = spans[l_trim:end_pos]
    trimmed_confs = sel_confs[l_trim:end_pos]
    if not text or not trimmed_confs:
        return "", 0.0, []
    return text, float(sum(trimmed_confs) / len(trimmed_confs)), trimmed_spans


def ctc_greedy_decode(logits: np.ndarray, chars: Sequence[str]) -> Tuple[str, float]:
    """Декодує матрицю логітів CTC `(seq_len, num_classes)` у `(text, mean_conf)`."""
    text, conf, _spans = _ctc_decode_with_spans(logits, chars)
    return text, conf


def repair_mixed_script_homoglyphs(text: str) -> str:
    """
    Виправляє поодинокі помилкові літери-двійники (гомогліфи) всередині слова,
    зберігаючи реальний змішаний текст із різних слів (напр. «Помилка Steam 1006»).
    """
    if not text:
        return ""

    def _fix_word(match: re.Match[str]) -> str:
        word = match.group(0)
        cyr_positions = [i for i, ch in enumerate(word) if _CYRILLIC_CHAR_RE.match(ch)]
        lat_positions = [i for i, ch in enumerate(word) if _LATIN_CHAR_RE.match(ch)]
        if not cyr_positions or not lat_positions:
            return word

        n_cyr = len(cyr_positions)
        n_lat = len(lat_positions)
        unique_cyr = sum(1 for i in cyr_positions if word[i] not in _CYR_TO_LAT)
        unique_lat = sum(1 for i in lat_positions if word[i] not in _LAT_TO_CYR)
        all_lat_are_lookalikes = all(word[i] in _LAT_TO_CYR for i in lat_positions)
        all_cyr_are_lookalikes = all(word[i] in _CYR_TO_LAT for i in cyr_positions)

        if unique_lat > 0 and unique_cyr == 0 and all_cyr_are_lookalikes:
            return "".join(_CYR_TO_LAT.get(ch, ch) for ch in word)
        if unique_cyr > 0 and unique_lat == 0 and all_lat_are_lookalikes:
            return "".join(_LAT_TO_CYR.get(ch, ch) for ch in word)
        if unique_cyr == 0 and unique_lat == 0:
            if n_lat > n_cyr and n_lat >= 2 and all_cyr_are_lookalikes:
                return "".join(_CYR_TO_LAT.get(ch, ch) for ch in word)
            if n_cyr > n_lat and n_cyr >= 2 and all_lat_are_lookalikes:
                return "".join(_LAT_TO_CYR.get(ch, ch) for ch in word)
        return word

    return _HOMOGLYPH_SPAN_RE.sub(_fix_word, text)


def _has_unique_cyrillic(text: str) -> bool:
    return any(_CYRILLIC_CHAR_RE.match(ch) and ch not in _CYR_TO_LAT for ch in text)


def _has_unique_latin(text: str) -> bool:
    return any(_LATIN_CHAR_RE.match(ch) and ch not in _LAT_TO_CYR for ch in text)


def _count_unique_cyrillic(text: str) -> int:
    return sum(1 for ch in text if _CYRILLIC_CHAR_RE.match(ch) and ch not in _CYR_TO_LAT)


def _count_unique_latin(text: str) -> int:
    return sum(1 for ch in text if _LATIN_CHAR_RE.match(ch) and ch not in _LAT_TO_CYR)


def _count_latin_diacritics(text: str) -> int:
    return sum(1 for ch in text if _LATIN_DIACRITIC_RE.match(ch))


def _contains_digit_inside_letters(token: str) -> bool:
    for i in range(1, len(token) - 1):
        if token[i].isdigit() and token[i - 1].isalpha() and token[i + 1].isalpha():
            return True
    return False


def _has_corrupted_latin_token(text: str) -> bool:
    if not text:
        return False
    for tok in text.split():
        has_lat = bool(_LATIN_CHAR_RE.search(tok))
        has_greek = bool(_GREEK_CHAR_RE.search(tok))
        if (has_lat and has_greek) or _contains_digit_inside_letters(tok):
            return True
    return False


def _has_uppercase_bracketed_il_cluster(token: str) -> bool:
    """Виявляє змішаний кластер вертикальних штрихів (`Il`/`Ill`/`IIl`/`lIl`) між великими літерами (напр. `CIllA`)."""
    i = 1
    n = len(token)
    while i + 2 < n:
        if token[i] not in ("I", "l"):
            i += 1
            continue
        end = i
        has_upper_i = False
        has_lower_l = False
        while end < n and token[end] in ("I", "l"):
            if token[end] == "I":
                has_upper_i = True
            else:
                has_lower_l = True
            end += 1
        if has_upper_i and has_lower_l and (end - i) >= 2 and token[i - 1].isupper() and end < n and token[end].isupper():
            return True
        i = end
    return False


def _looks_like_latinized_cyrillic(token: str) -> bool:
    if not token or len(token) < 4:
        return False
    if _has_uppercase_bracketed_il_cluster(token):
        return True
    mapped = "".join(_CYR_TO_LAT.get(ch, ch) for ch in token).lower()
    mapped = mapped.replace("к", "k").replace("н", "h").replace("т", "t").replace("м", "m")
    if _contains_digit_inside_letters(mapped) and ("bka" in mapped or "ck" in mapped):
        return True
    return "cbk" in mapped or "hcbk" in mapped or mapped.endswith(("bka", "bko"))


def _trim_outer_punct(token: str) -> str:
    return token.strip(",.;:!?\"'«»()[]-–—")


def _contains_latinized_cyrillic_token(text: str) -> bool:
    return any(_looks_like_latinized_cyrillic(_trim_outer_punct(tok)) for tok in text.split())


def is_predominantly_latin_with_stray_cyrillic(text: str) -> bool:
    """Виявляє переважно латинський рядок із 1–2 випадковими кириличними літерами (напр. `Ctrl + Alt + т`)."""
    latin_count = 0
    unique_latin_count = 0
    cyr_count = 0
    for ch in text:
        if _LATIN_CHAR_RE.match(ch):
            latin_count += 1
            if ch not in _LAT_TO_CYR:
                unique_latin_count += 1
        elif _CYRILLIC_CHAR_RE.match(ch):
            cyr_count += 1
    return latin_count >= 3 and unique_latin_count >= 2 and 1 <= cyr_count <= 2 and (cyr_count * 3) < latin_count


def reverse_visual_rtl_to_logical(text: str) -> str:
    """Конвертує візуальний LTR-вивід RTL-моделі (арабська) у логічний порядок Unicode з дзеркаленням дужок."""
    if not text or not _ARABIC_CHAR_RE.search(text):
        return text
    reversed_text = text[::-1].translate(_RTL_BRACKET_MAP)
    return _EMBEDDED_LTR_RUN_RE.sub(lambda m: m.group(0)[::-1], reversed_text)


def normalize_ellipsis_artifacts(text: str) -> str:
    """Нормалізує CTC-артефакти трикрапки (`.…`, `….`, `....`, кінцеве `..`) до охайного `...`."""
    if not text:
        return text
    res = text
    if "\u2026" in res:
        res = _MIXED_ELLIPSIS_RE.sub("...", res)
        if not _CJK_CHAR_RE.search(res):
            res = res.replace("\u2026", "...")
    if "...." in res:
        res = _FOUR_DOT_ELLIPSIS_RE.sub("...", res)
    if res.endswith("..") and not res.endswith("..."):
        res = _TRAILING_TWO_DOT_RE.sub("...", res)
    return res


def repair_standalone_cyrillic_connectors(text: str, *, page_has_ukrainian: bool = False) -> str:
    """
    Виправляє поодинокі латинські `'y'` / `'i'` між кириличними чи числовими токенами на `'у'` / `'і'`,
    коли поруч немає латинських слів або математичних операторів (`=`, `+`, `*`, `<`, `>`).
    На сторінках з українським контекстом також відновлює окреме `'i'` між двома власними назвами
    (напр. `VladiSLAVE i Sygest - Sub` -> `VladiSLAVE і Sygest - Sub`).
    """
    line_has_unique_cyr = _has_unique_cyrillic(text)
    if not text or (not line_has_unique_cyr and not page_has_ukrainian):
        return text
    if any(op in text for op in ("=", "+", "*", "<", ">")):
        return text

    matches = list(re.finditer(r"\S+", text))
    if len(matches) < 2:
        return text

    reps: List[Tuple[int, int, str]] = []
    for i, m in enumerate(matches):
        tok = m.group(0)
        if tok not in ("y", "i"):
            continue
        if not line_has_unique_cyr:
            if tok == "i" and i > 0 and i + 1 < len(matches):
                prev_tok_u = matches[i - 1].group(0)
                next_tok_u = matches[i + 1].group(0)
                if len(prev_tok_u) >= 2 and len(next_tok_u) >= 2 and prev_tok_u[0].isupper() and next_tok_u[0].isupper():
                    reps.append((m.start(), m.end(), "і"))
            continue
        prev_tok = matches[i - 1].group(0) if i > 0 else None
        next_tok = matches[i + 1].group(0) if i + 1 < len(matches) else None
        prev_has_lat = prev_tok is not None and _has_unique_latin(prev_tok)
        next_has_lat = next_tok is not None and _has_unique_latin(next_tok)
        neighbor_has_cyr = (prev_tok is not None and _has_unique_cyrillic(prev_tok)) or (
            next_tok is not None and _has_unique_cyrillic(next_tok)
        )
        if neighbor_has_cyr and not prev_has_lat and not next_has_lat:
            reps.append((m.start(), m.end(), "у" if tok == "y" else "і"))

    if not reps:
        return text
    out = text
    for s_pos, e_pos, val in reversed(reps):
        out = out[:s_pos] + val + out[e_pos:]
    return out


def _extract_refined_latin_word(lat_w: str, orig_w: str) -> str:
    """Виділяє чисте латинське слово з результату `latin` моделі без сусідніх дужок, лапок і пробілів."""
    tokens = [
        m.group(0)
        for m in _WORD_SPAN_RE.finditer(str(lat_w or "").strip())
        if not _CYRILLIC_CHAR_RE.search(m.group(0))
    ]
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    orig_norm = "".join(_CYR_TO_LAT.get(ch, ch) for ch in orig_w).casefold()
    best_tok = ""
    best_score = (-1.0, -10**6)
    for tok in tokens:
        ratio = SequenceMatcher(None, orig_norm, tok.casefold()).ratio()
        score = (ratio, -abs(len(tok) - len(orig_w)))
        if score > best_score:
            best_score = score
            best_tok = tok
    return best_tok if best_score[0] >= 0.45 else ""


def _align_refined_latin_replacement(orig_w: str, clean_lat: str) -> str:
    """Зберігає кириличний префікс/суфікс через пробіл, якщо `eslav` злив прийменник із латинським словом."""
    if not orig_w or not clean_lat or len(clean_lat) >= len(orig_w):
        return clean_lat

    orig_norm = "".join(_CYR_TO_LAT.get(ch, ch) for ch in orig_w)
    lat_cf = clean_lat.casefold()
    best_res: Optional[Tuple[Tuple[float, int], str]] = None

    for k in range(1, len(orig_w)):
        prefix = orig_w[:k]
        if any(_CYRILLIC_CHAR_RE.match(ch) and ch not in _CYR_TO_LAT for ch in prefix) and not any(
            _LATIN_CHAR_RE.match(ch) and ch not in _LAT_TO_CYR for ch in prefix
        ):
            rest_norm = orig_norm[k:]
            len_diff = abs(len(rest_norm) - len(clean_lat))
            if rest_norm and len_diff <= 1:
                ratio = SequenceMatcher(None, rest_norm.casefold(), lat_cf).ratio()
                if ratio >= 0.80:
                    cyr_prefix = "".join(_LAT_TO_CYR.get(ch, ch) for ch in prefix)
                    score = (ratio, -len_diff)
                    if best_res is None or score > best_res[0]:
                        best_res = (score, f"{cyr_prefix} {clean_lat}")

        suffix = orig_w[k:]
        if any(_CYRILLIC_CHAR_RE.match(ch) and ch not in _CYR_TO_LAT for ch in suffix) and not any(
            _LATIN_CHAR_RE.match(ch) and ch not in _LAT_TO_CYR for ch in suffix
        ):
            head_norm = orig_norm[:k]
            len_diff = abs(len(head_norm) - len(clean_lat))
            if head_norm and len_diff <= 1:
                ratio = SequenceMatcher(None, head_norm.casefold(), lat_cf).ratio()
                if ratio >= 0.80:
                    cyr_suffix = "".join(_LAT_TO_CYR.get(ch, ch) for ch in suffix)
                    score = (ratio, -len_diff)
                    if best_res is None or score > best_res[0]:
                        best_res = (score, f"{clean_lat} {cyr_suffix}")

    return best_res[1] if best_res is not None else clean_lat


def _extract_refined_path_token(lat_w: str, orig_tok: str) -> str:
    """Виділяє уточнений шлях або код-токен із результату `latin` моделі."""
    raw = str(lat_w or "").strip()
    if not raw:
        return ""
    raw = re.sub(r":\s+([\\/])", r":\1", raw)
    orig_norm = "".join(_CYR_TO_LAT.get(ch, ch) for ch in orig_tok).casefold()
    best_tok = ""
    best_score = (-1.0, -10**6)
    for part in raw.split():
        cand = part
        while cand and cand[0] in ",.;!?" and not orig_tok.startswith(cand[0]):
            cand = cand[1:]
        while cand and cand[-1] in ",.;!?" and not orig_tok.endswith(cand[-1]):
            cand = cand[:-1]
        if not cand or _CYRILLIC_CHAR_RE.search(cand):
            continue
        if abs(len(cand) - len(orig_tok)) > max(2, len(orig_tok) // 4):
            continue
        ratio = SequenceMatcher(None, orig_norm, cand.casefold()).ratio()
        score = (ratio, -abs(len(cand) - len(orig_tok)))
        if score > best_score:
            best_score = score
            best_tok = cand
    return best_tok if best_score[0] >= 0.65 else ""


def _is_paren_glyph_mask(cc_mask: np.ndarray, ch_paren: str) -> bool:
    """Перевіряє, чи має бінарна компонента дугоподібну геометрію дужки `(` або `)`."""
    h, w = cc_mask.shape
    if h < 6 or w < 3:
        return False
    q = max(1, h // 5)
    mid_s = max(0, h // 2 - max(1, h // 6))
    mid_e = min(h, h // 2 + max(1, h // 6) + 1)
    top_xs = np.where(cc_mask[:q, :])[1]
    mid_xs = np.where(cc_mask[mid_s:mid_e, :])[1]
    bot_xs = np.where(cc_mask[h - q :, :])[1]
    if len(top_xs) == 0 or len(mid_xs) == 0 or len(bot_xs) == 0:
        return False
    top_x = float(top_xs.mean())
    mid_x = float(mid_xs.mean())
    bot_x = float(bot_xs.mean())
    if ch_paren == "(":
        if not ((top_x - mid_x) >= 0.65 and (bot_x - mid_x) >= 0.65):
            return False
        return float(cc_mask[mid_s:mid_e, max(1, w // 2) :].mean()) < 0.28
    if not ((mid_x - top_x) >= 0.65 and (mid_x - bot_x) >= 0.65):
        return False
    return float(cc_mask[mid_s:mid_e, : max(1, w - w // 2)].mean()) < 0.28


def _find_merged_paren_replacements(
    crop: np.ndarray,
    txt: str,
    spans: Sequence[Tuple[int, int]],
    active_seq_len: float,
) -> List[Tuple[int, int, str]]:
    """
    Виявляє подвійні/потрійні дужки `((` / `))`, злиті CTC-декодером у менше символів,
    підраховуючи узгоджені за висотою/шириною дугоподібні компоненти в інтервалі span.
    """
    if not txt or ("(" not in txt and ")" not in txt) or len(spans) != len(txt):
        return []
    if crop is None or crop.ndim < 2 or crop.shape[0] < 6 or crop.shape[1] < 8:
        return []

    ch, cw = crop.shape[:2]
    gray = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    bg = float(np.median(np.concatenate([gray[0, :], gray[-1, :]])))
    fg = np.abs(gray - bg)
    fmax = max(1.0, float(np.percentile(fg, 98)))
    if fmax < 15.0:
        return []

    fg_bin = fg > (0.34 * fmax)
    act_rows = np.where(fg_bin.sum(axis=1) > 0)[0]
    if len(act_rows) == 0:
        return []
    y0, y1 = int(act_rows[0]), int(act_rows[-1]) + 1
    band_h = max(4, y1 - y0)
    px_per_t = float(cw) / max(1.0, float(active_seq_len))

    from scipy import ndimage

    reps: List[Tuple[int, int, str]] = []
    i = 0
    while i < len(txt):
        c = txt[i]
        if c not in ("(", ")"):
            i += 1
            continue
        j = i + 1
        while j < len(txt) and txt[j] == c:
            j += 1
        count_ctc = j - i
        ts = spans[i][0]
        te = spans[j - 1][1]
        span_len = te - ts
        if span_len < max(3, 2 * count_ctc + 1):
            i = j
            continue

        prev_te = spans[i - 1][1] if i > 0 else 0
        next_ts = spans[j][0] if j < len(txt) else active_seq_len
        has_left_neighbor = i > 0 and txt[i - 1] != " "
        has_right_neighbor = j < len(txt) and txt[j] != " "
        pad_px = max(2, int(round(band_h * 0.25)))
        left_px = max(0, int(round(ts * px_per_t)) - pad_px)
        right_px = min(cw, int(round(te * px_per_t)) + pad_px)
        if has_left_neighbor:
            mid_l = int(round(((prev_te + ts) * 0.5) * px_per_t))
            left_px = max(left_px, mid_l - 1)
        if has_right_neighbor:
            mid_r = int(round(((te + next_ts) * 0.5) * px_per_t))
            right_px = min(right_px, mid_r + 2)
        if right_px - left_px < 4:
            i = j
            continue

        sub = fg_bin[y0:y1, left_px:right_px]
        labeled, n_cc = ndimage.label(sub, structure=np.ones((3, 3), dtype=np.int8))
        cand_ccs: List[Tuple[int, int]] = []
        sub_w = sub.shape[1]
        for cid in range(1, n_cc + 1):
            ys, xs = np.where(labeled == cid)
            x_min, x_max = int(xs.min()), int(xs.max())
            y_min, y_max = int(ys.min()), int(ys.max())
            cc_h = y_max - y_min + 1
            cc_w = x_max - x_min + 1
            if cc_h < max(6, int(round(band_h * 0.62))):
                continue
            if has_left_neighbor and x_min == 0 and cc_w <= 2:
                continue
            if has_right_neighbor and x_max == sub_w - 1 and cc_w <= 2:
                continue
            mask = labeled[y_min : y_max + 1, x_min : x_max + 1] == cid
            if _is_paren_glyph_mask(mask, c):
                cand_ccs.append((cc_h, cc_w))

        if len(cand_ccs) > count_ctc:
            max_h = max(cc[0] for cc in cand_ccs)
            ref_ws = sorted(cc[1] for cc in cand_ccs if cc[0] >= max_h - 3)
            med_w = ref_ws[len(ref_ws) // 2] if ref_ws else 4
            consistent = [
                cc
                for cc in cand_ccs
                if cc[0] >= max_h - max(3, int(round(max_h * 0.15)))
                and abs(cc[1] - med_w) <= max(2, int(round(med_w * 0.45)))
            ]
            if len(consistent) > count_ctc:
                valid_count = min(count_ctc + 2, len(consistent))
                reps.append((i, j, c * valid_count))
        i = j
    return reps


def _find_zero_to_o_replacements(
    crop: np.ndarray,
    txt: str,
    spans: Sequence[Tuple[int, int]],
    active_seq_len: float,
) -> List[Tuple[int, int, str]]:
    """
    Виправляє `0` на `O`/`О`, коли символ за геометрією є круглим і порожнім всередині,
    а не вузьким овалом чи перекресленим нулем `0`.
    """
    if not txt or "0" not in txt or len(spans) != len(txt):
        return []
    if crop is None or crop.ndim < 2 or crop.shape[0] < 6 or crop.shape[1] < 8:
        return []

    has_lat = bool(_LATIN_CHAR_RE.search(txt))
    has_cyr = bool(_CYRILLIC_CHAR_RE.search(txt))
    if not has_lat and not has_cyr:
        return []

    ch, cw = crop.shape[:2]
    gray = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    bg = float(np.median(np.concatenate([gray[0, :], gray[-1, :]])))
    fg = np.abs(gray - bg)
    fmax = max(1.0, float(np.percentile(fg, 98)))
    if fmax < 15.0:
        return []

    from scipy import ndimage

    fg_bin = fg > (0.42 * fmax)
    labeled, n_cc = ndimage.label(fg_bin, structure=np.ones((3, 3), dtype=np.int8))
    if n_cc <= 0:
        return []

    cc_info: List[Tuple[int, float, int, int, int, int, int, int]] = []
    min_h = max(6, int(ch * 0.35))
    for cid in range(1, n_cc + 1):
        ys, xs = np.where(labeled == cid)
        y0, y1 = int(ys.min()), int(ys.max())
        x0, x1 = int(xs.min()), int(xs.max())
        h = y1 - y0 + 1
        w = x1 - x0 + 1
        if h < min_h or w < 4:
            continue
        cc_info.append((cid, 0.5 * float(x0 + x1), y0, y1, x0, x1, w, h))
    if not cc_info:
        return []

    px_per_t = float(cw) / max(1.0, float(active_seq_len))
    max_dist = max(8.0, float(ch) * 0.55)
    reps: List[Tuple[int, int, str]] = []

    for i, c in enumerate(txt):
        if c != "0":
            continue
        prev_ch = txt[i - 1] if i > 0 else ""
        next_ch = txt[i + 1] if i + 1 < len(txt) else ""
        if prev_ch.isdigit() or next_ch.isdigit() or next_ch == "%":
            continue
        if prev_ch in (".", ",", ":", "$", "€", "£", "₴") or next_ch in (".", ","):
            continue
        if txt[:i].rstrip().endswith(("=", "<", ">", "≈", "±")):
            continue

        ts, te = spans[i]
        cx = ((ts + te) * 0.5) * px_per_t
        best: Optional[Tuple[int, float, int, int, int, int, int, int]] = None
        best_dist = 10**9
        for info in cc_info:
            dist = abs(info[1] - cx)
            if dist < best_dist and dist <= max_dist:
                best_dist = dist
                best = info
        if best is None:
            continue

        cid, _xm, y0, y1, x0, x1, w, h = best
        ar = float(w) / max(1.0, float(h))
        if not (0.835 <= ar <= 1.25):
            continue

        mask = labeled[y0 : y1 + 1, x0 : x1 + 1] == cid
        hole = ndimage.binary_fill_holes(mask) & (~mask)
        hole_px = int(hole.sum())
        if hole_px < max(4, int(w * h * 0.08)):
            continue
        hys, hxs = np.where(hole)
        hole_ar = float(hxs.max() - hxs.min() + 1) / max(1.0, float(hys.max() - hys.min() + 1))
        if hole_ar < 0.42:
            continue

        cy0, cy1 = max(0, h // 2 - max(1, h // 8)), min(h, h // 2 + max(1, h // 8) + 1)
        cx0, cx1 = max(0, w // 2 - max(1, w // 8)), min(w, w // 2 + max(1, w // 8) + 1)
        if float(fg_bin[y0 + cy0 : y0 + cy1, x0 + cx0 : x0 + cx1].mean()) >= 0.15:
            continue

        tok_s = i
        while tok_s > 0 and not txt[tok_s - 1].isspace():
            tok_s -= 1
        tok_e = i + 1
        while tok_e < len(txt) and not txt[tok_e].isspace():
            tok_e += 1
        tok = txt[tok_s:tok_e]
        if _LATIN_CHAR_RE.search(tok):
            rep_ch = "O"
        elif _CYRILLIC_CHAR_RE.search(tok):
            rep_ch = "О"
        elif has_lat and not has_cyr:
            rep_ch = "O"
        else:
            rep_ch = "О" if has_cyr else "O"
        reps.append((i, i + 1, rep_ch))

    return reps


def _find_hotkey_case_replacements(
    crop: np.ndarray,
    txt: str,
    spans: Sequence[Tuple[int, int]],
    active_seq_len: float,
) -> List[Tuple[int, int, str]]:
    """
    Виправляє регістр літер у гарячих клавішах (напр. `Win + s` -> `Win + S`),
    перевіряючи фактичну висоту гліфа, вирівнювання по верхній лінії та відсутність виносу вниз.
    """
    if not txt or "+" not in txt or len(spans) != len(txt):
        return []
    if crop is None or crop.ndim < 2 or crop.shape[0] < 6 or crop.shape[1] < 8:
        return []

    matches = list(_HOTKEY_LOWER_KEY_RE.finditer(txt))
    if not matches:
        return []

    ch, cw = crop.shape[:2]
    gray = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    bg = float(np.median(np.concatenate([gray[0, :], gray[-1, :]])))
    fg = np.abs(gray - bg)
    fmax = max(1.0, float(np.percentile(fg, 98)))
    if fmax < 15.0:
        return []

    from scipy import ndimage

    fg_bin = fg > (0.35 * fmax)
    labeled, n_cc = ndimage.label(fg_bin, structure=np.ones((3, 3), dtype=np.int8))
    if n_cc <= 0:
        return []

    min_h = max(5, int(ch * 0.25))
    cc_info: List[Tuple[float, int, int, int]] = []  # (center_x, y0, y1, height)
    for sl in ndimage.find_objects(labeled):
        if sl is None:
            continue
        ys, xs = sl
        h_cc = ys.stop - ys.start
        w_cc = xs.stop - xs.start
        if h_cc >= min_h and w_cc >= 2:
            cc_info.append((0.5 * float(xs.start + xs.stop - 1), int(ys.start), int(ys.stop - 1), int(h_cc)))
    if not cc_info:
        return []

    px_per_t = float(cw) / max(1.0, float(active_seq_len))
    max_dist = max(8.0, float(ch) * 0.60)

    def _find_nearest(char_idx: int) -> Optional[Tuple[float, int, int, int]]:
        ts, te = spans[char_idx]
        cx = ((ts + te) * 0.5) * px_per_t
        best: Optional[Tuple[float, int, int, int]] = None
        best_dist = float("inf")
        for info in cc_info:
            dist = abs(info[0] - cx)
            if dist < best_dist and dist <= max_dist:
                best_dist = dist
                best = info
        return best

    reps: List[Tuple[int, int, str]] = []
    for m in matches:
        key_idx = m.start("key")
        cap_hs: List[int] = []
        cap_y0s: List[int] = []
        cap_y1s: List[int] = []
        for c_idx in range(m.start(), key_idx):
            c = txt[c_idx]
            if not ("A" <= c <= "Z"):
                continue
            cc = _find_nearest(c_idx)
            if cc is not None:
                cap_hs.append(cc[3])
                cap_y0s.append(cc[1])
                cap_y1s.append(cc[2])
        if not cap_hs:
            continue
        cap_hs.sort()
        cap_y0s.sort()
        cap_y1s.sort()
        cap_h = float(cap_hs[len(cap_hs) // 2])
        cap_top = float(cap_y0s[len(cap_y0s) // 2])
        cap_bot = float(cap_y1s[len(cap_y1s) // 2])
        if cap_h < 6.0:
            continue
        key_cc = _find_nearest(key_idx)
        if key_cc is None:
            continue
        _, ky0, ky1, kh = key_cc
        aligned_top = float(ky0) <= cap_top + max(1.5, cap_h * 0.14)
        no_descender = float(ky1) <= cap_bot + max(1.5, cap_h * 0.15)
        if float(kh) >= cap_h * 0.85 and aligned_top and no_descender:
            reps.append((key_idx, key_idx + 1, txt[key_idx].upper()))
    return reps


def _count_narrow_stem_rows(
    mask: np.ndarray,
    dot_cx: int,
    y0: int,
    y1: int,
    max_stem_w: int,
) -> int:
    ok = 0
    w = int(mask.shape[1])
    offsets = (0, -1, 1, -2, 2)
    for y in range(y0, y1):
        row = mask[y]
        seed = -1
        for off in offsets:
            px = dot_cx + off
            if 0 <= px < w and bool(row[px]):
                seed = px
                break
        if seed < 0:
            continue
        rl = seed
        while rl > 0 and bool(row[rl - 1]):
            rl -= 1
        rr = seed
        while rr + 1 < w and bool(row[rr + 1]):
            rr += 1
        if (rr - rl + 1) <= max_stem_w:
            ok += 1
    return ok


def _find_cyrillic_i_replacements(
    crop: np.ndarray,
    txt: str,
    spans: Sequence[Tuple[int, int]],
    active_seq_len: float,
) -> List[Tuple[int, int, str]]:
    """
    Виправляє плутанину кириличних `и`/`і` (`И`/`І`), аналізуючи локальний контраст,
    кількість горизонтальних штрихів у середній зоні гліфа та крапку над штрихом `і`.
    """
    if not txt or len(spans) != len(txt):
        return []
    if crop is None or crop.ndim < 2 or crop.shape[0] < 8 or crop.shape[1] < 8:
        return []
    if not any(ch in txt for ch in ("и", "і", "И", "І")):
        return []
    if int(crop.max()) - int(crop.min()) < 15:
        return []

    from scipy import ndimage

    ch, cw = crop.shape[:2]
    gray = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    if float(gray.max() - gray.min()) < 15.0:
        return []

    px_per_t = float(cw) / max(1.0, float(active_seq_len))
    pad_loc = max(24, ch * 2)
    min_main_h = max(5, int(ch * 0.25))
    max_dot_h = max(5, int(ch * 0.30))
    max_dot_w = max(6, int(ch * 0.34))
    struct = np.ones((3, 3), dtype=np.int8)

    reps: List[Tuple[int, int, str]] = []
    for i, c in enumerate(txt):
        if c not in ("и", "і", "И", "І"):
            continue

        ts, te = spans[i]
        cx = ((ts + te) * 0.5) * px_per_t
        prev_te = spans[i - 1][1] if i > 0 else 0
        next_ts = float(spans[i + 1][0]) if (i + 1) < len(txt) else float(active_seq_len)
        win_l = max(
            0,
            int(round(((prev_te + ts) * 0.5 if i > 0 else max(0.0, float(ts - 2))) * px_per_t)),
        )
        win_r = min(
            cw,
            int(round((((te + next_ts) * 0.5) if (i + 1) < len(txt) else min(float(active_seq_len), float(te + 2))) * px_per_t))
            + 1,
        )
        if win_r - win_l < 2:
            continue

        cx_int = int(round(cx))
        lx0 = max(0, cx_int - pad_loc)
        lx1 = min(cw, cx_int + pad_loc + 1)
        loc_w = lx1 - lx0
        local_cx = cx_int - lx0
        word_l = max(0, local_cx - max(10, ch))
        word_r = min(loc_w, local_cx + max(10, ch) + 1)
        if loc_w <= 0 or word_r <= word_l:
            continue

        band_gray = gray[:, lx0:lx1]
        bg = float(np.median(np.concatenate([band_gray[0, :], band_gray[-1, :]])))
        loc_abs = np.abs(band_gray - bg)
        fmax = float(np.percentile(loc_abs[:, word_l:word_r], 98))
        if fmax < 15.0:
            continue

        loc_mask = loc_abs > (0.32 * fmax)
        loc_labels, n_cc = ndimage.label(loc_mask, structure=struct)
        if n_cc <= 0:
            continue

        main_ccs: List[Tuple[int, int, int, int, int, int, int, float]] = []
        dot_ccs: List[Tuple[int, int, int, int, int, int, int, float]] = []
        for cid, sl in enumerate(ndimage.find_objects(loc_labels), start=1):
            if sl is None:
                continue
            ys, xs = sl
            x0, x1 = int(xs.start), int(xs.stop - 1)
            y0, y1 = int(ys.start), int(ys.stop - 1)
            cc_w = x1 - x0 + 1
            cc_h = y1 - y0 + 1
            info = (cid, x0, x1, y0, y1, cc_w, cc_h, 0.5 * (x0 + x1))
            if cc_h >= min_main_h:
                main_ccs.append(info)
            elif 1 <= cc_h <= max_dot_h and 1 <= cc_w <= max_dot_w:
                dot_ccs.append(info)

        if not main_ccs:
            continue

        hs = sorted(cc[6] for cc in main_ccs)
        med_h = float(hs[len(hs) // 2])
        if med_h < 6.0:
            continue
        y0s = sorted(cc[3] for cc in main_ccs)
        y1s = sorted(cc[4] for cc in main_ccs)
        med_y0 = float(y0s[len(y0s) // 2])
        med_y1 = float(y1s[len(y1s) // 2])
        cx_loc = cx - float(lx0)
        win_l_loc = win_l - lx0
        win_r_loc = win_r - lx0

        best: Optional[Tuple[int, int, int, int, int, int, int, float]] = None
        best_dist = float("inf")
        max_dist = max(6.0, med_h * 0.65)
        for cc in main_ccs:
            _cid, x0, x1, _y0, _y1, _cw_cc, _ch_cc, center_x = cc
            dist = abs(center_x - cx_loc) * 0.25 if (x0 - 1 <= cx_loc <= x1 + 1) else abs(center_x - cx_loc)
            if dist < best_dist and dist <= max_dist:
                best_dist = dist
                best = cc

        dot_search_r = max(4.0, med_h * 0.45)
        near_dots = [
            d
            for d in dot_ccs
            if d[1] <= cx_loc + dot_search_r
            and d[2] >= cx_loc - dot_search_r
            and float(d[4]) < med_y0 + 1.5
            and (med_y0 - float(d[4])) <= max(5.0, med_h * 0.70)
        ]
        single_dot_above = (
            len(near_dots) == 1
            and near_dots[0][5] <= max(4, int(round(med_h * 0.45)))
            and near_dots[0][6] <= max(4, int(round(med_h * 0.42)))
        )

        by0 = best[3] if best is not None else int(round(med_y0))
        by1 = best[4] if best is not None else int(round(med_y1))
        bh = best[6] if best is not None else max(6, by1 - by0 + 1)
        mid_y0 = by0 + max(1, int(bh * 0.28))
        mid_y1 = min(ch, by0 + max(2, int(bh * 0.72)))
        if mid_y1 <= mid_y0:
            continue

        def _component_row_runs(
            cc_info: Tuple[int, int, int, int, int, int, int, float],
            labels: np.ndarray = loc_labels,
            y0_mid: int = mid_y0,
            y1_mid: int = mid_y1,
        ) -> Tuple[int, List[int]]:
            cid_b, bx0_c, bx1_c = cc_info[0], cc_info[1], cc_info[2]
            seg = labels[y0_mid:y1_mid, bx0_c : bx1_c + 1] == cid_b
            if seg.size == 0:
                return 0, []
            padded_seg = np.pad(seg, ((0, 0), (1, 0)), constant_values=False)
            runs = [int(v) for v in (seg & (~padded_seg[:, :-1])).sum(axis=1)]
            if not runs:
                return 0, runs
            s_runs = sorted(runs)
            return s_runs[len(s_runs) // 2], runs

        if c == "и":
            if best is not None and best[1] >= win_l_loc - 2 and best[2] <= win_r_loc + 2:
                med_runs, _ = _component_row_runs(best)
                if (
                    best[5] <= max(5, int(round(best[6] * 0.56)))
                    and med_runs == 1
                    and (single_dot_above or float(best[5]) <= float(best[6]) * 0.38)
                ):
                    reps.append((i, i + 1, "і"))
                    continue
            if single_dot_above:
                dot_cx_loc = int(round(near_dots[0][7]))
                max_stem_w = max(4, int(round(med_h * 0.45)))
                stem_total_rows = mid_y1 - mid_y0
                stem_rows_ok = _count_narrow_stem_rows(loc_mask, dot_cx_loc, mid_y0, mid_y1, max_stem_w)
                if stem_rows_ok >= max(2, int(stem_total_rows * 0.65)):
                    reps.append((i, i + 1, "і"))
        elif c == "И":
            if best is not None and best[1] >= win_l_loc - 2 and best[2] <= win_r_loc + 2 and not near_dots:
                med_runs, _ = _component_row_runs(best)
                if best[5] <= max(5, int(round(best[6] * 0.42))) and med_runs == 1:
                    reps.append((i, i + 1, "І"))
        elif best is not None and not near_dots and best[1] >= win_l_loc - 1 and best[2] <= win_r_loc + 1:
            bx0_c, bx1_c, by0_c, by1_c, bw_c, bh_c = best[1], best[2], best[3], best[4], best[5], best[6]
            left_clear = bx0_c == 0 or not bool(np.any(loc_mask[by0_c : by1_c + 1, bx0_c - 1]))
            right_clear = (bx1_c + 1) >= loc_w or not bool(np.any(loc_mask[by0_c : by1_c + 1, bx1_c + 1]))
            if not left_clear or not right_clear:
                continue
            _, row_runs = _component_row_runs(best)
            two_stem_rows = sum(1 for r in row_runs if r == 2)
            min_w_ratio = 0.72 if c == "і" else 0.65
            if (
                bw_c >= max(7, int(round(bh_c * min_w_ratio)))
                and two_stem_rows >= max(2, int(len(row_runs) * 0.50))
                and (c == "І" or float(by0_c) >= med_y0 - 1.5)
            ):
                reps.append((i, i + 1, "и" if c == "і" else "И"))

    return reps


def _try_clean_enclosing_frame(crop: np.ndarray) -> Optional[np.ndarray]:
    """
    Виявляє й обрізає суцільну декоративну рамку навколо UI-виноски або поля введення,
    заливаючи поля кольором внутрішнього фону.
    """
    if crop is None or crop.ndim != 3:
        return None
    h, w = crop.shape[:2]
    if w < 16 or h < 10 or (int(crop.max()) - int(crop.min())) < 24:
        return None

    y_band_start = max(2, h // 5)
    y_band_end = min(h - 3, h - 1 - (h // 5))
    if y_band_end < y_band_start or w <= 7:
        return None

    lum = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    bg_lum = float(np.median(lum[y_band_start : y_band_end + 1, 3 : w - 3]))

    def _row_border_fraction(y: int) -> float:
        seg = lum[y, 2 : w - 2]
        if seg.size == 0:
            return 0.0
        return float(np.count_nonzero(np.abs(seg - bg_lum) >= 28.0)) / float(max(1, w - 4))

    max_h_border = min(3, h // 4)
    y0 = 0
    for y in range(0, max_h_border + 1):
        if _row_border_fraction(y) >= 0.65:
            y0 = y + 1

    y1 = h
    for y in range(h - 1, max(0, h - 1 - max_h_border) - 1, -1):
        if _row_border_fraction(y) >= 0.65:
            y1 = y

    if y0 == 0 and y1 == h:
        return None

    def _vertical_interior_fraction(x: int) -> float:
        if y1 <= y0:
            return 0.0
        seg = lum[y0:y1, x]
        return float(np.count_nonzero(np.abs(seg - bg_lum) >= 28.0)) / float(max(1, y1 - y0))

    max_w_border = min(3, w // 10)
    x0 = 0
    for x in range(0, max_w_border + 1):
        if _vertical_interior_fraction(x) >= 0.45:
            x0 = x + 1

    x1 = w
    for x in range(w - 1, max(0, w - 1 - max_w_border) - 1, -1):
        if _vertical_interior_fraction(x) >= 0.45:
            x1 = x

    in_h = y1 - y0
    in_w = x1 - x0
    if in_h < 8 or in_w < 8:
        return None

    fill_bgr = crop[y0, (x0 + x1) // 2]
    cleaned = np.empty((in_h + 6, in_w + 8, 3), dtype=np.uint8)
    cleaned[:, :] = fill_bgr
    cleaned[3 : 3 + in_h, 4 : 4 + in_w] = crop[y0:y1, x0:x1]
    return np.ascontiguousarray(cleaned)


def _analyze_single_glyph_shape(crop: np.ndarray) -> Tuple[bool, float, bool]:
    """Повертає `(ok, ink_aspect, has_enclosed_hole)` для одиночного символу/іконки."""
    if crop is None or crop.ndim < 2 or crop.shape[0] < 4 or crop.shape[1] < 4:
        return False, 0.0, False
    gray = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
    bg = float(np.median(np.concatenate([gray[0, :], gray[-1, :]])))
    fg = np.abs(gray - bg)
    fmax = float(np.percentile(fg, 98))
    if fmax < 15.0:
        return False, 0.0, False
    fg_bin = fg > (0.30 * fmax)
    ys, xs = np.where(fg_bin)
    if len(xs) == 0:
        return False, 0.0, False
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    ink_w = x1 - x0 + 1
    ink_h = y1 - y0 + 1
    if ink_w < 4 or ink_h < 4:
        return False, 0.0, False

    from scipy import ndimage

    sub = fg_bin[y0 : y1 + 1, x0 : x1 + 1]
    holes = ndimage.binary_fill_holes(sub) & (~sub)
    hole_px = int(holes.sum())
    has_hole = hole_px >= max(4, int(ink_w * ink_h * 0.06))
    return True, float(ink_w) / float(ink_h), has_hole


def _try_sample_foreground_color(crop: np.ndarray) -> Tuple[bool, Tuple[int, int, int]]:
    """Оцінює середній BGR-колір основного штриха в кропі."""
    if crop is None or crop.ndim != 3 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
        return False, (0, 0, 0)
    border = np.concatenate(
        [crop[0, :, :], crop[-1, :, :], crop[:, 0, :], crop[:, -1, :]],
        axis=0,
    )
    med = np.median(border, axis=0)
    diff = crop.astype(np.int32) - med.astype(np.int32).reshape(1, 1, 3)
    dist2 = np.sum(diff * diff, axis=2)
    max_dist2 = int(dist2.max())
    if max_dist2 < 900:
        return False, (0, 0, 0)
    mask = dist2 >= int(max_dist2 * 0.65)
    if not np.any(mask):
        return False, (0, 0, 0)
    fg_mean = crop[mask].mean(axis=0)
    return True, (int(round(fg_mean[0])), int(round(fg_mean[1])), int(round(fg_mean[2])))


_NON_ENCLOSED_CHARS = frozenset(
    "CEFGHIKLMNSTUVWXYZcfhijklmnrstuvwxyz12357"
    "ГЕЖЗИЙКЛМНПСТУХЦЧШЩЭІЇЄҐгежзийклмнпстухцчшщэіїєґ"
)


def _is_likely_small_square_icon(
    box: Any,
    crop: np.ndarray,
    txt: str,
    eslav_txt: str,
    conf: float,
    angle_deg: float,
    has_reliable_text: bool,
    median_reliable_h: float,
    page_has_greek: bool,
) -> bool:
    lb = getattr(box, "layout_box", None) or (box[0], box[1], box[2], box[3])
    box_w = float(max(1, lb[2] - lb[0]))
    box_h = float(max(1, lb[3] - lb[1]))
    max_icon_dim = max(48.0, median_reliable_h * 2.2)
    if not has_reliable_text or box_w > max_icon_dim or box_h > max_icon_dim:
        return False
    aspect = box_w / max(1.0, box_h)
    if not (0.60 <= aspect <= 1.65):
        return False
    trimmed = txt.strip()
    if not trimmed:
        return True
    if len(trimmed) != 1:
        return False
    c = trimmed[0]
    if c in ("©", "®", "℗", "°", "✓", "✔", "☑", "☐", "○", "◯", "◉", "◎", "Ø", "ø", "⊗", "⊘", "⊕", "⊙", "●"):
        return True
    if "\u2460" <= c <= "\u24ff":
        return True
    if not page_has_greek and c in ("Θ", "θ", "Φ", "φ", "Ο"):
        return True
    if c in ("0", "O", "o", "v", "V", "C", "c", "U", "u", "Q", "D") and (
        not eslav_txt.strip() or conf < 0.90 or abs(angle_deg) >= 8.0
    ):
        return True
    return False


def _is_visual_row_icon(
    raw_boxes: Sequence[Any],
    crops: Sequence[np.ndarray],
    texts: Sequence[str],
    confs: Sequence[float],
    index: int,
    has_reliable_text: bool,
    median_reliable_h: float,
) -> bool:
    if not has_reliable_text:
        return False
    trimmed = texts[index].strip()
    if len(trimmed) != 1:
        return False
    box = raw_boxes[index]
    lb = getattr(box, "layout_box", None) or (box[0], box[1], box[2], box[3])
    box_w = float(max(1, lb[2] - lb[0]))
    box_h = float(max(1, lb[3] - lb[1]))
    max_icon_dim = max(48.0, median_reliable_h * 2.2)
    if box_w > max_icon_dim or box_h > max_icon_dim:
        return False
    aspect = box_w / max(1.0, box_h)
    if not (0.60 <= aspect <= 1.65):
        return False

    ok, ink_aspect, has_hole = _analyze_single_glyph_shape(crops[index])
    if not ok:
        return False
    c = trimmed[0]
    if 0.84 <= ink_aspect <= 1.22 and has_hole and c in _NON_ENCLOSED_CHARS:
        return True

    max_neighbor_gap = max(32.0, box_h * 2.8)
    neighbor_idx = -1
    best_gap = float("inf")
    for j in range(len(raw_boxes)):
        if j == index or confs[j] < 0.85 or len(texts[j].strip()) < 4:
            continue
        ob = getattr(raw_boxes[j], "layout_box", None) or (raw_boxes[j][0], raw_boxes[j][1], raw_boxes[j][2], raw_boxes[j][3])
        overlap_v = min(lb[3], ob[3]) - max(lb[1], ob[1])
        min_h = max(1, min(lb[3] - lb[1], ob[3] - ob[1]))
        if overlap_v < min_h * 0.40:
            continue
        gap = float(ob[0] - lb[2])
        if 2.0 <= gap <= max_neighbor_gap and gap < best_gap:
            best_gap = gap
            neighbor_idx = j

    if neighbor_idx >= 0:
        if 0.60 <= ink_aspect <= 1.65 and not ("1" <= c <= "9"):
            ok1, fg1 = _try_sample_foreground_color(crops[index])
            ok2, fg2 = _try_sample_foreground_color(crops[neighbor_idx])
            if ok1 and ok2:
                dist = math.sqrt((fg1[0] - fg2[0]) ** 2 + (fg1[1] - fg2[1]) ** 2 + (fg1[2] - fg2[2]) ** 2)
                if dist >= 75.0:
                    return True
        if confs[index] < 0.88 and 0.84 <= ink_aspect <= 1.22 and not ("1" <= c <= "9"):
            return True

    # Правило D: ізольоване коло із хрестиком/зірочкою (`*`/`×`) без тексту поруч у тому самому рядку.
    if c in ("*", "×") and 0.75 <= aspect <= 1.45:
        has_close_row_text = False
        for j in range(len(raw_boxes)):
            if j == index or not texts[j].strip():
                continue
            ob = getattr(raw_boxes[j], "layout_box", None) or (raw_boxes[j][0], raw_boxes[j][1], raw_boxes[j][2], raw_boxes[j][3])
            overlap_v = min(lb[3], ob[3]) - max(lb[1], ob[1])
            min_h = max(1, min(lb[3] - lb[1], ob[3] - ob[1]))
            if overlap_v < min_h * 0.40:
                continue
            horiz_gap = max(ob[0] - lb[2], lb[0] - ob[2])
            if horiz_gap <= max_neighbor_gap:
                has_close_row_text = True
                break
        if not has_close_row_text:
            return True
    return False


_LOOP_NOISE_CHARS = frozenset("cCeEoOuUсСеЕоОوqn")


def _is_repeating_geometric_noise(
    text: str,
    score: float,
    is_rotated: bool,
    has_reliable_text: bool,
) -> bool:
    """
    Відфільтровує періодичні геометричні візерунки (наприклад, спіраль блокнота,
    розпізнану як `CCCCCCCCCCC`, `ecceceecee` або `JJJJJJJJJJ`).
    """
    if not has_reliable_text or not is_rotated:
        return False
    compact = re.sub(r"\s+", "", text)
    if len(compact) < 4 or any(ch.isdigit() for ch in compact):
        return False

    counts: Dict[str, int] = {}
    loop_chars = 0
    for ch in compact:
        counts[ch] = counts.get(ch, 0) + 1
        if ch in _LOOP_NOISE_CHARS:
            loop_chars += 1

    if len(counts) <= 2 and len(compact) >= 5 and score < 0.94:
        return True
    if score >= 0.85:
        return False

    top_two = sum(sorted(counts.values(), reverse=True)[:2])
    return (loop_chars * 4 >= len(compact) * 3) and (top_two * 4 >= len(compact) * 3)


def _is_cjk_or_fullwidth(ch: str) -> bool:
    return bool(_CJK_FULLWIDTH_RE.match(ch))


def _join_segments(parts: Sequence[str]) -> str:
    """З'єднує сегменти в рядок: без пробілу на межі CJK/повноширинних символів, інакше через пробіл."""
    out: List[str] = []
    for part in parts:
        if not part:
            continue
        if out:
            prev_ch = out[-1][-1]
            next_ch = part[0]
            if not prev_ch.isspace() and not next_ch.isspace() and not _is_cjk_or_fullwidth(prev_ch) and not _is_cjk_or_fullwidth(next_ch):
                out.append(" ")
        out.append(part)
    return "".join(out)


def _is_vertical_box(box: OcrLineBox) -> bool:
    bw = max(1, box.x2 - box.x1)
    bh = max(1, box.y2 - box.y1)
    text_len = len(box.text.strip())
    return bh >= bw * 1.5 and (text_len >= 2 or bh >= bw * 2.2)


def _is_vertical_layout(boxes: Sequence[OcrLineBox]) -> bool:
    vertical_chars = 0
    total_chars = 0
    for box in boxes:
        tlen = max(1, len(box.text.strip())) if box.text else 1
        total_chars += tlen
        if _is_vertical_box(box):
            vertical_chars += tlen
    return vertical_chars > 0 and vertical_chars * 2 >= total_chars


def _box_line_height(box: OcrLineBox, *, vertical: bool = False) -> float:
    if box.line_h > 0:
        return float(box.line_h)
    bw = max(1, box.x2 - box.x1)
    bh = max(1, box.y2 - box.y1)
    return float(min(bw, bh)) if vertical and bh >= bw * 1.5 else float(bh)


def _median_float(values: Sequence[float]) -> float:
    if not values:
        return 1.0
    s = sorted(values)
    mid = len(s) // 2
    return float(s[mid]) if len(s) % 2 == 1 else float(s[mid - 1] + s[mid]) * 0.5


def _sort_vertical_columns(boxes: Sequence[OcrLineBox]) -> List[List[OcrLineBox]]:
    """Групує вертикальні бокси у стовпці (зверху вниз, для CJK — справа наліво)."""
    right_to_left = any(_CJK_FULLWIDTH_RE.search(b.text or "") for b in boxes)
    median_w = _median_float([_box_line_height(b, vertical=True) for b in boxes])
    col_tol = max(6.0, median_w * 0.55)

    if right_to_left:
        ordered = sorted(boxes, key=lambda b: (-((b.x1 + b.x2) * 0.5), b.y1))
    else:
        ordered = sorted(boxes, key=lambda b: ((b.x1 + b.x2) * 0.5, b.y1))

    cols: List[List[OcrLineBox]] = []
    col_centers: List[float] = []
    for box in ordered:
        cx = (box.x1 + box.x2) * 0.5
        placed = False
        for i in range(len(cols) - 1, -1, -1):
            col_left = min(item.x1 for item in cols[i])
            col_right = max(item.x2 for item in cols[i])
            overlap_x = min(box.x2, col_right) - max(box.x1, col_left)
            min_w = min(col_right - col_left, box.x2 - box.x1)
            horiz_match = abs(cx - col_centers[i]) <= col_tol or (min_w > 0 and overlap_x >= min_w * 0.5)
            if horiz_match:
                has_y_overlap = any(
                    (min(box.y2, item.y2) - max(box.y1, item.y1))
                    > 0.35 * max(1, min(box.y2 - box.y1, item.y2 - item.y1))
                    for item in cols[i]
                )
                if has_y_overlap:
                    continue
                cols[i].append(box)
                col_centers[i] = sum((item.x1 + item.x2) * 0.5 for item in cols[i]) / len(cols[i])
                placed = True
                break
        if not placed:
            cols.append([box])
            col_centers.append(cx)

    paired = []
    for col, cx in zip(cols, col_centers):
        col.sort(key=lambda b: b.y1)
        paired.append((col, cx))
    paired.sort(key=lambda entry: -entry[1] if right_to_left else entry[1])
    return [entry[0] for entry in paired]


def _get_shared_tilt_angle_deg(boxes: Sequence[OcrLineBox]) -> Optional[float]:
    """Повертає спільний кут нахилу (5°..75°), якщо більшість блоків нахилені однаково."""
    tilts = [float(b.angle_deg) for b in boxes if 5.0 <= abs(float(b.angle_deg)) <= 75.0]
    if len(tilts) < 2 or len(tilts) * 2 < len(boxes):
        return None
    tilts.sort()
    med = tilts[len(tilts) // 2]
    if max(abs(a - med) for a in tilts) > 10.0:
        return None
    return med


def _starts_with_lowercase_letter(text: str) -> bool:
    for ch in text:
        if ch.isspace():
            continue
        return ch.islower()
    return False


def _get_normalized_horizontal_gap(
    py1: float,
    py2: float,
    ph: float,
    cy1: float,
    cy2: float,
    ch: float,
    lower_text: str,
    paragraph_height_ratio: float,
) -> float:
    ref_h = 0.5 * (ph + ch)
    if ref_h <= 0.0:
        return 0.0
    if ch < ph and (ph / max(1.0, ch)) < paragraph_height_ratio and _starts_with_lowercase_letter(lower_text):
        ref_h = ph
    center_gap = (0.5 * (cy1 + cy2) - 0.5 * (py1 + py2)) - ref_h
    return max(center_gap, 0.0) / ref_h


def sort_boxes_reading_order(boxes: Sequence[OcrLineBox]) -> List[List[OcrLineBox]]:
    """Групує прямокутники у візуальні рядки (або вертикальні стовпці для CJK `tategaki`) у порядку читання."""
    if not boxes:
        return []
    if _is_vertical_layout(boxes):
        return _sort_vertical_columns(boxes)

    heights = sorted(_box_line_height(b) for b in boxes)
    median_h = heights[len(heights) // 2]
    row_tol = max(6.0, median_h * 0.55)

    tilt_deg = _get_shared_tilt_angle_deg(boxes)
    if tilt_deg is not None:
        rad = math.radians(tilt_deg)
        cos_t = math.cos(rad)
        sin_t = math.sin(rad)

        def _reading_y(b: OcrLineBox) -> float:
            mx = 0.5 * (b.x1 + b.x2)
            my = 0.5 * (b.y1 + b.y2)
            return (-mx * sin_t) + (my * cos_t)

        def _reading_x(b: OcrLineBox) -> float:
            mx = 0.5 * (b.x1 + b.x2)
            my = 0.5 * (b.y1 + b.y2)
            return (mx * cos_t) + (my * sin_t)
    else:

        def _reading_y(b: OcrLineBox) -> float:
            return 0.5 * (b.y1 + b.y2)

        def _reading_x(b: OcrLineBox) -> float:
            return float(b.x1)

    ordered = sorted(boxes, key=lambda b: (_reading_y(b), _reading_x(b)))
    rows: List[List[OcrLineBox]] = []
    row_centers: List[float] = []
    for box in ordered:
        cy = _reading_y(box)
        placed = False
        for i in range(len(rows) - 1, -1, -1):
            row_top = min(item.y1 for item in rows[i])
            row_bot = max(item.y2 for item in rows[i])
            overlap_y = min(box.y2, row_bot) - max(box.y1, row_top)
            min_h = min(row_bot - row_top, box.y2 - box.y1)
            vert_match = abs(cy - row_centers[i]) <= row_tol or (
                tilt_deg is None and min_h > 0 and overlap_y >= min_h * 0.5
            )
            if vert_match:
                box_cx = 0.5 * (box.x1 + box.x2)
                has_x_overlap = any(
                    (min(box.x2, item.x2) - max(box.x1, item.x1))
                    > 0.35 * max(1, min(box.x2 - box.x1, item.x2 - item.x1))
                    and not (
                        (min(box.y2, item.y2) - max(box.y1, item.y1))
                        >= 0.65 * max(1, min(box.y2 - box.y1, item.y2 - item.y1))
                        and not (item.x1 <= box_cx <= item.x2)
                    )
                    for item in rows[i]
                )
                if has_x_overlap:
                    continue
                rows[i].append(box)
                row_centers[i] = sum(_reading_y(item) for item in rows[i]) / len(rows[i])
                placed = True
                break
        if not placed:
            rows.append([box])
            row_centers.append(cy)

    paired = []
    for row, cy in zip(rows, row_centers):
        row.sort(key=_reading_x)
        paired.append((row, cy))
    paired.sort(key=lambda entry: entry[1])
    return [entry[0] for entry in paired]


def _ends_with_cjk_paragraph_punct(text: str) -> bool:
    s = text.rstrip()
    return bool(s) and s[-1] in ("。", "！", "？", "」", "』", "）", "…", ".", "!", "?")


def join_ocr_lines(boxes: Sequence[OcrLineBox], *, separate_paragraphs: bool = True) -> str:
    """
    Склеює розпізнані блоки в охайний багаторядковий текст у порядку читання,
    визначаючи межі абзаців і заголовків за міжрядковим інтервалом та зміною кегля.
    """
    if not boxes:
        return ""

    is_vertical = _is_vertical_layout(boxes)
    groups = sort_boxes_reading_order(boxes)
    right_to_left = is_vertical and any(_CJK_FULLWIDTH_RE.search(b.text or "") for b in boxes)

    page_has_ukrainian = any(
        b.text and _has_unique_cyrillic(b.text) and any(ch in b.text for ch in "іІїЇєЄґҐ")
        for b in boxes
    )

    # Кожен елемент: (text, x1, y1, x2, y2, median_height)
    line_records: List[Tuple[str, float, float, float, float, float]] = []
    for group in groups:
        parts: List[str] = []
        valid_boxes: List[OcrLineBox] = []
        for b in group:
            raw_t = b.text.strip() if b.text else ""
            if not raw_t:
                continue
            cleaned_t = repair_standalone_cyrillic_connectors(
                repair_mixed_script_homoglyphs(raw_t),
                page_has_ukrainian=page_has_ukrainian,
            )
            parts.append(cleaned_t)
            valid_boxes.append(b)
        if not parts:
            continue
        joined = _join_segments(parts)
        x1 = float(min(b.x1 for b in valid_boxes))
        y1 = float(min(b.y1 for b in valid_boxes))
        x2 = float(max(b.x2 for b in valid_boxes))
        y2 = float(max(b.y2 for b in valid_boxes))
        med_h = _median_float([_box_line_height(b, vertical=is_vertical) for b in valid_boxes])
        line_records.append((joined, x1, y1, x2, y2, med_h))

    if not line_records:
        return ""
    if len(line_records) == 1 or not separate_paragraphs:
        return "\n".join(rec[0] for rec in line_records)

    default_line_gap = 0.35
    paragraph_gap_margin = 0.35
    paragraph_height_ratio = 1.6

    starts_paragraph = [False] * len(line_records)
    if is_vertical:
        gaps_v: List[float] = []
        for i in range(1, len(line_records)):
            _, px1, py1, px2, py2, ph = line_records[i - 1]
            _, cx1, cy1, cx2, cy2, ch = line_records[i]
            char_sz = min(ph, ch)
            overlaps_v = min(py2, cy2) > max(py1, cy1)
            if char_sz > 0 and max(ph, ch) / char_sz < paragraph_height_ratio and overlaps_v:
                col_dist = (px1 - cx2) if right_to_left else (cx1 - px2)
                gaps_v.append(max(col_dist, 0.0) / char_sz)
        typical_col_gap = sorted(gaps_v)[(len(gaps_v) - 1) // 4] if len(gaps_v) >= 2 else default_line_gap

        typical_top = 0.0
        typical_bottom = 0.0
        if len(line_records) >= 3:
            tops = sorted(rec[2] for rec in line_records)
            bottoms = sorted(rec[4] for rec in line_records)
            typical_top = tops[(len(tops) - 1) // 4]
            typical_bottom = bottoms[((len(bottoms) - 1) * 3) // 4]

        for i in range(1, len(line_records)):
            ptxt, px1, py1, px2, py2, ph = line_records[i - 1]
            _, cx1, cy1, cx2, cy2, ch = line_records[i]
            char_sz = min(ph, ch)
            overlaps_v = min(py2, cy2) > max(py1, cy1)
            col_dist = (px1 - cx2) if right_to_left else (cx1 - px2)
            if char_sz > 0 and (
                (col_dist / char_sz > max(typical_col_gap * 2.0, typical_col_gap + paragraph_gap_margin))
                or (max(ph, ch) / char_sz >= paragraph_height_ratio)
                or (not overlaps_v)
                or (
                    len(line_records) >= 3
                    and overlaps_v
                    and (
                        (typical_bottom - py2) >= char_sz * 1.8
                        or (_ends_with_cjk_paragraph_punct(ptxt) and (cy1 - typical_top) >= char_sz * 0.55)
                    )
                )
            ):
                starts_paragraph[i] = True
    else:
        gaps_h: List[float] = []
        for i in range(1, len(line_records)):
            _, px1, py1, px2, py2, ph = line_records[i - 1]
            ctxt, cx1, cy1, cx2, cy2, ch = line_records[i]
            h = min(ph, ch)
            overlaps_h = min(px2, cx2) > max(px1, cx1)
            if h > 0 and max(ph, ch) / h < paragraph_height_ratio and overlaps_h:
                gaps_h.append(_get_normalized_horizontal_gap(py1, py2, ph, cy1, cy2, ch, ctxt, paragraph_height_ratio))
        typical_line_gap = sorted(gaps_h)[(len(gaps_h) - 1) // 4] if len(gaps_h) >= 2 else default_line_gap

        for i in range(1, len(line_records)):
            _, px1, py1, px2, py2, ph = line_records[i - 1]
            ctxt, cx1, cy1, cx2, cy2, ch = line_records[i]
            h = min(ph, ch)
            overlaps_h = min(px2, cx2) > max(px1, cx1)
            norm_gap = _get_normalized_horizontal_gap(py1, py2, ph, cy1, cy2, ch, ctxt, paragraph_height_ratio)
            if h > 0 and (
                (norm_gap > max(typical_line_gap * 2.0, typical_line_gap + paragraph_gap_margin))
                or (max(ph, ch) / h >= paragraph_height_ratio)
                or (not overlaps_h)
            ):
                starts_paragraph[i] = True

    out_parts: List[str] = [line_records[0][0]]
    for i in range(1, len(line_records)):
        out_parts.append("\n\n" if starts_paragraph[i] else "\n")
        out_parts.append(line_records[i][0])
    return "".join(out_parts)


class OcrEngine:
    """Потокобезпечний менеджер офлайн-сесій ONNX Runtime для PP-OCRv5."""

    def __init__(self, models_dir: Optional[Path] = None) -> None:
        self._models_dir = models_dir or OCR_MODELS_DIR
        self._lock = threading.RLock()
        self._sessions: Dict[str, Any] = {}
        self._dicts: Dict[str, List[str]] = {}
        self._prewarm_started = False

    def _create_session(self, model_path: Path) -> Any:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.log_severity_level = 3
        n_threads = max(1, min(4, (os.cpu_count() or 4)))
        opts.intra_op_num_threads = n_threads
        opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])

    def _get_detector(self) -> Any:
        with self._lock:
            sess = self._sessions.get("det")
            if sess is None:
                det_path = self._models_dir / "ppocrv5_mobile_det.onnx"
                if not det_path.is_file():
                    raise RuntimeError("PP-OCRv5 detector model is not installed.")
                sess = self._create_session(det_path)
                self._sessions["det"] = sess
            return sess

    def _get_recognizer(self, pack: str) -> Tuple[Any, List[str]]:
        with self._lock:
            if pack not in self._sessions:
                if pack in _YML_DICT_PACKS:
                    onnx_path = self._models_dir / f"{pack}_rec.onnx"
                    chars = _load_dict_chars(
                        self._models_dir / f"{pack}_dict.txt",
                        yml_fallback=self._models_dir / f"{pack}_inference.yml",
                    )
                else:
                    pack = "eslav"
                    onnx_path = self._models_dir / "eslav_rec.onnx"
                    chars = _load_dict_chars(self._models_dir / "eslav_dict.txt")
                if not onnx_path.is_file() or not chars:
                    raise RuntimeError(f"OCR pack '{pack}' is not installed.")
                self._sessions[pack] = self._create_session(onnx_path)
                self._dicts[pack] = chars
            return self._sessions[pack], self._dicts[pack]

    def unload(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._dicts.clear()
            self._prewarm_started = False

    def prewarm_async(self) -> None:
        """Фоновий прогрів детектора та базових розпізнавачів (`eslav` + `latin`) без `cjk`."""
        with self._lock:
            if (
                "det" in self._sessions
                and "eslav" in self._sessions
                and "latin" in self._sessions
            ):
                return
            if self._prewarm_started or not is_ocr_base_installed(self._models_dir):
                return
            self._prewarm_started = True

        def _worker() -> None:
            try:
                self._get_detector()
                self._get_recognizer("eslav")
                if (self._models_dir / "latin_rec.onnx").is_file():
                    self._get_recognizer("latin")
            except Exception:
                pass
            finally:
                with self._lock:
                    self._prewarm_started = False

        threading.Thread(target=_worker, daemon=True).start()

    def _prepare_padded_image(self, bgr_img: np.ndarray) -> Tuple[np.ndarray, int]:
        """Додає відступ по краях і м'яко підтягує лише дрібні фрагменти для чітких шрифтів."""
        h, w = bgr_img.shape[:2]
        work = bgr_img
        if min(h, w) < 110 or (h < 180 and w < 500):
            work = _resize_bgr_qimage(work, w * 2, h * 2)
        pad = 16
        padded = np.pad(work, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
        return padded, pad

    def _detect_boxes_on_padded(self, padded_bgr: np.ndarray) -> List[Tuple[int, int, int, int]]:
        from scipy import ndimage

        sess = self._get_detector()
        h_p, w_p = padded_bgr.shape[:2]
        max_side = max(h_p, w_p)
        ratio = 1600.0 / max_side if max_side > 1600 else 1.0
        det_h = max(32, int(round((h_p * ratio) / 32.0)) * 32)
        det_w = max(32, int(round((w_p * ratio) / 32.0)) * 32)

        resized = _resize_bgr_qimage(padded_bgr, det_w, det_h)
        det_mean, det_std = _get_det_mean_std()
        norm = (resized.astype(np.float32) / 255.0 - det_mean) / det_std
        tensor = np.ascontiguousarray(np.transpose(norm, (2, 0, 1))[None, ...], dtype=np.float32)

        input_name = sess.get_inputs()[0].name
        prob_map = sess.run(None, {input_name: tensor})[0][0, 0]

        mask = prob_map > 0.30
        labeled, num_feat = ndimage.label(mask, structure=np.ones((3, 3), dtype=np.int8))
        if num_feat <= 0:
            return []

        slices = ndimage.find_objects(labeled)
        scale_x = w_p / float(det_w)
        scale_y = h_p / float(det_h)
        boxes: List[Tuple[int, int, int, int]] = []

        for idx, sl in enumerate(slices, start=1):
            if sl is None:
                continue
            ys, xs = sl
            bh = ys.stop - ys.start
            bw = xs.stop - xs.start
            if bw < 3 or bh < 2:
                continue
            sub_mask = labeled[sl] == idx
            pixel_count = int(np.count_nonzero(sub_mask))
            score = float(prob_map[sl][sub_mask].mean())
            if score < 0.50:
                continue

            def _build_detected_box(
                cc_mask: np.ndarray,
                cc_xs: slice,
                cc_ys: slice,
                pre_mrect: Optional[Tuple[np.ndarray, np.ndarray, float, float, float, float, float]] = None,
            ) -> Optional[_DetectedBox]:
                x1 = int(np.floor(cc_xs.start * scale_x))
                y1 = int(np.floor(cc_ys.start * scale_y))
                x2 = int(np.ceil(cc_xs.stop * scale_x))
                y2 = int(np.ceil(cc_ys.stop * scale_y))
                box_h = max(4, y2 - y1)
                short_side = max(4, min(x2 - x1, y2 - y1))
                unclip = max(2, int(round(short_side * 0.35)))
                lx1 = max(0, x1 - unclip)
                ly1 = max(0, y1 - unclip)
                lx2 = min(w_p, x2 + unclip)
                ly2 = min(h_p, y2 + unclip)
                layout_box = (lx1, ly1, lx2, ly2)

                pad_y = max(5, int(round(box_h * 0.38)))
                pad_x = max(6, int(round(box_h * 0.48)))
                bx1 = max(0, x1 - pad_x)
                by1 = max(0, y1 - pad_y)
                bx2 = min(w_p, x2 + pad_x)
                by2 = min(h_p, y2 + pad_y)
                if bx2 - bx1 < 6 or by2 - by1 < 6:
                    return None

                mr = pre_mrect if pre_mrect is not None else _min_area_rect_from_mask(cc_mask, cc_xs.start, cc_ys.start, scale_x, scale_y)
                warped_crop: Optional[np.ndarray] = None
                rot_angle = 0.0
                is_rotated = False
                layout_h = max(4, ly2 - ly1)
                if mr is not None:
                    u, v, u_min, u_max, v_min, v_max, angle_deg = mr
                    len_u = max(4.0, u_max - u_min)
                    len_v = max(4.0, v_max - v_min)
                    if abs(angle_deg) >= 4.0 and len_u / len_v >= 1.35:
                        pad_v = max(5.0, len_v * 0.60)
                        pad_u = max(8.0, len_v * 0.85)
                        corners = np.array(
                            [
                                (u_min - pad_u) * u + (v_min - pad_v) * v,
                                (u_max + pad_u) * u + (v_min - pad_v) * v,
                                (u_max + pad_u) * u + (v_max + pad_v) * v,
                                (u_min - pad_u) * u + (v_max + pad_v) * v,
                            ],
                            dtype=np.float64,
                        )
                        roi = padded_bgr[by1:by2, bx1:bx2]
                        if roi.size > 0:
                            edges = np.concatenate([roi[0, :, :], roi[-1, :, :]], axis=0)
                            med = np.median(edges, axis=0)
                            bg_bgr = (int(med[0]), int(med[1]), int(med[2]))
                        else:
                            bg_bgr = (255, 255, 255)
                        dst_w = max(8, int(round(len_u + 2.0 * pad_u)))
                        dst_h = max(8, int(round(len_v + 2.0 * pad_v)))
                        cand_crop = _warp_quad_bgr(padded_bgr, corners, dst_w, dst_h, bg_bgr=bg_bgr)
                        if cand_crop.size > 0 and cand_crop.shape[0] >= 6 and cand_crop.shape[1] >= 6:
                            warped_crop = cand_crop
                            rot_angle = angle_deg
                            is_rotated = True
                            layout_h = max(4, int(round(len_v + 2.0 * unclip)))

                if is_rotated and warped_crop is not None:
                    return _DetectedBox(
                        (bx1, by1, bx2, by2),
                        crop=warped_crop,
                        angle_deg=rot_angle,
                        is_rotated=True,
                        layout_box=layout_box,
                        layout_h=layout_h,
                    )
                return _DetectedBox(
                    (bx1, by1, bx2, by2),
                    layout_box=layout_box,
                    layout_h=layout_h,
                )

            mrect = _min_area_rect_from_mask(sub_mask, xs.start, ys.start, scale_x, scale_y)
            map_scale = max(0.001, 0.5 * (scale_x + scale_y))
            if mrect is not None:
                map_short = (mrect[5] - mrect[4]) / map_scale
                map_area = ((mrect[3] - mrect[2]) * (mrect[5] - mrect[4])) / (scale_x * scale_y)
            else:
                map_short = float(min(bw, bh))
                map_area = float(bw * bh)
            fill_ratio = float(pixel_count) / max(1.0, map_area)

            # 1) Спроба розгорнути вигнутий/круговий текст уздовж дуги.
            if pixel_count >= 120 and score >= 0.60 and fill_ratio < 0.56 and map_short >= 12.0:
                sub_probs = prob_map[sl]
                core_ys, core_xs = np.where(sub_mask & (sub_probs >= 0.45))
                if len(core_xs) < 60:
                    core_ys, core_xs = np.where(sub_mask)
                if len(core_xs) >= 60:
                    arc_pts = np.column_stack(
                        (
                            (core_xs + xs.start + 0.5) * scale_x,
                            (core_ys + ys.start + 0.5) * scale_y,
                        )
                    )
                    unwarped = _try_unwarp_arc_crop(padded_bgr, arc_pts)
                    if unwarped is not None:
                        arc_crop, measured_glyph_h = unwarped
                        x1_a = int(np.floor(xs.start * scale_x))
                        y1_a = int(np.floor(ys.start * scale_y))
                        x2_a = int(np.ceil(xs.stop * scale_x))
                        y2_a = int(np.ceil(ys.stop * scale_y))
                        pad_a = max(4, int(round(measured_glyph_h * 0.35)))
                        lx1_a = max(0, x1_a - pad_a)
                        ly1_a = max(0, y1_a - pad_a)
                        lx2_a = min(w_p, x2_a + pad_a)
                        ly2_a = min(h_p, y2_a + pad_a)
                        boxes.append(
                            _DetectedBox(
                                (lx1_a, ly1_a, lx2_a, ly2_a),
                                crop=arc_crop,
                                angle_deg=0.0,
                                is_rotated=False,
                                layout_box=(lx1_a, ly1_a, lx2_a, ly2_a),
                                layout_h=max(4, int(round(measured_glyph_h))),
                            )
                        )
                        if len(boxes) >= 300:
                            break
                        continue

            # 2) Якщо компонент надто товстий/злитий — пробуємо розділити за вищим порогом ймовірності.
            if map_short >= 42.0 and pixel_count >= 2500:
                min_sub_px = max(180, int(pixel_count * 0.06))
                sub_prob_crop = prob_map[sl]
                split_boxes: Optional[List[_DetectedBox]] = None
                for sub_thresh in (0.45, 0.48):
                    sub_bin = sub_mask & (sub_prob_crop > sub_thresh)
                    sub_lbl, n_sub = ndimage.label(sub_bin, structure=np.ones((3, 3), dtype=np.int8))
                    if n_sub < 2:
                        continue
                    sub_slices = ndimage.find_objects(sub_lbl)
                    cand_boxes: List[_DetectedBox] = []
                    sub_area_sum = 0.0
                    max_sub_short = 0.0
                    for s_id, s_sl in enumerate(sub_slices, start=1):
                        if s_sl is None:
                            continue
                        s_ys, s_xs = s_sl
                        if (s_xs.stop - s_xs.start) < 3 or (s_ys.stop - s_ys.start) < 2:
                            continue
                        cc_mask = sub_lbl[s_sl] == s_id
                        cc_px = int(np.count_nonzero(cc_mask))
                        if cc_px < min_sub_px:
                            continue
                        cc_mean = float(sub_prob_crop[s_sl][cc_mask].mean())
                        if cc_mean < 0.50:
                            continue
                        sub_mr = _min_area_rect_from_mask(
                            cc_mask,
                            xs.start + s_xs.start,
                            ys.start + s_ys.start,
                            scale_x,
                            scale_y,
                        )
                        if sub_mr is not None:
                            s_short = (sub_mr[5] - sub_mr[4]) / map_scale
                            s_area = ((sub_mr[3] - sub_mr[2]) * (sub_mr[5] - sub_mr[4])) / (scale_x * scale_y)
                        else:
                            s_short = float(min(s_xs.stop - s_xs.start, s_ys.stop - s_ys.start))
                            s_area = float((s_xs.stop - s_xs.start) * (s_ys.stop - s_ys.start))
                        if s_short < 3.0:
                            continue
                        global_xs = slice(xs.start + s_xs.start, xs.start + s_xs.stop)
                        global_ys = slice(ys.start + s_ys.start, ys.start + s_ys.stop)
                        built = _build_detected_box(cc_mask, global_xs, global_ys, pre_mrect=sub_mr)
                        if built is None:
                            continue
                        cand_boxes.append(built)
                        sub_area_sum += s_area
                        if s_short > max_sub_short:
                            max_sub_short = s_short
                    if len(cand_boxes) >= 2 and (sub_area_sum <= map_area * 0.85 or max_sub_short <= map_short * 0.72):
                        split_boxes = cand_boxes
                        break

                if split_boxes:
                    boxes.extend(split_boxes[: max(0, 300 - len(boxes))])
                    if len(boxes) >= 300:
                        break
                    continue

            built_main = _build_detected_box(sub_mask, xs, ys, pre_mrect=mrect)
            if built_main is not None:
                boxes.append(built_main)
            if len(boxes) >= 300:
                break

        return boxes

    def _recognize_crops_detailed(
        self, crops: Sequence[np.ndarray], pack: str
    ) -> List[Tuple[str, float, List[Tuple[int, int]], float]]:
        """Повертає для кожного кропу `(text, conf, char_spans, active_seq_len)`."""
        if not crops:
            return []
        sess, chars = self._get_recognizer(pack)
        inp = sess.get_inputs()[0]
        inp_shape = getattr(inp, "shape", None) or []
        target_h = int(inp_shape[2]) if len(inp_shape) >= 3 and isinstance(inp_shape[2], int) and inp_shape[2] > 0 else 48
        input_name = inp.name

        prepared: List[Tuple[int, np.ndarray]] = []
        for idx, crop in enumerate(crops):
            ch, cw = crop.shape[:2]
            if ch <= 0 or cw <= 0:
                prepared.append((idx, np.zeros((3, target_h, 16), dtype=np.float32)))
                continue
            target_w = min(2048, max(16, int(round(cw * (float(target_h) / float(ch))))))
            resized = _resize_bgr_qimage(crop, target_w, target_h)
            norm = (resized.astype(np.float32) / 127.5) - 1.0
            prepared.append((idx, np.transpose(norm, (2, 0, 1))))

        # Групуємо схожі за шириною/пропорцією рядки, щоб не роздувати короткі слова зайвим padding
        prepared.sort(key=lambda item: item[1].shape[2])
        results: List[Tuple[str, float, List[Tuple[int, int]], float]] = [("", 0.0, [], 1.0)] * len(crops)
        batch_size = 16

        start = 0
        while start < len(prepared):
            base_w = float(prepared[start][1].shape[2])
            max_batch_w = max(base_w * 1.8, base_w + float(target_h) * 1.5)
            end = start + 1
            while (
                end < len(prepared)
                and (end - start) < batch_size
                and float(prepared[end][1].shape[2]) <= max_batch_w
            ):
                end += 1

            chunk = prepared[start:end]
            max_w = max(max(item[1].shape[2] for item in chunk), 32)
            batch_arr = np.zeros((len(chunk), 3, target_h, max_w), dtype=np.float32)
            for b_idx, (_orig_i, chw) in enumerate(chunk):
                cw = chw.shape[2]
                batch_arr[b_idx, :, :, :cw] = chw
            logits_batch = sess.run(None, {input_name: batch_arr})[0]
            seq_len = max(1, int(logits_batch.shape[1])) if logits_batch.ndim >= 2 else 1
            for b_idx, (orig_i, chw) in enumerate(chunk):
                cw = chw.shape[2]
                active_seq_len = max(1.0, float(seq_len) * (float(cw) / float(max_w)))
                txt, conf, spans = _ctc_decode_with_spans(logits_batch[b_idx], chars)
                results[orig_i] = (txt, conf, spans, active_seq_len)
            start = end

        return results

    def _recognize_crops(self, crops: Sequence[np.ndarray], pack: str) -> List[Tuple[str, float]]:
        return [(t, c) for t, c, _s, _l in self._recognize_crops_detailed(crops, pack)]

    def _collect_mixed_latin_replacements(
        self,
        crops: Sequence[np.ndarray],
        best_packs: Sequence[str],
        eslav_details: Sequence[Tuple[str, float, List[Tuple[int, int]], float]],
    ) -> Dict[int, List[Tuple[int, int, str]]]:
        """Збирає заміни англійських/латинських слів і шляхів всередині кириличних рядків через `latin` модель."""
        tasks: List[Tuple[str, int, int, int, str, np.ndarray]] = []
        for line_i, (pack, detail) in enumerate(zip(best_packs, eslav_details)):
            if pack != "eslav":
                continue
            txt, _conf, spans, active_seq_len = detail
            if not txt or len(spans) != len(txt) or line_i >= len(crops):
                continue
            crop = crops[line_i]
            crop_w = int(crop.shape[1]) if crop.ndim >= 2 else 0
            if crop_w < 16:
                continue
            pad_px = max(8, int(round(crop.shape[0] * 0.22)))
            covered_spans: List[Tuple[int, int]] = []

            for m in re.finditer(r"\S+", txt):
                raw_tok = m.group(0)
                l_trim = len(raw_tok) - len(raw_tok.lstrip(",.;!?\"'«»"))
                r_trim = len(raw_tok) - len(raw_tok.rstrip(",.;!?\"'«»"))
                core_s = m.start() + l_trim
                core_e = m.end() - r_trim
                if core_e <= core_s:
                    continue
                core_tok = txt[core_s:core_e]
                if len(core_tok) < 5:
                    continue
                has_path_sep = (
                    "\\" in core_tok
                    or ":/" in core_tok
                    or (":" in core_tok and any(ch in core_tok for ch in ("\\", "/", "[", "]", "|")))
                )
                if not has_path_sep:
                    continue
                has_unique_lat = any(_LATIN_CHAR_RE.match(ch) and ch not in _LAT_TO_CYR for ch in core_tok)
                has_unique_cyr = any(_CYRILLIC_CHAR_RE.match(ch) and ch not in _CYR_TO_LAT for ch in core_tok)
                if not has_unique_lat or has_unique_cyr:
                    continue
                needs_path_refine = bool(_CYRILLIC_CHAR_RE.search(core_tok)) or (
                    any(ch in core_tok for ch in ("[", "]", "|")) and ("\\" in core_tok or ":" in core_tok)
                )
                if not needs_path_refine:
                    continue
                t_s = spans[core_s][0]
                t_e = spans[core_e - 1][1]
                wx1 = max(0, int(round((t_s / active_seq_len) * crop_w)) - pad_px)
                wx2 = min(crop_w, int(round((t_e / active_seq_len) * crop_w)) + pad_px)
                if wx2 - wx1 >= 8:
                    tasks.append(("path", line_i, core_s, core_e, core_tok, crop[:, wx1:wx2]))
                    covered_spans.append((core_s, core_e))

            for m in _WORD_SPAN_RE.finditer(txt):
                if any(m.start() < ce and cs < m.end() for cs, ce in covered_spans):
                    continue
                wtxt = m.group(0)
                has_lat = bool(_LATIN_CHAR_RE.search(wtxt))
                if not has_lat:
                    continue
                has_cyr = bool(_CYRILLIC_CHAR_RE.search(wtxt))
                unique_lat = any(ch not in _LAT_TO_CYR for ch in _LATIN_CHAR_RE.findall(wtxt))
                # Уточнюємо через latin лише слова з унікальними латинськими літерами (S, t, v, d, w, ...),
                # у які eslav підмішав кириличні двійники чи схожі літери (напр. Stеaт, Sеrvег).
                if not unique_lat or not has_cyr:
                    continue
                cyr_chars = _CYRILLIC_CHAR_RE.findall(wtxt)
                if all(ch in _CYR_TO_LAT for ch in cyr_chars):
                    continue
                t_s = spans[m.start()][0]
                t_e = spans[m.end() - 1][1]
                wx1 = max(0, int(round((t_s / active_seq_len) * crop_w)) - pad_px)
                wx2 = min(crop_w, int(round((t_e / active_seq_len) * crop_w)) + pad_px)
                if wx2 - wx1 >= 8:
                    tasks.append(("word", line_i, m.start(), m.end(), wtxt, crop[:, wx1:wx2]))

        if not tasks:
            return {}
        lat_results = self._recognize_crops([t[5] for t in tasks], "latin")
        replacements_by_line: Dict[int, List[Tuple[int, int, str]]] = {}
        for (kind, line_i, s_pos, e_pos, orig_w, _wcrop), (lat_w, lat_conf) in zip(tasks, lat_results):
            if kind == "path":
                clean_path = _extract_refined_path_token(lat_w, orig_w)
                if clean_path and lat_conf >= 0.90:
                    replacements_by_line.setdefault(line_i, []).append((s_pos, e_pos, clean_path))
                continue

            clean_lat = _extract_refined_latin_word(lat_w, orig_w)
            if clean_lat and lat_conf >= 0.85 and not _CYRILLIC_CHAR_RE.search(clean_lat):
                aligned = _align_refined_latin_replacement(orig_w, clean_lat)
                if abs(len(aligned.replace(" ", "")) - len(orig_w)) <= max(2, len(orig_w) // 2):
                    replacements_by_line.setdefault(line_i, []).append((s_pos, e_pos, aligned))
        return replacements_by_line

    @staticmethod
    def _apply_replacements(text: str, reps: Sequence[Tuple[int, int, str]]) -> str:
        if not reps or not text:
            return text
        n = len(text)
        valid = [r for r in reps if 0 <= r[0] <= r[1] <= n]
        valid.sort(key=lambda x: (x[0], -(x[1] - x[0])))
        accepted: List[Tuple[int, int, str]] = []
        last_end = 0
        for s_pos, e_pos, new_part in valid:
            if accepted and s_pos < last_end:
                continue
            if accepted and s_pos == last_end and accepted[-1][0] == accepted[-1][1] and s_pos == e_pos:
                continue
            accepted.append((s_pos, e_pos, new_part))
            last_end = e_pos
        cur = text
        for s_pos, e_pos, new_part in reversed(accepted):
            cur = cur[:s_pos] + new_part + cur[e_pos:]
        return cur

    @staticmethod
    def _discover_table_column_lefts(boxes: Sequence[Any], horiz_flags: Sequence[bool], median_h: float) -> List[float]:
        row_tol = max(6.0, median_h * 0.55)
        horiz_indices = [i for i, flag in enumerate(horiz_flags) if flag]
        lbs = [
            getattr(b, "layout_box", None) or (b[0], b[1], b[2], b[3])
            for b in boxes
        ]
        horiz_indices.sort(key=lambda idx: ((lbs[idx][1] + lbs[idx][3]) * 0.5, lbs[idx][0]))

        rows: List[List[int]] = []
        row_centers: List[float] = []
        for idx in horiz_indices:
            cy = (lbs[idx][1] + lbs[idx][3]) * 0.5
            placed = False
            for r in range(len(rows) - 1, -1, -1):
                if abs(cy - row_centers[r]) <= row_tol:
                    rows[r].append(idx)
                    row_centers[r] = sum((lbs[k][1] + lbs[k][3]) * 0.5 for k in rows[r]) / len(rows[r])
                    placed = True
                    break
            if not placed:
                rows.append([idx])
                row_centers.append(cy)

        min_row_gap = max(8.0, median_h * 0.45)
        cand_lefts: List[float] = []
        for row in rows:
            if len(row) < 2:
                continue
            row.sort(key=lambda k: lbs[k][0])
            for k in range(1, len(row)):
                prev_right = float(lbs[row[k - 1]][2])
                curr_left = float(lbs[row[k]][0])
                if curr_left - prev_right >= min_row_gap:
                    cand_lefts.append(curr_left)

        if len(cand_lefts) < 2:
            return []
        cand_lefts.sort()
        cluster_tol = max(8.0, median_h * 0.6)
        confirmed: List[float] = []
        start = 0
        while start < len(cand_lefts):
            end = start + 1
            while end < len(cand_lefts) and (cand_lefts[end] - cand_lefts[start]) <= cluster_tol:
                end += 1
            if end - start >= 2:
                confirmed.append(cand_lefts[start + ((end - start) // 2)])
            start = end
        return confirmed

    @staticmethod
    def _split_merged_column_boxes(padded_bgr: np.ndarray, boxes: Sequence[Any]) -> List[Any]:
        if not boxes or padded_bgr is None or padded_bgr.ndim != 3 or padded_bgr.size == 0:
            return list(boxes)
        if int(padded_bgr.max()) - int(padded_bgr.min()) < 24:
            return list(boxes)

        h_p, w_p = padded_bgr.shape[:2]
        lbs: List[Tuple[int, int, int, int]] = []
        horiz_flags: List[bool] = []
        horiz_heights: List[float] = []

        for b in boxes:
            lb = getattr(b, "layout_box", None) or (b[0], b[1], b[2], b[3])
            lbs.append((int(lb[0]), int(lb[1]), int(lb[2]), int(lb[3])))
            bw = max(1, lb[2] - lb[0])
            bh = max(1, lb[3] - lb[1])
            is_rot = bool(getattr(b, "is_rotated", False))
            has_pre_crop = getattr(b, "crop", None) is not None
            if not is_rot and not has_pre_crop and bh >= 6 and bw > bh * 1.2:
                horiz_flags.append(True)
                horiz_heights.append(float(bh))
            else:
                horiz_flags.append(False)

        if not horiz_heights:
            return list(boxes)

        horiz_heights.sort()
        median_h = horiz_heights[len(horiz_heights) // 2]
        col_lefts = OcrEngine._discover_table_column_lefts(boxes, horiz_flags, median_h)

        result: List[Any] = []
        for idx, b in enumerate(boxes):
            lx1, ly1, lx2, ly2 = lbs[idx]
            bw = max(1, lx2 - lx1)
            bh = max(1, ly2 - ly1)
            if not horiz_flags[idx] or bw < bh * 3.5 or bh < 8 or bw < 40:
                result.append(b)
                continue

            roi = padded_bgr[max(0, ly1) : min(h_p, ly2), max(0, lx1) : min(w_p, lx2)]
            if roi.shape[0] < 6 or roi.shape[1] < 40:
                result.append(b)
                continue

            lum = 0.114 * roi[:, :, 0] + 0.587 * roi[:, :, 1] + 0.299 * roi[:, :, 2]
            border = np.concatenate([lum[0, :], lum[-1, :]])
            bg_lum = float(np.median(border))
            col_max_diff = np.max(np.abs(lum - bg_lum), axis=0)
            max_diff = float(col_max_diff.max())
            if max_diff < 24.0:
                result.append(b)
                continue

            thresh = max(18.0, max_diff * 0.25)
            col_ink = col_max_diff >= thresh
            ink_rows = np.where(np.abs(lum - bg_lum) >= thresh)[0]
            if len(ink_rows) == 0:
                result.append(b)
                continue
            ink_h = max(6, int(ink_rows.max() - ink_rows.min() + 1))

            gaps: List[Tuple[int, int, int]] = []
            first_ink = -1
            last_ink = -1
            in_gap = False
            gap_start = 0
            for x in range(roi.shape[1]):
                if col_ink[x]:
                    if first_ink < 0:
                        first_ink = x
                    last_ink = x
                    if in_gap:
                        gaps.append((gap_start, x - 1, x - gap_start))
                        in_gap = False
                elif first_ink >= 0 and not in_gap:
                    in_gap = True
                    gap_start = x

            if not gaps or first_ink < 0:
                result.append(b)
                continue

            min_seg = max(8.0, ink_h * 0.5)
            table_gap_min = max(8.0, ink_h * 0.65)
            table_edge_tol = max(10.0, float(bh) * 0.65)
            standalone_gap_min = max(26.0, ink_h * 2.2)

            split_gaps: List[Tuple[int, int, int]] = []
            for gs, ge, gw in gaps:
                if (gs - first_ink) < min_seg or (last_ink - ge) < min_seg:
                    continue
                matches_col = False
                if gw >= table_gap_min and col_lefts:
                    abs_right = float(lx1 + ge + 1)
                    if any(abs(abs_right - col_l) <= table_edge_tol for col_l in col_lefts):
                        matches_col = True
                if matches_col or gw >= standalone_gap_min:
                    split_gaps.append((gs, ge, gw))

            if not split_gaps:
                result.append(b)
                continue

            bx1, by1, bx2, by2 = int(b[0]), int(b[1]), int(b[2]), int(b[3])
            pad_x = max(6, int(round(bh * 0.48)))
            sub_boxes: List[Any] = []
            seg_left = 0
            w_roi = roi.shape[1]

            def _make_sub(
                sl: int,
                sr: int,
                left_gw: int,
                right_gw: int,
                lx1_: int = lx1,
                ly1_: int = ly1,
                ly2_: int = ly2,
                bx1_: int = bx1,
                by1_: int = by1,
                bx2_: int = bx2,
                by2_: int = by2,
                bh_: int = bh,
                pad_x_: int = pad_x,
                layout_h_val: int = int(getattr(b, "layout_h", 0) or bh),
            ) -> Any:
                sub_lx1 = max(0, lx1_ + sl)
                sub_lx2 = min(w_p, lx1_ + sr)
                l_pad = pad_x_ if left_gw <= 0 else min(pad_x_, max(2, int(left_gw * 0.25)))
                r_pad = pad_x_ if right_gw <= 0 else min(pad_x_, max(2, int(right_gw * 0.25)))
                sub_bx1 = max(0, sub_lx1 - l_pad) if left_gw > 0 else bx1_
                sub_bx2 = min(w_p, sub_lx2 + r_pad) if right_gw > 0 else bx2_
                return _DetectedBox(
                    (sub_bx1, by1_, sub_bx2, by2_),
                    layout_box=(sub_lx1, ly1_, sub_lx2, ly2_),
                    layout_h=layout_h_val,
                )

            prev_gw = 0
            for gs, ge, gw in split_gaps:
                pad_s = min(2, int(gw * 0.15))
                seg_right = gs + pad_s
                if (seg_right - seg_left) >= min_seg:
                    sub_boxes.append(_make_sub(seg_left, seg_right, prev_gw, gw))
                seg_left = max(seg_left, ge - pad_s)
                prev_gw = gw

            if (w_roi - seg_left) >= min_seg:
                sub_boxes.append(_make_sub(seg_left, w_roi, prev_gw, 0))

            if len(sub_boxes) > 1:
                result.extend(sub_boxes)
            else:
                result.append(b)

        return result

    @staticmethod
    def _preserve_outer_punct(raw_token: str, replacement: str) -> str:
        if not raw_token or not replacement:
            return replacement
        trimmed = replacement.strip()
        if raw_token.startswith("(") and not trimmed.startswith("("):
            trimmed = "(" + trimmed
        elif raw_token.startswith(";") and not trimmed.startswith(";"):
            trimmed = ";" + trimmed

        if raw_token.endswith(")-"):
            if not trimmed.endswith(")-"):
                trimmed = trimmed.rstrip("-)") + ")-"
        elif raw_token.endswith(")") and not trimmed.endswith(")"):
            trimmed += ")"
        return trimmed

    @staticmethod
    def _clean_gap_recovery_text(raw: str, prev_char: str, next_char: str) -> str:
        s = raw.strip()
        if not s:
            return ""
        equiv = {"(": ("(", "（"), ")": (")", "）"), ";": (";", "；"), ":": (":", "：")}
        if prev_char in ("-", "–", "—", "(", "[", ";", ":") and len(s) > 1:
            prev_eq = equiv.get(prev_char, (prev_char,))
            if s[0] in prev_eq or (prev_char in ("-", "–", "—") and s[0] in ("-", "–", "—")):
                s = s[1:].lstrip()
        if next_char in ("(", "[", "-", "–", "—", ";", ":", ")", "]") and len(s) > 1:
            next_eq = equiv.get(next_char, (next_char,))
            if s[-1] in next_eq or (next_char in ("-", "–", "—") and s[-1] in ("-", "–", "—")):
                s = s[:-1].rstrip()
        if len(s) >= 4 and s[1] == " " and (("a" <= s[0] <= "z") or ("A" <= s[0] <= "Z")):
            s = s[2:].lstrip()
        return s

    @staticmethod
    def _estimate_crop_background(crop: np.ndarray) -> Tuple[float, float]:
        if crop is None or crop.ndim != 3 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
            return 255.0, 0.0
        lum = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
        bg_lum = float(np.median(np.concatenate([lum[0, :], lum[-1, :]])))
        max_diff = float(np.max(np.abs(lum - bg_lum)))
        return bg_lum, max_diff

    @staticmethod
    def _estimate_crop_bg_bgr(crop: np.ndarray) -> Tuple[int, int, int]:
        if crop is None or crop.ndim != 3 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
            return (255, 255, 255)
        border = np.concatenate([crop[0, :, :3], crop[-1, :, :3]], axis=0)
        med = np.median(border, axis=0)
        return (int(round(float(med[0]))), int(round(float(med[1]))), int(round(float(med[2]))))

    @staticmethod
    def _crop_horizontal_with_bg_pad(
        crop: np.ndarray,
        x1: int,
        x2: int,
        pad_px: int,
        bg_bgr: Tuple[int, int, int],
    ) -> np.ndarray:
        sub = crop[:, x1:x2]
        if pad_px <= 0:
            return np.ascontiguousarray(sub)
        h, w = sub.shape[:2]
        out = np.empty((h, w + (pad_px * 2), 3), dtype=crop.dtype)
        out[:, :, 0] = bg_bgr[0]
        out[:, :, 1] = bg_bgr[1]
        out[:, :, 2] = bg_bgr[2]
        out[:, pad_px : pad_px + w, :] = sub[:, :, :3]
        return out

    @staticmethod
    def _try_find_isolated_gap_ink_bounds(
        crop: np.ndarray,
        gap_x1: int,
        gap_x2: int,
        bg_lum: float,
        crop_max_diff: float,
    ) -> Optional[Tuple[int, int]]:
        if crop_max_diff < 24.0 or crop.shape[1] < 8:
            return None
        scan_start = max(0, gap_x1 - 2)
        scan_end = min(crop.shape[1] - 1, gap_x2 + 2)
        scan_len = scan_end - scan_start + 1
        if scan_len < 8:
            return None

        h = crop.shape[0]
        thresh = max(22.0, crop_max_diff * 0.28)
        sub = crop[:, scan_start : scan_end + 1]
        lum = 0.114 * sub[:, :, 0] + 0.587 * sub[:, :, 1] + 0.299 * sub[:, :, 2]
        ink_mask = np.abs(lum - bg_lum) >= thresh
        has_ink = np.any(ink_mask, axis=0)

        gap_left_idx = max(0, min(scan_len - 1, gap_x1 - scan_start))
        gap_right_idx = max(0, min(scan_len - 1, gap_x2 - scan_start))
        max_boundary_skip = max(3, int(round(h * 0.35)))

        inner_left = gap_left_idx
        if has_ink[inner_left]:
            while inner_left < scan_len and has_ink[inner_left]:
                inner_left += 1
        inner_right = gap_right_idx
        if has_ink[inner_right]:
            while inner_right >= 0 and has_ink[inner_right]:
                inner_right -= 1

        # Якщо сусідній символ (напр. '(' або ';') торкається курсивного слова (арабська),
        # необмежений прохід з'їдає ціле слово. Обмежуємо відступ, якщо всередині є чорнила.
        if inner_left <= inner_right and bool(np.any(has_ink[inner_left : inner_right + 1])):
            if (inner_left - gap_left_idx) > max_boundary_skip:
                inner_left = min(scan_len - 1, gap_left_idx + 1)
            if (gap_right_idx - inner_right) > max_boundary_skip:
                inner_right = max(0, gap_right_idx - 1)

        if inner_left >= inner_right:
            return None

        slice_mask = ink_mask[:, inner_left : inner_right + 1]
        col_ink = np.any(slice_mask, axis=0)
        ink_cols = int(col_ink.sum())
        min_cols = max(4, int(round(h * 0.25)))
        min_ink_h = max(6, int(round(h * 0.30)))
        if ink_cols < min_cols:
            return None

        ys = np.where(np.any(slice_mask, axis=1))[0]
        if len(ys) == 0 or int(ys.max() - ys.min() + 1) < min_ink_h:
            return None
        iso_xs = np.where(col_ink)[0]
        return scan_start + inner_left + int(iso_xs.min()), scan_start + inner_left + int(iso_xs.max())

    @staticmethod
    def _split_token_across_gaps(
        tok_start: int,
        tok_end: int,
        gap_reps: Sequence[Tuple[int, int, str]],
    ) -> List[Tuple[int, int]]:
        if not gap_reps:
            return [(tok_start, tok_end)]
        splits: List[Tuple[int, int]] = []
        cursor = tok_start
        for rs, re_pos, _ in sorted(gap_reps, key=lambda r: r[0]):
            if cursor < rs < tok_end:
                splits.append((cursor, rs))
                cursor = max(re_pos, rs)
            elif rs <= cursor < re_pos <= tok_end:
                cursor = re_pos
        if cursor < tok_end:
            splits.append((cursor, tok_end))
        return splits

    @staticmethod
    def _split_slices_by_compound_separators(
        txt: str,
        slices: Sequence[Tuple[int, int]],
    ) -> List[Tuple[int, int]]:
        """Розбиває складені токени по дефісах/слешах (`Minecraft-сервер`), щоб частини перевірялися окремо."""
        result: List[Tuple[int, int]] = []
        for start, end in slices:
            cur = start
            for idx in range(start, end):
                if txt[idx] in ("-", "–", "—", "/"):
                    if idx > cur:
                        result.append((cur, idx))
                    cur = idx + 1
            if end > cur:
                result.append((cur, end))
        return result

    @staticmethod
    def _recover_dropped_punctuation_spaces(
        line_index: int,
        crop: np.ndarray,
        det: Tuple[str, float, List[Tuple[int, int]], float],
        bg_lum: float,
        crop_max_diff: float,
        by_line: Dict[int, List[Tuple[int, int, str]]],
    ) -> None:
        """Відновлює проковтнуті CTC-пробіли біля пунктуації та на межі літера→цифра за реальною щілиною фону."""
        if crop_max_diff < 24.0 or crop.shape[0] < 10:
            return
        txt, _conf, spans, active_steps = det
        if len(txt) < 2 or len(spans) != len(txt) or active_steps < 1.0:
            return
        ch, cw = crop.shape[:2]
        min_blank_cols = max(4, int(round(ch * 0.22)))
        thresh = max(22.0, crop_max_diff * 0.28)
        lum = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
        col_has_ink = np.any(np.abs(lum - bg_lum) >= thresh, axis=0)

        for i in range(1, len(txt)):
            prev = txt[i - 1]
            curr = txt[i]
            if prev.isspace() or curr.isspace():
                continue

            is_letter_to_digit = prev.isalpha() and curr.isdigit()
            candidate_pair = (
                (curr in ("(", "[", "«", "—", "–", "|") and (prev.isalnum() or prev in (")", "]", "»")))
                or (prev in ("—", "–", "|", ",") and (curr.isalnum() or curr in ("(", "[", "«")))
                or is_letter_to_digit
            )
            if not candidate_pair:
                continue

            pair_min_blank = max(min_blank_cols + 1, int(round(ch * 0.28))) if is_letter_to_digit else min_blank_cols
            x1 = max(0, min(cw - 1, int(math.floor((spans[i - 1][0] / active_steps) * cw))))
            x2 = max(x1, min(cw - 1, int(math.ceil((spans[i][1] / active_steps) * cw))))
            if (x2 - x1) < pair_min_blank + 2:
                continue

            seen_left_ink = False
            current_blank = 0
            best_blank_after_ink = 0
            for x in range(x1, x2 + 1):
                if bool(col_has_ink[x]):
                    if seen_left_ink and current_blank > best_blank_after_ink:
                        best_blank_after_ink = current_blank
                    seen_left_ink = True
                    current_blank = 0
                else:
                    current_blank += 1

            if best_blank_after_ink >= pair_min_blank:
                by_line.setdefault(line_index, []).append((i, i, " "))

    def _refine_arabic_gaps(
        self,
        crops: Sequence[np.ndarray],
        best_details: Sequence[Tuple[str, float, List[Tuple[int, int]], float]],
        gap_tasks: List[List[Any]],
        gap_texts: List[Optional[str]],
    ) -> None:
        """Об'єднує арабські проміжки через 1–2 галюцинації eslav та поглинає одиничну галюцинацію перед `;`."""
        if not is_ocr_pack_installed("arabic", self._models_dir):
            return

        def _count_arabic(s: str) -> int:
            return len(_ARABIC_CHAR_RE.findall(s))

        # 1. Злиття сусідніх арабських проміжків, розділених 1–2 не-пунктуаційними символами.
        for g in range(len(gap_tasks) - 1):
            t1 = gap_texts[g]
            t2 = gap_texts[g + 1]
            if not t1 or not t2 or not _ARABIC_CHAR_RE.search(t1) or not _ARABIC_CHAR_RE.search(t2):
                continue
            gt1 = gap_tasks[g]
            gt2 = gap_tasks[g + 1]
            if gt1[0] != gt2[0] or gt2[1] <= gt1[2]:
                continue
            txt = best_details[gt1[0]][0]
            between = txt[gt1[2] : gt2[1]].strip()
            if not (1 <= len(between) <= 2) or any(ch in between for ch in "()[];:,.—–"):
                continue
            crop = crops[gt1[0]]
            iso = self._try_find_isolated_gap_ink_bounds(crop, gt1[6], gt2[7], gt1[8], gt1[9])
            if iso is None:
                continue
            ix1, ix2 = iso
            cx1 = max(0, ix1)
            cx2 = min(crop.shape[1], ix2 + 1)
            if cx2 - cx1 < 8:
                continue
            merged_crop = self._crop_horizontal_with_bg_pad(crop, cx1, cx2, gt1[10], gt1[11])
            cand_txt, cand_conf, _cs, _cl = self._recognize_crops_detailed([merged_crop], "arabic")[0]
            norm = reverse_visual_rtl_to_logical(cand_txt).strip() if cand_txt else ""
            if cand_conf >= 0.80 and _ARABIC_CHAR_RE.search(norm) and _count_arabic(norm) >= max(_count_arabic(t1), _count_arabic(t2)):
                gt1[2] = gt2[2]
                gt1[4] = gt2[4]
                gt1[7] = gt2[7]
                gap_texts[g] = norm
                gap_texts[g + 1] = None

        # 2. Поглинання одиничної кінцевої галюцинації eslav перед пунктуацією (напр. `Ш;`).
        for g in range(len(gap_tasks)):
            cur = gap_texts[g]
            if not cur or not _ARABIC_CHAR_RE.search(cur):
                continue
            gt = gap_tasks[g]
            det = best_details[gt[0]]
            txt, _conf, spans, active_steps = det
            idx = gt[2]
            if idx < 0 or idx >= len(txt) or not txt[idx].isalnum():
                continue
            if idx + 1 < len(txt) and txt[idx + 1].isalnum():
                continue
            next_non_space = idx + 1
            while next_non_space < len(txt) and txt[next_non_space].isspace():
                next_non_space += 1
            if next_non_space >= len(txt) or txt[next_non_space] not in ";)],.:—–-":
                continue
            crop = crops[gt[0]]
            cw = crop.shape[1]
            new_x2 = max(0, min(cw, int(math.ceil((spans[next_non_space][0] / active_steps) * cw))))
            if new_x2 <= gt[7]:
                continue
            iso = self._try_find_isolated_gap_ink_bounds(crop, gt[6], new_x2, gt[8], gt[9])
            if iso is None:
                continue
            ix1, ix2 = iso
            cx1 = max(0, ix1)
            cx2 = min(cw, ix2 + 1)
            if cx2 - cx1 < 8:
                continue
            expanded_crop = self._crop_horizontal_with_bg_pad(crop, cx1, cx2, gt[10], gt[11])
            cand_txt, cand_conf, _cs, _cl = self._recognize_crops_detailed([expanded_crop], "arabic")[0]
            norm = reverse_visual_rtl_to_logical(cand_txt).strip() if cand_txt else ""
            if cand_conf >= 0.85 and _ARABIC_CHAR_RE.search(norm) and _count_arabic(norm) > _count_arabic(cur):
                gt[2] = next_non_space
                gt[4] = txt[next_non_space]
                gt[7] = new_x2
                gap_texts[g] = norm

    def _collect_mixed_and_gap_replacements(
        self,
        crops: Sequence[np.ndarray],
        raw_boxes: Sequence[Any],
        best_packs: Sequence[str],
        best_details: Sequence[Tuple[str, float, List[Tuple[int, int]], float]],
        has_latin: bool,
        has_cjk: bool,
        had_recovered_gap: List[bool],
    ) -> Dict[int, List[Tuple[int, int, str]]]:
        """Відновлює пропущені скрипти у проміжках, проковтнуті пробіли, змішані токени та діакритику."""
        by_line: Dict[int, List[Tuple[int, int, str]]] = {}

        # Step A: Ізольовані чорнила всередині нерозпізнаних CTC-проміжків на горизонтальних eslav/latin рядках.
        # Елемент: [line_i, rep_s, rep_e, prev_c, next_c, crop_sub, gap_x1, gap_x2, bg_lum, max_diff, bg_pad_px, bg_bgr]
        gap_tasks: List[List[Any]] = []
        for line_i, (crop, box, pack, det) in enumerate(zip(crops, raw_boxes, best_packs, best_details)):
            if getattr(box, "is_rotated", False) or pack not in ("eslav", "latin"):
                continue
            txt, _conf, spans, active_steps = det
            if crop is None or crop.ndim != 3 or crop.shape[1] < 32 or len(txt) < 2 or len(spans) != len(txt) or active_steps < 4.0:
                continue
            bg_lum, crop_max_diff = self._estimate_crop_background(crop)
            if crop_max_diff < 24.0:
                continue
            bg_bgr = self._estimate_crop_bg_bgr(crop)

            ch, cw = crop.shape[:2]
            min_gap_no_space = max(16, int(round(ch * 0.78)))
            min_gap_with_space = max(18, int(round(ch * 0.85)))
            bg_pad_px = min(10, max(6, ch // 3))

            prev_idx = -1
            for idx, ch_txt in enumerate(txt):
                if ch_txt.isspace():
                    continue
                if prev_idx >= 0:
                    x1 = max(0, min(cw - 1, int(math.floor((spans[prev_idx][1] / active_steps) * cw))))
                    x2 = max(0, min(cw, int(math.ceil((spans[idx][0] / active_steps) * cw))))
                    has_ctc_space = idx > prev_idx + 1
                    req_gap = min_gap_with_space if has_ctc_space else min_gap_no_space
                    if (x2 - x1) >= req_gap:
                        iso = self._try_find_isolated_gap_ink_bounds(crop, x1, x2, bg_lum, crop_max_diff)
                        if iso is not None:
                            ix1, ix2 = iso
                            cx1 = max(0, ix1)
                            cx2 = min(cw, ix2 + 1)
                            if cx2 - cx1 >= 8:
                                sub = self._crop_horizontal_with_bg_pad(crop, cx1, cx2, bg_pad_px, bg_bgr)
                                gap_tasks.append([line_i, prev_idx + 1, idx, txt[prev_idx], txt[idx], sub, x1, x2, bg_lum, crop_max_diff, bg_pad_px, bg_bgr])
                prev_idx = idx

            self._recover_dropped_punctuation_spaces(line_i, crop, det, bg_lum, crop_max_diff, by_line)

        has_recovered_cjk_gap = [False] * len(crops)
        if gap_tasks:
            gap_texts: List[Optional[str]] = [None] * len(gap_tasks)

            def _try_gap_pack(pack_name: str, check_fn: Callable[[str], bool], allow_single: bool) -> None:
                if pack_name == "cjk":
                    if not has_cjk:
                        return
                elif not is_ocr_pack_installed(pack_name, self._models_dir):
                    return
                pending = [g for g, val in enumerate(gap_texts) if val is None]
                if not pending:
                    return
                res = self._recognize_crops_detailed([gap_tasks[g][5] for g in pending], pack_name)
                for g_idx, (cand_txt, cand_conf, _cs, _cl) in zip(pending, res):
                    norm = self._normalize_script_text(pack_name, cand_txt).strip()
                    script_chars = sum(1 for c in norm if not c.isspace() and unicodedata.category(c)[0] != "P")
                    if cand_conf >= 0.80 and norm and check_fn(norm) and (allow_single or script_chars >= 2):
                        gap_texts[g_idx] = norm

            _try_gap_pack("cjk", lambda s: bool(_CJK_CHAR_RE.search(s)), True)
            for script_pack in _EXTRA_SCRIPT_PACKS:
                _try_gap_pack(script_pack, lambda s, sp=script_pack: self._has_native_script(sp, s), False)

            self._refine_arabic_gaps(crops, best_details, gap_tasks, gap_texts)

            for g_idx, raw_gap in enumerate(gap_texts):
                if not raw_gap:
                    continue
                gt = gap_tasks[g_idx]
                line_i, rep_s, rep_e, prev_c, next_c = gt[0], gt[1], gt[2], gt[3], gt[4]
                clean = self._clean_gap_recovery_text(raw_gap, prev_c, next_c)
                if not clean:
                    continue
                if _CJK_CHAR_RE.search(clean):
                    has_recovered_cjk_gap[line_i] = True
                had_recovered_gap[line_i] = True
                orig_had_space = rep_e > rep_s
                prefix_sp = "" if prev_c in ("(", "[", "\"", "«") else " "
                suffix_sp = " " if (orig_had_space and next_c not in (")", "]", ";", ":", ",", ".")) else ""
                by_line.setdefault(line_i, []).append((rep_s, rep_e, prefix_sp + clean + suffix_sp))

                # Якщо відновлений проміжок лежить всередині `( <арабська>; <транслітерація> )`,
                # перечитуємо латинську транслітерацію після `;` через latin-модель.
                if has_latin and prev_c == "(":
                    det = best_details[line_i]
                    txt_l, _conf_l, spans_l, active_l = det
                    close_idx = txt_l.find(")", rep_e)
                    if close_idx > rep_e + 2:
                        span_s = rep_e
                        if txt_l[span_s] in (";", ",", ":"):
                            span_s += 1
                        while span_s < close_idx and txt_l[span_s].isspace():
                            span_s += 1
                        if close_idx > span_s + 1:
                            orig_span = txt_l[span_s:close_idx]
                            looks_suspicious = (
                                bool(_CYRILLIC_CHAR_RE.search(orig_span))
                                or _has_corrupted_latin_token(orig_span)
                                or ("/" in orig_span)
                            )
                            if looks_suspicious:
                                crop_l = crops[line_i]
                                cw_l = crop_l.shape[1]
                                pad_l = min(12, max(6, crop_l.shape[0] // 3))
                                sx1 = max(0, min(cw_l - 1, int(math.floor((spans_l[span_s][0] / active_l) * cw_l))))
                                sx2 = max(sx1, min(cw_l, int(math.ceil((spans_l[close_idx - 1][1] / active_l) * cw_l))))
                                if sx2 - sx1 >= 12:
                                    lat_crop = self._crop_horizontal_with_bg_pad(crop_l, sx1, sx2, pad_l, gt[11])
                                    lat_txt, lat_conf, _ls, _ll = self._recognize_crops_detailed([lat_crop], "latin")[0]
                                    lat_clean = lat_txt.strip().lstrip(";,:") .rstrip(")").strip()
                                    if (
                                        lat_conf >= 0.85
                                        and len(lat_clean) >= 2
                                        and bool(_LATIN_CHAR_RE.search(lat_clean))
                                        and not _CYRILLIC_CHAR_RE.search(lat_clean)
                                        and not _has_corrupted_latin_token(lat_clean)
                                    ):
                                        lead_sp = " " if (span_s > rep_e and txt_l[rep_e] in (";", ",", ":")) else ""
                                        by_line.setdefault(line_i, []).append((span_s, close_idx, lead_sp + lat_clean))

        # Step B: Ізольоване уточнення підозрілих змішаних/зіпсованих/піньїнь токенів.
        tok_tasks: List[Tuple[int, int, int, str, str, bool, np.ndarray]] = []
        for line_i, (crop, box, pack, det) in enumerate(zip(crops, raw_boxes, best_packs, best_details)):
            if getattr(box, "is_rotated", False) or pack not in ("eslav", "latin"):
                continue
            txt, _conf, spans, active_steps = det
            if crop is None or crop.ndim != 3 or crop.shape[1] < 16 or not txt or len(spans) != len(txt) or active_steps < 1.0:
                continue
            if int(crop.max()) - int(crop.min()) < 24:
                continue

            ch, cw = crop.shape[:2]
            pad_px = min(8, max(4, ch // 4))
            line_reps = by_line.get(line_i, ())
            line_lat_cnt = len(_LATIN_CHAR_RE.findall(txt))
            line_cyr_cnt = len(_CYRILLIC_CHAR_RE.findall(txt))
            lat_dominant_line = line_lat_cnt > line_cyr_cnt

            for m in re.finditer(r"\S+", txt):
                token_slices = self._split_slices_by_compound_separators(
                    txt,
                    self._split_token_across_gaps(m.start(), m.end(), line_reps),
                )
                for s_start, s_end in token_slices:
                    if s_end <= s_start:
                        continue
                    raw_tok = txt[s_start:s_end]
                    core = _trim_outer_punct(raw_tok)
                    if not core:
                        continue
                    has_cyr = bool(_CYRILLIC_CHAR_RE.search(core))
                    has_lat = bool(_LATIN_CHAR_RE.search(core))
                    mixed_scripts = has_cyr and has_lat
                    corrupted_or_lat_cyr = _has_corrupted_latin_token(core) or _looks_like_latinized_cyrillic(core)
                    all_cyr_lookalikes = has_cyr and all(ch_c in _CYR_TO_LAT for ch_c in _CYRILLIC_CHAR_RE.findall(core))
                    cjk_pinyin_paren = (
                        has_recovered_cjk_gap[line_i]
                        and raw_tok.startswith("(")
                        and raw_tok.endswith(")")
                        and (has_lat or all_cyr_lookalikes)
                    )
                    should_refine = (
                        cjk_pinyin_paren
                        or corrupted_or_lat_cyr
                        or (mixed_scripts and (had_recovered_gap[line_i] or lat_dominant_line))
                    )
                    if not should_refine:
                        continue

                    t_s = spans[s_start][0]
                    t_e = spans[s_end - 1][1]
                    wx1 = max(0, int(math.floor((t_s / active_steps) * cw)) - pad_px)
                    wx2 = min(cw, int(math.ceil((t_e / active_steps) * cw)) + pad_px)
                    if wx2 - wx1 >= 8:
                        tok_tasks.append((line_i, s_start, s_end, raw_tok, core, cjk_pinyin_paren, crop[:, wx1:wx2]))

        line_gained_cyr = [False] * len(crops)
        if tok_tasks:
            tok_crops = [t[6] for t in tok_tasks]
            eslav_tok_res = self._recognize_crops_detailed(tok_crops, "eslav")
            lat_tok_res = self._recognize_crops_detailed(tok_crops, "latin") if has_latin else None
            cjk_indices = [t_i for t_i, t in enumerate(tok_tasks) if t[5]]
            cjk_tok_map: Dict[int, Tuple[str, float, List[Tuple[int, int]], float]] = {}
            if cjk_indices and has_cjk:
                cjk_res = self._recognize_crops_detailed([tok_tasks[t_i][6] for t_i in cjk_indices], "cjk")
                for t_i, det_c in zip(cjk_indices, cjk_res):
                    cjk_tok_map[t_i] = det_c

            for t_i, (line_i, s_pos, e_pos, raw_tok, core_tok, is_cjk_pin, _tc) in enumerate(tok_tasks):
                cjk_cand = cjk_tok_map.get(t_i)
                if is_cjk_pin and cjk_cand is not None and cjk_cand[1] >= 0.88:
                    cc_trim = cjk_cand[0].strip()
                    if cc_trim and not _CYRILLIC_CHAR_RE.search(cc_trim) and not _CJK_CHAR_RE.search(cc_trim):
                        by_line.setdefault(line_i, []).append((s_pos, e_pos, self._preserve_outer_punct(raw_tok, cc_trim)))
                        continue

                es_txt, es_conf, _es_s, _es_l = eslav_tok_res[t_i]
                es_trim = es_txt.strip()
                es_core = _trim_outer_punct(es_trim)
                if (
                    es_conf >= 0.85
                    and es_core
                    and _has_unique_cyrillic(es_core)
                    and not _LATIN_CHAR_RE.search(es_core)
                    and not _has_corrupted_latin_token(es_core)
                    and abs(len(es_core) - len(core_tok)) <= max(3, len(core_tok) // 2)
                ):
                    by_line.setdefault(line_i, []).append((s_pos, e_pos, self._preserve_outer_punct(raw_tok, es_trim)))
                    line_gained_cyr[line_i] = True
                    continue

                cyrillic_dominant = _count_unique_cyrillic(core_tok) > _count_unique_latin(core_tok)
                if lat_tok_res is not None:
                    lat_txt, lat_conf, _ls, _ll = lat_tok_res[t_i]
                    lc_trim = lat_txt.strip()
                    lc_core = _trim_outer_punct(lc_trim).strip()

                    # Сусідні штрихи можуть знижувати впевненість на короткому змішаному токені.
                    # Якщо латинська модель уже побачила діакритику, повторюємо розпізнавання з вужчим кропом.
                    tc = tok_tasks[t_i][6]
                    if (
                        cyrillic_dominant
                        and lat_conf < 0.95
                        and _LATIN_DIACRITIC_RE.search(lc_core)
                        and tc.shape[1] > 16
                    ):
                        trim_px = min(8, max(4, tc.shape[0] // 5))
                        tight_crop = tc[:, trim_px:-trim_px]
                        if tight_crop.shape[1] >= 8:
                            tight_txt, tight_conf, _ts, _tl = self._recognize_crops_detailed([tight_crop], "latin")[0]
                            tight_trim = tight_txt.strip()
                            tight_core = _trim_outer_punct(tight_trim).strip()
                            if tight_conf > lat_conf and _LATIN_DIACRITIC_RE.search(tight_core):
                                lc_trim = tight_trim
                                lc_core = tight_core
                                lat_conf = tight_conf

                    # Кириличне читання лишається пріоритетним, крім дуже впевненого латинського варіанта
                    # з діакритикою, який є сильним доказом транслітерації, а не помилкою латиниці.
                    strong_latin_diacritic = (
                        lat_conf >= 0.95
                        and _LATIN_DIACRITIC_RE.search(lc_core)
                        and abs(len(lc_core) - len(core_tok)) <= max(2, len(core_tok) // 2)
                    )
                    if (
                        (not cyrillic_dominant or strong_latin_diacritic)
                        and lc_core
                        and not _CYRILLIC_CHAR_RE.search(lc_core)
                        and not _has_corrupted_latin_token(lc_core)
                    ):
                        replacement = lc_core if strong_latin_diacritic else lc_trim
                        by_line.setdefault(line_i, []).append(
                            (s_pos, e_pos, self._preserve_outer_punct(raw_tok, replacement))
                        )

        # Step C: Апгрейд діакритики для неперервних латинських фрагментів (>= 3 слів) у змішаних рядках.
        if has_latin:
            span_tasks: List[Tuple[int, int, int, str, np.ndarray]] = []
            for line_i, (crop, box, pack, det) in enumerate(zip(crops, raw_boxes, best_packs, best_details)):
                if getattr(box, "is_rotated", False) or pack != "eslav" or had_recovered_gap[line_i]:
                    continue
                txt, _conf, spans, active_steps = det
                if crop is None or crop.ndim != 3 or not txt or len(spans) != len(txt) or active_steps < 1.0:
                    continue
                if int(crop.max()) - int(crop.min()) < 24:
                    continue
                if not (line_gained_cyr[line_i] or _CYRILLIC_CHAR_RE.search(txt)):
                    continue

                ch, cw = crop.shape[:2]
                pad_px = min(8, max(4, ch // 4))
                line_reps = by_line.get(line_i, ())
                run_s = -1
                run_e = -1
                run_cnt = 0

                def _flush_run(
                    line_i_: int = line_i,
                    txt_: str = txt,
                    crop_: np.ndarray = crop,
                    spans_: Sequence[Tuple[int, int]] = spans,
                    active_steps_: float = active_steps,
                    cw_: int = cw,
                    pad_px_: int = pad_px,
                    line_reps_: Sequence[Tuple[int, int, str]] = line_reps,
                ) -> None:
                    nonlocal run_s, run_e, run_cnt
                    if run_cnt >= 3 and run_s >= 0 and run_e > run_s:
                        if not any(run_s < oe and os_pos < run_e for os_pos, oe, _ in line_reps_):
                            ts = spans_[run_s][0]
                            te = spans_[run_e - 1][1]
                            wx1 = max(0, int(math.floor((ts / active_steps_) * cw_)) - pad_px_)
                            wx2 = min(cw_, int(math.ceil((te / active_steps_) * cw_)) + pad_px_)
                            if wx2 - wx1 >= 24:
                                span_tasks.append((line_i_, run_s, run_e, txt_[run_s:run_e], crop_[:, wx1:wx2]))
                    run_s = -1
                    run_e = -1
                    run_cnt = 0

                for m in re.finditer(r"\S+", txt):
                    ms, me = m.start(), m.end()
                    blocked = any(ms < oe and os_pos < me for os_pos, oe, _ in line_reps)
                    val = m.group(0)
                    pure_lat = (
                        not blocked
                        and bool(_LATIN_CHAR_RE.search(val))
                        and not _CYRILLIC_CHAR_RE.search(val)
                        and not _has_corrupted_latin_token(val)
                        and not _looks_like_latinized_cyrillic(_trim_outer_punct(val))
                    )
                    if pure_lat:
                        if run_s < 0:
                            run_s = ms
                        run_e = me
                        run_cnt += 1
                    else:
                        _flush_run()
                _flush_run()

            if span_tasks:
                lat_spans_res = self._recognize_crops_detailed([s[4] for s in span_tasks], "latin")
                for (line_i, s_pos, e_pos, orig_span, _sc), (cand_raw, lat_conf, _ls, _ll) in zip(span_tasks, lat_spans_res):
                    cand = cand_raw.strip()
                    if (
                        not cand
                        or lat_conf < 0.92
                        or _CYRILLIC_CHAR_RE.search(cand)
                        or _has_corrupted_latin_token(cand)
                        or self._is_collapsed_spaces(orig_span, cand, 0.90, lat_conf)
                    ):
                        continue
                    if (
                        _count_latin_diacritics(cand) > _count_latin_diacritics(orig_span)
                        and abs(len(cand) - len(orig_span)) <= max(3, len(orig_span) // 6)
                    ):
                        by_line.setdefault(line_i, []).append((s_pos, e_pos, cand))

        return by_line

    @staticmethod
    def _has_large_ctc_gap(detail: Tuple[str, float, List[Tuple[int, int]], float]) -> bool:
        _txt, _conf, spans, seq_len = detail
        if not spans or seq_len < 8.0:
            return False
        lead_gap = float(spans[0][0]) / seq_len
        trail_gap = max(0.0, 1.0 - float(spans[-1][1]) / seq_len)
        if lead_gap >= 0.24 or trail_gap >= 0.24:
            return True
        for j in range(len(spans) - 1):
            if float(spans[j + 1][0] - spans[j][1]) / seq_len >= 0.24:
                return True
        return False

    @staticmethod
    def _is_collapsed_spaces(cur_txt: str, cand_txt: str, cur_conf: float, cand_conf: float) -> bool:
        cur_compact = re.sub(r"\s+", "", cur_txt).casefold()
        cand_compact = re.sub(r"\s+", "", cand_txt).casefold()
        return (
            len(cur_txt.split()) > len(cand_txt.split())
            and bool(cur_compact)
            and SequenceMatcher(None, cur_compact, cand_compact).ratio() >= 0.92
            and cand_conf < cur_conf + 0.06
        )

    @staticmethod
    def _normalize_script_text(pack: str, text: str) -> str:
        if pack == "arabic":
            return reverse_visual_rtl_to_logical(text)
        if pack == "korean":
            return unicodedata.normalize("NFC", text)
        return text

    @staticmethod
    def _has_native_script(pack: str, text: str) -> bool:
        if pack == "arabic":
            return bool(_ARABIC_CHAR_RE.search(text))
        if pack == "korean":
            return bool(_KOREAN_CHAR_RE.search(text))
        if pack == "devanagari":
            return bool(_DEVANAGARI_CHAR_RE.search(text))
        if pack == "thai":
            return bool(_THAI_CHAR_RE.search(text))
        if pack == "greek":
            return bool(_GREEK_CHAR_RE.search(text))
        return False

    @staticmethod
    def _count_native_script_chars(pack: str, text: str) -> int:
        if pack == "arabic":
            return len(_ARABIC_CHAR_RE.findall(text))
        if pack == "korean":
            return len(_KOREAN_CHAR_RE.findall(text))
        if pack == "devanagari":
            return len(_DEVANAGARI_CHAR_RE.findall(text))
        if pack == "thai":
            return len(_THAI_CHAR_RE.findall(text))
        if pack == "greek":
            return len(_GREEK_CHAR_RE.findall(text))
        return 0

    @staticmethod
    def _find_horizontal_edge_bands(crop: np.ndarray) -> List[Tuple[int, int]]:
        h, w = crop.shape[:2]
        if h < 10 or w < 4:
            return []
        lum = 0.114 * crop[:, :, 0] + 0.587 * crop[:, :, 1] + 0.299 * crop[:, :, 2]
        row_energy = np.abs(np.diff(lum, axis=1)).mean(axis=1)
        max_energy = float(row_energy.max())
        if max_energy < 8.0:
            return []

        thresh = max(3.5, max_energy * 0.24)
        raw: List[Tuple[int, int]] = []
        start = -1
        gap = 0
        for y in range(h):
            if float(row_energy[y]) >= thresh:
                if start < 0:
                    start = y
                gap = 0
            elif start >= 0:
                gap += 1
                if gap > 2:
                    raw.append((start, y - gap + 1))
                    start = -1
                    gap = 0
        if start >= 0:
            raw.append((start, h - gap))

        bands: List[Tuple[int, int]] = []
        for sy, ey in raw:
            if (ey - sy) < 10:
                continue
            bands.append((max(0, sy - 4), min(h, ey + 4)))
        return bands

    def _try_extract_dominant_band_from_tall_crops(
        self,
        pack: str,
        crops: List[np.ndarray],
        raw_boxes: Sequence[Any],
        details: List[Tuple[str, float, List[Tuple[int, int]], float]],
    ) -> None:
        band_candidates: List[Tuple[int, np.ndarray, bool]] = []
        for i, crop in enumerate(crops):
            if crop is None or crop.ndim != 3:
                continue
            ch, cw = crop.shape[:2]
            if ch < 56 or cw < 24 or details[i][1] >= 0.85 or (int(crop.max()) - int(crop.min())) < 24:
                continue
            is_rot = bool(getattr(raw_boxes[i], "is_rotated", False))
            for sy, ey in self._find_horizontal_edge_bands(crop):
                if (ey - sy) >= ch - 6:
                    continue
                sub = np.ascontiguousarray(crop[sy:ey, :])
                band_candidates.append((i, sub, False))
                if is_rot:
                    band_candidates.append((i, np.ascontiguousarray(sub[::-1, ::-1]), True))

        if not band_candidates:
            return

        cand_details = self._recognize_crops_detailed([c[1] for c in band_candidates], pack)
        best_by_crop: Dict[int, int] = {}
        for k, ((idx, _band_crop, _flipped), cand) in enumerate(zip(band_candidates, cand_details)):
            cand_txt, cand_conf, _cs, _cl = cand
            trimmed = cand_txt.strip()
            is_rot = bool(getattr(raw_boxes[idx], "is_rotated", False))
            if len(trimmed) < 3 or _is_repeating_geometric_noise(trimmed, cand_conf, is_rot, has_reliable_text=True):
                continue
            orig_conf = details[idx][1]
            if cand_conf < max(0.65, orig_conf + 0.12):
                continue
            if idx not in best_by_crop or cand_conf > cand_details[best_by_crop[idx]][1]:
                best_by_crop[idx] = k

        for idx, best_k in best_by_crop.items():
            crops[idx] = band_candidates[best_k][1]
            details[idx] = cand_details[best_k]
            if band_candidates[best_k][2] and hasattr(raw_boxes[idx], "angle_deg"):
                raw_boxes[idx].angle_deg = ((float(raw_boxes[idx].angle_deg) + 180.0 + 180.0) % 360.0) - 180.0

    def _try_re_recognize_without_box_frame(
        self,
        pack: str,
        crops: List[np.ndarray],
        raw_boxes: Sequence[Any],
        details: List[Tuple[str, float, List[Tuple[int, int]], float]],
    ) -> None:
        candidates: List[int] = []
        cleaned_crops: List[np.ndarray] = []
        for i, crop in enumerate(crops):
            if getattr(raw_boxes[i], "is_rotated", False) or details[i][1] >= 0.86:
                continue
            cleaned = _try_clean_enclosing_frame(crop)
            if cleaned is not None:
                candidates.append(i)
                cleaned_crops.append(cleaned)

        if not candidates:
            return

        rescanned = self._recognize_crops_detailed(cleaned_crops, pack)
        for k, idx in enumerate(candidates):
            orig_txt, orig_conf, _os, _ol = details[idx]
            cand_txt, cand_conf, _cs, _cl = rescanned[k]
            if not cand_txt or len(cand_txt.strip()) + 2 < len(orig_txt.strip()):
                continue
            if cand_conf >= orig_conf + 0.04:
                crops[idx] = cleaned_crops[k]
                details[idx] = rescanned[k]

    def _run_script_pack_on_indices(
        self,
        pack_name: str,
        crops: Sequence[np.ndarray],
        indices: Sequence[int],
        best_details: List[Tuple[str, float, List[Tuple[int, int]], float]],
        best_texts: List[str],
        best_confs: List[float],
        best_packs: List[str],
        matched_native: Optional[List[bool]] = None,
    ) -> None:
        if not indices:
            return
        pack_crops = [crops[i] for i in indices]
        pack_details = self._recognize_crops_detailed(pack_crops, pack_name)
        for idx_pos, (cand_txt, cand_conf, cand_spans, cand_seq) in zip(indices, pack_details):
            if not cand_txt:
                continue
            native_count = self._count_native_script_chars(pack_name, cand_txt)
            if native_count == 0:
                continue
            total_non_space = sum(1 for ch in cand_txt if not ch.isspace())
            cur_txt = best_texts[idx_pos]
            cur_conf = best_confs[idx_pos]
            if len(cur_txt) >= 5 and cur_conf >= 0.70 and (native_count < 2 or (native_count * 5) < (total_non_space * 2)):
                continue
            if cand_conf >= 0.65 and (
                not cur_txt
                or cand_conf > cur_conf + 0.02
                or (cur_conf < 0.85 and cand_conf >= cur_conf - 0.05)
                or len(cand_txt) > len(cur_txt) + 2
            ):
                normalized = self._normalize_script_text(pack_name, cand_txt)
                best_texts[idx_pos] = normalized
                best_confs[idx_pos] = cand_conf
                best_packs[idx_pos] = pack_name
                best_details[idx_pos] = (normalized, cand_conf, cand_spans, cand_seq)
                if matched_native is not None and cand_conf >= 0.82:
                    matched_native[idx_pos] = True

    def recognize_bgr(self, bgr_img: np.ndarray, lang_mode: str = "auto") -> Tuple[str, int]:
        """Розпізнає текст із BGR uint8 масиву й повертає `(text, elapsed_ms)`."""
        t0 = time.perf_counter()
        if bgr_img is None or bgr_img.ndim != 3 or bgr_img.shape[0] < 4 or bgr_img.shape[1] < 4:
            return "", 0

        padded_bgr, pad = self._prepare_padded_image(bgr_img)
        raw_boxes = self._detect_boxes_on_padded(padded_bgr)
        if not raw_boxes:
            h_p, w_p = padded_bgr.shape[:2]
            raw_boxes = [(max(0, pad - 4), max(0, pad - 4), min(w_p, w_p - pad + 4), min(h_p, h_p - pad + 4))]
        else:
            raw_boxes = self._split_merged_column_boxes(padded_bgr, raw_boxes)

        crops = [
            b.crop if getattr(b, "crop", None) is not None else padded_bgr[b[1] : b[3], b[0] : b[2]]
            for b in raw_boxes
        ]
        mode = str(lang_mode or "auto").strip().lower()
        has_latin = is_ocr_pack_installed("latin", self._models_dir)
        has_cjk = is_ocr_cjk_installed(self._models_dir)

        def _try_flipped_rotated(
            pack: str,
            details: List[Tuple[str, float, List[Tuple[int, int]], float]],
            subset_indices: Optional[Sequence[int]] = None,
            *,
            mutate_crops: bool = True,
        ) -> Dict[int, np.ndarray]:
            target_range = range(len(raw_boxes)) if subset_indices is None else subset_indices
            flip_indices = [
                idx
                for idx in target_range
                if getattr(raw_boxes[idx], "is_rotated", False)
                and (abs(float(getattr(raw_boxes[idx], "angle_deg", 0.0))) >= 55.0 or details[idx][1] < 0.85)
            ]
            if not flip_indices:
                return {}
            flipped_crops = [np.ascontiguousarray(crops[idx][::-1, ::-1]) for idx in flip_indices]
            flipped_details = self._recognize_crops_detailed(flipped_crops, pack)
            accepted_flips: Dict[int, np.ndarray] = {}
            for idx, flip_crop, flip_det in zip(flip_indices, flipped_crops, flipped_details):
                orig_txt, orig_conf, _os, _ol = details[idx]
                ftxt, fconf, _fs, _fl = flip_det
                if ftxt and (fconf > orig_conf + 0.03 or (not orig_txt and ftxt)):
                    crop_i = crops[idx]
                    aspect = float(crop_i.shape[1]) / max(1.0, float(crop_i.shape[0]))
                    if aspect >= 3.0 and sum(1 for ch in ftxt if ch.isalnum()) < 2:
                        continue
                    accepted_flips[idx] = flip_crop
                    details[idx] = flip_det
                    if mutate_crops:
                        crops[idx] = flip_crop
                        if hasattr(raw_boxes[idx], "angle_deg"):
                            raw_boxes[idx].angle_deg = ((float(raw_boxes[idx].angle_deg) + 360.0) % 360.0) - 180.0
            return accepted_flips

        explicit_packs = ("eslav", "latin", "cjk") + _EXTRA_SCRIPT_PACKS
        if mode in explicit_packs:
            chosen_pack = mode if (mode == "eslav" or is_ocr_pack_installed(mode, self._models_dir)) else "eslav"
            det_recs = list(self._recognize_crops_detailed(crops, chosen_pack))
            _try_flipped_rotated(chosen_pack, det_recs)
            if chosen_pack in ("eslav", "latin"):
                self._try_extract_dominant_band_from_tall_crops(chosen_pack, crops, raw_boxes, det_recs)
                self._try_re_recognize_without_box_frame(chosen_pack, crops, raw_boxes, det_recs)
            det_texts = [t for t, _c, _s, _l in det_recs]
            det_confs = [c for _t, c, _s, _l in det_recs]
            has_rel_exp = any(c >= 0.85 and len(t.strip()) >= 4 for t, c in zip(det_texts, det_confs))
            line_boxes = []
            for b, crop, (txt, conf, spans, seq_len) in zip(raw_boxes, crops, det_recs):
                p_reps = _find_merged_paren_replacements(crop, txt, spans, seq_len)
                extra_reps = [
                    _find_zero_to_o_replacements(crop, txt, spans, seq_len),
                    _find_hotkey_case_replacements(crop, txt, spans, seq_len),
                ]
                if chosen_pack == "eslav":
                    extra_reps.append(_find_cyrillic_i_replacements(crop, txt, spans, seq_len))
                for rep_list in extra_reps:
                    for rs, re_pos, r_txt in rep_list:
                        if not any(rs < oe and os_pos < re_pos for os_pos, oe, _ in p_reps):
                            p_reps.append((rs, re_pos, r_txt))
                if p_reps:
                    txt = self._apply_replacements(txt, p_reps)
                txt = self._normalize_script_text(chosen_pack, txt)
                if chosen_pack in ("eslav", "latin"):
                    txt = repair_standalone_cyrillic_connectors(repair_mixed_script_homoglyphs(txt))
                txt = normalize_ellipsis_artifacts(txt).strip()
                if _is_repeating_geometric_noise(
                    txt, conf, bool(getattr(b, "is_rotated", False)), has_rel_exp
                ):
                    continue
                lb = getattr(b, "layout_box", None) or (b[0], b[1], b[2], b[3])
                lh = int(getattr(b, "layout_h", 0) or 0)
                line_h = lh if lh > 0 else (int(crop.shape[0]) if getattr(b, "is_rotated", False) else max(1, lb[3] - lb[1]))
                line_boxes.append(
                    OcrLineBox(
                        x1=lb[0],
                        y1=lb[1],
                        x2=lb[2],
                        y2=lb[3],
                        text=txt,
                        conf=conf,
                        pack=chosen_pack,
                        line_h=line_h,
                        angle_deg=float(getattr(b, "angle_deg", 0.0)),
                    )
                )
        else:
            eslav_details = list(self._recognize_crops_detailed(crops, "eslav"))
            _try_flipped_rotated("eslav", eslav_details)
            self._try_extract_dominant_band_from_tall_crops("eslav", crops, raw_boxes, eslav_details)
            self._try_re_recognize_without_box_frame("eslav", crops, raw_boxes, eslav_details)
            best_details = list(eslav_details)
            best_texts = [t for t, _c, _s, _l in eslav_details]
            best_confs = [c for _t, c, _s, _l in eslav_details]
            best_packs = ["eslav"] * len(crops)

            def _has_reliable_text(texts: Sequence[str], confs: Sequence[float]) -> bool:
                return any(c >= 0.85 and len(t.strip()) >= 4 for t, c in zip(texts, confs))

            def _page_has_greek(texts: Sequence[str], confs: Sequence[float]) -> bool:
                return any(c >= 0.75 and len(_GREEK_CHAR_RE.findall(t)) >= 2 for t, c in zip(texts, confs))

            def _median_reliable_height(texts: Sequence[str], confs: Sequence[float]) -> float:
                hs = [
                    float(crops[i].shape[0])
                    for i, (t, c) in enumerate(zip(texts, confs))
                    if c >= 0.85 and len(t.strip()) >= 4 and crops[i].ndim >= 2
                ]
                if not hs:
                    return 20.0
                hs.sort()
                return hs[len(hs) // 2]

            if has_latin:
                lat_indices = [
                    i
                    for i, (txt, conf, _s, _l) in enumerate(eslav_details)
                    if (not txt or not _CYRILLIC_CHAR_RE.search(txt))
                    or (conf < 0.90 and not _has_unique_cyrillic(txt))
                    or is_predominantly_latin_with_stray_cyrillic(txt)
                ]
                if lat_indices:
                    lat_crops = [crops[i] for i in lat_indices]
                    lat_details = self._recognize_crops_detailed(lat_crops, "latin")
                    for idx_pos, (lat_txt, lat_conf, lat_spans, lat_seq) in zip(lat_indices, lat_details):
                        if not lat_txt:
                            continue
                        cur_txt = best_texts[idx_pos]
                        cur_conf = best_confs[idx_pos]
                        has_unique_cyr = _has_unique_cyrillic(cur_txt)
                        pred_latin_stray = is_predominantly_latin_with_stray_cyrillic(cur_txt)
                        latin_collapsed_spaces = (
                            not _LATIN_DIACRITIC_RE.search(lat_txt)
                            and self._is_collapsed_spaces(cur_txt, lat_txt, cur_conf, lat_conf)
                        )
                        latin_corrupted = _has_corrupted_latin_token(lat_txt)
                        has_lat_cyr = _contains_latinized_cyrillic_token(cur_txt)
                        reject_for_cyr = (bool(_CYRILLIC_CHAR_RE.search(cur_txt)) or has_lat_cyr) and (
                            latin_corrupted or len(lat_txt) <= len(cur_txt) - 3 or has_lat_cyr
                        )
                        if (
                            not latin_collapsed_spaces
                            and not reject_for_cyr
                            and not (latin_corrupted and lat_conf < cur_conf + 0.05)
                            and (
                                (
                                    not _CYRILLIC_CHAR_RE.search(cur_txt)
                                    and (
                                        lat_conf >= cur_conf - 0.01
                                        or (bool(_LATIN_DIACRITIC_RE.search(lat_txt)) and lat_conf >= cur_conf - 0.03)
                                    )
                                )
                                or (not has_unique_cyr and lat_conf > cur_conf + 0.04)
                                or (
                                    pred_latin_stray
                                    and not _CYRILLIC_CHAR_RE.search(lat_txt)
                                    and lat_conf >= cur_conf - 0.03
                                )
                            )
                        ):
                            best_texts[idx_pos] = lat_txt
                            best_confs[idx_pos] = lat_conf
                            best_packs[idx_pos] = "latin"
                            best_details[idx_pos] = (lat_txt, lat_conf, lat_spans, lat_seq)

                word_reps = self._collect_mixed_latin_replacements(crops, best_packs, eslav_details)
            else:
                word_reps = {}

            had_recovered_gap = [False] * len(crops)
            mixed_reps = self._collect_mixed_and_gap_replacements(
                crops, raw_boxes, best_packs, best_details, has_latin, has_cjk, had_recovered_gap
            )

            for line_i, (crop, detail) in enumerate(zip(crops, best_details)):
                d_txt, _d_conf, d_spans, d_seq = detail
                merged_reps = list(mixed_reps.get(line_i, ()))
                for rs, re_pos, r_txt in word_reps.get(line_i, ()):
                    if not any(rs < oe and os_pos < re_pos for os_pos, oe, _ in merged_reps):
                        merged_reps.append((rs, re_pos, r_txt))
                for rep_list in (
                    _find_merged_paren_replacements(crop, d_txt, d_spans, d_seq),
                    _find_zero_to_o_replacements(crop, d_txt, d_spans, d_seq),
                    _find_hotkey_case_replacements(crop, d_txt, d_spans, d_seq),
                    _find_cyrillic_i_replacements(crop, d_txt, d_spans, d_seq),
                ):
                    for rs, re_pos, r_txt in rep_list:
                        if not any(rs < oe and os_pos < re_pos for os_pos, oe, _ in merged_reps):
                            merged_reps.append((rs, re_pos, r_txt))
                if merged_reps:
                    best_texts[line_i] = self._apply_replacements(best_texts[line_i], merged_reps)

            has_rel_after_lat = _has_reliable_text(best_texts, best_confs)
            greek_after_lat = _page_has_greek(best_texts, best_confs)
            med_h_after_lat = _median_reliable_height(best_texts, best_confs)

            if has_cjk:
                cjk_indices: List[int] = []
                for i, (txt, conf, crop, e_det) in enumerate(zip(best_texts, best_confs, crops, eslav_details)):
                    ch, cw = crop.shape[:2]
                    aspect = float(cw) / max(1.0, float(ch))
                    ang_i = float(getattr(raw_boxes[i], "angle_deg", 0.0))
                    if _is_likely_small_square_icon(
                        raw_boxes[i], crop, txt, e_det[0], conf, ang_i, has_rel_after_lat, med_h_after_lat, greek_after_lat
                    ):
                        continue
                    has_large_gap = (not had_recovered_gap[i]) and self._has_large_ctc_gap(e_det)
                    if (
                        not txt
                        or conf < 0.82
                        or has_large_gap
                        or (len(txt) <= 2 and aspect >= 2.2 and conf < 0.94)
                    ):
                        cjk_indices.append(i)
                if cjk_indices:
                    cjk_crops = [crops[i] for i in cjk_indices]
                    cjk_details = list(self._recognize_crops_detailed(cjk_crops, "cjk"))
                    # Перевіряємо розворот на 180° для повернутих/вертикальних CJK-рядків
                    cjk_full_details = list(best_details)
                    for k_pos, orig_i in enumerate(cjk_indices):
                        cjk_full_details[orig_i] = cjk_details[k_pos]
                    cjk_flipped_map = _try_flipped_rotated(
                        "cjk", cjk_full_details, subset_indices=cjk_indices, mutate_crops=False
                    )

                    for orig_i in cjk_indices:
                        cjk_txt, cjk_conf, cjk_spans, cjk_seq = cjk_full_details[orig_i]
                        if not cjk_txt:
                            continue
                        cur_txt = best_texts[orig_i]
                        cur_conf = best_confs[orig_i]
                        has_cjk_chars = bool(_CJK_CHAR_RE.search(cjk_txt))
                        has_unique_cyr = _has_unique_cyrillic(cur_txt)
                        cjk_collapsed = self._is_collapsed_spaces(cur_txt, cjk_txt, cur_conf, cjk_conf)
                        dropped_spanish_inv = ("¡" in cur_txt and "¡" not in cjk_txt) or (
                            "¿" in cur_txt and "¿" not in cjk_txt
                        )
                        if has_rel_after_lat and cur_txt.strip() == "+" and cjk_txt.strip() == "十" and cjk_conf < 0.92:
                            continue
                        if (
                            has_cjk_chars
                            and cjk_conf >= 0.65
                            and (
                                not cur_txt
                                or len(cjk_txt) > len(cur_txt)
                                or cjk_conf >= cur_conf - 0.05
                                or cur_conf < 0.88
                            )
                        ) or (
                            cjk_conf > cur_conf + 0.06
                            and (not has_unique_cyr or cur_conf < 0.55)
                            and not cjk_collapsed
                            and not dropped_spanish_inv
                        ):
                            best_texts[orig_i] = cjk_txt
                            best_confs[orig_i] = cjk_conf
                            best_packs[orig_i] = "cjk"
                            best_details[orig_i] = (cjk_txt, cjk_conf, cjk_spans, cjk_seq)
                            if orig_i in cjk_flipped_map:
                                crops[orig_i] = cjk_flipped_map[orig_i]
                                if hasattr(raw_boxes[orig_i], "angle_deg"):
                                    raw_boxes[orig_i].angle_deg = (
                                        (float(raw_boxes[orig_i].angle_deg) + 360.0) % 360.0
                                    ) - 180.0

            if is_ocr_pack_installed("greek", self._models_dir):
                greek_hints = [i for i, txt in enumerate(best_texts) if _GREEK_CHAR_RE.search(txt)]
                if greek_hints:
                    self._run_script_pack_on_indices(
                        "greek", crops, greek_hints, best_details, best_texts, best_confs, best_packs
                    )

            unresolved_indices: List[int] = []
            for i, (txt, conf, crop, e_det) in enumerate(zip(best_texts, best_confs, crops, eslav_details)):
                ch, cw = crop.shape[:2]
                aspect = float(cw) / max(1.0, float(ch))
                ang_i = float(getattr(raw_boxes[i], "angle_deg", 0.0))
                if _is_likely_small_square_icon(
                    raw_boxes[i], crop, txt, e_det[0], conf, ang_i, has_rel_after_lat, med_h_after_lat, greek_after_lat
                ):
                    continue
                resolved_known = (
                    bool(_CJK_CHAR_RE.search(txt))
                    or _has_unique_cyrillic(txt)
                    or best_packs[i] == "greek"
                )
                if not resolved_known and not had_recovered_gap[i] and (
                    not txt
                    or conf < 0.85
                    or self._has_large_ctc_gap(e_det)
                    or (len(txt) <= 2 and aspect >= 2.2 and conf < 0.94)
                ):
                    unresolved_indices.append(i)

            if unresolved_indices:
                matched_native = [False] * len(crops)
                for script_pack in _EXTRA_SCRIPT_PACKS:
                    if not is_ocr_pack_installed(script_pack, self._models_dir):
                        continue
                    pending = [i for i in unresolved_indices if not matched_native[i]]
                    if not pending:
                        break
                    self._run_script_pack_on_indices(
                        script_pack,
                        crops,
                        pending,
                        best_details,
                        best_texts,
                        best_confs,
                        best_packs,
                        matched_native=matched_native,
                    )

            page_has_ukrainian = any(
                t and _has_unique_cyrillic(t) and any(ch in t for ch in "іІїЇєЄґҐ")
                for t in best_texts
            )
            for i, pk in enumerate(best_packs):
                if pk in ("eslav", "latin"):
                    best_texts[i] = repair_standalone_cyrillic_connectors(
                        repair_mixed_script_homoglyphs(best_texts[i]),
                        page_has_ukrainian=page_has_ukrainian,
                    )
                best_texts[i] = normalize_ellipsis_artifacts(best_texts[i]).strip()

            has_reliable_box = _has_reliable_text(best_texts, best_confs)
            page_has_greek = _page_has_greek(best_texts, best_confs)
            median_reliable_h = _median_reliable_height(best_texts, best_confs)
            line_boxes = []
            for i, (b, crop, txt, conf, pk) in enumerate(zip(raw_boxes, crops, best_texts, best_confs, best_packs)):
                s_txt = txt.strip()
                crop_h = int(crop.shape[0]) if crop.ndim >= 2 else max(1, b[3] - b[1])
                eslav_txt = eslav_details[i][0].strip() if i < len(eslav_details) else ""
                ang_i = float(getattr(b, "angle_deg", 0.0))

                if _is_likely_small_square_icon(
                    b, crop, s_txt, eslav_txt, conf, ang_i, has_reliable_box, median_reliable_h, page_has_greek
                ) or _is_visual_row_icon(
                    raw_boxes, crops, best_texts, best_confs, i, has_reliable_box, median_reliable_h
                ) or _is_repeating_geometric_noise(
                    s_txt, conf, bool(getattr(b, "is_rotated", False)), has_reliable_box
                ):
                    continue
                if has_reliable_box and s_txt and (
                    conf < 0.42
                    or (conf < 0.58 and len(s_txt) <= 4 and crop_h <= 24)
                    or (conf < 0.66 and len(s_txt) <= 3 and crop_h <= 20)
                ):
                    continue
                lb = getattr(b, "layout_box", None) or (b[0], b[1], b[2], b[3])
                lh = int(getattr(b, "layout_h", 0) or 0)
                line_h = lh if lh > 0 else (int(crop.shape[0]) if getattr(b, "is_rotated", False) else max(1, lb[3] - lb[1]))
                line_boxes.append(
                    OcrLineBox(
                        x1=lb[0],
                        y1=lb[1],
                        x2=lb[2],
                        y2=lb[3],
                        text=txt,
                        conf=conf,
                        pack=pk,
                        line_h=line_h,
                        angle_deg=ang_i,
                    )
                )

        final_text = join_ocr_lines(line_boxes)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return final_text, elapsed_ms

    def recognize_qimage(self, qimg: Any, lang_mode: str = "auto") -> Tuple[str, int]:
        """Розпізнає текст безпосередньо з Qt QImage та повертає `(text, elapsed_ms)`."""
        bgr = qimage_to_bgr_array(qimg)
        return self.recognize_bgr(bgr, lang_mode=lang_mode)


ocr_engine = OcrEngine()
