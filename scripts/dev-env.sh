#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 Python 3.11+。请先安装 Python 3（macOS 可用 brew install python 或从 python.org 下载）。"
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 版本过低，需要 Python 3.11 或更高版本。当前版本：$(python3 --version 2>&1)"
  exit 1
fi

export PYTHONUTF8=1
export CUBBY_HOME="$ROOT/dev-env"
echo "正在启动开发环境 Cubby（CUBBY_HOME=dev-env，端口 8865/8866）。"
exec python3 -m cubby_library serve --host 127.0.0.1 --port 8865 --file-port 8866 "$@"
