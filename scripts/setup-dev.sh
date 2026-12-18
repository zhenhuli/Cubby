#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venv"
PYTHON="$VENV/bin/python"

if [ ! -x "$PYTHON" ]; then
    BOOTSTRAP="${CUBBY_BOOTSTRAP_PYTHON:-python3}"
    echo "创建虚拟环境：$VENV"
    "$BOOTSTRAP" -m venv "$VENV"
fi

cd "$ROOT"
"$PYTHON" -m pip install -e ".[dev]"
echo "开发环境已就绪：.venv 已安装 cubby_library（editable）"
echo "下一步：. scripts/dev-shell.sh；然后执行 cubby home set <目录>"