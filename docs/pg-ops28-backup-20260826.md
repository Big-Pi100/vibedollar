# vibedollar R28 备份运营 + 运维架构澄清报告（2026-08-26 15:56）

> 范围: PG 异地备份上线 / 备份健康巡检 / 运维架构认知纠正
> 状态: 全部闭环 ✅（含 1 处重大认知纠正——运维机接入）

---

## 一、运维架构澄清（重大认知纠正）

### 双机链路（此前误判——现在纠正）
```
┌─────────────────────────┐        ssh 拉取         ┌──────────────────────────┐
│  业务机 (生产)            │  ←────────────────────  │  运维机 (新加坡)          │
│  43.160.214.151          │                        │  43.160.194.26           │
│  ssh 别名: vibedollar     │                        │  密钥: sg_key.pem         │
│  ── 生产执行机:           │                        │  (E:\WorkBuddy\2026-07-  │
│    v3-backend/mcp-server  │                        │   20-14-46-37\sg_key.pem) │
│    ops_check.py (数据源)   │                        │  ── 运维/巡检机:          │
│    pg_backup.sh 每日 03:00 │                        │    runner.mjs inspect     │
│    data/backups/ (本地)    │                        │      (每小时 5 分)        │
└─────────────────────────┘                        │    backup-logs (每小时)   │
                                                    │    backup-data (每日 3:15)│
                                                    │    rotate (7 天轮转)      │
                                                    │    /opt/vibedollar-ops/   │
                                                    │      backup/ (异地存储)   │
                                                    └──────────────────────────┘
```

### 误判纠正记录
```
❌ 此前: "运维机部署待执行 / 备份调度未入库 / 巡检只在业务机"
✅ 实际: 巡检 (runner.mjs inspect) 一直部署在新加坡机 — 每小时跑
  (15:05 刚出 reports/health-20260826-1505.md) — backup 调度全在
  运维机 cron — 我从未接入运维机访问链路 (sg_key.pem) — 盲区
教训: 运维机有独立访问链路 — 部署/排查/报告前必须先接入核对
```

---

## 二、备份体系最终状态（R28 实施后）

| 层 | 机制 | 状态 |
|---|---|---|
| **业务机本地** | pg_dump 每日 03:00（cron `0 3 * * *` 已入库）+ 7 天轮转（`tail -n+8`）→ `data/backups/` | ✅ 既有 |
| **运维机异地** | backup.sh data 每日 3:15 → `backup/data/<date>/`：mcp_store.db + site + **pg/（PG dumps 新增 R28）** | ✅ 本次上线 |
| **日志异地** | backup-logs 每小时 → run_log 24h 导出 + services.log | ✅ 既有 |
| **巡检健康** | ops_check 11 号备份健康（新鲜度 >26h 🔴 / 大小 0 🔴 / 文件数 >8 ⚠️） | ✅ 本次上线 |

### PG 异地验证（R28 核心）
```
运维机 backup/data/20260826/pg/:
  vibedollar_20260825_1543.dump (21M)
  vibedollar_20260826_0300.dump  (18M)   ← 与业务机一致 ✅
→ PG 57 表首次有异地恢复源（防整机丢失最后防线）
```

### 部署过程要点
```
① 仓库 backup.sh 加 PG 拉取 (rsync data/backups/ → pg/)
② 部署运维机 /opt/vibedollar-ops/scripts/backup.sh
③ CRLF 修复 (Windows 行尾 → Linux bash 报错 — sed 转 LF)
④ 实测: "✅ pg dumps" 拉取成功
```

---

## 三、遗留观察项

| 项 | 说明 | 优先级 |
|---|---|---|
| **creem_events.db 拉取失败** | 业务机无此文件（既有脚本问题——非 R28 引入——每次 backup ❌ 但不影响 PG/mcp_store/site） | 🟡 低（核对路径修正） |
| **多 worker 限流** | Redis 方案（架构 N2）——触发点未达不实施——gunicorn 清单待预写 deploy/ | 📋 记录 |
| **P3 restore 校验** | 月度 pg_restore --list 验证 dump 完整性 | 📋 择期 |

---

## 四、涉及提交

| 提交 | 内容 |
|---|---|
| `402a67a` | R28 backup.sh PG 拉取 + ops_check 11 号备份健康 |
| （运维机部署）| backup.sh 新版部署 + CRLF 修复（运维机直接操作） |

*报告完成 2026-08-26 15:56 | R28 闭环 — PG 异地备份 + 备份可巡检 + 运维架构认知纠正*
