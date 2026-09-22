#!/usr/bin/env python3
"""A. 按节奏跑判分循环 —— 逐订阅调 skill 的 score_batch.py (owner 2026-09-22 定调)。

由来 (实测 2026-09-22): 8 个非营销订阅里 **6 个的判定停在 11~14 天前或从未判过**,
而库存堆着 (345: 5,003 待领/90% >7d; 397+398: 1,162 条一次没判)。skill 的
score_batch.py 明确"不含调度 —— 归宿主 agent", 但真实订阅没有那个宿主 cron;
营销机队则有内部脚本按时跑 —— 本脚本补的就是这道不对称, 且**只做机械执行**:
判谁/判多少由服务端状态 (sent/new) 与成本闸门决定, 判定口径用 skill 的 judge_prompt.md。

纪律:
  · 只碰 **active 且非营销** 订阅 (api_keys.is_marketing=0) —— 机队有自己的链路
  · 每个订阅用**它自己的 key** (领取额度计在客户账号上); LLM key 用我们的 (判定侧)
  · 成本闸门: 每订阅每日领取上限 (--daily-cap) + 每次每订阅上限 (--limit)
  · 先清手上的: 有 sent (已领未判) 的订阅优先跑 (score_batch 会一并判 pending)
  · 没货 / 当日额度用完 → 跳过并记一行 (不静默)
  · 失败隔离: 单订阅失败不影响其余 (与原子的 run_product_pipeline 同纪律)

用法:
  python scripts/loop_runner.py [--subs 345,367] [--limit 20] [--daily-cap 200]
                               [--skill-dir ...] [--dry-run] [--sleep 5] [--max-subs 50]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _b in (ROOT, "/opt/vibedollar"):
    if _b not in sys.path:
        sys.path.insert(0, _b)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

STATE = os.path.join(ROOT, "data", "loop_runner_state.json")
LOG = os.path.join(ROOT, "data", "loop_runner.log")
DEFAULT_SKILL = ("/opt/vibedollar/publish/vibedollar-skill/scripts"
                 if os.path.isdir("/opt/vibedollar")
                 else os.path.join(ROOT, "publish", "vibedollar-skill", "scripts"))


def _log(line: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    msg = "[%s] %s" % (ts, line)
    print(msg)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def _load_state() -> dict:
    try:
        d = json.load(open(STATE, encoding="utf-8"))
        if d.get("date") == time.strftime("%Y-%m-%d"):
            return d
    except Exception:  # noqa: BLE001 — 状态文件坏了就重来 (闸门只影响成本, 不影响正确性)
        pass
    return {"date": time.strftime("%Y-%m-%d"), "claimed": {}}


def _save_state(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _llm_key() -> str:
    for line in open("/opt/vibedollar/.env", encoding="utf-8", errors="replace").read().splitlines():
        line = line.strip()
        if line.startswith("VIBEDOLLAR_MKT_DEEPSEEK_KEY=") or line.startswith("DEEPSEEK_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"')
    return os.environ.get("LLM_API_KEY", "")


def main() -> int:
    ap = argparse.ArgumentParser(description="按节奏跑判分循环 (逐订阅调 skill)")
    ap.add_argument("--subs", default="", help="只跑这些订阅 id (逗号分隔; 空=全部在役非营销)")
    ap.add_argument("--limit", type=int, default=20, help="每次每订阅领取上限")
    ap.add_argument("--daily-cap", type=int, default=200, help="每订阅每日领取上限 (成本闸门)")
    ap.add_argument("--skill-dir", default=DEFAULT_SKILL)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sleep", type=float, default=5.0, help="订阅之间间隔秒 (同账号限流)")
    ap.add_argument("--max-subs", type=int, default=50)
    ap.add_argument("--timeout", type=int, default=900)
    args = ap.parse_args()

    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    want = [int(x) for x in args.subs.split(",") if x.strip()] if args.subs else []
    rows = c.execute(
        "SELECT s.id, s.api_key, COALESCE(a.tier,'?'), COALESCE(a.is_marketing,0), "
        "COALESCE(s.product,'') FROM product_subs s LEFT JOIN api_keys a ON a.api_key=s.api_key "
        "WHERE s.status='active' AND COALESCE(a.is_marketing,0)=0 AND s.product_id > 0 "
        "ORDER BY s.id").fetchall()
    todo = []
    for sid, key, tier, mkt, prod in rows:
        if want and sid not in want:
            continue
        cnt = dict(c.execute("SELECT status, COUNT(*) FROM lead_pool WHERE sub_id=? "
                             "AND status IN ('new','sent') GROUP BY status", (sid,)).fetchall())
        todo.append({"sub_id": sid, "key": key, "tier": tier,
                     "stock": int(cnt.get("new", 0)), "pending": int(cnt.get("sent", 0)),
                     "product": (prod or "")[:28]})
    c.close()

    state = _load_state()
    claimed_today = state.get("claimed") or {}
    lk = _llm_key()
    if not lk:
        _log("⛔ 无 LLM key (VIBEDOLLAR_MKT_DEEPSEEK_KEY / DEEPSEEK_API_KEY) — 不判真, 退出")
        return 1

    picked = 0
    for t in todo:
        sid = t["sub_id"]
        if picked >= args.max_subs:
            break
        used = int(claimed_today.get(str(sid), 0))
        left = args.daily_cap - used
        if left <= 0:
            _log("sub%s [%s] 当日额度已用尽 (%d/%d) — 跳过" % (sid, t["tier"], used, args.daily_cap))
            continue
        if t["stock"] + t["pending"] == 0:
            _log("sub%s [%s] 无货 (new=0 sent=0) — 跳过" % (sid, t["tier"]))
            continue
        n = min(args.limit, left)
        if args.dry_run:
            _log("sub%s [%s] %s new=%d sent=%d → 将领取≤%d (dry-run)"
                 % (sid, t["tier"], t["product"], t["stock"], t["pending"], n))
            picked += 1
            continue
        cmd = [sys.executable, os.path.join(args.skill_dir, "score_batch.py"),
               "--sub", str(sid), "--limit", str(n), "--key", t["key"],
               "--llm-key", lk, "--engine", "llm",
               "--llm-base", "https://api.deepseek.com/v1", "--llm-model", "deepseek-chat",
               "--judge", os.path.join(args.skill_dir, "judge_prompt.md")]
        t0 = time.time()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout,
                               cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            out = (r.stdout or "").strip().splitlines()
            res = {}
            for line in reversed(out):
                if line.strip().startswith("{"):
                    try:
                        res = json.loads(line)
                        break
                    except Exception:  # noqa: BLE001
                        continue
            cl = int(res.get("claimed") or 0)
            claimed_today[str(sid)] = used + cl
            _log("sub%s [%s] %s → claimed=%s judged=%s relevant=%s submitted=%s (%.0fs)%s"
                 % (sid, t["tier"], t["product"], res.get("claimed"), res.get("judged"),
                    res.get("relevant"), res.get("submitted"), time.time() - t0,
                    "" if r.returncode == 0 else " ⚠️rc=%d %s" % (r.returncode, (r.stderr or "")[-80:])))
        except subprocess.TimeoutExpired:
            _log("sub%s [%s] 超时 (%ds) — 跳过" % (sid, t["tier"], args.timeout))
        except Exception as e:  # noqa: BLE001 — 单订阅失败不影响其余
            _log("sub%s 失败: %s" % (sid, str(e)[:100]))
        picked += 1
        if args.sleep:
            time.sleep(args.sleep)
    state["claimed"] = claimed_today
    _save_state(state)
    _log("完成: 处理 %d 个订阅 (当日累计领取 %s)"
         % (picked, {k: v for k, v in claimed_today.items() if v}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
