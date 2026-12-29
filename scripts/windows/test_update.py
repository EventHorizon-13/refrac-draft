"""Real portable 0.8.27 -> candidate update: failure, retry, crash, recovery."""
from __future__ import annotations
import ctypes
from ctypes import wintypes as wt
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from zipfile import ZipFile
from PIL import ImageGrab

BASE = "https://github.com/EventHorizon-13/refrac-draft/releases/download/standard-v0.8.27/RefracDraft-Standard-Windows-x64-portable-v0.8.27.zip"
BASE_SHA = "8961f1eb7b059dd10e1408ae021e7466656f7d2d5f9e03a8f674ac10a237e9a4"
EXE = "RefracDraft-Standard.exe"
TITLE = "模块加工图生成器 · 软件更新"
OLD = "模块加工图生成器 · v0.8.27"
VERSION = Path("_internal/assets/build-version.txt")
u = ctypes.WinDLL("user32", use_last_error=True)
k = ctypes.WinDLL("kernel32", use_last_error=True)
u.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
u.FindWindowW.restype = wt.HWND
u.IsWindowVisible.argtypes = (wt.HWND,)
u.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
u.GetClientRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
u.ClientToScreen.argtypes = (wt.HWND, ctypes.POINTER(wt.POINT))
u.SetForegroundWindow.argtypes = (wt.HWND,)
u.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
u.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
k.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
k.CreateFileW.restype = wt.HANDLE
k.CloseHandle.argtypes = (wt.HANDLE,)
k.CreateEventW.argtypes=(wt.LPVOID,wt.BOOL,wt.BOOL,wt.LPCWSTR)
k.CreateEventW.restype=wt.HANDLE
k.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
k.OpenProcess.restype = wt.HANDLE
k.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
k.WaitForSingleObject.restype = wt.DWORD
u.SetProcessDPIAware()


def wait_for(predicate, label, timeout=120):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except (OSError, PermissionError):
            pass
        time.sleep(.05)
    raise RuntimeError(f"Timed out: {label}")


def window(title):
    hwnd = u.FindWindowW(None, title)
    return hwnd if hwnd and u.IsWindowVisible(hwnd) else None


def pid(hwnd):
    p = wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


def close(hwnd):
    if hwnd:
        u.PostMessageW(hwnd, 0x0010, 0, 0)


def click_action(hwnd):
    # Right-aligned primary action in InstallerDialog, robust to actual DPI.
    rect = wt.RECT()
    assert u.GetClientRect(hwnd, ctypes.byref(rect))
    p = wt.POINT(rect.right-75, rect.bottom-38)
    assert u.ClientToScreen(hwnd, ctypes.byref(p))
    u.SetForegroundWindow(hwnd)
    u.SetCursorPos(p.x, p.y)
    u.mouse_event(2,0,0,0,0)
    u.mouse_event(4,0,0,0,0)


def shot(hwnd, name):
    im = ImageGrab.grab(window=hwnd).convert("RGB")
    assert im.getextrema()[0][1] - im.getextrema()[0][0] > 50
    im.save(f"updater-{name}.png")


def spawn(exe, *args):
    return subprocess.Popen([str(exe), *map(str,args)], cwd=str(exe.parent))


def sha(p):
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest()


def test(candidate, home, stage):
    archive = home / "baseline.zip"
    print("Downloading published baseline", flush=True)
    urllib.request.urlretrieve(BASE, archive)
    assert sha(archive) == BASE_SHA
    with ZipFile(archive) as z:
        z.extractall(home)
    target = home/"RefracDraft-Standard"
    shutil.copytree(candidate, stage)
    for lock in (".refracdraft-running.lock", ".refracdraft-install.lock"):
        (stage / lock).unlink(missing_ok=True)
    new = (candidate / VERSION).read_text().strip()
    newtitle = f"模块加工图生成器 · v{new}"
    marker = target / ".refracdraft-update/active"
    old_hash = sha(target/EXE)
    new_hash = sha(stage/EXE)
    assert old_hash != new_hash and (target/VERSION).read_text().strip() == "0.8.27"
    rules = target / "rules.toml"
    rules.write_bytes(rules.read_bytes() + b"\n# CI-preserve-rule\n")
    original_rules = rules.read_bytes()
    font = target / "fonts/CI-keep.txt"
    font.parent.mkdir(exist_ok=True)
    font.write_text("user font")
    custom = target / "custom-project.json"; custom.write_text('{"owned":"user"}')
    old_launcher = spawn(target / EXE)
    oldwin = wait_for(lambda: window(OLD), "old main window")
    oldpid = pid(oldwin)
    # Hold an actual file lock on the old version file, not a test-only switch.
    locked = k.CreateFileW(str(target/VERSION), 0x80000000, 0, None, 3, 0x80, None)
    assert locked not in (None, ctypes.c_void_p(-1).value)
    try:
        # 0.8.27's handoff requires the installer to own its gate before the
        # old application closes. Test the real optional event argument.
        ready_name=f"Local\\RefracDraft.CI.InstallReady.{os.getpid()}"
        ready=k.CreateEventW(None,True,False,ready_name)
        assert ready
        try:
            spawn(stage/EXE, "--apply-update", oldpid, target, stage, ready_name)
            install = wait_for(lambda: window(TITLE), "independent installer")
            assert k.WaitForSingleObject(ready,20000)==0,"installer did not confirm gate handoff"
        finally:
            k.CloseHandle(ready)
        shot(install,"waiting")
        assert window(OLD), "Installer didn't coexist with the old main window"
        close(oldwin)
        wait_for(lambda: not window(OLD), "old window exit")
        # Need a real attempt and rollback; the locked file must remain old.
        wait_for(lambda: marker.exists(), "transaction marker")
        wait_for(lambda: not marker.exists() and sha(target/EXE)==old_hash,
                 "rolled back after locked-file failure", timeout=180)
        time.sleep(.8)
        assert window(TITLE), "failure/retry dialog disappeared"
        shot(install,"failure")
        assert rules.read_bytes()==original_rules and custom.is_file() and font.is_file()
        print("Locked-file update failed safely; old executable restored", flush=True)
    finally:
        k.CloseHandle(locked)
    assert (target/VERSION).read_text().strip()=="0.8.27"
    # Retry via the actual GUI. While the native launcher is updated, another
    # double-click must not start an incomplete 0.8.27.
    click_action(install)
    wait_for(lambda: marker.exists() and sha(target/EXE)==new_hash,
             "retry installs guarded launcher", timeout=180)
    dup = spawn(target/EXE)
    time.sleep(.25)
    assert not window(newtitle), "concurrent launch bypassed installer guard"
    prompt = window("RefracDraft Standard")
    if prompt:
        close(prompt)
    assert not window(newtitle)
    shot(install,"installing")
    # Kill the installer process for real mid-transaction. Windows releases
    # file locks on process death, but the durable marker and backup remain.
    installer_pid = pid(install)
    subprocess.run(["taskkill","/PID",str(installer_pid),"/F"],check=True,capture_output=True)
    wait_for(lambda: not window(TITLE), "killed install window")
    assert marker.exists(), "crash injection was too late"
    try:
        dup.wait(5)
    except subprocess.TimeoutExpired:
        dup.terminate(); dup.wait(5)
    print("Forced process termination while replacing files; native guard retained",flush=True)
    spawn(target/EXE)
    resumed = wait_for(lambda: window(TITLE), "native stale transaction recovery")
    assert not window(newtitle), "mixed version launched instead of recovery"
    wait_for(lambda: not marker.exists() and (target/VERSION).read_text().strip()==new,
             "recovery and verification complete", timeout=240)
    time.sleep(.8)
    assert window(TITLE)
    shot(resumed,"complete")
    assert rules.read_bytes()==original_rules and custom.read_text()=='{"owned":"user"}'
    assert font.read_text()=="user font"
    click_action(resumed)
    latest = wait_for(lambda: window(newtitle), "finished update opens correct version")
    assert not window(TITLE)
    # Test the actual inherited engine/run lock after the native splash exits.
    blocked = k.CreateFileW(str(target/".refracdraft-running.lock"),0xC0000000,0,None,4,0x80,None)
    assert blocked in (None,ctypes.c_void_p(-1).value), "running engine did not retain native lock"
    # Window destruction precedes actual process exit and lock release; do not
    # delete a live portable installation in the CI harness.
    wait_for(lambda: not (target / ".refracdraft-update").exists(), "completed recovery cleanup")
    process = k.OpenProcess(0x100000, False, pid(latest))
    assert process
    try:
        close(latest)
        assert k.WaitForSingleObject(process, 30_000) == 0
    finally:
        k.CloseHandle(process)
    print("Recovered, verified, opened new version; retained rules/fonts/project and running lock",flush=True)


if __name__ == "__main__":
    candidate=Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="RefracDraft-CI-") as h:
        # Legacy updater insists its staged package lives in Windows TEMP.
        root=Path(tempfile.mkdtemp(prefix="RefracDraft-Update-"))
        try:
            test(candidate,Path(h),root/"package")
        finally:
            for title in (TITLE, OLD, "模块加工图生成器 · v0.8.28", "RefracDraft Standard"):
                handle=window(title)
                if handle:
                    close(handle)
            shutil.rmtree(root,ignore_errors=True)
