#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
WindowPet-Skill — High-Precision Dual-Engine Matting, Slicing, Alignment & QA

Pure NumPy + Pillow core (zero heavy runtime required for chroma/flat/transparent
assets). Automatically engages optional `rembg` (`bria-rmbg` + `ViTMatte` +
`pymatting`) when processing complex real-world photographs.

Open algorithmic inspirations (clean-room reimplementation in NumPy):
  - YCbCr chrominance-plane mode key + Hermite soft matte + border flood fill
  - Soft-alpha edge unmix + deterministic 32-color interior palette decontam
  - Alpha projection-profile + DP optimal-cut sprite-sheet segmentation
  - Alpha-centroid horizontal alignment & shared cross-action feet baseline
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ── Morphology & Neighbor Helpers (pure NumPy, 0 SciPy dependency) ───────────


def dilate_8conn(mask: np.ndarray, iters: int = 1) -> np.ndarray:
    """Fast 8-connected binary dilation."""
    out = mask.astype(bool, copy=True)
    h, w = out.shape
    for _ in range(iters):
        nxt = out.copy()
        if h > 1:
            nxt[1:, :] |= out[:-1, :]
            nxt[:-1, :] |= out[1:, :]
        if w > 1:
            nxt[:, 1:] |= out[:, :-1]
            nxt[:, :-1] |= out[:, 1:]
        if h > 1 and w > 1:
            nxt[1:, 1:] |= out[:-1, :-1]
            nxt[1:, :-1] |= out[:-1, 1:]
            nxt[:-1, 1:] |= out[1:, :-1]
            nxt[:-1, :-1] |= out[1:, 1:]
        out = nxt
    return out


def erode_8conn(mask: np.ndarray, iters: int = 1) -> np.ndarray:
    """Fast 8-connected binary erosion (borders treated as False)."""
    out = mask.astype(bool, copy=True)
    h, w = out.shape
    for _ in range(iters):
        nxt = np.zeros_like(out)
        if h > 2 and w > 2:
            c = out[1:-1, 1:-1]
            nxt[1:-1, 1:-1] = (
                c
                & out[:-2, 1:-1]
                & out[2:, 1:-1]
                & out[1:-1, :-2]
                & out[1:-1, 2:]
                & out[:-2, :-2]
                & out[:-2, 2:]
                & out[2:, :-2]
                & out[2:, 2:]
            )
        out = nxt
    return out


def count_8conn_neighbors(mask: np.ndarray) -> np.ndarray:
    """Count opaque 8-connected neighbors (0..8) for every pixel."""
    m = mask.astype(np.uint8)
    p = np.pad(m, 1, mode="constant", constant_values=0)
    return (
        p[:-2, :-2]
        + p[:-2, 1:-1]
        + p[:-2, 2:]
        + p[1:-1, :-2]
        + p[1:-1, 2:]
        + p[2:, :-2]
        + p[2:, 1:-1]
        + p[2:, 2:]
    )


def border_flood_fill_4conn(mask: np.ndarray) -> np.ndarray:
    """Return subset of `mask` reachable from the 4 image borders via 4-neighbors."""
    m = mask.astype(bool, copy=False)
    h, w = m.shape
    if h == 0 or w == 0 or not m.any():
        return np.zeros_like(m)
    reached = np.zeros_like(m)
    reached[0, :] = m[0, :]
    reached[-1, :] = m[-1, :]
    reached[:, 0] |= m[:, 0]
    reached[:, -1] |= m[:, -1]
    if not reached.any():
        return reached
    # Fast multi-direction propagation converges rapidly for typical sprites
    prev_count = -1
    max_iters = max(h, w) * 2
    for step in range(max_iters):
        cur = reached.copy()
        if h > 1:
            cur[1:, :] |= reached[:-1, :]
            cur[:-1, :] |= reached[1:, :]
        if w > 1:
            cur[:, 1:] |= reached[:, :-1]
            cur[:, :-1] |= reached[:, 1:]
        cur &= m
        reached = cur
        if step % 4 == 3:
            cnt = int(reached.sum())
            if cnt == prev_count:
                break
            prev_count = cnt
    return reached


# ── Color Space & Background Detection ───────────────────────────────────────


def rgb_to_ycbcr(rgb: np.ndarray) -> np.ndarray:
    """BT.601 RGB (0..255 float32) -> (Y, Cb, Cr) float32."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
    return np.stack([y, cb, cr], axis=-1)


def luma(rgb: np.ndarray) -> np.ndarray:
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _border_samples(arr: np.ndarray) -> np.ndarray:
    h, w = arr.shape[:2]
    bw = max(4, min(14, h // 20 or 1, w // 20 or 1))
    return np.concatenate(
        [
            arr[:bw, :, :].reshape(-1, arr.shape[2]),
            arr[-bw:, :, :].reshape(-1, arr.shape[2]),
            arr[:, :bw, :].reshape(-1, arr.shape[2]),
            arr[:, -bw:, :].reshape(-1, arr.shape[2]),
        ],
        axis=0,
    )


def _key_candidate_mask(rgb: np.ndarray, key_kind: str) -> np.ndarray:
    """Border chroma-key classifier supporting leaning greens & painted magentas."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    if key_kind == "green":
        mx_rb = np.maximum(r, b)
        mn_rb = np.minimum(r, b)
        strict_lean = (g >= 64.0) & (mn_rb < 64.0) & (mn_rb <= 0.35 * g) & (mx_rb < 0.50 * g) & ((g - mx_rb) > 25.0)
        bright_ai = (g > 125.0) & ((g - mx_rb) > 65.0) & (mx_rb < 0.72 * g)
        return strict_lean | bright_ai
    elif key_kind == "magenta":
        mx_rb = np.maximum(r, b)
        mn_rb = np.minimum(r, b)
        strict = (r >= 64.0) & (b >= 64.0) & (g < 64.0) & (g <= 0.35 * mx_rb) & (mn_rb >= 0.52 * mx_rb) & ((mn_rb - g) > 25.0)
        bright_ai = (mn_rb > 125.0) & ((mn_rb - g) > 65.0) & (g < 0.65 * mn_rb)
        return strict | bright_ai
    return np.zeros(rgb.shape[:2], dtype=bool)


def clear_alpha_haze(rgba: Image.Image, floor: int = 48, edge_px: int = 2) -> Image.Image:
    """Remove faint AI alpha haze while preserving all solid & anti-aliased edge pixels."""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint8).copy()
    a = arr[:, :, 3]
    solid = a >= floor
    if not solid.any():
        return Image.fromarray(arr)
    keep = dilate_8conn(solid, iters=max(0, edge_px))
    faint = (a > 0) & (a < floor)
    haze = faint & (~keep)
    arr[haze] = 0
    return Image.fromarray(arr)


def detect_background_kind(img: Image.Image) -> str:
    """Classify image background: 'transparent' | 'green' | 'magenta' | 'flat' | 'complex'."""
    rgba = np.asarray(img.convert("RGBA"), dtype=np.uint8)
    alpha = rgba[:, :, 3]
    if float((alpha < 16).mean()) >= 0.04:
        return "transparent"

    rgb = rgba[:, :, :3].astype(np.float32)
    border = _border_samples(rgb)

    green_frac = float(_key_candidate_mask(border.reshape(-1, 1, 3), "green").mean())
    if green_frac >= 0.25:
        return "green"
    magenta_frac = float(_key_candidate_mask(border.reshape(-1, 1, 3), "magenta").mean())
    if magenta_frac >= 0.25:
        return "magenta"

    med = np.median(border, axis=0)
    dist = np.linalg.norm(border - med, axis=1)
    cov = float((dist <= 22.0).mean())
    std = float(np.max(np.std(border, axis=0)))
    if cov > 0.80 and std < 14.0:
        return "flat"
    return "complex"


def is_green_screen(img: Image.Image) -> bool:
    return detect_background_kind(img) == "green"


def _detect_border_key_mode(rgb: np.ndarray, key_kind: str) -> Tuple[float, float, np.ndarray]:
    """Histogram-mode (Cb, Cr, RGB) of border key pixels — immune to lighting gradients."""
    border = _border_samples(rgb)
    cand = _key_candidate_mask(border.reshape(-1, 1, 3), key_kind).reshape(-1)
    samples = border[cand] if int(cand.sum()) >= 16 else border
    ycc = rgb_to_ycbcr(samples.reshape(-1, 1, 3)).reshape(-1, 3)

    # 4-wide CbCr histogram mode
    cb_bin = np.clip((ycc[:, 1] // 4.0).astype(np.int32), 0, 63)
    cr_bin = np.clip((ycc[:, 2] // 4.0).astype(np.int32), 0, 63)
    packed = cb_bin * 64 + cr_bin
    counts = np.bincount(packed, minlength=4096)
    best = int(np.argmax(counts))
    sel = packed == best
    if not sel.any():
        sel = np.ones(len(samples), dtype=bool)
    cb_k = float(np.median(ycc[sel, 1]))
    cr_k = float(np.median(ycc[sel, 2]))
    b_rgb = np.median(samples[sel], axis=0).astype(np.float32)
    return cb_k, cr_k, b_rgb


# ── Neutral Despill & 32-Color Palette Edge Decontamination ──────────────────


def despill_green_bounce(rgba: Image.Image) -> Image.Image:
    """Neutralize green-screen bounce on fur/hair with zero green and zero magenta cast."""
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.float32).copy()
    r, g, b, a = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
    a = np.where(a < 8, 0.0, a)
    semi = (a > 0) & (a < 235)
    solid = a >= 235

    avg_rb = 0.52 * r + 0.48 * b
    g_semi = np.minimum(g, avg_rb)

    max_rb = np.maximum(r, b)
    excess = np.maximum(0.0, g - max_rb)
    target_level = max_rb + 0.45 * excess
    r_solid = np.where(excess > 0, np.minimum(target_level, r + 0.45 * excess), r)
    b_solid = np.where(excess > 0, np.minimum(target_level, b + 0.45 * excess), b)
    g_solid = np.where(excess > 0, np.minimum(target_level, max_rb + 0.45 * excess), g)

    r = np.where(solid, r_solid, r)
    g = np.where(solid, g_solid, np.where(semi, g_semi, g))
    b = np.where(solid, b_solid, b)

    np.clip(r, 0, 255, out=r)
    np.clip(g, 0, 255, out=g)
    np.clip(b, 0, 255, out=b)
    zero = a == 0
    arr[:, :, 0] = np.where(zero, 0, r)
    arr[:, :, 1] = np.where(zero, 0, g)
    arr[:, :, 2] = np.where(zero, 0, b)
    arr[:, :, 3] = a
    return Image.fromarray(arr.astype(np.uint8))


def _extract_interior_palette(rgb_pts: np.ndarray, max_colors: int = 32) -> np.ndarray:
    """Deterministic histogram + farthest-point palette of interior subject colors."""
    if rgb_pts.shape[0] == 0:
        return np.zeros((0, 3), dtype=np.float32)
    q = (np.clip(rgb_pts, 0, 255).astype(np.int32) >> 3)
    keys = (q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2]
    uniq, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
    # Keep top 256 populated bins for fast deterministic seeding
    order = np.argsort(-counts)[:256]
    colors = np.zeros((len(order), 3), dtype=np.float32)
    weights = np.zeros(len(order), dtype=np.float32)
    for i, u_idx in enumerate(order):
        sel = inv == u_idx
        colors[i] = rgb_pts[sel].mean(axis=0)
        weights[i] = float(counts[u_idx])
    if len(colors) <= max_colors:
        return colors

    # Weighted farthest-point deterministic seeding
    chosen = [0]
    min_d2 = np.sum((colors - colors[0]) ** 2, axis=1)
    for _ in range(max_colors - 1):
        scores = min_d2 * np.sqrt(weights + 1.0)
        scores[chosen] = -1.0
        nxt = int(np.argmax(scores))
        if scores[nxt] <= 0.0:
            break
        chosen.append(nxt)
        d2 = np.sum((colors - colors[nxt]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)
    return colors[chosen]


def _palette_decontaminate_edges(
    rgb: np.ndarray,
    alpha: np.ndarray,
    b_key: np.ndarray,
    key_kind: str,
) -> np.ndarray:
    """Re-explain key-tinted edge pixels along rays B_key -> interior palette P_i."""
    out = rgb.copy()
    solid = alpha >= 245.0
    if not solid.any():
        return out

    interior = erode_8conn(solid, iters=3)
    if int(interior.sum()) < 24:
        interior = erode_8conn(solid, iters=1)
    if int(interior.sum()) < 8:
        interior = solid

    pts = rgb[interior]
    if key_kind == "green":
        key_hue_int = (pts[:, 1] - np.maximum(pts[:, 0], pts[:, 2])) > 12.0
    else:
        key_hue_int = (np.minimum(pts[:, 0], pts[:, 2]) - pts[:, 1]) > 12.0

    key_free = float(key_hue_int.mean()) <= 0.005
    if key_free and (~key_hue_int).any():
        pts = pts[~key_hue_int]

    palette = _extract_interior_palette(pts, max_colors=32)
    if palette.shape[0] == 0:
        return out

    # 4px boundary band with residual key hue
    band = (alpha >= 8.0) & dilate_8conn(alpha < 245.0, iters=4)
    if key_kind == "green":
        tinted = band & ((out[:, :, 1] - np.maximum(out[:, :, 0], out[:, :, 2])) > 8.0)
    else:
        tinted = band & ((np.minimum(out[:, :, 0], out[:, :, 2]) - out[:, :, 1]) > 8.0)

    ys, xs = np.where(tinted)
    if ys.size == 0:
        return out

    obs = out[ys, xs]  # (N, 3)
    rays = palette - b_key[None, :]  # (K, 3)
    ray_len2 = np.sum(rays * rays, axis=1) + 1e-6  # (K,)

    # Chunked projection to keep peak RAM tiny even on large images
    chunk = 4096
    for s in range(0, obs.shape[0], chunk):
        o = obs[s : s + chunk]
        diff = o[:, None, :] - b_key[None, None, :]  # (C, 1, 3)
        t = np.sum(diff * rays[None, :, :], axis=2) / ray_len2[None, :]
        t = np.clip(t, 0.0, 1.0)
        q = b_key[None, None, :] + t[:, :, None] * rays[None, :, :]
        err2 = np.sum((o[:, None, :] - q) ** 2, axis=2)
        best_k = np.argmin(err2, axis=1)
        best_err = np.sqrt(err2[np.arange(o.shape[0]), best_k])
        p_best = palette[best_k]

        # Preserve observed luma while adopting subject interior chroma
        y_obs = luma(o)
        y_p = luma(p_best)
        recolored = np.clip(p_best + (y_obs - y_p)[:, None], 0.0, 255.0)
        use_fit = best_err < 52.0
        upd = np.where(use_fit[:, None], recolored, o)
        if key_free:
            if key_kind == "green":
                mx_rb = np.maximum(upd[:, 0], upd[:, 2])
                upd[:, 1] = np.minimum(upd[:, 1], mx_rb + 6.0)
            else:
                upd[:, 0] = np.minimum(upd[:, 0], upd[:, 1] + 6.0)
                upd[:, 2] = np.minimum(upd[:, 2], upd[:, 1] + 6.0)
        out[ys[s : s + chunk], xs[s : s + chunk]] = upd
    return out


def _cleanup_dots_and_pinholes(arr: np.ndarray) -> np.ndarray:
    """Erase isolated 1px specks (0/8 opaque neighbors) and fill 1px pinholes (>=7/8)."""
    out = arr.copy()
    opaque = out[:, :, 3] >= 128
    nb = count_8conn_neighbors(opaque)
    specks = opaque & (nb == 0)
    out[specks] = 0

    holes = (out[:, :, 3] < 16) & (nb >= 7)
    if holes.any():
        h, w = holes.shape
        ys, xs = np.where(holes)
        for y, x in zip(ys.tolist(), xs.tolist()):
            y0, y1 = max(0, y - 1), min(h, y + 2)
            x0, x1 = max(0, x - 1), min(w, x + 2)
            patch = out[y0:y1, x0:x1]
            sel = patch[:, :, 3] >= 128
            if sel.any():
                out[y, x, :3] = np.clip(patch[sel, :3].mean(axis=0), 0, 255).astype(np.uint8)
                out[y, x, 3] = 255
    return out


# ── Dual-Engine Background Removal ───────────────────────────────────────────


def key_chroma_pro(
    img: Image.Image,
    key_kind: str = "auto",
    inner: float = 22.0,
    outer: float = 64.0,
    decontam: bool = True,
) -> Image.Image:
    """Vectorized YCbCr soft-matte + border flood fill + soft-alpha unmix + palette decontam."""
    rgba = np.asarray(img.convert("RGBA"), dtype=np.float32)
    rgb = rgba[:, :, :3].copy()
    src_a = rgba[:, :, 3].copy()

    if key_kind == "auto":
        detected = detect_background_kind(img)
        if detected in ("green", "magenta"):
            key_kind = detected
        else:
            key_kind = "green"

    cb_k, cr_k, b_key = _detect_border_key_mode(rgb, key_kind)
    ycc = rgb_to_ycbcr(rgb)
    dist = np.hypot(ycc[:, :, 1] - cb_k, ycc[:, :, 2] - cr_k)

    denom = max(1.0, outer - inner)
    t = np.clip((dist - inner) / denom, 0.0, 1.0)
    a_soft = t * t * (3.0 - 2.0 * t)  # Hermite smoothstep

    if key_kind == "green":
        mx_rb = np.maximum(rgb[:, :, 0], rgb[:, :, 2])
        hue_ok = ((rgb[:, :, 1] - mx_rb) > 10.0) & (rgb[:, :, 1] > 55.0)
        strong_hue = ((rgb[:, :, 1] - mx_rb) > 28.0) & (rgb[:, :, 1] > 75.0)
    else:
        mn_rb = np.minimum(rgb[:, :, 0], rgb[:, :, 2])
        hue_ok = ((mn_rb - rgb[:, :, 1]) > 10.0) & (mn_rb > 55.0)
        strong_hue = ((mn_rb - rgb[:, :, 1]) > 28.0) & (mn_rb > 75.0)

    # Border-connected lenient background + small enclosed pure-key pockets (between legs/arms)
    lenient = (dist < outer * 0.98) & hue_ok
    border_bg = border_flood_fill_4conn(lenient)
    enclosed_pure = (dist < inner * 0.85) & strong_hue
    bg_clear = border_bg | enclosed_pure

    alpha = src_a.copy()
    alpha = np.where(bg_clear, np.minimum(alpha, a_soft * 255.0), alpha)

    # Soft-alpha rim just outside background mask
    rim = dilate_8conn(bg_clear, iters=2) & (~bg_clear) & hue_ok
    alpha = np.where(rim, np.minimum(alpha, a_soft * 255.0), alpha)

    alpha = np.where(alpha < 8.0, 0.0, alpha)
    alpha = np.where(alpha >= 245.0, 255.0, alpha)

    # Soft-alpha unmix on semi-transparent edges
    semi = (alpha >= 8.0) & (alpha < 245.0)
    if semi.any():
        a_f = np.maximum(alpha[semi] / 255.0, 0.15)[:, None]
        obs = rgb[semi]
        rgb[semi] = np.clip((obs - (1.0 - a_f) * b_key[None, :]) / a_f, 0.0, 255.0)

    # 32-color interior palette decontamination for zero green/magenta edge halos
    if decontam:
        rgb = _palette_decontaminate_edges(rgb, alpha, b_key, key_kind)

    out_arr = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha, 0, 255)]).astype(np.uint8)
    out_img = Image.fromarray(out_arr)
    if key_kind == "green":
        out_img = despill_green_bounce(out_img)
    out_arr = np.asarray(out_img, dtype=np.uint8).copy()
    out_arr = _cleanup_dots_and_pinholes(out_arr)
    out_arr[out_arr[:, :, 3] == 0] = 0
    return Image.fromarray(out_arr)


def key_flat_border(img: Image.Image, tol: float = 28.0, feather: float = 18.0) -> Image.Image:
    """Border-connected flood fill for uniform non-chroma backgrounds (white/grey/black).

    Protects enclosed white fur, eyes, highlights, and shirts inside the character.
    """
    rgba = np.asarray(img.convert("RGBA"), dtype=np.float32)
    rgb = rgba[:, :, :3].copy()
    src_a = rgba[:, :, 3].copy()

    border = _border_samples(rgb)
    med = np.median(border, axis=0).astype(np.float32)
    dist = np.linalg.norm(rgb - med[None, None, :], axis=2)

    bg_reach = border_flood_fill_4conn(dist <= (tol + feather))
    t = np.clip((dist - tol) / max(1.0, feather), 0.0, 1.0)
    a_soft = t * t * (3.0 - 2.0 * t)

    alpha = np.where(bg_reach, np.minimum(src_a, a_soft * 255.0), src_a)
    alpha = np.where(alpha < 8.0, 0.0, alpha)

    semi = (alpha >= 8.0) & (alpha < 245.0) & bg_reach
    if semi.any():
        a_f = np.maximum(alpha[semi] / 255.0, 0.18)[:, None]
        rgb[semi] = np.clip((rgb[semi] - (1.0 - a_f) * med[None, :]) / a_f, 0.0, 255.0)

    out_arr = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha, 0, 255)]).astype(np.uint8)
    out_arr = _cleanup_dots_and_pinholes(out_arr)
    out_arr[out_arr[:, :, 3] == 0] = 0
    return Image.fromarray(out_arr)


def remove_bg_rembg(
    frames: List[Image.Image],
    model_name: str = "bria-rmbg",
    refine: str = "auto",
    erode_size: int = 10,
    auto_despill: bool = True,
) -> List[Image.Image]:
    """Remove any complex background via optional rembg (bria-rmbg + ViTMatte/decontaminate)."""
    from rembg import new_session, remove  # type: ignore

    params = inspect.signature(remove).parameters
    supports_vitmatte = "vitmatte" in params
    supports_dc = "decontaminate" in params

    use_refine = refine
    if use_refine == "auto":
        use_refine = (
            "vitmatte"
            if (len(frames) <= 12 and supports_vitmatte)
            else ("decontaminate" if supports_dc else "none")
        )
    elif use_refine == "vitmatte" and not supports_vitmatte:
        use_refine = "decontaminate" if supports_dc else "none"
    elif use_refine == "decontaminate" and not supports_dc:
        use_refine = "none"

    kwargs = {}
    if use_refine == "vitmatte":
        kwargs = {
            "vitmatte": True,
            "alpha_matting_foreground_threshold": 240,
            "alpha_matting_background_threshold": 10,
            "alpha_matting_erode_size": erode_size,
        }
        if "vitmatte_model" in params:
            kwargs["vitmatte_model"] = "small-distinctions-646"
    elif use_refine == "decontaminate":
        kwargs = {"decontaminate": True}

    apply_despill = auto_despill and bool(frames) and is_green_screen(frames[0])
    session = new_session(model_name)
    out: List[Image.Image] = []
    for fr in frames:
        res = remove(fr.convert("RGB"), session=session, **kwargs).convert("RGBA")
        if apply_despill:
            res = despill_green_bounce(res)
        out.append(res)
    return out


def remove_background_smart(
    frames: List[Image.Image],
    mode: str = "auto",
    model_name: str = "bria-rmbg",
    refine: str = "auto",
    erode_size: int = 10,
    decontam: bool = True,
    alpha_floor: int = 48,
) -> Tuple[List[Image.Image], str]:
    """Unified router returning (keyed_rgba_frames, engine_used)."""
    if not frames:
        return [], "none"
    if mode == "none":
        return [fr.convert("RGBA") for fr in frames], "none"

    kind = detect_background_kind(frames[0])
    if mode == "auto":
        if kind == "transparent":
            out = [clear_alpha_haze(fr, floor=alpha_floor) if alpha_floor > 0 else fr.convert("RGBA") for fr in frames]
            return out, "transparent"
        if kind in ("green", "magenta"):
            out = [key_chroma_pro(fr, key_kind=kind, decontam=decontam) for fr in frames]
            return out, f"ycbcr-{kind}{'+decontam' if decontam else ''}"
        if kind == "flat":
            return [key_flat_border(fr) for fr in frames], "flat-border"
        # Complex real-world scene -> require rembg instead of returning opaque boxes
        try:
            out = remove_bg_rembg(
                frames, model_name=model_name, refine=refine, erode_size=erode_size, auto_despill=True
            )
            return out, f"rembg-{model_name}"
        except ImportError as exc:
            raise RuntimeError(
                "Complex photo background detected. Install optional AI matting with "
                "`pip install -r requirements-ai.txt` (rembg + onnxruntime + pymatting), "
                "or pre-cut the subject on a solid #00FF00 green / #FF00FF magenta / transparent background."
            ) from exc

    if mode in ("green", "magenta", "chroma"):
        target = mode if mode in ("green", "magenta") else (kind if kind in ("green", "magenta") else "green")
        return [key_chroma_pro(fr, key_kind=target, decontam=decontam) for fr in frames], f"ycbcr-{target}"

    if mode in ("flat", "white"):
        return [key_flat_border(fr) for fr in frames], "flat-border"

    if mode == "rembg":
        try:
            out = remove_bg_rembg(
                frames, model_name=model_name, refine=refine, erode_size=erode_size, auto_despill=True
            )
            return out, f"rembg-{model_name}"
        except ImportError as exc:
            raise RuntimeError(
                "rembg is not installed. Run `pip install -r requirements-ai.txt`."
            ) from exc

    raise ValueError(f"Unsupported background removal mode: {mode}")


# ── Projection-Profile + DP Optimal-Cut Sprite-Sheet Slicing ─────────────────


def _smooth_1d(vals: np.ndarray, window: int = 3) -> np.ndarray:
    if window <= 1 or vals.size == 0:
        return vals
    kernel = np.ones(window, dtype=np.float64) / float(window)
    return np.convolve(vals, kernel, mode="same")


def _find_column_runs(profile: np.ndarray, min_width: int = 6) -> List[Tuple[int, int]]:
    peak = float(profile.max()) if profile.size else 0.0
    if peak <= 0.0:
        return []
    eps = max(1.0, peak * 0.01)
    peak_min = peak * 0.08
    runs: List[Tuple[int, int]] = []
    n = int(profile.size)
    i = 0
    while i < n:
        if profile[i] <= eps:
            i += 1
            continue
        j = i
        p_max = 0.0
        while j < n and profile[j] > eps:
            if profile[j] > p_max:
                p_max = float(profile[j])
            j += 1
        if (j - i) >= min_width and p_max >= peak_min:
            runs.append((i, j))
        i = j
    return runs


def _dp_optimal_cuts(profile: np.ndarray, k_segments: int) -> List[int]:
    """Split [0, W) into `k_segments` columns minimizing alpha mass cut + width deviation."""
    w = int(profile.size)
    if k_segments <= 1 or w < k_segments * 4:
        return [int(round(w * i / max(1, k_segments))) for i in range(k_segments + 1)]

    ideal = w / float(k_segments)
    peak = max(1.0, float(profile.max()))
    norm_p = profile / peak  # [0, 1]
    lam = 0.85 / max(1.0, ideal * ideal)

    min_seg = max(4, int(ideal * 0.35))
    max_seg = min(w, int(ideal * 1.85))
    inf = 1e18

    dp = np.full((k_segments + 1, w + 1), inf, dtype=np.float64)
    prev = np.full((k_segments + 1, w + 1), -1, dtype=np.int32)
    dp[0, 0] = 0.0

    # Sample step keeps DP instant even on 4K strips
    step = 1 if w <= 1600 else max(2, w // 1200)
    cand_x = list(range(0, w + 1, step))
    if cand_x[-1] != w:
        cand_x.append(w)

    for s in range(1, k_segments + 1):
        for x in cand_x:
            if s == k_segments and x != w:
                continue
            cut_cost = 0.0 if x == w else float(norm_p[min(w - 1, x)])
            lo_i = max(0, x - max_seg)
            hi_i = x - min_seg
            if hi_i < lo_i:
                continue
            best_val = inf
            best_j = -1
            for j in cand_x:
                if j < lo_i:
                    continue
                if j > hi_i:
                    break
                if dp[s - 1, j] >= inf:
                    continue
                seg_w = float(x - j)
                val = dp[s - 1, j] + cut_cost + lam * ((seg_w - ideal) ** 2) * ideal
                if val < best_val:
                    best_val = val
                    best_j = j
            dp[s, x] = best_val
            prev[s, x] = best_j

    if prev[k_segments, w] == -1:
        return [int(round(w * i / k_segments)) for i in range(k_segments + 1)]

    cuts = [w]
    cur = w
    for s in range(k_segments, 0, -1):
        cur = int(prev[s, cur])
        cuts.append(cur)
    cuts.reverse()
    return cuts


def slice_row_frames(row_rgba: Image.Image, cols: int, segmentation: str = "auto") -> List[Image.Image]:
    """Slice one horizontal strip/row into `cols` transparent RGBA frames."""
    w, h = row_rgba.size
    if cols <= 1:
        return [row_rgba.copy()]
    if segmentation == "grid":
        cuts = [int(round(w * i / cols)) for i in range(cols + 1)]
        return [row_rgba.crop((cuts[i], 0, cuts[i + 1], h)) for i in range(cols)]

    alpha = np.asarray(row_rgba.getchannel("A"), dtype=np.float64)
    profile = _smooth_1d(alpha.sum(axis=0), window=3 if w < 1200 else 5)
    runs = _find_column_runs(profile, min_width=max(4, w // (cols * 8)))

    if len(runs) == cols:
        cuts = [0]
        for i in range(cols - 1):
            cuts.append((runs[i][1] + runs[i + 1][0]) // 2)
        cuts.append(w)
        return [row_rgba.crop((cuts[i], 0, cuts[i + 1], h)) for i in range(cols)]

    cuts = _dp_optimal_cuts(profile, cols)
    return [row_rgba.crop((cuts[i], 0, cuts[i + 1], h)) for i in range(cols)]


def slice_sheet_grid_or_projection(
    sheet_rgba: Image.Image,
    cols: int,
    rows: int,
    segmentation: str = "auto",
) -> List[List[Image.Image]]:
    """Slice a COLSxROWS sheet into `rows` lists of `cols` RGBA frames."""
    w, h = sheet_rgba.size
    y_cuts = [int(round(h * r / max(1, rows))) for r in range(rows + 1)]
    # Refine row cuts via horizontal alpha-mass projection when auto/projection
    if rows > 1 and segmentation != "grid":
        alpha = np.asarray(sheet_rgba.getchannel("A"), dtype=np.float64)
        h_prof = _smooth_1d(alpha.sum(axis=1), window=3 if h < 1200 else 5)
        h_runs = _find_column_runs(h_prof, min_width=max(4, h // (rows * 8)))
        if len(h_runs) == rows:
            y_cuts = [0]
            for i in range(rows - 1):
                y_cuts.append((h_runs[i][1] + h_runs[i + 1][0]) // 2)
            y_cuts.append(h)

    result: List[List[Image.Image]] = []
    for r in range(rows):
        row_img = sheet_rgba.crop((0, y_cuts[r], w, y_cuts[r + 1]))
        result.append(slice_row_frames(row_img, cols=cols, segmentation=segmentation))
    return result


# ── Cross-Action Unified Scale & Alpha-Centroid Alignment ────────────────────


def _frame_stats(fr: Image.Image) -> Optional[Tuple[int, int, int, int, float]]:
    a = np.asarray(fr.getchannel("A"), dtype=np.float32)
    mask = a > 24.0
    if not mask.any():
        mask = a > 0.0
    if not mask.any():
        return None
    ys, xs = np.where(mask)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    weights = a[ys, xs]
    cx = float(np.sum(xs * weights) / max(1.0, float(np.sum(weights))))
    return x0, y0, x1, y1, cx


def normalize_action_sets(
    actions_frames: Dict[str, List[Image.Image]],
    canvas_w: int = 360,
    canvas_h: int = 360,
    margin: float = 0.09,
    pixel: bool = False,
) -> Dict[str, List[Image.Image]]:
    """Apply ONE unified scale across all actions + alpha-centroid X + shared feet baseline.

    Prevents character shrinking/growing when switching between idle, click, and drag,
    and preserves upward hop motion within an action.
    """
    canvas_w = max(32, min(480, int(canvas_w)))
    canvas_h = max(32, min(360, int(canvas_h)))
    usable_w = canvas_w * (1.0 - 2.0 * margin)
    usable_h = canvas_h * (1.0 - 2.0 * margin)
    baseline_y = canvas_h - int(round(canvas_h * margin))

    action_stats: Dict[str, List[Optional[Tuple[int, int, int, int, float]]]] = {}
    max_span_h = 1.0
    max_span_w = 1.0
    max_left_off = 1.0
    max_right_off = 1.0

    for key, frames in actions_frames.items():
        stats = [_frame_stats(fr) for fr in frames]
        action_stats[key] = stats
        valid = [s for s in stats if s is not None]
        if not valid:
            raise ValueError(f"Action '{key}' has no visible foreground pixels after matting")
        act_y0 = min(s[1] for s in valid)
        act_y1 = max(s[3] for s in valid)
        max_span_h = max(max_span_h, float(act_y1 - act_y0))
        for x0, _, x1, _, cx in valid:
            max_span_w = max(max_span_w, float(x1 - x0))
            max_left_off = max(max_left_off, cx - x0)
            max_right_off = max(max_right_off, x1 - cx)

    half_usable_w = usable_w / 2.0
    scale = min(
        usable_h / max_span_h,
        usable_w / max_span_w,
        half_usable_w / max(1.0, max_left_off),
        half_usable_w / max(1.0, max_right_off),
    )
    if pixel and scale >= 1.5:
        scale = float(max(1, int(scale)))

    resample = Image.Resampling.NEAREST if pixel else Image.Resampling.LANCZOS
    out: Dict[str, List[Image.Image]] = {}
    for key, frames in actions_frames.items():
        stats = action_stats[key]
        valid = [s for s in stats if s is not None]
        act_y1 = float(max(s[3] for s in valid))
        placed: List[Image.Image] = []
        for fr, st in zip(frames, stats):
            canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            if st is None:
                placed.append(canvas)
                continue
            x0, y0, x1, y1, cx = st
            crop = fr.crop((x0, y0, x1, y1))
            tw = max(1, int(round((x1 - x0) * scale)))
            th = max(1, int(round((y1 - y0) * scale)))
            resized = crop.resize((tw, th), resample)
            if pixel:
                arr = np.asarray(resized, dtype=np.uint8).copy()
                arr[:, :, 3] = np.where(arr[:, :, 3] >= 128, 255, 0)
                arr[arr[:, :, 3] == 0] = 0
                resized = Image.fromarray(arr)
            # Alpha-centroid centered on canvas X; action max_y1 anchored to shared baseline_y
            local_cx = (cx - x0) * scale
            ox = int(round(canvas_w / 2.0 - local_cx))
            oy = int(round(baseline_y - (act_y1 - y0) * scale))
            ox = max(0, min(canvas_w - tw, ox))
            oy = max(0, min(canvas_h - th, oy))
            canvas.paste(resized, (ox, oy), resized)
            placed.append(canvas)
        out[key] = placed
    return out


def center_and_pad(
    frames: List[Image.Image],
    canvas_size: int = 360,
    margin: float = 0.09,
    pixel: bool = False,
) -> List[Image.Image]:
    """Single-action convenience wrapper using the unified normalizer."""
    res = normalize_action_sets(
        {"_single": frames},
        canvas_w=canvas_size,
        canvas_h=canvas_size,
        margin=margin,
        pixel=pixel,
    )
    return res["_single"]


# ── Auto Video Loop Seam Finder ──────────────────────────────────────────────


def find_best_loop_segment(
    frames: List[Image.Image],
    min_len: int = 12,
    max_len: int = 48,
) -> List[Image.Image]:
    """Find the cleanest seamless loop slice [i..j] maximizing endpoint & velocity match."""
    n = len(frames)
    if n <= min_len:
        return frames
    max_len = min(max_len, n)

    thumbs = np.stack(
        [
            np.asarray(fr.convert("RGBA").resize((64, 64), Image.Resampling.BILINEAR), dtype=np.float32)
            for fr in frames
        ],
        axis=0,
    )
    # Premultiply RGB by alpha so transparent background differences never bias seams
    a_f = thumbs[:, :, :, 3:4] / 255.0
    pm = np.concatenate([thumbs[:, :, :, :3] * a_f, thumbs[:, :, :, 3:4]], axis=3)

    step = 1 if n <= 90 else 2
    best_score = 1e18
    best_range = (0, min(n, max_len))

    for i in range(0, n - min_len + 1, step):
        for j in range(i + min_len, min(n, i + max_len) + 1, step):
            # Position mismatch between start frame i and closing frame j-1
            mae_pos = float(np.mean(np.abs(pm[i] - pm[j - 1])))
            # Motion continuation mismatch
            if i + 1 < n and j - 2 >= 0:
                v_start = pm[i + 1] - pm[i]
                v_end = pm[j - 1] - pm[j - 2]
                mae_vel = float(np.mean(np.abs(v_start - v_end)))
            else:
                mae_vel = 0.0
            # Require real motion inside slice so frozen pauses aren't selected
            seg_motion = float(np.mean(np.abs(pm[i + 1 : j] - pm[i : j - 1])))
            penalty = 15.0 if seg_motion < 0.8 else 0.0
            # Slight preference for balanced length (~20..36 frames)
            length_bonus = 0.02 * abs((j - i) - min(28, max_len))
            score = mae_pos + 0.45 * mae_vel + penalty + length_bonus
            if score < best_score:
                best_score = score
                best_range = (i, j)
    return frames[best_range[0] : best_range[1]]


# ── Dual-Backdrop QA Contact Sheet ───────────────────────────────────────────


def _draw_checker(draw: ImageDraw.ImageDraw, x0: int, y0: int, w: int, h: int, c1: Tuple[int, int, int], c2: Tuple[int, int, int], cell: int = 12) -> None:
    draw.rectangle([x0, y0, x0 + w, y0 + h], fill=c1)
    for yy in range(0, h, cell):
        for xx in range(0, w, cell):
            if ((xx // cell) + (yy // cell)) % 2 == 1:
                draw.rectangle([x0 + xx, y0 + yy, min(x0 + w, x0 + xx + cell), min(y0 + h, y0 + yy + cell)], fill=c2)


def render_qa_contact_sheet(
    actions_frames: Dict[str, List[Image.Image]],
    out_png: Path,
    labels: Optional[Dict[str, str]] = None,
    max_cols: int = 6,
) -> Path:
    """Render sampled frames on split light/dark backdrops to verify zero halos & scale."""
    tile = 160
    pad = 8
    label_w = 136
    row_h = tile + pad * 2
    cols = max(1, min(max_cols, max(len(v) for v in actions_frames.values())))
    rows = len(actions_frames)
    sheet_w = label_w + cols * (tile + pad) + pad
    sheet_h = rows * row_h + pad * 2

    canvas = Image.new("RGBA", (sheet_w, sheet_h), (24, 26, 32, 255))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    for r_idx, (key, frames) in enumerate(actions_frames.items()):
        y = pad + r_idx * row_h + pad
        lbl = (labels or {}).get(key, key)
        draw.text((12, y + tile // 2 - 12), f"{key}\n{len(frames)}f\n{lbl}", fill=(235, 238, 245, 255), font=font)
        if len(frames) <= cols:
            indices = list(range(len(frames)))
        else:
            indices = [int(round(i * (len(frames) - 1) / (cols - 1))) for i in range(cols)]
        for c_idx, f_idx in enumerate(indices):
            x = label_w + pad + c_idx * (tile + pad)
            # Half light checker / half dark checker behind every frame
            _draw_checker(draw, x, y, tile // 2, tile, (243, 244, 246), (226, 229, 235), cell=10)
            _draw_checker(draw, x + tile // 2, y, tile - tile // 2, tile, (30, 34, 43), (42, 47, 58), cell=10)
            fr = frames[f_idx].convert("RGBA")
            thumb = fr.copy()
            thumb.thumbnail((tile - 8, tile - 8), Image.Resampling.NEAREST if (fr.width <= 96 and fr.height <= 96) else Image.Resampling.LANCZOS)
            ox = x + (tile - thumb.width) // 2
            oy = y + (tile - thumb.height) // 2
            canvas.paste(thumb, (ox, oy), thumb)
            draw.rectangle([x, y, x + tile - 1, y + tile - 1], outline=(75, 82, 98, 255), width=1)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_png, format="PNG")
    return out_png
