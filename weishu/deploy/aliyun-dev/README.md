# 阿里云部署 · 微述开发版（APP_ENV=dev）

对外地址 / 工作台：**https://instockdetail.com/ai_work/weishu/**（账号密码登录，无 `/ops`）

## 架构

```text
电脑浏览器（工作台）
        │  https://instockdetail.com/ai_work/weishu/
        ▼
  Nginx :80/443
  /ai_work/weishu/  ──proxy_pass──►  uvicorn 127.0.0.1:7104
                                        │  / → StaticFiles(web)
                                        ▼
                                   SQLite + data/works
```

| 项 | 值 |
|----|-----|
| 服务器目录 | `/opt/ai_work/weishu` |
| 对外地址 | `https://instockdetail.com/ai_work/weishu/` |
| 健康检查 | `https://instockdetail.com/ai_work/weishu/health` |
| 内网端口 | `7104`（仅本机，勿对公网开放） |
| systemd | `weishu-api` |
| 配置 | `/opt/ai_work/weishu/.env` |

## 1. 上传代码

推荐与 zhida 同级：

```text
/opt/ai_work/weishu/
```

就地安装：

```bash
cd /opt/ai_work/weishu
sudo bash deploy/aliyun-dev/install.sh
```

## 2. 填写 `.env`

```bash
sudo nano /opt/ai_work/weishu/.env
```

至少填：

- `WEISHU_TOKEN`（强随机；H5 右上角令牌）
- `MINIMAX_PERSONAL_API_KEY` 或 DeepSeek/Qwen（故事/分镜）
- 生图（与本地一致，推荐）：

```env
IMAGE_PROVIDER=mao88888
WANX_MODEL=wan2.7-image
IMAGE_MODE=single
MAO88888_API_KEY=与本地相同
MAO88888_BASE_URL=https://api.lk888.ai
MAO88888_PROTOCOL=openai
MAO88888_QUALITY=standard
```

健康检查应看到：`image_provider=mao88888`、`image_model=wan2.7-image`、`image_quality=standard`、`image_key_configured=true`。

也可用官方百炼：`IMAGE_PROVIDER=wanx` + `DASHSCOPE_API_KEY`。

### 从 Windows 同步代码（不含 `.env`）

```powershell
cd d:\code\ai_work\weishu
.\deploy\aliyun-dev\sync-from-windows.ps1 -SshHost zly-dev
```

同步后**仍需**在服务器 `/opt/ai_work/weishu/.env` 手改上述生图项（脚本不传密钥），再：

```bash
sudo systemctl restart weishu-api
curl -s http://127.0.0.1:7104/health
```

生产请用 **systemd 显式重启**，不要依赖 `uvicorn --reload`（热重载可能仍跑旧代码）。轮换 `WEISHU_TOKEN` 后旧登录会话会立即失效，需重新登录。

## 3. 启动

```bash
sudo systemctl start weishu-api
sudo systemctl status weishu-api
curl -s http://127.0.0.1:7104/health
# {"ok":true,"service":"weishu","app_env":"dev"}
```

日常：

```bash
sudo systemctl restart weishu-api
sudo journalctl -u weishu-api -f
```

## 4. Nginx

把下列片段 **粘进已有** `instockdetail.com` 的 `server`（与 `/ai_work/xuexi/` 并列），完整示例见 [`nginx.weishu.dev.conf`](./nginx.weishu.dev.conf)：

```nginx
upstream weishu_api_dev {
    server 127.0.0.1:7104;
    keepalive 8;
}

location /ai_work/weishu/ {
    proxy_pass http://weishu_api_dev/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}

location = /ai_work/weishu {
    return 301 /ai_work/weishu/;
}
```

```bash
sudo nginx -t && sudo systemctl reload nginx
curl -s https://instockdetail.com/ai_work/weishu/health
```

> 必须带尾斜杠访问页面：`/ai_work/weishu/`（无斜杠会 301）。

## 5. 排障

| 现象 | 处理 |
|------|------|
| health 不通 | `systemctl status weishu-api`；看 `.env` |
| 502 | 服务未起或 Nginx 未指到 7104 |
| 静态资源 404 | 是否打开了无尾斜杠 URL；确认 `proxy_pass` 末尾有 `/` |
| 接口打到别的站点 | H5 应请求 `/ai_work/weishu/api/...`（已自动加前缀） |
| 出图超时 | Nginx `proxy_read_timeout 600s`；看 `journalctl -u weishu-api` |
| 401 | H5 令牌与 `.env` 的 `WEISHU_TOKEN` 不一致 |
