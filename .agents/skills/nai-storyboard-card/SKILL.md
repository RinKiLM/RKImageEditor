---
name: nai-storyboard-card
description: Generate RKImageEditor-compatible NovelAI V5 comic storyboard cards and single-image pose cards as validated rk_storyboard_card_v1 JSON files plus ready-to-import NovelAI metadata PNG cards. Use whenever the user asks to create a NovelAI V5 manga/comic storyboard, fanart comic page, panel layout prompt, or single-image NAI prompt card.
---

# NovelAI V5 分镜卡生成与制卡工作流

本技能用于在 Antigravity 中直接产出 **RK 图像编辑器可拖入编辑的 `.json` 分镜卡** 与 **NovelAI 官网可直接拖入的元数据 `.png` 卡**，彻底避免手工复制代码块导致的格式不匹配。

## 执行步骤

1. **先读手册规则**
   - 阅读 [docs/NAI_V5_旗舰模型分镜手册.md](../../../docs/NAI_V5_旗舰模型分镜手册.md)，严格遵循其中的两层提示词结构、`alternate hairstyle` 触发铁律、物理微动作描写、自然日语对白规范及 Token 瘦身要求。
2. **二创角色先联网核实**
   - 若涉及既有作品同人角色，使用联网搜索核实该角色的 **Danbooru 标准角色名标签**、默认发色/瞳色/发型、代表服装与人物性格，保证多格一致性。
   - 原创角色（OC）或保持默认发型时严禁写 `alternate hairstyle`。
3. **确定模式与分格布局**
   - **漫画分镜模式（默认）**：若用户提供了 RK 已锁定分格，严格保持原格数与锚点；否则按剧情张力自主设计分格（可按需使用大小格反差、细长特写条、留白停顿或适度破格大图）。
   - **单图构图模式**（用户明确要求单图/立绘/单镜头）：设置 `"mode": "single"` 且 `"layout": null`，正文中严禁出现 `comic`、`manga`、`multiple panels`、`gutters`、`speech bubble` 等分格词。
4. **写入标准单文件 JSON（`rk_storyboard_card_v1`）**
   - 默认保存到 `.local/storyboard-cards/<简短英文或拼音slug>.json`（位于 `.local/` 下，不污染 Git 工作区；若用户指定路径则按用户路径）。
   - 必须是严格合法的 UTF-8 JSON（无注释、无尾逗号），顶层结构如下：

```json
{
  "schema": "rk_storyboard_card_v1",
  "title": "分镜标题",
  "mode": "comic",
  "layout": {
    "schema": "rk_comic_layout_v1",
    "template_id": "custom",
    "name": "四格节奏（含特写条）",
    "canvas": {
      "width": 832,
      "height": 1216,
      "reading_order": "rtl",
      "bleed": true,
      "margin_px": 0,
      "gutter_px": 14
    },
    "panels": [
      {
        "index": 1,
        "id": "panel_1",
        "rect": {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.28},
        "position_zh": "顶部通栏",
        "position_en": "top wide panel",
        "nai_anchor": "C1",
        "role": "开场定景"
      }
    ]
  },
  "nai": {
    "base_prompt": "full color, color manga page, cel shading, ...",
    "uc": "lowres, bad anatomy, bad hands, extra digits, fused fingers, blurry, white border, thick border, outer margin, page margin, framing, letterboxed, wide gutters, monochrome, greyscale, furigana, ruby text, ふりがな, ルビ, overlapping speech bubbles, watermark, signature",
    "width": 832,
    "height": 1216,
    "steps": 28,
    "scale": 5.5,
    "characters": [
      {
        "label": "Panel 1 right",
        "prompt": "Panel 1 right, 1girl, ...",
        "uc": "",
        "x": 0.75,
        "y": 0.14
      }
    ]
  }
}
```

   - **字段注意**：
     - 漫画模式 `nai.characters` 按**一格一人一框**，`x` / `y` 范围为 `0.05`–`0.95`，对应角色在该格中的实际站位中心。
     - 单图模式将 `"mode"` 设为 `"single"`、`"layout"` 设为 `null`，并确保全局 `uc` 排除 `comic, manga, multiple panels, 4koma, speech bubble`。
5. **调用本地脚本校验并一键制卡**
   - 写完 JSON 后，**必须**立即在项目根目录执行校验与制卡脚本：

```powershell
$rkPython = Join-Path $env:USERPROFILE 'ComfyUI-aki-v3/python/python.exe'
& $rkPython -X utf8 tools/make_nai_card.py ".local/storyboard-cards/<slug>.json"
```

   - 确认命令退出码为 `0`，输出中 `"ok": true` 且 `"verified": true`。若校验报错或 `warnings` 提示缺漏，先修正 JSON 并重新运行直到通过。
6. **交付结果给用户**
   - 简要列出每格剧情节拍与日语对白（无需输出分辨率/Steps/CFG 参数建议）。
   - 同时附上两个可点击文件链接：
     - `.json` 文件：可直接拖入 **RK 图像编辑器 → 创意助手**，在分格画布中微调格子与坐标；
     - `.png` 分镜卡：可直接拖入 **NovelAI 官网** 自动填入 Base Prompt、UC、所有角色框与 Custom 坐标。
