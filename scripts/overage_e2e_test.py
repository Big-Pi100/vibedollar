"""超量扣费真链路测试 (2026-09-11) — 生产库内事务 + 真实代码路径, 结束全部回滚。

思路: 直接 import 线上 mcp_server, 把 _init_db 指向本脚本自己开的连接,
在**同一个未提交事务**里造「月额度已用满」的 fixture, 调真实 vibe_leads(),
断言计费/扣款/流水, 最后 rollback —— 生产库零残留。

为什么可以这样做: PgConn 包装 psycopg2, 默认 autocommit=False;
vibe_leads 内部唯一的 conn.commit() 与 finally 里的 conn.close() 被本脚本按实例屏蔽
(否则 fixture 会被提交 / 事务连接会被归还)。

用法(在部署机上):
    cd /opt/vibedollar && VIBEDOLLAR_DB_MODE=postgres \\
      /opt/vibedollar/venv/bin/python scripts/overage_e2e_test.py

可用环境变量覆盖: VIBE_TEST_EMAIL / VIBE_TEST_SUB_ID / VIBE_TEST_LIMIT
注意: 该账号必须在目标 sub 上有 >= LIMIT 条 status='new' 的候选, 且订阅为 active。
"""
import json
import os
import sys
import time

os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
os.environ.setdefault(
    "VIBEDOLLAR_PG_DSN",
    "postgresql://vibedollar:vibedollar_pg_2026@127.0.0.1:5432/vibedollar",
)
os.environ.setdefault("VIBEDOLLAR_DB", "/opt/vibedollar/data/mcp_store.db")
os.environ.setdefault("V3_SWITCH", "1")
sys.path.insert(0, "/opt/vibedollar")
sys.path.insert(0, "/opt/vibedollar/vibedollar_v2")

import mcp_server as m  # noqa: E402
from vibedollar_v2.pipeline.billing import over_price  # noqa: E402
from vibedollar_v2.pipeline.db import db_conn  # noqa: E402

EMAIL = os.environ.get("VIBE_TEST_EMAIL", "690861018@qq.com")
SUB_ID = int(os.environ.get("VIBE_TEST_SUB_ID", "371"))   # 该账号 active 订阅, 8.6k 条 status='new' 候选
LIMIT = int(os.environ.get("VIBE_TEST_LIMIT", "5"))
MONTH = time.strftime("%Y-%m")
FIX_TS = MONTH + "-01 00:00:00"
EPS = 1e-6

results = []


def q1(conn, sql, args=None):
    row = conn.execute(sql, args).fetchone()
    return None if row is None else row[0]


def key_of(conn):
    return q1(conn, "SELECT api_key FROM api_keys WHERE email=?", (EMAIL,))


def snap(conn):
    r = conn.execute(
        "SELECT credit_usd, credit_cny, billing_currency, tier FROM api_keys WHERE email=?",
        (EMAIL,),
    ).fetchone()
    k = r and key_of(conn)
    return {
        "tier": r[3],
        "usd": round(float(r[0] or 0), 6),
        "cny": round(float(r[1] or 0), 6),
        "billing_currency": r[2],
        "month_used": int(
            q1(
                conn,
                "SELECT COALESCE(SUM(leads_used),0) FROM usage_log WHERE api_key=? "
                "AND tool='vibe_leads' AND ts LIKE ?",
                (k, MONTH + "%"),
            )
            or 0
        ),
        "credit_logs": int(q1(conn, "SELECT COUNT(*) FROM credit_logs WHERE api_key=?", (k,)) or 0),
        "usage_rows": int(q1(conn, "SELECT COUNT(*) FROM usage_log WHERE api_key=?", (k,)) or 0),
    }


def scenario(name, month_used_fixture, currency=None, usd_fixture=None):
    conn = db_conn()
    out = {"scenario": name, "checks": []}

    def check(label, ok, detail=""):
        out["checks"].append({"label": label, "ok": bool(ok), "detail": detail})

    try:
        real_close = conn.close
        key = key_of(conn)
        before = snap(conn)
        # ---- fixture: 把当月已用额度顶到目标值(仅本事务可见) ----
        conn.execute(
            "INSERT INTO usage_log (api_key, tool, cost_usd, ts, leads_used) VALUES (?,?,?,?,?)",
            (key, "vibe_leads", 0.0, FIX_TS, int(month_used_fixture)),
        )
        if currency is not None:
            conn.execute("UPDATE api_keys SET billing_currency=? WHERE api_key=?", (currency, key))
        if usd_fixture is not None:
            conn.execute("UPDATE api_keys SET credit_usd=? WHERE api_key=?", (usd_fixture, key))
        # ---- 屏蔽内部 commit/close, 让整个调用留在本事务 (vibe_leads 末尾有 finally: conn.close()) ----
        real_close = conn.close
        conn.commit = lambda *a, **k: None
        conn.close = lambda *a, **k: None
        m._init_db = lambda: conn
        before_call = snap(conn)

        res = m.vibe_leads(
            subscription_id=SUB_ID, limit=LIMIT,
            headers={"Authorization": "Bearer " + key},
        )
        data = (res or {}).get("data") or {}
        billing = data.get("billing") or {}
        delivered = len(data.get("posts") or [])
        after = snap(conn)

        cur_code = billing.get("currency")
        price = over_price(before["tier"], cur_code) if cur_code else 0.0
        expect_charge = round(int(billing.get("billable_items") or 0) * price / 1000.0, 6)

        cl = conn.execute(
            "SELECT amount_usd, amount_cny, currency, provider, provider_sub_id, credit_type "
            "FROM credit_logs WHERE api_key=? ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
        ul = conn.execute(
            "SELECT tool, cost_usd, leads_used FROM usage_log WHERE api_key=? ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()

        out.update({
            "delivered": delivered,
            "source_status": data.get("source_status"),
            "message": data.get("message"),
            "billing": billing,
            "wallet_before": before_call,
            "wallet_after_call": after,
        })

        wallet_key = "cny" if cur_code == "cny" else "usd"
        check("交付条数 == limit", delivered == LIMIT, f"delivered={delivered}")
        check("计费币种 == 结算币种", cur_code == ("cny" if currency in (None, "cny") else "usd"),
              f"currency={cur_code}")
        check("charge == billable_items x 单价/1000", abs(float(billing.get("charge") or 0) - expect_charge) < EPS,
              f"charge={billing.get('charge')} expect={expect_charge} (单价 {price}/千条)")
        check("钱包扣减 == charge",
              abs(round(before_call[wallet_key] - after[wallet_key], 6) - float(billing.get("charge") or 0)) < EPS,
              f"{wallet_key}: {before_call[wallet_key]} -> {after[wallet_key]}")
        check("billing.wallet == 扣后余额",
              abs(float(billing.get("wallet") or 0) - after[wallet_key]) < EPS,
              f"billing.wallet={billing.get('wallet')} db={after[wallet_key]}")
        charge = float(billing.get("charge") or 0)
        if charge > 0:
            amt = cl[1] if cl[2] == "cny" else cl[0]
            check("credit_logs 一条负数流水", cl is not None and abs(float(amt) + charge) < EPS,
                  f"amount={amt} currency={cl[2] if cl else None} type={cl[5] if cl else None}")
            check("流水 provider/credit_type/provider_sub_id",
                  cl is not None and cl[3] == "wallet-claim" and cl[5] == "claim-over" and cl[4] == str(SUB_ID),
                  f"provider={cl[3] if cl else None} type={cl[5] if cl else None} sub={cl[4] if cl else None}")
            check("流水另一币种字段为 0",
                  abs(float(cl[0] if cl[2] == "cny" else cl[1]) or 0) < EPS,
                  f"usd={cl[0]} cny={cl[1]}")
        check("usage_log 记本批 leads_used", ul is not None and int(ul[2]) == delivered,
              f"leads_used={ul[2] if ul else None}")
        check("usage_log cost_usd == charge", ul is not None and abs(float(ul[1] or 0) - charge) < EPS,
              f"cost_usd={ul[1] if ul else None}")
        check("月用量计数已更新", after["month_used"] == month_used_fixture + delivered,
              f"{before['month_used']} + fixture{month_used_fixture} + {delivered} = {after['month_used']}")
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, e)
    finally:
        conn.rollback()
        real_close()
    results.append(out)
    return out


print("=== 场景 1: pro / CNY 结算, 月额度已用满 30000, 领 5 条 (全超额) ===")
r1 = scenario("cny_full_over", 30000)
print(json.dumps(r1, ensure_ascii=False, indent=1, default=str))

print("\n=== 场景 2: pro / CNY 结算, 月额度已用 29998, 领 5 条 (2 免费 + 3 超额) ===")
r2 = scenario("cny_partial", 29998)
print(json.dumps({k: r2[k] for k in ("scenario", "delivered", "billing", "checks")}, ensure_ascii=False, indent=1, default=str))

print("\n=== 场景 3: 强制结算币种=usd (钱包 $1.00), 月额度已满, 领 5 条 ===")
r3 = scenario("usd_full_over", 30000, currency="usd", usd_fixture=1.0)
print(json.dumps({k: r3[k] for k in ("scenario", "delivered", "billing", "checks")}, ensure_ascii=False, indent=1, default=str))

print("\n=== 回滚后核对（新连接，生产数据应完全未变） ===")
c = db_conn()
after_all = snap(c)
print(json.dumps(after_all, ensure_ascii=False, indent=1))
c.close()

ok = all(ch["ok"] for r in results for ch in r.get("checks", [])) and not any(r.get("error") for r in results)
print("\n=== 总体: %s ===" % ("全部断言通过" if ok else "有断言失败, 见上"))
