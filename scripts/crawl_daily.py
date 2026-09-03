#!/usr/bin/env python3
"""crawl_daily — 官网爬虫抓取统计 → marketing.db crawl_daily 表 (控制台趋势数据源)。

数据源: /var/log/nginx/access.log{,.[0-9],.[0-9]*.gz} — logrotate daily rotate 14 +
delaycompress ≈ 15-16 天可回溯。每次运行全量扫描所有日志文件 (幂等 upsert)，
cron 每日 00:10 运行即可持续积累 (文件小, 全量秒级)。

Bot 分类 (SEO / GEO 双轨 — 2026-09-03 控制台趋势版):
  SEO : Googlebot / Bingbot
  GEO : GPTBot / OAI-SearchBot / ClaudeBot / anthropic-ai / PerplexityBot /
        Bytespider / Google-Extended / CCBot
列: date(主键) total google bing gpt claude perplexity bytespider other_ai human

用法: python crawl_daily.py [--db PATH]
"""
import argparse
import gzip
import glob
import os
import re
import sqlite3
import sys
import time

DB = "/opt/vibedollar/marketing/marketing.db"
LOG_GLOB = "/var/log/nginx/access.log*"

# UA 子串 → 分类键
UA_MAP = [
    ("Googlebot", "google"),
    ("Bingbot", "bing"),
    ("GPTBot", "gpt"),
    ("OAI-SearchBot", "gpt"),
    ("ClaudeBot", "claude"),
    ("anthropic-ai", "claude"),
    ("PerplexityBot", "perplexity"),
    ("Bytespider", "bytespider"),
    ("Google-Extended", "gext"),
    ("CCBot", "ccbot"),
]

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

LINE_RE = re.compile(r"\[(\d{2})/([A-Za-z]{3})/(\d{4}):")
UA_RE = re.compile(r'"([^"]*)"\s*$')


def _date_of(line: str) -> str | None:
    m = LINE_RE.search(line)
    if not m:
        return None
    try:
        return "%s-%02d-%s" % (m.group(3), MONTHS[m.group(2)], m.group(1))
    except KeyError:
        return None


def _classify(ua: str) -> str:
    low = ua.lower()
    for frag, key in UA_MAP:
        if frag.lower() in low:
            return key
    return ""


def _iter_logs():
    """按时间旧→新产出 (logrotate 压缩延迟: access.log.N 为 N-1 天前, gz 同理)。"""
    paths = sorted(glob.glob(LOG_GLOB))
    # access.log (今天) 最后处理
    plain = [p for p in paths if not p.endswith(".gz")]
    gz = [p for p in paths if p.endswith(".gz")]
    for p in plain + gz:
        try:
            if p.endswith(".gz"):
                with gzip.open(p, "rt", errors="ignore") as f:
                    for line in f:
                        yield line
            else:
                with open(p, errors="ignore") as f:
                    for line in f:
                        yield line
        except Exception as e:  # noqa: BLE001
            print(f"warn: {p}: {e}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    args = ap.parse_args()

    agg: dict[str, dict[str, int]] = {}
    n = 0
    for line in _iter_logs():
        d = _date_of(line)
        if not d:
            continue
        n += 1
        bucket = agg.setdefault(d, {})
        bucket["total"] = bucket.get("total", 0) + 1
        m = UA_RE.search(line)
        ua = m.group(1) if m else ""
        key = _classify(ua)
        if key:
            bucket[key] = bucket.get(key, 0) + 1
            bucket["bots"] = bucket.get("bots", 0) + 1
        else:
            bucket["human"] = bucket.get("human", 0) + 1

    if not agg:
        print("no log lines parsed")
        return 1

    conn = sqlite3.connect(args.db, timeout=30)
    conn.execute("""CREATE TABLE IF NOT EXISTS crawl_daily (
        date TEXT PRIMARY KEY,
        total INTEGER DEFAULT 0,
        google INTEGER DEFAULT 0,
        bing INTEGER DEFAULT 0,
        gpt INTEGER DEFAULT 0,
        claude INTEGER DEFAULT 0,
        perplexity INTEGER DEFAULT 0,
        bytespider INTEGER DEFAULT 0,
        gext INTEGER DEFAULT 0,
        ccbot INTEGER DEFAULT 0,
        other_ai INTEGER DEFAULT 0,
        human INTEGER DEFAULT 0,
        bots INTEGER DEFAULT 0,
        updated_at TEXT
    )""")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for d in sorted(agg):
        b = agg[d]
        conn.execute(
            """INSERT INTO crawl_daily (date,total,google,bing,gpt,claude,perplexity,
               bytespider,gext,ccbot,other_ai,human,bots,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(date) DO UPDATE SET
                 total=excluded.total, google=excluded.google, bing=excluded.bing,
                 gpt=excluded.gpt, claude=excluded.claude, perplexity=excluded.perplexity,
                 bytespider=excluded.bytespider, gext=excluded.gext, ccbot=excluded.ccbot,
                 other_ai=excluded.other_ai, human=excluded.human, bots=excluded.bots,
                 updated_at=excluded.updated_at""",
            (d, b.get("total", 0), b.get("google", 0), b.get("bing", 0),
             b.get("gpt", 0), b.get("claude", 0), b.get("perplexity", 0),
             b.get("bytespider", 0), b.get("gext", 0), b.get("ccbot", 0),
             b.get("other_ai", 0), b.get("human", 0), b.get("bots", 0), now))
    conn.commit()
    rows = conn.execute("SELECT COUNT(*) FROM crawl_daily").fetchone()[0]
    conn.close()
    print(f"parsed {n} lines -> {len(agg)} days aggregated (table total {rows})")
    for d in sorted(agg)[-5:]:
        b = agg[d]
        print(f"  {d}: total={b.get('total',0)} google={b.get('google',0)} "
              f"bing={b.get('bing',0)} gpt={b.get('gpt',0)} "
              f"claude={b.get('claude',0)} bytespider={b.get('bytespider',0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
