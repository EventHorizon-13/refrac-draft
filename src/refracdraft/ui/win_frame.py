"""Native Win32 custom frame: DWM owns rounding, borders and shadows.

Qt retains its client-area caption layout. No window regions, masks, layered
windows or simulated corner paint are used.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtWidgets import QApplication

WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
FRAME_STYLE = WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
WM_NCCALCSIZE = 0x0083


class NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class MARGINS(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


def supported():
    return sys.platform == "win32" and QApplication.platformName() == "windows"


def configure_native_frame(window):
    """Restore real frame flags and request compositor rounding, without recreation."""
    if not supported() or window.isFullScreen():
        return False
    hwnd = int(window.winId())
    user = ctypes.WinDLL("user32", use_last_error=True)
    get_style = user.GetWindowLongW
    get_style.argtypes = (wintypes.HWND, ctypes.c_int)
    get_style.restype = ctypes.c_long
    set_style = user.SetWindowLongW
    set_style.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
    set_style.restype = ctypes.c_long
    old = get_style(hwnd, -16)
    new = old | FRAME_STYLE
    if old != new:
        ctypes.set_last_error(0)
        previous = set_style(hwnd, -16, new)
        if previous == 0 and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
    # Refresh NCCALCSIZE after setting style; preserve geometry, z-order and focus.
    frame_changed = user.SetWindowPos
    frame_changed.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT)
    frame_changed.restype = wintypes.BOOL
    if not frame_changed(hwnd, None, 0, 0, 0, 0, 0x0027):
        raise ctypes.WinError(ctypes.get_last_error())
    dwm = ctypes.WinDLL("dwmapi")
    extend = dwm.DwmExtendFrameIntoClientArea
    extend.argtypes = (wintypes.HWND, ctypes.POINTER(MARGINS))
    extend.restype = ctypes.c_long
    # One native pixel of glass is enough to retain compositor frame/shadow.
    extend(hwnd, ctypes.byref(MARGINS(1, 1, 1, 1)))
    from refracdraft.ui.win_appearance import _set_attribute
    return _set_attribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)


def native_client_result(window, message):
    """WM_NCCALCSIZE makes the native frame's caption a custom client area.

    When maximized, constrain the client to the current monitor's work area
    so the invisible resize margins do not cover controls or the taskbar.
    """
    if not supported() or window.isFullScreen():
        return None
    msg = wintypes.MSG.from_address(int(message))
    if msg.message != WM_NCCALCSIZE:
        return None
    if not msg.lParam:
        return None
    rect = (NCCALCSIZE_PARAMS.from_address(msg.lParam).rgrc[0] if msg.wParam
            else wintypes.RECT.from_address(msg.lParam))
    user = ctypes.WinDLL("user32")
    zoomed = user.IsZoomed
    zoomed.argtypes = (wintypes.HWND,)
    zoomed.restype = wintypes.BOOL
    if zoomed(msg.hWnd):
        monitor_from_rect = user.MonitorFromRect
        monitor_from_rect.argtypes = (ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
        monitor_from_rect.restype = wintypes.HANDLE
        monitor = monitor_from_rect(ctypes.byref(rect), 2)
        get_info = user.GetMonitorInfoW
        get_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(MONITORINFO))
        get_info.restype = wintypes.BOOL
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if monitor and get_info(monitor, ctypes.byref(info)):
            rect.left = max(rect.left, info.rcWork.left)
            rect.top = max(rect.top, info.rcWork.top)
            rect.right = min(rect.right, info.rcWork.right)
            rect.bottom = min(rect.bottom, info.rcWork.bottom)
    return 0
