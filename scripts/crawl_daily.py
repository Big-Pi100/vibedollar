#!/usr/bin/env python3
"""crawl_daily — 官网请求分类统计 → marketing.db crawl_daily 表 (控制台趋势数据源)。

数据源: /var/log/nginx/access.log{,.[0-9],.[0-9]*.gz} — logrotate daily rotate 14 +
delaycompress ≈ 15-16 天可回溯。每次运行全量扫描所有日志文件 (幂等 upsert)，
cron 每日 00:10 运行即可持续积累 (文件小, 全量秒级)。

分类 (2026-09-03 v3 — 修正: 原 human 列把扫描器/curl/攻击探测算作真人 — 误导;
v3 把 browser 拆为 hits 与 visitors):
  SEO   : Googlebot / Bingbot (传统搜索引擎)
  GEO   : GPTBot / OAI-SearchBot / ClaudeBot / anthropic-ai / PerplexityBot /
          Bytespider / Google-Extended / CCBot (AI 引擎/训练爬虫)
  other_ai: 其他已知爬虫 (Semrush/Ahrefs/Yandex/Baidu/Applebot/facebook 等)
  scanner: 扫描器/工具/攻击探测 (curl/python-requests/Go-http/zgrab/Censys/
          credhunt/libredtail/research-scan 等 UA, 或 .env/.git/wp-/install.php
          等攻击路径, 或 UA 为裸 URL) — 剔除, 不计真人
  browser_hits   : 浏览器指纹 UA 请求行数 (Chrome/Safari/Firefox/Edge, 含 /ops/)
  browser_visitors: 剔 /ops/ 控制台路径后按 IP 去重的浏览器请求数 (≈官网独立访客,
                     CF 回源下界近似 — 缓存命中不在此日志)
  unknown: 其余 (空 UA/TLS 垃圾等)

列: date(主键) total google bing gpt claude perplexity bytespider gext ccbot
    other_ai scanner browser_hits browser_visitors unknown bots updated_at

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

# 已知 bot UA 子串 → 分类键 (顺序即优先级; 必须放 scanner 之前)
BOT_UA = [
    # SEO
    ("Googlebot", "google"), ("bingbot", "bing"), ("BingPreview", "bing"),
    # GEO / AI
    ("GPTBot", "gpt"), ("OAI-SearchBot", "gpt"),
    ("ClaudeBot", "claude"), ("anthropic-ai", "claude"), ("Claude-Web", "claude"),
    ("PerplexityBot", "perplexity"),
    ("Bytespider", "bytespider"),
    ("Google-Extended", "gext"),
    ("CCBot", "ccbot"),
    # 其他已知爬虫 → other_ai
    ("SemrushBot", "other_ai"), ("AhrefsBot", "other_ai"), ("MJ12bot", "other_ai"),
    ("DotBot", "other_ai"), ("YandexBot", "other_ai"), ("YandexImages", "other_ai"),
    ("Baiduspider", "other_ai"), ("PetalBot", "other_ai"), ("Applebot", "other_ai"),
    ("facebookexternalhit", "other_ai"), ("Facebot", "other_ai"),
    ("Amazonbot", "other_ai"), ("DuckDuckBot", "other_ai"),
    ("LinkedInBot", "other_ai"), ("Twitterbot", "other_ai"),
    ("ia_archiver", "other_ai"), ("archive.org_bot", "other_ai"),
    ("Sogou", "other_ai"), ("360Spider", "other_ai"), ("Barkrowler", "other_ai"),
    ("DataForSeoBot", "other_ai"), ("SeznamBot", "other_ai"), ("Slurp", "other_ai"),
]

# 扫描器/工具 UA 子串 → scanner
SCANNER_UA = [
    "curl", "wget", "python-requests", "python-urllib", "python-httpx",
    "go-http-client", "zgrab", "censysinspect", "masscan", "nmap",
    "credhunt", "opendirme", "libredtail-http", "research-scan", "sqlmap",
    "nikto", "nuclei", "httpx", "whatweb", "wpscan", "fofa", "okhttp",
    "axios", "node-fetch", "fasthttp", "java/", "libwww-perl", "scrapy",
    "aria2", "internetmeasurement", "mtr-data", "l9explore", "maubot",
    "pandalytics", "xenu", "teleport", "blackwidow", "netsparker",
]

# 攻击/探测路径特征 → scanner (无论 UA; 需小写包含)
BAD_PATH = [
    "/.env", "/.git", "/wp-", "/wp-admin", "/wp-login", "install.php",
    "/config/", "/view/", "/webui/", "/sdk/", "/v1/models", "/actuator",
    "/phpmyadmin", "/shell", "/cgi-bin", "xmlrpc", "/console", "/manager",
    "login.php", ".aws", "/backup", "/.ssh", "cmd.php", "/eval", "/boaform",
]

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

LINE_RE = re.compile(r"\[(\d{2})/([A-Za-z]{3})/(\d{4}):")
UA_RE = re.compile(r'"([^"]*)"\s*$')
REQ_RE = re.compile(r'"([A-Z]+) ([^ "]+) HTTP')


def _date_of(line: str) -> str | None:
    m = LINE_RE.search(line)
    if not m:
        return None
    try:
        return "%s-%02d-%s" % (m.group(3), MONTHS[m.group(2)], m.group(1))
    except KeyError:
        return None


def _classify(line: str) -> str:
    """返回分类键: bot 键 / browser / scanner / unknown。"""
    m = UA_RE.search(line)
    ua = (m.group(1) if m else "").strip()
    low_ua = ua.lower()
    # 1. 已知 bot (最高优先 — 避免 Googlebot 抓 wp-login 被误判 scanner)
    for frag, key in BOT_UA:
        if frag.lower() in low_ua:
            return key
    # 2. 攻击/探测路径 (先于 UA — 伪装浏览器 UA 的攻击也拦)
    rq = REQ_RE.search(line)
    path = (rq.group(2) if rq else "").lower()
    if any(b in path for b in BAD_PATH):
        return "scanner"
    # 3. 扫描器/工具 UA
    if any(s in low_ua for s in SCANNER_UA):
        return "scanner"
    # 4. UA 为裸 URL (攻击探测常见: UA=http://target/...)
    if ua.startswith("http://") or ua.startswith("https://"):
        return "scanner"
    # 5. 浏览器指纹 (需 Mozilla 前缀 + 浏览器 token)
    if "mozilla" in low_ua:
        if any(t in ua for t in ("Chrome", "Safari", "Firefox", "Edg/",
                                 "OPR/", "CriOS", "FxiOS")):
            return "browser"
    # 6. 其余 (空 UA / TLS 垃圾 / 未知) — 不计真人
    return "unknown"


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
    visitors: dict[str, set] = {}   # date -> set(ip) — browser 且非 /ops/
    n = 0
    for line in _iter_logs():
        d = _date_of(line)
        if not d:
            continue
        n += 1
        bucket = agg.setdefault(d, {})
        bucket["total"] = bucket.get("total", 0) + 1
        key = _classify(line)
        bucket[key] = bucket.get(key, 0) + 1
        if key == "browser":
            # browser_hits 已计入 bucket; browser_visitors: 剔 /ops/ 控制台 + 按 IP 去重
            try:
                ip = line.split(None, 1)[0]
            except Exception:  # noqa: BLE001
                ip = ""
            rq = REQ_RE.search(line)
            path = (rq.group(2) if rq else "") or ""
            if ip and not path.startswith("/ops"):
                visitors.setdefault(d, set()).add(ip)

    if not agg:
        print("no log lines parsed")
        return 1

    conn = sqlite3.connect(args.db, timeout=30)
    # v3 schema (2026-09-03): browser → browser_hits + browser_visitors (IP 去重,
    # 剔 /ops/ 控制台) — 旧表缺列即重建
    cols = [r[1] for r in conn.execute("PRAGMA table_info(crawl_daily)").fetchall()]
    if "browser_visitors" not in cols:
        conn.execute("DROP TABLE IF EXISTS crawl_daily")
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
        scanner INTEGER DEFAULT 0,
        browser_hits INTEGER DEFAULT 0,
        browser_visitors INTEGER DEFAULT 0,
        unknown INTEGER DEFAULT 0,
        bots INTEGER DEFAULT 0,
        updated_at TEXT
    )""")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    bot_keys = ("google", "bing", "gpt", "claude", "perplexity",
                "bytespider", "gext", "ccbot", "other_ai")
    for d in sorted(agg):
        b = agg[d]
        nb = sum(b.get(k, 0) for k in bot_keys)
        conn.execute(
            """INSERT INTO crawl_daily (date,total,google,bing,gpt,claude,perplexity,
               bytespider,gext,ccbot,other_ai,scanner,browser_hits,browser_visitors,
               unknown,bots,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(date) DO UPDATE SET
                 total=excluded.total, google=excluded.google, bing=excluded.bing,
                 gpt=excluded.gpt, claude=excluded.claude, perplexity=excluded.perplexity,
                 bytespider=excluded.bytespider, gext=excluded.gext, ccbot=excluded.ccbot,
                 other_ai=excluded.other_ai, scanner=excluded.scanner,
                 browser_hits=excluded.browser_hits,
                 browser_visitors=excluded.browser_visitors,
                 unknown=excluded.unknown,
                 bots=excluded.bots, updated_at=excluded.updated_at""",
            (d, b.get("total", 0), b.get("google", 0), b.get("bing", 0),
             b.get("gpt", 0), b.get("claude", 0), b.get("perplexity", 0),
             b.get("bytespider", 0), b.get("gext", 0), b.get("ccbot", 0),
             b.get("other_ai", 0), b.get("scanner", 0), b.get("browser", 0),
             len(visitors.get(d, set())), b.get("unknown", 0), nb, now))
    conn.commit()
    rows = conn.execute("SELECT COUNT(*) FROM crawl_daily").fetchone()[0]
    conn.close()
    print(f"parsed {n} lines -> {len(agg)} days aggregated (table total {rows})")
    for d in sorted(agg)[-5:]:
        b = agg[d]
        print(f"  {d}: total={b.get('total',0)} "
              f"browser_hits={b.get('browser',0)} "
              f"browser_visitors={len(visitors.get(d, set()))} "
              f"scanner={b.get('scanner',0)} unknown={b.get('unknown',0)} "
              f"google={b.get('google',0)} gpt={b.get('gpt',0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
