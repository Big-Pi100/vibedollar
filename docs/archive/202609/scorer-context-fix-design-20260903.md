# 打分上下文修复设计 (scorer-context-fix) — 2026-09-03

## 1. 背景与问题

### 1.1 用户判定（本设计出发点）
潜在客户**不讨论产品**——会直接点名产品的是成交客户。真正的潜在客户是
"**正在需求场景里实际投入的人**"：做美甲但遇到麻烦/贵/费时/路途远等问题的人
（机器能解决的痛点），以及晒成果/问涂法/问甲油的 DIY 美甲人群（验证过的用户）。
打分器必须能认出这类人，而当前系统认不出。

### 1.2 实测证据（VPS 真实帖 × 当前生产打分器）
7 条 r/Nails/r/lacqueristas 真实帖 + 产品简介（345 实际状态）：
- 晒成果 "First time stamping a real mani!" → **0-15 分**（理由原文：
  "…且**不属于正在获客的创业者**目标人群"——拿 SaaS 画像套消费硬件）
- 停产色号求替代 / 平价甲油分享 / 问技巧 → 0-20 分，全部不入池

### 1.3 三层根因
| # | 层 | 问题 |
|---|---|---|
| ① | 打分 prompt 静态画像 | `pipeline/llm_scorer.py` `SINGLE_PROMPT` 的"判定范围"示例写死
      为 2026-08-17 SaaS dogfood 时代的人群（"已有产品、正在获客的创业者 ✅ /
      没有产品、还在找问题阶段 ❌"）。该段早于供需注入（08-19）设计，从未为通用产品重校准 |
| ② | 供需上下文缺失 | 202 订阅中 **69 个 sd_json/product_en 被字面量 `"''"` 污染**
      （sub 138 + 278-345 整段）+ **31 个空** ≈ 100 个订阅打分时无供需注入 →
      动态段只剩产品描述，静态示例成为唯一人群指南 |
| ③ | 污染写入持续发生 | 根因 = `migrate_sqlite_to_pg.build_pg_schema`（L50-57）把 SQLite
      默认值 `''` 转义成 PG DDL 后，列默认值实为字面 `"''"`；`mcp_server.py`
      注册（L778-784）INSERT 不写这两列 → 继承污染默认 → **PG 模式下每个新订阅都中招** |

## 2. 目标
1. 打分器人群判定改为**注入驱动**：以供需【需求侧】定义目标人群，帖子不必提及产品；
2. 根治 sd_json/product_en 污染（读守卫 + 写路径 + 存量回填），让所有订阅都有供需上下文；
3. 不改动 345 召回域/信号门槛（另行决策，见 §6）。

## 3. 方案 A：SINGLE_PROMPT v3.8 通用化

### 3.1 改动文件
`pipeline/llm_scorer.py` — 仅替换 `SINGLE_PROMPT` 常量文本（HTTP/重试/并发逻辑不动）。

### 3.2 新文本（实测版）
```
你是客户调研分析师。

给定一个产品的【供需结构】和一条 Reddit 帖子或评论, 按三段判定:

① 作者是否是目标人群? — 作者是否属于【需求侧】画像 (供需中定义的场景: 正被某类问题困扰 /
   正为达成某事投入时间金钱精力的人), 或正文表达该需求 (抱怨/找方案/求推荐/描述问题)
② 产品的供给能否满足这个需求? — 作者的具体处境/需求是否正是产品服务的场景
③ 综合打分

判定范围 (目标人群 = 供需【需求侧】的定义, 与行业无关; 帖子不必提及产品):
- 命中: 正文表达需求侧痛点/求荐/抱怨 (以供需中"需求方痛点"为准, 如太贵/太费时/太难/太麻烦) ✅
- 命中: 作者属于需求侧人群 — 正在该场景实际投入
  (晒成果/问技巧/分享经验/讨论方案, 即使不表达需求也是潜在客户) ✅
- 命中: 正文不表达, 但【评论区】出现目标人群/需求表达 ✅
- 不命中: 与需求侧场景完全无关的话题/人群 ❌
- 不命中: 场景外的泛泛讨论/方法论研究/纯娱乐 ❌
- 不命中: 超出需求侧限定范围的人 (如需求侧限定"已有产品/经营中", 则想法/调研阶段无投入者) ❌

输出严格 JSON (单个对象, 无其他文本):
{"id": 1, "relevant": true, "is_signal": false, "score": 30, "reason": "简短理由"}

score 范围 0-100 (人群符合度为主, 需求明确度加成):
- 85-100: 需求侧场景明确 + 正文表达该场景痛点/求荐 (强潜在客户)
- 60-84: 属于需求侧人群且在该场景实际投入 (晒成果/问技巧/分享经验 — 潜在客户)
- 30-59: 场景沾边但不明确 (边界)
- 0-29: 无关 / 场景外 / 纯方法论 / 需求侧限定外的想法阶段
reason 一句话说明判定依据。
```

### 3.3 实测对照（同一批真实帖）
| 帖子 | 旧 prompt | 新 prompt |
|---|---|---|
| 晒成果: 首次 stamping (DIY) | 0-15 | **70** ✅ |
| 平价甲油分享 (DIY) | 5-20 | **70** ✅ |
| 停产色号求替代 (DIY) | 0-10 | 35 (场景沾边, ≥20 入池) |
| 形状偏好讨论 (DIY) | 0-5 | 35 |
| 沙龙场景/健康帖 | 0-10 | 0-15（维持低分, 判定合理）|
| SaaS 344 已入池强信号例 | 65 | 72-90（保持）|
| SaaS 344 弱边界例 | 10-65（两轮抖动 ±15）| demand_side 放宽后 68-72（保持入池）|

要点：
- DIY 晒成果帖从"创业者画像外"变为"需求侧投入者" → 可入池；
- 旧 prompt 本身有 ±15 抖动，344 对比需看统计而非单帖；
- **demand_side 措辞宽度决定 SaaS 弱边界判分** → sd 生成时必须写宽画像（见 §4.5）。

## 4. 方案 B：sd_json/product_en 污染修复

### 4.1 读取守卫清单（防御纵深）
| 读取点 | 现状 | 改动 |
|---|---|---|
| `product_match._sub_info` | json 解析失败→None ✅ | 无需（读安全）|
| `product_match._product_en` | `"''"` 为真值 → 拼出 "blurb: ''" 垃圾尾 | 拼前过滤 `("''", '"')` 空值 |
| `sub_backend._get_supply_demand_cached` | 污染 → json 异常 → **直接 return None 永不生成** ❌ | 空/污染 → 走 LLM 生成并写回 |
| `desc_fetch.fetch_and_save_desc` | product_en 守卫 ✅；sd 门 `not strip()` 把 `"''"` 当已填跳过 ❌ | sd 门同样排除 `("''", '"')` → 生成 |
| `optimizer._get_product_desc` | 已排除 `("''", '"')` ✅ | 无需 |
| `word_optimizer` 审计 | 经 `_sub_info` → sd=None ✅ | 无需（回填后自动受益）|
| `sub_discovery` | product_en 守卫 ✅ | 无需 |

### 4.2 写路径修复（防新增污染）
- `mcp_server.py` 注册 INSERT 显式写入 `product_en='' , sd_json=''`（不再依赖列默认值）；
- DDL 默认值修正（一次性）：
  `ALTER TABLE product_subs ALTER COLUMN product_en SET DEFAULT '';`
  `ALTER TABLE product_subs ALTER COLUMN sd_json SET DEFAULT '';`

### 4.3 存量回填（scripts/backfill_product_desc.py 扩展）
- 候选 = sd_json 为 空 / 空格 / `''` `""` `"` `None` `null` 等（≈100 订阅: 69 污染 + 31 空）；
- sd 生成输入文本 = `product_en`（有效时）否则 `product`（product_subs 列，多为完整简介）
  否则 `products.name`；
- 生成 prompt 强化：`demand_side` 须为**宽画像 + 场景 + 痛点**（"已有 X 且正在投入 Y 的人"，
  不限于具体动作词——见 §3.3 结论）；
- product_en：污染值归一为空；英文产品简介型 product 可直接复用为 product_en；
- `--dry-run` 先出计划 → 用户确认 → 执行（LLM ~100 次，分批限速）。

### 4.4 顺序与部署
1. 代码改（llm_scorer prompt + 守卫 + 注册显式写 + backfill 脚本）→ 本地提交；
2. 回填 dry-run → 用户确认；
3. 执行回填；
4. **重启 v3-backend.service + mcp-server.service（用户确认后）**；
5. 验证（§5）。

## 5. 验证计划
1. **SaaS 回归**: 344（Toplify）下一调度周期 pooled 数与入池质量对比（阈值: 不显著回退,
   强信号帖仍 ≥20）；
2. **345 专项**: 部署后重测 7 条 DIY 真实帖（期望 stamping/Dollar Tree ≥60）；
   再跑一次词驱动管线（tail 意图词曾命中 17-19 条 DIY 帖 → 期望这些帖在 sd+新 prompt
   下开始入池, pooled>0）；
3. **污染复查**: 回填后 sd_json 有效数 = 202。

## 6. 范围外（实施后更新）
- ~~345 召回域改"社区制"~~ — **已改为客户域实体词 + 全库 FTS（不限定 sub，用户拍板）**，
  LLM 量由 SCORE_BUDGET=40/轮 + scored_posts 去重约束，非社区全量逐条打分；
- signal_min_weight 门槛对"晒成果帖"：**实测 345 首轮 matched 33 全过闸**（晒成果帖正文
  含信号词可过）；阈值本身仍可按订阅调（product_subs.signal_min_weight）；
- 晒成果帖入池口径：345 已含晒成果帖（65-75 分入池）——交付分级（哪些帖优先外联）
  仍未定，属产品层决策。

## 7. 风险
- prompt 变更影响**所有订阅**（共享打分器）→ 部署后 1-2 轮观察 + 旧文本备份可回滚；
- sd demand_side 宽度是产品级定义 → 回填用"宽而准"模板；dogfood 订阅（341-344）如偏宽可手工调窄；
- DDL ALTER 会短暂拿锁 → 低峰执行。

## 8. 实施记录（2026-09-03 已部署）
- 代码（提交 cd20d24 + 4592782，VPS 备份 .bak-20260903-scf）：llm_scorer SINGLE_PROMPT v3.8
  （注入驱动）；sub_backend._get_supply_demand_cached 污染/2-key→重生成；desc_fetch._gen_sd_json
  改 4-key + sd 门排除污染；product_match._product_en 污染当空；mcp_server 注册显式空；
  migrate_sqlite_to_pg 默认值转义修复；word_initializer ENTITY_PROMPT 产品域→客户域；
  scripts/backfill_sd_json.py（active 重建 4-key / inactive 归一）。
- 数据：31 active 全 4-key（345 按用户 ICP 精调、344 demand_side 放宽恢复）；全库污染=0；
  345 scored_posts 清 180 条（旧 judge 误判作废）+ 23 旧机器词停用 + 20 客户域词重生成
  → 手动管线验证 **matched 33 / scored 33 / pooled 9**（含晒成果帖 65-75 分）。
- 服务：v3-backend + mcp-server 重启生效（22:30）。

## 9. 运维备注：cancelled → active 恢复订阅
背景：inactive 归一后两类 sd 是残缺的——① 101 个 ok2 改名行 core_friction/demand_pain
为空；② 污染行被清成真空 `''`。恢复 active 不会丢数据，但 V3 主轨道（product_match._sub_info）
**只读不修** → 会用残缺上下文一直打分（真空行 = 回到无 sd 硬猜；改名行 = 痛点锚点缺位）。

操作（恢复 active 时先补后翻）：
1. 先跑 `cd /opt/vibedollar && python3 -m backfill_sd_json --mode active`（幂等：ok4 跳过，
   只补残缺/空行；单订阅 1 次 LLM，几秒；也可对单个 sub 手写 UPDATE）；
2. 确认 sd_json 为完整 4-key 后再把 product_subs.status 从 cancelled 改为 active。
风险评级：低（reactivate 低频人工操作；残缺只是上下文弱，非坏数据）。
