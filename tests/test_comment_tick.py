"""P1-1 评论 tick 增量腿 —— 纯函数逆测 (2026-09-17, owner "同意")。

背景 (为什么加这条腿):
  评论此前**没有** tick 增量腿 —— 只有 ①锚点刷新 (206 锚点 / 1 sub/20 分钟 / 7 天窗 / 300 帽)
  ②队列浅试货 (新 sub 一次性) ③P2 (--tier hot)。实测 2026-09-17: 有评论的 sub 只有 448 个
  (目录已体检 36,886) = 覆盖 **1.2%**, 且过去 4 小时零入库。

本测试覆盖 (纯函数, 无 DB / 无网络):
  C1-C6 comment_after_and_skip: 冷启动 / 最小间隔跳过 / 边界 / overlap 回退 / 脏时间戳
  P1-P6 provider 评论映射 _comment_to_dict: 滤 deleted/removed/无作者/无正文 /
         permalink 兜底 / parent_id / created_utc (单页与 roll **共用同一映射**)
  K1-K4 常量护栏

运行: python tests/test_comment_tick.py
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import sub_pull as SP            # noqa: E402
from vibedollar_v2.pipeline.providers.arctic_shift_provider import (  # noqa: E402
    ArcticShiftProvider)

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def fmt(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


NOW = int(time.time())
MIN_IV = SP.COMMENT_MIN_INTERVAL_S
BOOT = SP.COMMENT_FETCH_OVERLAP_S

print("== C. comment_after_and_skip (水位/跳过决策) ==")
# 2026-10-18 晚重写: 水位从 fetched_at(入库时刻) 改为 created_utc(内容时间),
# 并配合 order=asc → 语义从"回退重叠"变成"连续覆盖上界"。
check("C1 无水位/无拉取记录 → 引导起点 now-bootstrap (不回填历史)",
      SP.comment_after_and_skip("", 0, NOW) == (NOW - BOOT, False))
check("C2 刚拉过 60s → 跳过 (保护上游额度)",
      SP.comment_after_and_skip(fmt(NOW - 60), 123, NOW) == (None, True))
check("C3 边界: 恰好 MIN_INTERVAL 前 → **不跳过** (>= 语义)",
      SP.comment_after_and_skip(fmt(NOW - MIN_IV), 123, NOW)[1] is False)
check("C4 MIN_INTERVAL-1 秒前 → 仍跳过",
      SP.comment_after_and_skip(fmt(NOW - MIN_IV + 1), 123, NOW)[1] is True)
_mx = NOW - 86400
_after, _skip = SP.comment_after_and_skip(fmt(NOW - 3600), _mx, NOW)
check("C5 有内容时间水位 → after **恰等于** 水位 (不再减 overlap)",
      (not _skip) and _after == _mx, "%s" % (_after,))
check("C6 脏时间戳 + 无水位 → 引导 (重拉一段, 不卡死)",
      SP.comment_after_and_skip("2026-13-99 99:99:99", 0, NOW) == (NOW - BOOT, False))
check("C7 水位优先于引导 (有水位就不再用 bootstrap)",
      SP.comment_after_and_skip(fmt(NOW - MIN_IV), 999, NOW)[0] == 999)

print("== P. provider 评论映射 (_comment_to_dict, 单页与 roll 共用) ==")
PV = object.__new__(ArcticShiftProvider)      # 绕过 __init__ (不读 env / 不建连接)
check("P1 deleted 正文 → 丢弃", PV._comment_to_dict({"body": "[deleted]", "author": "a"}) is None)
check("P2 removed 正文 → 丢弃", PV._comment_to_dict({"body": "[removed]", "author": "a"}) is None)
check("P3 无作者 → 丢弃", PV._comment_to_dict({"body": "hi", "author": ""}) is None)
check("P4 空正文 → 丢弃", PV._comment_to_dict({"body": "", "author": "a"}) is None)
_d = PV._comment_to_dict({"id": "c1", "body": "hi", "author": "a", "subreddit": "SaaS",
                          "link_id": "t3_p1", "score": "7", "created_utc": 1789000000,
                          "parent_id": "t3_p1"})
check("P5 正常行: comment_id/正文/score(int)/created_utc(int)/parent_id 都映射",
      bool(_d) and _d["comment_id"] == "c1" and _d["body"] == "hi" and _d["score"] == 7
      and _d["created_utc"] == 1789000000 and _d["parent_id"] == "t3_p1", str(_d))
check("P6 无 permalink → 用 link_id 兜底拼出评论永久链",
      bool(_d) and _d["permalink"] == "https://www.reddit.com/r/SaaS/comments/p1/comment/c1/",
      str(_d.get("permalink") if _d else None))
_d2 = PV._comment_to_dict({"id": "c2", "body": "x", "author": "a", "subreddit": "s",
                           "permalink": "/r/s/comments/p/comment/c2/"})
check("P7 已有 permalink → 原样保留 (不覆盖上游给的)",
      bool(_d2) and _d2["permalink"] == "/r/s/comments/p/comment/c2/")

print("== K. 常量护栏 ==")
check("K1 评论腿默认开启 (False 即回到只有锚点腿的旧行为)", SP.COMMENT_TICK_ENABLED is True)
check("K2 同 sub 最小间隔 >= 10 分钟 (防与锚点/取货腿重复打)", SP.COMMENT_MIN_INTERVAL_S >= 600,
      str(SP.COMMENT_MIN_INTERVAL_S))
check("K3 单页 <= 100 (provider 上限)", 10 <= SP.COMMENT_PAGE <= 100, str(SP.COMMENT_PAGE))
check("K4 单轮上限 >= 1 且 << 单轮 batch 量级 (预算护栏存在)",
      1 <= SP.COMMENT_TICK_MAX_PER_ROUND <= 60, str(SP.COMMENT_TICK_MAX_PER_ROUND))

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
