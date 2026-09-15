# vibedollar 产品重构方案 v1（2026-08-16）

> 定位：**输入产品 → 输出客户**。砍掉一切非必要功能。
> 核心能力：**扩词 → 线索评估 → 扩词优化** 自动化闭环。
> 搜索层：prowlo / ArcticShift / anysearch 可插拔。
> Git 历史保留（不删，只在新分支/新目录重构）。

---

## 1. 产品定义

### 一句话
用户输入一个产品/业务描述，得到**正在找这个产品的潜在客户线索**（Reddit 帖子+评论，按需求强度排序，含理由）。

### 价值承诺（对客户）
- 输入：`"lawn care scheduling app"` 这类产品描述
- 输出：`"r/lawncare: Best lawn care app for newbies? (找方案, 90分, 因为作者在找推荐)"`
- 线索数量与套餐绑定（Starter 800 / Pro 3000 / 月）

### 核心闭环（一切围绕它）
```
     ┌──────────── 扩词优化 ←─────────────┐
     ▼                                     │
  扩词 (M3) ──→ 搜索 (可插拔层) ──→ 线索评估 (LLM打分) ──→ 输出客户
                                            │
                                            └─ 反馈 (词质量/线索质量 → 优化扩词)
```

**三个能力，按优先级**：
1. **扩词**：从产品描述生成"客户会说的话"（假设角度 → 搜索词）
2. **线索评估**：搜索到的帖子/评论 → 相关性 + 需求信号 + 分数 + 理由
3. **扩词优化**：评估结果反馈回扩词（哪些词返回率高保留、低淘汰、换新）

### 定位决策（2026-08-16 用户拍板）

**#6 服务端打分定案**：
- **线索评估由服务端 LLM 完成**（扩词 M3 + 打分 llm_scorer）——不是 BYOK
- 理由：**否则连我们自己都不知道数据质量如何，客户体验就无法优化**
- 对外口径更新：~~"只提供数据，分析由你的 LLM 完成"~~ → **"我们帮你找到客户（含相关性/需求分析）"**
- 影响：SKILL.md 文案、销售口径、定价（LLM 成本服务端承担）

**#9 LLM 成本归属（A2 定案: 模型 + 测算）**：
- **模型定案：DeepSeek**（现有 config `deepseek-v4-flash`）——单价 $0.27/M input, $1.10/M output（v1.4 补: output ≈ input 4 倍；⚠️ `deepseek-v4-flash` 为内部命名, 价格需与 deepseek-chat 官方价核对应, v1.9 恢复此警示）
- 成本测算（每 query, v1.5 含 M-sub 行 + 缓存标注）：
  - M3 扩词: ~2k in + ~0.5k out ≈ **$0.0011**
  - M-sub 扩 sub: ~2k in + ~0.5k out ≈ **$0.0011**（v1.5 补: M3 与 M-sub 独立模块, 两种模式都跑 M-sub）
  - 线索打分: ~4k in + ~1.5k out ≈ **$0.0028**
  - **product 模式合计 ≈ $0.005/query**（v1.5 修正: 原 $0.004 漏 M-sub 行）
  - **keywords 模式合计 ≈ $0.0039/query**（跳过 M3, 省 $0.0011）
  - 注: 以上为**无缓存悲观估算（上限）**; DeepSeek cache-hit 价 $0.07/M（≈1/4）, 重复 query 命中缓存可再降 60-75%
- 毛利验证（目标毛利率 ≥ 70%，成本 ≤ 30% 收入）：
  - Starter $39/800线索: 每线索成本上限 = $39×30%÷800 = **$0.0146**
  - Pro $79/3000线索: 每线索成本上限 = $79×30%÷3000 = **$0.0079**
  - **约束口径（v1.6 修正）**：`(搜索+LLM 成本) ÷ 本 query 交付线索数 < 每线索上限`——**不是单 query 成本 < 单线索上限**（维度错误）
  - 例：$0.005/query LLM + 产出 10 条 → 每线索 LLM 成本仅 **$0.0005**，远低于上限——**真实毛利空间比"单 query 对比"大得多**
  - Pro 余量参考（v1.7 敏感度标注）：每线索 LLM 成本 = $0.005÷N
    - 产出 10 条 → $0.0005/线索 → 余量 **94%**
    - 产出 3 条 → $0.0017/线索 → 余量 **78%**
    - **余量随 N 从 78% 到 94%**——多线索产出显著放大毛利空间
- **P0-2 M-sub 调用粒度**：M-sub **每次 query 执行一次**（10 词共享一次扩 sub 结果, 与词数无关）——实现时禁止按词调用（否则成本 ×10）
- 空结果 query 也消耗 LLM → 见 B2 优化（搜索 0 结果跳过打分）
- **#5 搜索成本（v1.4: 最大的未知项, 待基准评估）**：
  - prowlo: 配额制（live reads/天, 单账号多客户聚合）→ 成本 ≈ 订阅均摊, 需算"单 query 分摊"
  - ArcticShift/anysearch: 免费（限流成本 = 重试耗时）
  - **阶段 1 步骤 3 基准评估必须输出**：每 provider 每 query 的真实成本/成功率/耗时 → 定主力 + 修正 $0.005/query 假设（v1.6: 原 $0.004 残留, 已同步）

**#7 北极星指标**（衡量"成功长什么样"）：
| 指标 | 定义 | 采集路径（A1 补全）|
|------|------|------|
| **有效线索率** | 交付线索中用户标记"有效/行动"的比例 | **新增 `vibe_mark_leads(ids, outcome)` 工具**：用户标记 有效/无效/已触达 → 写入 delivered_log 反馈字段 |
| **回访率** | 对已交付线索再次查看/行动的比例 | **v1.4 修正**: 调用即埋点会虚高（翻页也算）。改为 **`vibe_delivered` 返回单条详情**（`vibe_get_delivered(id)`）才记回访；站外触达不可观测，如实标注局限 |
| **空结果率** | 查询返回 0 条的比例（排除"池耗尽"）| **待新增**（v1.4: 后端 `source_status` 有 ok/exhausted 值, 但需确认响应是否透出; 当前 count=0 无法单独区分两种空）|
| **词返回率** | 每个扩词在未交付池的命中率 | 已有 `expansion_feedback` 表 |

> **A1 关键**：有效线索率的采集依赖**新增标记工具** `vibe_mark_leads`（v2 加入工具面）。
> 没有采集路径的指标 = 摆设——这条已闭环。

**#10 保密红线落地**：
- **私有**（不进公开仓库）：M3 提示词、sub 池、monitor 配置、provider key
- **公开仓库**（vibedollar-skill）：工具表、定价、流程、产品描述——不含任何方法论细节

---

## 2. 现有功能盘点（保留 vs 砍掉）

### 现有 MCP 工具（v2: 8 个, 新增 vibe_mark_leads + vibe_get_delivered）
| 工具 | 功能 | 处置 |
|------|------|------|
| `vibe_register` | 邮箱注册 | **保留**（客户获取入口）|
| `vibe_verify` | 验证码验证 | **保留**（同上）|
| `vibe_balance` | 查余额/配额 | **保留**（必要）|
| `vibe_mark_leads` | **标记线索有效/无效/已触达**（A1 北极星指标采集）| **v2 新增**（核心: 有效线索率数据源）|
| `vibe_get_delivered` | **单条已交付线索详情**（回访率埋点: 仅详情级调用记回访, 防翻页虚高）| **v2 新增**（v1.5 补: 回访率采集依赖）|
| `vibe_reddit` | **主工具：输入产品→输出客户** | **保留（核心）** |
| `vibe_knowledge` | 知识库（ButcherBox 等案例）| **独立成另一个项目**（v2 定调）|
| `vibe_delivered` | 查已交付线索（深挖排除的配套：用户回访历史客户）| **保留**（深挖机制配套，成本极低）|

### 现有模块（管线）
| 模块 | 功能 | 处置 |
|------|------|------|
| `hypothesis_generator` (M3) | 产品→假设角度→搜索词 | **保留（核心：扩词）** |
| `keyword_expander` (M2) | 浅层关键词扩展 | **砍掉**（被 M3 取代）|
| `reddit_collector` | 多源搜索+合并 | **保留（重构为可插拔层）** |
| `llm_scorer` (P1) | LLM 批打分 | **保留（核心：线索评估）** |
| `signal_lexicon` | 信号词库 | **保留（兜底）** |
| `eval_pool` | 蒸馏数据管道 | **保留（训练/评估数据）** |
| `expansion_feedback` | 扩词溯源反馈 | **保留（核心：扩词优化）** |
| `recall_trace` | 召回诊断 | **保留（质量监控）** |
| `knowledge_service` | 知识库 | **砍掉** |
| `case_discoverer` / `solution_generator` / `need_inverter` / `grill*` / `story_writer` / `geo_*` / `enrich_*` / `fabricate` | 各种实验/衍生功能 | **砍掉**（git 历史保留）|

### 保留的功能（最小集）
```
注册/验证/余额（获客入口）
vibe_reddit（核心）
扩词 (M3) + 线索评估 (LLM) + 扩词优化 (feedback loop)
搜索层 (可插拔: prowlo/ArcticShift/anysearch)
交付排除 (delivered_log, 深挖机制)
计费配额 (tier/credit/leads)
```

### 砍掉的功能（明确清单）
```
vibe_knowledge (独立成另一个项目, 非砍掉)
knowledge_service / case_discoverer / solution_generator
need_inverter / grill_validator / story_writer
geo_site_generator / geo_store / enrich_* / fabricate
keyword_expander (M2) / arctic_round / daily_collect / multi_collector
```
> 注: `vibe_delivered` **保留**（深挖排除的配套, 用户回访历史客户）— 不在砍掉清单

---

## 3. 核心架构

### 3.1 主流程（vibe_reddit, v1.7: 含 keywords 分支 + 排除前移, v1.10: 去重标注）
```
用户输入 (product 或 keywords)
  │
  ├─ keywords 模式 → 跳过 M3 → [1.5]（M-sub 输入 = 非 r/xxx 词拼接, 见下）
  ├─ product 模式 → [1. 扩词] M3: 产品 → 假设角度 → 10 个搜索词
  ▼
[1.5 扩 sub] M-sub（v1.10 规则集中于此, 勿在别处重复）:
  │  输入: product 描述（product 模式）或 keywords 拼接（keywords 模式）
  │     keywords 拼接: 非 r/xxx 词空格连接; 长度规格与 M3 一致（全局 input_chars=64000 约束,
  │     无独立 100 字符截断 — v1.10 对齐 M3 输入规格, 两模块同规格防不一致）
  │  输出: 10 个"小而相关"的 subreddit（带体量: <50k 小 / 50k-500k 中 / >500k 大）
  │  调用: 每 query 一次, 与词数无关 (P0-2)
  │  跳过条件: 所有输入词都带 r/xxx → 跳过, 用提取的锚点 (P1-1)
  │  体量过滤 (v1.10): 无论锚点来自 M-sub 还是用户 r/xxx 提取,
  │     统一过 subreddit_prefix 查 subscribers → >500k 的大 sub 从 ArcticShift 锚点剔除
  │     (用户给的 r/startups 30M 订阅 → 直接喂会 422, 必须过滤)
  ▼
[2. 搜索] 可插拔搜索层 (多源并行/合并, M-sub 提供锚点):
  ├─ prowlo social_search (实时, 广)
  ├─ anysearch (精确)
  ├─ ArcticShift (拉帖+过滤, 补充; 422 仅绕过非修复)
  └─ Kevsosmooth arctic-shift-mcp (关键词搜索, 422 重试带退避)
  │ 每词返回 → 按 post id 去重合并 → 候选池
  │ 够量提前终止: 排除后凑够 max_results_eff → 停后续词 (P1-2)
  ▼
[2.5 排除已交付] delivered_log → 剩余池 ← (v1.4: 前移, 先排除再打分)
  │ 剩余池空 → 直接返回空 (省 LLM 成本, B2)
  ▼
[3. 线索评估] LLM 批打分 (按剩余池实际条数动态, 上限 20 条 — v1.7):
  ├─ relevant / is_signal / score / reason
  ├─ 失败 → 规则词库兜底
  │
  ▼
[4. 输出] 按 score 排序 → 交付线索 (记录 delivered_log)
  │
  ▼
[5. 扩词优化] 反馈:
  ├─ 词返回率 → expansion_feedback (高保留/低淘汰)
  ├─ sub 返回率 → sub_feedback (高保留/低淘汰) ← v1.8
  └─ 线索质量 → eval_pool (训练/评估)
```

### 3.2 可插拔搜索层（接口）
```python
class SearchProvider(Protocol):
    name: str
    def search_posts(self, keyword: str, limit: int,
                     subreddit: str = "", after: int | None = None,
                     before: int | None = None) -> list[dict]: ...
    # after/before: 时间窗 (实测: 422→200 的最有效手段, 必须暴露给 provider)

# 实现 (定位待基准评估, 见阶段 1 步骤 3)
class ProwloProvider       # MCP social_search (实时全文, 10条/词, relevance 弱由 LLM 兜底)
class AnySearchProvider    # 精确关键词 (少但准)
class ArcticShiftProvider  # 纯拉帖+本地过滤 (补充; title 搜索服务端 422 仅绕过非修复)
class ArcticShiftMcpProvider  # Kevsosmooth arctic-shift-mcp (npx, 关键词搜索, 重试需退避+上限)
```
- 配置驱动：`SEARCH_PROVIDERS = [...]`（顺序/启用可配）
- **Provider 失败自动降级下一个**；**多源结果合并去重**（不是"第一个有结果就返回"——这是当前 bug）
- **ArcticShift 422 现状（修正表述, review #1）**：**仅绕过**（纯拉帖+本地过滤）非修复；body 搜索（评论）仍断；title 搜索带锚点仍频繁超时；重试成功率低 → Kevsosmooth provider 必须**退避+重试上限**，防拖主流程延迟

### 3.3 扩词优化 loop（核心创新点）
```
每次查询:
  实时搜索评估 M3 词返回率 → 词质量评分
  高分词 → keyword_monitor_create (prowlo 每天沉淀 Dataset)
  低分词 → 淘汰/换词
  已够套餐量 → 停止新增 monitor (省配额)
  monitor 池动态分配: 活跃客户的产品词优先, 余位留其他客户
```

**#8 monitor 沉淀线索的套餐口径（v1.4 新增）**：
- keyword monitor 每天预沉淀 Dataset——**沉淀线索不消耗客户套餐配额**（客户未主动查询，配额语义 = 主动交付）
- 沉淀线索归属：**全局候选池**（供所有客户查询复用，不绑定具体客户）——规避"用户没查也被扣配额"
- 客户查询时：Dataset 命中 → 排除全局已交付 → 才计为该客户交付

**#4 返回率统计防污染（review #4, 关键）**：
- 深挖排除机制：已交付帖被排除 → 好词交付几轮后"剩余池"自然变空 → 返回率系统性下降
- **必须区分两种"空"**：
  - `池耗尽空`（未交付池为空，因排除）→ **不降分**（词本身是好的，只是看完）
  - `真无结果空`（未交付池也空）→ 才算低分淘汰
- 实现：统计时用 `db_hits_before_exclude`（已有字段）区分——排除前有帖 = 池耗尽，不算低分
- 按客户维度重置词评分周期（避免跨客户累积污染）

### 3.5 契约细节（第二轮 review 补全）

**B2 空结果 query 跳过打分（v1.4 修正: 覆盖池耗尽 + 顺序前移）**：
- **主流程顺序修正**：搜索 → **先排除已交付** → 剩余非空才打分（原顺序"打分→排除"在池耗尽时 50 条全已交付 → 白打 token）
- 正确顺序：
  ```
  [2] 多源搜索 → 候选池
  [2.5] 排除已交付 (delivered_log) → 剩余池     ← 前移 (v1.4)
  [3] 剩余池非空 → LLM 打分; 空 → 直接返回空 (省 LLM 成本)
  [4] 排序/过滤 → 交付
  ```

**P1-2 够量提前终止（v1.5 新增, v1.6 补观测缺口, v1.7 修成本口径）**：
- 多词并行搜索：**前几个词排除后已凑够本 query 交付量 → 提前终止词 6-10 的搜索+打分**
- 节省项（v1.7 修正）：**省搜索配额 + 省后续词的打分成本**——**不含 M-sub**（P0-2: M-sub 每 query 一次且先于搜索层执行, 提前终止不影响它）
- 实现：每词搜索+排除后检查 `len(剩余池) >= max_results_eff` → 停止后续词
- **max_results_eff 定义（v1.6）**：本 query 目标交付量 = min(套餐剩余额度, max_results 参数)，不随轮次变化
- **跳过词的观测缺口（v1.6）**：
  - 被跳过的词 6-10 本 query **无搜索观测** → 词返回率无数据
  - 连续多 query 提前终止 → 尾部词永远无观测 → **"无数据"与"低返回率"必须区分**：无观测的词**不进淘汰候选**（保留待观测），只有"有观测且低返回"才淘汰
  - 实现：expansion_feedback 记录"last_observed"时间戳，淘汰判定要求 last_observed 在 N 天内且 avg_relevant 低

**C2 keywords 直搜模式（v1.4 补 C7 交互, v1.5 补 P1-1 边界）**：
- **保留** `keywords` 参数（用户已有精确词时跳过 M3 扩词，直接搜索 → 省 M3 成本 + 更准）
- 优先级：keywords 显式传入 > product 扩词
- **C7: keywords 模式仍跑 M-sub**（ArcticShift/Kevsosmooth 需要 sub 锚点）——M-sub 是搜索层前置非扩词附属
- **P1-1 快速路径边界（v1.5）**：部分词带 `r/xxx` 时——
  - **只要有任何词不带 sub → M-sub 整体执行一次**（P0-2: 每次 query 一次）
  - 带 sub 的词直接用提取的锚点；不带 sub 的词用 M-sub 结果
  - **仅当所有词都带 `r/xxx` → 才跳过 M-sub**

**C3 多源去重键**：
- **规范化为 Reddit post id**（`reddit:xxxxxx`，从 url/permalink 提取）——统一去重键
- prowlo/anysearch 无 url 的用 source_id 兜底；无法提取 post id 的条目单独去重（title+subreddit）

**C4 ArcticShift 依赖顺序（写进主流程）**：
```
M3 扩词 → M-sub 扩 sub（先行）→ 搜索层（ArcticShift 用 M-sub 的 sub 锚点拉帖）
新客户词无 sub 锚点 → 先跑 M-sub 拿到 sub 才能喂 ArcticShift
```
- M-sub 是 ArcticShift 的前置依赖，不是可选

**C5 monitor 池分配算法**：
- 池满时：**挤出低价值词**（返回率最低/最久未活跃客户）→ 新客户词入池
- 优先级：活跃客户 > 词返回率高 > 客户套餐级别（Pro 客户优先）
- 不活跃客户（30 天无查询）词释放

**C1 M-sub 体量来源**：
- **LLM 生成候选 sub + 实测标定**（不是 LLM 猜）：
  - 用 ArcticShift `subreddits/search` 查实际订阅数——**v1.6 已闭环：正确参数 = `subreddit_prefix`**（实测 200, 返回 display_name+subscribers；`?names=` 是文档错误 400）
  - 或 prowlo `social_find_channels` 查 sub 信息
  - 按 subscribers 分级：<50k 小 / 50k-500k 中 / >500k 大
  - 只选"小-中"的 sub 喂给 ArcticShift（防 422）

### 3.4 扩 sub（LLM sub 扩展, v2 新增）
```
背景: ArcticShift/Kevsosmooth 关键词搜索必须带 subreddit 锚点;
     现有 DOMAIN_SUBS 静态库只有 31 条且匹配泛 (software→SaaS, wiki→SaaS 错误锚点教训)
     锚点是必要条件但非充分 (带锚点仍超时: r/fitmeals, r/CryptoTax)
     超时与 sub 体量/活跃度强相关 (r/worldnews 必超时, r/selfhosted 能过) ← review #2

M-sub 模块 (与 M3 扩词同构, 输出双维度):
  product → LLM 生成 10 个相关 subreddit:
    { sub: "r/photography", size: "small-medium", reason: "影楼主讨论区" }
  选"小而相关"的 sub (体量小 → 422 概率低) ← 关键

纳入扩词优化体系 (与词同一 loop):
  sub 返回率评估: 每次搜索统计每个 sub 的线索命中率
  高返回率 sub → 保留 (沉淀到 sub 池)
  低返回率 sub → 淘汰/换新
  DOMAIN_SUBS 静态库 → 升级为「静态种子 + LLM 动态扩展 + 返回率反馈」三层
```

### 扩词优化体系（统一框架: 词 + sub 双维度）
```
             ┌────────────── 优化反馈 ←──────────────┐
             ▼                                        │
  产品描述 → 扩词 (M3: 10 词)  ─┐                      │
          → 扩 sub (M-sub: 10 sub) ─┤→ 搜索层 (多源) → 线索评估 (LLM) → 输出
                                 │                     │
                                 └── 返回率/线索质量 ───┘
  反馈表:
    expansion_feedback (词: kw/angle/avg_relevant)  ← 已有
    sub_feedback (sub: subreddit/avg_relevant)      ← v2 新增
```

---

## 4. 数据流

```
┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│ 用户输入      │ → │ M3 扩词 10词  │ → │ M-sub 扩 sub  │ → │ 可插拔搜索层   │
│ product      │   │ (DeepSeek)   │   │ 10 sub+体量   │   │ prowlo/anysearch│
│ 或 keywords  │   │ (keywords模式 │   │ (keywords 模式 │   │ /arctic/kevso  │
│              │   │  跳过 M3)    │   │  用 keywords) │   │ 按 post id 去重 │
└──────────────┘   └──────────────┘   └──────────────┘   └───────┬──────┘
                                                                  │ 候选池
                                                                  ▼
┌──────────────┐   ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
│ 剩余池        │ ← │ 排除已交付    │ ← │ 候选池        │   │ (v1.6)       │
│ (非空才打分)  │   │ delivered_log │   │ 合并去重      │   │ B2 顺序前移   │
└──────────────┘   └──────────────┘   └──────────────┘   └──────────────┘
   │ 非空 → LLM 打分
   ▼
┌──────────────┐   ┌──────────────┐
│ 排序/过滤     │ → │ 输出客户      │
│ score/阈值   │   │ 线索清单      │
└──────────────┘   └──────────────┘
   │               │
   │               ▼
   │          vibe_mark_leads
   │          (有效/无效/已触达)
   │               │
   ▼               ▼
vibe_delivered  delivered_log 反馈字段      expansion_feedback (词)
(列表页)   └→ vibe_get_delivered(id)       sub_feedback (sub)
            (详情级调用才记回访)
```

---

## 5. 关键设计决策

| 决策 | 理由 |
|------|------|
| **搜索层可插拔** | 供应商不稳定（ArcticShift 422、prowlo 配额）——换源不换主流程 |
| **多源合并而非"第一个有结果就返回"** | 当前 bug：prowlo 有结果就 return，排挤更准的 anysearch |
| **LLM 打分是主评估，规则词库兜底** | LLM 语义判断（"career struggles ≠ lawn care"）远超规则 |
| **扩词优化 = 词返回率驱动** | 实时搜索评估 → 好词沉淀（keyword monitor）→ 坏词淘汰 |
| **"够量就停"** | 保证套餐线索量即可，不追求覆盖——省搜索配额/成本 |
| **eval_pool 保留** | 为将来"规则追赶 LLM"（P3）积累训练数据 |

---

## 6. 重构实施路径（建议顺序）

### 阶段 1：核心闭环跑通（拆分, 非从 0）
> 编号说明（v1.5 修 P2-2）：阶段内步骤用连续数字 1-13；引用全局 review 条目用 `[review #N]` 格式，避免与阶段编号混淆
1. **拆分项目**（用户定调：不是从 0 开始——从现有代码拆分出核心闭环；git 历史保留）
2. 只保留：vibe_reddit + M3 + 可插拔搜索层 + LLM 打分 + 交付排除 + 计费
3. **基准评估先行（[review #8] 修正: 先评估再实现, 避免白做）**：手动调用三源最小验证（成功率/耗时/成本）→ 定实现优先级 → 才写 provider
4. 修搜索层 bug：多源合并（不是第一个有结果就 return）+ **排除前移**（[review #6]）
5. ArcticShift 已改（拉帖+本地过滤，**绕过**非修复，补充源）✅
6. 新增 Kevsosmooth arctic-shift-mcp provider（重试带退避+上限）
7. **新增 M-sub（LLM sub 扩展, 带体量维度）**：product → 10 个"小而相关"的 subreddit（[review #2]）
8. 本地完整验证（M3→M-sub→多源搜索→先排除→打分→输出）
9. **vibe_knowledge 独立成另一个项目**（不含在本项目）
10. **收费不变**（MCP 工具面、SKILL 都跟着新方案走）
11. **vibe_mark_leads 排期（[review #A1]）**：阶段 1 末加入（北极星"有效线索率"数据源, 核心指标不能等）
12. **vibe_get_delivered 排期（[review #P1-4]）**：与 vibe_mark_leads 同批（回访率采集依赖, 防翻页虚高）
13. **subreddits/search 参数探测 — 已闭环（v1.6）**：正确参数 = `subreddit_prefix`（实测 200, 返回 display_name+subscribers）→ C1 体量标定直接落地, 无需再探测

### 阶段 2：扩词优化 loop
1. keyword monitor 动态分配（返回率驱动：高保留/低淘汰/够量停）
2. **返回率统计防污染**（排除"池耗尽空" vs "真无结果空"，review #4）
3. **sub_feedback（sub 返回率）→ M-sub 提示词优化**（词+sub 双维度反馈）
4. expansion_feedback → 优化 M3 提示词（A/B 对照）
5. 监控词池管理（活跃客户优先）

### 阶段 3：质量与规模化
1. eval_pool 蒸馏 → 规则追赶（P3）
2. 搜索源冗余/健康监控（recall_trace → 告警）
3. 计费/配额清理（砍 vibe_knowledge 相关）

---

## 7. 待确认问题（需用户拍板）

> 编号：全局待确认 [T1]-[T9]；已定项用删除线。引用 review 条目用 `[review #N]`

1. ~~vibe_knowledge 砍掉？~~ → **已定：独立成另一个项目**
2. ~~vibe_delivered 砍掉？~~ → **已定：保留**（深挖排除的配套，用户回访历史客户）
3. ~~ArcticShift 422~~ → **已改**（拉帖+本地过滤，绕过非修复，补充源）
4. **重构形式**：新目录 `vibedollar_v2/` —— 已定新分支+新目录 ✅
5. **[T5] monitor 配额评估（[review #11]）**：keyword monitor 20 个 vs 每客户每 query 10词+10sub —— 待评估复用率（不同客户产品词重合度）后定分配策略
6. **MVP 范围**：拆分后注册/计费包含 ✅（已定, 收费不变）
7. **对外口径**：服务端打分定案 → SKILL.md 从"BYOK"改为"帮你找到客户(含分析)"；公开/私有边界已定（[review #D2]）✅
8. **[T8] A2 模型定案**：DeepSeek（现有 config）✅ 单价 $0.27/M, product 模式 ≈ $0.005/query（[review #P0-1]: 原 $0.0015 只算 input 漏 M-sub/output, 已重算）——待实测验证
9. **[T9] C1 M-sub 体量标定 — 已闭环（v1.6）**：ArcticShift `subreddits/search` 正确参数 = **`subreddit_prefix`**（实测 200；`?names=` 是文档错误 400）。返回 `display_name` + `subscribers`，**体量标定数据源可用** → 按 subscribers 分级（<50k 小 / 50k-500k 中 / >500k 大）落地

---

## 8. 保密红线（重构时遵守）

- **私有**（不进公开仓库）：M3 提示词、M-sub 提示词、sub 池、monitor 配置、provider key
- 公开仓库（vibedollar-skill）只留：工具表、定价、流程、产品描述——**不含方法论细节**
- 公开文案禁止出现：关键词扩展/翻译/内部环节等方法论词汇
- 对外定位（2026-08-16 定案）：**服务端打分**——"vibedollar 帮你找到正在等你的客户（含相关性/需求分析）"
- **公开文案边界（D2 定案）**：
  - **可说**：结果描述（"分析 Reddit 内容帮你找客户"、"含相关性/需求分析"）——描述**做了什么**
  - **不可说**：方法细节（怎么扩词/怎么打分/内部流程）——**怎么做**是核心资产
  - 判断标准：**"说了能不能被复现"**——能复现 = 方法论 = 保密；不能复现 = 结果描述 = 可公开
