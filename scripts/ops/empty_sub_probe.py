# -*- coding: utf-8 -*-
import psycopg2, os
conn = psycopg2.connect(os.environ["VIBEDOLLAR_PG_DSN"])
cur = conn.cursor()
cur.execute("""
SELECT p.id, left(p.product,35), p.enable_competitor_kw, p.track_type, count(k.kw)
FROM product_subs p LEFT JOIN product_keywords k
  ON k.product_id=p.id AND k.status='active'
WHERE p.status='active'
GROUP BY p.id, p.product, p.enable_competitor_kw, p.track_type
HAVING count(k.kw)=0 ORDER BY p.id""")
rows = cur.fetchall()
print("empty active subs:", len(rows))
comp = [r for r in rows if r[2] == 1]
print("enable_competitor_kw=1:", len(comp), "/ total", len(rows))
for r in rows:
    print(r[0], "|", r[1], "| comp_kw=", r[2], "| track=", r[3], "| kw=", r[4])
conn.close()
