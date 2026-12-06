"""Standalone Comic Studio page: Book-based multi-page editing, multi-outfit cast assets,
external Skill card import, per-panel Danbooru retrieval, and cloud + local fallback translation."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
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
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import rk_comic_book as comic_book
import rk_danbooru_dict as danbooru
from rk_comic_layout import layout_from_template, load_all_templates
from rk_comic_layout_widgets import ComicPanelCanvas
from rk_qt_widgets import MotionButton, label

_MARKER_HEX = ['#1ed760', '#3b82f6', '#f59e0b', '#ec4899', '#a855f7', '#14b8a6', '#ef4444', '#eab308']

_PANEL_CARD_STYLE = (
    'QFrame#ComicPane { background: #121212; border: 1px solid #232323; border-radius: 12px; }'
    'QFrame#ActorCard { background: #19191b; border: 1px solid #2b2b30; border-radius: 9px; }'
    'QFrame#RefusalBanner { background: #2c1b18; border: 1px solid #c2513e; border-radius: 8px; }'
)

_MINI_BTN_STYLE = (
    'QPushButton { background: #232326; color: #e6e6e6; border: 1px solid #333338; '
    'border-radius: 6px; padding: 3px 8px; font-size: 12px; }'
    'QPushButton:hover { background: #2f2f35; border-color: #4a4a52; }'
    'QPushButton:disabled { color: #666; background: #1a1a1d; }'
)


def _mini_btn(text: str, cb, tip: str = '') -> QPushButton:
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setStyleSheet(_MINI_BTN_STYLE)
    btn.setMinimumWidth(0)
    btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    if tip:
        btn.setToolTip(tip)
    btn.clicked.connect(cb)
    return btn


class DanbooruSearchDialog(QDialog):
    """Quick bilingual Danbooru tag lookup backed by selected_tags.csv + comic_danbooru_zh.json."""

    def __init__(self, initial_query: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('静态 Danbooru 标签词典搜索')
        self.resize(520, 440)
        self.selected_tag = ''

        root = QVBoxLayout(self)
        stats = danbooru.vocab_stats()
        root.addWidget(label(
            f'内置静态词库：{stats["vocab_count"]} 个高频 Danbooru 标签 · {stats["zh_entries"]} 组中英漫画词条（支持中/英混合检索）',
            'muted',
        ))

        row = QHBoxLayout()
        self.query_edit = QLineEdit(initial_query)
        self.query_edit.setPlaceholderText('输入中文或英文关键词，例如：浴巾、背后抱、比基尼、回眸、blush…')
        self.query_edit.textChanged.connect(self._refresh)
        row.addWidget(self.query_edit, 1)
        root.addLayout(row)

        self.results_list = QListWidget()
        self.results_list.itemDoubleClicked.connect(self._accept_item)
        root.addWidget(self.results_list, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('插入所选标签')
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        btns.accepted.connect(self._accept_current)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._refresh(initial_query)

    def _refresh(self, text: str) -> None:
        self.results_list.clear()
        items = danbooru.search_tags(text or 'smile', limit=40)
        for info in items:
            hint = f'  [{info["zh_hint"]}]' if info.get('zh_hint') else ''
            cnt = f'  ({info["count"]:,})' if info.get('count') else ''
            item = QListWidgetItem(f'{info["tag"]}{hint}{cnt}')
            item.setData(Qt.ItemDataRole.UserRole, info['tag'])
            self.results_list.addItem(item)
        if self.results_list.count() > 0:
            self.results_list.setCurrentRow(0)

    def _accept_item(self, item: QListWidgetItem) -> None:
        self.selected_tag = str(item.data(Qt.ItemDataRole.UserRole) or '')
        self.accept()

    def _accept_current(self) -> None:
        cur = self.results_list.currentItem()
        if cur is not None:
            self.selected_tag = str(cur.data(Qt.ItemDataRole.UserRole) or '')
            self.accept()


class CastEditorDialog(QDialog):
    """Create or edit a book character with static base_tags, minimalist persona, and named outfits."""

    def __init__(self, member: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('编辑本册角色与服装预设')
        self.resize(620, 560)
        self._orig = copy.deepcopy(member) if isinstance(member, dict) else {}
        self._outfits = copy.deepcopy(self._orig.get('outfits') or [])

        root = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(self._orig.get('name', ''))
        self.name_edit.setPlaceholderText('例如：林小葵')
        self.base_edit = QPlainTextEdit(self._orig.get('base_tags', ''))
        self.base_edit.setFixedHeight(66)
        self.base_edit.setPlaceholderText('固定外观底卡（发色/瞳色/角色名/标志配饰），如：1girl, black long hair, amber eyes, hair ribbon')
        self.uc_edit = QLineEdit(self._orig.get('undesired', ''))
        self.uc_edit.setPlaceholderText('可选：角色专属负面词（UC）')
        self.persona_edit = QLineEdit(self._orig.get('persona', ''))
        self.persona_edit.setPlaceholderText('极简一句话性格与日语口癖，如：温柔天然、说话轻柔带停顿（常用「ふふ…」「〜ね」「〜よ」）')
        form.addRow('角色名称', self.name_edit)
        form.addRow('固定底卡', self.base_edit)
        form.addRow('角色 UC', self.uc_edit)
        form.addRow('性格口癖', self.persona_edit)
        root.addLayout(form)

        root.addWidget(label('多套服装预设（翻页时可一键切换）', 'section'))
        split = QHBoxLayout()
        self.outfit_list = QListWidget()
        self.outfit_list.setFixedWidth(180)
        self.outfit_list.currentRowChanged.connect(self._load_outfit_row)
        split.addWidget(self.outfit_list)

        right = QVBoxLayout()
        of = QFormLayout()
        self.o_name = QLineEdit()
        self.o_name.setPlaceholderText('例如：日常私服 / 白色荷叶边比基尼')
        self.o_zh = QLineEdit()
        self.o_zh.setPlaceholderText('中文简述（供词库召回与翻译参考）')
        self.o_tags = QPlainTextEdit()
        self.o_tags.setFixedHeight(78)
        self.o_tags.setPlaceholderText('NAI V5 英文服装标签，如：white bikini, frilled bikini, wet skin')
        of.addRow('服装名', self.o_name)
        of.addRow('中文描述', self.o_zh)
        of.addRow('英文标签', self.o_tags)
        right.addLayout(of)

        ob = QHBoxLayout()
        ob.addWidget(_mini_btn('+ 新增服装', self._add_outfit))
        ob.addWidget(_mini_btn('更新当前服装', self._save_current_outfit))
        ob.addWidget(_mini_btn('删除服装', self._delete_outfit))
        ob.addStretch()
        right.addLayout(ob)
        split.addLayout(right, 1)
        root.addLayout(split, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('保存角色')
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._refresh_outfits()

    def _refresh_outfits(self, select_row: int = 0) -> None:
        self.outfit_list.blockSignals(True)
        self.outfit_list.clear()
        for o in self._outfits:
            self.outfit_list.addItem(o.get('name', '未命名服装'))
        self.outfit_list.blockSignals(False)
        if self._outfits:
            row = max(0, min(select_row, len(self._outfits) - 1))
            self.outfit_list.setCurrentRow(row)
            self._load_outfit_row(row)
        else:
            self.o_name.clear()
            self.o_zh.clear()
            self.o_tags.clear()

    def _load_outfit_row(self, row: int) -> None:
        if 0 <= row < len(self._outfits):
            o = self._outfits[row]
            self.o_name.setText(o.get('name', ''))
            self.o_zh.setText(o.get('zh', ''))
            self.o_tags.setPlainText(o.get('tags', ''))

    def _add_outfit(self) -> None:
        self._outfits.append(comic_book.normalize_outfit({'name': f'服装 {len(self._outfits) + 1}'}))
        self._refresh_outfits(len(self._outfits) - 1)

    def _save_current_outfit(self) -> None:
        row = self.outfit_list.currentRow()
        if not (0 <= row < len(self._outfits)):
            if self.o_name.text().strip() or self.o_tags.toPlainText().strip():
                self._outfits.append(comic_book.normalize_outfit({
                    'name': self.o_name.text().strip() or '默认服装',
                    'zh': self.o_zh.text().strip(),
                    'tags': self.o_tags.toPlainText().strip(),
                }))
                self._refresh_outfits(len(self._outfits) - 1)
            return
        self._outfits[row] = comic_book.normalize_outfit({
            'id': self._outfits[row].get('id'),
            'name': self.o_name.text().strip() or '默认服装',
            'zh': self.o_zh.text().strip(),
            'tags': self.o_tags.toPlainText().strip(),
        })
        self._refresh_outfits(row)

    def _delete_outfit(self) -> None:
        row = self.outfit_list.currentRow()
        if 0 <= row < len(self._outfits):
            self._outfits.pop(row)
            self._refresh_outfits(row - 1)

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, '提示', '请填写角色名称。')
            return
        if self.outfit_list.currentRow() >= 0:
            self._save_current_outfit()
        self.accept()

    def result_member(self) -> dict:
        return comic_book.normalize_cast_member({
            'id': self._orig.get('id'),
            'name': self.name_edit.text().strip(),
            'base_tags': self.base_edit.toPlainText().strip(),
            'undesired': self.uc_edit.text().strip(),
            'persona': self.persona_edit.text().strip(),
            'outfits': self._outfits,
        })


class SceneEditorDialog(QDialog):
    """Create or edit a reusable scene preset for the current book."""

    def __init__(self, scene: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('编辑场景预设')
        self.resize(480, 260)
        self._orig = copy.deepcopy(scene) if isinstance(scene, dict) else {}

        root = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(self._orig.get('name', ''))
        self.name_edit.setPlaceholderText('例如：露天温泉池畔')
        self.zh_edit = QLineEdit(self._orig.get('zh', ''))
        self.zh_edit.setPlaceholderText('中文场景氛围描述，供词库召回与翻译参考')
        self.tags_edit = QPlainTextEdit(self._orig.get('tags', ''))
        self.tags_edit.setFixedHeight(76)
        self.tags_edit.setPlaceholderText('标准英文 Danbooru 场景标签，如：onsen, outdoors, night, stone lantern, steam, warm lighting')
        form.addRow('场景名称', self.name_edit)
        form.addRow('中文描述', self.zh_edit)
        form.addRow('英文标签', self.tags_edit)
        root.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('保存场景')
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, '提示', '请填写场景名称。')
            return
        self.accept()

    def result_scene(self) -> dict:
        return comic_book.normalize_scene_preset({
            'id': self._orig.get('id'),
            'name': self.name_edit.text().strip(),
            'zh': self.zh_edit.text().strip(),
            'tags': self.tags_edit.toPlainText().strip(),
        })


class ExternalImportDialog(QDialog):
    """Preview an external flagship Skill storyboard card and select extracted characters to add to the book."""

    def __init__(self, extracted: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle('导入外部 Skill 分镜卡并建档')
        self.resize(560, 440)
        self.extracted = extracted

        root = QVBoxLayout(self)
        root.addWidget(label(f"页面标题：{extracted.get('title') or '未命名'}", 'section'))
        root.addWidget(label(extracted.get('summary') or '', 'muted'))

        self.apply_style_cb = QCheckBox('同步将本卡的画风头、系列 Tag 与全局 UC 应用为本册默认')
        self.apply_style_cb.setChecked(True)
        root.addWidget(self.apply_style_cb)

        root.addWidget(label('检测到以下出场角色（勾选后自动存入本册角色库与默认服装）：', 'muted'))
        self.char_list = QListWidget()
        for cand in extracted.get('extracted_characters') or []:
            text = f"{cand['name']}  |  底卡：{cand.get('base_tags', '')[:60]}"
            if cand.get('outfit_tags'):
                text += f"\n    服装：{cand['outfit_tags'][:70]}"
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, cand['key'])
            self.char_list.addItem(item)
        root.addWidget(self.char_list, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('确认导入为新页')
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def selected_char_keys(self) -> list[str]:
        keys = []
        for i in range(self.char_list.count()):
            item = self.char_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                keys.append(str(item.data(Qt.ItemDataRole.UserRole) or ''))
        return keys


class ActorSlotCard(QFrame):
    """Interactive card for one character slot inside the currently selected comic panel."""
    changed = Signal()
    remove_requested = Signal(object)
    tag_search_requested = Signal(object)

    def __init__(self, book: dict, actor: dict, color_hex: str = '#1ed760', parent=None):
        super().__init__(parent)
        self.setObjectName('ActorCard')
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._book = book
        self._actor = copy.deepcopy(actor)
        self._loading = True

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        # Row 1: Slot badge + Character + Outfit + Remove
        top = QHBoxLayout()
        top.setSpacing(6)
        dot = QLabel(f'● 槽 {self._actor["slot_id"]}')
        dot.setStyleSheet(f'color: {color_hex}; font-weight: 700; font-size: 12px;')
        top.addWidget(dot)

        self.char_combo = QComboBox()
        self.char_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.char_combo.setMinimumContentsLength(5)
        self.char_combo.addItem('自定义角色', '')
        for c in book.get('cast') or []:
            self.char_combo.addItem(c['name'], c['id'])
        self.char_combo.currentIndexChanged.connect(self._on_char_changed)
        top.addWidget(self.char_combo, 1)

        self.outfit_combo = QComboBox()
        self.outfit_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.outfit_combo.setMinimumContentsLength(5)
        self.outfit_combo.currentIndexChanged.connect(self._on_outfit_changed)
        top.addWidget(self.outfit_combo, 1)

        top.addWidget(_mini_btn('删', lambda: self.remove_requested.emit(self), '删除此角色槽'))
        lay.addLayout(top)

        # Row 2: Position + x/y (compact)
        pos_row = QHBoxLayout()
        pos_row.setSpacing(6)
        self.pos_combo = QComboBox()
        self.pos_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pos_combo.setMinimumContentsLength(4)
        for label_zh, val in [('站位:中', 'center'), ('站位:右', 'right'), ('站位:左', 'left')]:
            self.pos_combo.addItem(label_zh, val)
        self.pos_combo.currentIndexChanged.connect(self._emit_changed)
        pos_row.addWidget(self.pos_combo, 1)

        self.x_spin = QDoubleSpinBox()
        self.x_spin.setRange(0.05, 0.95)
        self.x_spin.setSingleStep(0.02)
        self.x_spin.setPrefix('x=')
        self.x_spin.setFixedWidth(74)
        self.x_spin.valueChanged.connect(self._emit_changed)
        pos_row.addWidget(self.x_spin)

        self.y_spin = QDoubleSpinBox()
        self.y_spin.setRange(0.05, 0.95)
        self.y_spin.setSingleStep(0.02)
        self.y_spin.setPrefix('y=')
        self.y_spin.setFixedWidth(74)
        self.y_spin.valueChanged.connect(self._emit_changed)
        pos_row.addWidget(self.y_spin)

        self.bubble_combo = QComboBox()
        self.bubble_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.bubble_combo.setMinimumContentsLength(4)
        for label_zh, val in [('对白', 'speech'), ('独白', 'narration'), ('无字', 'none')]:
            self.bubble_combo.addItem(label_zh, val)
        self.bubble_combo.currentIndexChanged.connect(self._emit_changed)
        pos_row.addWidget(self.bubble_combo, 1)
        lay.addLayout(pos_row)

        # Row 3: Custom character name/base (visible only when char_id == '')
        self.custom_char_row = QWidget()
        cc_lay = QHBoxLayout(self.custom_char_row)
        cc_lay.setContentsMargins(0, 0, 0, 0)
        cc_lay.setSpacing(6)
        self.custom_name = QLineEdit(self._actor.get('custom_name', ''))
        self.custom_name.setPlaceholderText('临时角色名')
        self.custom_name.textChanged.connect(self._emit_changed)
        self.custom_base = QLineEdit(self._actor.get('custom_base_tags', ''))
        self.custom_base.setPlaceholderText('临时外貌底卡（1girl, ...）')
        self.custom_base.textChanged.connect(self._emit_changed)
        cc_lay.addWidget(self.custom_name, 1)
        cc_lay.addWidget(self.custom_base, 2)
        lay.addWidget(self.custom_char_row)

        # Row 4: Chinese dynamic outfit + action intent + dialogue intent
        self.custom_outfit_zh = QLineEdit(self._actor.get('custom_outfit_zh', ''))
        self.custom_outfit_zh.setMinimumWidth(40)
        self.custom_outfit_zh.setPlaceholderText('本格服装补充/变化（中文，如：开衫滑落露单肩 / 仅裹大浴巾）')
        self.custom_outfit_zh.textChanged.connect(self._emit_changed)
        lay.addWidget(self.custom_outfit_zh)

        self.intent_zh = QLineEdit(self._actor.get('intent_zh', ''))
        self.intent_zh.setMinimumWidth(40)
        self.intent_zh.setPlaceholderText('中文动作与表情意图（如：脸红带汗滴、双手护胸慌张后缩）')
        self.intent_zh.textChanged.connect(self._emit_changed)
        lay.addWidget(self.intent_zh)

        self.dialogue_intent_zh = QLineEdit(self._actor.get('dialogue_intent_zh', ''))
        self.dialogue_intent_zh.setMinimumWidth(40)
        self.dialogue_intent_zh.setPlaceholderText('中文台词大意（留空则按人设自动发挥）')
        self.dialogue_intent_zh.textChanged.connect(self._emit_changed)
        lay.addWidget(self.dialogue_intent_zh)

        # Row 5: Translated English tags + Japanese dialogue (editable)
        out_row = QHBoxLayout()
        out_row.setSpacing(4)
        self.outfit_tags = QLineEdit(self._actor.get('outfit_tags', ''))
        self.outfit_tags.setMinimumWidth(40)
        self.outfit_tags.setPlaceholderText('服装英文标签 (outfit_tags)')
        self.outfit_tags.textChanged.connect(self._on_tags_edited)
        out_row.addWidget(self.outfit_tags, 1)
        out_row.addWidget(_mini_btn('查词', lambda: self.tag_search_requested.emit(self.outfit_tags), '从静态 Danbooru 词典搜索插入'))
        lay.addLayout(out_row)

        act_row = QHBoxLayout()
        act_row.setSpacing(4)
        self.action_tags = QLineEdit(self._actor.get('action_tags', ''))
        self.action_tags.setMinimumWidth(40)
        self.action_tags.setPlaceholderText('动作/表情/景别英文标签 (action_tags)')
        self.action_tags.textChanged.connect(self._on_tags_edited)
        act_row.addWidget(self.action_tags, 1)
        act_row.addWidget(_mini_btn('查词', lambda: self.tag_search_requested.emit(self.action_tags), '从静态 Danbooru 词典搜索插入'))
        lay.addLayout(act_row)

        ja_row = QHBoxLayout()
        ja_row.setSpacing(6)
        self.dialogue_ja = QLineEdit(self._actor.get('dialogue_ja', ''))
        self.dialogue_ja.setMinimumWidth(40)
        self.dialogue_ja.setPlaceholderText('日语气泡台词（竖排直出，约 10–16 字）')
        self.dialogue_ja.textChanged.connect(self._emit_changed)
        ja_row.addWidget(self.dialogue_ja, 1)
        self.vocab_badge = QLabel('')
        self.vocab_badge.setStyleSheet('color: #8c939e; font-size: 11px;')
        ja_row.addWidget(self.vocab_badge)
        lay.addLayout(ja_row)

        # Populate initial values
        cidx = self.char_combo.findData(self._actor.get('char_id', ''))
        self.char_combo.setCurrentIndex(cidx if cidx >= 0 else 0)
        self._populate_outfits()
        oidx = self.outfit_combo.findData(self._actor.get('outfit_id', ''))
        self.outfit_combo.setCurrentIndex(oidx if oidx >= 0 else 0)
        pidx = self.pos_combo.findData(self._actor.get('position', 'center'))
        self.pos_combo.setCurrentIndex(pidx if pidx >= 0 else 0)
        bidx = self.bubble_combo.findData(self._actor.get('bubble_type', 'speech'))
        self.bubble_combo.setCurrentIndex(bidx if bidx >= 0 else 0)
        self.x_spin.setValue(float(self._actor.get('x', 0.5)))
        self.y_spin.setValue(float(self._actor.get('y', 0.5)))
        self.custom_char_row.setVisible(not bool(self.char_combo.currentData()))
        self._update_vocab_badge()
        self._loading = False

    def _populate_outfits(self) -> None:
        self.outfit_combo.blockSignals(True)
        self.outfit_combo.clear()
        self.outfit_combo.addItem('自定义服装', '')
        cid = self.char_combo.currentData()
        member = next((c for c in self._book.get('cast') or [] if c['id'] == cid), None)
        if member:
            for o in member.get('outfits') or []:
                self.outfit_combo.addItem(f'服装:{o["name"]}', o['id'])
        self.outfit_combo.blockSignals(False)

    def _on_char_changed(self) -> None:
        cid = self.char_combo.currentData() or ''
        self.custom_char_row.setVisible(not bool(cid))
        self._populate_outfits()
        if not self._loading:
            if self.outfit_combo.count() > 1:
                self.outfit_combo.setCurrentIndex(1)
                self._on_outfit_changed()
            self.changed.emit()

    def _on_outfit_changed(self) -> None:
        if self._loading:
            return
        cid = self.char_combo.currentData() or ''
        oid = self.outfit_combo.currentData() or ''
        member = next((c for c in self._book.get('cast') or [] if c['id'] == cid), None)
        if member and oid:
            outfit = next((o for o in member.get('outfits') or [] if o['id'] == oid), None)
            if outfit:
                if outfit.get('tags'):
                    self.outfit_tags.setText(outfit['tags'])
                if outfit.get('zh') and not self.custom_outfit_zh.text().strip():
                    self.custom_outfit_zh.setText(outfit['zh'])
        self.changed.emit()

    def _on_tags_edited(self) -> None:
        self._update_vocab_badge()
        self._emit_changed()

    def _update_vocab_badge(self) -> None:
        combined = ', '.join(x for x in (self.outfit_tags.text().strip(), self.action_tags.text().strip()) if x)
        if not combined:
            self.vocab_badge.setText('未转译')
            self.vocab_badge.setStyleSheet('color: #777; font-size: 11px;')
            return
        aud = danbooru.audit_tags_text(combined)
        rate = aud['hit_rate']
        col = '#1ed760' if rate >= 65 else ('#f59e0b' if rate >= 35 else '#9aa0a6')
        self.vocab_badge.setText(f'词库 {rate:.0f}%')
        self.vocab_badge.setToolTip(
            f"命中标准词({len(aud['matched'])}): {', '.join(aud['matched'][:12])}\n"
            f"自由描述词({len(aud['unmatched'])}): {', '.join(aud['unmatched'][:12])}"
        )
        self.vocab_badge.setStyleSheet(f'color: {col}; font-size: 11px; font-weight: 600;')

    def _emit_changed(self) -> None:
        if not self._loading:
            self.changed.emit()

    def to_dict(self) -> dict:
        return comic_book.normalize_actor_slot({
            'slot_id': self._actor['slot_id'],
            'char_id': self.char_combo.currentData() or '',
            'custom_name': self.custom_name.text().strip(),
            'custom_base_tags': self.custom_base.text().strip(),
            'outfit_id': self.outfit_combo.currentData() or '',
            'custom_outfit_zh': self.custom_outfit_zh.text().strip(),
            'outfit_tags': self.outfit_tags.text().strip(),
            'position': self.pos_combo.currentData() or 'center',
            'x': self.x_spin.value(),
            'y': self.y_spin.value(),
            'intent_zh': self.intent_zh.text().strip(),
            'action_tags': self.action_tags.text().strip(),
            'uc': self._actor.get('uc', ''),
            'bubble_type': self.bubble_combo.currentData() or 'speech',
            'dialogue_intent_zh': self.dialogue_intent_zh.text().strip(),
            'dialogue_ja': self.dialogue_ja.text().strip(),
        }, default_slot_id=self._actor['slot_id'])


class ComicPage(QWidget):
    """Standalone three-pane Comic Studio page integrated into RKImageEditor."""

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setAcceptDrops(True)
        self.setStyleSheet(_PANEL_CARD_STYLE)

        self.book: dict | None = None
        self.page: dict | None = None
        self.selected_panel_idx: int = 0
        self._actor_cards: list[ActorSlotCard] = []
        self._syncing_ui = False
        self._templates = [t for t in load_all_templates() if t.get('panels')]

        self._build_ui()
        self._load_initial_book()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(6)
        outer.addWidget(splitter, 1)

        # ---- LEFT PANE: Books, Pages & Assets ----
        left_frame = QFrame()
        left_frame.setObjectName('ComicPane')
        left_frame.setMinimumWidth(215)
        left_frame.setMaximumWidth(320)
        lf = QVBoxLayout(left_frame)
        lf.setContentsMargins(10, 10, 10, 10)
        lf.setSpacing(8)

        lf.addWidget(label('漫画册（Book）', 'section'))
        book_row = QHBoxLayout()
        book_row.setSpacing(4)
        self.book_combo = QComboBox()
        self.book_combo.currentIndexChanged.connect(self._on_book_selected)
        book_row.addWidget(self.book_combo, 1)
        book_row.addWidget(_mini_btn('+', self.create_new_book, '新建漫画册'))
        book_row.addWidget(_mini_btn('删', self.delete_current_book, '删除当前漫画册'))
        lf.addLayout(book_row)

        self.left_tabs = QTabWidget()
        lf.addWidget(self.left_tabs, 1)

        # Tab 1: Pages
        pages_tab = QWidget()
        pt = QVBoxLayout(pages_tab)
        pt.setContentsMargins(4, 6, 4, 4)
        pt.setSpacing(6)
        self.page_list = QListWidget()
        self.page_list.currentRowChanged.connect(self._on_page_selected)
        pt.addWidget(self.page_list, 1)

        pbtn1 = QHBoxLayout()
        pbtn1.addWidget(_mini_btn('+ 下一页', lambda: self.add_new_page(inherit=True), '新建下一页并继承上一页末尾场景与服装'))
        pbtn1.addWidget(_mini_btn('空白页', lambda: self.add_new_page(inherit=False), '新建空白分格页'))
        pt.addLayout(pbtn1)

        pbtn2 = QHBoxLayout()
        pbtn2.addWidget(_mini_btn('导入 Skill 卡', self.import_external_card_dialog, '导入旗舰模型生成的 .json / .png 分镜卡并提取角色库'))
        pbtn2.addWidget(_mini_btn('删页', self.delete_current_page))
        pt.addLayout(pbtn2)
        self.left_tabs.addTab(pages_tab, '页面')

        # Tab 2: Book Assets (Cast + Scenes + Style/Backend)
        assets_tab = QScrollArea()
        assets_tab.setWidgetResizable(True)
        assets_tab.setFrameShape(QFrame.Shape.NoFrame)
        assets_inner = QWidget()
        al = QVBoxLayout(assets_inner)
        al.setContentsMargins(4, 6, 4, 6)
        al.setSpacing(8)

        al.addWidget(label('本册角色库（含多套服装）', 'muted'))
        self.cast_list = QListWidget()
        self.cast_list.setFixedHeight(125)
        self.cast_list.itemDoubleClicked.connect(lambda _: self.edit_selected_cast())
        al.addWidget(self.cast_list)
        cbtns = QHBoxLayout()
        cbtns.addWidget(_mini_btn('+ 角色', self.add_cast_member))
        cbtns.addWidget(_mini_btn('编辑', self.edit_selected_cast))
        cbtns.addWidget(_mini_btn('删', self.delete_selected_cast))
        al.addLayout(cbtns)
        al.addWidget(_mini_btn('从「创作助手」导入角色', self.import_from_chat_chars))

        al.addWidget(label('本册场景预设', 'muted'))
        self.scene_list = QListWidget()
        self.scene_list.setFixedHeight(95)
        self.scene_list.itemDoubleClicked.connect(lambda _: self.edit_selected_scene())
        al.addWidget(self.scene_list)
        sbtns = QHBoxLayout()
        sbtns.addWidget(_mini_btn('+ 场景', self.add_scene_preset))
        sbtns.addWidget(_mini_btn('编辑', self.edit_selected_scene))
        sbtns.addWidget(_mini_btn('删', self.delete_selected_scene))
        al.addLayout(sbtns)

        al.addWidget(label('画风与默认后端设置', 'muted'))
        bform = QFormLayout()
        bform.setSpacing(5)
        self.book_title_edit = QLineEdit()
        self.book_series_edit = QLineEdit()
        self.book_series_edit.setPlaceholderText('如：original（同人作品可填对应系列标签）')
        self.book_color_combo = QComboBox()
        self.book_color_combo.addItem('全彩漫（无白边）', 'color')
        self.book_color_combo.addItem('黑白网点漫', 'mono')
        self.book_provider_combo = QComboBox()
        for p in comic_book.BACKEND_CHOICES:
            self.book_provider_combo.addItem(p, p)
        self.book_local_url = QLineEdit()
        self.book_local_model = QLineEdit()
        bform.addRow('册名', self.book_title_edit)
        bform.addRow('系列词', self.book_series_edit)
        bform.addRow('画风', self.book_color_combo)
        bform.addRow('主力', self.book_provider_combo)
        bform.addRow('本地URL', self.book_local_url)
        bform.addRow('本地模型', self.book_local_model)
        al.addLayout(bform)
        al.addWidget(_mini_btn('保存册设置', self.save_book_settings_from_ui))
        al.addStretch()
        assets_tab.setWidget(assets_inner)
        self.left_tabs.addTab(assets_tab, '本册资产')

        splitter.addWidget(left_frame)

        # ---- CENTER PANE: Visual Canvas + Toolbar + Compiled Preview ----
        center_frame = QFrame()
        center_frame.setObjectName('ComicPane')
        cf = QVBoxLayout(center_frame)
        cf.setContentsMargins(10, 10, 10, 10)
        cf.setSpacing(8)

        # Top toolbar
        tbar = QHBoxLayout()
        tbar.setSpacing(6)
        self.page_title_edit = QLineEdit()
        self.page_title_edit.setPlaceholderText('当前页标题')
        self.page_title_edit.setMinimumWidth(110)
        self.page_title_edit.setMaximumWidth(180)
        self.page_title_edit.editingFinished.connect(self._on_page_title_changed)
        tbar.addWidget(self.page_title_edit)

        self.template_combo = QComboBox()
        self.template_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.template_combo.setMinimumContentsLength(8)
        self.template_combo.addItem('切换分格模板…', '')
        for tmpl in self._templates:
            self.template_combo.addItem(f"{len(tmpl['panels'])}格 · {tmpl['name']}", tmpl['id'])
        self.template_combo.currentIndexChanged.connect(self._on_apply_template)
        tbar.addWidget(self.template_combo, 1)

        tbar.addWidget(_mini_btn('选格', lambda: self.canvas.set_tool('select')))
        tbar.addWidget(_mini_btn('画格', lambda: self.canvas.set_tool('draw')))
        tbar.addWidget(_mini_btn('横切', lambda: self.canvas.set_tool('knife_h')))
        tbar.addWidget(_mini_btn('竖切', lambda: self.canvas.set_tool('knife_v')))
        cf.addLayout(tbar)

        # Canvas + status metrics
        self.canvas = ComicPanelCanvas()
        self.canvas.layout_changed.connect(self._on_canvas_layout_changed)
        self.canvas.selection_changed.connect(self._on_canvas_selection_changed)
        cf.addWidget(self.canvas, 3)

        # Export & Metrics bar
        mbar = QHBoxLayout()
        mbar.setSpacing(8)
        self.slot_metric = QLabel('角色槽: 0 / 6')
        self.slot_metric.setStyleSheet('color: #a8b0bc; font-size: 12px; font-weight: 600;')
        self.token_metric = QLabel('估算 Token: 0')
        self.token_metric.setStyleSheet('color: #a8b0bc; font-size: 12px;')
        mbar.addWidget(self.slot_metric)
        mbar.addWidget(self.token_metric)
        mbar.addStretch()
        mbar.addWidget(_mini_btn('复制 Base', self.copy_base_prompt))
        mbar.addWidget(_mini_btn('导出 JSON', self.export_json_card))
        export_png_btn = MotionButton('导出 NAI 分镜卡 PNG', variant='primary')
        export_png_btn.clicked.connect(self.export_png_card)
        mbar.addWidget(export_png_btn)
        cf.addLayout(mbar)

        # Collapsible live compiled preview
        self.preview_tabs = QTabWidget()
        self.preview_tabs.setMaximumHeight(165)
        self.base_preview = QPlainTextEdit()
        self.base_preview.setReadOnly(True)
        self.chars_preview = QPlainTextEdit()
        self.chars_preview.setReadOnly(True)
        self.warn_preview = QPlainTextEdit()
        self.warn_preview.setReadOnly(True)
        self.preview_tabs.addTab(self.base_preview, 'Base Prompt')
        self.preview_tabs.addTab(self.chars_preview, '角色框预览')
        self.preview_tabs.addTab(self.warn_preview, '体检与提示')
        cf.addWidget(self.preview_tabs, 1)

        splitter.addWidget(center_frame)

        # ---- RIGHT PANE: Selected Panel Inspector ----
        right_frame = QFrame()
        right_frame.setObjectName('ComicPane')
        right_frame.setMinimumWidth(360)
        rf = QVBoxLayout(right_frame)
        rf.setContentsMargins(10, 10, 10, 10)
        rf.setSpacing(8)

        hdr = QHBoxLayout()
        self.panel_header = label('第 1 格检查器', 'section')
        hdr.addWidget(self.panel_header, 1)
        self.panel_backend_combo = QComboBox()
        self.panel_backend_combo.addItem('跟随册默认后端', '')
        for p in comic_book.BACKEND_CHOICES:
            self.panel_backend_combo.addItem(p, p)
        self.panel_backend_combo.currentIndexChanged.connect(self._on_panel_field_changed)
        hdr.addWidget(self.panel_backend_combo)
        rf.addLayout(hdr)

        # Cloud refusal inline fallback banner
        self.refusal_banner = QFrame()
        self.refusal_banner.setObjectName('RefusalBanner')
        rb = QHBoxLayout(self.refusal_banner)
        rb.setContentsMargins(8, 6, 8, 6)
        self.refusal_label = QLabel('云端模型因内容安全拒绝了本格请求。')
        self.refusal_label.setWordWrap(True)
        self.refusal_label.setStyleSheet('color: #ffbeb3; font-size: 12px;')
        rb.addWidget(self.refusal_label, 1)
        retry_local_btn = MotionButton('改用本地 Qwen3.5 重试本格', variant='primary')
        retry_local_btn.clicked.connect(self.retry_selected_panel_local)
        rb.addWidget(retry_local_btn)
        self.refusal_banner.setVisible(False)
        rf.addWidget(self.refusal_banner)

        # Scrollable inspector body
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setMinimumWidth(0)
        body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 6, 0)
        bl.setSpacing(8)

        # Scene & Shot
        sc_row = QHBoxLayout()
        sc_row.setSpacing(6)
        self.scene_preset_combo = QComboBox()
        self.scene_preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scene_preset_combo.setMinimumContentsLength(6)
        self.scene_preset_combo.currentIndexChanged.connect(self._on_scene_preset_picked)
        sc_row.addWidget(self.scene_preset_combo, 1)
        self.shot_combo = QComboBox()
        self.shot_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.shot_combo.setMinimumContentsLength(6)
        for s in comic_book.SHOT_PRESETS:
            self.shot_combo.addItem(s, s)
        self.shot_combo.setEditable(True)
        self.shot_combo.currentTextChanged.connect(self._on_panel_field_changed)
        sc_row.addWidget(self.shot_combo, 1)
        bl.addLayout(sc_row)

        self.scene_zh_edit = QLineEdit()
        self.scene_zh_edit.setMinimumWidth(40)
        self.scene_zh_edit.setPlaceholderText('本格中文场景与光影（如：蒸汽弥漫的温泉木质更衣间，暖色纸灯笼光）')
        self.scene_zh_edit.textChanged.connect(self._on_panel_field_changed)
        bl.addWidget(self.scene_zh_edit)

        st_row = QHBoxLayout()
        st_row.setSpacing(4)
        self.scene_tags_edit = QLineEdit()
        self.scene_tags_edit.setMinimumWidth(40)
        self.scene_tags_edit.setPlaceholderText('纯英文环境 Danbooru 标签 (scene_tags)')
        self.scene_tags_edit.textChanged.connect(self._on_panel_field_changed)
        st_row.addWidget(self.scene_tags_edit, 1)
        st_row.addWidget(_mini_btn('查词', lambda: self._open_tag_search(self.scene_tags_edit)))
        bl.addLayout(st_row)

        # Actors container
        act_hdr = QHBoxLayout()
        act_hdr.addWidget(label('本格出场角色槽', 'muted'))
        act_hdr.addStretch()
        act_hdr.addWidget(_mini_btn('+ 添加角色槽', self.add_actor_to_selected_panel))
        bl.addLayout(act_hdr)

        self.actors_box = QVBoxLayout()
        self.actors_box.setSpacing(8)
        bl.addLayout(self.actors_box)
        bl.addStretch()

        scroll.setWidget(body)
        rf.addWidget(scroll, 1)

        # Bottom AI translation buttons
        act_bar = QHBoxLayout()
        act_bar.setSpacing(6)
        self.btn_translate_panel = MotionButton('翻译本格', variant='primary')
        self.btn_translate_panel.clicked.connect(lambda: self.run_translate_panel(mode='full'))
        self.btn_dialogue_only = MotionButton('仅润色日语', variant='ghost')
        self.btn_dialogue_only.clicked.connect(lambda: self.run_translate_panel(mode='dialogue_only'))
        self.btn_translate_page = MotionButton('翻译整页', variant='ghost')
        self.btn_translate_page.clicked.connect(self.run_translate_page)
        act_bar.addWidget(self.btn_translate_panel, 2)
        act_bar.addWidget(self.btn_dialogue_only, 1)
        act_bar.addWidget(self.btn_translate_page, 1)
        rf.addLayout(act_bar)

        self.studio.run_buttons.extend([self.btn_translate_panel, self.btn_dialogue_only, self.btn_translate_page])
        splitter.addWidget(right_frame)
        splitter.setSizes([215, 515, 470])

    # ------------------------------------------------------------------
    # Drag & Drop Support (.json / .png Skill cards)
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in ('.json', '.png', '.md', '.txt'):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and Path(path).suffix.lower() in ('.json', '.png', '.md', '.txt'):
                self.import_external_card(path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    # ------------------------------------------------------------------
    # Book & Page Lifecycle
    # ------------------------------------------------------------------

    def _load_initial_book(self) -> None:
        saved = (self.studio.settings or {}).get('comic_studio') or {}
        last_book_id = str(saved.get('book_id') or '').strip()
        books = comic_book.list_books()
        if not books:
            chat_prof = ((self.studio.settings or {}).get('chat_tools') or {})
            default_prov = chat_prof.get('provider') or 'DeepSeek'
            book = comic_book.save_book(comic_book.new_book('我的第一本漫画册', default_provider=default_prov))
            page = comic_book.save_page(book['id'], comic_book.new_page(book, title='第 1 页'))
            book['page_ids'].append(page['id'])
            book = comic_book.save_book(book)
            books = comic_book.list_books()
            last_book_id = book['id']

        self._refresh_book_combo(select_book_id=last_book_id or books[0]['id'])

    def _refresh_book_combo(self, select_book_id: str = '') -> None:
        books = comic_book.list_books()
        self.book_combo.blockSignals(True)
        self.book_combo.clear()
        for b in books:
            self.book_combo.addItem(f"{b['title']} ({b['page_count']}页)", b['id'])
        target_idx = 0
        if select_book_id:
            found = self.book_combo.findData(select_book_id)
            if found >= 0:
                target_idx = found
        if self.book_combo.count() > 0:
            self.book_combo.setCurrentIndex(target_idx)
        self.book_combo.blockSignals(False)
        if self.book_combo.count() > 0:
            self._open_book(str(self.book_combo.currentData()))

    def _on_book_selected(self, idx: int) -> None:
        if idx < 0:
            return
        bid = str(self.book_combo.currentData() or '')
        if bid and (self.book is None or self.book['id'] != bid):
            self._open_book(bid)

    def _open_book(self, book_id: str) -> None:
        try:
            self.book = comic_book.load_book(book_id)
        except Exception as exc:
            self.studio.notice(f'加载漫画册失败：{exc}', True)
            return
        if not self.book['page_ids']:
            page = comic_book.save_page(self.book['id'], comic_book.new_page(self.book, title='第 1 页'))
            self.book['page_ids'].append(page['id'])
            self.book = comic_book.save_book(self.book)

        self._refresh_book_assets_ui()
        self._refresh_page_list(select_page_id=self.book['page_ids'][0])

    def _refresh_book_assets_ui(self) -> None:
        if not self.book:
            return
        self._syncing_ui = True
        self.book_title_edit.setText(self.book.get('title', ''))
        self.book_series_edit.setText(self.book.get('series_tag', ''))
        cidx = self.book_color_combo.findData(self.book.get('color_mode', 'color'))
        self.book_color_combo.setCurrentIndex(cidx if cidx >= 0 else 0)
        pidx = self.book_provider_combo.findData(self.book.get('default_provider', 'DeepSeek'))
        self.book_provider_combo.setCurrentIndex(pidx if pidx >= 0 else 0)
        self.book_local_url.setText(self.book.get('local_url', comic_book.DEFAULT_LOCAL_URL))
        self.book_local_model.setText(self.book.get('local_model', comic_book.DEFAULT_LOCAL_MODEL))

        self.cast_list.clear()
        for c in self.book.get('cast') or []:
            self.cast_list.addItem(f"{c['name']}  ({len(c.get('outfits') or [])} 套服装)")

        self.scene_list.clear()
        self.scene_preset_combo.blockSignals(True)
        self.scene_preset_combo.clear()
        self.scene_preset_combo.addItem('选择场景预设…', '')
        for s in self.book.get('scenes') or []:
            self.scene_list.addItem(s['name'])
            self.scene_preset_combo.addItem(s['name'], s['id'])
        self.scene_preset_combo.blockSignals(False)
        self._syncing_ui = False

    def _refresh_page_list(self, select_page_id: str = '') -> None:
        if not self.book:
            return
        self.page_list.blockSignals(True)
        self.page_list.clear()
        target_row = 0
        for row_idx, pid in enumerate(self.book.get('page_ids') or []):
            try:
                p = comic_book.load_page(self.book['id'], pid)
                tag = '导入' if p.get('source_kind') == 'external_import' else f"{len(p['layout']['panels'])}格"
                item = QListWidgetItem(f"P{row_idx + 1} · {p.get('title', '未命名')}  [{tag}]")
            except Exception:
                item = QListWidgetItem(f'P{row_idx + 1} · (读取失败)')
            item.setData(Qt.ItemDataRole.UserRole, pid)
            self.page_list.addItem(item)
            if pid == select_page_id:
                target_row = row_idx
        self.page_list.blockSignals(False)
        if self.page_list.count() > 0:
            self.page_list.setCurrentRow(target_row)
            self._open_page(str(self.page_list.item(target_row).data(Qt.ItemDataRole.UserRole)))

    def _on_page_selected(self, row: int) -> None:
        if not self.book or row < 0:
            return
        item = self.page_list.item(row)
        if item is not None:
            self._open_page(str(item.data(Qt.ItemDataRole.UserRole)))

    def _open_page(self, page_id: str) -> None:
        if not self.book:
            return
        try:
            self.page = comic_book.load_page(self.book['id'], page_id)
        except Exception as exc:
            self.studio.notice(f'读取页面失败：{exc}', True)
            return
        self._syncing_ui = True
        self.page_title_edit.setText(self.page.get('title', ''))
        self.canvas.load_external_layout(self.page['layout'])
        self.selected_panel_idx = 0
        self.refusal_banner.setVisible(False)
        self._syncing_ui = False
        self._load_selected_panel_inspector()
        self._refresh_compiled_preview()

    def create_new_book(self) -> None:
        title, ok = QInputDialog.getText(self, '新建漫画册', '请输入漫画册名称：')
        if not ok or not title.strip():
            return
        prov = self.book['default_provider'] if self.book else 'DeepSeek'
        book = comic_book.save_book(comic_book.new_book(title.strip(), default_provider=prov))
        page = comic_book.save_page(book['id'], comic_book.new_page(book, title='第 1 页'))
        book['page_ids'].append(page['id'])
        book = comic_book.save_book(book)
        self._refresh_book_combo(select_book_id=book['id'])
        self.studio.notice(f'已创建漫画册：{book["title"]}')

    def delete_current_book(self) -> None:
        if not self.book:
            return
        if len(comic_book.list_books()) <= 1:
            self.studio.notice('至少保留一本漫画册。', True)
            return
        reply = QMessageBox.question(self, '删除漫画册', f'确定删除「{self.book["title"]}」及其全部页面吗？')
        if reply != QMessageBox.StandardButton.Yes:
            return
        comic_book.delete_book(self.book['id'])
        self.book = None
        self.page = None
        self._refresh_book_combo()

    def add_new_page(self, inherit: bool = True) -> None:
        if not self.book:
            return
        prev = self.page if inherit else None
        page = comic_book.new_page(self.book, inherit_from=prev)
        page = comic_book.save_page(self.book['id'], page)
        self.book['page_ids'].append(page['id'])
        self.book = comic_book.save_book(self.book)
        self._refresh_book_combo(select_book_id=self.book['id'])
        self._refresh_page_list(select_page_id=page['id'])
        self.studio.notice(f'已新增 {page["title"]}' + ('（已继承上页角色与场景）' if inherit and prev else ''))

    def delete_current_page(self) -> None:
        if not self.book or not self.page:
            return
        if len(self.book['page_ids']) <= 1:
            self.studio.notice('每本漫画册至少保留 1 页。', True)
            return
        self.book = comic_book.delete_page(self.book, self.page['id'])
        self._refresh_book_combo(select_book_id=self.book['id'])
        self._refresh_page_list(select_page_id=self.book['page_ids'][0])

    # ------------------------------------------------------------------
    # Assets Editing & External Import
    # ------------------------------------------------------------------

    def add_cast_member(self) -> None:
        if not self.book:
            return
        dlg = CastEditorDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.book['cast'].append(dlg.result_member())
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()
            self._load_selected_panel_inspector()

    def edit_selected_cast(self) -> None:
        if not self.book:
            return
        row = self.cast_list.currentRow()
        if not (0 <= row < len(self.book['cast'])):
            return
        dlg = CastEditorDialog(self.book['cast'][row], parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.book['cast'][row] = dlg.result_member()
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()
            self._load_selected_panel_inspector()
            self._refresh_compiled_preview()

    def delete_selected_cast(self) -> None:
        if not self.book:
            return
        row = self.cast_list.currentRow()
        if 0 <= row < len(self.book['cast']):
            self.book['cast'].pop(row)
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()
            self._load_selected_panel_inspector()

    def import_from_chat_chars(self) -> None:
        if not self.book:
            return
        added = comic_book.import_chat_characters_into_book(self.book)
        self.book = comic_book.load_book(self.book['id'])
        self._refresh_book_assets_ui()
        self._load_selected_panel_inspector()
        self.studio.notice(f'已从「创作助手」导入 {added} 个角色。' if added else '没有可导入的新角色。')

    def add_scene_preset(self) -> None:
        if not self.book:
            return
        dlg = SceneEditorDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.book['scenes'].append(dlg.result_scene())
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()

    def edit_selected_scene(self) -> None:
        if not self.book:
            return
        row = self.scene_list.currentRow()
        if not (0 <= row < len(self.book['scenes'])):
            return
        dlg = SceneEditorDialog(self.book['scenes'][row], parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.book['scenes'][row] = dlg.result_scene()
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()

    def delete_selected_scene(self) -> None:
        if not self.book:
            return
        row = self.scene_list.currentRow()
        if 0 <= row < len(self.book['scenes']):
            self.book['scenes'].pop(row)
            self.book = comic_book.save_book(self.book)
            self._refresh_book_assets_ui()

    def save_book_settings_from_ui(self) -> None:
        if not self.book:
            return
        self.book['title'] = self.book_title_edit.text().strip() or self.book['title']
        self.book['series_tag'] = self.book_series_edit.text().strip()
        color_mode = self.book_color_combo.currentData() or 'color'
        if color_mode != self.book.get('color_mode'):
            self.book['color_mode'] = color_mode
            self.book['style_header'] = comic_book.DEFAULT_MONO_STYLE if color_mode == 'mono' else comic_book.DEFAULT_COLOR_STYLE
            self.book['default_uc'] = comic_book.DEFAULT_MONO_UC if color_mode == 'mono' else comic_book.DEFAULT_COLOR_UC
        self.book['default_provider'] = self.book_provider_combo.currentData() or 'DeepSeek'
        self.book['local_url'] = self.book_local_url.text().strip() or comic_book.DEFAULT_LOCAL_URL
        self.book['local_model'] = self.book_local_model.text().strip() or comic_book.DEFAULT_LOCAL_MODEL
        self.book = comic_book.save_book(self.book)
        self._refresh_book_combo(select_book_id=self.book['id'])
        self._refresh_compiled_preview()
        self.studio.notice('本册设置已保存。')

    def import_external_card_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            '导入外部 Skill 分镜卡',
            '',
            '分镜卡 (*.json *.png *.md *.txt)',
        )
        if path:
            self.import_external_card(path)

    def import_external_card(self, path: str) -> None:
        if not self.book:
            return
        try:
            extracted = comic_book.inspect_external_card(path)
        except Exception as exc:
            self.studio.notice(f'解析分镜卡失败：{exc}', True)
            return
        dlg = ExternalImportDialog(extracted, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.book, page = comic_book.apply_external_import_to_book(
            self.book,
            extracted,
            selected_char_keys=dlg.selected_char_keys(),
            apply_style=dlg.apply_style_cb.isChecked(),
        )
        self._refresh_book_combo(select_book_id=self.book['id'])
        self._refresh_page_list(select_page_id=page['id'])
        self.studio.notice(f'已导入分镜页「{page["title"]}」，角色库共 {len(self.book["cast"])} 人。')

    # ------------------------------------------------------------------
    # Canvas & Selected Panel Inspector Synchronization
    # ------------------------------------------------------------------

    def _on_page_title_changed(self) -> None:
        if self._syncing_ui or not self.book or not self.page:
            return
        self.page['title'] = self.page_title_edit.text().strip() or self.page['title']
        self.page = comic_book.save_page(self.book['id'], self.page)
        self._refresh_page_list(select_page_id=self.page['id'])

    def _on_apply_template(self, idx: int) -> None:
        if self._syncing_ui or not self.book or not self.page or idx <= 0:
            return
        tid = str(self.template_combo.currentData() or '')
        self.template_combo.blockSignals(True)
        self.template_combo.setCurrentIndex(0)
        self.template_combo.blockSignals(False)
        if not tid:
            return
        new_lay = layout_from_template(tid, templates=self._templates)
        if isinstance(self.book.get('canvas'), dict):
            new_lay['canvas'].update(self.book['canvas'])
        self.canvas.set_layout_data(new_lay, record_undo=True, keep_selection=False)

    def _on_canvas_layout_changed(self, layout: dict) -> None:
        if self._syncing_ui or not self.book or not self.page:
            return
        self.page['layout'] = layout
        comic_book.sync_page_panel_states(self.page)
        # Re-clamp slot coordinates gently when panels change
        for lp, ps in zip(self.page['layout']['panels'], self.page['panel_states']):
            r = lp['rect']
            for idx_a, a in enumerate(ps['actors']):
                if not (r['x'] <= a['x'] <= r['x'] + r['w'] and r['y'] <= a['y'] <= r['y'] + r['h']):
                    a['x'], a['y'] = comic_book.compute_slot_xy(r, a['position'], len(ps['actors']), idx_a)
        self.page = comic_book.save_page(self.book['id'], self.page)
        self._load_selected_panel_inspector()
        self._refresh_compiled_preview()

    def _on_canvas_selection_changed(self, indices: list) -> None:
        if self._syncing_ui or not self.page:
            return
        if indices:
            self.selected_panel_idx = int(indices[0])
            self.refusal_banner.setVisible(False)
            self._load_selected_panel_inspector()

    def _clear_actor_cards(self) -> None:
        for card in self._actor_cards:
            card.setParent(None)
            card.deleteLater()
        self._actor_cards.clear()
        while self.actors_box.count():
            item = self.actors_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _load_selected_panel_inspector(self) -> None:
        if not self.book or not self.page:
            return
        panels = self.page['layout']['panels']
        states = self.page['panel_states']
        if not panels or not states:
            self.panel_header.setText('当前页无分格（请先选模板或画格）')
            self._clear_actor_cards()
            return
        self.selected_panel_idx = max(0, min(self.selected_panel_idx, len(states) - 1))
        lp = panels[self.selected_panel_idx]
        ps = states[self.selected_panel_idx]

        self._syncing_ui = True
        self.panel_header.setText(f"第 {lp['index']} 格 · {lp.get('position_zh', '')}")
        bidx = self.panel_backend_combo.findData(ps.get('backend_override', ''))
        self.panel_backend_combo.setCurrentIndex(bidx if bidx >= 0 else 0)

        sidx = self.scene_preset_combo.findData(ps.get('scene_preset_id', ''))
        self.scene_preset_combo.setCurrentIndex(sidx if sidx >= 0 else 0)
        self.shot_combo.setCurrentText(ps.get('shot_zh') or comic_book.SHOT_PRESETS[0])
        self.scene_zh_edit.setText(ps.get('scene_zh', ''))
        self.scene_tags_edit.setText(ps.get('scene_tags', ''))

        self._clear_actor_cards()
        for idx_a, actor in enumerate(ps.get('actors') or []):
            col = _MARKER_HEX[(self.selected_panel_idx + idx_a) % len(_MARKER_HEX)]
            card = ActorSlotCard(self.book, actor, color_hex=col, parent=self)
            card.changed.connect(self._on_panel_field_changed)
            card.remove_requested.connect(self._remove_actor_card)
            card.tag_search_requested.connect(self._open_tag_search)
            self._actor_cards.append(card)
            self.actors_box.addWidget(card)
        self._syncing_ui = False

    def _on_scene_preset_picked(self, idx: int) -> None:
        if self._syncing_ui or not self.book or idx <= 0:
            return
        sid = str(self.scene_preset_combo.currentData() or '')
        scene = next((s for s in self.book.get('scenes') or [] if s['id'] == sid), None)
        if scene:
            self._syncing_ui = True
            self.scene_zh_edit.setText(scene.get('zh') or scene['name'])
            if scene.get('tags'):
                self.scene_tags_edit.setText(scene['tags'])
            self._syncing_ui = False
            self._on_panel_field_changed()

    def _on_panel_field_changed(self) -> None:
        if self._syncing_ui or not self.book or not self.page:
            return
        if not (0 <= self.selected_panel_idx < len(self.page['panel_states'])):
            return
        ps = self.page['panel_states'][self.selected_panel_idx]
        ps['backend_override'] = str(self.panel_backend_combo.currentData() or '')
        ps['scene_preset_id'] = str(self.scene_preset_combo.currentData() or '')
        shot = self.shot_combo.currentText().strip()
        ps['shot_zh'] = '' if shot == comic_book.SHOT_PRESETS[0] else shot
        ps['scene_zh'] = self.scene_zh_edit.text().strip()
        ps['scene_tags'] = self.scene_tags_edit.text().strip()
        ps['actors'] = [card.to_dict() for card in self._actor_cards]
        # Mirror brief scene text into canvas panel role for visual clarity
        if ps['scene_zh'] and self.selected_panel_idx < len(self.page['layout']['panels']):
            self.page['layout']['panels'][self.selected_panel_idx]['role'] = ps['scene_zh'][:28]
        self.page = comic_book.save_page(self.book['id'], self.page)
        self._refresh_compiled_preview()

    def add_actor_to_selected_panel(self) -> None:
        if not self.book or not self.page:
            return
        if not (0 <= self.selected_panel_idx < len(self.page['panel_states'])):
            return
        ps = self.page['panel_states'][self.selected_panel_idx]
        rect = self.page['layout']['panels'][self.selected_panel_idx]['rect']
        existing = ps['actors']
        next_id = max((a['slot_id'] for a in existing), default=0) + 1
        pos = 'center' if len(existing) == 0 else ('left' if existing[-1].get('position') == 'right' else 'right')
        x, y = comic_book.compute_slot_xy(rect, pos, len(existing) + 1, len(existing))
        default_cid = self.book['cast'][0]['id'] if self.book.get('cast') else ''
        default_oid = ''
        default_otags = ''
        if default_cid and self.book['cast'][0].get('outfits'):
            first_o = self.book['cast'][0]['outfits'][0]
            default_oid = first_o['id']
            default_otags = first_o.get('tags', '')
        ps['actors'].append(comic_book.normalize_actor_slot({
            'slot_id': next_id,
            'char_id': default_cid,
            'outfit_id': default_oid,
            'outfit_tags': default_otags,
            'position': pos,
            'x': x,
            'y': y,
            'bubble_type': 'speech',
        }, default_slot_id=next_id, rect=rect))
        self.page = comic_book.save_page(self.book['id'], self.page)
        self._load_selected_panel_inspector()
        self._refresh_compiled_preview()

    def _remove_actor_card(self, card: ActorSlotCard) -> None:
        if not self.book or not self.page or card not in self._actor_cards:
            return
        idx = self._actor_cards.index(card)
        ps = self.page['panel_states'][self.selected_panel_idx]
        if 0 <= idx < len(ps['actors']):
            ps['actors'].pop(idx)
            self.page = comic_book.save_page(self.book['id'], self.page)
            self._load_selected_panel_inspector()
            self._refresh_compiled_preview()

    def _open_tag_search(self, target_edit: QLineEdit) -> None:
        dlg = DanbooruSearchDialog('', parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_tag:
            cur = target_edit.text().strip().rstrip(',')
            target_edit.setText(f'{cur}, {dlg.selected_tag}' if cur else dlg.selected_tag)

    def _refresh_compiled_preview(self) -> None:
        if not self.book or not self.page:
            return
        compiled = comic_book.compile_page_card(self.book, self.page)
        card = compiled['card']
        nai = card['nai']

        # Update character marker overlay on canvas
        markers = []
        for idx_c, ch in enumerate(nai['characters']):
            markers.append({
                'x': ch['x'],
                'y': ch['y'],
                'label': ch['label'].split('(')[-1].rstrip(')') if '(' in ch['label'] else ch['label'][:8],
                'color': _MARKER_HEX[idx_c % len(_MARKER_HEX)],
            })
        self.canvas.set_character_markers(markers)

        slots = compiled['char_slot_count']
        scol = '#ef4444' if slots > 6 else '#1ed760'
        self.slot_metric.setText(f'角色槽: {slots} / 6')
        self.slot_metric.setStyleSheet(f'color: {scol}; font-size: 12px; font-weight: 600;')

        toks = compiled['est_total_tokens']
        tcol = '#1ed760' if toks <= 900 else '#f59e0b'
        hit = compiled['vocab_audit']['hit_rate']
        self.token_metric.setText(f'~{toks} tok · 词库 {hit:.0f}%')
        self.token_metric.setStyleSheet(f'color: {tcol}; font-size: 12px;')

        self.base_preview.setPlainText(nai['base_prompt'])
        char_lines = [
            f"[{i}] {c['label']} @ ({c['x']}, {c['y']})\n{c['prompt']}" + (f"\nUC: {c['uc']}" if c.get('uc') else '')
            for i, c in enumerate(nai['characters'], 1)
        ]
        self.chars_preview.setPlainText('\n\n'.join(char_lines) if char_lines else '（尚未添加角色槽）')
        warns = compiled['warnings']
        self.warn_preview.setPlainText('\n'.join(f'⚠ {w}' for w in warns) if warns else '✅ 分格、角色槽数量、坐标与 Token 预算体检全部通过。')

    # ------------------------------------------------------------------
    # AI Translation Tasks (Single Panel / Whole Page / Local Fallback)
    # ------------------------------------------------------------------

    def run_translate_panel(self, mode: str = 'full', force_provider: str = '') -> None:
        if self.studio.busy or not self.book or not self.page:
            return
        if not (0 <= self.selected_panel_idx < len(self.page['panel_states'])):
            self.studio.notice('请先选中一个漫画格。', True)
            return
        self._on_panel_field_changed()
        self.refusal_banner.setVisible(False)

        book_snap = copy.deepcopy(self.book)
        page_snap = copy.deepcopy(self.page)
        p_idx = self.selected_panel_idx
        settings_snap = copy.deepcopy(self.studio.settings)
        title = f'漫画工坊 · 润色第 {p_idx + 1} 格日语' if mode == 'dialogue_only' else f'漫画工坊 · 转译第 {p_idx + 1} 格'

        def work(emit, stop):
            emit({'type': 'status', 'text': f'正在检索静态 Danbooru 词库并转译第 {p_idx + 1} 格…'})
            try:
                res = comic_book.translate_panel(
                    book_snap,
                    page_snap,
                    p_idx,
                    provider=force_provider,
                    app_settings=settings_snap,
                    mode=mode,
                    stop=stop,
                )
                return {'kind': 'comic_panel_translated', 'result': res, 'mode': mode}
            except comic_book.ContentRefusalError as exc:
                return {'kind': 'comic_panel_refused', 'panel_index': p_idx, 'message': str(exc), 'mode': mode}

        self.studio.start_task(title, work, kind='comic')

    def retry_selected_panel_local(self) -> None:
        self.run_translate_panel(mode='full', force_provider=comic_book.LOCAL_PROVIDER_KEY)

    def run_translate_page(self) -> None:
        if self.studio.busy or not self.book or not self.page:
            return
        self._on_panel_field_changed()
        self.refusal_banner.setVisible(False)
        book_snap = copy.deepcopy(self.book)
        page_snap = copy.deepcopy(self.page)
        settings_snap = copy.deepcopy(self.studio.settings)

        def work(emit, stop):
            res = comic_book.translate_page_panels(
                book_snap,
                page_snap,
                app_settings=settings_snap,
                stop=stop,
                progress=lambda s: emit({'type': 'status', 'text': s}),
            )
            return {'kind': 'comic_page_translated', 'result': res}

        self.studio.start_task(f'漫画工坊 · 批量转译 {self.page["title"]}', work, kind='comic')

    def accept_result(self, payload: dict) -> None:
        if not self.book or not self.page:
            return
        kind = payload.get('kind')
        if kind == 'comic_panel_refused':
            self.refusal_label.setText(payload.get('message') or '云端模型拒绝处理本格内容。')
            self.refusal_banner.setVisible(True)
            self.studio.notice('云端触发内容审查，请点击右侧横幅一键切到本地 Qwen3.5 重试本格。')
            return
        if kind == 'comic_panel_translated':
            res = payload['result']
            idx = res['panel_index']
            if 0 <= idx < len(self.page['panel_states']):
                self.page['panel_states'][idx] = res['panel_state']
                self.page = comic_book.save_page(self.book['id'], self.page)
                self._load_selected_panel_inspector()
                self._refresh_compiled_preview()
                hit = res['vocab_audit']['hit_rate']
                self.studio.notice(
                    f"第 {idx + 1} 格完成（{res['provider']} · {res['latency_s']}s · 词库命中 {hit:.0f}%）"
                )
            return
        if kind == 'comic_page_translated':
            res = payload['result']
            self.page['panel_states'] = res['panel_states']
            self.page = comic_book.save_page(self.book['id'], self.page)
            self._load_selected_panel_inspector()
            self._refresh_compiled_preview()
            done_n = len(res.get('translated_indices') or [])
            ref_list = res.get('refused_indices') or []
            if ref_list:
                first_ref = ref_list[0]
                self.selected_panel_idx = first_ref['panel_index']
                self._load_selected_panel_inspector()
                self.refusal_label.setText(f"第 {first_ref['panel_index'] + 1} 格被云端拦截：{first_ref['message']}")
                self.refusal_banner.setVisible(True)
                self.studio.notice(f'整页已完成 {done_n} 格，有 {len(ref_list)} 格触发云端审查，可一键切本地重试。')
            else:
                self.studio.notice(f'整页批量转译完成（共 {done_n} 格）。')

    # ------------------------------------------------------------------
    # Export & Settings Persistence
    # ------------------------------------------------------------------

    def copy_base_prompt(self) -> None:
        QApplication.clipboard().setText(self.base_preview.toPlainText())
        self.studio.notice('已复制完整 Base Prompt。')

    def export_json_card(self) -> None:
        if not self.book or not self.page:
            return
        compiled = comic_book.compile_page_card(self.book, self.page)
        default_name = f"p{int(self.page.get('page_number', 1)):03d}_{self.page['id']}.json"
        path, _ = QFileDialog.getSaveFileName(self, '导出标准分镜卡 JSON', default_name, 'JSON (*.json)')
        if not path:
            return
        Path(path).write_text(json.dumps(compiled['card'], ensure_ascii=False, indent=2), encoding='utf-8')
        self.studio.notice(f'已导出分镜卡 JSON：{Path(path).name}')

    def export_png_card(self) -> None:
        if not self.book or not self.page:
            return
        try:
            res = comic_book.export_page_card(self.book, self.page)
        except Exception as exc:
            self.studio.notice(f'导出 PNG 分镜卡失败：{exc}', True)
            return
        self.studio.notice(res['summary'])
        folder = str(Path(res['png_path']).parent)
        if os.name == 'nt' and os.path.isdir(folder) and not os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
            try:
                os.startfile(folder)
            except OSError:
                pass

    def settings(self) -> dict:
        return {
            'book_id': self.book['id'] if self.book else '',
            'page_id': self.page['id'] if self.page else '',
        }
