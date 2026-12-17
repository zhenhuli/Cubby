#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR/.."

pause_on_error() {
  if [ -t 0 ]; then
    read -r -p "按回车键退出..." _
  fi
}

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 Python 3.11+。请先安装 Python 3（macOS 可用 brew install python 或从 python.org 下载），然后重新双击本脚本。"
  pause_on_error
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 版本过低，需要 Python 3.11 或更高版本。当前版本：$(python3 --version 2>&1)"
  pause_on_error
  exit 1
fi

export PYTHONUTF8=1
echo "正在启动 Cubby（局域网访问 0.0.0.0:8765），启动后会自动打开本机浏览器；按 Ctrl+C 即停止。"
echo "首次局域网使用：请在本机 Web UI 的“令牌管理”页创建只读/读写令牌并复制 MCP 配置。"
exec python3 -m cubby_library serve --host 0.0.0.0 --port 8765 --file-port 8766 "$@"
