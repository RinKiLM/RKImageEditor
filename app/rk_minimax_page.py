"""Controls for the external MiniMax H3 two-pass workflow."""
import json
import math
from pathlib import Path
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QGridLayout, QLineEdit,
                               QSpinBox, QDoubleSpinBox, QCheckBox, QComboBox, QFileDialog)
from rk_studio_pages import button, row, scroll
from rk_qt_widgets import label, field_block
from rk_minimax import DEFAULT_BUNDLE, MiniMaxBridge, minimax_graph
from rk_paths import BASE
from rk_video_media import make_preview
from rk_minimax_references import MiniMaxReferences, FoldSection


class MiniMaxControls(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        c = page.config.get('minimax', {})
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.references = MiniMaxReferences(c)
        self.reference_tab = page.view.addTab(scroll(self.references), '参考素材')
        self.bundle = QLineEdit(c.get('bundle', DEFAULT_BUNDLE))
        self.bundle.setPlaceholderText('包含 models/custom_nodes 的 MiniMax 目录')
        self.status = label('', 'Muted')
        self.service = QLineEdit(c.get('service', 'http://127.0.0.1:8192'))
        self.auto = QCheckBox('自动启动 MiniMax 独立服务')
        self.auto.setChecked(c.get('auto', True))

        self.conditioning = QComboBox()
        self.conditioning.addItem('参考图 · 作者原流程', 'reference')
        self.conditioning.addItem('首帧约束 · 保留起始构图', 'first_frame')
        self.conditioning.setCurrentIndex(max(0, self.conditioning.findData(c.get('conditioning', 'reference'))))
        layout.addWidget(self.conditioning)

        self.reference_button = button('管理人物与动作参考素材 →', lambda: page.view.setCurrentIndex(self.reference_tab), variant='secondary')
        layout.addWidget(self.reference_button)
        self.references.changed.connect(self.update_reference_summary)

        basic = FoldSection('画幅与时长', True)
        layout.addWidget(basic)
        advanced = FoldSection('二采与输出选项', False)
        layout.addWidget(advanced)

        self.fields = {}
        for key, title, minimum, maximum, step, default in [
            ('width', '一采宽度', 128, 2048, 32, 608),
            ('height', '一采高度', 128, 2048, 32, 352),
            ('frames', '帧数（17n+5）', 5, 362, 17, 124),
            ('first_steps', '一采步数', 1, 50, 1, 8),
            ('second_steps', '二采步数', 1, 50, 1, 4),
        ]:
            field = QSpinBox()
            field.setRange(minimum, maximum)
            field.setSingleStep(step)
            field.setValue(c.get(key, default))
            self.fields[key] = field

        bgrid = QGridLayout()
        bgrid.setSpacing(8)
        bgrid.addWidget(field_block('一采宽度', self.fields['width']), 0, 0)
        bgrid.addWidget(field_block('一采高度', self.fields['height']), 0, 1)
        basic.content.addLayout(bgrid)
        basic.content.addWidget(field_block('帧数（17n+5）', self.fields['frames']))
        basic.content.addLayout(row(button('匹配当前图片比例', self.fit_source, variant='ghost'), stretch_end=True))

        self.scale = QDoubleSpinBox()
        self.scale.setRange(1.0, 4.0)
        self.scale.setSingleStep(0.25)
        self.scale.setValue(c.get('scale', 2.0))
        self.cfg = QDoubleSpinBox()
        self.cfg.setRange(0.0, 20.0)
        self.cfg.setSingleStep(0.1)
        self.cfg.setValue(c.get('cfg', 1.0))
        agrid = QGridLayout()
        agrid.setSpacing(8)
        agrid.addWidget(field_block('一采步数', self.fields['first_steps']), 0, 0)
        agrid.addWidget(field_block('二采步数', self.fields['second_steps']), 0, 1)
        agrid.addWidget(field_block('潜空间放大倍数', self.scale), 1, 0)
        agrid.addWidget(field_block('二采 CFG', self.cfg), 1, 1)
        advanced.content.addLayout(agrid)

        self.attention = QComboBox()
        self.attention.addItems(['comfy kitchen attention', 'pytorch attention'])
        self.attention.setCurrentText(c.get('attention', 'comfy kitchen attention'))
        advanced.content.addWidget(field_block('注意力后端', self.attention))

        self.ref_image_size = QComboBox()
        self.ref_image_size.addItem('匹配画幅 · 节省资源', 'match')
        self.ref_image_size.addItem('高细节参考 · 更占资源', 'max')
        self.ref_image_size.setCurrentIndex(max(0, self.ref_image_size.findData(c.get('ref_image_size', 'match'))))
        self.ref_image_size.setToolTip('作用于参考图条件；纯单图首帧模式不使用此选项。')
        advanced.content.addWidget(field_block('参考图精度', self.ref_image_size))

        self.audio = QCheckBox('保存生成音频')
        self.audio.setChecked(c.get('audio', True))
        advanced.content.addWidget(self.audio)
        self.save_first = QCheckBox('同时保存一采视频，便于对比')
        self.save_first.setChecked(c.get('save_first', True))
        advanced.content.addWidget(self.save_first)
        advanced.content.addLayout(row(
            button('恢复作者参数', self.original_parameters, variant='ghost'),
            button('作者示例提示词', self.original_prompt, variant='ghost'),
            stretch_end=True,
        ))
        advanced.content.addLayout(row(button('导出 MiniMax API 工作流', self.export, variant='ghost'), stretch_end=True))

        service = FoldSection('模型目录与本地服务', False)
        layout.addWidget(service)
        service.content.addWidget(field_block('MiniMax 工作流目录', self.bundle))
        service.content.addLayout(row(
            button('选择目录', self.choose_bundle, variant='ghost'),
            button('检查文件', self.check_files, variant='ghost'),
            stretch_end=True,
        ))
        service.content.addWidget(self.status)
        service.content.addWidget(field_block('独立服务地址', self.service))
        service.content.addWidget(self.auto)

        self.summary = label('', 'Mono')
        layout.addWidget(self.summary)
        layout.addWidget(label('本地读取目录模型，不上传图片。固定 24fps；作者原流程为 8+4 步、2 倍潜空间放大、shift 12/3。', 'Muted'))

        for field in list(self.fields.values()) + [self.scale]:
            field.valueChanged.connect(self.update_summary)
        self.update_summary()
        self.check_files()
        self.update_reference_summary()

    def update_reference_summary(self):
        data = self.references.data()
        count = sum(r.get('enabled', True) for r in data['reference_images'])
        parts = [f'附图 {count} 张']
        if data['reference_video'].get('enabled'):
            parts.append('动作视频')
        if data['reference_audio'].get('enabled'):
            parts.append('参考音频')
        self.reference_button.setText('参考素材 · ' + ' / '.join(parts) + ' →')

    def choose_bundle(self):
        path = QFileDialog.getExistingDirectory(self, '选择 MiniMax 工作流目录', self.bundle.text())
        if path:
            self.bundle.setText(path)
            self.check_files()

    def check_files(self):
        from rk_minimax import required_files
        folder = self.bundle.text().strip()
        if not folder:
            self.status.setText('尚未配置 MiniMax 目录，请点击“选择目录”指定含 models/custom_nodes 的文件夹。')
            return ['未配置 MiniMax 工作流目录']
        missing = [p for p in required_files() if not (Path(folder) / p).is_file()]
        self.status.setText('模型文件齐全（直接读取原目录）' if not missing else '缺少文件：' + ', '.join(missing))
        return missing

    def options(self):
        raw_seed = self.page.seed.text().strip()
        try:
            seed = int(raw_seed)
        except ValueError:
            raise ValueError('种子必须是整数，例如 42。') from None
        if not 0 <= seed < 2**64:
            raise ValueError('种子应在 0 到 2^64−1 之间。')
        return {
            **{k: f.value() for k, f in self.fields.items()},
            'scale': self.scale.value(),
            'cfg': self.cfg.value(),
            'attention': self.attention.currentText(),
            'audio': self.audio.isChecked(),
            'save_first': self.save_first.isChecked(),
            'conditioning': self.conditioning.currentData(),
            'seed': seed,
            'prompt': self.page.prompt.toPlainText().strip(),
            'profile': 'minimax',
            'ref_image_size': self.ref_image_size.currentData(),
            **self.references.data(),
        }

    def settings(self):
        return {
            **{k: f.value() for k, f in self.fields.items()},
            'scale': self.scale.value(),
            'cfg': self.cfg.value(),
            'attention': self.attention.currentText(),
            'audio': self.audio.isChecked(),
            'save_first': self.save_first.isChecked(),
            'conditioning': self.conditioning.currentData(),
            'bundle': self.bundle.text(),
            'service': self.service.text(),
            'auto': self.auto.isChecked(),
            'ref_image_size': self.ref_image_size.currentData(),
            **self.references.data(),
        }

    def update_summary(self):
        w = self.fields['width'].value()
        h = self.fields['height'].value()
        s = self.scale.value()
        frames = self.fields['frames'].value()
        self.summary.setText(f'24fps · {frames / 24:.2f}s · 一采 {w}×{h} → 二采约 {round(w * s / 32) * 32}×{round(h * s / 32) * 32}')

    def fit_source(self):
        im = self.page.canvas.image
        if not self.page.image or im is None or im.width() <= 0 or im.height() <= 0:
            return self.page.owner.notice('请先导入有效图片。')
        r = math.sqrt(200000 / (im.width() * im.height()))
        self.fields['width'].setValue(max(128, round(im.width() * r / 32) * 32))
        self.fields['height'].setValue(max(128, round(im.height() * r / 32) * 32))

    def original_parameters(self):
        for k, v in dict(width=608, height=352, frames=362, first_steps=8, second_steps=4).items():
            self.fields[k].setValue(v)
        self.scale.setValue(2.0)
        self.cfg.setValue(1.0)
        self.attention.setCurrentText('comfy kitchen attention')
        self.conditioning.setCurrentIndex(0)
        self.audio.setChecked(True)
        self.page.seed.setText('519111680057095')

    def original_prompt(self):
        try:
            data = json.loads((BASE / 'assets/workflows/minimax_h3_original.json').read_text('utf-8'))
            self.page.prompt.setPlainText(next(n for n in data['nodes'] if n['id'] == 6)['widgets_values'][0])
        except Exception as exc:
            self.page.owner.notice(str(exc), True)

    def export(self):
        try:
            graph = minimax_graph(self.options())
        except Exception as exc:
            return self.page.owner.notice(str(exc), True)
        path, _ = QFileDialog.getSaveFileName(self, '导出 MiniMax 二采 API 工作流', 'MiniMax_H3_二采_API.json', 'JSON (*.json)')
        if path:
            Path(path if path.lower().endswith('.json') else path + '.json').write_text(json.dumps(graph, ensure_ascii=False, indent=2), 'utf-8')
            if any('reference_' in str(n.get('inputs', {})) and '{{' in str(n.get('inputs', {})) for n in graph.values()):
                self.page.owner.notice('已导出。附加素材使用 reference_* 占位符；手动运行时请上传素材并替换占位符。')

    def work(self, source, folder, python):
        missing = self.check_files()
        if missing:
            raise ValueError('MiniMax 模型文件不完整，请检查工作流目录。')
        options = self.options()
        for ref in options['reference_images'] + [options['reference_video'], options['reference_audio']]:
            if ref.get('enabled') and (not ref.get('path') or not Path(ref['path']).is_file()):
                raise ValueError('已启用的参考素材不存在，请选择文件或取消勾选。')
        minimax_graph(options)
        url = self.service.text().strip()
        bundle = self.bundle.text().strip()
        owner = self.page.owner
        key = 'minimax:' + url + ':' + bundle
        if key not in owner.bridges:
            owner.bridges[key] = MiniMaxBridge(url, bundle)
        bridge = owner.bridges[key]
        comfy = owner.preferences.comfy.text().strip()
        auto = self.auto.isChecked()

        def run(emit, stop):
            report = lambda s: emit({'type': 'status', 'text': s})
            bridge.ensure(python, comfy, auto, report, stop)
            entry = bridge.generate(source, folder, options, stop, report)
            entry['source'] = source
            if entry.get('first_stage'):
                entry['first_stage'] = make_preview(entry['first_stage'], python, stop)
            return {'kind': 'video', 'entry': make_preview(entry, python, stop)}

        return run
