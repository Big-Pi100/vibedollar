# Jev 影子评测 (2026-09-21) —— 结论: 可用于判定, 前提是**必须带订阅的产品上下文**

> 触发: owner 给 key, 要求研究官方 skill 并在本项目用起来; 首轮评测发现异常, 手工审计时
> **查出评测本身的错**, 修正后结论反转。全过程留在这里, 包括我错在哪。

## 0. 已就位

| 项 | 状态 |
|---|---|
| API 访问 | ✅ `TYPESAFE_API_KEY` 已写入 `/opt/vibedollar/.env` (不入库) + 本地 `_tools/.ts_key` |
| 官方 skill | ✅ `.claude/skills/typesafe-ai/` (SKILL.md + MIT LICENSE); `.claude/` 按项目策略 gitignore |
| 官方 SDK | ✅ `typesafe-sdk 0.7.0` (本机 + 服务器 venv) |
| 评测器 | ✅ `scripts/jev_eval.py` (只读 PG; **带产品上下文**的 v3) |
| ⚠️ 官方安装器 | `npx skills add …` 本机跑不了: `skills@1.7.0` 要求 node ≥ 22.20, 本机 v18.20.1 |

接口形状 (实测): `POST https://api.typesafe.ai/v1/systemone`, `{state, model:'jev-latest', questions}`;
`Noul→{noul}` / `Score→{score,confidence,probabilities,legend}` / `Choice→{choice,...}`;
**`Score.criteria` 必须是数组** (2–10 级, level=下标, 可落在两级之间)。

## 1. 我错在哪 (这轮最有价值的部分)

**v1/v2 把 30 个订阅的产品混在一个桶里评**, 而且问句是写死的「这个帖子适合一个给创始人导流的服务吗」——
等于拿 **vibedollar 自己的产品**去判**别人的订阅**的线索。实测那一批样本覆盖 **30 个不同订阅 / 30 个不同产品**
(DapDip / Hurdlr / Niche Academy / 电动剃须刀 / 美甲机 …)。

后果: 一致率只有 **0.60–0.64**, 而我据此写下了「**我们的标注比模型脏**」——**这个结论是错的**, 已在本次修正。
看到「Nail tips?」「First diy manicure. Need help」被标 relevant 就断言标注脏, 其实它们属于美甲类**客户订阅**, 
对那个产品来说就是需求帖; 是我用错了产品的尺子。

**生产里的判定本来就带这层上下文**: `score_batch.py` 会读 `sd_json`、服务端评分注入 `[SUPPLY/DEMAND STRUCTURE]`。
是我的评测漏了。教训写进 `docs/core/08` 事故时间线。

## 2. 修正后的数字 (v3: state 带 product + supply/demand 四段 + post)

样本: n=80 (relevant 40 / irrelevant 40, 按 **(lead_id, sub_id)** 去重, 各取有意判定且正文>400 字符)。

| 规则 | 一致率 | TP | FP | TN | FN |
|---|---|---|---|---|---|
| `noul >= 0.5` | **0.825** | 26 | **0** | 40 | 14 |
| `score >= 2.4` (=60/100) | 0.812 | 26 | 1 | 39 | 14 |
| 两者都要 | 0.800 | 24 | 0 | 40 | 16 |

- 时延: **中位 290 ms / 均值 301 ms** (2 个问句一次调用; 生产判定每条要喂 ~1.5–1.7k token 的 LLM)
- **`noul` 规则 FP = 0**: 我们标为无关的 40 条, 它**一条都没误判成买家** —— 精度极好
- 14 条 FN (我们标 relevant / Jev 判无关) 逐条看, 大多是**里程碑/发布/招 beta**类:
  「My new app was featured by Apple (0.21)」「Built a self-serve seat booking platform (0.15)」
  「My first Saas… (0.09)」「reviews are still the fuel (0.06)」「How do I get my first few beta users? (0.10)」
  —— 按我们自己的口径 (发布/招募 = irrelevant) 这些**本该是 irrelevant**, 所以 FN 里相当一部分是**标签可疑**,
  而不是模型的错。

## 3. 结论

1. **Jev 可以直接用在「判定」这一步** —— 带产品上下文时与现有标签一致率 82.5%, 且**零误放**(FP=0), 290ms/条。
2. **代价与边界不变**: 它只出 verdict + 概率, **草稿与 reason 仍走 LLM**; 它是 System One 决策层, 不生成文本。
3. 概率校准好 → 可做官方 skill 的 `confidence-routing`: 高置信自动放行, 中间带才交给 agent (连 reason 一起)。
4. 我们**自己的标签仍有噪声**(FN 里那批里程碑帖), 但这是**次要问题**: 它影响的是评测基准的精度, 不影响接入。

## 4. 人工 gold set (50 条, 盲审) —— 最终数字

做法: 按 **(lead_id, sub_id)** 抽样 50 条 (25/25 分层), **每条都把该订阅的产品描述与人群摆在眼前**, 
我逐条判定 (审的时候**看不到**历史标签, 避免锚定), 记录 11 条低置信。
固件: `scripts/jev_gold50.json` (判定) + `scripts/jev_gold_eval.py` (复跑); 抽样 SQL 见评测脚本。

| 对比对象 | 一致率 | TP | FP | TN | FN |
|---|---|---|---|---|---|
| **Jev (`noul>=0.5`) vs gold** | **0.840** | 13 | 4 | 29 | 4 |
| ↳ 只算高置信 gold (n=39) | **0.897** | 13 | **0** | 22 | 4 |
| Jev (`score>=2.4`) vs gold | 0.780 | 13 | 7 | 26 | 4 |
| **历史标签 (我们) vs gold** | **0.760** | 15 | **10** | 23 | 2 |

- **Jev 比我们的历史标签更准** (0.840 vs 0.760), 在高置信 gold 上到 **0.897 且 FP=0**。
- **我们的标签偏宽**: FP=10 / FN=2 —— 把 10 条其实不对的帖子判成了 relevant (里程碑/纯讨论/发布), 
  这与之前「相关率虚高」的观察一致。
- 时延中位 **304 ms**。

### 4.1 Jev 的错在哪 (可解释、可通过问句修)

| 类 | 例子 | 判定 |
|---|---|---|
| **漏掉 vibedollar 最想要的那类** | sub 355「How do I get my first few beta users?」0.20、「How do you market a physical product with basically zero ad budget?」0.28、「how are you actually supposed to market a b2b saas」0.13 | ⚠️ **我的指令把它排除了**: `answer_no_when` 里写了「recruiting testers…」→ 把「问怎么拿到第一批用户」误伤成「招测试」。**下一版必须区分「问怎么获客」vs「招募测试者」**, 并把「marketing/get customers 的泛问」明确列入 yes |
| 介于两者之间 (gold 低置信) | sub 351 Creme「best app builder for a non dev」0.88、「How are people shipping so fast?」0.82; sub 301 Well Copy 0.74 | 这几条我标了低置信 —— 换个角度 Jev 可能是对的 (非技术创始人要造 app, 正是 Creme 的 ICP)。**需要用更多标注定论** |

**这正是官方 skill 说的迭代方式**: 「把判定写进 instructions、可能答案写进 criteria、一个问句一个窄判定」——残差集中在**问句设计**, 不是模型能力。

## 5. 问句迭代 (同一份 gold set, 四版对比) —— 「改问句」这步的结论

按 §4.1 的建议改问句并复跑**同一份** gold set:

| 版本 | 一致率 | 高置信段(n=39) | TP | FP | TN | FN | 结论 |
|---|---|---|---|---|---|---|---|
| **v1 简版** (产品相对: 「作者是这个产品的潜在买家吗」) | **0.840** | **0.897** | 13 | 4 | 29 | 4 | **最简单的最准** |
| v2 (问「作者是不是在为获客发愁」= **vibedollar 相对**) | 崩 | — | — | — | — | — | ⚠️ **把 12 条本来判对的打翻** (Hurdlr 记账帖 0.9→0.04)。这是 §1 那类错误的**复现**: 问题写在**产品相对**还是**我方相对**上, 差之千里 |
| v3 (产品相对 + 收紧「广播 vs 求助」排除项) | 0.820 | 0.872 | 12 | 4 | 29 | 5 | 无增益 (还略降) |
| **v4 两问并行 fan-out** (`is_buyer` **或** `acquisition_ask`) | 0.820 | — | **17** | 9 | 24 | **0** | **召回 100%** (一条不漏), 代价 FP 4→9 |
| 参考: 历史标签 | 0.760 | — | 15 | 10 | 23 | 2 | |
| 参考: `score>=2.4` | 0.780 | — | 13 | 7 | 26 | 4 | |

**结论 (三步都验证过了)**:

1. **单纯磨问句到顶了**: v1 的朴素问法最好 (0.840 / 高置信 0.897 / FP=0)。后续两版改写都没赢过它。
2. **想要「一条不漏」必须换架构**: v4 把两个**独立**问句并行问、代码 OR 起来 → **FN=0**, 但 FP 上升。
   这正是官方 skill 的 `speculative fan-out` + `confidence-routing` 该用的地方。
3. **所以正确的形态是级联, 不是继续改问句**:
   - `acquisition_ask` (通用, 高召回) 当**第一级筛子** → 不漏;
   - `is_buyer` (产品相对, 高精度) 当**第二级确认**;
   - **两个问句分歧的那批 (A≠B) 交给 agent 复核** —— 一致的那批机器直接定。
   分歧带大小可在 v4 数据上标定; 对我们这种「承诺交付量」的产品, **漏掉 (FN) 比误放更贵**, 所以操作点应偏召回。
4. 剩余误差仍集中在两类: ① 我们的历史标签偏宽 (FP=10); ② 泛化「怎么营销」类帖子模型读得偏保守 —— 
   这属于**操作点选择**, 不是模型缺陷。

## 6. 归属已定 (按原则, 不再讨论)

2026-09-21 owner: 「还是要确定原则 —— agent 与服务端分离的原则」。已定稿写入
**`docs/core/01-architecture.md` §「模型层分工原则」** (八条 + 边界测试), 并在 `08` §3.8 与 §4「明确不做」登记。

对本项目即: **Jev 是判定模型 → 归消费方**, 落地形态 = **技能包脚本/适配器** (`score_batch.py --engine jev`, 客户自己的 key),
**不是服务端服务**。服务端只欠两件小事: 摊开证据 (已有) + 契约上能收 `confidence` (小改)。

## 7. 真实待判数据上的影子跑 (2026-09-21, n=28, 我盲审后交回)

背景: 355 当天入池 975 条 (一个新词 `first user` 贡献 942, 01:09 从 app 界面手动添加)。
我按 skill 流程领了一批 (28 条, **计费 0**: `charged_items=0`, 钱包 ¥37.08 未动), **先自己盲判**, 再跑 Jev 对照。

### 7.1 我的判定 (355 自己的产品口径)

- **relevant 4 / 28 = 14.3%**;交付行 166 → **170** (与 relevant 数一致)。
- 按词: `first user` **4/25 = 16%**;`first customers` **0/3**。
- 参考同类词历史交付率: `f5bot` 60% / `early adopters` 32% / `how to get first users` 25% / `beta users` 9.6% /
  `pre-launch` 9.5% → **`first user` 属"半噪声"档**: 能用, 但不优。

### 7.2 Jev vs 我 (⚠️ 这轮指标读法很关键)

| 规则 | 一致率 | TP | FP | TN | FN | 精确率 | 召回率 |
|---|---|---|---|---|---|---|---|
| 两问 OR | 0.821 | 4 | 5 | 19 | 0 | 44% | **100%** |
| 只 `is_buyer` | **0.893** | 1 | **0** | 24 | 3 | 100% | 25% |
| 平凡基线 (全判无关) | 0.857 | 0 | 0 | 24 | 4 | — | 0% |

- **正例只有 14%, 所以"一致率"是误导性指标** —— 全判无关就有 0.857。`is_buyer` 的 0.893 只比它高 3.6 个点,
  而它的**召回只有 25%** (4 条 relevant 只认出 1 条)。**别用一致率挑模型, 用精确率/召回率。**
- **两问 OR 才是这轮有用的那个**: 召回 **4/4 = 100%**, 代价 5 个 FP。
- **升级带 (两问分歧) = 8/28 = 29%** —— 这就是 confidence-routing 要交给 agent 复核的比例 (71% 机器直接定)。

### 7.3 OR 的 5 个 FP 全是同一个模式 (可修)

`acquisition_ask` 把两类**不是买家**的帖子也算成了"在求获客":
  · **招募自家首批用户**: 「We are looking for our first users」(p2=0.62)、「Three college students just launched…
    looking for our first users」(p2=0.83)
  · **只问别人的经历 / 讨论**: 「Which social platform brought **your** fintech its first 100 users?」(0.77)、
    「First 100 users vs first paying user?」(0.76)、「I spent 6 weeks answering questions…」(0.53)

→ 修法与 §4.1/§5 同款: 给 `acquisition_ask` 的 `answer_no_when` 补两条
(**招募自家测试者/首批用户**; **只问别人经历、自己没有诉求**), 再用同一批样本复跑。
**生产形态确认**: `acquisition_ask` 当召回筛子 → 分歧带交 agent;`is_buyer` 单独用召回太低, 不能当唯一判据。

### 7.4 池子重复: **纠正** —— 不是「同帖重复入池」, 是「同一文案的多个不同帖」

⚠️ **上一版这个判断是错的, 特此撤回。** 我按标题/正文相同就断言"同一帖重复入池", 查了 url 才发现:

```
4237707  .../comments/1wllv7e/tell_me_what_your_startup_does_…/
4237708  .../comments/1wllkz4/tell_me_what_your_startup_does_…/     ← post id 不同
4238573  .../comments/1v5z95o/5_linkedin_automationoutreach_tools_compared/
4238574  .../comments/1v59x8a/5_linkedin_automationoutreach_tools_compared/   ← post id 不同
```

**它们是不同的 Reddit 帖 (不同 post id / URL), 只是文案逐字相同** —— 同一作者重复发, 或同文案跨帖搬运。
**URL 级去重是好的**: 全库 `(sub_id, url_hash)` 重复组 = **0**。

真正的两层问题 (这才是要处理的):

| 层 | 现状 | 证据 |
|---|---|---|
| **帖子候选没有内容指纹** | `body_hash` 文档写明"**只对评论候选写**"(`mcp_server.py:532`); 帖子候选用 url_hash 去重 | 同 sub 同 body 组 **18**, 多出 **238 行** |
| **`thread_dup_hit` 列存在但从未写过** | 全库 109,989 行**全部为 NULL** —— 列/索引/`sub_safety` 登记都在, 就是没有写入方 | `SELECT COUNT(*) … WHERE thread_dup_hit IS NOT NULL` = 0 |
| **跨 sub 同文案完全不去重** | 同一文案被搬进 5 个 sub 就是 5 条候选 (判 5 次、计 5 次费) | 跨 sub 同 body 组 **59** |

样本可读性: `r/buildinpublic` 的「Drop your app/SaaS, I'll try them out」同一段话出现在 5 个不同 thread;
`r/RoverPetSitting` 同一段「today I have been deemed the rover police」是 3 个不同 post id。

**处理建议 (按「给证据不给决定」的原则)**:
1. **同 sub 内同 body 的帖子候选**: 把评论那套 `(sub_id, body_hash)` 去重推广到 thread 候选 ——
   这属于把**已写明的意图**补齐 (评论侧已有索引 `idx_lead_pool_comment_bodyhash`), 不是新语义;
2. **跨 sub 同文案 (59 组)**: **不静默去重** —— 在候选里带 `dup_of` / `dup_n` 证据, 由 agent 决定判不判
   (不同 sub 可能是不同受众, 也可能就是同一个人 spam; 这是判断, 不是机械规则);
3. 待确认: 那 18 组同 sub 同 body 是**去重上线前的存量**还是**某条插入路径绕过了** —— 需再看写入路径。

### 7.4b (原判断, 保留作对照)

本轮 28 条里**至少 2 对是同一条 Reddit 帖的两次入池** (id 不同、标题与正文完全相同):
`4238573/4238574`、`4237707/4237708` — 相当于本轮 **14% 是重复条目** (重复评审 = 白花钱与白花注意力)。
待查: `url_hash` 为何不同 (URL 变体?) 或入池去重没覆盖的路径。**尚未修**。

### 7.5 owner 口径裁定 (2026-09-21) —— 我原来的判定**过严**

owner: 「招募自家测试者/首批用户;只问别人经历 **不等于** 自己没有诉求, 最大的可能是**自己面临同样的问题, 
在寻找解决方案**。」

我原先照搬的口径 (招募/发布 = irrelevant) **是错的**。改正后重算同一批 28 条:

| 口径 | 我的 relevant | Jev vs 我 | 精确率 | 召回率 |
|---|---|---|---|---|
| 我原先 (过严) | 4/28 = 14.3% | 0.821 (FP=5 FN=0) | 44% | 100% |
| **owner 裁定后** | **8/28 = 28.6%** | **0.893 (TP=8 FP=3 TN=17 FN=0)** | **73%** | **100%** |

- 已交的 4 条按裁定 `override=true` 覆盖 (`overridden=4`, 交付 170 → **174**);
- 新问句已写进 `score_batch.jev_questions()` (两条排除项移除 + "问别人怎么拿到首批用户" 进 yes);
- 剩余 3 条分歧里, `4237709`("拿到第一个付费用户, 想接下来 10 个") 按同一逻辑**也可能是正例** ——
  即 Jev 可能又对。

> ⚠️ **这是第 4 次「分歧最终指向口径, 而不是模型」**: 丢产品上下文 → 问句我方相对 → 问句过严 → 口径过严。
> 真正缺的不是模型能力, 而是 **vibedollar 自己的「相关性口径」书面定义** (什么算买家)。
> 在它写下来之前, 任何模型对比都只是**口径测试**。这也解释了为什么历史标签里 `beta users` 只有 9.6% 交付率
> —— 不是那批帖没需求, 而是**口径把它们判掉了**。

## 8. 下一步

1. ✅ **已完成**: 50 条带产品上下文的盲审 gold set + 复测 (见 §4)。
2. **改问句** (最高优先级, 只改 `instructions`/`criteria`, 不碰模型): 区分「问怎么获客」与「招募测试者」; 
   把「marketing / get customers 的泛问」明确列入 yes。改完用同一份 gold set 复跑, 看 FN 是否下降。
3. 问句定稿后写 `score_batch.py --engine jev` 适配器 (**含离线回放**, 先不烧额度), 小流量影子跑;
4. 影子跑期间同时记录 **置信带**(`noul` 0.3–0.7 那段)送给 agent 复核 —— 这就是 skill 的 `confidence-routing`;
5. 只有当影子跑证明「省下的 agent token/时间 > 误判代价」时才谈放量。