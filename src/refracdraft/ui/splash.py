"""Dismiss the native launcher's *existing* splash; never open another in a bundle."""
from __future__ import annotations

import os
import sys


def startup_card(app):
    event = os.environ.pop("REFRACDRAFT_READY_EVENT", None)
    if getattr(sys, "frozen", False):
        if sys.platform != "win32" or not event:
            return lambda: None
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.OpenEventW.restype = wintypes.HANDLE
        kernel.SetEvent.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenEventW(2, False, event)  # EVENT_MODIFY_STATE
        def dismiss():
            nonlocal handle
            if handle:
                kernel.SetEvent(handle)
                kernel.CloseHandle(handle)
                handle = None
        return dismiss
    # Source launches have no Win32 bootstrap. Display the same pre-rendered artwork once.
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QSplashScreen
    from refracdraft.resources import resource_path
    mode = QSettings("EventHorizon", "RefracDraft Standard").value("appearance/mode", "system")
    if mode not in ("light", "dark"):
        mode = "dark" if app.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
    pix = QPixmap(str(resource_path(f"assets/splash-{mode}.png")))
    if pix.isNull():
        return lambda: None
    pix.setDevicePixelRatio(2)
    card = QSplashScreen(pix)
    card.show(); card.repaint()
    return card.close
