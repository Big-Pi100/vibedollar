# app（用户工作台）UI/UX 重构方案 — 2026-09-12

> 背景：owner 反馈「交互逻辑有点乱」「视觉上总不太满意」，要求用已装的 `skills/ui-ux-pro-max`
> 与 `skills/pencilplaybook` 系统性地过一遍。
> 本文 = **实测体检 + 定稿边界 + 视觉/交互规范 + 分阶段实施 + 可测量验收**。
> 前置定稿（不得推翻，只能在其内优化）：`docs/leads-workbench-ui-design-20260903.md`（§2.2/2.3 卡片与抽屉、
> §6 三条已定决策）、`docs/frontend-workbench-refresh-design-20260906.md`（A-amend1…6：缓存增量模型、
> 列表 220 字预览 + 全文进抽屉、卡片样式/交互只按 owner 明确要求改）。

---

## 1. 现状体检（全部可复算，脚本 `_tools/ui_audit.py`）

### 1.1 视觉：三处结构性成因

| # | 事实（实测） | 为什么看起来乱 |
|---|---|---|
| V1 | `vibe.css` 里有 **4 套主题**（`:root` 基础 + `[data-theme=midnight]` #0d1117 / `aurora` #0b0e17 / `brand-violet` #0f1117 / `paper` #f7f7fb 浅色），而 **`app.html` 硬编码 `data-theme="midnight"`** —— 但 09-03 的 app 设计稿写的是 `--bg #0f1117 / --accent #7c6cf0`（= `brand-violet`） | app 实际用的**不是它自己设计稿那套色**；四套主题里只有 midnight 被站点用满，其它三套结构不完全对齐（部分语义色缺失 → 代码里用硬编码 hex 兜底） |
| V2 | **字号 43 种**（11 / 11.5 / 12 / 12.5 / 13 / 13.5 / 14 / 14.5 / 15 / 17 …），而 `--fs-xs/sm/md/lg/xl` 这套 6 档量表**已存在却被绕过** | 半像素字号让层级无法被眼睛归纳；标签、徽标、正文、标题互相打架 |
| V3 | **间距 56 种 padding、70 种 margin**（`--space-1…8` 8 档量表同样被绕过）；圆角 13 种；行高 17 种 | 节奏不统一 → 卡片密度漂移、对齐靠手调 |
| V4 | 硬编码颜色 **97 处 hex（70 个不同值）+ 35 处 rgba（31 个不同值）** | 令牌改不动、换主题必然漏改；`#58a6ff` 与 `--c-accent` 两套蓝并存 |
| V5 | 正文用了 `--c-text-strong:#ffffff` 放在深色表面上 | 纯白在很暗的底上产生**光晕（halation）**，久看疲劳 —— PencilPlaybook 规定深色界面正文用 `#E2E8F0`/`#F1F5F9`，只有标题才用纯白 |

### 1.2 交互：状态与反馈缺口（实测规则数）

| 状态 | 现有规则数 | 判定 |
|---|---|---|
| `:hover` | 23 | 尚可（但 hover 亮度差是否 ≥8% 未逐处核对 —— PencilPlaybook 认为低于 8% 人眼看不见） |
| `:focus-visible` | 2（含 `vibe.css:207` 的**全局** `outline:2px solid var(--c-accent); outline-offset:2px`） | ⚠️ 全局环已合规（2px + offset 2px）；缺的是**逐组件一致性**：自定义控件（卡片行、徽标、tab）没有自己的焦点表达，也未被核对过 |
| `:active`（按下） | **0** | ❌ 点击无按下反馈（"点了没反应"的观感来源） |
| `:disabled` | **1** | ❌ 领取/提交禁用时几乎无视觉差异（规范：40% 不透明 + not-allowed，且保持 ≥3:1） |
| loading（spinner/skeleton 视觉） | **0** | ❌ `busy()` 只改按钮文字 + `disabled`；`showSkeleton()` 只有一个全局骨架屏 |
| error / empty | 2 / 4 | 有但零散 |
| `transition` | 4 | 过渡基本没用；规范：颜色 150ms、位移/阴影 200ms |
| `prefers-reduced-motion` | 2 | ✅ 已有兜底（保留） |

### 1.3 对比度实测（按**当前生效**的 `midnight` 主题算，脚本 `_tools/contrast_audit.py`）

| 组合 | 比值 | 要求 | 判定 |
|---|---|---|---|
| 正文 `#e6edf3` / bg `#0d1117` | 16.02 | ≥4.5 | ✅ |
| 正文 / 卡片 `#161b22` | 14.64 | ≥4.5 | ✅ |
| 次要文字 `#8b949e` / bg | 6.15 | ≥4.5 | ✅ |
| **最弱文字 `#6e7681`（--c-faint）/ bg** | **4.12** | ≥4.5 | ❌ 小字用即不达标 |
| accent / ok / warn / err 在 bg 上 | 7.49 / 7.45 / 7.50 / 5.65 | ≥4.5 | ✅ |
| **控件边界 `#30363d`（--c-border）/ bg** | **1.55** | ≥3（UI 组件） | ❌ 输入框/复选框边界不达标 |
| 控件边界 / 卡片 | 1.42 | ≥3 | ❌ 同上 |

> 现成可用的替换值（已算）：控件边界 → `#656d76`（bg 3.61 / 卡片 3.30 ✅）；最弱小字 → `#7d8590`（5.07 / 4.64 ✅）或直接改用 `--c-muted`。
> 装饰性分隔线不属于"UI 组件"，可继续用低对比灰；但**输入框/复选框/可聚焦控件**必须 ≥3:1。
> 另三套主题的正文/次要文字对比度都达标（aurora 7.75 / brand-violet 6.85 / paper 6.19），问题集中在**控件边界**这一档。

### 1.4 交互：结构与反馈路径

| # | 事实 | 问题 |
|---|---|---|
| I1 | **三套提示通道并存**：`toast()`→`#sub-msg`、`pendMsg()`→`#pend-msg`、`setMsg()` | 同一类"成功/失败"消息出现在三个不同位置，用户得先找消息在哪 |
| I2 | **确认对话框用原生 `window.confirm`**（「领取一批」= 计费动作、提交判定也走它） | 无法样式化/无法 i18n 统一/阻塞式/浏览器间不一致；计费这种高风险动作最不该用原生 confirm |
| I3 | 相关线索/回收卡片有显式「详情」入口，**待评分卡片可点但无任何指向性**（无 cursor、无入口） | 同一系统里三种卡片的可点性表达不一致（今天已把待评分卡片接到同一抽屉，但缺指向提示） |
| I4 | 徽标 = 服务端库存；列表 = 本会话基线 + 增量 | 会出现「徽标 5、列表 4」这类自相矛盾（已解释成因，但界面没有提示） |
| I5 | §6 定稿的**「勾选多条批量评」未实现**（现在只有 标记 → 提交） | 定稿承诺与现状有缺口 |
| I6 | 五 tab 骨架不齐：相关线索有筛选（`relFlt`），回收/待评分没有；空态/阻断原因只在待评分 tab 有 | 每个 tab 的能力与信息层级不一致 |

---

## 2. 两个 skill 给出的硬指标（本次要落到的标准）

**`skills/ui-ux-pro-max`**（规则表 + `references/`）：
- 组件的**状态集必须齐**：default / hover / **focus** / **active** / **disabled** / loading，优先级 disabled > loading > active > focus > hover。
- 焦点环：**2px + offset 2px**，颜色 primary，offset 用背景色（`box-shadow: 0 0 0 2px bg, 0 0 0 4px ring`）。
- 过渡：颜色 150ms `ease-in-out`；位移/阴影 200ms `ease-out`。
- 尺寸：按钮 32 / 40 / 48（圆角 6px）；**卡片圆角 ≤8px**（>8px 显得"消费级/随意"）；图标 ≥16px、描边 1.5（强调 2）。
- 对比度：正文文本 ≥**4.5:1**，UI 边界/图标 ≥**3:1**，焦点指示 ≥3:1；**不得只靠颜色**表达状态。
- 禁用：`opacity` + `pointer-events:none` + `cursor:not-allowed`，且保持 ≥3:1。
- Dialog 规格：sm 384 / default 512 / lg 640 / xl 768 —— 用它替掉原生 confirm。
- 徽标：sm 20px / default 24px / lg 28px；表格行高 紧凑 40 / 默认 48。
- 推荐色板（`--domain colors saas`）：**SaaS (General)** primary `#2563EB`、accent `#EA580C`、bg `#F8FAFC`、fg `#1E293B`；**Micro SaaS** primary `#6366F1`、accent `#059669`、bg `#F5F3FF`、fg `#1E1B4B`（浅色版）。
- 引用到的反模式（要避免）：硬编码 hex 取代令牌、只靠 hover、0ms 瞬时状态变化。

**`skills/pencilplaybook`**（Perceptual Design Defaults；注意：它是 Pencil.dev 画布工具，本机没有对应的 MCP 工具，因此**只取其规则、不用其画布**）：
- 字距：≥56px 用 −0.03em；32–48px 用 −0.015em；14–18px 用 0；**≤12px 用 +0.015em**（小字号字距要放开，否则挤成一团）。
- 行高：正文 ≥1.5（WCAG 1.4.12）；标题 1.1–1.2。正文行宽 45–75 字符（65 最佳）。最小字号 10px。
- 深色界面正文 `#E2E8F0`/`#F1F5F9`（**不要纯白**）；禁用 40% 不透明（50% 会变成"抢戏的幽灵"）；hover 亮度差 ≥8%。
- 动效：100ms 下限、标准 200–300ms、上限 400–500ms；进入 `cubic-bezier(0,0,.2,1)`、退出 `cubic-bezier(.4,0,1,1)`、屏内移动 `cubic-bezier(.4,0,.2,1)`。
- 间距：触屏目标 44×44，桌面最小 24×24；主按钮高 40–44，紧凑 32；卡片圆角 ≤8，按钮 6；焦点环 offset 2px。

---

## 3. 交互逻辑怎么理顺（IA 与规则）

### 3.1 信息架构（不改定稿，只明确层级）

```
L0 账户层   顶栏：key 状态 · 余额/配额 · 语言 · 登出
L1 订阅层   左栏 #subList（每项：产品名 + 状态 + 待评分/相关/回收 三个数）+ 连接引导
L2 工作台   一个订阅 = 一个工作台：头部（产品 + 状态 + 主操作「领取一批」）+ 五 tab
            待评分 | 相关线索 | 回收 | 词表 | 供需
L3 条目详情 抽屉（一个组件）：标签订（subreddit/来源/分数/时间/状态）→ 原文链接 → 命中理由 → 正文全文
```

### 3.2 统一"动作 → 确认 → 进行中 → 结果 → 状态"五段式

| 段 | 规则（全站一致） |
|---|---|
| 动作 | 计费/不可逆动作（领取、提交判定、取消订阅）按钮用实心 primary；可逆动作用 ghost/secondary |
| 确认 | **自研 dialog**（≤512px）：标题一句话 + 影响清单（条数/费用/期限）+ 主/次按钮；**不再用 `window.confirm`** |
| 进行中 | 按钮：spinner + 文案替换 + `disabled` + `aria-busy`；列表级：skeleton（行占位，不用全局遮罩） |
| 结果 | **统一 toast**（右上角栈，成功 4s 自动消失、失败不自动消失且带「重试」）；行内校验错误留在字段下 |
| 状态 | 列表行自己表达状态（待评分=待办、相关=已交付、回收=已排除），不靠颜色单独表达（图标+文案） |

### 3.3 五 tab 统一骨架（每 tab 都有这五块）

```
[标题 + 一句说明]            ← 现在只有待评分有
[工具栏]  筛选 · 排序 · 刷新   ← 现在只有相关线索有筛选
[列表]    行高 40/48、卡片/行二选一但五 tab 一致
[空态]    空态卡：为什么空（阻断原因）+ 下一步动作（现在只有待评分有）
[错误态]  行内错误条 + 重试
```

### 3.4 判定闭环（含补齐 §6 定稿的批量勾选）

- 单条：卡片上「相关 / 无关」→ 标记（不提交）→ 底部「提交 N 条判定」。
- 批量（**补做**）：卡片左上复选框 + 工具栏「全选 / 已选 N」+ 批量「相关 / 无关」→ 一次提交多元素
  （`vibe_submit_score` 本就支持数组）。
- 提交后：`delivered` 进相关线索、`rejected` 进回收，两组徽标即时 +1，待评分 −N（已是现状）。
- 抽屉里**只读**（正文/理由/链接），判定仍在卡片上 —— 与 09-03 定稿一致。

### 3.5 消除两处自相矛盾

- **徽标 vs 列表**：徽标改用与列表同源的"服务端库存"，并在列表头部标注「服务端库存 · 刚刚同步」；
  若当前列表是会话增量（首拉未完成），显示「本会话视图 · 点刷新对账」。
- **卡片可点性**：所有可点卡片统一 `cursor:pointer` + hover 边框提亮（≥8% 亮度差）+ 右侧固定「详情」
  入口（复用既有 `.act-detail` 模式；**不新增卡片内元素**，尊重定稿）。

### 3.6 键盘与无障碍（现在几乎为零）

- Tab 序：侧栏 → 工具栏 → 列表行 → 抽屉；行内 Tab 序：判定按钮 → 理由输入 → 详情。
- 所有可点元素 `:focus-visible` 有 2px ring（offset 2px）；抽屉 Esc 关闭（已有）；抽屉打开时焦点锁在抽屉内。
- 徽标/状态除颜色外必须带文字或图标（现多为纯色点）。

---

## 4. 视觉系统（token 化，一次收敛）

**颜色（每套主题同结构、只换值；app 只认一套）**
```
表面  --bg #0d1117 · --surface #161b22 · --surface-2 #1c2128 · --surface-3 #21262d
边界  --border #30363d（装饰分隔线）· --border-control #656d76（输入框/复选框/可聚焦控件，≥3:1）
文字  --text #e6edf3 · --text-strong #fff（仅标题）· --muted #8b949e ·（--faint 并入 muted 或改 #7d8590）
      ※ 正文在深表面上用 #e2e8f0 级别，取消"正文用纯白"
语义  --accent #58a6ff · --ok #3fb950 · --warn #d29922 · --err #f85149（各配 --*-soft 背景）
```
（你选浅色版的备选色板：skill 的 Micro SaaS `#6366F1 / #059669 / #F5F3FF / #1E1B4B`；
或 SaaS (General) `#2563EB / #EA580C / #F8FAFC / #1E293B`。两套同结构、只换值。）

**字号量表（8 档，取代 43 种）**
```
11 · 12 · 13 · 14 · 16 · 18 · 22 · 28     行高 1.5（正文）/ 1.25（标题）
字距 −0.015em(≥22) · 0(13–18) · +0.015em(≤12)
```

**间距量表（8 档，取代 56/70 种）**：`4 · 8 · 12 · 16 · 24 · 32 · 48 · 64`
**圆角**：卡 8 · 按钮/输入 6 · 徽标 999
**阴影 3 档** + **动效**：颜色 150ms ease-in-out；位移/阴影 200ms ease-out；进入/退出用 pencilplaybook 曲线
**密度**：行高 40（紧凑·默认）/ 48（宽松）；点击目标 ≥32px（桌面）/ ≥44px（触屏）；图标 16/20、描边 1.5

**验收时用脚本核**：app CSS 内硬编码颜色 = 0、字号取值 ≤8、间距取值 ≤8 档、对比度全绿。

---

## 5. 分阶段实施（每阶段可独立上线 + 可回滚）

### P0 — 无争议的一致性修复（低风险，建议立刻做）
1. **明确主题归属**：app 到底用哪一套？现状是 `app.html` 硬编码 `midnight`，设计稿写的是 `brand-violet` ⇒ 二选一写进定稿，并让四套主题的语义色结构对齐（消除 V1 与硬编码兜底）。
2. **对比度两处硬伤**：控件边界（输入框/复选框）`#30363d`(1.55) → `#656d76`(3.61)；最弱小字 `--c-faint #6e7681`(4.12) → `#7d8590`(5.07) 或直接并入 `--c-muted`（§1.3 已给可复算的替换值）。
3. 补交互态：`:active`（按下降一档）、`:disabled`（40% + not-allowed + 保持 ≥3:1）；给卡片/徽标/tab 补逐组件焦点表达（全局环已有，保留）。
4. 正文不再用纯白：深表面正文改 `#e2e8f0` 级（V5）。
5. 提示统一：三套消息通道合一（I1）。
6. `window.confirm` → 自研 dialog（I2；领取/提交/取消订阅三处）。
7. 卡片可点性统一（cursor + hover 提亮 + 详情入口）（I3）。
> P0 全是"补齐/统一/纠数值"，不改布局与信息架构，风险最低，可单独上线。

### P1 — 视觉系统落地（P0 之后）
8. 字号收敛到 8 档、间距收敛到 8 档、圆角/阴影/行高收敛（V2/V3/V4）。
9. 卡片与列表密度统一（行高 40/48；卡片 padding 只用 12/16/24）。
10. 其余三套主题补齐同结构语义色（或明确只保留需要的主题），去掉硬编码兜底。
11. 动效：hover ≥8% 亮度差、颜色 150ms、位移 200ms，全部带 `prefers-reduced-motion` 兜底。

### P2 — 交互重构（需要你确认范围）
11. 五 tab 统一骨架（工具栏/空态/阻断原因/骨架屏）（I6）。
12. 批量勾选判定（补齐 §6 定稿）（I5）。
13. 徽标/列表同源 + 同步提示（I4）。
14. 抽屉统一覆盖三来源（相关/回收已接，待评分今天已接）+ 焦点锁。

---

## 6. 待你定的三件事

1. **主题方向**：A 保持深色（推荐，与现有站点/landing 一致）；B 做浅色工作台（数据密度高、白天看更清爽，按 skill 色板）；C 双主题（默认深色，浅色可切）。
2. **P2 是否包含"批量勾选判定"**（§6 定稿有、现状没有）。
3. **节奏**：是否按 P0 → P1 → P2 依次上线（每阶段我都会给 before/after 截图 + 实测数据 + 可回滚备份）。

> owner 2026-09-12 已定：主题沿用 **midnight**；P0 **全做**；按 **P0 → P1 → P2** 依次上线。

---

## 7. 细节统一：三条硬规则 + 机器检查（2026-09-12）

> owner 原话：「不仅是这些架构上的问题，你要看的是交互细节 …… 你要知道统一什么才能统一不是空谈架构，
> 你要知道怎样是正常的视觉，才能纠正错误的」。本节即"统一什么"的可执行版本。

### 7.1 三条规则（做什么叫"正常"）

| # | 规则 | 为什么这是"正常" | 反面（这次修掉的） |
|---|---|---|---|
| **R1** | **判定/状态动作 = 选择，用中性按钮 + 主色选中态；红绿只留给"破坏性动作"与"结果徽标"** | 相关/无关是可逆的**二选一选择**，不是成功/失败。业界（GitHub review、Linear triage、Zendesk）都是中性描边按钮 + 选中高亮；红/绿是**语义色**，滥用会让"哪个是主操作"无从判断，且红绿对色觉障碍用户不可辨（WCAG 1.4.1 不得只靠颜色传达信息） | `btn ok sm`（绿底）当"相关"、`btn ghost danger sm`（红边）当"无关"；相关线索的 有效/已触达/无效 也是绿/黄/红 |
| **R2** | **所有卡片同一个动作行 `.card-acts`：左=动作，右=导航（详情 / 看原帖），按钮 30px 高 / 12px 字 / 8px 间距** | 同一列表里三种卡片长得像一家人，用户不用重新学"按钮在哪"；动作固定在底部一行（内容多也不会跑位），导航固定在右端（与内容动作分开） | 待评分卡片动作在**底部**，相关/回收卡片按钮竖排在**右侧**（`.lead-side`），三种卡片三种形状 |
| **R3** | **卡片内长文本必须截断：产品名 2 行、标题 2 行、正文预览 3 行 + `overflow-wrap:anywhere`；截断配 `title` 悬停全文** | 卡片高度由"设计"决定，不能由"内容长度"决定 —— 否则长文本把卡片撑变形、列表节奏全乱 | 健康页产品名**完全没有截断**（实测产品描述 533px 高 → 卡片被撑到 ~640px，"卡片变形"） |

### 7.2 机器检查（防"纠正过又犯"）

`scripts/check_ui_conventions.py` 把上面三条固化成断言：

- **R1**：判定类标记（`data-pend-judge` / `oc-valid` / `oc-contact` / `act-recover`）附近不得出现
  `ok|warn|danger` 语义类；白名单只放**真正的破坏性/结果**动作（`oc-invalid`、`kwmgr-del`、
  `sf-del`、`wb-cancel`、`sub.cancel`）。
- **R2**：`pendRowHtml` / `renderRelatedPane` / `renderRecyclePane` 三个模板都必须含 `.card-acts`。
- **R3**：`page-app.css` 必须存在产品名/标题/正文预览的 `line-clamp` 规则。

**一正一反验证**（`_tools/verify_ui_check.py`）：把 R1 套到改之前的 `b9c36b9` 上 → **命中 5 处**
（1795/1797 的绿/红判定按钮、2357/2358 的绿黄红状态按钮、2522 的 warn 恢复）；
套到当前代码 → **0 处**。第一版正则因为模板把 class 与 marker 拆在不同字符串字面量里而**假通过**，
已改为"marker 前后语句窗口内所有 `class="` 片段合并判断"。

### 7.3 本次实测（CDP 真页面，只读）

```
健康页  产品名块 scrollHeight 533 → clientHeight 46 (2 行), clamped=true  ← 卡片不再被撑变形
待评分  .card-acts ✓ 按钮 = [相关][无关][详情][看原帖↗]  全部中性 (无 ok/warn/danger)
相关线索 .card-acts ✓ 按钮 = [标记成交/有效][标记已触达][标记无效(danger)] + [详情][看原帖↗]
回收    .card-acts ✓ 按钮 = [恢复并重评][详情][看原帖↗]
```
截图：`shots/app-detail-health.png` / `app-detail-pending.png` / `app-detail-related.png` / `app-detail-recycle.png`。

---

## 8. P1 落地：令牌量表 + 机械迁移（2026-09-12）

> 做法：不手改 500 行 CSS，而是写迁移脚本 `scripts/tokenize_css.py`（**先 `--report` 看映射，再 `--apply`**），
> 因为手工改会漏、会不一致，而脚本幂等且可复算。

### 8.1 量表（数字即像素值，写进 `vibe.css :root`）

```
字号   --fs-10/11/12/13/14/15/16/18/20/22        （10 档，消灭半像素）
间距   --space-2/4/6/8/10/12/14/16/18/20/24/32/40/48/64   （2px 节奏, 4px 为主）
圆角   --r-xs(4) --r-sm(6) --r-card(8) --r-md(10) --r-lg(14) --r-xl(20) + 999(pill)
行高   --leading-tight(1.15) --leading-head(1.3) --leading-body(1.5) --leading-ui(1.6)
```

### 8.2 效果（按**解析后的真实像素值**统计，`_tools/token_metric.py`）

| 维度 | 迁移前 | 迁移后 |
|---|---|---|
| 字号 | **17 种**（10, 10.5, 11, 11.5, 12, 12.5, 13, 13.5, 14, 14.5, 15, 16, 17, 18…） | **10 种**（= 量表，半像素清零） |
| 间距 | **24 种**（1,2,3,4,5,6,7,8,9,10,11,12,13,14…） | **12 种**（1 = 刻意保留的发丝线） |
| 行高 | **10 种**（1, 1.15, 1.2, 1.4, 1.45, 1.5, 1.55, 1.6, 1.7, 1.75） | **5 种**（1 = 图标紧排保留） |
| 圆角 | 5 种（本就在量表上） | 5 种（改为令牌引用） |

共 **294 条声明**被改写（85 字号 / 32 间距值 / 10 行高 + 其余为裸 px → 令牌引用）。

### 8.3 安全规则（脚本内置，避免"收敛把界面改坏"）

1. **1px 及以下不动** —— 发丝线/描边不能被吸附成 0（第一版脚本会把 `1px` 变 `0`，已修）。
2. **`line-height:1` 不动** —— 图标/徽标的刻意紧排。
3. **`var(..., #hex)` 兜底色不动** —— 只替换裸色值。
4. **吸附容差 ≤2px** —— 只消灭"任意值"，不追求 4px 整数网格（密集界面需要 2px 节奏）。
5. **令牌必须有定义** —— 迁移后核对"使用中的 40 个量表令牌全部已定义"，杜绝 `var()` 解析失败导致静默回退。

### 8.4 一条体检结论的更正

初版体检说"硬编码颜色 97 处"，那是把三份 CSS 合并统计的结果：**`page-app.css` 实际 hex=0、rgba=4**，
97 处几乎全在 `vibe.css` 的**主题定义本身**（四套主题的令牌值就该是 hex）与少量阴影 rgba。
所以颜色这一项 **app 层本来就是令牌化的**，P1 无需改色 —— 原结论说重了，以此为准。

### 8.5 线上核验（CDP，只读）

```
令牌解析:  --fs-13=13px  --space-12=12px  --r-card=8px  --leading-body=1.5
          --c-border-control=#656d76  --c-faint=#7d8590
实测元素:  .pend-title 13px/19.5px   .pend-body 12px/19.2px
          .act 按钮 12px / 高 30px / 圆角 6px / 边框 #656d76
          .card-acts 上边框 1px / gap 8px / padding-top 8px
溢出检查:  overflow = []   ← 无元素被内容撑破 (批量改写后布局未塌)
```
截图 `shots/app-p1-pending.png`；`page-app.css?v=20260912d`、`vibe.css?v=20260912c`（14 个页面统一）。

---

## 9. P2 进度：勾选批量判定（2026-09-12，1/2）

**补齐 09-03 §6 定稿的「单条独立评 + 勾选多条批量评」**（此前只实现了单条）。

- 卡片头部左侧加勾选框；列表上方加**批量工具条**：`全选 / 清空选择 / 已选 N` + 右端 `相关 / 无关`（未选时禁用）。
- 勾选是**纯客户端操作态**（不发请求、不计费）；点「批量相关/无关」把所选落成**标记**；底部既有
  「提交 N 条判定」统一回传（`vibe_submit_score` 本就收数组）—— 计费与判定口径完全不变。
- 清空选择**不撤销**已有标记（撤销用行内「撤销标记」）；判完/过期条目自动从勾选里剔除。

线上核验（CDP，只读，**未点提交**）：

```
初始    1 条 / 已选 0 / 批量禁用 / 提交 0 条判定(禁用)
勾 1 条  已选 1 (行高亮) / 批量可用 / 出现「清空选择」
批量相关 marked=1 / 勾选自动清空 / 提交按钮变「提交 1 条判定」(可用)
全选→清空  已选 1 → 0 / 批量禁用 / 标记保留(提交仍为 1 条)
期间 MCP 调用只有 vibe_leads(peek 只读) —— 无 vibe_submit_score 等写操作
```
截图 `shots/app-p2-batch.png` / `app-p2-batch-marked.png`。

**P2 剩余**：五 tab 统一骨架（工具栏 / 空态 / 阻断原因）、**骨架屏（loading 视觉仍是 0）**、
徽标与列表同源提示、抽屉焦点锁。

---

## 10. P2 收尾（2026-09-12，2/2）

| 项 | 之前 | 现在 |
|---|---|---|
| **统一 pane 骨架** | 待评分有标题+说明+操作；相关线索只有筛选条；回收只有一行 `deliv-hd`；空态三种写法 | 三者共用 `.pane-hd`（标题 + 一句说明 + 右端动作/同步）；空态统一为 `paneEmpty()`（图标 + 为什么空 + 下一步动作） |
| **骨架屏（loading 视觉 = 0）** | 加载中只有一行「加载中」文字；按钮 loading 只把文字换成「…」 | 列表加载 → 3 行 `.sk-row` 微光占位（`prefers-reduced-motion` 下关闭动画）；按钮 → `.busy` + `aria-busy` + 转圈（`busy()` 内建，领取/提交/刷新三处都有） |
| **徽标与列表同源提示** | 徽标=服务端库存、列表=会话基线，两者不一致时**没有任何解释** | 头部显示 `服务端 N · 本会话 M` + 「刷新」按钮（手动对账，符合 A-amend2 的"手动刷新兜底"） |
| **抽屉焦点锁** | Esc 可关，但 Tab 会跑到背后页面 | `_drawerTrap`：Tab/Shift+Tab 在抽屉内循环；关闭时焦点还原（原有）+ 移除监听 |

另：`pendRefresh()` 原来**没有任何进行中反馈**，现在走 `busy()`（实测点「刷新库存」120ms 后 `busy=true / aria-busy=true / 文案"加载中…"`，完成后恢复）。

### 10.1 线上核验（CDP，只读）

```
待评分   pane-hd 就位（标题+说明+刷新库存/领取一批）
相关线索  头部「相关线索 + 说明」+ 同步「服务端 3 · 本会话 3」+ 刷新
         筛选到 0 条 → 走统一空态（标题「该筛选下暂无线索」）
回收     头部 + 同步「服务端 1 · 本会话 1」+ 刷新
抽屉焦点锁 Tab ×6 → 焦点序列 A → dClose → A → dClose → A → dClose（始终在 #drawer 内）
按钮 loading 点「刷新库存」→ busy=true / aria-busy=true / "加载中…"；完成后 busy=false / "刷新库存"
```
截图 `shots/app-p2-empty.png` / `app-p2-pending.png`。

### 10.2 约定检查扩到 5 条（防同类回归）

`scripts/check_ui_conventions.py` 新增：
- **R4**：`T('…')` 用到的 i18n 键必须都有定义（否则界面直接显示原始 key）——本次核到 89 个键零缺失。
- **R5**：列表 tab 的加载态必须使用骨架屏（`skRows`），不许退回"一行加载中文字"。

### 10.3 三次踩同一个坑的教训（已固化为操作习惯）

改完 JS/CSS **必须先 bump `?v=`、再 `python scripts/check_asset_versions.py --update`**；顺序颠倒会把新
md5 记到旧版本号上，守卫形同虚设、Cloudflare 继续发旧副本（本轮我又犯了一次，复核才发现 app.html
仍是旧版本号）。另外：**多命令 bash 一律写成 `.sh` 文件再跑** —— 走 PowerShell inline 拼接时引号会被吃掉，
本轮因此失败两次（`sed` 没生效却"看起来成功"）。

---

## 11. 控件规格收口（2026-09-12，P2 尾巴）

体检发现 P2 引进 `.act` 之后，**同一个面板里并存多套小控件尺寸**——这是我自己造成的不一致：

| 控件 | 之前 | 现在 | 说明 |
|---|---|---|---|
| `.btn.sm` | padding 5px12px, min-height 0 → **≈27px** | **30px / 圆角 6px / 字 12px** | 与 `.act` 同尺寸 |
| `.flt-btn`（筛选胶囊） | 11px 字 / 圆角 999 / 3px11px → **≈21px 胶囊** | **30px / 圆角 6px / 字 12px** | 与同面板的动作按钮同尺寸 |
| `.act`（动作/选择） | 30px / 6px / 12px | 不变（作为基准） | — |

**chip（非交互标签）也统一形状**：`.tag` / `.st` / `.hb` / `.st-kw` 一律 **高 20px / 圆角 999 / 字 11px /
内距 0 8px**（只统一形状，颜色语义各自保留）；待评分卡片头部的裸文字 chip（`.pend-src/.pend-kw/.pend-kwt`）
字号由 10/12 混用统一到 **11px**。

**分节说明补齐**：词表的三个分节（词表 / Sub 来源 / 搜索面）原来只有标题，现在都是「标题 + 一句说明」——
与其它 tab 的 `.pane-hd` 同形（`.pane-hd` 共 7 处）；词表两个空态改用统一 `paneEmpty()`。

线上核验（CDP，只读）：`.btn` / `.btn.sm` / `.flt-btn` 实测**全部 30px / 6px / 12px**；
`.st` 实测 **20px / 999px / 11px**；词表分节头显示「词表 (命中统计) (42) + 后台按命中表现自动增删…」、
搜索面显示「搜索面（Sub 清单）(5) + 匹配只发生在这份清单内…」。截图 `shots/app-p2-kw.png`。

约定检查增至 **7 条**：新增 **R6** 小控件单一尺寸（`.act`/`.btn.sm`/`.flt-btn` 必须都是 30px）、
**R7** 分节必须带说明（`kwmgr.kwSub/subSub/sfSub` 键存在）。

---

## 12. CI 事故复盘：资产 md5 与行尾（2026-09-12）

**现象**：CI 的 `check_asset_versions.py` 报 10 个资产"内容变了但 ?v= 没变"，其中
`page-about.css` / `page-blog.css` / `account.js` / `mcp-client.js` **我根本没改过**。

**根因（不是漏 bump）**：开发机 `core.autocrlf=true` → 工作副本 CRLF；GitHub runner 默认不做行尾
转换 → 检出 LF。我用 `--update` 刷新清单时是在 Windows 上跑的，写进清单的是**CRLF 的 md5**，
CI 拿 LF 内容一比对必然失败（与 `?v=` 无关）。也就是说：**校验脚本自己在两个平台上算出了不同的值。**

**两层修**：

1. `scripts/check_asset_versions.py::md5()` 改为按**仓库存储形态**哈希：读字节后 `CRLF→LF` 归一
   （index 里存的就是 LF）。这样无论检出是 LF 还是 CRLF，算出的 md5 都相同 —— **校验对行尾免疫**。
2. `.gitattributes` 把资产类型也钉成 LF（`*.css/*.js/*.html/*.json/*.xml/*.txt`），并把二进制
   显式声明为 `binary`（`*.woff2/*.db/*.png/...` —— 它们内部本来就有 `0x0D` 字节，绝不能被转换）；
   同时把 `site/` 下 26 个 CRLF 工作副本归一化（`git diff --numstat` 为空 = 零内容差异，
   剩余 11 个含 CR 的全是 woff2/db 二进制，刻意不动）。

**验证方式（不靠推理）**：`git archive HEAD` 导出提交内容到临时目录，用**真正的检查器代码**跑一遍
→ 33 个资产全部一致；另逐个比较"归一化后的工作副本 md5"与"git index blob md5"，33/33 全等
（脚本 `_tools/ci_sim_check.py` / `_tools/verify_asset_parity.py`）。

**同一根因（CRLF）已经咬了我三次**：① 部署 shell 脚本到 Linux 直接语法错误；② 资产 md5 与 CI 不一致；
③ PowerShell inline bash 把 `sed` 的引号吃掉导致 bump 没生效却"看起来成功"。
收口办法就是本次这两条：**属性钉死行尾 + 校验按存储形态哈希 + 多命令 bash 一律走 `.sh` 文件**。

> 附带一条工具纪律（本次又中）：**提交信息一律用 write 工具写文件**，不要用
> `Set-Content -Encoding utf8` —— PowerShell 5.1 会加 BOM，`git log` 里主题行首出现不可见字符
> （2026-09-12 已发生两次，第二次靠 `--amend` + `--force-with-lease` 修回）。

### 12.1 同日第二个 CI 事故：工作流引用了已删除的脚本

**现象**：deploy job 在 py_compile 阶段挂掉，报 `FileNotFoundError: 'scripts/gen_emails_by_sub.py'`
（一段 Python traceback，"语法验证失败 — 中止部署"）。

**根因**：该脚本与 `scripts/gen_queue.py` 早在 `f90e393`（V1 内容管线归档，用户确认无手动运营）
就已从仓库删除，但 `.github/workflows/deploy.yml` 的**三处**仍在引用它们（触发路径过滤 /
py_compile 列表 / tar 打包列表）→ CI 每次都挂，报错形态还看不出是"工作流引用了不存在的文件"。

**修**：三处各删掉这两个路径；新增 `scripts/check_deploy_refs.py` 作为守门，并加进工作流
（在部署步骤前跑），报错从 traceback 变成一句"deploy.yml 引用了不存在的文件: …"。

**守门的第一版是无效的**（又是"假通过"）：只匹配带引号的路径 + `python xxx.py` 紧跟的路径，
而本次事故恰恰是**续行里的裸路径**（`scripts/backfill_sub_domain.py scripts/gen_emails_by_sub.py \`）。
改成扫所有裸 `scripts/… /case_sources/…` token（先剥掉注释行）后，反证才通过：
注入一个已删除脚本 → 守门 exit 1 并点名；真文件 → 15 个路径全存在 exit 0
（反证脚本 `_tools/guard_falsify.py`，全程只读真文件、只写临时副本）。

> 通用教训：**守门脚本必须按"事故的真实形态"设计，并用反证证明它会失败** —— 否则它只是一段
> 让人安心的死代码（本项目已经出现两次假通过：资产版本号那次、这次）。

### 12.2 本地预推检查 + pre-push 钩子：把"红 push"挡在本地（2026-09-12）

**触发**：owner 指出「CI 你 push 就会有邮件通知」—— 每次 push 都拉一次 GitHub Actions 并给他
发一封邮件，而当天我因为"没在本地跑完 CI 的检查就推"造成**两次**失败邮件（12 与 12.1）。
邮件是 owner 的注意力成本，不能靠"下次注意"。

**做法**：`scripts/prepush_check.py` —— 把 CI 会跑的检查在本地按同一份清单跑一遍，任一失败退出码 1。

| # | 检查 | 对应 CI 步骤 | 复用的守门脚本 |
|---|---|---|---|
| 1 | 工作流 YAML 可解析 | 全部 | `yaml.safe_load` |
| 2 | deploy.yml 引用的脚本都存在 | 部署前 | `scripts/check_deploy_refs.py` |
| 3 | 资产版本号 `?v=` 与内容一致 | 资产 md5 | `scripts/check_asset_versions.py` |
| 4 | CSP 不变式（无内联 script/style/事件） | CSP 审计 | `scripts/csp_audit.py` |
| 5 | 首页完整性断言（产品 landing 未被覆盖） | 首页断言 | 同 CI 的 4 条 |
| 6 | UI 约定 R1–R9 | 无（本地新增） | `scripts/check_ui_conventions.py` |
| 7 | 部署脚本 py_compile（32 个文件） | py_compile | 同 CI 的同一份清单 |
| 8 | 站点生成后**已提交内容**不变 | rsync 前的生成 | geo_site_generator + gen_blog_index |
| 9 | 无明文凭据（镜像 `secret-scan.yml`） | Secret scan（每次 push 都跑） | 同款 `git grep` 正则 |

用法：`python scripts/prepush_check.py`（全跑，约 1 分钟）；`--fast` 跳过第 8 项；
`--only 3,8` 单跑（调试守门用）。

> 第 9 项是 2026-09-12 补的：`secret-scan.yml` **每次 push 都跑**（deploy.yml 有路径
> 过滤，多数提交不会触发部署），而本地镜像原先只覆盖了 deploy.yml 的步骤 ——
> 于是"凭据入库"这类问题要到远端才红。补上后同样做了反证：临时写入一行
> `vibedollar_`+32 位十六进制 → 第 9 项 FAIL 并点名文件行号；删掉后 9/9 通过。

**钩子**：`scripts/githooks/pre-push`（`.gitattributes` 里按 LF 钉死），启用一次即可：

```
git config core.hooksPath scripts/githooks
```

钩子跑的是**快速档**（`--fast`，第 1–7 项，跳过站点生成），失败即 exit 1 → push 被 git 拒绝。
**为什么钩子不跑第 8 项**：它要跑站点生成，会**改写工作区**、且要几十秒 —— push 时动开发者的工作区
是意外行为；而两次真实事故（12 与 12.1）都在快速档覆盖范围内。第 8 项留给手动全量跑与 CI 兜底。
钩子**不是替代 CI**，只是让"能一秒发现的低级错误"不要花 owner 一封邮件。

**第 8 项的判据写错过一次**：初版直接看 `git diff --numstat -- site`，把"我本地未提交的改动"
也算成差异 —— 而未提交的改动根本不会被 push，那个告警是假阳性（标签还写成"生成结果与仓库不同"，
误导）。改成只报**由生成导致**的差异：先记下生成前的 diff 集合，生成后取差集，
`after - before` 才是真差异（= 已提交的内容与生成结果不一致）。

**反证（两个方向都做了，都过）**：
- 假阳性方向：只改本地未提交的 `site/*` → 第 8 项 PASS（不该拦）；
- 真阳性方向：把一行注释**暂存**进生成产物 `site/sitemap.xml`（模拟"已提交但忘了重新生成"）→
  第 8 项 FAIL 并点名 `site/sitemap.xml`，`git restore --staged` + `git checkout` 还原后恢复 PASS。
- 整体：往 CSS 里加注释但不 bump `?v=` → 6/8 通过、exit 1（资产版本号 + 站点生成同时报），
  还原后 8/8。**证明这个钩子真的会拦，而不是"看起来在跑"** —— 该状态下快速档同样失败（第 3 项），
  所以钩子这一层也拦得住。

---

## 13. owner 四条反馈的落地（2026-09-12 晚，P2 之后）

**owner 原话（截图）**：
> ① 「Email alerts On · we email you when candidates pile up」——邮件开关你为什么不用个开关组件
> 而是用个卡片？又难看又没有状态。
> ② Keywords/Subs 这个 tab 很乱，要好好设计。
> ③ `[Last year we hit #6 here…] Lead source subreddits (1)` 和
> `[Last year we hit #6 here…] Search face (sub list) (1)` 为什么要分成两个表格？
> ④ sub 管理还和 sub 状态表格分开，简直乱套。历史为什么不在最下边。
> sub/kw 本来就是按 product 隔离的，你还用 product 描述作为标题又长又乱又没必要。

### 13.1 邮件提醒 → 真开关（不是卡片）

- 原来复用侧栏卡片类 `.side-healthbtn`（那是"可点卡片"，**没有开关语义也没有状态反馈**），
  状态只写在 meta 一行文字里 → 看不清是开是关。
- 现在：`.side-switchrow`（左标签 + 右 pill 开关）+ 新组件 `.sw/.sw-track/.sw-knob/.sw-state`。
  **状态三重表达**：轨道配色（off 灰 / on 强调色）+ knob 位移 + 短状态字（开·关，`notify.stOn/Off`）；
  长句（"候选积压时邮件通知你"）降级为 `title` 提示，不再占一行。
  `role="switch"` + `aria-checked` 保留（无障碍），`id="sideNotify"/"sideNotifyMeta"` 契约不变。

**顺带修掉一个真会坏的 bug**：`busy(btn, true)` 会把按钮 `textContent` 换成 `…` —— 对
**内部含 span 的复合控件**（就是这个开关）会直接销毁 track/knob 结构，且恢复时只写回纯文本，
**永久坏掉**。现在 `busy()` 先判 `btn.children.length`：复合控件只切 `disabled` + `.busy`，
不改写文本。

### 13.2 「词表 / Sub」tab 重排

| 反馈 | 改法 |
|---|---|
| ③ 两张表重复 | **合并为一张**：清单（`vibe_sub_list_update(mode=list)`）∪ 命中统计（`vibe_subs`）→ `Sub / 状态 / 入池 / new / sent / 相关 / 无关 / ✕|＋`。删掉 `renderSubList` 与 `#kwmgrSubList` |
| ④ 管理与状态分离 | 同一张表里：状态列（库内可搜/需取货/排队中）+ ✕ 移除 / ＋ 加回；清单里 0 产出的 sub 也在表内，不再"看不见" |
| ④ 历史位置 | 分节顺序改为 **词表 → Sub 表 → 搜索框/结果 → 优化历史（最下边）** |
| ⑤ product 前缀 | 三处标题去掉 `[product…]`（tab 本身已按订阅隔离，重复且长） |

### 13.3 数据契约验证挖出的真问题（不在反馈里，但更值得看）

用**线上真实返回**复算合并表（`_tools/verify_submerge_contract.py`），owner 的 sub 367：

```
清单 5 个 sub（DogDayCare / Dogwalking / petsitting / RoverPetSitting / …）
但有命中统计的 sub 共 17 个 → 12 个"未列入"（有产出但已不在搜索面）
```

旧界面把这 12 个和真正在清单里的 5 个**混在同一张"线索来源"表**里，完全看不出区别。
现在：**在清单的在前（按入池降序）→ 未列入的沉到表底**（状态标"未列入"，可按 ＋ 加回），
提示行追加 `另有 {n} 个 sub 有历史候选但未列入搜索面`（`sf.noteStale`）。

字段契约逐项对上（清单 `{sub,status}` / 统计 `{sub,pooled,new,sent,delivered,rejected}`）→
没有"字段名写错导致静默显示 0"的问题。

### 13.4 验证

| 手段 | 结果 |
|---|---|
| `prepush_check --only 3,6` | ✅ 资产版本一致 + UI 约定 R1–R7（含 R4 i18n 无缺键） |
| `_tools/check_app_static.py`（本轮新增） | ✅ HTML 标签平衡 / 分节顺序（历史在最后）/ 无 product 前缀 / `kwmgrSubList` 已移除 / `busy` 复合保护在位 |
| 线上 blob 对账 | ✅ `app.html` `1776efa0…` / `app.js` `a2e5ca9b…` / `app-texts.js` `250c5b0f…` / `page-app.css` `2df9b2bb…` 四件与 git HEAD blob md5 MATCH |
| 版本 | `page-app.css ?v=20260912i`、`app.js ?v=20260912q`、`app-texts.js ?v=20260912m`（CI 已部署） |

### 13.5 残留与**一处判断更正**

1. ~~`vibe_sub_list_update(mode=list)` 的返回只有 `{sub,status}`，没有 `pull_state`/`pull_posts`，
   要显示取货进度得先让服务端补字段~~ → **上一轮这里是误判，本轮核实并更正**：
   服务端**本来就回传**取货进度（`mcp_server.py` 3437–3458 行）：
   `pull_state ∈ queued/fetching/fetched/failed` + `pull_posts`/`pull_comments`/`pull_err`
   + `pull_queued_at/pull_since/pull_done_at`。**只是仅对 `status=needs_pull` 的 sub 生成**
   （`in_pool` 的 sub 提前返回 `{sub,status}` —— 因为"库内可搜"就是终态，没有进度可言）。

   **为什么线上看着只有两态**：owner 那份清单里 5 个 sub **全是 `in_pool`**；而且全库当前
   **零个 `needs_pull`**（所有清单内 sub 都在 `sub_monitor` 池内）→ 取货态分支根本没机会触发。
   见 §13.6 的白盒验证。

2. `sf.title` i18n 键已无人使用（合并后该分节标题改用 `kwmgr.subTitle`）；保留不删（无副作用）。

---

## 13.6 一键加回「未列入」+ 取货进度白盒验证（2026-09-12 晚，owner 定调"做"）

### 13.6.1 先核实再动手（避免做无用功）

对 owner sub 367 的 12 个"未列入" sub 逐个查 `sub_monitor` / `sub_pull_request`：

```
未列入 12 个 → **11 个已在池内**（加回即刻可搜，不触发取货）
                仅 r/PetBoarding 不在池内（需取货）
```

→ 所以"一键加回"是一次**低成本、即时生效**的操作，不是"再拉 12 个 sub 的货"。

### 13.6.2 一键加回（前端）

- Sub 分节头部新增 `#sfAddStale`（`.u-display-none` 默认隐藏，**仅在有"未列入"项时出现**），
  标签带数量：`＋ 全部加回 (12)`；
- 点击 → `vibe_sub_list_update(subscription_id, subs=[…12 个…], mode='add')`
  —— **一次调用 = 1 次 write**（数组批处理，不逐个占限流窗）；
- 用服务端回传的 **`queued_for_pull`** 告知结果，不用猜：
  `已加回 12 个 sub；其中 Q 个已入取货队列（服务器批量取货后即可搜），其余库内即刻可搜`；
- 之后：刷新清单 + 失效词表缓存（命中统计/历史可能变化）+ 重算 pending 阻断原因。

**端到端验证（在营销订阅上做，跑完还原，不碰 owner 账号）**：
`_tools/verify_addstale_path.py` → sub 364：清单 20 → add `r/3Dprinting` → 复核
`{'sub':'3Dprinting','status':'in_pool'}`、`queued_for_pull=[]` → remove 还原 → 20。
**加回/移除闭环正常，状态已还原。**

### 13.6.3 取货进度：白盒验证（线上零个 needs_pull，看不到真机）

`_tools/check_sf_status.py`：从 `site/js/app.js` **原文**抽出 `sfStatusTxt`/`sfStatusCls`
（不是我的复述），用 node 跑 5 种状态：

| 输入 | 状态列文案 | 类 |
|---|---|---|
| `status=in_pool` | 库内可搜 | ok |
| `needs_pull` + `pull_state=queued` | 排队中 | warn |
| `needs_pull` + `pull_state=fetching` | 取货中 | warn |
| `needs_pull` + `pull_state=fetched, pull_posts=961` | 已入库 +961 | ok |
| `needs_pull` + `pull_state=failed` | 取货失败 | err |

→ **五种全出文案**，取货进度分支不是死支；等真有 needs_pull 的 sub 进清单就会显示。

### 13.6.4 验证与线上

| 项 | 结果 |
|---|---|
| `prepush_check --only 3,6` | ✅ 资产版本 + UI 约定 R1–R7 |
| `check_app_static.py` / `check_sf_status.py` | ✅ 标签平衡 / 分节顺序 / 无 product 前缀 / 取货态 5/5 |
| 线上 blob 对账 | ✅ `app.html 69576418…`、`app.js de382b74…`、`app-texts.js ca9afea8…` 与 git HEAD blob md5 MATCH |
| 版本 | `app.js ?v=20260912r`、`app-texts.js ?v=20260912n` |

> **我没替你点那 12 个 sub 加回**（那是改你的生产搜索面）：按钮已经在那儿，点一下即可；
> 命令行等价物是 `vibe_sub_list_update(subscription_id=367, subs=[…12 个…], mode='add')`。
> 要我用 agent 侧执行也可以 —— 说一句就行。

---

## 13.7 「下拉菜单中英文混杂」—— 词型文案收敛 + 新增 R8/R9（2026-09-12 晚）

**owner 原话**：`tail(长尾需求) / entity(核心词) / competitor(竞品) / comment(评论信号)` ——
**下拉菜单中英文混杂**。

### 13.7.1 查下去发现是**一类**问题，共 4 处（不止下拉菜单）

| # | 位置 | 问题 |
|---|---|---|
| 1 | 加词下拉 `<option>` | 写死 `tail (长尾需求)` —— **英文 token + 中文注解**，且**完全不随语言切换**（英文界面里照样显示中文） |
| 2 | 词表类型列 | `typLbl` 里 `entity: 'entity'` **硬编码** → 中文界面里其余显示"长尾需求/竞品对比"而 entity 显示 `entity` |
| 3 | 线索卡片的词型标签（4 处三元链） | `kwType === 'competitor' ? … : (kwType === 'comment' ? … : T('lead.kwTail'))` —— **entity 落进 tail 分支** → 标签是**错的**（核心词显示成"长尾需求"），不只是没翻译 |
| 4 | 加词输入框 / sub 搜索框 placeholder + 优化历史的 `batch ` 前缀 | `add a keyword…`、`batch 2026…` 硬编码英文 → 中文界面里混杂 |

### 13.7.2 改法

1. **一处定义全站一致**：`lead.kwEntity` 补上（zh 核心词 / en core noun），四型共用
   `lead.kwTail/Entity/Competitor/Comment`；新增 `kwTypeLabel(t)` 统一取值 ——
   下拉、词表类型列、4 处线索卡片全部改走它（顺带修掉 entity 落错分支的**标签错误**）。
2. **下拉只显示当前语言的类型名**（不再拼英文 token）；API 值仍由 `value="tail|entity|…"` 承载。
3. **`lang.js` 新增 `data-i18n-ph`**（占位符 i18n）—— 此前 placeholder 只能靠 JS 逐个硬编码设置，
   漏一个就是一处混杂。现在任何元素加 `data-i18n-ph="key"` 即可随语言切换。
4. 优化历史 `batch <id>` → `T('kwmgr.histBatch') + ' ' + id`。

### 13.7.3 固化成断言（防复发）：R8 / R9 / R10

`scripts/check_ui_conventions.py` 新增三条：

- **R8**：`app.html` 里每个 `<option>` 必须有 `data-i18n`（否则不随语言切换）；
- **R9**：每个非空 `placeholder` 必须 `data-i18n-ph`，或文案已在 `app-texts.js`（zh/en 任一），
  或属技术占位白名单（如 key 示例 `vibe_…`）；
- **R10**：`app.html` 里**含中文的可见文本节点**，其宿主标签必须有 `data-i18n`，
  或该元素 id 在 `app.js` 的 `applyLang` 映射表里（旧的 `[id, key]` 机制，仍会切换）——
  否则就是写死的文案（注释先剥掉，注释里的中文不算文案）。
  > 探可行性时先只打印命中：全文件仅 1 处 `<h2 id="authNeedKey">需要 API Key</h2>`，
  > 而它正是用旧映射表本地化的（`['authNeedKey','auth.needKey']`）→ 规则**认这条旧机制**就不会误报。

**反证（三条都做了，都指向具体行号并 exit 1）**：
- 把 `<option>` 改回写死的 `tail (长尾需求)` → `R8 <option> 缺 data-i18n: line 188`；
- 把输入框 placeholder 改成 `type a keyword here…`（不在 app-texts 里）→
  `R9 placeholder 未 i18n 且文案不在 app-texts: line 182 "type a keyword here…"`；
- 插入一个写死中文的 `<span>` → `R10 写死的中文文案 (不随语言切换): line 171 "测试写死文案"`；
- 三处还原后 10/10 通过。**证明这三条真的会拦。**

### 13.7.4 同步

- `scripts/prepush_check.py` 第 6 项描述 `UI 约定 (7 条)` → `(10 条)`；
- 版本：`app.js ?v=20260912s`、`app-texts.js ?v=20260912o`、`lang.js ?v=20260912a`；
- 全量 `prepush_check.py` **9/9 通过**（含站点生成后内容不变）；UI 子检查 **R1–R10 通过**。

---

## 13.8 加载阶段"三个不存在的框体"（owner 截图，2026-09-12 晚）

**owner 原话**：`ok，app页面登录的时候，加载阶段会有三个不存在的框体出现，检查一下`

### 13.8.1 根因：门槛页与骨架屏**叠在一起**

`gate()` 里"**有 key 但没有 sessionStorage 缓存**"的分支（新标签页首次打开就走这里）：

```js
    } else {
      showView('auth');        // ← 显示「需要 API Key」门槛页
      showSkeleton(true);      // ← 同时打开骨架屏 (3 个空卡片)
      refreshDashboard();
    }
```

`#skeleton`（三个 `.skel-card`）与 `#view-auth` 是 `#appMain` 里的兄弟节点，于是**两者同时可见**
——截图里三个空骨架卡就叠在登录卡上方。更矛盾的是：左侧显示的是 `#sideAuth`（未登录 hero，
写着"Paste your API key to open the workbench / 没有 key? 免费注册"），而这条路径的前提恰恰是
**用户已经有 key 了**。

### 13.8.2 改法：给加载态一个真正的视图

- `showView` 支持 `'loading'`：**所有 view 隐藏 + 骨架屏显示 + 侧栏用已登录壳**（`#sideMain`），
  不再是未登录 hero；视图名提为 `VIEW_NAMES` 常量，骨架屏只在 `showView` 里被切换（单一来源）；
- `gate()` 无缓存分支 → `showView('loading')`；
- `handleAuthSubmit()`：校验 key 期间也进 `'loading'`，校验失败/网络错误 → 回 `'auth'` 并提示；
- 顺带清掉 `openWorkbench` 里 `showSkeleton(true) … showSkeleton(false)` 的**死代码**
  （两点之间全是同步代码，骨架屏根本来不及绘制 —— 属误导性代码）。

### 13.8.3 守卫：`_tools/check_view_state.py`

从 `site/js/app.js` **原文**抽出 `showView`/`showSkeleton`，用桩 DOM 跑 5 个视图名：

| 视图 | view-auth | 骨架屏 | 未登录 hero | 已登录壳 |
|---|---|---|---|---|
| `auth` | on | off | 显示 | 隐藏 |
| `loading` | — | **on** | 隐藏 | 显示 |
| `subs` / `wb` / `health` | — | off | 隐藏 | 显示 |

断言：
1. **任何视图下 `view-auth.on` 与 `skeleton.on` 不得同时为真**（owner 报的那个 bug）；
2. `loading` 必须有骨架屏、无 view、无未登录 hero；
3. `auth` 反之；其余三个视图为已登录壳；
4. **调用点断言**：源码里出现 `showView('auth')` 紧跟 `showSkeleton(true)` 即 FAIL
   —— 原 bug 在**调用方**，`showView` 内部矩阵再对也拦不住这种写法。

**反证**：把 `gate()` 改回旧的 `showView('auth'); showSkeleton(true);` →
调用点断言点名 FAIL 并 exit 1；还原后矩阵 5/5 绿。
> 过程中还发现**我的断言脚本自己写错了**（`not x is True` 双重否定导致 4 条假 FAIL）——
> 修正断言后矩阵与代码都通过，证明是脚本的错不是代码的错。

### 13.8.4 验证

- `prepush_check.py` **9/9 通过**（UI 子检查 R1–R10）；`check_view_state.py` 通过；
- `app.html` / `app.js` 与线上 blob md5 **MATCH**（`33a09bf0…` / `f91f783b…`）；
- 版本 `app.js ?v=20260912t`；`showSkeleton` 现在**只在 `showView` 内被调用**（其余 3 处是定义与注释）。

---

## 13.9 account 页全量本地化 + 全站字典实体 bug（owner「做」，2026-09-12 晚）

详细的 account 页审计与两处**不实文案**修正见 `docs/billing-spec-20260910.md` §10；
本地化本身（103 处替换 + ~100 键）也记在那一节。这里只记**跨页面的工程结论**：

### 13.9.1 `lang.js` 用 `textContent` 赋字典值 → 字典里的 HTML 实体**字面显示**

`lang.js` 的 `apply()` 用 `els[i].textContent = v` 写文案，而字典里存在 **21 处** HTML 实体
（`&middot;` / `&rsquo;` / `&mdash;` / `&amp;` …，分布在 about / pricing / home / blog /
404 / account / upgrade-success 七个字典）。`textContent` **不解析实体** → 语言切换（或
`DOMContentLoaded` 时的 `applyVisible()`，**每次加载都会跑**）之后，页面会显示字面的
`&middot;`。修法：`apply()` 赋值前过一层 `dec()`（`textarea.innerHTML` 解析后取 `value`，
不执行脚本），两种写法都能正确显示。

> 教训：i18n 字典值**用真字符，不写实体**；同时把"实体也能正确显示"做成兜底，
> 免得历史值继续坏着。

### 13.9.2 运维知识：**线上 HTML 的 md5 永远不等于仓库**

收尾核对时 `site/account.html` 的线上 md5 与仓库 blob 不一致（三个 JS 全一致）。
实测原因是 **Cloudflare 邮箱混淆**：边缘会把页面里的 `mailto:` 改写成
`/cdn-cgi/l/email-protection#…`，字节必然变化（页面里出现该标记即为此因）。
→ **HTML 不能用 md5 判"是否部署成功"**；要么改判内容特征（如 `data-i18n` 计数、
关键键名在位），要么先剥掉 CF 注入再比。**JS/CSS 可以逐字节比对**（本次三个都 MATCH）。
脚本：`_tools/verify_account_live.py`（含 CF 判定与中文值确认）。

### 13.9.3 新增断言 R11–R13（防 account 页回退）

见 `docs/billing-spec-20260910.md` §10.2。要点：

- **R13 的首版被反证抓到漏洞**：原断言只查字符串 `"'already registered'"` 是否存在，
  而它在 `account.js` 里出现 **2 次**（两个分支都要匹配服务端英文错误文本）→
  只"翻译"其中一处仍能骗过检查。改为**按用法计数**断言
  （`indexOf('already registered')` ≥2、`indexOf('already claimed')` ≥1）。
- 反证脚本自身也有假通过：判"是否被点名"时按裸 tag（`R13`）匹配，**误匹配了成功文案里的
  "R13 逻辑串保留"** → 改为只匹配 `FAIL:` 行。
- 反证跑法：`python _tools/falsify_r11_r13.py`（注入 → 跑检查 → 还原，一条命令内完成，
  工作区保证干净）。

---

## 13.10 EN 界面混杂中文：两类**运行时**来源（owner 反馈，2026-09-12 晚）

**owner 原话**：`中文都是中文，但英文界面混杂了中文`。
先说排查结论：`account.html` 在 EN 下 **0 处**中文残留、字典 `en` 值 **0 处**含中文
（静态 EN 渲染模拟 `_tools/sim_en_render.py` 证明）。所以中文只可能来自**运行时**，
实测两类：

### 13.10.1 来源一：服务端返回的 `message` / `error`（中文）

`mcp_server._err()` 的实际形态：

```python
def _err(msg: str, hint: str = "") -> dict:
    d = {"ok": False, "error": msg}      # msg = 中文
    if hint: d["hint"] = hint            # hint = 英文
    return d
```

**没有 `error_en` 字段**。而前端写的是「中文优先」取值：

```js
r.error || r.error_en     // 回退到一个**不存在**的字段
```

→ 语言切到 EN 后，错误/成功提示仍是服务端中文。计数：`app.js` **17 处** +
`account.js` **15 处** = **32 处**。

**改法**：`lang.js` 新增 `VibeLang.srv(x, fallback)` —— 一处定义两页共用：

| 语言 | 取值顺序 |
|---|---|
| EN | `error_en` → `message_en` → `hint` → 调用方给的本地化兜底 |
| ZH | `error` → `message` → 兜底 |

32 处全部改走 `VibeLang.srv(...)`（替换脚本 `_tools/apply_srv_msg.py`，精确锚点 + 计数断言）；
另修 4 处裸文案（客户端库加载失败 → `net.clientfail`；`"Network error: "` → `ac.neterr`；
`"Failed to render QR code: "` → `ac.qrFail`；`verify-msg` 的 `res.message ||` → srv）。

**断言 R14**：`app.js`/`account.js` 不得出现 `error_en` / `.error ||` /
`res.message ||` / `data.message ||` / `d.message ||`。
> 只禁「服务端载荷优先」—— `err.message ||` / `e.message ||` 是 **JS Error**（浏览器/网络层
> 给的英文），首版一并禁了造成误报，已修正。

### 13.10.2 来源二：服务端**数据字段**是中文（`lead_pool.reason`）

实测取值（约 **9.4 万行**）：

```
26,169  '候选（未预评分）· 信号: pain_point'
22,384  '候选（未预评分）· 信号: solution_request'
 9,416  '候选（未预评分）'
   665  '评论线索 (词: my clients)'
```

app 在 **5 处**直接渲染它并标「命中理由:」→ EN 界面中英混杂。

**改法（客户端规范化，旧数据一并修，不必改服务端）**：`app.js` 新增 `reasonText(s)` ——
只对含中文的值生效，把**已知前缀**换成当前语言（ZH 时 `T()` 返回原文 → 行为不变），
尾部信号名/token 原样保留；5 处渲染点改走它。新增键 `lead.rCandidate` / `lead.rCommentKw` /
`lead.rSignal`。

### 13.10.3 这一轮我自己的三个坑（都是被反证/白盒抓到的）

1. **`reasonText` 首版匹配到前缀就 `return`** → `"候选（未预评分）· 信号: pain_point"`
   只换了前缀，`· 信号:` 仍留中文（EN 显示 `Candidate (unscored)· 信号: pain_point`）。
   被白盒测试 `_tools/verify_reason_text.py` 抓到 → 改为**依次替换全部片段**。
2. **该白盒脚本自身漏了 `process.exit`** → 打印 ❌ 却 exit 0（假通过）；
   另有测试桩的 map 少了个空格，导致缩进看似不对。都已修。
3. **bump 脚本用固定版本值**：重复运行时会把 `?v=` 设回**同一个值**，于是"内容变了但版本没变"
   （缓存不刷新），随后 `check_asset_versions.py --update` 还会把清单刷成新内容 → 检查**假通过**。
   正确顺序：**先改 `?v=` 为新值 → 再 `--update`**。本轮 app.js `20260912v→w`、
   app-texts.js `20260912q→r` 已按此修正。

### 13.10.4 线上核对

| 项 | 结果 |
|---|---|
| 5 个 JS 与仓库 blob 逐字节比对 | ✅ `lang.js` / `app.js` / `app-texts.js` / `account.js` / `i18n-account.js` 全 MATCH |
| `VibeLang.srv` 在位 | ✅ 导出 + app.js 17 处 / account.js 15 处调用；`error_en` 0 处 |
| 静态 EN 渲染模拟 | ✅ `account.html` 0 处中文；`app.html` 仅 `需要 API Key`（该元素走 `applyLang` 的 id 映射本地化，模拟器不建模该机制 → 假阳性） |
| 白盒 `reasonText`（抽**线上**代码原文） | ✅ 4 个样例 EN 下均无中文：`Candidate (unscored) · signal: pain_point` / `Comment lead (kw: my clients)` |

### 13.10.5 残留（未修，需 owner 定）

1. `scoring_feedback.user_reason` / `sys_reason`：**用户/LLM 写的自然语言**（中英都有），
   属**内容**不是 UI 文案 → 不能翻译，只能原样显示。
2. 根治建议（服务端侧）：让 `product_match` 把 `lead_pool.reason` 写成
   **英文/中性 token**（如 `candidate (unscored) · signal: pain_point`），
   从源头消除；客户端的 `reasonText()` 可继续兜住历史 9.4 万行。要做需单独批准（改生产写入）。

---

## 13.11 根因：`account.js` 缺 `window.onVibeLang` → JS 渲染块切语言不重绘（2026-09-12 晚）

**owner 反馈**：英文界面切到中文后，**HTML 部分是中文了，但 `account.js` 渲染的钱包/额度块
仍是英文**（Tier / USD wallet · Creem / Settlement currency / 额度表全英文）。

### 13.11.1 逐项排除（不是猜）

| 假设 | 证据 | 结论 |
|---|---|---|
| 字典缺 zh | 用 node **真求值** `window.VibeLangTexts`：`ac.w.tier → {"zh":"档位","en":"Tier"}`（167 键） | ❌ 排除 |
| 线上 JS 是旧版（硬编码英文） | 线上 `account.js` 含 `VibeLang.t('ac.w.tier')`、无 `>Tier</div>` | ❌ 排除 |
| 静态文案没 i18n | EN 渲染模拟：`account.html` 0 处中文残留 | ❌ 排除 |
| **JS 渲染内容不随语言重绘** | `account.js` **从未定义 `window.onVibeLang`** | ✅ **根因** |

机制：`lang.js` 的 `apply()` 只做两件事 ——
① 重应用 HTML 的 `data-i18n`；② 调 `window.onVibeLang(lang)`。
**`account.js` 没有这个钩子** → 它用 `VibeLang.t()` 渲染出来的内容**停在"首次渲染时的语言"**：
先在 EN 打开页面，之后再切中文，那块不会重绘（页面里其余中文之所以变过来，是因为它们走
HTML 的 `data-i18n`，由 ① 覆盖）。

### 13.11.2 改法

- `account.js` 缓存最近一次 `vibe_balance` 负载（`lastBalance`），新增
  `window.onVibeLang = function () { renderBalance(lastBalance); selectPlan(state.plan); }`
  —— **纯本地重绘，不重新请求 MCP**；同时刷新付费页提示句（`#free-hint`）。
- 顺带扫过全站客户端脚本：只有 `app.js` / `account.js` 用 `T()`/`VibeLang.t()`，
  两者现在都有钩子（`i18n-pricing.js` 本就有）。

### 13.11.3 断言 R15（**首版又被自己的注释骗过**）

R15：`app.js` / `account.js` 必须定义 `window.onVibeLang`。

> 首版判据写的是 `"window.onVibeLang" not in csrc` —— 而我自己在 account.js 里写的注释
> 恰好包含 "account.js 原先**没有 window.onVibeLang**" → 反证时注入回退**没被拦住**
> （exit 0）。改为断言**赋值** `window\.onVibeLang\s*=` 后才真正拦住。
> **这是本日第二次同类坑**（R13 首版也只查字符串存在），已写进教训：
> **反证必须真的注入回退并检查 exit code；"字符串存在"型判据永远要先想想"我自己的注释会不会骗过它"。**

反证现状：`_tools/falsify_r11_r13.py` 覆盖 **R11–R15**，五条各自点名 FAIL、还原后全过。
全站脚本检查：`_tools/scan_lang_hooks.py`（用 `T()` 渲染却没钩子的文件）。

### 13.11.4 线上核对

| 项 | 结果 |
|---|---|
| `account.js` 线上 vs 仓库 blob md5 | ✅ `1af2e6818b1d` 一致 |
| 线上内容 | ✅ 含 `window.onVibeLang = function` / `lastBalance` / `renderBalance(lastBalance)`；含 `VibeLang.t('ac.w.tier')`；无硬编码 `>Tier</div>` |
| `account.html` 引用 | ✅ `account.js?v=20260912d` |

### 13.11.5 我该反省的（owner：「你自己不看吗？」）

这轮我用的是"静态扫描 + 字典求值 + md5 比对"，**全都通过了**，但漏掉了**运行时行为**
（切换语言这个动作本身）。静态检查能证明"文案都在字典里"，**不能证明"切换后会重绘"**。
→ 已补 R15 把这条固化成断言；后面涉及"状态变化"的改动，要么有钩子/事件层面的断言，
要么请 owner 帮忙看一眼（我无法渲染页面）。
