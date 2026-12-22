#!/usr/bin/env python3
"""
WindowPet Pet Maker — Open-Source Packager & SOTA Fur/Hair Matting CLI

Powered by open-source `rembg` (https://github.com/danielgatis/rembg) using
`bria-rmbg` (1024x1024) + `ViTMatte` (`small-distinctions-646`) + `pymatting`
foreground color decontamination + neutral green-bounce despill, with automatic
basic green-screen fallback if `rembg` is not installed.

Capabilities:
  1. key-clip : AI matting (bria-rmbg + ViTMatte/decontaminate) + neutral despill + auto-centering + anti-ghosting WebP/PNG
  2. pack     : Build a spec-compliant v2 .wpet archive (1..9 actions) with preview & asset.json
  3. check    : Validate .wpet structure, frame counts, anti-ghosting ANMF flags, and size limits

Dependencies: Python 3.9+, Pillow, numpy, rembg, onnxruntime, pymatting. Optional `ffmpeg` for MP4.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import List, Tuple

try:
    import numpy as np
    from PIL import Image
except ImportError:
    sys.stderr.write("ERROR: Pillow and numpy are required. Install with: pip install -r requirements.txt\n")
    sys.exit(2)

MB = 1024 * 1024
MAX_FRAMES = 180
MAX_ACTIONS = 9
MAX_SINGLE_ACTION_BYTES = 12 * MB
MAX_TOTAL_ACTION_BYTES = 108 * MB
MAX_PACKAGE_BYTES = 120 * MB
CORE_ACTIONS = ("idle", "click", "drag")


def parse_webp_anmf_flags(data: bytes) -> Tuple[int, List[int]]:
    """Return (frame_count, list_of_anmf_flags) for an animated WebP."""
    if len(data) < 24 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Not a valid WebP file")
    pos = 12
    flags: List[int] = []
    while pos + 8 <= len(data):
        chunk_type = data[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        if chunk_type == b"ANMF":
            if chunk_size < 16 or pos + 24 > len(data):
                raise ValueError("Truncated ANMF chunk")
            flags.append(data[pos + 23])
        pos += 8 + chunk_size + (chunk_size % 2)
    return len(flags), flags


def force_no_blend_dispose(webp_bytes: bytes) -> bytes:
    """Force ANMF flags = 3 (disposal=2, no-blend) to guarantee zero frame ghosting."""
    buf = bytearray(webp_bytes)
    if len(buf) < 24 or buf[:4] != b"RIFF" or buf[8:12] != b"WEBP":
        raise ValueError("Invalid WebP output")
    pos = 12
    while pos + 8 <= len(buf):
        chunk_type = bytes(buf[pos : pos + 4])
        chunk_size = struct.unpack_from("<I", buf, pos + 4)[0]
        if chunk_type == b"ANMF" and chunk_size >= 16 and pos + 24 <= len(buf):
            buf[pos + 23] = (buf[pos + 23] & ~0x03) | 0x03
        pos += 8 + chunk_size + (chunk_size % 2)
    return bytes(buf)


def chroma_key_green(img: Image.Image, threshold: int = 38, softness: int = 24) -> Image.Image:
    """Standard green-screen chroma-key with gentle edge feathering and basic spill suppression."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    pixels = rgba.load()
    for y in range(h):
        for x in range(w):
            r, g, b, a = pixels[x, y]
            if a == 0:
                continue
            rb_max = r if r > b else b
            green_dom = g - rb_max
            if green_dom > threshold and g > 68:
                if green_dom >= threshold + softness:
                    pixels[x, y] = (0, 0, 0, 0)
                else:
                    ratio = (green_dom - threshold) / float(max(1, softness))
                    new_a = int(round(a * (1.0 - ratio)))
                    new_g = min(g, rb_max + int((g - rb_max) * 0.25))
                    pixels[x, y] = (r, new_g, b, max(0, min(255, new_a)))
            elif green_dom > 14 and g > 85:
                # Subtle green spill clamp on foreground edges
                pixels[x, y] = (r, rb_max + 14, b, a)
    return rgba


def is_green_screen(img: Image.Image) -> bool:
    """Detect solid green-screen background from median RGB of outer frame borders."""
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = arr.shape
    bw = max(4, min(12, h // 20, w // 20))
    border = np.concatenate([
        arr[:bw, :, :].reshape(-1, 3),
        arr[-bw:, :, :].reshape(-1, 3),
        arr[:, :bw, :].reshape(-1, 3),
        arr[:, -bw:, :].reshape(-1, 3),
    ], axis=0)
    med = np.median(border, axis=0)
    r, g, b = float(med[0]), float(med[1]), float(med[2])
    return (g - max(r, b) > 25.0) and (g > 80.0)


def despill_green_bounce(rgba: Image.Image) -> Image.Image:
    """Neutralize green-screen bounce on fur with zero green and zero magenta cast."""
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


def center_and_pad(frames: List[Image.Image], canvas_size: int = 480, margin: float = 0.12) -> List[Image.Image]:
    """Compute union bounding box (alpha > 24) across frames and fit onto a centered square RGBA canvas."""
    x0, y0, x1, y1 = 10**9, 10**9, -1, -1
    for fr in frames:
        a_arr = np.asarray(fr.getchannel("A"))
        ys, xs = np.where(a_arr > 24)
        if xs.size > 0:
            x0 = min(x0, max(0, int(xs.min()) - 4))
            y0 = min(y0, max(0, int(ys.min()) - 4))
            x1 = max(x1, min(fr.width, int(xs.max()) + 5))
            y1 = max(y1, min(fr.height, int(ys.max()) + 5))
        else:
            bbox = fr.getchannel("A").getbbox()
            if bbox:
                x0 = min(x0, bbox[0])
                y0 = min(y0, bbox[1])
                x1 = max(x1, bbox[2])
                y1 = max(y1, bbox[3])
    if x1 <= x0 or y1 <= y0:
        raise ValueError("No visible foreground pixels found after keying")

    bw, bh = x1 - x0, y1 - y0
    usable = int(round(canvas_size * (1.0 - 2.0 * margin)))
    scale = min(usable / float(bw), usable / float(bh))
    tw = max(1, int(round(bw * scale)))
    th = max(1, int(round(bh * scale)))
    ox = (canvas_size - tw) // 2
    oy = canvas_size - int(round(canvas_size * margin)) - th

    out: List[Image.Image] = []
    for fr in frames:
        cropped = fr.crop((x0, y0, x1, y1)).resize((tw, th), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
        canvas.paste(cropped, (ox, oy), cropped)
        out.append(canvas)
    return out


def extract_frames_from_input(input_path: Path, fps: int) -> List[Image.Image]:
    """Load frames from an MP4 (via ffmpeg), a folder of images, or an animated GIF/WebP/PNG."""
    if input_path.is_dir():
        files = sorted(
            [p for p in input_path.iterdir() if p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg")],
            key=lambda p: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)],
        )
        if not files:
            raise ValueError(f"No image frames found in {input_path}")
        return [Image.open(p).convert("RGBA") for p in files[:MAX_FRAMES]]

    suffix = input_path.suffix.lower()
    if suffix in (".mp4", ".mov", ".webm"):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("ffmpeg is required to extract frames from video files (install ffmpeg or pass a PNG folder)")
        with tempfile.TemporaryDirectory(prefix="wpet_key_") as tmp:
            pattern = os.path.join(tmp, "frame_%04d.png")
            cmd = [ffmpeg, "-y", "-i", str(input_path), "-vf", f"fps={fps}", "-frames:v", str(MAX_FRAMES), pattern]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg failed: {proc.stderr[-400:]}")
            files = sorted(Path(tmp).glob("frame_*.png"))
            if not files:
                raise ValueError("ffmpeg produced 0 frames")
            return [Image.open(p).convert("RGBA") for p in files]

    im = Image.open(input_path)
    frames: List[Image.Image] = []
    n_frames = getattr(im, "n_frames", 1)
    for idx in range(min(n_frames, MAX_FRAMES)):
        im.seek(idx)
        frames.append(im.convert("RGBA"))
    return frames


def save_animated_webp(frames: List[Image.Image], output_path: Path, fps: int, quality: int = 86) -> bytes:
    """Save RGBA frames as anti-ghosting animated WebP (or static PNG/WebP if 1 frame)."""
    if len(frames) == 1:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        frames[0].save(output_path)
        return output_path.read_bytes()

    duration_ms = max(33, int(round(1000.0 / max(1, min(30, fps)))))
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        lossless=False,
        quality=quality,
        method=4,
        background=(0, 0, 0, 0),
        minimize_size=False,
    )
    fixed = force_no_blend_dispose(buf.getvalue())
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(fixed)
    return fixed


def remove_bg_rembg(
    frames: List[Image.Image],
    model_name: str = "bria-rmbg",
    refine: str = "auto",
    erode_size: int = 10,
    auto_despill: bool = True,
) -> List[Image.Image]:
    """Remove any background with bria-rmbg + ViTMatte/decontaminate + neutral green despill."""
    from rembg import new_session, remove  # type: ignore

    params = inspect.signature(remove).parameters
    supports_vitmatte = "vitmatte" in params
    supports_dc = "decontaminate" in params

    use_refine = refine
    if use_refine == "auto":
        use_refine = "vitmatte" if (len(frames) <= 12 and supports_vitmatte) else ("decontaminate" if supports_dc else "none")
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


def cmd_key_clip(args: argparse.Namespace) -> int:
    src = Path(args.input)
    out = Path(args.output)
    frames = extract_frames_from_input(src, args.fps)
    if not args.no_key:
        if args.mode == "chroma":
            frames = [chroma_key_green(fr, threshold=args.threshold, softness=args.softness) for fr in frames]
        else:
            try:
                frames = remove_bg_rembg(
                    frames,
                    model_name=args.model,
                    refine=args.refine,
                    erode_size=args.erode,
                    auto_despill=not args.no_despill,
                )
            except ImportError:
                if args.mode == "rembg":
                    raise RuntimeError("rembg is not installed. Run: pip install -r requirements.txt")
                frames = [chroma_key_green(fr, threshold=args.threshold, softness=args.softness) for fr in frames]
    frames = center_and_pad(frames, canvas_size=args.size, margin=args.margin)
    data = save_animated_webp(frames, out, fps=args.fps, quality=args.quality)
    if len(frames) >= 2 and out.suffix.lower() == ".webp":
        n, flags = parse_webp_anmf_flags(data)
        print(f"OK keyed {n} frames -> {out} ({len(data):,} B, ANMF_flags={sorted(set(flags))})")
    else:
        print(f"OK exported {len(frames)} frame(s) -> {out} ({len(data):,} B)")
    return 0


def parse_action_spec(spec: str) -> Tuple[str, str, Path]:
    """Parse 'key:Label=path/to/file.webp' or 'key=path/to/file.webp'."""
    if "=" not in spec:
        raise ValueError(f"Invalid --action '{spec}'. Expected 'key:Label=file.webp'")
    left, raw_path = spec.split("=", 1)
    if ":" in left:
        key, label = left.split(":", 1)
    else:
        key, label = left, left
    key = re.sub(r"[^a-z0-9_-]+", "_", key.strip().lower()).strip("_")
    label = label.strip() or key
    if not key or len(key) > 24:
        raise ValueError(f"Invalid action key in '{spec}'")
    path = Path(raw_path.strip())
    if not path.is_file():
        raise FileNotFoundError(f"Action file not found: {path}")
    return key, label[:24], path


def extract_preview_png(action_path: Path) -> bytes:
    """Render first frame of an action WebP/PNG into a clean preview PNG."""
    with Image.open(action_path) as im:
        im.seek(0)
        rgba = im.convert("RGBA")
        buf = io.BytesIO()
        rgba.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def cmd_pack(args: argparse.Namespace) -> int:
    if not args.action or len(args.action) > MAX_ACTIONS:
        raise ValueError(f"Provide 1 to {MAX_ACTIONS} --action entries")

    parsed = [parse_action_spec(s) for s in args.action]
    seen_keys = set()
    seen_hashes = set()
    animations = {}
    entries: List[Tuple[str, bytes]] = []
    total_action_bytes = 0
    first_path = parsed[0][2]

    for key, label, path in parsed:
        if key in seen_keys:
            raise ValueError(f"Duplicate action key: {key}")
        seen_keys.add(key)
        ext = path.suffix.lower()
        if ext not in (".webp", ".png"):
            raise ValueError(f"Unsupported action file '{path.name}' (use transparent .webp or .png)")
        raw = path.read_bytes()
        if len(raw) > MAX_SINGLE_ACTION_BYTES:
            raise ValueError(f"Action '{key}' exceeds 12 MB ({len(raw):,} B)")
        if ext == ".webp":
            n_frames, flags = parse_webp_anmf_flags(raw)
            if n_frames >= 2 and any((f & 0x03) != 3 for f in flags):
                raw = force_no_blend_dispose(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen_hashes and not args.allow_duplicate:
            raise ValueError(f"Action '{key}' has identical bytes to another action")
        seen_hashes.add(digest)
        total_action_bytes += len(raw)
        if total_action_bytes > MAX_TOTAL_ACTION_BYTES:
            raise ValueError(f"Total action bytes exceed 108 MB ({total_action_bytes:,} B)")
        rel_name = f"{key}{ext}"
        entries.append((f"pet/{rel_name}", raw))
        animations[key] = {
            "video": rel_name,
            "loop": key in ("idle", "drag", "sleep", "nap"),
            "label": label,
        }

    if args.preview:
        preview_bytes = extract_preview_png(Path(args.preview))
    else:
        preview_bytes = extract_preview_png(first_path)

    manifest = {
        "format_version": 2,
        "type": "creator_package",
        "name": args.name.strip()[:40],
        "author": args.author.strip()[:40],
        "character_id": "pet",
        "preview": "preview.png",
        "static": "static.png",
        "animations": animations,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("pet/preview.png", preview_bytes)
        zf.writestr("pet/static.png", preview_bytes)
        zf.writestr("pet/asset.json", manifest_bytes)
        for rel, data in entries:
            zf.writestr(rel, data)

    size = out_path.stat().st_size
    if size > MAX_PACKAGE_BYTES:
        raise ValueError(f"Output package exceeds 120 MB ({size:,} B)")

    sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
    print(f"OK packed {len(parsed)} action(s) -> {out_path} ({size:,} B, sha256={sha[:16]}...)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    path = Path(args.input)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.stat().st_size > MAX_PACKAGE_BYTES:
        raise ValueError("Package exceeds 120 MB")

    with zipfile.ZipFile(path, "r") as zf:
        metas = [n for n in zf.namelist() if n == "asset.json" or n.endswith("/asset.json")]
        if len(metas) != 1:
            raise ValueError(f"Expected exactly 1 asset.json, found {len(metas)}")
        meta_path = metas[0]
        prefix = meta_path[: -len("asset.json")]
        doc = json.loads(zf.read(meta_path).decode("utf-8"))
        if doc.get("format_version") != 2 or doc.get("type") != "creator_package":
            raise ValueError("asset.json must have format_version=2 and type='creator_package'")
        if re.search(r"[^\s\"@]+@[^\s\"@]+\.[a-z]{2,}", json.dumps(doc), re.I):
            raise ValueError("Private email detected inside asset.json — remove before sharing")

        preview = doc.get("preview", "")
        if prefix + preview not in zf.namelist():
            raise ValueError(f"Missing preview image: {prefix + preview}")

        anims = doc.get("animations")
        if not isinstance(anims, dict) or not (1 <= len(anims) <= MAX_ACTIONS):
            raise ValueError(f"animations must have 1..{MAX_ACTIONS} actions")

        has_core = all(k in anims for k in CORE_ACTIONS)
        if args.public and not has_core:
            raise ValueError("Public submission requires idle, click, and drag actions")

        seen_hashes = set()
        total_bytes = 0
        summary = []
        for k, cfg in anims.items():
            video = cfg.get("video")
            if not video:
                raise ValueError(f"Action '{k}' missing 'video'")
            raw = zf.read(prefix + video)
            total_bytes += len(raw)
            if len(raw) > MAX_SINGLE_ACTION_BYTES:
                raise ValueError(f"Action '{k}' exceeds 12 MB")
            h = hashlib.sha256(raw).hexdigest()
            if h in seen_hashes:
                raise ValueError(f"Duplicate action media detected on '{k}'")
            seen_hashes.add(h)
            if video.lower().endswith(".webp"):
                n_frames, flags = parse_webp_anmf_flags(raw)
                if args.public and not (2 <= n_frames <= MAX_FRAMES):
                    raise ValueError(f"Action '{k}' must have 2..180 frames (got {n_frames})")
                bad_flags = [f for f in flags if (f & 0x03) != 3]
                if bad_flags:
                    raise ValueError(f"Action '{k}' has ghosting ANMF flags {set(bad_flags)} (expected 3)")
                summary.append(f"{k}({cfg.get('label', k)}:{n_frames}f)")
            else:
                summary.append(f"{k}({cfg.get('label', k)}:png)")

        if total_bytes > MAX_TOTAL_ACTION_BYTES:
            raise ValueError(f"Total unpacked actions exceed 108 MB ({total_bytes:,} B)")

        mode = "PUBLIC+PERSONAL" if has_core else "PERSONAL-ONLY"
        print(f"PASS [{mode}] {path.name}: {len(anims)} actions [{', '.join(summary)}], total={total_bytes:,} B")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="WindowPet Open-Source Pet Maker CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_key = sub.add_parser("key-clip", help="Key a green-screen video/folder into anti-ghosting transparent WebP")
    p_key.add_argument("--input", required=True, help="Input MP4/WebM/GIF/WebP/PNG or folder of PNG frames")
    p_key.add_argument("--output", required=True, help="Output .webp (animated) or .png (single frame)")
    p_key.add_argument("--fps", type=int, default=16, help="Frames per second (default: 16)")
    p_key.add_argument("--size", type=int, default=480, help="Square output canvas size in px (default: 480)")
    p_key.add_argument("--margin", type=float, default=0.12, help="Outer transparent padding ratio (default: 0.12)")
    p_key.add_argument("--threshold", type=int, default=38, help="Green-screen chroma threshold (default: 38)")
    p_key.add_argument("--softness", type=int, default=24, help="Edge feather softness (default: 24)")
    p_key.add_argument("--quality", type=int, default=86, help="WebP quality 1-100 (default: 86)")
    p_key.add_argument("--mode", choices=["auto", "rembg", "chroma"], default="auto", help="Matting backend: auto (rembg if installed), rembg, or chroma (default: auto)")
    p_key.add_argument("--model", default="bria-rmbg", help="rembg model name (default: bria-rmbg)")
    p_key.add_argument("--refine", choices=["auto", "vitmatte", "decontaminate", "none"], default="auto", help="Edge refinement: auto (ViTMatte <=12 frames, else decontaminate), vitmatte, decontaminate, none")
    p_key.add_argument("--erode", type=int, default=10, help="Trimap erode size for ViTMatte (default: 10)")
    p_key.add_argument("--no-despill", action="store_true", help="Disable automatic green-screen bounce neutralizer")
    p_key.add_argument("--no-key", action="store_true", help="Skip background removal (input already transparent)")
    p_key.set_defaults(func=cmd_key_clip)

    p_pack = sub.add_parser("pack", help="Package 1-9 actions into a WindowPet .wpet archive")
    p_pack.add_argument("--name", required=True, help="Pet display name")
    p_pack.add_argument("--author", default="DIY Creator", help="Author nickname")
    p_pack.add_argument("--output", required=True, help="Output .wpet file path")
    p_pack.add_argument("--preview", default="", help="Optional custom preview PNG path")
    p_pack.add_argument("--action", action="append", required=True, help="Action spec: key:Label=file.webp (repeatable, 1-9)")
    p_pack.add_argument("--allow-duplicate", action="store_true", help="Allow identical files (personal tests only)")
    p_pack.set_defaults(func=cmd_pack)

    p_check = sub.add_parser("check", help="Validate a .wpet archive")
    p_check.add_argument("--input", required=True, help="Path to .wpet file")
    p_check.add_argument("--public", action="store_true", help="Enforce public submission rules (idle/click/drag required)")
    p_check.set_defaults(func=cmd_check)

    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
