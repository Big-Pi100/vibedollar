"""[已退役 2026-09-12 · 可作重建入口] P3 行业种子词: 每行业 LLM 生成候选 → fts 验证 → industry_keywords (2026-08-25)。

2026-09-12 (owner 定调「都清理」): 行业词链 (industries/industry_keywords/
product_industries) 已从生产库清理 —— 唯一消费方帖驱动 post_driven_match 自
2026-08-28 起 `if False`。本脚本保留为**重建入口** (它自己 CREATE TABLE)：
阶段 3 若恢复该链，按 seed_words → map_products → optimize_industry_words 顺序跑。
见 docs/pg-schema-producers-consumers-20260912.md §4.7。

用法: python seed_words.py [--industry social-media-scheduling] [--batch 5] [--dry-run]
数据流:
  行业矩阵 (docs/industry-matrix) → 种子词 LLM (批量) → post_store fts 验证
  → 命中>0 保留 + 30% 兜底 → industry_keywords (source='seed')
"""
import json
import os

# W3 (2026-08-25): 显式 PG 模式 (防环境未设默认 sqlite 写旧库)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
import re
import sqlite3
import subprocess
import sys
import time

ROOT = "/opt/vibedollar"
DB = os.environ.get("VIBEDOLLAR_DB", f"{ROOT}/data/mcp_store.db")
sys.path.insert(0, ROOT)
# 2026-08-25 G1 修复: 双后端 (PG 模式写 PG — 行业词持续生成进生产库)
from vibedollar_v2.pipeline.db import db_conn, is_pg

# 核心 60 行业 (从行业矩阵提取: 行业名 + 词示例)
INDUSTRIES = {
    "social-media-scheduling": "schedule posts, content calendar, social media scheduler, auto post, social content planning",
    "ai-writing-assistant": "ai copywriting, content generation, ai writer, blog writing tool, copy generator",
    "crm-small-business": "manage leads, customer follow-up, crm for small business, lead tracking, contact management",
    "project-management": "task management, team workflow, project tracking, kanban board, team collaboration",
    "email-marketing": "email campaigns, newsletter tool, email automation, drip campaign, email deliverability",
    "form-builder": "create forms, collect responses, form builder, survey form, online form",
    "web-analytics": "website traffic, user behavior, analytics tool, page views, conversion tracking",
    "payment-processing": "accept payments, checkout, payment gateway, subscription billing, invoice payment",
    "recruitment-ats": "hiring software, applicant tracking, job posting, candidate pipeline, resume screening",
    "design-tools": "graphic design, ui design, design tool, mockup, logo design",
    "code-review": "code quality, pull request, code review tool, static analysis, ci pipeline",
    "customer-support": "helpdesk, ticket system, customer support tool, live chat, support inbox",
    "accounting": "bookkeeping, invoicing, accounting software, expense tracking, tax preparation",
    "hr-management": "payroll, employee onboarding, hr software, time tracking, performance review",
    "elearning": "online courses, lms, course platform, elearning, training software",
    "fitness-app": "workout tracking, nutrition app, fitness app, gym app, meal plan",
    "ecommerce": "online store, shopify alternative, ecommerce platform, product listing, cart",
    "legal-docs": "contract, legal advice, legal document, terms of service, nda template",
    "consulting-tools": "client management, proposals, consulting software, engagement tracking, deliverable",
    "freelance-mgmt": "invoice clients, freelance tool, client work, freelance billing, project invoicing",
    "video-editing": "video editing, video creation, editing software, video tool, clip editor",
    "podcast-hosting": "podcast publishing, podcast hosting, podcast distribution, episode, rss feed",
    "newsletter": "newsletter publishing, newsletter tool, email newsletter, substack alternative, mailing list",
    "link-in-bio": "social link, link in bio, linktree alternative, bio page, social profile",
    "chatbot": "chatbot builder, conversational ai, chatbot, ai assistant, automated chat",
    "landing-page": "landing page builder, conversion page, landing page, sales page, lead capture",
    "screenshot-api": "screenshot api, image generation, screenshot tool, image capture, url to image",
    "pdf-tools": "pdf editor, pdf conversion, pdf tool, document merge, pdf merge",
    "password-manager": "password security, password manager, password vault, 2fa, credential",
    "backup": "data backup, cloud backup, backup solution, disaster recovery, file backup",
    "monitoring": "server monitoring, uptime, alerting, infrastructure monitoring, health check",
    "cdn": "content delivery, cdn, website speed, edge network, caching",
    "database-service": "managed database, postgres hosting, database as service, sql hosting, db management",
    "hosting": "web hosting, vps, server hosting, website deployment, cloud hosting",
    "domain": "domain registration, dns, domain name, custom domain, domain management",
    "seo-tool": "seo tool, keyword research, rank tracking, backlink, on page seo",
    "social-analytics": "social media insights, social analytics, engagement metrics, follower growth, social reporting",
    "influencer": "influencer marketing, creator partnerships, sponsored content, brand deals, creator platform",
    "affiliate": "affiliate program, affiliate management, commission tracking, partner marketing, referral links",
    "referral": "refer a friend, referral program, viral loop, referral tracking, customer referral",
    "customer-feedback": "customer feedback, survey, nps, feedback collection, voice of customer",
    "onboarding": "product onboarding, user activation, onboarding flow, first time user, activation rate",
    "saas-boilerplate": "saas boilerplate, startup template, nextjs template, saas starter, launch fast",
    "api-testing": "api testing, api test tool, postman alternative, rest testing, endpoint test",
    "docs-tool": "documentation tool, knowledge base, docs site, technical writing, wiki",
    "note-taking": "notes app, second brain, note taking, knowledge management, personal wiki",
    "automation": "workflow automation, task automation, zapier alternative, no code automation, business automation",
    "ai-image": "ai image generation, ai art, image generator, text to image, ai design",
    "ai-video": "ai video generation, video ai, avatar video, text to video, ai animation",
    "ai-voice": "tts, voice cloning, text to speech, ai voice, voice generation",
    "transcription": "speech to text, transcription, audio to text, meeting notes, subtitle generation",
    "translation": "language translation, translator, localization, multilingual, translate tool",
    "local-marketing": "local seo, google business, local marketing, small business marketing, local listing",
    "scheduling": "appointment scheduling, booking, calendar, meeting scheduler, online booking",
    "invoicing-freelance": "invoice freelancer, billing tool, freelance invoice, payment reminder, time billing",
    "expense-tracking": "expense tracking, finance app, budget tool, money management, expense report",
    "stock-photo": "stock photos, image licensing, stock api, royalty free, photo marketplace",
    "typography": "fonts, typography, font tool, type design, font pairing",
    "ab-testing": "a/b testing, experiment, conversion optimization, split test, experiment tool",
    "survey": "survey tool, polls, market research, questionnaire, form survey",
    # R35 (2026-08-27 候选质量阶段 3): 非 SaaS 向行业扩充 — 覆盖
    # 无行业可映射的存量产品 (PlayHub 多人游戏/UntilFire 理财/Partykin
    # 聚会/Flower Wand AR 玩具/AdmissionsOS 升学/T-Shirt 印花/网络工具)
    "gaming": "game discovery, multiplayer games, party games, game night, co-op games, board games",
    "fintech-personal-finance": "personal finance, budgeting app, passive income tracking, savings app, money management, expense planner",
    "event-planning": "party planning, event planning, birthday party, surprise party, event checklist, party ideas",
    "toys-ar": "ar toys, kids toys, interactive toys, smart toys, toy reviews, educational toys",
    "education-admissions": "college admissions, university application, scholarship search, student application, admission essay, study abroad",
    "print-on-demand": "t-shirt design, print on demand, custom merch, shirt printing, design upload, merch store",
    "network-ip-tools": "ip address lookup, network tools, domain lookup, dns tools, whois, ip checker",
}


def _llm(prompt, key=None):
    """DeepSeek 调用 (生产 .env key)。"""
    import urllib.request
    api = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api:
        # 读 .env
        env = open(f"{ROOT}/.env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    if not api:
        return []
    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7, "max_tokens": 2000,
    }).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.loads(r.read())
    text = d["choices"][0]["message"]["content"]
    # 提取词: 按行拆分 (LLM 每行一个), 兼容逗号分隔
    out = []
    for line in text.lower().splitlines():
        for w in re.split(r"[,\n\r]+", line):
            w = w.strip().strip(".-*#0123456789")
            if 3 <= len(w) <= 50 and " " not in w.strip() and w not in out \
                    and not w.startswith(("the ", "a ", "how ")):
                out.append(w)
            elif 3 <= len(w) <= 60 and " " in w and w not in out and not w.startswith(("the ", "a ")):
                out.append(w)
    return out[:200]


def _fts_hit(kw):
    """post_store 命中数 (双后端: PG tsv@@ / SQLite FTS5)。"""
    c = db_conn()
    try:
        try:
            if is_pg():
                n = c.execute(
                    "SELECT COUNT(*) FROM post_store WHERE tsv @@ websearch_to_tsquery('english', %s)",
                    (kw,)).fetchone()[0]
            else:
                n = c.execute(
                    "SELECT COUNT(*) FROM post_store_fts WHERE post_store_fts MATCH ?",
                    (f'"{kw}"',)).fetchone()[0]
        except Exception:
            n = 0
        return n
    finally:
        c.close()


def gen_industry(name, prompt_words, dry_run=False):
    """单行业: LLM 生成 200 词 → fts 验证 → 保留。"""
    prompt = (f"List 200 short keyword phrases that Reddit users would type when "
              f"looking for a tool that does: {prompt_words}. "
              f"Use natural Reddit phrasing, lowercase, 2-4 words each, one per line. "
              f"Do NOT include: 'vs', 'self-hosted', 'open source alternative' comparisons.")
    words = _llm(prompt)
    if not words:
        return 0, 0
    hits = [(w, _fts_hit(w)) for w in words[:150]]
    keep = [(w, n) for w, n in hits if n > 0]
    # 30% 兜底
    if len(keep) < 10:
        quota = max(10, int(len(hits) * 0.3))
        keep = hits[:quota]
    if dry_run:
        print(f"  [dry] {name}: 生成 {len(words)} | 验证命中 {len(keep)} | 样本: {[w for w,_ in keep[:3]]}")
        return len(keep), len(words)
    c = db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS industry_keywords (
        industry_id INTEGER NOT NULL, kw TEXT NOT NULL, source TEXT DEFAULT 'seed',
        hit_count INTEGER DEFAULT 0, status TEXT DEFAULT 'active',
        PRIMARY KEY (industry_id, kw))""")
    c.execute("""CREATE TABLE IF NOT EXISTS industries (
        industry_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, created_at TEXT)""")
    c.execute("INSERT OR IGNORE INTO industries (name, created_at) VALUES (?,?)",
              (name, time.strftime("%Y-%m-%d %H:%M:%S")))
    iid = c.execute("SELECT industry_id FROM industries WHERE name=?", (name,)).fetchone()[0]
    for w, n in keep:
        c.execute("INSERT OR IGNORE INTO industry_keywords (industry_id, kw, source, hit_count) VALUES (?,?,?,?)",
                  (iid, w, "seed", n))
    c.commit()
    c.close()
    return len(keep), len(words)


if __name__ == "__main__":
    args = sys.argv[1:]
    dry = "--dry-run" in args
    only = None
    if "--industry" in args:
        only = args[args.index("--industry") + 1]
    batch = int(args[args.index("--batch") + 1]) if "--batch" in args else 5
    items = [(k, v) for k, v in INDUSTRIES.items() if not only or k == only]
    total_keep = total_gen = 0
    print(f"行业种子词: {len(items)} 个行业 (dry={dry})")
    for i, (name, words) in enumerate(items[:batch]):
        k, g = gen_industry(name, words, dry)
        total_keep += k
        total_gen += g
        if not dry:
            time.sleep(1)
    print(f"完成: 保留 {total_keep} / 生成 {total_gen} 词")
