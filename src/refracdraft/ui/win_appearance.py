"""Windows caption colors and a small owned pin button; preserve native window chrome."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, QTimer, Qt
from PySide6.QtGui import QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QToolButton
from shiboken6 import isValid


def colorref(hex_color: str) -> int:
    rgb = int(hex_color.lstrip("#"), 16)
    return ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)


def _set_attribute(hwnd: int, attribute: int, value: int) -> bool:
    fn = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
    fn.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    fn.restype = ctypes.c_long
    data = ctypes.c_uint32(value)
    return fn(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) >= 0


def apply_titlebar(hwnd: int, palette: QPalette, *, contrast: bool = False) -> None:
    dark = palette.window().color().lightness() < 128
    try:
        if not _set_attribute(hwnd, 20, int(dark)):
            _set_attribute(hwnd, 19, int(dark))
        default = 0xFFFFFFFF
        _set_attribute(hwnd, 35, default if contrast else colorref(palette.window().color().name()))
        _set_attribute(hwnd, 36, default if contrast else colorref(palette.windowText().color().name()))
    except (OSError, AttributeError):
        # Unsupported DWM attributes must not prevent application startup.
        pass


def caption_pin_rect(window) -> QRect:
    """Return a Qt logical global rect immediately left of the DWM caption controls."""
    hwnd = int(window.winId())
    user = ctypes.WinDLL("user32")
    dwm = ctypes.WinDLL("dwmapi")
    get_bounds = dwm.DwmGetWindowAttribute
    get_bounds.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    get_bounds.restype = ctypes.c_long
    bounds = wintypes.RECT()
    if get_bounds(hwnd, 5, ctypes.byref(bounds), ctypes.sizeof(bounds)) < 0:
        return QRect()
    frame = wintypes.RECT()
    client = wintypes.POINT()
    user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user.GetWindowRect.restype = wintypes.BOOL
    user.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
    user.ClientToScreen.restype = wintypes.BOOL
    if not user.GetWindowRect(hwnd, ctypes.byref(frame)) or not user.ClientToScreen(hwnd, ctypes.byref(client)):
        return QRect()
    dpi = window.devicePixelRatioF()
    h = bounds.bottom - bounds.top
    if h <= 0 or bounds.right <= bounds.left or bounds.left <= 0 or dpi <= 0:
        return QRect()
    height = round(h / dpi)
    width = round(1.25 * height)
    if not 16 <= height <= 64 or width <= 0:
        return QRect()
    x = round((frame.left + bounds.left - client.x) / dpi) - width
    y = round((frame.top + bounds.top - client.y) / dpi)
    if x < 80:
        return QRect()
    return QRect(window.mapToGlobal(QPoint(x, y)), QSize(width, height))


class CaptionPin(QToolButton):
    def __init__(self, owner, action):
        super().__init__(owner)
        self.action = action
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("窗口置顶")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.clicked.connect(action.trigger)
        action.toggled.connect(self._state_changed)
        self._state_changed(action.isChecked())

    def _state_changed(self, checked):
        self.setToolTip("取消置顶" if checked else "保持窗口置顶")
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        p.fillRect(self.rect(), palette.window())
        if self.action.isChecked() or self.underMouse():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(palette.highlight())
            p.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 4, 4)
        p.translate(self.width() / 2, self.height() / 2)
        if not self.action.isChecked():
            p.rotate(-35)
        p.setPen(QPen(palette.windowText().color(), 1.3, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(-4, -6), QPointF(4, -6), QPointF(2, -4),
                                 QPointF(2, 0), QPointF(5, 3), QPointF(-5, 3),
                                 QPointF(-2, 0), QPointF(-2, -4), QPointF(-4, -6)]))
        p.drawLine(QPointF(0, 3), QPointF(0, 8))
        p.end()


class NativeTitleBarSync(QObject):
    """Maintain DWM caption colors and position a no-activate, owner-bound pin."""
    def __init__(self, owner, action):
        super().__init__(owner)
        self.owner = owner
        self.action = action
        self.enabled = sys.platform == "win32" and QApplication.platformName() == "windows"
        self.palette = QPalette(owner.palette())
        self.contrast = False
        self.pin = CaptionPin(owner, action) if self.enabled else None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._update)
        self._caption_dirty = True

    def refresh(self, palette: QPalette, *, contrast: bool = False):
        self.palette = QPalette(palette)
        self.contrast = contrast
        if self.enabled:
            self.pin.setPalette(self.palette)
            self.pin.update()
            self._caption_dirty = True
            self._update()
            self.timer.start(0)

    def eventFilter(self, watched, event):
        if not self.enabled:
            return False
        kind = event.type()
        if isinstance(watched, (QDialog, QMainWindow)) and watched.isWindow():
            if kind in (QEvent.Type.Show, QEvent.Type.WinIdChange):
                self._caption_dirty = True
                self.timer.start(0)
            elif kind == QEvent.Type.Hide:
                if watched is self.owner:
                    self.pin.hide()
                self.timer.start(0)
            elif kind in (QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
                self._caption_dirty = True
                self.timer.start(0)
        if watched is self.owner and kind in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange,
                QEvent.Type.DevicePixelRatioChange):
            self.timer.start(0)
        if kind == QEvent.Type.ApplicationStateChange:
            self.timer.start(0)
        return False

    def _update(self):
        if not self.enabled or not isValid(self.owner) or not isValid(self.pin):
            return
        if self._caption_dirty:
            self._caption_dirty = False
            for widget in QApplication.topLevelWidgets():
                if isinstance(widget, (QDialog, QMainWindow)) and widget.isVisible() and widget.windowHandle():
                    apply_titlebar(int(widget.winId()), self.palette, contrast=self.contrast)
        if not self.owner.isVisible() or self.owner.isMinimized() or self.owner.isFullScreen():
            self.pin.hide()
            return
        try:
            rect = QRect() if self.contrast else caption_pin_rect(self.owner)
        except (OSError, AttributeError, ValueError):
            rect = QRect()
        # Keep the existing QAction and keyboard/toolbar fallback for unsupported frames.
        self.action.setVisible(not rect.isValid())
        if (not rect.isValid() or not self.owner.isActiveWindow()
                or QApplication.activeModalWidget() is not None):
            self.pin.hide()
            return
        self.pin.setGeometry(rect)
        if not self.pin.isVisible():
            self.pin.show()
        self.pin.update()
