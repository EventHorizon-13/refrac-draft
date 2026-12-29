// This is the application entry point. Paint before even starting Python/Qt.
#define UNICODE
#define _UNICODE
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

static const wchar_t CLASS[] = L"RefracDraft.Startup";
static HBITMAP face;
static BOOL dark(void) {
    wchar_t mode[32] = {0}; DWORD n = sizeof(mode), light = 1;
    if (RegGetValueW(HKEY_CURRENT_USER, L"Software\\EventHorizon\\RefracDraft Standard\\appearance",
                     L"mode", RRF_RT_REG_SZ, NULL, mode, &n) == ERROR_SUCCESS) {
        if (!wcscmp(mode, L"dark")) return TRUE;
        if (!wcscmp(mode, L"light")) return FALSE;
    }
    n = sizeof(light);
    RegGetValueW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                 L"AppsUseLightTheme", RRF_RT_REG_DWORD, NULL, &light, &n);
    return light == 0;
}
// Animation and phase overlays live in the original native HWND. The static
// face is scaled once, then only the dirty track or status region is blitted.
#define SPLASH_WIDTH 480
#define SPLASH_HEIGHT 208
#define SPLASH_TIMER 1
#define SPLASH_PHASE_MESSAGE (WM_APP+0x164)
static HINSTANCE splash_instance;
static HBITMAP phase_image;
static HBRUSH marquee_brush;
static BOOL splash_dark;
static unsigned int current_phase;
static ULONGLONG started_at;

typedef struct {
    HDC dc;
    HBITMAP bitmap;
    HGDIOBJ previous;
} Surface;
static Surface backdrop, frame;
static int cached_w, cached_h;

static void free_surface(Surface *surface) {
    if (surface->dc && surface->previous && surface->previous!=HGDI_ERROR)
        SelectObject(surface->dc,surface->previous);
    if (surface->bitmap) DeleteObject(surface->bitmap);
    if (surface->dc) DeleteDC(surface->dc);
    ZeroMemory(surface,sizeof(*surface));
}
static BOOL make_surface(Surface *surface,HDC dc,int w,int h) {
    surface->dc=CreateCompatibleDC(dc);
    if (!surface->dc) return FALSE;
    surface->bitmap=CreateCompatibleBitmap(dc,w,h);
    if (!surface->bitmap) { free_surface(surface); return FALSE; }
    surface->previous=SelectObject(surface->dc,surface->bitmap);
    if (!surface->previous || surface->previous==HGDI_ERROR) {
        free_surface(surface); return FALSE;
    }
    return TRUE;
}
static RECT scaled_rect(int x1,int y1,int x2,int y2,int w,int h) {
    RECT r={MulDiv(x1,w,SPLASH_WIDTH),MulDiv(y1,h,SPLASH_HEIGHT),
            MulDiv(x2,w,SPLASH_WIDTH),MulDiv(y2,h,SPLASH_HEIGHT)};
    return r;
}
static RECT status_rect(int w,int h) { return scaled_rect(42,176,372,201,w,h); }
static RECT track_rect(int w,int h) { return scaled_rect(28,162,452,167,w,h); }

static BOOL draw_bitmap(HDC dc,HBITMAP bitmap,RECT area) {
    BITMAP info;
    HDC src;
    HGDIOBJ old;
    BOOL ok;
    if (!bitmap || !GetObjectW(bitmap,sizeof(info),&info)) return FALSE;
    src=CreateCompatibleDC(dc);
    if (!src) return FALSE;
    old=SelectObject(src,bitmap);
    if (!old || old==HGDI_ERROR) { DeleteDC(src); return FALSE; }
    SetStretchBltMode(dc,HALFTONE);
    SetBrushOrgEx(dc,0,0,NULL);
    ok=StretchBlt(dc,area.left,area.top,area.right-area.left,area.bottom-area.top,
                  src,0,0,info.bmWidth,info.bmHeight,SRCCOPY);
    SelectObject(src,old);
    DeleteDC(src);
    return ok;
}
static BOOL draw_backdrop(HDC dc,int w,int h) {
    RECT full={0,0,w,h};
    if (!draw_bitmap(dc,face,full)) return FALSE;
    if (phase_image) draw_bitmap(dc,phase_image,status_rect(w,h));
    return TRUE;
}
static BOOL ensure_backdrop(HDC dc,int w,int h) {
    if (backdrop.dc && frame.dc && cached_w==w && cached_h==h)
        return TRUE;
    free_surface(&backdrop);
    free_surface(&frame);
    if (!make_surface(&backdrop,dc,w,h) || !make_surface(&frame,dc,w,h) ||
        !draw_backdrop(backdrop.dc,w,h)) {
        free_surface(&backdrop);
        free_surface(&frame);
        cached_w=cached_h=0;
        return FALSE;
    }
    cached_w=w;
    cached_h=h;
    return TRUE;
}
static void draw_marquee(HDC dc,int w,int h) {
    RECT bounds=track_rect(w,h), bar;
    int span=bounds.right-bounds.left;
    int length=MulDiv(80,w,SPLASH_WIDTH);
    int height=max(2,MulDiv(2,h,SPLASH_HEIGHT));
    int offset;
    // This is an indeterminate sweep, not a fabricated percent complete.
    // Elapsed monotonic time keeps motion smooth even if a timer tick is missed.
    ULONGLONG elapsed=(GetTickCount64()-started_at+95)%1200;
    if (span<=0 || length<=0 || !marquee_brush) return;
    offset=MulDiv((int)elapsed,span+length,1200)-length;
    bar.left=bounds.left+max(0,offset);
    bar.right=bounds.left+min(span,offset+length);
    bar.top=MulDiv(164,h,SPLASH_HEIGHT)-height/2;
    bar.bottom=bar.top+height;
    if (bar.right>bar.left) FillRect(dc,&bar,marquee_brush);
}
static void paint(HWND hwnd,HDC dc,const RECT *dirty) {
    RECT client,area;
    int w,h;
    if (!GetClientRect(hwnd,&client)) return;
    w=client.right; h=client.bottom;
    if (w<=0 || h<=0) return;
    if (dirty) {
        if (!IntersectRect(&area,&client,dirty)) return;
    } else area=client;
    if (ensure_backdrop(dc,w,h)) {
        // Restore just the invalidated portion to the frame buffer, render
        // the overlay there and present it in a single blit (no erase flash).
        BitBlt(frame.dc,area.left,area.top,area.right-area.left,area.bottom-area.top,
               backdrop.dc,area.left,area.top,SRCCOPY);
        draw_marquee(frame.dc,w,h);
        BitBlt(dc,area.left,area.top,area.right-area.left,area.bottom-area.top,
               frame.dc,area.left,area.top,SRCCOPY);
    } else {
        // Low-resource fallback preserves a visible native splash.
        draw_backdrop(dc,w,h);
        draw_marquee(dc,w,h);
    }
}
static void set_phase(HWND hwnd,WPARAM phase) {
    HBITMAP next;
    RECT client,area;
    if (phase<1 || phase>5 || phase<=current_phase) return;
    // Load only when a real application milestone arrives; no extra startup
    // font setup or eagerly loading all phase art before the first frame.
    next=LoadImageW(splash_instance,MAKEINTRESOURCEW((splash_dark?210:200)+(int)phase),
                    IMAGE_BITMAP,0,0,LR_CREATEDIBSECTION);
    if (!next) return;
    if (phase_image) DeleteObject(phase_image);
    phase_image=next;
    current_phase=(unsigned int)phase;
    if (!GetClientRect(hwnd,&client)) return;
    area=status_rect(client.right,client.bottom);
    if (backdrop.dc && cached_w==client.right && cached_h==client.bottom) {
        if (!draw_bitmap(backdrop.dc,phase_image,area)) {
            free_surface(&backdrop);
            free_surface(&frame);
            cached_w=cached_h=0;
        }
    }
    InvalidateRect(hwnd,&area,FALSE);
}
static LRESULT CALLBACK proc(HWND hwnd, UINT m, WPARAM w, LPARAM l) {
    if (m==WM_PAINT) {
        PAINTSTRUCT p; HDC dc=BeginPaint(hwnd,&p);
        if (dc) paint(hwnd,dc,&p.rcPaint);
        EndPaint(hwnd,&p);
        return 0;
    }
    if (m==WM_PRINTCLIENT) { paint(hwnd,(HDC)w,NULL); return 0; }
    if (m==WM_TIMER && w==SPLASH_TIMER) {
        RECT client,area;
        if (GetClientRect(hwnd,&client)) {
            area=track_rect(client.right,client.bottom);
            InvalidateRect(hwnd,&area,FALSE);
        }
        return 0;
    }
    if (m==SPLASH_PHASE_MESSAGE) { set_phase(hwnd,w); return 0; }
    if (m==WM_DESTROY) KillTimer(hwnd,SPLASH_TIMER);
    if (m==WM_ERASEBKGND || m==WM_CLOSE) return 0;
    return DefWindowProcW(hwnd,m,w,l);
}
static void free_face(void) {
    free_surface(&backdrop);
    free_surface(&frame);
    if (face) { DeleteObject(face); face=NULL; }
    if (phase_image) { DeleteObject(phase_image); phase_image=NULL; }
    if (marquee_brush) { DeleteObject(marquee_brush); marquee_brush=NULL; }
}
static HWND show_face(HINSTANCE instance) {
    POINT pt={0}; MONITORINFO mon={sizeof(mon)}; WNDCLASSW wc={0}; HWND hwnd;
    int dpi,w,h,left,top,rad;
    GetCursorPos(&pt);
    if (!GetMonitorInfoW(MonitorFromPoint(pt,MONITOR_DEFAULTTOPRIMARY),&mon)) return NULL;
    splash_instance=instance;
    splash_dark=dark();
    face=LoadImageW(instance,MAKEINTRESOURCEW(splash_dark?102:101),IMAGE_BITMAP,0,0,LR_CREATEDIBSECTION);
    if (!face) return NULL;
    marquee_brush=CreateSolidBrush(splash_dark?RGB(129,189,255):RGB(38,106,166));
    wc.hInstance=instance; wc.lpfnWndProc=proc; wc.lpszClassName=CLASS;
    wc.hCursor=LoadCursorW(NULL,IDC_ARROW);
    if (!RegisterClassW(&wc)) return NULL;
    hwnd=CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE,CLASS,L"RefracDraft Startup",
                         WS_POPUP,pt.x,pt.y,1,1,NULL,NULL,instance,NULL);
    if (!hwnd) return NULL;
    dpi=GetDpiForWindow(hwnd); if (!dpi) dpi=96;
    w=MulDiv(480,dpi,96); h=MulDiv(208,dpi,96); rad=MulDiv(24,dpi,96);
    left=mon.rcWork.left+(mon.rcWork.right-mon.rcWork.left-w)/2;
    top=mon.rcWork.top+(mon.rcWork.bottom-mon.rcWork.top-h)/2;
    SetWindowRgn(hwnd,CreateRoundRectRgn(0,0,w+1,h+1,rad,rad),FALSE);
    started_at=GetTickCount64();
    SetWindowPos(hwnd,HWND_TOP,left,top,w,h,SWP_NOACTIVATE|SWP_SHOWWINDOW);
    UpdateWindow(hwnd);
    SetTimer(hwnd,SPLASH_TIMER,28,NULL);
    return hwnd;
}
// The lock files themselves are deliberately persistent. Windows owns their locks
// via sharing modes, so power loss or process death releases them automatically.
#define INSTALL_LOCK L".refracdraft-install.lock"
#define RUNNING_LOCK L".refracdraft-running.lock"
#define ACTIVE_MARKER L".refracdraft-update\\active"
#define RECOVERY_EXE L".refracdraft-update\\package\\RefracDraft-Standard.exe"
#define PATH_CAP 32768

static BOOL append_path(wchar_t *output, const wchar_t *folder, const wchar_t *part) {
    return wcscpy_s(output, PATH_CAP, folder)==0 && wcscat_s(output, PATH_CAP, part)==0;
}
static void caption(const wchar_t *message, UINT flags) {
    MessageBoxW(NULL,message,L"RefracDraft Standard",MB_OK|flags|MB_SETFOREGROUND);
}
static void explain_busy(DWORD error) {
    if (error==ERROR_SHARING_VIOLATION || error==ERROR_LOCK_VIOLATION) {
        HWND installer=FindWindowW(NULL,L"\u6a21\u5757\u52a0\u5de5\u56fe\u751f\u6210\u5668 \u00b7 \u8f6f\u4ef6\u66f4\u65b0");
        if (installer) {
            if (IsIconic(installer)) ShowWindow(installer,SW_RESTORE);
            if (SetForegroundWindow(installer)) return;
        }
        caption(L"\u8f6f\u4ef6\u6b63\u5728\u66f4\u65b0\uff0c\u8bf7\u7b49\u5f85\u5b89\u88c5\u5b8c\u6210\u540e\u5728\u66f4\u65b0\u7a97\u53e3\u4e2d\u6253\u5f00\u8f6f\u4ef6\uff0c\u6682\u52ff\u91cd\u590d\u542f\u52a8\u3002",MB_ICONINFORMATION);
    } else {
        caption(L"\u65e0\u6cd5\u8bbf\u95ee\u8f6f\u4ef6\u76ee\u5f55\u6216\u66f4\u65b0\u9501\u3002\u8bf7\u68c0\u67e5\u6587\u4ef6\u5939\u6743\u9650\u540e\u91cd\u8bd5\uff1b\u4e0d\u8981\u5728\u66f4\u65b0\u672a\u5b8c\u6210\u65f6\u5f3a\u5236\u542f\u52a8\u3002",MB_ICONWARNING);
    }
}
// Return a shared running handle, or INVALID_HANDLE_VALUE if startup must stop.
// A successful recovery handoff is also a stop for this normal launcher.
static HANDLE guard_startup(const wchar_t *folder, BOOL *recovery_started) {
    wchar_t path[PATH_CAP], args[PATH_CAP];
    HANDLE gate=INVALID_HANDLE_VALUE, running=INVALID_HANDLE_VALUE;
    SECURITY_ATTRIBUTES sa={sizeof(sa),NULL,TRUE};
    DWORD marker, error;
    STARTUPINFOW si={sizeof(si)}; PROCESS_INFORMATION pi={0};
    *recovery_started=FALSE;
    if (!append_path(path,folder,INSTALL_LOCK)) goto bad_path;
    gate=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
    if (gate==INVALID_HANDLE_VALUE) {
        explain_busy(GetLastError());
        return INVALID_HANDLE_VALUE;
    }
    // Keep the installer gate open while examining the marker and claiming our
    // inherited running lock. No installer can start in this interval.
    if (!append_path(path,folder,ACTIVE_MARKER)) goto bad_path;
    marker=GetFileAttributesW(path);
    if (marker==INVALID_FILE_ATTRIBUTES) {
        error=GetLastError();
        if (error!=ERROR_FILE_NOT_FOUND && error!=ERROR_PATH_NOT_FOUND) {
            CloseHandle(gate);
            explain_busy(error);
            return INVALID_HANDLE_VALUE;
        }
    } else {
        // A crashed updater left an on-disk transaction. Never start the app
        // from this potentially mixed-version directory. The staged recovery
        // worker claims the exclusive installer lock before touching files.
        if (!append_path(path,folder,RECOVERY_EXE)) goto bad_path;
        marker=GetFileAttributesW(path);
        if (marker==INVALID_FILE_ATTRIBUTES || (marker&FILE_ATTRIBUTE_DIRECTORY)) {
            CloseHandle(gate);
            caption(L"\u53d1\u73b0\u4e00\u6b21\u672a\u5b8c\u6210\u7684\u8f6f\u4ef6\u66f4\u65b0\uff0c\u4f46\u6062\u590d\u7a0b\u5e8f\u4e0d\u5b58\u5728\u3002\u4e3a\u4fdd\u62a4\u6587\u4ef6\u5df2\u505c\u6b62\u542f\u52a8\u3002\u8bf7\u52ff\u5220\u9664\u66f4\u65b0\u5907\u4efd\u76ee\u5f55\uff1b\u4ece\u5b98\u65b9\u53d1\u5e03\u9875\u4e0b\u8f7d\u5b8c\u6574\u4fbf\u643a\u7248\uff0c\u89e3\u538b\u81f3\u65b0\u76ee\u5f55\u540e\u8054\u7cfb\u7ef4\u62a4\u4eba\u5458\u6062\u590d\u539f\u6709\u6570\u636e\u3002",MB_ICONERROR);
            return INVALID_HANDLE_VALUE;
        }
        // The folder ends with a backslash; appending a dot prevents a quoted
        // trailing backslash from escaping the command line's closing quote.
        if (wcslen(path)+wcslen(folder)+32>=PATH_CAP ||
            swprintf_s(args,PATH_CAP,L"\"%ls\" --recover-update \"%ls.\"",path,folder)<0)
            goto bad_path;
        CloseHandle(gate);
        if (!CreateProcessW(path,args,NULL,NULL,FALSE,0,NULL,folder,&si,&pi)) {
            caption(L"\u68c0\u6d4b\u5230\u672a\u5b8c\u6210\u7684\u66f4\u65b0\uff0c\u4f46\u65e0\u6cd5\u542f\u52a8\u6062\u590d\u7a0b\u5e8f\u3002\u8bf7\u68c0\u67e5\u6587\u4ef6\u6743\u9650\u53ca\u5b89\u5168\u8f6f\u4ef6\u540e\u91cd\u8bd5\u3002\u8bf7\u4fdd\u7559\u66f4\u65b0\u5907\u4efd\u76ee\u5f55\uff0c\u4e0d\u8981\u5f3a\u884c\u542f\u52a8\u3002",MB_ICONERROR);
            return INVALID_HANDLE_VALUE;
        }
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        *recovery_started=TRUE;
        return INVALID_HANDLE_VALUE;
    }
    if (!append_path(path,folder,RUNNING_LOCK)) goto bad_path;
    running=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,&sa,OPEN_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
    if (running==INVALID_HANDLE_VALUE) {
        error=GetLastError();
        CloseHandle(gate);
        explain_busy(error);
        return INVALID_HANDLE_VALUE;
    }
    CloseHandle(gate);
    return running;
bad_path:
    if (gate!=INVALID_HANDLE_VALUE) CloseHandle(gate);
    caption(L"\u65e0\u6cd5\u8bbf\u95ee\u8f6f\u4ef6\u76ee\u5f55\u6216\u66f4\u65b0\u9501\u3002\u8bf7\u68c0\u67e5\u6587\u4ef6\u5939\u6743\u9650\u540e\u91cd\u8bd5\uff1b\u4e0d\u8981\u5728\u66f4\u65b0\u672a\u5b8c\u6210\u65f6\u5f3a\u5236\u542f\u52a8\u3002",MB_ICONERROR);
    return INVALID_HANDLE_VALUE;
}
int WINAPI wWinMain(HINSTANCE instance,HINSTANCE prev,LPWSTR tail,int show) {
    wchar_t folder[PATH_CAP], engine[PATH_CAP], cmd[PATH_CAP], evt[96], hwnd_text[32];
    const wchar_t name[]=L"RefracDraft-Engine.exe";
    STARTUPINFOW si={sizeof(si)}; PROCESS_INFORMATION pi={0}; DWORD result=0;
    int argc=0; LPWSTR *argv=CommandLineToArgvW(GetCommandLineW(),&argc); HWND splash=NULL;
    BOOL smoke=argv && argc>1 && !wcscmp(argv[1],L"--smoke-test");
    BOOL helper=argv && argc>1 && (!wcscmp(argv[1],L"--apply-update") || !wcscmp(argv[1],L"--recover-update"));
    BOOL worker=argv && argc>1 && !wcscmp(argv[1],L"--multiprocessing-fork");
    BOOL recovery_started=FALSE;
    HANDLE ready=NULL,running=INVALID_HANDLE_VALUE; DWORD n; wchar_t *base;
    if (argv) LocalFree(argv);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    n=GetModuleFileNameW(NULL,folder,PATH_CAP);
    if (!n || n>=PATH_CAP) return 1;
    base=wcsrchr(folder,L'\\');
    if (!base) return 1;
    base[1]=L'\0';
    if (!append_path(engine,folder,name) || wcslen(engine)+wcslen(tail)+4>=PATH_CAP) return 1;
    if (!helper && !worker) {
        running=guard_startup(folder,&recovery_started);
        if (running==INVALID_HANDLE_VALUE) return recovery_started?0:1;
    }
    if (!smoke && !helper && !worker) {
        // Read theme exactly once; never hand off to a second splash.
        splash=show_face(instance);
        swprintf_s(evt,96,L"Local\\RefracDraft.Ready.%lu",GetCurrentProcessId());
        ready=CreateEventW(NULL,TRUE,FALSE,evt);
        if (ready) SetEnvironmentVariableW(L"REFRACDRAFT_READY_EVENT",evt);
        else SetEnvironmentVariableW(L"REFRACDRAFT_READY_EVENT",NULL);
        if (splash) {
            swprintf_s(hwnd_text,32,L"%llu",(unsigned long long)(ULONG_PTR)splash);
            SetEnvironmentVariableW(L"REFRACDRAFT_SPLASH_HWND",hwnd_text);
        } else SetEnvironmentVariableW(L"REFRACDRAFT_SPLASH_HWND",NULL);
    }
    swprintf_s(cmd,PATH_CAP,L"\"%ls\" %ls",engine,tail);
    // The running lock is inheritable; our engine retains it after the splash
    // launcher exits, until the engine itself exits. No stale PID bookkeeping.
    if (!CreateProcessW(engine,cmd,NULL,NULL,running!=INVALID_HANDLE_VALUE,0,NULL,NULL,&si,&pi)) {
        if (running!=INVALID_HANDLE_VALUE) CloseHandle(running);
        if (splash) DestroyWindow(splash);
        free_face();
        if (ready) CloseHandle(ready);
        caption(L"Cannot start RefracDraft-Engine.exe. Extract the entire portable package.",MB_ICONERROR);
        return 1;
    }
    if (running!=INVALID_HANDLE_VALUE) CloseHandle(running);
    CloseHandle(pi.hThread);
    if (smoke || worker) {
        WaitForSingleObject(pi.hProcess,INFINITE); GetExitCodeProcess(pi.hProcess,&result);
    } else if (!helper && splash && ready) {
        HANDLE handles[2]={ready,pi.hProcess}; MSG msg;
        for (;;) {
            DWORD r=MsgWaitForMultipleObjects(2,handles,FALSE,INFINITE,QS_ALLINPUT);
            if (r!=WAIT_OBJECT_0+2) break;
            while(PeekMessageW(&msg,NULL,0,0,PM_REMOVE)) {TranslateMessage(&msg); DispatchMessageW(&msg);}
        }
    }
    if (splash) DestroyWindow(splash);
    free_face();
    if (ready) CloseHandle(ready);
    CloseHandle(pi.hProcess);
    return (int)result;
}
