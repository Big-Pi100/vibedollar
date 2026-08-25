# MCP 多 Worker 报告评审——M1/M2/M3 核实报告（2026-08-25）

> 背景: 多 Worker 调查报告通过评审 (选项 A+C) — 实施 C 前核实 3 点
> 结论预览: M1 余量远大于估算 (≈0 流量) / M2 nginx keepalive 前提不成立 (取消) / M3 连接池方案定稿

---

## M1. 当前实际请求量（实测 ✅）

```
mcp_usage 上线后 (14:30 起):
  14:00 | vibe_leads | 10 req（= 我们验证触发的测试流量）
当前真实用户请求 ≈ 0（产品早期——营销订阅/管线是服务端任务，非 MCP 请求）
llm_usage 累计 12646（服务端 LLM 调用——代理指标, 非 MCP 请求）
→ 余量判断: 不是 12 倍, 是【无限】(≈0 vs 14 req/s 容量)
→ 触发点 (4.2 req/s 持续) 远未接近 — 吞吐监控已上线自动积累真实基线
→ 结论: M1 无需动作, 监控 24h 后自然有数据
```

## M2. keepalive 配置点（核实 — 前提不成立 ❌ 取消）

```
实测链路:
  MCP 客户端 → Cloudflare (mcp.vibedollar.net) → cloudflared 隧道
  → 127.0.0.1:8769 (mcp-server 直连)
  (另: /internal/* → 8771, /creem/* /pay/* → 8780)
nginx: 仅服务官网静态站 (vibedollar.net) — 【MCP 路径无 nginx】
→ 报告"选项 C ① nginx keepalive"前提错误 — 没有 nginx 可配
keepalive 现状:
  cloudflared → 8769 段: cloudflared (Go) 默认 HTTP Transport keepalive
    已启用 (连接复用) — 无需配置
  客户端 → CF 段: HTTP/2 自动
→ 结论: keepalive 项【取消】(已自动生效, 无配置点)
```

## M3. PG 连接池（核实 + 方案定稿 ✅）

```
现状: db_conn() PG 模式每次 PgConn(_PG_DSN) = psycopg2.connect 新建
  本地 TCP+认证 ~2-5ms/连接 — 14 req/s 时开销可忽略, 万人级才显著
方案 (db_conn 层, 23 文件透明):
  psycopg2.pool.ThreadedConnectionPool(min=1, max=20, _PG_DSN)
  PgConn.__init__: pool.getconn() (阻塞排队)
  PgConn.close(): pool.putconn() (归还 — 非真关闭)
  事务模式: 调用方全为短事务 (execute→commit→close) — 归还安全 ✅
  线程安全: ThreadedConnectionPool getconn/putconn 官方线程安全 ✅
  max 20: PG max_connections=100 的 20% — 100 并发压测时排队但释放快
  SQLite 模式: 不动 (连接便宜)
→ 结论: 低风险可做 — db.py ~15 行改动, 23 文件零感知
```

## 实施范围修正（相对报告 C 三项）

| 项 | 报告 | 修正后 | 状态 |
|----|------|--------|------|
| ① keepalive (nginx) | 配 upstream keepalive | **取消** (MCP 无 nginx, cloudflared 已自动) | ❌ 取消 |
| ② 吞吐监控 | 巡检加 req/s | 已上线 (14:30, mcp_usage + 巡检 6.5 项) | ✅ 已做 |
| ③ PG 连接池 | psycopg2 pool | ThreadedConnectionPool 1-20 (db_conn 层) | ⏳ 待实施 |

*状态: 核实报告 (2026-08-25) | 待审阅 — M3 连接池实施 (~15 行 db.py 改动)*
