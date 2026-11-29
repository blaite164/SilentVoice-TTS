"""
core/fx/wing_shader.py — Процедурний ASCII-рендерер графічних пресетів (60 FPS).
Біле крило зліва на нічному небі, чорне крило справа на місячному серпанку.
Працює як окремий скрипт (python файл.py) і як модуль core/fx/wing_shader.py.
Esc — закрити, рух миші — легкий паралакс, ЛКМ — додати пір'їну.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import random
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QShortcut,
)
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

# --- Нативна ASCII-сітка 1:1 (логічні розміри + автоматичний HiDPI-рендеринг) ---
COLS = 136
ROWS = 74
CW = 6
CH = 10
WIDTH = COLS * CW    # 816 логічних px
HEIGHT = ROWS * CH   # 740 логічних px
ASPECT = WIDTH / HEIGHT
TARGET_FPS = 60
CYCLE_DURATION = 24.0
BG_HEX = "#080a11"

# --- Параметри крил та вільного пір'я ---
LUT_W, LUT_H = 44, 108
N_LOOSE_SIDE = 9
N_LOOSE = N_LOOSE_SIDE * 2
N_STARS = 180
N_WIND = 42
MAX_EXTRA_FEATHERS = 8

CHARS = "".join(chr(c) for c in range(32, 127))
I_SPACE = 0
I_DOT, I_COMMA, I_APOS = CHARS.index("."), CHARS.index(","), CHARS.index("'")
I_COLON, I_TILDE, I_DASH = CHARS.index(":"), CHARS.index("~"), CHARS.index("-")
I_EQ, I_STAR = CHARS.index("="), CHARS.index("*")
I_SLASH, I_BSLASH, I_BAR = CHARS.index("/"), CHARS.index("\\"), CHARS.index("|")
I_HASH, I_PCT = CHARS.index("#"), CHARS.index("%")

_DIR_STROKE = (I_DASH, I_SLASH, I_BAR, I_BSLASH)  # 0°, 45°, 90°, 135°
_ATLAS_CACHE: Dict[Tuple[bool, int, int], np.ndarray] = {}
_BG_BGRA = np.array([17, 10, 8, 255], dtype=np.uint8)


def _sstep(a: float, b: float, x: float) -> float:
    u = max(0.0, min(1.0, (x - a) / (b - a)))
    return u * u * (3.0 - 2.0 * u)


def _dir_glyph(dx: float, dy: float) -> int:
    """Повертає ASCII-штрих ('-', '/', '|', '\\') під точним екранним кутом (dy вниз)."""
    ang = (math.degrees(math.atan2(-dy, dx)) + 22.5) % 180.0
    return _DIR_STROKE[int(ang // 45.0) & 3]


def _pick_render_scale(dpr: float) -> float:
    """Підбирає точний множник гліфів (6x10, 9x15 або 12x20) для чіткості на HiDPI."""
    if dpr <= 1.15:
        return 1.0
    if dpr <= 1.75:
        return 1.5
    return 2.0


def _get_atlas(scale: float = 1.0) -> np.ndarray:
    """Растеризує моноширинний ASCII-атлас (CW*scale x CH*scale) у int16 [0..128]."""
    has_qt = QGuiApplication.instance() is not None
    cw_px = int(round(CW * scale))
    ch_px = int(round(CH * scale))
    key = (has_qt, cw_px, ch_px)
    if key in _ATLAS_CACHE:
        return _ATLAS_CACHE[key]

    at_f = np.zeros((len(CHARS), ch_px, cw_px), dtype=np.float32)
    if has_qt:
        font = QFont("Consolas")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        font.setBold(True)
        font.setPixelSize(max(8, ch_px - int(round(scale))))
        img = QImage(cw_px, ch_px, QImage.Format.Format_Grayscale8)
        bpl = img.bytesPerLine()
        p = QPainter(img)
        p.setFont(font)
        p.setPen(QColor(255, 255, 255))
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRect(0, 0, cw_px, ch_px)
        flags = int(Qt.AlignmentFlag.AlignCenter)
        for i, c in enumerate(CHARS):
            if c == " ":
                continue
            img.fill(0)
            p.drawText(rect, flags, c)
            raw = np.frombuffer(img.constBits(), dtype=np.uint8)[: ch_px * bpl].reshape(ch_px, bpl)[:, :cw_px]
            at_f[i] = np.power(np.clip((raw.astype(np.float32) / 255.0) * 1.25, 0.0, 1.0), 0.78)
        p.end()
    else:
        for i, c in enumerate(CHARS):
            if c == " ":
                continue
            if c in ".,`'":
                at_f[i, ch_px - 2 :, cw_px // 2] = 0.9
            elif c in "-_=~":
                at_f[i, ch_px // 2, :] = 0.9
            elif c in "|!Il1":
                at_f[i, 1 : ch_px - 1, cw_px // 2] = 0.9
            else:
                at_f[i, 1 : ch_px - 1, 1 : cw_px - 1] = 0.85

    at_i16 = np.rint(at_f * 128.0).astype(np.int16)
    _ATLAS_CACHE[key] = at_i16
    return at_i16


def _build_feather_lut(seed: int, *, loose: bool) -> Dict[str, np.ndarray]:
    """
    Попередньо запікає анатомію пера та слоти символів у LUT (44x108):
      kind: 0=порожньо, 1=стрижень/очин, 2=тіло опахала, 3=контур/проріз, 4=пух біля основи.
      slot_w / slot_b: індекси слотів для швидкого вибору ASCII-символу без вкладених np.where.
    """
    rng = np.random.default_rng(seed)
    v = np.linspace(0.0, 1.0, LUT_H, dtype=np.float32)[:, None]
    u = np.linspace(-1.0, 1.0, LUT_W, dtype=np.float32)[None, :]
    au = np.abs(u)
    side_pos = u >= 0.0
    ph = float(rng.uniform(0.0, 6.28))

    v_start = 0.21 if loose else 0.08
    shaft_w = np.float32(0.095 if loose else 0.085) * (np.float32(1.0) - np.float32(0.55) * v)
    is_shaft = (v >= 0.02) & (v <= 0.94) & (au <= shaft_w)

    # Борідки виходять зі стрижня вгору під гострим кутом
    v_root = v - np.float32(0.28) * au + np.float32(0.05) * (au * au)
    t_v = np.clip((v_root - np.float32(v_start)) * np.float32(1.0 / (0.97 - v_start)), np.float32(0.0), np.float32(1.0))
    asym = np.where(side_pos, np.float32(1.06), np.float32(0.84))
    vane_w = np.float32(1.74) * asym * np.power(t_v, np.float32(0.36)) * np.power(np.float32(1.0) - t_v, np.float32(0.46))
    vane_w = np.where((v_root > v_start) & (v_root < 0.975), vane_w, np.float32(0.0))

    r_norm = au / np.maximum(vane_w, np.float32(1e-4))
    in_vane = (vane_w > 0.06) & (r_norm <= 1.0) & (~is_shaft)

    # Чіткі діагональні V-прорізи в опахалі
    notch_cut = np.zeros((LUT_H, LUT_W), dtype=bool)
    notch_edge = np.zeros((LUT_H, LUT_W), dtype=bool)
    splits_l = (0.38, 0.59, 0.78) if loose else (0.48, 0.74)
    splits_r = (0.46, 0.67, 0.84) if loose else (0.58, 0.82)
    base_gap = 0.038 if loose else 0.026
    for s_flag, ys in ((False, splits_l), (True, splits_r)):
        on_s = in_vane & (side_pos == s_flag)
        for idx_n, by in enumerate(ys):
            yn = np.float32(by + float(rng.uniform(-0.02, 0.02)))
            r_start = np.float32((0.28 if loose else 0.42) + 0.08 * idx_n)
            open_r = np.clip((r_norm - r_start) / (np.float32(1.0) - r_start), np.float32(0.0), np.float32(1.0))
            gap = np.float32(base_gap) * np.power(open_r, np.float32(0.80))
            dv_n = np.abs(v_root - yn)
            notch_cut |= on_s & (open_r > 0.04) & (dv_n < gap)
            notch_edge |= on_s & (open_r > 0.04) & (dv_n >= gap) & (dv_n < gap + np.float32(0.045))
    in_vane &= ~notch_cut

    # Легкий пух біля основи вільного пера
    is_down = np.zeros((LUT_H, LUT_W), dtype=bool)
    if loose:
        v_dn = v - np.float32(0.15) * au
        dn_env = np.exp(-(((v_dn - np.float32(0.20)) * np.float32(1.0 / 0.042)) ** 2))
        wisp = np.sin(v_dn * np.float32(90.0) + au * np.float32(14.0) + np.float32(ph))
        is_down = (~is_shaft) & (~in_vane) & (dn_env > 0.16) & (au < np.float32(0.85) * dn_env) & (wisp > 0.18)

    strand = (np.float32(0.5) + np.float32(0.5) * np.sin(
        v_root * np.float32(115.0) + np.where(side_pos, np.float32(1.1), np.float32(-1.1)) + np.float32(ph)
    )).astype(np.float32)

    kind = np.zeros((LUT_H, LUT_W), dtype=np.uint8)
    kind[is_down] = 4
    kind[in_vane] = 2
    kind[in_vane & ((r_norm > 0.72) | notch_edge)] = 3
    kind[is_shaft] = 1

    # Запечені слоти символів:
    # 0=стрижень, 1=ліва борідка, 2=права борідка, 3='~', 4='.', 5="'", 6='=', 7=':', 8=',', 9='%', 10='#'
    barb_slot = np.where(side_pos, np.uint8(2), np.uint8(1))
    is_out = kind == 3

    slot_w = np.where(
        is_shaft, np.uint8(0),
        np.where(is_down, np.where(strand > 0.50, np.uint8(3), np.uint8(4)),
                 np.where(is_out, np.where(strand > 0.32, barb_slot, np.uint8(5)),
                          np.where(strand > 0.56, barb_slot, np.where(strand > 0.28, np.uint8(6), np.uint8(7))))),
    ).astype(np.uint8)

    slot_b = np.where(
        is_shaft, np.uint8(0),
        np.where(is_down, np.where(strand > 0.50, np.uint8(8), np.uint8(4)),
                 np.where(is_out, np.where(strand > 0.28, barb_slot, np.uint8(7)),
                          np.where(strand > 0.52, barb_slot, np.where(strand > 0.24, np.uint8(9), np.uint8(10))))),
    ).astype(np.uint8)

    return {"kind": kind, "strand": strand, "slot_w": slot_w, "slot_b": slot_b}


def _build_wing_layout() -> List[Dict[str, Any]]:
    """
    Формує 24 пера для одного крила в строгому порядку малювання (від передніх покривних до нижніх махових),
    завдяки чому пера укладаються як черепиця без жодного проходження одне крізь одне.
    """
    feathers: List[Dict[str, Any]] = []
    tiers = (
        (2, 5, 0.02, 0.46, 0.055, 0.00, 0.40, -14.0, 0.94),
        (1, 8, 0.03, 0.76, 0.030, 0.01, 0.65, -7.0, 0.86),
        (0, 11, 0.04, 1.00, 0.000, 0.02, 1.00, 0.0, 0.78),
    )
    fid = 0
    for tier, count, u0, u1, y_off, x_off, len_mul, ang_off_deg, shade_base in tiers:
        for i in range(count):
            frac = i / max(1, count - 1)
            u = u0 + (u1 - u0) * frac
            bx = 0.08 + 0.46 * (u ** 0.88) - x_off
            by = -0.02 + 0.44 * math.sin(0.74 * math.pi * (u ** 0.74)) + y_off

            base_len = 0.31 + 0.16 * (u ** 0.72) * (1.0 - 0.12 * (u ** 3.2))
            length = base_len * len_mul
            width = length * (0.23 if tier == 0 else 0.27)

            dir_deg = -82.0 + 96.0 * (u ** 0.90) + ang_off_deg
            bend = 0.24 + 0.14 * (1.0 - u)

            feathers.append({
                "tier": tier,
                "u": u,
                "u115": u ** 1.15,
                "bx": bx,
                "by": by,
                "length": length,
                "half_width": width * 0.5,
                "dir_rad": math.radians(dir_deg),
                "bend": bend,
                "shade": shade_base + 0.18 * frac,
                "lut_idx": fid % 4,
            })
            fid += 1
    return feathers


def _make_scene(scale: float = 1.0) -> Dict[str, Any]:
    cw_px = int(round(CW * scale))
    ch_px = int(round(CH * scale))
    img_w = COLS * cw_px
    img_h = ROWS * ch_px

    at_i16 = _get_atlas(scale)
    wing_luts = [_build_feather_lut(100 + i, loose=False) for i in range(4)]
    loose_luts = [_build_feather_lut(200 + i, loose=True) for i in range(4)]

    # Світові координати клітинок сітки: WX ∈ [-ASPECT, +ASPECT], WY ∈ [-1, +1]
    xs = ((np.arange(COLS, dtype=np.float32) + 0.5) / COLS - 0.5) * 2.0 * ASPECT
    ys = (0.5 - (np.arange(ROWS, dtype=np.float32) + 0.5) / ROWS) * 2.0
    WX, WY = np.meshgrid(xs, ys)
    WY_1D = ys[:, None]
    WR = np.hypot(WX / np.float32(ASPECT), WY).astype(np.float32)

    # Попередньо обчислений базовий фон (ніч vs місячний серпанок)
    vig_dark = np.clip(np.float32(1.0) - WR * np.float32(0.28), np.float32(0.55), np.float32(1.0))
    vig_light = np.clip(np.float32(1.04) - WR * np.float32(0.32), np.float32(0.60), np.float32(1.02))
    bg_dark = np.stack(
        (np.float32(9.0) * vig_dark, np.float32(12.0) * vig_dark, np.float32(20.0) * vig_dark),
        axis=-1,
    )
    bg_light = np.stack(
        (np.float32(196.0) * vig_light, np.float32(202.0) * vig_light, np.float32(216.0) * vig_light),
        axis=-1,
    )
    bg_diff = (bg_light - bg_dark).astype(np.float32)

    rng = np.random.default_rng(91)

    # 18 вільних пір'їн (9 білих зліва, 9 чорних справа)
    loose_feathers: List[Dict[str, Any]] = []
    for i in range(N_LOOSE):
        is_w = i < N_LOOSE_SIDE
        side = -1.0 if is_w else 1.0
        idx_s = i % N_LOOSE_SIDE
        phase_frac = idx_s / float(N_LOOSE_SIDE)
        crosses = idx_s in (2, 6)
        loose_feathers.append({
            "is_white": is_w,
            "side": side,
            "in_front": (idx_s % 2) == 0,
            "phase_frac": phase_frac,
            "x_start": side * (0.28 + 0.64 * ((idx_s * 0.37) % 1.0)),
            "x_drift": (-side * 0.42) if crosses else (side * float(rng.uniform(-0.12, 0.22))),
            "sway_a": float(rng.uniform(0.08, 0.17)),
            "sway_cycles": float(rng.choice([2.0, 3.0])),
            "ph": float(rng.uniform(0.0, 6.28)),
            "length": float(rng.uniform(0.24, 0.35)),
            "width_mul": float(rng.uniform(0.27, 0.33)),
            "dir_base": (math.pi * 0.68 if is_w else math.pi * 0.32) + float(rng.uniform(-0.35, 0.35)),
            "bend": side * float(rng.uniform(0.18, 0.32)),
            "lut_idx": idx_s % 4,
        })

    # Зорі
    stars_b = (0.22 + 0.58 * np.power(rng.random(N_STARS), 1.6)).astype(np.float32)

    # Векторизовані хвилясті потоки вітру (точна кратність 24с -> 100% безшовна петля)
    wind_y0 = rng.uniform(-0.88, 0.88, N_WIND).astype(np.float32)
    wind_x0 = rng.uniform(-ASPECT, ASPECT, N_WIND).astype(np.float32)
    wind_cycles = rng.integers(3, 7, N_WIND)
    wind_spd = (wind_cycles * (2.0 * ASPECT) / CYCLE_DURATION).astype(np.float32)
    wind_len = rng.integers(3, 8, N_WIND)
    wind_wave_a = rng.uniform(0.018, 0.045, N_WIND).astype(np.float32)
    wind_wave_ph = rng.uniform(0.0, 6.28, N_WIND).astype(np.float32)

    w_seg_idx = np.repeat(np.arange(N_WIND, dtype=np.int32), wind_len)
    w_seg_k = np.concatenate([np.arange(int(l), dtype=np.int32) for l in wind_len])
    w_seg_ch = np.concatenate([
        np.array(
            [I_TILDE if k == l // 2 else (I_DASH if 0 < k < l - 1 else I_DOT) for k in range(int(l))],
            dtype=np.int32,
        )
        for l in wind_len
    ])

    ch_lut = np.array(
        [I_BAR, I_SLASH, I_BSLASH, I_TILDE, I_DOT, I_APOS, I_EQ, I_COLON, I_COMMA, I_PCT, I_HASH],
        dtype=np.int32,
    )

    return {
        "scale": scale,
        "cw_px": cw_px,
        "ch_px": ch_px,
        "img_w": img_w,
        "img_h": img_h,
        "at_i16": at_i16,
        "wing_luts": wing_luts,
        "loose_luts": loose_luts,
        "wing_layout": _build_wing_layout(),
        "loose_feathers": loose_feathers,
        "WX": WX,
        "WY": WY,
        "WY_1D": WY_1D,
        "bg_dark": bg_dark,
        "bg_diff": bg_diff,
        "stars_r": rng.integers(0, ROWS, N_STARS),
        "stars_c": rng.integers(0, COLS, N_STARS),
        "stars_b": stars_b,
        "stars_ph": rng.uniform(0.0, 6.28, N_STARS).astype(np.float32),
        "stars_sp": rng.choice(np.array([1.0, 2.0, 3.0], dtype=np.float32), size=N_STARS)
        * np.float32(2.0 * math.pi / CYCLE_DURATION),
        "stars_ch": np.where(stars_b > 0.56, I_STAR, np.where(stars_b > 0.35, I_COLON, I_DOT)).astype(np.int32),
        "wind_y0": wind_y0,
        "wind_x0": wind_x0,
        "wind_spd": wind_spd,
        "wind_wave_a": wind_wave_a,
        "wind_wave_ph": wind_wave_ph,
        "w_seg_idx": w_seg_idx,
        "w_seg_k": w_seg_k,
        "w_seg_ch": w_seg_ch,
        "ch_lut": ch_lut,
        # Попередньо виділені буфери (без зайвих алокацій на кожному кадрі)
        "occ": np.empty((ROWS, COLS), dtype=bool),
        "occ_front": np.empty((ROWS, COLS), dtype=bool),
        "cell_bg": np.zeros((ROWS, COLS, 3), dtype=np.float32),
        "cell_fg": np.zeros((ROWS, COLS, 3), dtype=np.float32),
        "cell_ch": np.zeros((ROWS, COLS), dtype=np.int32),
        "bg_bgra": np.full((ROWS, COLS, 4), 255, dtype=np.int16),
        "fg_bgr": np.zeros((ROWS, COLS, 3), dtype=np.int16),
        "diff_bgra": np.zeros((ROWS, COLS, 4), dtype=np.int16),
        "prev_ch": np.full((ROWS, COLS), -1, dtype=np.int32),
        "prev_bg": np.full((ROWS, COLS, 3), -1, dtype=np.int16),
        "prev_fg": np.full((ROWS, COLS, 3), -1, dtype=np.int16),
        "canvas_buf": np.empty((img_h, img_w, 4), dtype=np.uint8),
        "TMP_G": np.empty((ROWS, COLS, ch_px, cw_px), dtype=np.int16),
        "TMP_I16": np.empty((ROWS, COLS, ch_px, cw_px, 4), dtype=np.int16),
        "TMP_U8": np.empty((ROWS, COLS, ch_px, cw_px, 4), dtype=np.uint8),
    }


def _stamp_feather(
    sc: Dict[str, Any],
    *,
    ax: float,
    ay: float,
    dir_rad: float,
    length: float,
    half_width: float,
    bend: float,
    is_white: bool,
    shade: float,
    lut: Dict[str, np.ndarray],
    light_field: np.ndarray,
    occ_mask: np.ndarray,
    alpha_fade: float = 1.0,
) -> None:
    """
    Растеризує вигнуту пір'їну у світових координатах (WX, WY) із пошаровим перекриттям
    та справжнім альфа-змішуванням для плавної появи й зникнення вільного пір'я.
    """
    if length < 0.04 or half_width < 0.008 or alpha_fade < 0.04:
        return

    vy_x, vy_y = math.cos(dir_rad), math.sin(dir_rad)
    vx_x, vx_y = vy_y, -vy_x

    max_x_ext = half_width * (1.12 + abs(bend))
    cx = ax + 0.5 * length * vy_x + 0.45 * bend * half_width * vx_x
    cy = ay + 0.5 * length * vy_y + 0.45 * bend * half_width * vx_y
    ex = abs(0.5 * length * vy_x) + abs(max_x_ext * vx_x) + 0.03
    ey = abs(0.5 * length * vy_y) + abs(max_x_ext * vx_y) + 0.03

    c0 = max(0, int(math.floor(((cx - ex) / (2.0 * ASPECT) + 0.5) * COLS)))
    c1 = min(COLS, int(math.ceil(((cx + ex) / (2.0 * ASPECT) + 0.5) * COLS)) + 1)
    r0 = max(0, int(math.floor((0.5 - (cy + ey) * 0.5) * ROWS)))
    r1 = min(ROWS, int(math.ceil((0.5 - (cy - ey) * 0.5) * ROWS)) + 1)
    if c0 >= c1 or r0 >= r1:
        return

    occ_sub = occ_mask[r0:r1, c0:c1]
    dx = sc["WX"][r0:r1, c0:c1] - np.float32(ax)
    dy = sc["WY"][r0:r1, c0:c1] - np.float32(ay)

    v = (dx * np.float32(vy_x) + dy * np.float32(vy_y)) * np.float32(1.0 / length)
    u_raw = (dx * np.float32(vx_x) + dy * np.float32(vx_y)) * np.float32(1.0 / half_width)
    u = u_raw - np.float32(bend) * (v * v)

    cand = (~occ_sub) & (v >= 0.0) & (v <= 1.0) & (u >= -1.0) & (u <= 1.0)
    if not np.any(cand):
        return

    uc, vc = u[cand], v[cand]
    ix = np.clip(((uc + np.float32(1.0)) * np.float32(0.5 * (LUT_W - 1))).astype(np.int32), 0, LUT_W - 1)
    iy = np.clip((vc * np.float32(LUT_H - 1)).astype(np.int32), 0, LUT_H - 1)
    kc = lut["kind"][iy, ix]

    # Суцільний тонкий стрижень навіть на вузьких перах
    cell_u = (2.0 * ASPECT / COLS) / max(half_width, 1e-4)
    thin_override = False
    if cell_u > 0.14:
        thin_sh = (vc >= 0.02) & (vc <= 0.93) & (np.abs(uc) <= np.float32(0.52 * cell_u))
        if np.any(thin_sh):
            kc = np.where(thin_sh, np.uint8(1), kc)
            thin_override = True

    hit = kc > 0
    if not np.any(hit):
        return

    cr, cc = np.nonzero(cand)
    hr, hc = cr[hit], cc[hit]
    hk = kc[hit]
    iy_h, ix_h = iy[hit], ix[hit]
    hs = lut["strand"][iy_h, ix_h]

    if alpha_fade >= 0.55:
        occ_sub[hr, hc] = True

    # Швидкий вибір символу через запечені слоти LUT
    sh_ch = _dir_glyph(vy_x, -vy_y)
    bl_ch = _dir_glyph(-0.68 * vx_x + 0.73 * vy_x, -(-0.68 * vx_y + 0.73 * vy_y))
    br_ch = _dir_glyph(0.68 * vx_x + 0.73 * vy_x, -(0.68 * vx_y + 0.73 * vy_y))
    ch_lut = sc["ch_lut"]
    ch_lut[0], ch_lut[1], ch_lut[2] = sh_ch, bl_ch, br_ch

    is_sh = hk == 1
    is_out = hk == 3
    is_dn = hk == 4

    slots = (lut["slot_w"] if is_white else lut["slot_b"])[iy_h, ix_h]
    if thin_override:
        slots = np.where(is_sh, np.uint8(0), slots)
    new_ch = ch_lut[slots]

    bg_sub = sc["cell_bg"][r0:r1, c0:c1]
    fg_sub = sc["cell_fg"][r0:r1, c0:c1]
    ch_sub = sc["cell_ch"][r0:r1, c0:c1]
    lf_hit = light_field[r0:r1, c0:c1][hr, hc]

    sf = np.float32(shade)

    if is_white:
        lit = np.clip(sf * (np.float32(0.84) + np.float32(0.18) * hs), 0.35, 1.05)
        wr = np.clip(np.float32(238.0) * lit, 0.0, 255.0)
        wg = np.clip(np.float32(242.0) * lit, 0.0, 255.0)
        wb = np.clip(np.float32(252.0) * lit, 0.0, 255.0)

        dark_rim = is_out & (lf_hit > 0.45)
        bg_mul = np.where(is_dn, np.float32(0.22), np.where(is_sh, np.float32(0.45), np.float32(0.32)))
        bg_r = np.where(dark_rim, np.float32(42.0), wr * bg_mul)
        bg_g = np.where(dark_rim, np.float32(46.0), wg * bg_mul)
        bg_b = np.where(dark_rim, np.float32(58.0), wb * bg_mul)

        bright_part = is_sh | is_out
        fg_r = np.where(dark_rim, np.float32(22.0), np.where(bright_part, np.minimum(255.0, wr + 22.0), wr))
        fg_g = np.where(dark_rim, np.float32(26.0), np.where(bright_part, np.minimum(255.0, wg + 20.0), wg))
        fg_b = np.where(dark_rim, np.float32(36.0), np.where(bright_part, np.minimum(255.0, wb + 12.0), wb))
    else:
        on_dark = lf_hit < 0.55
        core_bg = np.where(is_dn, np.float32(34.0), np.float32(11.0))
        core_fg = np.clip(np.float32(24.0) + np.float32(58.0) * hs * sf, 14.0, 96.0)
        rim_fg = np.where(on_dark, np.float32(205.0) * sf, np.float32(158.0) * sf)
        shaft_fg = np.where(on_dark, np.float32(185.0) * sf, np.float32(138.0) * sf)

        bg_r = core_bg
        bg_g = core_bg + np.float32(1.0)
        bg_b = core_bg + np.float32(4.0)

        val = np.where(is_sh, shaft_fg, np.where(is_out, rim_fg, np.where(is_dn, np.float32(48.0), core_fg)))
        fg_r = val * np.float32(0.95)
        fg_g = val * np.float32(0.97)
        fg_b = np.minimum(255.0, val * np.float32(1.05))

    # Справжнє альфа-змішування для плавного танення білого й чорного вільного пір'я
    if alpha_fade < 0.995:
        a = np.float32(alpha_fade)
        inv_a = np.float32(1.0 - alpha_fade)
        p_bg_r, p_bg_g, p_bg_b = bg_sub[hr, hc, 0], bg_sub[hr, hc, 1], bg_sub[hr, hc, 2]
        prev_is_sp = ch_sub[hr, hc] == I_SPACE
        p_fg_r = np.where(prev_is_sp, p_bg_r, fg_sub[hr, hc, 0])
        p_fg_g = np.where(prev_is_sp, p_bg_g, fg_sub[hr, hc, 1])
        p_fg_b = np.where(prev_is_sp, p_bg_b, fg_sub[hr, hc, 2])

        bg_r = p_bg_r * inv_a + bg_r * a
        bg_g = p_bg_g * inv_a + bg_g * a
        bg_b = p_bg_b * inv_a + bg_b * a
        fg_r = p_fg_r * inv_a + fg_r * a
        fg_g = p_fg_g * inv_a + fg_g * a
        fg_b = p_fg_b * inv_a + fg_b * a

        if alpha_fade < 0.30:
            new_ch = np.where(is_sh, new_ch, np.where(hs > 0.52, I_COLON, I_DOT))

    bg_sub[hr, hc, 0], bg_sub[hr, hc, 1], bg_sub[hr, hc, 2] = bg_r, bg_g, bg_b
    fg_sub[hr, hc, 0], fg_sub[hr, hc, 1], fg_sub[hr, hc, 2] = fg_r, fg_g, fg_b
    ch_sub[hr, hc] = new_ch


def _draw_loose_layer(
    sc: Dict[str, Any],
    t: float,
    light_field: np.ndarray,
    want_front: bool,
    px: float,
    py: float,
) -> None:
    loose_luts = sc["loose_luts"]
    occ_mask = sc["occ_front"] if want_front else sc["occ"]
    shade = 0.96 if want_front else 0.78
    for lf in sc["loose_feathers"]:
        if lf["in_front"] != want_front:
            continue
        u_t = (t / CYCLE_DURATION + lf["phase_frac"]) % 1.0
        fade = _sstep(0.0, 0.12, u_t) * (1.0 - _sstep(0.84, 1.0, u_t))
        if fade < 0.04:
            continue
        sw_a = 2.0 * math.pi * lf["sway_cycles"] * u_t + lf["ph"]
        fx = lf["x_start"] + lf["x_drift"] * u_t + lf["sway_a"] * math.sin(sw_a) + px
        fy = 0.88 - 1.98 * u_t + 0.05 * math.cos(sw_a * 2.0) + py
        f_dir = lf["dir_base"] + 0.34 * math.cos(sw_a)
        turn = 0.65 + 0.35 * abs(math.cos(sw_a * 0.5 + 0.4))
        f_len = lf["length"]
        _stamp_feather(
            sc,
            ax=fx,
            ay=fy,
            dir_rad=f_dir,
            length=f_len,
            half_width=f_len * lf["width_mul"] * 0.5 * turn,
            bend=lf["bend"] * (0.75 + 0.25 * math.sin(sw_a)),
            is_white=lf["is_white"],
            shade=shade,
            lut=loose_luts[lf["lut_idx"]],
            light_field=light_field,
            occ_mask=occ_mask,
            alpha_fade=fade,
        )


def _render_frame_bgra(
    sc: Dict[str, Any],
    total_t: float,
    frame_buf: np.ndarray,
    mx: float = 0.0,
    my: float = 0.0,
    extra_feathers: Tuple[Dict[str, Any], ...] = (),
) -> None:
    t = total_t % CYCLE_DURATION
    WX, WY, WY_1D = sc["WX"], sc["WY"], sc["WY_1D"]
    occ, occ_front = sc["occ"], sc["occ_front"]
    cell_bg, cell_fg, cell_ch = sc["cell_bg"], sc["cell_fg"], sc["cell_ch"]

    occ.fill(False)
    occ_front.fill(False)
    cell_ch.fill(I_SPACE)

    # --- 1. Параметри циклу, живий фон Інь-Ян, ореол шва та аура/тінь крил ---
    omega_cyc = (2.0 * math.pi) / CYCLE_DURATION
    beat_phase = 2.0 * math.pi * (t / 4.0)  # рівно 6 повних помахів за 24 с
    open_env = _sstep(0.0, 2.4, t) * (1.0 - _sstep(21.6, CYCLE_DURATION, t))
    fold = 0.62 * (1.0 - open_env)
    body_bob = -0.042 * math.sin(beat_phase) * open_env
    flap_mid = math.sin(beat_phase - 0.45) * open_env

    # 1D-розрахунок хвилястого шва (у 136 разів менше викликів sin)
    seam_x = np.float32(0.065) * np.sin(WY_1D * np.float32(2.8) - np.float32(t * omega_cyc * 3.0)) + np.float32(mx * 0.012)
    light_field = np.clip((WX - seam_x + np.float32(0.08)) * np.float32(1.0 / 0.16), np.float32(0.0), np.float32(1.0))
    light_field = light_field * light_field * (np.float32(3.0) - np.float32(2.0) * light_field)

    np.multiply(sc["bg_diff"], light_field[..., None], out=cell_bg)
    cell_bg += sc["bg_dark"]

    # М'який контрастний ореол уздовж шва Інь-Ян
    seam_d = np.abs(WX - seam_x)
    seam_halo = np.maximum(np.float32(0.0), np.float32(1.0) - seam_d * np.float32(1.0 / 0.19))
    seam_halo *= seam_halo
    inv_lf = np.float32(1.0) - light_field
    dark_s = seam_halo * inv_lf
    light_s = seam_halo * light_field
    cell_bg[..., 0] += dark_s * np.float32(15.0) - light_s * np.float32(13.0)
    cell_bg[..., 1] += dark_s * np.float32(19.0) - light_s * np.float32(12.0)
    cell_bg[..., 2] += dark_s * np.float32(32.0) - light_s * np.float32(7.0)

    # Місячне світіння за білим крилом і делікатна тінь під чорним крилом
    wing_cx = np.float32(0.42 * (1.0 - 0.30 * fold))
    wing_cy = np.float32(0.10 + body_bob + 0.08 * flap_mid)
    aura_amp = np.float32(0.45 + 0.55 * open_env)
    p_ax, p_ay = np.float32(mx * 0.030), np.float32(my * 0.022)
    glow_w = np.exp(-((WX + wing_cx - p_ax) ** 2 * np.float32(2.8) + (WY - wing_cy - p_ay) ** 2 * np.float32(3.4))) * aura_amp * inv_lf
    shad_b = np.exp(-((WX - wing_cx - p_ax) ** 2 * np.float32(2.8) + (WY - wing_cy + np.float32(0.06) - p_ay) ** 2 * np.float32(3.4))) * aura_amp * light_field
    cell_bg[..., 0] += glow_w * np.float32(14.0) - shad_b * np.float32(20.0)
    cell_bg[..., 1] += glow_w * np.float32(18.0) - shad_b * np.float32(19.0)
    cell_bg[..., 2] += glow_w * np.float32(28.0) - shad_b * np.float32(15.0)

    # Зорі та темні пилинки (із легким паралаксом)
    sr = (sc["stars_r"] + int(round(my * 1.4))) % ROWS
    sc_i = (sc["stars_c"] + int(round(mx * 2.2))) % COLS
    tw = sc["stars_b"] * (np.float32(0.60) + np.float32(0.40) * np.sin(np.float32(t) * sc["stars_sp"] + sc["stars_ph"]))
    lf_s = light_field[sr, sc_i]
    cell_ch[sr, sc_i] = sc["stars_ch"]
    cell_fg[sr, sc_i, 0] = np.where(lf_s < 0.5, np.float32(195.0) * tw, np.float32(82.0) * (np.float32(1.2) - tw))
    cell_fg[sr, sc_i, 1] = np.where(lf_s < 0.5, np.float32(208.0) * tw, np.float32(88.0) * (np.float32(1.2) - tw))
    cell_fg[sr, sc_i, 2] = np.where(lf_s < 0.5, np.float32(238.0) * tw, np.float32(104.0) * (np.float32(1.2) - tw))

    # Іскри вздовж хвилястого шва
    seam_m = seam_d < np.float32(0.014)
    if np.any(seam_m):
        spark = np.sin(WY[seam_m] * np.float32(26.0) - np.float32(t * omega_cyc * 6.0))
        cell_ch[seam_m] = np.where(spark > 0.65, I_STAR, np.where(spark > 0.10, I_COLON, I_DOT))
        cell_fg[seam_m, 0] = np.where(spark > 0.0, 235.0, 32.0)
        cell_fg[seam_m, 1] = np.where(spark > 0.0, 240.0, 36.0)
        cell_fg[seam_m, 2] = np.where(spark > 0.0, 252.0, 48.0)

    # Векторизований хвилястий вітер із поривом від помаху крил (100% безшовна 24с петля)
    gust = np.float32(-0.055 * math.cos(beat_phase) * open_env)
    wx_head = ((sc["wind_x0"] + np.float32(t) * sc["wind_spd"] + gust + np.float32(ASPECT)) % np.float32(2.0 * ASPECT)) - np.float32(ASPECT)
    c_head = ((wx_head / np.float32(2.0 * ASPECT) + np.float32(0.5)) * np.float32(COLS)).astype(np.int32)
    w_idx = sc["w_seg_idx"]
    seg_c = c_head[w_idx] + sc["w_seg_k"]
    seg_x = wx_head[w_idx] + sc["w_seg_k"] * np.float32(2.0 * ASPECT / COLS)
    seg_y = sc["wind_y0"][w_idx] + sc["wind_wave_a"][w_idx] * np.sin(seg_x * np.float32(2.4) + sc["wind_wave_ph"][w_idx])
    seg_r = ((np.float32(0.5) - seg_y * np.float32(0.5)) * np.float32(ROWS)).astype(np.int32)
    valid = (seg_c >= 0) & (seg_c < COLS) & (seg_r >= 0) & (seg_r < ROWS)
    if np.any(valid):
        vr, vc, vch = seg_r[valid], seg_c[valid], sc["w_seg_ch"][valid]
        empty = cell_ch[vr, vc] == I_SPACE
        vr, vc, vch = vr[empty], vc[empty], vch[empty]
        if vr.size:
            lf_w = light_field[vr, vc]
            v_w = np.where(lf_w < 0.5, np.float32(60.0), np.float32(130.0))
            cell_ch[vr, vc] = vch
            cell_fg[vr, vc, 0] = v_w
            cell_fg[vr, vc, 1] = v_w + np.float32(4.0)
            cell_fg[vr, vc, 2] = v_w + np.float32(14.0)

    # --- 2. Обидва крила (непрозорі, front-to-back по рядах) ---
    wing_layout = sc["wing_layout"]
    wing_luts = sc["wing_luts"]
    px_w, py_w = mx * 0.036, my * 0.026

    for is_white, side in ((True, -1.0), (False, 1.0)):
        for f in wing_layout:
            u = f["u"]
            ph_u = beat_phase - 0.82 * u
            flap = math.sin(ph_u) * open_env
            flap_v = math.cos(ph_u) * open_env

            bx = f["bx"] * (1.0 - 0.36 * fold - 0.08 * (flap * flap) * u)
            by = f["by"] * (1.0 - 0.16 * fold) + body_bob + 0.19 * f["u115"] * flap
            dir_r = f["dir_rad"] - 0.58 * fold * (0.3 + 0.7 * u) + 0.24 * u * flap - 0.08 * u * flap_v
            bend_r = f["bend"] - 0.18 * u * flap_v

            if side > 0.0:
                ax, ay, dir_use, bend_use = bx + px_w, by + py_w, dir_r, bend_r
            else:
                ax, ay, dir_use, bend_use = -bx + px_w, by + py_w, math.pi - dir_r, -bend_r

            _stamp_feather(
                sc,
                ax=ax,
                ay=ay,
                dir_rad=dir_use,
                length=f["length"] * (1.0 - 0.10 * fold),
                half_width=f["half_width"],
                bend=bend_use,
                is_white=is_white,
                shade=f["shade"] + 0.08 * flap,
                lut=wing_luts[f["lut_idx"]],
                light_field=light_field,
                occ_mask=occ,
            )

    # --- 3. Задні вільні пір'їни (позаду крил через occ) -> передні (поверх крил з альфа-змішуванням) ---
    _draw_loose_layer(sc, t, light_field, want_front=False, px=mx * 0.024, py=my * 0.018)
    _draw_loose_layer(sc, t, light_field, want_front=True, px=mx * 0.056, py=my * 0.040)

    # Інтерактивні пір'їни, створені кліком миші
    if extra_feathers:
        loose_luts = sc["loose_luts"]
        px_f, py_f = mx * 0.056, my * 0.040
        for ef in extra_feathers:
            age = total_t - ef["spawn_t"]
            if age < 0.0 or age > ef["life"]:
                continue
            u_t = age / ef["life"]
            fade = _sstep(0.0, 0.08, u_t) * (1.0 - _sstep(0.74, 1.0, u_t))
            if fade < 0.04:
                continue
            sw_a = 2.0 * math.pi * 2.0 * u_t + ef["ph"]
            fx = ef["x0"] + ef["drift"] * u_t + ef["sway"] * math.sin(sw_a) + px_f
            fy = ef["y0"] - 1.35 * u_t + 0.04 * math.cos(sw_a * 2.0) + py_f
            f_dir = ef["dir_base"] + 0.36 * math.cos(sw_a)
            turn = 0.65 + 0.35 * abs(math.cos(sw_a * 0.5 + 0.3))
            _stamp_feather(
                sc,
                ax=fx,
                ay=fy,
                dir_rad=f_dir,
                length=ef["length"],
                half_width=ef["length"] * 0.15 * turn,
                bend=ef["bend"] * (0.75 + 0.25 * math.sin(sw_a)),
                is_white=ef["is_white"],
                shade=0.98,
                lut=loose_luts[ef["lut_idx"]],
                light_field=light_field,
                occ_mask=occ_front,
                alpha_fade=fade,
            )

    # --- 4. Гібридний dirty-cell / SIMD-бліттинг у BGRA ---
    bg_bgra = sc["bg_bgra"]
    fg_bgr = sc["fg_bgr"]
    bg_bgra[..., :3] = np.clip(cell_bg[..., ::-1], 0.0, 255.0).astype(np.int16)
    fg_bgr[:] = np.clip(cell_fg[..., ::-1], 0.0, 255.0).astype(np.int16)

    prev_ch, prev_bg, prev_fg = sc["prev_ch"], sc["prev_bg"], sc["prev_fg"]
    dirty = (
        (cell_ch != prev_ch)
        | np.any(bg_bgra[..., :3] != prev_bg, axis=-1)
        | ((cell_ch != I_SPACE) & np.any(fg_bgr != prev_fg, axis=-1))
    )
    n_dirty = int(np.count_nonzero(dirty))
    cw_px, ch_px = sc["cw_px"], sc["ch_px"]
    canvas_buf = sc["canvas_buf"]

    if n_dirty > (ROWS * COLS * 65) // 100:
        diff_bgra = sc["diff_bgra"]
        diff_bgra[..., :3] = fg_bgr - bg_bgra[..., :3]
        np.take(sc["at_i16"], cell_ch, axis=0, out=sc["TMP_G"])
        tmp_i16 = sc["TMP_I16"]
        tmp_u8 = sc["TMP_U8"]
        np.multiply(sc["TMP_G"][..., None], diff_bgra[:, :, None, None, :], out=tmp_i16)
        np.right_shift(tmp_i16, 7, out=tmp_i16)
        tmp_i16 += bg_bgra[:, :, None, None, :]
        np.copyto(tmp_u8, tmp_i16, casting="unsafe")
        canvas_buf.reshape(ROWS, ch_px, COLS, cw_px, 4)[:] = tmp_u8.swapaxes(1, 2)
    elif n_dirty > 0:
        dr, dc = np.nonzero(dirty)
        g_d = sc["at_i16"][cell_ch[dr, dc]]
        bg_d = bg_bgra[dr, dc]
        diff_d = np.zeros((n_dirty, 4), dtype=np.int16)
        diff_d[:, :3] = fg_bgr[dr, dc] - bg_d[:, :3]
        blk = ((g_d[..., None] * diff_d[:, None, None, :]) >> 7) + bg_d[:, None, None, :]
        canvas_buf.reshape(ROWS, ch_px, COLS, cw_px, 4)[dr, :, dc, :, :] = blk.astype(np.uint8)

    np.copyto(prev_ch, cell_ch)
    np.copyto(prev_bg, bg_bgra[..., :3])
    np.copyto(prev_fg, fg_bgr)
    np.copyto(frame_buf, canvas_buf)


class _AsciiCanvasWidget(QWidget):
    """Віджет із фоновим потоком рендерингу, потрійною буферизацією, HiDPI та інтерактивністю."""

    _frame_ready = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)

        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
        dpr = 1.0
        if not is_offscreen:
            scr = QGuiApplication.primaryScreen()
            scr_dpr = float(scr.devicePixelRatio()) if scr is not None else 1.0
            dpr = max(float(self.devicePixelRatioF()), scr_dpr)
        self._render_scale = _pick_render_scale(dpr)

        self._scene = _make_scene(self._render_scale)
        img_w, img_h = self._scene["img_w"], self._scene["img_h"]
        self._frame_bufs = [np.empty((img_h, img_w, 4), dtype=np.uint8) for _ in range(3)]
        for b in self._frame_bufs:
            b[:] = _BG_BGRA
        self._images = []
        for b in self._frame_bufs:
            img = QImage(b.data, img_w, img_h, img_w * 4, QImage.Format.Format_RGB32)
            img.setDevicePixelRatio(self._render_scale)
            self._images.append(img)

        self._latest_idx = 0
        self._in_paint_idx = -1
        self._lock = threading.Lock()
        self._pending = False
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._start_t = time.perf_counter()

        # Паралакс і клік-пір'їни
        self._tgt_mx = 0.0
        self._tgt_my = 0.0
        self._cur_mx = 0.0
        self._cur_my = 0.0
        self._extra_feathers: List[Dict[str, Any]] = []

        self._frame_ready.connect(self._on_frame_ready)
        self.render_frame(0.0)

    def _pick_write_locked(self) -> int:
        for i in (0, 1, 2):
            if i != self._latest_idx and i != self._in_paint_idx:
                return i
        return 0

    def start_animation(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop.clear()
        self._start_t = time.perf_counter()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="EasterEggRender")
        self._worker.start()

    def stop_animation(self) -> None:
        self._stop.set()
        if self._worker is not None and self._worker.is_alive() and self._worker is not threading.current_thread():
            self._worker.join(timeout=0.6)
        self._worker = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        nx = max(-1.0, min(1.0, (event.position().x() / w - 0.5) * 2.0))
        ny = max(-1.0, min(1.0, (0.5 - event.position().y() / h) * 2.0))
        with self._lock:
            self._tgt_mx = nx
            self._tgt_my = ny
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        with self._lock:
            self._tgt_mx = 0.0
            self._tgt_my = 0.0
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            w = max(1, self.width())
            h = max(1, self.height())
            wx = ((event.position().x() / w) - 0.5) * 2.0 * ASPECT
            wy = (0.5 - (event.position().y() / h)) * 2.0
            is_w = wx < 0.0
            side = -1.0 if is_w else 1.0
            now_t = time.perf_counter() - self._start_t
            ef = {
                "spawn_t": now_t,
                "life": random.uniform(6.2, 8.2),
                "x0": wx,
                "y0": wy,
                "drift": side * random.uniform(-0.22, 0.28),
                "sway": random.uniform(0.08, 0.16),
                "ph": random.uniform(0.0, 6.28),
                "length": random.uniform(0.25, 0.34),
                "dir_base": (math.pi * 0.68 if is_w else math.pi * 0.32) + random.uniform(-0.35, 0.35),
                "bend": side * random.uniform(0.18, 0.32),
                "is_white": is_w,
                "lut_idx": random.randint(0, 3),
            }
            with self._lock:
                self._extra_feathers.append(ef)
                if len(self._extra_feathers) > MAX_EXTRA_FEATHERS:
                    self._extra_feathers = self._extra_feathers[-MAX_EXTRA_FEATHERS:]
        super().mousePressEvent(event)

    def _loop(self) -> None:
        dt = 1.0 / TARGET_FPS
        next_t = time.perf_counter()
        while not self._stop.is_set():
            now_t = time.perf_counter() - self._start_t
            with self._lock:
                wi = self._pick_write_locked()
                tmx, tmy = self._tgt_mx, self._tgt_my
                if self._extra_feathers:
                    self._extra_feathers = [
                        ef for ef in self._extra_feathers if (now_t - ef["spawn_t"]) <= ef["life"]
                    ]
                    extras = tuple(self._extra_feathers)
                else:
                    extras = ()

            # Плавне згладжування паралаксу з точним доведенням до цілі (економить dirty-клітинки)
            dx_m, dy_m = tmx - self._cur_mx, tmy - self._cur_my
            self._cur_mx = tmx if abs(dx_m) < 1e-4 else (self._cur_mx + dx_m * 0.12)
            self._cur_my = tmy if abs(dy_m) < 1e-4 else (self._cur_my + dy_m * 0.12)

            _render_frame_bgra(
                self._scene,
                now_t,
                self._frame_bufs[wi],
                mx=self._cur_mx,
                my=self._cur_my,
                extra_feathers=extras,
            )

            emit_now = False
            with self._lock:
                self._latest_idx = wi
                if not self._pending:
                    self._pending = True
                    emit_now = True
            if emit_now:
                self._frame_ready.emit()

            next_t += dt
            rem = next_t - time.perf_counter()
            if rem < -dt:
                next_t = time.perf_counter()
            elif rem > 0.0008 and self._stop.wait(rem - 0.0004):
                break
            while not self._stop.is_set() and time.perf_counter() < next_t:
                time.sleep(0)

    def _on_frame_ready(self) -> None:
        with self._lock:
            self._pending = False
        self.update()

    def render_frame(self, elapsed_s: Optional[float] = None) -> None:
        t = (time.perf_counter() - self._start_t) if elapsed_s is None else float(elapsed_s)
        with self._lock:
            wi = self._pick_write_locked()
            extras = tuple(self._extra_feathers)
        _render_frame_bgra(self._scene, t, self._frame_bufs[wi], mx=self._cur_mx, my=self._cur_my, extra_feathers=extras)
        with self._lock:
            self._latest_idx = wi
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with self._lock:
            pi = self._latest_idx
            self._in_paint_idx = pi
        try:
            p = QPainter(self)
            exact_size = self.width() == WIDTH and self.height() == HEIGHT
            exact_dpr = abs(float(self.devicePixelRatioF()) - self._render_scale) < 1e-3
            if exact_size and exact_dpr:
                p.drawImage(0, 0, self._images[pi])
            elif exact_size:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                p.drawImage(0, 0, self._images[pi])
            else:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                p.drawImage(self.rect(), self._images[pi])
            p.end()
        finally:
            with self._lock:
                self._in_paint_idx = -1



from ui.theme_canvas import _EasterEggAudioPlayer, get_easter_egg_audio_path


class BlaiteEasterEggDialog(QDialog):
    """Вікно пасхалки «Yin-Yang Wings» (100% ASCII), що відкривається при натисканні на нік Blaite."""

    def __init__(self, parent: Optional[QWidget] = None, *, enable_audio: Optional[bool] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Yin-Yang Wings (ASCII)")
        self.setStyleSheet(f"QDialog {{ background-color: {BG_HEX}; }}")
        is_offscreen = os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"

        w_win, h_win = WIDTH, HEIGHT
        if not is_offscreen:
            scr = QGuiApplication.primaryScreen()
            if scr is not None:
                av = scr.availableGeometry()
                if h_win > av.height() * 0.90 or w_win > av.width() * 0.90:
                    scale = min((av.width() * 0.90) / WIDTH, (av.height() * 0.90) / HEIGHT)
                    w_win, h_win = int(round(WIDTH * scale)), int(round(HEIGHT * scale))
        self.setFixedSize(w_win, h_win)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._canvas = _AsciiCanvasWidget(self)
        lay.addWidget(self._canvas)

        QShortcut(QKeySequence("Escape"), self).activated.connect(self.close)

        self._audio_player = _EasterEggAudioPlayer(
            audio_path=get_easter_egg_audio_path("ui/resources/breeze_pad.ogg"),
            start_delay_sec=0.0,
            audio_filename="ui/resources/breeze_pad.ogg",
        )
        if enable_audio if enable_audio is not None else (not is_offscreen):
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
