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


# ── 触达阶段 (2026-09-22, owner: "vibedollar 的订阅后期的相关帖子就没有产生草稿") ────
# 实测 (线上): 355 delivered 655 条里只有 166 条有草稿 (25%), 最近 10 条**全部无草稿**;
# 345/367 的 delivered 56/72 条**一条草稿都没有**; posted 合计 1~2 条; outcome 标记 0 条。
# 原因与 intake 侧同构: skill 把"写草稿→发出→标结果"交给宿主 agent, 而真实订阅没有那个宿主
# cron —— 所以 intake 有 runner 了, outreach 还空着。
#
# 本阶段只做**机械的那一半**: 取任务书 → 用 LLM 写 ≤18 词草稿 → 交回服务端复核落库。
# **绝不自动发帖**(发帖是对外动作, 必须由人/agent 决定): 发出与标记仍走
# vibe_outreach_sent(lead_id) / vibe_mark_leads(outcome=...)。
DRAFT_MAX_WORDS = 18


def _llm_write_draft(prompt: str, lk: str, timeout: int = 90) -> str:
    """按服务端给的任务书写一版英文回复 (≤18 词; 服务端还会再复核一遍)。"""
    import urllib.request
    body = json.dumps({"model": "deepseek-chat", "temperature": 0.4, "max_tokens": 400,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.deepseek.com/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + lk})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    txt = ((d.get("choices") or [{}])[0].get("message", {}) or {}).get("content", "") or ""
    txt = txt.strip().strip('"').replace("\n", " ").strip()
    words = txt.split()
    if len(words) > DRAFT_MAX_WORDS:
        txt = " ".join(words[:DRAFT_MAX_WORDS])
    return txt


def _outreach_stage(args, subs, lk) -> int:
    """给"该写但没草稿"的交付线索补草稿 (服务端口径: outreach_draft 空 且 draft_skip 空)。"""
    from case_sources.material.collector import MaterialCollector
    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    try:
        for t in subs[:args.max_subs]:
            sid = t["sub_id"]
            rows = c.execute(
                "SELECT id FROM delivered_log WHERE sub_id=? "
                "AND COALESCE(outreach_draft,'')='' AND COALESCE(draft_skip,'')='' "
                "ORDER BY id DESC LIMIT ?", (sid, args.outreach_per_sub)).fetchall()
            if not rows:
                continue
            mc = MaterialCollector(api_keys=[t["key"]])
            n_ok = 0
            for (dlid,) in rows:
                try:
                    adv = mc._call("vibe_outreach_advice",
                                   {"delivered_id": int(dlid), "include_body": True}, t["key"])
                except Exception as e:  # noqa: BLE001
                    _log("sub%s 触达任务书失败 id=%s: %s" % (sid, dlid, str(e)[:70]))
                    continue
                pr = (adv or {}).get("draft_prompt") or ""
                if not pr:
                    continue      # 服务端已否决 (draft_skip) 或该线索不该回
                try:
                    txt = _llm_write_draft(pr, lk)
                    if not txt:
                        continue
                    sv = mc._call("vibe_outreach_advice",
                                  {"delivered_id": int(dlid), "draft": txt}, t["key"])
                    ok = bool((sv or {}).get("ok", True)) and not (sv or {}).get("draft_check", {}).get("errors")
                    n_ok += 1 if ok else 0
                    if not ok:
                        _log("sub%s 草稿被复核打回 id=%s: %s" % (sid, dlid, str(sv)[:120]))
                except Exception as e:  # noqa: BLE001 — 单条失败不影响其余
                    _log("sub%s 写草稿失败 id=%s: %s" % (sid, dlid, str(e)[:70]))
                time.sleep(1.0)
            if n_ok or rows:
                _log("sub%s [%s] 触达: 该写 %d 条 → 落库 %d 条草稿 (发出仍需人/agent: vibe_outreach_sent)"
                     % (sid, t["tier"], len(rows), n_ok))
            if args.sleep:
                time.sleep(args.sleep)
    finally:
        c.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="按节奏跑判分循环 (逐订阅调 skill)")
    ap.add_argument("--subs", default="", help="只跑这些订阅 id (逗号分隔; 空=全部在役非营销)")
    ap.add_argument("--limit", type=int, default=20, help="每次每订阅领取上限")
    ap.add_argument("--daily-cap", type=int, default=200, help="每订阅每日领取上限 (成本闸门)")
    ap.add_argument("--skill-dir", default=DEFAULT_SKILL)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sleep", type=float, default=5.0, help="订阅之间间隔秒 (同账号限流)")
    ap.add_argument("--max-subs", type=int, default=50)
    ap.add_argument("--stage", default="both", choices=("intake", "outreach", "both"),
                    help="intake=领取→判真→交回; outreach=补草稿(不发帖); both=两段都跑")
    ap.add_argument("--outreach-per-sub", type=int, default=5,
                    help="每次每订阅最多补几条草稿 (成本闸门)")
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
    _all_subs = list(todo)          # 触达阶段要用**全部**适格订阅 (不受 intake 开关影响)
    if args.stage == "outreach":
        todo = []          # --stage outreach = 只补草稿, 不领取 (领取即计费)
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
    if args.stage in ("outreach", "both") and not args.dry_run:
        try:
            _outreach_stage(args, _all_subs, lk)
        except Exception as e:  # noqa: BLE001 — 触达阶段失败不影响 intake 的账
            _log("触达阶段失败: %s" % str(e)[:100])
    state["claimed"] = claimed_today
    _save_state(state)
    _log("完成: 处理 %d 个订阅 (当日累计领取 %s)"
         % (picked, {k: v for k, v in claimed_today.items() if v}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
