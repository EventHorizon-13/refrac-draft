"""One-piece, client-area title bar. No independent floating windows."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QAbstractButton, QHBoxLayout, QSizePolicy, QWidget


# Measured from the supplied WeChat reference (96-DPI logical coordinates).
CAPTION_HEIGHT = 32
CAPTION_BUTTON_WIDTH = 44
CAPTION_ICON_SIZE = 10
CAPTION_ICON_STROKE = 1.0
PIN_TILE_INSET = 4
PIN_TILE_RADIUS = 6
PIN_TINT_LIGHT = 0.08
PIN_TINT_DARK = 0.10
CAPTION_GLYPH_BOUNDS = {
    "pin": (9, 12),
    "minimize": (10, 1),
    "maximize": (10, 10),
    "close": (10, 10),
}


@dataclass(frozen=True)
class CaptionColors:
    background: QColor
    foreground: QColor
    icon: QColor
    hover: QColor
    selected: QColor
    focus: QColor
    pin_active: QColor
    pin_ink: QColor
    pin_tile: QColor
    close_hover: QColor
    close_pressed: QColor
    close_foreground: QColor

    @classmethod
    def from_palette(cls, palette: QPalette, *, contrast: bool = False, accent=None):
        # Copy explicit values before QSS can substitute the OS palette on children.
        bg = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window)
        fg = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText)
        selected = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        focus = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Accent)
        if contrast:
            highlighted_ink = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.HighlightedText)
            return cls(bg, fg, fg, selected, selected, focus, selected, highlighted_ink,
                       selected, selected, selected, highlighted_ink)
        dark = bg.lightness() < 128
        fluent = bg.name().lower() in ("#202020", "#f3f3f3")
        icon = QColor("#c4c4c4" if dark else "#505050") if fluent else QColor("#A8A49E" if dark else "#5B5853")
        hover = QColor("#3d3d3d" if dark else "#eaeaea") if fluent else palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.AlternateBase)
        from refracdraft.ui.fluent import readable_color, _mix
        requested = QColor(accent).name() if accent is not None else focus.name()
        # Tint the titlebar background, not the glyph. The rounded tile is
        # intentionally quiet; the theme-colored pin remains the visual cue.
        pin_tile = QColor(_mix(bg.name(), requested, PIN_TINT_DARK if dark else PIN_TINT_LIGHT))
        pin_active = QColor(readable_color(requested,
                                           (bg.name(), pin_tile.name()), 4.5, fg.name()))
        pin_ink = pin_active
        return cls(bg, fg, icon, hover, selected, focus, pin_active, pin_ink, pin_tile,
                   QColor("#BA3B2C"), QColor("#9E2D21"), QColor("#F9F5EE"))


class CaptionButton(QAbstractButton):
    def __init__(self, kind, parent):
        super().__init__(parent)
        self.kind = kind
        self.setObjectName("caption_" + kind)
        self.setFixedSize(CAPTION_BUTTON_WIDTH, CAPTION_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._keyboard_focus = False
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName({"pin": "窗口置顶", "minimize": "最小化",
                                "maximize": "最大化", "close": "关闭"}[kind])
        self.setToolTip(self.accessibleName())
        if kind == "pin":
            self.setCheckable(True)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        self._keyboard_focus = False
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.parentWidget().colors
        fg = colors.icon
        bg = colors.background
        if self.kind == "close" and (self.underMouse() or self.isDown()):
            bg = colors.close_pressed if self.isDown() else colors.close_hover
            fg = colors.close_foreground
        elif self.kind == "pin":
            if self.isChecked():
                fg = colors.pin_ink
            elif self.isDown() or self.underMouse():
                fg = colors.foreground
        elif self.isDown() or self.isChecked():
            bg = colors.selected
            fg = colors.foreground
        elif self.underMouse():
            bg = colors.hover
            fg = colors.foreground
        p.fillRect(self.rect(), bg)
        if self.kind == "pin":
            tile = QRectF(self.rect()).adjusted(PIN_TILE_INSET, PIN_TILE_INSET,
                                                -PIN_TILE_INSET, -PIN_TILE_INSET)
            if self.isChecked() or self.underMouse() or self.isDown():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(colors.pin_tile if self.isChecked() else colors.hover)
                p.drawRoundedRect(tile, PIN_TILE_RADIUS, PIN_TILE_RADIUS)
            if self.hasFocus() and self._keyboard_focus:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(colors.pin_ink if self.isChecked() else colors.focus, 1))
                p.drawRoundedRect(tile.adjusted(1.5, 1.5, -1.5, -1.5),
                                  PIN_TILE_RADIUS - 1.5, PIN_TILE_RADIUS - 1.5)
        elif self.hasFocus() and self._keyboard_focus:
            p.setPen(QPen(colors.focus, 1))
            p.drawRect(self.rect().adjusted(3, 3, -4, -4))
        # Align strokes to the pixel grid at 100%; Qt scales these logical
        # coordinates for other DPIs. All four icons share one center.
        p.translate(self.width() / 2 + 0.5, self.height() / 2 - 0.5)
        p.setPen(QPen(fg, CAPTION_ICON_STROKE, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.kind == "pin":
            # Reference pin: horizontal cap, narrow stem, flared lower lip,
            # and a straight short needle. No fill or rotation.
            p.drawLine(QPointF(-3, -5), QPointF(3, -5))
            p.drawPolyline(QPolygonF([
                QPointF(-2, -5), QPointF(-1.5, -2.5),
                QPointF(-2.5, -0.5), QPointF(-4, 2),
                QPointF(4, 2), QPointF(2.5, -0.5),
                QPointF(1.5, -2.5), QPointF(2, -5),
            ]))
            p.drawLine(QPointF(0, 2), QPointF(0, 6))
        elif self.kind == "minimize":
            p.drawLine(QPointF(-5, 0), QPointF(5, 0))
        elif self.kind == "maximize":
            if self.window().isMaximized():
                p.drawPolyline(QPolygonF([QPointF(-2, -4.5), QPointF(4.5, -4.5),
                                          QPointF(4.5, 2), QPointF(2, 2)]))
                p.drawRect(QRectF(-4.5, -2, 6.5, 6.5))
            else:
                p.drawRect(QRectF(-4.5, -4.5, 9, 9))
        elif self.kind == "close":
            p.drawLine(QPointF(-4.5, -4.5), QPointF(4.5, 4.5))
            p.drawLine(QPointF(-4.5, 4.5), QPointF(4.5, -4.5))
        p.end()


class CaptionTitle(QWidget):
    def __init__(self, owner, parent):
        super().__init__(parent)
        self.owner = owner
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        colors = self.parentWidget().colors
        p.fillRect(self.rect(), colors.background)
        icon = self.owner.windowIcon()
        icon.paint(p, 10, (self.height() - 16) // 2, 16, 16)
        p.setPen(colors.foreground)
        rect = self.rect().adjusted(33, 0, -6, 0)
        text = self.fontMetrics().elidedText(self.owner.windowTitle(), Qt.TextElideMode.ElideRight,
                                             max(0, rect.width()))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        p.end()


class CaptionBar(QWidget):
    def __init__(self, owner, pin_action):
        super().__init__(owner)
        self.owner = owner
        self.pin_action = pin_action
        self.setObjectName("customCaptionBar")
        self.setFixedHeight(CAPTION_HEIGHT)
        self.colors = CaptionColors.from_palette(owner.palette())
        self.setAutoFillBackground(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.title = CaptionTitle(owner, self)
        layout.addWidget(self.title, 1)
        self.buttons = {}
        for name in ("pin", "minimize", "maximize", "close"):
            button = CaptionButton(name, self)
            self.buttons[name] = button
            layout.addWidget(button)
        self.buttons["pin"].clicked.connect(self._toggle_pin)
        self.buttons["minimize"].clicked.connect(lambda: owner.showMinimized())
        self.buttons["maximize"].clicked.connect(self.toggle_maximized)
        self.buttons["close"].clicked.connect(lambda: owner.close())
        pin_action.toggled.connect(self.sync_pin)
        owner.windowTitleChanged.connect(self.title.update)
        owner.windowIconChanged.connect(self.title.update)
        self.sync_pin(pin_action.isChecked())
        self.press_pos = None

    def set_theme(self, palette: QPalette, *, contrast: bool = False, accent=None):
        self.colors = CaptionColors.from_palette(palette, contrast=contrast, accent=accent)
        self.update()
        self.title.update()
        for button in self.buttons.values():
            button.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), self.colors.background)
        p.end()

    def _toggle_pin(self, _checked=False):
        self.pin_action.trigger()
        self.sync_pin(self.pin_action.isChecked())

    def sync_pin(self, checked):
        button = self.buttons["pin"]
        button.setChecked(checked)
        button.setToolTip("取消置顶" if checked else "保持窗口置顶")
        button.update()

    def sync_window_state(self):
        button = self.buttons["maximize"]
        label = "还原" if self.owner.isMaximized() else "最大化"
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.update()

    def toggle_maximized(self):
        if self.owner.isMaximized():
            self.owner.showNormal()
        else:
            self.owner.showMaximized()
        self.sync_window_state()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press_pos = event.globalPosition().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.press_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.globalPosition().toPoint() - self.press_pos).manhattanLength() >= QApplication.startDragDistance():
                handle = self.owner.windowHandle()
                if handle is not None:
                    handle.startSystemMove()
                self.press_pos = None
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.press_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press_pos = None
            self.toggle_maximized()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


def resize_hit_test(x, y, width, height, margin):
    """Win32 resize hit codes; corners take precedence over straight edges."""
    left, right = x < margin, x >= width - margin
    top, bottom = y < margin, y >= height - margin
    if top and left:
        return 13
    if top and right:
        return 14
    if bottom and left:
        return 16
    if bottom and right:
        return 17
    if left:
        return 10
    if right:
        return 11
    if top:
        return 12
    if bottom:
        return 15
    return 0


def native_resize_result(window, message):
    """Handle only non-client edge resize; all caption buttons stay Qt children."""
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return None
    msg = wintypes.MSG.from_address(int(message))
    if msg.message != 0x0084 or window.isMaximized() or window.isFullScreen():
        return None
    point = wintypes.POINT(ctypes.c_short(msg.lParam & 0xFFFF).value,
                           ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value)
    user = ctypes.WinDLL("user32")
    screen_to_client = user.ScreenToClient
    screen_to_client.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
    screen_to_client.restype = wintypes.BOOL
    if not screen_to_client(msg.hWnd, ctypes.byref(point)):
        return None
    dpr = window.devicePixelRatioF()
    return resize_hit_test(point.x / dpr, point.y / dpr, window.width(), window.height(), 5) or None
