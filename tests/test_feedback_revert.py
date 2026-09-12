"""C-4(a) 验收测试 (2026-09-12) —— PG 集成 (临时库)。

契约: `consume_feedback` 消费 `scoring_feedback(irrelevant)` 时**校验最终态**:
  · 候选仍是 rejected → 正常降权 (avg_score −3, 即 FEEDBACK_PENALTY)
  · 候选已被人 override 翻成 delivered → **不降权**, 只标 consumed, 计入 `reverted`
理由: 不校验的话那笔 −3 会永久留在 product_keywords.avg_score, 而 F2 对
`query_count≥3 且 avg_score≤-6` 的 auto 词会自动退役 → "被反复误判又被反复纠正"的词
会被静默退役 (越用越坏)。

运行 (临时库):
    VIBEDOLLAR_PG_DSN=...vibedollar_test python tests/test_feedback_revert.py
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

NOW = time.strftime("%Y-%m-%d %H:%M:%S")
PID = 999001          # 测试用 product_id
KW = "c4revert_kw"
SUB = 999002          # 测试用 subscription id
RES: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RES.append((bool(cond), name, detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    dsn = os.environ.get("VIBEDOLLAR_PG_DSN", "")
    if not dsn:
        print("SKIP: VIBEDOLLAR_PG_DSN 未设置")
        return 0
    if "test" not in dsn.rsplit("/", 1)[-1]:
        print("REFUSE: 目标库名不含 'test'")
        return 2
    os.environ["VIBEDOLLAR_PG_DSN"] = dsn
    os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

    from vibedollar_v2.pipeline import word_optimizer as WO

    c = WO._conn()
    try:
        # ── 清场 + 造数 ──
        c.execute("DELETE FROM scoring_feedback WHERE kw=?", (KW,))
        c.execute("DELETE FROM lead_pool WHERE kw=?", (KW,))
        c.execute("DELETE FROM product_keywords WHERE kw=? AND product_id=?", (KW, PID))
        c.execute("DELETE FROM products WHERE product_id=?", (PID,))
        c.execute("DELETE FROM product_subs WHERE id=?", (SUB,))
        c.execute("INSERT INTO products (product_id, name, created_at) VALUES (?,?,?)",
                  (PID, "c4revert-test", NOW))
        # ⚠️ 必须同时给 product_id: 桥接链是 scoring_feedback.sub_id → product_subs.id
        # → product_subs.**product_id** → product_keywords.product_id。
        # 少了这一步 product_id 取到 0, 消费端会走"无产品实体 id 跳过"分支 (既不降权也不标
        # consumed) —— 第一次写这个测试就踩了, 三个失败全是这一个数据 bug 造成的。
        c.execute("INSERT INTO product_subs (id, api_key, product, product_id, status, "
                  "created_at) VALUES (?,?,?,?,?,?)",
                  (SUB, "c4k", "c4revert-test", PID, "active", NOW))
        c.execute("INSERT INTO product_keywords (product_id, kw, status, avg_score, "
                  "source, query_count, hit_count, last_observed) "
                  "VALUES (?,?,?,?,?,?,?,?)", (PID, KW, "active", 0, "auto", 5, 5, NOW))
        c.commit()

        # 两个候选: A 保持 rejected; B 被人翻成 delivered
        for lid, st in ((999101, "rejected"), (999102, "delivered")):
            c.execute("INSERT INTO lead_pool (id, sub_id, api_key, url, url_hash, title, "
                      "subreddit, status, created_at, delivered_at, kw) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (lid, SUB, "c4k", f"https://x/{lid}", f"h{lid}", "t", "s", st,
                       NOW, NOW, KW))
            c.execute("INSERT INTO scoring_feedback (api_key, sub_id, lead_id, url, "
                      "user_verdict, user_score, user_reason, kw, scored_at, consumed) "
                      "VALUES (?,?,?,?,?,?,?,?,?,0)",
                      ("c4k", SUB, lid, f"https://x/{lid}", "irrelevant", 0, "test", KW, NOW))
        c.commit()

        print("== T1 消费时校验最终态 ==")
        r = WO.consume_feedback()
        avg = c.execute("SELECT avg_score FROM product_keywords WHERE product_id=? AND kw=?",
                        (PID, KW)).fetchone()[0]
        check("T1.1 rejected 的那条照常降权 (avg_score = -3)",
              abs(float(avg) + 3.0) < 1e-6, f"avg_score={avg}")
        check("T1.2 已翻转的那条被计为 reverted", r.get("reverted", 0) >= 1,
              str(r.get("reverted")))
        check("T1.3 两条反馈都被标 consumed",
              c.execute("SELECT COUNT(1) FROM scoring_feedback WHERE kw=? AND consumed=0",
                        (KW,)).fetchone()[0] == 0)
        check("T1.4 penalized 只计 1 条", int(r.get("penalized", 0)) == 1,
              str(r.get("penalized")))

        print("== T2 幂等: 再跑一次不再降权 ==")
        r2 = WO.consume_feedback()
        avg2 = c.execute("SELECT avg_score FROM product_keywords WHERE product_id=? AND kw=?",
                         (PID, KW)).fetchone()[0]
        check("T2.1 avg_score 不变", abs(float(avg2) - float(avg)) < 1e-6, f"{avg} → {avg2}")
        check("T2.2 无新增 penalized", int(r2.get("penalized", 0)) == 0, str(r2.get("penalized")))
    finally:
        try:
            c.rollback()
            for sql, arg in (("DELETE FROM scoring_feedback WHERE kw=?", (KW,)),
                             ("DELETE FROM lead_pool WHERE kw=?", (KW,)),
                             ("DELETE FROM product_keywords WHERE kw=? AND product_id=?", (KW, PID)),
                             ("DELETE FROM products WHERE product_id=?", (PID,)),
                             ("DELETE FROM product_subs WHERE id=?", (SUB,))):
                try:
                    c.execute(sql, arg)
                    c.commit()
                except Exception:  # noqa: BLE001
                    c.rollback()
        finally:
            c.close()

    fails = [x for x in RES if not x[0]]
    print(f"\n=== {len(RES) - len(fails)}/{len(RES)} PASS ===")
    for _, n, d in fails:
        print(f"FAILED: {n} {d}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
