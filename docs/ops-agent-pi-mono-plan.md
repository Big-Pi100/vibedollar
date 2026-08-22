# vibedollar 运维 Agent 方案（pi-mono + 独立 VPS）

> **日期**: 2026-08-22
> **状态**: 方案初稿，待用户确认后实施
> **目标**: 巡检任务 + 日志备份 + 数据备份迁至 43.160.194.26 VPS，
>          用 pi-mono 构建执行 agent —— **隔离故障域**（业务 VPS 挂了也能恢复数据）

---

## 一、背景与动机

| 现状 | 问题 |
|------|------|
| 每小时巡检 = 本地 automation（WorkBuddy）| 依赖本机在线；本机/WorkBuddy 不可用时巡检断 |
| 日志/数据备份无独立机制 | 数据只在业务 VPS（43.160.214.151）——机器故障 = 数据丢失 |
| 巡检/备份与业务同机 | 单点故障，无故障域隔离 |

**目标**: 巡检与备份独立于业务（43.160.194.26），业务 VPS 宕机时：
- ✅ 备份数据仍在（可恢复）
- ✅ 巡检仍能发现业务故障（跨机检测 = 更真实的可用性观测）

---

## 二、pi-mono 简介（已查证）

```
github.com/badlogic/pi-mono — TypeScript Agent 框架（OpenClaw/ClawdBot 内核）
核心包:
  packages/agent   — Agent 运行时（工具循环/状态/会话树持久化 JSONL）
  packages/ai      — LLM 抽象层（OpenAI/Anthropic/Google/Ollama 统一）
最小核心 4 工具: read / write / edit / bash
扩展系统: TS 热重载扩展（生命周期钩子 + 自定义工具）
模型无关: 可接 DeepSeek（OpenAI 兼容端点）/ Ollama 本地
```

**适配性**: 运维 agent 只需要 bash + 文件读写（4 基础工具足够）；
扩展系统可写定时/备份集成；会话树 JSONL 天然留痕。

---

## 三、架构

```
┌─────────────────────────────┐     SSH (key)     ┌──────────────────────────┐
│  43.160.194.26 (新运维 VPS)  │ ◄───────────────► │  43.160.214.151 (业务 VPS)│
│                             │   rsync/scp 拉取  │                          │
│  pi-mono ops-agent          │                   │  mcp-store 服务          │
│  ├─ 巡检任务 (每小时)        │                   │  creem 支付服务          │
│  ├─ 日志备份 (每小时)        │                   │  数据: mcp_store.db      │
│  └─ 数据备份 (每日)          │                   │        creem_events.db   │
│  备份留存: /backup/ 7 天滚动 │                   │  日志: run_log/服务日志   │
│  报告 → 邮件(690861018@qq)  │                   │                          │
└─────────────────────────────┘                   └──────────────────────────┘
```

**故障域隔离**: 业务 VPS 宕机 → 备份数据在运维机可恢复；巡检仍能检测业务故障。

---

## 四、Agent 构建（vibedollar-ops）

### 组成
```
/opt/vibedollar-ops/
  SOUL.md          — agent 人格（运维助手: 谨慎/报告先行/不擅自改生产）
  AGENTS.md        — 行为约束（只读巡检 + 备份，禁止改业务 VPS 配置）
  tools/           — 自定义工具扩展（TS）:
      inspect_service   SSH 查 systemd 服务状态
      inspect_db        SSH 查 DB 健康（sqlite 完整性/大小/增长）
      inspect_quota     SSH 查配额/成本（今日 LLM 花费）
      backup_data       rsync 拉取 mcp_store.db + creem_events.db
      backup_logs       rsync 拉取 run_log + 服务日志
      rotate_backups    本地 7 天滚动清理
      send_report       邮件报告（mailer 复用）
  sessions/        — 会话树 JSONL（每次运行留痕）
```

### 定时（cron）
```
每小时: inspect_* → 报告邮件
每小时: backup_logs（增量）
每日 03:00: backup_data（全量 DB）+ rotate_backups
```

### 巡检 6 项（沿用现有 automation 口径）
```
① 服务: mcp-server / creem / cloudflared / v3-backend 状态
② 调度: 最近 words/pipeline/pull_sub 事件时间
③ 数据: post_store/lead_pool 增长 + 完整性
④ 成本: 今日 DeepSeek 花费（预算告警）
⑤ 资源: CPU/内存/磁盘
⑥ 邮件: 上次通知状态
```

---

## 五、备份策略

| 项 | 内容 | 频率 | 留存 |
|----|------|------|------|
| 数据 | mcp_store.db + creem_events.db | 每日 03:00 全量 | 7 天滚动 |
| 日志 | run_log + 服务 journald | 每小时增量 | 7 天滚动 |
| 站点 | /opt/vibedollar/site（静态站）| 每日随数据 | 7 天滚动 |

恢复路径: 业务 VPS 重建后，从运维机 rsync 回推 → 数据不丢。

---

## 六、实施步骤

```
0. 43.160.194.26 基础: SSH 登录 + Node 22 + git + cron
1. 安装 pi-mono: npm 包（@earendil-works/pi-agent-core）或源码 clone
2. 构建 vibedollar-ops: SOUL/AGENTS + 工具扩展 + 配置
3. SSH 互信: 运维机 → 业务机（只读密钥, 限定命令）
4. 定时任务 + 首轮试跑（巡检报告/备份验证）
5. 本地 automation 巡检切换: 停本地巡检, 由运维 agent 接管（或双跑观察 3 天）
6. 恢复演练: 模拟业务 VPS 宕机 → 验证备份可恢复
```

---

## 七、待确认（实施前）

```
① 43.160.194.26 登录方式（SSH 用户/密钥/IP 段——配 ~/.ssh/config 别名）
② 备份范围确认（数据 2 DB + 日志 + 站点 site/？）
③ pi-mono 安装方式（npm 包轻量 vs 源码 clone 功能全）
④ 巡检范围（沿用 6 项？）
⑤ 切换方式（本地 automation 停掉由 agent 接管 / 双跑观察）
⑥ LLM 配置（DeepSeek API key 用于 agent——复用现有 key？）
```

---

## 审批

- [ ] 方案确认（架构/备份策略/巡检范围）
- [ ] 信息提供（登录方式/备份范围/pi-mono 安装方式）
- [ ] 实施开始
