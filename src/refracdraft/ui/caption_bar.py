"""One-piece, client-area title bar. No independent floating windows."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QAbstractButton, QHBoxLayout, QSizePolicy, QWidget


CAPTION_HEIGHT = 34
CAPTION_BUTTON_WIDTH = 46
CAPTION_ICON_SIZE = 12
CAPTION_ICON_STROKE = 1.2


@dataclass(frozen=True)
class CaptionColors:
    background: QColor
    foreground: QColor
    hover: QColor
    selected: QColor
    focus: QColor
    close_hover: QColor
    close_pressed: QColor
    close_foreground: QColor

    @classmethod
    def from_palette(cls, palette: QPalette, *, contrast: bool = False):
        # Copy explicit values before QSS can substitute the OS palette on children.
        bg = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Window)
        fg = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText)
        selected = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        focus = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Accent)
        if contrast:
            return cls(bg, fg, selected, selected, focus, selected, selected,
                       palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.HighlightedText))
        dark = bg.lightness() < 128
        return cls(bg, fg, QColor("#2B2925" if dark else "#E5E1DD"), selected, focus,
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
        fg = colors.foreground
        bg = colors.background
        if self.kind == "close" and (self.underMouse() or self.isDown()):
            bg = colors.close_pressed if self.isDown() else colors.close_hover
            fg = colors.close_foreground
        elif self.isDown() or self.isChecked():
            bg = colors.selected
        elif self.underMouse():
            bg = colors.hover
        p.fillRect(self.rect(), bg)
        if self.hasFocus() and self._keyboard_focus:
            p.setPen(QPen(colors.focus, 1))
            p.drawRect(self.rect().adjusted(3, 3, -4, -4))
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(CAPTION_ICON_SIZE / 12, CAPTION_ICON_SIZE / 12)
        p.setPen(QPen(fg, CAPTION_ICON_STROKE, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.kind == "pin":
            # Outline in both states: selection is communicated by the background.
            p.drawPolygon(QPolygonF([QPointF(-3.5, -5.5), QPointF(3.5, -5.5),
                                    QPointF(2, -2.5), QPointF(2, 0),
                                    QPointF(5.5, 2), QPointF(-5.5, 2),
                                    QPointF(-2, 0), QPointF(-2, -2.5)]))
            p.drawLine(QPointF(0, 2), QPointF(0, 5.5))
        elif self.kind == "minimize":
            p.drawLine(QPointF(-5.5, 0), QPointF(5.5, 0))
        elif self.kind == "maximize":
            if self.window().isMaximized():
                p.drawPolyline(QPolygonF([QPointF(-2, -5.5), QPointF(5.5, -5.5),
                                          QPointF(5.5, 2), QPointF(2.5, 2)]))
                p.drawRect(QRectF(-5.5, -2.5, 8, 8))
            else:
                p.drawRect(QRectF(-5.5, -5.5, 11, 11))
        elif self.kind == "close":
            p.drawLine(QPointF(-5.5, -5.5), QPointF(5.5, 5.5))
            p.drawLine(QPointF(-5.5, 5.5), QPointF(5.5, -5.5))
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

    def set_theme(self, palette: QPalette, *, contrast: bool = False):
        self.colors = CaptionColors.from_palette(palette, contrast=contrast)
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
