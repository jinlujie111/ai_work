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
2. 设置 `WEISHU_TOKEN`、`DEEPSEEK_API_KEY`（或 Qwen）
3. 生图填 `DASHSCOPE_API_KEY` / `QWEN_API_KEY`；未填时用占位图，文字闭环仍可跑  
4. 默认生图模型 `WANX_MODEL=wan2.7-image`（组图 + 定妆参考，约 0.2 元/张）；可改回 `wanx2.1-t2i-turbo` 省钱

H5 右上角「令牌」填入与 `.env` 相同的 `WEISHU_TOKEN`。

## 流程

1. 输入灵感 → 生成故事 → 通过 / 打回  
2. 自动分镜（10～18）+ 人物定妆 + 三层中文画风提示词出图（固定基础风格 / 细节补充 / 负面词）+ wan2.7 组图（每批最多 12）+ 底部压字；默认 1080×1350（4:5）  
3. 单卡「重画」（带定妆参考）→ 图文通过 → 下载 ZIP / 复制标题正文  
4. 在抖音图文、头条微头条中手动上传发布  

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
