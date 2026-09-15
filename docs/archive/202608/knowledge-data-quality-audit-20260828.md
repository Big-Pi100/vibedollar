# vibedollar 案例知识库数据质量深度审计（2026-08-28）

> 用户指出盲区：未审计**数据结构/完整性/可达性/转录源/清单数据源/质量把控**
> 方法：3 路并行只读审计（完整性 / 可达性+转录源 / 清单来源）+ 双轨数据源验证 + 插件化架构设计
> 结论：**案例库 90% 空壳（Starter Story 已改版 AI 汇编，六区块可补但无 url/访谈）；冷门清单 100% 人工手抄零溯源；双轨数据源分离（热门=案例库 67% 达标 / 冷门=whatlaunched/PH/IH 需插件化采集）；旧结构/脚本/数据需清理（§六）**

---

## 一、数据完整性审计（全量 483 案例，Python YAML 解析，0 失败）

### 1.1 嵌套字段缺失率总表

| 字段 | 缺失率 | 空值形态 | 等级 |
|---|---|---|---|
| business.revenue_mrr | **0.2%**（仅 1 个 0）| int 实值，median $100K | ✅ 完整 |
| methodology.core_insight | 7.0% | 32 空 + 2 占位 | ✅ 完整 |
| build.team_size | 2.9% | 14 空 | ✅ 完整 |
| founder.name | 9.9% | 36 文本占位（"Unknown (solo founder)"）| ✅ 完整 |
| build.tools | 36.0% | 159 空列表 | ⚠️ 稀疏 |
| business.timeline | 45.1% | 90 空 + 128 占位 | ⚠️ 稀疏 |
| **founder.background** | **81.8%** | 394 空字符串 | ❌ 严重缺失 |
| **build.tech_stack** | **67.3%**（其中 51% 污染）| 310 空 + 15 占位 | ❌ 严重缺失 |
| **business.pricing** | **98.1%** | 仅 9 案例有键 | ❌ 严重缺失 |
| **business.paying_users** | **94.8%** | **458 个 0 占位** | ❌ 严重缺失 |
| **model.type / monetization** | **97.1%** | 469 空字符串 | ❌ 严重缺失 |
| **acquisition.primary** | 77.2% | 373 空列表 | ❌ 严重缺失 |
| **acquisition.cold_start / growth_loop** | **97.1%** | 469 空 | ❌ 严重缺失 |
| **methodology.pain_points** | 75.4% | 279 缺键 + 85 空列表 | ❌ 严重缺失 |
| **methodology.product_insight** | 69.2% | 279 缺键 + 54 空 | ❌ 严重缺失 |
| founder.prev_experience | **97.9%** | 472 空 | ❌ 严重缺失 |

**核心结论**：全库呈「模板空壳 + 少数核心字段有值」格局。**只有 revenue/core_insight/team_size/founder.name 完整**；叙事类字段（founder 背景/model/acquisition/methodology）**97% 是空字符串占位**（键存在但无内容）。

### 1.2 质量等级汇总
- ✅ 完整：revenue_mrr、core_insight、team_size、founder.name
- ⚠️ 稀疏：build.tools、timeline
- ❌ 严重缺失：founder 背景、tech_stack（且 51% 污染）、pricing、paying_users、model、acquisition、methodology

### 1.3 数据正确性问题（比缺失更严重）
| # | 问题 | 影响 |
|---|---|---|
| ① | **meerkats.yaml 仍承载 Plenty of Fish 数据**（tagline="Free online dating site"+Markus Frind+ASP.NET+2 weeks）——与 tegus 同款错位**未清理** | 数据正确性 |
| ② | **tagline 系统性截断**：93 个长度在 40/45/50/60/80/120/200 整数边界，28 个以半截词结尾（"marketing automation and ema"）| 字段质量，100+ 案例 |
| ③ | **build.tech_stack 51% 污染**：34 个只有 "Tech stack" 标题、35 个连续无空格、18 个 markdown、5 个转录垃圾（含 YouTube 时间戳）、4 个 listicle 模板 | 有效 tech_stack <80 个 |
| ④ | **index founder_name 与 yaml founder.name 27 处不一致**（butcherbox: index "Amar Ghose" vs yaml "Mike Salguero"）| 一致性 |
| ⑤ | story 152 个 **100% ai_generated**（147/147），零人工核实 | 可信度 |
| ⑥ | enrichment 2176 条 field：**76.3% unresolvable**（1660），141 案例全 unresolvable（enrichment 形同虚设）| 补全失败 |
| ⑦ | 14 个错位清理案例 methodology 内残留重复 acquisition 结构 | 结构脏 |

### 1.4 复核修正（vs 之前文档）
- **"revenue 100% 空"错误**：实际仅 0.2% 空（在 business 嵌套层）——之前文档判断方式有缺陷
- **tegus/nylas 错位已修复**（1389829/46e544e 提交验证）✅

---

## 二、数据可达性 + 转录源审计

### 2.1 url 可达性
- 存量非空 **48/483（9.9%）**；抽查 20 个：**16×200 有效、1×404**（snagapp.com 已下线）、3×超时（网络墙非失效）
- **存量 url 有效性 ≈94%**（非空的基本有效，问题是太稀缺）

### 2.2 sources / Starter Story 链接
- 475/483 案例 sources 含 starterstory.com 链接；抽查 20 条：**18×200、1×301、0×404 → 转录链接 95%+ 有效**

### 2.3 转录源清单（关键——用户问的"转录源"）
| 源 | 状态 | 字段能力 | 难度 |
|---|---|---|---|
| **Starter Story 官方** | ✅ sitemap 200（**516 slugs**）、无公开 API | title/desc/**官网 url（h1 旁 Open {domain} 链接——实测 10/10 可提取）**/revenue/founder/monetization/growth/tools | 低 |
| **Wayback Machine** | ⚠️ 本网络 TCP 不通不可测 | 改版前完整快照 | 中 |
| **data/starter_story_businesses.json** | ✅ 本地（现仅 13 条，非 428）| slug/title/revenue/built_with/growth/description | 0 |
| failory.com | ✅ 200 | founder 叙事 | 低 |
| levels.io | ✅ 200 | Pieter Levels 项目 | 低 |
| growjo.com | ✅ 200（偶发 403）| 年收入/员工 + Company Data API | 中 |
| Indie Hackers | ✅ 200，无 API | 产品页需 JS 渲染 | 中高 |

### 2.4 🔴 关键矛盾：转录源可用，但提取逻辑有缺陷
```
enrich 曾把 354 个 url 标为 unresolvable（"查无"）
BUT 实测 Starter Story 页面官网外链 10/10 可提取
→ enrich 的 url 提取逻辑有缺陷——把"可提取"误判为"不可解析"
→ 这是 url 91% 缺失的根本原因（不是源没有，是提取器不会拿）
```

### 2.5 转录缺口量化（483 案例）
- url 缺失 **435**（Starter Story 直接可补）
- description 缺失 **187**
- founder.background 缺失 **395**（failory/Starter Story 叙事可补）
- monetization 缺失 **469**
- **四项齐全仅 35/483（7.2%）**
- sitemap 516 slugs 还有 **44 个未入库新机会**

---

## 三、清单数据源审计（冷门/热门）

### 3.1 清单来源（三套互不相连的数据）
| 数据 | 来源 | 抓取方式 |
|---|---|---|
| 冷门/热门清单 | whatlaunched/PH/IH/Sidehunt **人工浏览手抄** | **无自动化、无快照、无 URL 留档** |
| 案例库 | Starter Story 抓取 + LLM 提取 | 半自动（batch_fetch + vibe_product_demo）|
| lead_pool 候选数 | 生产 PG ad-hoc 查询 | **无脚本可复现** |

### 3.2 关键事实
- **email_screen_cases.py TARGETS 实为 27 个**（非文档说的 26），仅 7/27 来自清单文档，20 个来自案例库——**两源混合，选中机制不可复现**
- **merge_case_to_sub 无 revenue 自动分轨**：--track 纯人工参数；mrr>=50K 阈值只出现在一次性扫描记录，**无脚本留存**
- **track_type 死字段实锤**：全库无写 'seo' 的代码路径，DB 无法表达"Postiz=seo 轨"
- **抽查 5 个冷门产品 MRR 全部无法验证**：SchedPilot（204 用户/$5-29 零快照）、TryPost（$10K 是"辞职目标"非已实现）、SocialCal（"9 平台"无来源）；Postiz 唯一有 Starter Story 支撑但**三个数字冲突**（110K/143K/145K）+ 创始人字段矛盾
- **21 个案例目标中 8 个 revenue_mrr=42000 挤在 33-42K 窄带**——LLM 低置信/桶估计特征，**被当作冷门(<50K)分轨依据** ⚠️

### 3.3 质量把控现状：清单层零把控
```
✅ 有防线: 订阅前域名预检 + 邮箱 BLOCK 黑名单 + 内容发布六-b 抽验
❌ 无防线: 清单生成（人工/无 citation/无快照/无复现脚本）
          MRR 无来源标注、分轨无代码、结果不落盘
```

---

## 四、Starter Story 新版实测（2026-08-28 补充——六区块结构化字段补全）

### 4.1 关键变化：Starter Story 已改版为 AI 汇编档案页

**实证（4 个 slug：3ak/accelevents/email-marketing/tegus，全部一致）**：
```
页面标注: "Researched profile. Starter Story's AI research system compiled
          this page from N public sources — the founder didn't write it."
→ 不再是创始人访谈, 是 AI 自动汇编档案
```

### 4.2 六区块可提取性（登录墙前可见区）

| 区块 | 可提取？ | 实际内容（accelevents 实证）| 质量 |
|---|---|---|---|
| **Overview** | ✅ | "Accelevents is an all-in-one event management platform that helps organizations run virtual, in-person, and hybrid events..." | 🟡 AI 汇编（非创始人原话）|
| **Revenue** | ✅ | **~$850K/mo**（"Triangulated from 4 public sources"）| ⚠️ AI 三角估算，非精确值 |
| **Monetization** | ✅ | "Recurring subscriptions" | ⚠️ 标签级（无定价细节）|
| **Growth** | ✅ | "Word of mouth / Direct sales / Outbound / +3 more" | ⚠️ 分类标签（无渠道细节）|
| **Founders** | ✅ | "Jonathan Kazarian"（名字）| ⚠️ 仅名字，无背景 |
| **Tools** | ✅ | "Searched — no tools named in public sources" | ❌ 常为空/缺失 |
| **官网 url** | ❌ | 3/3 slug 可见区均无 Open 链接（登录墙后）| ❌ 不可提取 |

### 4.3 对转录源方案的影响（修正 §2.4/4.1 旧结论）

| 旧结论（改版前）| 新版实测 | 修正 |
|---|---|---|
| "官网 url 10/10 可提取" | 可见区无 Open 链接 | ❌ **url 不可从新版页提取**（需登录或换源）|
| "Starter Story 可补 url+desc+founder" | 六区块可抓但**无 url、无访谈正文** | ⚠️ **只能补 overview/revenue/founder 名/growth/monetization 标签** |
| 转录缺口可补 url 435 | url 缺口**无法从 Starter Story 新版补** | 🔴 url 需另找源（Wayback 旧版/growjo/官网探测）|

### 4.4 结构化字段补全方案（用户拍板：按此实施）

**可补字段**（Starter Story 新版六区块，一次抓 516 slugs）：
- Overview → `description`（AI 汇编版，替代现有 187 空）
- Revenue → `business.revenue_mrr`（AI 三角估算——标注来源"starter_story_ai"）
- Monetization → `model.monetization`（标签级）
- Growth → `acquisition.primary`（分类标签）
- Founders → `founder.name`（名字，替代 36 占位）
- Tools → `build.tools`（常空，尽力抓）

**不可补字段**（需另找源）：
- url（435 缺口）→ Wayback 旧版 / growjo / 官网探测
- founder.background（395 缺口）→ failory 叙事 / Indie Hackers 创始人自述
- 完整访谈正文 → Wayback 旧版快照（本网络 TCP 不通，需 VPS 验证）

**抓取方案**：
```python
# scripts/knowledge/fetch_starter_ai.py (建议)
# 1. 拉 sitemap: https://starterstory.com/sitemap.xml → 516 slugs
# 2. 逐页抓取: 提取可见区六区块 (登录墙前, 41 行正文区)
# 3. 写回 knowledge/cases/{id}.yaml:
#    description←Overview / revenue_mrr←Revenue / monetization←Monetization
#    acquisition.primary←Growth / founder.name←Founders / tools←Tools
#    enrichment.fields.*.status = 'ai_compiled' (新状态, 区分 ai_generated)
# 4. 幂等: 已有非空值不覆盖; 只补缺口字段
```

---

## 五、信息源与轨道适配（用户观点修正——2026-08-28 补充）

### 5.1 用户观点验证：Starter Story 偏热门，冷门靠 whatlaunched/PH/IH

**① Starter Story 案例库 revenue 分布（全量 482 案例）**：
```
median $100K | <50K(冷门轨阈值) 159/482 = 32% | >=50K(热门轨) 323/482 = 67%
分档: <5K 7% | 5-20K 11% | 20-50K 14% | 50-100K 16% | 100-500K 26% | 500K+ 23%
```
- **67% 达热门阈值**——Starter Story 选材偏向已成功产品（有数据才收录），冷门是"低 revenue 早期项目"而非"刚发布/0 用户"
- **冷门轨真正需要的"新品"（刚发布/无订阅/小团队）在 Starter Story 几乎没有**

**② 冷门/热门跟踪清单来源（文档逐条核实，0 个来自案例库）**：
```
SchedPilot  ← whatlaunched.today (2026-05, 2 upvotes)
TryPost.it  ← Product Hunt / IH
Posthive    ← whatlaunched (2026-07)
SocialCal   ← socialcal.app (Terms)
批量扩充 46 ← whatlaunched.today 近期发布 (2026-08-24 拉取)
Sidehunt 追加 ← sidehunt.io/launches
```
- **清单 100% 来自 whatlaunched/PH/IH/Sidehunt**（人工浏览手抄）——用户记忆正确
- 目前清单**无脚本采集、无快照、无 URL 留档**（人工）

### 5.2 双轨数据源结论（修正方案认知）

```
热门轨 (SEO blog/单产品垂直文)
  └─ 数据源 = knowledge/cases (Starter Story) — 67% 达标 ✅ 够用
冷门轨 (outreach 敲门砖邮件)
  └─ 数据源 = whatlaunched/PH/IH/Sidehunt 清单 — 真正冷门新品
     └─ 目前人工手抄, 无采集脚本 🔴 需自动化
```

**关键修正**：之前"分轨脚本化（读 index.yaml revenue）"只解决热门轨；**冷门轨数据源必须来自 whatlaunched/PH/IH/Sidehunt 采集**，与案例库是两套互补数据源。

---

## 六、旧目录结构/脚本/数据清理方案（2026-08-28）

### 6.1 清理对象总览（已实证盘点）

| 类别 | 对象 | 现状 | 风险 |
|---|---|---|---|
| **孤儿目录** | `vibedollar_knowledge/`（949 文件）| 与主项目 `knowledge/` 字节级完全重复；主项目零 import/零部署/零消费 | 双数据源漂移、仓库膨胀 |
| **死代码** | `vibedollar_knowledge/case_discoverer.py` | 与 `pipeline/modules/` 版 SHA 全同；路径解析损坏（指向不存在的 E:\data）| 误导（看似可用实则坏）|
| **死代码** | `vibedollar_knowledge/knowledge_service.py` | 无人调用；即使运行也读主项目目录 | 名义独立实际无效 |
| **旧模板文** | `social-pipeline/published/`（483 篇）| article_builder 确定性模板生成，模板重复/空洞/SEO 风险 | Google Helpful Content 低质内容农场判定 |
| **旧博客** | `site/blog/`（9 篇旧需求文）| 六-f 定调前旧路径产物，用户判定不合格 | 已上线内容质量风险 |
| **旧采集脚本** | `pipeline/multi_collector.py`、`pipeline/arctic_round.py`、`pipeline/daily_collect.py` | v1 旧管线（AnySearch/ArcticShift 多渠道采帖）——已被 v3 词搜+sub_pull 取代 | 死代码残留 |
| **调试脚本** | `scripts/tmp_*.py`、`scripts/*_diag*`、`scripts/health_*`（~10 个）| 一次性巡检/调试，无调度 | 仓库噪音 |
| **旧数据文件** | `data/`：`posts.db.pretrial_backup`(17MB)、`need_store.db.pretrial_backup`(3MB)、`v3_switch_*.db`(4个)、`v3_m7/llm` 等 | 迁移中间产物/备份残留 | 仓库体积 |
| **探测残留** | `data/prowlo_probe_*.json`(3个)、`vibe_candidates.json`、`searched_keywords.txt.bak` | 一次性探测/调试输出 | 噪音 |
| **违规模块** | `scripts/merge_case_to_sub.py` L25/L49 直连 PG | 绕过公网 MCP（架构红线违规）| 架构红线 |
| **死字段** | `product_subs.track_type` | 仅列迁移无读写（全库无写 'seo' 路径）| 数据口径误导 |
| **人工残留** | `email_screen_cases.py` TARGETS 27 硬编码 + stdout 不落盘；分轨扫描无脚本留存 | 不可复现 | 流程不可审计 |

### 6.2 清理动作（分级限制——用户定稿 2026-08-28）

> **执行权限分级**：
> - **A 档**（可立即执行）：agent 可执行，每步 git 提交可回滚
> - **B 档**（确认引用后执行）：agent 先 grep 确认无调度，再执行
> - **C 档**（禁止擅动）：线上内容，需用户单独拍板，不进自动清理
> - **D 档**（改造非删除）：随插件化实施，保留旧文件到新模块验证后

| # | 对象 | 动作 | 档 | 说明 |
|---|---|---|---|---|
| 1 | **vibedollar_knowledge/ 全目录** | 删除 + git tag 归档（`knowledge-archive-20260816`）| **A** | 主项目消费方 100% 指向 knowledge/，零引用实证；删后 git status 确认无断裂 |
| 2 | **data/ 旧文件**（pretrial_backup/v3_switch/v3_m7/prowlo_probe 等）| 删除迁移残留 | **A** | 一次性产物；保留 batch_import.log/enrich_backfill.log（审计用）|
| 3 | **旧采集脚本**（multi_collector/arctic_round/daily_collect）| 确认无调度后删除或标注废弃 | **B** | 先 grep cron/deploy/import 引用，确认 v3 完全取代（防误删后备通道）|
| 4 | **调试脚本**（tmp_*/diag 一次性）| 逐个确认后删除 | **B** | health_* 若巡检在用则保留 |
| 5 | **merge_case_to_sub 直连 DB** | **改造走公网 MCP**（保留原文件到新模块验证后）| **D** | 架构红线合规——改造非删除（见设计文档 §〇/§六）|
| 6 | **email_screen_cases 硬编码** | **改造为 EmailEnrichProvider**（保留原文件到新模块验证后）| **D** | 设计文档 §四 |
| 7 | **track_type 死字段** | 接入轨道绑定后启用，**不删列** | **D** | 字段本身有用，设计文档 §五 |
| 8 | **483 篇 published 模板文** | **✅ 已删除（2026-08-28 用户拍板）**——git 跟踪产物，无代码引用、未部署线上，删除安全 | **C→已执行** | 已删除，git 提交留痕可回滚 |
| 9 | **9 篇 site/blog 旧需求文** | **保留**（用户此前定"暂不动"）| **C** | 已上线内容 |

### 6.3 清理原则（分级限制版）
1. **先归档后删**：任何删除先 git tag / 分支留底（可回滚）
2. **确认引用**：B 档删除前 grep 引用（调度/cron/import），防误删在用模块
3. **A/B 档才自动执行**：孤儿目录、迁移残留、确认废弃的脚本——agent 可执行
4. **C 档用户决策**：483 模板文（✅ 已删 2026-08-28）+ 9 旧博客（保留）——线上内容需用户拍板
5. **D 档改造非删除**：merge_case_to_sub（MCP）/ email_screen（EmailEnrich）——保留旧文件到新模块验证后
6. **区分废弃 vs 保留**：
   - 删除：孤儿目录、死代码、迁移残留、调试输出、483 模板文（已删）
   - 保留：batch_import.log（导入审计）、industry_keywords（阶段3重建用）、knowledge/cases（主数据）、9 旧博客（用户定）
7. **与设计文档联动**：清理是插件化架构的前置（先清旧，再建新）

---

## 七、设计文档指引

> **插件化信息源架构（分层字段模型/邮箱门槛/轨道绑定/实施清单）已独立为设计文档：**
> 📄 **`knowledge-source-plugin-architecture-20260828.md`**
>
> 本文档仅含调查事实（§一~五）+ 清理方案（§六）；架构设计与实施建议见设计文档 §〇~九。

---

## 附录：审计证据

| 环节 | 关键发现 | 证据 |
|---|---|---|
| 完整性 | 97% 空壳字段 | 全量 YAML 解析（483 案例）|
| 正确性 | meerkats=POF、tagline 截断、tech_stack 污染 | audit_case_quality.py |
| 可达性 | url 9.9%、Starter Story 95% 可达 | 20 个 HEAD 抽查 |
| 转录源 | **Starter Story 已改版 AI 汇编**（六区块可抓、无 url/访谈）| 4 slug 实测 |
| 清单 | MRR 零溯源、Postiz 三数冲突、100% 人工手抄 | product-list-outreach 审计 |
| 双轨 | Starter Story 67% 热门；冷门清单全来自 whatlaunched/PH/IH | revenue 分布 + 文档核实 |
| 提取缺陷 | enrich url 误判 unresolvable | Starter Story 实测对比 |
| 插件模式 | providers/ BaseProvider 抽象可复用 | pipeline/providers/__init__.py |
| 清理对象 | vibedollar_knowledge 949 文件孤儿、483 模板文、data 迁移残留 | 全量盘点（§6.1）|

---

## 附录 B：核实记录（2026-08-28 22:55——agent 独立复核）

### 核实方法：全量 YAML 重解析 + DB 查询 + 目录/git 检查（非复述原文）

| # | 报告断言 | 核实结果 | 判定 |
|---|---|---|---|
| 1 | revenue_mrr 缺失 0.2% | 0.2%（1/484） | ✅ 一致 |
| 2 | founder.background 缺失 81.8% | 81.8%（396/484） | ✅ 一致 |
| 3 | pricing 缺失 98.1% | 98.1%（475/484） | ✅ 一致 |
| 4 | paying_users 缺失 94.8% | 94.8%（459/484） | ✅ 一致 |
| 5 | url 缺失 ~91% | 90.1%（436/484） | ✅ 一致 |
| 6 | meerkats.yaml 错位（Plenty of Fish 数据） | tagline="Free online dating site built by a solo founder" + founder=Markus Frind + url 空——**错位确认** | ✅ 一致 |
| 7 | revenue median $100K + 分档 32%/67% | median 100,000 精确；<50K 33% / >=50K 67% | ✅ 一致 |
| 8 | 483 篇 published 已删除 | social-pipeline/published/ 已不存在（目录级验证） | ✅ 一致 |
| 9 | email_screen TARGETS 27（非 26） | 实测 27 条（Crisp/Refine/Flower Wand...） | ✅ 一致 |
| 10 | tagline 截断 93 个边界长度 | 实测 118（40/45/50/60/80/120/200 边界）——截断现象确认，数量口径略异 | ⚠️ 轻微出入 |
| 11 | track_type "全库无写 seo 路径/无法表达" | DB 实测 seo=1 条（outreach 41+92）——**DB 能存 seo 值**（代码无写路径的说法未证伪但"无法表达"不准确） | ⚠️ 轻微出入 |

### 核实结论
```
报告 9/11 断言完全属实（含关键正确性证据 meerkats 错位 + 483 已删）
2 处轻微出入（tagline 计数口径 / track_type 表达力）——不改变任何结论
报告可作执行依据（§六 清理方案分级 + 设计文档指引）
```

---

## 附录 C：误删事故记录（2026-08-28 23:38——审计 §六 联动）

```
事故: c837541 把 scripts/ 73 个文件当"历史遗留未提交删除"固化 —
      含在用业务脚本 (outreach_mail/map_products/ops_check/gen_sitemap/
      merge_case_to_sub — v3_scheduler L255 import + deploy.yml L22/L44 依赖)
根因: 对来源不明的未提交删除未做引用核验 (import/调度/部署依赖) 直接固化
恢复: c059167 从 c837541~1 恢复整个 scripts/ (git diff 空验证 —
      调试脚本 859b4cc 正确删除的未误恢复; 生产机 deploy 旧版不受影响)
复盘教训: 清理/提交删除前三步 — ① grep 引用 ② 确认调度 ③ 确认产物性质
          (运行时依赖 vs 一次性产物)
后续: 73 个恢复文件中的真临时脚本 (tmp_*/probe_* 5 个) 已确认零引用删除
      (已提交); 其余可疑项先保留 (宁缺毋滥 — 逐个确认再删)
环境备注: Windows 工作区出现 checkout 未落盘/文件反复消失现象 —
          git 操作后用 checkout -f 对齐磁盘 + 验证 (23:38 观察)
```
