"""Image-to-video workspace: local Wan / MiniMax H3 and resumable cloud jobs."""
import json
import os
import random
import time
from pathlib import Path
from PySide6.QtCore import Qt, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QMovie
from PySide6.QtWidgets import (QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QTabWidget, QComboBox, QSpinBox, QDoubleSpinBox,
                               QLineEdit, QPlainTextEdit, QCheckBox, QFileDialog,
                               QSizePolicy, QSplitter)
from rk_qt_widgets import DropCanvas, CollapsibleInspector, label, divider, field_block
from rk_studio_pages import button, row, scroll, inspector_shell
from rk_wan import WanBridge, scan_models, native_graph
from rk_video_api import VIDEO_APIS, VideoAPI, load_jobs
from rk_video_media import make_preview, history, add_history
from rk_secrets import save_key
from rk_minimax_page import MiniMaxControls

PRESETS = {
    '动漫 · 微动': '保持原图人物身份、面部、服装和画风。人物轻轻眨眼和呼吸，发丝与衣摆随微风轻摆，背景保持稳定。镜头固定，动作细腻自然，不增加人物，不改变原有文字。',
    'MiniMax · 参考图微动': '<Picture 1> is the reference character and composition. Animate the character with gentle breathing, a brief natural blink followed by open eyes, a tiny head movement and soft hair motion. Preserve the face, outfit, drawing style and background. Fixed camera, subtle motion, no new objects or dialogue.',
    '镜头 · 缓慢推近': '保持原图主体与画风，镜头平稳缓慢推近，主体做轻微自然动作，光影柔和变化，画面连贯，不改变人物身份和服装。',
    '环境 · 风与光影': '保持原构图与主体，轻风带动头发、衣摆或植物，环境光影缓慢流动，动作柔和连贯，镜头稳定。',
    '动作 · 自定义': '描述主体动作、运动幅度、镜头运动、背景变化和要保留的内容。',
}


def _parse_video_seed(text):
    raw = str(text).strip()
    if not raw:
        raise ValueError('种子不能为空，请填写 0 到 2^64−1 之间的整数。')
    try:
        value = int(raw)
    except ValueError:
        raise ValueError('种子必须是整数，例如 42。') from None
    if not 0 <= value < 2**64:
        raise ValueError('种子应在 0 到 2^64−1 之间。')
    return value


class VideoPreview(QLabel):
    def __init__(self):
        super().__init__('生成后在此预览视频')
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(100, 100)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.ratio = QSize(480, 480)
        self.animation = None
        self.setStyleSheet('background: #161616; border: 1px solid #202020; border-radius: 12px; color: #8a8a8a;')

    def show_entry(self, entry):
        self.clear_preview()
        path = entry.get('preview', '')
        if path and Path(path).is_file():
            self.ratio = QSize(int(entry.get('width', 480)), int(entry.get('height', 480)))
            self.animation = QMovie(path)
            self.setMovie(self.animation)
            self.fit_movie()
            self.animation.start()
        else:
            self.setText(entry.get('preview_error', '视频已保存，可点击“完整播放”。'))

    def clear_preview(self):
        if self.animation:
            self.animation.stop()
            self.animation.deleteLater()
            self.animation = None
        self.clear()
        self.setText('生成后在此预览视频')

    def fit_movie(self):
        if self.animation:
            self.animation.setScaledSize(self.ratio.scaled(self.size() - QSize(20, 20), Qt.AspectRatioMode.KeepAspectRatio))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_movie()


class VideoPage(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.config = owner.settings.get('video_tools', {})
        self.entry = None
        self.image = ''
        self.api_profiles = dict(self.config.get('api_profiles', {}))
        self.active_api = ''

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        outer.addWidget(split)

        left = QWidget()
        vl = QVBoxLayout(left)
        vl.setContentsMargins(0, 0, 8, 0)
        vl.setSpacing(10)
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        top_bar.addWidget(button('导入首帧图片', owner.choose_image, variant='secondary'))
        top_bar.addWidget(button('完整播放', self.play, variant='ghost'))
        top_bar.addStretch()
        self.recent = QComboBox()
        self.recent.setMinimumWidth(180)
        self.recent.setMaximumWidth(280)
        self.recent.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recent.setMinimumContentsLength(12)
        self.recent.currentIndexChanged.connect(self.select_recent)
        top_bar.addWidget(self.recent)
        vl.addLayout(top_bar)

        self.view = QTabWidget()
        vl.addWidget(self.view, 1)
        self.canvas = DropCanvas()
        self.canvas.filesDropped.connect(owner.drop_image)
        self.view.addTab(self.canvas, '首帧')
        self.preview = VideoPreview()
        self.view.addTab(self.preview, '视频预览')

        self.caption = label('本地 Wan / MiniMax H3 或云端视频 API。预览为静音前 5 秒，完整视频使用系统播放器。', 'Muted')
        vl.addWidget(self.caption)
        split.addWidget(left)

        # Right inspector controls
        controls = QWidget()
        cl = QVBoxLayout(controls)
        cl.setContentsMargins(14, 14, 14, 14)
        cl.setSpacing(10)

        cl.addWidget(label('视频引擎与提示词', 'GroupTitle'))
        self.mode = QComboBox()
        for title, value in [('本地 · Wan', 'local'), ('本地 · MiniMax H3 二采', 'minimax'),
                             ('API · Grok（xAI）', 'Grok（xAI）'), ('API · OpenRouter / Seedance 2.5', 'OpenRouter')]:
            self.mode.addItem(title, value)
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.config.get('mode', 'local'))))
        cl.addWidget(self.mode)

        self.preset = QComboBox()
        self.preset.addItems(PRESETS)
        self.preset.setCurrentText(self.config.get('preset', '动漫 · 微动'))
        cl.addWidget(self.preset)

        self.prompt = QPlainTextEdit(self.config.get('prompt', PRESETS['动漫 · 微动']))
        self.prompt.setMinimumHeight(104)
        self.prompt.setMaximumHeight(136)
        cl.addWidget(self.prompt)
        self.preset.currentTextChanged.connect(lambda name: self.prompt.setPlainText(PRESETS[name]))

        self.minimax = MiniMaxControls(self)
        cl.addWidget(self.minimax)

        # Local Wan controls (stacked label+field prevents truncating long model filenames)
        self.local = QWidget()
        ll = QVBoxLayout(self.local)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(9)
        ll.addWidget(divider())
        ll.addWidget(label('Wan 本地工作流', 'GroupTitle'))
        self.profile = QComboBox()
        for title, value in [('Wan 2.2 · TI2V 5B', '5b'), ('Wan 2.2 · I2V 14B 双模型', '14b'),
                             ('Wan 2.2 · LightX2V 4 步', '14b_light'), ('已有 API 工作流', 'custom')]:
            self.profile.addItem(title, value)
        self.profile.setCurrentIndex(max(0, self.profile.findData(self.config.get('profile', '5b'))))
        ll.addWidget(self.profile)

        self.service = QLineEdit(self.config.get('service', 'http://127.0.0.1:8191'))
        self.service.setPlaceholderText('本机 ComfyUI 服务地址')
        ll.addWidget(field_block('本机服务地址', self.service))
        self.auto = QCheckBox('自动启动原生节点服务')
        self.auto.setChecked(self.config.get('auto', True))
        ll.addWidget(self.auto)
        self.auto_aspect = QCheckBox('导入时按首帧比例设置本地尺寸')
        self.auto_aspect.setChecked(self.config.get('auto_aspect', True))
        ll.addWidget(self.auto_aspect)

        self.model_fields = {}
        self.model_blocks = {}
        for key, title, default in [
            ('unet', '主 / 高噪模型', 'wan2.2_ti2v_5B_fp16.safetensors'),
            ('unet_low', '低噪模型', 'wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors'),
            ('clip', '文本编码器', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors'),
            ('vae', 'VAE', 'wan2.2_vae.safetensors'),
            ('lora_high', '高噪 LoRA', 'wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors'),
            ('lora_low', '低噪 LoRA', 'wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors'),
        ]:
            field = QComboBox()
            field.setEditable(True)
            field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(10)
            field.addItem(self.config.get(key, default))
            block = field_block(title, field)
            self.model_fields[key] = field
            self.model_blocks[key] = block
            ll.addWidget(block)

        ll.addLayout(row(button('扫描整合包中的 Wan 模型', self.refresh_models, variant='ghost'), stretch_end=True))
        self.model_status = label('', 'Muted')
        ll.addWidget(self.model_status)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.width_px = QSpinBox()
        self.width_px.setRange(128, 2048)
        self.width_px.setSingleStep(32)
        self.width_px.setValue(self.config.get('width', 512))
        self.height_px = QSpinBox()
        self.height_px.setRange(128, 2048)
        self.height_px.setSingleStep(32)
        self.height_px.setValue(self.config.get('height', 512))
        self.frames = QSpinBox()
        self.frames.setRange(9, 241)
        self.frames.setSingleStep(4)
        self.frames.setValue(self.config.get('frames', 49))
        self.fps = QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(self.config.get('fps', 24))
        self.steps = QSpinBox()
        self.steps.setRange(2, 80)
        self.steps.setValue(self.config.get('steps', 20))
        self.cfg = QDoubleSpinBox()
        self.cfg.setRange(0.1, 20.0)
        self.cfg.setValue(self.config.get('cfg', 5.0))
        grid.addWidget(field_block('宽度', self.width_px), 0, 0)
        grid.addWidget(field_block('高度', self.height_px), 0, 1)
        grid.addWidget(field_block('帧数（4n+1）', self.frames), 1, 0)
        grid.addWidget(field_block('帧率', self.fps), 1, 1)
        grid.addWidget(field_block('步数', self.steps), 2, 0)
        grid.addWidget(field_block('CFG', self.cfg), 2, 1)
        ll.addLayout(grid)

        self.negative = QPlainTextEdit(self.config.get('negative', '低质量，模糊，过曝，畸形，多余肢体，手部变形，人物身份改变，闪烁，剧烈抖动，新增文字'))
        self.negative.setMaximumHeight(82)
        ll.addWidget(field_block('负向提示词', self.negative))

        self.workflow = QPlainTextEdit(self.config.get('workflow', '{}'))
        self.workflow.setMinimumHeight(120)
        ll.addWidget(self.workflow)
        ll.addLayout(row(
            button('导入 API 工作流', self.import_workflow, variant='ghost'),
            button('导出当前工作流', self.export_workflow, variant='ghost'),
            stretch_end=True,
        ))
        ll.addWidget(label('5B 使用原生节点。自定义/GGUF 工作流请连接已启动的整合包服务（通常 8188）。LoadImage 用 {{image}} 绑定首帧。', 'Muted'))
        cl.addWidget(self.local)

        # Cloud API controls
        self.cloud = QWidget()
        al = QVBoxLayout(self.cloud)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(9)
        al.addWidget(divider())
        al.addWidget(label('云端视频 API', 'GroupTitle'))
        self.endpoint = QLineEdit()
        al.addWidget(field_block('API 地址', self.endpoint))
        self.api_model = QLineEdit()
        al.addWidget(field_block('视频模型 ID', self.api_model))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText('视频服务 Key，与提示词页共享')
        al.addWidget(field_block('API Key', self.key))
        self.remember = QCheckBox('加密记住此服务 Key')
        al.addWidget(self.remember)

        self.duration = QSpinBox()
        self.duration.setRange(1, 30)
        self.duration.setValue(5)
        self.resolution = QComboBox()
        self.resolution.addItems(['480p', '720p', '1080p'])
        self.resolution.setCurrentText('720p')
        self.aspect = QComboBox()
        self.aspect.addItems(['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'])
        cgrid = QGridLayout()
        cgrid.setSpacing(8)
        cgrid.addWidget(field_block('时长（秒）', self.duration), 0, 0)
        cgrid.addWidget(field_block('分辨率', self.resolution), 0, 1)
        al.addLayout(cgrid)
        al.addWidget(field_block('画面比例（OpenRouter）', self.aspect))
        self.audio = QCheckBox('请求生成音频（OpenRouter）')
        al.addWidget(self.audio)
        self.frame_url = QLineEdit()
        self.frame_url.setPlaceholderText('OpenRouter 首帧 HTTPS 图片直链')
        al.addWidget(self.frame_url)
        self.cloud_hint = label('', 'Muted')
        al.addWidget(self.cloud_hint)

        al.addWidget(divider())
        al.addWidget(label('已提交任务 · 可继续查询', 'GroupTitle'))
        self.jobs = QComboBox()
        self.jobs.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.jobs.setMinimumContentsLength(12)
        al.addWidget(self.jobs)
        al.addLayout(row(
            button('刷新任务', self.refresh_jobs, variant='ghost'),
            button('继续查询', self.resume, variant='secondary'),
            stretch_end=True,
        ))
        al.addWidget(label('点击生成才提交收费任务；不会自动重试。停止只终止等待，可继续查询取回，避免重复提交。', 'Muted'))
        cl.addWidget(self.cloud)

        cl.addWidget(divider())
        cl.addWidget(label('种子与输出', 'GroupTitle'))
        self.seed = QLineEdit(str(self.config.get('seed', 42)))
        self.seed.setPlaceholderText('种子（本地 / OpenRouter）')
        rand_btn = button('随机', lambda: self.seed.setText(str(random.randint(1, 2**31 - 1))), variant='ghost')
        rand_btn.setFixedHeight(34)
        seed_wrap = QWidget()
        sw = QHBoxLayout(seed_wrap)
        sw.setContentsMargins(0, 0, 0, 0)
        sw.setSpacing(6)
        sw.addWidget(self.seed, 1)
        sw.addWidget(rand_btn)
        cl.addWidget(seed_wrap)

        self.output = QLineEdit()
        self.output.setPlaceholderText('原图目录 / outputs')
        self.output.editingFinished.connect(lambda: owner.set_output(self.output.text()))
        cl.addWidget(self.output)
        cl.addLayout(row(
            button('输出位置', owner.choose_output, variant='ghost'),
            button('打开输出', owner.open_output, variant='ghost'),
            stretch_end=True,
        ))
        cl.addStretch()

        self.action = button('生成视频', self.run, primary=True)
        owner.run_buttons.append(self.action)
        shell = inspector_shell(controls, self.action)
        self.inspector = CollapsibleInspector(shell, '图生视频参数', True, open_width=384)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([810, 384])

        self.profile.currentIndexChanged.connect(lambda _: self.profile_changed(True))
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()
        self.profile_changed(False)
        self.refresh_models()
        self.refresh_jobs()
        self.refresh_recent()

    def local_options(self):
        seed = _parse_video_seed(self.seed.text())
        result = {key: field.currentText().strip() for key, field in self.model_fields.items()}
        result.update(
            profile=self.profile.currentData(),
            prompt=self.prompt.toPlainText().strip(),
            negative=self.negative.toPlainText(),
            width=self.width_px.value(),
            height=self.height_px.value(),
            frames=self.frames.value(),
            fps=self.fps.value(),
            steps=self.steps.value(),
            cfg=self.cfg.value(),
            seed=seed,
        )
        return result

    def api_profile(self):
        return {
            'url': self.endpoint.text().strip(),
            'model': self.api_model.text().strip(),
            'duration': self.duration.value(),
            'resolution': self.resolution.currentText(),
            'aspect_ratio': self.aspect.currentText(),
            'audio': self.audio.isChecked(),
            'frame_url': self.frame_url.text().strip(),
        }

    def shared_key(self, name):
        page = self.owner.prompts
        return (page.key.text() if page.provider.currentText() == name else page.session_keys.get(name, page.keys.get(name, ''))) or os.environ.get(VIDEO_APIS[name]['env'], '')

    def capture_key(self):
        if not self.active_api:
            return
        page = self.owner.prompts
        name = self.active_api
        page.session_keys[name] = self.key.text()
        page.session_remember[name] = self.remember.isChecked()
        if page.provider.currentText() == name:
            page.key.setText(self.key.text())
            page.remember.setChecked(self.remember.isChecked())

    def mode_changed(self, *_):
        if self.active_api:
            self.api_profiles[self.active_api] = self.api_profile()
            self.capture_key()
        name = self.mode.currentData()
        local = name in ('local', 'minimax')
        self.local.setVisible(name == 'local')
        self.minimax.setVisible(name == 'minimax')
        self.cloud.setVisible(not local)
        self.active_api = '' if local else name
        self.view.setTabVisible(self.minimax.reference_tab, name == 'minimax')
        if name != 'minimax' and self.view.currentIndex() == self.minimax.reference_tab:
            self.view.setCurrentIndex(0)
        self.view.setTabText(0, '参考图 / 首帧' if name == 'minimax' else '首帧')
        if not local:
            profile = {**VIDEO_APIS[name], **self.api_profiles.get(name, {})}
            self.endpoint.setText(profile['url'])
            self.api_model.setText(profile['model'])
            self.duration.setValue(profile.get('duration', 5))
            self.resolution.setCurrentText(profile.get('resolution', '720p'))
            self.aspect.setCurrentText(profile.get('aspect_ratio', '16:9'))
            self.audio.setChecked(profile.get('audio', False))
            self.frame_url.setText(profile.get('frame_url', ''))
            self.key.setText(self.shared_key(name))
            page = self.owner.prompts
            self.remember.setChecked(page.session_remember.get(name, name in page.keys))
            router = name == 'OpenRouter'
            self.frame_url.setVisible(router)
            self.aspect.setEnabled(router)
            self.audio.setVisible(router)
            self.cloud_hint.setText(
                '使用当前本地首帧，上传前移除元数据。Grok 默认图生视频比例随输入图片。'
                if not router else
                'OpenRouter 文档要求可公开下载的首帧 HTTPS 直链，请填写与当前图片对应的链接。不会自动上传图床。Seedance 2.5 默认 4–30 秒、480p/720p。'
            )

    def profile_changed(self, apply_defaults=True):
        kind = self.profile.currentData()
        self.workflow.setVisible(kind == 'custom')
        self.model_fields['unet_low'].setEnabled(kind in ('14b', '14b_light'))
        alignment = 32 if kind == '5b' else 16
        self.width_px.setSingleStep(alignment)
        self.height_px.setSingleStep(alignment)
        for key in ('unet', 'clip', 'vae'):
            self.model_blocks[key].setVisible(kind != 'custom')
        self.model_blocks['unet_low'].setVisible(kind in ('14b', '14b_light'))
        for key in ('lora_high', 'lora_low'):
            self.model_fields[key].setEnabled(kind == '14b_light')
            self.model_blocks[key].setVisible(kind == '14b_light')
        if kind == 'custom' and apply_defaults:
            self.auto.setChecked(False)
            if self.service.text().strip() == 'http://127.0.0.1:8191':
                self.service.setText('http://127.0.0.1:8188')
        if apply_defaults:
            self.width_px.setValue(max(128, round(self.width_px.value() / alignment) * alignment))
            self.height_px.setValue(max(128, round(self.height_px.value() / alignment) * alignment))
            self.steps.setValue(4 if kind == '14b_light' else 20)
            self.cfg.setValue(1 if kind == '14b_light' else 5 if kind == '5b' else 3.5)
            self.fps.setValue(24 if kind == '5b' else 16)
            self.model_fields['unet'].setCurrentText('wan2.2_ti2v_5B_fp16.safetensors' if kind == '5b' else 'wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors')
            self.model_fields['vae'].setCurrentText('wan2.2_vae.safetensors' if kind == '5b' else 'wan_2.1_vae.safetensors')
            for f in self.model_fields.values():
                if f.lineEdit():
                    f.lineEdit().setCursorPosition(0)

    def refresh_models(self):
        found = scan_models(self.owner.preferences.comfy.text())
        mapping = {'unet': 'unet', 'unet_low': 'unet', 'clip': 'clip', 'vae': 'vae', 'lora_high': 'lora', 'lora_low': 'lora'}
        for key, field in self.model_fields.items():
            current = field.currentText()
            field.clear()
            field.addItems(found[mapping[key]])
            field.setCurrentText(current)
            if field.lineEdit():
                field.lineEdit().setCursorPosition(0)
        self.model_status.setText(
            f'发现 Wan 主模型 {len(found["unet"])}、编码器 {len(found["clip"])}、VAE {len(found["vae"])}。'
            + (' 未发现主模型，请检查下载完成情况或设置页的 ComfyUI 目录。' if not found['unet'] else '')
        )

    def settings(self):
        if self.active_api:
            self.api_profiles[self.active_api] = self.api_profile()
        local = {key: field.currentText() for key, field in self.model_fields.items()}
        local.update(
            profile=self.profile.currentData(),
            negative=self.negative.toPlainText(),
            width=self.width_px.value(),
            height=self.height_px.value(),
            frames=self.frames.value(),
            fps=self.fps.value(),
            steps=self.steps.value(),
            cfg=self.cfg.value(),
        )
        return {
            **local,
            'mode': self.mode.currentData(),
            'preset': self.preset.currentText(),
            'api_profiles': self.api_profiles,
            'service': self.service.text(),
            'auto': self.auto.isChecked(),
            'auto_aspect': self.auto_aspect.isChecked(),
            'workflow': self.workflow.toPlainText(),
            'prompt': self.prompt.toPlainText(),
            'seed': self.seed.text(),
            'minimax': self.minimax.settings(),
        }

    def set_source(self, path):
        self.image = str(path)
        self.canvas.set_image(path)
        self.preview.clear_preview()
        self.entry = None
        self.view.setCurrentIndex(0)
        image = self.canvas.image
        if self.auto_aspect.isChecked() and image is not None and image.width() > 0 and image.height() > 0:
            alignment = 32 if self.profile.currentData() == '5b' else 16
            edge = max(self.width_px.value(), self.height_px.value())
            ratio = edge / max(image.width(), image.height())
            self.width_px.setValue(max(128, round(image.width() * ratio / alignment) * alignment))
            self.height_px.setValue(max(128, round(image.height() * ratio / alignment) * alignment))
        self.caption.setText(
            Path(path).name + (
                ' · MiniMax 参考图/首帧已载入；请在参数中选择条件方式及一采画幅。'
                if self.mode.currentData() == 'minimax' else
                ' · 首帧已载入；透明图按白底处理，Wan 画幅不一致时加边保留完整首帧。'
            )
        )

    def choose_key(self, name):
        key = self.key.text().strip() or self.shared_key(name)
        self.key.setText(key)
        self.capture_key()
        if self.remember.isChecked():
            save_key(name, key)
            self.owner.prompts.keys[name] = key
        elif name in self.owner.prompts.keys:
            save_key(name, '')
            self.owner.prompts.keys.pop(name, None)
        return key

    def run(self):
        if self.owner.busy:
            return
        try:
            if not self.image or not Path(self.image).is_file():
                raise ValueError('请先导入首帧图片。')
            prompt = self.prompt.toPlainText().strip()
            if not prompt or prompt == PRESETS['动作 · 自定义']:
                raise ValueError('请填写具体动作或镜头提示词。')
            folder = self.output.text().strip() or str(Path(self.image).parent / 'outputs')
            self.owner.set_output(folder)
            python = self.owner.preferences.python.text().strip()
            source = self.image
            mode = self.mode.currentData()
            if mode == 'minimax':
                work = self.minimax.work(source, folder, python)
            elif mode == 'local':
                options = self.local_options()
                graph = json.loads(self.workflow.toPlainText()) if options['profile'] == 'custom' else None
                url = self.service.text().strip()
                name = 'video:' + url
                if name not in self.owner.bridges:
                    self.owner.bridges[name] = WanBridge(url)
                bridge = self.owner.bridges[name]
                comfy = self.owner.preferences.comfy.text().strip()
                auto = self.auto.isChecked()

                def work(emit, stop):
                    status = lambda s: emit({'type': 'status', 'text': s})
                    bridge.ensure(python, comfy, auto, status, stop)
                    entry = bridge.generate(source, folder, options, stop, status, graph)
                    entry['source'] = source
                    return {'kind': 'video', 'entry': make_preview(entry, python, stop)}
            else:
                options = {**self.api_profile(), 'provider': mode, 'prompt': prompt, 'seed': _parse_video_seed(self.seed.text())}
                client = VideoAPI(mode, options['url'], self.choose_key(mode))
                from rk_video_api import video_payload
                video_payload(source, options)

                def work(emit, stop):
                    emit({'type': 'status', 'text': '正在提交云端视频任务；仅提交一次，不自动重试…'})
                    record = client.submit(source, folder, options, stop)
                    entry = client.finish(record, stop, lambda s: emit({'type': 'status', 'text': s}))
                    entry['source'] = source
                    return {'kind': 'video', 'entry': make_preview(entry, python, stop)}
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self.owner.start_task('图生视频', work, kind='video')

    def refresh_jobs(self):
        self.jobs.clear()
        self.jobs.addItem('选择已有云端任务…', None)
        for record in reversed(load_jobs()):
            self.jobs.addItem(record['provider'] + ' · ' + record['model'] + ' · ' + record['status'] + ' · ' + record['id'][:12], record)

    def resume(self):
        if self.owner.busy:
            return
        record = self.jobs.currentData()
        if not record:
            return self.owner.notice('请先选择任务。')
        if record.get('path') and Path(record['path']).is_file():
            self.show_entry(record)
            return
        try:
            self.mode.setCurrentIndex(self.mode.findData(record['provider']))
            if self.endpoint.text().strip().rstrip('/') != record['base_url']:
                raise ValueError('请先将此服务的基础地址设为任务记录地址：' + record['base_url'])
            client = VideoAPI(record['provider'], record['base_url'], self.choose_key(record['provider']))
            python = self.owner.preferences.python.text().strip()
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        self.owner.start_task(
            '继续查询视频任务',
            lambda emit, stop: {'kind': 'video', 'entry': make_preview(client.finish(record, stop, lambda s: emit({'type': 'status', 'text': s})), python, stop)},
            kind='video',
        )

    def accept_result(self, result):
        entry = result['entry']
        entry['created'] = time.time()
        if entry.get('first_stage'):
            add_history(entry['first_stage'])
        add_history(entry)
        self.refresh_recent()
        self.show_entry(entry)
        self.refresh_jobs()
        self.owner.task_title.setText('视频已保存')
        self.owner.task_text.setText(entry.get('first_stage_error') or entry.get('preview_error', '已生成静音预览；可完整播放或打开输出目录。'))

    def refresh_recent(self):
        self.recent.blockSignals(True)
        self.recent.clear()
        self.recent.addItem('最近生成的视频…', None)
        for entry in reversed(history()):
            self.recent.addItem(entry.get('provider', '视频') + ' · ' + Path(entry['path']).name, entry)
        self.recent.blockSignals(False)

    def select_recent(self, index):
        entry = self.recent.itemData(index)
        if entry:
            self.show_entry(entry)

    def show_entry(self, entry):
        self.entry = entry
        self.owner.set_output(str(Path(entry['path']).parent))
        self.preview.show_entry(entry)
        self.view.setCurrentIndex(1)
        self.caption.setText(
            Path(entry['path']).name
            + f' · {entry.get("width", "?")}×{entry.get("height", "?")} · {entry.get("duration", 0):.2f} 秒 · 静音预览前 5 秒'
            + (' · 来源：' + Path(entry['source']).name if entry.get('source') else '')
        )

    def play(self):
        if self.entry and Path(self.entry['path']).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.entry['path']))
        else:
            self.owner.notice('请先生成或选择一个视频。')

    def import_workflow(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入 ComfyUI API 工作流', '', 'JSON (*.json)')
        if path:
            try:
                data = json.loads(Path(path).read_text('utf-8-sig'))
                if 'nodes' in data:
                    raise ValueError('这是界面工作流，请在 ComfyUI 导出 API 格式后载入。')
                self.workflow.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
                self.profile.setCurrentIndex(self.profile.findData('custom'))
            except Exception as exc:
                self.owner.notice(str(exc), True)

    def export_workflow(self):
        try:
            graph = json.loads(self.workflow.toPlainText()) if self.profile.currentData() == 'custom' else native_graph(self.local_options(), '{{image}}')
        except Exception as exc:
            return self.owner.notice(str(exc), True)
        path, _ = QFileDialog.getSaveFileName(self, '导出视频 API 工作流', 'RK_Wan_API.json', 'JSON (*.json)')
        if path:
            try:
                Path(path if path.lower().endswith('.json') else path + '.json').write_text(json.dumps(graph, ensure_ascii=False, indent=2), 'utf-8')
            except Exception as exc:
                self.owner.notice(str(exc), True)
