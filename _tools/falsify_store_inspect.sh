#!/bin/bash
# 2026-09-13 反证: 运维机 inspect.py 会把语料库告警送进报告吗 (喂假 ops_check JSON, 不发邮件)
set -u
set -a; . /opt/vibedollar-ops/.env.agent 2>/dev/null; set +a
timeout 200 python3 - <<'PY'
import importlib.util
import json

spec = importlib.util.spec_from_file_location(
    "vops_inspect", "/opt/vibedollar-ops/scripts/inspect.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FAKE = {
    "svc": {"mcp-server": "active", "v3-backend": "active"},
    "hb": {},
    "data": {"lead_new": 0, "post_store": 111},
    "store": {
        "status": "🔴",
        "alerts": [
            {"level": "🔴", "msg": "评论语料停增 100.0h (>72h) — 评论线索枯竭"},
            {"level": "🔴", "msg": "3 个 backend 在等锁 — 语料库停产风险 (查 pg_stat_activity)"},
            {"level": "🟡", "msg": "post_store 统计 99h 未更新 — 清理/ANALYZE 可能没跑"},
        ],
        "post_rows": 111, "comment_rows": 222, "comment_subs": 9,
        "comment_last_fetch": "2026-09-09 00:00:00", "comment_age_h": 100.0,
        "comment_new_24h": 0, "comment_matched": 1, "anchor_total": 207,
        "anchor_stale": 180, "lock_waiters": 3, "longest_xact_s": 5000,
        "post_live_tup": 1, "post_dead_tup": 0, "post_analyze_age_h": 99,
        "comment_refresh_last": "", "comment_refresh_detail": "",
    },
    "pool": {}, "ops_hygiene": {},
}


def _ssh(cmd, timeout=40):
    if "ops_check" in cmd:
        return 0, json.dumps(FAKE)
    return 1, "{}"


m.ssh = _ssh
m.send_mail = lambda subject, body, env=None, **k: print(
    "MAIL_SUPPRESSED subject=%s" % subject)
m.main()
PY
