<div align="center">
  <img src="app/assets/logo.png" alt="RKImageEditor Logo" width="112" />
  <h1>RK 图像编辑器 · RKImageEditor</h1>
  <p>面向 NovelAI 与二次元插画工作流的 Windows 本地图像后处理桌面工作台</p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52?logo=qt&logoColor=white" alt="PySide6" />
    <img src="https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white" alt="Windows" />
    <img src="https://img.shields.io/badge/License-MIT-1ed760" alt="MIT License" />
  </p>
</div>

---

## 简介

**RK 图像编辑器（RKImageEditor）** 是一款为 NovelAI / AI 插画与漫画创作者设计的本地桌面工作台，使用 PySide6 构建深色高对比界面，将日常高频的**元数据清洗、多模型超分对比、Qwen 单图编辑抠图、提示词检查/多模型反推对比、创作助手（对话式分镜/单图提示词）、独立按册漫画工坊（多套服装资产 + 静态 Danbooru 词库召回 + 云端/本地无审查混合转译），以及本地/云端图生视频**统一整合在一个轻量、隐私优先的桌面应用中。

> 界面进程与 GPU 推理环境完全分离：GUI 无需安装 PyTorch / ONNX Runtime，推理任务通过独立子进程或本机 ComfyUI 服务按需调度，处理完成自动释放显存。

---

## 界面预览

### 单图编辑工作台
支持滚轮细节缩放、拖拽平移、`Ctrl+V` 剪贴板粘贴图片、可拖拽右侧检查器及底部实时工作栏。

![单图编辑工作台](docs/images/edit-workspace.png)

### 提示词检查与多模型反推对比
支持读取 NovelAI 公开/隐写元数据及 V4 多角色提示词，并以本地 WD Tagger v3 为基准，对比多个视觉 API 模型的标签差异与自然语言描述。

![提示词多模型对比](docs/images/prompt-compare.png)

### 创作助手与漫画分格画布编辑器
支持在空白画布或 16 套标准漫画模板上自由绘制、横/竖刀切、磁吸缩放与多选合并分格，实时叠加 NAI 5×5 坐标锚点（`A1`–`E5`）与阅读流向，支持锁定分格注入或让 AI 先构思分镜再输出标准 JSON 与可拖拽导入 NovelAI 官网的元数据 PNG。

![创作助手与漫画分格画布编辑器](docs/images/comic-layout-studio.png)

### 漫画工坊（按册连续分镜与多后端混合转译）
面向连续剧情漫画的独立三栏工作台：支持按「册（Book）」管理多页与角色多套服装资产、拖入外部旗舰 Skill `.json`/`.png` 分镜卡一键建档、画布点击选格叠加角色锚点、基于内置 10,000+ 静态 Danbooru 标签库按格独立召回与双语搜词，并支持 DeepSeek / OpenRouter / Grok 等云端主力与本地 LM Studio（如 Qwen3.5 无审查模型）单格无缝切换及拒答一键兜底。

![漫画工坊](docs/images/comic-studio.png)

---

## 核心功能

| 模块 | 主要能力 |
| --- | --- |
| **单图编辑（Qwen）** | 对接本机 ComfyUI Qwen 编辑工作流，内置抠图去字、风格化等预设与自定义预设管理；抠图模式可同时输出生成图、原图像素透明版与前景蒙版。 |
| **超分与同步对比** | 基于 Spandrel 支持多款本地超分模型（AnimeSharp / Real-ESRGAN / Alchemy 等）及自定义权重；勾选多模型依次运行并自动打开 1×–64× 同步缩放/平移对比窗。 |
| **批处理与隐私清洗** | 组合执行批量重命名（按日期/文件名排序编号、保留子目录结构）、多模型批量超分与 PNG 元数据清理/声明替换；支持清除 NovelAI Alpha/RGB Stealth 隐藏副本。 |
| **提示词工作台** | 原始记录（公开文本 / Stealth 隐写 / EXIF / V4 角色词）与反推结果严格分离；支持本地 WD SwinV2 v3 CPU 反推、OpenAI / DeepSeek / OpenRouter / Grok 视觉 API 及多模型差异高亮对比。 |
| **创作助手（NAI V5 分镜 & 单图）** | 内置「漫画分镜」「单图构图与姿势」「对白多语翻译」「发布文案」独立模式；集成交互式漫画分格画布编辑器（16 套标准模板、自由绘制/刀切/合并、XY-Cut 阅读排号、标准化 `rk_comic_layout_v1` JSON 与 PNG 蓝图导出）；支持勾选出场角色强制注入外观与 UC、自动生成可直接拖入 NovelAI 官网的多角色元数据 PNG 及槽位坐标编辑器、可折叠思考过程（DeepSeek 思考自动抬升 Token 上限防截断）、示范范例/尾注提醒/续写与 OpenRouter 节点路由；并提供**外部旗舰模型互联**（精简分镜手册、一键「发给外部AI」、裸 JSON / Markdown 粘贴导入及 `.json` 分镜卡直接拖入成图；也可搭配独立开源 Agent Skill [novelai-storyboard-skill](https://github.com/RinKiLM/novelai-storyboard-skill) 使用，将 Agent 生成的分镜 `.json` 直接拖入 RK 微调格子与坐标）。 |
| **漫画工坊（按册编辑）** | 独立于自由聊天的连续漫画生产工作台：按「册（Book）」组织公共画风、全局 UC、场景预设与**角色底卡 + 多套命名服装预设**（可从「创作助手」一键导入角色，也可直接拖入外部旗舰 Skill `.json`/`.png` 分镜卡自动提取角色与服装建档）；翻页可继承上一页末尾场景与服装状态；中栏画布直观点击选格并叠加角色坐标锚点、实时监控 `≤6` 角色槽与整页 Token 安全区；右栏支持逐格点选角色/服装/景别/气泡类型，自动调用内置 `10,861` 词静态 Danbooru 标签库与中英漫画词典做**按格独立召回、同义纠偏与中英查词插入**；支持单格或整页调用 DeepSeek / OpenRouter / Grok / OpenAI 与本地 LM Studio（本地模型自动关闭 thinking 防死循环），云端触发内容审查时自动弹出内联横幅一键切换本地无审查模型重试本格；最终由 Python 确定性拼装并一键导出 verified NovelAI V5 分镜卡 PNG 与标准 JSON。 |
| **图生视频（持续演进中）** | 集成 Wan 2.2 / MiniMax H3 本地生成模板及 Grok / OpenRouter 异步云端视频接口（支持断点续查、静音预览与系统完整播放）。 |
| **性能监控** | 底部内置实时 CPU / GPU 指标胶囊，一键呼出可置顶、可折叠的硬件曲线悬浮窗。 |

---

## 隐私与安全设计

- **原图永不覆盖**：所有输出统一写入独立输出目录，采用独占创建（`xb`）与自动重名后缀避让；配置与历史采用原子写防损坏。
- **元数据与隐写隔离**：图片发往本地 Qwen/视频服务或云端视觉 API 前，均先剥离 EXIF、文本块与 Stealth LSB 隐藏数据。
- **本地加密凭据**：云端 API Key 通过 Windows DPAPI 加密存储于当前用户目录，不写入普通设置文件、任务记录或任何导出 JSON；下载重定向严格隔离同源鉴权头。
- **进程边界可控**：关闭应用仅终止本编辑器自行拉起的服务进程，不干扰用户手动运行的主 ComfyUI 实例。

---

## 快速开始

### 1. 环境要求
- Windows 10 / 11，Python 3.10+
- 界面依赖：`PySide6`、`Pillow`、`numpy`（参见 [requirements-dev.txt](requirements-dev.txt)）
- 可选推理环境：
  - 超分：包含 `torch` 与 `spandrel` 的 Python 环境（可直接复用已有 ComfyUI 整合包 Python）
  - 本地反推：`onnxruntime` + WD SwinV2 Tagger v3 模型文件
  - 单图编辑 / 本地视频：本机 ComfyUI 目录及对应权重

### 2. 安装与启动（源码运行）

```powershell
# 克隆仓库
git clone https://github.com/RinKiLM/RKImageEditor.git
cd RKImageEditor

# 安装基础开发依赖（或直接复用已有 ComfyUI Python 环境）
python -m pip install -r requirements-dev.txt

# 启动桌面工作台
python -X utf8 tools/dev.py
```

### 3. 运行离线回归测试

所有核心逻辑和桌面离屏界面均配备离线合成测试（不消耗 API 额度，不修改个人配置）：

```powershell
python -X utf8 tests/run.py
# 或按模块单独运行：
python -X utf8 tests/run.py batch chat comic_book comic_layout prompts video references desktop
```

### 4. Windows 打包构建（可选）

使用 PyInstaller 目录模式构建独立桌面版，自动校验分发清单并运行新 EXE 离屏自检：

```powershell
python -X utf8 tools/build_release.py --stage-only
```

---

## 项目结构

```text
RKImageEditor/
├── app/                 # 核心源码、SVG 图标资源、工作流模板与模型目录
│   ├── rk_studio.py     # 主窗口 Shell、功能注册表与任务生命周期
│   ├── rk_qt_widgets.py # Design System、交互式画布、动画控件与浮层提示
│   ├── rk_studio_pages.py / rk_prompt_page.py / rk_chat_page.py / rk_comic_page.py / rk_video_page.py
│   ├── rk_chat.py / rk_comic_book.py / rk_danbooru_dict.py / rk_comic_layout.py / rk_comic_layout_widgets.py / rk_nai_card.py
│   ├── nai_metadata_tool.py / rk_pipeline.py / rk_batch.py / nai_upscale.py
│   ├── rk_qwen.py / rk_prompts.py / rk_prompt_compare.py
│   └── rk_wan.py / rk_minimax.py / rk_video_api.py
├── tests/               # 8 组独立进程离线回归测试（含离屏 UI 自检）
├── tools/               # 开发入口、本地依赖准备与 Windows 发布打包脚本
└── docs/                # 功能使用手册、扩展开发指南与预览截图
```

更多文档：
- [完整使用说明](docs/RK使用说明.md)
- [NAI V5 旗舰模型分镜手册（Gem / Project 精简知识卡）](docs/NAI_V5_旗舰模型分镜手册.md)
- [novelai-storyboard-skill（配套独立 Agent Skill 仓库：对话直出可拖入 NovelAI / RK 的分镜卡）](https://github.com/RinKiLM/novelai-storyboard-skill)
- [提示词工具说明](docs/提示词工具说明.md)
- [图生视频说明](docs/图生视频说明.md)
- [MiniMax H3 使用说明](docs/MiniMax_H3使用说明.md)
- [扩展开发文档](docs/扩展开发.md)

---

## 开发进度 · Roadmap

- [x] NovelAI PNG 公开/隐写元数据读取、清洗与批量重命名
- [x] 多模型本地超分与 1×–64× 同步细节对比窗
- [x] Qwen 单图编辑、抠图透明提取与预设系统
- [x] 本地 WD Tagger + 多视觉 API 提示词对比工作台
- [x] 创作助手：漫画分格画布编辑器、单图构图预设、角色预设注入与 NovelAI V5 可拖拽元数据导入图
- [x] 暗黑桌面 Design System 重构与交互式画布升级
- [x] 独立漫画工坊：按册编辑、角色多套服装资产、外部 Skill 卡导入建档、静态 Danbooru 词库召回与云端/本地无审查混合转译
- [ ] **进行中**：漫画工坊进阶演进（成品图连页阅览、本地视觉姿势参考反推）与图生视频工作流深化

---

## 开源协议

本项目源码基于 [MIT License](LICENSE) 开源。捆绑或引用的第三方依赖（如 PySide6 / Qt、模型权重与 ComfyUI 节点）各自遵循其原始许可协议。
