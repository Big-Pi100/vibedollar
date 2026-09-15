"""评论匹配「按产品水位」验收测试 (2026-09-15) —— PG 集成测试 (真库真表)。

背景 (owner 决策, 替代 2026-08-21 的 N1 全局水位):
  原闸门是 comment_store.matched_at 的**全局**标记 —— 谁先搜到谁把评论吃掉,
  其他产品再也看不到。实测损失: 已消费 570 条 + 正在被抢 1,769 条;
  且 pid=206 的评论候选恒 0, 而它自己的词其实命中 192 条。
  现改为 per-(product_id, sub_id) 的 **fetched_at 水位** (存 pd_cursor)。

  为什么键必须带 sub_id: run_product_pipeline 是**按订阅**跑的, 而评论词是
  **按产品**取的。只按 product_id 存水位会让同一产品的两个订阅互相饿死。

 为什么用 fetched_at 而不是 created_utc: 实测 created_utc **78% 为空/0**
  (119,479/153,847), 拿它做水位会静默跳过绝大多数评论。

本测试:
  T1 水位空 → 该 (产品,订阅) 全量可见
  T2 **两个不同产品各拿到同一条评论** ← 核心修复 (旧代码这里必然是 0)
  T3 同一 (产品,订阅) 复跑 → 不重复入池 (水位生效)
  T4 pd_cursor 里两条水位键都在, 且值已推进
  T5 matched_at 仍被写 (降级为观测, 不破坏既有统计)
  T6 fts_match_comments 的 since 语义: 空/未来/边界
  T7 同一产品的**两个订阅**各拿一份 (键粒度带 sub_id 的证据)

运行 (必须在临时库上跑 —— 库名无 "test" 字样会拒绝执行):
    export VIBEDOLLAR_PG_DSN="<临时库 DSN, 库名须含 test>"
    /opt/vibedollar/venv/bin/python tests/test_comment_watermark.py

未设 VIBEDOLLAR_PG_DSN → 跳过 (不误连生产)。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DSN = os.environ.get("VIBEDOLLAR_PG_DSN", "")
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
MARK = "wmtest%d" % int(time.time())
CSUB = MARK + "_sub"          # comment_store.sub (合成 sub)
KW = MARK + "kw"              # 命中词 (放进 body, 由生成列 tsv 索引)
KEY = "vibedollar_t_wm_0001"
SUB_A, SUB_B, SUB_C = 991101, 991102, 991103      # 订阅 id (== lead_pool.sub_id)
PID_A, PID_B = 991101, 991102                     # 产品 id (水位键的前半)
N = 3                                             # 合成评论条数

_RESULTS: list = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _RESULTS.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    if not DSN:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置 (本地无 PG / 不误连生产)")
        return 0
    if "test" not in DSN.rsplit("/", 1)[-1]:
        print("REFUSE: 目标库名不含 test → 拒绝在非临时库上跑 (%s)" % DSN.rsplit("/", 1)[-1])
        return 2
    os.environ["VIBEDOLLAR_PG_DSN"] = DSN
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    from vibedollar_v2.pipeline import post_store, product_match

    c = post_store._conn()
    _keys = ["comment_since:%d:%d" % (PID_A, SUB_A),
             "comment_since:%d:%d" % (PID_B, SUB_B),
             "comment_since:%d:%d" % (PID_A, SUB_C)]

    def cleanup():
        try:
            c.execute("DELETE FROM comment_store WHERE comment_id LIKE ?", (MARK + "%",))
            c.execute("DELETE FROM lead_pool WHERE sub_id IN (?,?,?)", (SUB_A, SUB_B, SUB_C))
            c.execute("DELETE FROM lead_pool WHERE api_key=?", (KEY,))
            for k in _keys:
                c.execute("DELETE FROM pd_cursor WHERE key=?", (k,))
            c.commit()
        except Exception:  # noqa: BLE001
            pass

    cleanup()
    try:
        for i in range(N):
            c.execute(
                "INSERT INTO comment_store (comment_id, post_id, sub, author, body, "
                "url, score, fetched_at, matched_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("%sc%d" % (MARK, i), "%sp%d" % (MARK, i), CSUB, "u_wm",
                 "hello %s world %d" % (KW, i),
                 "https://www.reddit.com/r/%s/comments/%sp%d/x/" % (CSUB, MARK, i),
                 0, NOW, ""))
        c.commit()

        info = {"api_key": KEY}
        subs = [CSUB]

        # T1: 水位空 → 全量
        n_a = product_match._match_comments(PID_A, [KW], info, SUB_A, [KW], subs=subs)
        check("T1 水位空 → 该(产品,订阅)全量入池 (%d 条)" % N, n_a == N,
              "pooled=%s" % n_a)

        # T2: **核心** —— 另一个产品同样拿到 (旧全局闸门下这里必然是 0)
        n_b = product_match._match_comments(PID_B, [KW], info, SUB_B, [KW], subs=subs)
        check("T2 另一产品也拿到同一条评论 (旧代码必为 0)", n_b == N,
              "pooled=%s (旧全局 matched_at 下应为 0)" % n_b)

        # T3: 同一 (产品,订阅) 复跑 → 水位挡住
        n_a2 = product_match._match_comments(PID_A, [KW], info, SUB_A, [KW], subs=subs)
        check("T3 同(产品,订阅)复跑 → 不重复入池 (水位生效)", n_a2 == 0,
              "pooled=%s" % n_a2)

        # T7: 同一产品的**另一个订阅**也能拿到 (证明键粒度必须带 sub_id)
        n_c = product_match._match_comments(PID_A, [KW], info, SUB_C, [KW], subs=subs)
        check("T7 同产品的另一订阅各拿一份 (键粒度带 sub_id 的证据)", n_c == N,
              "pooled=%s (若水位只按 product_id 存, 这里会是 0)" % n_c)

        # T4: 水位键都在且已推进
        rows = c.execute("SELECT key, value FROM pd_cursor WHERE key IN (?,?,?)",
                         tuple(_keys)).fetchall()
        vals = {r[0]: r[1] for r in rows}
        check("T4 pd_cursor 三条水位键都在且非空", len(vals) == 3 and all(vals.values()),
              "keys=%d" % len(vals))
        check("T4b 水位值 >= 本轮开始时刻 (已推进)", all(v >= NOW for v in vals.values()),
              str(vals))

        # T5: matched_at 仍写 (观测不丢)
        m = c.execute("SELECT COUNT(*) FROM comment_store WHERE comment_id LIKE ? "
                      "AND COALESCE(matched_at,'')<>''", (MARK + "%",)).fetchone()[0]
        check("T5 matched_at 仍被写 (降级为观测, 既有统计不破)", m == N,
              "matched=%s/%s" % (m, N))

        # T6: since 语义
        full = post_store.fts_match_comments(KW, subs=[CSUB], limit=None, since="")
        fut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 3600))
        none = post_store.fts_match_comments(KW, subs=[CSUB], limit=None, since=fut)
        check("T6 since='' → 全量 (%d)" % N, len(full) == N, "hit=%d" % len(full))
        check("T6b since=未来 → 0 (旧评论被水位挡住)", len(none) == 0, "hit=%d" % len(none))
    finally:
        cleanup()
        c.close()

    fails = [r for r in _RESULTS if not r[0]]
    print("\n=== %d/%d PASS ===" % (len(_RESULTS) - len(fails), len(_RESULTS)))
    for _, name, detail in fails:
        print("FAILED: %s %s" % (name, detail))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
