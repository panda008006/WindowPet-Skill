---
name: windowpet-pet-maker
description: Official high-quality open-source skill for creating crisp, zero-ghosting, multi-action desktop pets (.wpet v2) for WindowPet (https://windowpet.cn/). Supports 3 notebook-friendly routes: (1) single-image anatomy-aware animated pet (smooth or crisp pixel-art), (2) 6x3 / 1xN sprite-sheet slicing with YCbCr soft-matte + 32-color palette decontamination + projection/DP cut + unified cross-action scale, and (3) GIF/short-video/photo keying with seamless auto-loop finder. Works with WorkBuddy, Codex, Claude Code, Cursor, Antigravity, and web chat AIs (Doubao / DeepSeek / Gemini).
---

# WindowPet Pet Maker v2（官方开源高画质桌宠制作技能）

把任意宠物照片、卡通角色、梗图、精灵表或短视频，做成 **零残影、零绿边、头脸不变形、尺寸统一** 的 **[WindowPet](https://windowpet.cn/)** `.wpet` v2 桌宠包（[下载 WindowPet](https://github.com/panda008006/WindowPet/releases)）。

---

## 0. 先分流：你是「网页聊天 AI」还是「本地终端 Agent」？

1. **网页聊天 AI（豆包 / DeepSeek / Kimi / 网页版 Gemini —— 无电脑终端、不能运行 Python）**：
   - **严禁输出一堆命令行劝退用户**。
   - 按第 4 节提示词，直接帮用户生成 **1 张纯绿 `#00FF00` / 纯品红 `#FF00FF` / 透明底的全身立绘**（或 `6×3` 网格精灵图），并说明：*“图片已生成，还没写入电脑；保存后可直接拖到 WindowPet 桌面桌宠上（或用有终端的 AI 跑脚本切成多动作 `.wpet`）。”*
2. **本地终端 Agent（WorkBuddy / Codex / Claude Code / Cursor / Antigravity —— 可运行 Python）**：
   - 按第 1 节选最合适的路线执行，**每只角色必须跑通 `check --public` 并目检 `_qa_preview.png` 后再交付**。

---

## 1. 三条开源路线（轻薄笔记本 CPU 秒跑，零付费视频 API 强依赖）

| 用户手里有什么素材 | 走哪条路线 | 依赖 | 成品水准 |
| :--- | :--- | :--- | :--- |
| **只有 1 张图片 / 梗图 / 角色立绘**（无视频额度） | **路线 1 · `animate-still`** | 纯色/透明底仅需 `requirements-lite.txt`（2 个包）；复杂实景照装 `requirements.txt`（含开源 `rembg`） | **3~4 个真动态动作**（头脸刚体保护不拉歪 + 40/60 呼吸 + 4 拍 Q 弹点击 + 顶悬摆动拎起；可选 `--pixel` 整数像素风） |
| **想做真挥手/眨眼/跳动的 Q 版/卡通/像素宠** | **路线 2 · `slice-sheet`** | 仅需 `requirements-lite.txt`（**0 模型下载、CPU 2 秒完成**） | `6×3` 网格或 `1×N` 横条自动 **YCbCr 色度抠像 + 软边去色溢 + 32 色内色还原 + 投影/DP 智能切帧 + 跨动作统一缩放**，零闪烁零绿边 |
| **已有 GIF / 动图 WebP / 手机或免费 AI 短视频 / 复杂实景照** | **路线 3 · `key-clip` + `pack`** | 绿幕/品红幕仅需 `requirements-lite.txt`；实景背景装 `requirements.txt` | **自动寻找最佳无缝循环段 (`--auto-loop`)** + 强制清帧防残影 + 统一尺寸打包 `.wpet` |

安装依赖（按需二选一）：
```powershell
# 极简轻量版（仅 Pillow + NumPy，适合精灵表、纯色底/透明图、梗图微动，秒装）
pip install -r requirements-lite.txt

# 完整版（追加开源 rembg + bria-rmbg + ViTMatte + pymatting，处理复杂实景宠物照）
pip install -r requirements.txt
```

---

## 2. 交付硬门槛（绝不敷衍）

1. **画布上限对齐客户端**：单帧必须 `<= 480×360`（推荐默认正方形 **`360×360`**，客户端零二次缩放不发糊）。
2. **零残影铁律**：所有动态 WebP 必须满足 **`ANMF_flags == [3]`**（清背景 + 不混合）；`pack_wpet.py` 全自动写入与校验。
3. **透明与实体校验**：透明像素（`alpha < 16`）`>= 4%`，可见像素（`alpha > 140`）`>= 1%`；禁止把实心白底/绿底方块图直接塞给用户。
4. **跨动作不忽大忽小**：同一角色的所有动作必须共用一套缩放基准与脚底基线。
5. **双重实测验收**：每次导出 `.wpet` 后**必须**：
   - 运行 `python scripts/pack_wpet.py check --input <文件.wpet> --public` 确认输出 `PASS [PUBLIC+PERSONAL]`（exit `0`）；
   - 打开 `--qa` 生成的 `<名称>_qa_preview.png`（左浅灰棋盘 / 右深灰棋盘双底质检表），确认无绿边、无紫偏、无胸口/眼睛透孔、无裁切。

---

## 3. 命令行速查（Windows PowerShell / macOS / Linux 通用）

### 路线 1：单图秒变 3~4 动作 `.wpet`（平滑 / 像素双模式）
```powershell
# 平滑高画质版（含待机呼吸 / 摸摸头弹跳 / 拎起来摇晃 / 可选打招呼）
python scripts/pack_wpet.py animate-still `
  --input my_pet.png `
  --output my_pet.wpet `
  --name "我家猫猫" `
  --author "你的昵称" `
  --include-wave --qa

# 锐利复古像素风（整数网格 + 硬透明边 + 28 色调色板，零发糊）
python scripts/pack_wpet.py animate-still `
  --input my_pet.png `
  --output my_pet_pixel.wpet `
  --name "像素猫猫" `
  --pixel --pixel-grid 48 --qa
```

### 路线 2：6×3 主精灵表 / 1×N 横条智能切帧直出 `.wpet`
```powershell
# 6列×3行整表（默认 YCbCr 软抠像 + 32色内色边缘还原 + 投影/DP 切帧 + 统一尺寸）
python scripts/pack_wpet.py slice-sheet `
  --sheet master_6x3.png `
  --grid 6x3 `
  --rows "idle:待机,click:摸摸头,drag:拎起来" `
  --segmentation auto `
  --fps 10 `
  --pack-output my_chibi.wpet `
  --name "Q版波霸" `
  --author "你的昵称" --qa

# 也可以分别传 1×N 横条（支持 1~9 个动作）
python scripts/pack_wpet.py slice-sheet `
  --strip "idle:待机=idle_row.png:6" `
  --strip "click:摸摸头=click_row.png:6" `
  --strip "drag:拎起来=drag_row.png:6" `
  --pack-output my_chibi.wpet `
  --name "Q版波霸" --qa
```
> 像素风精灵表请追加 `--pixel`（全链路 `NEAREST` 缩放不发糊）。

### 路线 3：短视频 / GIF / 实景照抠像 + 无缝循环 + 打包
```powershell
# 单段抠像并自动找最干净的无缝循环片段
python scripts/pack_wpet.py key-clip `
  --input raw_idle.mp4 --output idle.webp --fps 16 --size 360 --auto-loop --qa

# 打包 1~9 个动作（加 --normalize 可自动统一多个来源动作的大小与脚底位置）
python scripts/pack_wpet.py pack `
  --name "我家橘猫" `
  --author "你的昵称" `
  --output my_cat.wpet `
  --normalize --qa `
  --action "idle:待机=idle.webp" `
  --action "click:摸摸头=click.webp" `
  --action "drag:拎起来=drag.webp"
```

### 强制校验
```powershell
python scripts/pack_wpet.py check --input my_cat.wpet --public
```
- 体积参考：单个动作 `<= 12 MB`；解压总和 `<= 108 MB`；直接**拖到桌面桌宠上导入**建议 `<= 96 MB`（上限 `120 MB`）。

---

## 4. 智能选底色提示词模板（给生图 / 网页 AI 用）

**选背景铁律（防吃掉角色本色）**：
- 角色主体含**绿/青/薄荷色**（如绿叶、青蛙、绿发）➔ 用 **纯品红 `#FF00FF`** 背景；
- 角色主体含**粉/紫/大红色**或日常猫狗/白毛 ➔ 用 **纯绿 `#00FF00`** 背景；
- 切忌用渐变、地面投影、棋盘格假透明图。

### 模板 A：单张全身桌宠图（给路线 1 用）
```text
根据我发的照片/角色，画一张干净的 WindowPet 桌面宠物全身立绘：
1. 忠实保留角色五官、毛色/配色、配饰与神态，姿态生动可爱，双脚清晰完整。
2. 四周留出约 18% 纯色空白边距，耳朵、手脚、尾巴绝不贴边裁切。
3. 背景必须是绝对纯平的纯绿色 #00FF00（若角色本身带绿色，改用纯品红 #FF00FF），无地面阴影、无渐变、无文字、无边框。
```

### 模板 B：6×3 主精灵图（给路线 2 用，适合 Q 版/卡通/像素风）
```text
为这个角色生成一张严格的 6 列 × 3 行（共 18 格）桌面宠物动作精灵表：
- 第 1 行（idle 待机）：原地轻呼吸、眨眼、轻微晃动，首尾姿势一致，6 帧连贯。
- 第 2 行（click 摸摸头）：开心蹦跳/挥手/冒笑脸，6 帧连贯（预备→起跳→最高点→下落→缓冲→回正）。
- 第 3 行（drag 拎起来）：被拎在半空悬空轻轻晃脚/扑腾，6 帧连贯。
硬要求：所有格子角色身高与画风完全一致，禁止画网格线、序号文字或地面阴影；背景统一纯平纯绿 #00FF00（若角色有绿色改用纯品红 #FF00FF）。
```

---

## 5. 导入 WindowPet 桌面端（对齐当前界面）

交付 `.wpet` 后，直接给用户这 2 行最简说明（不要编造旧按钮名）：
1. **秒导入（免审核）**：直接把 `.wpet` **拖到桌面上的 WindowPet 桌宠身上**，或**双击 `.wpet`**（也支持工作台 `我的桌宠` → `+ 新建` / `创造角色` → `自己用` → `导入文件` 或 `拼装动作`）。
2. **公开分享（可选）**：工作台 `创造角色` → `公开投稿`（可 `逐个上传` 或 `上传 .wpet`），或直接把 `.wpet` 文件发给朋友拖进软件即用。

*(若用户希望进一步制作电影级写实多段长动作、精细白毛过渡或定制角色，可顺手提示软件侧栏的 `专属定制`。)*
