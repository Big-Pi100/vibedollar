# sub 400 隔离重建 —— "0% 交付"到底卡在哪一环 (2026-09-22)

> 结论: **卡在搜索面 (sub 清单), 不在判分**。400 的 4 个在役词 × 3 个 sub 只能凑出 **12 条候选**,
> 而语料里 r/RoverPetSitting 有 **2,091** 帖、r/petsitting 有 **904** 帖 —— 一个都不在清单里。
> 次要问题两条: sd 的 `demand_side`/`demand_pain` 写的是**宠物主**(那是遛狗人的客户, 不是本产品买家),
> 以及这口池子里 **73% 的行是我们自己的探针**(账面数字不可读)。

## 1. 方法 (可自证)

- **隔离**: 全程只读测量 —— 候选面用 `post_store.fts_match(kw, subs=…)` 复现管线第一步;
  盲判包只放帖子原文 (无历史判定/分数/理由), 不进任何凭据。
- **自证**: 跑前跑后 `scripts/blind_audit.py snapshot --sub 400` + `diff`
  → `[PASS] 盲测窗口内该范围 (sub 400) 无任何写入` (唯一的全局变化是我自己加的 9 个词, INFO 桶)。
- **盲判**: 两轮独立 subagent (52 + 51 条), 只读 `judge_prompt.md` 与输入 JSON, 不上网不调 API。
- **口径**: 产品相对 (买家 = **自己经营的独立遛狗人/宠物看护者**); 形式不是判据。

## 2. 诊断: 三层, 逐层有证据

### 2.1 池子被自己的探针污染 (先修"尺子")
`sub 400` 已判 156 行里:

| 来源 | delivered | rejected |
|---|---|---|
| **探针** (reason 含 `G1-G8 contract probe` / `probe:` / `guard` 等) | 4 | 110 |
| 真实判定 | 4 | 35 |
| 空理由 (素材适配器假判定, 见同日另一份报告) | 1 | 2 |

账面交付率 9/156 = **5.8%**; **真实行**只有 4/39 = **10%**。也就是说这个数字之前根本不可读 ——
排序、调参、判断"是不是市场难"都建立在一把被污染的尺子上。

### 2.2 搜索面被 sub 清单饿死 (主因)
`scripts/project_funnel.py` 新增的 **[8] 清单外流失率** 实测:

| 配置 | 候选面 (去重) |
|---|---|
| 现行: 4 个在役词 × 3 个清单 sub | **12** |
| 只换清单: 同样 4 个词 × 5 个新 sub | **59** |
| 只换词: 11 个词 × 原 3 个 sub | 23 |
| 全换: 11 个词 × 5 个新 sub | **164** |

在役词在**全语料**命中 348 条, 清单内只有 63 条 → **流失 82%**; 流失的命中集中在
`r/sideproject` / `r/petloss` 之类外围 sub, 而需求真正所在的 `r/RoverPetSitting`(2,091 帖)
与 `r/petsitting`(904 帖) **压根不在清单里**。

### 2.3 sd 配错人
现网 `sd_json`: `demand_side = "pet owners who need their dogs walked or pets sat"` (49 字),
`demand_pain` 是第一人称**宠物主** ("我受够了我家遛狗人忘了我预约的时间")。
本产品的买家是**遛狗人自己**。唯一写对的是 `core_friction` (单人靠日历+短信管不过来)。
→ sd 反向会同时制造**假阳** (把宠物主帖当买家) 与**假阴** (把遛狗人的经营痛点判成无关)。

## 3. 盲判测量 (103 条候选, 两轮独立)

**总: relevant 14 (14%) / borderline 24 (23%)**。

### 3.1 按词 (n / relevant / borderline)

| 词 | n | relevant | borderline |
|---|---|---|---|
| `pet sitter software` | 3 | **3 (100%)** | 0 |
| `pet sitting software` | 4 | **3 (75%)** | 0 |
| `scritches` (竞品) | 3 | **2 (67%)** | 0 |
| `get paid pet sitting clients` | 6 | **3 (50%)** | 1 |
| `pet sitting app` | 6 | 1 (17%) | 1 |
| `pet sitter schedule` | 6 | 1 (17%) | 0 |
| `recurring walks` | 6 | 1 (17%) | 2 |
| `dog walking app` / `dog walker scheduling` / `get more dog walking clients` / `dog walking clients` / `pet sitting business` / `dog walking rates` / `dog walker app` / `rover alternative` | 各 6 | **0** | 0~3 |
| `time to pet` (竞品, 251 命中) | 6 | **0** | 3 |
| `dog walking schedule` / `cancel policy pet sitting` / `pet sitting invoice` / `pet sitting scheduling app` | 3~6 | **0** | 1~2 |

**分组看才稳** (单词 n=6 的 0 分不能单独定罪):

- **软件意图组** (找 software/app/invoice): 9/30 = **30%**
- **排期痛点组** (schedule/recurring): 2/34 = 6%
- **生意/客户/价格组** (clients/business/rates): 3/36 = 8%

→ **买家出现在"在找这类软件"的词上, 不出现在"在聊这门生意"的词上**。
这也解释了为什么 `time to pet` 251 条命中全噪声: 提到竞品≠想换 (样本里 2 条只是在求邀请码)。

### 3.2 按 sub

`r/petsitting` 10/49 (20%)、`r/RoverPetSitting` 4/44 (9%)、`r/Dogwalking` 0/8、
`r/DogDayCare` 0/1、`r/WagWalker` 0/1 —— 需求确实在最大那两个 sub 里。

### 3.3 真实行的旧判定 vs 盲判
旧 delivered 只有 1/4 站得住; 旧 rejected 9 条里 1 条翻案 —— 样本太小 (n=13) 不足以证明
判分错, **恰恰说明"判分环节"不是主因**: 同一个判官对同一批帖的结论与盲判基本一致。

## 4. 重建与线上验证

| 环节 | 改动 | 凭据 |
|---|---|---|
| sd | `demand_side` 改成"独立/单人遛狗人与看护者 (含刚起步的) + 问同行怎么做的 + 招募自家首批客户"; `demand_pain` 改成第一人称遛狗人 (点名 Time To Pet / PetPocketbook / Precise Petcare / Rover app); 明确把宠物主列为 out-of-scope | `vibe_sd_update` 四段 ≤800 字, 未截断 |
| sub 清单 | 3 → 5: 加 `RoverPetSitting`、`petsitting` (都是 `in_pool`) | 语料帖量 2,091 / 904 |
| 词表 | 加 7 个**测出买家**的词 + 2 个软件意图词 (`dog walker app` / `pet sitting scheduling app`); **不加** `time to pet` 之类 0 命中的大面词 | §3.1 精度表 |

**线上验证** (与 30 分钟调度同一入口 `product_match.run_product_pipeline`):

```
跑前: 池={'delivered': 9, 'new': 2, 'rejected': 147} 在役词=12
管线返回: {'ok': True, 'kws': 11, 'matched': 93, 'pooled': 93}   耗时 2.5s
跑后: 池={'delivered': 9, 'new': 95, 'rejected': 147}
```

一次 tick 入池 93 条 (此前整周只有 12 条候选面)。候选来自 r/RoverPetSitting / r/petsitting,
是遛狗人自己的帖子 —— 这正是此前一个都拿不到的那批人。

## 5. 跨产品对照 (不是 400 一个产品的毛病)

同日对 7 个订阅跑 `project_funnel` 的新 [8] 环节:

| sub | 清单 | 在役词 | 全语料命中 | 清单内命中 | 流失 | 交付率 |
|---|---|---|---|---|---|---|
| 400 WalkLoop | 3→5 | 4→12 | 348 | 63 | 82% | 6% (真实 10%) |
| 355 vibedollar | 12 | 26 | 171,499 | 31,708 | 82% | 47% |
| 342 Focusmate | 20 | 42 | 45,090 | 2,097 | 95% | 36% |
| 359 Boardable | 20 | 5 | 21 | 1 | 95% | 1% |
| 286 LeadSleuth | 20 | 25 | 14,613 | 3,274 | 78% | 1% |
| 289 GummySearch | 20 | 32 | 72,156 | 7,343 | 90% | 0% |
| 278 vibedollar(comp) | 20 | 19 | 17,581 | 3,794 | 78% | 0% |

⚠️ **流失率不能单独当判据**: 355 也流失 82%, 但它在清单内仍有 **31,708** 条命中 (清单够大);
400 清单内只有 **63** 条。**要同时看绝对量** —— 卡人的是"清单内绝对命中数太小"。
359 是另一极: 在役词在全语料只有 21 条命中 (词本身太窄), 它的 1% 是**词面**问题, 不是清单问题。

## 6. 次序结论 (这次实测量出来的)

**先扩清单 → 再选词 → 判分放最后看**。理由: 400 的词本身并不差 (`pet sitting software`
精度 75%), 是清单把它们饿死了; 反过来, 词差的情况 (359 在役词全语料仅 21 命中) 是先扩清单
也救不了的 —— 所以 [8] 要**两个数一起看** (流失率 + 清单内绝对量), 缺一个就会指错环节。

## 7. 待办 / 已知边界

- **召回杠杆 (记录, 不默认打开)**: 领域词 (`get more dog walking clients` / `pet sitting business` /
  `dog walking clients` …) 召回面大 (合计 ~250 条) 但盲判精度 ≤5%。若 agent 想要量, 可自行加回 ——
  但要知道自己拿到的主要是 borderline, 不该按 relevant 计。
- **探针污染**: 本次把"探针行写进客户订阅的池子"这件事量化了 (73%)。约定: **探针/契约测试不要写在
  客户订阅上** (见 `core/08` 同日新增条)。存量 114 行未删 (删除历史需 owner 明确要求), 但
  **读指标时必须先按 reason 过滤**。
- **新面只承接到盲判这一步**: 93 条新候选能不能变成交付, 取决于客户自己的 agent 判官;
  本次不改它的判分逻辑 (服务端零语义), 只把面给它铺开。
- **残留 (故意不修)**: `dog walking app` 与 `dog walker scheduling` 两个在役词的
  `avg_score` 仍是 **-30** —— 那是**旧 sd (宠物主口径)** 下的判定累积出来的降权分。
  换 sd 之后它不再代表词的性质, 但**服务端不替 agent 重写** (写了就是服务端替 agent 做决策,
  违反 core/01「模型层分工」)。处置留给 agent: 读 `vibe_keywords` 时把这两条当**陈旧证据**,
  或在下一轮按新口径的命中重新评估。同族的"伪造行"我修了 (`material-score-fake-verdict`),
  区别在于: 那些行**根本没有判定**, 而这些行是**真判了、只是判错了依据**。
- `body` 在语料侧约 1,500 字符处被截断, 盲判有 5 条正文为 `[removed]` —— 输入数据限制, 已如实标注。
