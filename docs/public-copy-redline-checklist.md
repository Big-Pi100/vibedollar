# vibedollar 公开文案保密红线审查清单

> 适用范围：**任何进入公开渠道的内容**——vibedollar.net 站点（site/）、公开 SKILL.md、公开 README、导航站简介、**MCP 工具描述（docstring）与 API 响应字段**、发布前检查。
> 铁律：**发布前必过此清单**。广播/发布不可逆，宁可少发。

---

## 〇、MCP 工具面专项（2026-08-17 新增——本次泄露事故教训）

**事故**：vibe_reddit docstring 写了 "M3 扩词→M-sub→多源搜索→排除已交付→LLM 动态打分"，used_keywords 响应字段回显扩词结果——用户可见位置暴露完整内部机制。

**规则**：`vibedollar_v2/mcp_server.py` 所有 `@mcp.tool()` 的 docstring 与 return 响应字段，与公开文案同等审查。检查命令：

```bash
# 工具 docstring 方法论词扫描 (用户可见 = 泄密)
grep -nE "扩词|M3|M-sub|多源|排除|候选|打分|LLM|关键词|内部管理|线索池|new 状态|后台搜索" vibedollar_v2/mcp_server.py | grep -E '"""'
# 响应字段内部词扫描
grep -nE "used_keywords|候选|排除后|池中剩余|内部" vibedollar_v2/mcp_server.py | grep "return"
```

**允许**：结果描述（"分析 Reddit 内容找客户"、"线索自动积累"）、公开术语（已交付/线索/订阅）。
**禁止**：方法链条、内部状态词（new/池/候选/交付计数）、扩词结果回显（used_keywords）。

---

## 一、禁写词清单（逐条扫描）

### 1. 方法论泄露类（最高优先级）
| 禁词/禁写 | 说明 |
|-----------|------|
| 扩词 / 关键词扩展 / keyword research | 暗示内部"产品→搜索词"方法论 |
| 翻译 / 翻译成 / 翻译为 / 客户的语言 | 暗示"把产品翻译成客户话语" |
| 方法保密 / 内部环节 / 我们有内部方法 | 连"有内部方法"都不许说 |
| signal / lexicon / 词库 / 信号词 | 内部词表暗示 |
| 阈值（20/60/5/2 等）| 打分阈值是核心资产 |
| 产品词 vs 痛点表达对照示例（如 notion alternative → "we keep losing our wiki pages..."）| 等于免费教出关键词扩展核心洞察 |

### 1.5 v3.1 用户评分模式专项（2026-08-20 新增）
| 禁词/禁写 | 说明 |
|-----------|------|
| sent / expired / new（lead_pool 内部状态词）| 内部数据模型状态，禁入 SKILL/站点；对外用用户语言"未处理/已过期"|
| 候选池 / 池中剩余 / 评分处理 | 内部"池"概念 → 对外"候选线索" |
| 批次闸门 / 闸门 / grace | 内部防白嫖机制名 → 对外"先处理再取下一批" |
| scoring_feedback / feedback_trust / sys_verdict / 一致率 / 抽检 | 内部数据表/护栏名 → 对外"评分分歧对齐 / 系统参考评分" |
| ~~评分通过才计费 / 候选免费~~ | **2026-09-10 计费改版后为禁写**（见 §1.6）：改为 **"线索在你首次领取时计费；评分、重复查看、导出免费"** |
| **允许**：`locked` / `pending` / `source_status`（**已定稿的对外行为字段** —— "领取后需评完才解锁下一批"、"未评分累积到 50 条暂停领取"是公开规则，SKILL.md 与站点均按此表述）、系统参考分（score 字段）、"7 天自动过期释放"| 用户规则 = 可公开；内部机制 = 保密 |

### 1.6 计费口径专项（2026-09-10 计费改版）
| 项目 | 规定 |
|---|---|
| **可公开** | "线索在**首次领取**时计费"；档位与单价（Free 1,000/月 · Starter $19 含 5,000、超出 $5/千条 · Pro $79 含 30,000、超出 $3.50/千条）；每日上限（Free/Starter 1,000、Pro 3,000）与"超出顺延次日不丢货"；"评分/重复查看/导出免费"；钱包 $1–$200；条款级公平使用上限（free 5k / starter 25k / pro 50k 条/日，**仅限 terms.html 这类条款位置**，不写进首页卖点） |
| **禁写（旧口径，已失效）** | "按相关线索付费" / "pay-per-outcome" / "通过才计费" / "候选免费" / "$0.05 每条" / "Starter $39" / "800 条/月" / "免费 30 条/月" |
| **禁写（内部实现）** | 计量表名（`usage_log`、`leads_used`）、顺延实现手法（改写 `created_at` 到次日 00:00）、`PENDING_LOCK=50` 常量名、超量判定与钱包扣费代码路径 |
| 权威口径 | `docs/billing-spec-20260910.md`；对外清单与进度 `docs/billing-public-copy-inventory-20260910.md` |

### 2. 服务模式泄露类
| 禁词/禁写 | 说明 |
|-----------|------|
| ~~BYOK / Bring Your Own Key / "分析由你的 LLM 完成"~~ | ~~v1 旧说法。v2 已定 #6 服务端打分~~ **⚠️ 2026-08-20 已反转**：v3.1 定稿**纯用户评分**（用户 agent 用自己的 LLM 评分）。对外口径 = "你的 agent 用你的 LLM 评分判断相关性，我们负责线索抓取与优化"。**不再禁 BYOK 类表述**，反而禁止旧口径："相关性/需求分析服务端完成 / 无需你配置任何模型" |
| "服务端完成" / "无需你配置模型" | **2026-08-20 起为禁写**（与纯用户评分模式矛盾，误导用户）|
| keyword research needed / no keyword research | 暗示内部做搜索词管理 |

### 3. 基础设施泄露类
| 禁词/禁写 | 说明 |
|-----------|------|
| Cloudflare / 隧道 / tunnel | 基础设施信息，用户用不上，纯泄露 |
| 托管节点 / VPS IP / 端口号（8769/8770 等）| 攻击面信息 |
| 服务状态反馈行 / 内部日志格式 | 用户用不上 |

### 4. 已独立功能残留类（2026-08 后）
| 禁词/禁写 | 说明 |
|-----------|------|
| 案例库 / 知识库 / Database of N+ products / indie hacker products | knowledge 已独立成 vibedollar_knowledge 项目，主站不再包含 |
| founder interviews / case-study / Starter Story | 案例库数据源，已随独立项目移出 |
| vibe_knowledge | 已从线上工具面移除 |
| 483+ / 480+ / 470+ | 案例库数量卖点，已删 |

### 5. 机密信息类
| 禁词/禁写 | 说明 |
|-----------|------|
| API key / 密钥 / provider key | 任何密钥进公开文案 = 泄露 |
| mcp_server.py / 计费逻辑 / 配额内部实现 | 代码实现细节 |

---

## 二、允许写的（对照参考）

- ✅ 流程链名称：关键词扩展 → 检索 → 标注 → 报告（**流程名**可以，**方法细节**不可以）
- ✅ 响应字段名：verdict strong/medium/weak
- ✅ 定价、额度数字（Free 1,000/月 · Starter $19 含 5,000 · Pro $79 含 30,000 · 超出 $5/$3.5 每千条；日上限 1,000/1,000/3,000）
- ✅ 结果描述："分析 Reddit 内容帮你找客户"、"含相关性/需求分析"——描述**做了什么**
- ✅ 工具名、参数、接入方式

**判断标准（D2 定案）**：*"说了能不能被复现"*——能复现 = 方法论 = 保密；不能复现 = 结果描述 = 可公开。

---

## 三、标准审查命令（每次公开文案改动后执行）

```bash
# 全量红线扫描（site/ + 公开文档 + MCP 工具描述）
grep -rn -iE "BYOK|bring your own key|zero LLM|keyword research|关键词研究|扩词|关键词扩展|翻译成|翻译为|客户的语言|方法保密|内部环节|signal_lexicon|lexicon|阈值|cloudflare|隧道|database of|indie hacker|founder interview|case-study|vibe_knowledge|知识库|案例库|483|480|470|mcp_server|scoring_feedback|feedback_trust|sys_verdict|sent|批次闸门|候选池|抽检|一致率" \
  site/*.html site/*.txt site/*.xml site/js/*.js \
  vibedollar-skill/SKILL.md publish/vibedollar-skill/README.md \
  vibedollar_v2/mcp_server.py
# 空输出 = 通过
```

```bash
# MCP 工具 docstring + 响应字段专项（2026-08-17 泄密事故后必跑）
grep -nE '"""|used_keywords|候选|排除后|池中剩余|线索池|new 状态|后台搜索' vibedollar_v2/mcp_server.py \
  | grep -E '"""|used_keywords|候选|排除后|池中剩余|线索池|new 状态|后台搜索' \
  | grep -vE "^\s*#|内部函数|pool_count|#" | grep -E '"""|used_keywords|候选|排除后|池中剩余|new 状态'
# 空输出 = 通过 (工具描述/响应干净)
```

> ⚠️ 注意：grep 误报排除项——`qrcode.min.js`（第三方库）、`AbortSignal`（JS API）、`Node`（开发注释）。

---

## 四、审查时机（触发点）

1. **站点重设计**（index/pricing/terms/privacy/llms 改动）→ 全量扫
2. **SKILL.md / README 更新** → 全量扫
3. **发布前**（推送 GitHub / 导航站提交）→ 最终扫
4. **新增页面** → 新页扫 + 全站抽查

---

## 五、历史教训（为什么有这份清单）

- **2026-08-17 站点重设计**：只做了"案例库残留扫描"，漏了 BYOK/方法论词 → 用户追问"是否做了保密审查"才发现 7 处泄露（terms/privacy/index/SKILL×3/README×2）
- **2026-08-10**：用户两次指出"产品词 vs 痛点表达"对照示例等于教出核心洞察
- **教训**：禁词扫描 ≠ 红线审查。禁词扫描只查"该删的旧内容"，红线审查要查"所有不该出现的方法论/基础设施/模式泄露"
