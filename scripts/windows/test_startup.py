"""Drive the normal packaged Windows entry, not --smoke-test or a source-run Qt window."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
import time

from PIL import ImageGrab

def main(exe):
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
    u.FindWindowW.restype = wt.HWND
    u.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
    u.IsWindowVisible.argtypes = (wt.HWND,)
    u.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    u.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    u.SetProcessDPIAware()
    name = "RefracDraft.Startup"
    # CI owns a clean desktop. Never select or stop an existing user instance.
    if u.FindWindowW(name, None):
        raise RuntimeError("已有启动页；请在隔离环境运行")
    import tomllib
    version = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    title = f"模块加工图生成器 · v{version}"
    if u.FindWindowW(None, title):
        raise RuntimeError("已有主窗口；请在隔离环境运行")
    exe = Path(exe).resolve()
    started = time.perf_counter()
    launcher = subprocess.Popen([str(exe)], cwd=exe.parent)
    first = main_hwnd = bounds = None
    elapsed = None
    try:
        while time.perf_counter() - started < 75:
            card = u.FindWindowW(name, None)
            if card and u.IsWindowVisible(card):
                pid = wt.DWORD()
                u.GetWindowThreadProcessId(card, ctypes.byref(pid))
                assert pid.value == launcher.pid, "出现第二个启动页"
                rect = wt.RECT()
                assert u.GetWindowRect(card, ctypes.byref(rect))
                coords = (rect.left, rect.top, rect.right, rect.bottom)
                if first is None:
                    first, bounds = card, coords
                    elapsed = (time.perf_counter() - started) * 1000
                    frame = ImageGrab.grab(window=card).convert("RGB")
                    assert frame.getextrema()[0][1] - frame.getextrema()[0][0] > 50, "启动页空白"
                    frame.save("startup-first-frame.png")
                assert first == card and bounds == coords, "启动页窗口被替换或尺寸发生变化"
            main_hwnd = u.FindWindowW(None, title)
            if main_hwnd and u.IsWindowVisible(main_hwnd) and not card:
                break
            if launcher.poll() is not None and not first:
                raise RuntimeError("未捕获原生启动页")
            time.sleep(.01)
        else:
            raise RuntimeError("启动页未正常交接给主窗口")
        assert first and launcher.wait(5) == 0
        print(f"Packaged entry: first native splash {elapsed:.0f} ms; stable bounds={bounds}; main window {1000*(time.perf_counter()-started):.0f} ms")
    finally:
        if main_hwnd:
            u.PostMessageW(main_hwnd, 0x0010, 0, 0)
        if launcher.poll() is None:
            subprocess.run(["taskkill", "/PID", str(launcher.pid), "/T", "/F"], check=False)

if __name__ == "__main__":
    main(sys.argv[1])
