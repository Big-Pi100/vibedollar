"""P0-1/P0-2: 评论交付保护 (delivered_log.comment_id + cleanup_comments 反连接) —— 守卫。

背景 (docs/post-comment-unified-pull-design-20260916.md §2 第 7 条, owner 已批):
  帖早就有交付保护 (cleanup_expired 里 NOT EXISTS delivered_log.post_id), **评论没有** ——
  交付时用的那份评论正文可能被下一轮清理删掉; 而 delivered_log 当时**没有 comment_id 列**。
  P0-1 = 加列 + 交付那一刻把来源评论的 id 记下来; P0-2 = 清理时按它豁免。

覆盖:
  P1 cleanup_comments 两条腿都带 NOT EXISTS 反连接 (按 comment_id)
  P2 ★纪律: 绝不用 NOT IN(子查询) 做保护 (实测那一版 4.5 小时 DELETE)
  P3 列不存在 (老库未迁移) → 退化为原行为, 不让清理整体失败
  P4 mcp_server 迁移加了 delivered_log.comment_id 列
  P5 交付写入带 comment_id (INSERT + 老行补写)
  P6 delivered_body 的 want_id **默认 False** (老调用方零改动), 且评论分支返回 comment_id
运行: python tests/test_comment_protection.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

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


_PS = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "post_store.py"),
           encoding="utf-8").read()
_MC = open(os.path.join(_ROOT, "vibedollar_v2", "mcp_server.py"), encoding="utf-8").read()
_MT = open(os.path.join(_ROOT, "vibedollar_v2", "pipeline", "metrics.py"),
           encoding="utf-8").read()

print("== P0-1/P0-2. 评论交付保护 ==")
check("P1 cleanup_comments 带 NOT EXISTS 反连接 (按 comment_id)",
      "AND NOT EXISTS (SELECT 1 FROM delivered_log d " in _PS
      and "d.comment_id = cm.comment_id" in _PS and _PS.count("{keep_c}") == 2)
check("P2 ★纪律: 保护绝不用 NOT IN(子查询)",
      "comment_id NOT IN (SELECT" not in _PS and "NOT IN (SELECT 1 FROM delivered_log" not in _PS)
check("P3 列不存在 → 退化 (探测 comment_id 后才拼 keep_c)",
      'if "comment_id" in _dlc else ""' in _PS)
check("P4 mcp_server 迁移: delivered_log 加 comment_id 列",
      '_migrate_add_column(conn, "delivered_log", "comment_id"' in _MC)
check("P5 交付写入带 comment_id (INSERT 列表 + 老行补写)",
      "body, post_id, comment_id, outcome" in _MC
      and "SET body=?, post_id=?, comment_id=?" in _MC
      and "want_id=True" in _MC)
check("P6 delivered_body: want_id 默认 False (老调用方零改动) + 评论分支带出 comment_id",
      'snapshot: str = "", want_id: bool = False' in _MT
      and "SELECT comment_id, body FROM comment_store" in _MT)
check("P6b 旧的 2 元组调用仍然拿到 2 元组 (三元只在 want_id=True 时)",
      'if want_id else (row[1], "comment_store")' in _MT)

print()
print("PASSED=%d FAILED=%d" % (PASSED, FAILED))
sys.exit(1 if FAILED else 0)
