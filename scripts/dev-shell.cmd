@echo off
chcp 65001 >nul
for %%I in ("%~dp0..") do set "CUBBY_DEV_ROOT=%%~fI"
if not exist "%CUBBY_DEV_ROOT%\.venv\Scripts\activate.bat" (
    echo 未找到 .venv，请先运行：powershell -ExecutionPolicy Bypass -File "%CUBBY_DEV_ROOT%\scripts\setup-dev.ps1"
    exit /b 1
)
cd /d "%CUBBY_DEV_ROOT%"
call "%CUBBY_DEV_ROOT%\.venv\Scripts\activate.bat"
set "CUBBY_ENV=dev"
echo 已激活 Cubby 开发环境（CUBBY_ENV=dev）：%CUBBY_DEV_ROOT%
echo 首次使用请执行：cubby home set ^<目录^>
set "CUBBY_DEV_ROOT="