#!/usr/bin/env python3
"""gen_emails_by_sub — 邮箱-订阅关联 (email-sub-linkage-fix 第 4/5 步)。

domain JOIN: product_subs.domain ↔ emails.json.domain → emails_by_sub.json
清洗: BLOCK_PATTERNS 滤占位/no-reply (第 5 步)。
输出: data/materials/emails_by_sub.json (已 .gitignore — 邮箱隐私)。

用法:
  python scripts/gen_emails_by_sub.py
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path = [p for p in sys.path if p != str(Path(__file__).resolve().parent)]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "/opt/vibedollar")

OUT = ROOT / "data" / "materials" / "emails_by_sub.json"
EMAILS_FILE = ROOT / "data" / "source_lists" / "emails.json"

# 邮箱清洗 (2026-08-29 第 5 步): 占位/无回复/垃圾
BLOCK_PATTERNS = [
    "email@yourwebsite.com", "vous@exemple.fr", "example@", "name@",
    "your@", "user@", "admin@example", "contact@your", "test@", "info@example",
]
BLOCK_SUBSTR = ["no-reply@", "noreply@", "donotreply@", "no_reply@"]


def _clean_email(email: str) -> bool:
    e = email.lower()
    if any(p in e for p in BLOCK_PATTERNS):
        return False
    if any(p in e for p in BLOCK_SUBSTR):
        return False
    if len(e) > 60 or not re.match(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", e):
        return False
    return True


def main() -> int:
    def _pg(sql: str) -> list[list[str]]:
        r = subprocess.run(["sudo", "-u", "postgres", "psql", "-d",
                            "vibedollar", "-t", "-A", "-F", "|", "-c", sql],
                           capture_output=True, text=True)
        return [ln.split("|") for ln in r.stdout.strip().splitlines()
                if ln.strip()]

    # 订阅 domain (active + 非空)
    subs = _pg("SELECT id, product, domain FROM product_subs "
               "WHERE status='active' AND domain != ''")
    # 邮箱数据 (emails.json — domain → emails)
    emails = {}
    if EMAILS_FILE.exists():
        for it in json.loads(EMAILS_FILE.read_text(encoding="utf-8")):
            dom = (it.get("domain") or "").lower()
            for em in (it.get("emails") or {}):
                if _clean_email(em):
                    emails.setdefault(dom, []).append(em)

    # JOIN: sub.domain ↔ emails.domain (宽松: 域名含/被含匹配)
    out = []
    for sub_id, product, dom in subs:
        d = dom.lower()
        matched = []
        for edom, emlist in emails.items():
            if d == edom or d.endswith("." + edom) or edom.endswith("." + d):
                matched.extend(emlist)
        if matched:
            out.append({"sub_id": int(sub_id), "domain": d,
                        "product": product[:60],
                        "emails": list(dict.fromkeys(matched)),
                        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S")})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"emails_by_sub: {len(out)} 订阅有邮箱")
    for it in out[:10]:
        print(f"  sub{it['sub_id']} {it['domain']}: {it['emails']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
