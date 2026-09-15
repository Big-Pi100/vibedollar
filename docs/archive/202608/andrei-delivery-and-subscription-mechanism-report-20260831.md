# Andrei 交付可行性与订阅退订机制核查报告（2026-08-31）

## 背景

B3 客服 agent 草稿 #3（知识库驱动版）承诺 Andrei："Happy to pull the usernames from those 22 posts if useful."——用户提出质疑：订阅是否还在？发信后会不会退订？22 条帖子能否交付？

## 一、SchedPilot 订阅与数据状态（实证）

| 项 | 实证 | 结论 |
|---|---|---|
| **订阅状态** | `product_subs` sub 154（SchedPilot——social media scheduler for creators）`status=active`，`last_run_at 2026-08-31 15:08`（当天刚跑）——历史仅 1 条记录（从未退订） | ✅ **订阅中** |
| **候选数据** | `lead_pool` sub 154：**49 条 new**（> 22 条承诺）——抽验含真实相关帖（"Best way to schedule social media posts from Claude" 等）+ 部分泛化帖（相关度参差） | ✅ **可交付** |
| **交付记录** | `delivered_log` sub 154：0 条（未消费过） | 候选完整未动 |

## 二、承诺交付能力判定

**草稿 #3 的"22 posts"承诺可兑现**：

- 数据在：49 条 new 候选 > 22 条承诺
- 订阅在：active——持续积累
- 通道在：`vibe_leads` 领（营销 = 订阅客户——公网 MCP 合规）

**⚠️ 交付前建议**：
1. 49 条中相关度参差——交付前**抽验筛选**（只给高相关帖——保持承诺质量）
2. 草稿 #3 说"22 posts"是历史数（08-23 邮件时点）——交付时给**最新准确数**并注明

## 三、订阅-退订机制（主程序现状）

### 退订唯一路径：`vibe_unsubscribe`（主动调用）

```
条件: subscription_id AND api_key 匹配（必须属于调用者——不能退别人的）
效果: status='cancelled' → 调度不再跟踪（scheduler 只查 active）
      + "已有线索保留"（可导出——vibe_unsubscribe 承诺兑现语义）
自动退订: 代码中不存在（调度/优化逻辑均不改 status）
```

### 完整机制

| 环节 | 机制 | 现状 |
|---|---|---|
| 订阅 | `vibe_subscribe`（公网 MCP）| ✅ |
| 领候选 | `vibe_leads`（claim——保留 new 状态）| ✅ |
| 评分 | `vibe_submit_score` | ✅ |
| 退订 | `vibe_unsubscribe`（唯一路径——主动）| ✅ |
| 自动退订 | 无 | ❌ |

## 四、营销订阅账户机制

```
现状（B4 未实现——#593 待办）:
  营销 = 普通客户（mkt key 走公网 MCP）
  【只订阅不退订】——88 个 active 订阅只增不减
  （含 comp_01/sub278/SchedPilot 154 等）

设计意图（主文档 B4 — 未落地）:
  sub_operator：选材自动接入 → 处理完退订（滚动替换）→ 补位（池空位）
  —— 退订 = 处理完的产品释放订阅额度，换新目标
```

## 五、结论

1. **订阅安全**：SchedPilot active + 候选保留——无退订风险（无自动退订机制）
2. **交付可行**：49 条候选 > 22 条承诺——vibe_leads 可领导出
3. **退订语义**：即使未来 B4 落地——`vibe_unsubscribe` 保证线索保留可导出——承诺始终可交付

## 六、B4 落地风险提示（未来）

营销 88 个 active 订阅只增不减——B4 滚动替换上线时需确认：
1. 退订后 lead_pool 数据仍可查（当前语义：保留 ✓）
2. "处理完"的判定标准（无回复 N 周？转化？）
3. 营销订阅额度限制（**上限存在**——`SUB_LIMITS` tier 级——mcp_server L742-748——pro 每 key 10 个——88 个 active 分布在 mkt_01~10 **已接近/部分耗尽**——新订阅可能被拒——B4 滚动替换紧迫性加强——2026-08-31 review 修正）

## 附：相关文档

- `docs/marketing/objection-kb-design-20260831.md`（B3 客服 agent——草稿 #3 知识库驱动）
- `docs/marketing/marketing-automation-system-design-20260830.md`（B4 订阅执行器设计）
- `vibedollar_v2/mcp_server.py`（vibe_unsubscribe——L1242）
