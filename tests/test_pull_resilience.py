"""C3 取货调度验收测试 (2026-09-11) —— PG 集成 (临时库)。

契约:
  1. 价值分层 (§3.6): hot = 清单引用 ∪ 近 7 天交付; warm = 近 30 天入池; tail = 其余。
  2. tick 排序: hot > warm > tail, 再欠产缺口, 再到期先后。
  3. **429 韧性**: 撞 429 → 立即结束整轮 (不再打下一个 sub); **不写**
     empty_streak / 不动间隔 / **不判死** (原实现把 429 当空结果 → 连续 3 次
     `pause_sub('dead_sub: 3 empty')` 把活 sub 判死 —— 生产已误伤 1 个);
     并指数退避 (1h→2h→4h→6h), 退避窗口内 tick 一个请求都不发。
  4. 成功一轮 → 限流 streak 复位。
  5. 非限流错误 (422/超时) → 该 sub 顺延 15 分钟排队尾 (不占下一轮队首)。

运行 (必须在临时库上):
    export VIBEDOLLAR_PG_DSN='postgresql://vibedollar:***@127.0.0.1:5432/vibedollar_test'
    cd /opt/vibedollar/_stg && /opt/vibedollar/venv/bin/python tests/test_pull_resilience.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# provider 里有历史遗留 import `from pipeline.providers import BaseProvider`
# (指向 /opt/vibedollar/pipeline 这个 v1 包) —— 生产 cwd 就在 /opt/vibedollar,
# 暂存树跑测试时要显式把生产根目录也放进 sys.path (只用于解析该 import)。
if "/opt/vibedollar" not in sys.path and Path("/opt/vibedollar").is_dir():
    sys.path.append("/opt/vibedollar")

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "")
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
OLD = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60 * 86400))
D7 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3 * 86400))
D10 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 10 * 86400))

_RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


class FakeProvider:
    """假 provider: 第 `fail_at` 次调用时模拟 429 (设 _RATE_LIMITED) 并返回空。"""

    def __init__(self, fail_at: int = 1, posts: int = 3, raise_err: bool = False):
        self.calls = 0
        self.fail_at = fail_at
        self.posts = posts
        self.raise_err = raise_err

    def fetch_subreddit_posts(self, subreddit, limit=50, days=30, before=None,
                              after_override=None):
        self.calls += 1
        from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp
        if self.calls == self.fail_at:
            _asp._RATE_LIMITED = time.time()      # 模拟 429 标记
            if self.raise_err:
                raise RuntimeError("empty: %s" % subreddit)
            return []
        return [{"id": "p%d_%d" % (self.calls, i), "subreddit": subreddit,
                 "title": "t", "author": "a", "created_utc": int(time.time()) - i,
                 "selftext": "body", "score": 1, "num_comments": 0,
                 "permalink": "/r/x/comments/p%d/x/" % i}
                for i in range(self.posts)]


def main() -> int:
    if not DSN:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置")
        return 0
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print("REFUSE: 目标库名不含 'test'")
        return 2
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    from vibedollar_v2.pipeline import sub_pull as SP
    from vibedollar_v2.pipeline.providers import arctic_shift_provider as ASP

    SUB_HOT_LIST = "c3_hot_list"
    SUB_HOT_DEL = "c3_hot_delivered"
    SUB_WARM = "c3_warm"
    SUB_TAIL = "c3_tail"
    SUBS = [SUB_HOT_LIST, SUB_HOT_DEL, SUB_WARM, SUB_TAIL]

    c = SP._conn()
    # ── 清场 + 造数 ──
    # 熔断器是**跨进程共享状态**: 上一轮测试/模拟失败会把它打开 → 之后所有 sub
    # 都被 "circuit open (skip)" 跳过 (实测: 重跑时 T2 拉不到任何 sub)。
    # 测试开始必须复位, 否则不可重复 (生产上正是这个熔断挡下了 429 风暴)。
    try:
        c.execute("DELETE FROM source_circuit WHERE source='arctic_shift'")
    except Exception:  # noqa: BLE001
        pass
    for t in ("sub_pull_state", "sub_monitor", "sub_pull_request"):
        for s in SUBS:
            c.execute(f"DELETE FROM {t} WHERE sub=?", (s,))
        # 同前缀的遗留 (调试/上一轮留下的 c3_* 也会"到期" → 打乱本轮计数)
        c.execute(f"DELETE FROM {t} WHERE LEFT(sub, 3) = ?", ("c3_",))
    c.execute("DELETE FROM product_sub_list WHERE LEFT(sub, 3) = ?", ("c3_",))
    c.execute("DELETE FROM lead_pool WHERE LEFT(subreddit, 3) = ?", ("c3_",))
    c.execute("DELETE FROM product_keywords WHERE LEFT(kw, 3) = ?", ("c3_",))
    # hot①: 清单引用 (列名是 added_at 不是 created_at)
    c.execute("INSERT INTO product_sub_list (sub_id, sub, source, added_at) "
              "VALUES (?,?,?,?)", (990001, SUB_HOT_LIST, 'agent', NOW))
    # hot②: 近 7 天交付
    c.execute("INSERT INTO lead_pool (id, sub_id, api_key, url, url_hash, title, "
              "subreddit, status, delivered_at, created_at) "
              "VALUES (?,?,?,?,?,?,?,?,?,?)",
              (995001, 990001, "c3_key", "https://x/c3d", "c3dhash", "t",
               SUB_HOT_DEL, "delivered", D7, D7))
    # warm: 近 30 天入池 (未交付)
    c.execute("INSERT INTO lead_pool (id, sub_id, api_key, url, url_hash, title, "
              "subreddit, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
              (995002, 990001, "c3_key", "https://x/c3w", "c3whash", "t",
               SUB_WARM, "new", D10))
    for s in SUBS:
        c.execute("INSERT INTO sub_monitor (sub, status, created_at) VALUES (?,?,?)",
                  (s, "active", NOW))
        # last_pull_at 空 = 立即到期
        c.execute("INSERT INTO sub_pull_state (sub, current_interval, last_pull_at, "
                  "last_post_ids, empty_streak, created_at) "
                  "VALUES (?,?,?,?,?,?)", (s, 3600, "", "[]", 0, NOW))
    c.commit()

    print("== T1 价值分层 ==")
    tiers = SP._value_tiers(c, SUBS, NOW)
    check("T1.1 清单引用 → hot", tiers.get(SUB_HOT_LIST) == 2, str(tiers))
    check("T1.2 近 7 天交付 → hot", tiers.get(SUB_HOT_DEL) == 2, str(tiers))
    check("T1.3 近 30 天入池 → warm", tiers.get(SUB_WARM) == 1, str(tiers))
    check("T1.4 其余 → tail", tiers.get(SUB_TAIL, 0) == 0, str(tiers))
    c.close()

    print("== T2 排序: hot 先拉 ==")
    SP._RL_STREAK, SP._RL_UNTIL = 0, 0.0
    ASP._RATE_LIMITED = 0.0
    p = FakeProvider(fail_at=99, posts=2)
    r = SP.tick_once(provider=p)
    order = [x["sub"] for x in r.get("pulled", [])]
    check("T2.1 四个 sub 全部拉到", len(order) == 4, str(order))
    hot_first = [s for s in order if s in (SUB_HOT_LIST, SUB_HOT_DEL)]
    check("T2.2 hot 排在 tail 之前",
          order.index(hot_first[0]) < order.index(SUB_TAIL), str(order))
    check("T2.3 打点: hot/warm/tail 计数",
          (r.get("tier_hot"), r.get("tier_warm"), r.get("tier_tail")) == (2, 1, 1),
          str((r.get("tier_hot"), r.get("tier_warm"), r.get("tier_tail"))))
    check("T2.4 batch=40 (小池)", r.get("batch") == SP.TICK_BATCH_SMALL, str(r.get("batch")))
    check("T2.5 成功一轮 streak 复位", SP._RL_STREAK == 0, str(SP._RL_STREAK))

    print("== T3 429: 整轮停止 + 不判死 + 退避 ==")
    c = SP._conn()
    for s in SUBS:
        c.execute("UPDATE sub_pull_state SET last_pull_at='', empty_streak=0 "
                  "WHERE sub=?", (s,))
    c.commit()
    c.close()
    SP._RL_STREAK, SP._RL_UNTIL = 0, 0.0
    ASP._RATE_LIMITED = 0.0
    p = FakeProvider(fail_at=1, raise_err=True)
    r = SP.tick_once(provider=p)
    check("T3.1 撞 429 → 只发 1 个请求就停", p.calls == 1, f"calls={p.calls}")
    check("T3.2 标记 rate_limited + streak=1",
          r.get("rate_limited") is True and r.get("rl_streak") == 1, str(r.get("rl_streak")))
    check("T3.3 退避窗口 ~1h", 3500 <= r.get("next_tick_in", 0) <= 3700,
          str(r.get("next_tick_in")))
    c = SP._conn()
    st = c.execute("SELECT sub, empty_streak, current_interval FROM sub_pull_state "
                   "WHERE sub=?", (SUB_HOT_LIST,)).fetchone()
    c.close()
    check("T3.4 429 不写 empty_streak (不再误判 dead_sub)", st and int(st[1]) == 0,
          str(st))
    check("T3.5 429 不改间隔", st and int(st[2]) == 3600, str(st))

    print("== T4 退避窗口内一个请求都不发 ==")
    p2 = FakeProvider(fail_at=99)
    r4 = SP.tick_once(provider=p2)
    check("T4.1 返回 rate_backoff 且 provider 未被调用",
          r4.get("skipped") == "rate_backoff" and p2.calls == 0, f"calls={p2.calls}")
    check("T4.2 明确的无候选 (pulled 空)", not (r4.get("pulled") or []), str(r4.get("pulled")))

    print("== T5 非限流错误 → 顺延排队尾 ==")
    SP._RL_STREAK, SP._RL_UNTIL = 0, 0.0
    ASP._RATE_LIMITED = 0.0
    c = SP._conn()
    for s in SUBS:
        c.execute("UPDATE sub_pull_state SET last_pull_at='' WHERE sub=?", (s,))
    c.commit()
    c.close()
    p3 = FakeProvider(fail_at=1, raise_err=True)

    # 用"非限流"错误: 让 provider 抛错但不设 _RATE_LIMITED
    class Boom(FakeProvider):
        def fetch_subreddit_posts(self, *a, **kw):
            self.calls += 1
            raise RuntimeError("boom: 422")

    p3 = Boom()
    r5 = SP.tick_once(provider=p3)
    c = SP._conn()
    fut = c.execute("SELECT last_pull_at FROM sub_pull_state WHERE sub=?",
                    (SUB_HOT_LIST,)).fetchone()
    c.close()
    check("T5.1 错误 sub 的 last_pull_at 被推到未来 (排队尾)",
          bool(fut) and str(fut[0]) > time.strftime("%Y-%m-%d %H:%M:%S"),
          str(fut))
    check("T5.2 该轮不算限流", r5.get("rate_limited") is False, str(r5.get("rate_limited")))

    fails = [x for x in _RESULTS if not x[0]]
    print(f"\n=== {len(_RESULTS) - len(fails)}/{len(_RESULTS)} PASS ===")
    for _, n, d in fails:
        print(f"FAILED: {n} {d}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
