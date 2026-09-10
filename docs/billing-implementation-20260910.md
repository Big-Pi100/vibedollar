# 计费改造实现记录 (2026-09-10)

> 条款: `docs/billing-spec-20260910.md` (owner 定稿)。
> 本批次 = 第 1 阶段 (核心计费路径 + 用量视图 + 评估口径 + 小项 11);
> 第 2 阶段 (入库公平使用强制 + 对外文档/定价页/SKILL 对齐 + 迁移公告) 见 §5。

## 1. 本批改动

| # | 项 | 文件 | 改动 |
|---|---|---|---|
| 1 | 计费核心 (纯函数) | **新增** `vibedollar_v2/pipeline/billing.py` | `plan_claim()` 决定本批可交付条数/免费与计费拆分/费用/钱包余额; `split_charge()` 按实际条数回填; 金额用"毫美元"整数运算规避浮点误差 |
| 2 | 档位参数 | `mcp_server.TIER_LIMITS` | 新增 `claimed_quota` / `over_price_per_1k` / `daily_delivery_cap` / `daily_ingest_cap`; `delivered_scope` 退为展示 |
| 3 | **计费点** | `vibe_leads` | 领取时: 读本月/本日已领 + 钱包 → `plan_claim` 决定条数 → 抢占 → 写 `usage_log`(leads_used/cost_usd) + 扣钱包 + `credit_logs`(provider=`wallet-claim`, type=`claim-over`); 响应新增 `billing` 块 |
| 4 | 日上限 | `vibe_leads` | 当日领取达 `daily_delivery_cap` → 返回 `source_status=daily_cap` + "剩余条目已保留, 明日 00:00 继续" |
| 5 | 去计费 | `vibe_submit_score` | 删除 delivered 配额/钱包扣费逻辑 (原 `$0.05/条`); 评分=纯反馈 (仍写 `scoring_feedback`/`delivered_log`) |
| 6 | Pending 锁 | `vibe_leads` | 常量 `PENDING_LOCK = 50` (原 10); 未满 50 可继续领, 本批上限 = 剩余闸门预算 |
| 7 | 用量视图 | `vibe_balance` | 新增 `billing_model="claimed_items_v1"` + `claim_quota{month_used, month_limit, over_price_per_1k, overage_items, daily_used, daily_cap, wallet_usd, policy}`; 旧 `quota`(delivered) 保留兼容 |
| 8 | 评估口径 | `pipeline/assessment.py` + `vibe_sub_health` | `delivered_month` → **`claimed_month`** (账号本月已领取, usage_log); 对照 = 档位月含领取额度 − 已领; dog/SaaS 两例仍通过 |
| 9 | 小项 11 | `mcp_server._v3_immediate` | 订阅触发的立即运行补写 `run_log`(成功/失败都写, `trigger=subscribe`) |

## 2. 计费语义 (落地口径)

```
领取即计费:   usage_log.leads_used (tool='vibe_leads')  自然月累计
月含额度:     free 1,000 · starter 5,000 · pro 30,000   (额度内免费)
超出:         starter $5/千条 · pro $3.5/千条 (钱包扣; free 无超额 → 用尽即停)
每日硬上限:   free 1,000 · starter 1,000 · pro 3,000 条/日 (超出顺延次日, 不丢货)
不计费:       重复查看 / 评分回传 / 导出
钱包不足:     卡量交付 (只交付买得起的条数), 其余保留
```

## 3. 自测 (本机已跑通)

```
python scripts\test_billing.py     → ALL OK (计费 40 例)
python scripts\test_assessment.py  → ALL OK (交付评估 33 例)
python -m py_compile (4 文件)      → exit=0
```
计费用例覆盖: 额度内免费 / 恰好用尽 / 部分额度+部分超出 / 钱包卡量 / 钱包为零 /
日上限(整批/部分) / free 用尽即停 / pro $3.5 千条 / 条款算例 / 半条余额边界。

## 4. 部署 (含小项 11)

```powershell
# 备份 → scp 3 文件 → 服务端 py_compile → 重启 mcp-server → 线上验证
# 上传: vibedollar_v2/pipeline/billing.py (新)
#       vibedollar_v2/pipeline/assessment.py (改)
#       vibedollar_v2/mcp_server.py (改)
```
线上验证清单:
1. `vibe_balance` → 出现 `claim_quota`(month_limit=30000/5000/1000) + `billing_model`;
2. `vibe_leads`(limit=3) → 返回 `billing{claimed_batch, free_items, charge_usd, daily_used, daily_cap}`;
3. `vibe_sub_health` → `assessment` 仍在 (`claimed_month` 口径, 不再锚 delivered);
4. `vibe_submit_score` → 评分不再扣钱包 (只记反馈);
5. 订阅触发运行的 `run_log` 补写 (下次新建订阅时可见 `trigger=subscribe`)。

## 5. 第 2 阶段 (未做, 下批)

1. **入库公平使用强制** (`daily_ingest_cap`): 需按账号统计"为其面拉取的条目量"
   (现池拉取是共享的, 需落 per-account 记账) → 超限顺延; 本批只落参数, 未强制。
2. **对外文档/页面**: `mcp-service-guide.md`(仍是 v1.5 `$0.05/条` + Starter 500 vs 800 漂移)
   · `site/pricing.html` · `llms.txt` · `SKILL`(客户 agent 如何理解计费与 `claim_quota`)。
3. **迁移公告**: 现有账号按新档; 老 `delivered_scope` 语义停用说明; 30 天缓冲。
4. 观察项: 计费点从"评分"移到"领取"后, 白嫖路径彻底关闭 —— 需观察客户领取行为
   (是否出现"领了不看"的浪费) 并考虑 7 天未评分条目的回收策略 (现无)。

## 6. 回滚

- 备份: 部署时生成 `mcp_server.py.bak_<ts>` / `assessment.py.bak_<ts>`; `billing.py` 为新增文件
  (回滚=删除 + 还原 mcp_server/assessment)。
- 数据侧: 本批**不写历史数据**(只在领取时新增 `usage_log` 行); 如需回滚计费,
  按 `usage_log.ts` 时间范围可精确对账。

## 7. 部署与线上验证 (2026-09-10 21:57 / 21:59 两轮)

备份 `mcp_server.py.bak_20260910_215702`、`assessment.py.bak_20260910_215946` (第二轮) →
scp (billing.py 新增 · assessment.py · mcp_server.py) → 服务端 `py_compile OK` →
`systemctl restart mcp-server` → 双服务 active。

| 验证项 | 结果 |
|---|---|
| `vibe_balance` | `billing_model=claimed_items_v1`; `claim_quota{month_used:3, month_limit:30000, over_price_per_1k:3.5, daily_used:3, daily_cap:3000, wallet_usd:0.05}` ✓ |
| `vibe_leads`(limit=3) | `billing{claimed_batch:3, free_items:3, billable_items:0, charge_usd:0}` ✓ (额度内免费) |
| **计费解耦证明** | 领取 3 条 → 评分这 3 条(irrelevant) → 再查 `vibe_balance`: `month_used` 仍 3、`wallet` 仍 0.05、`delivered_month` 增加 → **评分不再计费** ✓ |
| `vibe_sub_health` #367 | `shortfall` / `supply_ceiling`; `projected_items_month 4,845` vs `commitment_remaining 29,997` (gap −25,152); `daily_need 1,499.8` vs `supply_per_day 188.1` ✓ |
| `vibe_sub_health` #371 | `committed_ok` / `ok`; `projected_items_month 33,512` (gap +3,515) ✓ |
| `claimed_month` 口径 | 两个订阅都显示 3 → 确认是**账号级**累计 (spec §1 账号合计) ✓ |

### 评估口径修正 (2026-09-10 22:00, 第二轮部署)

首版把"相关条数投影"与"领取条目额度"混比 (且 `line_per_day=2×(30000//30)=2000` 无意义)。
修正为:
- **主判据 = 候选条目**: `projected_items_month = 存量 + 日均供给 × 剩余天数` vs
  `commitment_remaining = 月含领取额度 − 已领取` → `gap`/`status` (计费口径对齐);
- **质量侧仅参考**: `projected_relevant_month = 条目投影 × 通过率`;
- `gap_reason` = **瓶颈/风险归因** (与 status 解耦): `collecting` / `no_data` /
  `supply_ceiling` / `capacity`(需求速度 > 每日上限) / `word_face`(相关率 < 15%) / `ok`;
- 移除 `line_per_day` (旧公式产物)。测试重写: 交付评估 36 例 + 计费 40 例全绿。

### 一个包装结论 (实测)

pro 含 30,000 条/月 ≈ 需日均 1,500 条供给:
- dog 5-sub 面: 188/天 → **填不满** (supply_ceiling) → 窄垂直客户用不完额度、也不会产生超额费;
- SaaS 12-sub 面: 1,242/天 ≈ 33.5k/月 → **刚好填满** (committed_ok)。
→ 即"30,000/月"约等于 12-15 个 SaaS 量级 sub 的月产出; 超大面才会触及超额计费。
starter 5,000/月 ≈ 需 250/天 → 小面(dog 级)刚好、SaaS 级会迅速超额 → 升级动机明确。
