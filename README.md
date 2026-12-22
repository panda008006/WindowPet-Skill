# WindowPet-Skill

**[WindowPet](https://windowpet.cn/)** 官方开源桌宠制作技能与打包工具（[下载桌面端](https://github.com/panda008006/WindowPet/releases)）。

默认仅依赖 `Pillow + NumPy`，普通笔记本秒跑。发素材 + 一句话给任意 AI 即可：

```text
读取 https://github.com/panda008006/WindowPet-Skill 并按里面的说明帮我把这张图片做成 WindowPet 桌宠
```

## 两条路线（按 AI 能力自动选）

| 适用情况 | 路线 | 命令 |
| :--- | :--- | :--- |
| **能生视频 / 已有短视频或 GIF** | **路线 1 · 视频抠图打包** | `key-clip --auto-loop` → `pack --normalize` |
| **不能生视频，能生图（Q 版/卡通/像素风）** | **路线 2 · 精灵表切帧打包** | `slice-sheet`（支持 `6×3` 整表或 `1×N` 横条） |

> 网页版无终端 AI 会直接出图或给提示词，不吐命令行；纯色底（绿幕 / 品红幕 / 纯白底）无需大模型直接抠，只有复杂实景照片才按需装 `requirements-ai.txt`。

## 快速上手

```powershell
# 轻量默认安装（Pillow + NumPy）
pip install -r requirements.txt

# 路线 1：短视频 / GIF 抠图并打包（自动找无缝循环段）
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 14 --auto-loop --qa
python scripts/pack_wpet.py pack --name "我家橘猫" --output cat.wpet --normalize --qa `
  --action "idle:待机=idle.webp" --action "click:摸摸头=click.webp" --action "drag:拎起来=drag.webp"

# 路线 2：6×3 精灵表一键切帧打包（真像素画原图加 --pixel）
python scripts/pack_wpet.py slice-sheet --sheet master.png --grid 6x3 `
  --rows "idle:待机,click:摸摸头,drag:拎起来" --pack-output chibi.wpet --name "Q版角色" --qa

# 交付前必跑校验（对齐 WindowPet 客户端规则）
python scripts/pack_wpet.py check --input chibi.wpet --public
```

- [`SKILL.md`](./SKILL.md) — 4 类 AI 自动分流、命令速查、智能底色提示词模板与导入说明
- [`scripts/pack_wpet.py`](./scripts/pack_wpet.py) — 主 CLI（`key-clip` / `slice-sheet` / `pack` / `check` + RFC 9649 全画布防残影 WebP 封装）
- [`scripts/wpet_matting.py`](./scripts/wpet_matting.py) — 轻量 YCbCr 抠像、边缘去色溢、投影/DP 切帧、统一缩放对齐、自动循环与双底 QA 表
- [`requirements-ai.txt`](./requirements-ai.txt) — 可选实景抠图依赖（`rembg`）
- [`LICENSE`](./LICENSE) · [`NOTICE`](./NOTICE) — MIT 许可与开源致谢
