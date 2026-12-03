@echo off
rem build.cmd - build wxhook.dll with VS2019 Build Tools (MSVC v142) + CMake + Ninja
rem usage: scripts\build.cmd [clean]
setlocal
set "ROOT=%~dp0.."
set "PATH=D:\Programs\w64devkit\bin;C:\Program Files\CMake\bin;%PATH%"
call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 ( echo [build] vcvars64 failed & exit /b 1 )
cd /d "%ROOT%"
if /I "%~1"=="clean" if exist build rmdir /s /q build
cmake -S core -B build -G Ninja -DCMAKE_BUILD_TYPE=Release || exit /b 1
cmake --build build || exit /b 1
echo [build] output: %ROOT%\build\wxhook.dll
