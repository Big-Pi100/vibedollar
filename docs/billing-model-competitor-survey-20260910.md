# 计费模型竞品调查 + 建议 (2026-09-10)

> 触发: owner 判断"把判定层放到 agent 端后, 服务端对'相关线索计费'没有验证手段",
> 提出改为**按订阅的 sub / 关键词池规模计费** (starter 20 词/10 sub, pro 50 词/20 sub),
> 要求先做竞品调查。
> 关联: docs/marketing/competitor-analysis-vibedollar-20260830.md ·
> docs/delivery-assessment-design-20260910.md · docs/delivery-assessment-implementation-20260910.md

## 1. 当前我们自己的计费 (代码核实)

| 项 | 事实 | 位置 |
|---|---|---|
| 配额单位 | `TIER_LIMITS[*].delivered_scope`: free `demo` · starter `800/mo` · pro `3000/mo` —— 挂在 **delivered** (客户端自报 relevant) | `mcp_server.py` L87-91 |
| 超额 | 配额用尽 → 钱包扣 `$0.05/条` | L93 / L1219-1251 |
| 领取候选 | **免费** (正文全文可见, `cost_usd=0`) | `vibe_leads` |
| 判定者 | **客户自己的 agent/LLM**; 服务端零 LLM, 只记 `scoring_feedback` | `vibe_submit_score` |
| 现有硬上限 | `_SUB_LIST_MAX = 100` (单订阅清单, **非按档位**); **关键词无上限** | L2468 |

→ owner 判断成立: 计费单位是"客户端自报的相关", 服务端无法验证; 且客户可"全标 irrelevant"
免费拿到全部候选正文 (领取不收费)。**价格挂在不可验证、且与我方成本无关的量上。**

另: 对外文档口径不一致 —— `docs/mcp-service-guide.md` 仍是 v1.5 的 `$0.05/条线索`
与 "Starter $39/500 线索", 而代码是 800/mo。需一并对齐。

## 2. 竞品调查 (2026 定价, 官网/第三方)

| 竞品 | 计量单位 | 入门档 | 中档 | 高档 | 说明 |
|---|---|---|---|---|---|
| **Prowlo** (MCP 原生, 最像我们) | **watchers (=渠道/sub) + keywords** | **$19/mo = 25 watchers + 20 keywords** | Scale $79/mo | Team $299+ | watcher = 一个渠道(子版/用户/HN/Mastodon/RSS/X), 每小时检查; keyword monitor 全 Reddit ~每日; 14 天试用(3 词) |
| **Syften** | community filters (=子版规则) + web filters + 每日结果数 | **$29.95 = 3 filters** + 1 web filter + 5 结果/天 | **$49.95 = 20 filters** + 200 结果/天 + Slack/AI/API | **$119.95 = 100 filters** + 500/天 + webhooks/MCP | X/YouTube 另收费 |
| **Brand24** | keywords + mentions | **$249/mo = 3 keywords** | 更高档按 mentions | $599+ | 通用监听, Reddit 仅一源 |
| **Mentionkit** | mentions/工作流 | $30/mo | $60 | $150 (Agency) | 多平台监听+回复工作流 |
| **KWatch** | keywords | $19/mo | — | — | Reddit+FB |
| **GummySearch** (已关停 2025-11) | keywords + communities | $49/mo | $99 | $249 | **死于 Reddit API 成本 + 订阅制不可持续** |
| **reddapi.dev** (概念最近) | leads (供应商评分) | Free | $19.9 / $49 | $99 | 语义向量 lead + MCP |
| **RedLeads** | leads | $29/39/mo | — | +$199 买断 | 供应商 AI 评分 |
| **Linkeddit** | 平台档位 | Pro $49 | Compete $99 | — | MRR 仅 $1K, 在售 |
| **Apify** (scraper 类) | **按量**: $20/1,000 leads + $60/1,000 searches | — | — | — | 按量范式代表 (Prowlo 明确以此做对比营销) |

**市场结论**:
1. **主流 = 扁平订阅 + 按 monitors/filters(≈子版) + keywords 计量 + 每日结果上限** —— 正是
   owner 提的口径; Prowlo 的营销话术也强调"flat price, predictable"对抗 Apify/BrightData 的按量计费。
2. 按量计费(Apify/Reddit 官方 API)主要在**数据管道**玩家; 我们这种"洞察/线索"定位普遍用订阅+池规模。
3. **按"相关线索"计费在整个赛道只有我们** —— 且 GummySearch 的死亡说明: 订阅价一旦与
   实际数据成本脱钩, 规模上去就崩。我们的"按相关"更糟: 它连**验证**都没有。
4. 价格带参考: 入门 $19-30 (Prowlo/Mentionkit/KWatch) / $29.95-49.95 (Syften) /
   $49 (GummySearch 旧档) ; 中档 $49-99 ; 高档 $119-299。

## 3. 建议方案 (采纳 owner 口径 + 校准)

| 档位 | subs | words | 建议价 | 对标 |
|---|---|---|---|---|
| free / demo | **2** | **5** | $0 (试用) | Prowlo 试用 3 kw |
| **starter** | **10** | **20** | **$39/mo** (维持现价) | Prowlo $19(25 watchers/20kw) · Syften $29.95(3 filters) |
| **pro** | **20** | **50** | **$79/mo** (维持现价) | Syften $49.95(20 filters) · Prowlo Scale $79 · Brand24 $249(3kw) |
| 超额 | 加购包 或 升级 | 加购包 或 升级 | 待定 (见 §5 决策) | Syften 的 add-on 模式 |

**理由**:
- **与成本同向**: 我们的 COGS(ArcticShift 拉取 / 存储 / 匹配) 随 **sub 面**增长 —— 今日实测:
  12 个 SaaS sub = 74,600 帖/7d; 18 个 dog sub = 2,969 帖/7d; 同档不同 sub 可差 100×。
  关键词几乎不花成本(本地 FTS) → **sub 是主计量, words 是 UX 上限**。
- **客户可理解、可预测**: 客户能自己数 sub 和词, 不需要理解"什么叫相关"。
- **保住差异化**: 我们卖的仍是"**已经匹配过的需求线索**"(不是原始搜索次数), 且附带
  刚刚上线的 **交付评估**(承诺 vs 现实投影) 作为质量口径 —— 比竞品的"给你 mentions"更强。
- **价格不动**($39/$79): 只换计量单位 → 老客户无需改价, 迁移摩擦最小。

**需要补一个公平使用(Fair Use)护栏**: 因为 sub 的量级差异极大(20 万人的版 vs 19 帖/周的版),
建议在条款/接口层加**每日拉取上限**(如 pro ≤ 15 万帖/日入库)或对超大版做"权重=2"标注。
否则 20 个超大版可以把成本打穿(这也正是 GummySearch 的死因)。

## 4. 实现清单 (若采纳)

1. `TIER_LIMITS` 增加 `subs_max` / `kw_max`; `delivered_scope` 退为 **SLA 展示口径**(不再计费)。
2. **强制点**: `vibe_sub_list_update` 的 `_SUB_LIST_MAX`(现 100) → 按档位取
   `TIER_LIMITS[tier]["subs_max"]`; 关键词新增路径加 `kw_max` 校验(当前无上限)。
3. `vibe_submit_score`: 去掉配额消耗/钱包扣费(评分变为纯反馈信号, 仍写 `scoring_feedback`)。
4. `vibe_balance`: 返回 `subs_used/subs_max`、`kw_used/kw_max`(替代 delivered 配额位)。
5. **交付评估口径重定义**: `commitment_remaining` 现在锚的是 quota; 新模型下应改为
   "池规模对应的**可交付预期**"(用 assessment 的 `projected_month` 直接呈现, 不再与 quota 比)。
6. 对外文档对齐: `docs/mcp-service-guide.md`(现为 v1.5 `$0.05/条`, 且 Starter 500 vs 代码 800 不一致)、
   定价页 `site/pricing.html`、`llms.txt`、`SKILL`(客户 agent 如何理解新计量 + assessment 块)。
7. 迁移: 现有订阅 #367(5 subs/24 words) · #371(12 subs/24 words) 均在新档内 → 无痛;
   已购钱包余额/历史配额的处理需产品口径(见 §5)。

## 5. 待 owner 决策

1. **超额怎么办**: (a) 只允许升级档位; (b) 加购包(+N subs/+M words 固定价);
   (c) 钱包按量兜底(保留 `$0.05` 逻辑但改为按"领取条数")?
2. **fair use 上限**: 是否加"每日拉取条目上限"条款/字段? 阈值多少(建议 pro 15 万/日)?
3. **是否保留"相关线索"作为可选溢价**(混合模式): 例如基础按池计费 + "高相关包"溢价?
   我倾向不做(重回不可验证), 但可作为 plus 卖点写进 SLA 而非计费。
4. **老客户/已购余额**处理口径(是否需要公告期/折算)。
5. **价格是否微调**: 维持 $39/$79, 还是借这次调整为 $29/$79 (对标 Prowlo/Mentionkit 的低价入口)?
