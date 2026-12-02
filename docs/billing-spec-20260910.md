# 计费条款 (定稿 v1, 2026-09-10)

> owner 定稿 (2026-09-10): 账号合计 · **按候选领取条目计费** · 取消 sub/关键词额度(不作计费项)
> · 入门 $19 · pro $79 · 超出单价 $5/千条(starter) / $3.5/千条(pro) · 每日交付硬上限
> starter 1,000 / pro 3,000 条(超出顺延次日, 不丢货)。
> 前置调研: docs/billing-model-competitor-survey-20260910.md ·
> docs/billing-model-deep-dive-20260910.md · docs/billing-spec-draft-20260910.md

## 1. 计费单位 (唯一定义)

**计费单位 = 账号当月"首次领取"的候选条目数** (帖子 + 评论各计 1 条)。
- 服务端在 `vibe_leads` 交付时记账 (`usage_log`), **可核验、不可自报** —— 彻底解决
  "按相关线索计费无法验证"的问题 (客户可全标 irrelevant 的时代结束)。
- **首次领取**才计; 同一条目**重复查看 / 评分回传 / 导出 / 恢复**均**不计费**。
- 领取后未评分不额外收费; 评分仍作为优化反馈信号 (不计费、必填逻辑不变)。

## 2. 档位与价格

| 档位 | 月费 | 含额度 | 折算单价 | 超出单价 | 每日交付硬上限 | 备注 |
|---|---:|---:|---:|---:|---:|---|
| free / demo | $0 | **1,000 条/月** | — | — | **1,000 条/日** | 体验档: 额度可**当天用尽** → 尽早产生升级动力; 但 1,000 条候选 ≈ 200-350 条相关 (实测相关率 17-35%) → 保证 free 有**有效产出**, 不是空体验 |
| **starter** | **$19** | **5,000 条/月** | $3.80/千条 | **$5 / 千条** | **1,000 条/日** | 入门 |
| **pro** | **$79** | **30,000 条/月** | $2.63/千条 | **$3.5 / 千条** | **3,000 条/日** | 主力 |

**定价排序规则 (必须满足, 防倒挂)**: `超出单价 > 含额度折算单价`。
- 含额度 = 打包折扣 (客户买的是"更便宜的单价 + 更低的最小支出");
  超出 = 溢价 (2026-09-10 owner 定稿: starter $5/千条 · pro $3.5/千条)。
- 反例 (已否决): 5,000 条含额度折算 $3.80/千条 却把超出定为 $2/千条 → 客户会故意
  买小档走超额, 档位升级失去意义。
- **升级激励验证**: starter 客户当月领 60,000 条 → $19 + 55×$5 = **$294**;
  换 pro (含 30,000) → $79 + 30×$3.5 = **$184** → 应当升级 ✓。
- 单位成本对照: 我方 **$0.02-0.06/千条**; 竞品 mentions 单价 $5.99-13/千条
  (Brand24 / Octolens) → 即使超出价 $5/$3.5 每千条, 仍比竞品便宜, 毛利 >90%。
- 超出部分从**钱包**按上表单价扣; 钱包余额不足 → **停止交付并提示充值**, 不欠账、不断供
  (未交付条目顺延次日, 永久保留)。
- 额度与用量按**自然月**重置 (每月 1 日 00:00 +08)。

## 3. sub / 关键词 (明确: 不计费、不设额度)

- **不计量、不收费、不设档位额度**: 客户自行配置面 (sub 清单) 与词表; 面大小不影响价格。
- **技术上限仍然存在 (系统约束, 非计费)**: 单订阅清单 ≤100 sub (`_SUB_LIST_MAX`);
  参与匹配的词表上限 帖 top-30 / 评论 top-15 (按写入顺序)。
- **成本护栏 (必要)**: 因面大小不计费, 需以**公平使用**约束入库量 (见 §4) —— 否则
  "配 100 个超大版、只领 100 条"的账号会让我们亏 (单 sub 月成本 $0.2-0.7)。

## 4. 公平使用: 入库上限 (条款级, 不计费, 客户基本无感)

### 4.0 为什么需要它 —— 与"领取额度"的区别 (2026-09-10 owner 问, 记录口径)

| | **入库 (ingest)** | **领取 (claim)** |
|---|---|---|
| 动作方 | **我方后台**: 拉帖子/评论进库 + 跑匹配 | **客户**: 从池里领走候选 |
| 客户可见 | 否 (后台工作) | 是 (`vibe_leads` 返回正文) |
| 计费 | **不计费** | **计费单位** (本条款 §1) |
| 成本归属 | **我方** (拉取时间 + 存储 + 匹配算力) | ≈0 |
| 类比 | 备货 | 提货 |

**风险**: 客户可"提货少、要货多" —— 配 100 个超大版却只领 100 条: 我方月成本 $20-70,
只收 $19。入库上限即为此设 (面不计费后的**唯一**成本护栏)。

| 档位 | 每日入库上限 (拉取+匹配工作量) | 触顶行为 |
|---|---:|---|
| free | **5,000 条/日** (建议; 待确认) | 超出部分**顺延次日**拉取 (变慢, 不断供) |
| starter | 25,000 条/日 | 同上 |
| pro | 50,000 条/日 | 同上 |

依据: 我方最大实测面 (12 sub SaaS) ≈ 11,500 条/日 → 上限 ≈ 典型值的 4×;
目的仅防"超大版堆叠"滥用 (GummySearch 死于订阅价与数据成本脱钩)。

## 5. 触顶/异常行为 (明确)

| 情形 | 行为 |
|---|---|
| 当日领取达上限 | 后续领取请求返回"今日额度已满, 剩余条目已保留, 明日 00:00 继续"; 不丢货 |
| 月含额度用尽, 钱包有余额 | 按单价扣费, 正常交付 |
| 月含额度用尽, 钱包无余额 | 停止交付 + 提示充值; 条目保留 |
| 降级档位 | 到期生效; 超出新档位的**未领取条目**保留 30 天 |
| 取消订阅 | 已交付条目保留可导出 (现有承诺不变) |

## 6. 与旧模型的变化 (退役项)

| 旧 (v2.1-v2.2 初) | 新 (定稿) |
|---|---|
| 配额挂 `delivered` (客户自报 relevant) | 配额挂**领取条目** (服务端记账) |
| `TIER_LIMITS.delivered_scope` = 800/3000 per mo | `claimed_quota` = 5,000 / 30,000; 超出单价 $5/$3.5 千条 |
| `vibe_submit_score` verdict=relevant 才计费 | `vibe_submit_score` **不计费** (纯反馈) |
| 超额 $0.05/条 (relevant) | 超额 $5 / $3.5 每千条 (claimed) |
| 无交付节流 | 每日硬上限 1,000 / 3,000 条 + 顺延 |

## 7. 实现清单 (待开发批次)

| # | 项 | 位置 | 改动 |
|---|---|---|---|
| 1 | 档位字段 | `mcp_server.TIER_LIMITS` | 增 `claimed_quota`(月含额度) / `over_price_per_1k` / `daily_delivery_cap` / `daily_ingest_cap`; `delivered_scope` 退役为 SLA 展示 |
| 2 | **计费点** | `vibe_leads` | 账号级当月领取计数 (`usage_log` 记 `leads_claimed`, 单价计费); 先扣含额度, 后扣钱包; 余额不足 → 停止交付 + 提示 |
| 3 | 去计费 | `vibe_submit_score` | 移除 relevant 扣配额/钱包逻辑; 保留 `scoring_feedback` 与 delivered 统计(展示用) |
| 4 | 每日节流 | `vibe_leads` | 当日领取数 vs `daily_delivery_cap` → 超限返回"明日继续"(不丢货) |
| 5 | 公平使用 | 拉取调度 | 账号当日入库量 vs `daily_ingest_cap` → 超出顺延 |
| 6 | 余额视图 | `vibe_balance` | 返回 `claimed_this_month / claimed_quota / over_price_per_1k / daily_cap / daily_used / wallet` |
| 7 | 交付评估 | `pipeline/assessment.py` | `commitment` 不再锚 quota: 改为"当前面 + 节流"下的可交付预期 (与额度并列展示) |
| 8 | 对外文档 | `mcp-service-guide.md`(v1.5 `$0.05/条` 漂移 + Starter 500 vs 代码 800 均需重写) · `site/pricing.html` · `llms.txt` · `SKILL` | 全量对齐本条款 |

## 附: 人民币（微信）定价 = 定档（2026-09-10 晚 owner 定调）

美元价（本 spec §档位表）与**微信人民币价解耦**：**Starter ¥99 / Pro ¥399**，不再按汇率换算
（此前 ¥136.8/¥568.8 = USD × 7.2）。**微信充值同样是 ¥1=¥1**（不再折成美元额度），
因此 `CNY_PER_USD`（7.2）在钱包/档位两条路径上**都已不再参与计价**，仅作为历史换算常量保留。
源码：`payment/config.py::TIER_PRICES_CNY_CENTS` + `price_cny()`；
未定档 tier 直接报错（不静默换算）。

## 附: 钱包分币种（2026-09-10 晚 owner 定调, 见 docs/wallet-split-design-20260910.md）

- **两个钱包**：`api_keys.credit_usd`（Creem 充值 $1=$1）/ `api_keys.credit_cny`（微信充值 ¥1=¥1，不折汇率）。
- **结算币种** `api_keys.billing_currency`（'usd' | 'cny' | ''=自动）：用户可用
  `vibe_set_currency(currency)` 自选；自动规则 = 单边有钱取该币种 → 最近订阅渠道(wechat→cny/creem→usd) → usd。
- **超量单价按币种**：USD `$5 / $3.5` 每千条 · CNY **`¥25 / ¥18`** 每千条（starter / pro）。
  超量从**结算币种对应的钱包**扣；该钱包不足 → 停止交付（条目不丢）。
- **流水**：`credit_logs.currency` + `amount_cny`（跨币种分列, 对账/退款不被汇率绑架）。
- **人民币档位/超量都不随汇率浮动** —— 汇率只影响 Creem/微信充值入账口径之外的历史说明。
| 9 | 迁移 | 现有账号 | #367/#371 等按新档; 老 `delivered_scope` 语义停用; 公告 + 30 天缓冲 |
| 10 | 孤儿池清理 | `sub_monitor` | `Wet_Shavers` (paused/0 语料/无订阅引用) 删除 — owner 已批准并批 |
| 11 | 日志补齐 | `mcp_server._v3_immediate` | 订阅触发运行补写 `run_log` (现只 print → 大波在轮次日志显示 `pooled=0`, 曾误导判断) — owner 已批准并批 |

## 8. 待确认 (1 项)

**公平使用入库上限**: starter 25,000 / pro 50,000 条/日 (建议值) —— 是否按此定稿?
(它是"面不计费"之后唯一的成本护栏; 若你认为可更宽/更严, 给个值即可)

## 8.1 定价原则 (owner 2026-09-10 定调, 记录备查)

- **不按"用量诱导"调整套餐含额度**: 客户订阅多少 sub / 关键词完全是**他自己的需求**;
  即便 free 档够用, 也**不干涉**、不设计"用不完也让你买"的机制。
- 因此 pro 含额度 (30,000/月) **维持不改** —— 即使实测显示窄垂直客户通常用不完
  (`gap_reason=supply_ceiling`), 也不借机下调额度换超额收入。
- 超额定价存在的意义 = 覆盖**真实超出**的边界成本与分层, 不是收入主引擎。

## 9. 执行记录 (2026-09-10)

| 项 | 状态 |
|---|---|
| **10. `Wet_Shavers` 孤儿池清理** | ✅ **已执行**: 备份 `bak_20260910_wet_shavers`(1) + `bak_20260910_wet_shavers_pullstate`(1) → 删除 sub_monitor/sub_pull_state 各 1 行; 事前核对: 0 订阅引用 / 0 语料。清理后池: active 232 · paused 1 · retired 1218 |
| **11. 订阅触发运行补写 `run_log`** | ✅ **代码就绪** (`mcp_server._v3_immediate`: 成功/失败均补写 `pipeline_sub`, 格式含 `trigger=subscribe`), 本机 `py_compile` exit=0; **随计费批次一起部署** |

## 10. 账户页文案核对 (owner 2026-09-12 问「这内容对吗」)

**被核账号**：`vibedollar_cfbd87…`（`redacted@foxmail.com`，`account_kind=test`）——
owner 给出的截图账号。逐项对着 `billing.TIER_LIMITS` 与**线上库实测**核：

| 账户页显示 | 实测/口径 | 判定 |
|---|---|---|
| Tier `free` | `api_keys.tier='free'` | ✅ |
| USD wallet `$0.00` / CNY wallet `¥0.00` | `credit_usd=0.0 / credit_cny=0.0` | ✅ |
| Status `active` | `status='active'` | ✅ |
| Monthly claim allowance `9` | `usage_log` 本月 `vibe_leads` Σ`leads_used` = **9** | ✅ |
| Monthly claim allowance limit `1000` | `TIER_LIMITS.free.claimed_quota=1000`（spec 免费档 1,000/月） | ✅ |
| Daily delivery cap `0` | 今日 Σ`leads_used` = 0 | ✅ |
| Daily delivery cap `1000` | `TIER_LIMITS.free.daily_delivery_cap=1000`（spec/定价页/条款一致） | ✅ |
| Beyond the limit `no overage` | `over_price('free')=0.0`（billing.py「free 无超出 → 用尽即停」） | ✅ |
| `Currently: USD (default)` | `_settlement_currency` 复算：无 `billing_currency`、双钱包为 0、无订阅 → `usd/default` | ✅ |
| "A lead is billed when you first claim it; scoring, re-reading and exporting are free" | spec §1「重复查看/评分/导出均不计费」 | ✅ |

> 注：免费档 **日上限 = 月额度 = 1,000** 是**有意**的（spec 免费档备注：「额度可当天用尽 → 尽早产生升级动力」），
> 不是配置错误。

### 10.1 发现并修复的两处**不实文案**（2026-09-12）

| # | 原文 | 问题 | 改为 |
|---|---|---|---|
| 1 | 「Leads beyond your monthly allowance are charged from the wallet of your settlement currency: **$0 / 1,000** (USD wallet) or **¥0 / 1,000** (CNY wallet).」 | 无条件把 `over_price=0` 当**单价**印出来：与紧邻表格的 `no overage` **自相矛盾**，且暗示"超出额度还能 0 元继续领" | 按档位分支：有超量单价 → 印真实单价；无 → 明说"额度用尽即暂停至次月、不产生费用"，并列出付费档真实单价（Starter $5 / Pro $3.50；¥25 / ¥18 每千条）。同时给 `Charge overage in` 加注：免费档该设置**仅在付费档生效** |
| 2 | 升级提示「Upgrade to unlock more leads, **full detail views**, and higher rate limits.」 | `full detail views` 属**不实付费承诺**：spec §1 与 pricing 页均写"重复查看/评分/导出**永远免费**"，且代码里**没有任何按档位限制明细查看**的逻辑（按档位变化的只有额度/限流/`max_results`） | 「Upgrade for a bigger monthly allowance (5,000 on Starter, 30,000 on Pro) and higher rate limits. Scoring, re-reading and exporting stay free on every tier.」 |

> 顺带核过 `account.html` 的 pay 面板定价文案（Free/Starter/Pro 卡 + 钱包充值段）：
> `$5 / $3.50`、`¥25 / ¥18`、`$19 / $79`、`1,000/5,000/30,000` **全部与 `TIER_LIMITS` 一致** ✅。

> 另评估过"把 R10（写死文案检查）扩展到 site 全站"：实测 `site/*.html` 有 **173 处**
> "像句子但无 `data-i18n`"的英文文本（含标题/JSON-LD/版权行），要维护巨大白名单 →
> **不固化该断言**（有证据才决定不做）；但 **account 页**因为已全量本地化，
> 这条断言（R11）在该页**零误报**，故已固化。

### 10.2 同页 i18n 缺口（owner 2026-09-12 定调「做」→ **已修**）

账户页原为**三层不一致**：① 顶部导航/hero/注册/验证表单有 `data-i18n`（可切换）；
② **recover / account / pay / cancel 面板整块硬编码英文**；③ `account.js` 渲染的钱包/额度块
与全部提示消息也是硬编码英文（同文件其他动态文案却走 `VibeLang.t()`）。
→ 中文界面下这几块仍是英文（与 app 页"中英混杂"同类）。

**改法**（机械替换脚本 `_tools/apply_account_i18n.py`，精确锚点 + 计数断言，共 **103 处**）：

| 面 | 改动 |
|---|---|
| `site/account.html` | 46 处：recover/account/pay 面板 + 套餐卡 + 充值块 + 支付动作 + 充值输入框占位符，全部加 `data-i18n` / `data-i18n-ph` |
| `site/js/account.js` | 57 处：41 条提示/文案字面量 → `VibeLang.t('ac.*')`；钱包/额度块（档位/双钱包/状态/结算币种段/超额说明/额度表）整体改走 `VibeLang.t` |
| `site/js/i18n-account.js` | 新增 **~100 键**（zh + en 齐），值一律用**真字符**（不写 HTML 实体） |
| `site/js/lang.js` | 顺带修**全站隐性 bug**：字典值里写过 HTML 实体（全站 21 处 `&middot;`/`&rsquo;`…），而这里用 `textContent` 赋值 → 实体不被解析、会**字面显示**成 `&middot;`。已加实体解码兜底（`dec()`），两种写法都能正确显示 |

**保留不翻的**：`'already registered'` / `'already claimed'` —— 这两个是 `indexOf()` 匹配
**服务端英文错误文本**的**逻辑串**，翻译会直接断分支；已在检查器里断言其出现次数
（`indexOf('already registered')` ≥2、`indexOf('already claimed')` ≥1）。

**防回退断言**（`scripts/check_ui_conventions.py`，随 prepush/CI 跑）：

- **R11** `account.html` 里 ≥3 词的英文文本节点必须 `data-i18n`（白名单：页面标题/品牌/演示内容/版权/`<code>` 里的 API 名）；
- **R12** `account.html` + `account.js` 用到的每个键必须在 `i18n-account.js` 里有 **zh 与 en**；
- **R13** 上述两个逻辑匹配串的**用法计数**不得减少。

**反证**（`_tools/falsify_r11_r13.py`，注入→跑检查→还原，一条命令内完成）：

```
注入 R11 → FAIL: R11 account.html 未 i18n 的英文文案: line 126 "Your account overview"
注入 R12 → FAIL: R12 account 字典缺键或缺 zh/en: ac.copyFailXX
注入 R13 → FAIL: R13 逻辑匹配串缺失/被误翻: indexOf('already registered') 出现 1 次 (应 ≥2)
还原后  → R1–R13 全通过
```

> R13 首版**被反证抓到漏洞**：原断言只查字符串 `"'already registered'"` 是否存在，
> 而它出现 2 次（两个分支）→ 只"翻译"其中一处仍能骗过检查。已改为按**用法计数**断言。
> （另：反证的"是否被点名"首版按裸 tag 匹配，误匹配了成功文案里的 "R13" 造成假通过，
> 已改为只匹配 `FAIL:` 行。）
