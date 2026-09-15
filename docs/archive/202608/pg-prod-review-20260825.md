# PG 生产期 Review — 核实报告（2026-08-25）

> 范围: QPS 限流/连接池/_init_db 幂等/R7 抽检 + 遗留
> 结论预览: 5 项全部确认属实 (2🔴 + 2🟠 + 1🟡) — 修复方案见下

---

## 一、核实结果（全部确认 ✅）

### B1 🔴 vibe_register/verify 等 4 个无鉴权工具无限流
```
确认: vibe_register(306)/vibe_verify(346)/vibe_recover_key(400)/
  vibe_recover_verify(437) — 无 _require_auth (设计如此) 也无 _rate_limit
攻击面: 无 key 无限调用 → ①验证码邮件 spam (Resend 成本) ②verification_codes
  无限行 ③恢复接口枚举探测
修法: 按 email 频率限流 (独立 dict — 每 email 1 注册/min, 5 验证/min)
  + CF-Connecting-IP header (Cloudflare 必带) 每 IP 5/min 兜底
```

### B2 🔴 _init_db 每次请求跑全套建表+迁移
```
确认: 11 个工具函数开头都 _init_db() → 每次请求执行:
  9 × CREATE TABLE IF NOT EXISTS + 11 × _migrate_add_column
  (每个 = PRAGMA table_info → PG 元数据查询) + D5 index_list 检查
  = 每次请求 ~20+ PG 元数据查询
万人 × 10 req/天 = 200 万次多余查询/天 (PG 目录查询 ~0.5-1ms × 20 = 10-20ms/请求)
修法: 模块级 _INIT_DONE 标志 + 线程锁 — 首次跑全套, 后续跳过
  (表结构已存在 — 迁移是补老库, 新库一次建好)
```

### D1 🟠 限流 dict 无界增长
```
确认: _RATE_HIST {api_key: deque} / _RATE_TIER_CACHE {api_key: (tier,ts)}
  只增不减 — key 数量无界 (恶意无限注册 → 无限 key)
量级: 每 key ~200B × 万 = 2MB (小但无清理 — 长期累积 + B1 修复后注册
  被限但仍可产生 key)
修法: _rate_limit 内顺带清理 (概率 1/1000 或 定时): RATE_HIST key 空 deque
  且 >10min 未用 → 删; TIER_CACHE ts >600s → 删
```

### D2 🟠 executemany 坏连接标记遗漏
```
确认: PgConn.execute 异常标 _broken (M3 修) ✅ — executemany (259-269)
  except 只 close cursor 不标 broken → 坏连接归还池 → 连环报错
修法: executemany except 同 execute 加 _broken 标记 (2 行)
```

### E1 🟡 升级后 tier 缓存延迟生效
```
确认: _RATE_TIER_CACHE 5min — 用户付款升级后 5min 内仍按旧 tier 限流
修法: 升级路径 (支付回调/vibe_subscribe tier 变更处) 清 _RATE_TIER_CACHE[key]
```

## 二、修复方案（待审批）

| # | 修复 | 位置 | 改动量 |
|---|------|------|--------|
| B1 | 注册/验证码限流 (email+IP) | mcp_server _rate_limit 扩展 | ~20 行 |
| B2 | _init_db 模块级缓存 + 线程锁 | mcp_server _init_db | ~8 行 |
| D1 | 限流 dict 定期清理 | mcp_server _rate_limit | ~8 行 |
| D2 | executemany _broken 标记 | pipeline/db.py | 2 行 |
| E1 | 升级清 tier 缓存 | 升级路径处 | ~2 行 |

*状态: 核实报告 (2026-08-25) | 待审阅 — 批准后按表实施*
