# AGENTS — vibedollar-ops 执行规则

## 任务清单（由 cron 触发, 每次只做一个任务）

### 1. 巡检（每小时）
```
执行: python3 /opt/vibedollar-ops/scripts/inspect.py
含义: SSH 到业务机调 ops_check.py (JSON) → 汇总报告 → QQ SMTP 邮件 + 本地存档
产出: /opt/vibedollar-ops/reports/health-<时间戳>.md + 邮件
注意: 业务机不可达时报告写"业务机检查失败", 仍发邮件 (备份不受影响)
```

### 2. 日志备份（每小时）
```
执行: bash /opt/vibedollar-ops/scripts/backup.sh logs
含义: rsync 拉取业务机 run_log (24h) + 服务日志 → backup/logs/<date>/
```

### 3. 数据备份（每日 03:15）
```
执行: bash /opt/vibedollar-ops/scripts/backup.sh data
含义: rsync 拉取 mcp_store.db + creem_events.db + site/ → backup/data/<date>/
之后: bash /opt/vibedollar-ops/scripts/rotate.sh (7 天滚动)
```

## 执行约定
- 每次执行只跑一个任务（cron 已排期, 不要多跑）
- 脚本失败: 记录到 stderr + 报告里标注 ❌, 不重试超过 2 次
- 所有操作都在运维机本地, 业务机只读
- 敏感信息（SMTP_PASS/密钥）绝不出现在输出中
