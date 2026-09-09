#!/usr/bin/env python3
"""2026-09-09 清洗: lead_pool.comment_id 列默认污染 (''''::text 字面)。

帖行 (kw_type != 'comment') 的 comment_id 被列默认写成垃圾非空字面 →
vibe_leads is_comment 误判。清空帖行 comment_id + 任何引号字面垃圾。
评论行 (kw_type='comment') 保留真 comment_id (若也是字面则一并清)。
"""
import os, sys
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vibedollar_v2.pipeline.db import db_conn

LITERALS = ('"\'"\'', "''''", "''''''", '"''"', "''''''''")
c = db_conn()
# 1) 帖行 comment_id 全清
c.execute("UPDATE lead_pool SET comment_id='' WHERE COALESCE(kw_type,'') != 'comment'")
n1 = c.rowcount
# 2) 引号字面垃圾清 (含评论行误存)
c.execute("UPDATE lead_pool SET comment_id='' WHERE comment_id IS NOT NULL "
          "AND (comment_id LIKE '%''''%' OR comment_id LIKE '%\"%' OR comment_id IN (?,?))",
          ('"\'"\'', "''''"))
n2 = c.rowcount
c.commit()
print(f"清洗: 帖行 comment_id 清空 {n1} | 字面垃圾清 {n2}")
# 验证
c.execute("SELECT COUNT(*) FROM lead_pool WHERE comment_id != '' "
          "AND COALESCE(kw_type,'') != 'comment'")
print("残留帖行非空 comment_id:", c.fetchone()[0])
c.execute("SELECT comment_id, COUNT(*) FROM lead_pool WHERE comment_id != '' "
          "GROUP BY comment_id ORDER BY 2 DESC LIMIT 5")
print("剩余非空 comment_id 分布(应全为评论真 id):", c.fetchall())
c.close()
