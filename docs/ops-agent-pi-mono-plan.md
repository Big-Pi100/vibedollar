# vibedollar 运维 Agent 方案（pi-mono + 独立 VPS）

> **日期**: 2026-08-22
> **状态**: 调查完成（E://pi + 43.160.194.26 已有信息已核实），待确认后实施
> **关键调查发现**:
> - E://pi = pi-mono 本地源码 clone（packages: agent/ai/client/coding-agent/server/storage/tui 等 9 包）
> - 43.160.194.26 = 已有腾讯云新加坡 VPS（非新购）——Agent 生存实验系统部署地
>   SSH: ubuntu@43.160.194.26 + sg_key.pem（E://WorkBuddy//2026-07-20-14-46-37//）
>   Node v22.23.1 ✅ / nginx ✅ / 面板 pi.keyievolution.fun（127.0.0.1:8088 反代 80）
> - **内存约束**: 957M 总（541M 已用 / 268M available）——常驻 Node 服务不可行
>   （dsh 部署教训: Node web 初始化 600-800M 直接 OOM）→ **必须 cron 触发型**
> - 磁盘: 23G 可用（备份空间充足 ✅）
> - SURVIVAL 系统当前未运行（无 pi/survival 服务，仅 nginx/warp）
> - **VPS 现有服务 (2026-08-22 18:30 调查)**:
>   - Reddit API 代理（/opt/reddit——OAuth 中转, express+redis+限流, 运行中）
>   - Reddit CDN 静态代理（/usr/local/bin/reddit-proxy-v8.py, 运行中）
>   - Xray socks（127.0.0.1:10001）+ cloudflared 隧道
>     → socks.keyievolution.fun（新加坡出口代理——"VPN 转接代码"）
>   - **pi-mono 未安装**（本地 E://pi 有源码, 需部署）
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

### 触发方式（2026-08-22 调查后调整: cron 触发型, 非常驻）
```
约束: 957M 内存仅 268M 可用 → 常驻 Node agent 会 OOM（dsh 教训）
方案: cron 每次触发拉起 agent → 执行任务 → 退出
  峰值内存: Node 脚本 50-100M（可接受）✅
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

## 七、调查结论 + 剩余待确认

### 已调查确认（无需再问）
```
✅ ① SSH: ubuntu@43.160.194.26 + sg_key.pem（E://WorkBuddy//2026-07-20-14-46-37//）
       实测连通（free 957M/268M avail, disk 23G）
✅ ② pi-mono: E://pi 本地源码（9 包 monorepo）——部署到 VPS 用源码或构建产物
✅ ③ VPS 基建: Node 22.23.1 / nginx（反代 80）/ 面板 pi.keyievolution.fun
✅ ④ 触发方式: cron 触发型（内存约束 268M available）
```

### 剩余确认（默认值 + 用户可改）
```
⑤ 巡检范围: 默认沿用现有 6 项（服务/调度/数据/成本/资源/邮件）
⑥ 备份范围: 默认 mcp_store.db + creem_events.db + site/ + run_log（7 天滚动）
⑦ agent LLM: 默认复用 DeepSeek（业务 .env 的 DEEPSEEK_API_KEY）
⑧ 切换方式: 默认双跑观察 3 天再停本地 automation
⑨ 备份拉取方向: 运维机 SSH 到业务机 rsync（业务机只读密钥）
```

---

## 审批

- [ ] 方案确认（架构/备份策略/巡检范围）
- [ ] 信息提供（登录方式/备份范围/pi-mono 安装方式）
- [ ] 实施开始
