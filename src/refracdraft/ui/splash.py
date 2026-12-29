"""Use one startup surface: the native launcher when frozen, a Qt card in source."""

from __future__ import annotations

import os
import sys

_FIRST_PHASE, _LAST_PHASE = 1, 5
_SPLASH_MESSAGE = 0x8000 + 0x164  # WM_APP + private startup message


class _NoCard:
    def phase(self, value: int) -> None:
        pass

    def __call__(self) -> None:
        pass


class _FrozenCard:
    """Report actual bootstrap milestones to the launcher's existing HWND."""

    def __init__(self, kernel, handle, post, hwnd):
        self._kernel = kernel
        self._handle = handle
        self._post = post
        self._hwnd = hwnd
        self._phase = 0

    def phase(self, value: int) -> None:
        if (self._hwnd and self._post and _FIRST_PHASE <= value <= _LAST_PHASE
                and value > self._phase):
            self._phase = value
            self._post(self._hwnd, _SPLASH_MESSAGE, value, 0)

    def __call__(self) -> None:
        self._hwnd = None  # No more progress updates once the card is dismissed.
        handle, self._handle = self._handle, None
        if handle:
            try:
                self._kernel.SetEvent(handle)
            finally:
                self._kernel.CloseHandle(handle)


def _frozen_card(event, hwnd_text):
    if sys.platform != "win32" or not event:
        return _NoCard()
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel.SetEvent.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenEventW(2, False, event)  # EVENT_MODIFY_STATE
    post = None
    hwnd = None
    try:
        hwnd = int(hwnd_text or "0", 10)
        if not 0 < hwnd < 1 << (ctypes.sizeof(wintypes.HWND) * 8):
            hwnd = None
        if hwnd:
            user = ctypes.WinDLL("user32", use_last_error=True)
            post = user.PostMessageW
            post.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            post.restype = wintypes.BOOL
    except (ValueError, TypeError, OSError, AttributeError):
        # Older launchers lack the HWND, but the ready event still closes them.
        hwnd = None
    return _FrozenCard(kernel, handle, post, hwnd)


def _source_card(app):
    from time import monotonic

    from PySide6.QtCore import QEventLoop, QPoint, QRectF, QSettings, QTimer, Qt
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QSplashScreen

    from refracdraft.resources import resource_path

    mode = QSettings("EventHorizon", "RefracDraft Standard").value("appearance/mode", "system")
    if mode not in ("light", "dark"):
        mode = "dark" if app.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"

    def load_art(path):
        pix = QPixmap(str(resource_path("assets/" + path)))
        if not pix.isNull():
            pix.setDevicePixelRatio(2)
        return pix

    base = load_art(f"splash-{mode}.png")
    if base.isNull():
        return _NoCard()

    class SourceCard(QSplashScreen):
        def __init__(self):
            super().__init__(base)
            self._phase = 0
            self._closed = False
            self._started_at = monotonic()
            self._strips = [load_art(f"splash-phase-{mode}-{n}.png")
                            for n in range(_FIRST_PHASE, _LAST_PHASE + 1)]
            self._accent = QColor("#81bdff" if mode == "dark" else "#266aa6")
            self._timer = QTimer(self)
            self._timer.setInterval(16)
            self._timer.timeout.connect(self.update)
            self._timer.start()

        def drawContents(self, painter):  # Qt paints the unchanged base first.
            # A continuously traversing, clipped strip: no percentage is
            # implied while the runtime startup time is still unknown.
            progress_left, progress_width = 28, 424
            bar_width = 80
            cycle = ((monotonic() - self._started_at + 0.095) % 1.2) / 1.2
            x = progress_left - bar_width + (progress_width + bar_width) * cycle
            painter.save()
            painter.setClipRect(QRectF(progress_left, 163, progress_width, 3))
            painter.fillRect(QRectF(x, 163, bar_width, 2), self._accent)
            painter.restore()
            if _FIRST_PHASE <= self._phase <= _LAST_PHASE:
                strip = self._strips[self._phase - _FIRST_PHASE]
                if not strip.isNull():
                    painter.drawPixmap(QPoint(42, 176), strip)

        def phase(self, value: int) -> None:
            if (not self._closed and _FIRST_PHASE <= value <= _LAST_PHASE
                    and value > self._phase):
                self._phase = value
                # Source startup work occurs synchronously on the UI thread;
                # paint each reported milestone without handling input.
                self.repaint()
                if not self._closed:
                    app.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

        def __call__(self) -> None:
            if self._closed:
                return
            self._closed = True
            self._timer.stop()
            self.close()

    card = SourceCard()
    card.show()
    card.repaint()
    return card


def startup_card(app):
    event = os.environ.pop("REFRACDRAFT_READY_EVENT", None)
    hwnd = os.environ.pop("REFRACDRAFT_SPLASH_HWND", None)
    if getattr(sys, "frozen", False):
        # The native launcher owns the visible card; never create a Qt duplicate.
        return _frozen_card(event, hwnd)
    return _source_card(app)
