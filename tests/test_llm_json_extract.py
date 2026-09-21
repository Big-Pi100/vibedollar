#!/usr/bin/env python3
"""call_llm 的 JSON 提取守卫 (2026-09-22 — P0 事故「素材评分整批默认 irrelevant」)。

事故链条 (实测复现):
  · 素材评分 (case_sources/material/run.py) 让 LLM 输出 **对象数组**
    [{"id":..,"verdict":..}, ...];
  · pipeline/llm.py 的 call_llm 逐字符找第一对配平 {} -> 对对象数组**只返回第一个元素**
    (数组分支 regex 对含对象的数组不可达);
  · 调用方按 resp["scores"] 取 -> 空列表 -> 整批被默认成 irrelevant/score 0/空理由;
  · sub 278 累计 4055/4055、sub 289 3306/3306 全部"无关", 交付率 0, 且这些假反馈
    进回灌链把源词 avg_score 压到 -30。

本文件钉住 _extract_json 的**第一个顶层 JSON 值**语义 (对象数组是核心用例)。
跑法: python tests/test_llm_json_extract.py
"""
from __future__ import annotations

import importlib.util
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


TOTAL = [0]


def ck(cond, label, detail=""):
    TOTAL[0] += 1
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


# requests 只被网络调用用到 —— 提取逻辑是纯函数, 测试里塞桩避免依赖
if "requests" not in sys.modules:
    sys.modules["requests"] = types.ModuleType("requests")

spec = importlib.util.spec_from_file_location("llm_probe", ROOT / "pipeline/llm.py")
llm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(llm)
EX = llm._extract_json
FENCE = "```"


def t_object_array():
    print("== ① 对象数组 (P0 事故用例): 返回**全部**条目, 不是首元素 ==")
    arr = EX('[{"id": 1, "verdict": "relevant"}, {"id": 2, "verdict": "irrelevant"}]')
    ck(isinstance(arr, list), "①a 返回 list", type(arr).__name__)
    ck(arr == [{"id": 1, "verdict": "relevant"},
               {"id": 2, "verdict": "irrelevant"}], "①b 两条都在 (旧实现只给首条)", arr)
    ck(len(EX('  [ {"id": 7} ]  ')) == 1, "①c 前后空白可容忍")
    ck(EX('[{"a": {"b": [1, 2]}}, {"c": 3}]') ==
       [{"a": {"b": [1, 2]}}, {"c": 3}], "①d 嵌套数组/对象不截断")
    ck(EX('\n\n[{"id": 1}]\n\n') == [{"id": 1}], "①e 前后换行可容忍")


def t_single_object():
    print("== ② 单对象 (绝大多数调用方): 行为与旧实现一致 ==")
    ck(EX('{"supply_side": "a", "demand_side": "b"}') ==
       {"supply_side": "a", "demand_side": "b"}, "②a 裸对象 -> dict")
    ck(EX('结果如下:\n{"verdict": "consistent"}') == {"verdict": "consistent"},
       "②b 前缀正文 + 对象")
    ck(EX('{"id": 1} 之后还有解释文字') == {"id": 1}, "②c 尾随正文不吞错")
    ck(EX('{"kw": ["a", "b"]}') == {"kw": ["a", "b"]},
       "②d 对象里含数组 -> dict (词表初始化包装形状)")


def t_fenced_and_prose():
    print("== ③ markdown 围栏与正文 ==")
    ck(EX('\n' + FENCE + 'json\n[{"id": 1}]\n' + FENCE + '\n') == [{"id": 1}],
       "③a json 围栏 + 数组")
    ck(EX('\n' + FENCE + '\n{"a": 1}\n' + FENCE + '\n') == {"a": 1},
       "③b 无语言围栏 + 对象")
    ck(EX('note [see below]: {"id": 9}') == {"id": 9},
       "③c 正文里先出现 [ 但不是 JSON -> 退回落后的 { 位置")
    ck(EX('["a", "b"]') == ["a", "b"], "③d 纯字符串数组 (词表初始化场景)")


def t_unparseable():
    print("== ④ 认不出来 -> None (调用方据此**不提交**, 不得伪造) ==")
    ck(EX("") is None, "④a 空文本")
    ck(EX("   ") is None, "④b 全空白")
    ck(EX("模型没有输出 JSON") is None, "④c 纯正文")
    ck(EX("[未闭合的数组") is None, "④d 截断 (max_tokens 用尽)")
    ck(EX('{"id": 1') is None, "④e 未闭合对象")


def main():
    t_object_array()
    t_single_object()
    t_fenced_and_prose()
    t_unparseable()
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
