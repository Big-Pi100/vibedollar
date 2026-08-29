"""批量退订不符合订阅 (2026-08-29 用户定调: 不符合就清空)。

保留 (有案例 url + 销售/支持类官网邮箱 — 敲门砖可用):
  269 Kommodo (kommodo.ai — support@komododecks.com) / 270 Gymdesk
审查修正 (2026-08-30 review):
  - 198 Crisp 退 (dpo@/security@ 是法律/安全邮箱 — 非销售沟通 — 敲门砖不合适)
  - 281 Gymdesk 重复退 (270 已有)
用法:
  python batch_unsub_invalid.py --dry-run   # 打印将退清单 (人工过目)
  python batch_unsub_invalid.py             # 执行退订
"""
import argparse
import sys
import time
sys.path.insert(0, "/opt/vibedollar")
sys.path = [p for p in sys.path if p != "/opt/vibedollar/scripts"]
from case_sources.material.collector import MaterialCollector
from vibedollar_v2.mcp_server import _init_db

KEEP = {269, 270}
ap = argparse.ArgumentParser()
ap.add_argument("--dry-run", action="store_true", help="只打印将退清单")
args = ap.parse_args()

conn = _init_db()
rows = conn.execute(
    "SELECT id, api_key, substr(product,1,40) FROM product_subs "
    "WHERE api_key LIKE '%mkt_%' AND status='active' ORDER BY id").fetchall()
unsub = [(sid, key, prod) for sid, key, prod in rows if sid not in KEEP]

print(f"目标: active mkt 订阅 {len(rows)} 个 (含保留 {len(KEEP)}: "
      f"{sorted(KEEP)}) — 将退 {len(unsub)}")
if args.dry_run:
    for sid, key, prod in unsub:
        print(f"  [退] sub{sid} | {key[:16]}... | {prod[:30]}")
    print("\n--dry-run 模式: 未执行退订 (人工确认后去掉 --dry-run)")
    conn.close()
    sys.exit(0)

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
