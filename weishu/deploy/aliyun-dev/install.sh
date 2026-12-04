#!/usr/bin/env bash
# 阿里云 ECS · 微述开发版安装
#
# 代码已在 /opt/ai_work 时（就地安装，推荐）：
#   cd /opt/ai_work/weishu
#   sudo bash deploy/aliyun-dev/install.sh
#
# 或指定目录：
#   sudo bash deploy/aliyun-dev/install.sh /opt/ai_work/weishu
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_WEISHU="$(cd "$SCRIPT_DIR/../.." && pwd)"
APP_ROOT="${1:-$REPO_WEISHU}"

echo "==> 安装目录: $APP_ROOT"
echo "==> 脚本所在工程: $REPO_WEISHU"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "请使用 root 或 sudo 执行"
  exit 1
fi

if [[ ! -d "$APP_ROOT/server" ]]; then
  echo "未找到 $APP_ROOT/server ，请确认路径是 weishu 工程根目录"
  exit 1
fi

apt-get update -y
apt-get install -y python3 python3-venv python3-pip nginx curl rsync

if [[ "$(cd "$APP_ROOT" && pwd)" != "$(cd "$REPO_WEISHU" && pwd)" ]]; then
  mkdir -p "$APP_ROOT"
  rsync -a \
    --exclude '.venv' \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude 'data/works' \
    "$REPO_WEISHU/" "$APP_ROOT/"
  echo "==> 已同步到 $APP_ROOT"
else
  echo "==> 就地安装，跳过 rsync"
fi

if [[ ! -f "$APP_ROOT/.env" ]]; then
  cp "$APP_ROOT/deploy/aliyun-dev/env.aliyun.dev.example" "$APP_ROOT/.env"
  chmod 600 "$APP_ROOT/.env"
  echo "==> 已生成 $APP_ROOT/.env ，请编辑填入 WEISHU_TOKEN / LLM / 万相密钥"
else
  echo "==> 已存在 $APP_ROOT/.env ，保留不覆盖"
fi

mkdir -p "$APP_ROOT/data/works"
cd "$APP_ROOT/server"
python3 -m venv .venv
# shellcheck disable=SC1091
. .venv/bin/activate
pip install -U pip
pip install -r requirements.txt

UNIT=/etc/systemd/system/weishu-api.service
cp "$APP_ROOT/deploy/aliyun-dev/weishu-api.service" "$UNIT"
sed -i "s|/opt/ai_work/weishu|$APP_ROOT|g" "$UNIT"

id www-data >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin www-data
chown -R www-data:www-data "$APP_ROOT"
chmod 600 "$APP_ROOT/.env" 2>/dev/null || true

systemctl daemon-reload
systemctl enable weishu-api

echo ""
echo "安装完成（微述开发版）。接下来："
echo "  1) sudo nano $APP_ROOT/.env"
echo "  2) sudo systemctl start weishu-api && sudo systemctl status weishu-api"
echo "  3) curl -s http://127.0.0.1:7104/health"
echo "  4) Nginx：把 location /ai_work/weishu/ 粘进 instockdetail.com 的 server"
echo "     参考 $APP_ROOT/deploy/aliyun-dev/nginx.weishu.dev.conf"
echo "  5) 访问 https://instockdetail.com/ai_work/weishu/"
echo ""
