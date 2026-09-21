# Jev 影子评测 v1 (2026-09-21) —— 首轮结论: 我们的标注比模型的判断更脏

> 触发: owner 给了 TypeSafe API key, 要求「研究官网 skill, 然后在本项目里用起来」。
> 本轮做的是**最便宜、信息量最大**的一步: 拿我们库里 27,098 条已标注判定, 抽样对照 Jev。

## 0. 已就位

| 项 | 状态 |
|---|---|
| API 访问 | ✅ key 已写入 `/opt/vibedollar/.env` (`TYPESAFE_API_KEY`, 不入库) 与本地 `_tools/.ts_key` |
| 官方 skill | ✅ 已入库 `.claude/skills/typesafe-ai/` (SKILL.md + LICENSE, MIT) |
| Python SDK | ✅ `typesafe-sdk 0.7.0` (本机 + 服务器 venv) |
| 评测器 | ✅ `scripts/jev_eval.py` (只读 PG, 不写库) |
| ⚠️ 官方安装器 | `npx skills add …` **在本机跑不了**: `skills@1.7.0` 要求 node ≥ 22.20, 本机 v18.20.1 → 手工 vendor |

skill 复原 (本仓库 `.claude/` 在 `.gitignore` 里, 所以不入库 —— 与 `.claude/skills/gitnexus-*` 同策):
```bash
mkdir -p .claude/skills/typesafe-ai
curl -sL https://raw.githubusercontent.com/typesafe-ai/skills/main/skills/typesafe-ai/SKILL.md \
  -o .claude/skills/typesafe-ai/SKILL.md
curl -sL https://raw.githubusercontent.com/typesafe-ai/skills/main/LICENSE \
  -o .claude/skills/typesafe-ai/LICENSE
# node ≥ 22.20 的机器也可以走官方: npx skills add typesafe-ai/skills --skill typesafe-ai
```
⚠️ 该 skill 要求**先读活文档**: <https://docs.typesafe.ai/llms.txt> (Mintlify 页面加 `.md` 后缀取 Markdown)。

接口形状 (实测确认): `POST https://api.typesafe.ai/v1/systemone`; `{state, model:'jev-latest', questions:{id:{type,instructions,criteria}}}`;
`Noul→{noul:0.98}`、`Score→{score:3.99, confidence, probabilities, legend}`、`Choice→{choice, confidence, probabilities}`;
**`Score.criteria` 必须是数组** (2–10 级, level = 下标)。

## 1. 实测数字 (n=80, 40 relevant / 40 irrelevant, 只取「有意判定」的标签)

抽样过滤: relevant 要求 `user_score>=60`; irrelevant 要求 `0<user_score<60` —— 把 `score=0` 的垃圾标签排除。

| 规则 | 一致率 | TP | FP | TN | FN |
|---|---|---|---|---|---|
| `noul >= 0.5` | 0.600 | 13 | 5 | 35 | 27 |
| `choice == help_seeking` | **0.637** | 24 | 13 | 27 | 16 |
| 两者都满足 (窄规则) | 0.600 | 13 | 5 | 35 | 27 |

- 时延: **中位 305 ms / 均值 315 ms** (两个问句一次调用; 首轮 1,062ms 是含 SDK+TLS 初始化)
- `post_kind` 分布: help_seeking 37 / topic_discussion 22 / unrelated 11 / product_announcement 5 / beta_recruitment 5
  —— **Choice 确实把「beta 招募」「发产品」单独分出来了** (这正是我们口径里要排除的两类)

## 2. 关键发现: 60–64% 的一致率**主要不是模型的错, 是我们的标签脏**

看 FN (我们判 relevant / Jev 判无关) 那一列, 这些是**我们给了 75–92 分**的条目:

| lead | 我们 | 标题 |
|---|---|---|
| 3892442 | relevant **75** | How do I develop laser focus and become more disciplined? |
| 3898142 | relevant **90** | Which one has the best user authentication built in? |
| 3896307 | relevant **90** | First diy manicure. Need help |
| 3898974 | relevant **75** | Nail tips? |
| 3893191 | relevant **85** | I feel like I lost the ability to get my life back on track |
| 4206106 | relevant **88** | Qwen3.8-Flash-Next in llama.cpp vs SGLang vs FreeToken |

这些都**不是**「作者在求购/求方案」—— 判 relevant 是错的。来源大概率是营销舰队/自动管道的批量判定
(此前已记录过 `score=0` 与 verdict 自相矛盾的行)。

反向 (FP: 我们判无关 / Jev 判相关) 里, Jev 也有**明确判错**的: beta 招募类
(「[Beta] Need Indian testers…」0.72、「[Beta Testers Wanted] VANTAGE PRO」0.63、
「Looking for early testers」0.61) 与我们口径里应当排除的「服务商自我推销」(0.6)。
—— 这是**问句设计**问题 (v1 的指令太宽), 不是模型能力问题; skill 自己就写着「一个问句只问一个窄判定、
排除项写进 criteria、给 no-match 出口」。v2 已按此重写 (见 `scripts/jev_eval.py`)。

## 3. 结论与下一步

1. **Jev 能用, 而且很快** (305ms/条, 一次调用问多个问题)。访问、SDK、skill 都已就位。
2. **但要先解决我们自己的真值问题**: 拿噪声标签当基准, 会把好模型判成坏模型。
   → 下一步 **手工审计 50 条** (我按 blind-test 那套口径亲自判, 写成 gold set), 再让 Jev 与它对照;
   这一轮的数字才算数。
3. 问句设计已按官方 skill 规范重写 (v2): `wants_customers` (Noul, 带 yes/no 条件与排除项) +
   `post_kind` (Choice, 6 类含 beta_recruitment / service_offering / unrelated 出口)。
4. 定位不变: Jev 只吃**判定**这一步 (verdict + 置信), **草稿与 reason 仍走 LLM**;
   概率校准好 → 可做**置信分带** (skill 的 `confidence-routing` 模式), 只把中间带交给 agent。
5. 成本: 本轮 80 条 ×2 问句, 未出现限流; 真实放量前再核一次账单。