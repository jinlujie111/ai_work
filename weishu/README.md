# 微述

> **一句话，成一组图**  
> 手机 H5：灵感 → AI 小故事 → 人工审核 → ≤20 张图文卡 → 再审 → 半自动打包发抖音/头条

本项目与 [`../zhida`](../zhida)、[`../piaoqi`](../piaoqi) 等 **相互独立**。

## 目录

| 路径 | 说明 |
|------|------|
| [`web/`](./web/) | 手机 H5 |
| [`server/`](./server/) | FastAPI + SQLite |
| [`doc/product-design.md`](./doc/product-design.md) | 产品设计 |
| [`deploy/aliyun-dev/`](./deploy/aliyun-dev/) | 阿里云开发版部署包 |
| [`.env`](./.env) | 密钥（从 `.env.example` 复制，勿提交） |
| [`data/`](./data/) | SQLite 与作品媒体（本地生成） |

## 本地启动

```powershell
cd d:\code\ai_work
.\scripts\start.ps1 weishu
# 或
cd d:\code\ai_work\weishu\server
.\run.ps1
```

浏览器打开 `http://127.0.0.1:7104`（手机同一局域网可用电脑 IP）。

首次：

1. 复制 `.env.example` → `.env`
2. 设置 `WEISHU_USERNAME` / `WEISHU_PASSWORD` / `WEISHU_TOKEN`，以及 LLM Key（MiniMax / DeepSeek / Qwen）
3. 生图（二选一）  
   - **mao88888**：`IMAGE_PROVIDER=mao88888` + `MAO88888_API_KEY`（走 `/v1/media/generate`，逐张出图）  
   - **阿里云百炼**：`IMAGE_PROVIDER=wanx` + `DASHSCOPE_API_KEY`，可用 `IMAGE_MODE=sequential` 组图  
4. 未配生图 Key 时用占位图，故事/分镜闭环仍可跑  
5. 模型默认 `WANX_MODEL=wan2.7-image`

打开 H5 用**用户名 + 密码**登录（与 `.env` 中 `WEISHU_USERNAME` / `WEISHU_PASSWORD` 一致）；登录成功后接口使用 `WEISHU_TOKEN` 作 Bearer。

## 流程

1. 输入灵感 → 生成故事 → 通过 / 打回  
2. 拆分镜 + **全员定妆图** → 人工确认定妆  
3. 按定妆强约束出分镜（每张带定妆 + 最近成功卡滑动窗口参考，最多 9 张）+ wan2.7（mao88888 逐张 / 百炼可组图）+ 底部压字；默认 1080×1350（4:5）  
4. 单卡「重画」→ 图文通过 → 下载 ZIP / 复制标题正文  
5. 在抖音图文、头条微头条中手动上传发布  

## mao88888 生图

```env
IMAGE_PROVIDER=mao88888
MAO88888_API_KEY=sk-你的密钥
MAO88888_BASE_URL=https://mao88888.com/v1
MAO88888_PROTOCOL=openai
MAO88888_QUALITY=standard
WANX_MODEL=wan2.7-image
IMAGE_MODE=single
```

按 [mao88888 文档](https://mao88888.com/apidoc#model/wan2.7-image)：模型用 `wan2.7-image`，计价默认 **标准**（约 0.156/次），不用 `wan2.7-image-pro` / 高质量。需要高质量时再设 `MAO88888_QUALITY=hd`。

当前网关（如 `https://api.lk888.ai`）对 wan2.7 走 **`POST /v1/media/generate`**（不是 `/v1/images/generations`），代码已按此实现并带回退。

若渠道实际走百炼同款 multimodal 路径，可设 `MAO88888_PROTOCOL=dashscope`，并把 `MAO88888_BASE_URL` 指到该站根或 `/api/v1`，再开 `IMAGE_MODE=sequential`。  


## 端口

默认 `7104`。

---

## 阿里云开发版

| 项 | 值 |
|----|-----|
| 服务器目录 | `/opt/ai_work/weishu` |
| 对外地址 | `https://instockdetail.com/ai_work/weishu/` |
| 内网端口 | `7104` |
| systemd | `weishu-api` |
| 配置 | `/opt/ai_work/weishu/.env` |
| 部署说明 | [`deploy/aliyun-dev/README.md`](./deploy/aliyun-dev/README.md) |

```bash
# 代码放到 /opt/ai_work/weishu 后
cd /opt/ai_work/weishu
sudo bash deploy/aliyun-dev/install.sh
sudo nano /opt/ai_work/weishu/.env
sudo systemctl start weishu-api
# Nginx 粘贴 location /ai_work/weishu/ （见 deploy/aliyun-dev/nginx.weishu.dev.conf）
curl -s https://instockdetail.com/ai_work/weishu/health
```
