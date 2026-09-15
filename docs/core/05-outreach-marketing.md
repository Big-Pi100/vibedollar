> 本文由文档整理而来，覆盖到 2026-09-15。已归档的旧文档见 `docs/archive/`。
> 现行营销设计在 `docs/marketing/`（16 份）；8 月战略规划已归档（见 §8 的状态说明）。标注：【实测】=读过码/查过库。

# 05 · 营销与触达

## 1. ★ 先分清：两个 "outreach" 完全不是一回事

| | **产品侧 outreach**（回帖建议） | **营销侧 outreach**（我们主动找客户） |
|---|---|---|
| 是什么 | 客户拿到线索后，**该不该去这个 sub 回帖、怎么回** | **我们**去联系潜在产品主 / 做内容获客 |
| 入口 | MCP 工具 `vibe_outreach_advice` | 内部系统（`docs/marketing/` + 营销库） |
| 分层 | **L3** 纯函数草稿自检 / **L4** `api_keys.reddit_*` | 邮件轨道 / SEO 轨道 / 热度轨道 |
| 文档 | `docs/core/03` + `docs/outreach-rules-wiring-20260915.md` | **本文 §3 起** |

⚠️ **搜索/沟通时说"outreach"必须先约定是哪一个** —— 两者的人和代码完全不重叠。

## 2. 营销红线（硬约束，不可协商）

1. **不直连主库写**（营销红线①）：三类 LLM 消费方（用户 Web 工作台 / 外部 agent / 内部营销自动化）
   **全部经由公网 `vibe_*` MCP API** 操作数据底座。
2. **发送配额 ≤ 5 封/周**：由 `mkt_check.py` 第 8 项盯（本周 `sent@@ vs 上限 5）。
   ⚠️ **不要为了提高触达量去调这个数**。
3. **humanizer 双审查**：对外文案不得有"AI 味"，须过审查才能发。
4. **不对外暴露基础设施**：IP / 端口号 / tunnel / 托管节点 / 服务状态行 / 内部日志格式
   （`docs/public-copy-redline-checklist.md`）。
5. **旧价目不得出现在对外文案**："Starter $39"、"800 条/月"、"$0.05 每条"、
   "按相关线索付费 / pay-per-outcome" 等**一律禁用**（现价 `$19/5,000` 与 `$79/30,000`，见 `docs/core/03`）。
6. **不显示技术来源**：界面不暴露"LLM / 正则"，只说"有规则 / 无规则 / **未知**"；
   **"无数据" 必须显示"未知"，绝不能显示"无限制"**。

## 3. 营销系统构成

**独立营销库**（**不在主库主链路上**，别和 `post_store`/`comment_store` 混着做容量规划）：
`emails` `outreach_log` `outreach_queue` `bounce_suppress` `stop_contact`
`inbound_mail` `articles` `crawl_daily` `metrics` `industries`
`industry_keywords` `product_industries` `pipeline_leads` `startup_pipeline`
`materials` `objection_kb` `decisions` `distributions` `social_accounts`
`creation_params` `email_verifications`（完整清单见 `docs/core/02` §2）。

**三条轨道**（`track_type`，订阅即定轨；执行直接读这个字段，不再人工分流）：

| 轨道 | 干什么 | 节奏红线 |
|---|---|---|
| `outreach` | 给产品主发"敲门砖"邮件 | **≤5/周** |
| `seo` | 写需求文 / 对比文 | 每周 1–2 篇 |
| `hot_content` | 热度二次创作（源自 `sub 278` 热度源） | — |

**关键脚本**：`marketing_flow`（主流程）· `marketing_db` · `content_planner` /
`content_publisher`（内容）· `email_drafter` / `mail_sender` / `followup_sender`（发信）·
`fetch_inbound`（收信/退信）· `competitor_pricing_check` · `lead_judge_sync` ·
`expand_sub_pool` / `sub_operator` / `casebase_launcher`（素材与订阅）· `site_kw_optimizer`（官网词表）。

## 4. 营销巡检 `mkt_check.py`（18 项）

- 位置 `scripts/ops/mkt_check.py`，业务机 cron **每小时 :15**；
- 与 `ops_check.py` **并行不重叠**：一个管主程序，一个管营销 —— **别把项往错的文件塞**。

关键项（实测枚举）：① `ops_server` 存活 ② `fetch_inbound` 心跳（10min 内有写入）
③ C1 flow 今日已跑 ④ `sub_operator` 今日已跑 ⑤ builder 本周已跑 ⑥ 24h 发送失败
⑦ 审批积压（draft/needs_human 停留 >1 天）⑧ **营销配额（本周 sent vs 5）** ⑨ 订阅池健康
⑩ 知识库增量 ⑪ 案例库规模 ⑫ 订阅来源统计 + hot 轨道 ⑬ **sent 堆积**（已领未评分 = 全链断裂证据）
⑭ 全链数据节点计数 ⑮ pricing 决策消费 ⑯ 判真同步心跳 ⑰ 退信统计 ⑱ 池补给守护心跳。

**两个易踩的判据**（都写在注释里，血泪）：
- ③④ 都做 **06:00 前豁免**，否则 00 点巡检必误报；
- `sub_operator` 输出**无日期前缀** → grep 日期永远 0 → 改用 **mtime** 判断"今日跑过"；
- ⑬ **只计 `active` 订阅**（`cancelled` 的 sent 残留不是断裂证据，曾污染告警）。

## 5. 获客面：内容站（GEO）

- `vibedollar.net` 是**获客面，不是付费产品**（付费产品是 MCP API）。
- 站点由 `pipeline/geo_site_generator.py` 生成到 `site/`；含 `llms.txt`（手工维护）
  与案例库列表页（`GEO_SITE_CASE_LIBRARY=0` 可关）。
- 词表驱动优化：`sub 278` 的词表（用户真实表达的需求词，`hit_count` 排序）→ **半自动**：
  LLM 生成建议 → **人工确认** → 应用到 `site/`。**明确不做全自动改官网**（生产资产 + AI 味 + 内容抖动）。
- ⚠️ **跑生成器会让 `site/` "假脏"**（`git status` 报 M，但 `git diff --exit-code` 为 0）—— 见 `docs/core/06`。

## 6. 外部渠道

- **邮件**：QQ SMTP；退信与退订有闭环（`bounce_suppress` / `stop_contact`）。
- **Reddit 渠道 POC**：`docs/archive/202608/p0b-reddit-channel-poc-20260830.md`（2026-08-30）。
- **冷门清单扩展**：由"手动逐站找邮箱"改为 **EmailEnrich 批量探测**（whatlaunched 45 站 → 30 命中，67%），
  → 有邮箱才进冷门轨。

## 7. 现状实测（2026-09-15）

- `sent@@ **218 条 = agent 210 / web 8**；其中多为**我们自己的账号**（`vibedollar_mkt_04` /
  `vibedollar_mkt_05` / `vibedollar_comp_01`）→ **真实外部客户触达量还很小**，
  看"已发送"数字时**先扣掉自家账号**。

## 8. ⚠️ 旧营销规划的状态（别直接照做）

8 月的 `marketing-plan-20260823` + `marketing-plan-review-after-data-base-20260829`
**战略 / 渠道 / 红线仍然有效**（§2 就是它们），但**素材侧前提已变**：

1. **产品已转向 MCP API 计费**（08 月还是 web 工具语境），对外文案口径以 `docs/core/03` 为准。
2. 该 review 自己已推翻一条关键做法：**"按 `vibe_leads` 返回的 `score` 选样板文素材"是错的** ——
   营销订阅大量**交还模式**下，返回的 `score` = **赞数（热度）**，**不是相关度**；
   必须走 **agent LLM 判真相关度（title+body）≥ 90** 才能选材
   （实证：`sub 278` 首轮 20 条全 `rejected`）。
3. §5 的"官网关键词半自动优化"仍是有效方向；"全自动改官网"仍是**明确不做**。
