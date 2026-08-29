#!/usr/bin/env python3
"""配额预算模块 (设计文档 §2.3c — 用户定稿 2026-08-28)。

每个营销账号 pro = 3000 条/月配额 (relevant 才计费)
→ 每日评分预算 ≈ floor(3000 / 30) = 100 条/日/账号
→ claim_n = min(limit, daily_budget - today_used)  # 评分量受预算约束

注意: vibe_leads 领取免费 (不扣配额); 只有 vibe_submit_score 的
      relevant 才计费 → 预算约束的是"评分通过数"而非领取数。

本地计数: data/materials/.quota/{key_hash}/{YYYY-MM-DD}.json
  {"passed": N} — 每次 submit_score 后累加 passed。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

QUOTA_MONTHLY = 3000          # pro 月配额 (relevant 计费)
BUDGET_DIR = "data/materials/.quota"   # 预算计数 (本地 — 非 DB)


def daily_budget(quota_monthly: int = QUOTA_MONTHLY) -> int:
    """每日评分预算 ≈ floor(月配额 / 30)。"""
    return max(1, quota_monthly // 30)


def _key_hash(key: str) -> str:
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:8]


def _budget_file(key: str, root: Path) -> Path:
    return Path(root) / BUDGET_DIR / _key_hash(key) / \
        f"{time.strftime('%Y-%m-%d')}.json"


def today_used(key: str, root: Path) -> int:
    """今日已用评分配额 (passed 累计)。"""
    f = _budget_file(key, root)
    if f.exists():
        try:
            return int(json.loads(f.read_text(encoding="utf-8")).get("passed", 0))
        except Exception:  # noqa: BLE001
            return 0
    return 0


def claim_limit(key: str, limit: int, root: Path,
                quota_monthly: int = QUOTA_MONTHLY) -> int:
    """领取/评分量受预算约束: min(limit, 预算 - 今日已用)。"""
    remaining = max(0, daily_budget(quota_monthly) - today_used(key, root))
    return min(limit, remaining)


def record_passed(key: str, passed: int, root: Path) -> int:
    """submit_score 后累加 passed (relevant 计费量)。返回新累计。"""
    f = _budget_file(key, root)
    used = today_used(key, root) + passed
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"passed": used, "updated_at":
                             time.strftime("%Y-%m-%d %H:%M:%S")}),
                 encoding="utf-8")
    return used


def budget_status(key: str, root: Path,
                  quota_monthly: int = QUOTA_MONTHLY) -> dict:
    """预算状态 (用于日志/报告)。"""
    used = today_used(key, root)
    db = daily_budget(quota_monthly)
    return {"daily_budget": db, "used": used, "remaining": max(0, db - used),
            "date": time.strftime("%Y-%m-%d")}
