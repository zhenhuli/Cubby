@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python 3.11+。请先安装 Python 并勾选 Add python.exe to PATH，然后重新双击本脚本。
  pause
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if errorlevel 1 (
  echo Python 版本过低，需要 Python 3.11 或更高版本。当前版本：
  python --version
  echo 请升级 Python 后重试。
  pause
  exit /b 1
)
set PYTHONUTF8=1
echo 正在启动 Cubby（局域网访问 0.0.0.0:8765），启动后会自动打开本机浏览器；关闭本窗口或按 Ctrl+C 即停止。
echo 首次局域网使用：请在本机 Web UI 的“令牌管理”页创建只读/读写令牌并复制 MCP 配置。
python -m cubby_library serve --host 0.0.0.0 --port 8765 --file-port 8766 %*
if errorlevel 1 pause
endlocal
