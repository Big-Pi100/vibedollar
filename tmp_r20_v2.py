"""R20 生产实测: 4 处同类查询 (参数化避免引号问题)。"""
import os, sys
sys.path.insert(0, "/opt/vibedollar")
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn
c = db_conn()

# 1) optimizer 383 模式 (3 列 2 COALESCE)
r = c.execute("SELECT avg_score, COALESCE(n_candidates,0), COALESCE(n_pooled,0) FROM kw_feedback WHERE kw=%s", ("social",)).fetchone()
if r:
    avg, nc, np_ = r
    print("optimizer 383:", "OK 解包" if nc is not None else "FAIL")
else:
    print("optimizer 383: 无行 (查询正常)")

# 2) word_optimizer 272 模式 (4 列 3 COALESCE)
r2 = c.execute("SELECT query_count, COALESCE(avg_score,0), COALESCE(n_candidates,0), COALESCE(n_pooled,0) FROM kw_feedback WHERE kw=%s", ("social",)).fetchone()
if r2:
    print("word_optimizer 272:", "OK r2[2]=" + str(r2[2]) if r2[2] is not None else "FAIL")

# 3) llm.py 模式 (多 SUM — 无调用点但同类)
r3 = c.execute("SELECT caller, COUNT(*), SUM(prompt_tokens), SUM(completion_tokens), SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END), SUM(err_ms) FROM llm_usage WHERE ts >= '2026-08-25' GROUP BY caller ORDER BY 3 DESC LIMIT 2").fetchall()
print("llm 多 SUM:", len(r3), "行")
if r3:
    cal, cnt, sp, sc, se, sm = r3[0]
    print("  解包:", cal, cnt, sp, sc, se, sm, "OK")

# 4) 全项目回归: 关键 row 访问模式
r4 = c.execute("SELECT api_key, tier, credit_usd FROM api_keys WHERE api_key=%s", ("vibedollar_mkt_01_" + "m" * 24,)).fetchone()
print("row['tier'] 访问:", r4["tier"] if r4 else "无", "| row[0]:", r4[0][:20] if r4 else "无")
c.close()
print("R20 生产实测完成")
