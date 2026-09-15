#!/usr/bin/env python3
import os  # P1 2026-09-15: env-based DSN
"""post_store / comment_store 数据健康体检 (只读, 可反复跑)。

2026-09-13 owner 定调: "所有服务根基是 post_store 和 comment_store 的数据健康"
→ 本脚本是该根基的**例行体检**: 表/索引健康 + 数据质量 + 语料新鲜度 +
**下次 cleanup 会删多少行**(决定分批参数)。

用法: ./venv/bin/python store_health.py            # 全量(含清理预测, 较重)
      ./venv/bin/python store_health.py --quick    # 跳过清理预测
每条查询自带 statement_timeout — 绝不挂死。
"""
import sys
import time

import psycopg2

DSN = os.environ["VIBEDOLLAR_PG_DSN"]
QUICK = "--quick" in sys.argv
conn = psycopg2.connect(DSN)
conn.autocommit = True
cur = conn.cursor()


def q(label, sql, timeout_ms=120000, show_head=True):
    t0 = time.time()
    try:
        cur.execute("SET statement_timeout = %s", (timeout_ms,))
        cur.execute(sql)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description] if cur.description else []
        dt = time.time() - t0
        head = (" | ".join(cols)) if cols else ""
        print("  %-34s %s" % (label, head))
        for r in rows[:8]:
            print("      " + " | ".join("" if v is None else str(v) for v in r))
        if len(rows) > 8:
            print("      ... (%d 行)" % len(rows))
        if dt > 2:
            print("      (%.1fs)" % dt)
    except Exception as e:  # noqa: BLE001
        print("  %-34s ERR %s" % (label, str(e)[:110]))


def scalar(label, sql, timeout_ms=120000):
    try:
        cur.execute("SET statement_timeout = %s", (timeout_ms,))
        cur.execute(sql)
        r = cur.fetchone()
        print("  %-40s %s" % (label, r[0] if r else "None"))
    except Exception as e:  # noqa: BLE001
        print("  %-40s ERR %s" % (label, str(e)[:110]))


print("=" * 78)
print("post_store / comment_store 数据健康体检   %s" % time.strftime("%F %T"))
print("=" * 78)

print("\n[A] 当前活动 (有没有清理/DELETE 在跑)")
q("post_store 相关 backend", """
SELECT pid, state, coalesce(wait_event_type,'-') AS wait,
       now()-query_start AS dur, left(regexp_replace(query,'\\s+',' ','g'),58) AS q
FROM pg_stat_activity
WHERE query ILIKE '%post_store%' AND pid <> pg_backend_pid() ORDER BY query_start""")
scalar("锁等待 backend 数",
       "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock'")

print("\n[B] 表 / 索引体检")
q("表大小与元组", """
SELECT relname, pg_size_pretty(pg_total_relation_size(relid)) AS total,
       n_live_tup, n_dead_tup, n_tup_ins, n_tup_upd, n_tup_del,
       seq_scan, coalesce(idx_scan,0) AS idx_scan,
       coalesce(to_char(greatest(last_vacuum,last_autovacuum),'MM-DD HH24:MI'),'-') AS last_vac,
       coalesce(to_char(last_analyze,'MM-DD HH24:MI'),'-') AS last_anlz
FROM pg_stat_user_tables WHERE relname IN ('post_store','comment_store','comment_fetch_log','sub_reserve')""")
q("索引 (validity 必须全 t)", """
SELECT c.relname AS tbl, i.relname AS idx, x.indisvalid, x.indisready,
       pg_size_pretty(pg_relation_size(i.oid)) AS size
FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_class c ON c.oid=x.indrelid
WHERE c.relname IN ('post_store','comment_store') ORDER BY c.relname, i.relname""")

print("\n[C] post_store 数据质量")
q("空字段计数", """
SELECT count(*) AS total,
  count(*) FILTER (WHERE coalesce(sub,'')='') AS no_sub,
  count(*) FILTER (WHERE coalesce(title,'')='') AS no_title,
  count(*) FILTER (WHERE coalesce(body,'')='') AS no_body,
  count(*) FILTER (WHERE coalesce(url,'')='') AS no_url,
  count(*) FILTER (WHERE tsv IS NULL) AS tsv_null
FROM post_store""")
q("created_utc 区间与异常", """
SELECT to_char(to_timestamp(min(created_utc)),'MM-DD HH24:MI') AS oldest,
       to_char(to_timestamp(max(created_utc)),'MM-DD HH24:MI') AS newest,
       count(*) FILTER (WHERE created_utc <= 0) AS zero_ts,
       count(*) FILTER (WHERE created_utc > extract(epoch from now())+86400) AS future_ts
FROM post_store""")
q("sub 命名漂移 (应全 0)", """
SELECT count(*) FILTER (WHERE sub LIKE 'r/%') AS prefix_r,
       count(*) FILTER (WHERE sub <> lower(sub)) AS has_upper,
       count(*) FILTER (WHERE sub ~ '[^a-z0-9_]') AS bad_char,
       count(DISTINCT sub) AS subs
FROM post_store""")
q("post_id 形态 (应全 0 非 reddit id)", """
SELECT count(*) FILTER (WHERE post_id !~ '^[a-z0-9]{5,8}$') AS not_reddit_id,
       count(*) FILTER (WHERE length(post_id) > 12) AS long_id
FROM post_store""")
q("按天入库量 (近 10 天)", """
SELECT to_char(to_timestamp(created_utc),'MM-DD') AS d, count(*)
FROM post_store WHERE created_utc > extract(epoch from now()) - 12*86400
GROUP BY 1 ORDER BY 1""")
q("fetch 时间新鲜度", """
SELECT coalesce(to_char(max(fetched_at::timestamp),'MM-DD HH24:MI'),'-') AS last_fetch
FROM post_store""")

print("\n[D] comment_store 数据质量")
q("计数与字段", """
SELECT count(*) AS total,
  count(DISTINCT sub) AS subs,
  count(DISTINCT post_id) AS posts,
  count(*) FILTER (WHERE coalesce(body,'')='') AS no_body,
  count(*) FILTER (WHERE coalesce(sub,'')='') AS no_sub,
  count(*) FILTER (WHERE coalesce(post_id,'')='') AS no_post,
  count(*) FILTER (WHERE coalesce(matched_at,'')<>'') AS matched,
  count(*) FILTER (WHERE tsv IS NULL) AS tsv_null
FROM comment_store""")
q("抓取新鲜度", """
SELECT coalesce(to_char(max(fetched_at::timestamp),'MM-DD HH24:MI'),'-') AS last_fetch,
       count(*) FILTER (WHERE fetched_at::timestamp > now() - interval '3 day') AS within_3d,
       count(*) FILTER (WHERE fetched_at::timestamp > now() - interval '7 day') AS within_7d
FROM comment_store""")
q("评论挂靠的帖是否还在 post_store (孤儿=匹配不到上下文)", """
SELECT count(*) AS comments_with_orphan_post
FROM comment_store cs
WHERE cs.post_id <> '' AND NOT EXISTS (SELECT 1 FROM post_store p WHERE p.post_id = cs.post_id)""")
q("评论覆盖的 sub 是否都有帖 (抽样 5)", """
SELECT cs.sub, count(*) AS comments,
       (SELECT count(*) FROM post_store p WHERE p.sub = cs.sub) AS posts
FROM comment_store cs GROUP BY 1 ORDER BY 2 DESC LIMIT 5""")

print("\n[E] 分层 / 保留语义")
q("sub_reserve 分层分布", """
SELECT tier, count(*) AS subs, coalesce(sum(pooled_posts),0) AS pooled,
       coalesce(to_char(max(updated_at::timestamp),'MM-DD HH24:MI'),'-') AS last_upd
FROM sub_reserve GROUP BY 1 ORDER BY 2 DESC""")
scalar("post_store 中属于 deep 的帖",
       "SELECT count(*) FROM post_store WHERE sub IN (SELECT sub FROM sub_reserve WHERE tier='deep')")
scalar("delivered_log 有 post_id 的行 (保留豁免)",
       "SELECT count(*) FROM delivered_log WHERE COALESCE(post_id,'') <> ''")
scalar("comment_fetch_log 行数 / 最后抓取",
       "SELECT count(*)::text || ' / ' || coalesce(to_char(max(fetched_at::timestamp),'MM-DD HH24:MI'),'-') FROM comment_fetch_log")

if not QUICK:
    print("\n[F] 下次 cleanup_expired 会删多少行 (分区窗口函数 — 较重, 最多 10 分钟)")
    scalar("① deep 分支 (90 天) 待删", """
SELECT count(*) FROM post_store
WHERE created_utc < extract(epoch from now()) - 90*86400
  AND sub IN (SELECT sub FROM sub_reserve WHERE tier='deep')
  AND post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')""", 600000)
    q("② shallow 分支 (7 天, 保底每 sub 最新 3000) 待删", """
SELECT count(*) AS to_delete, (SELECT count(*) FROM post_store) AS total_now FROM post_store p
WHERE p.created_utc < extract(epoch from now()) - 7*86400
  AND p.sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
  AND p.post_id NOT IN (
    SELECT post_id FROM (
      SELECT post_id, row_number() OVER (PARTITION BY sub ORDER BY created_utc DESC) rn
      FROM post_store WHERE sub NOT IN (SELECT sub FROM sub_reserve WHERE tier='deep')
    ) t WHERE t.rn <= 3000)
  AND p.post_id NOT IN (SELECT post_id FROM delivered_log WHERE COALESCE(post_id,'') <> '')""",
      600000)
    print("\n[G] cleanup_comments(90) 待删")
    scalar("comment_store >90 天的评论", """
SELECT count(*) FROM comment_store WHERE fetched_at::timestamp < now() - interval '90 day'""", 300000)

print("\n" + "=" * 78)
print("体检完成 %s" % time.strftime("%F %T"))
