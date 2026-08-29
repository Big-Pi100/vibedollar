"""营销订阅接入 cron 队列 — 写入 products.json。"""
import json, subprocess, sys, os
sys.path.insert(0, "/opt/vibedollar")
QPATH = "/opt/vibedollar/data/materials/.queue/products.json"
q = """SELECT ps.id, ps.api_key, ps.product, COALESCE(ps.track_type,'outreach')
       FROM product_subs ps WHERE ps.api_key LIKE '%mkt_%'
       AND ps.status='active' ORDER BY ps.id"""
r = subprocess.run(["sudo","-u","postgres","psql","-d","vibedollar","-t","-A",
                    "-F","|","-c",q], capture_output=True, text=True).stdout
rows = [ln.split("|") for ln in r.strip().splitlines() if ln.strip()]
items = []
for sub_id, key, prod, track in rows:
    items.append({"desc": prod[:4000], "track": track or "outreach",
                  "sub_id": int(sub_id), "api_key": key,
                  "threshold": {"relevant": 10, "score90": 5}})
cur = json.load(open(QPATH, encoding="utf-8")) if os.path.exists(QPATH) else []
seen = {i["sub_id"] for i in cur}
for it in items:
    if it["sub_id"] not in seen:
        cur.append(it)
open(QPATH, "w", encoding="utf-8").write(
    json.dumps(cur, ensure_ascii=False, indent=1))
print(f"✅ 写入: {len(cur)} 条 (营销 {len(items)} + 已有 {len(cur)-len(items)})")
