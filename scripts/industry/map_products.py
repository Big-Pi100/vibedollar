"""[已退役 2026-09-12 · 可作重建入口] P3 产品→行业映射 (2026-08-25): 现有订阅 LLM 分类 → product_industries。

2026-09-12 (owner 定调「都清理」): `product_industries` 已从生产库清理 (其唯一
消费方帖驱动 2026-08-28 起 `if False`)。本脚本保留为**重建入口** (自己 CREATE TABLE)。
见 docs/pg-schema-producers-consumers-20260912.md §4.7。

用法: python map_products.py [--batch N] [--dry-run]
以后机制: vibe_subscribe 时自动分类 (本脚本逻辑并入订阅流程)
"""
import json
import os

# W3 (2026-08-25): 显式 PG 模式 (防环境未设默认 sqlite 写旧库)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
import re
import sqlite3
import sys
import time
import urllib.request

ROOT = "/opt/vibedollar"
DB = os.environ.get("VIBEDOLLAR_DB", f"{ROOT}/data/mcp_store.db")
sys.path.insert(0, ROOT)
# 2026-08-25 G1 修复: 双后端 (PG 模式写 PG — 供需映射进生产库)
from vibedollar_v2.pipeline.db import db_conn, is_pg

# 行业 slug 清单 (seed_words.INDUSTRIES keys)
INDUSTRY_SLUGS = ["social-media-scheduling","ai-writing-assistant","crm-small-business",
    "project-management","email-marketing","form-builder","web-analytics","payment-processing",
    "recruitment-ats","design-tools","code-review","customer-support","accounting","hr-management",
    "elearning","fitness-app","ecommerce","legal-docs","consulting-tools","freelance-mgmt",
    "video-editing","podcast-hosting","newsletter","link-in-bio","chatbot","landing-page",
    "screenshot-api","pdf-tools","password-manager","backup","monitoring","cdn",
    "database-service","hosting","domain","seo-tool","social-analytics","influencer",
    "affiliate","referral","customer-feedback","onboarding","saas-boilerplate","api-testing",
    "docs-tool","note-taking","automation","ai-image","ai-video","ai-voice","transcription",
    "translation","local-marketing","scheduling","invoicing-freelance","expense-tracking",
    "stock-photo","typography","ab-testing","survey",
    "gaming","fintech-personal-finance","event-planning","toys-ar",
    "education-admissions","print-on-demand","network-ip-tools"]


def _llm(prompt):
    api = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api:
        env = open(f"{ROOT}/.env").read()
        m = re.search(r"DEEPSEEK_API_KEY=(\S+)", env)
        api = m.group(1) if m else ""
    body = json.dumps({"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.2, "max_tokens": 100}).encode()
    req = urllib.request.Request("https://api.deepseek.com/chat/completions", body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {api}"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]


def classify(product, sd_json, subs=""):
    """LLM 从行业选最匹配 (基于供需分析 sd_json — 2026-08-25 用户定调)。

    订阅第一步就是供需分析 (supply_side/demand_side/core_friction)
    → 供需分析即分类依据 (产品本质+目标客户+痛点) — 比裸描述精准。
    """
    context = product
    if sd_json:
        try:
            sd = json.loads(sd_json)
            ctx = f"{sd.get('supply_side','')} | {sd.get('demand_side','')} | {sd.get('core_friction','')}"
            if ctx.strip(" |"):
                context = f"{product}. Supply: {sd.get('supply_side','')}. Demand: {sd.get('demand_side','')}."
        except Exception:
            pass
    prompt = (f"Context: {context[:500]}\n"
              f"Pick the 1-2 best matching industry from this list (return ONLY slugs comma-separated):\n"
              f"{', '.join(INDUSTRY_SLUGS)}\n"
              # R35 (2026-08-27 候选质量修复 4-②): 无匹配约束 — 原 LLM
              # 无匹配时硬选通用行业 (1/2/57 过度附加 — 30+ 订阅污染
              # 根因) → 允许 null 待补行业 (走 R16 兜底/人工映射)
              f"If NO industry matches, return exactly: null")
    try:
        text = _llm(prompt)
        # R35 4-②: null 解析 — 无匹配行业时不硬选 (防过度附加)
        if text and text.strip().lower().startswith("null"):
            return []
        slugs = [s.strip() for s in text.lower().split(",") if s.strip() in INDUSTRY_SLUGS]
        return slugs[:2]
    except Exception:
        return []


def run_unmapped(batch=5, dry=False):
    """R16 (2026-08-26): 行业映射每日兜底 — 只处理"无 product_industries
    的 products 实体" (全新订阅/products 表实体 — map_products 一次性
    工具后的新实体). 防抖天然 (已映射跳过) + 失败次日重试.
    """
    c = db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS product_industries (
        product_id INTEGER NOT NULL, industry_id INTEGER NOT NULL,
        PRIMARY KEY (product_id, industry_id))""")
    rows = c.execute("""SELECT DISTINCT p.product_id, ps.product, ps.sd_json
        FROM product_subs ps
        JOIN products p ON p.product_id = ps.product_id
        LEFT JOIN product_industries pi ON pi.product_id = p.product_id
        WHERE ps.status='active' AND pi.industry_id IS NULL
        AND ps.product NOT LIKE 'vibedollar%' LIMIT ?""", (batch,)).fetchall()
    done = 0
    for pid, product, sd_json in rows:
        if dry:
            print(f"  [dry] #{pid} {product[:35]}")
            done += 1
            continue
        slugs = classify(product, sd_json or "")
        if not slugs:
            print(f"  ⬜ #{pid} {product[:30]}: 无映射")
            continue
        for slug in slugs:
            iid = c.execute("SELECT industry_id FROM industries WHERE name=?", (slug,)).fetchone()
            if iid:
                c.execute("INSERT OR IGNORE INTO product_industries (product_id, industry_id) VALUES (?,?)",
                          (pid, iid[0]))
        c.commit()
        print(f"  ✅ #{pid} {product[:30]}: → {slugs}")
        done += 1
        time.sleep(0.5)
    c.close()
    print(f"无映射兜底完成: {done} 个")
    return done


def run(batch=10, dry=False):
    c = db_conn()
    c.execute("""CREATE TABLE IF NOT EXISTS product_industries (
        product_id INTEGER NOT NULL, industry_id INTEGER NOT NULL,
        PRIMARY KEY (product_id, industry_id))""")
    # 所有有专属词表的产品
    rows = c.execute("""SELECT DISTINCT p.product_id, ps.product, ps.sd_json FROM product_subs ps
        LEFT JOIN products p ON p.product_id=ps.product_id
        WHERE ps.status='active' AND p.product_id IS NOT NULL
        AND ps.product NOT LIKE 'vibedollar%' LIMIT ?""", (batch,)).fetchall()
    done = 0
    for pid, product, sd_json in rows:
        if dry:
            print(f"  [dry] #{pid} {product[:35]}")
            done += 1
            continue
        slugs = classify(product, sd_json or "")
        if not slugs:
            print(f"  ⬜ #{pid} {product[:30]}: 无映射")
            continue
        for slug in slugs:
            iid = c.execute("SELECT industry_id FROM industries WHERE name=?", (slug,)).fetchone()
            if iid:
                c.execute("INSERT OR IGNORE INTO product_industries (product_id, industry_id) VALUES (?,?)",
                          (pid, iid[0]))
        c.commit()
        print(f"  ✅ #{pid} {product[:30]}: → {slugs}")
        done += 1
        time.sleep(0.5)
    c.close()
    print(f"映射完成: {done} 个")


if __name__ == "__main__":
    args = sys.argv[1:]
    run(batch=int(args[args.index("--batch") + 1]) if "--batch" in args else 10,
        dry="--dry-run" in args)
