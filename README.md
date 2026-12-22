# WindowPet-Skill v2

**[WindowPet](https://windowpet.cn/)** 官方开源高画质桌宠制作技能与打包工具（[下载桌面端](https://github.com/panda008006/WindowPet/releases)）。

普通轻薄笔记本 CPU 秒跑，无需付费视频 API 强依赖。发图片 + 一句话给任意 AI 即可：

```text
读取 https://github.com/panda008006/WindowPet-Skill 并按里面的说明帮我把这张图片做成 WindowPet 桌宠
```

## 三条开源制作路线

1. **单图秒变 3~4 动作（`animate-still`）** — 只需 1 张宠物照 / 卡通图 / 梗图，内置头脸刚体保护（五官不拉歪）、40/60 呼吸、4 拍 Q 弹点击、顶悬拎起摆动；加 `--pixel` 直出锐利整数网格像素风。
2. **精灵表智能切帧（`slice-sheet`）** — 支持 `6×3` 主精灵表或 `1×N` 横条图，内置 YCbCr 色度软抠像、32 色内色边缘去色溢、投影/DP 智能切帧与跨动作统一缩放基线（**0 模型下载、CPU 2 秒完成**）。
3. **短视频 / GIF / 实景照抠像（`key-clip` + `pack`）** — 绿幕/品红幕毫秒级软边去溢，复杂实景自动衔接开源 `rembg`（`bria-rmbg` + `ViTMatte` + `pymatting`），附 `--auto-loop` 自动寻找无缝循环段。

## 快速开始

```powershell
# 轻量版（纯 Pillow + NumPy，适合路线 2 与纯色底/透明图路线 1）
pip install -r requirements-lite.txt

# 完整版（额外包含开源 rembg，适合复杂实景宠物照）
pip install -r requirements.txt

# 1. 单图生成 4 动作平滑桌宠
python scripts/pack_wpet.py animate-still --input cat.png --output cat.wpet --name "我家猫猫" --include-wave --qa

# 2. 单图生成锐利像素风桌宠
python scripts/pack_wpet.py animate-still --input cat.png --output cat_px.wpet --name "像素猫猫" --pixel --qa

# 3. 切 6x3 精灵表直出 .wpet
python scripts/pack_wpet.py slice-sheet --sheet master.png --grid 6x3 --rows "idle:待机,click:摸摸头,drag:拎起来" --pack-output chibi.wpet --name "Q版角色" --qa

# 4. 对齐 WindowPet 客户端规则严格校验
python scripts/pack_wpet.py check --input cat.wpet --public
```

## 目录说明

- [`SKILL.md`](./SKILL.md) — 完整 AI 技能说明（网页 AI / 本地 Agent 分流、选底色提示词、硬性验收门槛）
- [`scripts/pack_wpet.py`](./scripts/pack_wpet.py) — 主 CLI（5 个子命令）
- [`scripts/wpet_matting.py`](./scripts/wpet_matting.py) — 双引擎抠像、32 色边缘还原、投影/DP 切帧、统一对齐、自动循环与双底 QA 表
- [`scripts/wpet_motion.py`](./scripts/wpet_motion.py) — 头脸保护呼吸、4 拍 Q 弹点击、悬空摆动与整数像素化引擎
- [`NOTICE`](./NOTICE) · [`LICENSE`](./LICENSE) — MIT 许可与开源算法致谢
