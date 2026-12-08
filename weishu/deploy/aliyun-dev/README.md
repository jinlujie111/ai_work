# 阿里云部署 · 微述开发版（APP_ENV=dev）

对外地址：**https://instockdetail.com/ai_work/weishu/**（根路径 307 到 `/ops/`）

工作台：**https://instockdetail.com/ai_work/weishu/ops/**（对齐 `xuexi/ops`，账号密码登录）

### 已 SSH 在服务器上时：用本机推安装包

在 **Windows PowerShell**（不要在服务器 bash）执行：

```powershell
scp d:\code\ai_work\weishu\deploy\aliyun-dev\install-ops-bundle.sh zly-dev:/tmp/
ssh zly-dev "bash /tmp/install-ops-bundle.sh"
```

然后浏览器打开 `/ops/`，Ctrl+F5。

## 架构

```text
电脑浏览器（Ops 工作台）
        │  https://instockdetail.com/ai_work/weishu/ops/
        ▼
  Nginx :80/443
  /ai_work/weishu/  ──proxy_pass──►  uvicorn 127.0.0.1:7104
                                        │  /ops → StaticFiles(web)
                                        ▼
                                   SQLite + data/works
```

| 项 | 值 |
|----|-----|
| 服务器目录 | `/opt/ai_work/weishu` |
| 对外地址 | `https://instockdetail.com/ai_work/weishu/ops/`（对齐 xuexi/ops） |
| 根路径 | `https://instockdetail.com/ai_work/weishu/` → 307 跳到 `/ops/` |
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
- `DASHSCOPE_API_KEY` / `QWEN_API_KEY`（万相出图）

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
