#!/bin/bash
# pm-worklog 自动部署脚本

set -e

PROJECT_DIR="/root/pm-worklog"
cd "$PROJECT_DIR"

echo "🦞 开始部署 pm-worklog..."

# 1. 拉取最新代码
echo "📦 拉取最新代码..."
git pull origin main

# 2. 安装依赖
echo "📦 安装依赖..."
python3 -m pip install -r requirements.txt -q

# 3. 重启服务
echo "🔄 重启服务..."
systemctl restart pm-worklog

# 4. 检查状态
sleep 2
if systemctl is-active --quiet pm-worklog; then
    echo "✅ 部署完成！服务运行正常"
else
    echo "❌ 服务启动失败，请检查日志：journalctl -u pm-worklog"
    exit 1
fi
