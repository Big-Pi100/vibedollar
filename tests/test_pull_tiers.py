"""C4 稳态分层频率验收测试 (2026-09-12)。

契约 (docs/sub-catalog-capacity-pull-plan-20260911.md §3.4 / §4 C4):
  1. 层上限 = **新鲜度上限**, 只收紧不放松: `interval = min(现有自适应间隔, 层上限)`
     (hot 1h / warm 6h / tail 24h) —— 保留自适应提频, 又保证客户在等的 sub 最多 1h 陈旧。
  2. 预算守卫: Σ(3600/interval) ≤ 预算; 超预算时 **hot 保底**, 缺口由 warm+tail
     等比例拉长; 连 hot 都超则 hot 也等比拉长 —— 永不"为了 tail 挤掉 hot"。
  3. 全池应用: `apply_tier_intervals(write=False)` 只报不改; write=True 落库。
  4. 观测: `pull_budget_report()` 给出分层计数 / 请求速率 / 到期积压与 ETA。

纯函数部分不依赖 PG (任何环境可跑); DB 部分需要 VIBEDOLLAR_PG_DSN (临时库)。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if "/opt/vibedollar" not in sys.path and Path("/opt/vibedollar").is_dir():
    sys.path.append("/opt/vibedollar")

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def test_pure() -> None:
    from vibedollar_v2.pipeline import sub_pull as SP

    print("== T1 层上限只收紧不放松 ==")
    tiers = {"h_quiet": 2, "h_active": 2, "w1": 1, "t1": 0, "t_fast": 0}
    cur = {"h_quiet": 37800,     # hot 但自适应已拉到 10.5h → 收到 1h
           "h_active": 300,      # hot 且很活跃 (5min) → 保持 300 (不放松)
           "w1": 86400,          # warm 24h → 收到 6h
           "t1": 86400,          # tail 24h → 不变
           "t_fast": 600}        # tail 但自适应 10min → **保持 600** (只收紧不放松)
    out = SP.compute_tier_intervals(tiers, cur, budget_per_hour=10**6)
    check("T1.1 hot 从 10.5h 收到 1h", out["h_quiet"] == 3600, str(out["h_quiet"]))
    check("T1.2 hot 活跃 (5min) 不被放松", out["h_active"] == 300, str(out["h_active"]))
    check("T1.3 warm 24h → 6h", out["w1"] == 21600, str(out["w1"]))
    check("T1.4 tail 24h 不变", out["t1"] == 86400, str(out["t1"]))
    check("T1.5 tail 活跃 10min 不被放松 (只收紧)", out["t_fast"] == 600,
          str(out["t_fast"]))

    print("== T2 预算守卫: hot 保底, warm/tail 等比拉长 ==")
    # 500 hot @1h (已到上限) + 3000 warm @6h + 24000 tail @24h ≈ 2003 req/h > 1800
    tiers2 = {}
    cur2 = {}
    for i in range(500):
        tiers2[f"h{i}"] = 2
        cur2[f"h{i}"] = 86400
    for i in range(3000):
        tiers2[f"w{i}"] = 1
        cur2[f"w{i}"] = 86400
    for i in range(24000):
        tiers2[f"t{i}"] = 0
        cur2[f"t{i}"] = 86400
    out2 = SP.compute_tier_intervals(tiers2, cur2, budget_per_hour=1800)
    rate2 = sum(3600.0 / v for v in out2.values())
    hot_ok = all(out2[f"h{i}"] == 3600 for i in range(500))
    check("T2.1 500 个 hot 全部保底 3600s", hot_ok,
          f"min={min(out2[f'h{i}'] for i in range(500))}")
    check("T2.2 总速率压回预算内", rate2 <= 1800.5, f"{rate2:.1f} req/h")
    check("T2.3 被拉长的是 warm/tail (不是 hot)",
          out2["w0"] > 21600 and out2["t0"] > 86400,
          f"warm={out2['w0']} tail={out2['t0']}")
    check("T2.4 warm/tail 等比 (同一缩放系数)",
          abs((out2["w0"] / 21600) - (out2["t0"] / 86400)) < 0.02,
          f"{out2['w0']/21600:.3f} vs {out2['t0']/86400:.3f}")

    print("== T3 连 hot 都超预算 → hot 也等比拉长 ==")
    tiers3 = {f"h{i}": 2 for i in range(2000)}
    cur3 = {f"h{i}": 86400 for i in range(2000)}   # 2000 hot @1h = 2000 req/h > 900
    out3 = SP.compute_tier_intervals(tiers3, cur3, budget_per_hour=900)
    rate3 = sum(3600.0 / v for v in out3.values())
    check("T3.1 hot 被等比拉长到预算内", rate3 <= 900.5, f"{rate3:.1f} req/h")
    check("T3.2 拉长后仍小于层上限语义 (间隔 > 1h)", out3["h0"] > 3600,
          str(out3["h0"]))

    print("== T4 空输入安全 ==")
    check("T4.1 空 tiers → 空结果", SP.compute_tier_intervals({}, {}) == {})

    print("== T5 P1-1 评论腿的预算口径 (2026-09-17) ==")
    # 评论 tick 增量腿上线后, 每个到期 sub 每轮多 1 次请求 → 预算守卫必须算上它,
    # 否则"守卫说没超预算"但实际请求量翻倍 → 挤掉 C2/P1/P2 的额度。
    _t5 = {f"h{i}": 2 for i in range(20)}
    _t5.update({f"t{i}": 0 for i in range(2000)})
    _c5 = {k: 3600 for k in _t5}
    _base = SP.compute_tier_intervals(_t5, _c5, budget_per_hour=1800)
    _with = SP.compute_tier_intervals(_t5, _c5, budget_per_hour=1800, comment_min_iv=1800)

    def _rate(d, cm=0):
        r = 0.0
        for iv in d.values():
            iv = max(SP.MIN_INTERVAL, int(iv))
            r += 3600.0 / iv
            if cm:
                r += 3600.0 / max(iv, int(cm))
        return r

    check("T5.1 旧口径 (不算评论腿) 总速率 ≤ 预算", _rate(_base) <= 1800 * 1.001,
          "%.0f req/h" % _rate(_base))
    check("T5.2 ★新口径 (算上评论腿) 总速率仍 ≤ 预算", _rate(_with, 1800) <= 1800 * 1.001,
          "%.0f req/h" % _rate(_with, 1800))
    check("T5.3 ★评论腿让间隔**变长** (不是放行超预算)",
          all(_with[k] >= _base[k] for k in _t5)
          and any(_with[k] > _base[k] for k in _t5))
    check("T5.4 向后兼容: 不传 comment_min_iv 逐值等于旧行为",
          _base == SP.compute_tier_intervals(_t5, _c5, budget_per_hour=1800,
                                             comment_min_iv=0))


def test_db() -> int:
    dsn = os.environ.get("VIBEDOLLAR_PG_DSN", "")
    if not dsn:
        print("SKIP(DB): VIBEDOLLAR_PG_DSN 未设置")
        return 0
    if "test" not in dsn.rsplit("/", 1)[-1]:
        print("REFUSE: 目标库名不含 'test'")
        return 2
    from vibedollar_v2.pipeline import sub_pull as SP

    SUBS = {"c4_hot": 2, "c4_tail": 0}
    # 大小写混合的名字也必须有份 (2026-09-12 实测踩坑: tiers 是小写键, 写库用原名,
    # 直接用 tiers 的键 UPDATE → 混合大小写的 sub 一行都改不到)
    MIXED = "C4_Mixed_Hot"
    c = SP._conn()
    try:
        # 清场用**前缀** (c4*): 覆盖大小写变体与上一轮遗留 (含 MIXED/MIXED.upper()),
        # 否则 INSERT 会撞 product_sub_list 主键 (实测)
        for _sql in ("DELETE FROM sub_pull_state WHERE LEFT(lower(sub),2)='c4'",
                     "DELETE FROM sub_monitor WHERE LEFT(lower(sub),2)='c4'",
                     "DELETE FROM product_sub_list WHERE LEFT(lower(sub),2)='c4'"):
            c.execute(_sql)
        c.commit()
        c.execute("INSERT INTO product_sub_list (sub_id, sub, source, added_at) "
                  "VALUES (?,?,?,?)",
                  (990777, "c4_hot", "agent", time.strftime("%Y-%m-%d %H:%M:%S")))
        c.execute("INSERT INTO product_sub_list (sub_id, sub, source, added_at) "
                  "VALUES (?,?,?,?)",
                  (990778, MIXED, "agent", time.strftime("%Y-%m-%d %H:%M:%S")))
        for s in list(SUBS) + [MIXED]:
            c.execute("DELETE FROM sub_pull_state WHERE sub=?", (s,))
            c.execute("DELETE FROM sub_monitor WHERE sub=?", (s,))
            c.execute("INSERT INTO sub_monitor (sub, status, created_at) "
                      "VALUES (?,?,?)", (s, "active", time.strftime("%Y-%m-%d %H:%M:%S")))
            c.execute("INSERT INTO sub_pull_state (sub, current_interval, last_pull_at, "
                      "last_post_ids, empty_streak, created_at) VALUES (?,?,?,?,?,?)",
                      (s, 86400, "", "[]", 0, time.strftime("%Y-%m-%d %H:%M:%S")))
        c.commit()
        print("== T5 全池应用 (只报 / 落库) ==")
        dry = SP.apply_tier_intervals(write=False)
        r1 = c.execute("SELECT current_interval FROM sub_pull_state WHERE sub='c4_hot'"
                       ).fetchone()
        check("T5.1 write=False 不改库", int(r1[0]) == 86400, str(r1))
        check("T5.2 报告含分层计数与速率",
              dry.get("hot", 0) >= 1 and dry.get("rate_projected", 0) > 0, str(dry))
        SP.apply_tier_intervals(write=True)
        r2 = c.execute("SELECT current_interval FROM sub_pull_state WHERE sub='c4_hot'"
                       ).fetchone()
        r3 = c.execute("SELECT current_interval FROM sub_pull_state WHERE sub='c4_tail'"
                       ).fetchone()
        check("T5.3 hot 被收紧到 1h", int(r2[0]) == 3600, str(r2))
        check("T5.4 tail 保持 24h", int(r3[0]) == 86400, str(r3))
        r4 = c.execute("SELECT current_interval FROM sub_pull_state "
                       "WHERE sub=?", (MIXED,)).fetchone()
        check("T5.6 混合大小写的 sub 也被应用 (键大小写归一)",
              int(r4[0]) == 3600, str(r4))
        # 大小写变体是**两行** (生产实测 'ADHD' 与 'adhd' 并存) → 两行都要改到
        c.execute("DELETE FROM sub_pull_state WHERE sub=?", (MIXED.upper(),))
        c.execute("DELETE FROM sub_monitor WHERE sub=?", (MIXED.upper(),))
        c.execute("INSERT INTO sub_monitor (sub, status, created_at) VALUES (?,?,?)",
                  (MIXED.upper(), "active", time.strftime("%Y-%m-%d %H:%M:%S")))
        c.execute("INSERT INTO sub_pull_state (sub, current_interval, last_pull_at, "
                  "last_post_ids, empty_streak, created_at) VALUES (?,?,?,?,?,?)",
                  (MIXED.upper(), 86400, "", "[]", 0,
                   time.strftime("%Y-%m-%d %H:%M:%S")))
        c.commit()
        SP.apply_tier_intervals(write=True)
        r5 = c.execute("SELECT current_interval FROM sub_pull_state WHERE sub=?",
                       (MIXED.upper(),)).fetchone()
        check("T5.7 大小写变体行也各自更新 (不塌陷)",
              int(r5[0]) == 3600, str(r5))
        rep = SP.pull_budget_report()
        check("T5.5 观测报告可用 (分层/速率/due/ETA)",
              all(k in rep for k in ("hot", "warm", "tail", "rate_per_hour",
                                     "due_now", "eta_min")), str(rep))

        print("== T6 到期判定必须用 current_interval (C4 关键修复) ==")
        # 走真实代码路径: tick_once 只应拉到"上次拉取 + 间隔 <= 现在"的 sub
        from vibedollar_v2.pipeline.providers import arctic_shift_provider as ASP

        class FakeProv:
            def __init__(self):
                self.calls = []

            def fetch_subreddit_posts(self, subreddit, limit=50, days=30,
                                      before=None, after_override=None):
                self.calls.append(subreddit)
                return []

        now = time.time()
        fmt = lambda ts: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        # c4_tail: 间隔 1h, 5 分钟前拉过 → 不到期; c4_hot: 间隔 1h, 2 小时前 → 到期
        c.execute("UPDATE sub_pull_state SET current_interval=3600, last_pull_at=? "
                  "WHERE sub='c4_tail'", (fmt(now - 300),))
        c.execute("UPDATE sub_pull_state SET current_interval=3600, last_pull_at=? "
                  "WHERE sub='c4_hot'", (fmt(now - 7200),))
        c.commit()
        try:
            c.execute("DELETE FROM source_circuit WHERE source='arctic_shift'")
            c.commit()
        except Exception:  # noqa: BLE001
            pass
        SP._RL_STREAK, SP._RL_UNTIL = 0, 0.0
        ASP._RATE_LIMITED = 0.0
        p = FakeProv()
        r = SP.tick_once(provider=p)
        pulled = {x["sub"] for x in r.get("pulled", [])}
        check("T6.1 未到期 (5 分钟前拉过 / 间隔 1h) 不被拉",
              "c4_tail" not in pulled, str(sorted(pulled))[:120])
        check("T6.2 已到期 (2 小时前 / 间隔 1h) 被拉到", "c4_hot" in pulled,
              str(sorted(pulled))[:120])
    finally:
        # 清理: 先 rollback (前面任何报错都会把事务置 aborted, 后续语句全失败) +
        # 逐条 best-effort, 免得清理本身把测试搞崩
        for _s in list(SUBS) + [MIXED, MIXED.upper()]:
            for _sql in ("DELETE FROM sub_pull_state WHERE sub=?",
                         "DELETE FROM sub_monitor WHERE sub=?",
                         "DELETE FROM product_sub_list WHERE lower(sub)=lower(?)"):
                try:
                    c.rollback()
                    c.execute(_sql, (_s,))
                    c.commit()
                except Exception as e:  # noqa: BLE001
                    print("   (cleanup warn:", str(e)[:60], ")")
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


def main() -> int:
    test_pure()
    rc = test_db()
    fails = [x for x in _RESULTS if not x[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, n, d in fails:
        print(f"FAILED: {n} {d}")
    return (1 if fails else 0) or rc


if __name__ == "__main__":
    sys.exit(main())
