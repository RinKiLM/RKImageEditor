# RK图像编辑器协作指南

从包含本文件的 Git 根目录开始。应用源码在 `app/`。桌面快捷方式指向已安装的冻结版；修改源码后，用 `tools/dev.py` 复现和验证。

## 查找负责模块

| 问题或功能 | 从哪里查起 |
| --- | --- |
| 启动、导航、设置、任务进度与取消 | `rk_app_entry.py` → `rk_launcher.py` → `rk_studio.py`。页面注册用 `FeatureSpec`；后台任务用 `StudioWindow.start_task`。 |
| 批处理遗漏、输出路径或文件名异常 | `rk_studio.py` 收集选项，`nai_metadata_tool.py` 枚举文件并命名，`rk_pipeline.py` 和 `rk_batch.py` 规划和执行。目录输入保留相对路径，多模型输出先按模型分目录，手动多选平铺。 |
| 超分、对比或 GPU 仪表 | `nai_upscale.py` 启动 `nai_upscale_worker.py`；`rk_catalog.py` 登记模型；`rk_qt_compare.py` 管理同步视图；`rk_monitor.py` 采样。 |
| Qwen 编辑与抠图 | `rk_qwen.py` 绑定 `qwen_workflow_api.json`；预设在 `rk_catalog.py`。排查尺寸时先确认所选输出是生成图还是原图像素加蒙版。 |
| 提示词检查、API 空响应、多模型对比 | `rk_prompts.py` 解析元数据和供应商响应；`rk_prompt_compare.py` 排序标签；`rk_prompt_page.py`、`rk_prompt_compare_widgets.py` 展示结果。 |
| 图生视频、队列或参考素材 | `rk_video_page.py` 分发任务；`rk_wan.py`、`rk_minimax.py` 构建本地图；`rk_minimax_references.py` 管理参考素材；`rk_video_api.py` 提交和恢复云端任务。恢复轮询时复用已有任务 ID。 |

表内模块均在 `app/`。GUI 线程负责读取控件和显示结果；工作线程接收参数快照、上报事件并处理停止信号。Torch、ONNX、媒体编解码沿用外部 worker，ComfyUI 桥接层管理自己启动的服务。扩展接口及返回值示例见 [扩展开发](docs/扩展开发.md)。

## 复现与验证

在项目根目录运行 PowerShell。测试组可单独运行，也可组合。

```powershell
$rkPython = Join-Path $env:USERPROFILE 'ComfyUI-aki-v3/python/python.exe'
& $rkPython -X utf8 tests/run.py batch
& $rkPython -X utf8 tests/run.py prompts video references
& $rkPython -X utf8 tests/run.py
```

- `batch` 用临时 PNG 检查目录结构、重名处理、编号、元数据和多模型输出。超分 worker 使用替身。
- `prompts` 检查 WD 基准、差异标签、自然语言切换与导出。`video` 模拟供应商响应，覆盖提交、轮询、取消、恢复与预览。`references` 验证 MiniMax 参考图编号、音视频绑定和界面。`desktop` 执行整机界面离屏自检。
- 每个进程使用独立的设置、测试密钥目录和结果目录。终端输出 `.local/test-runs/` 下的本次路径，里面有界面截图或测试结果。默认测试离线执行，使用合成素材；验证推理画质需单独运行对应的真实模型。
- 排查实际故障，先记录输入方式、操作选项、预期和实际输出，尽量用一张合成图复现。GUI 错误看应用目录的 `runtime/app.log`。本地服务分别看 `runtime/comfy/service.log`、`runtime/wan/service.log` 和 `runtime/minimax_h3/service.log`。源码与桌面版各自使用所在目录的日志。
- 渠道 Key 由 `rk_secrets.py` 通过 Windows DPAPI 管理。分享错误时保留状态码、模型和堆栈，删去授权头、临时图床直链和私人提示词。在线复现会发送图片或消耗额度时，与任务发起人确认样例和调用范围。

## 多人或多 agent 同时修改

1. 开始时查看 `git status --short --branch`。给每个并行任务划定模块和验收用例。使用独立分支与工作树，例如 `git worktree add ../rk-batch-fix -b fix/batch-paths`。新工作树的本地依赖准备命令见 [README](README.md)。
2. 涉及页面与后端联动时，先约定参数、返回字段及取消行为。`rk_studio.py`、模型目录和发行清单常被多个功能使用，可指定一人整合这些共享文件。
3. 交接时写明复现步骤、涉及文件、实际执行的命令、结果及仍需实机验证的部分。合并后在整合分支跑完整离线测试。工作区中的个人设置、`runtime/`、模型权重、构建缓存和发布 ZIP 都由本机保存，Git 只跟踪协作所需文件。

## Windows 发布

本机工作区已有 PyInstaller。干净环境使用 [开发依赖](requirements-dev.txt) 和 README 中的模型准备步骤。在本机其他工作树中，也可以将本项目的 `.build-libs` 复制到该工作树根目录以复用 PyInstaller。

```powershell
& $rkPython -X utf8 tools/build_release.py --stage-only
```

构建脚本从 `tools/RKImageEditor.spec` 生成目录版程序，按 `tools/distribution-files.txt` 复制公开资源，核对模型 SHA-256，生成文件校验清单，并启动新 EXE 运行离屏自检。`tools/windows-dlls.json` 固定桌面版随附的两个 OpenSSL DLL，准备脚本会将它们存入本工作树的 `.local/windows-runtime/`。构建记录与临时程序在 `.build/windows-*/`。保留 spec 中的 ICU DLL 过滤和外部 worker 启动时的 DLL 搜索路径处理。

新增分发模块或资源时更新发行清单；更换内置权重时同步更新 `tools/model-checksums.json`。升级版本时一起更新窗口标题、`tools/windows-version.txt` 和用户手册。去掉 `--stage-only` 会将新版本 ZIP 写入 `releases/`；已有同名包会被保护。可先解压到新目录试用，再更新桌面安装。现有安装中的 `rk_settings.json`、`rk_presets.json`、`rk_history.json` 及 `runtime/` 属于用户数据。
