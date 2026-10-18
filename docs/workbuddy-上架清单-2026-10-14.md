# WorkBuddy 上架清单（vibedollar）

> ✅ **已于 2026-10-14 审核通过并公开上架** —— `公开 · v1.0.0 · oe_e09274fa8c40cc16`（专家入口）
> 日期：2026-10-14　｜　**平台有两个独立入口，包格式不同** —— 传错入口就会报 plugin.json 找不到

---

## 0. 报错根因（更新）

| 报错 | 根因 |
|:-----|:-----|
| `解析失败：未找到 .codebuddy-plugin/plugin.json` | **入口与包格式不匹配**：`plugin.json` 是**专家（Expert）**的核心配置文件（官方 `docs/expert` 首句原文），而**技能（Skill）**的官方结构（`docs/skill`）里**根本没有 plugin.json**。 |

**两个入口的格式对照**：

| | **技能 Skill 入口** | **专家 Expert 入口** |
|:--|:--|:--|
| 包结构 | `<pkg>/SKILL.md` + `references/` + `scripts/` | `<pkg>/.codebuddy-plugin/plugin.json` + `agents/*.md` + `avatars/` (+可选 `skills/`) |
| 要 plugin.json | ❌ 不需要 | ✅ **必须** |
| 要 agents/*.md | ❌ | ✅ **必须**（Agent 系统提示词） |
| 定价 | 买断 / 订阅 | 买断 / 订阅，**与技能独立定价** |

> 【判断】你这次报错要 plugin.json → **说明你走的是专家入口，却传了技能格式的包**。

---

## 1. 三个包（都已备好）

| 包 | 对应入口 | 内容 | 体积 |
|:---|:---------|:-----|:-----|
| **`vibedollar-SKILL-入口用-1.0.1.zip`** | **技能** | `vibedollar/SKILL.md` + `references/` + `scripts/` | 103,172 bytes |
| **`vibedollar-EXPERT-入口用-1.0.1.zip`** | **专家** | `plugin.json` + `.mcp.json`（声明依赖 vibedollar MCP）+ `agents/vibedollar.md` + `avatars/expert.png`（512×512 正式插画）+ `skills/vibedollar/…` | 433,448 bytes |
| **`vibedollar-CONNECTOR-入口用-1.0.1.zip`** | **连接器** | `connector-meta.json` + `mcp.json` + `token-schema.json` + `icon.svg` + `skills/` | 105,898 bytes |

**命名规则**（2026-10-15 owner 定）—— **两个常量，刻意的差异**：

| 用途 | 名字 | 常量 | 出现处 |
|:--|:--|:--|:--|
| **专家 / 技能**（角色·方法） | **`vibedollar需求调研`**<br>`vibedollar Demand Research` | `DISPLAY_NAME` | 专家 `plugin.json` · 专家 `agents/*.md` frontmatter · **技能包 frontmatter** |
| **连接器**（服务·数据能力） | **`vibedollar需求信号服务`**<br>`vibedollar Demand Signals` | `CONNECTOR_NAME` | 连接器 `connector-meta.json` 的 `name` + `name_zh` · 专家 `.mcp.json` **引导卡片标题** |

> **为什么刻意不同名**（owner：「连接器叫『需求信号服务』更好」）：
> 专家/技能是**角色与方法**，连接器是**服务与数据能力** ——
> 这样用户在「召唤专家」和「连接服务」两个场景下**不会混成一个东西**。
> 全部 **6 处**由常量生成 + **打包逐处断言**（改一处即全同步，漏改直接报错）。

路径：`publish/workbuddy-dist/`
打包脚本：`publish/build_workbuddy_skill.py`（可重复运行，三种模式都产出）

> ⚠️ **打包必须显式 `newline="\n"`**（2026-10-18 修）：Windows 上 `Path.write_text()` 默认
> `newline=None` 会把 `\n` 翻成 `\r\n`，导致包内 `SKILL.md` 比源多出 ~978 字节（= 行数）。
> 已给 8 处写入点全部加上，并有**逐字节**校验：三包 `SKILL.md` == 源重算值且 `CR=0`。

### ⭐ 专家包已声明 MCP 依赖（关键，缺了就成空壳）
`vibedollar/.mcp.json` + `plugin.json` 的 `dependencies`：
→ 用户**召唤专家时，平台自动弹引导卡片**，让用户填 vibedollar API Key（卡片内含注册引导链接）。
→ **不声明 = 专家拿不到数据 = 空壳**。

### ⭐ 定价决策：WorkBuddy 侧「免费」
理由：① 审核门槛低（个人主体 + 数据敏感，免费版好过得多）② 避免"双重付费"（专家收费 + 还要 vibedollar 订阅会劝退用户）③ 先验证有没有人用。
**变现走 vibedollar 自有订阅** —— 平台允许外部 MCP 自带计费（同 2Slides / RunAPI）。

**自动校验通过**：zip 内路径全正斜杠 / 顶层 `vibedollar/` / 关键文件存在 / plugin.json JSON 合法。

---

## 2. 你要做的

1. 登录 `open.workbuddy.cn` → 开发者认证（个人：身份证 + 手机号 + 邮箱）
2. **选对入口**：
   - 做**技能** → 走「技能」入口 → 传 `vibedollar-SKILL-入口用-1.0.1.zip`
   - 做**专家** → 走「专家」入口 → 传 `vibedollar-EXPERT-入口用-1.0.1.zip`
   - 做**连接器** → 走「连接器」入口 → 传 `vibedollar-CONNECTOR-入口用-1.0.1.zip`
3. 填表 → 提交审核（安全扫描 → AI 审核 → 人工抽检）

> 💡 我的建议：**先试「专家」** —— 专家可**声明依赖 vibedollar MCP + 自动引导用户填 API key**，且有专门的 `14-WorldWise`（跨境/海外拓展）分类，最贴合"海外需求调研"这个定位。

---

## 3. 表单字段（两个包的 manifest 已填好，可直接抄）

| 字段 | 值 |
|:-----|:---|
| `name` | `vibedollar` |
| `displayName` | **`vibedollar需求调研`** / `vibedollar Demand Research`（⚠️ 2026-10-15 改名：加上品牌） |
| `profession` | **需求调研专家** / Demand Research Analyst |
| `displayDescription` | **给我一句话描述你的产品，我持续盯着 Reddit，把正在寻找这类方案的人整理成需求调研结论——有多少真实需求、值不值得做。**（48 字） |
| `tags` | **`需求调研` / `海外获客` / `vibecoding`**（⚠️ 2026-10-15：中文一律**连写**，不再写 `vibe coding`） |
| `quickPrompts` | ①我想做个产品，先确认有没有人要 ②帮我找第一批海外客户 ③我 **vibecoding** 做了个东西，有人要吗 |
| `keywords` | demand research, customer discovery, **vibe coding, vibecoding**（⚠️ 两种写法都留）, reddit, indie hacker, overseas demand, product validation, lead generation |
| `categoryId` | `14-WorldWise` ⚠️ 以表单实际选项为准 |
| `version` | `1.0.1`（`1.0.0` 已上架；本次改名递增） |
| `author` | `vibedollar`（`support@vibedollar.net`）⚠️ 可换你的开发者名称 |

**名称已定**（2026-10-15）：**`vibedollar需求调研`** —— owner「名称改成 vibedollar需求调研，要把我们的品牌加上去」。
> 显示名在**三处**（`plugin.json` / `agents/*.md` frontmatter / **技能包 frontmatter**）——
> 现由**同一个 `DISPLAY_NAME` 常量**生成，打包时**逐处读回断言**，结构上不可能漂移。
> 顺带清掉两处陈旧值：技能包 `display_name` 仍是旧名「海外需求发现」；
> `DESC_ZH`/`DESC_EN` 仍是被 owner 批过的**说教前缀**（"这是人的共性，不分国内国外" / "a universal need that has nothing to do with borders"）。
> **`vibecoding` 写法**（2026-10-15 owner 定：是专属名词，别加空格）：
> **中文展示文案一律连写** —— 中文不用空格分词，连写更自然。
> 但 **`keywords`（纯搜索标签）两种写法都留**：Merriam-Webster（**2026-09-15 正式收录**）主词条是
> `vibe coding`（两个词），`vibecoding` 被标注为 **"less commonly"** 的变体 —— 两个都放才能两头都命中。
> 英文侧（`tags[].en` / `quickPrompts[].en`）沿用标准形 `Vibe Coding` / `vibe-coded`。

> 注意：`quickPrompts[0]` **必须与 `defaultInitPrompt` 完全一致**（平台强校验，脚本已加断言）。

---

## 4. 已知风险

| # | 风险 | 应对 |
|:-:|:-----|:-----|
| 1 | 🟠 **SKILL.md 过长**（15,577 词 / 109KB，官方建议 <5,000 词） | 先提交试；被驳回就拆到 `references/` |
| 2 | 🟠 **数据来源合规**（Reddit） | 若追问，提供 terms/privacy 说明"公开可见记录 + 遵守平台条款" |
| 3 | ✅ **头像已就位** | `avatars/expert.png` = 512×512 正式插画头像（研究员 + 放大镜 + 世界地图，去水印）。源图 `publish/assets/expert-avatar.png`，脚本自动引用 |
| 4 | 🟡 `categoryId` / `author` | 以平台表单为准 |

---

## 5. 若仍报错

平台解析器会**点名缺哪个字段**。把**报错原文**贴回来，我按 schema 继续对齐。

---

## 附：本次踩到的第 3 个"文档与实际不符"

| # | 文档说 | 实际 |
|:-:|:-------|:-----|
| 1 | `docs/skill` 技能包 = SKILL.md 在包根 | 需要 `plugin.json`（本次报错） |
| 2 | 官方社区文章说"支付能力在建" | SkillPay 已上线（7-16） |
| 3 | 通稿说 SkillPay"仅企业" | 开放平台个人可入驻收款 |

---

## 7. 上架后（2026-10-15）

### 🔴 必做验证（只有你能测）
1. 专家市场搜「**需求调研**」→ 能否命中
2. **召唤专家 → 是否弹出"配置 vibedollar API Key"引导卡片** ← **最关键**：不弹 = 专家是空壳，必须马上修
3. 走通完整链路：连接 MCP → 注册 vibedollar → 出一份调研结论

### 🟠 引流
| 动作 | 状态 |
|:-----|:-----|
| 上架**配套免费 Skill**（`vibedollar-SKILL-入口用-1.0.1.zip` 已就绪，可直接传） | 待做 |
| **用 vibedollar 找自己的第一批客户**（订阅 `vibe coding` / `indie hacker` 词） | 待做 |
| 官网加「vibe coding 前置条件」落地页 | 待做 |
| **CodeBuddy 侧分发**（vibe coder 的真正主场） | 待做 |
