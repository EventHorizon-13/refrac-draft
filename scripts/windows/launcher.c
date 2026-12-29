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
static void paint(HWND hwnd, HDC dc) {
    RECT r; BITMAP info; HDC src = CreateCompatibleDC(dc);
    HGDIOBJ old = SelectObject(src, face);
    GetObjectW(face,sizeof(info),&info); GetClientRect(hwnd,&r);
    SetStretchBltMode(dc,HALFTONE); SetBrushOrgEx(dc,0,0,NULL);
    StretchBlt(dc,0,0,r.right,r.bottom,src,0,0,info.bmWidth,info.bmHeight,SRCCOPY);
    SelectObject(src,old); DeleteDC(src);
}
static LRESULT CALLBACK proc(HWND hwnd, UINT m, WPARAM w, LPARAM l) {
    if (m==WM_PAINT) { PAINTSTRUCT p; HDC dc=BeginPaint(hwnd,&p); paint(hwnd,dc); EndPaint(hwnd,&p); return 0; }
    if (m==WM_PRINTCLIENT) { paint(hwnd,(HDC)w); return 0; }
    if (m==WM_ERASEBKGND || m==WM_CLOSE) return 0;
    return DefWindowProcW(hwnd,m,w,l);
}
static HWND show_face(HINSTANCE instance) {
    POINT pt={0}; MONITORINFO mon={sizeof(mon)}; WNDCLASSW wc={0}; HWND hwnd;
    int dpi,w,h,left,top,rad;
    GetCursorPos(&pt);
    if (!GetMonitorInfoW(MonitorFromPoint(pt,MONITOR_DEFAULTTOPRIMARY),&mon)) return NULL;
    face=LoadImageW(instance,MAKEINTRESOURCEW(dark()?102:101),IMAGE_BITMAP,0,0,LR_CREATEDIBSECTION);
    if (!face) return NULL;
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
    SetWindowPos(hwnd,HWND_TOP,left,top,w,h,SWP_NOACTIVATE|SWP_SHOWWINDOW);
    UpdateWindow(hwnd);
    return hwnd;
}
int WINAPI wWinMain(HINSTANCE instance,HINSTANCE prev,LPWSTR tail,int show) {
    wchar_t engine[32768], cmd[32768], evt[96];
    const wchar_t name[]=L"RefracDraft-Engine.exe";
    STARTUPINFOW si={sizeof(si)}; PROCESS_INFORMATION pi={0}; DWORD result=0;
    int argc=0; LPWSTR *argv=CommandLineToArgvW(GetCommandLineW(),&argc); HWND splash=NULL;
    BOOL smoke=argv && argc>1 && !wcscmp(argv[1],L"--smoke-test");
    BOOL helper=argv && argc>1 && !wcscmp(argv[1],L"--apply-update");
    BOOL worker=argv && argc>1 && !wcscmp(argv[1],L"--multiprocessing-fork");
    HANDLE ready=NULL; DWORD n; wchar_t *base;
    if (argv) LocalFree(argv);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!smoke && !helper && !worker) {
        // Read theme exactly once; never hand off to a second splash.
        splash=show_face(instance);
        swprintf_s(evt,96,L"Local\\RefracDraft.Ready.%lu",GetCurrentProcessId());
        ready=CreateEventW(NULL,TRUE,FALSE,evt);
        if (ready) SetEnvironmentVariableW(L"REFRACDRAFT_READY_EVENT",evt);
    }
    n=GetModuleFileNameW(NULL,engine,32768);
    if (!n || n>=32768) return 1;
    base=wcsrchr(engine,L'\\');
    if (!base || (base-engine)+1+sizeof(name)/sizeof(name[0])>32768) return 1;
    wcscpy_s(base+1,32768-(size_t)(base+1-engine),name);
    if (wcslen(engine)+wcslen(tail)+4>=32768) return 1;
    swprintf_s(cmd,32768,L"\"%ls\" %ls",engine,tail);
    if (!CreateProcessW(engine,cmd,NULL,NULL,FALSE,0,NULL,NULL,&si,&pi)) {
        if (splash) DestroyWindow(splash);
        MessageBoxW(NULL,L"Cannot start RefracDraft-Engine.exe. Extract the entire portable package.",
                    L"RefracDraft Standard",MB_OK|MB_ICONERROR); return 1;
    }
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
    if (face) DeleteObject(face);
    if (ready) CloseHandle(ready);
    CloseHandle(pi.hProcess);
    return (int)result;
}
