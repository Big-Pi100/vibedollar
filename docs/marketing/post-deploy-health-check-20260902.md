# 部署后运行状态自查（VPS 执行 — 2026-09-02）

> 覆盖: C1 编排 / judge_sync 心跳 / 巡检 15-17 号 / 退信闭环 / pipeline_leads /
> A1 草稿 / A3 选题 / stage_2b 退役确认。每项给命令 + 预期。

## ① C1 编排全景（3/4/5/6 — 2b 不在）

```bash
cd /opt/vibedollar
venv/bin/python scripts/marketing_flow.py --stage all --dry-run
# 预期: 阶段3/4/5/6 四行 — 无阶段2b — 阶段3 note 含 "判真同步"
```

## ② judge_sync 心跳（metrics — mkt_check 16 号数据源）

```bash
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
c.row_factory = sqlite3.Row
r = c.execute("SELECT date, value FROM metrics WHERE key='judge_sync_daily' ORDER BY date DESC LIMIT 3").fetchall()
for x in r: print(x["date"], x["value"][:150])
PY
# 预期: 今日 judge_sync_daily 存在 — claimed/stored/closed>0 或 err_subs=0
```

## ③ pipeline_leads 状态分布（A1/A3 消费源）

```bash
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
c.row_factory = sqlite3.Row
print("total:", c.execute("SELECT COUNT(*) FROM pipeline_leads").fetchone()[0])
for r in c.execute("SELECT status, track, COUNT(*) FROM pipeline_leads GROUP BY status, track ORDER BY status, track"):
    print(f"  {r['status']:10} {r['track']:5} {r['count']}")
PY
# 预期: new>0 (待消费) + drafted (A1 已用证据) + closed (审视过) — 分布合理
```

## ④ 巡检 15-17 号（pricing/judge_sync/bounce）

```bash
cd /opt/vibedollar
venv/bin/python scripts/ops/mkt_check.py 2>&1 | tail -1
# 预期 JSON 含: pricing_diff_24h/pricing_fail_24h + judge_sync{claimed,stored} +
#   bounce_24h/bounce_addr_24h — issues 数组无新增异常 (或为已知 🟡)
```

## ⑤ A1 草稿 / A3 选题（端到端产出）

```bash
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
c.row_factory = sqlite3.Row
print("emails:", c.execute("SELECT COUNT(*) FROM emails").fetchone()[0],
      "| draft:", c.execute("SELECT COUNT(*) FROM emails WHERE status='draft'").fetchone()[0],
      "| approved:", c.execute("SELECT COUNT(*) FROM emails WHERE status='approved'").fetchone()[0],
      "| sent:", c.execute("SELECT COUNT(*) FROM emails WHERE status='sent'").fetchone()[0])
print("articles:", c.execute("SELECT COUNT(*) FROM articles").fetchone()[0],
      "| draft:", c.execute("SELECT COUNT(*) FROM articles WHERE status='draft'").fetchone()[0])
print("最近草稿:")
for r in c.execute("SELECT id, to_addr, substr(product,1,25) p, status, created_at FROM emails ORDER BY id DESC LIMIT 3"):
    print(" ", dict(r))
PY
# 预期: 草稿 #17/#18 等存在 (sparktoro/leadbomb) — 状态流转正常
```

## ⑥ 退信闭环（bounce 识别列 — 无退信则 0）

```bash
venv/bin/python - <<'PY'
import os
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn
c = db_conn()
print("inbound total:", c.execute("SELECT COUNT(*) FROM inbound_mail").fetchone()[0])
print("bounce:", c.execute("SELECT COUNT(*) FROM inbound_mail WHERE is_bounce=1").fetchone()[0])
print("bounce_for 样例:", c.execute("SELECT DISTINCT bounce_for FROM inbound_mail WHERE is_bounce=1 AND bounce_for!='' LIMIT 5").fetchall())
c.close()
PY
# 预期: is_bounce 列存在 — bounce 数=0 (当前无退信 — 正常) 或列含值
```

## ⑦ stage_2b 退役确认（无 mkt_scoring 调度）

```bash
crontab -l 2>/dev/null | grep -iE "mkt_scoring|marketing_flow"
# 预期: marketing_flow 每日 06:00 在 — mkt_scoring 无独立 cron (只随
#   marketing_flow --stage 2b 手动)
```

## ⑧ 巡检 16 号心跳日志（inspect 渲染）

```bash
ls -la /opt/vibedollar/marketing/logs/ | tail -8
tail -3 /opt/vibedollar/marketing/logs/mkt_check.log 2>/dev/null || echo "mkt_check 走 stdout — 查 cron 输出"
```

## 判定汇总

| 检查 | 通过标准 |
|---|---|
| ① C1 dry-run | 3/4/5/6 — 无 2b |
| ② judge_sync_daily | 今日有值 claimed/stored>0 |
| ③ pipeline_leads | new+drafted+closed 分布 |
| ④ mkt_check | 15/16/17 字段在 JSON |
| ⑤ emails/articles | 草稿存在 + 状态流转 |
| ⑥ inbound is_bounce | 列存在 (0 或含值) |
| ⑦ cron | marketing_flow 在 — mkt_scoring 无独立 cron |
