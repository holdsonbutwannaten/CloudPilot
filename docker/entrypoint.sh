#!/bin/sh
set -e

mkdir -p /app/data /data/pansou-cache

# 内嵌 pansou：只监听内网，不对外暴露端口；异常退出后自动拉起
if command -v pansou >/dev/null 2>&1; then
  (
    while true; do
      if [ -f /tmp/pansou.log ] && [ "$(wc -c < /tmp/pansou.log 2>/dev/null || echo 0)" -gt 10485760 ]; then
        mv -f /tmp/pansou.log /tmp/pansou.log.1 2>/dev/null || true
      fi
      echo "[entrypoint] $(date '+%Y-%m-%d %H:%M:%S') starting pansou on 127.0.0.1:8888" >>/tmp/pansou.log
      PORT=8888 CACHE_ENABLED=true CACHE_PATH=/data/pansou-cache \
        CHANNELS="${PANSOU_CHANNELS:-tgsearchers7}" \
        ENABLED_PLUGINS="${PANSOU_PLUGINS:-}" \
        pansou >>/tmp/pansou.log 2>&1 || true
      echo "[entrypoint] $(date '+%Y-%m-%d %H:%M:%S') pansou exited, restarting in 3s" >>/tmp/pansou.log
      sleep 3
    done
  ) &
  echo "[entrypoint] pansou supervisor started on 127.0.0.1:8888"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "${APP_PORT:-3002}" --workers 1
