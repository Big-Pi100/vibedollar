#!/usr/bin/env python3
"""sub 规则数组入库 (`rules_json`) —— **增量更新必须与枚举一起跑**（owner 2026-09-14 定）。

来源：Arctic `/api/subreddits/rules?subreddits=a,b,c`
  · 参数是**复数** `subreddits`（逗号分隔）—— 单数 `subreddit` 会报 Unknown query parameter
  · 返回 `{"data":[{"subreddit":..,"rules":[{short_name,description,priority,..}]}]}`
  · **1000 个/请求 → 414 URI Too Long** → 本脚本按 URL 长度切批（MAX_URL）
  · 单 sub 偶发 `422 Timeout. Maybe slow down a bit` → 退避重试

⚠️ 纪律（见 `docs/sub-catalog-rules-backfill-plan-20260914.md` §5.3）：
`sub_catalog` 的字段来自**两个端点**，任何"增量更新目录"的动作都必须**两件事一起跑**：
    1. `python scripts/sub_catalog.py --scan --min 50 --after-latest`   （枚举+文本/门槛）
    2. `python scripts/fetch_sub_rules.py --scope all`                  （本脚本：rules_json）
否则新 sub 会没有 rules（2026-09-14 实测：r/SaaS 的 submit_text 为空 → 规则全空）。

可续跑判据（天然幂等）：`rules_json IS NULL`（从未拉）/ `rules_fetched_at` 早于最近一次枚举（过期）。

用法：
    python scripts/fetch_sub_rules.py --scope pilot          # 锚点∪线索∪评论库（默认）
    python scripts/fetch_sub_rules.py --scope all            # 全库
    python scripts/fetch_sub_rules.py --scope all --limit 2000
    python scripts/fetch_sub_rules.py --check                # 只看覆盖率，不联网
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, ".")

from vibedollar_v2.pipeline import metrics  # noqa: E402

EP = "https://arctic-shift.photon-reddit.com/api"
UA = {"User-Agent": "vibedollar-rules/1.0"}
MAX_URL = 6000          # 保守: nginx 默认 8KB → 留余量
SCOPE_PILOT = ("(SELECT lower(sub) FROM sub_pull_state "
               "UNION SELECT lower(subreddit) FROM lead_pool "
               "UNION SELECT lower(sub) FROM comment_store)")


def ensure_column(c) -> None:
    c.execute("SET lock_timeout = '3s'")
    try:
        c.execute("ALTER TABLE sub_catalog ADD COLUMN IF NOT EXISTS rules_json JSONB")
        c.commit()
    except Exception as e:  # noqa: BLE001
        c.rollback()
        print("⚠️ 加列 rules_json 失败(下次再试): %s" % str(e)[:120])
    finally:
        try:
            c.execute("RESET lock_timeout")
        except Exception:  # noqa: BLE001
            pass


def fetch(names: list[str], tries: int = 3):
    """returns (data|None, err) —— err == 'TOO_LONG' 时调用方应切批。"""
    url = f"{EP}/subreddits/rules?subreddits=" + ",".join(names)
    last = ""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return (json.loads(r.read().decode("utf-8", "replace")).get("data") or []), None
        except urllib.error.HTTPError as e:
            try:
                last = "HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:110])
            except Exception:  # noqa: BLE001
                last = "HTTP %s" % e.code
            if e.code in (414, 400):
                return None, "TOO_LONG"
            time.sleep(6 + 6 * i)
        except Exception as e:  # noqa: BLE001
            last = repr(e)[:110]
            time.sleep(6 + 6 * i)
    return None, last


def main() -> int:
    ap = argparse.ArgumentParser(description="sub 规则数组入库 (rules_json)")
    ap.add_argument("--scope", default="pilot", choices=["pilot", "all"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--check", action="store_true", help="只看覆盖率, 不联网")
    a = ap.parse_args()

    c = metrics._conn()
    try:
        ensure_column(c)
        where = "" if a.scope == "all" else f"WHERE lower(display_name) IN {SCOPE_PILOT}"
        total = c.execute(f"SELECT count(*) FROM sub_catalog {where}").fetchone()[0]
        have = c.execute(f"SELECT count(*) FROM sub_catalog {where} "
                         f"{'AND' if where else 'WHERE'} rules_json IS NOT NULL").fetchone()[0]
        print("scope=%s  总 %d  已有 rules_json %d (%.0f%%)  待拉 %d"
              % (a.scope, total, have, 100.0 * have / max(total, 1), total - have))
        if a.check:
            return 0
        todo = [r[0] for r in c.execute(
            f"SELECT display_name FROM sub_catalog {where} "
            f"{'AND' if where else 'WHERE'} rules_json IS NULL "
            f"ORDER BY subscribers DESC" + (f" LIMIT {int(a.limit)}" if a.limit else "")
        ).fetchall()]
        got = rules_n = batches = 0
        batch: list[str] = []

        def flush(names: list[str]) -> None:
            nonlocal got, rules_n, batches
            if not names:
                return
            data, err = fetch(names)
            if data is None and err == "TOO_LONG" and len(names) > 1:
                mid = len(names) // 2
                flush(names[:mid])
                flush(names[mid:])
                return
            if data is None:
                print("  ⚠️ 批次失败(%d 个): %s" % (len(names), err))
                return
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            for item in data:
                nm = (item.get("subreddit") or item.get("display_name") or "").strip()
                if not nm:
                    continue
                payload = {"schema_version": 1, "source": "rules_api", "fetched_at": now,
                           "rules_url": f"https://www.reddit.com/r/{nm}/about/rules/",
                           "raw": item.get("rules") or []}       # 原文只增不改
                c.execute("UPDATE sub_catalog SET rules_json=?::jsonb, "
                          "rules_source='rules_api', rules_fetched_at=now() "
                          "WHERE lower(display_name)=?", (json.dumps(payload, ensure_ascii=False),
                                                          nm.lower()))
                got += 1
                rules_n += len(payload["raw"])
            # 阳性/阴性都落库 (2026-09-14 实测): 请求成功但**没返回**的 sub = 归档里没有规则。
            # 不记下来的话它们永远 `rules_json IS NULL` → ① 每次增量重复请求 ② 覆盖率永远
            # 卡在 88%, 分不清"真没有"还是"还没拉"。阴性行写 `raw: []` + `missing: true`
            # (+ fetched_at), 读侧据此区分"有规则 / 确认无规则", 并按 TTL 到期再试。
            returned = {(item.get("subreddit") or item.get("display_name") or "").strip().lower()
                        for item in data}
            miss = [n for n in names if n.lower() not in returned]
            for n in miss:
                payload = {"schema_version": 1, "source": "rules_api", "fetched_at": now,
                           "rules_url": f"https://www.reddit.com/r/{n}/about/rules/",
                           "raw": [], "missing": True}
                c.execute("UPDATE sub_catalog SET rules_json=?::jsonb, "
                          "rules_source='rules_api', rules_fetched_at=now() "
                          "WHERE lower(display_name)=?",
                          (json.dumps(payload, ensure_ascii=False), n.lower()))
            if miss:
                print("    (阴性缓存: %d 个请求了但归档无规则)" % len(miss))
            c.commit()
            batches += 1
            print("  批次 %d: %d 个 → 累计 %d sub / %d 条规则"
                  % (batches, len(names), got, rules_n), flush=True)
            time.sleep(1.2)

        for nm in todo:
            if len("https://x/subreddits/rules?subreddits=" + ",".join(batch + [nm])) > MAX_URL:
                flush(batch)
                batch = [nm]
            else:
                batch.append(nm)
        flush(batch)
        print("完成: %d 个 sub / %d 条规则 / %d 个请求" % (got, rules_n, batches))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
