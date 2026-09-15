# vibedollar 使用体验问题报告（2026-08-30）

> 来源: 竞品订阅数据拉取过程中的踩坑复盘（comp_01 账号——9 个竞品订阅——
> 160 条候选）
> 核心问题: **我们自己用产品都踩坑——用户（agent）必然遇到同样的问题——
> 产品可用性/文档/工具语义需改进**
> 状态: 报告——待用户审批后实施（A/B/C 方案）

---

## 一、背景（踩坑过程复盘）

```
任务: 拉取竞品订阅（comp_01——GummySearch/Syften/F5Bot 等 9 个）的候选
帖子——给用户分析竞品被讨论/对比/抱怨的数据。

踩坑链:
① 用 vibe_leads（claim）拉取——只保存了 5 字段（title/url/score/
   intent/reason）——丢弃了 body/subreddit/author/kw/id
② 用户问"有保存所有字段吗"——答没有——发现全字段丢失
③ 误判"已 claim 的拿不回"——实际有 pending 找回通道（我 claim_leads
   测试时解析错了 include_pending 的返回结构）
④ 160 条 claim 后全部变 sent（已领未评分）——卡死 vibe_leads 闸门
   （有 pending 未处理 → 不再给新候选——竞品订阅锁死）
⑤ 评分不可逆——评了不能改（服务端 P1-2 防重复计费）——评错就定了
⑥ 最终: 全评 160 条解锁（86+25 relevant / 其余 irrelevant）——
   烧了约 111 配额——数据 5 字段可用（全字段需评分后 get_delivered）
```

## 二、问题清单（4 个核心坑）

| # | 问题 | 现象 | 根因 | 影响 |
|---|---|---|---|---|
| 1 | **claim 返回语义不清** | 拿完以为只有 5 字段；不知道 pending 找回；locked 响应不知道怎么办 | vibe_leads 的 posts/pending/source_status/locked 语义未在 SKILL 讲清 | 数据丢失（全字段）；agent 困惑 |
| 2 | **claim 后必须评分解锁（未强调）** | 160 条 claim 后订阅锁死——新候选拿不到 | SKILL 未把"评分=解锁闸门"作为红线强调 | 订阅停摆；用户以为产品坏了 |
| 3 | **评分不可逆（未警告）** | 评分后不能改判——评错扣配额且锁定 | SKILL 未明确"评分一次定终身" | 误扣配额；无法纠错 |
| 4 | **数据保存建议缺失** | claim 返回的全字段（body 等）不保存就丢 | SKILL 未建议"保存返回全部字段" | 分析素材缺失（要 body 得重新评分/等新候选） |

## 三、用户会遇到同样问题的必然性

```
① vibedollar 的用户是 AI Agent（vibe_* 工具调用者）——agent 首次用
   产品同样靠 SKILL 文档——文档没讲清 → agent 踩同样的坑（只存部分
   字段/claim 后不评分/拿到 locked 不知道怎么办）
② 评分标准（"是否该产品潜在客户"）——SKILL 有提但无判定框架——
   agent 可能全 relevant（烧配额）或全 irrelevant（浪费候选）
③ 闸门锁死是最糟体验——agent 以为服务故障——弃用
→ 产品可用性 = 文档/工具语义 = 用户留存——必须修
```

## 四、解决方案（3 层——待审批）

### A. SKILL.md 工作流强化（核心——公开——教 agent 正确用）

```
① vibe_leads 语义讲清:
   - posts = 新候选（未领取——免费）
   - pending = 已领取待评分（含 id——找回通道）
   - source_status=locked = 有待评候选——先 vibe_submit_score 评完
     才能领下一批（防白嫖闸门）
   - 拿到 pending/locked 是正常流程——不是故障——照"评分红线"处理
② 评分红线强化:
   - claim 后必须全评（vibe_submit_score——verdict=relevant/irrelevant）
   - 标准 = "候选帖作者是否该订阅产品的潜在客户"（判断框架: 帖子主题
     是否在该产品解决的问题领域 + 信号强度）
   - 评分不可逆——评了不能改——先判断再提交
   - 全评解锁闸门——不评则订阅停摆
③ 标准流程（subscribe → claim → score → delivered）:
   - claim 时保存返回的全部字段（body/kw/subreddit/id 等——勿只存标题）
   - score 全评解锁
   - relevant → vibe_get_delivered 取详情（full body——已计费可反复看）
④ 数据保存: claim 返回字段全保存——建议存原始 JSON
```

### B. docs/mcp-service-guide.md 加「标准使用流程」章节

```
同 A ③——完整示例（agent 可照做）:
  vibe_subscribe → vibe_leads（保存全字段）→ vibe_submit_score
  （全评——按潜在客户标准）→ vibe_delivered/vibe_get_delivered
每步注意事项 + 常见状态（locked/pending）解释
```

### C. 服务端改进（可选——需单独审批——非阻塞）

```
① vibe_leads locked 时 message 已明确（"请用这些 id 评分"）——保留
② 可选新增: vibe_pending 工具（显式查询"已领取未评分"候选——agent
   不用靠 claim 触发 pending 才知道）——服务端改动
③ 可选: score 提交后返回提示"已评分不可重复"（已有——保留）
```

## 五、实施建议（优先级）

```
P0（文档——立即）: A（SKILL 强化——红线/语义/流程——公开）
P1（文档——本周）: B（mcp-guide 标准流程章节）
P2（服务端——评估）: C（vibe_pending——提升体验——用户定）
```

## 六、红线（公开文案）

```
✅ 评分标准公开表述（"是否该产品潜在客户"）——不泄内部词表/阈值
✅ 方法论零泄露保持
✅ 服务承诺不变（文档=用法指引——分析是用户 agent 的职责）
```

---

*报告完成——待审批: A（SKILL 强化）/B（指南流程）/C（服务端）*

---

## 七、补充审计（2026-08-30 用户原则——拒绝返回自带解决方案）

> 用户原则: **任何拒绝/限制时都应明确返回解决方案**——如评分闸门导致
> 拉取失败, 应返回"评分解锁 + 评分方法"
> 审计: mcp_server.py 全部 26 个 `ok: False` 返回（详见
> docs/rejection-solution-audit-20260830.md）

### 7.1 核心澄清（修正报告 §一 的认知）

```
📌 评分闸门（locked）场景——服务端其实已返回完整解决方案:
   L859-868 message: "请用这些 id 调用 vibe_submit_score 评分（评分
   通过才计费, 不相关也请回传）, 全部处理完即可领取下一批"
   → 报告 §一④ "订阅锁死/以为产品坏了" 的真问题在 SKILL 未强调
     "locked 是正常流程"——文档层修复即可（方案 A）——
     服务端该场景无需改
```

### 7.2 26 个拒绝返回分级

```
✅ 已带方案（10）: 验证码重试 / 订阅上限升级 / locked 解锁指引 /
   未注册请先注册 / 请先调 vibe_recover_key 等
⚠️ 自明可接受（11）: Invalid email / code / lead not found——
   用户知道怎么改（可选补"请重发验证码"）
❌ 真缺方案（6）:
   - invalid API key ×5（L595/715/826/1012/1192）——
     agent 不知道可调 vibe_recover_key 找回——最影响首次使用
   - 订阅状态异常 ×1（L842）——不知道怎么办
```

### 7.3 实施建议补充（并入方案 C 服务端）

```
C-2（P0 服务端）: invalid API key 5 处补"找回方案"
   → "API key 无效 — 请检查 Authorization header 或调
      vibe_recover_key 找回（验证码发到注册邮箱）"
C-3（P1）: 订阅状态异常补方案（"若非 active 请 vibe_subscribe 重建"）
C-4（可选更优——完整落地用户原则）: 统一 _err(msg, hint) 帮助函数——
   所有拒绝返回带机器可读 hint 字段（agent 程序化拿解决方案——
   优于散在 message 文本）
C-5（可选）: invalid code 3 处补"请重新调用发码工具"
```

### 7.4 优先级更新

```
P0: A（SKILL 强化——locked 正常流程红线）+ C-2（invalid key 找回）
P1: B（mcp-guide 标准流程）+ C-3（订阅状态方案）
P2: C-4（_err hint 统一）/ C-5（code 提示）——评估
```
