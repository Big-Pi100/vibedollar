"""vibe_submit_score 批量语义的**单一真源** (2026-09-2x, owner 选 §11.8-5 (b))。

**诚实背景 (别把它读成"新加了批量能力")**: `vibe_submit_score` 从 v3.1 起
签名就是 `scores: list[dict]` —— **一次调用传 N 条一直是支持的**, 线上自
2026-08 起就是如此; app 端 (`site/js/app.js::pendSubmitClick`) 也一直是一次
调用回传整批。真正的"1 条 1 次调用"发生在 **agent 客户端**, 是**用法**问题,
不是服务端缺能力: 旧工具文档没把"一次传 N 条"写成推荐路径, 也没有上限/逐条
归因, 于是 LLM 客户端很自然地逐条调 —— 而 pipeline 桶是**按调用**计数的
(free 10/min), 逐条调用就把吞吐压到 ~9 条/分钟。

缺的是三件事, 全部收在这里:
  ① **明确的单次上限** (超限**整单拒绝**, 绝不部分落库);
  ② **逐条失败可归因** (哪一条 / 数组里第几个 / 为什么 —— `code` + `index`,
     错误**不吞**);
  ③ **"一次调用 = 1 个 pipeline token (与条数无关)"** 的显式契约。

纯模块: **不 import fastmcp / 不连 DB** —— 守卫测试可直接跑
(与 `pipeline/lead_release.py` 同风格, 见 `tests/test_submit_score_batch_guards.py`)。
"""
from __future__ import annotations

import os

# 单次上限默认值。
# 100 的来历 (两条都能判伪, 不是拍脑袋):
#   · 与 `lead_release.WEB_PENDING_CAP_DEFAULT = 100` 对齐 —— 一次调用能把
#     一整捆"待评分"清单清完, 不会剩尾巴;
#   · ≥ **任何档位的单次领取上限** (free 20 / starter 30 / pro 50, 见
#     `vibe_leads` 的 clamp) → "领一批 → 一次回传"这条推荐路径**永不触顶**。
MAX_SCORES_PER_CALL_DEFAULT = 100

# 合法 verdict (与 vibe_submit_score 落库分支一一对应)
VERDICTS = ("relevant", "irrelevant")

# 合法 outcome (可选; 并入本次调用顺手标记交付行)
OUTCOMES = ("valid", "invalid", "contacted")

REASON_MAX = 800  # v2.1 (2026-09-08): 300→800 (评分理由进 invalid_sample)


def max_scores_per_call() -> int:
    """单次 `vibe_submit_score` 的条目上限 (env `VIBE_MAX_SCORES_PER_CALL` 可覆盖)。

    非法/非正值一律回落默认 100 (与 `lead_release` 的 `_env_int` 同口径:
    配置写错不该让工具直接不可用)。
    """
    try:
        n = int(str(os.environ.get("VIBE_MAX_SCORES_PER_CALL", "")).strip() or 0)
    except Exception:  # noqa: BLE001
        return MAX_SCORES_PER_CALL_DEFAULT
    return n if n > 0 else MAX_SCORES_PER_CALL_DEFAULT


def batch_too_large_error(got, max_n=None) -> dict:
    """超上限的**结构化**错误体 —— 整单拒绝 (一条都不写)。

    字段与限流错误体同族 (`code` / `bucket` / `hint`), 客户端可同一套解析:
      · `code="batch_too_large"`  · `max_batch` / `got` / `suggested_calls`
      · `partial=False`  ← **没有任何一条落库** (在开库/写库之前就 return 了)
      · `bucket_note`    ← 明确"本次调用仍占 1 个 pipeline token"
    """
    mx = int(max_n or max_scores_per_call())
    got = int(got or 0)
    chunks = -(-got // mx) if mx > 0 else 0
    return {
        "ok": False,
        "code": "batch_too_large",
        "error": f"scores batch too large: {got} > {mx} (单次上限)",
        "max_batch": mx,
        "got": got,
        "suggested_calls": chunks,
        "bucket": "pipeline",
        "partial": False,
        "bucket_note": (
            f"一次调用 = **1 个 pipeline token** (不论内含多少条); 拆成 {chunks} 次 "
            f"= {chunks} 个 token (free 档 10/min, starter 20, pro 40)。"
            f"本次超限**整单拒绝** —— 没有任何一条被写入, 请拆成 ≤{mx} 条后重发。"),
        "hint": (f"把 {got} 条拆成 {chunks} 次、每次 ≤ {mx} 条再调 "
                 f"(这是正常的批量路径, 不是错误); 注意拆开后是 {chunks} 个 "
                 f"pipeline token, 不是 1 个"),
    }


def parse_score_item(raw, index: int = 0):
    """单条归一 → `(ok_item, err)` (恰好一个非 None)。**不碰 DB**。

    err 永远带 `index` (在原数组里的 0 基位置) 与 `code` —— 即使客户端把 `id`
    写错或根本没给 `id`, 也能唯一定位到坏条目 ("哪条失败要说清哪条")。
    """
    if not isinstance(raw, dict):
        return None, {"index": index, "id": None, "code": "bad_item",
                      "err": f"scores[{index}] 不是对象 (拿到 {type(raw).__name__})"}
    # 2026-09-2x: `id` 是**权威字段名**; `lead_id` 作为**兼容别名**接受 ——
    # `vibe_export_leads` 与多数文档把同一条线索叫 `lead_id`, 客户端照着写就会
    # 只给 lead_id; 旧行为是整条进 bad_id (典型的"文档与接口不一致"坑)。
    raw_id = raw.get("id")
    if raw_id is None:
        raw_id = raw.get("lead_id")
    try:
        lid = int(raw_id)
    except (TypeError, ValueError):
        return None, {"index": index, "id": raw_id, "code": "bad_id",
                      "err": f"scores[{index}].id 不是整数: {raw_id!r} (字段名 id, 兼容 lead_id)"}
    if lid <= 0:
        return None, {"index": index, "id": raw_id, "code": "bad_id",
                      "err": f"scores[{index}].id 必须为正整数: {raw_id!r} (字段名 id, 兼容 lead_id)"}
    verdict = str(raw.get("verdict") or "").strip().lower()
    if verdict not in VERDICTS:
        return None, {"index": index, "id": lid, "code": "bad_verdict",
                      "err": (f"scores[{index}] (id={lid}).verdict 非法: "
                              f"{verdict!r} — 只收 {' | '.join(VERDICTS)}")}
    try:
        uscore = int(raw.get("score") or 0)
    except (TypeError, ValueError):
        uscore = 0
    # 2026-09-21 (原则「模型层分工」第 4 条): **判定置信由调用方自己算好回传**
    #   (如 Jev/TypeSafe 的 Noul 概率)。服务端**只存不用** —— 绝不据它改 verdict/score,
    #   也不拿它做任何自动决定。缺省不传 = 与改动前完全一致 (向后兼容)。
    #   Noul 没有独立 confidence, 调用方一般传 |p-0.5|*2 之类的代理值; 这里只夹到 [0,1]。
    conf = raw.get("confidence")
    if conf is None or conf == "":
        conf = None
    else:
        try:
            conf = max(0.0, min(1.0, float(conf)))
        except (TypeError, ValueError):
            conf = None
    return {
        "index": index,
        "id": lid,
        "verdict": verdict,
        "score": uscore,
        "confidence": conf,
        "reason": str(raw.get("reason") or "")[:REASON_MAX],
        "outcome": str(raw.get("outcome") or "").strip().lower(),
    }, None


def parse_scores(scores):
    """整批归一 → `(ok_items, errors)`。**不碰 DB** (纯函数, 可单测)。

    `ok_items` 与 `errors` 的并集 = 输入条数 (不丢条): 非法条目进 errors,
    其余**照常**继续处理 —— 一条写坏不该拖垮整批 (这是"errors 不吞"的含义)。
    """
    ok, errs = [], []
    for i, raw in enumerate(scores or []):
        item, err = parse_score_item(raw, i)
        if err is None:
            ok.append(item)
        else:
            errs.append(err)
    return ok, errs


def batch_receipt(submitted, max_n=None) -> dict:
    """成功响应里的**桶回执** —— 让客户端看得见"这次只花了 1 个 token"。"""
    mx = int(max_n or max_scores_per_call())
    return {
        "submitted": int(submitted or 0),
        "max_batch": mx,
        "calls": 1,
        "bucket": "pipeline",
        "bucket_tokens": 1,
        "note": ("一次调用 = 1 个 pipeline token (不论内含多少条); "
                 f"上限 {mx} 条/次, 超限整单拒绝 (code=batch_too_large)"),
    }
