"""Change Windows Z-order without hiding or recreating the Qt window."""
from __future__ import annotations

import ctypes
from ctypes import wintypes


def set_topmost(hwnd: int, enabled: bool) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.SetWindowPos
    function.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, ctypes.c_int, wintypes.UINT)
    function.restype = wintypes.BOOL
    # HWND_TOPMOST / HWND_NOTOPMOST; preserve geometry and activation.
    if not function(hwnd, -1 if enabled else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010):
        raise ctypes.WinError(ctypes.get_last_error())
