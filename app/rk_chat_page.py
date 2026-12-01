"""Creative Assistant workspace: NovelAI V5 comic prompting, dialogue localization, and character presets."""
import io
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDrag, QPixmap, QTextCursor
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
    QPushButton,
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
    DEFAULT_V5_EXAMPLE,
    MODEL_SUGGESTIONS,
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
from rk_comic_layout import (
    LAYOUT_MODES,
    build_external_ai_packet,
    build_layout_planning_user_prompt,
    default_layout,
    extract_layout_from_text,
    flagship_handbook_path,
    load_flagship_handbook,
    standardized_export_dict,
)
from rk_comic_layout_widgets import ComicLayoutStudio, LayoutMiniPreview
from rk_nai_card import (
    DEFAULT_UC,
    normalize_recipe,
    parse_external_storyboard_reply,
    parse_nai_recipe,
    render_blueprint_image,
    write_nai_png,
)
from rk_prompts import inspect_image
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


class ExampleDialog(QDialog):
    """Few-Shot example turn editor (SillyTavern-style format demonstration)."""
    def __init__(self, parent, examples=None):
        super().__init__(parent)
        self.setWindowTitle('编辑示范范例（Few-Shot）')
        self.resize(620, 500)
        ex_list = list(examples or [])
        user_text = next((m.get('content', '') for m in ex_list if m.get('role') == 'user'), '')
        asst_text = next((m.get('content', '') for m in ex_list if m.get('role') == 'assistant'), '')

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        tip = label('给模型看 1 组“示例输入 → 期望输出”，能大幅提升格式遵守度与写作稳定性（留空则不注入）。', 'Muted')
        tip.setWordWrap(True)
        layout.addWidget(tip)

        self.ex_user = QPlainTextEdit(user_text)
        self.ex_user.setMinimumHeight(88)
        self.ex_user.setPlaceholderText('示例用户输入（例如一段简短的 2 格漫画分镜想法）')
        layout.addWidget(field_block('示例用户输入（User）', self.ex_user))

        self.ex_asst = QPlainTextEdit(asst_text)
        self.ex_asst.setMinimumHeight(180)
        self.ex_asst.setPlaceholderText('期望助手输出的格式范例（例如 Base Prompt + Character Prompts + UC）')
        layout.addWidget(field_block('期望助手输出（Assistant）', self.ex_asst))

        quick = QHBoxLayout()
        quick.addWidget(button('载入 NAI V5 分镜示范', self._load_v5, variant='secondary'))
        quick.addWidget(button('清空', self._clear, variant='ghost'))
        quick.addStretch()
        layout.addLayout(quick)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText('确定')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)

    def _load_v5(self):
        self.ex_user.setPlainText(DEFAULT_V5_EXAMPLE[0]['content'])
        self.ex_asst.setPlainText(DEFAULT_V5_EXAMPLE[1]['content'])

    def _clear(self):
        self.ex_user.clear()
        self.ex_asst.clear()

    def value(self):
        u = self.ex_user.toPlainText().strip()
        a = self.ex_asst.toPlainText().strip()
        if u and a:
            return [{'role': 'user', 'content': u}, {'role': 'assistant', 'content': a}]
        return []


class DraggableThumb(QLabel):
    """PNG thumbnail that can be dragged directly out of RKImageEditor onto NovelAI's website."""
    def __init__(self, file_path, parent=None):
        super().__init__(parent)
        self.file_path = str(file_path)
        self._drag_start = None
        self.setFixedSize(68, 94)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip('按住左键直接拖到 NovelAI 官网页面，即可自动导入全部 Base/角色提示词与坐标')
        self.setStyleSheet('background: #12151a; border: 1px solid #2b4a37; border-radius: 6px;')
        pix = QPixmap(self.file_path)
        if not pix.isNull():
            self.setPixmap(pix.scaled(64, 90, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.setText('NAI\nPNG')

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_start is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start).manhattanLength() >= QApplication.startDragDistance()
            and Path(self.file_path).is_file()
        ):
            self._drag_start = None
            drag = QDrag(self)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(Path(self.file_path).resolve()))])
            drag.setMimeData(mime)
            pix = self.pixmap()
            if not pix.isNull():
                drag.setPixmap(pix)
            drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)


class NaiCardDialog(QDialog):
    """Interactive NovelAI V5 metadata PNG editor (Base, UC, Character slots & Custom coordinates)."""
    def __init__(self, parent, recipe, layout=None):
        super().__init__(parent)
        self.setWindowTitle('NovelAI 元数据导入图编辑器')
        self.resize(940, 680)
        self.comic_layout = layout
        rec = normalize_recipe(recipe or {'base_prompt': '', 'uc': DEFAULT_UC, 'characters': []}, layout=layout)
        self.char_rows = []

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        form = QWidget()
        fl = QVBoxLayout(form)
        fl.setContentsMargins(0, 0, 6, 0)
        fl.setSpacing(10)

        self.base_edit = QPlainTextEdit(rec['base_prompt'])
        self.base_edit.setMinimumHeight(86)
        self.base_edit.setMaximumHeight(120)
        fl.addWidget(field_block('Base Prompt（主提示词）', self.base_edit))

        self.uc_edit = QPlainTextEdit(rec['uc'] or DEFAULT_UC)
        self.uc_edit.setMinimumHeight(64)
        self.uc_edit.setMaximumHeight(92)
        fl.addWidget(field_block('Undesired Content（全局负面词）', self.uc_edit))

        params = QHBoxLayout()
        params.setSpacing(8)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(256, 2048)
        self.width_spin.setSingleStep(64)
        self.width_spin.setValue(rec['width'])
        self.height_spin = QSpinBox()
        self.height_spin.setRange(256, 2048)
        self.height_spin.setSingleStep(64)
        self.height_spin.setValue(rec['height'])
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(1, 50)
        self.steps_spin.setValue(rec['steps'])
        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(1.0, 15.0)
        self.scale_spin.setSingleStep(0.5)
        self.scale_spin.setValue(rec['scale'])
        params.addWidget(field_block('宽', self.width_spin))
        params.addWidget(field_block('高', self.height_spin))
        params.addWidget(field_block('Steps', self.steps_spin))
        params.addWidget(field_block('CFG', self.scale_spin))
        fl.addLayout(params)

        self.use_coords = QCheckBox('启用角色 Custom 坐标（use_coords）')
        self.use_coords.setChecked(rec['use_coords'])
        fl.addLayout(row(
            self.use_coords,
            button('添加角色槽', self._add_empty_char, variant='secondary'),
            stretch_end=True,
        ))

        self.chars_box = QVBoxLayout()
        self.chars_box.setSpacing(8)
        fl.addLayout(self.chars_box)
        fl.addStretch()

        left_scroll = scroll(form)
        root.addWidget(left_scroll, 3)

        right = QFrame()
        right.setObjectName('Card')
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.setSpacing(10)
        rl.addWidget(label('坐标蓝图预览（导入图本身）', 'Section'))
        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(250, 360)
        self.preview_label.setStyleSheet('background: #12151a; border-radius: 8px;')
        rl.addWidget(self.preview_label, 1)
        rl.addWidget(button('刷新坐标预览', self._refresh_preview, variant='ghost'))
        rl.addWidget(label('生成后可直接把缩略图拖到 NovelAI 官网页面导入全部字段。', 'Muted'))

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText('生成并更新 PNG')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        rl.addWidget(bb)
        root.addWidget(right, 2)

        for ch in rec['characters']:
            self._append_char_row(ch)
        self._refresh_preview()

    def _add_empty_char(self):
        idx = len(self.char_rows) + 1
        self._append_char_row({'label': f'Character {idx}', 'prompt': '', 'uc': '', 'x': 0.5, 'y': 0.5})
        self._refresh_preview()

    def _append_char_row(self, ch):
        card = QFrame()
        card.setObjectName('SubCard')
        card.setStyleSheet('QFrame#SubCard { background: #1c1c1c; border: 1px solid #2b2b2b; border-radius: 8px; }')
        vl = QVBoxLayout(card)
        vl.setContentsMargins(10, 8, 10, 8)
        vl.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(6)
        idx_lbl = label(f'C{len(self.char_rows) + 1}', 'Eyebrow')
        name_edit = QLineEdit(ch.get('label', f'Character {len(self.char_rows) + 1}'))
        x_spin = QDoubleSpinBox()
        x_spin.setRange(0.05, 0.95)
        x_spin.setSingleStep(0.05)
        x_spin.setPrefix('X:')
        x_spin.setValue(float(ch.get('x', 0.5)))
        y_spin = QDoubleSpinBox()
        y_spin.setRange(0.05, 0.95)
        y_spin.setSingleStep(0.05)
        y_spin.setPrefix('Y:')
        y_spin.setValue(float(ch.get('y', 0.5)))
        x_spin.valueChanged.connect(self._refresh_preview)
        y_spin.valueChanged.connect(self._refresh_preview)
        del_btn = MotionButton('删', variant='ghost')
        del_btn.setFixedHeight(26)
        head.addWidget(idx_lbl)
        head.addWidget(name_edit, 1)
        head.addWidget(x_spin)
        head.addWidget(y_spin)
        head.addWidget(del_btn)
        vl.addLayout(head)

        pos_edit = QPlainTextEdit(ch.get('prompt', ''))
        pos_edit.setPlaceholderText('角色正向提示词（Character Prompt）')
        pos_edit.setMinimumHeight(56)
        pos_edit.setMaximumHeight(88)
        vl.addWidget(pos_edit)

        uc_edit = QLineEdit(ch.get('uc', ''))
        uc_edit.setPlaceholderText('可选：角色专属负面词（Character UC）')
        vl.addWidget(uc_edit)

        entry = {
            'card': card,
            'idx_lbl': idx_lbl,
            'label': name_edit,
            'prompt': pos_edit,
            'uc': uc_edit,
            'x': x_spin,
            'y': y_spin,
        }
        del_btn.clicked.connect(lambda: self._remove_char_row(entry))
        self.char_rows.append(entry)
        self.chars_box.addWidget(card)

    def _remove_char_row(self, entry):
        if entry in self.char_rows:
            self.char_rows.remove(entry)
            entry['card'].setParent(None)
            entry['card'].deleteLater()
            for idx, item in enumerate(self.char_rows, 1):
                item['idx_lbl'].setText(f'C{idx}')
            self._refresh_preview()

    def recipe(self):
        chars = []
        for item in self.char_rows:
            text = item['prompt'].toPlainText().strip()
            if not text:
                continue
            chars.append({
                'label': item['label'].text().strip() or f'Character {len(chars) + 1}',
                'prompt': text,
                'uc': item['uc'].text().strip(),
                'x': item['x'].value(),
                'y': item['y'].value(),
            })
        return normalize_recipe({
            'base_prompt': self.base_edit.toPlainText().strip(),
            'uc': self.uc_edit.toPlainText().strip(),
            'width': self.width_spin.value(),
            'height': self.height_spin.value(),
            'steps': self.steps_spin.value(),
            'scale': self.scale_spin.value(),
            'use_coords': self.use_coords.isChecked(),
            'characters': chars,
        }, layout=self.comic_layout)

    def _refresh_preview(self):
        img = render_blueprint_image(self.recipe(), layout=self.comic_layout)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        pix = QPixmap()
        pix.loadFromData(buf.getvalue(), 'PNG')
        if not pix.isNull():
            self.preview_label.setPixmap(
                pix.scaled(260, 390, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )

    def _accept(self):
        rec = self.recipe()
        if not rec['base_prompt'] and not rec['characters']:
            QMessageBox.warning(self, 'RK · 请检查', '请至少填写 Base Prompt 或一个角色提示词。')
            return
        self.accept()


class ExternalExportDialog(QDialog):
    """Build and copy a clean prompt packet or flagship handbook for Gemini / ChatGPT / Claude web apps."""
    def __init__(self, parent, layout, characters, single_mode=False, templates=None, reveal_cb=None):
        super().__init__(parent)
        self.setWindowTitle('发给外部旗舰 AI（Gemini / ChatGPT / Claude）')
        self.resize(740, 580)
        self._layout_data = layout
        self._characters = list(characters or [])
        self._single_mode = bool(single_mode)
        self._templates = templates
        self._reveal_cb = reveal_cb

        vl = QVBoxLayout(self)
        vl.setContentsMargins(16, 14, 16, 14)
        vl.setSpacing(10)

        tip = label(
            '推荐工作流：把精简手册上传为 Gemini Gem / Project 常驻文件，日常只复制「当前分格 + 协议」发过去，'
            '利用旗舰模型联网搜索同人角色并产出提示词，再点顶部「导入分镜卡」一键生成可拖入 NovelAI 官网的 PNG。',
            'Muted',
        )
        tip.setWordWrap(True)
        vl.addWidget(tip)

        opts = QHBoxLayout()
        opts.setSpacing(12)
        self.chk_lock = QCheckBox('锁定当前画布分格（推荐）')
        self.chk_lock.setChecked(not self._single_mode and bool((layout or {}).get('panels')))
        self.chk_lock.setEnabled(not self._single_mode)
        self.chk_handbook = QCheckBox('附带精简手册（首次新对话勾选）')
        self.chk_handbook.setChecked(False)
        self.chk_chars = QCheckBox(f'附带已勾选人物预设（{len(self._characters)}）')
        self.chk_chars.setChecked(bool(self._characters))
        self.chk_chars.setEnabled(bool(self._characters))
        for chk in (self.chk_lock, self.chk_handbook, self.chk_chars):
            chk.toggled.connect(self._rebuild_preview)
            opts.addWidget(chk)
        opts.addStretch()
        vl.addLayout(opts)

        self.story_edit = QLineEdit()
        self.story_edit.setPlaceholderText('可选：顺手填入同人作品名、角色与本页剧情（也可以复制后再去旗舰模型里打字）')
        self.story_edit.textChanged.connect(self._rebuild_preview)
        vl.addWidget(field_block('补充本页剧情 / 需求（可选）', self.story_edit))

        self.preview = QPlainTextEdit()
        self.preview.setStyleSheet('font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI"; font-size: 12px;')
        vl.addWidget(field_block('将要复制给外部旗舰 AI 的内容（可直接编辑）', self.preview), 1)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addWidget(button('复制精简手册（传 Gem 用）', self._copy_handbook, variant='secondary'))
        hb_path = flagship_handbook_path()
        if hb_path is not None and reveal_cb is not None:
            btns.addWidget(button('定位手册文件', lambda: reveal_cb(str(hb_path)), variant='ghost'))
        btns.addStretch()
        btns.addWidget(button('取消', self.reject, variant='ghost'))
        btns.addWidget(button('复制指令包', self._copy_packet_and_close, primary=True))
        vl.addLayout(btns)

        self._rebuild_preview()

    def _rebuild_preview(self):
        packet = build_external_ai_packet(
            layout=self._layout_data,
            lock_layout=self.chk_lock.isChecked(),
            characters=self._characters if self.chk_chars.isChecked() else [],
            single_mode=self._single_mode,
            story_text=self.story_edit.text().strip(),
            include_handbook=self.chk_handbook.isChecked(),
            templates=self._templates,
        )
        self.preview.setPlainText(packet)

    def _copy_handbook(self):
        QApplication.clipboard().setText(load_flagship_handbook())
        if hasattr(self.parent(), 'owner'):
            self.parent().owner.notice('已复制《NAI V5 旗舰模型分镜手册》，可直接粘贴到 Gemini Gem / Project 指令。')

    def _copy_packet_and_close(self):
        QApplication.clipboard().setText(self.preview.toPlainText())
        self.accept()


class ImportExternalReplyDialog(QDialog):
    """Paste or drop a .json/.md flagship LLM reply to simultaneously sync comic layout and generate a draggable NAI storyboard card PNG."""
    def __init__(self, parent, templates=None, fallback_canvas=None, active_layout=None):
        super().__init__(parent)
        self.setWindowTitle('导入外部 AI 回复 / JSON 分镜卡 → 一键生成 PNG')
        self.resize(740, 560)
        self.setAcceptDrops(True)
        self._templates = templates
        self._fallback_canvas = fallback_canvas
        self._active_layout = active_layout
        self._parsed = {'layout': None, 'recipe': None, 'effective_layout': active_layout, 'summary': ''}

        vl = QVBoxLayout(self)
        vl.setContentsMargins(16, 14, 16, 14)
        vl.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(button('打开 JSON 文件', self._open_file, variant='secondary'))
        top.addWidget(button('从剪贴板粘贴', self._paste_clipboard, variant='ghost'))
        top.addWidget(button('清空', lambda: self.reply_edit.clear(), variant='ghost'))
        top.addStretch()
        vl.addLayout(top)

        self.detect_lbl = label('可直接拖入 .json / .md 文件，或粘贴裸 JSON / 完整回复，自动识别分格布局与 NAI 配方。', 'Muted')
        self.detect_lbl.setWordWrap(True)
        vl.addWidget(self.detect_lbl)

        self.reply_edit = QPlainTextEdit()
        self.reply_edit.setPlaceholderText(
            '支持直接拖入 .json 分镜卡文件，或粘贴外部旗舰模型回复（兼容裸 JSON、rk_storyboard_card_v1、rk-comic-layout、nai-json 与 Markdown 代码块）…'
        )
        self.reply_edit.textChanged.connect(self._on_text_changed)
        vl.addWidget(self.reply_edit, 1)

        opts = QHBoxLayout()
        opts.setSpacing(12)
        self.chk_apply_layout = QCheckBox('同步分格到画布')
        self.chk_apply_layout.setChecked(True)
        self.chk_make_png = QCheckBox('生成可拖拽 NAI 分镜卡 PNG')
        self.chk_make_png.setChecked(True)
        self.chk_save_session = QCheckBox('写入当前会话（便于微调槽位/坐标）')
        self.chk_save_session.setChecked(True)
        opts.addWidget(self.chk_apply_layout)
        opts.addWidget(self.chk_make_png)
        opts.addWidget(self.chk_save_session)
        opts.addStretch()
        vl.addLayout(opts)

        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(button('取消', self.reject, variant='ghost'))
        self.ok_btn = button('一键生成分镜卡', self._accept, primary=True)
        btns.addWidget(self.ok_btn)
        vl.addLayout(btns)

    def _open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            '打开分镜卡 JSON / Markdown 文件',
            '',
            '分镜卡文件 (*.json *.md *.txt);;所有文件 (*.*)',
        )
        if path:
            self._load_file(path)

    def _load_file(self, path):
        try:
            text = Path(path).read_text(encoding='utf-8-sig')
        except OSError as exc:
            QMessageBox.warning(self, 'RK · 读取失败', str(exc))
            return
        self.reply_edit.setPlainText(text)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in ('.json', '.md', '.txt'):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in ('.json', '.md', '.txt'):
                    self._load_file(url.toLocalFile())
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)

    def _paste_clipboard(self):
        text = QApplication.clipboard().text()
        if text:
            self.reply_edit.setPlainText(text)

    def _on_text_changed(self):
        raw = self.reply_edit.toPlainText().strip()
        if not raw:
            self._parsed = {'layout': None, 'recipe': None, 'effective_layout': self._active_layout, 'summary': ''}
            self.detect_lbl.setStyleSheet('color: #a7a7a7; font-size: 12px;')
            self.detect_lbl.setText('粘贴 Gemini / ChatGPT / Claude 的完整回复后，将自动识别分格布局与 NAI 角色配方。')
            return
        self._parsed = parse_external_storyboard_reply(
            raw,
            templates=self._templates,
            fallback_canvas=self._fallback_canvas,
            active_layout=self._active_layout,
        )
        has_layout = self._parsed['layout'] is not None
        has_recipe = self._parsed['recipe'] is not None
        self.chk_apply_layout.setEnabled(has_layout)
        self.chk_apply_layout.setChecked(has_layout)
        self.chk_make_png.setEnabled(has_recipe)
        self.chk_make_png.setChecked(has_recipe)
        if has_layout or has_recipe:
            self.detect_lbl.setStyleSheet('color: #1ed760; font-size: 12px; font-weight: 600;')
            self.detect_lbl.setText('已识别：' + self._parsed['summary'])
        else:
            self.detect_lbl.setStyleSheet('color: #f0b84c; font-size: 12px;')
            self.detect_lbl.setText(self._parsed['summary'])

    def _accept(self):
        if self._parsed['layout'] is None and self._parsed['recipe'] is None:
            QMessageBox.warning(self, 'RK · 未识别到有效数据', '请粘贴包含 rk-comic-layout、nai-json 或 Base/Character 提示词代码块的回复。')
            return
        self.accept()

    def options(self):
        return {
            'text': self.reply_edit.toPlainText().strip(),
            'apply_layout': self.chk_apply_layout.isChecked(),
            'create_png': self.chk_make_png.isChecked(),
            'save_to_session': self.chk_save_session.isChecked(),
        }


class MessageCard(QFrame):
    """Single conversation bubble with quick copy, NAI tag tools, collapsible reasoning, edit, regenerate, and delete."""
    def __init__(self, msg, index, callbacks, streaming=False):
        super().__init__()
        self.msg = msg
        self.index = index
        self.callbacks = callbacks
        self._is_streaming = bool(streaming)
        self._reason_expanded = bool(streaming)
        self._reason_user_toggled = False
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
        provider_tag = f' [{msg["provider"]}]' if (not is_user and msg.get('provider')) else ''
        role_title = '你' if is_user else ('助手 · ' + (msg.get('model') or 'API') + provider_tag)
        if msg.get('stopped'):
            role_title += '（已停止）'
        elif msg.get('truncated'):
            role_title += '（触及上限被截断，可点「续写」）'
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
            detected_layout = extract_layout_from_text(self.msg.get('content', ''))
            if detected_layout is not None and 'apply_layout' in callbacks:
                apply_btn = MotionButton(f'应用分格({detected_layout["panel_count"]}格)', variant='secondary')
                apply_btn.setFixedHeight(26)
                apply_btn.setToolTip('将回复中的标准化分格 JSON 应用到左侧分格画布编辑器')
                apply_btn.clicked.connect(lambda: callbacks['apply_layout'](self.msg.get('content', '')))
                head.addWidget(apply_btn)
            head.addWidget(mini_btn('NAI', lambda: callbacks['copy_nai'](self.msg.get('content', '')), '复制 NAI 空格格式提示词'))
            head.addWidget(mini_btn('NAI图', lambda: callbacks['nai_png'](self.index), '生成或编辑可拖入 NovelAI 官网的元数据 PNG'))
            head.addWidget(mini_btn('词表', lambda: callbacks['vocab'](self.msg.get('content', '')), '与本地 Danbooru 词表核对'))
            head.addWidget(mini_btn('续写', lambda: callbacks['continue'](self.index), '紧接当前回复末尾继续生成'))
            head.addWidget(mini_btn('重生成', lambda: callbacks['regenerate'](self.index), '重新生成本条回复'))
        head.addWidget(mini_btn('编辑', lambda: callbacks['edit'](self.index), '编辑此消息'))
        head.addWidget(mini_btn('删除', lambda: callbacks['delete'](self.index), '删除此消息'))
        vl.addLayout(head)

        self.reason_frame = QFrame()
        self.reason_frame.setStyleSheet('background: #141414; border-left: 2px solid #444444; border-radius: 4px;')
        rl = QVBoxLayout(self.reason_frame)
        rl.setContentsMargins(10, 5, 10, 6)
        rl.setSpacing(4)
        self.reason_toggle = QPushButton()
        self.reason_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reason_toggle.setStyleSheet(
            'QPushButton { background: transparent; border: 0; color: #9a9a9a; font-size: 11.5px; '
            'font-weight: 700; text-align: left; padding: 2px 0; }'
            'QPushButton:hover { color: #ffffff; }'
        )
        self.reason_toggle.clicked.connect(self._toggle_reasoning)
        rl.addWidget(self.reason_toggle)
        self.reason_body = QLabel(msg.get('reasoning', ''))
        self.reason_body.setWordWrap(True)
        self.reason_body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.reason_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reason_body.setStyleSheet('color: #9e9e9e; font-size: 12px;')
        rl.addWidget(self.reason_body)
        has_reason = bool(msg.get('reasoning'))
        self.reason_frame.setVisible(has_reason)
        self._apply_reason_state()
        vl.addWidget(self.reason_frame)

        self.body = QLabel(msg.get('content', ''))
        self.body.setWordWrap(True)
        self.body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.setStyleSheet('color: #eaeaea; font-size: 13px; line-height: 1.5;')
        vl.addWidget(self.body)

        # Embedded draggable NovelAI metadata PNG card when generated for this message
        png_path = msg.get('nai_png', '')
        if not is_user and png_path and Path(png_path).is_file():
            nai_card = QFrame()
            nai_card.setStyleSheet(
                'QFrame { background: #141c17; border: 1px solid #264a35; border-radius: 8px; }'
            )
            nl = QHBoxLayout(nai_card)
            nl.setContentsMargins(10, 8, 10, 8)
            nl.setSpacing(10)
            nl.addWidget(DraggableThumb(png_path, nai_card))

            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(4)
            t = QLabel('NAI 元数据导入图 · 按住左侧缩略图可直接拖进 NovelAI 官网')
            t.setStyleSheet('color: #1ed760; font-size: 12px; font-weight: 700; border: 0; background: transparent;')
            t.setWordWrap(True)
            info.addWidget(t)
            sub_text = (msg.get('nai_summary') or '已写入 Base / Character / Custom 坐标元数据') + '  ·  ' + Path(png_path).name
            sub = QLabel(sub_text)
            sub.setStyleSheet('color: #b3c4b9; font-size: 11.5px; border: 0; background: transparent;')
            sub.setWordWrap(True)
            info.addWidget(sub)

            act = QHBoxLayout()
            act.setContentsMargins(0, 2, 0, 0)
            act.setSpacing(6)
            act.addWidget(mini_btn('调整槽位/坐标', lambda: callbacks['nai_png'](self.index), '微调角色提示词与坐标并重新生成'))
            act.addWidget(mini_btn('定位文件', lambda p=png_path: callbacks['reveal_png'](p), '在资源管理器中选中此 PNG'))
            act.addWidget(mini_btn('另存为', lambda p=png_path: callbacks['save_png_as'](p), '保存副本到指定位置'))
            act.addWidget(mini_btn('提示词页检查', lambda p=png_path: callbacks['inspect_png'](p), '在提示词页核对嵌入的元数据'))
            act.addStretch()
            info.addLayout(act)
            nl.addLayout(info, 1)
            vl.addWidget(nai_card)

    def _apply_reason_state(self):
        text = str(self.msg.get('reasoning') or '')
        chars = len(text.strip())
        if self._reason_expanded:
            arrow = '▼'
            state_txt = f'思考过程（{chars} 字 · 点击收起）'
        else:
            arrow = '▶'
            state_txt = f'思考过程（已收起 · {chars} 字 · 点击展开）'
        self.reason_toggle.setText(f'{arrow} {state_txt}')
        self.reason_body.setVisible(self._reason_expanded)

    def _toggle_reasoning(self):
        self._reason_user_toggled = True
        self._reason_expanded = not self._reason_expanded
        self._apply_reason_state()

    def set_streaming_text(self, content, reasoning=''):
        self.msg['content'] = content
        self.body.setText(content or '正在思考…')
        if reasoning:
            self.msg['reasoning'] = reasoning
            self.reason_body.setText(reasoning)
            self.reason_frame.setVisible(True)
            # Once final answer text starts arriving, auto-collapse reasoning unless user manually toggled it.
            if content and not self._reason_user_toggled and self._reason_expanded:
                self._reason_expanded = False
            self._apply_reason_state()


class ChatPage(QWidget):
    """Creative Assistant tab with independent streaming thread, V5 presets, and character cards."""
    def __init__(self, owner):
        super().__init__()
        self.setAcceptDrops(True)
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
        self.continue_target_index = None
        self.current_examples = []
        self._syncing_preset = False
        self._syncing_session = False
        self._syncing_layout = False
        self._pending_auto_apply_layout = False
        self._last_comic_layout_mode = 'ai_auto'

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        layout.addWidget(split)

        # ---- Left / Main Workspace (Tabs: Chat Collaboration + Comic Panel Layout Studio) ----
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
        self.btn_export_external = button('发给外部AI', self.open_external_export_dialog, variant='ghost')
        self.btn_export_external.setToolTip('一键复制精简手册或当前分格指令包，粘贴给 Gemini / ChatGPT / Claude 等旗舰模型')
        self.btn_import_external = button('导入分镜卡', self.open_external_import_dialog, variant='secondary')
        self.btn_import_external.setToolTip('粘贴外部旗舰 AI 的完整回复，一键同步分格画布并生成可拖入 NovelAI 官网的元数据 PNG')
        bar2.addWidget(self.btn_export_external)
        bar2.addWidget(self.btn_import_external)
        vl.addLayout(bar2)

        self.workspace_tabs = QTabWidget()
        vl.addWidget(self.workspace_tabs, 1)

        # ---- Workspace Tab 1: Chat Collaboration ----
        chat_tab = QWidget()
        chat_tab.setMinimumWidth(0)
        ctl = QVBoxLayout(chat_tab)
        ctl.setContentsMargins(0, 6, 0, 0)
        ctl.setSpacing(8)

        # Context, Image Bridge & Comic Panel Status Strip
        ctx_card = QFrame()
        ctx_card.setObjectName('Card')
        cl_ctx = QVBoxLayout(ctx_card)
        cl_ctx.setContentsMargins(12, 8, 12, 8)
        cl_ctx.setSpacing(6)

        # Compact live comic panel strip (shown in comic storyboard mode, hidden in single-image / non-comic modes)
        self.layout_strip_widget = QWidget()
        ls_v = QVBoxLayout(self.layout_strip_widget)
        ls_v.setContentsMargins(0, 0, 0, 0)
        ls_v.setSpacing(6)

        panel_strip = QHBoxLayout()
        panel_strip.setContentsMargins(0, 0, 0, 0)
        panel_strip.setSpacing(8)
        self.layout_mini = LayoutMiniPreview()
        self.layout_mini.setFixedSize(34, 46)
        panel_strip.addWidget(self.layout_mini)

        panel_info = QVBoxLayout()
        panel_info.setContentsMargins(0, 0, 0, 0)
        panel_info.setSpacing(4)
        panel_top = QHBoxLayout()
        panel_top.setContentsMargins(0, 0, 0, 0)
        panel_top.setSpacing(6)
        panel_top.addWidget(label('分格协同', 'GroupTitle'))
        self.layout_mode_box = QComboBox()
        self.layout_mode_box.setFixedHeight(26)
        self.layout_mode_box.setMinimumWidth(0)
        self.layout_mode_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for key, title in LAYOUT_MODES:
            self.layout_mode_box.addItem(title, key)
        self.layout_mode_box.currentIndexChanged.connect(self._on_layout_mode_changed)
        panel_top.addWidget(self.layout_mode_box, 1)
        self.btn_open_layout = button('编辑分格', self.open_layout_studio, variant='secondary')
        self.btn_open_layout.setFixedHeight(26)
        panel_top.addWidget(self.btn_open_layout)
        self.btn_copy_layout_json = button('标准JSON', self.copy_current_layout_json, variant='ghost')
        self.btn_copy_layout_json.setFixedHeight(26)
        panel_top.addWidget(self.btn_copy_layout_json)
        panel_info.addLayout(panel_top)

        self.layout_summary = label('', 'Muted')
        self.layout_summary.setWordWrap(True)
        panel_info.addWidget(self.layout_summary)
        panel_strip.addLayout(panel_info, 1)
        ls_v.addLayout(panel_strip)
        ls_v.addWidget(divider())
        cl_ctx.addWidget(self.layout_strip_widget)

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
        self.auto_nai_png = QCheckBox('自动生成 NAI 导入图')
        self.auto_nai_png.setChecked(bool(self.config.get('auto_nai_png', True)))
        self.auto_nai_png.setToolTip('AI 生成分镜或单图提示词后自动导出符合 NovelAI V5 标准的元数据 PNG，可直接拖入官网自动填满全部角色槽。')
        ctx_actions.addWidget(self.btn_import_meta)
        ctx_actions.addWidget(self.btn_import_tags)
        ctx_actions.addWidget(self.attach_image)
        ctx_actions.addWidget(self.auto_nai_png)
        ctx_actions.addStretch()
        cl_ctx.addLayout(ctx_actions)
        ctl.addWidget(ctx_card)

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
        ctl.addWidget(self.chat_scroll, 1)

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
        ctl.addWidget(composer)

        self.workspace_tabs.addTab(chat_tab, '对话协作')

        # ---- Workspace Tab 2: Comic Panel Layout Studio ----
        self.layout_studio = ComicLayoutStudio(self.owner)
        self.layout_studio.layout_changed.connect(self._on_studio_layout_changed)
        self.layout_studio.ai_plan_requested.connect(self.plan_layout_with_ai)
        self.layout_studio.lock_and_chat_requested.connect(self.lock_layout_and_chat)
        self.workspace_tabs.addTab(self.layout_studio, '分格画布编辑器')

        split.addWidget(left)

        # ---- Right Collapsible Inspector ----
        controls = QWidget()
        ins_l = QVBoxLayout(controls)
        ins_l.setContentsMargins(10, 12, 10, 12)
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
        self.system_prompt.setMinimumHeight(125)
        self.system_prompt.setPlaceholderText('系统提示词（支持直接修改并保存，沉淀你的 NAI V5 漫画分镜规则）')
        pl.addWidget(field_block('当前预设系统提示词（可随时编辑迭代）', self.system_prompt))

        self.post_history = QPlainTextEdit()
        self.post_history.setMaximumHeight(64)
        self.post_history.setPlaceholderText('可选：贴近最新对话末尾注入的简短提醒（长对话防遗忘格式/约束）')
        pl.addWidget(field_block('尾注提醒（Post-History，贴近回复生效）', self.post_history))

        self.examples_btn = button('范例 (0)', self.edit_preset_examples, variant='ghost')
        pl.addLayout(row(
            button('保存', self.save_current_preset, variant='secondary'),
            button('另存为', self.save_as_new_preset, variant='ghost'),
            button('删除', self.delete_current_preset, variant='ghost'),
        ))
        pl.addLayout(row(
            self.examples_btn,
            button('恢复默认', self.restore_default_presets, variant='ghost'),
        ))
        pl.addLayout(row(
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
        self.model.setPlaceholderText('例如 deepseek/deepseek-v4.1-flash、x-ai/grok-4.7')
        al.addWidget(field_block('聊天模型 ID（独立于视觉反推模型）', self.model))

        self.model_quick = QComboBox()
        self.model_quick.currentIndexChanged.connect(self._apply_quick_model)
        self.model_quick_block = field_block('快速切换常用模型（可选）', self.model_quick)
        al.addWidget(self.model_quick_block)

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

        self.deepseek_thinking = QCheckBox('DeepSeek 思考模式（自动提上限防截断）')
        self.deepseek_thinking.setToolTip('开启思考模式后推理过程会占用 max_tokens，程序会自动保证至少 16384 Token 避免正文被截断；回复完成后思考过程默认折叠。')
        al.addWidget(self.deepseek_thinking)

        self.router_reasoning = QComboBox()
        for title, value in [('OpenRouter 思考：自动', 'auto'), ('关闭', 'none'),
                             ('低', 'low'), ('中', 'medium'), ('高', 'high')]:
            self.router_reasoning.addItem(title, value)
        al.addWidget(self.router_reasoning)

        self.router_routing_box = QWidget()
        rrl = QVBoxLayout(self.router_routing_box)
        rrl.setContentsMargins(0, 4, 0, 0)
        rrl.setSpacing(7)
        self.router_order = QLineEdit()
        self.router_order.setPlaceholderText('优先供应商 slug，如 deepinfra, fireworks（留空自动）')
        rrl.addWidget(field_block('OpenRouter 优先供应商（order）', self.router_order))
        self.router_ignore = QLineEdit()
        self.router_ignore.setPlaceholderText('跳过供应商 slug，逗号分隔（可选）')
        rrl.addWidget(field_block('OpenRouter 跳过供应商（ignore）', self.router_ignore))
        self.router_fallbacks = QCheckBox('允许自动回退其他供应商（allow_fallbacks）')
        self.router_fallbacks.setChecked(True)
        rrl.addWidget(self.router_fallbacks)
        al.addWidget(self.router_routing_box)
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
        self.max_tokens.setRange(256, 65536)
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
        self.inspector = CollapsibleInspector(shell, '助手配置', True, open_width=368)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([830, 368])

        # Wire provider switching
        self.provider.currentTextChanged.connect(self.provider_changed)
        self.provider_changed(self.provider.currentText())

        # Populate presets, characters, and sessions
        self._refresh_preset_ui(select_id=self.config.get('preset_id', 'nai_v5_comic'))
        self._load_initial_session()
        self._refresh_character_list()
        self._sync_layout_from_session()
        self._update_context_banner()

    # ---- Provider & Key Management ----
    def profile(self):
        return {
            'url': self.endpoint.text().strip(),
            'model': self.model.text().strip(),
            'protocol': self.protocol.currentData(),
            'deepseek_thinking': self.deepseek_thinking.isChecked(),
            'openrouter_reasoning': self.router_reasoning.currentData(),
            'openrouter_provider_order': self.router_order.text().strip(),
            'openrouter_provider_ignore': self.router_ignore.text().strip(),
            'openrouter_allow_fallbacks': self.router_fallbacks.isChecked(),
        }

    def _apply_quick_model(self, index):
        if index <= 0:
            return
        slug = self.model_quick.itemData(index)
        if slug:
            self.model.setText(slug)
        self.model_quick.blockSignals(True)
        self.model_quick.setCurrentIndex(0)
        self.model_quick.blockSignals(False)

    def provider_changed(self, name):
        if not name or name not in CHAT_PROVIDERS:
            return
        if self.active_provider:
            self.profiles[self.active_provider] = self.profile()
            self.session_keys[self.active_provider] = self.key.text()
            self.session_remember[self.active_provider] = self.remember.isChecked()
        self.active_provider = name
        self.keys = load_keys()
        value = {**CHAT_PROVIDERS[name], **self.profiles.get(name, {})}
        self.endpoint.setText(value['url'])
        self.model.setText(value['model'])
        suggestions = MODEL_SUGGESTIONS.get(name, [])
        self.model_quick.blockSignals(True)
        self.model_quick.clear()
        self.model_quick.addItem('选择推荐模型填入上方…', '')
        for slug in suggestions:
            self.model_quick.addItem(slug, slug)
        self.model_quick.setCurrentIndex(0)
        self.model_quick.blockSignals(False)
        self.model_quick_block.setVisible(bool(suggestions))
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(value['protocol'])))
        self.deepseek_thinking.setChecked(bool(value.get('deepseek_thinking', False)))
        self.deepseek_thinking.setVisible(name == 'DeepSeek')
        is_or = (name == 'OpenRouter')
        self.router_reasoning.setVisible(is_or)
        self.router_routing_box.setVisible(is_or)
        self.router_reasoning.setCurrentIndex(
            max(0, self.router_reasoning.findData(value.get('openrouter_reasoning', 'auto')))
        )
        self.router_order.setText(str(value.get('openrouter_provider_order', '')))
        self.router_ignore.setText(str(value.get('openrouter_provider_ignore', '')))
        self.router_fallbacks.setChecked(bool(value.get('openrouter_allow_fallbacks', True)))
        hints = {
            'DeepSeek': '官方直连默认 deepseek-chat；开启思考模式会输出推理过程。',
            'OpenRouter': '支持快速切换多种开源/商业模型，并可指定或排除上游供应商节点。',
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
            'layout_mode': self.current_layout_mode(),
            'stream': self.stream_check.isChecked(),
            'temperature': self.temperature.value(),
            'top_p': self.top_p.value(),
            'max_output_tokens': self.max_tokens.value(),
            'max_turns': self.max_turns.value(),
            'auto_nai_png': self.auto_nai_png.isChecked(),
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
        self.post_history.setPlainText(preset.get('post_history', ''))
        self.current_examples = list(preset.get('examples') or [])
        self._update_examples_button()
        self.temperature.setValue(float(preset.get('temperature', 0.7)))
        self.top_p.setValue(float(preset.get('top_p', 0.95)))

    def _update_examples_button(self):
        pairs = len(self.current_examples) // 2
        self.examples_btn.setText(f'范例 ({pairs})')

    def edit_preset_examples(self):
        dlg = ExampleDialog(self, self.current_examples)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.current_examples = dlg.value()
            self._update_examples_button()
            preset = self.current_preset()
            preset['examples'] = list(self.current_examples)
            self.presets = save_presets(self.presets)
            self.owner.notice('已更新示范范例。' if self.current_examples else '已清空示范范例。')

    def _is_non_comic_builtin(self, preset_id=None):
        pid = preset_id if preset_id is not None else self.current_preset()['id']
        return pid in ('nai_v5_single', 'nai_v5_dialogue', 'release_copy')

    def _on_mode_changed(self, _index):
        if self._syncing_preset or not self.presets:
            return
        self._apply_preset_fields()
        if hasattr(self, 'session'):
            pid = self.current_preset()['id']
            self.session['preset_id'] = pid
            cur_mode = self.current_layout_mode()
            if self._is_non_comic_builtin(pid):
                if cur_mode in ('locked', 'ai_auto'):
                    self._last_comic_layout_mode = cur_mode
                self._set_layout_mode('off')
            else:
                if cur_mode == 'off' and pid == 'nai_v5_comic':
                    self._set_layout_mode(self._last_comic_layout_mode or 'ai_auto')
                else:
                    self._update_layout_banner()
            save_session(self.session)

    def save_current_preset(self):
        preset = self.current_preset()
        preset['system_prompt'] = self.system_prompt.toPlainText()
        preset['post_history'] = self.post_history.toPlainText().strip()
        preset['examples'] = list(self.current_examples)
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
            'post_history': self.post_history.toPlainText().strip(),
            'examples': list(self.current_examples),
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

    # ---- Comic Panel Layout Synchronization ----
    def current_layout_mode(self):
        return self.layout_mode_box.currentData() or 'off'

    def open_layout_studio(self):
        self.workspace_tabs.setCurrentWidget(self.layout_studio)

    def _ensure_comic_preset(self):
        if self._is_non_comic_builtin():
            idx = self.mode_box.findData('nai_v5_comic')
            if idx >= 0:
                self._syncing_preset = True
                self.mode_box.setCurrentIndex(idx)
                self._syncing_preset = False
                self._apply_preset_fields()
                if hasattr(self, 'session'):
                    self.session['preset_id'] = 'nai_v5_comic'

    def lock_layout_and_chat(self):
        layout = self.layout_studio.layout_data()
        if not layout.get('panels'):
            return self.owner.notice('当前画布还没有分格，请先选择模板、绘制分格或让 AI 规划分格。')
        self._ensure_comic_preset()
        self._last_comic_layout_mode = 'locked'
        self._set_layout_mode('locked')
        self.workspace_tabs.setCurrentIndex(0)
        self.composer.setFocus()
        self.owner.notice(f'已锁定分格「{layout["name"]}」（{layout["panel_count"]} 格），后续对话将严格按此分格输出。')

    def copy_current_layout_json(self):
        data = standardized_export_dict(self.layout_studio.layout_data())
        QApplication.clipboard().setText(json.dumps(data, ensure_ascii=False, indent=2))
        self.owner.notice('已复制当前标准化分格 JSON（rk_comic_layout_v1）。')

    def _set_layout_mode(self, mode):
        idx = self.layout_mode_box.findData(mode)
        if idx >= 0:
            self._syncing_layout = True
            self.layout_mode_box.setCurrentIndex(idx)
            self._syncing_layout = False
        if hasattr(self, 'session'):
            self.session['layout_mode'] = self.current_layout_mode()
            save_session(self.session)
        self._update_layout_banner()

    def _sync_layout_from_session(self):
        if not hasattr(self, 'session'):
            return
        self._syncing_layout = True
        mode = self.session.get('layout_mode', 'ai_auto')
        idx = self.layout_mode_box.findData(mode)
        self.layout_mode_box.setCurrentIndex(max(0, idx))
        self.layout_studio.set_layout_data(self.session.get('comic_layout') or default_layout(), record_undo=False)
        self._syncing_layout = False
        self._update_layout_banner()

    def _update_layout_banner(self):
        layout = self.layout_studio.layout_data()
        canvas = layout['canvas']
        mode = self.current_layout_mode()
        show_strip = not self._is_non_comic_builtin()
        self.layout_strip_widget.setVisible(show_strip)
        self.layout_mini.set_layout_data(layout)
        self.layout_mini.set_active(mode == 'locked')
        order_zh = 'RTL' if canvas['reading_order'] == 'rtl' else 'LTR'
        bleed_zh = '无外白边' if canvas['bleed'] else f'边距 {canvas["margin_px"]}px'
        if mode == 'locked':
            prefix = '[已锁定注入]'
        elif mode == 'ai_auto':
            prefix = '[AI 自主选格 · 模板已注入]'
        else:
            prefix = '[未启用分格注入]'
        self.layout_summary.setText(
            f'{prefix}  ·  {layout["name"]}（{layout["panel_count"]} 格 · {canvas["width"]}×{canvas["height"]} {order_zh} · {bleed_zh}）'
        )

    def _on_layout_mode_changed(self, _index):
        if self._syncing_layout:
            return
        mode = self.current_layout_mode()
        if mode in ('locked', 'ai_auto'):
            self._last_comic_layout_mode = mode
        if hasattr(self, 'session'):
            self.session['layout_mode'] = mode
            save_session(self.session)
        self._update_layout_banner()

    def _on_studio_layout_changed(self, layout):
        if self._syncing_layout:
            return
        if hasattr(self, 'session'):
            self.session['comic_layout'] = layout
            save_session(self.session)
        self._update_layout_banner()

    def apply_layout_from_reply(self, text, switch_to_studio=True):
        parsed = extract_layout_from_text(
            text,
            templates=self.layout_studio.all_templates(),
            fallback_canvas=self.layout_studio.layout_data()['canvas'],
        )
        if parsed is None:
            self.owner.notice('未在该回复中解析到有效的标准化分格 JSON。', True)
            return False
        self.layout_studio.set_layout_data(parsed, record_undo=True)
        if hasattr(self, 'session'):
            self.session['comic_layout'] = self.layout_studio.layout_data()
            save_session(self.session)
        self._update_layout_banner()
        if switch_to_studio:
            self.workspace_tabs.setCurrentWidget(self.layout_studio)
        self.owner.notice(f'已应用分格到画布：{parsed["name"]}（{parsed["panel_count"]} 格）')
        return True

    def open_external_export_dialog(self):
        is_single = self.current_preset().get('id') == 'nai_v5_single'
        dlg = ExternalExportDialog(
            self,
            layout=self.layout_studio.layout_data(),
            characters=self.selected_characters(),
            single_mode=is_single,
            templates=self.layout_studio.all_templates(),
            reveal_cb=self._reveal_png,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.owner.notice('已复制发往外部旗舰 AI 的分格指令包，可直接粘贴到 Gemini / ChatGPT / Claude。')

    def open_external_import_dialog(self):
        dlg = ImportExternalReplyDialog(
            self,
            templates=self.layout_studio.all_templates(),
            fallback_canvas=self.layout_studio.layout_data()['canvas'],
            active_layout=self._active_comic_layout_for_card(),
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            opt = dlg.options()
            self.import_external_storyboard(
                opt['text'],
                apply_layout=opt['apply_layout'],
                create_png=opt['create_png'],
                save_to_session=opt['save_to_session'],
            )

    def import_external_storyboard_file(self, file_path):
        """Read a dropped or chosen .json/.md storyboard card file and import it immediately."""
        path = Path(file_path)
        try:
            raw_text = path.read_text(encoding='utf-8-sig')
        except OSError as exc:
            self.owner.notice('读取分镜卡文件失败：' + str(exc), True)
            return None
        return self.import_external_storyboard(
            raw_text,
            apply_layout=True,
            create_png=True,
            save_to_session=True,
            source_label=f'外部导入 · {path.name}',
        )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in ('.json', '.md', '.txt'):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in ('.json', '.md', '.txt'):
                    self.import_external_storyboard_file(url.toLocalFile())
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)

    def import_external_storyboard(self, raw_text, apply_layout=True, create_png=True, save_to_session=True, source_label='外部旗舰 AI 导入'):
        """Parse an external flagship LLM reply into canvas layout + draggable NovelAI V5 storyboard card PNG."""
        parsed = parse_external_storyboard_reply(
            raw_text,
            templates=self.layout_studio.all_templates(),
            fallback_canvas=self.layout_studio.layout_data()['canvas'],
            active_layout=self._active_comic_layout_for_card(),
        )
        if parsed['layout'] is None and parsed['recipe'] is None:
            self.owner.notice('未识别到可解析的分格布局或 NAI 提示词配方。', True)
            return None

        applied_layout = None
        if apply_layout and parsed['layout'] is not None:
            self.layout_studio.set_layout_data(parsed['layout'], record_undo=True)
            applied_layout = self.layout_studio.layout_data()
            if hasattr(self, 'session'):
                self.session['comic_layout'] = applied_layout
                save_session(self.session)
            self._update_layout_banner()

        effective_layout = applied_layout or parsed['effective_layout']
        created_card = None
        if create_png and parsed['recipe'] is not None:
            try:
                created_card = write_nai_png(parsed['recipe'], layout=effective_layout)
            except Exception as exc:
                self.owner.notice('生成 NAI 分镜卡 PNG 失败：' + str(exc), True)
                return None

        if save_to_session and hasattr(self, 'session'):
            msg = {
                'id': 'msg_' + uuid.uuid4().hex[:8],
                'role': 'assistant',
                'content': str(raw_text).strip(),
                'model': source_label,
                'created_at': time.time(),
            }
            if created_card is not None:
                msg['nai_png'] = created_card['path']
                msg['nai_summary'] = self._format_nai_summary(created_card['recipe'])
            if not self.session.get('messages') and self.session.get('title') in ('新创作会话', '未命名会话'):
                title_hint = (applied_layout or {}).get('name') or '外部 AI 分镜卡'
                self.session['title'] = ('导入：' + title_hint)[:18]
            self.session.setdefault('messages', []).append(msg)
            self.session = save_session(self.session)
            self._refresh_session_box()
            self._render_messages()
            self.workspace_tabs.setCurrentIndex(0)
        elif applied_layout is not None:
            self.workspace_tabs.setCurrentWidget(self.layout_studio)

        summary_bits = []
        if applied_layout is not None:
            summary_bits.append(f'分格已同步（{applied_layout["panel_count"]} 格）')
        if created_card is not None:
            summary_bits.append('已生成可拖拽 NAI 分镜卡 PNG')
        self.owner.notice('外部 AI 分镜卡导入完成：' + '，'.join(summary_bits))
        return {
            'layout': applied_layout,
            'card': created_card,
            'parsed': parsed,
        }

    def plan_layout_with_ai(self, story_text, preferred_count=0):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('正在生成回复，请稍候或先停止当前任务。')
        self._ensure_comic_preset()
        mode = self.current_layout_mode()
        if mode == 'off':
            mode = 'ai_auto'
            self._set_layout_mode('ai_auto')
        prompt = build_layout_planning_user_prompt(
            story_text,
            layout=self.layout_studio.layout_data(),
            mode=mode,
            preferred_count=preferred_count,
        )
        if not self.session.get('messages') and self.session.get('title') in ('新创作会话', '未命名会话'):
            snippet = story_text.splitlines()[0].strip()
            self.session['title'] = ('分格：' + snippet)[:18] + ('…' if len(snippet) > 15 else '')
        user_msg = {
            'id': 'msg_' + uuid.uuid4().hex[:8],
            'role': 'user',
            'content': prompt,
            'created_at': time.time(),
        }
        self.session.setdefault('messages', []).append(user_msg)
        self.session = save_session(self.session)
        self._refresh_session_box()
        self._render_messages()
        self._pending_auto_apply_layout = True
        self.layout_studio.set_ai_busy(True)
        self._start_request(attach_image_path='')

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
            tip_lines = ['当前会强制注入以下角色预设（悬停核对）：']
            for c in chars:
                tag_txt = c.get('appearance_tags') or '（未填外观标签）'
                tip_lines.append(f'• {c["name"]}：{tag_txt}')
            self.context_status.setToolTip('\n'.join(tip_lines))
        else:
            parts.append('未勾选出场角色')
            self.context_status.setToolTip('在右侧「预设/角色」勾选角色复选框即可自动注入外观标签与人设')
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
        self._sync_layout_from_session()
        self._render_messages()

    def create_session(self):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('请先停止当前生成再新建会话。')
        char_ids = [c['id'] for c in self.selected_characters()]
        self.session = save_session(new_session(preset_id=self.current_preset()['id'], character_ids=char_ids))
        self._refresh_session_box()
        self._refresh_character_list()
        self._sync_layout_from_session()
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
        self._sync_layout_from_session()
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
            'apply_layout': self.apply_layout_from_reply,
            'copy_nai': self._copy_nai_text,
            'nai_png': self._open_nai_png_dialog,
            'reveal_png': self._reveal_png,
            'save_png_as': self._save_png_as,
            'inspect_png': self._inspect_png_in_prompts,
            'vocab': self._show_vocab_check,
            'continue': self._continue_message,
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
            el.addWidget(label('NovelAI V5 漫画分格编辑器 · 分镜提示词 · 对白翻译助手', 'Section'))
            tip = label(
                '• 切换到「分格画布编辑器」可从 16 套标准漫画模板中挑选、创建空白画布自由绘制/刀切分格，或输入剧情让 AI 自动选格并落盘。\n'
                '• 锁定分格后，每格的归一化坐标、像素尺寸、方位与 NAI 5×5 锚点（A1–E5）会自动注入系统提示词，告别盲目抽卡。\n'
                '• 在右侧「预设/角色」中勾选出场角色可固定外观与口癖；独立后台线程运行，不阻塞超分、编辑与视频任务。',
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

    @staticmethod
    def _format_nai_summary(recipe):
        c_count = len(recipe.get('characters', []))
        coord_txt = '含 Custom 坐标' if (recipe.get('use_coords') and c_count) else '自动定位'
        return f'{recipe["width"]}×{recipe["height"]} · {c_count} 个角色槽（{coord_txt}）· Steps {recipe["steps"]} / CFG {recipe["scale"]}'

    def _active_comic_layout_for_card(self):
        if self._is_non_comic_builtin() or self.current_layout_mode() == 'off':
            return None
        layout = self.layout_studio.layout_data()
        return layout if layout.get('panels') else None

    def _recipe_from_existing_png(self, png_path):
        try:
            report = inspect_image(png_path)
            records = report.get('records') or []
            if not records:
                return None
            rec = records[0]
            settings = rec.get('settings') or {}
            chars = []
            for idx, ch in enumerate(rec.get('characters') or [], 1):
                centers = ch.get('centers') or []
                x = centers[0].get('x', 0.5) if centers and isinstance(centers[0], dict) else 0.5
                y = centers[0].get('y', 0.5) if centers and isinstance(centers[0], dict) else 0.5
                chars.append({
                    'label': f'Character {idx}',
                    'prompt': ch.get('prompt', ''),
                    'uc': ch.get('negative_prompt', ''),
                    'x': x,
                    'y': y,
                })
            return normalize_recipe({
                'base_prompt': rec.get('prompt', ''),
                'uc': rec.get('negative_prompt', ''),
                'width': settings.get('width', 832),
                'height': settings.get('height', 1216),
                'steps': settings.get('steps', 28),
                'scale': settings.get('scale', 5.5),
                'use_coords': bool(chars),
                'characters': chars,
            })
        except Exception:
            return None

    def _open_nai_png_dialog(self, index):
        msgs = self.session.get('messages', [])
        if not 0 <= index < len(msgs):
            return
        msg = msgs[index]
        active_layout = self._active_comic_layout_for_card()
        recipe = None
        if msg.get('nai_png') and Path(msg['nai_png']).is_file():
            recipe = self._recipe_from_existing_png(msg['nai_png'])
        if recipe is None:
            recipe = parse_nai_recipe(msg.get('content', ''), layout=active_layout)
        if recipe is None:
            recipe = normalize_recipe({'base_prompt': to_nai_format(msg.get('content', '')), 'uc': DEFAULT_UC, 'characters': []}, layout=active_layout)
        dlg = NaiCardDialog(self, recipe, layout=active_layout)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                created = write_nai_png(dlg.recipe(), destination=msg.get('nai_png') or None, layout=active_layout)
            except Exception as exc:
                return self.owner.notice('生成 NAI 元数据 PNG 失败：' + str(exc), True)
            msg['nai_png'] = created['path']
            msg['nai_summary'] = self._format_nai_summary(created['recipe'])
            self.session = save_session(self.session)
            self._render_messages()
            self.owner.notice('已更新 NAI 元数据导入图，按住缩略图可直接拖进 NovelAI 官网。')

    def _reveal_png(self, path):
        p = Path(path)
        if not p.is_file():
            return self.owner.notice('该 PNG 文件不存在，可重新生成。')
        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', str(p.resolve())])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent.resolve())))

    def _save_png_as(self, path):
        src = Path(path)
        if not src.is_file():
            return self.owner.notice('该 PNG 文件不存在，可重新生成。')
        target, _ = QFileDialog.getSaveFileName(self, '另存 NAI 元数据导入图', src.name, 'PNG (*.png)')
        if target:
            try:
                if Path(target).suffix.lower() != '.png':
                    target += '.png'
                shutil.copy2(src, target)
                self.owner.notice('已保存 NAI 元数据 PNG：' + Path(target).name)
            except Exception as exc:
                self.owner.notice('保存失败：' + str(exc), True)

    def _inspect_png_in_prompts(self, path):
        if not Path(path).is_file():
            return self.owner.notice('该 PNG 文件不存在。')
        self.owner.set_image(path)
        self.owner.navigate('prompts')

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

    def _continue_message(self, index):
        if self.worker is not None and self.worker.isRunning():
            return self.owner.notice('正在生成回复，请稍候或先停止。')
        msgs = self.session.get('messages', [])
        if not 0 <= index < len(msgs) or msgs[index].get('role') != 'assistant':
            return
        self.session['messages'] = msgs[:index + 1]
        self.session = save_session(self.session)
        self._render_messages()
        self._start_request(attach_image_path='', continue_index=index)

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

    def _start_request(self, attach_image_path='', continue_index=None):
        provider = self.provider.currentText()
        selected_chars = self.selected_characters()
        opt = {
            **self.profile(),
            'provider': provider,
            'stream': self.stream_check.isChecked(),
            'temperature': self.temperature.value(),
            'top_p': self.top_p.value(),
            'max_output_tokens': self.max_tokens.value(),
            'max_turns': self.max_turns.value(),
            'attach_image_path': attach_image_path,
            'examples': list(self.current_examples),
            'post_history': self.post_history.toPlainText().strip(),
            'characters': selected_chars,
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

        sys_prompt = build_system_prompt(
            self.system_prompt.toPlainText(),
            selected_chars,
            layout=self.layout_studio.layout_data(),
            layout_mode=self.current_layout_mode(),
            templates=self.layout_studio.all_templates(),
        )
        payload_messages = [
            {'role': m['role'], 'content': m['content']}
            for m in self.session.get('messages', [])
        ]
        self.continue_target_index = continue_index
        if continue_index is not None:
            payload_messages.append({
                'role': 'user',
                'content': '请紧接上一条助手回复的末尾继续往下写，保持格式一致，不要重复已经写过的内容。',
            })

        # Prepare live streaming placeholder card
        placeholder = {
            'id': 'msg_' + uuid.uuid4().hex[:8],
            'role': 'assistant',
            'content': '正在续写…' if continue_index is not None else '正在连接模型…',
            'reasoning': '',
            'model': opt['model'] or provider,
            'created_at': time.time(),
        }
        self.streaming_content = ''
        self.streaming_reasoning = ''
        self.streaming_card = MessageCard(
            placeholder,
            len(self.session['messages']),
            self._card_callbacks(),
            streaming=True,
        )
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
        auto_apply = self._pending_auto_apply_layout
        self._pending_auto_apply_layout = False
        continue_idx = self.continue_target_index
        self.continue_target_index = None
        self.layout_studio.set_ai_busy(False)
        content = result.get('content') or self.streaming_content
        reasoning = result.get('reasoning') or self.streaming_reasoning
        upstream = str(result.get('provider') or '')
        nai_generated = False

        if auto_apply and content.strip():
            applied = self.apply_layout_from_reply(content, switch_to_studio=True)
            if not applied:
                self.owner.notice('AI 回复未包含可解析的 rk-comic-layout JSON，请在对话页查看或重试。')

        if content.strip() or reasoning.strip():
            msgs = self.session.setdefault('messages', [])
            if continue_idx is not None and 0 <= continue_idx < len(msgs) and msgs[continue_idx].get('role') == 'assistant':
                existing = msgs[continue_idx].get('content', '')
                sep = '\n' if (existing and not existing.endswith('\n') and content and not content.startswith('\n')) else ''
                msgs[continue_idx]['content'] = existing + sep + content
                if reasoning:
                    old_r = msgs[continue_idx].get('reasoning', '')
                    msgs[continue_idx]['reasoning'] = (old_r + '\n' + reasoning).strip()
                msgs[continue_idx]['stopped'] = bool(result.get('stopped'))
                msgs[continue_idx]['truncated'] = bool(result.get('truncated'))
                if upstream:
                    msgs[continue_idx]['provider'] = upstream
                target_msg = msgs[continue_idx]
            else:
                target_msg = {
                    'id': 'msg_' + uuid.uuid4().hex[:8],
                    'role': 'assistant',
                    'content': content,
                    'reasoning': reasoning,
                    'model': result.get('model') or self.model.text().strip(),
                    'provider': upstream,
                    'stopped': bool(result.get('stopped')),
                    'truncated': bool(result.get('truncated')),
                    'created_at': time.time(),
                }
                msgs.append(target_msg)
            if self.auto_nai_png.isChecked() and not result.get('stopped'):
                active_layout = self._active_comic_layout_for_card()
                recipe = parse_nai_recipe(target_msg.get('content', ''), layout=active_layout)
                preset_id = self.current_preset().get('id')
                if recipe and (
                    recipe['characters']
                    or preset_id in ('nai_v5_comic', 'nai_v5_single')
                    or '```nai-json' in target_msg.get('content', '').lower()
                ):
                    try:
                        created = write_nai_png(recipe, destination=target_msg.get('nai_png') or None, layout=active_layout)
                        target_msg['nai_png'] = created['path']
                        target_msg['nai_summary'] = self._format_nai_summary(created['recipe'])
                        nai_generated = True
                    except Exception:
                        pass
            self.session = save_session(self.session)
            self._refresh_session_box()
        self._render_messages()
        usage = result.get('usage') or {}
        out_tok = usage.get('output_tokens', usage.get('completion_tokens'))
        parts = ['已停止并保留已生成内容' if result.get('stopped') else '回复完成']
        if result.get('truncated'):
            parts.append('触及上限被截断（可点卡片「续写」）')
        if nai_generated:
            parts.append('已自动生成 NAI 元数据 PNG')
        if upstream:
            parts.append('节点 ' + upstream)
        if out_tok is not None:
            parts.append(f'输出 {out_tok} token')
        self.chat_status.setText(' · '.join(parts))

    def _on_failed(self, error_text):
        self.streaming_card = None
        self._pending_auto_apply_layout = False
        self.continue_target_index = None
        self.layout_studio.set_ai_busy(False)
        self._render_messages()
        self.chat_status.setText('请求未完成：' + error_text)
        self.owner.notice(error_text, True)

    def _on_worker_finished(self, worker):
        if self.worker is worker:
            self.worker = None
        worker.deleteLater()
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.layout_studio.set_ai_busy(False)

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
