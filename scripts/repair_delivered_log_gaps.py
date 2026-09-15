#!/usr/bin/env python3
"""repair_delivered_log_gaps.py — 一次性回填 `delivered_log` 的两处历史缺口。

背景 (2026-09-15 业务机实测):
  ① `sub_id = 0` —— 全库 **417 行, 全部落在 2026-08** (列加入前的老行, 非现行 bug);
     其中 **154 行**能从 `lead_pool` 按 (api_key, url_hash) 找回真实 sub_id。
  ② `body` 为空 —— **465 行** (460 在 2026-08, 5 在 2026-09);
     其中 **68 行**能从多源回退 (post_store / lead_pool) 取回
     —— 与 09-12「弹窗正文都是空」同因: 只是"没去别的表取", 不是数据不存在。
  其余**不可恢复**: `post_store` 已按 sub 分档过期 (deep 90 天 / 其他 7 天 + 每 sub 最新 3000 条),
  `lead_pool` 行也已清理 —— 这是语料保质期的设计后果, 不是 bug。

交付侧的**真因**已另行修复 (`mcp_server.py`: 交付快照改用多源回退, 2026-09-15),
本脚本只负责把**存量**能救的救回来。

用法:
  python scripts/repair_delivered_log_gaps.py            # 干跑 (默认, 不写库)
  python scripts/repair_delivered_log_gaps.py --apply    # 实际回填

幂等: 只更新仍为 0 / 仍为空的行, 重复跑不会覆盖已有值, 也不会覆盖别人后来写的值。
"""
from __future__ import annotations

import argparse


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库 (默认只干跑)")
    a = ap.parse_args()

    from vibedollar_v2.pipeline.db import db_conn
    from vibedollar_v2.pipeline.metrics import delivered_body

    conn = db_conn()
    try:
        sub_zero = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE COALESCE(sub_id,0)=0").fetchone()[0]
        body_empty = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE COALESCE(body,'')=''").fetchone()[0]
        print("回填前: sub_id=0 -> %d 行; body 空 -> %d 行" % (sub_zero, body_empty))

        # ── ① sub_id: 从 lead_pool 按 (api_key, url_hash) 找回 ──
        sub_fixable = conn.execute(
            "SELECT COUNT(*) FROM delivered_log dl WHERE COALESCE(dl.sub_id,0)=0 "
            "AND EXISTS (SELECT 1 FROM lead_pool lp WHERE lp.api_key=dl.api_key "
            "AND lp.url_hash=dl.url_hash AND COALESCE(lp.sub_id,0)>0)").fetchone()[0]
        print("① sub_id=0 可回填: %d 行" % sub_fixable)
        if a.apply and sub_fixable:
            cur = conn.execute(
                "UPDATE delivered_log SET sub_id = ("
                "  SELECT lp.sub_id FROM lead_pool lp"
                "  WHERE lp.api_key=delivered_log.api_key AND lp.url_hash=delivered_log.url_hash"
                "    AND COALESCE(lp.sub_id,0)>0 LIMIT 1)"
                " WHERE COALESCE(sub_id,0)=0 AND EXISTS ("
                "  SELECT 1 FROM lead_pool lp WHERE lp.api_key=delivered_log.api_key"
                "  AND lp.url_hash=delivered_log.url_hash AND COALESCE(lp.sub_id,0)>0)")
            print("   -> 已更新 %d 行" % cur.rowcount)

        # ── ② body: 多源回退逐行取 (每行来源可能不同, 无法一条 SQL 解决) ──
        rows = conn.execute(
            "SELECT id, api_key, COALESCE(sub_id,0), COALESCE(url,''), COALESCE(url_hash,''), "
            "COALESCE(post_id,'') FROM delivered_log WHERE COALESCE(body,'')=''").fetchall()
        body_fixed = 0
        for rid, key, sid, url, uh, pid in rows:
            # 2026-09-15: delivered_body 的 lead_pool 查找**按 sub_id** 走,
            # 而 268 行的 sub_id 正是 0 → 不补这一步会漏掉一批 (实测漏 27 行)。
            # 这里就地解析真实 sub_id, 使 ② 不依赖 ① 是否已 apply(干跑数字才与实跑一致)。
            if not sid and uh:
                _r2 = conn.execute(
                    "SELECT COALESCE(sub_id,0) FROM lead_pool "
                    "WHERE api_key=? AND url_hash=? AND COALESCE(sub_id,0)>0 LIMIT 1",
                    (key, uh)).fetchone()
                if _r2:
                    sid = _r2[0]
            try:
                b, _src = delivered_body(conn, key, sid, url, uh)
            except Exception:  # noqa: BLE001 — 单行失败不影响其余
                b = ""
            if not (b or "").strip() and uh:
                # 再兜底: 忽略 sub_id 按 (api_key, url_hash) 找 —— body 是**帖子正文**,
                # 同一 url_hash 无论哪个订阅领走都是同一份文本, 放宽 sub_id 不会串数据。
                _r4 = conn.execute(
                    "SELECT body FROM lead_pool WHERE api_key=? AND url_hash=? "
                    "AND COALESCE(body,'')<>'' LIMIT 1", (key, uh)).fetchone()
                if _r4:
                    b = _r4[0]
            if not (b or "").strip() and pid:
                # 兜底: delivered_body 是按 URL 反解 post_id 的, URL 形态特殊的行会漏;
                # 而 delivered_log**已经存了** post_id, 直接拿它再查一次 post_store。
                _r3 = conn.execute(
                    "SELECT body FROM post_store WHERE post_id=? LIMIT 1", (pid,)).fetchone()
                if _r3 and (_r3[0] or "").strip():
                    b = _r3[0]
            if not (b or "").strip():
                continue
            if a.apply:
                conn.execute(
                    "UPDATE delivered_log SET body=? WHERE id=? AND COALESCE(body,'')=''",
                    (b, rid))
            body_fixed += 1
        print("② body 空可回填: %d 行 (不可恢复 %d 行 —— 语料已过期)"
              % (body_fixed, body_empty - body_fixed))

        if a.apply:
            conn.commit()
            after_sub = conn.execute(
                "SELECT COUNT(*) FROM delivered_log WHERE COALESCE(sub_id,0)=0").fetchone()[0]
            after_body = conn.execute(
                "SELECT COUNT(*) FROM delivered_log WHERE COALESCE(body,'')=''").fetchone()[0]
            print("回填后: sub_id=0 -> %d 行; body 空 -> %d 行" % (after_sub, after_body))
        else:
            print("(干跑 —— 未写库; 确认无误后加 --apply)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
