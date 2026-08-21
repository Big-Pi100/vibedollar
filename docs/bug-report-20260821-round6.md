# vibedollar Review（第六轮 · 结合运行数据）— 核实报告

> **日期**: 2026-08-21 12:35
> **性质**: 用户结合运行数据核实 → 方案评估（🟠 本周）→ 已实施（cf4175c）
> **核心发现**: word_queue failed 永久累积（🔴 数据级，与观测 failed=64 对应）

---

## 一、🔴 数据级 Bug：word_queue `failed` 词永不恢复

### 问题链（代码核实全部成立）

| 环节 | 代码事实 | 结论 |
|------|---------|------|
| 1. mark_failed | attempts ≥ max_attempts(4) → `status='failed'`（永久）| ✅ 失败词退出 |
| 2. add_kw ON CONFLICT | `DO UPDATE SET ref_count=?` — **不重置 status** | ✅ failed 词被新引用仍 failed |
| 3. sync_ref_counts | 同 add_kw（只更新 ref_count）| ✅ 只增 failed 不恢复；且仅 word_cleaner --apply 手动调 |
| 4. run_word_searches | 只查 `status='pending'` | ✅ failed 永不重新排期 |

**与观测对应**: run-status §三 `word_queue failed=64`（持续累积，只能增不能减）——词池搜索能力随时间衰减。

**影响**:
- 被 failed 的词（可能是有效词）永久不再词搜 → 该产品靠 sub 拉取兜底，候选减少
- 词池越大 failed 占比越高 → 词搜层效率持续下降
- 回滚场景（remove_kw 后 add_kw 同词）也会踩：remove 置 failed → add 不复活

### 修复方案（三件套）

```python
# ① add_kw / sync_ref_counts: ON CONFLICT 时 failed → pending (新引用 → 重新排期)
"ON CONFLICT(kw) DO UPDATE SET ref_count=?, "
"status=CASE WHEN status='failed' THEN 'pending' ELSE status END"

# ② 每日调度接入 sync_ref_counts (幂等, 防 ref_count 漂移) — v3_scheduler run_daily 加

# ③ failed 次日重试: 每日把 failed 且 ref_count>0 的词重置 pending (给一次机会)
"UPDATE word_queue SET status='pending', attempts=0, last_error='' "
"WHERE status='failed' AND ref_count > 0"
```

## 二、🟠 mark_failed 空结果 vs 异常（核实：不误伤，改进次日重试）

**核实**：
- `search_posts` 空列表（非异常）→ mark_searched（成功）✅ 合理
- AnySearch CLI 异常 → 空字符串 → 空列表 → mark_searched 成功 ✅ 不误伤
- `mark_failed` 仅 search_posts **抛异常** 时触发（低频）——连续 4 次后永久 failed

**改进**：failed 词次日自动恢复重试（上述方案③），AnySearch 瞬时故障随时间恢复。

## 三、✅ 运行数据证实前五轮修复有效（核对通过）

| 数据 | 对应修复 | 判定 |
|---|---|---|
| guard 74 次 0 失败 | B1 全局闸门 | ✅ |
| daily 4 失败全在 K1 修复前 | K1 run_log import | ✅ |
| pipeline_sub FTS 错误已清零 | K2 单引号转义 | ✅ |
| sub 间隔 5×3600 + 15×86400 无 5min | D1 分档提频 | ✅ |
| 词表空订阅 0 | P0 词表自愈 | ✅ |
| 成本 ¥6.21 → ¥2.76/天（-56%）| scored_posts + 抽检 + 用户评分 | ✅ |
| sent 4 无积压 / 三态正常 / 巡检捕获 K1/K2 | 各轮修复 | ✅ |

## 四、🟡 改进建议（3 条）

1. **word_queue failed 恢复**（🔴修复 + 每日 sync_ref_counts）— 最优先
2. **今日交付 0 条的解读**: 对照 lead_pool new=264（候选充足）→ 缺的是**用户评分动作** → 是获客/激活问题，非系统产出问题（后续 run-status 区分"无用户 vs 有用户不评分"）
3. **巡检加 word_queue failed 占比指标**（>30% 告警，提前发现词池衰减）

## 五、结论

```
系统健康，前五轮修复全部有效（运行数据与代码行为一致）
唯一实质问题: word_queue failed 永久累积 (🔴, 与 failed=64 对应)
→ 建议本周修复: add_kw 重置 status + 每日 sync_ref_counts + failed 次日重试
其余为改进建议 (获客关注 / 巡检指标)
```

## 审批状态（用户评估：🟠 本周实施）

- [x] ① ✅ 已修复（add_kw / sync_ref_counts ON CONFLICT failed→pending）
- [x] ② ✅ 已修复（run_daily 接入 sync_ref_counts）
- [x] ③ ✅ 已修复（每日 failed AND ref_count>0 → pending, attempts=0）
- [x] ④ ✅ 已更新（巡检加 failed 占比 >30% 告警）
