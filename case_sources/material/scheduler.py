#!/usr/bin/env python3
"""素材采集调度器 — 每日 1 次全自动 (VPS cron 0 6 * * *)。

设计 §2.3b 滚动替换 + §2.3c 配额预算:
  遍历待采集清单 → 每产品领取/评分/落盘 → 素材足够则退订换下个。
  评分必须执行 (走公网 MCP) — 预算约束 (100/日/账号)。

用法:
  python -m case_sources.material.scheduler                # 全自动一轮
  python -m case_sources.material.scheduler --dry-run      # 预览 (不评分/不退订)
  python -m case_sources.material.scheduler --keyfile ...  # key 文件
  python -m case_sources.material.scheduler --unsub-below  # 素材不足也强制推进

待采集清单 (data/materials/.queue/):
  products.json: [{"desc": "完整描述≤4000", "track": "outreach|seo|hot_content",
                   "sub_id": 123, "threshold": {"relevant": 10, "score90": 5}}]
  → 由 merge_case_to_sub / 手动维护; scheduler 读它决定采集与退订。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from case_sources.material.collector import MaterialCollector  # noqa: E402
from case_sources.material import budget  # noqa: E402

MATERIALS_DIR = ROOT / "data" / "materials"
QUEUE_FILE = MATERIALS_DIR / ".queue" / "products.json"
LOG_FILE = MATERIALS_DIR / ".schedule.log"

# 滚动替换阈值 (用户定稿 2026-08-28): 素材足够 → 退订
DEFAULT_THRESHOLD = {"relevant": 10, "score90": 5}


def _load_env() -> None:
    """加载生产/本地 .env (DEEPSEEK_API_KEY 等 — cron/手动跑无 systemd 环境)。

    2026-08-29 部署实测: 不加载 .env → 评分无 key → 全保守 irrelevant →
    素材不积累 (闭环断)。KEY=VALUE 行解析 — 不覆盖已有 env。
    """
    for base in (ROOT, Path("/opt/vibedollar")):
        f = base / ".env"
        if f.exists():
            try:
                for line in f.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and "=" in line and not line.startswith("#"):
                        k, _, v = line.partition("=")
                        os.environ.setdefault(k.strip(), v.strip().strip('"'))
            except OSError:
                pass


def _log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _load_queue() -> list[dict]:
    if not QUEUE_FILE.exists():
        return []
    try:
        return json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        _log(f"⚠️ 队列解析失败: {QUEUE_FILE}")
        return []


def _save_queue(queue: list[dict]) -> None:
    QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_FILE.write_text(json.dumps(queue, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def _count_material(sub_id: int) -> dict:
    """统计某订阅已积累素材 (relevant/score≥90) — 退订判定依据。"""
    d = MATERIALS_DIR / str(sub_id)
    posts_file = d / "posts.json"
    if not posts_file.exists():
        return {"relevant": 0, "score90": 0}
    try:
        posts = json.loads(posts_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"relevant": 0, "score90": 0}
    relevant = len(posts)
    score90 = sum(1 for p in posts if int(p.get("score") or 0) >= 90)
    return {"relevant": relevant, "score90": score90}


def run(dry_run: bool = False, keyfile: str = "") -> int:
    _load_env()  # DEEPSEEK_API_KEY 等 (cron/手动跑)
    queue = _load_queue()
    if not queue:
        _log("队列为空 — 无可采集产品 (待 merge_case_to_sub 填充)")
        return 0

    # 默认 key: env 或 keyfile (单账号队列 — 向后兼容)
    # 2026-08-29 部署修复: 全局 key 非硬门槛 — 队列条目可带 api_key
    # (多账号 — A 方案) — 无默认 key 且条目缺 api_key 时再报错
    default_key = os.getenv("VIBEDOLLAR_MKT_KEY", "")
    if not default_key:
        kf = Path(keyfile or (ROOT / "data" / ".mkt_key"))
        if kf.exists():
            default_key = kf.read_text(encoding="utf-8").strip()

    # A 方案 (2026-08-29 review): 队列条目可带 api_key — 多账号调度
    # (merge_case_to_sub 按负载分配 10 账号 — 订阅分散 — 每条用所属账号 key)
    # 无 api_key 条目 → 默认 key (向后兼容单账号)
    collected = 0
    unsubscribed = 0

    for item in queue:
        sub_id = item.get("sub_id") or 0
        desc = item.get("desc") or ""
        track = item.get("track") or "outreach"
        th = item.get("threshold") or DEFAULT_THRESHOLD
        key = item.get("api_key") or default_key
        if not key:
            _log(f"⚠️ 条目缺 api_key 且无默认 key: sub{sub_id} — 跳过")
            continue
        if not sub_id:
            _log(f"⚠️ 队列条目缺 sub_id: {str(item)[:80]}")
            continue

        mc = MaterialCollector(api_keys=[key])

        # 素材已足够? → 退订腾位
        cur = _count_material(sub_id)
        enough = (cur["relevant"] >= th.get("relevant", 10)
                  and cur["score90"] >= th.get("score90", 5))
        if enough:
            if dry_run:
                _log(f"[dry] sub{sub_id} 素材足够 ({cur}) — 将退订")
            else:
                r = mc.unsubscribe(sub_id, key)
                ok = r.get("ok", False)
                _log(f"{'✅' if ok else '⚠️'} sub{sub_id} 素材足够 ({cur}) 退订: "
                     f"{'成功' if ok else str(r)[:100]}")
                if ok:
                    unsubscribed += 1
            continue

        # 未足够 → 采集一轮 (领取+评分+落盘 — 预算约束)
        bs = budget.budget_status(key, ROOT)
        if bs["remaining"] <= 0:
            _log(f"⛔ 预算用完 ({bs['used']}/{bs['daily_budget']}) — 本轮停止")
            break
        eff = budget.claim_limit(key, 20, ROOT)
        if dry_run:
            _log(f"[dry] sub{sub_id} 领取 {eff} (预算 {bs['used']}/{bs['daily_budget']})")
            collected += 1
            continue
        # 调 run.py 单订阅采集 (复用现有逻辑 — 传条目 key)
        import subprocess
        cmd = [sys.executable, "-m", "case_sources.material.run",
               "--sub", str(sub_id), "--limit", str(eff)]
        if key != default_key:
            cmd += ["--key", key]  # 多账号: 显式传条目所属账号 key
        if desc:
            cmd += ["--product-desc", desc]
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           timeout=180)
        tail = (r.stdout or "").strip().splitlines()
        tail = tail[-3:] if tail else ["(no output)"]
        _log(f"sub{sub_id} 采集: {' | '.join(tail)}"
             + (f" err={str(r.stderr)[-80:]}" if r.returncode else ""))
        if r.returncode == 0:
            collected += 1

    _log(f"✅ 调度完成: 采集 {collected} 订阅 / 退订 {unsubscribed} / "
         f"队列 {len(queue)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="素材采集调度器 (每日 1 次)")
    ap.add_argument("--dry-run", action="store_true", help="预览不执行")
    ap.add_argument("--keyfile", default="", help="营销账号 key 文件")
    args = ap.parse_args()
    return run(dry_run=args.dry_run, keyfile=args.keyfile)


if __name__ == "__main__":
    raise SystemExit(main())
