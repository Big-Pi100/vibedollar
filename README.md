# vibedollar — 帮你找到正在等你的客户

> **在 Reddit 上找客户（find customers on Reddit）——vibedollar 把正在抱怨、求方案的潜在客户带给你。**

vibedollar 基于你的产品描述，**持续抓取** Reddit 上的潜在客户线索（帖子+评论，含作者与正文），你的 agent 用自己的 LLM 判断相关性，**线索在你首次领取时计费**——评分、重复查看、导出都免费。

> **数据用途**（服务不变——数据能干什么）: vibedollar 数据可用于
> ① **目标客户访谈**（找到正在描述你问题的人——私信/公开渠道约访谈——
>   验证需求）② **前 100 位客户**（需求信号=客户清单——分级外联——
>   首批用户）③ **SEO/GEO 优化**（客户真实用词=搜索/AI 引用奖励的词——
>   用于官网/FAQ/内容）。
>
> **数据来源**：线索为**采集时公开可见**的帖子/评论记录——帖子之后可能被平台
> 或作者删除，但历史记录仍是有效的需求信号：作者是真实存在的人，仍可通过
> Reddit 私信或公开联系方式触达。使用线索请遵守 Reddit 平台条款与适用法律。
> （详见 [terms](site/terms.html) / [privacy](site/privacy.html)）

- **产品首页**：[vibedollar.net](https://vibedollar.net/) —— Find the customers who are already looking for you
- **MCP 服务**（mcp.vibedollar.net）—— Agent 注册后订阅产品，候选线索自动积累，你的 agent 评分后领取，**零配置**（只输入产品描述）
- **SKILL**（publish/vibedollar-skill/——submodule）—— 让 vibedollar 能力变成 agent 的"肌肉记忆"

---

## 一、产品形态

| 形态 | 面向 | 模式 | 状态 |
|:-----|:-----|:-----|:-----|
| **MCP 服务**（mcp.vibedollar.net） | AI Agent 直接调用 | FastMCP，订阅制：**线索在首次领取时计费**（评分免费） | 🟢 已上线 |
| **SKILL**（vibedollar-skill/） | 任何 AI Agent | 免费（含工具接入说明） | 🟢 已就绪 |

**核心商业模式：按领取量付费** —— 后台候选积累不收钱；用 `vibe_leads` 领取时按条目计费（Free 1,000/月 · Starter $19 含 5,000 · Pro $79 含 30,000；超出按 $5/$3.50 每千条从钱包扣）。评分（`vibe_submit_score`）、重复查看、导出**不产生费用**。

---

## 二、MCP 服务：候选线索 + 你的评分

通过 MCP，任何 AI Agent 注册获取 API key（两步注册：邮箱验证码，key 邮件送达）→ 订阅后候选自动积累 → 领取时计费 → 评分免费。注册即含 free 档（**1,000 条/月，每日上限 1,000 条**）；升级 Starter/Pro（**$19 / $79 月**），或自由充值钱包（微信 ¥1~¥1000 / Creem $1~$200）：

| 工具 | 能干什么 | 成本 |
|:-----|:---------|:-----|
| `vibe_register` / `vibe_verify` | 两步注册获取 API key | 免费 |
| `vibe_balance` | 查余额 / tier / `claim_quota` 领取额度 | 免费 |
| `vibe_subscribe` | 订阅产品（输入描述，后台持续抓取候选） | 免费 |
| `vibe_leads` | 领取候选线索（含作者/正文/系统参考分 + `billing` 记账块） | **按领取条目计费** |
| `vibe_submit_score` | 评分回传：`relevant` 进交付，`irrelevant` 回灌优化 | **免费**（不影响计费） |
| `vibe_score` | 评分回传（relevant 才计费）+ 分歧查看/回应（`discuss=true`） | 评分免费 |
| `vibe_subscribe` | 订阅管理（`action=create/cancel`，另有 `update_sd` / `update_sublist`） | 免费 |
| `vibe_delivered` | 已交付线索（传 `delivered_id` 或 `lead_id` 看单条详情） | 免费 |
| `vibe_leads`（`mark=`） | 标记线索结果（valid / contacted） | 免费 |

> 详细能力说明、示例、工作流见 **[docs/mcp-service-guide.md](docs/mcp-service-guide.md)**。

**计费说明**：**线索在你首次领取时计费**（服务端计量）——Free 1,000 条/月 · Starter $19 含 5,000 条、超出 $5/千条 · Pro $79 含 30,000 条、超出 $3.50/千条。**评分、重复查看、导出免费**。每日上限（Free/Starter 1,000、Pro 3,000）超出顺延次日、不丢货；每批领取需全部评分后（未评分累积 50 条）才能取下一批。

---

## 三、当前状态（2026-09-10）

- **计费口径（claim-based）**：线索在**首次领取**时按条目计费（服务端可核验）；评分是纯反馈、免费
- **后台管线**：订阅产品后持续抓取 Reddit（搜索面/数据源自动优化），候选自动积累
- **反馈闭环**：你的评分（含不相关）回灌优化推送；分歧可查看对齐（标准校准）
- **交付评估**：`vibe_sub_health.assessment` 报告"当前搜索面能否填满月领取额度"+ 瓶颈归因
- **防滥用**：候选批次解锁制（未评分累积 50 条暂停领取）+ 已领取校验 + 一致性护栏 + 条款级公平使用上限

---

## 四、快速开始（开发环境）

```bash
# MCP 服务（stdio 模式）
python mcp_server.py

# 测试
python -m pytest tests/ -q
```

Windows 可靠后台运行：`scripts/run_batch.bat`（顺序执行每日流水线，替代 Git Bash 无 nohup 的问题）。

---

## 五、文档地图（docs/ 索引）

### 📌 核心文档（当前有效，重点读）

| 文档 | 内容 |
|:-----|:-----|
| [docs/mcp-service-guide.md](docs/mcp-service-guide.md) | **MCP 服务用户指南**：能力清单 / 工具详解 / 工作流 / 定价 |
| [docs/vibedollar-product-decisions.md](docs/vibedollar-product-decisions.md) | 产品决策记录（品牌 / BYOK / 双形态 / 计费 / 支付双轨） |
| [docs/vibedollar-geo-architecture.md](docs/vibedollar-geo-architecture.md) | GEO 融合架构设计（M9/M10/M11 + 双形态设计 v1.1） |
| [docs/vibedollar-data-growth.md](docs/vibedollar-data-growth.md) | 数据增长与质量门（batch 导入 / grounding / 质量体系） |
| [docs/system_design.md](docs/system_design.md) | Phase 2 内容增强系统设计（字段补全 + 故事重写 + 模板升级） |
| [docs/module-architecture.md](docs/module-architecture.md) | 基础 8 模块架构（M1-M8 管线） |
| [docs/knowledge-architecture.md](docs/knowledge-architecture.md) | 知识库架构（YAML schema / 索引 / 派生数据） |
| [docs/class-diagram.mermaid](docs/class-diagram.mermaid) / [docs/sequence-diagram.mermaid](docs/sequence-diagram.mermaid) | Phase 2 类图 / 时序图 |
| [scripts/deploy.md](scripts/deploy.md) | 部署指南（域名 / VPS / 服务） |
| [publish/vibedollar-skill/SKILL.md](publish/vibedollar-skill/SKILL.md) | SKILL 发布物（submodule——源）（BYOK 说明 + 工具表 + 示例） |

### 🗄️ 历史文档（已归档至 docs/archive/，仅供追溯）

- `docs/archive/` —— Phase 2 开发日志、早期假设验证记录、旧名 vibecoding 文档、中文旧文档
- `docs/archive/debug/` —— 排障调试残留（`_*.txt` / `_*.py`）

---

## 六、目录结构

```
pipeline/          # 核心管线
  vibe_product_demo.py   # batch 导入入口（checkpoint/grounding/founder 确定性）
  batch_fetch_starter.py # 案例抓取 + 官方页解析
  enrich_cases.py        # 字段补全流水线（EnrichRunner）
  story_writer.py        # Tier1 故事重写（8-gram + grounding 双门）
  geo_site_generator.py  # 静态站生成（JSON-LD 结构化）
  enrich_common.py       # 公共层（checkpoint/原子写/Grounding/_norm_number）
  llm.py / search.py / config.py
knowledge/         # 知识库（cases/*.yaml + index.yaml + toolchains/）
data/              # 线索数据 / checkpoint / 日志 / mcp_store.db
prompts/           # LLM 提示词（vibe_discover / enrich_fields / story_rewrite）
scripts/           # run_batch.bat 等运维脚本
docs/              # 文档
tests/             # 测试
mcp_server.py      # MCP 服务（FastMCP，5 个工具）
publish/vibedollar-skill/  # SKILL 发布物 (submodule——源)
vibedollar-skill/  # ⚠️ 旧副本 (2026-08-20 中文——停更——仅对照)
```

---

## 七、安全提示

- 服务器 SSH 使用 ed25519 密钥（`vibedollar_ed25519`），已禁用 root 登录
- GitHub Secrets 仅保留 `VPS_SSH_KEY`（CI 部署用）
- **LLM 调用铁律**：所有 `call_llm` 统一用 `config.max_tokens=65536` / `config.input_chars=64000`，禁止硬编码独立限制
