#!/usr/bin/env python3
"""账号养号体检 + 路线建议 (零 LLM; 纯函数与数据装配分离)。

owner 2026-09-2x: "karma 值的提升 —— 也就是养号, 这的确是个问题"。

诚实边界 (写死在代码里):
  · 服务端**不代养号**: 不发帖/不发评论/不刷 karma —— 那是 spam, 会把客户账号做死。
    养号只能由客户本人在真实对话里做。
  · 服务端能做的三件机械活: ① 量出门槛差多少 ② 路由(哪些社区现在就能发)
    ③ 复测趋势 (每次更新 profile 记一次 karma 快照)。

本模块只做 ①② 的判定逻辑 (纯函数), 数据由 mcp_server 装配。
"""
from __future__ import annotations

POSTABLE = "postable"            # 无归档门槛 + 该账号在此未被删 -> 现在就能发
GATE_UNMET = "gate_unmet"        # 有数值门槛且未达标 -> 先攒 karma
GATE_UNKNOWN = "gate_unknown"    # 归档只说有门槛没给数值 -> 无法核对, 先别硬发
SELF_REMOVED = "self_removed"    # 该账号在此社区**实测被删过** -> 最硬证据, 避开
HIGH_REMOVAL = "high_removal"    # 归档移除率偏高 -> 可发但谨慎

RATE_CARE = 0.15                 # 归档评论移除率 >= 15% -> high_removal
KARMA_PER_DAY_LO, KARMA_PER_DAY_HI = 5, 15   # 保守估计: 每天真实帮助性评论的净 karma


def _i(v, d=0):
    try:
        return int(v)
    except Exception:  # noqa: BLE001
        return d


def classify_sub(*, sub, gates=None, gates_stated=None, have_karma=None, have_age=None,
                 posted_n=0, removed_n=0, archive_removal_rate=None):
    """单个社区"现在能不能发" (证据优先级: 实测被删 > 归档数值门槛 > 归档只说有门槛)。"""
    g = gates or {}
    stated = list(gates_stated or [])
    need_k = _i(g.get("gate_karma"), -1)
    need_a = _i(g.get("gate_account_age"), -1)
    out = {"sub": sub, "posted": _i(posted_n), "removed": _i(removed_n),
           "need_karma": (need_k if need_k >= 0 else None),
           "need_account_age": (need_a if need_a >= 0 else None),
           "archive_removal_rate": archive_removal_rate}
    if _i(removed_n) > 0:
        out.update(state=SELF_REMOVED, gap=0,
                   why="这个账号在该社区实测被删过 %d 次 —— 比归档更硬的证据, 先避开" % _i(removed_n))
        return out
    if need_k >= 0 and (have_karma is None or _i(have_karma) < need_k):
        out.update(state=GATE_UNMET,
                   gap=((need_k - _i(have_karma)) if have_karma is not None else need_k),
                   why="归档门槛 karma >= %d, 你现在 %s" % (need_k, have_karma))
        return out
    if need_a >= 0 and (have_age is None or _i(have_age) < need_a):
        out.update(state=GATE_UNMET, gap=0,
                   why="归档门槛账号年龄 >= %d 天, 你现在 %s 天 (只能等)" % (need_a, have_age))
        return out
    if stated and need_k < 0 and need_a < 0:
        out.update(state=GATE_UNKNOWN, gap=0,
                   why="归档只说有门槛没给数值 (%s) —— 无法核对, 先别硬发" % ",".join(stated))
        return out
    rate = archive_removal_rate
    if rate is not None and float(rate or 0) >= RATE_CARE:
        out.update(state=HIGH_REMOVAL, gap=0,
                   why="该社区归档评论移除率 %.0f%% 偏高 —— 可发但谨慎 (先观察 1-2 条)"
                       % (float(rate) * 100))
        return out
    out.update(state=POSTABLE, gap=0, why="无已归档门槛, 该账号在此未被删 —— 现在就能发")
    return out


def build_plan(items, *, have_karma=None, have_age=None):
    """汇总成: 现在发哪些 / 先攒到多少 karma / 大约多久 / 明确不代养号。"""
    items = list(items or [])
    postable = [x for x in items if x.get("state") in (POSTABLE, HIGH_REMOVAL)]
    ramp = [x for x in items if x.get("state") == GATE_UNMET]
    unknown = [x for x in items if x.get("state") == GATE_UNKNOWN]
    avoid = [x for x in items if x.get("state") == SELF_REMOVED]
    needs = [x.get("need_karma") for x in ramp if x.get("need_karma")]
    target = max(needs) if needs else None
    gap = (max(0, int(target) - _i(have_karma)) if (target and have_karma is not None) else None)
    eta = ([max(1, gap // KARMA_PER_DAY_HI), max(1, gap // KARMA_PER_DAY_LO)] if gap else None)
    steps = []
    if postable:
        steps.append("1) 现在就能发: %s —— 每天 3-5 条真实对话, 不带链接/不提产品名"
                     % ", ".join("r/" + str(x["sub"]) for x in postable[:6]))
    if ramp:
        steps.append("2) 门槛未达: %s —— 去这些社区参与真实讨论攒 karma (目标 %s, 还差 %s)"
                     % (", ".join("r/" + str(x["sub"]) for x in ramp[:6]), target, gap))
    if unknown:
        steps.append("3) 门槛未知(归档没给数值): %s —— 各发 1 条低风险评论试水, 被删就记下来"
                     % ", ".join("r/" + str(x["sub"]) for x in unknown[:6]))
    if avoid:
        steps.append("4) 实测被删过, 先避开: %s"
                     % ", ".join("r/" + str(x["sub"]) for x in avoid[:6]))
    return {"postable_now": [x["sub"] for x in postable],
            "ramp_first": [x["sub"] for x in ramp],
            "gate_unknown": [x["sub"] for x in unknown],
            "avoid": [x["sub"] for x in avoid],
            "target_karma": target, "karma_gap": gap, "eta_days": eta,
            "steps": steps,
            "boundary": ("服务端不代养号 (不发帖/不发评论/不刷 karma —— 那是 spam, 会把账号做死); "
                         "养号只能由本人在真实对话里做, 这里只给门槛/路由/复测。")}
