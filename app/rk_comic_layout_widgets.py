"""Interactive comic panel layout canvas, visual template gallery, and standardized inspector widgets."""
import copy
import json
import uuid
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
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

from rk_comic_layout import (
    CANVAS_PRESETS,
    MIN_PANEL_SIZE,
    TEMPLATE_CATEGORIES,
    add_panel,
    auto_order_layout,
    clear_layout_panels,
    default_layout,
    delete_panels,
    export_layout_png,
    extract_layout_from_text,
    layout_from_template,
    load_all_templates,
    load_custom_templates,
    merge_panels,
    normalize_layout,
    normalize_template,
    reflow_layout_canvas,
    reorder_panel,
    save_custom_templates,
    split_panel,
    standardized_export_dict,
    update_panel_rect,
    update_panel_role,
)
from rk_qt_widgets import MotionButton, divider, field_block, label

_COMPACT_BTN_IDLE = (
    'QPushButton { background: #222222; color: #e2e2e2; border: 1px solid #2e2e2e; '
    'border-radius: 6px; padding: 2px 8px; font-size: 12px; font-weight: 500; }'
    'QPushButton:hover { background: #2d2d2d; color: #ffffff; border-color: #3f3f3f; }'
    'QPushButton:disabled { background: #1a1a1a; color: #5f5f5f; border-color: #242424; }'
)
_COMPACT_BTN_ACTIVE = (
    'QPushButton { background: #1ed760; color: #000000; border: 1px solid #1ed760; '
    'border-radius: 6px; padding: 2px 8px; font-size: 12px; font-weight: 700; }'
    'QPushButton:hover { background: #3be477; }'
)
_COMPACT_BTN_SUBTLE = (
    'QPushButton { background: transparent; color: #c8c8c8; border: 1px solid #2b2b2b; '
    'border-radius: 6px; padding: 2px 7px; font-size: 11px; }'
    'QPushButton:hover { background: #282828; color: #ffffff; }'
)


def _tool_btn(text, cb, tip='', subtle=False, height=26):
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFixedHeight(height)
    btn.setMinimumWidth(0)
    btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    btn.setStyleSheet(_COMPACT_BTN_SUBTLE if subtle else _COMPACT_BTN_IDLE)
    if tip:
        btn.setToolTip(tip)
    btn.clicked.connect(cb)
    return btn


class LayoutMiniPreview(QWidget):
    """Crisp vector thumbnail preview of any comic layout."""
    def __init__(self, layout=None, parent=None):
        super().__init__(parent)
        self._layout = normalize_layout(layout) if layout else default_layout()
        self._active = False
        self.setMinimumSize(34, 46)

    def set_layout_data(self, layout):
        self._layout = normalize_layout(layout) if layout else default_layout()
        self.update()

    def set_active(self, active):
        self._active = bool(active)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(1, self.width() - 4)
        h = max(1, self.height() - 4)
        canvas = self._layout['canvas']
        aspect = canvas['width'] / float(max(canvas['height'], 1))
        if w / float(h) > aspect:
            ph = h
            pw = ph * aspect
        else:
            pw = w
            ph = pw / aspect
        ox = (self.width() - pw) * 0.5
        oy = (self.height() - ph) * 0.5
        page = QRectF(ox, oy, pw, ph)

        p.setPen(QPen(QColor('#1ed760' if self._active else '#4a4a4a'), 1.3))
        p.setBrush(QColor('#24262b'))
        p.drawRoundedRect(page, 3, 3)

        panels = self._layout.get('panels', [])
        if not panels:
            p.setPen(QPen(QColor('#6c727d'), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(page.adjusted(4, 4, -4, -4))
            return

        p.setPen(QPen(QColor('#121212'), 1.0))
        p.setBrush(QColor('#d8dadf' if not self._active else '#dff7e8'))
        for item in panels:
            r = item['rect']
            rect = QRectF(
                ox + r['x'] * pw,
                oy + r['y'] * ph,
                max(2.0, r['w'] * pw),
                max(2.0, r['h'] * ph),
            )
            p.drawRect(rect)


class TemplateCardButton(QPushButton):
    """Selectable visual template card with vector thumbnail and label."""
    selected_template = Signal(str)

    def __init__(self, template, active=False, parent=None):
        super().__init__(parent)
        self.template = template
        self.template_id = template['id']
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setChecked(active)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(92)
        self.setToolTip(
            f"{template['name']}\n"
            f"格数：{len(template.get('panels', []))} 格\n"
            + (template.get('best_for') or '点击立即套用到当前画布')
        )
        vl = QVBoxLayout(self)
        vl.setContentsMargins(6, 6, 6, 6)
        vl.setSpacing(4)
        self.preview = LayoutMiniPreview(
            {
                'template_id': template['id'],
                'name': template['name'],
                'canvas': template['canvas'],
                'panels': template['panels'],
            }
        )
        self.preview.setFixedHeight(54)
        self.preview.set_active(active)
        self.preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        vl.addWidget(self.preview)

        title = template['name'].split('（')[0].strip()
        if len(title) > 8:
            title = title[:7] + '…'
        lbl = QLabel(title)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet('font-size: 11px; color: #e6e6e6; background: transparent;')
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        vl.addWidget(lbl)

        self._apply_style(active)
        self.clicked.connect(lambda: self.selected_template.emit(self.template_id))

    def set_active(self, active):
        self.setChecked(active)
        self.preview.set_active(active)
        self._apply_style(active)

    def _apply_style(self, active):
        if active:
            self.setStyleSheet(
                'QPushButton { background: #1d2d23; border: 1.5px solid #1ed760; border-radius: 8px; }'
                'QPushButton:hover { background: #23382b; }'
            )
        else:
            self.setStyleSheet(
                'QPushButton { background: #1a1a1a; border: 1px solid #2a2a2a; border-radius: 8px; }'
                'QPushButton:hover { background: #242424; border-color: #3d3d3d; }'
            )


class ComicPanelCanvas(QWidget):
    """Interactive comic panel artboard supporting Select/Move/Resize, Draw, and Knife-Split with snapping."""
    layout_changed = Signal(dict)
    selection_changed = Signal(list)
    tool_changed = Signal(str)

    HANDLE_RADIUS = 5.5
    SNAP_TOL = 0.016

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(200, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._layout = default_layout()
        self._tool = 'select'  # 'select' | 'draw' | 'knife_h' | 'knife_v'
        self._selected = [0] if self._layout['panels'] else []
        self._show_anchors = True
        self._show_flow = True
        self._dark_paper = False

        self._undo_stack = []
        self._redo_stack = []

        # Live interaction state
        self._drag_mode = None  # 'move' | 'resize' | 'draw'
        self._drag_handle = ''
        self._drag_panel_idx = -1
        self._drag_start_norm = QPointF()
        self._drag_orig_rect = None
        self._drag_preview_rect = None
        self._snap_guides = []
        self._hover_knife = None
        self._char_markers = []

    def set_character_markers(self, markers):
        self._char_markers = list(markers or [])
        self.update()

    # ---- State Accessors ----
    def layout_data(self):
        return copy.deepcopy(self._layout)

    def selected_indices(self):
        return [i for i in self._selected if 0 <= i < len(self._layout['panels'])]

    def set_layout_data(self, layout, record_undo=True, keep_selection=False):
        normalized = normalize_layout(layout)
        if record_undo:
            self._push_undo()
        self._layout = normalized
        count = len(self._layout['panels'])
        if keep_selection:
            self._selected = [i for i in self._selected if 0 <= i < count]
        if not self._selected and count > 0:
            self._selected = [0]
        elif count == 0:
            self._selected = []
        self._hover_knife = None
        self._snap_guides = []
        self.update()
        self.layout_changed.emit(self.layout_data())
        self.selection_changed.emit(self.selected_indices())

    def load_external_layout(self, layout):
        """Load layout without pushing current state to undo (used when switching sessions)."""
        self._undo_stack.clear()
        self._redo_stack.clear()
        self.set_layout_data(layout, record_undo=False, keep_selection=False)

    def set_tool(self, tool):
        if tool not in ('select', 'draw', 'knife_h', 'knife_v'):
            tool = 'select'
        self._tool = tool
        self._hover_knife = None
        if tool == 'draw':
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif tool in ('knife_h', 'knife_v'):
            self.setCursor(Qt.CursorShape.SplitVCursor if tool == 'knife_h' else Qt.CursorShape.SplitHCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.tool_changed.emit(tool)
        self.update()

    def set_overlays(self, show_anchors=None, show_flow=None, dark_paper=None):
        if show_anchors is not None:
            self._show_anchors = bool(show_anchors)
        if show_flow is not None:
            self._show_flow = bool(show_flow)
        if dark_paper is not None:
            self._dark_paper = bool(dark_paper)
        self.update()

    def select_indices(self, indices):
        count = len(self._layout['panels'])
        self._selected = sorted({int(i) for i in indices if 0 <= int(i) < count})
        self.update()
        self.selection_changed.emit(self.selected_indices())

    def _push_undo(self):
        self._undo_stack.append((copy.deepcopy(self._layout), list(self._selected)))
        if len(self._undo_stack) > 50:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self):
        if not self._undo_stack:
            return False
        self._redo_stack.append((copy.deepcopy(self._layout), list(self._selected)))
        self._layout, self._selected = self._undo_stack.pop()
        self.update()
        self.layout_changed.emit(self.layout_data())
        self.selection_changed.emit(self.selected_indices())
        return True

    def redo(self):
        if not self._redo_stack:
            return False
        self._undo_stack.append((copy.deepcopy(self._layout), list(self._selected)))
        self._layout, self._selected = self._redo_stack.pop()
        self.update()
        self.layout_changed.emit(self.layout_data())
        self.selection_changed.emit(self.selected_indices())
        return True

    # ---- Coordinate Mapping ----
    def _page_rect(self):
        pad = 26.0
        avail_w = max(40.0, self.width() - 2.0 * pad)
        avail_h = max(40.0, self.height() - 2.0 * pad)
        canvas = self._layout['canvas']
        aspect = canvas['width'] / float(max(canvas['height'], 1))
        if avail_w / avail_h > aspect:
            ph = avail_h
            pw = ph * aspect
        else:
            pw = avail_w
            ph = pw / aspect
        return QRectF((self.width() - pw) * 0.5, (self.height() - ph) * 0.5, pw, ph)

    def _norm_to_widget(self, rect_dict, page):
        return QRectF(
            page.left() + rect_dict['x'] * page.width(),
            page.top() + rect_dict['y'] * page.height(),
            rect_dict['w'] * page.width(),
            rect_dict['h'] * page.height(),
        )

    def _widget_to_norm(self, pos, page):
        nx = (pos.x() - page.left()) / max(page.width(), 1.0)
        ny = (pos.y() - page.top()) / max(page.height(), 1.0)
        return QPointF(max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny)))

    def _handles_for_rect(self, qrect):
        cx = qrect.center().x()
        cy = qrect.center().y()
        return {
            'nw': QPointF(qrect.left(), qrect.top()),
            'n': QPointF(cx, qrect.top()),
            'ne': QPointF(qrect.right(), qrect.top()),
            'e': QPointF(qrect.right(), cy),
            'se': QPointF(qrect.right(), qrect.bottom()),
            's': QPointF(cx, qrect.bottom()),
            'sw': QPointF(qrect.left(), qrect.bottom()),
            'w': QPointF(qrect.left(), cy),
        }

    def _hit_handle(self, pos, page):
        if len(self._selected) != 1:
            return '', -1
        idx = self._selected[0]
        if not 0 <= idx < len(self._layout['panels']):
            return '', -1
        qrect = self._norm_to_widget(self._layout['panels'][idx]['rect'], page)
        for name, pt in self._handles_for_rect(qrect).items():
            if (pos - pt).manhattanLength() <= 11.0:
                return name, idx
        return '', -1

    def _hit_panel(self, pos, page):
        panels = self._layout['panels']
        for idx in range(len(panels) - 1, -1, -1):
            if self._norm_to_widget(panels[idx]['rect'], page).contains(pos):
                return idx
        return -1

    # ---- Magnetic Snapping ----
    def _snap_targets(self, exclude_idx=-1):
        canvas = self._layout['canvas']
        gx = canvas['gutter_px'] / float(max(canvas['width'], 1))
        gy = canvas['gutter_px'] / float(max(canvas['height'], 1))
        mx = canvas['margin_px'] / float(max(canvas['width'], 1))
        my = canvas['margin_px'] / float(max(canvas['height'], 1))
        xs = {0.0, 0.5, 1.0, mx, 1.0 - mx}
        ys = {0.0, 0.5, 1.0, my, 1.0 - my}
        for idx, panel in enumerate(self._layout['panels']):
            if idx == exclude_idx:
                continue
            r = panel['rect']
            xs.update({r['x'], r['x'] + r['w'], max(0.0, r['x'] - gx), min(1.0, r['x'] + r['w'] + gx)})
            ys.update({r['y'], r['y'] + r['h'], max(0.0, r['y'] - gy), min(1.0, r['y'] + r['h'] + gy)})
        return sorted(xs), sorted(ys)

    def _snap_scalar(self, value, targets):
        best = value
        best_dist = self.SNAP_TOL
        snapped = None
        for t in targets:
            d = abs(value - t)
            if d < best_dist:
                best_dist = d
                best = t
                snapped = t
        return best, snapped

    # ---- Mouse Events ----
    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        pos = event.position()
        page = self._page_rect()
        norm = self._widget_to_norm(pos, page)

        if self._tool in ('knife_h', 'knife_v'):
            hit = self._hit_panel(pos, page)
            if hit >= 0:
                r = self._layout['panels'][hit]['rect']
                orient = 'h' if self._tool == 'knife_h' else 'v'
                ratio = (norm.y() - r['y']) / max(r['h'], 1e-4) if orient == 'h' else (norm.x() - r['x']) / max(r['w'], 1e-4)
                updated = split_panel(self._layout, hit, orientation=orient, ratio=ratio)
                self.set_layout_data(updated, record_undo=True, keep_selection=False)
                self.select_indices([hit])
            return

        if self._tool == 'draw':
            xs, ys = self._snap_targets()
            sx, _ = self._snap_scalar(norm.x(), xs)
            sy, _ = self._snap_scalar(norm.y(), ys)
            self._drag_mode = 'draw'
            self._drag_start_norm = QPointF(sx, sy)
            self._drag_preview_rect = {'x': sx, 'y': sy, 'w': 0.0, 'h': 0.0}
            self.update()
            return

        handle, h_idx = self._hit_handle(pos, page)
        if handle:
            self._drag_mode = 'resize'
            self._drag_handle = handle
            self._drag_panel_idx = h_idx
            self._drag_start_norm = norm
            self._drag_orig_rect = dict(self._layout['panels'][h_idx]['rect'])
            self._drag_preview_rect = dict(self._drag_orig_rect)
            return

        hit = self._hit_panel(pos, page)
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if hit >= 0:
            if ctrl:
                if hit in self._selected:
                    self._selected = [i for i in self._selected if i != hit]
                else:
                    self._selected = sorted(self._selected + [hit])
                self.selection_changed.emit(self.selected_indices())
                self.update()
                return
            self._selected = [hit]
            self.selection_changed.emit(self.selected_indices())
            self._drag_mode = 'move'
            self._drag_panel_idx = hit
            self._drag_start_norm = norm
            self._drag_orig_rect = dict(self._layout['panels'][hit]['rect'])
            self._drag_preview_rect = dict(self._drag_orig_rect)
            self.update()
        else:
            if not ctrl:
                self._selected = []
                self.selection_changed.emit([])
                self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        page = self._page_rect()
        norm = self._widget_to_norm(pos, page)

        if self._drag_mode == 'draw':
            xs, ys = self._snap_targets()
            ex, gx = self._snap_scalar(norm.x(), xs)
            ey, gy = self._snap_scalar(norm.y(), ys)
            x0 = min(self._drag_start_norm.x(), ex)
            y0 = min(self._drag_start_norm.y(), ey)
            x1 = max(self._drag_start_norm.x(), ex)
            y1 = max(self._drag_start_norm.y(), ey)
            self._drag_preview_rect = {'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0}
            self._snap_guides = []
            if gx is not None:
                self._snap_guides.append(('v', gx))
            if gy is not None:
                self._snap_guides.append(('h', gy))
            self.update()
            return

        if self._drag_mode == 'move' and self._drag_orig_rect is not None:
            dx = norm.x() - self._drag_start_norm.x()
            dy = norm.y() - self._drag_start_norm.y()
            orig = self._drag_orig_rect
            nx = max(0.0, min(1.0 - orig['w'], orig['x'] + dx))
            ny = max(0.0, min(1.0 - orig['h'], orig['y'] + dy))
            xs, ys = self._snap_targets(exclude_idx=self._drag_panel_idx)
            guides = []
            sx_l, gl = self._snap_scalar(nx, xs)
            sx_r, gr = self._snap_scalar(nx + orig['w'], xs)
            if gl is not None:
                nx = sx_l
                guides.append(('v', gl))
            elif gr is not None:
                nx = max(0.0, sx_r - orig['w'])
                guides.append(('v', gr))
            sy_t, gt = self._snap_scalar(ny, ys)
            sy_b, gb = self._snap_scalar(ny + orig['h'], ys)
            if gt is not None:
                ny = sy_t
                guides.append(('h', gt))
            elif gb is not None:
                ny = max(0.0, sy_b - orig['h'])
                guides.append(('h', gb))
            self._drag_preview_rect = {'x': nx, 'y': ny, 'w': orig['w'], 'h': orig['h']}
            self._snap_guides = guides
            self.update()
            return

        if self._drag_mode == 'resize' and self._drag_orig_rect is not None:
            orig = self._drag_orig_rect
            x0, y0 = orig['x'], orig['y']
            x1, y1 = orig['x'] + orig['w'], orig['y'] + orig['h']
            xs, ys = self._snap_targets(exclude_idx=self._drag_panel_idx)
            guides = []
            hnd = self._drag_handle
            if 'w' in hnd:
                v, g = self._snap_scalar(norm.x(), xs)
                x0 = max(0.0, min(x1 - MIN_PANEL_SIZE, v))
                if g is not None:
                    guides.append(('v', g))
            if 'e' in hnd:
                v, g = self._snap_scalar(norm.x(), xs)
                x1 = min(1.0, max(x0 + MIN_PANEL_SIZE, v))
                if g is not None:
                    guides.append(('v', g))
            if 'n' in hnd:
                v, g = self._snap_scalar(norm.y(), ys)
                y0 = max(0.0, min(y1 - MIN_PANEL_SIZE, v))
                if g is not None:
                    guides.append(('h', g))
            if 's' in hnd:
                v, g = self._snap_scalar(norm.y(), ys)
                y1 = min(1.0, max(y0 + MIN_PANEL_SIZE, v))
                if g is not None:
                    guides.append(('h', g))
            self._drag_preview_rect = {'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0}
            self._snap_guides = guides
            self.update()
            return

        if self._tool in ('knife_h', 'knife_v'):
            hit = self._hit_panel(pos, page)
            if hit >= 0:
                r = self._layout['panels'][hit]['rect']
                orient = 'h' if self._tool == 'knife_h' else 'v'
                ratio = (norm.y() - r['y']) / max(r['h'], 1e-4) if orient == 'h' else (norm.x() - r['x']) / max(r['w'], 1e-4)
                self._hover_knife = (hit, orient, max(0.15, min(0.85, ratio)))
            else:
                self._hover_knife = None
            self.update()
            return

        if self._tool == 'select':
            handle, _ = self._hit_handle(pos, page)
            cursor_map = {
                'nw': Qt.CursorShape.SizeFDiagCursor,
                'se': Qt.CursorShape.SizeFDiagCursor,
                'ne': Qt.CursorShape.SizeBDiagCursor,
                'sw': Qt.CursorShape.SizeBDiagCursor,
                'n': Qt.CursorShape.SizeVerCursor,
                's': Qt.CursorShape.SizeVerCursor,
                'e': Qt.CursorShape.SizeHorCursor,
                'w': Qt.CursorShape.SizeHorCursor,
            }
            if handle in cursor_map:
                self.setCursor(cursor_map[handle])
            elif self._hit_panel(pos, page) >= 0:
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._drag_mode:
            return super().mouseReleaseEvent(event)
        mode = self._drag_mode
        preview = self._drag_preview_rect
        pidx = self._drag_panel_idx
        self._drag_mode = None
        self._drag_handle = ''
        self._drag_panel_idx = -1
        self._drag_orig_rect = None
        self._drag_preview_rect = None
        self._snap_guides = []

        if mode == 'draw' and preview and preview['w'] >= MIN_PANEL_SIZE and preview['h'] >= MIN_PANEL_SIZE:
            updated = add_panel(self._layout, preview)
            self.set_layout_data(updated, record_undo=True, keep_selection=False)
            self.select_indices([len(updated['panels']) - 1])
            return

        if mode in ('move', 'resize') and preview and 0 <= pidx < len(self._layout['panels']):
            old = self._layout['panels'][pidx]['rect']
            changed = any(abs(old[k] - preview[k]) > 1e-4 for k in ('x', 'y', 'w', 'h'))
            if changed:
                updated = update_panel_rect(self._layout, pidx, preview)
                self.set_layout_data(updated, record_undo=True, keep_selection=True)
                return

        self.update()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
            return
        if event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
            return
        key = event.key()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._selected:
            updated = delete_panels(self._layout, self._selected)
            self.set_layout_data(updated, record_undo=True, keep_selection=False)
            return
        if key == Qt.Key.Key_V:
            self.set_tool('select')
            return
        if key == Qt.Key.Key_R:
            self.set_tool('draw')
            return
        if key == Qt.Key.Key_K:
            self.set_tool('knife_v' if self._tool == 'knife_h' else 'knife_h')
            return
        if len(self._selected) == 1 and key in (
            Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down
        ):
            step = 0.05 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.01
            idx = self._selected[0]
            r = dict(self._layout['panels'][idx]['rect'])
            if key == Qt.Key.Key_Left:
                r['x'] = max(0.0, r['x'] - step)
            elif key == Qt.Key.Key_Right:
                r['x'] = min(1.0 - r['w'], r['x'] + step)
            elif key == Qt.Key.Key_Up:
                r['y'] = max(0.0, r['y'] - step)
            elif key == Qt.Key.Key_Down:
                r['y'] = min(1.0 - r['h'], r['y'] + step)
            updated = update_panel_rect(self._layout, idx, r)
            self.set_layout_data(updated, record_undo=True, keep_selection=True)
            return
        super().keyPressEvent(event)

    # ---- Painting ----
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#101010'))

        p.setPen(QColor('#1c1c1c'))
        for gx in range(16, self.width(), 24):
            for gy in range(16, self.height(), 24):
                p.drawPoint(gx, gy)

        page = self._page_rect()
        canvas = self._layout['canvas']

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(page.translated(4, 6), 4, 4)

        paper_bg = QColor('#1f2228') if self._dark_paper else QColor('#dedcd5')
        panel_fill = QColor('#292e36') if self._dark_paper else QColor('#f7f6f2')
        panel_stroke = QColor('#cfd6e2') if self._dark_paper else QColor('#181818')
        text_muted = QColor('#a6b0bf') if self._dark_paper else QColor('#595d66')

        p.setPen(QPen(QColor('#383c44' if self._dark_paper else '#525252'), 1.2))
        p.setBrush(paper_bg)
        p.drawRect(page)

        if not canvas['bleed'] and canvas['margin_px'] > 0:
            mx = (canvas['margin_px'] / float(max(canvas['width'], 1))) * page.width()
            my = (canvas['margin_px'] / float(max(canvas['height'], 1))) * page.height()
            p.setPen(QPen(QColor(30, 215, 96, 95), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(page.adjusted(mx, my, -mx, -my))

        if self._show_anchors:
            grid_pen = QPen(QColor(110, 128, 150, 75 if self._dark_paper else 90), 1.0, Qt.PenStyle.DotLine)
            p.setPen(grid_pen)
            for i in range(1, 5):
                x = page.left() + page.width() * (i / 5.0)
                y = page.top() + page.height() * (i / 5.0)
                p.drawLine(QPointF(x, page.top()), QPointF(x, page.bottom()))
                p.drawLine(QPointF(page.left(), y), QPointF(page.right(), y))
            p.setFont(QFont('Cascadia Mono', 8))
            p.setPen(QColor('#767b84'))
            for i, col in enumerate('ABCDE'):
                cx = page.left() + page.width() * ((i + 0.5) / 5.0)
                p.drawText(QRectF(cx - 10, page.top() - 18, 20, 15), Qt.AlignmentFlag.AlignCenter, col)
            for i in range(5):
                cy = page.top() + page.height() * ((i + 0.5) / 5.0)
                p.drawText(QRectF(page.left() - 20, cy - 8, 16, 16), Qt.AlignmentFlag.AlignCenter, str(i + 1))

        panels = self._layout.get('panels', [])
        if not panels and self._drag_mode != 'draw':
            p.setPen(text_muted)
            p.setFont(QFont('Microsoft YaHei UI', 10))
            p.drawText(
                page.adjusted(18, 18, -18, -18),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                '空白漫画画布\n\n在右侧「模板/画布」选择标准模板，\n切换「画格」直接拖拽绘制，\n或在下方输入剧情让 AI 自动规划分格。',
            )

        centers = []
        rtl = canvas['reading_order'] == 'rtl'
        for idx, panel in enumerate(panels):
            r = (
                self._drag_preview_rect
                if (self._drag_mode in ('move', 'resize') and idx == self._drag_panel_idx and self._drag_preview_rect)
                else panel['rect']
            )
            qrect = self._norm_to_widget(r, page)
            centers.append(qrect.center())
            is_sel = idx in self._selected

            p.setBrush(QColor(30, 215, 96, 36) if is_sel else panel_fill)
            if is_sel and not self._dark_paper:
                p.setBrush(QColor('#e7f9ee'))
            p.setPen(QPen(QColor('#1ed760') if is_sel else panel_stroke, 2.4 if is_sel else 1.8))
            p.drawRect(qrect)

            badge_d = 22.0
            bx = (qrect.right() - badge_d - 6.0) if rtl else (qrect.left() + 6.0)
            by = qrect.top() + 6.0
            badge = QRectF(bx, by, badge_d, badge_d)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#1ed760') if is_sel else QColor('#181818'))
            p.drawEllipse(badge)
            p.setFont(QFont('Segoe UI', 9, QFont.Weight.Bold))
            p.setPen(QColor('#000000') if is_sel else QColor('#ffffff'))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(panel['index']))

            if qrect.width() >= 54 and qrect.height() >= 36:
                if self._show_anchors:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor('#1ed760' if is_sel else '#39a863'))
                    p.drawEllipse(qrect.center(), 3.2, 3.2)

                p.setFont(QFont('Microsoft YaHei UI', 8))
                p.setPen(QColor('#165a30') if (is_sel and not self._dark_paper) else text_muted)
                w_pct = int(round(r['w'] * 100))
                h_pct = int(round(r['h'] * 100))
                sub = f"{panel['position_zh']} · {panel['nai_anchor']} · {w_pct}%×{h_pct}%"
                p.drawText(
                    QRectF(qrect.left() + 6, qrect.bottom() - 20, max(10.0, qrect.width() - 12), 16),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    sub,
                )
                if panel.get('role') and qrect.height() >= 66:
                    p.setFont(QFont('Microsoft YaHei UI', 9, QFont.Weight.DemiBold))
                    p.setPen(QColor('#f0f4f8') if self._dark_paper else QColor('#222429'))
                    p.drawText(
                        qrect.adjusted(10, 30, -10, -24),
                        Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                        panel['role'],
                    )

        if self._show_flow and len(centers) >= 2:
            p.setPen(QPen(QColor(30, 215, 96, 150), 1.6, Qt.PenStyle.DashLine))
            for a, b in zip(centers, centers[1:]):
                p.drawLine(a, b)
                dx = b.x() - a.x()
                dy = b.y() - a.y()
                dist = max(1.0, (dx * dx + dy * dy) ** 0.5)
                ux, uy = dx / dist, dy / dist
                mx, my = (a.x() + b.x()) * 0.5, (a.y() + b.y()) * 0.5
                tip = QPointF(mx + ux * 5.0, my + uy * 5.0)
                left_pt = QPointF(mx - ux * 4.0 - uy * 4.0, my - uy * 4.0 + ux * 4.0)
                right_pt = QPointF(mx - ux * 4.0 + uy * 4.0, my - uy * 4.0 - ux * 4.0)
                p.setBrush(QColor(30, 215, 96, 180))
                p.drawPolygon(QPolygonF([tip, left_pt, right_pt]))

        if self._char_markers:
            for idx_m, mk in enumerate(self._char_markers):
                mx = page.left() + float(mk.get('x', 0.5)) * page.width()
                my = page.top() + float(mk.get('y', 0.5)) * page.height()
                col = QColor(mk.get('color') or '#3b82f6')
                p.setPen(QPen(QColor('#0b0b0b'), 1.5))
                p.setBrush(col)
                p.drawEllipse(QPointF(mx, my), 6.0, 6.0)
                tag = str(mk.get('label') or f'C{idx_m + 1}')[:12]
                if tag:
                    p.setFont(QFont('Microsoft YaHei UI', 8, QFont.Weight.DemiBold))
                    tw = max(32.0, len(tag) * 9.0 + 10.0)
                    pill = QRectF(mx - tw * 0.5, my + 8.0, tw, 17.0)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(18, 18, 22, 215))
                    p.drawRoundedRect(pill, 4.0, 4.0)
                    p.setPen(QColor('#ffffff'))
                    p.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

        if self._tool == 'select' and len(self._selected) == 1:
            idx = self._selected[0]
            if 0 <= idx < len(panels):
                r = (
                    self._drag_preview_rect
                    if (self._drag_mode in ('move', 'resize') and idx == self._drag_panel_idx and self._drag_preview_rect)
                    else panels[idx]['rect']
                )
                qrect = self._norm_to_widget(r, page)
                p.setPen(QPen(QColor('#0b2414'), 1.3))
                p.setBrush(QColor('#1ed760'))
                hr = self.HANDLE_RADIUS
                for pt in self._handles_for_rect(qrect).values():
                    p.drawRect(QRectF(pt.x() - hr, pt.y() - hr, hr * 2.0, hr * 2.0))

        if self._drag_mode == 'draw' and self._drag_preview_rect:
            qrect = self._norm_to_widget(self._drag_preview_rect, page)
            p.setPen(QPen(QColor('#1ed760'), 2.0, Qt.PenStyle.DashLine))
            p.setBrush(QColor(30, 215, 96, 45))
            p.drawRect(qrect)
            hud = f"{int(round(self._drag_preview_rect['w'] * 100))}% × {int(round(self._drag_preview_rect['h'] * 100))}%"
            p.setPen(QColor('#ffffff'))
            p.drawText(qrect, Qt.AlignmentFlag.AlignCenter, hud)

        if self._hover_knife is not None:
            h_idx, orient, ratio = self._hover_knife
            if 0 <= h_idx < len(panels):
                qrect = self._norm_to_widget(panels[h_idx]['rect'], page)
                p.setPen(QPen(QColor('#ff5e6c'), 2.2, Qt.PenStyle.DashLine))
                if orient == 'h':
                    y = qrect.top() + qrect.height() * ratio
                    p.drawLine(QPointF(qrect.left(), y), QPointF(qrect.right(), y))
                else:
                    x = qrect.left() + qrect.width() * ratio
                    p.drawLine(QPointF(x, qrect.top()), QPointF(x, qrect.bottom()))

        if self._snap_guides:
            p.setPen(QPen(QColor('#1ed760'), 1.2, Qt.PenStyle.SolidLine))
            for kind, val in self._snap_guides:
                if kind == 'v':
                    x = page.left() + val * page.width()
                    p.drawLine(QPointF(x, page.top() - 8), QPointF(x, page.bottom() + 8))
                else:
                    y = page.top() + val * page.height()
                    p.drawLine(QPointF(page.left() - 8, y), QPointF(page.right() + 8, y))

        p.setPen(QColor('#7f8590'))
        p.setFont(QFont('Cascadia Mono', 8))
        order_str = 'RTL 右→左' if rtl else 'LTR 左→右'
        bleed_str = '无外白边' if canvas['bleed'] else f'边距 {canvas["margin_px"]}px'
        cap = f"{canvas['width']}×{canvas['height']} px · {order_str} · {bleed_str} · 沟槽 {canvas['gutter_px']}px"
        p.drawText(QRectF(page.left() - 40, page.bottom() + 5, page.width() + 80, 16), Qt.AlignmentFlag.AlignCenter, cap)


class ComicLayoutStudio(QWidget):
    """Two-column comic panel studio: spacious interactive canvas + tabbed Templates/Properties/Standard-JSON rail."""
    layout_changed = Signal(dict)
    ai_plan_requested = Signal(str, int)
    lock_and_chat_requested = Signal()

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.templates = load_all_templates()
        self.template_buttons = {}
        self._syncing_controls = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(6)

        self.splitter = QSplitter()
        root.addWidget(self.splitter, 1)

        # ---- Column 1: Spacious Canvas Workspace + Compact Toolbar + AI Planning Bar ----
        stage = QWidget()
        stage.setMinimumWidth(260)
        cv = QVBoxLayout(stage)
        cv.setContentsMargins(0, 0, 6, 0)
        cv.setSpacing(6)

        tool_card = QFrame()
        tool_card.setObjectName('Card')
        tv = QVBoxLayout(tool_card)
        tv.setContentsMargins(8, 6, 8, 6)
        tv.setSpacing(5)

        trow1 = QHBoxLayout()
        trow1.setSpacing(5)
        self.tool_btns = {}
        for key, title, tip in [
            ('select', '选择', '选择、拖拽移动与 8 方向缩放（快捷键 V，Ctrl 多选）'),
            ('draw', '画格', '在画布上自由拖拽绘制新漫画格（快捷键 R）'),
            ('knife_h', '横切', '在已有漫画格上点击横向一刀切分（快捷键 K）'),
            ('knife_v', '竖切', '在已有漫画格上点击纵向一刀切分'),
        ]:
            b = _tool_btn(title, lambda _=False, k=key: self.canvas.set_tool(k), tip=tip)
            self.tool_btns[key] = b
            trow1.addWidget(b)
        trow1.addWidget(_tool_btn('合并', self.merge_selected, '合并 Ctrl 多选的 2 个及以上分格'))
        trow1.addWidget(_tool_btn('删除', self.delete_selected, '删除选中分格 (Delete)'))
        trow1.addStretch()
        tv.addLayout(trow1)

        trow2 = QHBoxLayout()
        trow2.setSpacing(5)
        trow2.addWidget(_tool_btn('撤销', self.canvas_undo, '撤销 (Ctrl+Z)', subtle=True, height=24))
        trow2.addWidget(_tool_btn('重做', self.canvas_redo, '重做 (Ctrl+Y)', subtle=True, height=24))
        trow2.addWidget(_tool_btn('重排号', self.auto_number_panels, '按阅读方向重新计算 1..N 编号', subtle=True, height=24))
        trow2.addWidget(_tool_btn('清空', self.clear_canvas, '清空所有分格得到空白画布', subtle=True, height=24))
        trow2.addStretch()
        self.chk_anchors = QCheckBox('NAI 5×5')
        self.chk_anchors.setChecked(True)
        self.chk_anchors.toggled.connect(self._sync_overlay_flags)
        self.chk_flow = QCheckBox('流向')
        self.chk_flow.setChecked(True)
        self.chk_flow.toggled.connect(self._sync_overlay_flags)
        self.chk_dark = QCheckBox('暗纸')
        self.chk_dark.setChecked(False)
        self.chk_dark.toggled.connect(self._sync_overlay_flags)
        trow2.addWidget(self.chk_anchors)
        trow2.addWidget(self.chk_flow)
        trow2.addWidget(self.chk_dark)
        tv.addLayout(trow2)
        cv.addWidget(tool_card)

        self.canvas = ComicPanelCanvas()
        self.canvas.layout_changed.connect(self._on_canvas_layout_changed)
        self.canvas.selection_changed.connect(self._on_canvas_selection_changed)
        self.canvas.tool_changed.connect(self._update_tool_buttons)
        cv.addWidget(self.canvas, 1)

        # Bottom AI Story-to-Layout Planning Strip
        ai_card = QFrame()
        ai_card.setObjectName('Card')
        av = QVBoxLayout(ai_card)
        av.setContentsMargins(10, 8, 10, 8)
        av.setSpacing(6)
        ai_head = QHBoxLayout()
        ai_head.setSpacing(6)
        ai_head.addWidget(label('AI 按剧情规划分格（已注入全部模板，自动落盘画布）', 'GroupTitle'))
        ai_head.addStretch()
        self.pref_count = QComboBox()
        self.pref_count.setFixedHeight(26)
        self.pref_count.addItem('自动格数', 0)
        for n in range(1, 7):
            self.pref_count.addItem(f'约 {n} 格', n)
        ai_head.addWidget(self.pref_count)
        av.addLayout(ai_head)

        ai_row = QHBoxLayout()
        ai_row.setSpacing(6)
        self.story_input = QLineEdit()
        self.story_input.setMinimumWidth(0)
        self.story_input.setPlaceholderText('输入本页剧情梗概，让 AI 自动选择模板或生成标准分格…')
        self.story_input.returnPressed.connect(self._trigger_ai_plan)
        ai_row.addWidget(self.story_input, 1)
        self.btn_ai_plan = _tool_btn('AI 规划', self._trigger_ai_plan, '根据剧情由 AI 选格并输出标准 JSON', height=32)
        ai_row.addWidget(self.btn_ai_plan)
        self.btn_lock_go = MotionButton('锁定去对话', primary=True)
        self.btn_lock_go.setFixedHeight(32)
        self.btn_lock_go.setToolTip('锁定当前分格并将标准化坐标注入 AI 提示词，切回对话页继续创作')
        self.btn_lock_go.clicked.connect(self.lock_and_chat_requested.emit)
        ai_row.addWidget(self.btn_lock_go)
        av.addLayout(ai_row)
        cv.addWidget(ai_card)
        self.splitter.addWidget(stage)

        # ---- Column 2: Tabbed Side Panel (Templates/Canvas | Panel Properties | Standard Output) ----
        side_frame = QFrame()
        side_frame.setObjectName('Card')
        side_frame.setMinimumWidth(215)
        sv_outer = QVBoxLayout(side_frame)
        sv_outer.setContentsMargins(8, 8, 8, 8)
        sv_outer.setSpacing(6)

        self.side_tabs = QTabWidget()
        sv_outer.addWidget(self.side_tabs, 1)

        # Tab 1: Templates & Canvas Setup
        tab_tpl_scroll = QScrollArea()
        tab_tpl_scroll.setWidgetResizable(True)
        tab_tpl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tab_tpl_scroll.setFrameShape(QFrame.Shape.NoFrame)
        tab_tpl = QWidget()
        tab_tpl.setMinimumWidth(0)
        lb = QVBoxLayout(tab_tpl)
        lb.setContentsMargins(2, 6, 4, 4)
        lb.setSpacing(7)

        lb.addWidget(label('画布设置', 'GroupTitle'))
        self.canvas_preset = QComboBox()
        self.canvas_preset.setMinimumWidth(0)
        self.canvas_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for cp in CANVAS_PRESETS:
            self.canvas_preset.addItem(cp['label'], cp['id'])
        self.canvas_preset.addItem('自定义尺寸', 'custom')
        self.canvas_preset.currentIndexChanged.connect(self._on_canvas_preset_changed)
        lb.addWidget(self.canvas_preset)

        wh_row = QHBoxLayout()
        wh_row.setSpacing(5)
        self.spin_w = QSpinBox()
        self.spin_w.setMinimumWidth(0)
        self.spin_w.setRange(256, 4096)
        self.spin_w.setSingleStep(64)
        self.spin_w.setPrefix('宽 ')
        self.spin_w.valueChanged.connect(self._on_canvas_settings_changed)
        self.spin_h = QSpinBox()
        self.spin_h.setMinimumWidth(0)
        self.spin_h.setRange(256, 4096)
        self.spin_h.setSingleStep(64)
        self.spin_h.setPrefix('高 ')
        self.spin_h.valueChanged.connect(self._on_canvas_settings_changed)
        wh_row.addWidget(self.spin_w, 1)
        wh_row.addWidget(self.spin_h, 1)
        lb.addLayout(wh_row)

        self.order_box = QComboBox()
        self.order_box.setMinimumWidth(0)
        self.order_box.addItem('日漫：从右到左 (RTL)', 'rtl')
        self.order_box.addItem('条漫/美漫：从左到右 (LTR)', 'ltr')
        self.order_box.currentIndexChanged.connect(self._on_canvas_settings_changed)
        lb.addWidget(self.order_box)

        gm_row = QHBoxLayout()
        gm_row.setSpacing(5)
        self.spin_gutter = QSpinBox()
        self.spin_gutter.setMinimumWidth(0)
        self.spin_gutter.setRange(0, 80)
        self.spin_gutter.setPrefix('沟槽 ')
        self.spin_gutter.setSuffix('px')
        self.spin_gutter.valueChanged.connect(self._on_canvas_settings_changed)
        self.spin_margin = QSpinBox()
        self.spin_margin.setMinimumWidth(0)
        self.spin_margin.setRange(0, 160)
        self.spin_margin.setPrefix('边距 ')
        self.spin_margin.setSuffix('px')
        self.spin_margin.valueChanged.connect(self._on_canvas_settings_changed)
        gm_row.addWidget(self.spin_gutter, 1)
        gm_row.addWidget(self.spin_margin, 1)
        lb.addLayout(gm_row)

        self.bleed_check = QCheckBox('满屏无外白边 (full-bleed)')
        self.bleed_check.toggled.connect(self._on_canvas_settings_changed)
        lb.addWidget(self.bleed_check)

        lb.addWidget(divider())
        lb.addWidget(label('预设分格模板', 'GroupTitle'))
        self.category_box = QComboBox()
        self.category_box.setMinimumWidth(0)
        for cat in TEMPLATE_CATEGORIES:
            self.category_box.addItem(cat, cat)
        self.category_box.currentIndexChanged.connect(self._rebuild_template_gallery)
        lb.addWidget(self.category_box)

        self.tpl_grid_host = QWidget()
        self.tpl_grid = QGridLayout(self.tpl_grid_host)
        self.tpl_grid.setContentsMargins(0, 2, 0, 2)
        self.tpl_grid.setSpacing(6)
        lb.addWidget(self.tpl_grid_host)

        tact1 = QHBoxLayout()
        tact1.setSpacing(5)
        tact1.addWidget(_tool_btn('存为模板', self.save_as_template, '将当前画布保存为自定义分格模板', height=26), 1)
        tact1.addWidget(_tool_btn('删自定义', self.delete_custom_template, '删除当前选中的自定义模板', subtle=True, height=26), 1)
        lb.addLayout(tact1)

        tact2 = QHBoxLayout()
        tact2.setSpacing(5)
        tact2.addWidget(_tool_btn('导入模板', self.import_templates, '导入分格模板 JSON', subtle=True, height=26), 1)
        tact2.addWidget(_tool_btn('导出模板', self.export_templates, '导出自定义分格模板 JSON', subtle=True, height=26), 1)
        lb.addLayout(tact2)
        lb.addStretch()

        tab_tpl_scroll.setWidget(tab_tpl)
        self.side_tabs.addTab(tab_tpl_scroll, '模板/画布')

        # Tab 2: Panel Properties Inspector
        tab_prop = QWidget()
        tab_prop.setMinimumWidth(0)
        pv = QVBoxLayout(tab_prop)
        pv.setContentsMargins(2, 6, 2, 2)
        pv.setSpacing(7)

        pv.addWidget(label('分格列表（按阅读顺序编号）', 'GroupTitle'))
        self.panel_list = QListWidget()
        self.panel_list.setMinimumHeight(120)
        self.panel_list.currentRowChanged.connect(self._on_panel_list_selected)
        pv.addWidget(self.panel_list)

        ord_row = QHBoxLayout()
        ord_row.setSpacing(4)
        ord_row.addWidget(_tool_btn('上移', lambda: self._move_panel_order(-1), '提前阅读顺序', subtle=True, height=25), 1)
        ord_row.addWidget(_tool_btn('下移', lambda: self._move_panel_order(1), '延后阅读顺序', subtle=True, height=25), 1)
        ord_row.addWidget(_tool_btn('均横切', lambda: self._quick_split('h'), '将选中格横向一分为二', subtle=True, height=25), 1)
        ord_row.addWidget(_tool_btn('均竖切', lambda: self._quick_split('v'), '将选中格纵向一分为二', subtle=True, height=25), 1)
        pv.addLayout(ord_row)

        pv.addWidget(divider())
        pv.addWidget(label('选中格精确参数（归一化 0–100%）', 'GroupTitle'))

        grid = QGridLayout()
        grid.setSpacing(5)
        self.spin_x = self._pct_spin('X ')
        self.spin_y = self._pct_spin('Y ')
        self.spin_pw = self._pct_spin('宽 ')
        self.spin_ph = self._pct_spin('高 ')
        grid.addWidget(self.spin_x, 0, 0)
        grid.addWidget(self.spin_y, 0, 1)
        grid.addWidget(self.spin_pw, 1, 0)
        grid.addWidget(self.spin_ph, 1, 1)
        pv.addLayout(grid)

        self.panel_meta_lbl = label('未选中分格', 'Muted')
        self.panel_meta_lbl.setWordWrap(True)
        pv.addWidget(self.panel_meta_lbl)

        self.panel_role = QLineEdit()
        self.panel_role.setMinimumWidth(0)
        self.panel_role.setPlaceholderText('可选：镜头职责 / 景别备注（如：建立场景、特写反应）')
        self.panel_role.editingFinished.connect(self._on_panel_role_edited)
        pv.addWidget(field_block('本格职责 / 备注', self.panel_role))

        self.warning_lbl = label('', 'Muted')
        self.warning_lbl.setWordWrap(True)
        self.warning_lbl.setStyleSheet('color: #f0b84c; font-size: 11px;')
        pv.addWidget(self.warning_lbl)
        pv.addStretch()
        self.side_tabs.addTab(tab_prop, '格属性')

        # Tab 3: Standardized Output
        tab_std = QWidget()
        tab_std.setMinimumWidth(0)
        sv = QVBoxLayout(tab_std)
        sv.setContentsMargins(2, 6, 2, 2)
        sv.setSpacing(7)

        self.nai_blueprint_view = QPlainTextEdit()
        self.nai_blueprint_view.setReadOnly(True)
        self.nai_blueprint_view.setMaximumHeight(96)
        sv.addWidget(field_block('NAI V5 确定性布局头（自动生成）', self.nai_blueprint_view))

        self.std_json_view = QPlainTextEdit()
        self.std_json_view.setReadOnly(True)
        self.std_json_view.setStyleSheet('font-family: "Cascadia Mono", "Consolas", monospace; font-size: 11px;')
        sv.addWidget(field_block('标准化单元格 JSON（rk_comic_layout_v1）', self.std_json_view), 1)

        srow1 = QHBoxLayout()
        srow1.setSpacing(5)
        srow1.addWidget(_tool_btn('复制 JSON', self.copy_standard_json, height=27), 1)
        srow1.addWidget(_tool_btn('复制 NAI 布局', self.copy_nai_blueprint, subtle=True, height=27), 1)
        sv.addLayout(srow1)

        srow2 = QHBoxLayout()
        srow2.setSpacing(5)
        srow2.addWidget(_tool_btn('导入 JSON', self.import_layout_json, subtle=True, height=27), 1)
        srow2.addWidget(_tool_btn('导出 PNG', self.export_blueprint_png, subtle=True, height=27), 1)
        sv.addLayout(srow2)
        self.side_tabs.addTab(tab_std, '标准输出')

        self.splitter.addWidget(side_frame)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([530, 290])

        # Initial sync
        self._rebuild_template_gallery()
        self._update_tool_buttons('select')
        self._sync_all_from_layout(self.canvas.layout_data())

    def _pct_spin(self, prefix):
        sp = QDoubleSpinBox()
        sp.setMinimumWidth(0)
        sp.setRange(0.0, 100.0)
        sp.setSingleStep(1.0)
        sp.setDecimals(1)
        sp.setPrefix(prefix)
        sp.setSuffix('%')
        sp.valueChanged.connect(self._on_panel_numeric_edited)
        return sp

    # ---- Public API ----
    def layout_data(self):
        return self.canvas.layout_data()

    def set_layout_data(self, layout, record_undo=False):
        if record_undo:
            self.canvas.set_layout_data(layout, record_undo=True, keep_selection=False)
        else:
            self.canvas.load_external_layout(layout)

    def all_templates(self):
        return copy.deepcopy(self.templates)

    def set_ai_busy(self, busy):
        self.btn_ai_plan.setEnabled(not busy)
        self.btn_ai_plan.setText('规划中…' if busy else 'AI 规划')

    # ---- Template Gallery ----
    def _rebuild_template_gallery(self):
        while self.tpl_grid.count():
            item = self.tpl_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.template_buttons.clear()
        cat = self.category_box.currentData() or '全部'
        active_tid = self.canvas.layout_data().get('template_id', '')
        filtered = [
            t for t in self.templates
            if cat == '全部' or (cat == '自定义' and not t.get('builtin')) or t.get('category') == cat
        ]
        for idx, tpl in enumerate(filtered):
            btn = TemplateCardButton(tpl, active=(tpl['id'] == active_tid))
            btn.selected_template.connect(self.apply_template)
            self.template_buttons[tpl['id']] = btn
            self.tpl_grid.addWidget(btn, idx // 2, idx % 2)

    def _refresh_template_highlight(self, active_tid):
        for tid, btn in self.template_buttons.items():
            btn.set_active(tid == active_tid)

    def apply_template(self, template_id):
        cur_canvas = self.canvas.layout_data()['canvas']
        override = None if template_id == '4_koma_strip' else cur_canvas
        new_layout = layout_from_template(template_id, templates=self.templates, canvas_override=override)
        self.canvas.set_layout_data(new_layout, record_undo=True, keep_selection=False)
        self.owner.notice(f'已套用分格模板：{new_layout["name"]}')

    def save_as_template(self):
        cur = self.canvas.layout_data()
        name, ok = QInputDialog.getText(self, '保存为分格模板', '输入自定义模板名称：', text=cur.get('name', '我的分格模板'))
        if not ok or not name.strip():
            return
        best_for, ok2 = QInputDialog.getText(self, '模板适用场景（注入 AI 提示词）', '简述适用剧情节奏（可留空）：')
        if not ok2:
            best_for = ''
        customs = load_custom_templates()
        new_tpl = normalize_template({
            'id': 'user_' + uuid.uuid4().hex[:8],
            'name': name.strip(),
            'category': '自定义',
            'best_for': best_for.strip(),
            'builtin': False,
            'canvas': cur['canvas'],
            'panels': cur['panels'],
        })
        customs.append(new_tpl)
        save_custom_templates(customs)
        self.templates = load_all_templates()
        self.canvas.set_layout_data({**cur, 'template_id': new_tpl['id'], 'name': new_tpl['name']}, record_undo=False, keep_selection=True)
        self._rebuild_template_gallery()
        self.owner.notice(f'已保存自定义模板：{new_tpl["name"]}（AI 选格时也会自动可见）')

    def delete_custom_template(self):
        tid = self.canvas.layout_data().get('template_id', '')
        customs = load_custom_templates()
        if not any(t['id'] == tid for t in customs):
            return self.owner.notice('内置模板不可删除；请先选中一个自定义模板。')
        kept = [t for t in customs if t['id'] != tid]
        save_custom_templates(kept)
        self.templates = load_all_templates()
        self._rebuild_template_gallery()
        self.owner.notice('已删除自定义分格模板。')

    def import_templates(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入自定义分格模板', '', 'JSON (*.json)')
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding='utf-8-sig'))
            items = raw if isinstance(raw, list) else [raw]
            customs = load_custom_templates()
            for item in items:
                customs.append(normalize_template({**item, 'builtin': False}))
            save_custom_templates(customs)
            self.templates = load_all_templates()
            self._rebuild_template_gallery()
            self.owner.notice(f'已导入 {len(items)} 个自定义分格模板。')
        except Exception as exc:
            self.owner.notice('导入模板失败：' + str(exc), True)

    def export_templates(self):
        customs = load_custom_templates()
        if not customs:
            return self.owner.notice('当前还没有自定义分格模板可导出。')
        path, _ = QFileDialog.getSaveFileName(self, '导出自定义分格模板', 'rk_comic_panel_templates.json', 'JSON (*.json)')
        if path:
            Path(path).write_text(json.dumps(customs, ensure_ascii=False, indent=2), encoding='utf-8')
            self.owner.notice('自定义分格模板已导出。')

    # ---- Canvas & Toolbar Actions ----
    def _update_tool_buttons(self, active_tool):
        for key, btn in self.tool_btns.items():
            btn.setStyleSheet(_COMPACT_BTN_ACTIVE if key == active_tool else _COMPACT_BTN_IDLE)

    def _sync_overlay_flags(self):
        self.canvas.set_overlays(
            show_anchors=self.chk_anchors.isChecked(),
            show_flow=self.chk_flow.isChecked(),
            dark_paper=self.chk_dark.isChecked(),
        )

    def _on_canvas_preset_changed(self):
        if self._syncing_controls:
            return
        pid = self.canvas_preset.currentData()
        match = next((c for c in CANVAS_PRESETS if c['id'] == pid), None)
        if match:
            self._syncing_controls = True
            self.spin_w.setValue(match['width'])
            self.spin_h.setValue(match['height'])
            self._syncing_controls = False
            self._on_canvas_settings_changed()

    def _on_canvas_settings_changed(self):
        if self._syncing_controls:
            return
        bleed = self.bleed_check.isChecked()
        self.spin_margin.setEnabled(not bleed)
        updates = {
            'width': self.spin_w.value(),
            'height': self.spin_h.value(),
            'reading_order': self.order_box.currentData() or 'rtl',
            'bleed': bleed,
            'gutter_px': self.spin_gutter.value(),
            'margin_px': 0 if bleed else self.spin_margin.value(),
        }
        updated = reflow_layout_canvas(self.canvas.layout_data(), updates, templates=self.templates)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=True)

    def canvas_undo(self):
        if not self.canvas.undo():
            self.owner.notice('没有可撤销的操作。')

    def canvas_redo(self):
        if not self.canvas.redo():
            self.owner.notice('没有可重做的操作。')

    def merge_selected(self):
        sel = self.canvas.selected_indices()
        if len(sel) < 2:
            return self.owner.notice('请按住 Ctrl 在画布上选中 2 个及以上分格后再合并。')
        updated = merge_panels(self.canvas.layout_data(), sel)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)
        self.owner.notice('已合并所选分格。')

    def delete_selected(self):
        sel = self.canvas.selected_indices()
        if not sel:
            return self.owner.notice('请先选中要删除的分格。')
        updated = delete_panels(self.canvas.layout_data(), sel)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)

    def auto_number_panels(self):
        updated = auto_order_layout(self.canvas.layout_data())
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)
        self.owner.notice('已按当前阅读方向自动重新编号。')

    def clear_canvas(self):
        updated = clear_layout_panels(self.canvas.layout_data())
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)
        self.owner.notice('已清空画布，可自由绘制新分格或选择模板。')

    def _quick_split(self, orientation):
        sel = self.canvas.selected_indices()
        if not sel:
            return self.owner.notice('请先选中一个分格。')
        updated = split_panel(self.canvas.layout_data(), sel[0], orientation=orientation, ratio=0.5)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)
        self.canvas.select_indices([sel[0]])

    def _move_panel_order(self, delta):
        sel = self.canvas.selected_indices()
        if not sel:
            return
        idx = sel[0]
        target = idx + delta
        cur = self.canvas.layout_data()
        if not 0 <= target < len(cur['panels']):
            return
        updated = reorder_panel(cur, idx, delta)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=False)
        self.canvas.select_indices([target])

    # ---- Synchronization Between Canvas & Inspector ----
    def _on_canvas_layout_changed(self, layout):
        self._sync_all_from_layout(layout)
        self.layout_changed.emit(layout)

    def _on_canvas_selection_changed(self, indices):
        self._sync_selected_panel_fields(self.canvas.layout_data(), indices)

    def _sync_all_from_layout(self, layout):
        self._syncing_controls = True
        canvas = layout['canvas']
        self.spin_w.setValue(canvas['width'])
        self.spin_h.setValue(canvas['height'])
        preset_match = next(
            (c['id'] for c in CANVAS_PRESETS if c['width'] == canvas['width'] and c['height'] == canvas['height']),
            'custom',
        )
        self.canvas_preset.setCurrentIndex(max(0, self.canvas_preset.findData(preset_match)))
        self.order_box.setCurrentIndex(max(0, self.order_box.findData(canvas['reading_order'])))
        self.bleed_check.setChecked(bool(canvas['bleed']))
        self.spin_gutter.setValue(int(canvas['gutter_px']))
        self.spin_margin.setValue(int(canvas['margin_px']))
        self.spin_margin.setEnabled(not canvas['bleed'])

        self._refresh_template_highlight(layout.get('template_id', ''))

        self.panel_list.blockSignals(True)
        self.panel_list.clear()
        for p in layout.get('panels', []):
            role_suffix = f' · {p["role"]}' if p.get('role') else ''
            item = QListWidgetItem(f'#{p["index"]} {p["position_zh"]} ({p["nai_anchor"]}){role_suffix}')
            self.panel_list.addItem(item)
        sel = self.canvas.selected_indices()
        if sel:
            self.panel_list.setCurrentRow(sel[0])
        self.panel_list.blockSignals(False)

        self.nai_blueprint_view.setPlainText(layout.get('nai_layout_prompt', ''))
        self.std_json_view.setPlainText(
            json.dumps(standardized_export_dict(layout), ensure_ascii=False, indent=2)
        )
        warnings = layout.get('warnings', [])
        self.warning_lbl.setText('\n'.join('提示：' + w for w in warnings))
        self.warning_lbl.setVisible(bool(warnings))
        self._syncing_controls = False

        self._sync_selected_panel_fields(layout, sel)

    def _sync_selected_panel_fields(self, layout, indices):
        self._syncing_controls = True
        panels = layout.get('panels', [])
        has_single = len(indices) == 1 and 0 <= indices[0] < len(panels)
        for sp in (self.spin_x, self.spin_y, self.spin_pw, self.spin_ph, self.panel_role):
            sp.setEnabled(has_single)
        if has_single:
            p = panels[indices[0]]
            r = p['rect']
            px = p['bbox_px']
            self.spin_x.setValue(round(r['x'] * 100.0, 1))
            self.spin_y.setValue(round(r['y'] * 100.0, 1))
            self.spin_pw.setValue(round(r['w'] * 100.0, 1))
            self.spin_ph.setValue(round(r['h'] * 100.0, 1))
            self.panel_role.setText(p.get('role', ''))
            self.panel_meta_lbl.setText(
                f'Panel {p["index"]} · {p["position_zh"]} ({p["position_en"]})\n'
                f'像素：{px["x"]},{px["y"]} · {px["w"]}×{px["h"]} px · 宽高比 {p["aspect_ratio"]}\n'
                f'中心：({p["center"]["x"]:.2f}, {p["center"]["y"]:.2f}) · NAI 锚点：{p["nai_anchor"]} · 面积占比 {int(round(p["area_ratio"] * 100))}%'
            )
            self.panel_list.blockSignals(True)
            self.panel_list.setCurrentRow(indices[0])
            self.panel_list.blockSignals(False)
        elif len(indices) > 1:
            self.panel_meta_lbl.setText(f'已多选 {len(indices)} 个分格，可点击上方「合并」或「删除」。')
            self.panel_role.clear()
        else:
            self.panel_meta_lbl.setText('点击画布或列表中的分格查看并编辑精确坐标。')
            self.panel_role.clear()
        self._syncing_controls = False

    def _on_panel_list_selected(self, row_idx):
        if self._syncing_controls or row_idx < 0:
            return
        self.canvas.select_indices([row_idx])

    def _on_panel_numeric_edited(self):
        if self._syncing_controls:
            return
        sel = self.canvas.selected_indices()
        if len(sel) != 1:
            return
        rect = {
            'x': self.spin_x.value() / 100.0,
            'y': self.spin_y.value() / 100.0,
            'w': max(MIN_PANEL_SIZE, self.spin_pw.value() / 100.0),
            'h': max(MIN_PANEL_SIZE, self.spin_ph.value() / 100.0),
        }
        updated = update_panel_rect(self.canvas.layout_data(), sel[0], rect)
        self.canvas.set_layout_data(updated, record_undo=True, keep_selection=True)

    def _on_panel_role_edited(self):
        if self._syncing_controls:
            return
        sel = self.canvas.selected_indices()
        if len(sel) != 1:
            return
        updated = update_panel_role(self.canvas.layout_data(), sel[0], self.panel_role.text())
        self.canvas.set_layout_data(updated, record_undo=False, keep_selection=True)

    # ---- Standardized Export / Import & AI Trigger ----
    def copy_standard_json(self):
        QApplication.clipboard().setText(self.std_json_view.toPlainText())
        self.owner.notice('已复制标准化分格 JSON（rk_comic_layout_v1）。')

    def copy_nai_blueprint(self):
        QApplication.clipboard().setText(self.nai_blueprint_view.toPlainText())
        self.owner.notice('已复制 NAI V5 确定性布局蓝图提示词。')

    def import_layout_json(self):
        dlg = QDialog(self)
        dlg.setWindowTitle('导入标准化分格 JSON')
        dlg.resize(540, 380)
        dl = QVBoxLayout(dlg)
        dl.addWidget(label('粘贴 rk-comic-layout JSON 或包含该代码块的 AI 回复：', 'Muted'))
        ed = QPlainTextEdit()
        dl.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText('解析并应用')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        dl.addWidget(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            parsed = extract_layout_from_text(ed.toPlainText(), templates=self.templates, fallback_canvas=self.canvas.layout_data()['canvas'])
            if parsed is None:
                return self.owner.notice('未识别到有效的标准化分格 JSON，请检查格式。', True)
            self.canvas.set_layout_data(parsed, record_undo=True, keep_selection=False)
            self.owner.notice(f'已导入分格布局：{parsed["name"]}（{parsed["panel_count"]} 格）')

    def export_blueprint_png(self):
        cur = self.canvas.layout_data()
        default_name = f'comic_layout_{cur["template_id"]}.png'
        path, _ = QFileDialog.getSaveFileName(self, '导出分格蓝图 PNG', default_name, 'PNG (*.png)')
        if not path:
            return
        try:
            export_layout_png(
                cur,
                path,
                show_labels=True,
                show_anchors=self.chk_anchors.isChecked(),
                dark_theme=self.chk_dark.isChecked(),
            )
            self.owner.notice('已导出分格蓝图 PNG。')
        except Exception as exc:
            self.owner.notice('导出 PNG 失败：' + str(exc), True)

    def _trigger_ai_plan(self):
        story = self.story_input.text().strip()
        if not story:
            return self.owner.notice('请先在输入框填写本页剧情梗概，再让 AI 规划分格。')
        self.ai_plan_requested.emit(story, int(self.pref_count.currentData() or 0))
