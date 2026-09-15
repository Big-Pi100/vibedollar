# MCP 服务多 Worker 调查报告（2026-08-25）

> 背景: P6 压测发现 MCP 吞吐瓶颈 ~14 req/s（FastMCP 单进程）→ 评估 gunicorn 多 worker
> 结论预览: 【暂缓】——当前余量 12 倍；多 worker 引入 session 共享复杂度

---

## 一、调查背景

### P6 压测数据（vibe_leads 并发）
```
10 并发: 12.8 req/s | p50 730ms | 100% 成功
50 并发: 13.4 req/s | p50 1.95s | 100% 成功
100 并发: 14.4 req/s | p50 2.0s | 100% 成功
→ 吞吐瓶颈 ~14 req/s（不随并发涨）——FastMCP 单进程
→ 100% 成功（零错误——稳定性 ✅）
```

## 二、根因分析

### 瓶颈定位（三层）
```
① FastMCP 单进程: uvicorn.run(mcp.http_app()) — 单事件循环
   → 单进程吞吐上限（LLM/DB 等待不占 CPU 但会话串行）
② MCP 会话状态: Mcp-Session-Id 默认【进程内存存储】
   → 多 worker 下 session 不共享 → 轮询漂移 → 连接失败
③ PG 查询: vibe_leads 每请求 DB 查询（快——非瓶颈）
```

### 多 worker 的 session 问题（关键）
```
FastMCP http_app: session 存内存 dict（进程内）
gunicorn 4 worker + 轮询:
  请求 1 → worker A（建 session A）
  请求 2 → worker B（找不到 session A）→ 401/错误
→ 需共享 session store（Redis/DB）——FastMCP session_store 参数
→ 引入 Redis 依赖（运维/成本/故障面）
```

## 三、影响评估

### 当前（单进程）vs 万人级
```
14 req/s × 86400 = 120 万请求/天
万人 × 10 req/天/用户 = 10 万/天 → 余量 12 倍 ✅
触发多 worker 条件: 吞吐 >30% 容量（~4.2 req/s 持续）
  或用户量 3000+（万人 × 30+ req/天 场景）
```

### 多 worker 成本
```
Redis 依赖（新增服务——运维/成本/故障点）
部署复杂度（gunicorn + uvicorn worker + session 配置）
调试难度（session 漂移类问题难复现）
```

## 四、选项与建议

### 选项 A: 暂缓（推荐）
```
保持单进程（14 req/s 够万人——12 倍余量）
触发点: 吞吐 >30% 或用户 3000+ → 届时上多 worker + Redis
```

### 选项 B: 多 worker + Redis session（将来）
```
gunicorn 4 worker + uvicorn + Redis session store
→ 吞吐 56 req/s（余量 5 倍）——万人 × 30+ req 场景
成本: Redis 依赖 + 部署复杂度
```

### 选项 C: 低风险提升（现在做）
```
① nginx keepalive（连接复用——p50 延迟降 ~30%）
② 巡检加吞吐指标（req/s——超阈值告警——提前发现）
③ PG 连接池（psycopg2 pool——减少建连开销）
```

## 五、结论

```
📌 建议: 选项 A + C（暂缓多 worker + keepalive + 吞吐监控）
理由:
  ① 当前 12 倍余量（万人级需求已覆盖）
  ② 多 worker session 共享需 Redis（复杂度——不为未到流量引入）
  ③ 选项 C 低风险提升当前体验（延迟/可观测）
触发点（未来）: 吞吐 >4.2 req/s 持续 或 用户 3000+
  → 届时实施选项 B（架构文档 N2 已规划——共享 session 存储）
```

*状态: 调查报告（2026-08-25）| 待审阅——实施选项 A+C（暂缓多 worker）*
