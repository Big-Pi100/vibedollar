#!/usr/bin/env python3
"""2026-09-09 清洗: lead_pool.comment_id 列默认污染 (''''::text 字面)。

帖行 (kw_type != 'comment') 的 comment_id 被列默认写成垃圾非空字面 →
vibe_leads is_comment 误判。清空帖行 comment_id + 任何引号字面垃圾。
评论行 (kw_type='comment') 保留真 comment_id (若也是字面则一并清)。
"""
import os, sys
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
import psycopg2
# 2026-09-15 (P1 后续修正): 不内嵌口令, 但缺环境变量时读权威真源 .env
if not os.environ.get("VIBEDOLLAR_PG_DSN"):
    try:
        with open("/opt/vibedollar/.env", encoding="utf-8") as _f:
            for _ln in _f:
                if _ln.strip().startswith("VIBEDOLLAR_PG_DSN="):
                    os.environ["VIBEDOLLAR_PG_DSN"] = _ln.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    except OSError:
        pass
conn = psycopg2.connect(os.environ["VIBEDOLLAR_PG_DSN"])
c = conn.cursor()
# 1) 帖行 comment_id 全清
c.execute("UPDATE lead_pool SET comment_id='' WHERE COALESCE(kw_type,'') != 'comment'")
n1 = c.rowcount
# 2) 引号字面垃圾清 (含评论行误存)
c.execute("UPDATE lead_pool SET comment_id='' WHERE comment_id IS NOT NULL "
          "AND (comment_id LIKE '%''''%' OR comment_id LIKE '%\"%' "
          "OR comment_id IN ('\"''\"', ''))")
n2 = c.rowcount
conn.commit()
print(f"清洗: 帖行 comment_id 清空 {n1} | 字面垃圾清 {n2}")
# 验证
c.execute("SELECT COUNT(*) FROM lead_pool WHERE comment_id != '' "
          "AND COALESCE(kw_type,'') != 'comment'")
print("残留帖行非空 comment_id:", c.fetchone()[0])
c.execute("SELECT comment_id, COUNT(*) FROM lead_pool WHERE comment_id != '' "
          "GROUP BY comment_id ORDER BY 2 DESC LIMIT 5")
print("剩余非空 comment_id 分布(应全为评论真 id):", c.fetchall())
c.close()
