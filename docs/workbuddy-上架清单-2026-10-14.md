# WorkBuddy 上架清单（vibedollar）

> ⛔ **本文档已废弃（2026-12-02）**：托管 MCP 服务退役、计费取消，v1 的「连接器 + API Key + 按条计费」链路整体不存在。
> 现行出包见 **`docs/workbuddy-上架清单-v2-本地版-2026-12-02.md`**（`vibelocal 2.0.0`，只出 SKILL + EXPERT）。
> 本文保留**仅作历史参考**（平台入口格式差异、字段校验经验仍有价值）。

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

## 1. 三个包（都已备好 · **2026-10-21 重建 1.0.3**）

> 本次重建原因：skill 源（`E:/vibedollar-skill-pub` @ `051ca4c`）更新 —— 下线养号章节、工具名同步到 21 个。
> 三包内容随源同步；分包逻辑未改。**已知待你决定的 3 处源文缺陷见末尾「附」**。


| 包 | 对应入口 | 内容 | 体积 |
|:---|:---------|:-----|:-----|
| **`vibedollar-SKILL-入口用-1.0.3.zip`** | **技能** | `vibedollar/SKILL.md` + `references/` + `scripts/` | **92,906 bytes** |
| **`vibedollar-EXPERT-入口用-1.0.3.zip`** | **专家** | `plugin.json` + `.mcp.json`（声明依赖 vibedollar MCP）+ `agents/vibedollar.md` + `avatars/expert.png`（512×512 正式插画）+ `skills/vibedollar/…` | **423,183 bytes** |
| **`vibedollar-CONNECTOR-入口用-1.0.3.zip`** | **连接器** | `connector-meta.json` + `mcp.json` + `token-schema.json` + `icon.svg` + `skills/` | **95,632 bytes** |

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
   - 做**技能** → 走「技能」入口 → 传 `vibedollar-SKILL-入口用-1.0.3.zip`
   - 做**专家** → 走「专家」入口 → 传 `vibedollar-EXPERT-入口用-1.0.3.zip`
   - 做**连接器** → 走「连接器」入口 → 传 `vibedollar-CONNECTOR-入口用-1.0.3.zip`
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
| `version` | `1.0.3`（1.0.0 已上架；1.0.1＝改名，1.0.2＝工具面同步，1.0.3＝正文清 em dash） |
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
| 上架**配套免费 Skill**（`vibedollar-SKILL-入口用-1.0.3.zip` 已就绪，可直接传） | 待做 |
| **用 vibedollar 找自己的第一批客户**（订阅 `vibe coding` / `indie hacker` 词） | 待做 |
| 官网加「vibe coding 前置条件」落地页 | 待做 |
| **CodeBuddy 侧分发**（vibe coder 的真正主场） | 待做 |

---

## 附：重建时发现的源文缺陷（2026-10-19 发现 → 2026-10-20 全部修完）

> **状态：已闭环，这一段不需要再动。**
> 下面 3 类缺陷 + 批量改名留下的重复名 + README 那行，都已在 2026-10-20 的提交里修掉
> （`bad124e` 及同批），并在 `publish/vibedollar-skill` 复查为 **0 残留**。
> **保留这张表只为留痕 —— 不要照着它再去"修"一遍。**

| # | 位置 | 当时的问题 | 现状 |
|:--|:--|:--|:--|
| 1 | `SKILL.md` L170 | 写「养号工具（`vibe_warmup_*`, **`vibe_doctor`**）现在返回 `tool_removed`」—— `vibe_doctor` 其实没下线 | 已改为「`vibe_warmup_*` 已从服务端移除 → 协议级 unknown tool；**`vibe_doctor` 仍存在**（perf/supply/purge），只是养号那条路由没了」 |
| 2 | `SKILL.md` L319 | 仍在教「karma 不够就调 `vibe_doctor(subscription_id)`，给出 postable now / target karma / ETA」—— 该输出随养号功能一起消失；`karma_trend` / `platform_prior_advisory` / `postable_now` 在服务端 0 命中 | 已改为指向 `vibe_community(kind="safety")`；`prior.advisory` 换成按 `publish_verdict.basis == "archive_gate"` 判断 |
| 3 | `SKILL.md` L328 / `SKILL.zh-CN.md` L281 | 引用了**不存在**的工具 `vibe_sub_delivery`（真名 `vibe_delivery`） | 已改 `vibe_delivery`（两版各 1 处） |
| 4 | 多处 | 批量改名留下的同名重复（如 `vibe_catalog / vibe_catalog`）。成因：旧文本里本是**成对的不同工具**，一次性改名把它们压成了同一个名字 | 清 **22 处**，全仓剩余 0 |
| 5 | `README.md` / `README.zh-CN.md` | `vibe_score_discuss` 一行 —— 21 个工具里没这个工具（已并入 `vibe_score(discuss=true)`） | 已删该行 |

**复查命令**（任何人可复验，期望全部为 0）：

```bash
cd publish/vibedollar-skill
grep -cE "vibe_sub_delivery|platform_prior_advisory|postable_now|karma_trend" SKILL.md SKILL.zh-CN.md || true
```

（`|| true` 是为了让退出码归 0：`grep -c` 在**无匹配**时返回 1，放在 `&&` 链里会中断脚本，
看起来像"检查失败"，其实是"没有命中"——正是它该有的结果。）

**2026-10-21 重打为 1.0.3**：源文做了正文 em dash 清理（17 文件 / 264 行，**纯标点**：`—` → `:` / `,`；
中文 `——` 未动），涉及包内 13 个文件，故 1.0.2 的包已过期。1.0.3 已逐文件比对，**与源零差异**。
> ⚠️ 这次 em dash 改动目前**只存在于主仓子模块工作区**（`git -C publish/vibedollar-skill status` = ` m`），
> **没有提交、也没进 `vibedollar-skill-pub` 仓库**（那边仍停在 `bad124e`）。上传前请先提交并推送，
> 否则别人 clone 到的是未清理版本，且子模块一 `checkout` 改动就丢。

