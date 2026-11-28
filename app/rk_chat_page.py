"""Creative Assistant workspace: NovelAI V5 comic prompting, dialogue localization, and character presets."""
import json
import os
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rk_chat import (
    CHAT_PROVIDERS,
    build_system_prompt,
    check_tags_vocab,
    default_presets,
    delete_session,
    extract_image_context,
    list_sessions,
    load_characters,
    load_presets,
    load_session,
    new_session,
    normalize_character,
    normalize_preset,
    save_characters,
    save_presets,
    save_session,
    session_to_markdown,
    stream_chat,
    to_danbooru_format,
    to_nai_format,
)
from rk_qt_widgets import CollapsibleInspector, MotionButton, divider, field_block, label
from rk_secrets import load_keys, save_key
from rk_studio_pages import button, inspector_shell, row, scroll


class ChatWorker(QThread):
    """Independent background thread so chat/copywriting runs concurrently with GPU/batch tasks."""
    delta = Signal(str, str)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, messages, options, key, system_prompt, stop, parent=None):
        super().__init__(parent)
        self.messages = messages
        self.options = options
        self.key = key
        self.system_prompt = system_prompt
        self.stop = stop

    def run(self):
        try:
            result = stream_chat(
                self.messages,
                self.options,
                self.key,
                system_prompt=self.system_prompt,
                stop=self.stop,
                on_delta=lambda c, r: self.delta.emit(c, r),
            )
            self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class ChatInput(QPlainTextEdit):
    """Multi-line prompt composer supporting Ctrl+Enter to send."""
    send_requested = Signal()

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.send_requested.emit()
            return
        super().keyPressEvent(event)


class CharacterDialog(QDialog):
    """Lightweight editor for a comic character preset (NAI V5 appearance + dialogue persona)."""
    def __init__(self, parent, character=None):
        super().__init__(parent)
        self.setWindowTitle('编辑人物预设' if character else '新增人物预设')
        self.resize(520, 440)
        data = character or {}
        self.character_id = data.get('id', '')

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        self.name = QLineEdit(data.get('name', ''))
        self.name.setPlaceholderText('角色名称，例如：白羽 / Alice')
        layout.addWidget(field_block('角色名称', self.name))

        self.appearance = QPlainTextEdit(data.get('appearance_tags', ''))
        self.appearance.setPlaceholderText(
            'NovelAI V5 固定外观标签（建议空格格式），例如：\n'
            '1girl, silver long hair, red eyes, black hair ribbon, blazer uniform'
        )
        self.appearance.setMinimumHeight(88)
        layout.addWidget(field_block('NAI V5 固定外观标签（写分镜时优先复用，防串色）', self.appearance))

        self.undesired = QLineEdit(data.get('undesired', ''))
        self.undesired.setPlaceholderText('可选：角色专属负面词（UC），例如：blue eyes, short hair')
        layout.addWidget(field_block('角色专属负面词（可选）', self.undesired))

        self.persona = QPlainTextEdit(data.get('persona', ''))
        self.persona.setPlaceholderText(
            '性格、自称、称呼方式、口癖、与其他角色的关系等：\n'
            '写漫画对白与中/英/日翻译时会自动参考，保持台词人设连贯。'
        )
        self.persona.setMinimumHeight(96)
        layout.addWidget(field_block('人设与说话风格（对白 / 翻译参考）', self.persona))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('保存角色')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, 'RK · 请检查', '角色名称不能为空。')
            return
        self.accept()

    def value(self):
        return normalize_character({
            'id': self.character_id,
            'name': self.name.text().strip(),
            'appearance_tags': self.appearance.toPlainText().strip(),
            'undesired': self.undesired.text().strip(),
            'persona': self.persona.toPlainText().strip(),
        })


class MessageCard(QFrame):
    """Single conversation bubble with quick copy, NAI tag tools, edit, regenerate, and delete."""
    def __init__(self, msg, index, callbacks):
        super().__init__()
        self.msg = msg
        self.index = index
        self.callbacks = callbacks
        is_user = msg.get('role') == 'user'
        self.setMinimumWidth(0)
        self.setObjectName('SubCard' if is_user else 'Card')
        self.setStyleSheet(
            'QFrame#SubCard { background: #1a241f; border: 1px solid #26382f; border-radius: 10px; }'
            if is_user else
            'QFrame#Card { background: #181818; border: 1px solid #252525; border-radius: 10px; }'
        )

        vl = QVBoxLayout(self)
        vl.setContentsMargins(14, 10, 14, 12)
        vl.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        role_title = '你' if is_user else ('助手 · ' + (msg.get('model') or 'API'))
        if msg.get('stopped'):
            role_title += '（已停止）'
        self.role_label = QLabel(role_title)
        self.role_label.setStyleSheet(
            'color: #1ed760; font-size: 12px; font-weight: 700;'
            if is_user else
            'color: #ffffff; font-size: 12px; font-weight: 700;'
        )
        head.addWidget(self.role_label)

        if msg.get('image_name'):
            img_tag = QLabel('附带参考图：' + msg['image_name'])
            img_tag.setStyleSheet(
                'background: #24332b; color: #9be8b5; font-size: 11px; padding: 2px 7px; border-radius: 5px;'
            )
            head.addWidget(img_tag)

        head.addStretch()

        def mini_btn(text, cb, tip=''):
            b = MotionButton(text, variant='ghost')
            b.setFixedHeight(26)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(cb)
            return b

        head.addWidget(mini_btn('复制', lambda: callbacks['copy'](self.msg.get('content', '')), '复制全文'))
        if not is_user:
            head.addWidget(mini_btn('NAI', lambda: callbacks['copy_nai'](self.msg.get('content', '')), '复制 NAI 空格格式提示词'))
            head.addWidget(mini_btn('词表', lambda: callbacks['vocab'](self.msg.get('content', '')), '与本地 Danbooru 词表核对'))
            head.addWidget(mini_btn('重生成', lambda: callbacks['regenerate'](self.index), '重新生成本条回复'))
        head.addWidget(mini_btn('编辑', lambda: callbacks['edit'](self.index), '编辑此消息'))
        head.addWidget(mini_btn('删除', lambda: callbacks['delete'](self.index), '删除此消息'))
        vl.addLayout(head)

        self.reason_frame = QFrame()
        self.reason_frame.setStyleSheet('background: #141414; border-left: 2px solid #444444; border-radius: 4px;')
        rl = QVBoxLayout(self.reason_frame)
        rl.setContentsMargins(10, 6, 10, 6)
        rl.setSpacing(4)
        self.reason_head = QLabel('思考过程')
        self.reason_head.setStyleSheet('color: #8f8f8f; font-size: 11px; font-weight: 700;')
        rl.addWidget(self.reason_head)
        self.reason_body = QLabel(msg.get('reasoning', ''))
        self.reason_body.setWordWrap(True)
        self.reason_body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.reason_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reason_body.setStyleSheet('color: #9e9e9e; font-size: 12px;')
        rl.addWidget(self.reason_body)
        self.reason_frame.setVisible(bool(msg.get('reasoning')))
        vl.addWidget(self.reason_frame)

        self.body = QLabel(msg.get('content', ''))
        self.body.setWordWrap(True)
        self.body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.setStyleSheet('color: #eaeaea; font-size: 13px; line-height: 1.5;')
        vl.addWidget(self.body)

    def set_streaming_text(self, content, reasoning=''):
        self.msg['content'] = content
        self.body.setText(content or '正在思考…')
        if reasoning:
            self.msg['reasoning'] = reasoning
            self.reason_body.setText(reasoning)
            self.reason_frame.setVisible(True)


class ChatPage(QWidget):
    """Creative Assistant tab with independent streaming thread, V5 presets, and character cards."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.config = dict(owner.settings.get('chat_tools', {}))
        self.source_image = ''
        self.keys = load_keys()
        self.session_keys = {}
        self.session_remember = {}
        self.active_provider = ''
        self.profiles = dict(self.config.get('profiles', {}))
        self.presets = load_presets()
        self.characters = load_characters()
        self.worker = None
        self.stop_event = threading.Event()
        self.streaming_card = None
        self.streaming_content = ''
        self.streaming_reasoning = ''
        self._syncing_preset = False
        self._syncing_session = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        layout.addWidget(split)

        # ---- Left / Main Chat Workspace ----
        left = QWidget()
        left.setMinimumWidth(0)
        vl = QVBoxLayout(left)
        vl.setContentsMargins(0, 0, 8, 0)
        vl.setSpacing(8)

        # Top Session & Preset Strip (two compact rows so 1100x740 never clips)
        bar1 = QHBoxLayout()
        bar1.setSpacing(6)
        self.session_box = QComboBox()
        self.session_box.setMinimumWidth(0)
        self.session_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.session_box.currentIndexChanged.connect(self._on_session_selected)
        bar1.addWidget(label('会话', 'GroupTitle'))
        bar1.addWidget(self.session_box, 1)
        bar1.addWidget(button('新建', self.create_session, variant='secondary'))
        bar1.addWidget(button('重命名', self.rename_session, variant='ghost'))
        bar1.addWidget(button('删除', self.remove_session, variant='ghost'))
        vl.addLayout(bar1)

        bar2 = QHBoxLayout()
        bar2.setSpacing(6)
        bar2.addWidget(label('模式', 'GroupTitle'))
        self.mode_box = QComboBox()
        self.mode_box.setMinimumWidth(0)
        self.mode_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode_box.currentIndexChanged.connect(self._on_mode_changed)
        bar2.addWidget(self.mode_box, 1)
        vl.addLayout(bar2)

        # Context & Image Bridge Bar
        ctx_card = QFrame()
        ctx_card.setObjectName('Card')
        cl_ctx = QVBoxLayout(ctx_card)
        cl_ctx.setContentsMargins(12, 8, 12, 8)
        cl_ctx.setSpacing(6)
        self.context_status = label('当前未打开参考图 · 可在右侧勾选出场人物预设', 'Muted')
        self.context_status.setWordWrap(True)
        cl_ctx.addWidget(self.context_status)
        ctx_actions = QHBoxLayout()
        ctx_actions.setContentsMargins(0, 0, 0, 0)
        ctx_actions.setSpacing(6)
        self.btn_import_meta = button('带入 NAI 提示词', self.insert_image_metadata, variant='ghost')
        self.btn_import_tags = button('带入反推标签', self.insert_inferred_tags, variant='ghost')
        self.attach_image = QCheckBox('附带当前图（去元数据）')
        self.attach_image.setToolTip('仅在本次发送时附带剥离 EXIF 与隐写元数据的干净副本，发送后自动取消勾选。')
        ctx_actions.addWidget(self.btn_import_meta)
        ctx_actions.addWidget(self.btn_import_tags)
        ctx_actions.addWidget(self.attach_image)
        ctx_actions.addStretch()
        cl_ctx.addLayout(ctx_actions)
        vl.addWidget(ctx_card)

        # Scrollable Message List
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_container = QWidget()
        self.chat_container.setMinimumWidth(0)
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(2, 4, 6, 8)
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch()
        self.chat_scroll.setWidget(self.chat_container)
        vl.addWidget(self.chat_scroll, 1)

        # Bottom Composer Card
        composer = QFrame()
        composer.setObjectName('Card')
        comp_l = QVBoxLayout(composer)
        comp_l.setContentsMargins(12, 10, 12, 10)
        comp_l.setSpacing(8)
        self.composer = ChatInput()
        self.composer.setPlaceholderText(
            '输入漫画分镜想法、姿势描述、需要润色/翻译的对白或文案简介…（Ctrl+Enter 发送）'
        )
        self.composer.setMinimumHeight(76)
        self.composer.setMaximumHeight(150)
        self.composer.send_requested.connect(self.send_message)
        comp_l.addWidget(self.composer)

        send_row = QHBoxLayout()
        send_row.setSpacing(8)
        self.chat_status = label('就绪（独立后台运行，不阻塞超分 / 编辑 / 视频）', 'Muted')
        send_row.addWidget(self.chat_status, 1)
        self.stop_btn = button('停止', self.stop_generation, variant='danger')
        self.stop_btn.setEnabled(False)
        self.send_btn = button('发送', self.send_message, primary=True)
        send_row.addWidget(self.stop_btn)
        send_row.addWidget(self.send_btn)
        comp_l.addLayout(send_row)
        vl.addWidget(composer)
        split.addWidget(left)

        # ---- Right Collapsible Inspector ----
        controls = QWidget()
        ins_l = QVBoxLayout(controls)
        ins_l.setContentsMargins(14, 14, 14, 14)
        ins_l.setSpacing(10)
        ins_l.addWidget(label('创作助手设置', 'Section'))

        self.inspector_tabs = QTabWidget()
        ins_l.addWidget(self.inspector_tabs, 1)

        # Tab 1: Presets & Character Cards
        tab_preset = QWidget()
        pl = QVBoxLayout(tab_preset)
        pl.setContentsMargins(4, 10, 4, 6)
        pl.setSpacing(9)

        self.preset_summary = label('', 'Muted')
        self.preset_summary.setWordWrap(True)
        pl.addWidget(self.preset_summary)

        self.system_prompt = QPlainTextEdit()
        self.system_prompt.setMinimumHeight(145)
        self.system_prompt.setPlaceholderText('系统提示词（支持直接修改并保存，沉淀你的 NAI V5 漫画分镜规则）')
        pl.addWidget(field_block('当前预设系统提示词（可随时编辑迭代）', self.system_prompt))

        pl.addLayout(row(
            button('保存', self.save_current_preset, variant='secondary'),
            button('另存为', self.save_as_new_preset, variant='ghost'),
            button('删除', self.delete_current_preset, variant='ghost'),
        ))
        pl.addLayout(row(
            button('恢复默认', self.restore_default_presets, variant='ghost'),
            button('导入', self.import_presets, variant='ghost'),
            button('导出', self.export_presets, variant='ghost'),
        ))

        pl.addWidget(divider())
        pl.addWidget(label('出场人物预设（勾选后自动注入外观标签与人设）', 'GroupTitle'))
        self.char_list = QListWidget()
        self.char_list.setMinimumHeight(115)
        self.char_list.itemChanged.connect(self._on_character_toggled)
        pl.addWidget(self.char_list)
        pl.addLayout(row(
            button('新增', self.add_character, variant='secondary'),
            button('编辑', self.edit_character, variant='ghost'),
            button('删除', self.delete_character, variant='ghost'),
        ))
        pl.addLayout(row(
            button('导入角色', self.import_characters, variant='ghost'),
            button('导出角色', self.export_characters, variant='ghost'),
            stretch_end=True,
        ))
        pl.addStretch()
        self.inspector_tabs.addTab(tab_preset, '预设/角色')

        # Tab 2: API & Provider
        tab_api = QWidget()
        al = QVBoxLayout(tab_api)
        al.setContentsMargins(4, 10, 4, 6)
        al.setSpacing(9)
        self.provider = QComboBox()
        for name in CHAT_PROVIDERS:
            self.provider.addItem(name)
        default_provider = self.config.get('provider', 'DeepSeek')
        self.provider.setCurrentIndex(max(0, self.provider.findText(default_provider)))
        al.addWidget(field_block('API 渠道（与提示词页共享加密 Key）', self.provider))

        self.provider_hint = label('', 'Muted')
        self.provider_hint.setWordWrap(True)
        al.addWidget(self.provider_hint)

        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText('https://api.deepseek.com 或反代/本机地址')
        al.addWidget(field_block('Base URL（支持官方 / 反代 / 本机服务）', self.endpoint))

        self.model = QLineEdit()
        self.model.setPlaceholderText('例如 deepseek-chat、deepseek/deepseek-chat')
        al.addWidget(field_block('聊天模型 ID（独立于视觉反推模型）', self.model))

        self.protocol = QComboBox()
        self.protocol.addItem('Chat Completions（/chat/completions）', 'chat')
        self.protocol.addItem('Responses（/responses）', 'responses')
        al.addWidget(field_block('接口协议', self.protocol))

        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('留空可读取环境变量；本机地址可留空')
        al.addWidget(field_block('API Key', self.key))

        self.remember = QCheckBox('记住 Key（Windows 加密保存）')
        al.addLayout(row(self.remember, button('清除已保存', self.forget_key, variant='ghost')))

        self.deepseek_thinking = QCheckBox('DeepSeek 思考模式（关闭更快）')
        al.addWidget(self.deepseek_thinking)

        self.router_reasoning = QComboBox()
        for title, value in [('OpenRouter 思考：自动', 'auto'), ('关闭', 'none'),
                             ('低', 'low'), ('中', 'medium'), ('高', 'high')]:
            self.router_reasoning.addItem(title, value)
        al.addWidget(self.router_reasoning)
        al.addStretch()
        self.inspector_tabs.addTab(tab_api, 'API 渠道')

        # Tab 3: Sampling & Export
        tab_param = QWidget()
        sl = QVBoxLayout(tab_param)
        sl.setContentsMargins(4, 10, 4, 6)
        sl.setSpacing(9)

        self.stream_check = QCheckBox('启用流式输出（实时打字机显示）')
        self.stream_check.setChecked(bool(self.config.get('stream', True)))
        sl.addWidget(self.stream_check)

        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.05)
        self.temperature.setValue(float(self.config.get('temperature', 0.7)))

        self.top_p = QDoubleSpinBox()
        self.top_p.setRange(0.05, 1.0)
        self.top_p.setSingleStep(0.05)
        self.top_p.setValue(float(self.config.get('top_p', 0.95)))

        tpair = QHBoxLayout()
        tpair.setSpacing(8)
        tpair.addWidget(field_block('Temperature', self.temperature))
        tpair.addWidget(field_block('Top-P', self.top_p))
        sl.addLayout(tpair)

        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(256, 32768)
        self.max_tokens.setSingleStep(512)
        self.max_tokens.setValue(int(self.config.get('max_output_tokens', 4096)))

        self.max_turns = QSpinBox()
        self.max_turns.setRange(1, 40)
        self.max_turns.setValue(int(self.config.get('max_turns', 12)))

        mpair = QHBoxLayout()
        mpair.setSpacing(8)
        mpair.addWidget(field_block('最大输出 Token', self.max_tokens))
        mpair.addWidget(field_block('携带上下文轮数', self.max_turns))
        sl.addLayout(mpair)

        sl.addWidget(divider())
        sl.addWidget(label('当前会话管理（记录存于 runtime/chat，不含 Key）', 'Muted'))
        sl.addLayout(row(
            button('导出 Markdown', lambda: self.export_session('md'), variant='secondary'),
            button('导出 JSON', lambda: self.export_session('json'), variant='ghost'),
        ))
        sl.addWidget(button('清空当前对话消息', self.clear_current_messages, variant='ghost'))
        sl.addStretch()
        self.inspector_tabs.addTab(tab_param, '参数/导出')

        shell = inspector_shell(controls)
        self.inspector = CollapsibleInspector(shell, '助手配置', True, open_width=384)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([810, 384])

        # Wire provider switching
        self.provider.currentTextChanged.connect(self.provider_changed)
        self.provider_changed(self.provider.currentText())

        # Populate presets, characters, and sessions
        self._refresh_preset_ui(select_id=self.config.get('preset_id', 'nai_v5_comic'))
        self._load_initial_session()
        self._refresh_character_list()
        self._update_context_banner()

    # ---- Provider & Key Management ----
    def profile(self):
        return {
            'url': self.endpoint.text().strip(),
            'model': self.model.text().strip(),
            'protocol': self.protocol.currentData(),
            'deepseek_thinking': self.deepseek_thinking.isChecked(),
            'openrouter_reasoning': self.router_reasoning.currentData(),
        }

    def provider_changed(self, name):
        if not name or name not in CHAT_PROVIDERS:
            return
        if self.active_provider:
            self.profiles[self.active_provider] = self.profile()
            self.session_keys[self.active_provider] = self.key.text()
            self.session_remember[self.active_provider] = self.remember.isChecked()
        self.active_provider = name
        # Reload DPAPI keys so updates made in PromptPage are reflected immediately.
        self.keys = load_keys()
        value = {**CHAT_PROVIDERS[name], **self.profiles.get(name, {})}
        self.endpoint.setText(value['url'])
        self.model.setText(value['model'])
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(value['protocol'])))
        self.deepseek_thinking.setChecked(bool(value.get('deepseek_thinking', False)))
        self.deepseek_thinking.setVisible(name == 'DeepSeek')
        self.router_reasoning.setVisible(name == 'OpenRouter')
        self.router_reasoning.setCurrentIndex(
            max(0, self.router_reasoning.findData(value.get('openrouter_reasoning', 'auto')))
        )
        hints = {
            'DeepSeek': '推荐先用 deepseek-chat；开启思考模式会输出推理过程。',
            'OpenRouter': '填写带厂商前缀的模型 ID，如 deepseek/deepseek-chat。',
            'Grok（xAI）': '默认连接 xAI 官方地址；若走反代可直接修改 Base URL 和协议。',
            '自定义兼容服务': '可填第三方 OpenAI 兼容反代（HTTPS）或本机 Ollama / LM Studio（HTTP）。',
        }
        self.provider_hint.setText(hints.get(name, ''))
        self.provider_hint.setVisible(name in hints)
        self.key.setText(self.session_keys.get(name, self.keys.get(name, '')))
        self.remember.setChecked(self.session_remember.get(name, name in self.keys))

    def forget_key(self):
        name = self.provider.currentText()
        try:
            save_key(name, '')
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self.keys.pop(name, None)
        self.session_keys.pop(name, None)
        self.session_remember[name] = False
        self.key.clear()
        self.remember.setChecked(False)
        self.owner.notice('已清除该渠道保存的 Key。')

    # ---- Settings Snapshot (Never stores keys) ----
    def settings(self):
        if self.active_provider:
            self.profiles[self.active_provider] = self.profile()
        return {
            'provider': self.provider.currentText(),
            'profiles': self.profiles,
            'preset_id': self.current_preset()['id'] if self.presets else 'nai_v5_comic',
            'session_id': self.session['id'] if hasattr(self, 'session') else '',
            'stream': self.stream_check.isChecked(),
            'temperature': self.temperature.value(),
            'top_p': self.top_p.value(),
            'max_output_tokens': self.max_tokens.value(),
            'max_turns': self.max_turns.value(),
        }

    # ---- Presets ----
    def current_preset(self):
        idx = self.mode_box.currentIndex()
        if 0 <= idx < len(self.presets):
            return self.presets[idx]
        return self.presets[0]

    def _refresh_preset_ui(self, select_id=None):
        self._syncing_preset = True
        self.mode_box.clear()
        for preset in self.presets:
            self.mode_box.addItem(preset['name'], preset['id'])
        target = 0
        if select_id:
            found = self.mode_box.findData(select_id)
            if found >= 0:
                target = found
        self.mode_box.setCurrentIndex(target)
        self._syncing_preset = False
        self._apply_preset_fields()

    def _apply_preset_fields(self):
        preset = self.current_preset()
        self.preset_summary.setText(preset.get('summary') or '自定义创作预设')
        self.system_prompt.setPlainText(preset.get('system_prompt', ''))
        self.temperature.setValue(float(preset.get('temperature', 0.7)))
        self.top_p.setValue(float(preset.get('top_p', 0.95)))

    def _on_mode_changed(self, _index):
        if self._syncing_preset or not self.presets:
            return
        self._apply_preset_fields()
        if hasattr(self, 'session'):
            self.session['preset_id'] = self.current_preset()['id']
            save_session(self.session)

    def save_current_preset(self):
        preset = self.current_preset()
        preset['system_prompt'] = self.system_prompt.toPlainText()
        preset['temperature'] = round(self.temperature.value(), 2)
        preset['top_p'] = round(self.top_p.value(), 2)
        self.presets = save_presets(self.presets)
        self.owner.notice('已保存预设：' + preset['name'])

    def save_as_new_preset(self):
        name, ok = QInputDialog.getText(self, '另存为新预设', '输入新预设名称：')
        if not ok or not name.strip():
            return
        new_item = normalize_preset({
            'id': 'custom_' + uuid.uuid4().hex[:8],
            'name': name.strip(),
            'summary': '用户自定义预设',
            'system_prompt': self.system_prompt.toPlainText(),
            'temperature': self.temperature.value(),
            'top_p': self.top_p.value(),
            'builtin': False,
        })
        self.presets.append(new_item)
        self.presets = save_presets(self.presets)
        self._refresh_preset_ui(select_id=new_item['id'])
        self.owner.notice('已新建预设：' + new_item['name'])

    def delete_current_preset(self):
        if len(self.presets) <= 1:
            return self.owner.notice('至少保留一个预设。')
        preset = self.current_preset()
        self.presets = [p for p in self.presets if p['id'] != preset['id']]
        self.presets = save_presets(self.presets)
        self._refresh_preset_ui()
        self.owner.notice('已删除预设：' + preset['name'])

    def restore_default_presets(self):
        customs = [p for p in self.presets if not p.get('builtin')]
        self.presets = save_presets(default_presets() + customs)
        self._refresh_preset_ui(select_id='nai_v5_comic')
        self.owner.notice('已恢复内置 NAI V5 默认预设（保留自定义预设）。')

    def import_presets(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入创作预设', '', 'JSON (*.json)')
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            items = raw if isinstance(raw, list) else [raw]
            imported = [normalize_preset(x) for x in items]
            existing = {p['id']: i for i, p in enumerate(self.presets)}
            for item in imported:
                if item['id'] in existing:
                    self.presets[existing[item['id']]] = item
                else:
                    self.presets.append(item)
            self.presets = save_presets(self.presets)
            self._refresh_preset_ui(select_id=imported[0]['id'])
            self.owner.notice(f'已导入 {len(imported)} 个预设。')
        except Exception as exc:
            self.owner.notice('导入预设失败：' + str(exc), True)

    def export_presets(self):
        path, _ = QFileDialog.getSaveFileName(self, '导出创作预设', 'rk_chat_presets.json', 'JSON (*.json)')
        if path:
            Path(path).write_text(json.dumps(self.presets, ensure_ascii=False, indent=2), encoding='utf-8')
            self.owner.notice('预设已导出。')

    # ---- Lightweight Character Presets ----
    def _refresh_character_list(self):
        self.char_list.blockSignals(True)
        self.char_list.clear()
        active_ids = set(self.session.get('character_ids', [])) if hasattr(self, 'session') else set()
        for ch in self.characters:
            subtitle = ch['appearance_tags'][:34] + ('…' if len(ch['appearance_tags']) > 34 else '')
            text = ch['name'] + (f'  ·  {subtitle}' if subtitle else '')
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, ch['id'])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if ch['id'] in active_ids else Qt.CheckState.Unchecked)
            tip_parts = []
            if ch.get('appearance_tags'):
                tip_parts.append('外观：' + ch['appearance_tags'])
            if ch.get('persona'):
                tip_parts.append('人设：' + ch['persona'])
            item.setToolTip('\n'.join(tip_parts))
            self.char_list.addItem(item)
        self.char_list.blockSignals(False)
        self._update_context_banner()

    def selected_characters(self):
        checked_ids = set()
        for i in range(self.char_list.count()):
            item = self.char_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                checked_ids.add(item.data(Qt.ItemDataRole.UserRole))
        return [c for c in self.characters if c['id'] in checked_ids]

    def _on_character_toggled(self, _item):
        if hasattr(self, 'session'):
            self.session['character_ids'] = [c['id'] for c in self.selected_characters()]
            save_session(self.session)
        self._update_context_banner()

    def add_character(self):
        dlg = CharacterDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            ch = dlg.value()
            self.characters.append(ch)
            self.characters = save_characters(self.characters)
            if hasattr(self, 'session'):
                self.session.setdefault('character_ids', []).append(ch['id'])
                save_session(self.session)
            self._refresh_character_list()
            self.owner.notice('已新增并勾选人物预设：' + ch['name'])

    def edit_character(self):
        row_idx = self.char_list.currentRow()
        if not 0 <= row_idx < len(self.characters):
            return self.owner.notice('请先在列表中选中一个人物预设。')
        dlg = CharacterDialog(self, self.characters[row_idx])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.characters[row_idx] = dlg.value()
            self.characters = save_characters(self.characters)
            self._refresh_character_list()
            self.owner.notice('已更新人物预设：' + self.characters[row_idx]['name'])

    def delete_character(self):
        row_idx = self.char_list.currentRow()
        if not 0 <= row_idx < len(self.characters):
            return self.owner.notice('请先在列表中选中一个人物预设。')
        removed = self.characters.pop(row_idx)
        self.characters = save_characters(self.characters)
        if hasattr(self, 'session'):
            self.session['character_ids'] = [x for x in self.session.get('character_ids', []) if x != removed['id']]
            save_session(self.session)
        self._refresh_character_list()
        self.owner.notice('已删除人物预设：' + removed['name'])

    def import_characters(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入人物预设', '', 'JSON (*.json)')
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            items = raw if isinstance(raw, list) else [raw]
            imported = [normalize_character(x) for x in items]
            existing = {c['id']: i for i, c in enumerate(self.characters)}
            for item in imported:
                if item['id'] in existing:
                    self.characters[existing[item['id']]] = item
                else:
                    self.characters.append(item)
            self.characters = save_characters(self.characters)
            self._refresh_character_list()
            self.owner.notice(f'已导入 {len(imported)} 个人物预设。')
        except Exception as exc:
            self.owner.notice('导入人物预设失败：' + str(exc), True)

    def export_characters(self):
        if not self.characters:
            return self.owner.notice('当前还没有人物预设可导出。')
        path, _ = QFileDialog.getSaveFileName(self, '导出人物预设', 'rk_chat_characters.json', 'JSON (*.json)')
        if path:
            Path(path).write_text(json.dumps(self.characters, ensure_ascii=False, indent=2), encoding='utf-8')
            self.owner.notice('人物预设已导出。')

    # ---- Image Context Bridge ----
    def set_source(self, path):
        self.source_image = str(path or '')
        self._update_context_banner()

    def _update_context_banner(self):
        parts = []
        if self.source_image and Path(self.source_image).is_file():
            parts.append('当前图：' + Path(self.source_image).name)
        else:
            parts.append('未打开参考图')
        chars = self.selected_characters()
        if chars:
            parts.append('出场角色：' + '、'.join(c['name'] for c in chars))
        else:
            parts.append('未勾选出场角色')
        self.context_status.setText('  ·  '.join(parts))

    def _append_composer_block(self, block):
        current = self.composer.toPlainText().strip()
        merged = (current + '\n\n' + block) if current else block
        self.composer.setPlainText(merged)
        self.composer.moveCursor(QTextCursor.MoveOperation.End)
        self.composer.setFocus()

    def insert_image_metadata(self):
        if not self.source_image or not Path(self.source_image).is_file():
            return self.owner.notice('请先在编辑器中导入一张图片。')
        try:
            text = extract_image_context(self.source_image, include_metadata=True)
        except Exception as exc:
            return self.owner.notice('读取图片元数据失败：' + str(exc), True)
        if '原图 Base Prompt' not in text and '原图 Character' not in text:
            return self.owner.notice('当前图片未检测到 NAI 原始提示词，可改用「带入反推标签」。')
        self._append_composer_block(text)
        self.owner.notice('已将当前图的 NAI 提示词带入输入框。')

    def insert_inferred_tags(self):
        prompts_page = getattr(self.owner, 'prompts', None)
        if prompts_page is None:
            return self.owner.notice('未找到提示词页面结果。')
        tags = prompts_page.tags.toPlainText().strip()
        caption = prompts_page.caption.toPlainText().strip()
        if not tags and not caption:
            return self.owner.notice('提示词页暂无反推标签或描述，请先运行一次反推。')
        block = extract_image_context(
            self.source_image,
            inferred_tags=tags,
            inferred_caption=caption,
            include_metadata=False,
        )
        self._append_composer_block(block)
        self.owner.notice('已将反推标签与描述带入输入框。')

    # ---- Sessions ----
    def _load_initial_session(self):
        sessions = list_sessions()
        target_id = self.config.get('session_id', '')
        loaded = None
        if target_id:
            try:
                loaded = load_session(target_id)
            except (FileNotFoundError, ValueError):
                loaded = None
        if loaded is None and sessions:
            try:
                loaded = load_session(sessions[0]['id'])
            except (FileNotFoundError, ValueError):
                loaded = None
        if loaded is None:
            loaded = save_session(new_session(preset_id=self.current_preset()['id']))
        self.session = loaded
        self._refresh_session_box()
        self._sync_preset_from_session()
        self._render_messages()

    def _refresh_session_box(self):
        self._syncing_session = True
        self.session_box.clear()
        sessions = list_sessions()
        if not any(s['id'] == self.session['id'] for s in sessions):
            save_session(self.session)
            sessions = list_sessions()
        for item in sessions:
            label_text = f'{item["title"]} ({item["count"]})'
            self.session_box.addItem(label_text, item['id'])
        idx = self.session_box.findData(self.session['id'])
        self.session_box.setCurrentIndex(max(0, idx))
        self._syncing_session = False

    def _sync_preset_from_session(self):
        pid = self.session.get('preset_id', '')
        idx = self.mode_box.findData(pid)
        if idx >= 0 and idx != self.mode_box.currentIndex():
            self._syncing_preset = True
            self.mode_box.setCurrentIndex(idx)
            self._syncing_preset = False
            self._apply_preset_fields()

    def _on_session_selected(self, index):
        if self._syncing_session or index < 0:
            return
        if self.worker is not None and self.worker.isRunning():
            self.owner.notice('正在生成回复，请先停止后再切换会话。')
            self._refresh_session_box()
            return
        sid = self.session_box.itemData(index)
        if not sid or sid == self.session.get('id'):
            return
        try:
            self.session = load_session(sid)
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self._sync_preset_from_session()
        self._refresh_character_list()
        self._render_messages()

    def create_session(self):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('请先停止当前生成再新建会话。')
        char_ids = [c['id'] for c in self.selected_characters()]
        self.session = save_session(new_session(preset_id=self.current_preset()['id'], character_ids=char_ids))
        self._refresh_session_box()
        self._refresh_character_list()
        self._render_messages()

    def rename_session(self):
        title, ok = QInputDialog.getText(self, '重命名会话', '输入会话名称：', text=self.session.get('title', ''))
        if ok and title.strip():
            self.session['title'] = title.strip()
            self.session = save_session(self.session)
            self._refresh_session_box()

    def remove_session(self):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('请先停止当前生成再删除会话。')
        delete_session(self.session['id'])
        sessions = list_sessions()
        if sessions:
            self.session = load_session(sessions[0]['id'])
        else:
            self.session = save_session(new_session(preset_id=self.current_preset()['id']))
        self._refresh_session_box()
        self._sync_preset_from_session()
        self._refresh_character_list()
        self._render_messages()

    def clear_current_messages(self):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('请先停止当前生成。')
        self.session['messages'] = []
        self.session = save_session(self.session)
        self._refresh_session_box()
        self._render_messages()

    def export_session(self, fmt):
        if not self.session.get('messages'):
            return self.owner.notice('当前会话还没有消息可导出。')
        ext = 'md' if fmt == 'md' else 'json'
        filt = 'Markdown (*.md)' if fmt == 'md' else 'JSON (*.json)'
        default_name = f'{self.session.get("title", "chat")}.{ext}'
        path, _ = QFileDialog.getSaveFileName(self, '导出对话记录', default_name, filt)
        if not path:
            return
        try:
            content = (
                session_to_markdown(self.session)
                if fmt == 'md'
                else json.dumps(self.session, ensure_ascii=False, indent=2)
            )
            Path(path).write_text(content, encoding='utf-8')
            self.owner.notice('对话记录已导出（不含任何 API Key）。')
        except Exception as exc:
            self.owner.notice('导出失败：' + str(exc), True)

    # ---- Message Rendering & Card Actions ----
    def _clear_chat_widgets(self):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _card_callbacks(self):
        return {
            'copy': self._copy_text,
            'copy_nai': self._copy_nai_text,
            'vocab': self._show_vocab_check,
            'edit': self._edit_message,
            'regenerate': self._regenerate_message,
            'delete': self._delete_message,
        }

    def _render_messages(self):
        self._clear_chat_widgets()
        msgs = self.session.get('messages', [])
        if not msgs:
            empty = QFrame()
            empty.setObjectName('Card')
            el = QVBoxLayout(empty)
            el.setContentsMargins(18, 22, 18, 22)
            el.setSpacing(6)
            el.addWidget(label('NovelAI V5 漫画分镜 · 对白翻译 · 发布文案助手', 'Section'))
            tip = label(
                '• 顶部切换模式，右侧可随时修改并保存系统提示词，逐步沉淀你的 NAI V5 漫画分镜经验。\n'
                '• 在右侧「预设与角色」中勾选本场出场角色，会自动把固定外观标签与人设口癖带入对话。\n'
                '• 支持独立后台流式运行：批量超分、Qwen 编辑或图生视频进行时也可以随时在这里构思分镜与写对白。',
                'Muted',
            )
            tip.setWordWrap(True)
            el.addWidget(tip)
            self.chat_layout.insertWidget(0, empty)
            return
        callbacks = self._card_callbacks()
        for idx, msg in enumerate(msgs):
            card = MessageCard(msg, idx, callbacks)
            self.chat_layout.insertWidget(idx, card)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self):
        QTimer.singleShot(0, lambda: self.chat_scroll.verticalScrollBar().setValue(
            self.chat_scroll.verticalScrollBar().maximum()
        ))

    def _copy_text(self, text):
        QApplication.clipboard().setText(text or '')
        self.owner.notice('已复制原文到剪贴板。')

    def _copy_nai_text(self, text):
        formatted = to_nai_format(text)
        if not formatted:
            return self.owner.notice('没有可复制的提示词内容。')
        QApplication.clipboard().setText(formatted)
        self.owner.notice('已复制 NAI 空格格式提示词。')

    def _show_vocab_check(self, text):
        result = check_tags_vocab(text)
        if not result['total']:
            return self.owner.notice('该回复中未检测到可核对的短标签。')
        summary = (
            f'共提取 {result["total"]} 个短标签/短语（对比本地 WD v3 Danbooru 词表子集）：\n\n'
            f'✅ 已收录标准标签（{len(result["matched"])}）：\n'
            + (', '.join(result['matched']) or '无')
            + f'\n\n🟡 词表未收录 / 自然语言或自定义短语（{len(result["unmatched"])}）：\n'
            + (', '.join(result['unmatched']) or '无')
            + '\n\n提示：NovelAI V5 原生支持自然语言与扩展标签，未收录不代表无效；Danbooru 格式可一键复制：'
            + '\n' + to_danbooru_format(text)[:300]
        )
        dlg = QDialog(self)
        dlg.setWindowTitle('Danbooru 词表核对')
        dlg.resize(620, 420)
        dl = QVBoxLayout(dlg)
        view = QPlainTextEdit(summary)
        view.setReadOnly(True)
        dl.addWidget(view)
        btns = QHBoxLayout()
        btns.addWidget(button('复制 NAI 空格格式', lambda: self._copy_nai_text(text), variant='secondary'))
        btns.addWidget(button('复制 Danbooru 下划线', lambda: self._copy_text(to_danbooru_format(text)), variant='ghost'))
        btns.addStretch()
        btns.addWidget(button('关闭', dlg.accept, variant='ghost'))
        dl.addLayout(btns)
        self.owner._track_dialog(dlg)

    def _edit_message(self, index):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('生成进行中，请先停止再编辑消息。')
        msgs = self.session.get('messages', [])
        if not 0 <= index < len(msgs):
            return
        dlg = QDialog(self)
        dlg.setWindowTitle('编辑消息')
        dlg.resize(620, 380)
        dl = QVBoxLayout(dlg)
        editor = QPlainTextEdit(msgs[index].get('content', ''))
        dl.addWidget(editor)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText('保存')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        dl.addWidget(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            msgs[index]['content'] = editor.toPlainText()
            self.session = save_session(self.session)
            self._render_messages()

    def _delete_message(self, index):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('生成进行中，请先停止再删除消息。')
        msgs = self.session.get('messages', [])
        if not 0 <= index < len(msgs):
            return
        msgs.pop(index)
        self.session = save_session(self.session)
        self._refresh_session_box()
        self._render_messages()

    def _regenerate_message(self, index):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('正在生成回复，请稍候或先停止。')
        msgs = self.session.get('messages', [])
        if not 0 <= index < len(msgs):
            return
        # Truncate from this assistant message onward and resend the preceding conversation.
        self.session['messages'] = msgs[:index]
        if not self.session['messages'] or self.session['messages'][-1]['role'] != 'user':
            self.session = save_session(self.session)
            self._render_messages()
            return self.owner.notice('前面没有可重新生成的用户消息。')
        self.session = save_session(self.session)
        self._render_messages()
        self._start_request(attach_image_path='')

    # ---- Sending & Streaming on Independent Background Thread ----
    def send_message(self):
        if self.worker is not None and self.worker.isRunning():
            return
        text = self.composer.toPlainText().strip()
        if not text:
            return self.owner.notice('请先输入内容。')
        attach_path = ''
        if self.attach_image.isChecked():
            if not self.source_image or not Path(self.source_image).is_file():
                return self.owner.notice('已勾选附带当前图，但尚未导入图片。')
            attach_path = self.source_image

        # Auto-title fresh session using the first user prompt.
        if not self.session.get('messages') and self.session.get('title') in ('新创作会话', '未命名会话'):
            snippet = text.splitlines()[0].strip()
            self.session['title'] = snippet[:18] + ('…' if len(snippet) > 18 else '')

        user_msg = {
            'id': 'msg_' + uuid.uuid4().hex[:8],
            'role': 'user',
            'content': text,
            'created_at': time.time(),
        }
        if attach_path:
            user_msg['image_name'] = Path(attach_path).name
        self.session.setdefault('messages', []).append(user_msg)
        self.session = save_session(self.session)
        self.composer.clear()
        if attach_path:
            self.attach_image.setChecked(False)
        self._refresh_session_box()
        self._render_messages()
        self._start_request(attach_image_path=attach_path)

    def _start_request(self, attach_image_path=''):
        provider = self.provider.currentText()
        opt = {
            **self.profile(),
            'provider': provider,
            'stream': self.stream_check.isChecked(),
            'temperature': self.temperature.value(),
            'top_p': self.top_p.value(),
            'max_output_tokens': self.max_tokens.value(),
            'max_turns': self.max_turns.value(),
            'attach_image_path': attach_image_path,
        }
        # Persist or clear DPAPI key if requested, sharing keys with PromptPage.
        self.keys = load_keys()
        key = self.key.text().strip() or os.environ.get(CHAT_PROVIDERS[provider]['env'], '')
        try:
            if self.remember.isChecked():
                save_key(provider, key)
                self.keys[provider] = key
            elif provider in self.keys and not self.key.text().strip():
                pass
            elif not self.remember.isChecked() and provider in self.keys:
                save_key(provider, '')
                self.keys.pop(provider, None)
        except Exception as exc:
            return self.owner.notice(str(exc), True)

        sys_prompt = build_system_prompt(self.system_prompt.toPlainText(), self.selected_characters())
        payload_messages = [
            {'role': m['role'], 'content': m['content']}
            for m in self.session.get('messages', [])
        ]

        # Prepare live streaming placeholder card
        placeholder = {
            'id': 'msg_' + uuid.uuid4().hex[:8],
            'role': 'assistant',
            'content': '正在连接模型…',
            'reasoning': '',
            'model': opt['model'] or provider,
            'created_at': time.time(),
        }
        self.streaming_content = ''
        self.streaming_reasoning = ''
        self.streaming_card = MessageCard(placeholder, len(self.session['messages']), self._card_callbacks())
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self.streaming_card)
        self._scroll_to_bottom()

        self.stop_event.clear()
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.chat_status.setText(f'正在请求 {provider} / {opt["model"] or "未填模型"}…')
        self.owner.save_settings()

        worker = ChatWorker(payload_messages, opt, key, sys_prompt, self.stop_event, self)
        worker.delta.connect(self._on_delta)
        worker.completed.connect(self._on_completed)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(lambda: self._on_worker_finished(worker))
        self.worker = worker
        worker.start()

    def _on_delta(self, content_chunk, reasoning_chunk):
        if content_chunk:
            self.streaming_content += content_chunk
        if reasoning_chunk:
            self.streaming_reasoning += reasoning_chunk
        if self.streaming_card is not None:
            self.streaming_card.set_streaming_text(self.streaming_content, self.streaming_reasoning)
            self._scroll_to_bottom()

    def _on_completed(self, result):
        self.streaming_card = None
        content = result.get('content') or self.streaming_content
        reasoning = result.get('reasoning') or self.streaming_reasoning
        if content.strip() or reasoning.strip():
            msg = {
                'id': 'msg_' + uuid.uuid4().hex[:8],
                'role': 'assistant',
                'content': content,
                'reasoning': reasoning,
                'model': result.get('model') or self.model.text().strip(),
                'stopped': bool(result.get('stopped')),
                'created_at': time.time(),
            }
            self.session.setdefault('messages', []).append(msg)
            self.session = save_session(self.session)
            self._refresh_session_box()
        self._render_messages()
        usage = result.get('usage') or {}
        out_tok = usage.get('output_tokens', usage.get('completion_tokens'))
        suffix = f' · 输出 {out_tok} token' if out_tok is not None else ''
        self.chat_status.setText(('已停止并保留已生成内容' if result.get('stopped') else '回复完成') + suffix)

    def _on_failed(self, error_text):
        self.streaming_card = None
        self._render_messages()
        self.chat_status.setText('请求未完成：' + error_text)
        self.owner.notice(error_text, True)

    def _on_worker_finished(self, worker):
        if self.worker is worker:
            self.worker = None
        worker.deleteLater()
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    def stop_generation(self):
        self.stop_event.set()
        self.chat_status.setText('正在停止流式生成…')

    def shutdown(self):
        """Gracefully stop independent worker before application exit."""
        if self.worker is not None and self.worker.isRunning():
            self.stop_event.set()
            self.worker.wait(3000)
            if self.worker.isRunning():
                self.worker.terminate()
                self.worker.wait(1000)
