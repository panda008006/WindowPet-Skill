#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
WindowPet-Skill — Anatomy-Aware Procedural Motion & Crisp Pixel Sprite Engine

Turns a single clean transparent RGBA character/pet image into expressive,
zero-halo, 3-to-4 action animated sequences (`idle`, `click`, `drag`, optional
`wave`) with:
  - Rigid head/face protection (zero eye/expression distortion during breathing)
  - Asymmetric organic breathing wave (40% inhale / 60% exhale, feet pinned)
  - Premultiplied-alpha bilinear warping (zero dark fringe halos)
  - Expressive Disney 4-beat anticipation/hop/squash click bounce
  - Top-pivot dangling pendulum drag with soft lower-body lag
  - Optional true integer-grid pixel-art quantization (`--pixel`)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image


@dataclass
class Anatomy:
    x0: int
    y0: int
    x1: int
    y1: int
    cx: float
    neck_y: float
    chest_y: float
    foot_y: float
    torso_rx: float

    @property
    def height(self) -> float:
        return max(1.0, float(self.y1 - self.y0))

    @property
    def width(self) -> float:
        return max(1.0, float(self.x1 - self.x0))


def analyze_anatomy(rgba: Image.Image) -> Anatomy:
    """Measure rigid head boundary (neck), vertical body axis, chest, and foot zone."""
    a = np.asarray(rgba.getchannel("A"), dtype=np.float32)
    mask = a > 32.0
    if not mask.any():
        mask = a > 0.0
    ys, xs = np.where(mask)
    if ys.size == 0:
        h, w = a.shape
        return Anatomy(0, 0, w, h, w / 2.0, h * 0.38, h * 0.62, h * 0.86, w * 0.35)

    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    H = max(1.0, float(y1 - y0))
    W = max(1.0, float(x1 - x0))
    weights = a[ys, xs]
    cx = float(np.sum(xs * weights) / max(1.0, float(np.sum(weights))))

    row_w = np.zeros(y1 - y0, dtype=np.float32)
    for ry in range(y1 - y0):
        row = mask[y0 + ry, x0:x1]
        if row.any():
            r_xs = np.where(row)[0]
            row_w[ry] = float(r_xs[-1] - r_xs[0] + 1)

    # Smooth row widths to locate natural neck waist
    if row_w.size >= 5:
        k = np.ones(5, dtype=np.float32) / 5.0
        sm_w = np.convolve(row_w, k, mode="same")
    else:
        sm_w = row_w

    hi_head = max(1, int(round(0.32 * H)))
    lo_neck = int(round(0.28 * H))
    hi_neck = max(lo_neck + 1, int(round(0.56 * H)))
    head_max = float(np.max(sm_w[:hi_head])) if hi_head > 0 else W
    neck_slice = sm_w[lo_neck:min(hi_neck, sm_w.size)]
    if neck_slice.size > 0 and float(np.min(neck_slice)) < 0.86 * max(1.0, head_max):
        neck_y = float(y0 + lo_neck + int(np.argmin(neck_slice)))
    else:
        neck_y = float(y0 + 0.39 * H)

    foot_y = float(y1 - 0.14 * H)
    chest_y = float(neck_y + 0.40 * max(1.0, foot_y - neck_y))
    torso_slice = sm_w[int(round(neck_y - y0)) : max(int(round(neck_y - y0)) + 1, int(round(foot_y - y0)))]
    torso_rx = max(6.0, float(np.median(torso_slice)) * 0.50 if torso_slice.size > 0 else W * 0.36)
    return Anatomy(x0, y0, x1, y1, cx, neck_y, chest_y, foot_y, torso_rx)


# ── Premultiplied-Alpha Backward Warper ──────────────────────────────────────


def warp_rgba(rgba: Image.Image, map_x: np.ndarray, map_y: np.ndarray, nearest: bool = False) -> Image.Image:
    """Backward-sample RGBA via premultiplied bilinear (or crisp nearest-neighbor)."""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.float32)
    h, w, _ = arr.shape

    if nearest:
        ix = np.rint(map_x).astype(np.int32)
        iy = np.rint(map_y).astype(np.int32)
        valid = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
        ix_c = np.clip(ix, 0, w - 1)
        iy_c = np.clip(iy, 0, h - 1)
        out = arr[iy_c, ix_c]
        out = np.where(valid[:, :, None], out, 0.0)
        out_u8 = np.clip(out, 0, 255).astype(np.uint8)
        out_u8[:, :, 3] = np.where(out_u8[:, :, 3] >= 128, 255, 0)
        out_u8[out_u8[:, :, 3] == 0] = 0
        return Image.fromarray(out_u8)

    # Premultiply RGB by alpha to eliminate dark/grey fringes during resampling
    a_f = arr[:, :, 3:4] / 255.0
    pm = np.concatenate([arr[:, :, :3] * a_f, arr[:, :, 3:4]], axis=2)

    valid = (map_x >= -0.5) & (map_x <= w - 0.5) & (map_y >= -0.5) & (map_y <= h - 0.5)
    mx = np.clip(map_x, 0.0, float(w - 1))
    my = np.clip(map_y, 0.0, float(h - 1))

    x0 = np.floor(mx).astype(np.int32)
    y0 = np.floor(my).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (mx - x0)[:, :, None]
    fy = (my - y0)[:, :, None]

    v00 = pm[y0, x0]
    v10 = pm[y0, x1]
    v01 = pm[y1, x0]
    v11 = pm[y1, x1]
    sampled = (
        v00 * ((1.0 - fx) * (1.0 - fy))
        + v10 * (fx * (1.0 - fy))
        + v01 * ((1.0 - fx) * fy)
        + v11 * (fx * fy)
    )
    sampled = np.where(valid[:, :, None], sampled, 0.0)
    out_a = np.clip(sampled[:, :, 3], 0.0, 255.0)
    out_rgb = np.zeros_like(sampled[:, :, :3])
    nz = out_a > 0.5
    out_rgb[nz] = np.clip(sampled[nz, :3] / (out_a[nz, None] / 255.0), 0.0, 255.0)
    out = np.dstack([out_rgb, np.where(out_a < 1.0, 0.0, out_a)]).astype(np.uint8)
    out[out[:, :, 3] == 0] = 0
    return Image.fromarray(out)


# ── Curves & Helpers ─────────────────────────────────────────────────────────


def _breath_wave(u: float, inhale: float = 0.40) -> float:
    """Asymmetric natural breath [0 -> 1 -> 0] anchored strictly at 0 for u=0."""
    u = u % 1.0
    if u <= inhale:
        return 0.5 - 0.5 * math.cos(math.pi * u / max(1e-4, inhale))
    return 0.5 + 0.5 * math.cos(math.pi * (u - inhale) / max(1e-4, 1.0 - inhale))


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(1e-4, edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _eval_keyframes(t: float, keys: List[Tuple[float, Tuple[float, ...]]]) -> Tuple[float, ...]:
    """Cosine-eased piecewise keyframe interpolation."""
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for i in range(len(keys) - 1):
        t0, v0 = keys[i]
        t1, v1 = keys[i + 1]
        if t0 <= t <= t1:
            local = (t - t0) / max(1e-6, t1 - t0)
            s = 0.5 - 0.5 * math.cos(math.pi * local)
            return tuple(a + (b - a) * s for a, b in zip(v0, v1))
    return keys[-1][1]


# ── Pixel-Art Quantizer ──────────────────────────────────────────────────────


def quantize_to_pixel_art(rgba: Image.Image, grid_h: int = 48, max_colors: int = 28) -> Image.Image:
    """Crisp integer-grid pixel sprite with hard alpha and MedianCut palette quantization."""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint8)
    mask = arr[:, :, 3] > 24
    if not mask.any():
        return rgba.convert("RGBA")
    ys, xs = np.where(mask)
    crop = rgba.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)).convert("RGBA")

    cw, ch = crop.size
    scale = float(grid_h) / float(max(cw, ch))
    nw = max(8, int(round(cw * scale)))
    nh = max(8, int(round(ch * scale)))
    small = crop.resize((nw, nh), Image.Resampling.BILINEAR)
    s_arr = np.asarray(small, dtype=np.uint8).copy()
    opaque = s_arr[:, :, 3] >= 128

    # Quantize RGB of opaque pixels only so transparent background doesn't steal palette slots
    rgb_img = Image.fromarray(s_arr[:, :, :3], mode="RGB")
    q_rgb = np.asarray(
        rgb_img.quantize(colors=max(4, min(64, max_colors)), method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB"),
        dtype=np.uint8,
    )
    out = np.zeros_like(s_arr)
    out[opaque, :3] = q_rgb[opaque]
    out[opaque, 3] = 255
    return Image.fromarray(out)


def _fit_onto_canvas(rgba: Image.Image, size: int, usable_ratio: float = 0.76, bottom_margin_ratio: float = 0.10) -> Image.Image:
    arr = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
    ys, xs = np.where(arr > 24)
    if ys.size == 0:
        ys, xs = np.where(arr > 0)
    if ys.size == 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    crop = rgba.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    usable = int(round(size * usable_ratio))
    scale = min(usable / float(crop.width), usable / float(crop.height))
    tw = max(1, int(round(crop.width * scale)))
    th = max(1, int(round(crop.height * scale)))
    resized = crop.resize((tw, th), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ox = (size - tw) // 2
    oy = size - int(round(size * bottom_margin_ratio)) - th
    canvas.paste(resized, (ox, max(4, oy)), resized)
    return canvas


def _fit_pixel_grid(spr: Image.Image, canvas_size: int = 360, grid_pad: int = 12) -> Tuple[Image.Image, int]:
    """Place crisp pixel sprite on small integer grid canvas & compute max integer upscale."""
    pad_w = spr.width + grid_pad
    pad_h = spr.height + grid_pad
    grid_dim = max(pad_w, pad_h)
    work = Image.new("RGBA", (grid_dim, grid_dim), (0, 0, 0, 0))
    ox = (grid_dim - spr.width) // 2
    oy = grid_dim - max(4, grid_pad // 2) - spr.height
    work.paste(spr, (ox, oy), spr)
    int_scale = max(1, canvas_size // grid_dim)
    return work, int_scale


def _upscale_pixel_frame(work_fr: Image.Image, canvas_size: int, int_scale: int) -> Image.Image:
    big = work_fr.resize((work_fr.width * int_scale, work_fr.height * int_scale), Image.Resampling.NEAREST)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    ox = (canvas_size - big.width) // 2
    oy = (canvas_size - big.height) // 2
    canvas.paste(big, (ox, oy), big)
    return canvas


# ── Action Generators ────────────────────────────────────────────────────────


def _make_idle_frames(base: Image.Image, an: Anatomy, n_frames: int = 16, nearest: bool = False) -> List[Image.Image]:
    """Organic breathing loop: torso cos^2 bulge + feet pinned + rigid non-distorting head."""
    h, w = base.height, base.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    H = an.height
    # Smooth vertical weights:
    # head_w = 1 strictly above neck_y (rigid float only, ZERO squash/stretch on eyes/face!)
    taper = max(2.0, 0.08 * H)
    head_w = 1.0 - _smoothstep(an.neck_y - taper * 0.4, an.neck_y + taper, yy)
    foot_ramp = _smoothstep(an.foot_y, an.chest_y, yy)

    # Torso elliptical cos^2 bulge centered at chest
    rx = max(3.0, an.torso_rx * 1.18)
    ry = max(3.0, (an.foot_y - an.neck_y) * 0.62)
    dx_n = (xx - an.cx) / rx
    dy_n = (yy - an.chest_y) / ry
    r2 = dx_n * dx_n + dy_n * dy_n
    chest_w = np.where(r2 < 1.0, np.cos(0.5 * math.pi * np.sqrt(np.clip(r2, 0.0, 1.0))) ** 2, 0.0)
    chest_w *= foot_ramp * (1.0 - head_w)

    amp_y = (0.028 if not nearest else 0.040) * H
    amp_x = (0.032 if not nearest else 0.048) * an.torso_rx
    head_amp = (0.015 if not nearest else 0.030) * H

    frames: List[Image.Image] = []
    for i in range(n_frames):
        u = i / float(n_frames)
        w_body = _breath_wave(u, inhale=0.40)
        # Head slightly lags torso, strictly 0 at u=0 for seamless loop seam
        w_head = _breath_wave(u, inhale=0.46) * (0.0 if i == 0 else 1.0)
        if i == 0:
            frames.append(base.copy())
            continue

        # Vertical lift (backward mapping adds +dy to sample from slightly lower source pixels)
        dy_chest = -amp_y * w_body * chest_w
        dy_head = -head_amp * w_head * head_w
        # Smooth neck follow keeps neck continuous without seam tearing
        neck_follow = _smoothstep(an.foot_y, an.neck_y, yy) * (1.0 - head_w) * (-head_amp * 0.55 * w_head)
        disp_y = dy_chest + dy_head + neck_follow

        # Horizontal outward bulge strictly on chest/torso (ZERO horizontal warp on head!)
        sign_x = np.sign(xx - an.cx)
        radial_x = np.clip((xx - an.cx) / max(1.0, an.torso_rx), -1.2, 1.2)
        disp_x = amp_x * w_body * chest_w * (0.65 * radial_x + 0.35 * sign_x * np.sqrt(np.abs(radial_x)))

        map_x = xx - disp_x
        map_y = yy - disp_y
        frames.append(warp_rgba(base, map_x, map_y, nearest=nearest))
    return frames


def _make_click_frames(base: Image.Image, an: Anatomy, n_frames: int = 14, nearest: bool = False) -> List[Image.Image]:
    """Expressive 4-beat Disney click bounce: crouch -> hop+tilt -> landing squash -> settle."""
    h, w = base.height, base.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    H = an.height
    pivot_x = an.cx
    pivot_y = float(an.y1)

    keys = [
        (0.00, (1.00, 1.00, 0.00, 0.0)),
        (0.16, (1.09, 0.90, 0.00, -2.5)),
        (0.38, (0.93, 1.08, -0.095, 7.0)),
        (0.58, (0.97, 1.03, -0.030, -3.5)),
        (0.74, (1.07, 0.92, 0.00, 1.8)),
        (0.87, (0.98, 1.02, -0.015, -0.9)),
        (1.00, (1.00, 1.00, 0.00, 0.0)),
    ]

    frames: List[Image.Image] = []
    for i in range(n_frames):
        if i == 0:
            frames.append(base.copy())
            continue
        t = i / float(n_frames)
        sx, sy, dy_frac, deg = _eval_keyframes(t, keys)
        dy = dy_frac * H
        rad = math.radians(deg)
        ca, sa = math.cos(-rad), math.sin(-rad)
        # Inverse transform around feet pivot
        px = xx - pivot_x
        py = yy - (pivot_y + dy)
        rx = px * ca - py * sa
        ry = px * sa + py * ca
        map_x = pivot_x + rx / max(0.5, sx)
        map_y = pivot_y + ry / max(0.5, sy)
        frames.append(warp_rgba(base, map_x, map_y, nearest=nearest))
    return frames


def _make_drag_frames(base: Image.Image, an: Anatomy, n_frames: int = 16, nearest: bool = False) -> List[Image.Image]:
    """Top-pivot dangling pendulum with progressive lower-body soft lag & subtle elongation."""
    h, w = base.height, base.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    H = an.height
    pivot_x = an.cx
    pivot_y = float(an.y0 + 0.07 * H)
    norm_y = np.clip((yy - an.y0) / H, 0.0, 1.0)
    stretch_mask = _smoothstep(an.neck_y, an.foot_y, yy)

    frames: List[Image.Image] = []
    for i in range(n_frames):
        t = i / float(n_frames)
        phase = 2.0 * math.pi * t
        theta_top = 11.0 * math.sin(phase)
        lag_deg = 4.5 * math.sin(phase - 0.65)
        deg = theta_top + lag_deg * (norm_y ** 1.6)
        rad = np.radians(-deg)
        ca, sa = np.cos(rad), np.sin(rad)

        px = xx - pivot_x
        py = yy - pivot_y
        rx = px * ca - py * sa
        ry = px * sa + py * ca
        sy = 1.0 + 0.032 * stretch_mask
        sx = 1.0 - 0.015 * stretch_mask
        map_x = pivot_x + rx / sx
        map_y = pivot_y + ry / sy
        frames.append(warp_rgba(base, map_x, map_y, nearest=nearest))
    return frames


def _make_wave_frames(base: Image.Image, an: Anatomy, n_frames: int = 14, nearest: bool = False) -> List[Image.Image]:
    """Joyful double rock + mini double-hop anchored cleanly at feet."""
    h, w = base.height, base.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    H = an.height
    pivot_x = an.cx
    pivot_y = float(an.y1)

    keys = [
        (0.00, (0.0, 0.00, 1.00, 1.00)),
        (0.18, (-8.5, -0.048, 0.96, 1.04)),
        (0.38, (8.5, -0.012, 1.03, 0.97)),
        (0.58, (-6.5, -0.045, 0.97, 1.03)),
        (0.78, (4.5, -0.010, 1.02, 0.98)),
        (1.00, (0.0, 0.00, 1.00, 1.00)),
    ]

    frames: List[Image.Image] = []
    for i in range(n_frames):
        if i == 0:
            frames.append(base.copy())
            continue
        t = i / float(n_frames)
        deg, dy_frac, sx, sy = _eval_keyframes(t, keys)
        dy = dy_frac * H
        rad = math.radians(-deg)
        ca, sa = math.cos(rad), math.sin(rad)
        px = xx - pivot_x
        py = yy - (pivot_y + dy)
        rx = px * ca - py * sa
        ry = px * sa + py * ca
        map_x = pivot_x + rx / sx
        map_y = pivot_y + ry / sy
        frames.append(warp_rgba(base, map_x, map_y, nearest=nearest))
    return frames


def generate_still_actions(
    rgba: Image.Image,
    size: int = 360,
    include_wave: bool = False,
    pixel: bool = False,
    pixel_grid: int = 48,
    max_colors: int = 28,
) -> Tuple[Dict[str, List[Image.Image]], Dict[str, int], Dict[str, str]]:
    """Generate 3 or 4 expressive WindowPet actions from a single transparent RGBA image.

    Returns (actions_frames, actions_fps, actions_labels).
    """
    size = max(120, min(360, int(size)))

    if pixel:
        spr = quantize_to_pixel_art(rgba, grid_h=max(24, min(72, int(pixel_grid))), max_colors=max_colors)
        work, int_scale = _fit_pixel_grid(spr, canvas_size=size, grid_pad=14)
        an = analyze_anatomy(work)
        raw_actions: Dict[str, List[Image.Image]] = {
            "idle": _make_idle_frames(work, an, n_frames=12, nearest=True),
            "click": _make_click_frames(work, an, n_frames=12, nearest=True),
            "drag": _make_drag_frames(work, an, n_frames=12, nearest=True),
        }
        fps_map = {"idle": 10, "click": 14, "drag": 12}
        labels = {"idle": "待机", "click": "摸摸头", "drag": "拎起来"}
        if include_wave:
            raw_actions["wave"] = _make_wave_frames(work, an, n_frames=12, nearest=True)
            fps_map["wave"] = 12
            labels["wave"] = "打招呼"
        actions = {k: [_upscale_pixel_frame(fr, size, int_scale) for fr in flist] for k, flist in raw_actions.items()}
        return actions, fps_map, labels

    work = _fit_onto_canvas(rgba, size=size, usable_ratio=0.76, bottom_margin_ratio=0.10)
    an = analyze_anatomy(work)
    actions = {
        "idle": _make_idle_frames(work, an, n_frames=16, nearest=False),
        "click": _make_click_frames(work, an, n_frames=14, nearest=False),
        "drag": _make_drag_frames(work, an, n_frames=16, nearest=False),
    }
    fps_map = {"idle": 12, "click": 16, "drag": 14}
    labels = {"idle": "待机", "click": "摸摸头", "drag": "拎起来"}
    if include_wave:
        actions["wave"] = _make_wave_frames(work, an, n_frames=14, nearest=False)
        fps_map["wave"] = 14
        labels["wave"] = "打招呼"
    return actions, fps_map, labels
