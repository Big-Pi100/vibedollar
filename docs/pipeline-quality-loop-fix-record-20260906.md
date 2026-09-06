# 管线质量闭环：诊断→修复→验证记录（2026-09-06）

## 1. 起因

用户自建订阅 355（vibedollar 自测）验证管线质量，发现：
1. 创建后无线索入池（调度时序——首轮 30min 管线未到）
2. 手动触发后入池帖子质量差，明显低于营销自订阅（如 metricool 生态订阅）

## 2. 诊断结论（全部生产实证）

### 2.1 错误分析方向（记录修正）
初版分析提出"领取后评分 vs 入池预筛"差异——被用户纠正：
**两者等价**（qWorkerLoop 已全自动领取→评分→提交，每个候选都会被引擎读到）。
真正病灶 = **搜索召回不合格（词+匹配）+ 评分不合格（sd 画像+标准）**，
导致无关/低质帖被判相关进入用户视界。

### 2.2 证据链
| # | 事实 | 证据 |
|---|------|------|
| D1 | 营销订阅高质量帖 ≈ 全部 P3 前服务端打分产物 | 营销词表 created 08-24~09-01；lead_pool reason raw=False 5929 vs raw=True 1716 |
| D2 | 普通订阅竞品词普及率 0/10，营销 20/30 | 355 enable_competitor_kw=1 但词表 0 competitor |
| D3 | 词拆词放大噪声 | kw_query('high intent reddit prospects')→'high intent' 2词 → FTS AND 命中 Airbender 粉丝理论 |
| D4 | raw 帖 score = 红迪热度非相关性 | 344 raw 帖 score=789/2280/694 |
| D5 | signal_lexicon 过宽 | Neopets 交易帖当 money 信号放行 |
| D6 | **评分标准错**：shows off/building→相关 | $70k ROAS 炫耀帖被判 85-95 delivered（旧 ENG_SYS_CORE）|
| D7 | **sd 画像宽**：demand_side≈"所有想找客户的企业" | 355 旧 sd 第三人称转述，无竞品锚点 |

### 2.3 评分层两套链对比（核心发现）
| | 营销判真链（高质量，每日跑）| 前端工作台链（355 用）|
|---|---|---|
| prompt | `lead_judge_sync._JUDGE_SYS`（中文）| `ENG_SYS_CORE`（英文，billing-bound）|
| 判定 | "正在挣扎/主动投入（抱怨/求荐/找替代）→相关；纯分享/广告→irrelevant" | "shows off / actively building / shares experience → 相关" |
| is_signal | ✓ | ✗ |
| 结果 | 炫耀帖/广告被拒 | $70k ROAS 炫耀帖 85 分 |

## 3. 修复（3 个 commit，全部前端 app.js + app.html）

### 3.1 `c38bbbf` — 评分/供需/扩词 prompt 对齐营销判真语义
- **ENG_SYS_CORE**：相关判定从"人群符合"→"此刻在挣扎求方案"；显式 NOT RELEVANT
  清单（炫耀战绩/无需求分享/竞品自荐/广告/求陪伴）；score 重锚；输出契约不变
- **sdGen**：demand_pain 第一人称+具体场景；demand_side 排除成熟营销体系
- **kwInit**：BAN 产品功能名词（reddit lead scoring）；demand_pain 提及竞品→
  强制 2-4 competitor 词

### 3.2 `f628f05` — qSetupIfNeeded 词表自愈
- 队列改版后 orchestrate 只在 createSub 跑一次 → 清理重建/词表耗尽永不自愈
- qSetupIfNeeded 现：① sd 缺失→sdGen ② 词表空（kwCache 优先零 MCP）→kwInit+add_batch

### 3.3 `6d5172b` — sdGen few-shot 固化
- demand_pain 强制第一人称（I/me/my），硬禁第三人称（They/Users/Businesses）
- 必须含具体场景 + 真实竞品名（供 kwInit 产 competitor）
- 完整 EXAMPLE OUTPUT（355 验证版）

## 4. 355 端到端验证（用户确认 sd 后重建）

### 4.1 重建动作
- 清 sd_json/词表/lead_pool/scored_posts/delivered_log/scoring_feedback
  （scored_posts 必须清——否则旧帖被去重跳过永不重入）
- 写入用户确认的高质量 sd（1389 字符：第一人称 + GummySearch/Syften/F5Bot 锚点）
- qSetupIfNeeded 自动 kwInit → 15 词（competitor=2 gummysearch/syften alternative、
  comment=1 f5bot only brand mentions）
- 后台管线匹配入池

### 4.2 验证结果
**评分层 ✓**（新标准正确拒绝）：
- `$817,200 ROAS`→rejected 15、"established acquisition systems, outside"
- `$70,287 ad spend`→rejected 15、`$292,685 ROAS`→rejected 10、
  `$90k/mo Meta→$800k/mo`→rejected 15
- Airbender/Outdoor/LinkedIn 专家/SEO 资讯/牙医 → 全 rejected 且 reason 精准

**delivered = 用户确认的合格正例同型**：
- "How do you market on Reddit without being spammy?"(85)
- "Am I doing SEO correctly…?"(85)、"About to receive a windfall"(75)
- "39k downloads"(68)、"78→8018 clicks"(70)、"9300 wish-posts"(92)

**词表层部分 ✓**：sd 竞品锚点→competitor 词；entity 仍偏句式（high intent
reddit threads），召回面宽靠评分兜底，由 kwOpt 扩词 + F1/F2 降权循环收敛。

## 5. 遗留/后续

- [ ] kwInit 同样固化 few-shot（entity 词客户原话化——355 验证 entity=high
      intent reddit threads 句式词）
- [ ] kw_query 砍词/FTS phrase 收紧（防单高频词命中）——本次未做，评分层已兜底
- [ ] signal_lexicon 过宽核查（Neopets trade/sell 误放）——单列
- [ ] 355 长期观察：F2 每日退役是否收敛宽 entity 词
- [ ] 存量普通订阅 sd 均旧版（宽画像）——如需对齐需逐个重生成（用户定）

## 6. 文件清单

| 文件 | 改动 |
|------|------|
| `site/js/app.js` | ENG_SYS_CORE / sdGen / kwInit / qSetupIfNeeded |
| `site/app.html` | 资产版本 v→y |
| `vibedollar_v2/pipeline/metrics.py` | （本弧前置 F1，74366be）|
| `vibedollar_v2/pipeline/word_optimizer.py` | （F2，74366be + tier 修复 955cf91）|
| `vibedollar_v2/v3_scheduler.py` | （F2 接线）|

commit: 74366be → 955cf91 → c38bbbf → f628f05 → 6d5172b
