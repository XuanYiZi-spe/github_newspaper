# GitHub 热门项目日报 · 云端版

跑在 **GitHub Actions 云端**的每日日报任务，电脑关机也能照常发送。内容口径与本地版完全一致：每个项目按「项目作用 → 用它干了啥 → 亮点与上手」三段式呈现。

## 定时安排

| Job | 北京时间 | 渠道 | 规模 |
| --- | --- | --- | --- |
| email-digest | 每天 09:00 | QQ 邮箱（2296974005@qq.com） | Top 10 |
| wechat-digest | 每天 12:00 | 微信（Server酱 推送） | Top 20 |

> ⏰ GitHub Actions 定时任务有 **0~30 分钟的抖动**，属正常现象。

## 目录结构

```
cloud-task/
├── .github/workflows/daily-digest.yml   # 定时工作流（两个 job）
├── scripts/
│   ├── github_trending.py               # 榜单抓取（真实 GitHub API，零依赖）
│   └── generate_digest.py               # 日报生成 + 投递 + 归档（零依赖）
└── archive/                             # 每日日报归档（自动提交回仓库）
```

## 三步上线

### 第 1 步：推送到你的 GitHub 仓库

1. 在 GitHub 新建一个 **私有仓库**（如 `github-daily-digest`）
2. 把 `cloud-task/` 目录里的全部内容上传到仓库根目录（保持 `.github/workflows/`、`scripts/` 的目录结构）
3. 可用命令行：

```bash
cd cloud-task
git init
git add .
git commit -m "init: GitHub 日报云端任务"
git branch -M main
git remote add origin https://github.com/<你的用户名>/github-daily-digest.git
git push -u origin main
```

### 第 2 步：配置 Secrets（仓库 → Settings → Secrets and variables → Actions）

| Secret | 必配 | 说明 |
| --- | --- | --- |
| `LLM_API_KEY` | ✅ 推荐 | 用于生成三段式中文介绍。推荐 DeepSeek（platform.deepseek.com 创建 API Key），也兼容 OpenAI / GLM / Kimi 等任意 OpenAI 兼容接口。不配则降级为结构化榜单版（英文原始描述） |
| `LLM_BASE_URL` | 可选 | 默认 `https://api.deepseek.com`；用其他服务商时改成对应地址 |
| `LLM_MODEL` | 可选 | 默认 `deepseek-chat` |
| `MAIL_USER` | 邮箱版必配 | 发件邮箱：`2296974005@qq.com` |
| `MAIL_AUTH_CODE` | 邮箱版必配 | QQ 邮箱 SMTP 授权码（不是登录密码）。获取：QQ 邮箱网页版 → 设置 → 账户 → POP3/SMTP 服务 → 开启并生成授权码 |
| `MAIL_TO` | 可选 | 收件邮箱，默认同 `MAIL_USER` |
| `WECHAT_SENDKEY` | 微信版必配 | Server酱 SendKey：到 [sct.ftqq.com](https://sct.ftqq.com) 用微信登录 → 复制 SendKey。未配置时微信 job 会跳过推送、仅归档 |

> 🔒 `GITHUB_TOKEN` 由 GitHub 自动注入，无需配置。

### 第 3 步：手动触发测试

仓库 → Actions → 「GitHub Daily Digest」→ Run workflow：

- 渠道选 `email`，勾选 **dry_run**（只生成归档不发送）→ 验证脚本跑通
- 取消 dry_run 再跑一次 → 收到邮件
- 渠道选 `wechat` → 微信收到推送

全部通过后，云端任务即生效：**电脑关机也照发** ✅

## 归档说明

每天两份日报分别归档为 `archive/YYYY-MM-DD-email.md`、`archive/YYYY-MM-DD-wechat.md`，由机器人自动提交回仓库，可在 GitHub 网页上随时翻阅历史。

## 与本地任务的关系

- 本地 Loomy 的两个定时任务**先保留不动**，云端跑通后可随时停用，避免重复发送
- 微信版差异：本地版是微信文本消息拆条发送（每条 ≤500 字）；云端版走 Server酱，整份日报以一条 markdown 卡片推送到微信，无需拆条
