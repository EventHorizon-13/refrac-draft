@echo off
setlocal
if not defined VSROOT exit /b 1
call "%VSROOT%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
rc /nologo /fo build\splash\launcher.res scripts\windows\splash.rc || exit /b 1
cl /nologo /W3 /O2 /MT /Fobuild\splash\launcher.obj scripts\windows\launcher.c build\splash\launcher.res /link /SUBSYSTEM:WINDOWS /OUT:dist\RefracDraft-Standard\RefracDraft-Standard.exe user32.lib gdi32.lib advapi32.lib shell32.lib || exit /b 1
