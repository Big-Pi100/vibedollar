#!/usr/bin/env python3
"""v2.2 观察期对比 (2026-09-09 起 — docs/v22-sub-anchor-e2e-test-report §6/E)。

锚点化 (product_match 词表 × sub 清单, 全库扫退役) 上线时刻 ≈ 2026-09-09
17:25 (部署重启)。对比:
  基线窗 (全库扫 era):  [2026-09-08 17:25:00, 2026-09-09 17:25:00]
  观察窗 (锚点 era):    [now - 24h, now]   (cron 每日 18:30 跑 → 首跑后 24h
                          全为锚点化数据 — 纯净)

指标: pipeline_sub rounds/matched/pooled (run_log) + delivered_24h
(lead_pool delivered_at) + 池规模 (sub_monitor active)。判读: 锚点后 matched
量级应显著小于全库扫 (只搜清单 sub), delivered 是否维持 (清单=验证面)。

用法: python scripts/compare_v22_observation.py [--days 2]
输出写 /opt/vibedollar/logs/v22_compare.log (cron 追加)。
"""
import argparse, json, os, sys, time
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vibedollar_v2.pipeline.db import db_conn

ANCHOR_EPOCH = "2026-09-09 17:25:00"   # 锚点化部署时刻 (近似)
BASE_START = "2026-09-08 17:25:00"     # 基线窗起 (全库扫 era 前 24h)
BASE_END = "2026-09-09 17:25:00"


def pipeline_agg(c, lo, hi):
    """窗口内 pipeline_sub ok 轮汇总 (解析 detail kws/matched/pooled)。"""
    rounds = matched = pooled = 0
    for det in c.execute(
            "SELECT detail FROM run_log WHERE event='pipeline_sub' AND ok=1 "
            "AND ts >= %s AND ts < %s", (lo, hi)).fetchall():
        rounds += 1
        kv = {}
        for seg in str(det[0] or "").split():
            if "=" in seg:
                k, v = seg.split("=", 1)
                kv[k] = v
        matched += int(kv.get("matched") or 0)
        pooled += int(kv.get("pooled") or 0)
    return {"rounds": rounds, "matched": matched, "pooled": pooled}


def delivered_24h(c, lo, hi):
    try:
        return int(c.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE status='delivered' "
            "AND delivered_at >= %s AND delivered_at < %s", (lo, hi)).fetchone()[0])
    except Exception:  # noqa: BLE001
        return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=2,
                    help="观察窗天数 (默认 2; 每天 18:30 cron 跑, days 自然滚动)")
    args = ap.parse_args()
    c = db_conn()
    now = time.time()
    # 观察窗起点 = max(now - days, 锚点时刻) — 保证窗口全为锚点 era (纯净)
    anchor_ts = time.mktime(time.strptime(ANCHOR_EPOCH, "%Y-%m-%d %H:%M:%S"))
    obs_lo = max(now - args.days * 86400, anchor_ts)
    obs_start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(obs_lo))
    obs_end = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    base = pipeline_agg(c, BASE_START, BASE_END)
    obs = pipeline_agg(c, obs_start, obs_end)
    del_base = delivered_24h(c, BASE_START, BASE_END)
    del_obs = delivered_24h(c, obs_start, obs_end)
    active = int(c.execute(
        "SELECT COUNT(*) FROM sub_monitor WHERE status='active'").fetchone()[0])
    c.close()
    # 判读
    notes = []
    if obs["rounds"] == 0:
        notes.append("观察窗内无 pipeline 轮 (可能清单空/订阅少)")
    elif obs["matched"] < base["matched"]:
        notes.append("锚点后 matched 显著小于全库扫 (预期 — 只搜清单 sub)")
    else:
        notes.append("锚点后 matched 未降 (异常 — 检查是否仍全库匹配)")
    if del_obs > 0:
        notes.append(f"观察窗 delivered={del_obs} (交付在维持)")
    elif del_base > 0:
        notes.append("观察窗 delivered=0 但基线>0 — 关注清单是否断供")
    out = {"ts": obs_end, "epoch_hours_since_anchor": round((now - time.mktime(
        time.strptime(ANCHOR_EPOCH, "%Y-%m-%d %H:%M:%S"))) / 3600, 1),
        "base_window": {"start": BASE_START, "end": BASE_END,
                        **base, "delivered": del_base, "label": "全库扫 era"},
        "obs_window": {"start": obs_start, "end": obs_end,
                       **obs, "delivered": del_obs, "label": "锚点 era"},
        "pool_active": active, "notes": notes}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    # 追加日志供巡检/人工
    log_path = "/opt/vibedollar/logs/v22_compare.log"
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
        print(f"(已追加 {log_path})")
    except Exception as e:  # noqa: BLE001
        print(f"(日志写失败: {e})")


if __name__ == "__main__":
    main()
