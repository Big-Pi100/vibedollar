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

## 4. 下一步 (按修正后的口径做 gold set)

1. 抽样改为**按 (lead_id, sub_id) + 带产品上下文**, 我逐条手工判定 (每条都把产品描述摆在眼前), 建 50 条 gold set;
2. 用 gold set 复测 Jev, 得到**不受标签噪声污染**的数字 (预期比 82.5% 更稳);
3. 数字过关再写 `score_batch.py --engine jev` 适配器 (含离线回放), 小流量影子跑一段时间后再谈放量。