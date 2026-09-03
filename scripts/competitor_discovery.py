#!/usr/bin/env python3
"""competitor_discovery — 竞品自动发现器 (2026-09-03 用户定稿机制)。

背景: 竞品名单/监控全人工 (competitor-tools.json + comp_01 固定订阅) —
无自动发现。自家 post_store 已有替代/对比需求信号 (实证 reddit+
alternative 231 帖)。本工具: 扫描自家池 → 提取候选工具名 → 判 vibedollar
领域 (Reddit 监控/线索) → 候选清单 (证据帖/提及数) — 【只出候选 — 订阅/
入对比页仍人工确认】(用户定调: 不自动订阅)。

用法 (VPS — 只读 post_store + LLM 判定可选):
  python scripts/competitor_discovery.py                 # 快速 (正则+频次)
  python scripts/competitor_discovery.py --judge         # +LLM 领域判定
  python scripts/competitor_discovery.py --days 90 --min-mentions 2
输出: data/competitor-discovery-{date}.json + 控制台清单

两段:
  ① 信号提取 (无 LLM): 窗口内帖 title/body 匹配 替代/对比 模式 + vibe
     域上下文 (reddit/lead/monitor/mention/scrap/已知竞品名) → 候选名 +
     提及计数 + 证据标题
  ② 领域判定 (--judge, LLM): 对 top 候选逐名判是否 vibedollar 领域
     (Reddit 监控/线索/提及追踪类工具) → 最终清单
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
if _HERE in sys.path:
    sys.path.remove(_HERE)
    sys.path.append(_HERE)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

# 已知竞品/自身 (黑名单 — 已跟踪不需发现)
KNOWN = {"f5bot", "syften", "gummysearch", "lead sleuth", "leadsleuth",
         "redleads", "reddleads", "reddapi", "zyncli", "rankedbyai",
         "nektr", "voris ai", "scalestack", "opiniondeck", "redreach",
         "brand24", "octolens", "reddit monitor", "monitorreddit",
         "vibedollar", "awario", "mention", "brandmention", "socialbee",
         "mentionlytics", "talkwalker", "meltwater"}
# 泛词/噪音 (频率过滤后人工看 — 宁缺勿猜)
STOP = {"alternative", "alternatives", "tool", "tools", "service", "platform",
        "software", "app", "apps", "option", "options", "one", "way", "ways",
        "product", "products", "thing", "things", "site", "website", "page",
        "company", "companies", "business", "solution", "solutions", "people",
        "someone", "anyone", "everyone", "something", "anything", "reddit",
        "redditor", "post", "posts", "comment", "comments", "sub", "subs",
        "group", "groups", "forum", "thread", "threads", "question", "looking",
        "check", "work", "works", "time", "day", "days", "year", "years",
        "month", "months", "price", "pricing", "free", "paid", "help", "best",
        "top", "good", "great", "better", "similar", "current", "original",
        "google", "email", "api", "data", "browser", "extension", "mobile",
        "desktop", "web", "online", "list", "starter", "pro", "enterprise",
        "hello", "thanks", "thank", "please", "yes", "no", "use", "using",
        "used", "get", "got", "make", "made", "start", "just", "really",
        # 动词/代词/冠词/常用 adj (like X 捕获的噪音 — 扩充)
        "i", "it", "me", "my", "we", "our", "us", "you", "your", "they",
        "them", "he", "she", "his", "her", "this", "that", "these", "those",
        "there", "here", "what", "which", "who", "when", "where", "why",
        "how", "so", "if", "then", "than", "but", "not", "no", "well",
        "also", "now", "have", "has", "had", "do", "does", "did", "would",
        "could", "should", "will", "can", "can't", "cant", "don't", "dont",
        "want", "need", "know", "think", "feel", "say", "said", "see", "look",
        "found", "find", "tell", "make", "doing", "going", "getting", "let",
        "like", "love", "hate", "say", "house", "big", "small", "old", "new",
        "another", "other", "first", "last", "same", "whole", "few", "many",
        "much", "some", "any", "each", "every", "both", "all", "still",
        # v4: 冠词/助动词/填充 (垃圾词淹没实证: the 15/maybe/being/having)
        "the", "a", "an", "being", "having", "maybe", "perhaps", "probably",
        "actually", "currently", "basically", "really", "tiktok", "zesty",
        "going", "getting", "using", "trying", "looking", "wondering",
        "seems", "sound", "sounds", "appears", "felt", "feels", "seemed"}
# 域上下文 (v5 收紧): 帖须含已知竞品名 或 明确域短语 — 去掉单字 lead/monitor/
# track 的多义误入 (aircraft lead time/aesthetic 实证)
VIBE_CTX = ("reddit monitoring", "reddit monitor", "mention tracking",
            "mention monitor", "monitor reddit", "monitor subreddit",
            "subreddit monitor", "lead gen", "leadgen",
            "f5bot", "gummysearch", "syften", "leadsleuth", "redleads",
            "reddapi", "awario", "mentionlytics", "brand24", "octolens")

# 替代/对比模式 → 候选名 — v5: 去裸 like/vs (口语 'like him'/'vs anime'
# 垃圾主源) — 保留高精度: alt-to / X-alternative / tool like / 锚定已知
PATTERNS = [
    re.compile(r"(?:alternative|alternatives|replacement)\s+(?:to|for)\s+([A-Za-z][A-Za-z0-9_.\- ]{0,30})"),
    re.compile(r"([A-Za-z][A-Za-z0-9_.\-]{1,24})\s+(?:alternative|alternatives|replacement)"),
    re.compile(r"\b(?:tool|service|platform)\s+like\s+([A-Za-z][A-Za-z0-9_.\-]{1,24})"),
]
# v4 锚定 (已知竞品名比对侧 — 被拿来与 F5Bot/GummySearch 对比的另一方通常
# 也是工具 — 高精度候选): "<X> alternative to f5bot" / "f5bot vs <X>" 等
_KNOWN_SORTED = sorted([k for k in KNOWN if len(k) >= 3],
                       key=len, reverse=True)
_KNOWN_RE = "|".join(re.escape(k) for k in _KNOWN_SORTED)
ANCHORED_PATTERNS = [
    re.compile(r"([A-Za-z0-9][A-Za-z0-9_.\- ]{1,34}?)\s+(?:alternative|alternatives|replacement)\s+(?:to|for)\s+(?:" + _KNOWN_RE + r")"),
    re.compile(r"(?:" + _KNOWN_RE + r")\s+(?:alternative|alternatives)\s+(?:to|for)?\s*([A-Za-z0-9][A-Za-z0-9_.\- ]{1,34}?)"),
    re.compile(r"(?:" + _KNOWN_RE + r")\s+vs(?:\.)?\s+([A-Za-z0-9][A-Za-z0-9_.\- ]{1,34}?)"),
]

JUDGE_PROMPT = """你是竞品识别器。判断候选工具名是否属于 vibedollar 的竞品领域:
vibedollar = Reddit 监控/线索工具 (监测 Reddit 上谁在讨论你的产品/需求 —
类似 F5Bot/Syften/GummySearch/LeadSleuth)。
候选 + 它被 Reddit 用户提及的上下文 (替代/对比请求)。
输出 JSON: {"is_competitor": true|false, "domain": "reddit-monitor|lead-gen|
social-listening|other", "reason": "一句话"} — reason 英文。"""


def _fetch_rows(days: int, limit: int = 6000) -> list[dict]:
    from vibedollar_v2.pipeline.db import db_conn
    c = db_conn()
    try:
        rows = c.execute(
            "SELECT title, body, url, created_utc FROM post_store "
            "WHERE created_utc > ? AND (LOWER(title) LIKE '%alternative%' "
            "OR LOWER(body) LIKE '%alternative%' "
            "OR LOWER(title) LIKE '% like %' OR LOWER(body) LIKE '% like %' "
            "OR LOWER(title) LIKE '% vs %' OR LOWER(body) LIKE '% vs %' "
            "OR LOWER(title) LIKE '%replacement%' OR LOWER(body) LIKE "
            "'%replacement%') ORDER BY created_utc DESC LIMIT ?",
            (int(time.time()) - days * 86400, int(limit))).fetchall()
    finally:
        c.close()
    return [{"title": str(r[0] or ""), "body": str(r[1] or "")[:2000],
             "url": str(r[2] or ""), "utc": int(r[3] or 0)} for r in rows]


def _in_vibe_ctx(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in VIBE_CTX)


def _norm_name(name: str) -> str:
    n = re.sub(r"\s+", " ", name.strip())
    n = re.sub(r"[.']+$", "", n).strip()
    low = n.lower()
    if not n or low in STOP or low in KNOWN:
        return ""
    if len(n) < 3 or len(n) > 40:
        return ""
    # 宽松保留 (大小写不敏感捕获) — 词典词噪音由频次排序 + LLM 判定 + 人工
    # 清单过滤 (宁缺勿猜 — 发现只出候选)
    return low


def extract(days: int, min_mentions: int, limit: int,
            anchored_only: bool = False) -> dict:
    rows = _fetch_rows(days, limit)
    patterns = ANCHORED_PATTERNS if anchored_only else PATTERNS + ANCHORED_PATTERNS
    mentions: Counter = Counter()
    evidence: dict = defaultdict(list)
    for r in rows:
        text = f"{r['title']}\n{r['body']}"
        if not _in_vibe_ctx(text):
            continue
        found = set()
        for pat in patterns:
            for m in pat.findall(text):
                nm = _norm_name(m)
                if nm:
                    found.add(nm.lower())
        for nm in found:
            mentions[nm] += 1
            if len(evidence[nm]) < 3:
                evidence[nm].append({"title": r["title"][:120],
                                     "url": r["url"][:160],
                                     "utc": r["utc"]})
    cands = {n: {"mentions": c, "evidence": evidence[n]}
             for n, c in mentions.items()
             if c >= min_mentions}
    ranked = sorted(cands.items(), key=lambda x: -x[1]["mentions"])
    return {"scanned": len(rows), "candidates": [
        {"name": n, **v} for n, v in ranked]}


def _judge(name: str, ev: list[dict]) -> dict:
    """LLM 领域判定 (单名一次调用 — 宁缺勿猜 — 非领域剔除)。"""
    from email_drafter import _llm_generate_text, _get_deepseek_key
    _get_deepseek_key()
    samples = "\n".join(f"- {e['title']}" for e in ev[:3]) or "—"
    ctx = (f"候选工具: {name}\n被 Reddit 用户提及的上下文:\n{samples}\n\n"
           f"输出 JSON:")
    text = _llm_generate_text(JUDGE_PROMPT, ctx, max_tokens=200)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"is_competitor": False, "reason": "parse fail"}
    try:
        return json.loads(m.group())
    except Exception:  # noqa: BLE001
        return {"is_competitor": False, "reason": "parse fail"}


def main() -> None:
    ap = argparse.ArgumentParser(description="竞品自动发现器 (只出候选)")
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--min-mentions", type=int, default=2)
    ap.add_argument("--limit", type=int, default=6000)
    ap.add_argument("--judge", action="store_true",
                    help="LLM 领域判定 (top 候选 — 成本可控)")
    ap.add_argument("--judge-top", type=int, default=15)
    ap.add_argument("--anchored", action="store_true",
                    help="锚定-only (已知竞品比对侧 — 高精度 — 提及≥1)")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    mm = args.min_mentions
    print(f"扫描 post_store 近 {args.days} 天替代/对比信号"
          + (" (锚定-only)" if args.anchored else "") + "...")
    res = extract(args.days, 1 if args.anchored else mm, args.limit,
                  anchored_only=args.anchored)
    print(f"扫描帖 {res['scanned']} | 候选 {len(res['candidates'])} "
          f"(提及≥{1 if args.anchored else mm})")
    final = res["candidates"]
    if args.judge and final:
        print(f"LLM 领域判定 top {args.judge_top}...")
        judged = []
        for cd in final[:args.judge_top]:
            j = _judge(cd["name"], cd["evidence"])
            cd["verdict"] = j
            print(f"  {'✅' if j.get('is_competitor') else '⏭️'} {cd['name']:<24} "
                  f"提及 {cd['mentions']} | {j.get('domain','')} | "
                  f"{str(j.get('reason',''))[:50]}")
            if j.get("is_competitor"):
                judged.append(cd)
        final = judged
        print(f"判定为竞品领域: {len(final)} 个")
    for cd in final[:25]:
        print(f"  • {cd['name']} (提及 {cd['mentions']})")
        for e in cd["evidence"][:2]:
            print(f"      - {e['title'][:90]}")
    out = args.out or os.path.join(
        ROOT, "data", f"competitor-discovery-{time.strftime('%Y%m%d')}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "days": args.days, "judged": args.judge,
                   "candidates": final}, f, ensure_ascii=False, indent=1)
    print(f"\n候选清单 → {out}")


if __name__ == "__main__":
    main()
