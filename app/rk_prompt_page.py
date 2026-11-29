"""Prompt workbench: recovered records stay separate from inferred descriptions."""
import json
import os
from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QTabWidget,
                               QPlainTextEdit, QLineEdit, QComboBox, QDoubleSpinBox,
                               QSpinBox, QCheckBox, QFileDialog, QApplication)
from rk_qt_widgets import DropCanvas, CollapsibleInspector, label, divider, field_block
from rk_studio_pages import button, row, scroll, inspector_shell
from rk_prompts import (DEFAULT_INSTRUCTION, PROVIDERS, TAGGER, inspect_image,
                        run_local, run_api, run_comfy)
from rk_secrets import load_keys, save_key
from rk_paths import BASE
from rk_prompt_compare import run_comparison
from rk_prompt_compare_widgets import PromptCompareSetup, PromptCompareView


class PromptPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.report = None
        self.inference = None
        self.image = ''
        self.pending_inspect = False
        self.keys = load_keys()
        self.session_keys = {}
        self.session_remember = {}
        self.config = owner.settings.get('prompt_tools', {})

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        layout.addWidget(split)

        left = QWidget()
        vl = QVBoxLayout(left)
        self.workspace_layout = vl
        vl.setContentsMargins(0, 0, 8, 0)
        vl.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(4)
        top_bar.addWidget(button('导入图片', owner.choose_image, variant='secondary'))
        top_bar.addWidget(button('导出记录', lambda: self.export(False), variant='ghost'))
        top_bar.addWidget(button('导出反推', lambda: self.export(True), variant='ghost'))
        top_bar.addStretch()
        inspect_btn = button('官方 Inspect ↗',
                             lambda: QDesktopServices.openUrl(QUrl('https://novelai.net/inspect')),
                             variant='ghost')
        inspect_btn.setToolTip('打开 NovelAI 官方 Inspect 网页')
        top_bar.addWidget(inspect_btn)
        vl.addLayout(top_bar)

        self.canvas = DropCanvas()
        self.canvas.setMinimumHeight(130)
        self.canvas.filesDropped.connect(owner.drop_image)
        vl.addWidget(self.canvas, 2)

        self.status = label('导入图片后自动读取元数据；无记录时可运行反推。', 'Muted')
        vl.addWidget(self.status)

        self.tabs = QTabWidget()
        vl.addWidget(self.tabs, 3)

        # Tab 1: Recovered metadata records
        recovered = QWidget()
        rl = QVBoxLayout(recovered)
        rl.setContentsMargins(2, 6, 2, 2)
        rl.setSpacing(8)
        rec_head = QHBoxLayout()
        self.records = QComboBox()
        self.records.currentIndexChanged.connect(self.show_record)
        rec_head.addWidget(self.records, 1)
        rec_head.addWidget(button('复制正向词', lambda: self.copy(self.prompt.toPlainText()), variant='ghost'))
        rec_head.addWidget(button('复制负向词', lambda: self.copy(self.negative.toPlainText()), variant='ghost'))
        rl.addLayout(rec_head)

        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(True)
        self.prompt.setPlaceholderText('原图记录的正向提示词')
        rl.addWidget(self.prompt, 2)
        self.negative = QPlainTextEdit()
        self.negative.setReadOnly(True)
        self.negative.setMaximumHeight(92)
        self.negative.setPlaceholderText('原图记录的负向提示词')
        rl.addWidget(self.negative)
        self.characters = QPlainTextEdit()
        self.characters.setReadOnly(True)
        self.characters.setMaximumHeight(110)
        self.characters.setPlaceholderText('V4 / V4.5 角色提示词、负向词与位置')
        rl.addWidget(self.characters)
        self.tabs.addTab(recovered, '原始记录')

        # Tab 2: Inferred tags & caption
        inferred = QWidget()
        il = QVBoxLayout(inferred)
        il.setContentsMargins(2, 6, 2, 2)
        il.setSpacing(8)
        il.addLayout(row(
            button('复制标签', lambda: self.copy(self.tags.toPlainText()), variant='ghost'),
            button('复制 NAI 格式', lambda: self.copy(self.tags.toPlainText().replace('_', ' ')), variant='ghost'),
            button('复制组合', self.copy_combined, variant='ghost'),
            stretch_end=True,
        ))
        self.tags = QPlainTextEdit()
        self.tags.setPlaceholderText('可编辑的 Danbooru 标签；也可先在这里填写候选标签供 API 整理')
        il.addWidget(self.tags)
        self.caption = QPlainTextEdit()
        self.caption.setPlaceholderText('自然语言描述 / 英文生成提示词')
        il.addWidget(self.caption)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(120)
        il.addWidget(self.detail)
        self.tabs.addTab(inferred, '反推与整理')

        # Tab 3: Raw JSON
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.tabs.addTab(self.raw, '原始数据')

        # Tab 4: Multi-model comparison
        self.compare_view = PromptCompareView(self)
        self.tabs.addTab(self.compare_view, '多模型对比')
        split.addWidget(left)

        # Right inspector controls
        controls = QWidget()
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(14, 14, 14, 14)
        cl.setSpacing(10)
        cl.addWidget(label('反推模式', 'GroupTitle'))
        self.method = QComboBox()
        self.method.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.method.setMinimumContentsLength(8)
        self.method.addItems(['本地 WD 标签反推', '视觉 API / 标签整理', 'ComfyUI 反推工作流', 'WD + 多模型 API 对比'])
        self.method.setCurrentIndex(self.config.get('method', 0))
        cl.addWidget(self.method)

        self.options = QTabWidget()
        cl.addWidget(self.options)

        # Method 0: Local WD Tagger
        local = QWidget()
        ll = QVBoxLayout(local)
        ll.setContentsMargins(2, 8, 2, 2)
        ll.setSpacing(10)
        ll.addWidget(label('WD SwinV2 Tagger v3', 'Section'))
        ll.addWidget(label('直接在本机运行，使用 Danbooru 标签子集。默认 CPU 推理，不占用 Qwen 显存。', 'Muted'))
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.01, 1.0)
        self.threshold.setSingleStep(0.05)
        self.threshold.setValue(self.config.get('threshold', 0.35))
        self.char_threshold = QDoubleSpinBox()
        self.char_threshold.setRange(0.01, 1.0)
        self.char_threshold.setSingleStep(0.05)
        self.char_threshold.setValue(self.config.get('character_threshold', 0.85))
        tpair = QHBoxLayout()
        tpair.setSpacing(10)
        tpair.addWidget(field_block('普通标签阈值', self.threshold), 1)
        tpair.addWidget(field_block('角色标签阈值', self.char_threshold), 1)
        ll.addLayout(tpair)
        state = label('● 本地模型已就绪' if (TAGGER / 'model.onnx').is_file() else '● 模型文件尚未安装', 'Muted')
        ll.addWidget(state)
        ll.addStretch()
        self.options.addTab(local, '本地')

        # Method 1: Vision API
        api = QWidget()
        al = QVBoxLayout(api)
        al.setContentsMargins(2, 8, 2, 2)
        al.setSpacing(9)
        self.provider = QComboBox()
        self.provider.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.provider.setMinimumContentsLength(6)
        self.provider.addItems(list(PROVIDERS))
        self.provider.setCurrentText(self.config.get('provider', 'OpenAI'))
        al.addWidget(field_block('服务商', self.provider))
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText('API 基础地址')
        al.addWidget(field_block('API 地址', self.endpoint))
        self.model = QLineEdit()
        self.model.setPlaceholderText('模型 ID（必须支持图片输入）')
        al.addWidget(field_block('模型 ID', self.model))
        self.protocol = QComboBox()
        self.protocol.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.protocol.setMinimumContentsLength(6)
        self.protocol.addItem('Responses API', 'responses')
        self.protocol.addItem('Chat Completions 兼容', 'chat')
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(512, 32768)
        self.max_tokens.setSingleStep(1024)
        self.max_tokens.setValue(8192)
        apair = QHBoxLayout()
        apair.setSpacing(8)
        apair.addWidget(field_block('协议', self.protocol), 3)
        apair.addWidget(field_block('输出上限', self.max_tokens), 2)
        al.addLayout(apair)

        self.thinking = QCheckBox('DeepSeek 思考模式（低强度）')
        self.thinking.setToolTip('提示词反推默认关闭，占输出额度。其他服务忽略此项。')
        al.addWidget(self.thinking)
        self.router_reasoning = QComboBox()
        self.router_reasoning.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.router_reasoning.setMinimumContentsLength(8)
        for title, value in [('OpenRouter 思考：低（默认）', 'low'), ('OpenRouter 思考：自动', 'auto'),
                             ('OpenRouter 思考：关闭', 'none'), ('OpenRouter 思考：中', 'medium'),
                             ('OpenRouter 思考：高', 'high')]:
            self.router_reasoning.addItem(title, value)
        self.router_reasoning.setToolTip('由具体模型决定支持哪些强度；思考 token 计入输出额度。')
        al.addWidget(self.router_reasoning)
        self.provider_hint = label('', 'Muted')
        al.addWidget(self.provider_hint)

        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('API Key / 或使用环境变量')
        al.addWidget(field_block('API Key', self.key))
        self.remember = QCheckBox('在此 Windows 账户中加密记住 Key')
        al.addWidget(self.remember)
        self.send_image = QCheckBox('发送图片给所选服务（按量计费）')
        self.send_image.setChecked(self.config.get('send_image', True))
        al.addWidget(self.send_image)

        self.instruction = QPlainTextEdit(self.config.get('instruction', DEFAULT_INSTRUCTION))
        self.instruction.setMinimumHeight(130)
        al.addWidget(field_block('反推指令', self.instruction))
        al.addLayout(row(
            button('恢复反推指令', lambda: self.instruction.setPlainText(DEFAULT_INSTRUCTION), variant='ghost'),
            button('忘记此 Key', self.forget_key, variant='ghost'),
            stretch_end=True,
        ))
        al.addWidget(button('将当前 API / 模型加入对比', lambda: self.compare_setup.add_current(), variant='secondary'))
        al.addWidget(label('发送的是去除元数据、最长边 1536 的图片副本。Key 不进入导出文件。', 'Muted'))
        self.options.addTab(api, 'API')

        # Method 2: ComfyUI Workflow
        comfy = QWidget()
        fl = QVBoxLayout(comfy)
        fl.setContentsMargins(2, 8, 2, 2)
        fl.setSpacing(9)
        self.comfy_url = QLineEdit(self.config.get('comfy_url', 'http://127.0.0.1:8188'))
        fl.addWidget(field_block('ComfyUI 服务地址', self.comfy_url))
        self.workflow = QPlainTextEdit(self.config.get('workflow', (BASE / 'prompt_workflows/wd14_api.json').read_text('utf-8')))
        self.workflow.setMinimumHeight(160)
        fl.addWidget(field_block('API 工作流 JSON', self.workflow))
        fl.addWidget(button('导入 API 工作流 JSON', self.import_workflow, variant='ghost'))
        self.output_node = QLineEdit(self.config.get('output_node', '2'))
        self.output_node.setPlaceholderText('节点 ID')
        self.output_type = QComboBox()
        self.output_type.addItem('输出为标签', 'tags')
        self.output_type.addItem('输出为自然语言', 'caption')
        self.output_type.setCurrentIndex(max(0, self.output_type.findData(self.config.get('output_type', 'tags'))))
        cpair = QHBoxLayout()
        cpair.setSpacing(8)
        cpair.addWidget(field_block('输出节点 ID', self.output_node), 1)
        cpair.addWidget(field_block('输出格式', self.output_type), 2)
        fl.addLayout(cpair)
        fl.addWidget(label('LoadImage 的 image 使用 {{image}} 占位；输出节点须返回 tags/text/caption/string。', 'Muted'))
        self.options.addTab(comfy, '工作流')

        self.provider.currentTextChanged.connect(self.provider_changed)
        self.active_provider = ''
        self.profiles = dict(self.config.get('profiles', {}))
        self.provider_changed(self.provider.currentText())

        self.compare_setup = PromptCompareSetup(self)
        self.options.addTab(self.compare_setup, '多模型')
        self.method.currentIndexChanged.connect(self.options.setCurrentIndex)
        self.options.currentChanged.connect(self.method.setCurrentIndex)
        self.options.setCurrentIndex(self.method.currentIndex())
        self.method.currentIndexChanged.connect(self.adjust_preview)
        self.tabs.currentChanged.connect(self.adjust_preview)
        self.adjust_preview()
        cl.addStretch()

        self.action = button('运行反推 / 整理', self.run, primary=True)
        owner.run_buttons.append(self.action)
        self.reread = button('重新读取元数据', self.read_metadata, variant='secondary')
        owner.run_buttons.append(self.reread)
        shell = inspector_shell(controls, self.action, self.reread)
        self.inspector = CollapsibleInspector(shell, '提示词工具', True, open_width=384)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([810, 384])

    def profile(self):
        return {
            'url': self.endpoint.text().strip(),
            'model': self.model.text().strip(),
            'protocol': self.protocol.currentData(),
            'max_output_tokens': self.max_tokens.value(),
            'deepseek_thinking': self.thinking.isChecked(),
            'openrouter_reasoning': self.router_reasoning.currentData(),
        }

    def adjust_preview(self, *args):
        compare = self.method.currentIndex() == 3 or self.tabs.currentWidget() is self.compare_view
        self.canvas.setMinimumHeight(80 if compare else 130)
        self.workspace_layout.setStretchFactor(self.canvas, 1 if compare else 2)
        self.workspace_layout.setStretchFactor(self.tabs, 6 if compare else 3)

    def provider_changed(self, name):
        if self.active_provider:
            self.profiles[self.active_provider] = self.profile()
            self.session_keys[self.active_provider] = self.key.text()
            self.session_remember[self.active_provider] = self.remember.isChecked()
        self.active_provider = name
        self.keys = load_keys()
        value = {**PROVIDERS[name], **self.profiles.get(name, {})}
        self.endpoint.setText(value['url'])
        self.model.setText(value['model'])
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(value['protocol'])))
        self.max_tokens.setValue(int(value.get('max_output_tokens', 8192)))
        self.thinking.setChecked(bool(value.get('deepseek_thinking', False)))
        self.thinking.setVisible(name == 'DeepSeek')
        self.router_reasoning.setVisible(name == 'OpenRouter')
        self.router_reasoning.setCurrentIndex(max(0, self.router_reasoning.findData(value.get('openrouter_reasoning', 'low'))))
        hints = {
            'OpenRouter': '使用 OpenRouter Key；模型 ID 须含厂商前缀，例如 openai/gpt-6-astra。',
            'Grok（xAI）': '默认连接 xAI 官方视觉 API，使用 xAI Key。若来自其他服务可修改地址和模型 ID。',
        }
        self.provider_hint.setText(hints.get(name, ''))
        self.provider_hint.setVisible(name in hints)
        self.key.setText(self.session_keys.get(name, self.keys.get(name, '')))
        self.remember.setChecked(self.session_remember.get(name, name in self.keys))

    def forget_key(self):
        try:
            save_key(self.provider.currentText(), '')
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self.keys.pop(self.provider.currentText(), None)
        self.session_keys.pop(self.provider.currentText(), None)
        self.session_remember[self.provider.currentText()] = False
        self.key.clear()
        self.remember.setChecked(False)
        self.owner.notice('已清除保存的 Key。')

    def settings(self):
        self.profiles[self.provider.currentText()] = self.profile()
        return {
            'method': self.method.currentIndex(),
            'threshold': self.threshold.value(),
            'character_threshold': self.char_threshold.value(),
            'provider': self.provider.currentText(),
            'profiles': self.profiles,
            'instruction': self.instruction.toPlainText(),
            'send_image': self.send_image.isChecked(),
            'compare_targets': self.compare_setup.settings(),
            'compare_send_image': self.compare_setup.send_image.isChecked(),
            'comfy_url': self.comfy_url.text(),
            'workflow': self.workflow.toPlainText(),
            'output_node': self.output_node.text(),
            'output_type': self.output_type.currentData(),
        }

    def set_image(self, path, auto_read=True):
        self.canvas.set_image(path)
        self.image = str(path)
        self.report = None
        self.inference = None
        self.records.clear()
        for widget in (self.prompt, self.negative, self.characters, self.tags, self.caption, self.detail, self.raw):
            widget.clear()
        self.compare_view.clear()
        self.tabs.setCurrentIndex(0)
        if not auto_read:
            self.pending_inspect = True
            self.status.setText('图片已更新，切换至提示词页时将自动读取元数据。')
            return
        self.pending_inspect = False
        self.status.setText('图片已切换，正在读取记录…')
        if not self.owner.busy:
            self.read_metadata()
        else:
            self.pending_inspect = True
            self.status.setText('图片已切换，请在当前任务结束后读取元数据。')

    def read_metadata(self):
        if self.owner.busy:
            return
        if not self.image:
            return self.owner.notice('请先导入图片。')
        self.pending_inspect = False
        source = self.image
        self.owner.start_task(
            '读取提示词元数据',
            lambda emit, stop: {'kind': 'prompt_tools', 'source': source, 'report': inspect_image(source)},
            kind='prompts',
        )

    def accept_result(self, result):
        if result['source'] != self.image:
            self.owner.notice('图片已切换，已丢弃上一张图片的提示词结果。')
            return
        data = result['report']
        if data['kind'] == 'prompt_comparison':
            self.compare_view.set_report(data)
            self.raw.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
            self.tabs.setCurrentWidget(self.compare_view)
            count = data['analysis']['successful_api_count']
            failed = sum(m['status'] == 'error' for m in data['models'])
            self.status.setText('WD 基准已生成。对比中的高亮表示模型差异；WD 也可能漏检或误判。')
            self.owner.task_title.setText('对比已停止' if data['stopped'] else '对比结束')
            self.owner.task_text.setText(f'API 成功 {count}/{len(data["models"])} · 失败 {failed} · 已保留完成结果；标签和自然语言可分别查看。')
            return
        if data['kind'] == 'inspect':
            self.report = data
            self.records.blockSignals(True)
            self.records.clear()
            for record in data['records']:
                self.records.addItem(record['origin'] + (' · 有提示词' if record['prompt'] or record['characters'] else ' · 其他信息'))
            self.records.blockSignals(False)
            index = next((i for i, r in enumerate(data['records']) if r['prompt'] or r['characters']), 0)
            self.records.setCurrentIndex(index)
            self.show_record(index)
            self.status.setText(data['notice'] + ' ' + ' '.join(data['warnings']))
            self.tabs.setCurrentIndex(0 if data['has_prompt'] else 1)
        else:
            self.inference = data
            self.tags.setPlainText(', '.join(data['tags']))
            self.caption.setPlainText(data['caption'] or data.get('caption_zh', ''))
            details = {
                '中文描述': data.get('caption_zh', ''),
                '未匹配本地词表的候选标签': data['candidate_tags'],
                '角色': data['characters'],
                '说明': data['notes'],
                '方法': data['method'],
            }
            self.detail.setPlainText(json.dumps(details, ensure_ascii=False, indent=2))
            self.raw.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
            self.status.setText(data['notice'])
            self.tabs.setCurrentIndex(1)
        self.owner.task_title.setText('提示词已更新')
        self.owner.task_text.setText('可查看、复制或导出；原图未修改。')

    def show_record(self, index):
        if not self.report:
            return
        records = self.report['records']
        if not 0 <= index < len(records):
            self.raw.setPlainText(json.dumps(self.report, ensure_ascii=False, indent=2))
            return
        r = records[index]
        self.prompt.setPlainText(r['prompt'])
        self.negative.setPlainText(r['negative_prompt'])
        self.characters.setPlainText('\n\n'.join(
            f'角色 {i + 1}  位置：{json.dumps(ch["centers"], ensure_ascii=False)}\n正向：{ch["prompt"]}\n负向：{ch["negative_prompt"]}'
            for i, ch in enumerate(r['characters'])
        ))
        self.raw.setPlainText(json.dumps(r, ensure_ascii=False, indent=2))

    def run(self):
        if self.owner.busy:
            return
        if not self.image:
            return self.owner.notice('请先导入图片。')
        source = self.image
        method = self.method.currentIndex()
        try:
            if method == 0:
                python = self.owner.preferences.python.text().strip()
                t = self.threshold.value()
                ct = self.char_threshold.value()
                work = lambda emit, stop: run_local(source, python, t, ct, stop, lambda s: emit({'type': 'status', 'text': s}))
            elif method == 1:
                provider = self.provider.currentText()
                opt = {
                    **self.profile(),
                    'provider': provider,
                    'instruction': self.instruction.toPlainText(),
                    'send_image': self.send_image.isChecked(),
                }
                key = self.key.text().strip() or os.environ.get(PROVIDERS[provider]['env'], '')
                if self.remember.isChecked():
                    save_key(provider, key)
                    self.keys[provider] = key
                elif provider in self.keys:
                    save_key(provider, '')
                    self.keys.pop(provider, None)
                candidates = self.tags.toPlainText() + '\n' + self.caption.toPlainText()
                work = lambda emit, stop: run_api(source, opt, key, candidates, stop)
            elif method == 2:
                graph = json.loads(self.workflow.toPlainText())
                url = self.comfy_url.text().strip()
                node = self.output_node.text().strip()
                kind = self.output_type.currentData()
                work = lambda emit, stop: run_comfy(source, url, graph, node, kind, stop, lambda s: emit({'type': 'status', 'text': s}))
            else:
                jobs = self.compare_setup.jobs()
                python = self.owner.preferences.python.text().strip()
                threshold = self.threshold.value()
                ct = self.char_threshold.value()
                instruction = self.instruction.toPlainText()
                send_image = self.compare_setup.send_image.isChecked()
                work = lambda emit, stop: run_comparison(source, python, jobs, threshold, ct, instruction, send_image, stop, emit)
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self.owner.start_task(
            '提示词反推 / 整理',
            lambda emit, stop: {'kind': 'prompt_tools', 'source': source, 'report': work(emit, stop)},
            kind='prompts',
        )

    def copy(self, text):
        QApplication.clipboard().setText(text)
        self.owner.notice('已复制到剪贴板。')

    def copy_combined(self):
        self.copy(self.tags.toPlainText().replace('_', ' ') + '\n\n' + self.caption.toPlainText())

    def import_workflow(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入 ComfyUI API 工作流', '', 'JSON (*.json)')
        if path:
            try:
                self.workflow.setPlainText(json.dumps(json.loads(Path(path).read_text('utf-8-sig')), ensure_ascii=False, indent=2))
            except Exception as exc:
                self.owner.notice(str(exc), True)

    def export(self, inferred):
        data = dict(self.inference) if inferred and self.inference else self.report if not inferred else None
        if not data:
            return self.owner.notice('请先读取原图记录或运行反推。')
        if inferred:
            data.update(edited_tags=self.tags.toPlainText(), edited_caption=self.caption.toPlainText())
        folder = Path(self.image).parent / 'outputs'
        path, _ = QFileDialog.getSaveFileName(
            self,
            '导出提示词 JSON',
            str(folder / (Path(self.image).stem + ('_推测' if inferred else '_元数据') + '.json')),
            'JSON (*.json)',
        )
        if path:
            try:
                if Path(path).suffix.lower() != '.json':
                    path += '.json'
                if Path(path).resolve() == Path(self.image).resolve():
                    raise ValueError('提示词导出不能覆盖原图。')
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8')
                self.owner.notice('提示词已导出。')
            except Exception as exc:
                self.owner.notice(str(exc), True)
