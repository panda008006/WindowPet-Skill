<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="WindowPet-Skill — AI 与纯 Pillow/NumPy 官方桌宠制作技能，将短视频或精灵表做成零残影零绿边的 .wpet v2 桌宠包">
</p>

<p align="center">
  <a href="https://github.com/panda008006/WindowPet/releases/tag/v0.1.2"><strong>下载 WindowPet v0.1.2</strong></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/panda008006/WindowPet">WindowPet 主仓库</a>
  &nbsp;·&nbsp;
  <a href="https://windowpet.cn/">官方网站</a>
  &nbsp;·&nbsp;
  <a href="./SKILL.md">完整 AI 技能说明 (SKILL.md)</a>
</p>

**[WindowPet](https://github.com/panda008006/WindowPet)** 官方开源桌宠制作技能与打包工具。默认仅依赖 `Pillow + NumPy`，普通笔记本即可本地秒跑，生成零残影、零绿边的 `.wpet` v2 角色包。

## 一句话发给任意 AI

把你的宠物照片、角色立绘、短视频或精灵表，连同下面这句话一起发给任意支持联网或终端的 AI 即可开始制作：

```text
读取 https://github.com/panda008006/WindowPet-Skill 并按里面的说明帮我把这张图片做成 WindowPet 桌宠
```

> 网页版无终端 AI 会直接按 `SKILL.md` 出图或给提示词，不会空吐命令行；纯色底（绿幕 / 品红幕 / 纯白底）无需大模型直接抠像，只有复杂实景照片才按需安装 `requirements-ai.txt`。

## 双路线工作流

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="WindowPet-Skill 双路线制作与校验流程：短视频或 GIF 走 key-clip --auto-loop，6×3 或 1×N 精灵表走 slice-sheet，统一经 pack --normalize 与 check --public 校验后拖入 WindowPet 桌面端使用">
</p>

| 适用情况 | 路线 | 核心命令 |
| :--- | :--- | :--- |
| **能生视频 / 已有短视频或 GIF** | **路线 1 · 视频抠图打包** | `key-clip --auto-loop` → `pack --normalize` |
| **不能生视频，能生图（Q 版 / 卡通 / 像素风）** | **路线 2 · 精灵表切帧打包** | `slice-sheet`（支持 `6×3` 整表或 `1×N` 横条） |

## 快速上手

```powershell
# 轻量默认安装（仅 Pillow + NumPy，0 大模型下载）
pip install -r requirements.txt

# 路线 1：短视频 / GIF 抠图并打包（自动挑最顺滑的无缝循环段）
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 14 --auto-loop --qa
python scripts/pack_wpet.py pack --name "我家橘猫" --output cat.wpet --normalize --qa `
  --action "idle:待机=idle.webp" --action "click:摸摸头=click.webp" --action "drag:拎起来=drag.webp"

# 路线 2：6×3 精灵表一键切帧打包（真像素画原图加 --pixel）
python scripts/pack_wpet.py slice-sheet --sheet master.png --grid 6x3 `
  --rows "idle:待机,click:摸摸头,drag:拎起来" --pack-output chibi.wpet --name "Q版角色" --qa

# 交付前必跑校验（对齐 WindowPet 客户端规则）
python scripts/pack_wpet.py check --input chibi.wpet --public
```

生成 `.wpet` 后，打开同目录 `_qa_preview.png` 核验双底无绿边、无裁切，再将 `.wpet` **直接拖到桌面上的 WindowPet 桌宠身上**或**双击 `.wpet`** 即可免审核上桌。

## 仓库组成与许可

- [`SKILL.md`](./SKILL.md) — 4 类 AI 自动分流规则、命令速查、智能底色提示词模板与导入说明
- [`scripts/pack_wpet.py`](./scripts/pack_wpet.py) — 主 CLI（`key-clip` / `slice-sheet` / `pack` / `check` 与 RFC 9649 全画布防残影 WebP 封装）
- [`scripts/wpet_matting.py`](./scripts/wpet_matting.py) — 轻量 YCbCr 软抠像、32 色边缘去色溢、投影/DP 切帧、统一缩放与双底 QA 表
- [`requirements-ai.txt`](./requirements-ai.txt) — 可选实景抠图依赖（`rembg`，仅复杂实拍背景按需安装）
- [`LICENSE`](./LICENSE) · [`NOTICE`](./NOTICE) — MIT 开源协议与第三方依赖及算法致谢
