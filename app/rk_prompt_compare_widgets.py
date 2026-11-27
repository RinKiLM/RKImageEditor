"""Prompt comparison setup and views; captions remain plain text with a model selector."""
import copy
import html
import json
import os
import uuid
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
                               QCheckBox, QComboBox, QPlainTextEdit, QTextBrowser,
                               QTabWidget, QFileDialog)
from rk_qt_widgets import label
from rk_studio_pages import button, row
from rk_prompts import PROVIDERS, api_endpoint
from rk_prompt_compare import validate_jobs
from rk_secrets import save_key


class PromptCompareSetup(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 8, 2, 2)
        layout.setSpacing(10)
        layout.addWidget(label('WD 基准 + 多个 API 模型', 'Section'))
        layout.addWidget(label('勾选要调用的模型。WD 自动先运行，每个 API 依次执行，不自动重试。', 'Muted'))

        self.targets = QListWidget()
        self.targets.setMinimumHeight(200)
        self.targets.setWordWrap(True)
        layout.addWidget(self.targets)

        saved = page.config.get('compare_targets')
        if isinstance(saved, list):
            for entry in saved:
                if isinstance(entry, dict) and entry.get('provider') in PROVIDERS:
                    self.add_entry(entry)
        else:
            for provider, default in PROVIDERS.items():
                profile = {**default, **page.profiles.get(provider, {})}
                if not profile.get('model'):
                    continue
                self.add_entry({**profile, 'provider': provider, 'id': uuid.uuid4().hex, 'selected': False})

        layout.addLayout(row(
            button('添加当前模型', self.add_current, variant='secondary'),
            button('移除当前项', self.remove_current, variant='ghost'),
            stretch_end=True,
        ))
        layout.addLayout(row(
            button('前往 API 页配置模型与 Key', lambda: page.method.setCurrentIndex(1), variant='ghost'),
            stretch_end=True,
        ))
        self.send_image = QCheckBox('发送图片（逐模型计费）')
        self.send_image.setChecked(page.config.get('compare_send_image', True))
        layout.addWidget(self.send_image)
        layout.addWidget(label('同一服务可添加多个模型，共享该服务当前 Key。对比共用 API 页的自定义指令。', 'Muted'))
        layout.addStretch()

    @staticmethod
    def public_entry(entry):
        fields = ('id', 'provider', 'url', 'model', 'protocol', 'max_output_tokens',
                  'deepseek_thinking', 'openrouter_reasoning', 'selected')
        return {k: entry[k] for k in fields if k in entry}

    def add_entry(self, entry):
        entry = self.public_entry(entry)
        entry.setdefault('id', uuid.uuid4().hex)
        title = entry['provider'] + '\n' + entry.get('model', '')
        item = QListWidgetItem(title)
        item.setData(Qt.ItemDataRole.UserRole, entry)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if entry.get('selected', False) else Qt.CheckState.Unchecked)
        item.setToolTip(entry.get('url', '') + '\n' + entry.get('protocol', ''))
        self.targets.addItem(item)

    def add_current(self):
        page = self.page
        try:
            profile = page.profile()
            api_endpoint(profile['url'], profile['protocol'])
            if not profile['model']:
                raise ValueError('请先在 API 页填写模型 ID。')
            entry = {**profile, 'provider': page.provider.currentText(), 'selected': True, 'id': uuid.uuid4().hex}
            for i in range(self.targets.count()):
                item = self.targets.item(i)
                old = item.data(Qt.ItemDataRole.UserRole)
                if all(old.get(k) == entry.get(k) for k in ('provider', 'url', 'model', 'protocol')):
                    entry['id'] = old['id']
                    item.setData(Qt.ItemDataRole.UserRole, self.public_entry(entry))
                    item.setCheckState(Qt.CheckState.Checked)
                    self.targets.setCurrentItem(item)
                    return
            self.add_entry(entry)
            self.targets.setCurrentRow(self.targets.count() - 1)
        except Exception as exc:
            page.owner.notice(str(exc), True)

    def remove_current(self):
        index = self.targets.currentRow()
        if index >= 0:
            self.targets.takeItem(index)

    def settings(self):
        result = []
        for i in range(self.targets.count()):
            item = self.targets.item(i)
            entry = self.public_entry(item.data(Qt.ItemDataRole.UserRole))
            entry['selected'] = item.checkState() == Qt.CheckState.Checked
            result.append(entry)
        return result

    def jobs(self):
        page = self.page
        provider = page.provider.currentText()
        page.profiles[provider] = page.profile()
        page.session_keys[provider] = page.key.text()
        page.session_remember[provider] = page.remember.isChecked()
        entries = [entry for entry in self.settings() if entry['selected']]
        jobs = []
        for entry in entries:
            name = entry['provider']
            options = {**PROVIDERS[name], **entry}
            options.pop('env', None)
            options.pop('selected', None)
            options.pop('id', None)
            key = page.session_keys.get(name, page.keys.get(name, '')) or os.environ.get(PROVIDERS[name]['env'], '')
            jobs.append({'id': entry['id'], 'label': name + ' · ' + entry['model'], 'options': options, 'key': key})
        validate_jobs(jobs)  # Validate every selection before spending any API calls.
        for name in {entry['provider'] for entry in entries}:
            key = next(job['key'] for job in jobs if job['options']['provider'] == name)
            if page.session_remember.get(name, name in page.keys):
                save_key(name, key)
                page.keys[name] = key
            elif name in page.keys:
                save_key(name, '')
                page.keys.pop(name, None)
        return jobs


class PromptCompareView(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.report = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 6, 2, 2)
        layout.setSpacing(8)

        head = QHBoxLayout()
        self.summary = label('运行多模型对比后，在这里查看共同标签和差异。', 'Muted')
        head.addWidget(self.summary, 1)
        head.addWidget(button('复制共有标签', self.copy_common, variant='ghost'))
        head.addWidget(button('导出完整对比', self.export, variant='ghost'))
        layout.addLayout(head)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tags = QTextBrowser()
        self.tags.setOpenExternalLinks(False)
        self.tags.setStyleSheet('QTextBrowser { background: #161616; border: 0; border-radius: 10px; padding: 10px; }')
        self.tabs.addTab(self.tags, '标签对比')

        natural = QWidget()
        nl = QVBoxLayout(natural)
        nl.setContentsMargins(2, 6, 2, 2)
        nl.setSpacing(8)
        top_nat = QHBoxLayout()
        self.model = QComboBox()
        self.model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setMinimumContentsLength(12)
        top_nat.addWidget(self.model, 1)
        top_nat.addWidget(button('复制当前自然语言', lambda: page.copy(self.caption.toPlainText()), variant='ghost'))
        nl.addLayout(top_nat)
        self.caption = QPlainTextEdit()
        self.caption.setReadOnly(True)
        self.caption.setPlaceholderText('选择 API 模型，查看自然语言输出。')
        nl.addWidget(self.caption)
        self.model.currentIndexChanged.connect(self.show_caption)
        self.tabs.addTab(natural, '自然语言')

    def clear(self):
        self.report = None
        self.tags.clear()
        self.model.clear()
        self.caption.clear()
        self.summary.setText('运行多模型对比后，在这里查看共同标签和差异。')

    def set_report(self, report):
        self.report = copy.deepcopy(report)
        analysis = report['analysis']
        models = report['models']
        errors = sum(m['status'] == 'error' for m in models)
        self.summary.setText(
            f'WD 基准 · API 成功 {analysis["successful_api_count"]}/{len(models)} · 失败 {errors} · 共有 {len(analysis["common"])} 项\n'
            '蓝：WD 匹配差异　黄：WD 外新增　紫：词表外候选'
        )
        self.summary.setToolTip(analysis['rule'] + ' 差异不等于错误，WD 也可能漏检；本地词表不是完整 Danbooru 数据库。')
        esc = lambda value: html.escape(str(value), quote=True)
        blocks = ['<html><body style="background:#161616;color:#eaeaea;font-size:13px;font-family:Microsoft YaHei UI">']
        for idx, r in enumerate(analysis['rows']):
            if idx:
                blocks.append('<hr style="border:0;border-top:1px solid #262626;margin:12px 0">')
            title = f'<h3 style="color:#ffffff;margin:4px 0">{esc(r["label"])}</h3>'
            counts = f'<p style="color:#8f8f8f;font-size:12px;margin:2px 0 8px 0">标签 {len(r["tags"])} · 共有 {len(r["common"])} · WD 匹配差异 {len(r["wd_matches"])} · 新增 {len(r["extra"])}'
            if not r['is_wd']:
                counts += f' · 未返回的 WD 标签 {len(r["missing_wd"])}'
            counts += '</p>'
            spans = []
            for tag in r['tags']:
                if tag in r['common']:
                    style = 'color:#eaeaea'
                elif tag in r['wd_matches']:
                    style = 'color:#9acbff;background-color:#1f3347;padding:1px 4px;border-radius:4px'
                elif tag in r['unmatched_vocabulary']:
                    style = 'color:#e0b0ff;background-color:#352447;padding:1px 4px;border-radius:4px'
                else:
                    style = 'color:#ffd280;background-color:#3f321c;padding:1px 4px;border-radius:4px'
                spans.append('<span style="' + style + '">' + esc(tag) + '</span>')
            blocks.append(title + counts + '<p style="line-height:175%">' + (', '.join(spans) or '本模型未返回标签，不参与标签交集。') + '</p>')
        for m in models:
            if m['status'] == 'ok':
                continue
            state = {'error': '失败', 'stopped': '已停止', 'not_run': '未运行'}.get(m['status'], m['status'])
            blocks.append('<hr style="border:0;border-top:1px solid #262626"><h3 style="color:#ff8a94">' + esc(m['label']) + ' · ' + state + '</h3><p>' + esc(m.get('error', '')) + '</p>')
        blocks.append('</body></html>')
        self.tags.setHtml(''.join(blocks))

        self.model.blockSignals(True)
        self.model.clear()
        for m in models:
            suffix = ' · ' + {'error': '失败', 'stopped': '已停止', 'not_run': '未运行'}.get(m['status'], '') if m['status'] != 'ok' else ''
            self.model.addItem(m['label'] + suffix, m['id'])
        self.model.blockSignals(False)
        index = next((i for i, m in enumerate(models) if m['status'] == 'ok' and (m['result'].get('caption') or m['result'].get('caption_zh'))), 0)
        self.model.setCurrentIndex(index)
        self.show_caption(index)

    def show_caption(self, index):
        if not self.report or not 0 <= index < len(self.report['models']):
            self.caption.clear()
            return
        model = self.report['models'][index]
        if model['status'] != 'ok':
            self.caption.setPlainText(model.get('error', '本模型未完成调用。'))
            return
        r = model['result']
        parts = []
        if r.get('caption'):
            parts.append(r['caption'])
        if r.get('caption_zh'):
            parts.append('中文描述\n' + r['caption_zh'])
        if r.get('characters'):
            parts.append('角色细节\n' + json.dumps(r['characters'], ensure_ascii=False, indent=2))
        if r.get('notes'):
            parts.append('模型说明\n' + json.dumps(r['notes'], ensure_ascii=False, indent=2))
        self.caption.setPlainText('\n\n'.join(parts) or '本模型只返回标签，没有自然语言描述。')

    def copy_common(self):
        if self.report:
            self.page.copy(', '.join(self.report['analysis']['common']))

    def export(self):
        if not self.report:
            return self.page.owner.notice('请先运行一次多模型对比。')
        source = Path(self.page.image)
        target = source.parent / 'outputs' / (source.stem + '_提示词对比.json')
        path, _ = QFileDialog.getSaveFileName(self, '导出提示词对比', str(target), 'JSON (*.json)')
        if not path:
            return
        try:
            path = Path(path if Path(path).suffix.lower() == '.json' else path + '.json')
            if path.resolve() == source.resolve():
                raise ValueError('不能覆盖原图。')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.report, ensure_ascii=False, indent=2), 'utf-8')
            self.page.owner.notice('对比结果已导出，不含 API Key。')
        except Exception as exc:
            self.page.owner.notice(str(exc), True)
