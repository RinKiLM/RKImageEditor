"""RKImageEditor: unified dark desktop shell, feature registry, and task lifecycle."""
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (Qt, QThread, Signal, QTimer, QPropertyAnimation,
                            QVariantAnimation, QEasingCurve, QUrl, QPoint)
from PySide6.QtGui import (QPixmap, QFont, QFontDatabase, QColor, QPalette,
                           QDesktopServices, QKeySequence, QShortcut, QPainter, QPainterPath)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QHBoxLayout,
                               QVBoxLayout, QLabel, QProgressBar, QFileDialog, QMessageBox,
                               QInputDialog, QDialog, QPlainTextEdit, QTableWidgetItem,
                               QLineEdit, QTextEdit)
from PIL import Image

import nai_metadata_tool as core
from nai_upscale import default_python
from rk_catalog import BASE, PRESETS, model_entries
from rk_qwen import ComfyBridge
from rk_monitor import Telemetry, metric
from rk_pipeline import plan_batch, execute_batch, execute_upscale
from rk_qt_widgets import Motion, MotionButton, FadeStack, STYLE, ToastBanner, label
from rk_icons import app_icon
from rk_window_theme import apply_titlebar, install_dialog_theme
from rk_qt_compare import CompareDialog
from rk_qt_monitor import MonitorDialog
from rk_studio_pages import EditPage, UpscalePage, BatchPage, SettingsPage, LibraryPage, button, row
from rk_prompt_page import PromptPage
from rk_video_page import VideoPage
from rk_chat_page import ChatPage
from rk_comic_page import ComicPage


def read_data(path, default):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def parse_seed(text):
    raw = str(text).strip()
    if not raw:
        raise ValueError('种子不能为空，请填写 0 到 2^64−1 之间的整数。')
    try:
        seed = int(raw)
    except ValueError:
        raise ValueError('种子必须是整数，例如 42。') from None
    if not 0 <= seed < 2**64:
        raise ValueError('种子应在 0 到 2^64−1 之间。')
    return seed


def rounded_pixmap(pixmap, size=44, radius=8):
    if pixmap.isNull():
        return pixmap
    scaled = pixmap.scaled(
        size, size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - size) // 2)
    y = max(0, (scaled.height() - size) // 2)
    cropped = scaled.copy(x, y, size, size)
    result = QPixmap(size, size)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return result


@dataclass
class FeatureSpec:
    key: str
    title: str
    subtitle: str
    builder: object
    group: str = '工作台'


class TaskThread(QThread):
    event = Signal(object)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, work, stop, parent=None):
        super().__init__(parent)
        self.work = work
        self.stop = stop

    def run(self):
        try:
            self.completed.emit(self.work(self.event.emit, self.stop))
        except Exception as exc:
            self.failed.emit(str(exc))


class StudioWindow(QMainWindow):
    def __init__(self, start_telemetry=True):
        super().__init__()
        self.base = BASE
        self.default_python = default_python()
        self.settings = read_data(BASE / 'rk_settings.json', {})
        self.custom_presets = read_data(BASE / 'rk_presets.json', {})
        self.custom_models = self._dedupe_paths(self.settings.get('custom_models', []))
        self.models = model_entries(self.custom_models)
        self.history = read_data(BASE / 'rk_history.json', [])[-60:]
        self.latest = []
        self.source = ''
        self.output = ''
        self.bridges = {}
        self.run_buttons = []
        self.features = {}
        self.nav_buttons = {}
        self.dialogs = []
        self.busy = False
        self.active_task_kind = ''
        self.thread = None
        self.stop = threading.Event()
        self.pending_close = False
        self.plan = []
        self.telemetry = Telemetry() if start_telemetry else None
        self.monitor = None
        Motion.enabled = not self.settings.get('reduce_motion', False)

        self.setWindowTitle('RK图像编辑器 4.7.1')
        self.setWindowIcon(app_icon())
        self.resize(1480, 960)
        self.setMinimumSize(1100, 740)
        self.setStyleSheet(STYLE)

        self.build_shell()
        self.toast = ToastBanner(self)

        self.batch = BatchPage(self)
        self.editor = EditPage(self)
        self.upscaler = UpscalePage(self)
        self.library = LibraryPage(self)
        self.preferences = SettingsPage(self)

        self.register_feature(FeatureSpec('edit', '单图编辑', 'Qwen 预设、自定义操作与可继续编辑的结果', lambda _: self.editor))
        self.register_feature(FeatureSpec('upscale', '超分与对比', '同一张图，比较不同模型的细节表现', lambda _: self.upscaler))
        self.prompts = PromptPage(self)
        self.register_feature(FeatureSpec('prompts', '提示词', '读取原图记录 · Danbooru 标签反推 · 视觉 API 与工作流', lambda _: self.prompts))
        self.chat = ChatPage(self)
        self.register_feature(FeatureSpec('chat', '创作助手', 'NovelAI V5 漫画分镜 · 对白翻译 · 人物预设', lambda _: self.chat))
        self.comic = ComicPage(self)
        self.register_feature(FeatureSpec('comic', '漫画工坊', '按册编辑 · 角色多套服装 · Danbooru 词典转译', lambda _: self.comic))
        self.video = VideoPage(self)
        self.register_feature(FeatureSpec('video', '图生视频', 'Wan / MiniMax H3 本地生成 · Grok · Seedance', lambda _: self.video))
        self.register_feature(FeatureSpec('batch', '批处理', '组合重命名、超分和元数据操作', lambda _: self.batch, '批处理'))
        self.build_batch_navigation()
        self.register_feature(FeatureSpec('library', '近期结果', '从已有结果继续创作，或加入同步对比', lambda _: self.library))
        self.register_feature(FeatureSpec('settings', '设置与扩展', '计算资源、运行环境与使用体验', lambda _: self.preferences))

        self.nav_insert = self.nav_layout.count()
        self.nav_layout.addStretch()
        self.build_profile()

        self.preferences.reduce_motion.toggled.connect(self.set_reduce_motion)
        self.navigate('edit')
        self.library.refresh()
        self.sidebar_compact = False
        if self.settings.get('sidebar_compact', False):
            self.toggle_sidebar(animate=False)

        self.paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        self.paste_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self.paste_shortcut.activated.connect(self.paste_image_from_clipboard)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_metrics)
        self.timer.start(1000)

    @staticmethod
    def _dedupe_paths(paths):
        seen, unique = set(), []
        for raw in paths:
            if not raw:
                continue
            key = str(Path(raw)).casefold()
            if key not in seen:
                seen.add(key)
                unique.append(str(raw))
        return unique

    def build_shell(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(8, 8, 8, 0)
        outer.setSpacing(8)
        self.setCentralWidget(root)

        top = QHBoxLayout()
        top.setSpacing(8)
        outer.addLayout(top, 1)

        # Left navigation sidebar (Spotify library rail style).
        sidebar = QFrame()
        self.sidebar = sidebar
        sidebar.setObjectName('Sidebar')
        sidebar.setFixedWidth(220)
        self.nav_layout = QVBoxLayout(sidebar)
        self.nav_layout.setContentsMargins(10, 14, 10, 12)
        self.nav_layout.setSpacing(4)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 0, 0, 8)
        brand_row.setSpacing(8)
        self.brand = QWidget()
        brand_layout = QHBoxLayout(self.brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(9)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(BASE / 'assets/logo.png')).scaled(
            32, 32, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        ))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(32, 32)
        brand_layout.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(0)
        title_lbl = label('RK 图像编辑器', 'Section')
        title_lbl.setWordWrap(False)
        brand_text.addWidget(title_lbl)
        sub_lbl = label('RKImageEditor', 'Muted')
        sub_lbl.setStyleSheet('font-size: 11px; color: #7e7e7e;')
        sub_lbl.setWordWrap(False)
        brand_text.addWidget(sub_lbl)
        brand_layout.addLayout(brand_text)
        brand_row.addWidget(self.brand, 1)

        self.sidebar_toggle = MotionButton('', variant='ghost')
        self.sidebar_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.sidebar_toggle.set_glyph('panel-left')
        self.sidebar_toggle.set_compact(True)
        self.sidebar_toggle.setFixedSize(34, 34)
        self.sidebar_toggle.setToolTip('收起导航栏')
        self.sidebar_toggle.clicked.connect(self.toggle_sidebar)
        brand_row.addWidget(self.sidebar_toggle)
        self.nav_layout.addLayout(brand_row)

        self.nav_label = label('工作台', 'GroupTitle')
        self.nav_label.setContentsMargins(10, 6, 6, 4)
        self.nav_layout.addWidget(self.nav_label)
        top.addWidget(sidebar)

        self.sidebar_animation = QVariantAnimation(self)
        self.sidebar_animation.setDuration(190)
        self.sidebar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.sidebar_animation.valueChanged.connect(lambda value: self.sidebar.setFixedWidth(int(value)))

        # Main surface workspace.
        workspace = QFrame()
        workspace.setObjectName('Surface')
        wl = QVBoxLayout(workspace)
        wl.setContentsMargins(20, 16, 20, 14)
        wl.setSpacing(12)
        top.addWidget(workspace, 1)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 2)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.page_title = label('', 'Title')
        self.page_subtitle = label('', 'Muted')
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_subtitle)
        header.addLayout(titles, 1)
        wl.addLayout(header)

        self.stack = FadeStack()
        wl.addWidget(self.stack, 1)

        # Bottom Spotify-style Transport Bar (Now Working Media + Task Progress + System Pill).
        dock = QFrame()
        dock.setObjectName('TaskDock')
        dock.setFixedHeight(72)
        dl = QHBoxLayout(dock)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(16)

        # Left zone: current active image thumbnail + filename + resolution (like Spotify album art).
        media_box = QWidget()
        media_box.setMinimumWidth(220)
        media_box.setMaximumWidth(290)
        ml = QHBoxLayout(media_box)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        self.now_thumb = QLabel()
        self.now_thumb.setFixedSize(44, 44)
        self.now_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.now_thumb.setStyleSheet('background: #1c1c1c; border-radius: 7px; color: #5c5c5c; font-size: 11px;')
        self.now_thumb.setText('未载入')
        ml.addWidget(self.now_thumb)

        media_text = QVBoxLayout()
        media_text.setContentsMargins(0, 0, 0, 0)
        media_text.setSpacing(2)
        self.now_name = QLabel('尚未导入图片')
        self.now_name.setStyleSheet('color: #ffffff; font-size: 13px; font-weight: 600;')
        self.now_meta = QLabel('拖放图片或 Ctrl+V 粘贴')
        self.now_meta.setObjectName('Mono')
        self.now_meta.setStyleSheet('color: #8f8f8f; font-size: 11px;')
        media_text.addWidget(self.now_name)
        media_text.addWidget(self.now_meta)
        ml.addLayout(media_text, 1)
        dl.addWidget(media_box)

        # Center zone: task status + sleek progress bar.
        center_box = QWidget()
        cl = QVBoxLayout(center_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        self.state_icon = QLabel('●')
        self.state_icon.setStyleSheet('color: #1ed760; font-size: 11px;')
        status_row.addWidget(self.state_icon)
        self.task_title = QLabel('准备就绪')
        self.task_title.setStyleSheet('color: #ffffff; font-size: 12px; font-weight: 700;')
        status_row.addWidget(self.task_title)
        self.task_text = QLabel('选择图片，开始一次新的处理。')
        self.task_text.setStyleSheet('color: #a7a7a7; font-size: 12px;')
        status_row.addWidget(self.task_text, 1)
        cl.addLayout(status_row)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        cl.addWidget(self.progress)
        dl.addWidget(center_box, 1)

        # Right zone: task controls + compact live CPU/GPU pill button opening MonitorDialog.
        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setSpacing(6)

        self.cancel = MotionButton('停止', variant='ghost')
        self.cancel.set_glyph('stop')
        self.cancel.setFixedHeight(34)
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.stop_task)
        controls_row.addWidget(self.cancel)

        open_out = MotionButton('输出目录', variant='ghost')
        open_out.set_glyph('folder')
        open_out.setFixedHeight(34)
        open_out.clicked.connect(self.open_output)
        controls_row.addWidget(open_out)

        self.metrics_button = MotionButton('本机工作台', variant='pill')
        self.metrics_button.set_glyph('monitor')
        self.metrics_button.setFixedHeight(34)
        self.metrics_button.setToolTip('点击打开实时性能悬浮窗')
        self.metrics_button.setFont(QFont('Cascadia Mono', 9))
        self.metrics_button.clicked.connect(self.show_monitor)
        controls_row.addWidget(self.metrics_button)
        # Keep `self.metrics` alias for backwards compatibility with any caller/tests.
        self.metrics = self.metrics_button
        dl.addLayout(controls_row)

        outer.addWidget(dock)

    def register_feature(self, spec):
        if spec.key in self.features:
            raise ValueError('功能ID已注册：' + spec.key)
        page = spec.builder(self)
        self.features[spec.key] = (spec, page)
        self.stack.addWidget(page)
        text = {
            'edit': '单图编辑',
            'upscale': '超分与对比',
            'batch': '批处理  +',
            'library': '近期结果',
            'settings': '设置与扩展',
        }.get(spec.key, spec.title)
        nav = MotionButton(text, nav=True)
        nav.set_glyph(spec.key if spec.key in ('edit', 'upscale', 'batch', 'library', 'settings', 'prompts', 'chat', 'comic', 'video') else 'plus')
        nav.clicked.connect(lambda checked=False, key=spec.key: self.navigate(key))
        if hasattr(self, 'nav_insert'):
            self.nav_layout.insertWidget(self.nav_insert, nav)
            self.nav_insert += 1
        else:
            self.nav_layout.addWidget(nav)
        if getattr(self, 'sidebar_compact', False):
            nav.set_compact(True)
        self.nav_buttons[spec.key] = nav
        return page

    def build_batch_navigation(self):
        self.batch_children = QWidget()
        children = QVBoxLayout(self.batch_children)
        children.setContentsMargins(16, 2, 0, 4)
        children.setSpacing(3)
        self.batch_links = {}
        for key, title in [('rename', '重命名'), ('upscale', '超分'), ('metadata', '改变元数据')]:
            value = MotionButton(title, nav=True)
            value.setMinimumHeight(34)
            value.set_glyph(key)
            value.clicked.connect(lambda checked=False, name=key: self.navigate_batch(name))
            children.addWidget(value)
            self.batch_links[key] = value
        self.nav_layout.addWidget(self.batch_children)
        self.batch_children.setMaximumHeight(0)
        self.batch_animation = QPropertyAnimation(self.batch_children, b'maximumHeight', self)
        self.batch_animation.setDuration(190)
        self.batch_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.batch_open = False
        self.sidebar_compact = False

    def build_profile(self):
        self.profile_words = QFrame()
        self.profile_words.setStyleSheet('QFrame { background: #181818; border-radius: 8px; }')
        layout = QVBoxLayout(self.profile_words)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(2)
        title = label('离线优先 · 本地推理', 'Muted')
        title.setStyleSheet('color: #dcdcdc; font-size: 12px; font-weight: 600;')
        sub = label('原图永不覆盖 · 密钥本地加密', 'Muted')
        sub.setStyleSheet('color: #7d7d7d; font-size: 11px;')
        layout.addWidget(title)
        layout.addWidget(sub)
        self.nav_layout.addWidget(self.profile_words)

    def showEvent(self, event):
        super().showEvent(event)
        self.titlebar_results = apply_titlebar(self, QApplication.platformName())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'toast'):
            self.toast.reposition()

    def toggle_sidebar(self, checked=False, animate=True):
        self.sidebar_compact = not getattr(self, 'sidebar_compact', False)
        compact = self.sidebar_compact
        self.sidebar_toggle.setToolTip('展开导航栏' if compact else '收起导航栏')
        self.sidebar_toggle.set_glyph('panel-right' if compact else 'panel-left')
        for widget in (self.brand, self.nav_label, self.profile_words):
            widget.setVisible(not compact)
        for nav in self.nav_buttons.values():
            nav.set_compact(compact)
        self.batch_children.setVisible(not compact)
        self.sidebar_animation.stop()
        target = 68 if compact else 220
        if Motion.enabled and animate:
            self.sidebar_animation.setStartValue(self.sidebar.width())
            self.sidebar_animation.setEndValue(target)
            self.sidebar_animation.start()
        else:
            self.sidebar.setFixedWidth(target)

    def navigate(self, key):
        previous = getattr(self, 'current_feature', None)
        spec, page = self.features[key]
        self.stack.show_page(page)
        self.page_title.setText(spec.title)
        self.page_subtitle.setText(spec.subtitle)
        self.current_feature = key
        for name, nav in self.nav_buttons.items():
            nav.setChecked(name == key)
        if key == 'batch':
            if self.sidebar_compact:
                self.toggle_sidebar()
                self.toggle_batch(True)
            else:
                self.toggle_batch(None if previous == 'batch' else True)
        for child in getattr(self, 'batch_links', {}).values():
            child.setChecked(False)
        # Lazily inspect metadata only when user visits PromptPage (avoids stealing busy lock on edit/upscale).
        if key == 'prompts' and hasattr(self, 'prompts') and getattr(self.prompts, 'pending_inspect', False):
            if not self.busy:
                self.prompts.pending_inspect = False
                self.prompts.read_metadata()

    def toggle_batch(self, value=None):
        self.batch_open = not self.batch_open if value is None else value
        height = self.batch_children.sizeHint().height() if self.batch_open else 0
        self.batch_animation.stop()
        if Motion.enabled:
            self.batch_animation.setStartValue(self.batch_children.maximumHeight())
            self.batch_animation.setEndValue(height)
            self.batch_animation.start()
        else:
            self.batch_children.setMaximumHeight(height)
        self.nav_buttons['batch'].setText('批处理  ' + ('−' if self.batch_open else '+'))

    def navigate_batch(self, key):
        spec, page = self.features['batch']
        self.stack.show_page(page)
        self.page_title.setText(spec.title)
        self.page_subtitle.setText(spec.subtitle)
        self.current_feature = 'batch'
        for name, nav in self.nav_buttons.items():
            nav.setChecked(name == 'batch')
        for name, nav in self.batch_links.items():
            nav.setChecked(name == key)
        self.batch.focus_section(key)

    def set_reduce_motion(self, value):
        Motion.enabled = not value
        self.stack.animation.stop()
        self.stack.effect.setOpacity(1.0)

    def notice(self, text, error=False):
        self.task_text.setText(text)
        if hasattr(self, 'toast'):
            self.toast.show_message(text, is_error=error)
        if error:
            QMessageBox.warning(self, 'RK · 请检查', text)

    def open_folder(self, path):
        if path and Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))
        else:
            self.notice('目录或文件尚未生成。')

    def open_output(self):
        self.open_folder(self.batch.output.text() if getattr(self, 'current_feature', '') == 'batch' else self.output)

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入图片', '', '图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)')
        if path:
            self.set_image(path)

    def drop_image(self, paths):
        if paths:
            self.set_image(paths[0])

    def paste_image_from_clipboard(self):
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QPlainTextEdit, QTextEdit)):
            return
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None:
            return
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    local = Path(url.toLocalFile())
                    if local.is_file() and local.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'):
                        self.set_image(str(local))
                        return
        if mime.hasImage():
            qimage = clipboard.image()
            if not qimage.isNull():
                folder = BASE / 'runtime/clipboard'
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / f'paste_{int(time.time())}_{uuid.uuid4().hex[:6]}.png'
                if qimage.save(str(target), 'PNG'):
                    self.set_image(str(target))
                    self.notice('已从剪贴板导入图片。')

    def _update_now_media(self, path, qimage):
        p = Path(path)
        name = p.name
        if len(name) > 26:
            name = name[:14] + '…' + name[-10:]
        self.now_name.setText(name)
        self.now_name.setToolTip(str(path))
        fmt = p.suffix.lstrip('.').upper() or 'IMG'
        self.now_meta.setText(f'{qimage.width()} × {qimage.height()}  ·  {fmt}')
        thumb = rounded_pixmap(QPixmap.fromImage(qimage), 44, 7)
        if not thumb.isNull():
            self.now_thumb.setText('')
            self.now_thumb.setPixmap(thumb)

    def set_image(self, path):
        try:
            self.editor.canvas.set_image(path)
            self.upscaler.canvas.set_image(path)
            self.source = str(path)
            self.set_output(str(Path(path).parent / 'outputs'))
            image = self.editor.canvas.image
            self.editor.caption.setText(f'{Path(path).name}  ·  {image.width()} × {image.height()}  ·  原图保留')
            self._update_now_media(path, image)
            self.video.set_source(path)
            self.chat.set_source(path)
            self.prompts.set_image(path, auto_read=(getattr(self, 'current_feature', '') == 'prompts'))
            self.notice('图片已就绪，可以选择操作。')
        except Exception as exc:
            self.notice(str(exc), True)

    def set_output(self, path):
        self.output = str(path)
        self.editor.output.setText(self.output)
        self.upscaler.output.setText(self.output)
        self.video.output.setText(self.output)

    def choose_output(self):
        folder = QFileDialog.getExistingDirectory(self, '输出位置', self.output)
        if folder:
            self.set_output(folder)

    def show_source(self, canvas):
        if self.source:
            canvas.set_image(self.source)

    def show_latest(self, canvas):
        if self.latest:
            canvas.set_image(self.latest[0]['path'])

    def add_model(self):
        path, _ = QFileDialog.getOpenFileName(self, '添加超分模型', '', '模型 (*.safetensors *.pth *.pt)')
        if path:
            normalized = str(Path(path))
            if any(str(Path(p)).casefold() == normalized.casefold() for p in self.custom_models):
                self.notice('该模型已在列表中。')
                return
            self.custom_models.append(normalized)
            self.models = model_entries(self.custom_models)
            self.upscaler.models.refresh()
            self.batch.models.refresh()
            self.save_settings()
            self.notice('已添加超分模型：' + Path(normalized).name)

    def save_edit_preset(self):
        name, ok = QInputDialog.getText(self, '保存个人预设', '为当前操作命名')
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in PRESETS:
            return self.notice('请为个人预设使用其他名称。', True)
        self.custom_presets[name] = {
            'prompt': self.editor.prompt.toPlainText(),
            'mask': self.editor.masks.isChecked(),
        }
        write_json_atomic(BASE / 'rk_presets.json', self.custom_presets)
        if self.editor.preset.findText(name) < 0:
            self.editor.preset.addItem(name)
        self.editor.preset.setCurrentText(name)
        self.save_settings()
        self.notice('已保存预设：' + name)

    def load_public_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, '载入公开信息预设', '', 'JSON (*.json)')
        if path:
            try:
                data = core.validate_config(json.loads(Path(path).read_text(encoding='utf-8-sig')))
                self.batch.meta.editor.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
                self.batch.meta.mode.setCurrentIndex(self.batch.meta.mode.findData('custom'))
                self.notice('已载入公开信息预设。')
            except Exception as exc:
                self.notice(str(exc), True)

    def save_public_preset(self):
        try:
            data = self.batch.meta.config()
        except Exception as exc:
            return self.notice(str(exc), True)
        path, _ = QFileDialog.getSaveFileName(self, '保存公开信息预设', 'public_preset.json', 'JSON (*.json)')
        if path:
            write_json_atomic(path, data)
            self.notice('公开信息预设已保存。')

    def options(self):
        python = self.preferences.python.text().strip()
        if not Path(python).is_file():
            raise ValueError('请在设置中选择有效的 Python 环境。')
        return {
            'python': python,
            'tile': self.preferences.tile.value(),
            'device': 'cpu' if self.preferences.device.currentText() == 'CPU' else 'auto',
        }

    def single(self, public, output_field=None):
        if not self.source or not Path(self.source).is_file():
            raise ValueError('请先导入一张图片。')
        self.set_output((output_field or self.editor.output).text().strip() or str(Path(self.source).parent / 'outputs'))
        config = self.batch.meta.config() if public else {}
        list(core.text_chunks(config))
        return self.source, self.output, config

    def run_upscale(self):
        if self.busy:
            return
        try:
            source, folder, config = self.single(self.upscaler.public.isChecked(), self.upscaler.output)
            models = self.upscaler.models.selected_models()
            options = self.options()
            force = self.batch.meta.force.isChecked()
            if not models:
                raise ValueError('请至少勾选一个超分模型。')
        except Exception as exc:
            return self.notice(str(exc), True)
        self.start_task(
            '超分与对比',
            lambda emit, stop: execute_upscale(source, folder, models, options, config, force, stop, emit),
            kind='upscale',
        )

    def run_edit(self):
        if self.busy:
            return
        try:
            source, folder, config = self.single(self.editor.public.isChecked())
            prompt = self.editor.prompt.toPlainText().strip()
            options = self.options()
            if not prompt or '【在这里' in prompt:
                raise ValueError('请将提示词中的占位说明替换成具体操作或主体。')
            resolution = int(self.editor.resolution.currentText())
            steps = self.editor.steps.value()
            seed = parse_seed(self.editor.seed.text())
            url = self.preferences.url.text().strip()
            comfy = self.preferences.comfy.text().strip()
            auto = self.preferences.auto.isChecked()
            masks = self.editor.masks.isChecked()
            force = self.batch.meta.force.isChecked()
            if url not in self.bridges:
                self.bridges[url] = ComfyBridge(url)
            bridge = self.bridges[url]
        except Exception as exc:
            return self.notice(str(exc), True)

        def work(emit, stop):
            progress = lambda text: emit({'type': 'status', 'text': text})
            bridge.ensure(options['python'], comfy, auto, progress, stop)
            start = time.monotonic()
            entries = bridge.edit(source, folder, config, prompt, resolution, steps, seed, masks, force, stop, progress)
            for entry in entries:
                with Image.open(entry['path']) as image:
                    entry['size'] = list(image.size)
                entry['seconds'] = round(time.monotonic() - start, 2)
            return {'entries': entries, 'source': source, 'kind': 'edit'}

        self.start_task('Qwen · ' + self.editor.preset.currentText(), work, kind='edit')

    def choose_batch_folder(self):
        folder = QFileDialog.getExistingDirectory(self, '选择批处理文件夹')
        if folder:
            self.batch.source_folder = folder
            self.batch.files = []
            self.batch.source.setText(folder)
            self.batch.output.setText(str(Path(folder) / 'outputs'))
            self.preview_batch()

    def choose_batch_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, '选择批处理图片', '', '静态PNG (*.png)')
        if files:
            self.batch.files = files
            self.batch.source_folder = ''
            self.batch.source.setText(f'已选择 {len(files)} 张 PNG')
            self.batch.output.setText(str(Path(files[0]).parent / 'outputs'))
            self.preview_batch()

    def choose_batch_output(self):
        folder = QFileDialog.getExistingDirectory(self, '批处理输出位置', self.batch.output.text())
        if folder:
            self.batch.output.setText(folder)

    def batch_snapshot(self):
        page = self.batch
        if not page.output.text().strip():
            raise ValueError('请先选择输入和输出目录。')
        folder = Path(page.output.text().strip())
        inputs = list(page.files)
        source = page.source_folder
        recursive = page.recursive.isChecked()
        naming = page.naming()
        models = page.models.selected_models() if page.upscale.toggle.isChecked() else []
        if source and Path(source).resolve() == folder.resolve():
            raise ValueError('输出目录不能与原图目录相同。')
        if page.upscale.toggle.isChecked() and not models:
            raise ValueError('请至少选择一个超分模型。')
        return source, inputs, folder, recursive, naming, models

    def make_plan(self, snapshot):
        source, inputs, folder, recursive, naming, models = snapshot
        files = [Path(p) for p in inputs] if inputs else core.gather([source], recursive, exclude_dirs=[folder]) if source else []
        if not files:
            raise ValueError('没有找到静态 PNG 图片。')
        return plan_batch(files, folder, naming, models, source_root=source or None)

    def preview_batch(self):
        if self.busy:
            return
        try:
            snapshot = self.batch_snapshot()
        except Exception as exc:
            return self.notice(str(exc), True)
        self.start_task('生成批处理计划', lambda emit, stop: {'kind': 'preview', 'plan': self.make_plan(snapshot)}, kind='batch')

    def fill_plan(self, plan):
        self.plan = plan
        table = self.batch.table
        table.setRowCount(len(plan))
        for index, item in enumerate(plan):
            for column, text in enumerate([
                item.get('display_source', item['source'].name),
                item.get('display_target', item['target'].name),
                item.get('model_label', '—'),
                '待处理',
            ]):
                table.setItem(index, column, QTableWidgetItem(str(text)))
        images = len({str(r['source']) for r in plan})
        self.batch.count.setText(f'{images} 张图片 · {len(plan)} 项任务')

    def run_batch(self):
        if self.busy:
            return
        try:
            snapshot = self.batch_snapshot()
            meta = self.batch.metadata.toggle.isChecked()
            config = self.batch.meta.config() if meta else {}
            force = self.batch.meta.force.isChecked()
            options = self.options() if snapshot[-1] else {}
            if not self.batch.rename.toggle.isChecked() and not meta and not snapshot[-1]:
                raise ValueError('请至少选择一项批处理操作。')
            list(core.text_chunks(config))
        except Exception as exc:
            return self.notice(str(exc), True)

        def work(emit, stop):
            plan = self.make_plan(snapshot)
            emit({'type': 'plan', 'plan': plan})
            return execute_batch(plan, options, config, meta, force, stop, emit)

        self.start_task('批处理工作流', work, kind='batch')

    def inspect_selected(self):
        index = self.batch.table.currentRow()
        if not 0 <= index < len(self.plan):
            return self.notice('请先选择一行图片。')
        path = self.plan[index]['source']
        self.start_task('读取原图元数据', lambda emit, stop: {'kind': 'metadata_inspect', 'report': core.inspect(path)}, kind='prompts')

    def _track_dialog(self, dialog):
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.dialogs.append(dialog)

        def cleanup(*_):
            if dialog in self.dialogs:
                self.dialogs.remove(dialog)

        dialog.finished.connect(cleanup)
        dialog.destroyed.connect(cleanup)
        dialog.show()

    def start_task(self, title, work, kind=None):
        if self.busy:
            return
        self.save_settings()
        self.busy = True
        self.active_task_kind = kind or getattr(self, 'current_feature', '')
        self.stop.clear()
        self.state_icon.setStyleSheet('color: #1ed760; font-size: 11px;')
        self.task_title.setText(title)
        self.task_text.setText('正在准备…')
        self.progress.setRange(0, 0)
        self.cancel.setEnabled(True)
        self.cancel.set_variant('danger')
        for control in self.run_buttons:
            control.setEnabled(False)
        self.thread = TaskThread(work, self.stop, self)
        self.thread.event.connect(self.on_event)
        self.thread.completed.connect(self.on_result)
        self.thread.failed.connect(self.on_error)
        thread = self.thread
        thread.finished.connect(lambda: self.thread_finished(thread))
        thread.start()

    def stop_task(self):
        self.stop.set()
        key = self.active_task_kind or getattr(self, 'current_feature', '')
        if key == 'video':
            msg = '正在停止视频任务；云端任务可能继续生成，可用“继续查询”取回。'
        elif key == 'prompts':
            msg = '正在停止；已发出的 API 请求会等待返回并丢弃结果，可能仍计费。'
        elif key in ('upscale', 'batch'):
            msg = '正在停止超分/批处理任务…'
        else:
            msg = '正在停止当前任务…'
        self.task_text.setText(msg)

    def on_event(self, event):
        kind = event.get('type')
        if kind == 'plan':
            self.fill_plan(event['plan'])
        elif kind == 'progress':
            self.progress.setRange(0, 100)
            self.progress.setValue(event['value'])
        elif kind == 'status':
            self.task_text.setText(event.get('text', event.get('data', '')))
        elif kind == 'row':
            index, state, tag, error = event['data']
            self.batch.table.setItem(index, 3, QTableWidgetItem(state))
            self.batch.table.item(index, 3).setToolTip(error)
            self.progress.setRange(0, 100)
            self.progress.setValue(round(100 * (index + 1) / max(1, event.get('total', len(self.plan)))))

    def finish_task(self):
        self.busy = False
        self.active_task_kind = ''
        self.cancel.setEnabled(False)
        self.cancel.set_variant('ghost')
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        for control in self.run_buttons:
            control.setEnabled(True)

    def on_result(self, result):
        self.finish_task()
        kind = result['kind']
        if kind == 'prompt_tools':
            self.prompts.accept_result(result)
            return
        if kind == 'video':
            self.video.accept_result(result)
            return
        if kind in ('comic_panel_translated', 'comic_panel_refused', 'comic_page_translated'):
            self.comic.accept_result(result)
            return
        if kind == 'preview':
            self.fill_plan(result['plan'])
            self.task_text.setText('计划已更新，运行时会按最新设置重新生成。')
            return
        if kind == 'metadata_inspect':
            dialog = QDialog(self)
            dialog.setWindowTitle('原图元数据 · 含私人参数，请自行保管')
            dialog.resize(900, 620)
            layout = QVBoxLayout(dialog)
            text = QPlainTextEdit(json.dumps(result['report'], ensure_ascii=False, indent=2))
            text.setReadOnly(True)
            layout.addWidget(text)
            self._track_dialog(dialog)
            return
        self.task_title.setText('处理完成' if not self.stop.is_set() else '任务已停止')
        self.latest = result.get('entries', [])
        self.result_source = result.get('source', self.source)
        self.history.extend(self.latest)
        self.history = self.history[-60:]
        self.library.refresh()
        self.save_history()
        if self.latest:
            self.editor.canvas.set_image(self.latest[0]['path'])
            self.upscaler.canvas.set_image(self.latest[0]['path'])
        summary = f'已完成 {len(self.latest)} 个结果' + (' · 后续任务已停止' if self.stop.is_set() else '')
        if kind == 'batch':
            summary = f'批处理完成 {result["stats"][0]} 项 · 失败 {result["stats"][1]} 项 · 未处理 {result["stats"][2]} 项'
        self.task_text.setText(summary)
        if hasattr(self, 'toast'):
            self.toast.show_message(summary)
        if kind == 'upscale' and len(self.latest) > 1:
            self.compare_latest()
        if result.get('errors'):
            self.notice('\n'.join(result['errors']), True)

    def on_error(self, text):
        self.finish_task()
        self.state_icon.setStyleSheet('color: #f15e6c; font-size: 11px;')
        self.task_title.setText('未完成')
        self.task_text.setText(text)
        QMessageBox.warning(self, 'RK · 处理未完成', text)

    def thread_finished(self, thread):
        if self.thread is thread:
            self.thread = None
        thread.deleteLater()
        if self.pending_close:
            QTimer.singleShot(0, self.close)

    def show_comparison(self, entries):
        if not entries:
            return self.notice('请先生成结果或选择近期结果。')
        dialog = CompareDialog(self, entries)
        self._track_dialog(dialog)

    def compare_latest(self):
        entries = ([{'label': '原图', 'path': self.result_source}] if self.latest and getattr(self, 'result_source', '') else []) + self.latest
        self.show_comparison(entries)

    def compare_library(self):
        self.show_comparison([item.data(0, Qt.ItemDataRole.UserRole) for item in self.library.table.selectedItems()])

    def edit_library_selection(self):
        items = self.library.table.selectedItems()
        if items:
            self.set_image(items[0].data(0, Qt.ItemDataRole.UserRole)['path'])
            self.navigate('edit')

    def show_monitor(self):
        if not self.telemetry:
            return
        if self.monitor is None:
            self.monitor = MonitorDialog(self, self.telemetry)
            position = self.settings.get('monitor_position')
            if position and len(position) == 2:
                point = QPoint(*position)
                if any(screen.availableGeometry().contains(point) for screen in QApplication.screens()):
                    self.monitor.move(point)
        if self.monitor.isVisible():
            self.monitor.hide()
        else:
            self.monitor.show()
            self.monitor.raise_()

    def update_metrics(self):
        if self.telemetry:
            data, _ = self.telemetry.snapshot()
            cpu = data.get('cpu', {})
            text = 'CPU ' + metric(cpu.get('usage'), '%')
            if data.get('gpus'):
                text += ' · GPU ' + metric(data['gpus'][0].get('usage'), '%')
            self.metrics_button.setText(text)

    def save_history(self):
        write_json_atomic(BASE / 'rk_history.json', self.history)

    def save_settings(self):
        m = self.batch.meta
        p = self.preferences
        e = self.editor
        b = self.batch
        data = dict(self.settings)
        data.update(
            mode=m.mode.currentData(),
            author=m.author.text(),
            statement=m.statement.toPlainText(),
            public_json=m.editor.toPlainText(),
            force=m.force.isChecked(),
            prefix=b.prefix.text(),
            start_number=b.start.value(),
            digits=b.digits.value(),
            rename=b.rename.toggle.isChecked(),
            metadata_enabled=b.metadata.toggle.isChecked(),
            sort=b.SORTS[b.sort.currentText()],
            descending=b.descending.isChecked(),
            upscale_enabled=b.upscale.toggle.isChecked(),
            batch_model_paths=[x['path'] for x in b.models.selected_models()],
            upscale_python=p.python.text(),
            upscale_tile=p.tile.value(),
            upscale_device=p.device.currentText(),
            comfy_home=p.comfy.text(),
            service_url=p.url.text(),
            auto_service=p.auto.isChecked(),
            reduce_motion=p.reduce_motion.isChecked(),
            edit_preset=e.preset.currentText(),
            edit_prompt=e.prompt.toPlainText(),
            edit_masks=e.masks.isChecked(),
            edit_seed=e.seed.text(),
            edit_steps=e.steps.value(),
            edit_resolution=e.resolution.currentText(),
            share_metadata=e.public.isChecked(),
            recursive=b.recursive.isChecked(),
            upscale_share_metadata=self.upscaler.public.isChecked(),
            custom_models=self.custom_models,
            single_model_paths=[x['path'] for x in self.upscaler.models.selected_models()],
            sidebar_compact=self.sidebar_compact,
            edit_panel_collapsed=not self.editor.inspector.expanded,
            upscale_panel_collapsed=not self.upscaler.inspector.expanded,
        )
        data['prompt_tools'] = self.prompts.settings()
        data['chat_tools'] = self.chat.settings()
        data['comic_studio'] = self.comic.settings()
        data['video_tools'] = self.video.settings()
        if self.monitor:
            data['monitor_position'] = [self.monitor.x(), self.monitor.y()]
        write_json_atomic(BASE / 'rk_settings.json', data)
        self.settings = data

    def closeEvent(self, event):
        if self.thread is not None and self.thread.isRunning():
            self.pending_close = True
            self.stop_task()
            event.ignore()
            return
        if hasattr(self, 'chat'):
            self.chat.shutdown()
        self.save_settings()
        for bridge in self.bridges.values():
            bridge.close()
        if self.monitor:
            self.monitor.close()
        if self.telemetry:
            self.telemetry.close()
        event.accept()


def configure_app(app):
    # Explicit font loading also makes hidden/offscreen rendering match Windows.
    fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for name in ['msyh.ttc', 'msyhbd.ttc', 'consola.ttf']:
        if (fonts / name).exists():
            QFontDatabase.addApplicationFont(str(fonts / name))
    app.setStyle('Fusion')
    app.setFont(QFont('Microsoft YaHei UI', 10))
    app.setWindowIcon(app_icon())
    install_dialog_theme(app)


def launch():
    app = QApplication.instance() or QApplication(sys.argv)
    configure_app(app)
    palette = app.palette()
    for role, color in [
        (QPalette.ColorRole.Window, '#000000'),
        (QPalette.ColorRole.Base, '#181818'),
        (QPalette.ColorRole.Text, '#eaeaea'),
        (QPalette.ColorRole.WindowText, '#eaeaea'),
        (QPalette.ColorRole.Button, '#242424'),
        (QPalette.ColorRole.ButtonText, '#eaeaea'),
        (QPalette.ColorRole.Highlight, '#1ed760'),
        (QPalette.ColorRole.HighlightedText, '#000000'),
    ]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    window = StudioWindow()
    window.show()
    return app.exec()
