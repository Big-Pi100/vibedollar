#!/usr/bin/env python3
"""素材评分映射守卫 (2026-09-22 — P0 事故「整批默认 irrelevant」的调用方一侧)。

事故事实 (线上实测): case_sources/material/run.py 的 _score_batch 在 LLM 回传
形状认不出来时, **把整批候选按默认 irrelevant/score 0/空理由回传** ——
sub 278 4055/4055、sub 289 3306/3306 全"无关", 交付率 0, 假反馈进回灌链把源词
avg_score 压到 -30。本文件钉住新契约:

  ① 形状识别覆盖四种真实回传 (对象数组 / 裸对象 / 包装对象 / raw 文本);
  ② **认不出来 / id 对不上 = 没有判定**, 返回空 -> 调用方跳过提交, 绝不伪造;
  ③ 能对上的按 id 对齐 (不再假设逐位 zip), 认不出的条目丢弃并计数。

跑法: python tests/test_material_score_parse.py
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import types

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []

if "requests" not in sys.modules:
    sys.modules["requests"] = types.ModuleType("requests")


TOTAL = [0]


def ck(cond, label, detail=""):
    TOTAL[0] += 1
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mr = _load("case_sources/material/run.py", "mat_run_probe")
# 注意: _score_batch 里是 `from pipeline.llm import call_llm` —— 运行时解析的是
# **包路径下的真模块**, 所以桩必须打在 pipeline.llm 上 (而不是另载一份同名文件)
import pipeline.llm as llm  # noqa: E402
POSTS3 = [{"id": 11, "title": "t11", "body": "b", "subreddit": "s"},
          {"id": 22, "title": "t22", "body": "b", "subreddit": "s"},
          {"id": 33, "title": "t33", "body": "b", "subreddit": "s"}]


def t_verdict():
    print("== ① verdict 归一 (认不出来 -> 空, 不默认) ==")
    for v in ("relevant", "RELEVANT", "Relevant", "yes", "true", "1"):
        ck(mr._normalize_verdict(v) == "relevant", "①a %r -> relevant" % v)
    for v in ("irrelevant", "IRRELEVANT", "no", "false", "0"):
        ck(mr._normalize_verdict(v) == "irrelevant", "①b %r -> irrelevant" % v)
    for v in ("", None, "maybe", "unknown"):
        ck(mr._normalize_verdict(v) == "", "①c %r -> 空 (丢弃)" % v)


def t_items():
    print("== ② 回传形状识别 ==")
    arr = [{"id": 1}, {"id": 2}]
    ck(mr._llm_score_items(arr) == arr, "②a 对象数组")
    ck(mr._llm_score_items({"id": 5, "verdict": "relevant"}) ==
       [{"id": 5, "verdict": "relevant"}], "②b 裸单对象")
    ck(mr._llm_score_items({"scores": arr}) == arr, "②c 包装对象 scores")
    ck(mr._llm_score_items({"results": arr}) == arr, "②d 包装对象 results")
    ck(mr._llm_score_items({"raw": '[{"id": 9, "verdict": "relevant"}]'}) ==
       [{"id": 9, "verdict": "relevant"}], "②e raw 里能再捞出数组")
    for bad in ({"error": "boom"}, {"raw": "没有 JSON"}, {}, "字符串", None,
                {"note": "既无 id 也无 wrapper"}):
        ck(mr._llm_score_items(bad) is None, "②f 认不出来 -> None: %s" % str(bad)[:40])


def t_map():
    print("== ③ 按 id 对齐 (对不上的丢弃) ==")
    items = [{"id": 22, "verdict": "relevant", "score": 88, "reason": "r22"},
             {"id": 11, "verdict": "irrelevant", "score": 3, "reason": "r11"}]
    out, st = mr._map_scores(POSTS3, items)
    ck([s["id"] for s in out] == [11, 22], "③a 命中 2 条且按入参顺序", [s["id"] for s in out])
    ck(st == {"matched": 2, "unmatched": 1, "bad_verdict": 0}, "③b 统计正确", st)
    ck(all(s["verdict"] in ("relevant", "irrelevant") for s in out), "③c verdict 合法")
    out, st = mr._map_scores(POSTS3, [{"id": "33", "verdict": "relevant"}])
    ck([s["id"] for s in out] == [33], "③d 字符串 id 仍能对上 (int 归一)")
    out, _ = mr._map_scores(POSTS3, [{"lead_id": 22, "verdict": "no"}])
    ck([s["id"] for s in out] == [22] and out[0]["verdict"] == "irrelevant",
       "③e lead_id 别名 + no -> irrelevant")
    out, st = mr._map_scores(POSTS3, [{"id": 11, "score": 99},
                                      {"id": 22, "verdict": "maybe"}])
    ck(out == [] and st["bad_verdict"] == 2, "③f 无 verdict / 非法 verdict 丢弃", st)
    out, _ = mr._map_scores(POSTS3, [{"id": 11, "verdict": "relevant", "score": 150},
                                     {"id": 22, "verdict": "relevant", "score": -5},
                                     {"id": 33, "verdict": "relevant", "score": "85"}])
    ck([s["score"] for s in out] == [100, 0, 85], "③g score 钳位 [0,100]",
       [s["score"] for s in out])


def t_score_batch():
    print("== ④ _score_batch: 没有判定就返回空 (不伪造) ==")
    old = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        ck(mr._score_batch(POSTS3, "p") == [], "④a 无 key -> [] (旧: 3 条 irrelevant)")
    finally:
        if old is not None:
            os.environ["DEEPSEEK_API_KEY"] = old
    os.environ["DEEPSEEK_API_KEY"] = "sk-test"
    try:
        cases = [
            ([{"id": 11, "verdict": "relevant", "score": 90, "reason": "x"},
              {"id": 22, "verdict": "irrelevant", "score": 0, "reason": "y"},
              {"id": 33, "verdict": "irrelevant", "score": 0, "reason": "z"}], 3,
             "④b 对象数组 -> 3 条"),
            ({"id": 11, "verdict": "relevant", "score": 70, "reason": "x"}, 1,
             "④c 裸单对象 -> 1 条"),
            ({"scores": [{"id": 11, "verdict": "relevant", "score": 70, "reason": "x"}]}, 1,
             "④d 包装对象 -> 1 条"),
            ({"raw": "模型输出没有 JSON"}, 0, "④e raw 认不出来 -> []"),
            ([{"id": 999, "verdict": "relevant", "score": 90, "reason": "x"}], 0,
             "④f id 全对不上 -> [] (P0 事故用例, 旧实现给 3 条 irrelevant)"),
            ([{"id": 11, "verdict": "relevant", "score": 90, "reason": "x"}], 1,
             "④g 部分命中 -> 只交命中的 1 条"),
        ]
        for resp, want, label in cases:
            llm.call_llm = lambda *a, **k: resp
            got = mr._score_batch(POSTS3, "p")
            ck(len(got) == want, label + " (%d)" % len(got), got)
            if want == 0:
                ck(got == [], label + " — 必须是空列表不是默认 irrelevant", got)
        # dry_run **仍调 LLM** (调用方要打印预览), 但从不提交 —— 这是诊断路径,
        # 不能因为修事故就把它变成"永远空" (会静默丢掉线上排查手段)
        llm.call_llm = lambda *a, **k: [
            {"id": 11, "verdict": "relevant", "score": 90, "reason": "x"}]
        got = mr._score_batch(POSTS3, "p", dry_run=True)
        ck(len(got) == 1 and got[0]["id"] == 11,
           "④h dry_run 仍给预览 (1 条)", got)
    finally:
        os.environ.pop("DEEPSEEK_API_KEY", None)


def t_regression():
    print("== ⑤ 回归对照: 旧算法对同一个回传会写什么 ==")
    # 旧算法 (逐字符找第一对配平 {}) —— 已从 pipeline/llm.py 移除
    def _old_extract(text):
        depth, start = 0, -1
        for i, c in enumerate(text):
            if c == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0 and start >= 0:
                    return __import__("json").loads(text[start:i+1])
        return None
    arr_text = '[{"id": 11, "verdict": "relevant"}, {"id": 22, "verdict": "irrelevant"}]'
    old = _old_extract(arr_text)
    new = llm._extract_json(arr_text)
    ck(isinstance(old, dict) and old.get("id") == 11,
       "⑤a 旧算法把对象数组截成首元素 (事故根因)", old)
    ck(isinstance(new, list) and len(new) == 2, "⑤b 新算法给出完整数组", new)
    # 旧调用方路径: resp 是 dict 但取 scores/results/data -> [] -> 整批默认 irrelevant
    old_scores = (old.get("scores") or old.get("results") or old.get("data") or [])
    fabricated = [{"id": p["id"], "verdict": "irrelevant", "score": 0, "reason": ""}
                  for p in POSTS3]
    ck(old_scores == [] and len(fabricated) == 3,
       "⑤c 旧路径产出 3 条 irrelevant/score 0/空理由 (与线上 scoring_feedback 签名一致)")


def main():
    t_verdict()
    t_items()
    t_map()
    t_score_batch()
    t_regression()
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
