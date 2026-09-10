# 评论通道 0 产出 — 根因确认与修复 (2026-09-10)

> 状态: 根因已确认; 数据 + 列默认值已修复 (16:13:17); 效应待下一轮管线验证。
> 关联: docs/v22-face-ceiling-probe-20260910.md (面上限探针) ·
> docs/subname-lstrip-fix-20260910.md (sub 名归一化修复) ·
> docs/session-handoff-20260910.md。

## 1. 现象

- #367 的 18-sub 面共拉入 **49,742 条评论**（RoverPetSitting 2,869 · DogAdvice 2,931 ·
  puppy101 2,825 · dogs 2,689 · Dogowners 2,471 · OpenDogTraining 2,147 · petsitting 1,777 …），
  comment_store.tsv 已建、FTS 可用（实测 `cancellation` 命中 195 · `rover` 命中 418）。
- 但 #367 的全部 162 条候选 `is_comment` 均为 **False**（探针 5 轮领取原始文件实证）；
  加 comment 型词后仍无产出。

## 2. 根因链（三层，按决定性排序）

### ① 水位列污染（决定性）
`comment_store.matched_at` 在 **49,742 / 49,742 行（100%）** 存的是**字面量两个单引号 `''`**，
不是空串。而评论匹配的水位条件是
`AND cs.matched_at = ''`（`product_match._match_comments` → `post_store.fts_match_comments`
L876 `if only_new: _sql += " AND cs.matched_at = ''"`）→ 断言恒假
→ **没有任何一条评论会被扫描**（无论词表含什么）。

来源：PG 迁移事故 f34470b 家族的**默认值污染** —— 该表 `matched_at` 的默认值是
`''''::text`（即"两个引号"这个字符串），INSERT 不带该列时即写入污染值。

### ② 写入路径持续制造污染
`upsert_comments`（`pipeline/post_store.py` L831-837）的 INSERT 列表为
`(comment_id, post_id, sub, author, body, url, kw, score, fetched_at)` —— **不含 matched_at**
→ 每条新评论入库即带污染默认值 → 一出生就被"永久标记为已处理"。
（对比：同类问题在 2026-09-09 已用"显式 `''` + `SET DEFAULT ''`"修过 `comment_id`；
`matched_at` 当时漏掉了。）

### ③ 池被 pending 堵住（次要，叠加效应）
上一轮探针遗留 **10 条未评分 pending** → `vibe_leads` 返回
`source_status=locked`、`posts=0`（"必须先把 pending 评完才能领下一批"）
→ 即使有候选也领不出来。探针 #2 已把那 10 条评掉（7 relevant / 3 irrelevant，
全部为**帖**），池恢复 `waiting`。（这 10 条的 found_at 跨 02:46→12:38 ≈ 0.9/小时
≈ 22/天，与帖侧 23/天 的估计交叉吻合。）

## 3. 修复（已执行 2026-09-10 16:13:17 +08）

```sql
BEGIN;
UPDATE comment_store SET matched_at = '' WHERE matched_at = '''''';   -- 49742 行
ALTER TABLE comment_store ALTER COLUMN matched_at SET DEFAULT '';     -- ''''::text → ''::text
COMMIT;
```

前后对照（实测输出）：

| 时点 | total | 脏值(两个引号) | 真空串 |
|---|---|---|---|
| BEFORE | 49,742 | **49,742** | 0 |
| AFTER | 49,742 | **0** | 49,742 |

列默认值：`matched_at | ''::text` ✓

**回滚**（如需）：
```sql
UPDATE comment_store SET matched_at = '''' WHERE matched_at = '' AND fetched_at < '2026-09-10 16:13:00';
ALTER TABLE comment_store ALTER COLUMN matched_at SET DEFAULT ''''::text;
```

## 4. 同类污染清单（本次未修，建议独立批次）

| 列 | 污染行数 / 总行数 | 备注 |
|---|---|---|
| `sub_monitor.last_observed` | 1,296 / 1,451 | 若有 `= ''` 比较则静默失效 |
| `sub_pull_state.paused_at` | 204 / 234 | 同上 |
| `product_keywords.removed_at` | 3,943 / 12,238 | 词表 removed 判定受影响面待查（status 列为主判据，故暂不阻塞） |
| `lead_pool.kw` | 397 / 300,692 | 归因统计口径 |
| `comment_store.{post_id,sub,author,body,url,kw}` 默认值 | 默认值污染 | INSERT 显式传值 → 不阻塞，但应随批次修默认值 |
| 其它（api_keys/delivered_log/job_queue/…） | 176 个默认值含引号 | 普查确认后统一迁移 |

建议：一次"**污染列普查 + 统一迁移**"（数据清洗 + `SET DEFAULT ''` + 写入路径显式传值），
避免下一个 `matched_at` 式静默失效。

## 5. 同日两个附带修复（记录）

1. **sub 名脏数据归并**：`eactivedogs`（`lstrip("r/")` 剥坏的死名，paused）↔
   `Reactivedogs`（非规范大小写，真实名 = `reactivedogs`）→ 统一为 **`reactivedogs`**：
   post_store 172 行 + comment_store 1,581 行重键；sub_monitor 删死行 + 活跃行归一；
   sub_pull_state 同；#367 清单归一。备份：`bak_20260910_post_store_reactive` /
   `bak_20260910_comment_store_reactive` / `bak_20260910_sub_monitor` /
   `bak_20260910_sub_pull_state` / `bak_20260910_product_sub_list`。
   未处理：`Wet_Shavers`（paused、0 语料、无任何订阅引用的孤儿条目）。
2. **词表类型误改已还原**：父 agent 加 comment 词时，误把 8 个帖侧词
   （`off app`/`getting paid`/`how much to charge`/`client management`/`double booking`/
   `extra fees`/`rover fees`/`booking fee`）改写为 comment 型（`product_keywords` 是
   "一短语一行、一 kw_type"）→ 已全部还原为原类型（tail ×5 / competitor ×3）。
   当前词表：tail 13 · competitor 6 · entity 1 · **comment 10**（探针新增的那批）。

## 6. 待验证 / 下一步

1. **等下一轮管线**（节奏约 30min；修复时点 16:13，上一轮 16:01）→ 统计评论候选数 +
   per-sub 分布 + `kw_type='comment'` 归因。
2. 抽样评分（**≤60 条**）→ 评论侧相关率 → 与帖侧合并出「帖+评」日供给 vs 承诺线
   （入池 200/天 · delivered 100/天）。
3. 预期：18k 评论 × 10 个 comment 词（实测 `cancellation` 195 / `rover` 418 命中）
   → 应有明显候选波；若 owner 侧评论噪声大 → 按 sub/词归因后收窄 comment 词集。
4. **观察期口径影响**：本修复会让评论候选首次入池，`pooled_today` 与
   compare_v22_observation 的锚点窗数字将被抬高 —— 时点已记（修复 16:13；
   基线 pooled_today=183 / stock=11 / delivered_month=51），报告须标注。

## 7. 口径更正（对早前结论）

- `docs/v22-face-ceiling-probe-20260910.md` 把"评论 0 产出"归因于"词表全为帖侧词"…
  **该归因不是根因**；根因是 §2① 的水位污染。已在该报告追加 addendum。
- 探针 #2 的 `PROGRESS.md` 称"部署端 `_match_comments` 用的是同一份 top-30 词表"——
  该结论读的是**陈旧的工作区副本**（`E:\WorkBuddy\2026-07-22-12-51-59\vibedollar_v2`，
  文件停在 08-26/08-27），不是权威仓库、也不是部署代码。权威仓库
  `pipeline/product_match.py` L279/L282/L422 是**分开取词**的：
  帖 `kw_type="post"`（limit 30）、评论 `kw_type="comment"`（limit 15），
  今日部署（lstrip 修复批次）已包含该版本。

## 8. 开启后的首波实测（16:32:09 轮）与质量判读

修复后第一轮管线（16:32:09）评论通道首次开火：

```
run_log: pipeline_sub  kws=18 matched=0 scored=0 pooled=2187
```

**候选波结构**（#367，18-sub 面，10 个 comment 词）：

| 分组 | 候选 | 占比 |
|---|---|---|
| 从业者侧（RoverPetSitting 697 · petsitting 451 · WagWalker 27 · DogDayCare 10 · Dogwalking 8） | 1,193 | 55% |
| 养狗人/训练侧（reactivedogs 366 · Dogtraining 288 · Dogowners 79 · OpenDogTraining 69 · DogAdvice 61 · puppy101 53 · DogCare 38 · dogs 33 …） | 994 | 45% |

按词：`the app` 872 · `my clients` 681 · `paying me` 288 · `meet and greet` 173 ·
`get paid` 72 · `book a walk` 44 · `cancellation policy` 35 · `charge extra` 16 ·
`cancellation fee` 4 · `payment reminder` 2。
折算 **≈312 候选/天**（帖侧 23/天的 13.6 倍，已越过 200/天入池线）。

### 相关率判读（实测）

| 样本 | 相关 | 率 |
|---|---|---|
| 批 1：reactivedogs **帖** ×10（已提交） | 1 | 10% |
| 批 2：DogAdvice **评论** ×10（已提交） | 0 | 0% |
| 分层随机：从业者侧评论 ×12 | **2** | **17%** |
| 分层随机：养狗人侧评论 ×12 | **0** | **0%** |
| 合计 | 3 / 44 | **≈7%** |

- 从业者侧的 2 条真信号样例：`petsitting` 固定工作日午间遛狗客户的排班处理（70）；
  `RoverPetSitting` 平台 app 卡顿 → 与客户互换真实号码的工具摩擦（55）。
- 养狗人侧 12 条中 **5 条是 Automoderator/版务模板**（全部由 `the app` 命中），
  其余是自己狗的花销/旅行/训练闲聊 —— 纯噪声。
- 折算：帖 6.4 相关/天 + 评论（全量 312/天 × 7% ≈ 22/天；仅从业者侧 170/天 × 17% ≈ 29/天）
  → **合并 ≈28-35 相关/天** vs pro 100/天 → 由"差 15×"收窄到 **约 3-4×**。

### 同轮清理（owner 批准，可逆）

1. **清单 trim 18 → 5**：只留从业者侧（RoverPetSitting · petsitting · WagWalker ·
   DogDayCare · Dogwalking）。依据：两个通道都证明养狗人/训练侧 0 相关
   （帖侧 54 候选 0 相关；评论侧抽样 0/12）。
2. **comment 词 10 → 14**：删 `the app`（872，多版务模板）/`paying me`（288，多养狗人花销）/
   `get paid`（72，成功故事）；加 `client cancelled` · `last minute cancellation` ·
   `booking request` · `deposit policy` · `prepayment policy` · `cancel on me` ·
   `raise my rates`（均为从业者运维短语，14 ≤ 匹配上限 15）。

### 一次操作失误与修正（如实记录）

- 清池时按 `kw_type='comment' AND status='new'` 全删（**2,255 行**，备份
  `bak_20260910_comment_wave1`）——**删过头**：其中含从业者侧 1,193 条有效候选。
  而评论 `matched_at` 水位已被该轮扫描置位 → 17:02 轮 `pooled=0`（不会自动重建）。
- 修正：`UPDATE comment_store SET matched_at='' WHERE lower(sub) IN (5 个从业者 sub)`
  → 4,870 行重置，使下一轮用当前 14 个从业者侧词重扫（重建干净波、且天然排除养狗人侧）。
  置位明细：RoverPetSitting 749 / petsitting 476 / DogDayCare 10 / WagWalker 27 / Dogwalking 8。

### 观察期口径影响（须在 compare 解读时标注）

- 16:13 水位修复、16:32 首波（+2,187 候选入池）、16:57 清池（-2,255）、17:03 从业者侧水位重置。
  这几步会让锚点窗的 `pooled`/`matched` 出现人工尖峰与缺口；与全库扫基线（26 万/24h）
  的量级对比不受影响（仍差两个数量级），但**逐日趋势解读需排除 09-10 16:00-18:00 这段**。

## 9. 干净配置下的重测（17:34:39 轮）——收窄后的真实天花板

清面（5 从业者 sub）+ 换词（14 从业者侧 comment 词）后，17:34:39 轮产出：

```
run_log: pipeline_sub  kws=18 matched=0 scored=0 pooled=1052
```

**per kw**（新词贡献用 ★ 标）：`my clients` 691 · `meet and greet` 172 ·
★`cancel on me` 46 · `book a walk` 43 · `cancellation policy` 37 · ★`booking request` 31 ·
`charge extra` 19 · ★`raise my rates` 6 · `cancellation fee` 4 · `payment reminder` 3
（★ 合计 83；`client cancelled` / `last minute cancellation` / `deposit policy` /
`prepayment policy` 命中 0 —— 语义太窄，下轮可替换）

**per sub**：RoverPetSitting 601 · petsitting 424 · WagWalker 16 · Dogwalking 7 · DogDayCare 4
→ **1,052 候选 / 7d ≈ 150/天**（帖侧 23/天 的 6.5 倍；纯从业者侧，无养狗人噪声）

### 相关率（随机 12 条判读）

| 强度 | 条数 | 样例 |
|---|---|---|
| 强相关（≥60） | **3 / 12 = 25%** | `petsitting`「Booking software is a lifesaver… I use Scritches」（已在付费使用排班软件＝换用信号，85）；`RoverPetSitting`「一周的活要清理屎尿，想收双倍，打算在 meet-and-greet 就讲清」（70）；「像仓鼠轮，无法拒绝老客户，日托+上门排满」（60） |
| 中等（45-59） | 3 / 12 | 客户沟通期望管理、平台封号对已订客户的影响、客户不配合导致损坏 |
| 不相关 | 6 / 12 | 2 条版务模板、互怼/吐槽、业务闲聊（无诉求） |

→ 保守口径（仅强相关）**25%**；含中等 **50%**（样本 n=12，需更大样本收紧）。

### 帖+评合并投影（dog · 5 从业者 sub）

| 通道 | 候选/天 | 相关率 | 相关/天 |
|---|---|---|---|
| 帖 | 23 | 27.8% | 6.4 |
| 评论 | 150 | 25%（保守）~50%（含中等） | 38 ~ 75 |
| **合并** | — | — | **≈44 ~ 81/天** |

**vs pro 承诺线（交付 100/天）→ 约 1.2-2.3× 缺口**（此前帖侧口径判断为 15×）。
含义：dog 这类"有专业从业者社区"的垂直，**在评论通道打开后已接近可承诺区间**；
再补 2-3 个相邻从业者 sub（宠物照护/寄养/上门喂养服务类）或继续换词，可能达标。
（仍是 7d backlog 折算的稳态估计；每日新增语料的实测需观察 1-2 个自然日确认。）

### 下一步

1. 官方评分样本 40-60 条（claim+score，受 pending≤10 锁：10 条一轮）→ 收紧相关率估计 +
   给词表回灌 avg_score 信号。
2. 用上述数字写交付评估 **#367 工作示例**（承诺 200 pooled / 100 delivered vs 现实投影）。
3. 面扩张候选：PetCare/PetBoarding/PetDaycare/上门喂养类（当前 5 pro sub 只占 150 候选/天）。

## 10. 官方评分样本 + 两条"封顶"结论（2026-09-10 18:0x）

### 10.1 官方评分样本（40 条，4 批 × 10，claim 顺序）

| 批次 | 主要 sub/语境 | 相关 | 率 |
|---|---|---|---|
| 1 | Dogwalking/DogDayCare（运营体系讨论） | 6 | **60%** |
| 2 | petsitting（含平台方贴/vendor 内容） | 3 | 30% |
| 3 | petsitting（闲聊为主） | 1 | 10% |
| 4 | petsitting（责任/合同类） | 4 | 40% |
| **合计** | | **14** | **35%** |

高分样例（真实可交付内容，均为从业者运营诉求）：
「Booking software is a lifesaver… I use Scritches」(85) ·「每周用 Zelle 发付款请求, 现在即时到账」(90) ·
「书面 intake/取消/门禁政策 + 单一日历 + 固定服务窗口 + 行驶半径上限」(90) ·
「按社区与星期分组老客户, 给每位 walker 划区」(90) ·「客户在 meet-and-greet 前 e-sign terms of service」(80)。
噪声源：平台方(vendor)自述功能贴、版务模板、养狗人闲聊、互怼。

### 10.2 封顶结论①：面（sub）已穷尽

catalog 精确核对（27,637 行）：宠物服务**业务**社区只有 `RoverPetSitting`(66.9k) 与
`petsitting`(17.1k)；`WagWalker`/`Dogwalking`/`DogDayCare` 为小型补充；
`AskVet`(316k)/`vet`(38k) 是兽医职业、`dogswithjobs`/`Petloss`/`BackpackingDogs`/`dogs` 等为
养狗人侧 → **无相邻从业者面可扩**。

### 10.3 封顶结论②：词面同样封顶（机制：URL 去重）

第二轮词优化（删 4 个 0 命中窄词，加 `booking software`/`payment request`/`terms of service`/
`my rates`/`double booked`，comment 词保持 15 个）+ 重置从业者侧水位 → 18:05 轮重扫后：

- 新词**确实命中**（实测预测：`my rates` 138 · `terms of service` 14 · `double booked` 8 ·
  `booking software` 5 · `payment request` 4）；
- 但池内候选**总数不变**（1,012 new）——因为 `lead_pool` 有唯一索引
  `uq_lead_pool_sub_url (sub_id, url)`：**一条评论最多占一行**, 加词只改**归因**
  （池内出现 `my rates` 61 行、`terms of service` 5 行、`double booked` 4 行、`booking software` 1 行）。
- 含义：**候选数上限 = 命中任一词的"唯一评论数"**，不由词表大小决定。当前 5 个从业者 sub 的
  评论语料已被现有运营词集基本收干（未匹配剩余 3,747 条不含这些词）。
  → 想再抬量只能靠 ① 更泛的词（相关率下降）或 ② 更大的面（本垂直没有）。

### 10.4 dog 垂直的最终供给读数（干净配置）

| 通道 | 候选/天 | 相关率 | 相关/天 |
|---|---|---|---|
| 帖 | 23.1 | 27.8% | 6.4 |
| 评论 | 150.3 | 35%（14/40） | 52.5 |
| **合计** | **173.4** | ~34% | **≈59** |

vs pro 承诺线（交付 100/天）：**缺口 ≈1.7×，且两侧杠杆（面 / 词）均已封顶** →
交付评估结论 `status=shortfall`, `gap_reason=supply_ceiling`
（详见 `docs/delivery-assessment-367-worked-example-20260910.md`）。

## 11. 两个操作型坑（agent/skill 必读，今天各踩一次）

### 11.1 同一短语不能同时做帖词与评论词 —— 后写的会覆盖 kw_type
`product_keywords` 是 **(product_id, kw) 唯一**，一个短语只有**一个** kw_type。
用 `vibe_keyword_add_batch` 先加 `first customers`(tail) 再加 `first customers`(comment)
→ 该行 kw_type 被改写为 comment，**帖侧当场失去这个词**（返回文案是"词已存在 — 已恢复为
active (保留原 source)"，不会提示类型被改）。
- 今日两次实例：① dog 面误把 8 个帖侧词改成 comment（已还原）；② #371 建号时 4 个词
  跨批次重复（已还原为 tail）。
- 正确做法：**帖/评论两套词表必须用不同短语**；若必须复用，先按最终类型一次写入，
  并在 `vibe_keywords` 复核 `kw_type` 分布。

### 11.2 评论水位 `comment_store.matched_at` 是**全局**的（非按产品）
一条评论被**任何**产品扫中过就会被置位，之后其它产品不会再扫到它（`only_new` 只取
`matched_at=''`）。含义：
- 新订阅若与既有订阅共享 sub 面，评论通道可能"看起来没料"——实际是被别的产品先扫走了；
- 需要重扫时只能用 `UPDATE comment_store SET matched_at='' WHERE lower(sub) IN (...)` 重置
  （本日对 dog 面做过两次：4,870 行）；
- 另因 `lead_pool` 唯一索引 `uq_lead_pool_sub_url (sub_id, url)`：**一条评论在一个订阅下
  只占一行**，加词只改归因、不增候选数（§10.3）。

### 11.3 匹配上限会静默丢弃新词
帖词取 top-30、评论词取 top-15（按写入顺序）。词表超过上限时**新加的词可能根本不参与
匹配**（今天 dog 面曾出现 comment 词 19 个 > 15 的情况）。加词前先确认总数在上限内。




