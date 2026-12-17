@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python 3.11+。请先安装 Python 并勾选 Add python.exe to PATH。
  pause
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if errorlevel 1 (
  echo Python 版本过低，需要 Python 3.11 或更高版本。
  pause
  exit /b 1
)
set PYTHONUTF8=1
set CUBBY_HOME=%~dp0..\dev-env
echo 正在启动开发环境 Cubby（CUBBY_HOME=dev-env，端口 8865/8866）。
python -m cubby_library serve --host 127.0.0.1 --port 8865 --file-port 8866 %*
if errorlevel 1 pause
endlocal
