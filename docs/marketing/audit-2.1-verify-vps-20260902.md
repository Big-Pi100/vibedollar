# 2.1 行业词入池残留核实（VPS 执行 — 2026-09-02）

> 背景: 本地代码 9b5fb3d (08-28) 已停用帖驱动行业词入池 (`if False and is_pg()`)。
> audit 2.1 说"拍板未落地" — 需 VPS 实证确认是否还有行业词入池通道在跑。

## ① 查 lead_pool 中 industry 候选是否还在增长（关键判定）

```bash
cd /opt/vibedollar
venv/bin/python - <<'PY'
import os
os.environ["VIBEDOLLAR_DB_MODE"] = "postgres"
from vibedollar_v2.pipeline.db import db_conn
c = db_conn()
r1 = c.execute("SELECT COUNT(*) FROM lead_pool WHERE reason LIKE 'industry%' AND created_at >= (now() - interval '24 hours')").fetchone()
print("industry new 24h:", r1[0])
r2 = c.execute("SELECT COUNT(*) FROM lead_pool WHERE reason LIKE 'industry%'").fetchone()
print("industry total:", r2[0])
r3 = c.execute("SELECT kw_type, COUNT(*) FROM lead_pool WHERE status IN ('new','sent') GROUP BY kw_type").fetchall()
print("kw_type dist:", r3)
c.close()
PY
```

**判定**:
- `industry new 24h = 0` → 停用已生效（audit 基于旧副本误报）→ 2.1 无需再改代码，
  同步 VPS + 重启 v3-backend 即闭环
- `industry new 24h > 0` → 还有活通道 → 执行 ② 找来源

## ② 若仍在增长 — 找活通道

```bash
# 谁还在调 post_driven / backfill
grep -rn "post_driven_match\|\.backfill(" /opt/vibedollar/scripts/*.py /opt/vibedollar/vibedollar_v2/v3_scheduler.py 2>/dev/null | grep -v __pycache__

# cron 是否有 post_driven / pg_sync
crontab -l 2>/dev/null | grep -iE "post_driven|backfill|pg_sync"

# v3-backend 实际加载的代码是否含停用开关
grep -n "if False and is_pg" /opt/vibedollar/vibedollar_v2/v3_scheduler.py
# 若输出为空 → VPS 是旧代码（未含 9b5fb3d 停用）→ git pull + 重启
```

## ③ 同步 + 重启（确认 2.1 闭环时）

```bash
cd /opt/vibedollar && git pull origin main
# v3_scheduler.py 已含 1.4 (mailer 显式导入) + 2.1 (if False) 改动
sudo systemctl restart <v3-backend/scheduler unit>   # 需用户确认 unit 名
```

## 判定汇总

| 现象 | 结论 | 动作 |
|---|---|---|
| industry new 24h = 0 | 停用已生效 | 仅同步+重启（无需改代码） |
| industry new 24h > 0 且 v3_scheduler 无 if False | VPS 旧代码 | git pull + 重启 |
| industry new 24h > 0 且 v3_scheduler 有 if False | 存在其他通道 | 按 ② 排查并报告 |
