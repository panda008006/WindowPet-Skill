---
name: windowpet-pet-maker
description: Official lightweight open-source skill for making multi-action desktop pets (.wpet v2) for WindowPet (https://windowpet.cn/). Automatically routes based on what the AI can do: (1) video/GIF -> chroma/flat key-clip + auto-loop + pack, or (2) 6x3 / 1xN sprite-sheet -> slice-sheet. Default dependencies are Pillow + NumPy only (optional rembg for real-world photo backgrounds).
---

# WindowPet Pet Maker（官方开源桌宠制作技能）

把短视频/GIF、或 `6×3` / `1×N` 精灵表，做成 **零残影、零绿边、大小统一** 的 **[WindowPet](https://windowpet.cn/)** `.wpet` v2 桌宠包（[下载 WindowPet](https://github.com/panda008006/WindowPet/releases)）。

---

## 0. 先看自己有什么能力，直接对号入座（4 类 AI 分流）

| 你的能力 | 怎么走（只走最稳的一条） |
| :--- | :--- |
| **A. 能生成视频，或用户已提供短视频 / GIF** | **路线 1 · 视频抠图打包**：生成 2~4 秒纯绿 `#00FF00`（角色含绿色改用 `#FF00FF`）短视频 → 用 `key-clip --auto-loop` 轻量抠图取无缝循环 → 用 `pack --normalize` 打成 `.wpet` |
| **B. 不能生视频，但能生图 + 有本地终端**（Codex / Claude Code / WorkBuddy / Cursor 等） | **路线 2 · 精灵表切帧打包**：按第 3 节提示词画 `6×3` 网格或 `1×6` 横条（Q 版 / 卡通 / 像素风真动作）→ 用 `slice-sheet` 去底、切帧、统一大小直出 `.wpet` |
| **C. 能生图，但没有电脑终端**（网页版豆包 / ChatGPT / Gemini） | **直接出图，严禁吐命令行**：生成纯绿/品红底 `6×3` 精灵表或 1 张干净全身图，明确告诉用户“尚未写入电脑；单图保存后可直接拖进 WindowPet 静态使用，精灵表交给有终端的 AI 跑 `slice-sheet`” |
| **D. 既不能生视频也不能生图**（纯文字聊天 AI） | **直接给提示词，不装懂**：把第 3 节的「短视频提示词」和「6×3 精灵表提示词」交给用户，让用户去即梦 / 可灵 / 豆包 / Gemini 生成后再回来切帧或直接拖入 |

### 硬禁区（绝不敷衍）
- **禁止**用代码把单张静态图硬拉伸、摇晃、上下弹跳来冒充多动作桌宠；
- **禁止**把高清细长立绘硬压马赛克冒充像素风（`--pixel` 只用于**本来就是像素画**的精灵表/动图，防止缩放发糊）；
- **没有生视频能力时就老实走路线 2（精灵表）或给提示词**，不要硬装会做视频。

---

## 1. 轻量安装（默认仅 2 个包，普通笔记本秒跑）

```powershell
# 默认轻量版（仅 Pillow + NumPy，纯绿/品红/纯白底/透明图与精灵表直接秒抠，0 大模型下载）
pip install -r requirements.txt

# 可选（仅当用户给了复杂实景照片/视频、普通抠图抠不干净时才需要装）
pip install -r requirements-ai.txt
```

> **抠图说明**：纯色底（绿幕 / 品红幕 / 纯白纯灰）默认直接用脚本自带的轻量 YCbCr 抠像 + 边缘去色溢，速度快、零模型依赖，效果足够干净；只有背景杂乱的实拍照片/视频才需要装 `requirements-ai.txt` 调用开源 `rembg`。

---

## 2. 两条路线命令速查（只有 4 个子命令）

### 路线 1：短视频 / GIF 抠图 + 无缝循环 + 打包
```powershell
# 逐个动作抠图（纯绿/品红/纯色底免模型秒抠，--auto-loop 自动挑最顺滑的循环段）
python scripts/pack_wpet.py key-clip --input raw_idle.mp4 --output idle.webp --fps 14 --size 360 --auto-loop --qa
python scripts/pack_wpet.py key-clip --input raw_click.mp4 --output click.webp --fps 14 --size 360 --qa
python scripts/pack_wpet.py key-clip --input raw_drag.mp4 --output drag.webp --fps 14 --size 360 --qa

# 打包 1~9 个动作（加 --normalize 统一大小与脚底基线）
python scripts/pack_wpet.py pack `
  --name "我家橘猫" `
  --author "你的昵称" `
  --output my_cat.wpet `
  --normalize --qa `
  --action "idle:待机=idle.webp" `
  --action "click:摸摸头=click.webp" `
  --action "drag:拎起来=drag.webp"
```

### 路线 2：6×3 主精灵表 / 1×N 横条切帧直出 `.wpet`
```powershell
# 6列×3行整表（支持 projection/DP 自动防切身体，统一跨动作高度）
python scripts/pack_wpet.py slice-sheet `
  --sheet master_6x3.png `
  --grid 6x3 `
  --rows "idle:待机,click:摸摸头,drag:拎起来" `
  --fps 10 `
  --pack-output my_chibi.wpet `
  --name "Q版角色" `
  --author "你的昵称" --qa

# 或分条传入 1×N 横条（支持 1~9 个动作；若原图本身是像素画，加 --pixel 保持锐利）
python scripts/pack_wpet.py slice-sheet `
  --strip "idle:待机=idle_row.png:6" `
  --strip "click:摸摸头=click_row.png:6" `
  --strip "drag:拎起来=drag_row.png:6" `
  --pack-output my_chibi.wpet `
  --name "Q版角色" --qa
```

### 交付前必跑校验（对齐 WindowPet 客户端全部规则）
```powershell
python scripts/pack_wpet.py check --input my_cat.wpet --public
```
- **硬性门槛**：单帧 `≤ 480×360`（推荐默认 `360×360`）；动态 WebP 全画布封装且 `ANMF_flags == [3]`（零残影、零缺块）；每段至少 `2` 个不同帧；透明区 `≥ 4%`、实体区 `≥ 1%`；单动作 `≤ 12 MB`；拖入包建议 `≤ 96 MB`（上限 `120 MB`）。
- 导出后**必须打开 `_qa_preview.png`**（左浅灰棋盘 / 右深灰棋盘）检查无绿边、无破洞、无裁切后再交给用户。

---

## 3. 提示词模板（智能选底色）

**底色选择**：角色本身带**绿/青/薄荷色** ➔ 用 **纯品红 `#FF00FF`**；带**粉/紫/红色**或日常猫狗/白毛 ➔ 用 **纯绿 `#00FF00`**。严禁渐变、阴影、格子纸或文字。

### 模板 A：短视频 3 动作（给能生视频的 AI / 即梦 / 可灵）
```text
固定机位，角色居中且全身完整入镜，四周留 18% 空白边距，纯平纯绿背景 #00FF00（角色有绿色则改用纯品红 #FF00FF），无阴影无文字。
分别生成 2~4 秒循环短片：
- idle（待机）：自然眨眼、轻呼吸、尾巴轻晃，首尾动作衔接。
- click（摸摸头）：开心挥爪/摇尾巴/点头互动。
- drag（拎起来）：被轻轻拎在半空晃脚扑腾。
```

### 模板 B：6×3 主精灵图（给能生图的 AI，适合 Q 版 / 卡通 / 像素风）
```text
为这个角色生成一张严格的 6 列 × 3 行（共 18 格）桌面宠物动作精灵表：
- 第 1 行（idle 待机）：眨眼、呼吸、轻微摇晃，首尾一致，6 帧连贯。
- 第 2 行（click 摸摸头）：开心蹦跳/挥手/笑脸，6 帧连贯（预备→起跳→最高点→下落→缓冲→回正）。
- 第 3 行（drag 拎起来）：被拎在半空悬空晃脚/扑腾，6 帧连贯。
硬要求：所有格子角色身高和画风一致，无网格线、无序号、无地面阴影；背景纯平纯绿 #00FF00（角色有绿色改用纯品红 #FF00FF）。
```

### 模板 C：单图兜底（只给静态拖拽/参考底图）
```text
画一张干净的 WindowPet 桌面宠物全身立绘：保持原角色神态与配色，双脚完整，四周留 18% 空白边距，纯透明底（或纯平纯绿 #00FF00，含绿改用 #FF00FF），无地面阴影和文字。
```

---

## 4. 导入 WindowPet 桌面端

交付 `.wpet` 后只需告诉用户：
1. **免审核秒导入**：把 `.wpet` **直接拖到桌面上的 WindowPet 桌宠身上**，或**双击 `.wpet`**（也可以打开工作台 `我的桌宠` → `+ 新建` / `创造角色` → `自己用` → `导入文件` 或 `拼装动作`）。
2. **公开投稿（可选）**：工作台 `创造角色` → `公开投稿`（`逐个上传` 或 `上传 .wpet`），或直接把 `.wpet` 发给朋友拖进软件即用。
