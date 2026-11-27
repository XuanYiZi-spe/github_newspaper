#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
云端《GitHub 热门项目日报》生成器（GitHub Actions 运行 / 本地均可）

流程：
1. 复用 github_trending.fetch_trending 拉取今日热门（真实 GitHub API）
2. 生成三段式中文日报（项目作用 / 用它干了啥 / 亮点与上手）：
   - 配置 LLM_API_KEY：调用 OpenAI 兼容接口生成完整三段式介绍
   - 未配置：降级为结构化榜单版（英文原始描述 + 待扩写占位）
3. 投递：
   - email  → QQ 邮箱 SMTP（MAIL_USER / MAIL_AUTH_CODE / MAIL_TO）
   - wechat → Server酱 推送（WECHAT_SENDKEY）
4. 归档：archive/YYYY-MM-DD-<channel>.md（workflow 会提交回仓库）

零第三方依赖，仅 Python 标准库。
"""

import argparse
import json
import os
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from github_trending import fetch_trending, gh_search  # noqa: E402

TZ_CST = timezone(timedelta(hours=8))
BASE_DIR = Path(__file__).resolve().parent.parent

# 热门 agent skills 仓库搜索优先级：逐个尝试，凑满 3 个即止
SKILL_QUERIES = [
    "topic:claude-skills stars:>50",
    "topic:agent-skills stars:>50",
    "skills in:name,description stars:>500",
]

SYSTEM_PROMPT = """你是《GitHub 热门项目日报》的中文编辑，目标读者是想快速了解"每个项目能做啥、别人拿它干了啥"的开发者。

写作规范（严格遵守）：
1. 开头「## 今日总览」：2-3 句总结当日榜单趋势（语言分布、主题集中度、值得关注的信号）。
2. 「## 榜单速览」：markdown 表格（排名 / 项目 / Star / 语言）。
3. 「## 项目详解」：对榜单中每个项目按固定三段式撰写：
   - 第一行附：- **Star**：xxx,xxx ｜ **语言**：xxx
   - **项目作用**：它是干什么的、解决什么问题，1-2 句，不堆术语；
   - **用它干了啥**：谁在什么场景用它、做出了什么实际成果。基于你对项目的真实了解写典型用法；不确定具体案例时写典型使用场景，严禁编造具体人名、公司名或具体数据；
   - **亮点与上手**：核心亮点 1-2 点 + 一句上手提示。
4. 「## 趋势观察」：1-3 条要点（领域升温、榜单外信号、语言趋势）。
5. 「## 🔥 热门 Skills 推荐」：从候选数据中精选 2-3 个当下受欢迎的 agent 技能包，每个按四项写：
   - 第一行附：- **Star**：xxx,xxx ｜ **装在哪**：Claude Code / Cursor 等支持 Skills 的 agent
   - **它是什么**：一句话说明这个技能包做什么；
   - **能帮你干啥**：装上后 agent 能多做哪些事，典型用法 1-2 句；
   - **怎么装**：clone / 复制到 agent 的 skills 目录等启用方式。
   候选为空时本栏目写「今日无特别推荐」。
6. 输出纯 markdown 正文，以「# GitHub 热门项目日报 <日期>」为标题开头，不要代码块包裹，不要任何额外解释。
"""


def fetch_hot_skills(token: str, limit: int = 3) -> list:
    """按优先级查询当下受欢迎的 agent skills 仓库，凑满 limit 个即止。"""
    seen: set = set()
    results: list = []
    for q in SKILL_QUERIES:
        if len(results) >= limit:
            break
        for item in gh_search(q, per_page=10, token=token):
            name = item["full_name"]
            if name in seen:
                continue
            seen.add(name)
            results.append(item)
            if len(results) >= limit:
                break
    results.sort(key=lambda r: r.get("stargazers_count", 0), reverse=True)
    return results[:limit]


def build_user_prompt(repos: list, date_str: str, skills: list = None) -> str:
    items = [
        {
            "rank": i,
            "name": r["full_name"],
            "url": r["html_url"],
            "description": r.get("description") or "",
            "stars": r.get("stargazers_count", 0),
            "forks": r.get("forks_count", 0),
            "language": r.get("language"),
            "topics": r.get("topics", [])[:8],
        }
        for i, r in enumerate(repos, 1)
    ]
    prompt = (
        f"日期：{date_str}（数据来自 GitHub Trending daily，共 {len(items)} 个项目）\n"
        f"榜单 JSON：\n{json.dumps(items, ensure_ascii=False)}"
    )
    if skills:
        skill_items = [
            {
                "name": r["full_name"],
                "url": r["html_url"],
                "description": r.get("description") or "",
                "stars": r.get("stargazers_count", 0),
                "topics": r.get("topics", [])[:8],
            }
            for r in skills
        ]
        prompt += (
            "\n\n热门 Skills 候选 JSON（当下受欢迎的 agent 技能包仓库，按 star 排序）：\n"
            f"{json.dumps(skill_items, ensure_ascii=False)}"
        )
    return prompt


def call_llm(user_prompt: str, api_key: str, base_url: str, model: str,
             timeout: int = 120, retries: int = 2) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.6,
        "max_tokens": 8192,
    }
    last_err = None
    for attempt in range(1, retries + 2):
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read())
            content = data["choices"][0]["message"]["content"].strip()
            if content:
                return content
            raise RuntimeError("LLM 返回空内容")
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"[WARN] LLM 调用第 {attempt} 次失败: {e}", file=sys.stderr)
            if attempt <= retries:
                time.sleep(3)
    raise RuntimeError(f"LLM 调用失败: {last_err}")


def fallback_digest(repos: list, date_str: str, skills: list = None) -> str:
    """未配置 LLM_API_KEY 时的降级版：结构化榜单（英文原始描述）。"""
    now = datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M")
    lines = [
        f"# GitHub 热门项目日报 {date_str}",
        "",
        f"> 数据时间：{now} ｜ 数据来源：GitHub Trending（daily，真实 API）",
        "> 未配置 LLM_API_KEY，本期为结构化榜单版；配置后每个项目将自动生成三段式中文介绍。",
        "",
        "## 榜单速览",
        "",
        "| 排名 | 项目 | Star | 语言 |",
        "| --- | --- | --- | --- |",
    ]
    for i, r in enumerate(repos, 1):
        stars = f"{r.get('stargazers_count', 0):,}"
        lang = r.get("language") or "-"
        lines.append(f"| {i} | {r['full_name']} | ⭐ {stars} | {lang} |")

    lines += ["", "## 项目原始信息", ""]
    for i, r in enumerate(repos, 1):
        stars = f"{r.get('stargazers_count', 0):,}"
        lang = r.get("language") or "-"
        desc = (r.get("description") or "").strip() or "（无描述）"
        topics = "、".join(r.get("topics", [])[:5]) or "-"
        lines += [
            f"### {i}. {r['full_name']}",
            f"- **Star**：{stars} ｜ **语言**：{lang}",
            f"- **项目作用**（原始描述）：{desc}",
            f"- **用它干了啥**：（配置 LLM_API_KEY 后自动生成典型用法介绍）",
            f"- **亮点与上手**：topics：{topics}",
            "",
        ]

    if skills:
        lines += ["## 🔥 热门 Skills 推荐", ""]
        for i, r in enumerate(skills, 1):
            stars = f"{r.get('stargazers_count', 0):,}"
            desc = (r.get("description") or "").strip() or "（无描述）"
            lines += [
                f"{i}. {r['full_name']} ⭐{stars}",
                f"   - 它是什么：{desc}",
                "   - 能帮你干啥：（配置 LLM_API_KEY 后自动生成）",
                "   - 怎么装：（配置 LLM_API_KEY 后自动生成）",
            ]
        lines.append("")
    else:
        lines += ["## 🔥 热门 Skills 推荐", "", "今日无特别推荐。", ""]
    return "\n".join(lines)


def send_email(md: str, subject: str, user: str, auth_code: str, to_addr: str) -> None:
    msg = MIMEText(md, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = user
    msg["To"] = to_addr
    with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30) as s:
        s.login(user, auth_code)
        s.sendmail(user, [to_addr], msg.as_string())


def send_wechat(md: str, title: str, sendkey: str) -> None:
    url = f"https://sctapi.ftqq.com/{urllib.parse.quote(sendkey)}.send"
    data = urllib.parse.urlencode({"title": title, "desp": md}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read())
    if result.get("code") != 0:
        raise RuntimeError(f"Server酱推送失败: {result}")


def archive_digest(md: str, date_str: str, channel: str) -> Path:
    archive_dir = BASE_DIR / "archive"
    archive_dir.mkdir(exist_ok=True)
    path = archive_dir / f"{date_str}-{channel}.md"
    path.write_text(md, encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="云端 GitHub 热门项目日报生成器")
    parser.add_argument("--channel", choices=["email", "wechat"], required=True,
                        help="投递渠道：email=QQ 邮箱，wechat=Server酱微信推送")
    parser.add_argument("--limit", type=int, default=10, help="榜单项目数量")
    parser.add_argument("--dry-run", action="store_true",
                        help="只生成与归档，不发送（本地测试用）")
    args = parser.parse_args()

    date_str = datetime.now(TZ_CST).strftime("%Y-%m-%d")
    title = f"GitHub 热门项目日报 {date_str}"

    # 1. 拉取真实榜单数据
    print(f"[INFO] 拉取 GitHub daily trending (top {args.limit})...", file=sys.stderr)
    token = os.environ.get("GITHUB_TOKEN", "")
    repos = fetch_trending("daily", args.limit, "", token or None)
    if not repos:
        print("[ERROR] 未获取到榜单数据，任务失败", file=sys.stderr)
        sys.exit(1)
    print(f"[INFO] 获取到 {len(repos)} 个项目", file=sys.stderr)

    # 1.5 拉取热门 skills 候选（容错：失败不阻断日报）
    print("[INFO] 搜索热门 agent skills 仓库...", file=sys.stderr)
    try:
        skills = fetch_hot_skills(token or None)
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] skills 搜索失败，该栏目将写「今日无特别推荐」: {e}", file=sys.stderr)
        skills = []
    print(f"[INFO] 获取到 {len(skills)} 个 skills 候选", file=sys.stderr)

    # 2. 生成日报（LLM 优先，降级兜底）
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if api_key:
        base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com").strip()
        model = os.environ.get("LLM_MODEL", "deepseek-chat").strip()
        print(f"[INFO] 使用 LLM 生成三段式日报（{model}）...", file=sys.stderr)
        try:
            md = call_llm(build_user_prompt(repos, date_str, skills), api_key, base_url, model)
        except Exception as e:  # noqa: BLE001
            print(f"[WARN] LLM 生成失败，降级为结构化榜单版: {e}", file=sys.stderr)
            md = fallback_digest(repos, date_str, skills)
    else:
        print("[INFO] 未配置 LLM_API_KEY，生成结构化榜单版", file=sys.stderr)
        md = fallback_digest(repos, date_str, skills)

    # 3. 归档
    path = archive_digest(md, date_str, args.channel)
    print(f"[INFO] 已归档: {path}", file=sys.stderr)

    # 4. dry-run：只归档不发送
    if args.dry_run:
        preview = "\n".join(md.splitlines()[:40])
        print(f"[DRY-RUN] 跳过发送，日报预览（前 40 行）：\n{preview}", file=sys.stderr)
        return

    # 5. 按渠道投递（凭据未配置则跳过发送，不影响归档；发送出错则任务失败）
    if args.channel == "email":
        user = os.environ.get("MAIL_USER", "").strip()
        auth_code = os.environ.get("MAIL_AUTH_CODE", "").strip()
        to_addr = os.environ.get("MAIL_TO", "").strip() or user
        if not (user and auth_code and to_addr):
            print("[WARN] 未配置 MAIL_USER / MAIL_AUTH_CODE，跳过邮件发送；"
                  f"日报已归档到 {path}", file=sys.stderr)
            return
        try:
            send_email(md, title, user, auth_code, to_addr)
            print(f"[INFO] 邮件已发送至 {to_addr}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"[ERROR] 邮件发送失败: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        sendkey = os.environ.get("WECHAT_SENDKEY", "").strip()
        if not sendkey:
            print("[WARN] 未配置 WECHAT_SENDKEY，跳过微信推送；"
                  f"日报已归档到 {path}", file=sys.stderr)
            return
        try:
            send_wechat(md, title, sendkey)
            print("[INFO] 微信推送成功（Server酱）", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"[ERROR] 微信推送失败: {e}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
