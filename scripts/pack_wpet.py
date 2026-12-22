#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
WindowPet Pet Maker v2 — High-Quality Open-Source CLI

Routes (zero heavy runtime required for chroma/flat/transparent/sprite-sheet assets):
  1. animate-still : 1 image -> anatomy-aware breathing/bounce/drag (.wpet), optional --pixel
  2. slice-sheet   : COLSxROWS master sheet or 1xN strips -> projection/DP slice + unified scale -> .wpet
  3. key-clip      : GIF/MP4/WebM/folder/photo -> YCbCr+unmix+palette decontam (or optional rembg) + --auto-loop
  4. pack          : 1-9 transparent WebP/PNG actions -> spec-compliant v2 .wpet (optional --normalize)
  5. check         : Full WindowPet client-parity validator (480x360, ANMF=3, unique frames, alpha sanity, 96MB/120MB)
"""

from __future__ import annotations

import argparse
import hashlib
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
from typing import Dict, List, Optional, Tuple

# Ensure UTF-8 Chinese output works cleanly on Windows GBK consoles
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    import numpy as np
    from PIL import Image
except ImportError:
    sys.stderr.write("ERROR: Pillow and numpy are required. Install with: pip install -r requirements-lite.txt\n")
    sys.exit(2)

from wpet_matting import (  # noqa: E402
    center_and_pad,
    find_best_loop_segment,
    normalize_action_sets,
    remove_background_smart,
    render_qa_contact_sheet,
    slice_row_frames,
    slice_sheet_grid_or_projection,
)
from wpet_motion import generate_still_actions  # noqa: E402

MB = 1024 * 1024
MAX_FRAMES = 180
MAX_ACTIONS = 9
MAX_FRAME_W = 480
MAX_FRAME_H = 360
MAX_SINGLE_ACTION_BYTES = 12 * MB
MAX_TOTAL_ACTION_BYTES = 108 * MB
DRAG_DROP_PACKAGE_BYTES = 96 * MB
MAX_PACKAGE_BYTES = 120 * MB
CORE_ACTIONS = ("idle", "click", "drag")

DEFAULT_LABELS = {
    "idle": "待机",
    "click": "摸摸头",
    "drag": "拎起来",
    "wave": "打招呼",
    "look": "东张西望",
    "surprise": "惊喜彩蛋",
    "sleep": "打个盹",
    "nap": "打个盹",
    "jump": "开心跳跳",
    "stretch": "伸懒腰",
}


# ── WebP Container Utilities ─────────────────────────────────────────────────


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


def _extract_single_webp_chunks(single_bytes: bytes) -> Tuple[int, int, bytes]:
    """Extract (width, height, ALPH+VP8/VP8L chunk bytes) from a single-frame WebP."""
    if len(single_bytes) < 20 or single_bytes[:4] != b"RIFF" or single_bytes[8:12] != b"WEBP":
        raise ValueError("Invalid single-frame WebP bytes")
    pos = 12
    keep = bytearray()
    while pos + 8 <= len(single_bytes):
        ct = single_bytes[pos : pos + 4]
        cs = struct.unpack_from("<I", single_bytes, pos + 4)[0]
        end = pos + 8 + cs
        pad = cs % 2
        if ct in (b"ALPH", b"VP8 ", b"VP8L"):
            keep.extend(single_bytes[pos : end + pad])
        pos = end + pad
    if not keep:
        raise ValueError("Single-frame WebP contained no VP8/VP8L payload")
    with Image.open(io.BytesIO(single_bytes)) as im:
        return im.width, im.height, bytes(keep)


def _u24_le(val: int) -> bytes:
    return int(val).to_bytes(3, "little", signed=False)


def _chunk(tag: bytes, payload: bytes) -> bytes:
    out = tag + struct.pack("<I", len(payload)) + payload
    if len(payload) % 2 == 1:
        out += b"\x00"
    return out


def encode_animated_webp_bytes(
    frames: List[Image.Image],
    fps: int = 12,
    quality: int = 86,
    lossless: bool = False,
) -> bytes:
    """Mux full-canvas RGBA frames into a spec-compliant animated WebP (RFC 9649).

    Pure Python muxing bypasses Pillow/libwebp delta sub-rect cropping, so setting
    ANMF flags=3 (disposal=2, no-blend) NEVER drops static edge/interior pixels
    and guarantees 0% ghosting and 0% flickering in WindowPet and browsers.
    """
    if len(frames) == 1:
        buf = io.BytesIO()
        frames[0].convert("RGBA").save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    base_ms = max(33, int(round(1000.0 / max(1, min(30, fps)))))
    cw, ch = frames[0].size

    # Collapse consecutive byte-identical frames by merging duration (preserves exact timing)
    grouped: List[Tuple[Image.Image, int]] = []
    prev_hash: Optional[str] = None
    for fr in frames:
        rgba = fr.convert("RGBA")
        if rgba.size != (cw, ch):
            rgba = rgba.resize((cw, ch), Image.Resampling.NEAREST if lossless else Image.Resampling.LANCZOS)
        # Ensure zeroed RGB under fully transparent pixels for optimal size & clean edges
        arr = np.asarray(rgba, dtype=np.uint8).copy()
        arr[arr[:, :, 3] == 0] = 0
        h = hashlib.sha1(arr.tobytes()).hexdigest()
        if prev_hash is not None and h == prev_hash:
            last_img, last_ms = grouped[-1]
            grouped[-1] = (last_img, last_ms + base_ms)
        else:
            grouped.append((Image.fromarray(arr), base_ms))
            prev_hash = h

    # Guard against 1-frame collapse (unlikely, checked explicitly)
    if len(grouped) == 1:
        grouped.append((grouped[0][0], base_ms))

    vp8x_payload = bytes([0x12, 0x00, 0x00, 0x00]) + _u24_le(cw - 1) + _u24_le(ch - 1)
    anim_payload = b"\x00\x00\x00\x00" + struct.pack("<H", 0)

    body = bytearray()
    body.extend(_chunk(b"VP8X", vp8x_payload))
    body.extend(_chunk(b"ANIM", anim_payload))

    for frame_img, dur_ms in grouped:
        fbuf = io.BytesIO()
        frame_img.save(
            fbuf,
            format="WEBP",
            lossless=lossless,
            quality=quality,
            method=4,
            exact=True,
        )
        fw, fh, payload_chunks = _extract_single_webp_chunks(fbuf.getvalue())
        if fw != cw or fh != ch:
            raise ValueError(f"Encoded WebP frame size mismatch: {fw}x{fh} != {cw}x{ch}")
        # ANMF flags = 0x03 -> no-blend (bit 1) + dispose-to-bg (bit 0)
        anmf_header = (
            _u24_le(0)
            + _u24_le(0)
            + _u24_le(cw - 1)
            + _u24_le(ch - 1)
            + _u24_le(dur_ms)
            + bytes([0x03])
        )
        body.extend(_chunk(b"ANMF", anmf_header + payload_chunks))

    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + bytes(body)


def save_animated_webp(
    frames: List[Image.Image],
    output_path: Path,
    fps: int = 12,
    quality: int = 86,
    lossless: bool = False,
) -> bytes:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if len(frames) == 1:
        frames[0].convert("RGBA").save(output_path)
        return output_path.read_bytes()
    data = encode_animated_webp_bytes(frames, fps=fps, quality=quality, lossless=lossless)
    output_path.write_bytes(data)
    return data


def _extract_frames(input_path: Path, fps: int) -> List[Image.Image]:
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
            raise RuntimeError("ffmpeg is required for MP4/MOV/WebM input (install ffmpeg or pass GIF/WebP/PNG frames).")
        with tempfile.TemporaryDirectory(prefix="wpet_v2_") as tmp:
            pattern = os.path.join(tmp, "frame_%04d.png")
            cmd = [ffmpeg, "-y", "-i", str(input_path), "-vf", f"fps={fps}", "-frames:v", str(MAX_FRAMES), pattern]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg failed: {proc.stderr[-400:]}")
            files = sorted(Path(tmp).glob("frame_*.png"))
            if not files:
                raise ValueError("ffmpeg produced 0 frames")
            return [Image.open(p).convert("RGBA") for p in files]

    with Image.open(input_path) as im:
        n_frames = getattr(im, "n_frames", 1)
        out: List[Image.Image] = []
        for idx in range(min(n_frames, MAX_FRAMES)):
            im.seek(idx)
            out.append(im.convert("RGBA"))
        return out


def _clean_action_key(raw: str) -> str:
    k = re.sub(r"[^a-z0-9_-]+", "_", raw.strip().lower()).strip("_")
    if not k or len(k) > 24:
        raise ValueError(f"Invalid action key: '{raw}'")
    return k


def _parse_key_label(spec: str) -> Tuple[str, str]:
    if ":" in spec:
        raw_k, raw_l = spec.split(":", 1)
        key = _clean_action_key(raw_k)
        return key, (raw_l.strip() or DEFAULT_LABELS.get(key, key))[:24]
    key = _clean_action_key(spec)
    return key, DEFAULT_LABELS.get(key, key)[:24]


def _parse_action_spec(spec: str) -> Tuple[str, str, Path]:
    if "=" not in spec:
        raise ValueError(f"Invalid --action '{spec}'. Expected 'key:Label=file.webp'")
    left, raw_path = spec.split("=", 1)
    key, label = _parse_key_label(left)
    path = Path(raw_path.strip())
    if not path.is_file():
        raise FileNotFoundError(f"Action file not found: {path}")
    return key, label, path


def _parse_strip_spec(spec: str) -> Tuple[str, str, Path, Optional[int]]:
    """Parse 'key:Label=path.png[:frames]'."""
    if "=" not in spec:
        raise ValueError(f"Invalid --strip '{spec}'. Expected 'key:Label=strip.png[:frames]'")
    left, right = spec.split("=", 1)
    key, label = _parse_key_label(left)
    frames_n: Optional[int] = None
    m = re.match(r"^(.*):(\d+)$", right.strip())
    if m and not Path(right.strip()).exists():
        path = Path(m.group(1).strip())
        frames_n = int(m.group(2))
    else:
        path = Path(right.strip())
    if not path.is_file():
        raise FileNotFoundError(f"Strip file not found: {path}")
    return key, label, path, frames_n


def _write_wpet_archive(
    out_path: Path,
    name: str,
    author: str,
    entries: List[Tuple[str, bytes]],
    animations: Dict[str, Dict[str, object]],
    preview_png: bytes,
) -> Tuple[int, str]:
    manifest = {
        "format_version": 2,
        "type": "creator_package",
        "name": name.strip()[:40],
        "author": author.strip()[:40],
        "character_id": "pet",
        "preview": "preview.png",
        "static": "static.png",
        "animations": animations,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("pet/preview.png", preview_png)
        zf.writestr("pet/static.png", preview_png)
        zf.writestr("pet/asset.json", manifest_bytes)
        for rel, data in entries:
            zf.writestr(rel, data)
    raw = out_path.read_bytes()
    if len(raw) > MAX_PACKAGE_BYTES:
        raise ValueError(f"Output package exceeds 120 MB ({len(raw):,} B)")
    return len(raw), hashlib.sha256(raw).hexdigest()


def _preview_png_from_image(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGBA").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _preview_png_from_file(path: Path) -> bytes:
    with Image.open(path) as im:
        im.seek(0)
        return _preview_png_from_image(im)


def _pack_normalized_actions(
    out_path: Path,
    name: str,
    author: str,
    actions_frames: Dict[str, List[Image.Image]],
    fps_map: Dict[str, int],
    labels: Dict[str, str],
    quality: int = 86,
    lossless: bool = False,
) -> Tuple[int, str]:
    entries: List[Tuple[str, bytes]] = []
    animations: Dict[str, Dict[str, object]] = {}
    total_action_bytes = 0
    first_frame: Optional[Image.Image] = None

    for key, frames in actions_frames.items():
        if len(frames) == 1:
            data = _preview_png_from_image(frames[0])
            rel = f"{key}.png"
        else:
            data = encode_animated_webp_bytes(
                frames,
                fps=fps_map.get(key, 12),
                quality=quality,
                lossless=lossless,
            )
            rel = f"{key}.webp"
        if len(data) > MAX_SINGLE_ACTION_BYTES:
            raise ValueError(f"Action '{key}' exceeds 12 MB ({len(data):,} B)")
        total_action_bytes += len(data)
        if total_action_bytes > MAX_TOTAL_ACTION_BYTES:
            raise ValueError(f"Total actions exceed 108 MB ({total_action_bytes:,} B)")
        if first_frame is None:
            first_frame = frames[0]
        entries.append((f"pet/{rel}", data))
        animations[key] = {
            "video": rel,
            "loop": key in ("idle", "drag", "sleep", "nap"),
            "label": labels.get(key, DEFAULT_LABELS.get(key, key))[:24],
        }

    assert first_frame is not None
    return _write_wpet_archive(
        out_path=out_path,
        name=name,
        author=author,
        entries=entries,
        animations=animations,
        preview_png=_preview_png_from_image(first_frame),
    )


def _clamp_canvas(size: int, width: int = 0, height: int = 0) -> Tuple[int, int]:
    cw = width if width > 0 else size
    ch = height if height > 0 else size
    cw = max(32, min(MAX_FRAME_W, cw))
    ch = max(32, min(MAX_FRAME_H, ch))
    return cw, ch


# ── Subcommand 1: animate-still ──────────────────────────────────────────────


def cmd_animate_still(args: argparse.Namespace) -> int:
    src = Path(args.input)
    if not src.is_file():
        raise FileNotFoundError(src)
    img = Image.open(src).convert("RGBA")
    keyed, engine = remove_background_smart(
        [img],
        mode=args.mode,
        model_name=args.model,
        refine=args.refine,
        decontam=not args.no_decontam,
    )
    size = max(120, min(MAX_FRAME_H, args.size))
    actions, fps_map, labels = generate_still_actions(
        keyed[0],
        size=size,
        include_wave=args.include_wave,
        pixel=args.pixel,
        pixel_grid=args.pixel_grid,
        max_colors=args.max_colors,
    )

    out_path = Path(args.output)
    pack_size, sha = _pack_normalized_actions(
        out_path=out_path,
        name=args.name,
        author=args.author,
        actions_frames=actions,
        fps_map=fps_map,
        labels=labels,
        quality=args.quality,
        lossless=args.pixel,
    )

    if args.qa:
        qa_path = out_path.with_name(f"{out_path.stem}_qa_preview.png")
        render_qa_contact_sheet(actions, qa_path, labels=labels)
        print(f"QA sheet -> {qa_path}")

    mode_tag = f"pixel({args.pixel_grid}px)" if args.pixel else "smooth"
    print(f"OK animate-still [{engine} | {mode_tag}] {len(actions)} actions -> {out_path} ({pack_size:,} B, sha256={sha[:16]}...)")
    return 0


# ── Subcommand 2: slice-sheet ────────────────────────────────────────────────


def cmd_slice_sheet(args: argparse.Namespace) -> int:
    cw, ch = _clamp_canvas(args.size, args.width, args.height)
    raw_actions: Dict[str, List[Image.Image]] = {}
    labels: Dict[str, str] = {}
    engine_used = "none"

    if args.sheet:
        sheet_path = Path(args.sheet)
        if not sheet_path.is_file():
            raise FileNotFoundError(sheet_path)
        m = re.match(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$", args.grid)
        if not m:
            raise ValueError(f"Invalid --grid '{args.grid}'. Expected COLSxROWS (e.g. 6x3)")
        cols, rows = int(m.group(1)), int(m.group(2))
        if cols < 1 or rows < 1 or rows > MAX_ACTIONS:
            raise ValueError(f"Grid out of range: {cols}x{rows}")

        row_specs = [s.strip() for s in args.rows.split(",") if s.strip()]
        if len(row_specs) != rows:
            raise ValueError(f"--rows count ({len(row_specs)}) must match grid rows ({rows})")

        sheet_img = Image.open(sheet_path).convert("RGBA")
        keyed, engine_used = remove_background_smart(
            [sheet_img],
            mode=args.chroma,
            model_name=args.model,
            refine="decontaminate",
            decontam=not args.no_decontam,
        )
        grid_frames = slice_sheet_grid_or_projection(
            keyed[0], cols=cols, rows=rows, segmentation=args.segmentation
        )
        for spec, frs in zip(row_specs, grid_frames):
            key, label = _parse_key_label(spec)
            raw_actions[key] = frs
            labels[key] = label
    elif args.strip:
        if len(args.strip) > MAX_ACTIONS:
            raise ValueError(f"Provide 1 to {MAX_ACTIONS} --strip entries")
        for spec in args.strip:
            key, label, path, explicit_n = _parse_strip_spec(spec)
            strip_img = Image.open(path).convert("RGBA")
            keyed, eng = remove_background_smart(
                [strip_img],
                mode=args.chroma,
                model_name=args.model,
                refine="decontaminate",
                decontam=not args.no_decontam,
            )
            engine_used = eng
            cols = explicit_n or args.cols
            if cols < 1:
                raise ValueError(f"Specify --cols or trailing :N for strip '{spec}'")
            raw_actions[key] = slice_row_frames(keyed[0], cols=cols, segmentation=args.segmentation)
            labels[key] = label
    else:
        raise ValueError("Provide either --sheet (with --grid and --rows) or one or more --strip entries")

    # Unified cross-action scale & alpha-centroid feet baseline
    norm_actions = normalize_action_sets(
        raw_actions,
        canvas_w=cw,
        canvas_h=ch,
        margin=args.margin,
        pixel=args.pixel,
    )

    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for key, frames in norm_actions.items():
            ext = ".webp" if len(frames) >= 2 else ".png"
            out_file = out_dir / f"{key}{ext}"
            data = save_animated_webp(frames, out_file, fps=args.fps, quality=args.quality, lossless=args.pixel)
            print(f"  [{key}] {len(frames)}f -> {out_file} ({len(data):,} B)")

    if args.pack_output:
        if not args.name:
            raise ValueError("--name is required with --pack-output")
        fps_map = {k: args.fps for k in norm_actions}
        pack_size, sha = _pack_normalized_actions(
            out_path=Path(args.pack_output),
            name=args.name,
            author=args.author,
            actions_frames=norm_actions,
            fps_map=fps_map,
            labels=labels,
            quality=args.quality,
            lossless=args.pixel,
        )
        print(f"OK slice-sheet [{engine_used} | {args.segmentation}] {len(norm_actions)} actions -> {args.pack_output} ({pack_size:,} B, sha256={sha[:16]}...)")

    if args.qa:
        base = Path(args.pack_output) if args.pack_output else (Path(args.out_dir) / "sheet" if args.out_dir else Path("sheet"))
        qa_path = base.with_name(f"{base.stem}_qa_preview.png")
        render_qa_contact_sheet(norm_actions, qa_path, labels=labels)
        print(f"QA sheet -> {qa_path}")
    return 0


# ── Subcommand 3: key-clip ───────────────────────────────────────────────────


def cmd_key_clip(args: argparse.Namespace) -> int:
    src = Path(args.input)
    out = Path(args.output)
    cw, ch = _clamp_canvas(args.size, args.width, args.height)
    frames = _extract_frames(src, args.fps)

    mode = "none" if args.no_key else args.mode
    frames, engine = remove_background_smart(
        frames,
        mode=mode,
        model_name=args.model,
        refine=args.refine,
        erode_size=args.erode,
        decontam=not args.no_decontam,
    )

    if args.auto_loop and len(frames) > args.loop_min:
        before_n = len(frames)
        frames = find_best_loop_segment(frames, min_len=args.loop_min, max_len=args.loop_max)
        print(f"  [auto-loop] {before_n}f -> {len(frames)}f seamless loop")

    frames = normalize_action_sets(
        {"clip": frames},
        canvas_w=cw,
        canvas_h=ch,
        margin=args.margin,
        pixel=args.pixel,
    )["clip"]

    data = save_animated_webp(frames, out, fps=args.fps, quality=args.quality, lossless=args.pixel)
    if args.qa:
        qa_path = out.with_name(f"{out.stem}_qa_preview.png")
        render_qa_contact_sheet({"clip": frames}, qa_path)
        print(f"QA sheet -> {qa_path}")

    if len(frames) >= 2 and out.suffix.lower() == ".webp":
        n, flags = parse_webp_anmf_flags(data)
        print(f"OK key-clip [{engine}] {n}f -> {out} ({len(data):,} B, ANMF_flags={sorted(set(flags))})")
    else:
        print(f"OK key-clip [{engine}] {len(frames)} frame(s) -> {out} ({len(data):,} B)")
    return 0


# ── Subcommand 4: pack ───────────────────────────────────────────────────────


def cmd_pack(args: argparse.Namespace) -> int:
    if not args.action or len(args.action) > MAX_ACTIONS:
        raise ValueError(f"Provide 1 to {MAX_ACTIONS} --action entries")

    parsed = [_parse_action_spec(s) for s in args.action]
    seen_keys = set()
    for key, _, _ in parsed:
        if key in seen_keys:
            raise ValueError(f"Duplicate action key: {key}")
        seen_keys.add(key)

    cw, ch = _clamp_canvas(args.size, args.width, args.height)
    out_path = Path(args.output)

    if args.normalize:
        raw_actions: Dict[str, List[Image.Image]] = {}
        labels: Dict[str, str] = {}
        fps_map: Dict[str, int] = {}
        for key, label, path in parsed:
            frs = _extract_frames(path, args.fps)
            raw_actions[key] = frs
            labels[key] = label
            fps_map[key] = args.fps
        norm = normalize_action_sets(raw_actions, canvas_w=cw, canvas_h=ch, margin=args.margin, pixel=args.pixel)
        size, sha = _pack_normalized_actions(out_path, args.name, args.author, norm, fps_map, labels, quality=args.quality, lossless=args.pixel)
        if args.qa:
            qa_path = out_path.with_name(f"{out_path.stem}_qa_preview.png")
            render_qa_contact_sheet(norm, qa_path, labels=labels)
            print(f"QA sheet -> {qa_path}")
        print(f"OK packed (normalized) {len(parsed)} action(s) -> {out_path} ({size:,} B, sha256={sha[:16]}...)")
        return 0

    seen_hashes = set()
    animations: Dict[str, Dict[str, object]] = {}
    entries: List[Tuple[str, bytes]] = []
    qa_frames: Dict[str, List[Image.Image]] = {}
    labels = {}
    total_action_bytes = 0
    first_path = parsed[0][2]

    for key, label, path in parsed:
        ext = path.suffix.lower()
        if ext not in (".webp", ".png"):
            raise ValueError(f"Unsupported action file '{path.name}' (use transparent .webp or .png)")
        raw = path.read_bytes()
        if len(raw) > MAX_SINGLE_ACTION_BYTES:
            raise ValueError(f"Action '{key}' exceeds 12 MB ({len(raw):,} B)")
        if ext == ".webp":
            n_frames, flags = parse_webp_anmf_flags(raw)
            if n_frames >= 2 and any((f & 0x03) != 3 for f in flags):
                comp_frames = _extract_frames(path, args.fps)
                raw = encode_animated_webp_bytes(comp_frames, fps=args.fps, quality=args.quality, lossless=args.pixel)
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
        labels[key] = label
        if args.qa:
            qa_frames[key] = _extract_frames(path, args.fps)

    preview_bytes = _preview_png_from_file(Path(args.preview) if args.preview else first_path)
    size, sha = _write_wpet_archive(out_path, args.name, args.author, entries, animations, preview_bytes)
    if args.qa:
        qa_path = out_path.with_name(f"{out_path.stem}_qa_preview.png")
        render_qa_contact_sheet(qa_frames, qa_path, labels=labels)
        print(f"QA sheet -> {qa_path}")
    print(f"OK packed {len(parsed)} action(s) -> {out_path} ({size:,} B, sha256={sha[:16]}...)")
    return 0


# ── Subcommand 5: check (Full WindowPet Client Parity) ───────────────────────


def cmd_check(args: argparse.Namespace) -> int:
    path = Path(args.input)
    if not path.is_file():
        raise FileNotFoundError(path)
    pkg_size = path.stat().st_size
    if pkg_size > MAX_PACKAGE_BYTES:
        raise ValueError(f"Package exceeds 120 MB ({pkg_size:,} B)")

    warnings: List[str] = []
    if pkg_size > DRAG_DROP_PACKAGE_BYTES:
        warnings.append(f"Package exceeds 96 MB drag-drop cap ({pkg_size / MB:.1f} MB); import via button instead.")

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
        summary: List[str] = []
        subject_heights: Dict[str, float] = {}

        for k, cfg in anims.items():
            video = cfg.get("video")
            if not video:
                raise ValueError(f"Action '{k}' missing 'video'")
            raw = zf.read(prefix + video)
            total_bytes += len(raw)
            if len(raw) > MAX_SINGLE_ACTION_BYTES:
                raise ValueError(f"Action '{k}' exceeds 12 MB ({len(raw):,} B)")
            h = hashlib.sha256(raw).hexdigest()
            if h in seen_hashes:
                raise ValueError(f"Duplicate action media detected on '{k}'")
            seen_hashes.add(h)

            with Image.open(io.BytesIO(raw)) as im:
                w, ht = im.size
                if w > MAX_FRAME_W or ht > MAX_FRAME_H:
                    raise ValueError(f"Action '{k}' dimensions {w}x{ht} exceed WindowPet native limit {MAX_FRAME_W}x{MAX_FRAME_H}")

                n_img_frames = getattr(im, "n_frames", 1)
                frame_hashes = set()
                for fi in range(n_img_frames):
                    im.seek(fi)
                    rgba_f = im.convert("RGBA")
                    arr = np.asarray(rgba_f, dtype=np.uint8)
                    frame_hashes.add(hashlib.sha256(arr.tobytes()).hexdigest())
                    if fi == 0:
                        trans_frac = float((arr[:, :, 3] < 16).mean())
                        opaque_frac = float((arr[:, :, 3] > 140).mean())
                        if trans_frac < 0.04:
                            raise ValueError(f"Action '{k}' failed alpha check: transparent pixels {trans_frac*100:.1f}% < 4%")
                        if opaque_frac < 0.01:
                            raise ValueError(f"Action '{k}' failed alpha check: visible pixels {opaque_frac*100:.1f}% < 1%")
                        ys, _ = np.where(arr[:, :, 3] > 24)
                        if ys.size > 0:
                            subject_heights[k] = float(ys.max() - ys.min() + 1)

            if video.lower().endswith(".webp"):
                n_frames, flags = parse_webp_anmf_flags(raw)
                if args.public and not (2 <= n_frames <= MAX_FRAMES):
                    raise ValueError(f"Action '{k}' must have 2..{MAX_FRAMES} frames (got {n_frames})")
                bad_flags = [f for f in flags if (f & 0x03) != 3]
                if bad_flags:
                    raise ValueError(f"Action '{k}' has ghosting ANMF flags {set(bad_flags)} (expected 3)")
                if n_frames >= 2 and len(frame_hashes) < 2:
                    raise ValueError(f"Action '{k}' has fewer than 2 distinct frames (WindowPet rejects frozen clips)")
                summary.append(f"{k}({cfg.get('label', k)}:{n_frames}f,{len(frame_hashes)}u,{w}x{ht})")
            else:
                if args.public:
                    raise ValueError(f"Public submission action '{k}' should be animated .webp (got {video})")
                summary.append(f"{k}({cfg.get('label', k)}:png,{w}x{ht})")

        if total_bytes > MAX_TOTAL_ACTION_BYTES:
            raise ValueError(f"Total unpacked actions exceed 108 MB ({total_bytes:,} B)")

        if len(subject_heights) >= 2:
            vals = list(subject_heights.values())
            drift = (max(vals) - min(vals)) / max(1.0, min(vals)) * 100.0
            if drift > 28.0:
                warnings.append(f"Noticeable cross-action height variance ({drift:.1f}%): consider --normalize or slice-sheet.")

        mode = "PUBLIC+PERSONAL" if has_core else "PERSONAL-ONLY"
        print(f"PASS [{mode}] {path.name}: {len(anims)} actions [{', '.join(summary)}], total={total_bytes:,} B, pkg={pkg_size:,} B")
        for w_msg in warnings:
            print(f"WARN: {w_msg}")
    return 0


# ── CLI Entrypoint ───────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description="WindowPet-Skill v2 Open-Source Pet Maker CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # 1. animate-still
    p_anim = sub.add_parser("animate-still", help="Turn 1 image into 3-4 expressive actions (.wpet), smooth or --pixel")
    p_anim.add_argument("--input", required=True, help="Input image (PNG/WebP/JPG)")
    p_anim.add_argument("--output", required=True, help="Output .wpet path")
    p_anim.add_argument("--name", required=True, help="Pet display name")
    p_anim.add_argument("--author", default="DIY Creator", help="Author nickname")
    p_anim.add_argument("--size", type=int, default=360, help="Square canvas size <= 360 (default: 360)")
    p_anim.add_argument("--mode", choices=["auto", "rembg", "chroma", "green", "magenta", "flat", "none"], default="auto")
    p_anim.add_argument("--model", default="bria-rmbg", help="rembg model when complex photo (default: bria-rmbg)")
    p_anim.add_argument("--refine", choices=["auto", "vitmatte", "decontaminate", "none"], default="auto")
    p_anim.add_argument("--no-decontam", action="store_true", help="Disable 32-color palette edge decontamination")
    p_anim.add_argument("--include-wave", action="store_true", help="Also generate 4th 'wave' (打招呼) action")
    p_anim.add_argument("--pixel", action="store_true", help="Crisp integer-grid pixel-art mode")
    p_anim.add_argument("--pixel-grid", type=int, default=48, help="Target pixel sprite height/width (default: 48)")
    p_anim.add_argument("--max-colors", type=int, default=28, help="Palette size in --pixel mode (default: 28)")
    p_anim.add_argument("--quality", type=int, default=86, help="WebP quality (default: 86)")
    p_anim.add_argument("--qa", action="store_true", help="Save dual-backdrop _qa_preview.png")
    p_anim.set_defaults(func=cmd_animate_still)

    # 2. slice-sheet
    p_slice = sub.add_parser("slice-sheet", help="Slice COLSxROWS sheet or 1xN strips into aligned actions / .wpet")
    p_slice.add_argument("--sheet", default="", help="Path to multi-row COLSxROWS sprite sheet")
    p_slice.add_argument("--grid", default="6x3", help="Grid size COLSxROWS (default: 6x3)")
    p_slice.add_argument("--rows", default="idle:待机,click:摸摸头,drag:拎起来", help="Comma-separated key:Label per row")
    p_slice.add_argument("--strip", action="append", help="Single-row strip spec: key:Label=path[:frames] (repeatable)")
    p_slice.add_argument("--cols", type=int, default=0, help="Default frame count for --strip")
    p_slice.add_argument("--segmentation", choices=["auto", "projection", "grid"], default="auto")
    p_slice.add_argument("--chroma", choices=["auto", "green", "magenta", "white", "flat", "none", "rembg"], default="auto")
    p_slice.add_argument("--model", default="bria-rmbg")
    p_slice.add_argument("--no-decontam", action="store_true")
    p_slice.add_argument("--fps", type=int, default=10, help="Animation FPS (default: 10)")
    p_slice.add_argument("--size", type=int, default=360, help="Square canvas size (default: 360)")
    p_slice.add_argument("--width", type=int, default=0, help="Optional canvas width <= 480")
    p_slice.add_argument("--height", type=int, default=0, help="Optional canvas height <= 360")
    p_slice.add_argument("--margin", type=float, default=0.09, help="Outer transparent padding ratio (default: 0.09)")
    p_slice.add_argument("--pixel", action="store_true", help="Preserve crisp nearest-neighbor pixel art")
    p_slice.add_argument("--quality", type=int, default=86)
    p_slice.add_argument("--out-dir", default="", help="Optional output folder for sliced WebP/PNG actions")
    p_slice.add_argument("--pack-output", default="", help="Optional direct .wpet output path")
    p_slice.add_argument("--name", default="", help="Pet display name (for --pack-output)")
    p_slice.add_argument("--author", default="DIY Creator", help="Author nickname")
    p_slice.add_argument("--qa", action="store_true", help="Save dual-backdrop _qa_preview.png")
    p_slice.set_defaults(func=cmd_slice_sheet)

    # 3. key-clip
    p_key = sub.add_parser("key-clip", help="Key a video/GIF/photo/folder into anti-ghosting transparent WebP/PNG")
    p_key.add_argument("--input", required=True)
    p_key.add_argument("--output", required=True)
    p_key.add_argument("--fps", type=int, default=16)
    p_key.add_argument("--size", type=int, default=360)
    p_key.add_argument("--width", type=int, default=0)
    p_key.add_argument("--height", type=int, default=0)
    p_key.add_argument("--margin", type=float, default=0.09)
    p_key.add_argument("--quality", type=int, default=86)
    p_key.add_argument("--mode", choices=["auto", "rembg", "chroma", "green", "magenta", "flat"], default="auto")
    p_key.add_argument("--model", default="bria-rmbg")
    p_key.add_argument("--refine", choices=["auto", "vitmatte", "decontaminate", "none"], default="auto")
    p_key.add_argument("--erode", type=int, default=10)
    p_key.add_argument("--no-decontam", action="store_true")
    p_key.add_argument("--auto-loop", action="store_true", help="Find cleanest seamless loop segment")
    p_key.add_argument("--loop-min", type=int, default=12)
    p_key.add_argument("--loop-max", type=int, default=48)
    p_key.add_argument("--pixel", action="store_true")
    p_key.add_argument("--no-key", action="store_true")
    p_key.add_argument("--qa", action="store_true")
    p_key.set_defaults(func=cmd_key_clip)

    # 4. pack
    p_pack = sub.add_parser("pack", help="Package 1-9 actions into a WindowPet v2 .wpet archive")
    p_pack.add_argument("--name", required=True)
    p_pack.add_argument("--author", default="DIY Creator")
    p_pack.add_argument("--output", required=True)
    p_pack.add_argument("--preview", default="")
    p_pack.add_argument("--action", action="append", required=True)
    p_pack.add_argument("--normalize", action="store_true", help="Unify scale & baseline across all actions")
    p_pack.add_argument("--fps", type=int, default=12)
    p_pack.add_argument("--size", type=int, default=360)
    p_pack.add_argument("--width", type=int, default=0)
    p_pack.add_argument("--height", type=int, default=0)
    p_pack.add_argument("--margin", type=float, default=0.09)
    p_pack.add_argument("--pixel", action="store_true")
    p_pack.add_argument("--quality", type=int, default=86)
    p_pack.add_argument("--allow-duplicate", action="store_true")
    p_pack.add_argument("--qa", action="store_true")
    p_pack.set_defaults(func=cmd_pack)

    # 5. check
    p_check = sub.add_parser("check", help="Validate .wpet with full WindowPet client parity")
    p_check.add_argument("--input", required=True)
    p_check.add_argument("--public", action="store_true", help="Enforce public rules (idle/click/drag + >=2f)")
    p_check.set_defaults(func=cmd_check)

    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
