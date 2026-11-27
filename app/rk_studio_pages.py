"""Workspace pages styled with the Spotify-inspired Design System."""
import json
import random
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QLabel, QLineEdit, QComboBox, QSpinBox, QPlainTextEdit,
                               QCheckBox, QScrollArea, QSplitter, QTableWidget, QHeaderView,
                               QAbstractItemView, QListWidget, QListWidgetItem, QTreeWidget,
                               QTreeWidgetItem)
from rk_qt_widgets import (MotionButton, DropCanvas, FoldSection, CollapsibleInspector,
                           label, card, divider, field_block)
from rk_catalog import PRESETS
from rk_icons import button_icon
import nai_metadata_tool as core


def button(text, callback, primary=False, variant=None):
    value = MotionButton(text, primary=primary, variant=variant)
    glyph = button_icon(text)
    if glyph:
        value.set_glyph(glyph)
    value.clicked.connect(callback)
    return value


def row(*widgets, stretch_end=False):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget)
    if stretch_end:
        layout.addStretch()
    return layout


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFrameShape(QFrame.Shape.NoFrame)
    return area


def inspector_shell(body_widget, *footer_widgets):
    """Wrap a scrollable inspector form with a cleanly separated ActionFooter."""
    container = QFrame()
    container.setObjectName('Inspector')
    outer = QVBoxLayout(container)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    area = scroll(body_widget)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    body_widget.setMinimumWidth(0)
    outer.addWidget(area, 1)
    if footer_widgets:
        footer = QFrame()
        footer.setObjectName('ActionFooter')
        fl = QVBoxLayout(footer)
        fl.setContentsMargins(14, 12, 14, 14)
        fl.setSpacing(8)
        for widget in footer_widgets:
            fl.addWidget(widget)
        outer.addWidget(footer)
    return container


class ModelList(QListWidget):
    def __init__(self, owner, multiple=True):
        super().__init__()
        self.owner = owner
        self.models = []
        self.multiple = multiple
        self.setMinimumHeight(148)
        self.refresh()

    def refresh(self):
        selected = {m['path'] for m in self.selected_models()} if self.models else set()
        self.clear()
        self.models = list(self.owner.models)
        for index, model in enumerate(self.models):
            item = QListWidgetItem(model['label'])
            item.setData(Qt.ItemDataRole.UserRole, model['path'])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            checked = model['path'] in selected or (not selected and index == 0)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.addItem(item)

    def selected_models(self):
        return [dict(m) for i, m in enumerate(self.models) if self.item(i).checkState() == Qt.CheckState.Checked]

    def restore(self, paths):
        for i, m in enumerate(self.models):
            self.item(i).setCheckState(Qt.CheckState.Checked if m['path'] in paths else Qt.CheckState.Unchecked)


class MetadataForm(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        s = owner.settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.mode = QComboBox()
        for text, key in [('只写个人声明', 'statement'), ('全部清除', 'clear'),
                          ('默认空参数', 'defaults'), ('自定义 JSON', 'custom')]:
            self.mode.addItem(text, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(s.get('mode', 'statement'))))
        layout.addWidget(self.mode)
        self.author = QLineEdit(s.get('author', ''))
        self.author.setPlaceholderText('署名（可留空）')
        layout.addWidget(self.author)
        self.statement = QPlainTextEdit(s.get('statement', '仅供欣赏，未经许可请勿转载。生成参数不公开。'))
        self.statement.setMaximumHeight(92)
        layout.addWidget(self.statement)
        self.editor = QPlainTextEdit(s.get('public_json', json.dumps(core.default_config(), ensure_ascii=False, indent=2)))
        self.editor.setMinimumHeight(120)
        layout.addWidget(self.editor)
        layout.addLayout(row(
            button('载入预设', owner.load_public_preset, variant='ghost'),
            button('保存预设', owner.save_public_preset, variant='ghost'),
            stretch_end=True,
        ))
        self.force = QCheckBox('额外清理全部通道最低位')
        self.force.setChecked(s.get('force', False))
        layout.addWidget(self.force)
        layout.addWidget(label('用于隐藏标记损坏的 PNG；相关通道最多变化 1/255。', 'Muted'))
        self.mode.currentIndexChanged.connect(self.update_fields)
        self.update_fields()

    def update_fields(self, *_):
        mode = self.mode.currentData()
        self.editor.setVisible(mode == 'custom')
        self.statement.setVisible(mode == 'statement')
        self.author.setVisible(mode == 'statement')

    def config(self):
        mode = self.mode.currentData()
        if mode == 'clear':
            return {}
        if mode == 'defaults':
            return core.default_config()
        if mode == 'custom':
            return core.validate_config(json.loads(self.editor.toPlainText()))
        text = self.statement.toPlainText().strip()
        data = {'Description': text, 'Comment': text} if text else {}
        if self.author.text().strip():
            data['Author'] = self.author.text().strip()
        return data


class EditPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        s = owner.settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter()
        layout.addWidget(splitter)

        # Left stage: streamlined toolbar + interactive canvas.
        view = QWidget()
        vl = QVBoxLayout(view)
        vl.setContentsMargins(0, 0, 8, 0)
        vl.setSpacing(10)
        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        tools.addWidget(button('导入图片', owner.choose_image, variant='secondary'))
        tools.addWidget(button('查看原图', lambda: owner.show_source(self.canvas), variant='ghost'))
        tools.addWidget(button('查看最新结果', lambda: owner.show_latest(self.canvas), variant='ghost'))
        tools.addStretch()
        vl.addLayout(tools)

        self.canvas = DropCanvas()
        self.canvas.filesDropped.connect(owner.drop_image)
        vl.addWidget(self.canvas, 1)

        self.caption = label('支持 PNG、JPG、WebP 等静态图片；滚轮缩放细节，双击复位。', 'Muted')
        vl.addWidget(self.caption)
        splitter.addWidget(view)

        # Right inspector: grouped sections + fixed pill action footer.
        body = QWidget()
        il = QVBoxLayout(body)
        il.setContentsMargins(16, 16, 16, 16)
        il.setSpacing(12)

        il.addWidget(label('编辑预设', 'GroupTitle'))
        self.preset = QComboBox()
        self.preset.addItems(list(PRESETS) + list(owner.custom_presets))
        il.addWidget(self.preset)

        self.prompt = QPlainTextEdit()
        self.prompt.setMinimumHeight(168)
        self.prompt.setPlaceholderText('描述你希望对图片做的具体操作…')
        il.addWidget(self.prompt)
        self.preset.currentTextChanged.connect(self.load_preset)
        saved = s.get('edit_preset', next(iter(PRESETS)))
        self.preset.setCurrentText(saved)
        self.load_preset(saved)
        self.prompt.setPlainText(s.get('edit_prompt', self.prompt.toPlainText()))

        il.addLayout(row(
            button('恢复预设', lambda: self.load_preset(self.preset.currentText()), variant='ghost'),
            button('存为我的预设', owner.save_edit_preset, variant='ghost'),
            stretch_end=True,
        ))
        il.addWidget(divider())

        il.addWidget(label('生成参数', 'GroupTitle'))
        self.resolution = QComboBox()
        self.resolution.addItems(['768', '1024', '1280', '1536', '2048'])
        self.resolution.setCurrentText(str(s.get('edit_resolution', '1024')))
        self.steps = QSpinBox()
        self.steps.setRange(1, 80)
        self.steps.setValue(int(s.get('edit_steps', 25)))
        pair = QHBoxLayout()
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(10)
        pair.addWidget(field_block('像素预算', self.resolution), 1)
        pair.addWidget(field_block('采样步数', self.steps), 1)
        il.addLayout(pair)

        self.seed = QLineEdit(str(s.get('edit_seed', 42)))
        self.seed.setPlaceholderText('0 ~ 2^64-1')
        rand_btn = button('随机', lambda: self.seed.setText(str(random.randint(1, 2**31 - 1))), variant='ghost')
        rand_btn.setFixedHeight(34)
        seed_row = QWidget()
        sr = QHBoxLayout(seed_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(6)
        sr.addWidget(self.seed, 1)
        sr.addWidget(rand_btn)
        il.addWidget(field_block('随机种子', seed_row))

        self.masks = QCheckBox('同时保存原图像素版与蒙版')
        self.masks.setChecked(s.get('edit_masks', True))
        il.addWidget(self.masks)
        il.addWidget(label('仅抠图/透明提取时使用；原图像素版不会擦掉压在主体上的文字。', 'Muted'))
        il.addWidget(divider())

        il.addWidget(label('输出设置', 'GroupTitle'))
        self.public = QCheckBox('使用批处理中的公开信息设置')
        self.public.setChecked(s.get('share_metadata', True))
        il.addWidget(self.public)
        self.output = QLineEdit()
        self.output.setPlaceholderText('原图目录 / outputs')
        self.output.editingFinished.connect(lambda: owner.set_output(self.output.text()))
        il.addWidget(self.output)
        il.addLayout(row(
            button('输出位置', owner.choose_output, variant='ghost'),
            button('打开目录', owner.open_output, variant='ghost'),
            stretch_end=True,
        ))
        il.addStretch()

        self.action = button('开始编辑', owner.run_edit, primary=True)
        owner.run_buttons.append(self.action)
        shell = inspector_shell(body, self.action)
        self.inspector = CollapsibleInspector(shell, '编辑参数', not s.get('edit_panel_collapsed', False))
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([820, 372])

    def load_preset(self, name):
        preset = {**PRESETS, **self.owner.custom_presets}.get(name)
        if preset:
            self.prompt.setPlainText(preset['prompt'])
            if hasattr(self, 'masks'):
                self.masks.setChecked(preset.get('mask', False))


class UpscalePage(QWidget):
    def __init__(self, owner):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        layout.addWidget(split)

        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 8, 0)
        ml.setSpacing(10)
        ml.addLayout(row(
            button('导入图片', owner.choose_image, variant='secondary'),
            button('同步对比结果', owner.compare_latest, variant='ghost'),
            stretch_end=True,
        ))
        self.canvas = DropCanvas()
        self.canvas.filesDropped.connect(owner.drop_image)
        ml.addWidget(self.canvas, 1)
        ml.addWidget(label('勾选一个模型直接超分，勾选多个模型即可自动对比细节表现。', 'Muted'))
        split.addWidget(main)

        body = QWidget()
        pl = QVBoxLayout(body)
        pl.setContentsMargins(16, 16, 16, 16)
        pl.setSpacing(12)
        pl.addWidget(label('超分模型', 'GroupTitle'))
        self.models = ModelList(owner)
        if owner.settings.get('single_model_paths'):
            self.models.restore(owner.settings['single_model_paths'])
        pl.addWidget(self.models)
        pl.addLayout(row(button('添加本地模型', owner.add_model, variant='ghost'), stretch_end=True))
        pl.addWidget(label('模型依次运行，避免同时占满显存；宽高按各模型固定倍率放大。', 'Muted'))
        pl.addWidget(divider())

        pl.addWidget(label('输出设置', 'GroupTitle'))
        self.output = QLineEdit()
        self.output.setPlaceholderText('原图目录 / outputs')
        self.output.editingFinished.connect(lambda: owner.set_output(self.output.text()))
        pl.addWidget(self.output)
        pl.addLayout(row(
            button('输出位置', owner.choose_output, variant='ghost'),
            button('打开目录', owner.open_output, variant='ghost'),
            stretch_end=True,
        ))
        self.public = QCheckBox('使用批处理中的公开信息设置')
        self.public.setChecked(owner.settings.get('upscale_share_metadata', owner.settings.get('share_metadata', True)))
        pl.addWidget(self.public)
        pl.addStretch()

        self.action = button('生成超分结果', owner.run_upscale, primary=True)
        owner.run_buttons.append(self.action)
        compare_btn = button('对比查看', owner.compare_latest, variant='secondary')
        shell = inspector_shell(body, self.action, compare_btn)
        self.inspector = CollapsibleInspector(shell, '超分模型', not owner.settings.get('upscale_panel_collapsed', False))
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([820, 372])


class BatchPage(QWidget):
    SORTS = {'文件修改时间': 'modified', '文件创建时间': 'created', '优先图片内日期': 'metadata', '文件名': 'name'}

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        s = owner.settings
        self.files = []
        self.source_folder = ''
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        top, tl = card()
        tools = QHBoxLayout()
        tools.addWidget(label('输入与输出', 'Section'))
        tools.addStretch()
        tools.addWidget(button('选择文件夹', owner.choose_batch_folder, variant='secondary'))
        tools.addWidget(button('选择 PNG 图片', owner.choose_batch_files, variant='ghost'))
        tl.addLayout(tools)
        self.source = label('尚未导入图片', 'Muted')
        tl.addWidget(self.source)

        line = QHBoxLayout()
        line.setSpacing(8)
        self.output = QLineEdit()
        self.output.setPlaceholderText('所选文件夹 / outputs')
        line.addWidget(self.output, 1)
        line.addWidget(button('输出目录', owner.choose_batch_output, variant='ghost'))
        tl.addLayout(line)

        opts = QHBoxLayout()
        opts.setSpacing(10)
        self.recursive = QCheckBox('包含子文件夹')
        self.recursive.setChecked(s.get('recursive', False))
        opts.addWidget(self.recursive)
        self.sort = QComboBox()
        self.sort.addItems(self.SORTS)
        opts.addWidget(self.sort)
        old = s.get('sort', '')
        mapped = next((name for name, key in self.SORTS.items() if key == old), None)
        if not mapped:
            mapped = '文件创建时间' if '创建' in old else '优先图片内日期' if '图片内' in old else '文件名' if old == '文件名' else '文件修改时间'
        self.sort.setCurrentText(mapped)
        self.descending = QCheckBox('从新到旧')
        self.descending.setChecked(s.get('descending', False))
        opts.addWidget(self.descending)
        opts.addStretch()
        opts.addWidget(button('更新预览', owner.preview_batch, variant='ghost'))
        tl.addLayout(opts)
        outer.addWidget(top)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)

        self.rename = FoldSection('重命名', s.get('rename', True))
        form = QGridLayout()
        form.setSpacing(10)
        self.prefix = QLineEdit(s.get('prefix', 'image_'))
        self.start = QSpinBox()
        self.start.setRange(0, 999999999)
        self.start.setValue(int(s.get('start_number', 1)))
        self.digits = QSpinBox()
        self.digits.setRange(1, 12)
        self.digits.setValue(int(s.get('digits', 4)))
        for col, (title, widget) in enumerate([('前缀', self.prefix), ('起始编号', self.start), ('补零位数', self.digits)]):
            form.addWidget(field_block(title, widget), 0, col)
        self.rename.form.addLayout(form)
        bl.addWidget(self.rename)

        self.upscale = FoldSection('超分', s.get('upscale_enabled', False))
        self.models = ModelList(owner)
        self.models.restore(s.get('batch_model_paths', [owner.models[0]['path']] if owner.models else []))
        self.upscale.form.addWidget(self.models)
        self.upscale.form.addWidget(label('保留原子文件夹结构；多个模型输出到 outputs/模型名/原子目录，每个模型只加载一次。', 'Muted'))
        bl.addWidget(self.upscale)

        self.metadata = FoldSection('改变元数据', s.get('metadata_enabled', True))
        self.meta = MetadataForm(owner)
        self.metadata.form.addWidget(self.meta)
        bl.addWidget(self.metadata)

        bl.addWidget(label('仅重命名时原样复制 PNG。取消“改变元数据”后，超分只保留原有 PNG 文本字段，不保留隐藏副本。', 'Muted'))

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['原文件', '输出位置', '模型', '状态'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(210)
        self.table.setAlternatingRowColors(True)
        bl.addWidget(self.table)
        bl.addLayout(row(
            button('查看所选原图元数据', owner.inspect_selected, variant='ghost'),
            button('打开输出目录', lambda: owner.open_folder(self.output.text()), variant='ghost'),
            stretch_end=True,
        ))
        self.area = scroll(body)
        outer.addWidget(self.area, 1)

        foot = QHBoxLayout()
        self.count = label('可组合多个操作，运行前会重新生成计划。', 'Muted')
        foot.addWidget(self.count, 1)
        self.action = button('运行批处理', owner.run_batch, primary=True)
        foot.addWidget(self.action)
        outer.addLayout(foot)
        owner.run_buttons.append(self.action)

    def naming(self):
        return dict(
            sort=self.SORTS[self.sort.currentText()],
            descending=self.descending.isChecked(),
            prefix=self.prefix.text(),
            start=self.start.value(),
            digits=self.digits.value(),
            rename=self.rename.toggle.isChecked(),
        )

    def focus_section(self, name):
        section = {'rename': self.rename, 'upscale': self.upscale, 'metadata': self.metadata}[name]
        section.toggle.setChecked(True)
        self.area.ensureWidgetVisible(section, 0, 20)
        section.toggle.setFocus()


class SettingsPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        s = owner.settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(12)

        panel, pl = card('运行环境与计算资源', '超分直接调用本地推理进程，Qwen 与视频复用本机 ComfyUI 服务。')
        self.python = QLineEdit(s.get('upscale_python', owner.default_python))
        self.tile = QSpinBox()
        self.tile.setRange(64, 1024)
        self.tile.setValue(int(s.get('upscale_tile', 256)))
        self.device = QComboBox()
        self.device.addItems(['自动（优先 NVIDIA 显卡）', 'CPU'])
        self.device.setCurrentText(s.get('upscale_device', '自动（优先 NVIDIA 显卡）'))
        self.comfy = QLineEdit(s.get('comfy_home', str(Path.home() / 'ComfyUI-aki-v3/ComfyUI')))
        self.url = QLineEdit(s.get('service_url', 'http://127.0.0.1:8190'))
        self.auto = QCheckBox('按需启动本机 Qwen 编辑服务')
        self.auto.setChecked(s.get('auto_service', True))
        self.reduce_motion = QCheckBox('减少界面过渡动效')
        self.reduce_motion.setChecked(s.get('reduce_motion', False))

        pl.addWidget(field_block('Python 环境', self.python))
        grid = QHBoxLayout()
        grid.setSpacing(12)
        grid.addWidget(field_block('超分分块大小（px）', self.tile), 1)
        grid.addWidget(field_block('计算设备', self.device), 2)
        pl.addLayout(grid)
        pl.addWidget(field_block('ComfyUI 目录', self.comfy))
        pl.addWidget(field_block('本机 Qwen 服务地址', self.url))
        pl.addWidget(self.auto)
        pl.addWidget(self.reduce_motion)
        pl.addWidget(label('处理结束后释放模型；关闭编辑器仅关闭它自己启动的服务进程。', 'Muted'))
        cl.addWidget(panel)

        info, il = card('可扩展工作台', '所有功能共用统一导航、任务进度与本地加密密钥存储。')
        il.addLayout(row(button('打开工具目录', lambda: owner.open_folder(str(owner.base)), variant='secondary'), stretch_end=True))
        cl.addWidget(info)
        cl.addStretch()
        layout.addWidget(scroll(content))


class LibraryPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(label('结果保留在本机。双击打开文件，按住 Ctrl 多选可进入同步细节对比。', 'Muted'), 1)
        top.addWidget(button('对比所选结果', owner.compare_library, variant='secondary'))
        top.addWidget(button('继续编辑所选', owner.edit_library_selection, variant='ghost'))
        layout.addLayout(top)

        self.table = QTreeWidget()
        self.table.setHeaderLabels(['结果 / 操作', '尺寸', '耗时', '保存位置'])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setRootIsDecorated(False)
        self.table.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.header().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.table.itemDoubleClicked.connect(lambda item, _: owner.open_folder(item.data(0, Qt.ItemDataRole.UserRole)['path']))

    def refresh(self):
        self.table.clear()
        for entry in reversed(self.owner.history):
            size = entry.get('size', [])
            seconds = entry.get('seconds')
            sec_text = f'{seconds} s' if seconds is not None else '—'
            item = QTreeWidgetItem([entry.get('label', '结果'), ' × '.join(map(str, size)), sec_text, entry['path']])
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            self.table.addTopLevelItem(item)
