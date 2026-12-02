"""Synchronize native dialog captions with the application palette."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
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



class NativeTitleBarSync(QObject):
    """Only native dialogs need DWM caption colors. No overlay windows."""
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.enabled = sys.platform == "win32" and QApplication.platformName() == "windows"
        self.palette = QPalette(owner.palette())
        self.contrast = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._update)

    def refresh(self, palette: QPalette, *, contrast: bool = False):
        self.palette = QPalette(palette)
        self.contrast = contrast
        if self.enabled:
            self._update()
            self.timer.start(0)

    def eventFilter(self, watched, event):
        if self.enabled and isinstance(watched, (QDialog, QMainWindow)) and watched.isWindow():
            if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange, QEvent.Type.WindowActivate):
                self.timer.start(0)
        return False

    def _update(self):
        if not self.enabled or not isValid(self.owner):
            return
        for widget in QApplication.topLevelWidgets():
            if (widget is self.owner and getattr(self.owner, "caption_bar", None) is not None):
                continue
            if isinstance(widget, (QDialog, QMainWindow)) and widget.isVisible() and widget.windowHandle():
                apply_titlebar(int(widget.winId()), self.palette, contrast=self.contrast)
