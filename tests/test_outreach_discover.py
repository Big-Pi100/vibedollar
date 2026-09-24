#!/usr/bin/env python3
"""账号发现式监控 (outreach_monitor) 的守卫测试 —— 2026-09-25 owner:
"确定能通过账号正确跟踪就好了" (不要手工贴链接的入口, 账号发现必须靠得住)。

盯三件曾经会**静默丢触达**的事:
  ① 档案取数失败 (限流/超时) 原来返回 [] —— 和"没新评论"无法区分, 却照样推进游标
     ⇒ 那段时间的评论被永久跳过;
  ② 单页 limit=100 + sort=asc: 窗口内超过 100 条时只回最老的 100 条, 游标却推到当下 ⇒ 后面全丢;
  ③ 游标卡在 now(): 档案索引有延迟, 刚发还没收录的评论会被跳过。

跑法: python tests/test_outreach_discover.py
"""
from __future__ import annotations

import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vibedollar_v2.pipeline import outreach_monitor as om  # noqa: E402

FAILS: list[str] = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


SRC = (ROOT / "vibedollar_v2/pipeline/outreach_monitor.py").read_text(encoding="utf-8", errors="replace")


def t_match():
    """匹配规则: 帖级按 link_id=t3_<post_id>, 评论级按 parent_id=t1_<线索评论>。"""
    print("== ① 匹配规则 (纯函数, 真跑) ==")
    leads = [
        {"id": 11, "post_id": "abc123", "comment_id": "", "url": "u1"},
        {"id": 22, "post_id": "def456", "comment_id": "cmt999", "url": "u2"},
    ]
    comments = [
        {"id": "c1", "link_id": "t3_abc123", "parent_id": "t3_abc123", "created_utc": 100,
         "author": "u", "score": 1, "body": "hi"},                       # 帖级命中
        {"id": "c2", "link_id": "t3_def456", "parent_id": "t1_cmt999", "created_utc": 200,
         "author": "u", "score": 1, "body": "hi"},                       # 评论级命中
        {"id": "c3", "link_id": "t3_zzz000", "parent_id": "t3_zzz000", "created_utc": 300,
         "author": "u", "score": 1, "body": "hi"},                       # 与我们无关
    ]
    hits = om.match_comments(comments, leads)
    ids = sorted(int(h["lead_id"]) for h in hits)
    ck(ids == [11, 22], "①a 帖级 (link_id) 与评论级 (parent_id) 都能命中", ids)
    forms = {int(h["lead_id"]): h["form"] for h in hits}
    ck(forms.get(11) == "post" and forms.get(22) == "comment",
       "①b form 如实标注命中方式 (post / comment)", forms)
    ck(om.match_comments([comments[2]], leads) == [], "①c 与我们无关的评论不产生命中")
    # 前缀容忍: 库里可能存 t1_/t3_ 前缀, 也可能存裸 id
    ck(len(om.match_comments([{"id": "c9", "link_id": "abc123", "parent_id": "abc123"}], leads)) == 1,
       "①d 裸 id (无 t3_) 也能匹配到 post_id=abc123")


def t_fetch_failure():
    """取数失败必须与"成功但为空"区分 —— 否则游标推进 = 永久丢评论。"""
    print("== ② 取数失败 ≠ 没新评论 ==")
    ck("if data is None:" in SRC and "return None" in SRC,
       "②a fetch_author_comments: `_get` 返回 None → 返回 None (不返回 [])")
    ck("fetch_failed = True" in SRC and '"fetch_failed": True' in SRC,
       "②b discover_user: 取数失败走 fetch_failed 分支 (不静默当空)")
    i_fail = SRC.index('if fetch_failed:')
    i_adv = SRC.index("_advance_cursor(api_key, (_newest_seen")
    ck(i_fail < i_adv,
       "②c **失败分支在推进游标之前** —— 失败的那一轮绝不动游标 (顺序即语义)")


def t_paging_and_cursor():
    """翻页取全 + 游标停在最后一条评论 (留安全回退), 不卡 now()。"""
    print("== ③ 翻页 + 游标语义 ==")
    ck("DISCOVER_MAX_PAGES = 5" in SRC and "while pages < DISCOVER_MAX_PAGES:" in SRC,
       "③a 一轮翻页上限 (500 条), 防话痨账号吃满预算")
    ck("if len(page) < DISCOVER_LIMIT:" in SRC and "_since = _newest" in SRC,
       "③b 满一页就带着「本页最后一条时间」接着取下一页 (单页 100 的老做法会丢尾巴)")
    ck("DISCOVER_SAFETY_S = 7200" in SRC, "③c 游标安全回退 = 2 小时 (档案索引有延迟)")
    ck("_newest_seen - DISCOVER_SAFETY_S" in SRC,
       "③d 游标 = 最后一条评论时间 - 安全回退 (**不是 now()**)")
    ck("def _advance_cursor(api_key: str, ts: float | None = None)" in SRC
       and 'SET outreach_discover_at=? WHERE api_key=?' in SRC,
       "③e _advance_cursor 接受显式时间戳 (并真的写它)")
    ck("_seen_cid" in SRC and "match_comments(uniq, leads)" in SRC,
       "③f 翻页重叠按评论 id 去重后再匹配 (wrote 不重复计数)")
    ck(om.DISCOVER_SAFETY_S == 7200 and om.DISCOVER_MAX_PAGES == 5,
       "③g 常量可从模块读到 (可被巡检/测试引用)")


def t_signature():
    """调用方契约: fetch_author_comments 的三态返回要是文档化的。"""
    print("== ④ 返回三态有文档 ==")
    ck("失败返回 None" in SRC and "成功但为空返回 []" in SRC,
       "④a docstring 写明 None=失败 / []=成功为空 (后来人别改回去)")
    n = SRC.count("fetch_author_comments(")
    ck(n >= 2, "④b 调用点集中在 discover_user (单页调用已删)", n)


def t_mark_sent():
    """声明+即时核对 (mark_sent) 也不许把"取数失败"当成"帖里没评论"。"""
    print("== ⑤ mark_sent: 失败 ≠ 没找到 ==")
    i = SRC.index("def mark_sent(")
    body = SRC[i:i + 2500]
    ck("if data is None and post_id:" in body
       and "_mark_declared(delivered_id)" in body
       and '"fetch_failed": True' in body,
       "⑤a 档案取数失败 → 只记声明 (不写 state=unknown), 并如实回 fetch_failed")
    ck("if not mine:" in body and "_mark_declared(delivered_id, S_UNKNOWN)" in body,
       "⑤b 真的「帖里没评论」才记 unknown + 待确认 (交给下一轮按用户名发现)")


def main():
    t_match()
    t_fetch_failure()
    t_paging_and_cursor()
    t_signature()
    t_mark_sent()
    print()
    if FAILS:
        print("== %d 项失败 ==" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())