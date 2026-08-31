# 端到端验证与手动触发报告（2026-08-31）

## 背景

P1 邮件链（A1 选材 → A2 草稿 → 审批 → B1 执行）4 模块落地后，需要真实候选跑通全链验证。候选源 = 营销订阅后台搜索（vibe_leads posts 池）。

## 排查链（3 个设计缺口 + 2 个机制误判）

### 缺口 1：A1 评分回传缺失（已修 —— b2d5ea7）

**现象**：A1 选材领候选总是 0——即使 posts 池有货。

**根因**：A1 claim posts 后判真需求，但**从不 `submit_score` 回传**——relevant 证据帖未闭合、irrelevant 直接丢弃。服务端把 claim 未闭合候选标 pending → posts 池枯竭 + pending 堆积。

**修复（方案 A）**：判真需求后对全部 claim 候选 `submit_score`（relevant→relevant / 其余→irrelevant）——状态闭合。

### 缺口 2：A1 post_id 用内部 id（已修 —— d197d72）

**现象**：修复 1 后 A1 领到候选，但**存活抽验 0/2 全判死**。

**根因**：evidence 的 `post_id` 用 lead 内部 id（非 Reddit id）——Arctic Shift `posts/ids` 查内部 id 全查不到 → 误判帖已删。**content_planner（A3）同日已修同款，A1 漏网**。

**修复**：① post_id 从 lead url 提取（`/comments/{id}/`）② 死帖也 `submit_score`（irrelevant——防 pending 堆积）。

### 机制误判 1：诊断脚本消费候选（非代码 bug）

**现象**：诊断脚本（scan_all_posts）第一次能领到 282 的 6 条/292 的 4 条，之后全部归 0。

**结论**：`claim_leads` 是**领取语义（消费）**——领走未评分会破坏候选状态。诊断副作用，非代码问题。

### 机制误判 2：触发方式错误（关键认知）

**现象**：`trigger_immediate` 入队 4 个营销订阅任务后一直 pending，无人消费。

**根因（3 个机制发现）**：

| # | 发现 | 影响 |
|---|---|---|
| 1 | **生产 = PG 模式**（`VIBEDOLLAR_DB_MODE=postgres`）| 营销订阅 282+ 在 **PG** product_subs——直查 SQLite（旧库）看不到（此前多次"候选 0"误判的部分根因） |
| 2 | **V3_SWITCH=1 → sub_backend 停用** | job_queue 机制废弃——`trigger_immediate` 入队**无人消费**；订阅搜索主体 = **v3_scheduler 每 30min product_pipeline**（词驱动遍历 active 订阅打分入池） |
| 3 | **营销订阅候选源枯竭** | 词表聚焦后 `matched 0`——无匹配新帖（精准但量少——设计权衡，非 bug） |

**正确触发方式**：
- 全量：`python -m vibedollar_v2.v3_scheduler --pipeline`（88 订阅，5min 硬超时）
- 单订阅：`product_match.run_product_pipeline(sid, cfg)`

**误触发事故**：首次触发脚本对全表 active 执行（88 个 SQLite 旧订阅）——已清理（备份表 `job_queue_cleanup_20260831`），生产无影响。

## 修复清单

| 提交 | 修复 | 状态 |
|---|---|---|
| `b2d5ea7` | A1 评分回传（claim 后 submit_score 闭合状态）| ✅ 部署 |
| `d197d72` | A1 post_id 从 url 提取 + 死帖回传 | ✅ 部署 |

## 手动触发结果

| 步骤 | 结果 |
|---|---|
| v3 pipeline 全量 | 88 订阅处理、**47 条入池**（5min 超时断点，1 订阅下轮）|
| 营销订阅单跑（293/282/291/292）| **matched 0**（词表当前无匹配新帖）|
| 293 pending 清理 | 2 条已评（rejected——A1 领走的历史候选）|

## 当前状态与遗留

**端到端验证**：A1（含 2 批修复）/A2/B1 代码侧全部就绪且单模块验证过——**真实全链跑等待候选积累**（营销订阅词表匹配产出，日级）。

**遗留**：
1. 营销订阅候选积累慢（词表聚焦）——是否需要扩展词表/加订阅，属产品决策
2. v3 pipeline 按 id 顺序遍历——营销订阅（id 282+）排最后，5min 超时偶尔轮不到——**已升级为实施项**（review 观察点 2——营销优先排序，动生产组件待请示）
3. `job_queue_cleanup_20260831` 备份表可保留（误触发审计留痕）

## 端到端验收标准（review 观察点 3 补——候选积累后执行）

候选到位后，端到端跑通 = 以下全满足：

| # | 验收项 | 判定 |
|---|---|---|
| 1 | A1 产出草稿 | `sub_selector --sub N` 成功 insert_email（draft——evidence ≥2 条真实存活帖 + 官网邮箱） |
| 2 | A2 生成正文 | `email_drafter --id N` v4.4 完整（句1+披露/证据 2 条/句2 价值三用法/软 CTA/品牌行）——校验 0 问题 |
| 3 | 用户审批 | `approve_drafts --show` 用户审 → `--approve`（status draft→approved，decisions 记录） |
| 4 | B1 发送成功 | `mail_sender` 发送——marketing.db `emails.status=sent` + `resend_id/message_id` 落库 |
| 5 | 双写完整 | PG `outreach_log` 同步记录（巡检邮件健康可见）——双写不破 |
| 6 | 幂等/去重验证 | 同域名重复发送被拦（282 Netcore W2 已发——验证去重） |

验收未过项 → 记录缺陷 → 修复后再验（不降级放行）。

## 建议

1. 候选积累（1-2 天）后跑端到端：`A1 → A2 → 用户审 → B1`
2. 期间推进 **B3 跟进序列**（W2 Netcore 已发 2 天——查回复 + 建跟进模板——真实时效需求）
