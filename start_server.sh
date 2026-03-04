#!/bin/bash
# 后台启动工作台服务，关掉终端后仍可访问
# 用法: ./start_server.sh  或  bash start_server.sh

cd "$(dirname "$0")"
export PM_WORKLOG_BACKGROUND=1
PID_FILE="worklog.pid"
LOG_FILE="worklog.log"

if [ -f "$PID_FILE" ]; then
  OLD_PID=$(cat "$PID_FILE")
  if kill -0 "$OLD_PID" 2>/dev/null; then
    echo "服务已在运行 (PID $OLD_PID)，访问 http://127.0.0.1:${PM_WORKLOG_PORT:-5001}"
    echo "若要重启，请先执行: ./stop_server.sh"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

nohup python3 app.py >> "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"
sleep 1
if kill -0 $(cat "$PID_FILE") 2>/dev/null; then
  echo "服务已后台启动"
  echo "  本机访问: http://127.0.0.1:${PM_WORKLOG_PORT:-5001}"
  echo "  日志文件: $LOG_FILE"
  echo "  停止服务: ./stop_server.sh"
else
  echo "启动失败，请查看 $LOG_FILE"
  rm -f "$PID_FILE"
  exit 1
fi
