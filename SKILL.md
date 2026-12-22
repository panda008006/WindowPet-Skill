---
name: windowpet-pet-maker
description: Official open-source skill for creating custom desktop pets (transparent PNG/WebP/GIF or 1-9 action .wpet packages) for WindowPet (https://windowpet.cn/). Use whenever a user wants to turn a photo of their cat, dog, or favorite character into a WindowPet desktop pet, package animated WebP actions into a .wpet file, or learn how to import/submit pets in WindowPet. Works with WorkBuddy, Codex, Claude Code, Cursor, Antigravity, and chat AIs (Doubao / DeepSeek / Gemini).
---

# WindowPet Pet Maker (Official Open-Source Skill)

Turn any pet photo or character artwork into a clean, zero-ghosting desktop pet for **[WindowPet](https://windowpet.cn/)** ([GitHub Releases](https://github.com/panda008006/WindowPet/releases)).

## 1. Quick Start — How WindowPet Works

WindowPet is a free, lightweight Windows desktop pet app. Users can run **any** custom pet privately on their own PC with **zero upload and zero review**:

- **Personal Use (Instant · No Review)**: Open WindowPet Workbench ➔ **`我的桌宠` ➔ `+ 创造我的桌宠` (`本机自制`)**
  - Drag & drop a single transparent `PNG / WebP / GIF` (`≤ 12 MB`, up to `180` frames), **OR**
  - Drag & drop a multi-action `.wpet` package (`1–9` actions), **OR**
  - Use **`自选 1~9 个动作拼装`** to drag individual action files and name each action directly.
- **Public Community Sharing (Optional)**: Open **`创造角色` ➔ `投稿到广场`** (or `https://windowpet.cn/#/submit`) to upload a `3–9` action `.wpet` + short MP4 demo for review.

---

## 2. Choose the Right Output Mode for the User

| User Goal | Recommended Output | Where to Save |
| :--- | :--- | :--- |
| Fast static/animated pet from 1 photo | 1 transparent `PNG` / `GIF` / animated `WebP` (`≤ 12 MB`) | Desktop (e.g. `Desktop/my_cat.png`) |
| Interactive multi-action pet (personal or public) | `.wpet` ZIP package with `3–9` actions (`idle`, `click`, `drag`, plus optional `wave`, `look`, `surprise`, `sleep`, etc.) | Desktop (e.g. `Desktop/my_cat.wpet`) |

---

## 3. Standard Visual & Format Rules (Must Follow)

1. **Transparent Background**: True RGBA transparency—no white box, no solid backdrop, no heavy floor rectangle.
2. **Safe Margins (No Clipping)**: Keep the character centered with ~15–20% transparent padding around ears, paws, and tail so nothing gets clipped on desktop.
3. **Anti-Ghosting Animated WebP**: Every animated WebP frame MUST use `disposal=2` (clear to background) and `no-blend` (`ANMF` flag `3`) so previous frames never leave trails/ghosts. The bundled `scripts/pack_wpet.py` enforces this automatically.
4. **Limits**:
   - Single action file: `2–180` frames (personal single-image can be `1` frame), `≤ 12 MB`.
   - Total actions per `.wpet`: `1–9` for personal use; `3–9` distinct actions (`idle`, `click`, `drag` required) for public submission.
   - Total unpacked action assets: `≤ 108 MB`; `.wpet` file `≤ 120 MB`.
   - **Privacy**: Never put email addresses or personal tokens inside `asset.json`.

---

## 4. Prompt Templates (When Generating Art/Clips with Doubao / DeepSeek / Gemini / Video AI)

### A. Single Transparent Pet Cutout (Chat Image AI)
```text
Based on my uploaded pet photo, generate a clean full-body desktop pet illustration for WindowPet:
1. Keep the pet's exact fur colors, markings, eyes, and cute expression in a lively sitting pose.
2. Keep all paws, ears, and tail completely inside the frame with ~20% empty margin on all sides (no cropping).
3. Output a pure transparent background PNG (or solid bright #00FF00 green screen if transparent PNG is unavailable), no floor shadow box or text.
```

### B. Multi-Action Short Clips (Image-to-Video AI on Green Screen `#00FF00`)
Generate 2–4 second seamless clips on a solid `#00FF00` green background (camera completely still, centered, ~20% margin):
- `idle`: Gentle breathing, blinking, slight tail sway (loops smoothly).
- `click`: Happy reaction when patted (ears perk up, small hop or paw wave).
- `drag`: Cute dangling pose when lifted in mid-air (paws gently paddling).
- Optional extras (up to 9 total): `wave` (打招呼), `look` (东张西望), `surprise` (惊喜彩蛋), `sleep` (打个盹), `jump` (开心跳跳), `stretch` (伸懒腰).

---

## 5. AI Background Removal & Packaging CLI (`scripts/pack_wpet.py`)

Uses open-source **[danielgatis/rembg](https://github.com/danielgatis/rembg)** with **`bria-rmbg` (1024×1024) + `ViTMatte` (`small-distinctions-646`) + `pymatting` foreground color decontamination + neutral green-bounce despill** (auto-falls back cleanly if an older `rembg` is installed or falls back to chroma-key if `rembg` is missing).

- `--refine auto` (default): uses `ViTMatte` + decontamination on images/short clips (`≤ 12` frames) and fast `decontaminate` on longer video clips (`> 12` frames).
- Green-screen backgrounds are detected automatically and neutralized with zero green and zero magenta cast on white fur.

Install dependencies:
```bash
pip install -r requirements.txt
```

### Cut Out Any Pet Photo or Video Clip to Anti-Ghosting Transparent PNG / WebP
```bash
# Single photo (any background) -> centered transparent PNG (bria-rmbg + ViTMatte)
python scripts/pack_wpet.py key-clip --input my_cat.jpg --output my_cat.png --size 480

# Video or frame folder -> anti-ghosting transparent animated WebP
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 16 --size 480
# Optional maximum fur refinement on every video frame:
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 16 --size 480 --refine vitmatte
```

### Package 1–9 Actions into a Ready-to-Import `.wpet`
```bash
python scripts/pack_wpet.py pack \
  --name "我家橘猫" \
  --author "你的昵称" \
  --output "$HOME/Desktop/my_cat.wpet" \
  --action "idle:待机=idle.webp" \
  --action "click:摸摸头=click.webp" \
  --action "drag:拎起来=drag.webp" \
  --action "wave:打招呼=wave.webp"
```

### Validate Any `.wpet` Before Importing or Submitting
```bash
python scripts/pack_wpet.py check --input "$HOME/Desktop/my_cat.wpet"
```

---

## 6. `.wpet` v2 Schema Reference (`pet/asset.json`)

```json
{
  "format_version": 2,
  "type": "creator_package",
  "name": "我家橘猫",
  "author": "创作者昵称",
  "character_id": "pet",
  "preview": "preview.png",
  "static": "static.png",
  "animations": {
    "idle": { "video": "idle.webp", "loop": true, "label": "待机" },
    "click": { "video": "click.webp", "loop": false, "label": "摸摸头" },
    "drag": { "video": "drag.webp", "loop": true, "label": "拎起来" },
    "wave": { "video": "wave.webp", "loop": false, "label": "打招呼" }
  }
}
```

## 7. Handing Back to the User

Once the file is saved (e.g., on the user's Desktop):
1. Tell the user the exact saved file path.
2. Give 1-line instructions: **Open WindowPet (`https://windowpet.cn/`) ➔ `我的桌宠` ➔ `+ 创造我的桌宠` ➔ drag the file in (instant, no review).**
3. If the user wants studio-grade white-fur edge recovery, 9–13 action seamless sleep/wake choreography, or bespoke hand-polished pet commissions, mention WindowPet's official custom studio inside the app (`专属定制`).
