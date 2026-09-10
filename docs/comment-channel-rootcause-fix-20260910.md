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
