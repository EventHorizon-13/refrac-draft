"""Exercise the actual packaged entry in both themes, including a paused engine."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from pathlib import Path
import subprocess
import sys
import time
import winreg
from PIL import Image, ImageChops, ImageDraw, ImageGrab

u = ctypes.WinDLL("user32", use_last_error=True)
k = ctypes.WinDLL("kernel32", use_last_error=True)
nt = ctypes.WinDLL("ntdll")
u.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
u.FindWindowW.restype = wt.HWND
u.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
u.IsWindowVisible.argtypes = (wt.HWND,)
u.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
u.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
k.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
k.OpenProcess.restype = wt.HANDLE
k.CloseHandle.argtypes = (wt.HANDLE,)
k.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
k.WaitForSingleObject.restype = wt.DWORD
k.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
k.CreateToolhelp32Snapshot.restype = wt.HANDLE
nt.NtSuspendProcess.argtypes = (wt.HANDLE,)
nt.NtResumeProcess.argtypes = (wt.HANDLE,)

NAME = "RefracDraft.Startup"
KEY = r"Software\EventHorizon\RefracDraft Standard\appearance"


class ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize",wt.DWORD),("cntUsage",wt.DWORD),("th32ProcessID",wt.DWORD),
                ("th32DefaultHeapID",ctypes.c_size_t),("th32ModuleID",wt.DWORD),("cntThreads",wt.DWORD),
                ("th32ParentProcessID",wt.DWORD),("pcPriClassBase",wt.LONG),("dwFlags",wt.DWORD),
                ("szExeFile",wt.WCHAR*260)]


k.Process32FirstW.argtypes = (wt.HANDLE,ctypes.POINTER(ProcessEntry))
k.Process32NextW.argtypes = (wt.HANDLE,ctypes.POINTER(ProcessEntry))


def engine_handle(launcher):
    """Suspend only the actual engine child of this isolated test launcher."""
    snap=k.CreateToolhelp32Snapshot(2,0)
    if snap==ctypes.c_void_p(-1).value:
        return None
    try:
        entry=ProcessEntry()
        entry.dwSize=ctypes.sizeof(entry)
        ok=k.Process32FirstW(snap,ctypes.byref(entry))
        while ok:
            if (entry.th32ParentProcessID==launcher.pid
                    and entry.szExeFile.casefold()=="refracdraft-engine.exe"):
                return k.OpenProcess(0x00100000|0x0800,False,entry.th32ProcessID)
            ok=k.Process32NextW(snap,ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)


def rgb_center(frame, mode):
    """Measure high-confidence accent pixels along the physical track."""
    target=(129,189,255) if mode=="dark" else (38,106,166)
    w,h=frame.size
    sx,sy=w/480,h/208
    xs=[]
    for y in range(round(161*sy),round(167*sy)):
        for x in range(round(28*sx),round(452*sx)):
            p=frame.getpixel((x,y))
            if all(abs(a-b)<24 for a,b in zip(p,target)):
                xs.append(x/sx)
    return sum(xs)/len(xs) if xs else None


def status_crop(frame):
    w,h=frame.size
    return frame.crop(tuple(round(a*b) for a,b in zip((42,176,372,201),
                                                      (w/480,h/208,w/480,h/208))))


def show_progress(frames, mode):
    # Real screenshots, not synthetic UI mockups. Pick four visibly distinct
    # track positions, placed together to document movement on the same card.
    selected=[]
    for t,frame,c in frames:
        if c is not None and all(abs(c-p[2])>45 for p in selected):
            selected.append((t,frame,c))
        if len(selected)==4:
            break
    assert len(selected)>=3, f"进度轨道未实际移动：{[p[2] for p in selected]}"
    w,h=selected[0][1].size
    sheet=Image.new("RGB",(w*2,(h+20)*2),"#e2e8f0")
    draw=ImageDraw.Draw(sheet)
    for index,(t,frame,c) in enumerate(selected):
        x=(index%2)*w;y=(index//2)*(h+20)
        sheet.paste(frame,(x,y))
        draw.text((x+7,y+h+1),f"{t:.2f}s  marker x={c:.0f}",fill="#253244")
    sheet.save(f"startup-progress-{mode}.png")
    if mode=="dark":
        images=[p[1] for p in frames]
        images[0].save("startup-progress-dark.gif",save_all=True,append_images=images[1:],duration=90,loop=0)


def main(exe,mode,paused):
    import tomllib
    version=tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    title=f"模块加工图生成器 · v{version}"
    if u.FindWindowW(NAME,None) or u.FindWindowW(None,title):
        raise RuntimeError("已有同款窗口；请在隔离环境运行")
    exe=Path(exe).resolve()
    started=time.perf_counter()
    launcher=subprocess.Popen([str(exe)],cwd=exe.parent)
    first=main_hwnd=bounds=None
    elapsed=None
    frames=[]
    suspended=None
    resumed=False
    resume_at=0
    try:
        while time.perf_counter()-started<75:
            now=time.perf_counter()
            card=u.FindWindowW(NAME,None)
            if card and u.IsWindowVisible(card):
                pid=wt.DWORD()
                u.GetWindowThreadProcessId(card,ctypes.byref(pid))
                assert pid.value==launcher.pid, "出现第二个启动页"
                rect=wt.RECT()
                assert u.GetWindowRect(card,ctypes.byref(rect))
                coords=(rect.left,rect.top,rect.right,rect.bottom)
                if first is None:
                    first,bounds=card,coords
                    elapsed=(now-started)*1000
                if paused and not resumed and not suspended:
                    handle=engine_handle(launcher)
                    if handle:
                        assert nt.NtSuspendProcess(handle)==0,"暂停测试的引擎失败"
                        suspended=handle
                        resume_at=now+1.4
                if suspended and now>=resume_at:
                    assert nt.NtResumeProcess(suspended)==0
                    k.CloseHandle(suspended)
                    suspended=None
                    resumed=True
                if not frames or now-started-frames[-1][0]>.07:
                    try:
                        # Read pixels from the actual desktop, not WM_PRINTCLIENT:
                        # a capture-triggered repaint must not hide a broken timer.
                        frame=ImageGrab.grab(bbox=coords, all_screens=True).convert("RGB")
                    except OSError:
                        if u.FindWindowW(NAME,None)!=card:
                            continue
                        raise
                    w,h=frame.size
                    bg=frame.getpixel((round(w*.95),round(h*.78)))
                    if u.FindWindowW(NAME,None)!=card or u.FindWindowW(None,title):
                        continue  # The main window may have covered the card during capture.
                    expected=(25,35,48) if mode=="dark" else (245,248,252)
                    # Windows can return the previous desktop for the first few
                    # compositor frames even after the new HWND is visible.
                    # Wait for the actual themed pixels, then require every
                    # captured frame to stay consistent.
                    if not all(abs(a-b)<16 for a,b in zip(bg,expected)):
                        if not frames and now-started<1.0:
                            time.sleep(.015)
                            continue
                        raise AssertionError(f"实际屏幕主题不一致 {bg}")
                    if not frames:
                        elapsed=(now-started)*1000
                    assert frame.getextrema()[0][1]-frame.getextrema()[0][0]>50,"启动页空白"
                    frames.append((now-started,frame,rgb_center(frame,mode)))
                    if len(frames)==1 and mode=="light":
                        frame.save("startup-first-frame.png")
                assert first==card and bounds==coords, "窗口被替换或尺寸发生变化"
            main_hwnd=u.FindWindowW(None,title)
            if main_hwnd and u.IsWindowVisible(main_hwnd) and not card:
                break
            if launcher.poll() is not None and not first:
                raise RuntimeError("未捕获原生启动页")
            time.sleep(.01)
        else:
            raise RuntimeError("启动页未正常交接给主窗口")
        assert first and launcher.wait(5)==0
        if paused:
            assert resumed,"没有实际暂停、恢复引擎"
        assert len(frames)>3, f"未捕获足够帧 {len(frames)}"
        status0=status_crop(frames[0][1])
        assert any(ImageChops.difference(status0,status_crop(frame)).getbbox() for _,frame,_ in frames[1:]), \
            "真实启动阶段没有在原生卡片更新"
        show_progress(frames,mode)
        print(f"{mode} packaged entry: first frame {elapsed:.0f} ms; {len(frames)} captured frames; stable bounds={bounds}; main {1000*(time.perf_counter()-started):.0f} ms; progress positions {[round(c) for _,_,c in frames if c is not None]}",flush=True)
    finally:
        if suspended:
            nt.NtResumeProcess(suspended)
            k.CloseHandle(suspended)
        if main_hwnd:
            pid=wt.DWORD()
            u.GetWindowThreadProcessId(main_hwnd,ctypes.byref(pid))
            p=k.OpenProcess(0x00100000,False,pid.value)
            u.PostMessageW(main_hwnd,0x0010,0,0)
            if p:
                k.WaitForSingleObject(p,30000)
                k.CloseHandle(p)
        if launcher.poll() is None:
            subprocess.run(["taskkill","/PID",str(launcher.pid),"/T","/F"],check=False)


if __name__=="__main__":
    u.SetProcessDPIAware()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,KEY) as key:
        try:
            original=winreg.QueryValueEx(key,"mode")
        except FileNotFoundError:
            original=None
        try:
            for mode,paused in (("light",False),("dark",True)):
                winreg.SetValueEx(key,"mode",0,winreg.REG_SZ,mode)
                main(sys.argv[1],mode,paused)
        finally:
            if original is None:
                winreg.DeleteValue(key,"mode")
            else:
                winreg.SetValueEx(key,"mode",0,original[1],original[0])
