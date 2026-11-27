"""Optional local references and compact animated parameter sections."""
from pathlib import Path
from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QLabel, QLineEdit, QCheckBox, QDoubleSpinBox, QFileDialog)
from rk_studio_pages import button, row
from rk_qt_widgets import label, Motion, field_block


class FoldSection(QFrame):
    """Collapsible neutral card aligned with the global Design System."""

    def __init__(self, title, expanded=False):
        super().__init__()
        self.setObjectName('SubCard')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 8)
        layout.setSpacing(6)
        self.header = button('', self.toggle, variant='ghost')
        self.header.setMinimumHeight(32)
        self.title = title
        self.expanded = expanded
        layout.addWidget(self.header)
        self.body = QWidget()
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(2, 4, 2, 2)
        self.content.setSpacing(8)
        layout.addWidget(self.body)
        self.anim = QPropertyAnimation(self.body, b'maximumHeight', self)
        self.anim.setDuration(180)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.finished.connect(self.finish)
        self.finish()

    def toggle(self):
        self.anim.stop()
        height = self.body.height() if self.expanded else 0
        self.expanded = not self.expanded
        self.body.show()
        self.header.setText(self.title)
        self.header.set_glyph('chevron-down' if self.expanded else 'chevron-right')
        if not Motion.enabled:
            self.finish()
            return
        self.anim.setStartValue(height)
        self.anim.setEndValue(self.body.sizeHint().height() if self.expanded else 0)
        self.anim.start()

    def finish(self):
        self.body.setVisible(self.expanded)
        self.body.setMaximumHeight(16777215 if self.expanded else 0)
        self.header.setText(self.title)
        self.header.set_glyph('chevron-down' if self.expanded else 'chevron-right')


class ImageReference(QWidget):
    def __init__(self, data, owner):
        super().__init__()
        self.path = data['path']
        self.owner = owner
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 6)
        layout.setSpacing(6)
        line = QHBoxLayout()
        self.enabled = QCheckBox()
        self.enabled.setChecked(data.get('enabled', True))
        self.enabled.toggled.connect(owner.update_labels)
        line.addWidget(self.enabled)
        thumb = QLabel()
        pix = QPixmap(self.path)
        thumb.setPixmap(pix.scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        thumb.setFixedSize(48, 48)
        thumb.setStyleSheet('background: #242424; border-radius: 6px;')
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.addWidget(thumb)
        self.caption = label('')
        self.caption.setToolTip(self.path)
        line.addWidget(self.caption, 1)
        line.addWidget(button('移除', lambda: owner.remove_image(self), variant='ghost'))
        layout.addLayout(line)
        self.description = QLineEdit(data.get('description', ''))
        self.description.setPlaceholderText('这张图用于什么？例如：同一角色正脸，仅参考五官与发饰')
        layout.addWidget(self.description)

    def data(self):
        return dict(path=self.path, enabled=self.enabled.isChecked(), description=self.description.text().strip())


class MediaReference(QWidget):
    def __init__(self, kind, data):
        super().__init__()
        self.kind = kind
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.enabled = QCheckBox('启用' + ('动作参考视频' if kind == 'video' else '声音参考音频'))
        self.enabled.setChecked(data.get('enabled', False))
        layout.addWidget(self.enabled)
        self.path = QLineEdit(data.get('path', ''))
        self.path.setPlaceholderText('选择本地视频' if kind == 'video' else '选择本地音频或含音轨的视频')
        layout.addLayout(row(self.path, button('浏览', self.choose, variant='ghost')))

        grid = QGridLayout()
        grid.setSpacing(8)
        self.start = QDoubleSpinBox()
        self.start.setRange(0, 86400)
        self.start.setSuffix(' 秒')
        self.start.setValue(data.get('start', 0))
        self.duration = QDoubleSpinBox()
        self.duration.setRange(0.25, 15)
        self.duration.setSuffix(' 秒')
        self.duration.setValue(data.get('duration', 5))
        grid.addWidget(field_block('片段起点', self.start), 0, 0)
        grid.addWidget(field_block('参考片段长度', self.duration), 0, 1)
        layout.addLayout(grid)

        self.description = QLineEdit(data.get('description', ''))
        self.description.setPlaceholderText('例如：只参考眨眼和头部节奏，不参考人物外观' if kind == 'video' else '例如：参考语气和节奏，保持相同台词')
        layout.addWidget(self.description)
        layout.addWidget(label(
            '只取所选片段，视频统一 24fps 且不带原音轨；声音可在下面单独添加。'
            if kind == 'video' else
            '音频作为生成参考，不是直接叠加原音轨；不能保证逐字复现或精确同步。',
            'Muted',
        ))
        self.enabled.toggled.connect(self.update_enabled)
        self.update_enabled()

    def choose(self):
        filters = '视频 (*.mp4 *.mov *.mkv *.webm *.avi)' if self.kind == 'video' else '音频/视频 (*.wav *.mp3 *.flac *.m4a *.ogg *.mp4 *.mov *.mkv *.webm)'
        path, _ = QFileDialog.getOpenFileName(self, '选择参考素材', '', filters)
        if path:
            self.path.setText(path)
            self.enabled.setChecked(True)

    def update_enabled(self):
        for widget in (self.path, self.start, self.duration, self.description):
            widget.setEnabled(self.enabled.isChecked())

    def data(self):
        return dict(
            enabled=self.enabled.isChecked(),
            path=self.path.text().strip(),
            start=self.start.value(),
            duration=self.duration.value(),
            description=self.description.text().strip(),
        )


class MiniMaxReferences(QWidget):
    changed = Signal()

    def __init__(self, config):
        super().__init__()
        self.images = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        layout.addWidget(label('参考素材', 'Section'))
        layout.addWidget(label('全部为可选项，仅用于本地 MiniMax。主工作区导入的图片始终为 <Picture 1>；额外图片按启用顺序编号。', 'Muted'))

        self.primary = QLineEdit(config.get('primary_description', ''))
        self.primary.setPlaceholderText('例如：主角色、当前服装、原画风与构图')
        layout.addWidget(field_block('<Picture 1> · 主图用途', self.primary))

        images = FoldSection('人物参考图', True)
        layout.addWidget(images)
        self.image_layout = images.content
        self.image_layout.addLayout(row(button('添加人物参考图', self.choose_images, variant='secondary'), stretch_end=True))
        self.empty = label('可添加正脸、侧面、背面或服装细节图；只添加与本次任务有关的图片。', 'Muted')
        self.image_layout.addWidget(self.empty)
        for ref in config.get('reference_images', []):
            self.add_image(ref)

        video = FoldSection('动作参考视频', config.get('reference_video', {}).get('enabled', False))
        self.video = MediaReference('video', config.get('reference_video', {}))
        video.content.addWidget(self.video)
        layout.addWidget(video)

        audio = FoldSection('参考音频', False)
        self.audio = MediaReference('audio', config.get('reference_audio', {}))
        audio.content.addWidget(self.audio)
        layout.addWidget(audio)

        self.mapping = label('', 'Muted')
        layout.addWidget(self.mapping)
        layout.addStretch()
        for ref in (self.video, self.audio):
            ref.enabled.toggled.connect(self.update_labels)
            ref.path.textChanged.connect(self.update_labels)
        self.update_labels()

    def choose_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, '选择人物参考图', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp)')
        for path in paths:
            self.add_image(dict(path=path, enabled=True))
        self.update_labels()

    def add_image(self, data):
        if not data.get('path'):
            return
        widget = ImageReference(data, self)
        self.images.append(widget)
        self.image_layout.addWidget(widget)

    def remove_image(self, widget):
        self.images.remove(widget)
        self.image_layout.removeWidget(widget)
        widget.deleteLater()
        self.update_labels()

    def update_labels(self, *_):
        index = 2
        for item in self.images:
            active = item.enabled.isChecked()
            item.caption.setText((f'<Picture {index}>' if active else '未启用') + ' · ' + Path(item.path).name)
            if active:
                index += 1
        self.empty.setVisible(not self.images)
        if hasattr(self, 'mapping'):
            self.mapping.setText('说明会自动随提示词发送：<Picture 1> 为主图，后续为启用的附图；动作视频为 <Video 1>，独立音频为 <Audio 1>。')
            self.changed.emit()

    def data(self):
        return dict(
            primary_description=self.primary.text().strip(),
            reference_images=[r.data() for r in self.images],
            reference_video=self.video.data(),
            reference_audio=self.audio.data(),
        )
