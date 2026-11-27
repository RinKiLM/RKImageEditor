"""Studio Design System, visual components, and smooth interruptible animations."""
from pathlib import Path
from PySide6.QtCore import (Qt, QPropertyAnimation, QEasingCurve, Property, Signal,
                            QTimer, QPointF, QRectF, QSize, QEvent)
from PySide6.QtGui import (QColor, QPainter, QPen, QFont, QImageReader, QPainterPath,
                           QPixmap, QFontMetrics)
from PySide6.QtWidgets import (QWidget, QPushButton, QFrame, QVBoxLayout, QHBoxLayout,
                               QLabel, QGraphicsOpacityEffect, QStackedWidget, QCheckBox,
                               QSizePolicy, QSplitter, QScrollArea)

from rk_paths import BASE
from rk_icons import draw_icon

ASSETS = (BASE / 'assets').as_posix()

# Spotify-inspired dark elevation tokens: communicate hierarchy via luminance, not heavy borders.
TOKENS = {
    'bg_shell': '#000000',
    'bg_base': '#121212',
    'bg_elevated': '#181818',
    'bg_control': '#242424',
    'bg_control_hover': '#2f2f2f',
    'bg_active': '#232323',
    'border_subtle': '#262626',
    'border_strong': '#363636',
    'text_primary': '#ffffff',
    'text_body': '#eaeaea',
    'text_muted': '#a7a7a7',
    'text_subtle': '#6e6e6e',
    'accent': '#1ed760',
    'accent_hover': '#3be477',
    'accent_disabled': '#2c4a36',
    'danger': '#f15e6c',
}
ACCENT = TOKENS['accent']


class Motion:
    enabled = True


STYLE = '''
QWidget {
    color: #eaeaea;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background: #000000;
}
QFrame#Sidebar {
    background: #121212;
    border: 0;
    border-radius: 12px;
}
QFrame#Surface {
    background: #121212;
    border: 0;
    border-radius: 12px;
}
QFrame#Card {
    background: #181818;
    border: 0;
    border-radius: 10px;
}
QFrame#SubCard {
    background: #1c1c1c;
    border: 0;
    border-radius: 10px;
}
QFrame#Inspector {
    background: #181818;
    border: 0;
    border-radius: 10px;
}
QFrame#ActionFooter {
    background: #181818;
    border-top: 1px solid #262626;
    border-bottom-left-radius: 10px;
    border-bottom-right-radius: 10px;
}
QFrame#Divider {
    background: #242424;
    max-height: 1px;
    min-height: 1px;
}
QFrame#TaskDock {
    background: #000000;
    border-top: 1px solid #1e1e1e;
}
QLabel#Title {
    color: #ffffff;
    font-size: 22px;
    font-weight: 700;
}
QLabel#Section {
    color: #ffffff;
    font-size: 14px;
    font-weight: 700;
}
QLabel#GroupTitle {
    color: #b3b3b3;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.5px;
}
QLabel#Muted {
    color: #a7a7a7;
    font-size: 12px;
}
QLabel#Mono {
    color: #b3b3b3;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 12px;
}
QLabel#Eyebrow {
    color: #1ed760;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #242424;
    color: #f2f2f2;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 7px 10px;
    selection-background-color: #1ed760;
    selection-color: #000000;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    background: #2a2a2a;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    background: #282828;
    border: 1px solid #1ed760;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background: #1b1b1b;
    color: #6b6b6b;
}
QComboBox {
    min-height: 20px;
    padding-right: 26px;
}
QComboBox::drop-down {
    border: 0;
    width: 26px;
}
QComboBox::down-arrow {
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #b3b3b3;
    width: 0;
    height: 0;
}
QComboBox QAbstractItemView {
    background: #282828;
    border: 1px solid #3a3a3a;
    border-radius: 8px;
    selection-background-color: #3a3a3a;
    selection-color: #ffffff;
    padding: 4px;
    outline: 0;
}
QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding: 4px 8px;
    border-radius: 4px;
}
QCheckBox {
    spacing: 9px;
    color: #eaeaea;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid #5a5a5a;
    border-radius: 5px;
    background: #242424;
}
QCheckBox::indicator:hover {
    border-color: #999999;
}
QCheckBox::indicator:checked {
    background: #1ed760;
    border-color: #1ed760;
}
QCheckBox:disabled {
    color: #6b6b6b;
}
QListWidget {
    background: #161616;
    border: 0;
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}
QListWidget::item {
    padding: 8px 10px;
    border-radius: 6px;
    color: #eaeaea;
}
QListWidget::item:hover {
    background: #222222;
}
QListWidget::item:selected {
    background: #2a2a2a;
    color: #ffffff;
}
QListWidget::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #5a5a5a;
    border-radius: 4px;
    background: #242424;
}
QListWidget::indicator:checked {
    background: #1ed760;
    border-color: #1ed760;
}
QTreeWidget, QTableWidget {
    background: #161616;
    alternate-background-color: #1a1a1a;
    border: 0;
    border-radius: 8px;
    gridline-color: #222222;
    outline: 0;
}
QTreeWidget::item, QTableWidget::item {
    padding: 8px 10px;
    border: 0;
}
QTreeWidget::item:hover, QTableWidget::item:hover {
    background: #222222;
}
QTreeWidget::item:selected, QTableWidget::item:selected {
    background: #2b2b2b;
    color: #ffffff;
}
QHeaderView::section {
    background: #161616;
    color: #a7a7a7;
    padding: 9px 10px;
    border: 0;
    border-bottom: 1px solid #262626;
    font-size: 12px;
    font-weight: 600;
}
QScrollArea {
    background: transparent;
    border: 0;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #3a3a3a;
    min-height: 36px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: #5a5a5a;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #3a3a3a;
    min-width: 36px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background: #5a5a5a;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QProgressBar {
    background: #2a2a2a;
    border: 0;
    border-radius: 2px;
    height: 4px;
    max-height: 4px;
    color: transparent;
}
QProgressBar::chunk {
    background: #1ed760;
    border-radius: 2px;
}
QSplitter::handle {
    background: transparent;
    width: 8px;
    height: 8px;
}
QSplitter::handle:hover {
    background: #262626;
    border-radius: 3px;
}
QToolTip {
    color: #ffffff;
    background: #282828;
    padding: 6px 10px;
    border: 1px solid #3d3d3d;
    border-radius: 6px;
    font-size: 12px;
}
QTabWidget::pane {
    border: 0;
    border-radius: 10px;
    background: transparent;
    padding-top: 6px;
}
QTabBar {
    background: transparent;
    qproperty-drawBase: 0;
}
QTabBar::tab {
    background: transparent;
    color: #a7a7a7;
    padding: 6px 14px;
    margin-right: 4px;
    border-radius: 14px;
    font-weight: 600;
    font-size: 12px;
}
QTabBar::tab:hover {
    background: #242424;
    color: #ffffff;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #000000;
}
QTabBar QToolButton {
    background: #242424;
    color: #eeeeee;
    border: 0;
    border-radius: 6px;
}
QMenu {
    background: #282828;
    border: 1px solid #3a3a3a;
    border-radius: 8px;
    padding: 5px;
}
QMenu::item {
    padding: 7px 20px;
    border-radius: 5px;
}
QMenu::item:selected {
    background: #3a3a3a;
    color: #ffffff;
}
'''

STYLE += (
    'QCheckBox::indicator:checked, QListWidget::indicator:checked { image: url("' + ASSETS + '/check.svg"); } '
    'QComboBox::down-arrow { image: url("' + ASSETS + '/down.svg"); border: 0; width: 15px; height: 15px; } '
    'QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button '
    '{ border: 0; width: 20px; background: transparent; } '
    'QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover '
    '{ background: #363636; border-radius: 4px; } '
    'QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("' + ASSETS + '/up.svg"); width: 11px; height: 11px; } '
    'QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("' + ASSETS + '/down.svg"); width: 11px; height: 11px; }'
)


def label(text='', kind=None):
    widget = QLabel(text)
    if kind:
        widget.setObjectName(kind)
    widget.setWordWrap(True)
    return widget


def divider():
    line = QFrame()
    line.setObjectName('Divider')
    return line


def card(title=None, subtitle=None):
    widget = QFrame()
    widget.setObjectName('Card')
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    if title:
        layout.addWidget(label(title, 'Section'))
    if subtitle:
        layout.addWidget(label(subtitle, 'Muted'))
    return widget, layout


def field_block(title, widget):
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    lbl = label(title, 'Muted')
    lbl.setWordWrap(False)
    layout.addWidget(lbl)
    layout.addWidget(widget)
    return box


class MotionButton(QPushButton):
    """Tiered Spotify-style button: primary (pill), secondary, ghost, pill, nav, danger."""

    def __init__(self, text='', primary=False, nav=False, variant=None, parent=None):
        super().__init__(text, parent)
        self.primary = bool(primary)
        self.nav = bool(nav)
        if variant is None:
            variant = 'primary' if primary else ('nav' if nav else 'secondary')
        self.variant = variant
        self.glyph = None
        self.compact = False
        self.sub_nav = False
        self._hover = 0.0
        self._press = 0.0
        self.hover_animation = QPropertyAnimation(self, b'hoverAmount', self)
        self.press_animation = QPropertyAnimation(self, b'pressAmount', self)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        height = 42 if self.primary else (40 if self.nav else 36)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if self.nav:
            self.setCheckable(True)

    def set_variant(self, variant):
        self.variant = variant
        self.primary = variant == 'primary'
        self.update()
        return self

    def set_glyph(self, name):
        self.glyph = name
        self.updateGeometry()
        self.update()
        return self

    def set_compact(self, value):
        self.compact = bool(value)
        if self.compact and self.text():
            self.setToolTip(self.text())
        elif not self.compact and self.toolTip() == self.text():
            self.setToolTip('')
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        h = self.minimumHeight() or 36
        if self.compact:
            return QSize(max(36, h), h)
        pad = 36 if self.variant in ('primary', 'pill') else 28
        icon_w = 24 if self.glyph else 0
        min_w = 64 if self.variant in ('ghost', 'pill') else 76
        return QSize(max(min_w, self.fontMetrics().horizontalAdvance(self.text()) + pad + icon_w), h)

    def animate(self, animation, end, duration):
        animation.stop()
        if not Motion.enabled:
            self.setProperty(bytes(animation.propertyName()).decode(), end)
            return
        animation.setStartValue(self.property(bytes(animation.propertyName()).decode()))
        animation.setEndValue(end)
        animation.setDuration(duration)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.start()

    def enterEvent(self, event):
        self.animate(self.hover_animation, 1.0, 110)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.animate(self.hover_animation, 0.0, 140)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.animate(self.press_animation, 1.0, 60)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.animate(self.press_animation, 0.0, 150)
        super().mouseReleaseEvent(event)

    def get_hover(self):
        return self._hover

    def set_hover(self, value):
        self._hover = value
        self.update()

    def get_press(self):
        return self._press

    def set_press(self, value):
        self._press = value
        self.update()

    hoverAmount = Property(float, get_hover, set_hover)
    pressAmount = Property(float, get_press, set_press)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        checked = self.isChecked()
        amount = self._hover if enabled else 0.0

        if self.variant == 'primary':
            base = QColor(ACCENT if enabled else TOKENS['accent_disabled'])
            hover = QColor(TOKENS['accent_hover'])
            fg = '#000000' if enabled else '#8ba895'
        elif self.variant == 'nav':
            if checked:
                base = QColor('#232323')
                hover = QColor('#2a2a2a')
                fg = '#ffffff'
            else:
                base = QColor(18, 18, 18, 0)
                hover = QColor(34, 34, 34, 255)
                fg = '#ffffff' if amount > 0.3 else ('#b3b3b3' if enabled else '#5e5e5e')
        elif self.variant == 'ghost':
            if checked:
                base = QColor('#2a2a2a')
                hover = QColor('#333333')
                fg = '#ffffff'
            else:
                base = QColor(36, 36, 36, 0)
                hover = QColor(42, 42, 42, 255)
                fg = '#ffffff' if amount > 0.3 else ('#c8c8c8' if enabled else '#5e5e5e')
        elif self.variant == 'pill':
            base = QColor('#232323' if enabled else '#1a1a1a')
            hover = QColor('#323232')
            fg = '#f0f0f0' if enabled else '#666666'
        elif self.variant == 'danger':
            base = QColor('#2b1e21' if enabled else '#1c1c1c')
            hover = QColor('#3e252a')
            fg = '#ff7b89' if enabled else '#666666'
        else:
            if checked:
                base = QColor('#303030')
                hover = QColor('#3a3a3a')
                fg = '#ffffff'
            else:
                base = QColor('#242424' if enabled else '#1a1a1a')
                hover = QColor('#303030')
                fg = '#eaeaea' if enabled else '#666666'

        r0, g0, b0, a0 = base.getRgbF()
        r1, g1, b1, a1 = hover.getRgbF()
        color = QColor.fromRgbF(
            r0 * (1 - amount) + r1 * amount,
            g0 * (1 - amount) + g1 * amount,
            b0 * (1 - amount) + b1 * amount,
            a0 * (1 - amount) + a1 * amount,
        )

        inset = self._press * 1.0
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        radius = rect.height() / 2.0 if self.variant in ('primary', 'pill') else 8.0

        p.setPen(QPen(QColor('#1ed760') if self.hasFocus() and self.variant != 'primary' else QColor(0, 0, 0, 0), 1))
        p.setBrush(color)
        p.drawRoundedRect(rect, radius, radius)

        # Spotify-like subtle active accent bar on the left edge of active nav items.
        if self.variant == 'nav' and checked and not self.compact:
            bar_h = min(18.0, rect.height() * 0.48)
            bar_y = rect.center().y() - bar_h / 2.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRectF(rect.left() + 3.0, bar_y, 3.0, bar_h), 1.5, 1.5)

        p.setPen(QColor(fg))
        font = QFont(self.font())
        if self.variant == 'primary' or (self.variant == 'nav' and checked):
            font.setWeight(QFont.Weight.Bold)
        elif self.variant == 'pill':
            font.setWeight(QFont.Weight.DemiBold)
        else:
            font.setWeight(QFont.Weight.Medium)
        p.setFont(font)

        flags = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignLeft if self.nav else Qt.AlignmentFlag.AlignHCenter
        )
        text_rect = rect.adjusted(14, 0, -12, 0)
        if self.glyph:
            icon_size = 18.0
            text_w = self.fontMetrics().horizontalAdvance(self.text()) if not self.compact else 0
            total_w = text_w + (icon_size + 8 if text_w else icon_size)
            if self.compact or not self.text():
                x = rect.center().x() - icon_size / 2.0
            elif self.nav:
                x = rect.left() + 14.0
            else:
                x = rect.center().x() - total_w / 2.0
            icon_color = ACCENT if (self.variant == 'nav' and checked and self.compact) else fg
            draw_icon(p, self.glyph, QRectF(x, rect.center().y() - icon_size / 2.0, icon_size, icon_size), icon_color)
            if self.nav:
                text_rect.setLeft(x + icon_size + 10.0)
            else:
                text_rect.setLeft(x + icon_size + 8.0)
                flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        if not self.compact and self.text():
            p.drawText(text_rect, flags, self.text())


class FadeStack(QStackedWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.effect)
        self.effect.setOpacity(1.0)
        self.animation = QPropertyAnimation(self.effect, b'opacity', self)
        self.animation.setDuration(150)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def show_page(self, widget):
        if self.currentWidget() is widget:
            return
        self.animation.stop()
        self.setCurrentWidget(widget)
        if Motion.enabled:
            self.animation.setStartValue(0.25)
            self.animation.setEndValue(1.0)
            self.animation.start()
        else:
            self.effect.setOpacity(1.0)


class FoldSection(QFrame):
    """Collapsible section card with an enabling checkbox (used in BatchPage)."""

    def __init__(self, title, checked=True):
        super().__init__()
        self.setObjectName('Card')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        self.toggle = QCheckBox(title)
        self.toggle.setChecked(checked)
        self.toggle.setStyleSheet('font-size: 14px; font-weight: 700; color: #ffffff;')
        layout.addWidget(self.toggle)
        self.body = QWidget()
        self.form = QVBoxLayout(self.body)
        self.form.setContentsMargins(0, 4, 0, 0)
        self.form.setSpacing(10)
        layout.addWidget(self.body)
        self.animation = QPropertyAnimation(self.body, b'maximumHeight', self)
        self.animation.setDuration(180)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self.finish)
        self.toggle.toggled.connect(self.expand)
        if not checked:
            self.body.hide()

    def expand(self, checked):
        self.animation.stop()
        if not Motion.enabled:
            self.body.setVisible(checked)
            self.body.setMaximumHeight(16777215)
            return
        start = self.body.height() if self.body.isVisible() else 0
        self.body.show()
        self.animation.setStartValue(start)
        self.animation.setEndValue(self.body.sizeHint().height() if checked else 0)
        self.animation.start()

    def finish(self):
        self.body.setVisible(self.toggle.isChecked())
        if self.toggle.isChecked():
            self.body.setMaximumHeight(16777215)


class DropCanvas(QWidget):
    """Interactive image stage: drag-drop, wheel zoom, pan, double-click reset, floating HUD."""
    filesDropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumSize(220, 180)
        self.image = None
        self.path = ''
        self.empty_title = '拖入或粘贴图片开始创作'
        self.empty_subtitle = '支持 PNG、JPG、WebP · 可拖放至此或按 Ctrl+V 粘贴'
        self._drag_over = False
        self._zoom = 1.0
        self._center = [0.5, 0.5]
        self._pan_start = None
        self._target_rect = QRectF()
        self.setMouseTracking(True)

        # Compact floating zoom HUD at bottom-right of canvas (visible only when an image is loaded).
        self.hud = QFrame(self)
        self.hud.setStyleSheet('QFrame { background: rgba(18, 18, 18, 215); border: 1px solid #2e2e2e; border-radius: 15px; }')
        hl = QHBoxLayout(self.hud)
        hl.setContentsMargins(10, 3, 6, 3)
        hl.setSpacing(4)
        self.zoom_info = QLabel('适应')
        self.zoom_info.setObjectName('Mono')
        self.zoom_info.setStyleSheet('background: transparent; color: #e5e5e5; font-size: 11px;')
        hl.addWidget(self.zoom_info)
        self.btn_fit = QPushButton('适应')
        self.btn_100 = QPushButton('100%')
        for btn in (self.btn_fit, self.btn_100):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(22)
            btn.setStyleSheet(
                'QPushButton { background: transparent; color: #b3b3b3; border: 0; border-radius: 10px; padding: 0 8px; font-size: 11px; }'
                'QPushButton:hover { background: #303030; color: #ffffff; }'
            )
            hl.addWidget(btn)
        self.btn_fit.clicked.connect(self.reset_view)
        self.btn_100.clicked.connect(self.zoom_actual)
        self.hud.hide()

    def set_image(self, path):
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise ValueError('无法读取图片：' + reader.errorString())
        self.path = str(path)
        self.image = image
        self._zoom = 1.0
        self._center = [0.5, 0.5]
        self._update_hud()
        self.update()

    def reset_view(self):
        self._zoom = 1.0
        self._center = [0.5, 0.5]
        self._update_hud()
        self.update()

    def zoom_actual(self):
        if self.image is None or self.image.width() <= 0 or self._target_rect.width() <= 0:
            return
        area = QRectF(self.rect()).adjusted(20, 20, -20, -20)
        fitted = self.image.size().scaled(area.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
        ratio = self.image.width() / max(1, fitted.width())
        self._zoom = max(1.0, min(16.0, ratio))
        self._clamp_center()
        self._update_hud()
        self.update()

    def _clamp_center(self):
        half = 0.5 / self._zoom
        self._center[0] = max(half, min(1.0 - half, self._center[0]))
        self._center[1] = max(half, min(1.0 - half, self._center[1]))

    def _update_hud(self):
        if self.image is None or self.height() < 160:
            self.hud.hide()
            return
        self.zoom_info.setText('适应' if self._zoom <= 1.01 else f'{self._zoom:.1f}×')
        self.hud.adjustSize()
        self.hud.move(max(12, self.width() - self.hud.width() - 14),
                      max(12, self.height() - self.hud.height() - 14))
        self.hud.show()
        self.hud.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_hud()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            self._drag_over = True
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drag_over = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._drag_over = False
        self.update()
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()

    def wheelEvent(self, event):
        if self.image is None:
            return super().wheelEvent(event)
        step = event.angleDelta().y() / 120.0
        if not step:
            return
        old_zoom = self._zoom
        new_zoom = max(1.0, min(16.0, old_zoom * (1.22 ** max(-4, min(4, step)))))
        if self._target_rect.contains(event.position()) and old_zoom > 0:
            fx = (event.position().x() - self._target_rect.left()) / max(1.0, self._target_rect.width())
            fy = (event.position().y() - self._target_rect.top()) / max(1.0, self._target_rect.height())
            half = 0.5 / old_zoom
            ax = (self._center[0] - half) + fx * (2 * half)
            ay = (self._center[1] - half) + fy * (2 * half)
            self._zoom = new_zoom
            self._center = [ax + (0.5 - fx) / new_zoom, ay + (0.5 - fy) / new_zoom]
        else:
            self._zoom = new_zoom
        self._clamp_center()
        self._update_hud()
        self.setCursor(Qt.CursorShape.OpenHandCursor if self._zoom > 1.01 else Qt.CursorShape.ArrowCursor)
        self.update()
        event.accept()

    def mousePressEvent(self, event):
        if self.image is not None and self._zoom > 1.01 and event.button() == Qt.MouseButton.LeftButton:
            self._pan_start = (event.position(), list(self._center))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_start is not None:
            origin, center = self._pan_start
            delta = event.position() - origin
            self._center[0] = center[0] - delta.x() / max(1.0, self._target_rect.width()) / self._zoom
            self._center[1] = center[1] - delta.y() / max(1.0, self._target_rect.height()) / self._zoom
            self._clamp_center()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_start is not None:
            self._pan_start = None
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._zoom > 1.01 else Qt.CursorShape.ArrowCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.image is not None:
            self.reset_view()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        border_color = QColor(ACCENT) if self._drag_over else QColor('#202020')
        p.setPen(QPen(border_color, 1.5 if self._drag_over else 1.0))
        p.setBrush(QColor('#161616'))
        p.drawRoundedRect(rect, 12, 12)

        if self.image is None:
            # Clean dashed inner drop target with vector icon (no oversized text '+').
            inner = rect.adjusted(24, 24, -24, -24)
            if inner.height() >= 120:
                pen = QPen(QColor(ACCENT if self._drag_over else '#2e2e2e'), 1.2, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(inner, 10, 10)
            cx, cy = rect.center().x(), rect.center().y()
            badge = QRectF(cx - 26, cy - 54, 52, 52)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor('#222222'))
            p.drawRoundedRect(badge, 26, 26)
            draw_icon(p, 'import', QRectF(cx - 12, cy - 40, 24, 24), ACCENT if self._drag_over else '#eaeaea')
            font = QFont(self.font())
            font.setPointSize(13)
            font.setWeight(QFont.Weight.Bold)
            p.setFont(font)
            p.setPen(QColor('#ffffff'))
            p.drawText(QRectF(rect.left() + 20, cy + 12, rect.width() - 40, 28),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self.empty_title)
            font.setPointSize(9)
            font.setWeight(QFont.Weight.Normal)
            p.setFont(font)
            p.setPen(QColor('#8a8a8a'))
            p.drawText(QRectF(rect.left() + 20, cy + 42, rect.width() - 40, 24),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self.empty_subtitle)
            return

        area = rect.adjusted(16, 16, -16, -16)
        size = self.image.size().scaled(area.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(0, 0, size.width(), size.height())
        target.moveCenter(area.center())
        self._target_rect = target

        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(target, 6, 6)
        p.setClipPath(clip)
        if self.image.hasAlphaChannel():
            for y in range(int(target.top()), int(target.bottom()) + 16, 16):
                for x in range(int(target.left()), int(target.right()) + 16, 16):
                    p.fillRect(x, y, 16, 16, QColor('#2d2d2d' if (x // 16 + y // 16) % 2 else '#212121'))
        half = 0.5 / self._zoom
        l = max(0.0, self._center[0] - half)
        t = max(0.0, self._center[1] - half)
        src = QRectF(l * self.image.width(), t * self.image.height(),
                     (2 * half) * self.image.width(), (2 * half) * self.image.height())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(target, self.image, src)
        p.restore()


class CollapsibleInspector(QWidget):
    """Resizable right inspector panel with smooth collapse to a 44px rail."""
    expandedChanged = Signal(bool)

    def __init__(self, content, title='参数', expanded=True, open_width=372):
        super().__init__()
        self.content = content
        self.expanded = bool(expanded)
        self.open_width = open_width
        self._width = open_width if self.expanded else 44
        self.content.setParent(self)
        self.content.setMinimumWidth(0)
        self.content.setMaximumWidth(16777215)
        self.toggle = MotionButton('', variant='ghost', parent=self)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle.set_glyph('panel-right')
        self.toggle.set_compact(True)
        self.toggle.setAccessibleName(title + '面板')
        self.toggle.clicked.connect(self.toggle_panel)
        self.animation = QPropertyAnimation(self, b'panelWidth', self)
        self.animation.setDuration(190)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self.finish)
        self._apply_constraints(self._width, animating=False)
        self.finish()

    def _apply_constraints(self, width, animating=False):
        self._width = int(width)
        if not self.expanded or animating:
            self.setMinimumWidth(self._width)
            self.setMaximumWidth(self._width)
        else:
            self.setMinimumWidth(300)
            self.setMaximumWidth(560)
        parent = self.parentWidget()
        if isinstance(parent, QSplitter) and parent.width() > 0:
            parent.setSizes([max(260, parent.width() - self._width - parent.handleWidth()), self._width])

    def get_width(self):
        return self._width

    def set_width(self, value):
        self._apply_constraints(int(value), animating=True)

    panelWidth = Property(int, get_width, set_width)

    def toggle_panel(self):
        self.set_expanded(not self.expanded)

    def set_expanded(self, value):
        self.animation.stop()
        if self.expanded and self.width() >= 280:
            self.open_width = self.width()
        self.expanded = bool(value)
        self.toggle.set_glyph('panel-right' if self.expanded else 'panel-left')
        self.toggle.setToolTip('收起参数面板' if self.expanded else '展开参数面板')
        self.content.setVisible(self.expanded)
        target = self.open_width if self.expanded else 44
        if Motion.enabled:
            self.animation.setStartValue(self.width())
            self.animation.setEndValue(target)
            self.animation.start()
        else:
            self._apply_constraints(target, animating=False)
            self.finish()
        self.expandedChanged.emit(self.expanded)

    def finish(self):
        self.content.setVisible(self.expanded)
        self.toggle.set_glyph('panel-right' if self.expanded else 'panel-left')
        self.toggle.setToolTip('收起参数面板' if self.expanded else '展开参数面板')
        if self.expanded:
            self.setMinimumWidth(300)
            self.setMaximumWidth(560)
            parent = self.parentWidget()
            if isinstance(parent, QSplitter) and parent.width() > 0:
                parent.setSizes([max(260, parent.width() - self.open_width - parent.handleWidth()), self.open_width])
        else:
            self.setMinimumWidth(44)
            self.setMaximumWidth(44)

    def resizeEvent(self, event):
        w = self.width()
        if self.expanded and self.animation.state() != QPropertyAnimation.State.Running and w >= 280:
            self.open_width = w
        self.toggle.setGeometry(4, 2, 36, 36)
        content_w = max(0, w - 44)
        self.content.setGeometry(44, 0, content_w, self.height())
        super().resizeEvent(event)


class ToastBanner(QFrame):
    """Subtle floating toast feedback above the bottom transport bar."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet(
            'QFrame { background: #282828; border: 1px solid #3c3c3c; border-radius: 18px; }'
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 16, 8)
        layout.setSpacing(8)
        self.dot = QLabel('●')
        self.dot.setStyleSheet('color: #1ed760; font-size: 10px; background: transparent;')
        self.text_label = QLabel('')
        self.text_label.setStyleSheet('color: #ffffff; font-size: 12px; font-weight: 600; background: transparent;')
        layout.addWidget(self.dot)
        layout.addWidget(self.text_label)
        self.effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.effect)
        self.effect.setOpacity(0.0)
        self.anim = QPropertyAnimation(self.effect, b'opacity', self)
        self.anim.setDuration(180)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._fade_out)
        self.hide()

    def show_message(self, text, is_error=False, duration_ms=2600):
        if not text:
            return
        short = text.splitlines()[0]
        if len(short) > 64:
            short = short[:63] + '…'
        self.text_label.setText(short)
        self.dot.setStyleSheet(f'color: {"#f15e6c" if is_error else "#1ed760"}; font-size: 10px; background: transparent;')
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self.timer.stop()
        self.anim.stop()
        try:
            self.anim.finished.disconnect(self.hide)
        except (TypeError, RuntimeError):
            pass
        if Motion.enabled:
            self.anim.setStartValue(self.effect.opacity())
            self.anim.setEndValue(1.0)
            self.anim.start()
        else:
            self.effect.setOpacity(1.0)
        self.timer.start(duration_ms)

    def _fade_out(self):
        if not Motion.enabled:
            self.hide()
            return
        self.anim.stop()
        self.anim.setStartValue(self.effect.opacity())
        self.anim.setEndValue(0.0)
        self.anim.finished.connect(self.hide)
        self.anim.start()

    def reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(16, (parent.width() - self.width()) // 2)
        y = max(16, parent.height() - self.height() - 88)
        self.move(x, y)
