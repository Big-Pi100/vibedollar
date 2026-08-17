# vibe_reddit 深挖机制方案（v1.0 设计稿）

> 目的：解决"同一产品多次查询返回完全相同结果"——**用户只能拿到一次 10 条线索就没了**。
> 核心：**记录已交付帖子 → 查询时排除 → 翻页/时间窗回退挖新帖**——让用户能持续挖潜在客户。

---

## 1. 现状确认（代码实锤）

| 项 | 现状 |
|----|------|
| 查库 | `search_posts_by_keywords(keywords, limit, min_score)` — 无排除参数 |
| 联网 | `query` 搜索 + `sort=desc` — 无已见排除 |
| 去重 | `seen` 只在**单次调用内**（L1563）|
| 记录 | usage_log 只记 cost_usd/leads_used，**不记返回了哪些帖** |

**结论**：服务端不知道用户看过什么 → 多次查询返回相同结果 → 一锤子买卖。

---

## 2. 核心设计

### 2.1 delivered_log 表（记录已交付）
```sql
CREATE TABLE IF NOT EXISTS delivered_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key TEXT NOT NULL,          -- 谁交付的
    url TEXT NOT NULL,              -- 交付了哪条帖子
    ts TEXT NOT NULL,               -- 交付时间
    UNIQUE(api_key, url)            -- 幂等: 同 key 同帖只记一次
);
```

### 2.2 查询时排除（三处）
```
① 查库: search_posts_by_keywords 加 exclude_urls 参数
   → SQL: AND url NOT IN (?, ?, ...)
② 联网: _collect_via_arctic_shift 结果过滤 (Python 层, posts_out 排除已交付)
③ 组装: posts_out 排除已交付 URL (最后一道保险)
```

### 2.3 深挖（排除后不足 → 翻页/回退）
```
第 1 次查询: 返回 帖 A,B,C... → delivered_log 记录
第 2 次查询: 排除 A,B,C → 返回 D,E,F... (查库自然翻页: 排除后取下一批)
  不足时: 联网 after 时间窗回退 (30天 → 60天 → 90天, 挖更早的帖)
第 N 次查询: 不断挖到新帖, 直到该主题穷尽
穷尽时: 返回空 + 提示 "该主题已挖完, 换更具体的关键词 / 等待新数据"
```

### 2.4 意图过滤联动（深挖质量）
```
深挖时排除已交付后, 优先返回 high-intent 新帖:
  posts_out 排序已按 intent (strong→weak) → 排除已交付后, 剩下的 strong 帖自动顶上
  → 用户每次拿到"新的 + 值得触达的"线索
```

---

## 3. 落地步骤

| 步骤 | 内容 | 文件 | 工作量 |
|------|------|------|--------|
| 1 | delivered_log 表 + 查询/插入函数 | mcp_server.py | 小 |
| 2 | search_posts_by_keywords 加 exclude_urls | pipeline/posts.py | 小 |
| 3 | 查询入口: 读已交付 → 传入 exclude → 组装前过滤 | mcp_server.py | 中 |
| 4 | 返回后: 已交付帖写入 delivered_log | mcp_server.py | 小 |
| 5 | 联网 after 时间窗回退 (不足时 30→60→90 天) | reddit_collector.py | 小 |
| 6 | 测试: 同产品连查 3 次, 断言结果无交集 | tests/ | 中 |
| 7 | 部署 + 复测 | — | 小 |

---

## 4. 预期效果

```
用户查 "dog grooming" 第 1 次: 5 帖 (r/dogs 相关)
用户查 "dog grooming" 第 2 次: 5 帖 (排除第 1 次的, 新的 r/dogs/r/Dogtraining 帖)
用户查 "dog grooming" 第 N 次: 持续挖到新帖, 直到穷尽 → 提示换词
```

**产品价值**: 从"一次性 10 条线索"→"持续产出客户"——深挖是订阅制/按量付费的复购基础。

---

## 5. 风险与取舍

| 风险 | 应对 |
|------|------|
| delivered_log 膨胀 | 按 api_key 分区, 只保留 90 天; 单 key 上限 2000 条 |
| 排除后结果太少 | 联网时间窗回退 + 查库翻页兜底; 仍不足诚实返回 count |
| 多 key 共享 (同用户多 key) | 按 api_key 隔离 (每个 key 独立深挖进度) |
| 与配额计费冲突 | 排除逻辑在计费前, 不影响 leads_used 口径 |

---

## 6. 与其他方案的关系

```
深挖机制 (排除已交付, 持续挖新)  ← 本次
意图过滤 (挑 high-intent 帖)     ← v1.1 已实现
搜索改造 (query 精确搜索)        ← v2.0/v2.1 已实现

三者组合 = 用户每次查询都拿到"新的 + 相关的 + 值得触达的"线索
```

---

## 7. 已确认决策（2026-08-15 用户拍板）

| 决策 | 内容 | 理由 |
|------|------|------|
| **去重粒度** | **按 api_key 隔离**（每个 key 独立深挖进度）| 不同 api_key = 不同用户，不存在跨用户去重问题；简单可靠 |
| **穷尽时行为** | **返回空 + 提示换词** | 符合"不静默兜底垃圾"原则——宁缺毋滥 |
