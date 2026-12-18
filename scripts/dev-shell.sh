#!/usr/bin/env bash
# 用法：. scripts/dev-shell.sh

CUBBY_DEV_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ ! -f "$CUBBY_DEV_ROOT/.venv/bin/activate" ]; then
    echo "未找到 .venv，请先执行：bash scripts/setup-dev.sh" >&2
    return 1 2>/dev/null || exit 1
fi

cd "$CUBBY_DEV_ROOT" || return 1 2>/dev/null || exit 1
# shellcheck disable=SC1091
. "$CUBBY_DEV_ROOT/.venv/bin/activate"
export CUBBY_ENV=dev
echo "已激活 Cubby 开发环境（CUBBY_ENV=dev）：$CUBBY_DEV_ROOT"
echo "首次使用请执行：cubby home set <目录>"