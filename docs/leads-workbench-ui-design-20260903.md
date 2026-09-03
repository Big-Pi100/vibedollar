# vibedollar 线索工作台 UI（app.html）设计 — 产品描述 → 客户线索可视化

> 版本：v0.1 草案（2026-09-03）
> 状态：待用户审阅（未动代码）
> 范围：纯前端 MVP（零后端改动）+ 轻量可视化

## 0. 背景与动机（用户原话）

> "主程序…我想实现输入 product 描述-获得客户线索，以及实现 UI 交互，只有 MCP 服务还是不太直观，我觉得应该补上 UI"

现状：能力全在后端 MCP 工具（vibe_subscribe → 后台 pipeline → vibe_leads → vibe_submit_score），
用户只能通过 agent/CLI 文本交互。非工程师用户无法使用。已有网页资产：account.html（注册/验证/
key/余额/支付，全暗色 UI）+ site/js/mcp-client.js（浏览器 MCP 客户端，生产在用）——UI 补全
可完全复用这两块。

## 1. 现状能力盘点（已核实）

| 能力 | 工具/数据 | 状态 |
|---|---|---|
| 注册/拿 key | vibe_register → vibe_verify | ✅ account.html 已实现 |
| 建订阅 | vibe_subscribe(product, enable_competitor_kw, track_type) | ✅ 描述长度强校验（中文≥20字/英文≥20词） |
| 订阅列表 | vibe_list_subs → {id, product, status, created_at, last_run_at, last_run_n, total_leads, new_leads} | ✅ |
| 领取线索 | vibe_leads(subscription_id, limit) | ✅ 免费；**领取=sent=待评分**（闸门：未评会锁下一批） |
| 线索详情 | 领取返回：title/url/body/subreddit/score/reason/intent/kw_type(来源)/heat/comment_id | ✅ body 直接可用 |
| 评分 | vibe_submit_score([{id, verdict: relevant\|irrelevant, score, reason}]) | ✅ relevant 才计配额/扣费 |
| 成交反馈 | vibe_mark_leads / vibe_get_delivered | ✅ |
| 余额/配额 | vibe_balance → {tier, credit_usd, quota{used,limit}} | ✅ |
| 取消 | vibe_unsubscribe | ✅ 线索保留可取 |

**关键行为约束（UI 必须呈现）**：
1. `vibe_leads` 领取即把候选标记 sent（待评分）——**未评分会锁下一批领取**（白嫖防线）。UI 必须区分「池中待领」vs「已领待评分」，引导先评分再领新。
2. 评分 relevant → 计月配额（free=30/月 demo 上限，超额钱包 $0.05/条）；irrelevant → 回灌降权该词。
3. 订阅有上限（tier 决定 SUB_LIMITS）；重复产品名订阅被拒。

## 2. 页面方案

### 2.1 落点
- 新页面 `https://vibedollar.net/app.html`（独立工作台）
- 新 JS `site/js/app.js`（复用 `mcp-client.js`，同 account 的 key 存储 sessionStorage + 掩码约定）
- 导航：官网 header 加 "App" 链接；account.html 账户视图加跳转
- 无 key → 引导注册（内嵌 account 风格注册面板或跳 account.html?plan= 后回跳）

### 2.2 信息架构（单页三段式 + 抽屉）

```
┌────────────────────────────────────────────────────────┐
│ header: vibedollar App · key 状态/余额/配额 · 登出      │
├────────────────────────────────────────────────────────┤
│ ① 订阅管理（左主区）                                    │
│    [产品描述输入 textarea + 竞品词开关 + 建订阅按钮]     │
│    描述长度实时校验提示（≥20字/≥20词 + 建议模板）        │
│    订阅卡片列表：product / 状态 / 新线索N / 总线索 /     │
│      最近运行 / 创建时间 → 点卡片进 ②                   │
│    （顶部：订阅数量 x/y、总新线索 Σ、配额条）            │
├────────────────────────────────────────────────────────┤
│ ② 线索工作台（点订阅后全宽视图，可返回）                │
│    订阅头：product + 状态徽章 + [领取新线索] + [取消订阅]│
│    可视化条：来源分布(tail/competitor/comment) 计数      │
│              + 评分分布(relevant/irrelevant/pending)    │
│    线索列表：卡片（标题 + subreddit + 系统评分 + 意图    │
│      + 来源标签 + 热度(赞/评论) + 领取时间）             │
│      → 点开详情抽屉：正文全文 / 命中理由 / 原文链接      │
│        (外链 Reddit)                                    │
│    操作：相关(relevant) / 不相关(irrelevant) / 成交标记  │
│      → 调 vibe_submit_score / vibe_mark_leads           │
│    状态提示：池中待领 N · 已领待评分 M（M>0 提示先评）   │
├────────────────────────────────────────────────────────┤
│ ③ 抽屉（复用 ops 抽屉样式）                             │
└────────────────────────────────────────────────────────┘
```

### 2.3 交互流
1. **进入**：读 sessionStorage key → 无则显示注册引导（复用 account 流程跳转）→ 有则 vibe_balance + vibe_list_subs
2. **建订阅**：描述 → 校验长度 → vibe_subscribe → 轮询（新订阅后台 pipeline 首次跑约 30min 起，UI 显示"分析中…新线索将自动出现"）→ 自动刷新订阅卡片
3. **领线索**：点订阅 → 显示「待领 N + 已领待评分 M」→ [领取新线索]（vibe_leads limit 20）→ 列表呈现
4. **评分**：每条卡片 [相关✓/不相关✗] → 单条提交（vibe_submit_score 单元素数组）→ 卡片状态即时更新 + 配额条刷新
5. **详情**：点卡片 → 抽屉（正文/理由/链接）；正文足够长才显示
6. **可视化**：当前订阅内已评分数据的轻量分布（来源计数、verdict 计数、热力点），零依赖 SVG/CSS bar

### 2.4 可视化（MVP 内）
- 订阅卡片徽章：新线索数（warn 色）
- ② 顶部迷你统计条：3 组 CSS bar——来源分布 / 评分 verdict / 意图 level（若返回）
- 线索卡片：系统评分进度条（0-100）+ 来源色点（tail=蓝/competitor=琥珀/comment=青——对齐内部色语义）

## 3. 技术要点

- 纯静态：无构建、无框架；mcp-client.js `callTool` 直接可用（account 验证过）
- 样式：复用 account 的 CSS 变量（--bg #0f1117 / --accent #7c6cf0 等）扩展 workbench 组件类
- 状态管理：单页 JS state {key, subs[], curSub, leads[], quota}
- 轮询：订阅列表 30s；新订阅分析中状态更长间隔
- 安全：key 仅 sessionStorage；掩码展示；console 不打全 key；referrer no-referrer（同 account）
- 错误处理：vibe_* 返回 {ok:false,error,error_en} → 双语言提示条

## 4. 明确不做（MVP 边界）

- 不改任何后端/MCP 代码（零后端改动——用户已确认接受"领取即 sent"语义）
- 不做自动发帖/触达（非本页范围）
- 不做实时 websocket（轮询足够）
- 不做移动端深度适配（响应式基础即可——account 同款）
- 不做多语言切换（跟随 account 的 en/zh 混合风格——需确认语言策略）

## 5. 验证方式

1. 本地静态起服务，mock mcp-client？——不可行（MCP 是真实后端）。改为：部署到 VPS site 目录后，用真实注册的 demo key 走通全流程（建订阅→等 pipeline→领线索→评分）
2. 或先做静态骨架 + 真实 key 手测
3. nginx 静态托管（site 根已有 server 配置，/app.html 直接可达）
4. 上线后真实用户路径验证：描述输入→订阅→线索→评分

## 6. 已定决策（用户 2026-09-03 拍板）

1. **语言**：中英文双语，顶栏下拉切换（zh/en 两套文案表，默认跟随浏览器或记住选择 localStorage）
2. **评分交互**：单条独立评 + 勾选多条批量评（相关/不相关一次提交多元素——对齐 MCP 批量语义）
3. **免费层**：顶部配额条 + 用尽轻提示升级（不弹确认，不打断）——同 account upgrade-hint 风格

## 7. 实现顺序（待批准后执行）

1. `site/js/i18n.js`（zh/en 文案表 + 切换器，localStorage 记忆）
2. `site/js/app.js`（工作台逻辑：state/key 管理、vibe 调用封装、渲染）
3. `site/app.html`（页面骨架 + 样式，复用 account CSS 变量扩展）
4. 官网导航加 App 入口（index/account header）
5. 部署 VPS site + 验证（真实 key 走通全流程）

