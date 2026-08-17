# vibedollar 产品决策记录

> 版本：v1.0
> 日期：2026-08-07
> 状态：✅ 已确认（用户直接拍板）

---

## 决策总览

| # | 事项 | 决策 | 确认日期 |
|---|------|------|----------|
| 1 | 品牌定位 | **公开品牌**：vibedollar.net（主域名）+ vibedollar.cn（备用） | 2026-08-07 |
| 2 | 数据归属 | **注明出处**：页面标注"数据来源：Starter Story" | 2026-08-07 |
| 3 | 采样预算 | 适配器模式，**$0-1/周起步**（用已有可访问引擎，不注册新平台账号） | 2026-08-07 |
| 4 | 语言优先 | **英文优先**（.net 英文站，Phase 3+ 启用 .cn 中文站） | 2026-08-07 |
| 5 | 产品形态 | **双形态**：SKILL（免费/BYOK）+ MCP（收费/VPS 托管） | 2026-08-07 |
| 6 | 商业模式 | **用户自带 LLM（BYOK）**：vibedollar 卖数据 + prompt 方法论，LLM 调用在用户侧 | 2026-08-07 |
| 7 | 计费模式 | 固定免费额度体验一次 → 订阅制收费 | 2026-08-07 |
| 8 | 获客策略 | **双通道**：Reddit 人类用户（M1-M8 管线）+ Agent 用户（GEO 内容站 + MCP） | 2026-08-07 |
| 9 | MCP 部署 | **远端托管**（租 VPS） | 2026-08-07 |

---

## 决策详情

### 1. 品牌定位：公开品牌

- vibedollar.net 已注册（主域名）
- vibedollar.cn 已注册（备用）
- vibedollar.com 被别人注册（放弃）
- 影响：`Organization` schema 写入 vibedollar 品牌信息

### 2. 数据归属：注明出处

- 304 个案例来自 Starter Story 公开访谈
- 每页标注"数据来源：Starter Story" + 原文链接
- 姿态：基于公开访谈做二次分析（非逐字搬运）

### 3. 采样预算：适配器模式，$0-1/周

- 不注册新 AI 平台账号（ChatGPT/Perplexity/Gemini/Claude 全平台采样不现实）
- M11 采样器设计成**适配器模式**：`engines` 参数可配置
- 初始：用已有可访问引擎（如 DeepSeek）+ AnySearch 免费兜底搜 `"vibedollar"`

### 4. 语言优先：英文优先

- 304 案例原始数据是英文（Starter Story 访谈）
- GEO 主战场在英文 AI 引擎（ChatGPT/Perplexity 英文引用率高）
- .net 做英文站（Phase 1-2），.cn 中文站 Phase 3+ 启用

### 4.1 支付渠道：双轨（微信支付 + Lemon Squeezy）

| 渠道 | 面向 | 接入方式 | 备注 |
|:----|:----|:--------|:-----|
| **微信支付** | 国内用户（.cn 站） | 用户已有微信商户号，Native 扫码模式（公钥模式，复用已验证集成） | 零新增成本 |
| **Lemon Squeezy** | 海外用户（.net 站，主力） | Merchant of Record，全球税由 LS 代管；提现到 Payoneer → 国内银行 | 英文站订阅主力 |

- vibedollar.net（英文，主力）→ Lemon Squeezy 订阅
- vibedollar.cn（中文，辅助）→ 微信支付 Native 扫码
- MCP API key 充值：双渠道都可（国内微信 / 海外 LS）

### 4.2 待决事项确认（2026-08-07）

| 待决事项 | 决策 |
|:--------|:-----|
| MCP 技术选型 | **FastMCP**（Python，支持 stdio + HTTP） |
| 免费额度 | **$2**（≈3-5 次全链路体验） |
| 订阅价格 | **$19/mo Starter** + $0.05/次 按量增量 |
| 支付渠道 | **双轨**：微信支付（国内）+ Lemon Squeezy（海外） |

### 4.3 定价最终拍板（2026-08-08，覆盖 4.2 中的免费额度/订阅价格）

> 用户最终拍板，已落地到 `mcp_server.py` v1.2（TIERS 配置 + 配额 + 聚合视图 + $1 钱包）。

| 事项 | 最终决策 |
|:----|:--------|
| 免费额度 | **$1 钱包**（FREE_CREDIT_USD=1.0），Free 档 knowledge/cases/reddit 各 **20 次/月** |
| 订阅价格 | **Starter $29/mo**（knowledge 500 次/月 limit≤20 全量明细；reddit 500 次/月）；**Pro $49/mo**（knowledge 3000 次/月 limit≤50；reddit 3000 次/月） |
| 知识库视图 | Free 档**聚合视图**（收入中位数/渠道Top/工具链Top/TOP3摘要，不导出全量明细）；Starter/Pro 全量明细 |
| 限速 | Free 10 req/min；Starter 60 req/min；Pro 120 req/min（本期仅配置预留） |
| 试用 | **无试用**（不做 trialing） |
| reddit 超量 | 统一 **$0.05/次**（从钱包扣；Starter/Pro 配额内不扣钱包） |
| 支付渠道 | **本期不接入** Lemon Squeezy；只建 `subscriptions` 表结构预留，订阅档位手动置 tier（vibe_balance 可识别） |

### 5. 产品形态：双形态（SKILL + MCP）

```
SKILL（免费获客）
├── 教 agent 怎么用 vibedollar 能力
├── prompt 方法论（需求反转/竞品分析/grill 验证）
└── 分析编排，LLM 调用全用用户的 key

MCP（收费服务，VPS 托管）
├── vibe_knowledge    → 知识库查询（零 LLM）核心
├── vibe_reddit       → Reddit 结构化数据（AnySearch）核心
├── vibe_cases        → 案例检索（零 LLM）核心
├── vibe_keywords     → 关键词扩展（可 BYOK）
└── vibe_content      → GEO 内容生成（可 BYOK）
```

### 6. 商业模式：BYOK（用户自带 LLM）

- **vibedollar 卖数据 + prompt 方法论**，不卖 LLM 计算
- LLM 调用发生在用户侧（用户的 API key）
- 边际成本趋零：成本只剩 VPS + AnySearch ≈ $10-20/月
- 与 TypingMind 模式一致（用户自带 API Key + 平台提供界面/逻辑）

### 7. 计费模式

- 固定免费额度体验（如 $1 或 5 次调用）
- 体验后订阅制收费

### 8. 获客策略：双通道

```
Reddit 人类用户 ←── vibedollar 发现管线（M1-M8）──→ 人类产品
Agent 用户     ←── GEO 内容站 + MCP ──→ AI 引擎引用/调用

同一个知识库，两个获客面
```

### 9. MCP 部署：远端托管

- 租 VPS 托管 MCP server
- 与 GEO 内容站互补：
  - GEO 内容站 = 被动引用（AI 引擎爬取）
  - MCP = 主动调用（agent 直接调）

---

## 关联文档

| 文档 | 说明 |
|:----|:-----|
| `docs/vibedollar-geo-architecture.md` | GEO 融合架构设计（M9/M10/M11） |
| `docs/module-architecture.md` | 基础 8 模块架构 |
| `docs/programmatic-seo-tools-comparison.md` | 程序化 SEO 工具对比 |
| `docs/gummysearch-analysis.md` | GummySearch 竞品分析 |

---

## 待决事项

- [ ] vibedollar MCP 具体收费价格（订阅制价格点）
- [ ] MCP server 技术选型（FastMCP / MCP SDK）
- [ ] 免费额度具体数值
