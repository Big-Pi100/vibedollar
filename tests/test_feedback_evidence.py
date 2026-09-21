#!/usr/bin/env python3
"""回灌证据门槛守卫 (2026-09-22 — P0 事故「假反馈把源词 avg_score 压到 -30」)。

事故事实 (线上实测): 素材采集器适配器把"整批没判出来"写成
irrelevant + score 0 + 空理由, 共 **18,143** 条进了 scoring_feedback; 回灌链
(consume_feedback) 每条扣 -3 并钳到 -30 → 8 个产品的 35~56 个源词 avg_score ≤ -6
(F2 退役线), 而 agent 读的正是它决定去留。

本文件钉住:
  ① feedback_has_evidence 的口径 (结构性, 不看语义);
  ② consume_feedback 的 SQL 真的把 score/reason 取出来并走这条门槛;
  ③ 零证据只标 consumed, **不降权**。

跑法: python tests/test_feedback_evidence.py
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


TOTAL = [0]


def ck(cond, label, detail=""):
    TOTAL[0] += 1
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


spec = importlib.util.spec_from_file_location(
    "wo_probe", ROOT / "vibedollar_v2/pipeline/word_optimizer.py")
wo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wo)
SRC = src("vibedollar_v2/pipeline/word_optimizer.py")


def t_predicate():
    print("== ① 证据口径 (结构性: score>0 或 reason 非空) ==")
    ck(wo.feedback_has_evidence("irrelevant", 0, "") is False,
       "①a 事故签名 irrelevant/0/空理由 -> 无证据")
    ck(wo.feedback_has_evidence("irrelevant", 0, None) is False,
       "①b reason=None 同 ①a")
    ck(wo.feedback_has_evidence("irrelevant", 1, "") is True,
       "①c 人端 app 发的 irrelevant/score=1 无理由 -> 有证据")
    ck(wo.feedback_has_evidence("irrelevant", 0, "与产品无关") is True,
       "①d agent 端带理由 -> 有证据")
    ck(wo.feedback_has_evidence("irrelevant", 5, "noise") is True, "①e 分+理由")
    ck(wo.feedback_has_evidence("irrelevant", 0, "   ") is False,
       "①f 全空白理由 = 空")
    ck(wo.feedback_has_evidence("relevant", 0, "") is False,
       "①g 非 irrelevant -> False (本函数只服务降权路径)")
    ck(wo.feedback_has_evidence("", 0, "") is False, "①h 空 verdict -> False")
    ck(wo.feedback_has_evidence("irrelevant", "40", "") is True,
       "①i 字符串分数也能解析")


def t_wiring():
    print("== ② 接线: SQL 取列 + 门槛生效 + 只标 consumed ==")
    ck("COALESCE(f.user_score, 0), COALESCE(f.user_reason, '')" in SRC,
       "②a SELECT 取出 user_score/user_reason")
    ck('if not feedback_has_evidence("irrelevant", f_score, f_reason):' in SRC,
       "②b 循环里调用门槛")
    ck('"no_evidence": no_evidence,' in SRC, "②c 返回体暴露 no_evidence (可观测)")
    seg = SRC.split("if not feedback_has_evidence")[1][:400]
    ck("consumed=1" in seg and "continue" in seg, "②d 零证据行只标 consumed 后 continue")
    ck("penalty" not in seg.split("continue")[0],
       "②e 零证据分支里没有降权写入")
    ck("UPDATE product_keywords SET avg_score" in SRC, "②f 降权写入仍只在有证据分支")


def main():
    t_predicate()
    t_wiring()
    print()
    # scripts/run_tests.sh 认这一行 (总-失败)/总 == 全绿
    print("=== %d/%d PASS ===" % (TOTAL[0] - len(FAILS), TOTAL[0]))
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
