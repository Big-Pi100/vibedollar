"""批量退订不符合订阅 (2026-08-29 用户定调: 不符合就清空)。

保留 (有案例 url + 官网邮箱 — 敲门砖可用): 198 Crisp / 269 Kommodo / 270 Gymdesk
退订: 其余全部 active mkt 订阅 + 281 (Gymdesk 重复)。
"""
import sys, time
sys.path.insert(0, "/opt/vibedollar")
sys.path = [p for p in sys.path if p != "/opt/vibedollar/scripts"]
from case_sources.material.collector import MaterialCollector
from vibedollar_v2.mcp_server import _init_db

KEEP = {198, 269, 270}
conn = _init_db()
rows = conn.execute(
    "SELECT id, api_key, substr(product,1,30) FROM product_subs "
    "WHERE api_key LIKE '%mkt_%' AND status='active' ORDER BY id").fetchall()
unsub = [(sid, key, prod) for sid, key, prod in rows if sid not in KEEP]

# 按账号分组 (每个账号一个 collector — 复用连接)
by_key = {}
for sid, key, prod in unsub:
    by_key.setdefault(key, []).append((sid, prod))

ok = fail = 0
for key, items in by_key.items():
    mc = MaterialCollector(api_keys=[key])
    for sid, prod in items:
        r = mc.unsubscribe(sid, key)
        good = bool(r.get("ok"))
        ok += good; fail += (not good)
        print(f"  {'✅' if good else '❌'} sub{sid} {prod[:22]} | {str(r)[:60]}")
        time.sleep(0.3)
print(f"\n退订完成: 成功 {ok} / 失败 {fail} / 共 {len(unsub)}")
conn.close()
