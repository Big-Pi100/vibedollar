# 管线质量闭环设计：打开即预筛 + 词源修复（2026-09-06）

## 0. 背景：用户观察与诊断结论

用户自建订阅 355（vibedollar 自订阅）验证管线质量，发现入池帖子质量显著低于营销自订阅（如 metricool 生态订阅）。

**诊断事实链（全部生产实证）：**

| # | 事实 | 证据 |
|---|------|------|
| D1 | 营销订阅高质量帖几乎全是 **P3 前（09-05 前）服务端 LLM 打分时代**产物 | 营销词表 created 08-24~09-01；lead_pool reason raw=False 5929 条 vs raw=True 1716 条 |
| D2 | 355 词表 = 产品功能名泛词（`reddit lead scoring`、`prioritize reddit leads`），无竞品锚点 | 355 product_id=216 词表 14 词；普通订阅竞品词普及率 **0/10**，营销 **20/30** |
| D3 | 词拆词匹配放大噪声 | `kw_query('high intent reddit prospects') → 'high intent'`（2 词核心）→ FTS AND 命中 Airbender 粉丝理论 |
| D4 | raw 帖 score = **红迪热度**（几百~两千），非相关性 | 344 raw 帖 score=789/2280/694（Fox News、房东涨租） |
| D5 | `signal_lexicon` 过宽，Neopets 交易帖（NC/NP Trade/Sell）当 money 信号放行 | 344 id 3898865 rejected 原因实证 |

**管线断点定位（用户确认方向）：**
P3 砍掉的服务端入池打分（batch_score 逐条读懂 + reason + 分）**没有等价替代**——前端接管的只是"领取后评分计费"，不是"入池时预筛"。355 只是复现载体，非个案。

## 1. 现状（核实后）

### 1.1 现在的候选流
```
sub_pull 抓帖 → product_match FTS 匹配 → lead_pool status='new' (score=红迪热度)
→ 前端 qWorkerLoop: vibe_leads 领取 (new→sent, 免费)
→ engCallLLM (用户 LLM key, ENG_SYS_CORE + sd 四段) 逐批读懂
→ vibe_submit_score: relevant→delivered_log (计费) / irrelevant→rejected (回灌降权)
```

### 1.2 关键：前端已经有逐条读懂能力
- `qWorkerLoop`/`qScoreOne`（app.js ~992-1083）：跨订阅循环，8 条/批 LLM，`mcpCallOnce` 统一 qGate 限流
- `engCallLLM`（~1406）：ENG_SYS_CORE（固定契约不可编辑）+ sd 四段注入，返回 verdict/score/reason
- **评分质量闸门已被消费方引擎承担** —— 缺的是把它接到"入池候选"上（预筛），而不是只接在"已领取候选"上（提交）

### 1.3 营销订阅为什么"看起来好"
营销订阅（vibedollar_mkt_*）的帖子大部分是 **P3 前服务端打分产物**（D1）。营销词表本身质量高（08-24~09-01 服务端词生成时代：带竞品锚点 + 客户语言），但那不是"现在的前端管线"的功劳。

## 2. 设计目标

在不违背 P3 定调（服务端零 LLM、消费方出 key）的前提下，恢复 V3 的**判别力**：

1. **入池候选先预筛**：打开订阅工作台时，前端自动对"尚未判分"的 new 候选批量 LLM 预筛 → 写 reason + 相关性分到 lead_pool（复用现有列，不新增状态机）
2. **预筛结果驱动展示与领取**：工作台相关 tab 只展示"预筛后仍待领取"的候选，按预筛分排序；明显无关的候选自动折叠/标灰（可选"一键清理"）
3. **词源修复**（355 词的根因）：sd 增加第 5 段竞品/替代锚点 → kwInit/kwOpt 强制产出 competitor 词（对齐营销词表构成）
4. **匹配精度收紧**（防 Airbender 类）：FTS 匹配从 websearch 多词 AND 升级为 phrase 优先

## 3. 方案细节

### 3.1 后端：`vibe_prescreen`（新工具）
```
vibe_prescreen(scores: list[dict], headers)
  scores: [{"id": 候选id, "verdict": "relevant|irrelevant",
            "score": 0-100, "reason": "..."}]
```
- 语义：与 vibe_submit_score **只差"不领取/不计费/不迁移状态"**
- 只受理 `status='new'` 的候选（未领取未判分）
- 动作：`UPDATE lead_pool SET score=?, reason=? WHERE id=? AND status='new'`（score 语义 = 相关性分，覆盖红迪热度）
- 校验归属同 submit（api_key 过滤）；非 new 状态（sent/delivered/rejected）返回 skipped
- **幂等**：同一 id 重复 pre-screen 以最后一次为准（用户改 sd 后可重评）

> 为什么写 score/reason 而不是新列：lead_pool.score 在 raw 时代被塞了红迪热度（D4）——预筛后它就是相关性分；前端展示已读 score 列。不加列不加状态机，改动最小。

### 3.2 后端：匹配精度收紧（product_match）
- `match_posts`（product_match.py ~143）：FTS 从 `websearch_to_tsquery` 改为**先精确短语、后放宽**两段式：
  1. `phrase` 匹配（帖含完整核心短语邻接）→ 高精度命中
  2. 放宽层仅限 `kw_type='tail'` 且 query 核心 ≥3 词，用 AND（现状）
- 效果：`high intent reddit prospects` 不再只靠"high"+某词命中 Airbender

### 3.3 后端：sd 结构扩展（vibe_sd_update + 消费方）
- sd_json 增加可选第 5 段 `competitor_side`（≤600 字符）：该需求域下目标客户会对比/提到的品牌与工具
- vibe_sd_update 加可选参数 `competitor_side`（缺省保留原值，兼容旧调用）
- 兼容：评分引擎注入 sd 时忽略未知键；旧 sd 无此键 → 前端编排器补生成时写入

### 3.4 前端：打开订阅 → 自动预筛循环（核心）
复用现有 qWorkerLoop 骨架，加"预筛"通道（与"领取评分"并列）：

```
qWorkerLoop 每轮:
  1. 对每个 active 订阅:
     a. 预筛: 拉该订阅未判分 new 候选 (新后端只读工具或扩展 vibe_leads? )
        → 8条/批 engCallLLM (ENG_SYS_CORE 同契约)
        → vibe_prescreen 回写
     b. 领取: 预筛后 score>=PRELIM_OK (默认 55) 的候选 → 才进领取队列 (原逻辑)
  2. 预筛调度权重 < 领取 (领取优先 — 用户已领的要先评)
```

- 预筛触发：打开订阅工作台时立即跑一轮（不等手动"开始"）；队列 pause 状态下预筛也停（预算尊重）
- 新工具（只读拉未判候选）：建议 `vibe_new_candidates(subscription_id, limit)` 返回 `status='new' AND reason 非'候选（未预评分）·'` 的候选——或复用现有 vibe_leads 改造。**决策点 Q1 见 §4**
- UI：相关 tab 头部加"预筛进度"（x/y 已判分）；候选行显示预筛 reason + score 徽章（同 344 V3 时代样式）；`score<30` 自动灰显折叠区

### 3.5 前端：词源修复
- `orchPrompts().sdGen`（app.js ~1532）：输出加 `competitor_side`（推断竞品/替代品牌）
- `orchPrompts().kwInit`（~1544）+ `kwOpt`（~1576）：sd 有 competitor_side → 强制生成 2-4 个 `competitor` 词 + 强化 BAN 规则（词面须是"客户会发的帖子语言"，禁止产品功能名式词如 `reddit lead scoring`）
- orchestrate ③ 自动扩词（~1754）：已有弱词停用守卫，加"词型审查"提示

## 4. 决策点（需用户拍板）

| # | 问题 | 选项 |
|---|------|------|
| Q1 | 预筛候选从哪拉 | A: 新工具 `vibe_new_candidates`（干净）<br>B: 扩展 vibe_leads 加 `mode='prescreen'`（复用配额语义，改动小）|
| Q2 | 预筛后领取门槛 | A: score≥55 才进领取队列（默认）<br>B: 全部进，预筛只排序不拦截（保守，用户自己看）|
| Q3 | 355 处理 | A: 清空 355 池 + 用新管线重建词表重新验证（推荐 — 端到端验证载体）<br>B: 不动，新订阅验证 |
| Q4 | signal_lexicon 过宽（Neopets trade/sell） | A: 本次一起修词典<br>B: 另立小任务 |
| Q5 | 词源修复范围 | A: sdGen+kwInit+kwOpt 全链<br>B: 先 kwInit/kwOpt（sd 兼容旧四段，competitor 词从 product 域推断）|

## 5. 落地顺序（建议）

1. **Phase 1（本次）**：§3.2 匹配收紧 + §3.1 vibe_prescreen + §3.4 前端预筛循环 + Q2 默认 A
2. **Phase 2（同日可并）**：§3.5 词源修复（Q5-A）+ §3.3 sd 第 5 段
3. **Phase 3（验证）**：Q3-A 清理 355 → 重建词表 → 观察 2-3 轮入池质量 → 对比营销订阅与 V3 时代 reason 质量
4. **Q4**：signal 词典单列（或并入 Phase 1 顺手）

## 6. 风险与边界

- **预筛成本**：预筛用用户引擎 key（P3 原则），每候选一次 LLM 调用；8 条/批与领取同频，受 qGate 预算约束（不超档位/60s）
- **红迪热度丢失**：score 列从热度改为相关性分后，热度排序信息丢失——如需可加列保留（默认不 — 热度对判客户无意义）
- **双写风险**：预筛写 score/reason 与 submit 写 score/reason 并存——submit 只受理 sent（预筛只动 new），状态互斥无冲突
- **旧候选兼容**：存量 raw 帖（reason='候选（未预评分）· 信号: x'）即"未判分"→ 打开工作台自动补筛，无需手动清理
- **不违背 P3**：所有 LLM 调用在浏览器（消费方 key）；服务端新增仅为纯 SQL 状态读写
