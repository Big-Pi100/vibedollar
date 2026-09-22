#!/usr/bin/env python3
"""内部 runner —— **薄封装**: 读库拿 key → 逐个喂给 skill 模板 (owner 2026-09-22)。

为什么收敛: 之前内部这份 runner 自己实现了 判分+写草稿 的循环, 与 skill 包里的
`scripts/loop_runner.py` 是**两份逻辑** —— 迟早漂移 (skill 那份改了成本闸门/触达口径,
内部这份还在按老逻辑花客户的额度)。现在这里**只做三件事**:

  1. 读库: 找出 active 且非营销 (is_marketing=0) 的订阅, 拿它们**各自的 key**
     (领取额度记在客户账号上; 这是内部 runner 与客户模板的唯一区别 —— 客户只有自己的 key)
  2. 逐订阅把活**原样交给 skill 模板** (`--subs <sid> --key <该订阅key> --llm-key <我们的>`),
     成本闸门 (`--limit/--daily-cap/--outreach-per-sub/--stage`) 也一并透传
  3. 聚合日志 (每次一行) + 单订阅失败隔离

它**不实现**任何领取/判真/写草稿逻辑 —— 那些只有一份, 在 skill 包里。
模板缺失 = 硬失败 (宁可红, 不要悄悄退回旧逻辑)。

用法 (与旧 cron 兼容):
  python scripts/loop_runner.py [--limit 10] [--daily-cap 60] [--stage both]
                               [--outreach-per-sub 5] [--subs 345,367] [--dry-run]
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

LOG = os.path.join(ROOT, "data", "loop_runner.log")
STATE = os.path.join(ROOT, "data", "loop_runner_state.json")
DEFAULT_TPL = ("/opt/vibedollar/publish/vibedollar-skill/scripts/loop_runner.py"
               if os.path.isdir("/opt/vibedollar")
               else os.path.join(ROOT, "publish", "vibedollar-skill", "scripts", "loop_runner.py"))


def _mask(s: str) -> str:
    """日志里**永不出现凭据** (2026-09-22 事故: 子进程 stderr 原样入日志, argparse 报错带 --llm-key)。"""
    import re as _re
    return _re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-***", s or "")


def _log(line: str) -> None:
    msg = _mask("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
    print(msg)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def _llm_key() -> str:
    for base in ("/opt/vibedollar", ROOT):
        p = os.path.join(base, ".env")
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8", errors="replace").read().splitlines():
            line = line.strip()
            if line.startswith("VIBEDOLLAR_MKT_DEEPSEEK_KEY=") or line.startswith("DEEPSEEK_API_KEY="):
                v = line.split("=", 1)[1].strip().strip('"')
                if v:
                    return v
    return os.environ.get("LLM_API_KEY", "")


def main() -> int:
    ap = argparse.ArgumentParser(description="内部 runner (薄封装 → skill 模板)")
    ap.add_argument("--subs", default="", help="只跑这些订阅 id (逗号分隔; 空=全部在役非营销)")
    ap.add_argument("--stage", default="both", choices=("intake", "outreach", "both"))
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--daily-cap", type=int, default=60)
    ap.add_argument("--outreach-per-sub", type=int, default=5)
    ap.add_argument("--outreach-scan", type=int, default=200,
                    help="补草稿时向前扫多少条已交付 (透传给模板; 旧积压要大窗口)")
    ap.add_argument("--parallel", type=int, default=1, help="写草稿并发数 (透传给模板)")
    ap.add_argument("--template", default=DEFAULT_TPL, help="skill 模板路径 (唯一真源)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sleep", type=float, default=5.0)
    ap.add_argument("--max-subs", type=int, default=50)
    ap.add_argument("--timeout", type=int, default=2400,
                    help="单订阅子进程上限 (实测单条草稿 ~3.5s 串行 → 300 条积压要 ~18 分钟; "
                         "900s 会在 250 条左右被砍断)")
    args = ap.parse_args()

    if not os.path.exists(args.template):
        sys.exit("⛔ 找不到 skill 模板 %s —— 内部 runner 不自己实现循环逻辑, 请先部署 skill 包"
                 % args.template)
    lk = _llm_key()
    if not lk:
        sys.exit("⛔ 无 LLM key (VIBEDOLLAR_MKT_DEEPSEEK_KEY / DEEPSEEK_API_KEY)")

    from vibedollar_v2.pipeline.metrics import _conn
    c = _conn()
    want = [int(x) for x in args.subs.split(",") if x.strip()] if args.subs else []
    rows = c.execute(
        "SELECT s.id, s.api_key, COALESCE(s.product,''), COALESCE(a.tier,'?') "
        "FROM product_subs s LEFT JOIN api_keys a ON a.api_key=s.api_key "
        "WHERE s.status='active' AND COALESCE(a.is_marketing,0)=0 AND s.product_id > 0 "
        "ORDER BY s.id").fetchall()
    c.close()

    picked = 0
    for sid, key, prod, tier in rows:
        if want and sid not in want:
            continue
        if picked >= args.max_subs:
            break
        cmd = [sys.executable, args.template,
               "--key", key, "--llm-key", lk,
               "--subs", str(sid), "--stage", args.stage,
               "--limit", str(args.limit), "--daily-cap", str(args.daily_cap),
               "--outreach-per-sub", str(args.outreach_per_sub),
               "--outreach-scan", str(args.outreach_scan),
               "--parallel", str(args.parallel),
               "--state", STATE]
        if args.dry_run:
            cmd.append("--dry-run")
        t0 = time.time()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            tail = [ln for ln in (r.stdout or "").strip().splitlines() if ln.strip()]
            for ln in tail[-2:]:
                _log("sub%s [%s] %s | %s" % (sid, tier, (prod or "")[:24], ln.split("] ", 1)[-1][:150]))
            if r.returncode:
                _log("sub%s 模板返回 rc=%d: %s" % (sid, r.returncode,
                     ((r.stderr or "").strip().splitlines() or [""])[-1][:120]))
        except subprocess.TimeoutExpired:
            _log("sub%s 模板超时 (%ds)" % (sid, args.timeout))
        except Exception as e:  # noqa: BLE001 — 单订阅失败不影响其余
            _log("sub%s 失败: %s" % (sid, str(e)[:100]))
        picked += 1
        if args.sleep:
            time.sleep(args.sleep)
    _log("完成: 处理 %d 个订阅 (逻辑全部来自 skill 模板 %s)" % (picked, os.path.basename(args.template)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
