"""
core/ocr_engine.py — Офлайн багатомовний OCR екрана на базі PP-OCRv5 (ONNX Runtime).

Працює без нових pip-залежностей (через onnxruntime + numpy + scipy + PySide6.QtGui):
- `base` (~20.6 МБ): детектор рядків `PP-OCRv5_mobile_det` + розпізнавач `eslav`
  (українська, російська, білоруська, болгарська, англійська та цифри в одному проході)
  + розпізнавач `latin` (німецька, польська, французька, іспанська та 30+ мов із діакритикою).
- `cjk` (~16.6 МБ, опційно): китайська (спрощена/традиційна), японська та англійська.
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
        "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/latin/rec.onnx",
        7_862_832,
        "Latin Multilingual OCR",
    ),
    (
        "latin_dict.txt",
        "https://huggingface.co/monkt/paddleocr-onnx/resolve/main/languages/latin/dict.txt",
        1_634,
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

_ALL_MODEL_FILES: Tuple[Tuple[str, str, int, str], ...] = _BASE_MODEL_FILES + _CJK_MODEL_FILES

_OCR_FILE_SHA256: Dict[str, str] = {
    "ppocrv5_mobile_det.onnx": "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d",
    "eslav_rec.onnx": "dc6bf0e855247decce214ba6dae5bc135fa0ad725a5918a7fcfb59fad6c9cdee",
    "eslav_dict.txt": "3e95f1581557162870cacdba5af91a4c6be2890710d395b0c3c7578e7ee5e6eb",
    "latin_rec.onnx": "614ffc2d6d3902d360fad7f1b0dd455ee45e877069d14c4e51a99dc4ef144409",
    "latin_dict.txt": "3c0a8a79b612653c25f765271714f71281e4e955962c153e272b7b8c1d2b13ff",
    "cjk_rec.onnx": "da72dc72ca4dc220df0dfde68c1dedc31c58d3e76a25871122e5056227d50092",
    "cjk_inference.yml": "5dfeb2777f6d0db8177d8128a8acfcf6e6276dc4ac73ea3bf0dc06d6a5e85d8e",
}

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
_LATIN_CHAR_RE = re.compile(r"[A-Za-z\u00C0-\u024F]")
_LATIN_DIACRITIC_RE = re.compile(r"[\u00C0-\u024F]")
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")
_WORD_SPAN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u0400-\u04FF]+")
_HOMOGLYPH_SPAN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u0400-\u04FF0-9]+")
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


class _DetectedBox(tuple):
    """4-кортеж `(x1, y1, x2, y2)` із опційним вирівняним кропом для похилого тексту."""

    crop: Optional[np.ndarray]
    angle_deg: float
    is_rotated: bool

    def __new__(
        cls,
        coords: Tuple[int, int, int, int],
        *,
        crop: Optional[np.ndarray] = None,
        angle_deg: float = 0.0,
        is_rotated: bool = False,
    ) -> "_DetectedBox":
        obj = super().__new__(cls, coords)
        obj.crop = crop
        obj.angle_deg = float(angle_deg)
        obj.is_rotated = bool(is_rotated)
        return obj


def is_ocr_base_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено базовий пакет OCR (детектор + eslav + latin)."""
    root = models_dir or OCR_MODELS_DIR
    return all((root / fname).is_file() and (root / fname).stat().st_size > 0 for fname, _, _, _ in _BASE_MODEL_FILES)


def is_ocr_cjk_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено додатковий пакет азійських мов (CJK)."""
    root = models_dir or OCR_MODELS_DIR
    has_onnx = (root / "cjk_rec.onnx").is_file() and (root / "cjk_rec.onnx").stat().st_size > 0
    has_dict = (
        ((root / "cjk_dict.txt").is_file() and (root / "cjk_dict.txt").stat().st_size > 0)
        or ((root / "cjk_inference.yml").is_file() and (root / "cjk_inference.yml").stat().st_size > 0)
    )
    return has_onnx and has_dict


def is_ocr_installed(models_dir: Optional[Path] = None) -> bool:
    """Перевіряє, чи встановлено повний набір OCR-моделей для всіх мов."""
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
    if dict_path.is_file() and dict_path.stat().st_size > 0:
        return [line.rstrip("\r\n") for line in dict_path.read_text(encoding="utf-8", errors="replace").splitlines()]
    if yml_fallback is not None and yml_fallback.is_file():
        chars = _extract_yaml_character_dict(yml_fallback.read_text(encoding="utf-8", errors="replace"))
        if chars:
            try:
                dict_path.write_text("\n".join(chars) + "\n", encoding="utf-8")
            except OSError:
                pass
            return chars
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

    if (root / "cjk_inference.yml").is_file() and not (root / "cjk_dict.txt").is_file():
        _load_dict_chars(root / "cjk_dict.txt", yml_fallback=root / "cjk_inference.yml")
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
    if pack in ("all", "cjk"):
        names.extend(f for f, _, _, _ in _CJK_MODEL_FILES)
        names.append("cjk_dict.txt")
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


def sort_boxes_reading_order(boxes: Sequence[OcrLineBox]) -> List[List[OcrLineBox]]:
    """Групує прямокутники у візуальні рядки (зверху вниз, зліва направо)."""
    if not boxes:
        return []
    heights = sorted(b.line_h if b.line_h > 0 else max(1, b.y2 - b.y1) for b in boxes)
    median_h = heights[len(heights) // 2]
    row_tol = max(6.0, median_h * 0.55)

    ordered = sorted(boxes, key=lambda b: ((b.y1 + b.y2) * 0.5, b.x1))
    rows: List[List[OcrLineBox]] = []
    row_centers: List[float] = []
    for box in ordered:
        cy = (box.y1 + box.y2) * 0.5
        placed = False
        for i in range(len(rows) - 1, -1, -1):
            if abs(cy - row_centers[i]) <= row_tol:
                has_x_overlap = any(
                    (min(box.x2, item.x2) - max(box.x1, item.x1))
                    > 0.35 * max(1, min(box.x2 - box.x1, item.x2 - item.x1))
                    for item in rows[i]
                )
                if has_x_overlap:
                    continue
                rows[i].append(box)
                row_centers[i] = sum((item.y1 + item.y2) * 0.5 for item in rows[i]) / len(rows[i])
                placed = True
                break
        if not placed:
            rows.append([box])
            row_centers.append(cy)

    for row in rows:
        row.sort(key=lambda b: b.x1)
    return rows


def join_ocr_lines(boxes: Sequence[OcrLineBox]) -> str:
    """Склеює розпізнані блоки в охайний багаторядковий текст у порядку читання."""
    rows = sort_boxes_reading_order(boxes)
    lines: List[str] = []
    for row in rows:
        parts = [repair_mixed_script_homoglyphs(b.text.strip()) for b in row if b.text and b.text.strip()]
        if parts:
            lines.append(" ".join(parts))
    return "\n".join(lines)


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
                if pack == "cjk":
                    onnx_path = self._models_dir / "cjk_rec.onnx"
                    chars = _load_dict_chars(
                        self._models_dir / "cjk_dict.txt",
                        yml_fallback=self._models_dir / "cjk_inference.yml",
                    )
                elif pack == "latin":
                    onnx_path = self._models_dir / "latin_rec.onnx"
                    chars = _load_dict_chars(self._models_dir / "latin_dict.txt")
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
        ratio = 960.0 / max_side if max_side > 960 else 1.0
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
            score = float(prob_map[sl][sub_mask].mean())
            if score < 0.50:
                continue

            x1 = int(np.floor(xs.start * scale_x))
            y1 = int(np.floor(ys.start * scale_y))
            x2 = int(np.ceil(xs.stop * scale_x))
            y2 = int(np.ceil(ys.stop * scale_y))
            box_h = max(4, y2 - y1)
            pad_y = max(5, int(round(box_h * 0.38)))
            pad_x = max(6, int(round(box_h * 0.48)))
            bx1 = max(0, x1 - pad_x)
            by1 = max(0, y1 - pad_y)
            bx2 = min(w_p, x2 + pad_x)
            by2 = min(h_p, y2 + pad_y)
            if bx2 - bx1 < 6 or by2 - by1 < 6:
                continue

            mrect = _min_area_rect_from_mask(sub_mask, xs.start, ys.start, scale_x, scale_y)
            warped_crop: Optional[np.ndarray] = None
            rot_angle = 0.0
            is_rotated = False
            if mrect is not None:
                u, v, u_min, u_max, v_min, v_max, angle_deg = mrect
                len_u = max(4.0, u_max - u_min)
                len_v = max(4.0, v_max - v_min)
                if abs(angle_deg) >= 4.0 and (len_u / len_v >= 1.35 or abs(angle_deg) >= 55.0):
                    pad_v = max(5.0, len_v * 0.60)
                    pad_u = max(6.0, len_v * 0.55)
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

            if is_rotated and warped_crop is not None:
                boxes.append(
                    _DetectedBox((bx1, by1, bx2, by2), crop=warped_crop, angle_deg=rot_angle, is_rotated=True)
                )
            else:
                boxes.append((bx1, by1, bx2, by2))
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

        # Групуємо схожі за шириною рядки, щоб не роздувати короткі слова зайвим padding
        prepared.sort(key=lambda item: item[1].shape[2])
        results: List[Tuple[str, float, List[Tuple[int, int]], float]] = [("", 0.0, [], 1.0)] * len(crops)
        batch_size = 16

        for start in range(0, len(prepared), batch_size):
            chunk = prepared[start : start + batch_size]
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

    def _refine_mixed_latin_words(
        self,
        crops: Sequence[np.ndarray],
        best_texts: List[str],
        best_packs: Sequence[str],
        eslav_details: Sequence[Tuple[str, float, List[Tuple[int, int]], float]],
    ) -> None:
        """Уточнює англійські/латинські слова всередині кириличних рядків через `latin` модель."""
        replacements_by_line = self._collect_mixed_latin_replacements(crops, best_packs, eslav_details)
        for line_i, reps in replacements_by_line.items():
            cur = best_texts[line_i]
            for s_pos, e_pos, new_w in sorted(reps, key=lambda x: x[0], reverse=True):
                cur = cur[:s_pos] + new_w + cur[e_pos:]
            best_texts[line_i] = cur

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

        crops = [
            b.crop if getattr(b, "crop", None) is not None else padded_bgr[b[1] : b[3], b[0] : b[2]]
            for b in raw_boxes
        ]
        mode = str(lang_mode or "auto").strip().lower()
        has_latin = (self._models_dir / "latin_rec.onnx").is_file()
        has_cjk = is_ocr_cjk_installed(self._models_dir)

        def _try_flipped_rotated(
            pack: str, details: List[Tuple[str, float, List[Tuple[int, int]], float]]
        ) -> None:
            flip_indices = [
                idx
                for idx, (box, (txt, conf, _s, _l)) in enumerate(zip(raw_boxes, details))
                if getattr(box, "is_rotated", False)
                and (abs(float(getattr(box, "angle_deg", 0.0))) >= 55.0 or conf < 0.85)
            ]
            if not flip_indices:
                return
            flipped_crops = [np.ascontiguousarray(crops[idx][::-1, ::-1]) for idx in flip_indices]
            flipped_details = self._recognize_crops_detailed(flipped_crops, pack)
            for idx, flip_crop, flip_det in zip(flip_indices, flipped_crops, flipped_details):
                orig_txt, orig_conf, _os, _ol = details[idx]
                ftxt, fconf, _fs, _fl = flip_det
                if ftxt and (fconf > orig_conf + 0.03 or (not orig_txt and ftxt)):
                    crops[idx] = flip_crop
                    details[idx] = flip_det

        if mode in ("eslav", "latin", "cjk"):
            chosen_pack = mode
            if chosen_pack == "cjk" and not has_cjk:
                chosen_pack = "eslav"
            elif chosen_pack == "latin" and not has_latin:
                chosen_pack = "eslav"
            det_recs = list(self._recognize_crops_detailed(crops, chosen_pack))
            _try_flipped_rotated(chosen_pack, det_recs)
            line_boxes = []
            for b, crop, (txt, conf, spans, seq_len) in zip(raw_boxes, crops, det_recs):
                p_reps = _find_merged_paren_replacements(crop, txt, spans, seq_len)
                p_reps.extend(_find_zero_to_o_replacements(crop, txt, spans, seq_len))
                if p_reps:
                    for s_pos, e_pos, rep in sorted(p_reps, key=lambda x: x[0], reverse=True):
                        txt = txt[:s_pos] + rep + txt[e_pos:]
                line_h = int(crop.shape[0]) if getattr(b, "is_rotated", False) else max(1, b[3] - b[1])
                line_boxes.append(
                    OcrLineBox(
                        x1=b[0], y1=b[1], x2=b[2], y2=b[3], text=txt, conf=conf, pack=chosen_pack, line_h=line_h
                    )
                )
        else:
            eslav_details = list(self._recognize_crops_detailed(crops, "eslav"))
            _try_flipped_rotated("eslav", eslav_details)
            best_details = list(eslav_details)
            best_texts = [t for t, _c, _s, _l in eslav_details]
            best_confs = [c for _t, c, _s, _l in eslav_details]
            best_packs = ["eslav"] * len(crops)

            if has_latin:
                lat_indices = [
                    i
                    for i, (txt, conf, _s, _l) in enumerate(eslav_details)
                    if (not txt or not _CYRILLIC_CHAR_RE.search(txt))
                    or (
                        conf < 0.90
                        and not any(ch not in _CYR_TO_LAT for ch in _CYRILLIC_CHAR_RE.findall(txt))
                    )
                ]
                if lat_indices:
                    lat_crops = [crops[i] for i in lat_indices]
                    lat_details = self._recognize_crops_detailed(lat_crops, "latin")
                    for idx_pos, (lat_txt, lat_conf, lat_spans, lat_seq) in zip(lat_indices, lat_details):
                        if not lat_txt:
                            continue
                        cur_txt = best_texts[idx_pos]
                        cur_conf = best_confs[idx_pos]
                        has_unique_cyr = any(ch not in _CYR_TO_LAT for ch in _CYRILLIC_CHAR_RE.findall(cur_txt))
                        cur_compact = re.sub(r"\s+", "", cur_txt).casefold()
                        lat_compact = re.sub(r"\s+", "", lat_txt).casefold()
                        latin_collapsed_spaces = (
                            not _LATIN_DIACRITIC_RE.search(lat_txt)
                            and len(cur_txt.split()) > len(lat_txt.split())
                            and bool(cur_compact)
                            and SequenceMatcher(None, cur_compact, lat_compact).ratio() >= 0.92
                            and lat_conf < cur_conf + 0.06
                        )
                        if not latin_collapsed_spaces and (
                            (not _CYRILLIC_CHAR_RE.search(cur_txt) and lat_conf >= cur_conf - 0.01)
                            or (not has_unique_cyr and lat_conf > cur_conf + 0.04)
                        ):
                            best_texts[idx_pos] = lat_txt
                            best_confs[idx_pos] = lat_conf
                            best_packs[idx_pos] = "latin"
                            best_details[idx_pos] = (lat_txt, lat_conf, lat_spans, lat_seq)

                word_reps = self._collect_mixed_latin_replacements(crops, best_packs, eslav_details)
            else:
                word_reps = {}

            for line_i, (crop, detail) in enumerate(zip(crops, best_details)):
                d_txt, _d_conf, d_spans, d_seq = detail
                merged_reps = list(word_reps.get(line_i, ()))
                for rep_list in (
                    _find_merged_paren_replacements(crop, d_txt, d_spans, d_seq),
                    _find_zero_to_o_replacements(crop, d_txt, d_spans, d_seq),
                ):
                    for rs, re_pos, r_txt in rep_list:
                        if not any(rs < oe and os_pos < re_pos for os_pos, oe, _ in merged_reps):
                            merged_reps.append((rs, re_pos, r_txt))
                if merged_reps:
                    cur = best_texts[line_i]
                    for s_pos, e_pos, new_part in sorted(merged_reps, key=lambda x: x[0], reverse=True):
                        cur = cur[:s_pos] + new_part + cur[e_pos:]
                    best_texts[line_i] = cur

            if has_cjk:
                cjk_indices: List[int] = []
                for i, (txt, conf, crop, (_et, _ec, e_spans, e_seq)) in enumerate(
                    zip(best_texts, best_confs, crops, eslav_details)
                ):
                    ch, cw = crop.shape[:2]
                    aspect = float(cw) / max(1.0, float(ch))
                    has_large_gap = False
                    if e_spans and e_seq >= 8.0:
                        lead_gap = float(e_spans[0][0]) / e_seq
                        trail_gap = max(0.0, 1.0 - float(e_spans[-1][1]) / e_seq)
                        max_inner_gap = 0.0
                        for j in range(len(e_spans) - 1):
                            gap = float(e_spans[j + 1][0] - e_spans[j][1]) / e_seq
                            if gap > max_inner_gap:
                                max_inner_gap = gap
                        if lead_gap >= 0.24 or trail_gap >= 0.24 or max_inner_gap >= 0.24:
                            has_large_gap = True
                    if (
                        not txt
                        or conf < 0.82
                        or has_large_gap
                        or (len(txt) <= 2 and aspect >= 2.2 and conf < 0.94)
                    ):
                        cjk_indices.append(i)
                if cjk_indices:
                    cjk_crops = [crops[i] for i in cjk_indices]
                    cjk_recs = self._recognize_crops(cjk_crops, "cjk")
                    for idx_pos, (cjk_txt, cjk_conf) in zip(cjk_indices, cjk_recs):
                        if not cjk_txt:
                            continue
                        cur_txt = best_texts[idx_pos]
                        cur_conf = best_confs[idx_pos]
                        has_cjk_chars = bool(_CJK_CHAR_RE.search(cjk_txt))
                        if (
                            has_cjk_chars
                            and cjk_conf >= 0.65
                            and (
                                not cur_txt
                                or len(cjk_txt) > len(cur_txt)
                                or cjk_conf >= cur_conf - 0.05
                                or cur_conf < 0.88
                            )
                        ) or (cjk_conf > cur_conf + 0.06):
                            best_texts[idx_pos] = cjk_txt
                            best_confs[idx_pos] = cjk_conf
                            best_packs[idx_pos] = "cjk"

            has_reliable_box = any(
                conf >= 0.85 and len(txt.strip()) >= 4 for txt, conf in zip(best_texts, best_confs)
            )
            line_boxes = []
            for b, crop, txt, conf, pk in zip(raw_boxes, crops, best_texts, best_confs, best_packs):
                s_txt = txt.strip()
                crop_h = int(crop.shape[0]) if crop.ndim >= 2 else max(1, b[3] - b[1])
                if has_reliable_box and s_txt and (
                    conf < 0.42
                    or (conf < 0.58 and len(s_txt) <= 4 and crop_h <= 24)
                    or (conf < 0.66 and len(s_txt) <= 3 and crop_h <= 20)
                ):
                    continue
                line_h = int(crop.shape[0]) if getattr(b, "is_rotated", False) else max(1, b[3] - b[1])
                line_boxes.append(
                    OcrLineBox(x1=b[0], y1=b[1], x2=b[2], y2=b[3], text=txt, conf=conf, pack=pk, line_h=line_h)
                )

        final_text = join_ocr_lines(line_boxes)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return final_text, elapsed_ms

    def recognize_qimage(self, qimg: Any, lang_mode: str = "auto") -> Tuple[str, int]:
        """Розпізнає текст безпосередньо з Qt QImage та повертає `(text, elapsed_ms)`."""
        bgr = qimage_to_bgr_array(qimg)
        return self.recognize_bgr(bgr, lang_mode=lang_mode)


ocr_engine = OcrEngine()
