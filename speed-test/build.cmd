@echo off
rem Builds FileListSpeedTest.exe next to this script. Needs the free
rem "Desktop development with C++" tools from Visual Studio.
setlocal
cd /d "%~dp0"
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%i"
if not defined VS echo Visual Studio C++ tools not found.& exit /b 1
call "%VS%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
if not exist build mkdir build
rc /nologo /i src /fo build\app.res src\app.rc || exit /b 1
set LIBS=user32.lib gdi32.lib shell32.lib ole32.lib advapi32.lib comctl32.lib d2d1.lib dwrite.lib d3d11.lib dxgi.lib dwmapi.lib uuid.lib
cl /nologo /std:c++20 /O2 /MT /EHsc /W4 /WX /utf-8 /DUNICODE /D_UNICODE /Fobuild\ src\main.cpp src\core.cpp build\app.res /Fe:FileListSpeedTest.exe /link /SUBSYSTEM:WINDOWS /MANIFEST:NO %LIBS% || exit /b 1
cl /nologo /std:c++20 /O2 /MT /EHsc /W4 /utf-8 /DUNICODE /D_UNICODE /Fobuild\ ci\watch.cpp /Fe:build\watch.exe /link user32.lib gdi32.lib dwmapi.lib shell32.lib || exit /b 1
