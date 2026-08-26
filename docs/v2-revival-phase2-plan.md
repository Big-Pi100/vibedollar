# V2 复兴方案 阶段 2：sub 池承诺驱动 + 数据管道并重

> 状态：**已部署生产**（2026-08-27 06:03 重启 v3-backend，组件验证通过，提交 1c18815）
> 前置：阶段 1 已上线（词驱动主路径 + 帖驱动 3h 降频 + 词搜库内化 internal）
> 关联：阶段 3 = 10 万条评分-交付匹配触发行业词重建（不在本文范围）

## 部署验证（2026-08-27 06:10 生产实测）

- pull prioritized=78/96（承诺优先级生效，欠产订阅关联 sub 先拉）
- pipeline subs=87 pooled=68 skipped=1（词驱动先打分入池；300s 超时剩 1 订阅下轮继续）
- 帖驱动回填 902 候选 17s（增量断点，词驱动之后——顺序反转生效）
- 帖驱动 by_sub 回馈 25 sub（正反馈闭环）
- ops_check 输出 mkt_sent_24h/mkt_scored_24h（巡检观察项上线）

## R35 review P1 修复（2026-08-27，用户 review 实锤）

**缺陷**：原 `run_pipelines` 帖驱动 backfill（先入池，score=行业词命中数、无 LLM 打分）在词驱动循环之前 → 词驱动 Plan C 打分版本被 `UNIQUE(sub_id,url)` 去重丢弃 → "词驱动主路径质量优先"未实现 + 每轮重复打分已入池帖（LLM 成本浪费）。

**修复**：顺序反转——词驱动循环在前（Plan C 打分优先入池），帖驱动降频在后（只补行业词命中但专属词未覆盖的帖）。防回归断言已加入 tests/test_phase2_commitment.py（测试 4）。

---

## 1. 现状调查结论（基于生产机 /opt/vibedollar 代码）

### 1.1 数据管道现状（阶段 1 后）

| 管道 | 频率 | 路径 | 定位 |
|---|---|---|---|
| sub_pull | 60s | ArcticShift → post_store（增量水位） | 原始帖数据收集 |
| 词驱动 product_match | 30min | 专属词表 → FTS → 打分 → lead_pool | **主路径** |
| 帖驱动 post_driven_match | 3h (10800s) | 新帖 tsv @@ 行业词 → lead_pool | 降频补充 |
| 词搜 run_word_searches | 2h (7200s) | 词池 → 锚点 sub → 库内 tsv/ILIKE | 低频补充 |

生产规模（2026-08-27 实测）：sub_monitor 162 / sub_pull_state 120 / lead_pool 70794 / product_subs 93 / post_store 32406 / industry_keywords 3065。

### 1.2 承诺机制现状（已实现，但未接入 sub 池）

- `optimizer.check_user_commitment`：月投影（delivered/运行天数×30 ≥ quota×0.9 → can_fulfill）
- `commitment_guard.guard`：日线（当日 lead_pool 入池 < quota/30 → 触发扩词优化）
- `commitment_guard.daily_output(api_key, tier, sub_id)`：**按 sub_id 粒度的当日产出判定**（E3 修复后）——现成可复用

### 1.3 两个脱节点（阶段 2 要解决）

1. **sub 池不感知承诺**：`sub_pull.tick_once()` 到期即拉、无优先级；`sub_pull_state.current_interval` 只由重复率反馈决定（冷清 sub 会自适应降到 24h 上限）。→ 欠产订阅关联的 sub 可能被降到低频，欠产订阅候选更缺，形成负反馈。
2. **帖驱动只补候选不回馈池**：`post_driven_match.backfill()` 已返回 `by_sub`（R35 P0-③ 实现），但 `v3_scheduler.run_pipelines()` 调用时**丢弃了返回值**——帖驱动命中 sub 的健康信号没有回流到 sub_feedback，sub_pull 无法感知行业词管道发现的新活跃 sub。

---

## 2. 方案设计

### A. sub 池承诺驱动（3 个改动点）

#### A1. sub → 承诺缺口映射（新增）

`sub_pull.py` 新增 `_sub_commitment_map(c, subs: list[str]) -> dict[str, int]`：

- 输入：待拉取 sub 列表（每轮到期 sub 通常 0-3 个，开销天然很小）
- 逻辑：
  1. `lead_pool` 聚合：sub → 关联 sub_id 集合（`SELECT DISTINCT subreddit, sub_id FROM lead_pool`）
  2. `product_subs` + `api_keys`：sub_id → 档位 tier
  3. `commitment_guard.daily_output(api_key, tier, sub_id)`：当日产出 < 日线 → 欠产
- 输出 gap_level：
  - `2` = 关联订阅**严重欠产**（当日入池 = 0 且日线缺口）
  - `1` = 关联订阅欠产（当日入池 < 日线）
  - `0` = 无关联或健康

> 复用现有 `daily_output`，不改判定口径。月投影（can_fulfill=False）作为二级参考，不参与排序（日线实时性够用，避免引入 delivered_log 领取动作噪声）。

#### A2. tick_once 到期拉取排序（承诺优先）

`sub_pull.tick_once()` 查询改为：

```sql
SELECT ... FROM sub_pull_state s JOIN sub_monitor m ...
WHERE (到期条件) ORDER BY <gap_level DESC, last_pull_at ASC>
```

- 同窗口内：欠产订阅关联 sub 先拉，健康 sub 按到期先后
- **不绕过到期条件**（gap_level 只影响同窗口顺序，防饿死/防打破自适应收敛）
- 排序值在 Python 侧计算（gap_level map + 原 rows 排序），SQL 只取到期集合

#### A3. capacity_evict 保护承诺相关 sub

`sub_system.capacity_evict()` 超 100 挤出时，排序条件追加：
- 优先挤出：无关联订阅 / 仅关联健康订阅的 sub（现状：按 last_observed/query_count）
- 保护：关联欠产订阅的 sub 不挤出（除非 14 天无新帖，`post_store.max(created_utc)` 判定）

### B. 数据管道并重（2 个改动点）

#### B1. 帖驱动频率提升：10800s → 3600s（1h）

- 依据：`pd_cursor` 断点已持久化（R34），每次只扫新帖（增量），300s 硬超时已有；帖驱动带 kw/kw_type='industry' 入池是 R35 评分闭环的关键来源
- 折中：30min 与词驱动完全同频会让 PG tsv @@ 查询峰值叠加（同一轮 pipeline 内跑两条管道），1h 保守起步
- **观察指标**：巡检邮件 PG 负载；若 24h 平均负载 < 30% → 可收紧到 1800s

#### B2. 帖驱动 by_sub 回馈 sub 池（健康信号回流）

`v3_scheduler.run_pipelines()` 帖驱动分支改为：

```python
pd = post_driven_match.backfill(limit=100000)
# 新增：命中 sub 健康信号回馈 sub_feedback（sub_pull 自适应提频的依据）
for sub, n in (pd.get("by_sub") or {}).items():
    feedback.record_sub(sub, n, pool_empty=False)
```

- `record_sub` 已存在（feedback.py:127），更新 query_count/hit_count/avg_score
- 效果：帖驱动发现的活跃 sub → sub_feedback 提频 → sub_pull 更勤拉 → 更多新帖 → 帖驱动再命中（正反馈闭环）
- 幂等安全：record_sub 是计数累加，重复调用无害

### C. 可观测性（1 个改动点）

- `v3_scheduler` pipeline 事件 run_log：mode 字段追加承诺维度（如 `word-driven+post(1h,gap=2)`）
- `sub_pull` tick 结果：新增 `prioritized` 字段（本轮到欠产关联 sub 拉取数）

---

## 3. 改动文件清单

| 文件 | 改动 | 风险 |
|---|---|---|
| `vibedollar_v2/pipeline/sub_pull.py` | +A1 映射函数；A2 tick_once 排序 | 中（每轮多 1 次聚合查询，sub 少时开销可忽略） |
| `vibedollar_v2/pipeline/sub_system.py` | A3 capacity_evict 保护 | 低 |
| `vibedollar_v2/v3_scheduler.py` | B1 POST_DRIVEN_INTERVAL=3600；B2 by_sub 回馈；C 打点 | 低（改动集中） |
| `vibedollar_v2/pipeline/post_driven_match.py` | 不改（by_sub 已返回） | — |

## 4. 测试与部署

1. 本地语法检查 + PG 模式 `tick_once` 单次执行（生产库只读验证排序输出）
2. 部署生产 → 观察 24h 巡检（PG 负载 / lead_pool 增速 / run_log pipeline mode）
3. 回退：POST_DRIVEN_INTERVAL 改回 10800 即可；A2 排序通过常量开关 `SUB_PRIORITY_ENABLED` 控制

## 4b. ③④ 营销订阅评分收敛（2026-08-27 用户修正方向，生产实锤）

**营销订阅 = 正式账号（Plan C 全量打分 + 评分，质量优先）**——此前"营销订阅 _pool_raw 跳过 LLM"建议已撤回。

**③ 生产实锤**（2026-08-27 PG 查询）：
- 营销账号 8 个、active 营销订阅 **75 个**（占 93 订阅 80%）、营销候选 **62383 条**（占 88%）
- 营销订阅 **评分历史 = 0**（scoring_feedback 0 条）、已交付 = 0、已领取 sent 仅 41 条
- **结论**：评分机制链路在（vibe_submit_score → scoring_feedback → `_has_user_scoring` ≥3 → 交还 `_pool_raw` → 成本收敛），但**评分动作从未发生** → 收敛前提不成立 → 营销订阅将永远全量 LLM 打分（LLM key 恢复后成本大头）
- **补法（营销流程配套）**：营销执行时对领取的候选**必须评分**（vibe_submit_score，dogfood 评分）——评分 ≥3 后自动交还，成本自然收敛。写入 marketing-execution-log 规范。

**④ 巡检已补**：`ops/ops_check.py` cost 节新增 `mkt_sent_24h` / `mkt_scored_24h` 观察——领取>0 但评分=0 → ⚠️"收敛前提缺失"；评分>0 → ✅"收敛进行中"。生产部署后 cron 自动生效。

## 5. 不做的事（边界）

- 不改 commitment_guard 判定口径（日线定义保持不变）
- 不改词驱动主路径频率（30min）
- 不做"欠产订阅自动扩词"（那是 commitment_guard 已覆盖的）
- 阶段 3（评分-交付匹配 → 行业词重建）单独立项
- 不做"营销订阅系统自评回灌"（user_verdict 必须真实用户评分——v3.1 决策，评分动作是运营动作非代码）
