# WindowPet-Skill

Open-source skill and packaging CLI for creating custom desktop pets for **[WindowPet](https://windowpet.cn/)** ([Download WindowPet](https://github.com/panda008006/WindowPet/releases)).

## Use With Any AI (WorkBuddy / Codex / Claude Code / Cursor / DeepSeek / Doubao / Gemini)

Send your pet photo together with this single sentence:

```text
读取 https://github.com/panda008006/WindowPet-Skill 并按里面的说明帮我把这张图片做成 WindowPet 桌宠
```

## Files

- [`SKILL.md`](./SKILL.md) — Complete WindowPet `.wpet` v2 specification, visual framing rules, prompt templates, and import instructions for AI agents.
- [`scripts/pack_wpet.py`](./scripts/pack_wpet.py) — Lightweight Python CLI (`key-clip` green-screen chroma-key to anti-ghosting WebP, `pack` 1–9 actions into `.wpet`, `check` validation).

## Quick CLI Usage

Powered by open-source [`danielgatis/rembg`](https://github.com/danielgatis/rembg) (`bria-rmbg` 1024×1024 + `ViTMatte` + `pymatting` foreground decontamination + auto neutral green-bounce despill):

```bash
pip install -r requirements.txt

# 1. Cut out any pet photo or video clip to centered transparent PNG / anti-ghosting WebP
python scripts/pack_wpet.py key-clip --input my_cat.jpg --output my_cat.png --size 480
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 16 --size 480

# 2. Package 1-9 actions into .wpet
python scripts/pack_wpet.py pack \
  --name "MyCat" \
  --author "YourName" \
  --output "my_cat.wpet" \
  --action "idle:待机=idle.webp" \
  --action "click:摸摸头=click.webp" \
  --action "drag:拎起来=drag.webp"

# 3. Validate before importing into WindowPet
python scripts/pack_wpet.py check --input "my_cat.wpet"
```

## Links

- Official Website: https://windowpet.cn/
- WindowPet Desktop App: https://github.com/panda008006/WindowPet
