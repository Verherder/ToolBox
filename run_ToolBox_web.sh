#!/usr/bin/env bash
set -eu

cd "$(dirname "$0")"

export TOOLBOX_PORT="${TOOLBOX_PORT:-5005}"
TOOLBOX_URL="http://127.0.0.1:${TOOLBOX_PORT}"

# 服务就绪后再打开浏览器，避免环境初始化较慢时连接失败。
(
  for _ in $(seq 1 60); do
    if curl --silent --fail --output /dev/null "$TOOLBOX_URL"; then
      open "$TOOLBOX_URL"
      exit 0
    fi
    sleep 1
  done
  printf '服务启动超时，请检查终端输出：%s\n' "$TOOLBOX_URL" >&2
) &

exec ~/miniforge3/bin/mamba run -n space python app.py
