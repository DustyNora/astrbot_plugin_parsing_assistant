#!/usr/bin/env bash
# One-click local deployment for Astrbot Plugin Parsing Assistant (macOS / Linux)
set -e
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "未找到 Python 3，请先安装 Python 3.9 及以上版本。"
  exit 2
fi

exec "$PY" deploy_local.py "$@"