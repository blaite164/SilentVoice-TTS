"""
ui/effects/horizon_view.py — 3D ASCII-рендерер візуальних ефектів (60 FPS).
Точний реалтайм-порт квадратного режиму blackhole_render.py без відеофайлів і фону IDE.
"""

from __future__ import annotations

import io
import math
import os
from pathlib import Path
import re
import threading
import time
import tokenize
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

# --- Точна геометрія квадратного кропу blackhole_render.py у масштабі 0.5x (540x540 з 540x960) ---
RENDER_SIZE = 540
WIDTH = RENDER_SIZE
HEIGHT = RENDER_SIZE
VH_REF = RENDER_SIZE * (1920.0 / 1080.0)  # 960.0
U0 = VH_REF / 2.0                         # 480.0 (точний масштаб 8/9 від ширини квадрата)
BASE_FONT_SIZE = 8
TARGET_FPS = 60
SIM_SUBSTEP = 1.0 / 60.0
CYCLE_DURATION = 30.0
BG_HEX = "#0e0e12"

# --- Таймінги фаз та ритму (1-в-1 з blackhole_render.py) ---
T_HOLE = 2.1
T_TENSE = 12.6
T_COLLAPSE = 16.6
T_FLASH = 16.9
T_BACK = 29.4

BEATP, BEATO = 0.672, 0.084
T_RE = BEATO + 30 * BEATP
T_EAT = 27.9
T_GONE0, T_GONE1 = 28.3, 28.9

D0 = 4.0
F = D0
CY0 = 0.06
ARMS = 5
RAYS = 28
NSTAR = 900
FLY_T = 1.0

CHARS = "".join(chr(c) for c in range(32, 127))
I_DOT = CHARS.index(".")
I_STAR = CHARS.index("*")
I_DASH = CHARS.index("-")
I_SLASH = CHARS.index("/")
I_BAR = CHARS.index("|")
I_BSLASH = CHARS.index("\\")

_KW = {
    "def", "return", "import", "from", "for", "in", "if", "else", "elif", "while", "class",
    "and", "or", "not", "None", "True", "False", "lambda", "with", "as",
}
_TOKEN_RE = re.compile(r'("[^"]*"|\'[^\']*\')|(\b\d+\.?\d*\b)|([A-Za-z_]\w*)|(.)')
_C_TXT = (169, 183, 198)
_C_KW = (204, 120, 50)
_C_STR = (106, 135, 89)
_C_NUM = (104, 151, 187)
_C_FN = (255, 198, 109)

_FALLBACK_CODE = """
import math, numpy as np
FPS = 30; DURATION = 30.0; T_HOLE = 2.1; T_TENSE = 12.6; T_COLLAPSE = 16.6; T_FLASH = 16.9
def sstep(a, b, x):
    u = np.clip((x - a) / (b - a), 0.0, 1.0)
    return u * u * (3 - 2 * u)
def project(P, cam):
    C, r, u, f = cam
    d = P - C; z = d @ f; zz = np.maximum(z, 1e-3)
    return F * (d @ r) / zz, F * (d @ u) / zz, z
def galaxy_pos(t):
    v = t - T_RE; ue = v - 0.6 * (1 - math.exp(-v / 0.6))
    r = np.sqrt(np.maximum(D_RE ** 2 - K_RE * ue, 0))
    ang = A_RE + 0.5 * v + 0.6 * (4 / K_RE) * (np.sqrt(D_RE) - np.sqrt(r))
    return (r * np.cos(ang))[:, None] * E1 + (r * np.sin(ang))[:, None] * E2
""".strip().splitlines()

_ATLAS_CACHE: Dict[tuple[int, bool], tuple[Any, Any, int, int]] = {}
_GRID_CACHE: Dict[tuple[int, int, int, int], tuple[Any, Any, float, float]] = {}
_BG_RGB: Any = None
_BG_BGRA: Any = None


def _pulse(t: float) -> float:
    ph = (t - BEATO) % BEATP
    return math.exp(-ph / 0.09)


def _sstep(np: Any, a: Any, b: Any, x: Any) -> Any:
    u = np.clip((x - a) / (b - a), np.float32(0.0), np.float32(1.0))
    return u * u * (np.float32(3.0) - np.float32(2.0) * u)


def _sstep_f(a: float, b: float, x: float) -> float:
    u = max(0.0, min(1.0, (x - a) / (b - a)))
    return u * u * (3.0 - 2.0 * u)


def _lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


def _char_for(np: Any, dx: Any, dy: Any) -> Any:
    ang = np.degrees(np.arctan2(dy, dx)) % np.float32(180.0)
    out = np.full(ang.shape, I_DASH, dtype=np.int32)
    out[(ang >= 22.0) & (ang < 68.0)] = I_SLASH
    out[(ang >= 68.0) & (ang < 112.0)] = I_BAR
    out[(ang >= 112.0) & (ang < 158.0)] = I_BSLASH
    return out


def _get_atlas(np: Any, size: int) -> tuple[Any, Any, int, int]:
    """Повертає (at_i16 [0..128], at_cov_f32, cw, ch) для Consolas Bold заданого розміру."""
    has_qt = QGuiApplication.instance() is not None
    key = (size, has_qt)
    cached = _ATLAS_CACHE.get(key)
    if cached is not None:
        return cached

    if has_qt:
        font = QFont("Consolas")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        font.setBold(True)
        font.setPixelSize(size)
        fm = QFontMetrics(font)
        cw = max(3, int(round(fm.horizontalAdvance("M"))))
        ch = max(5, fm.ascent() + fm.descent() + 1)

        at_f = np.zeros((len(CHARS), ch, cw), dtype=np.float32)
        img = QImage(cw, ch, QImage.Format.Format_Grayscale8)
        bpl = img.bytesPerLine()
        painter = QPainter(img)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRect(0, 0, cw, ch)
        flags = int(Qt.AlignmentFlag.AlignCenter)

        for i, c in enumerate(CHARS):
            if c == " ":
                continue
            img.fill(0)
            painter.drawText(rect, flags, c)
            raw = np.frombuffer(img.constBits(), dtype=np.uint8)[: ch * bpl].reshape(ch, bpl)[:, :cw]
            at_f[i] = np.power(np.clip((raw.astype(np.float32) / 255.0) * 1.25, 0.0, 1.0), 0.75)

        painter.end()
    else:
        cw = max(3, int(round(size * 0.58)))
        ch = max(5, int(round(size * 1.25)))
        at_f = np.zeros((len(CHARS), ch, cw), dtype=np.float32)
        for i, c in enumerate(CHARS):
            if c == " ":
                continue
            if c in ".,`'":
                at_f[i, ch - 2 :, cw // 2] = 0.9
            elif c in "-_=~":
                at_f[i, ch // 2, :] = 0.9
            elif c in "|!Il1":
                at_f[i, 1 : ch - 1, cw // 2] = 0.9
            else:
                at_f[i, 1 : ch - 1, 1 : max(2, cw - 1)] = 0.85

    at_i16 = np.rint(at_f * 128.0).astype(np.int16)
    # Корінь із середньої щільності дає коректне світіння навіть для дрібних '.' та '*'
    at_cov = np.sqrt(at_f.mean(axis=(1, 2))).astype(np.float32)
    result = (at_i16, at_cov, cw, ch)
    _ATLAS_CACHE[key] = result
    return result


def _get_grid_coords(np: Any, cols: int, rows: int, cw: int, ch: int) -> tuple[Any, Any, float, float]:
    key = (cols, rows, cw, ch)
    cached = _GRID_CACHE.get(key)
    if cached is not None:
        return cached
    x0 = (WIDTH - cols * cw) * 0.5
    y0 = (HEIGHT - rows * ch) * 0.5
    u0_f = np.float32(U0)
    gx = (np.arange(cols, dtype=np.float32) * cw + x0 + cw * 0.5 - WIDTH * 0.5) / u0_f
    gy = (HEIGHT * 0.5 - (np.arange(rows, dtype=np.float32) * ch + y0 + ch * 0.5)) / u0_f
    GX, GY = np.meshgrid(gx, gy)
    res = (GX, GY, x0, y0)
    _GRID_CACHE[key] = res
    return res


def _prewarm_atlases(np: Any) -> None:
    for sz in range(BASE_FONT_SIZE, BASE_FONT_SIZE * 3 + 1):
        _, _, cw, ch = _get_atlas(np, sz)
        _get_grid_coords(np, max(1, WIDTH // cw), max(1, HEIGHT // ch), cw, ch)


def _clean_source() -> list[str]:
    try:
        src = Path(__file__).read_text(encoding="utf-8")
        lines = src.splitlines()
        cut: Dict[int, int] = {}
        drop: set[int] = set()
        prev = tokenize.INDENT
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                cut[tok.start[0] - 1] = tok.start[1]
            elif tok.type == tokenize.STRING and prev in (
                tokenize.INDENT,
                tokenize.NEWLINE,
                tokenize.NL,
                tokenize.DEDENT,
            ):
                drop.update(range(tok.start[0] - 1, tok.end[0]))
            if tok.type not in (tokenize.COMMENT, tokenize.NL):
                prev = tok.type
        out = []
        for i, line in enumerate(lines):
            if i in drop:
                continue
            if i in cut:
                line = line[: cut[i]].rstrip()
                if not line.strip():
                    continue
            if line.strip():
                out.append(line)
        if out:
            return out
    except Exception:
        pass
    return list(_FALLBACK_CODE)


def _build_code_wall(cols0: int, rows0: int) -> list[tuple[int, int, str, tuple[int, int, int]]]:
    stream: list[tuple[str, tuple[int, int, int]]] = []
    for line in _clean_source():
        prev = ""
        for m in _TOKEN_RE.finditer(line.strip()):
            tok = m.group(0)
            if m.group(1):
                colr = _C_STR
            elif m.group(2):
                colr = _C_NUM
            elif m.group(3) and tok in _KW:
                colr = _C_KW
            elif m.group(3) and prev == "def":
                colr = _C_FN
            else:
                colr = _C_TXT
            stream.extend((c, colr) for c in tok)
            if m.group(3):
                prev = tok
        stream.append((" ", _C_TXT))
        stream.append((" ", _C_TXT))

    cells: list[tuple[int, int, str, tuple[int, int, int]]] = []
    idx = 0
    n_stream = len(stream)
    for row in range(rows0):
        for col in range(cols0):
            c, colr = stream[idx % n_stream]
            idx += 1
            if c != " " and c in CHARS:
                cells.append((row, col, c, colr))
    return cells


def _temp_color(np: Any, r: Any) -> Any:
    k = np.clip((np.float32(0.75) - r) * np.float32(1.0 / 0.65), np.float32(0.0), np.float32(1.0))[:, None]
    far = np.array([170.0, 40.0, 150.0], dtype=np.float32)
    mid = np.array([255.0, 110.0, 30.0], dtype=np.float32)
    near = np.array([255.0, 235.0, 180.0], dtype=np.float32)
    return np.where(k < 0.5, far + (mid - far) * (k * 2.0), mid + (near - mid) * (k * 2.0 - 1.0))


def _zoom(t: float) -> float:
    if t < 1.0:
        return 3.0
    if t < 2.6:
        return _lerp(3.0, 1.0, _sstep_f(1.0, 2.6, t))
    if t < T_TENSE:
        return _lerp(1.0, 1.25, _sstep_f(2.6, T_TENSE, t))
    if t < T_FLASH:
        return _lerp(1.25, 1.6, _sstep_f(T_TENSE, T_COLLAPSE, t))
    if t < T_BACK:
        z = _lerp(1.6, 0.85, 1.0 - (1.0 - min(1.0, (t - T_FLASH) / 0.6)) ** 3)
        z -= 0.05 * _sstep_f(T_FLASH + 0.6, T_RE, t)
        return z + 0.55 * _sstep_f(T_RE, T_GONE1, t)
    return _lerp(0.8, 3.0, _sstep_f(T_BACK, CYCLE_DURATION, t))


def _elev(t: float) -> float:
    e = 22.0 * _sstep_f(2.4, 6.5, t) + 3.0 * math.sin(t * 0.7) * _sstep_f(4.0, 7.0, t)
    e += 8.0 * _sstep_f(T_FLASH, T_BACK, t)
    return math.radians(e * (1.0 - _sstep_f(T_BACK, CYCLE_DURATION, t)))


def _azim(t: float) -> float:
    a = (
        24.0 * _sstep_f(2.4, T_COLLAPSE, t)
        + 16.0 * _sstep_f(T_COLLAPSE, T_RE, t)
        + 14.0 * _sstep_f(T_RE, T_BACK, t)
    )
    return math.radians(a * (1.0 - _sstep_f(T_BACK, CYCLE_DURATION, t)))


def _shake(np: Any, t: float) -> Any:
    amp = 0.006 * _sstep_f(T_TENSE, T_COLLAPSE, t)
    if t >= T_FLASH:
        amp += 0.05 * math.exp(-(t - T_FLASH) * 4.0)
    return np.array(
        [
            amp * (math.sin(t * 71.0) + 0.5 * math.sin(t * 113.0)),
            amp * (math.sin(t * 83.0 + 1.0) + 0.5 * math.sin(t * 131.0)),
            0.0,
        ],
        dtype=np.float32,
    )


def _camera(np: Any, t: float) -> tuple[Any, Any, Any, Any]:
    D = D0 / _zoom(t)
    el, az = _elev(t), _azim(t)
    T = _shake(np, t)
    C = T + np.array(
        [D * math.sin(az) * math.cos(el), D * math.sin(el), D * math.cos(az) * math.cos(el)],
        dtype=np.float32,
    )
    f = (T - C) / np.linalg.norm(T - C)
    r = np.cross(f, np.array([0.0, 1.0, 0.0], dtype=np.float32))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return C, r, u, f


def _project(np: Any, P: Any, cam: tuple[Any, Any, Any, Any]) -> tuple[Any, Any, Any]:
    C, r, u, f = cam
    d = P - C
    z = d @ f
    inv_z = np.float32(F) / np.maximum(z, np.float32(1e-3))
    return (d @ r) * inv_z, (d @ u) * inv_z, z


def _cell_blur(arr: Any, passes_x: int = 2, passes_y: int = 1) -> Any:
    out = arr.copy()
    for _ in range(passes_x):
        out[:, 1:-1] = (out[:, :-2] + 2.0 * out[:, 1:-1] + out[:, 2:]) * 0.25
    for _ in range(passes_y):
        out[1:-1, :] = (out[:-2, :] + 2.0 * out[1:-1, :] + out[2:, :]) * 0.25
    return out


def _resize_bilinear_sep(np: Any, arr: Any, out_h: int, out_w: int) -> Any:
    in_h, in_w = arr.shape[:2]
    if in_h == out_h and in_w == out_w:
        return arr
    xs = np.linspace(0.0, in_w - 1.0, out_w, dtype=np.float32)
    x0 = np.floor(xs).astype(np.int32)
    x1 = np.minimum(x0 + 1, in_w - 1)
    wx = (xs - x0)[None, :, None]
    tmp = arr[:, x0] * (1.0 - wx) + arr[:, x1] * wx

    ys = np.linspace(0.0, in_h - 1.0, out_h, dtype=np.float32)
    y0 = np.floor(ys).astype(np.int32)
    y1 = np.minimum(y0 + 1, in_h - 1)
    wy = (ys - y0)[:, None, None]
    return tmp[y0] * (1.0 - wy) + tmp[y1] * wy


def _make_scene() -> Dict[str, Any]:
    global _BG_RGB, _BG_BGRA
    import numpy as np

    if _BG_RGB is None:
        _BG_RGB = np.array([14.0, 14.0, 18.0], dtype=np.float32)
        _BG_BGRA = np.array([18, 14, 14, 255], dtype=np.uint8)

    _prewarm_atlases(np)
    _, _, cw0, ch0 = _get_atlas(np, BASE_FONT_SIZE)
    cols0 = max(1, WIDTH // cw0)
    rows0 = max(1, int(round(VH_REF)) // ch0)

    wall = _build_code_wall(cols0, rows0)
    p_ch = np.array([CHARS.index(c[2]) for c in wall], dtype=np.int32)
    p_rgb = np.array([c[3] for c in wall], dtype=np.float32)
    n_p = len(wall)

    wx = ((np.array([c[1] for c in wall], dtype=np.float32) + 0.5 - cols0 * 0.5) * (cw0 / U0)).astype(np.float32)
    wy = (-(np.array([c[0] for c in wall], dtype=np.float32) + 0.5 - rows0 * 0.5) * (ch0 / U0) - CY0).astype(np.float32)
    r0 = np.hypot(wx, wy).astype(np.float32)
    th0 = np.arctan2(wy, wx).astype(np.float32)
    rmax = float(r0.max())

    rng = np.random.default_rng(5)
    tau = (2.4 + 5.4 * np.power(r0 / rmax, 1.3) + rng.uniform(0.0, 0.5, n_p)).astype(np.float32)
    dur = (2.5 + 5.0 * (r0 / rmax) + rng.uniform(-0.3, 0.3, n_p)).astype(np.float32)
    late = rng.random(n_p) < 0.09
    tau[late] = (7.5 + 2.5 * rng.random(int(late.sum()))).astype(np.float32)
    dur[late] = ((16.3 - tau[late]) * (0.75 + 0.25 * rng.random(int(late.sum())))).astype(np.float32)

    fly_s = rng.uniform(0.0, 0.6, n_p).astype(np.float32)
    fly_a = rng.uniform(0.0, 2.0 * math.pi, n_p).astype(np.float32)
    fly_z = (1.6 + 1.4 * rng.random(n_p)).astype(np.float32)

    ex_s = (T_FLASH + 0.3 * rng.random(n_p)).astype(np.float32)
    ex_v = (0.3 + 1.5 * np.power(rng.random(n_p), 1.3)).astype(np.float32)
    ex_a = (rng.integers(0, ARMS, n_p) * (2.0 * math.pi / ARMS) + rng.normal(0.0, 0.10, n_p)).astype(np.float32)
    free = rng.random(n_p) < 0.10
    ex_a[free] = rng.uniform(0.0, 2.0 * math.pi, int(free.sum())).astype(np.float32)
    ex_arm = (np.round(ex_a / (2.0 * math.pi / ARMS)).astype(np.int32)) % ARMS

    arm_col = np.array(
        [
            [60.0, 230.0, 230.0],
            [255.0, 60.0, 190.0],
            [255.0, 200.0, 60.0],
            [165.0, 90.0, 255.0],
            [70.0, 160.0, 255.0],
        ],
        dtype=np.float32,
    )
    ex_tw = rng.random(n_p) < 0.08
    ex_twp = (rng.random(n_p) * 6.28).astype(np.float32)
    ray_a = rng.uniform(0.0, 2.0 * math.pi, RAYS).astype(np.float32)
    ray_l = (0.6 + 0.9 * rng.random(RAYS)).astype(np.float32)
    ray_t = np.linspace(0.0, 1.0, 36, dtype=np.float32)
    ex_h = rng.normal(0.0, 0.03, n_p).astype(np.float32)

    beta = math.radians(38.0)
    e1 = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    e2 = np.array([0.0, math.sin(beta), -math.cos(beta)], dtype=np.float32)
    en = np.array([0.0, math.cos(beta), math.sin(beta)], dtype=np.float32)

    st = np.stack(
        [
            rng.uniform(-7.0, 7.0, NSTAR),
            rng.uniform(-7.0, 7.0, NSTAR),
            np.full(NSTAR, -5.0),
        ],
        axis=1,
    ).astype(np.float32)
    st_b = (0.25 + 0.6 * np.power(rng.random(NSTAR), 2.0)).astype(np.float32)
    st_ph = (rng.random(NSTAR) * 6.28).astype(np.float32)
    st_ch = np.where(st_b > 0.6, I_STAR, I_DOT).astype(np.int32)

    u_re = np.maximum(T_RE - ex_s, 0.0).astype(np.float32)
    d_re = (ex_v / 0.35 * (1.0 - np.exp(-0.35 * u_re))).astype(np.float32)
    a_re = (ex_a + 2.6 * np.power(d_re, 0.75) + 0.5 * u_re).astype(np.float32)
    q = np.clip(d_re / float(np.percentile(d_re, 98)), 0.0, 1.0)
    t_eatp = (
        T_RE
        + 0.8
        + (T_EAT - T_RE - 0.8) * (0.25 + 0.75 * np.power(q, 0.8))
        + rng.uniform(-0.2, 0.2, n_p)
    ).astype(np.float32)
    t_eatp = np.minimum(t_eatp, T_EAT + 0.2).astype(np.float32)
    k_re = ((d_re * d_re - 0.004) / np.maximum(t_eatp - T_RE - 0.6, 0.3)).astype(np.float32)

    return {
        "NP": n_p,
        "P_CH": p_ch,
        "P_RGB": p_rgb,
        "WX": wx,
        "WY": wy,
        "R0": r0,
        "TH0": th0,
        "TAU": tau,
        "DUR": dur,
        "FLY_S": fly_s,
        "FLY_A": fly_a,
        "FLY_Z": fly_z,
        "EX_S": ex_s,
        "EX_V": ex_v,
        "EX_A": ex_a,
        "EX_ARM": ex_arm,
        "ARM_COL": arm_col,
        "EX_TW": ex_tw,
        "EX_TWP": ex_twp,
        "RAY_A": ray_a,
        "RAY_L": ray_l,
        "RAY_T": ray_t,
        "EX_H": ex_h,
        "E1": e1,
        "E2": e2,
        "EN": en,
        "ST": st,
        "ST_B": st_b,
        "ST_PH": st_ph,
        "ST_CH": st_ch,
        "U_RE": u_re,
        "D_RE2": (d_re * d_re).astype(np.float32),
        "SQRT_D_RE": np.sqrt(d_re).astype(np.float32),
        "A_RE": a_re,
        "T_EATP": t_eatp,
        "K_RE": k_re,
        "ANG_FAC": (0.6 * (4.0 / k_re)).astype(np.float32),
        "TMP_I16_POOL": np.empty(HEIGHT * WIDTH * 4, dtype=np.int16),
        "TMP_U8_POOL": np.empty(HEIGHT * WIDTH * 4, dtype=np.uint8),
    }


class _Sim:
    """Симуляція падіння стіни коду в чорну діру (1-в-1 з blackhole_render.py)."""

    def __init__(self, scene: Dict[str, Any]) -> None:
        import numpy as np

        self._np = np
        self._scene = scene
        self._n_p = scene["NP"]
        self.t = 0.0
        self.r = scene["R0"].copy()
        self.th = scene["TH0"].copy()
        self.alive = np.ones(self._n_p, dtype=bool)
        self.alive_count = self._n_p
        self.k = ((scene["R0"] ** 2 - 0.0036) / scene["DUR"]).astype(np.float32)
        self.eaten_now = 0.0

    def rh(self, t: float) -> float:
        frac = 1.0 - (self.alive_count / self._n_p)
        base = 0.055 * _sstep_f(T_HOLE, T_HOLE + 1.0, t) + 0.075 * frac
        return base * (1.0 - _sstep_f(T_COLLAPSE, T_COLLAPSE + 0.3, t))

    def step(self, dt: float) -> None:
        np = self._np
        t = self.t
        if t < T_COLLAPSE and self.alive_count > 0:
            tau = self._scene["TAU"]
            rel_idx = np.nonzero((t >= tau) & self.alive)[0]
            if rel_idx.size > 0:
                r_rel = self.r[rel_idx]
                tau_rel = tau[rel_idx]
                spin_in = _sstep(np, tau_rel, tau_rel + np.float32(1.0), np.float32(t))
                dr = -self.k[rel_idx] / (np.float32(2.0) * np.maximum(r_rel, np.float32(1e-3))) * np.float32(dt)
                r_new = np.sqrt(np.maximum(r_rel * r_rel + np.float32(2.0) * r_rel * dr, np.float32(0.0)))
                omega = np.float32(0.6) * np.power(np.maximum(r_new, np.float32(0.15)), np.float32(-1.5)) * spin_in
                self.r[rel_idx] = r_new
                self.th[rel_idx] += omega * np.float32(dt)

                rh_limit = np.float32(self.rh(t) * 1.02 + 0.004)
                eaten_mask = r_new < rh_limit
                if np.any(eaten_mask):
                    eaten_cnt = int(eaten_mask.sum())
                    self.alive[rel_idx[eaten_mask]] = False
                    self.alive_count -= eaten_cnt
                    self.eaten_now = eaten_cnt / self._n_p
                else:
                    self.eaten_now = 0.0
            else:
                self.eaten_now = 0.0
        else:
            self.eaten_now = 0.0
        self.t += dt

    def advance_to(self, target_t: float) -> None:
        if target_t >= T_COLLAPSE and self.t >= T_COLLAPSE:
            self.t = target_t
            self.eaten_now = 0.0
            return
        steps = 0
        while self.t < target_t - 1e-9 and steps < 5:
            rem = target_t - self.t
            dt = SIM_SUBSTEP if steps < 4 else rem
            self.step(min(dt, rem))
            steps += 1


def _fly_pos(np: Any, scene: Dict[str, Any], e: Any, ids: Any) -> Any:
    one_m_e = np.float32(1.0) - e
    off = one_m_e * np.float32(0.5)
    a = scene["FLY_A"][ids] + one_m_e * np.float32(1.6)
    return np.stack(
        [
            scene["WX"][ids] + off * np.cos(a),
            scene["WY"][ids] + off * np.sin(a),
            one_m_e * scene["FLY_Z"][ids],
        ],
        axis=1,
    )


def _wall_positions(np: Any, scene: Dict[str, Any], sim: _Sim, t: float, rh: float) -> tuple[Any, ...]:
    tau = scene["TAU"]
    r0 = scene["R0"]
    n_p = scene["NP"]
    rel = t >= tau
    heat = _sstep(np, tau, tau + np.float32(1.5), np.float32(t))
    flat = _sstep(np, tau, tau + np.float32(2.5), np.float32(t))
    phi = flat * np.float32(math.pi * 0.5)
    r, th = sim.r, sim.th

    rE = np.float32(1.5 * rh)
    rl = np.where(rel, r, (r + np.sqrt(r * r + np.float32(4.0) * rE * rE)) * np.float32(0.5))

    # Хвилі по стіні коду на кожну долю ритму (1-в-1 з blackhole_render.py)
    wave = np.zeros(n_p, dtype=np.float32)
    not_rel = ~rel
    if t > T_HOLE and np.any(not_rel):
        r0_nr = r0[not_rel]
        w_nr = np.zeros(r0_nr.shape, dtype=np.float32)
        k0 = int((t - BEATO) // BEATP)
        for k in range(k0 - 2, k0 + 1):
            tb = BEATO + k * BEATP
            age = t - tb
            if tb < T_HOLE or age < 0.0:
                continue
            w_nr += np.float32(math.exp(-age * 1.6)) * np.exp(
                -(((r0_nr - np.float32(0.04 + 0.8 * age)) * np.float32(1.0 / 0.06)) ** 2)
            )
        wave[not_rel] = w_nr
        rl[not_rel] += np.float32(0.02) * w_nr

    cos_th = np.cos(th)
    sin_th = np.sin(th)
    P = np.stack(
        [rl * cos_th, rl * sin_th * np.cos(phi), -rl * sin_th * np.sin(phi)],
        axis=1,
    )
    rgb = scene["P_RGB"] * (np.float32(1.0) - heat[:, None]) + _temp_color(np, r) * heat[:, None]
    if t > T_HOLE and np.any(not_rel):
        w_mix = np.clip(wave * np.float32(0.6), np.float32(0.0), np.float32(0.7))[:, None]
        rgb += (np.array([255.0, 170.0, 90.0], dtype=np.float32) - rgb) * w_mix
    b = np.where(rel, np.float32(0.8) + np.float32(0.5) * heat, np.float32(0.78)) * (
        np.float32(1.0) + np.float32(0.8) * wave
    )

    v = np.clip((np.float32(t) - scene["FLY_S"]) * np.float32(1.0 / FLY_T), np.float32(0.0), np.float32(1.0))
    fly = v < np.float32(1.0)
    if np.any(fly):
        ids = np.nonzero(fly)[0]
        vf = v[ids]
        e = np.float32(1.0) - (np.float32(1.0) - vf) ** 3
        P[ids] = _fly_pos(np, scene, e, ids)
        cool = np.array([120.0, 90.0, 230.0], dtype=np.float32)
        rgb[ids] += (cool - rgb[ids]) * (np.float32(1.0) - e)[:, None]
        b[ids] = np.float32(0.78) + np.float32(0.5) * (np.float32(1.0) - e)

    return P, rgb, b, rel, heat, flat, fly, v, cos_th, sin_th


def _galaxy_pos(np: Any, scene: Dict[str, Any], t: float) -> tuple[Any, Any, Any, Any]:
    if t < T_RE:
        u = np.maximum(np.float32(t) - scene["EX_S"], np.float32(0.0))
        dist = scene["EX_V"] * np.float32(1.0 / 0.35) * (np.float32(1.0) - np.exp(np.float32(-0.35) * u))
        ang = scene["EX_A"] + np.float32(2.6) * np.power(dist, np.float32(0.75)) + np.float32(0.5) * u
        P = (
            (dist * np.cos(ang))[:, None] * scene["E1"]
            + (dist * np.sin(ang))[:, None] * scene["E2"]
            + (scene["EX_H"] * (np.float32(1.0) + dist))[:, None] * scene["EN"]
        )
        return P, u, np.ones(scene["NP"], dtype=bool), dist

    v = float(t - T_RE)
    ue = np.float32(v - 0.6 * (1.0 - math.exp(-v / 0.6)))
    r = np.sqrt(np.maximum(scene["D_RE2"] - scene["K_RE"] * ue, np.float32(0.0)))
    ang = scene["A_RE"] + np.float32(0.5 * v) + scene["ANG_FAC"] * (scene["SQRT_D_RE"] - np.sqrt(r))
    P = (
        (r * np.cos(ang))[:, None] * scene["E1"]
        + (r * np.sin(ang))[:, None] * scene["E2"]
        + (scene["EX_H"] * (np.float32(1.0) + r))[:, None] * scene["EN"]
    )
    alive = t < scene["T_EATP"]
    return P, scene["U_RE"] + np.float32(v), alive, r


def _rh2(np: Any, scene: Dict[str, Any], t: float) -> float:
    if t < T_RE:
        return 0.0
    frac = float(np.mean(scene["T_EATP"] <= t))
    r = 0.05 * _sstep_f(T_RE, T_RE + 0.6, t) + 0.07 * frac
    return r * (1.0 - _sstep_f(T_GONE0, T_GONE1, t))


def _render_frame_bgra(scene: Dict[str, Any], sim: _Sim, frame_buf: Any) -> None:
    import numpy as np

    t = sim.t
    rh = sim.rh(t) if t < T_FLASH else _rh2(np, scene, t)
    cam = _camera(np, t)
    zf = _zoom(t) if (t < 3.0 or t > T_BACK) else 1.0
    size = int(np.clip(round(BASE_FONT_SIZE * zf), BASE_FONT_SIZE, BASE_FONT_SIZE * 3))
    at_i16, at_cov, cw, ch = _get_atlas(np, size)

    cols = max(1, WIDTH // cw)
    rows = max(1, HEIGHT // ch)
    GX, GY, x0, y0 = _get_grid_coords(np, cols, rows, cw, ch)
    inv_cw = np.float32(1.0 / cw)
    inv_ch = np.float32(1.0 / ch)
    off_x = np.float32(WIDTH * 0.5 - x0)
    off_y = np.float32(HEIGHT * 0.5 - y0)
    u0_f = np.float32(U0)

    col = np.zeros((rows, cols, 3), dtype=np.float32)
    bri = np.full((rows, cols), -1.0, dtype=np.float32)
    idx = np.zeros((rows, cols), dtype=np.int32)
    col_flat = col.reshape(-1, 3)
    bri_flat = bri.ravel()
    idx_flat = idx.ravel()
    nebula: Any = 0.0

    def splat(sx: Any, sy: Any, b: Any, rgb: Any, chs: Any, *, mark_mask: Any = None) -> None:
        """O(N) сплаттинг через np.maximum.at: найяскравіша частинка завжди перемагає."""
        ci = np.floor((off_x + sx * u0_f) * inv_cw).astype(np.int32)
        ri = np.floor((off_y - sy * u0_f) * inv_ch).astype(np.int32)
        ok = (ci >= 0) & (ci < cols) & (ri >= 0) & (ri < rows) & (b > 0.02)
        if not np.any(ok):
            return
        ids_ok = np.nonzero(ok)[0]
        flat = ri[ids_ok] * cols + ci[ids_ok]
        bv = b[ids_ok]
        better = bv > bri_flat[flat]
        if not np.any(better):
            return
        flat = flat[better]
        bv = bv[better]
        ids_ok = ids_ok[better]

        if flat.size > 1:
            np.maximum.at(bri_flat, flat, bv)
            win = bv >= (bri_flat[flat] - np.float32(1e-6))
            wf = flat[win]
            wb = np.minimum(bv[win], np.float32(1.4))[:, None]
            wi = ids_ok[win]
        else:
            bri_flat[flat] = bv
            wf = flat
            wb = np.minimum(bv, np.float32(1.4))[:, None]
            wi = ids_ok

        if rgb.ndim == 2:
            col_flat[wf] = rgb[wi] * wb
        else:
            col_flat[wf] = rgb * wb

        if np.ndim(chs) == 0:
            idx_flat[wf] = int(chs)
        else:
            idx_flat[wf] = chs[wi]

        if mark_mask is not None:
            mark_mask.ravel()[wf] = True

    hsx_a, hsy_a, hz_a = _project(np, np.zeros((1, 3), dtype=np.float32), cam)
    hsx, hsy, hz = float(hsx_a[0]), float(hsy_a[0]), float(hz_a[0])
    rhs = F * rh / hz
    tens = _sstep_f(T_TENSE, T_COLLAPSE - 0.1, t) * (1.0 if t < T_FLASH else 0.0)
    pl = _pulse(t) * (
        _sstep_f(T_HOLE, T_HOLE + 0.4, t) * (1.0 if t < T_COLLAPSE else 0.0)
        + _sstep_f(T_RE, T_RE + 0.4, t)
    )

    # --- 1. Фонові зірки з гравітаційним лінзуванням ---
    sx, sy, sz = _project(np, scene["ST"], cam)
    dx, dy = sx - np.float32(hsx), sy - np.float32(hsy)
    rs = np.hypot(dx, dy) + np.float32(1e-6)
    rE = np.float32(1.7 * rhs)
    k_lens = (rs + np.sqrt(rs * rs + np.float32(4.0) * rE * rE)) * np.float32(0.5) / rs
    sx, sy = np.float32(hsx) + dx * k_lens, np.float32(hsy) + dy * k_lens
    tw = np.float32(0.75) + np.float32(0.25) * np.sin(np.float32(t * 2.5) + scene["ST_PH"])
    sb = scene["ST_B"] * tw * np.float32(0.8 * (1.0 - 0.45 * tens)) * (sz > 0.1)
    star_rgb = np.array([230.0, 230.0, 230.0], dtype=np.float32)
    splat(sx, sy, sb, star_rgb, scene["ST_CH"])
    if tens > 0.05:
        s_ch = _char_for(np, (np.float32(hsx) - sx) * np.float32(ch), (np.float32(hsy) - sy) * np.float32(cw))
        for j in range(1, 7):
            q_s = np.float32(0.05 * j * tens)
            splat(
                sx + (np.float32(hsx) - sx) * q_s,
                sy + (np.float32(hsy) - sy) * q_s,
                sb * np.float32((0.75 ** j) * 2.0),
                star_rgb,
                s_ch,
            )

    p_ch = scene["P_CH"]

    # --- 2. Стіна коду -> акреційний диск або 5-рукавна галактика ---
    if t < T_FLASH:
        P, rgb, b, rel, heat, flat, fly, v, cos_th, sin_th = _wall_positions(np, scene, sim, t, rh)
        px, py, pz = _project(np, P, cam)
        vis = sim.alive & (pz > 0.08)

        cam_f = cam[3]
        towards = sin_th * cam_f[0] + cos_th * cam_f[2]
        dop = np.float32(1.0) + np.float32(0.55) * towards * heat * flat
        b = b * dop * np.float32(1.0 + 0.25 * pl) * (np.float32(1.0) - np.float32(0.4 * tens) * rel)
        behind = (pz > hz) & (np.hypot(px - np.float32(hsx), py - np.float32(hsy)) < np.float32(rhs * 1.05))
        b = np.where(behind | (~vis), np.float32(0.0), b)

        # Стіна коду + точний 2D-еквівалент fill=True (перекриває й слабкі зірки у щілинах)
        wallp = (~rel) & (~fly)
        if np.any(wallp):
            w_mask = np.zeros((rows, cols), dtype=bool)
            splat(px[wallp], py[wallp], b[wallp], rgb[wallp], p_ch[wallp], mark_mask=w_mask)
            nb_r = bri[:, :-1] * np.float32(0.97)
            gap_r = (~w_mask[:, 1:]) & w_mask[:, :-1] & (nb_r > bri[:, 1:])
            if np.any(gap_r):
                bri[:, 1:][gap_r] = nb_r[gap_r]
                col[:, 1:][gap_r] = col[:, :-1][gap_r] * np.float32(0.97)
                idx[:, 1:][gap_r] = idx[:, :-1][gap_r]
                w_mask[:, 1:][gap_r] = True
            nb_d = bri[:-1, :] * np.float32(0.97)
            gap_d = (~w_mask[1:, :]) & w_mask[:-1, :] & (nb_d > bri[1:, :])
            if np.any(gap_d):
                bri[1:, :][gap_d] = nb_d[gap_d]
                col[1:, :][gap_d] = col[:-1, :][gap_d] * np.float32(0.97)
                idx[1:, :][gap_d] = idx[:-1, :][gap_d]

        other = ~wallp
        if np.any(other):
            splat(px[other], py[other], b[other], rgb[other], p_ch[other])

        # Гравітаційне лінзування задньої частини диска (верхня та нижня дуги)
        lens = vis & rel & (flat > 0.5) & (sim.r < 0.7)
        if np.any(lens):
            rho = (np.float32(rh * 1.3) + np.float32(0.3) * (sim.r - np.float32(rh))) * np.float32(F / hz)
            up = lens & (sin_th > 0.0)
            dn = lens & (sin_th <= 0.0)
            if np.any(up):
                splat(
                    np.float32(hsx) + rho[up] * cos_th[up],
                    np.float32(hsy) + rho[up] * sin_th[up],
                    b[up],
                    rgb[up],
                    p_ch[up],
                )
            if np.any(dn):
                splat(
                    np.float32(hsx) + np.float32(0.8) * rho[dn] * cos_th[dn],
                    np.float32(hsy) - np.float32(0.8) * rho[dn] * np.abs(sin_th[dn]),
                    np.float32(0.35) * b[dn],
                    rgb[dn],
                    p_ch[dn],
                )

        # Шлейфи при стартовому прильоті літер із-за камери
        if np.any(fly):
            ids = np.nonzero(fly & (v > 0.04))[0]
            if ids.size > 0:
                vp = np.clip(
                    (np.float32(t - 0.08) - scene["FLY_S"][ids]) * np.float32(1.0 / FLY_T),
                    np.float32(0.0),
                    np.float32(1.0),
                )
                Pp = _fly_pos(np, scene, np.float32(1.0) - (np.float32(1.0) - vp) ** 3, ids)
                qx, qy, qz = _project(np, Pp, cam)
                m = (vp > 0.0) & (qz > 0.08)
                if np.any(m):
                    ids_m = ids[m]
                    px_m, py_m = px[ids_m], py[ids_m]
                    ddx, ddy = qx[m] - px_m, qy[m] - py_m
                    c_tr = _char_for(np, -ddx * np.float32(ch), -ddy * np.float32(cw))
                    bm, rgbm = b[ids_m], rgb[ids_m]
                    for j, fac in ((1, 0.5), (2, 1.0), (3, 1.5), (4, 2.0)):
                        splat(
                            px_m + ddx * np.float32(fac),
                            py_m + ddy * np.float32(fac),
                            bm * np.float32(0.5 * (0.7 ** j)),
                            rgbm,
                            c_tr,
                        )
    else:
        P, u, alive2, dist = _galaxy_pos(np, scene, t)
        px, py, pz = _project(np, P, cam)
        born = (t >= scene["EX_S"]) & (pz > 0.08) & alive2
        if t >= T_RE:
            born &= ~((pz > hz) & (np.hypot(px - np.float32(hsx), py - np.float32(hsy)) < np.float32(rhs * 1.05)))

        bp = _pulse(t)
        arm_col = scene["ARM_COL"]
        ex_arm = scene["EX_ARM"]
        arm = arm_col[ex_arm] + (arm_col[(ex_arm + 1) % ARMS] - arm_col[ex_arm]) * np.float32(0.25 * bp)
        hot = np.clip(np.float32(1.0) - dist * np.float32(1.0 / 0.45), np.float32(0.0), np.float32(1.0)) * np.clip(
            np.float32(1.0) - u * np.float32(1.0 / 1.2), np.float32(0.0), np.float32(1.0)
        )
        if t >= T_RE:
            hot = np.maximum(
                hot,
                np.clip(np.float32(1.0) - dist * np.float32(1.0 / 0.35), np.float32(0.0), np.float32(1.0))
                * np.float32(_sstep_f(T_RE, T_RE + 1.0, t)),
            )
        rgb = arm + (np.array([255.0, 245.0, 235.0], dtype=np.float32) - arm) * hot[:, None]
        rgb *= (
            np.float32(1.0)
            - np.float32(0.3) * np.clip((dist - np.float32(1.0)) * np.float32(1.0 / 1.2), np.float32(0.0), np.float32(1.0))
        )[:, None]
        b = (
            (np.float32(1.25) - np.float32(0.35) * np.clip(u * np.float32(1.0 / 2.2), np.float32(0.0), np.float32(1.0)))
            * born
            * np.float32(1.0 + 0.35 * bp)
        )

        splat(px, py, b, rgb, p_ch)

        P_prev, u_prev, _, _ = _galaxy_pos(np, scene, t - 0.08)
        qx, qy, qz = _project(np, P_prev, cam)
        m_tr = born & (u_prev > 0.0) & (qz > 0.08)
        if np.any(m_tr):
            px_m, py_m = px[m_tr], py[m_tr]
            ddx, ddy = qx[m_tr] - px_m, qy[m_tr] - py_m
            c_tr = _char_for(np, -ddx * np.float32(ch), -ddy * np.float32(cw))
            bm, rgbm = b[m_tr], rgb[m_tr]
            for j, fac in ((1, 0.65), (2, 1.35), (3, 2.1)):
                splat(
                    px_m + ddx * np.float32(fac),
                    py_m + ddy * np.float32(fac),
                    bm * np.float32(0.55 * (0.65 ** j)),
                    rgbm,
                    c_tr,
                )

        tw_g = np.power(np.maximum(np.float32(0.0), np.sin(np.float32(t * 9.0) + scene["EX_TWP"])), np.float32(16.0))
        m_tw = scene["EX_TW"] & born & (tw_g > 0.3) & (u > 0.25)
        if np.any(m_tw):
            splat(
                px[m_tw],
                py[m_tw],
                np.float32(2.0) * tw_g[m_tw],
                np.array([255.0, 255.0, 255.0], dtype=np.float32),
                I_STAR,
            )

        gw = max(cols // 6, 4)
        gh = max(rows // 6, 4)
        w_n = b > 0.05
        if np.any(w_n):
            ci_n = np.clip(((off_x + px[w_n] * u0_f) * np.float32(gw / (cols * cw))).astype(np.int32), 0, gw - 1)
            ri_n = np.clip(((off_y - py[w_n] * u0_f) * np.float32(gh / (rows * ch))).astype(np.int32), 0, gh - 1)
            acc = np.zeros((gh, gw, 3), dtype=np.float32)
            np.add.at(acc, (ri_n, ci_n), rgb[w_n] * b[w_n, None])
            acc_max = float(acc.max())
            if acc_max > 1e-6:
                acc *= np.float32(255.0 / acc_max)
                nb = _resize_bilinear_sep(np, _cell_blur(acc, 2, 2), rows, cols)
                left = 1.0 if t < T_RE else float(np.mean(alive2))
                nebula = nb * np.float32(0.7 * left * _sstep_f(T_FLASH + 0.2, T_FLASH + 0.9, t) * (1.0 + 0.3 * bp))

    # --- 3. Горизонт подій, фотонне кільце, спалах, триколірна ударна хвиля та промені ---
    d = np.hypot(GX - np.float32(hsx), GY - np.float32(hsy))

    if rh > 0.003:
        rr = rhs * (1.0 + 0.18 * pl) * (1.0 + 0.07 * tens * math.sin(t * 53.0) * math.sin(t * 31.0))
        width_r = max(0.006 + 0.006 * pl, 0.72 * ch / U0)
        ring = np.exp(-(((d - np.float32(rr * 1.06)) * np.float32(1.0 / width_r)) ** 2))
        ring *= np.float32(
            0.9
            + 1.4 * pl
            + 2.0 * min(1.0, sim.eaten_now * 400.0)
            + 0.9 * tens * abs(math.sin(t * 47.0))
        )
        m_r = ring > 0.25
        if np.any(m_r):
            col[m_r] = np.maximum(
                col[m_r],
                np.array([255.0, 200.0, 120.0], dtype=np.float32) * np.minimum(ring[m_r], np.float32(1.3))[:, None],
            )
            idx[m_r & (bri < 0.0)] = I_STAR
            bri[m_r] = np.maximum(bri[m_r], ring[m_r])
        hole = d < rr
        col[hole] = 0.0
        bri[hole] = -1.0

    fl = _sstep_f(T_COLLAPSE + 0.25, T_FLASH, t) * (1.0 - _sstep_f(T_FLASH, T_FLASH + 0.45, t))
    if fl > 0.0:
        glowc = np.exp(-d * np.float32(1.0 / (0.03 + 0.22 * fl)))[..., None]
        col += np.array([255.0, 240.0, 220.0], dtype=np.float32) * np.minimum(np.float32(2.5 * fl) * glowc, np.float32(1.6))
        idx[bri < 0.0] = I_STAR

    if t >= T_FLASH:
        age = t - T_FLASH
        rsw = 1.7 * age
        sw_env = math.exp(-age * 1.2) * 0.95
        if sw_env > 0.14:
            sw_w = max(0.022, 0.95 * ch / U0)
            inv_sw = np.float32(1.0 / sw_w)
            for off, c_rgb in (
                (0.0, (255.0, 70.0, 90.0)),
                (-0.05 - 0.03 * age, (70.0, 150.0, 255.0)),
                (-0.025, (255.0, 240.0, 230.0)),
            ):
                sw = np.exp(-(((d - np.float32(rsw + off)) * inv_sw) ** 2)) * np.float32(sw_env)
                m_sw = (sw > 0.15) & (bri < sw)
                if np.any(m_sw):
                    col[m_sw] = np.array(c_rgb, dtype=np.float32) * sw[m_sw][:, None]
                    idx[m_sw] = I_DOT
                    bri[m_sw] = sw[m_sw]

        if age < 0.7:
            k_ray = np.float32(math.exp(-age * 5.0) * 1.6)
            ray_a = scene["RAY_A"][:, None]
            ray_l = scene["RAY_L"][:, None] * np.float32(0.3 + 2.5 * age)
            rr_ = np.float32(0.04) + (ray_l - np.float32(0.04)) * scene["RAY_T"][None, :]
            rx = (np.float32(hsx) + rr_ * np.cos(ray_a)).ravel()
            ry = (np.float32(hsy) + rr_ * np.sin(ray_a)).ravel()
            rb = (
                k_ray
                * np.power(np.float32(1.0) - scene["RAY_T"][None, :], np.float32(0.7))
                * np.ones((RAYS, 1), dtype=np.float32)
            ).ravel()
            ray_chs = np.repeat(
                _char_for(np, np.cos(scene["RAY_A"]) * np.float32(ch), np.sin(scene["RAY_A"]) * np.float32(cw)),
                scene["RAY_T"].size,
            )
            splat(rx, ry, rb, np.array([255.0, 235.0, 210.0], dtype=np.float32), ray_chs)

    # --- 4. C-суміжний 4-канальний бліттинг + bloom-еквівалент GaussianBlur(5) ---
    has = (bri >= 0.0) | (col.max(axis=-1) > 20.0)
    idx_vis = np.where(has, idx, 0)

    cov = at_cov[idx_vis][..., None]
    base_pre = _BG_RGB + np.float32(0.10) * col + nebula
    avg_cell = np.clip(base_pre + cov * (col - base_pre), 0.0, 255.0)
    emit = np.maximum(np.float32(0.0), avg_cell - _BG_RGB)
    glow = _cell_blur(emit, passes_x=(2 if cw <= 6 else 1), passes_y=1) * np.float32(1.15)

    base_rgb = base_pre + glow
    fg_rgb = col + glow

    bg_bgra = np.empty((rows, cols, 4), dtype=np.int16)
    bg_bgra[..., :3] = np.clip(base_rgb[..., ::-1], 0.0, 255.0).astype(np.int16)
    bg_bgra[..., 3] = 255

    diff_bgra = np.zeros((rows, cols, 4), dtype=np.int16)
    diff_bgra[..., :3] = np.clip(fg_rgb[..., ::-1], 0.0, 255.0).astype(np.int16) - bg_bgra[..., :3]

    oh, ow = rows * ch, cols * cw
    n_el = oh * ow * 4
    tmp_i16 = scene["TMP_I16_POOL"][:n_el].reshape(rows, cols, ch, cw, 4)
    tmp_u8 = scene["TMP_U8_POOL"][:n_el].reshape(rows, cols, ch, cw, 4)

    g = at_i16[idx_vis]
    np.multiply(g[..., None], diff_bgra[:, :, None, None, :], out=tmp_i16)
    np.right_shift(tmp_i16, 7, out=tmp_i16)
    tmp_i16 += bg_bgra[:, :, None, None, :]
    np.copyto(tmp_u8, tmp_i16, casting="unsafe")

    if oh == HEIGHT and ow == WIDTH:
        frame_buf.reshape(rows, ch, cols, cw, 4)[:] = tmp_u8.swapaxes(1, 2)
    else:
        frame_buf[:] = _BG_BGRA
        iy, ix = int(y0), int(x0)
        frame_buf[iy : iy + oh, ix : ix + ow] = tmp_u8.swapaxes(1, 2).reshape(oh, ow, 4)


class _AsciiCanvasWidget(QWidget):
    """Віджет із фоновим потоком рендерингу та безблокувальною потрійною буферизацією."""

    _frame_ready = Signal()

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        time_provider: Optional[Callable[[], Optional[float]]] = None,
        audio_unavailable: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(parent)
        import numpy as np

        self._time_provider = time_provider
        self._audio_unavailable = audio_unavailable
        self._wait_audio_t0 = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self._scene = _make_scene()
        self._sim = _Sim(self._scene)
        self._frame_bufs = [
            np.empty((HEIGHT, WIDTH, 4), dtype=np.uint8)
            for _ in range(3)
        ]
        for buf in self._frame_bufs:
            buf[:] = _BG_BGRA
        self._images = [
            QImage(buf.data, WIDTH, HEIGHT, WIDTH * 4, QImage.Format.Format_RGB32)
            for buf in self._frame_bufs
        ]

        self._latest_idx = 0
        self._in_paint_idx = -1
        self._buf_lock = threading.Lock()
        self._update_pending = False
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._start_t = time.perf_counter()

        self._frame_ready.connect(self._on_frame_ready)
        self.render_frame(0.0)

    def _pick_write_idx_locked(self) -> int:
        for i in (0, 1, 2):
            if i != self._latest_idx and i != self._in_paint_idx:
                return i
        return 0

    def start_animation(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop_event.clear()
        self._start_t = time.perf_counter()
        self._wait_audio_t0 = self._start_t
        self._sim = _Sim(self._scene)
        self._worker = threading.Thread(
            target=self._render_loop,
            daemon=True,
            name="EasterEggRender",
        )
        self._worker.start()

    def stop_animation(self) -> None:
        self._stop_event.set()
        w = self._worker
        if w is not None and w.is_alive() and w is not threading.current_thread():
            w.join(timeout=0.6)
        self._worker = None

    def _render_loop(self) -> None:
        target_dt = 1.0 / TARGET_FPS
        next_t = time.perf_counter()
        while not self._stop_event.is_set():
            now = time.perf_counter()
            raw_t: Optional[float] = self._time_provider() if self._time_provider is not None else None
            if raw_t is None:
                if (
                    self._time_provider is not None
                    and not (self._audio_unavailable is not None and self._audio_unavailable())
                    and (now - self._wait_audio_t0) < 1.5
                ):
                    self._start_t = now
                    raw_t = 0.0
                else:
                    self._time_provider = None
                    raw_t = now - self._start_t
            t = raw_t % CYCLE_DURATION
            if t < self._sim.t - 1e-6:
                self._sim = _Sim(self._scene)
            self._sim.advance_to(t)

            with self._buf_lock:
                write_idx = self._pick_write_idx_locked()

            _render_frame_bgra(self._scene, self._sim, self._frame_bufs[write_idx])

            need_emit = False
            with self._buf_lock:
                self._latest_idx = write_idx
                if not self._update_pending:
                    self._update_pending = True
                    need_emit = True
            if need_emit:
                self._frame_ready.emit()

            next_t += target_dt
            rem = next_t - time.perf_counter()
            if rem < -target_dt:
                next_t = time.perf_counter()
            elif rem > 0.002:
                if self._stop_event.wait(rem - 0.0015):
                    break
            while not self._stop_event.is_set() and time.perf_counter() < next_t:
                pass

    def _on_frame_ready(self) -> None:
        with self._buf_lock:
            self._update_pending = False
        self.update()

    def render_frame(self, elapsed_s: Optional[float] = None) -> None:
        raw_t = (time.perf_counter() - self._start_t) if elapsed_s is None else float(elapsed_s)
        t = raw_t % CYCLE_DURATION
        if t < self._sim.t - 1e-6:
            self._sim = _Sim(self._scene)
        self._sim.advance_to(t)
        with self._buf_lock:
            write_idx = self._pick_write_idx_locked()
        _render_frame_bgra(self._scene, self._sim, self._frame_bufs[write_idx])
        with self._buf_lock:
            self._latest_idx = write_idx
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with self._buf_lock:
            paint_idx = self._latest_idx
            self._in_paint_idx = paint_idx
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawImage(self.rect(), self._images[paint_idx])
            painter.end()
        finally:
            with self._buf_lock:
                self._in_paint_idx = -1



from ui.theme_canvas import _EasterEggAudioPlayer, get_easter_egg_audio_path


class DedProgerEasterEggDialog(QDialog):
    """Вікно пасхалки «Black Hole», що відкривається при натисканні на нік DedProger."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        enable_audio: Optional[bool] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("blackhole")
        self.setStyleSheet(f"QDialog {{ background-color: {BG_HEX}; }}")

        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"

        side = 720
        if not is_offscreen:
            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                side = max(480, int(min(avail.width(), avail.height()) * 0.92))
        self.setFixedSize(side, side)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._audio_player = _EasterEggAudioPlayer(
            audio_path=get_easter_egg_audio_path("core/presets/deep_field.ogg"),
            start_delay_sec=0.0,
            audio_filename="core/presets/deep_field.ogg",
        )
        should_play_audio = enable_audio if enable_audio is not None else (not is_offscreen)

        self._canvas = _AsciiCanvasWidget(
            self,
            time_provider=self._audio_player.get_playback_time if should_play_audio else None,
            audio_unavailable=self._audio_player.is_unavailable if should_play_audio else None,
        )
        lay.addWidget(self._canvas)

        if should_play_audio:
            self._audio_player.start()

        if not is_offscreen:
            self._canvas.start_animation()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            from ui.dialogs import center_dialog_on_screen

            center_dialog_on_screen(self)
            return
        except Exception:
            pass
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            c = scr.availableGeometry().center()
            self.move(c.x() - self.width() // 2, c.y() - self.height() // 2)

    def done(self, result: int) -> None:
        self._canvas.stop_animation()
        self._audio_player.stop()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._canvas.stop_animation()
        self._audio_player.stop()
        super().closeEvent(event)
