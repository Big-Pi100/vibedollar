# 发帖路径测试 + 客户 Agent 引导 Skill 方案

> **日期**: 2026-08-21 16:28
> **状态**: 【已归档 · 2026-08-21 用户决策】不做触达——vibedollar 只卖线索边界定稿，skill 不实施。
> 归档原因: 维持产品边界（发现+定位+评分），触达由买家自己的工具/流程负责。保留文档作历史参考。
> **架构决策**: 发帖能力【不集成】vibedollar——动作下沉到客户 agent 层

---

## 一、架构决策

```
┌─────────────────────────────────────────────────────────┐
│ vibedollar（发现层）                                      │
│   线索 + post_id/comment_id/permalink（精确定位） ✅ 已有  │
└──────────────────────┬──────────────────────────────────┘
                       │ 提供可定位线索（不碰凭据/不代发）
┌──────────────────────▼──────────────────────────────────┐
│ Skill 引导层（客户 agent 加载）                           │
│   读线索 → praw 定位 → LLM 生成回复草稿 → 提交             │
└──────────────────────┬──────────────────────────────────┘
                       │ 客户自己的账号 + OAuth2 凭据
┌──────────────────────▼──────────────────────────────────┐
│ Reddit（执行层）                                          │
│   POST /api/comment 等写操作（官方 API）                  │
└─────────────────────────────────────────────────────────┘
```

### 为什么这样设计
| 考量 | 结论 |
|------|------|
| 凭据安全 | vibedollar 不托管客户 Reddit 凭据（零责任）|
| ToS 合规 | 客户用自己账号回复自己线索 = 自然行为，非批量代发 |
| 封号风险 | 分散账号 + 低频回复（无统一 IP/行为模式）|
| 复用性 | post_id/comment_id 已进 vibe_leads 返回，skill 直接消费 |
| 可扩展 | skill 内可带 LLM 草稿生成（基于 reason/intent 定制）|

## 二、测试发帖路径（验证可行性）

### 准备（用户侧，约 2 分钟）
```
① 测试 Reddit 账号（建议一次性小号，不碰主账号）
② reddit.com/prefs/apps → create app → type=script
   client_id / client_secret / username / password
③ 测试号需先加入目标 sub（或选允许公开回复的 sub）
```

### 测试脚本（本地跑，凭据不入库）
```
scripts/reddit_reply_test.py
  - praw.Reddit(client_id, client_secret, user_agent, username, password)
  - 输入: 一条 vibedollar 真实 lead 的 post_id/comment_id
  - 动作: submission(id=post_id).reply("测试文案") 或 comment(id=comment_id).reply(...)
  - 验证: 返回的 comment id + 可删除（reply.delete()）
  - 安全: 测试文案明确标注 "test"；测试后删除
```

### 测试用例
| 场景 | 目标 | 通过标准 |
|------|------|---------|
| 回复帖子 | 帖子级线索 | 帖子下出现回复，可取回 id |
| 回复评论 | 评论级线索（p4t5cz9 类）| 评论下出现回复 |
| 删除 | 清理测试 | 回复删除成功 |
| 频率检查 | 写操作限流 | 连续 2-3 条不触发 429 |

### 失败模式与处置
```
429 限流: 等待（Reddit 写操作 ~1 条/分钟/账号），退避重试
403/401: 凭据错误 / sub 禁止回复 → 检查 scope 与 sub 规则
404:     post_id 不存在/被删 → 跳过该线索
```

## 三、Skill 设计（客户 Agent 引导指南）

### Skill 名: `vibedollar-reddit-reply`（暂定）

### 输入（来自 vibe_leads）
```json
{
  "post_id": "1vs9ji8",
  "comment_id": "p4t5cz9",        // 空 = 帖子级
  "permalink": "https://www.reddit.com/r/SaaS/comments/1vs9ji8/comment/p4t5cz9/",
  "title": "评论或帖子标题",
  "reason": "匹配理由",
  "intent": "strong|medium|weak"
}
```

### 流程（agent 执行）
```
1. 加载线索 → 用 praw 定位（submission(id=post_id) / comment(id=comment_id)）
2. 读上下文（帖 title/正文/已有回复）→ 判断是否仍值得回复（时效性, 帖子 >14 天不回复）
3. LLM 生成回复草稿（约束: 非推销、提供价值、提及产品自然融入; markdown 转义）
4. 人工确认（可配 SKIP_CONFIRM=1 自动提交）
5. 提交 → 记录回复 id
6. 回写 contacted（R2 链路, id 体系注意）:
   a. 线索 id 来自 vibe_leads = lead_pool.id（候选池）
   b. 回复前确认该线索已评分通过（vibe_submit_score relevant → delivered_log）
   c. 用 vibe_delivered 取 delivered id（delivered_log.id, 与 lead_pool.id 不同!）
   d. 回复后调用 vibe_mark_leads(lead_ids=[delivered_id], outcome="contacted")
7. 频率守卫: 每账号每 5 分钟 ≤1 条、每日 ≤10 条
```

### ⚠️ id 体系提醒（R2, 2026-08-21 用户审批）
```
vibe_leads 返回 id = lead_pool.id（候选）
vibe_mark_leads 需要 delivered_log.id（已交付）
→ 中间必须经过 vibe_delivered（评分通过的交付列表）取 delivered id
   （或请求 vibe_mark_leads 支持按 lead_pool id 标记——待产品决策）
```

### 草稿生成约束（合规核心）
```
❌ 纯广告/链接轰炸（Reddit 会判定 spam → 封号）
✅ 对原帖问题提供真实帮助 → 产品作为解决方案自然出现
✅ 参考 reason/intent: strong 线索 = 直接回应痛点；weak = 提供通用价值
✅ 用户可配置品牌话术模板
```

### 分发方式
```
- 作为项目 skill（~/.workbuddy/skills/ 或客户侧）随 vibedollar API 文档分发
- 或嵌入客户 agent 的 system prompt（一段引导文本）
- 凭据: 客户自己的 env 变量（REDDIT_CLIENT_ID 等），skill 只读不存
```

## 四、合规与风险（写进 skill 的硬规则）

| 规则 | 说明 |
|------|------|
| 频率上限 | 每账号 1 条/5min、10 条/日（远超 Reddit 宽松限制）|
| 不批量 | 同一账号不同 sub 分散回复，禁同模板轰炸 |
| 时效 | 帖子 >14 天不回复（Reddit 用户不再看）|
| 内容 | 禁裸链接/禁纯广告/禁关键词堆砌 |
| 记录 | 每次回复记 log（回复 id + 线索 id）可追溯删除 |
| 凭据 | 不写入代码/日志/仓库，仅 env |

## 五、实施步骤

```
1. [用户] 准备测试账号 + script app 凭据
2. [我] 写 scripts/reddit_reply_test.py + 本地测试（测试后删除）
3. [我] 写 skill: vibedollar-reddit-reply（含流程/草稿约束/频率守卫/合规规则）
4. [我] 测试 skill 端到端（模拟 agent 跑一条线索 → 回复 → 删除）
5. [用户] 验收 → 发布 skill 给客户 agent
```

## 六、待办 / 阻塞

```
- [ ] 用户提供测试凭据 或 用户自己跑测试脚本（我出脚本）
- [ ] 测试完成后删除测试回复
- [ ] skill 命名与分发方式确认（~/.workbuddy/skills/ vs 仓库 docs/）
```
