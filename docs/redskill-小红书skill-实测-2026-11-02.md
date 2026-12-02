# 小红书 RED Skill 实测记录（vibedollar）

> 日期：2026-11-02　｜　目的：验证「vibedollar 能不能上小红书 RED Skill / 现有包能不能直接用」
> 方式：安装官方 CLI，用 `--dry-run` 在本地校验（**未登录、未提交、未上传**）
> 结论先行：**能上，但不能直接传 WorkBuddy 的包** —— 有 3 处必须改，另有 1 个官方 CLI 的 Windows bug。

---

## 1. 工具链（官方）

官方说明：<https://redskill.xiaohongshu.net/uploader.md>（要求 Node ≥ 18）

```bash
npm install -g "https://fe-video-qc.xhscdn.com/fe-platform-file/104101b83221qt9bu7k0653u0hejenq0004pf88k9rpr6a.tgz"
```

包名 `@xhs/skillhub-upload`，命令 `skillhub-upload`，自带一份 `skill/SKILL.md`（给 agent 读的调用说明）。
上传入口：创作服务平台 → **Builder hub → Red Skill → 上传 skill**（**仅 web，App 不支持**）。

本次为不污染全局环境，装到临时前缀：`npm install --prefix /tmp/rs-cli <tgz>`。

---

## 2. 🔴 官方 CLI 在 Windows 上「静默无输出、退出码 0」

### 现象

```text
$ skillhub-upload whoami
（无任何输出，rc=0）
$ skillhub-upload --version
（无任何输出，rc=0）
```

`node cli/index.mjs whoami` 同样静默。**不是权限问题，也不是未登录问题**——是入口守卫失效。

### 根因（`cli/index.mjs` 末行）

```js
if (import.meta.url === `file://${process.argv[1]}`) {
  main().catch(...)
}
```

- Windows 上 `import.meta.url` = `file:///C:/Users/.../cli/index.mjs`（**三斜杠** + 盘符）
- 而 `` `file://${process.argv[1]}` `` 拼出来是 `file://C:/Users/...`（**两斜杠**）
- 两者永不相等 ⇒ `main()` 根本不执行 ⇒ 进程直接 exit 0

### 绕过（本次采用，不改原包）

把 `cli/index.mjs` 复制成 `cli/_run_windows.mjs`，把那行守卫改成无条件执行，然后用它跑：

```bash
node cli/_run_windows.mjs whoami
# → RESULT_JSON:{"status":"ok","command":"whoami","credentials":{"loggedIn":false}}
```

> 这条值得反馈给小红书：Windows 用户开箱即用的 `skillhub-upload` 是「哑」的，
> 而且**失败得很安静**（exit 0），最容易误判成"命令跑完了、只是没输出"。

---

## 3. dry-run 实测：三组包对比

所有 dry-run 都在**未登录**（`loggedIn:false`）状态下完成 —— 说明本地打包与校验不需要授权。

| 组 | 内容 | bundle 体积 | version | description |
|:--|:--|--:|:--|:--|
| **A** | 原样：`SKILL.md` + `references/*.md`(5) + `scripts/*.md`(7) | 69,138 B | 1.0.0 | 🔴 **带外层引号** |
| **B** | A + `scripts/*.py`(4) + `jev_example.json`(1) | 93,807 B | 1.0.0 | 同上 |
| **C** | A + 修 frontmatter + 删死链 | 69,051 B | **1.0.4** | ✅ 干净 |

### 3.1 结论一：CLI **不剥离** `.py` / `.json`

B 比 A 大 24.7KB，说明 4 个 `.py` 与 1 个 `.json` **都被打进 bundle**。
（网上有文章说"创作者后台只解析 Markdown、脚本会被过滤"，至少在 CLI 打包这一层**不成立**；
服务端 / 安装到本地 Agent 时是否剥离，未上传故无法验证。）

### 3.2 结论二：frontmatter 解析是**朴素的 `key: value` 取值**

`cli/pack.mjs`：

```js
frontmatter[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
```

⇒ **引号会原样进 payload**。我们源文写的是：

```yaml
description: "vibedollar helps indie founders ..."
```

dry-run 出来的 `payload.description` **首尾带着 `"`**，上传后简介就会以引号开头。
A/B 两组都是这样，C 去掉引号后才正常。

### 3.3 结论三：`version` 取自 frontmatter，缺省 `1.0.0`

我们源 `SKILL.md` 的 frontmatter 只有 `name` + `description`，没有 `version`
（WorkBuddy 那边是打包器注入的）⇒ RED Skill 侧默认 `1.0.0`，与 WorkBuddy 的 1.0.4 对不上。
C 里显式加 `version: 1.0.4` 后，payload 正确。

### 3.4 结论四：标签名 → id 映射可用

`--tag 效率工具` → `content_tag_ids: ["1001"]`。官方给的标签清单（此前报道口径）：
`效率工具 / 内容创作 / 学习成长 / 职场办公 / 编程开发 / 生活决策 / 金融理财 / 其它`。
（实时清单接口 `.../query_config?material_id=750&module_id=811` 本次返回空，可能 beta 网关限流。）

### 3.5 结论五：zip 可直接作为输入

`vibedollar-redskill-1.0.4.zip`（68,355 B，13 个文件，顶层只有 `SKILL.md`，无外层目录）
同样 dry-run 通过，bundle 与目录输入**完全一致（69,051 B）**。
⇒ 上传时目录或 zip 都行；zip **不要套外层目录**。

---

## 4. 必须改的 3 处（已实现在候选包 C）

| # | 问题 | 改法 | 影响 |
|:--|:--|:--|:--|
| 1 | `description` 带引号 | 去掉 frontmatter 里的外层 `"` | 简介首尾出现引号，审核/观感都差 |
| 2 | `version` 缺省 1.0.0 | frontmatter 加 `version: 1.0.4` | 与 WorkBuddy 版本号割裂，后续迭代无基线 |
| 3 | 死链 | 删掉 `- [中文版 SKILL](SKILL.zh-CN.md) · [README] · [Skill design guide]` 那行 | 这三个文件不在上传包里（也不必传） |

另外**刻意排除**（不是遗漏）：

- `data/sd_345.md` / `sd_355.md` / `sd_362.md` —— **真实订阅的供需四段样例**，绝不能进公开包；
- `scripts/*.py`（`loop_runner.py` / `mcp.py` / `score_batch.py` / `sd_doc.py`）—— WorkBuddy 包里本来也不含，
  且这些是本机运行脚本，对"复制口令装到别人 Agent"没有意义；
- `README.md` / `SKILL-DESIGN-GUIDE.md` / `SKILL.zh-CN.md` —— 仓库文档，非 skill 运行所需。

---

## 5. 产物

| 文件 | 体积 | 说明 |
|:--|--:|:--|
| `publish/redskill-dist/vibedollar-1.0.4/` | 176 KB | 目录形态（13 个文件） |
| `publish/redskill-dist/vibedollar-redskill-1.0.4.zip` | 68,355 B | zip 形态，顶层仅 `SKILL.md` |

两者均已 dry-run 通过（`status: dry_run`、`skill_identifier: vibedollar`、`version: 1.0.4`）。
产物目录已加入 `.gitignore`（`publish/redskill-dist/`），与 `publish/workbuddy-dist/` 一致。

---

## 6. 仍未验证的三件事

1. **服务端是否剥离可执行脚本**：需要真上传一次才能看到安装后的实际文件树。
2. **是否需要 API Key 才可用**：RED Skill 的运行环境是用户本地 Agent，我们的 MCP 需要在对方环境里配置
   `mcp.json` + API Key —— 这条**没有任何自动化引导**，只能靠 SKILL.md 的文字说明。
3. **审核尺度**：我们的数据源是 Reddit 公开帖（不是小红书），合规口径要在简介/笔记里讲清；
   平台红线包括「不自动发笔记 / 不自动回评论 / 不隐藏功能」，我们均不涉及。

---

## 7. 复现命令

```bash
# 1) 装到临时前缀（不污染全局）
npm install --prefix /tmp/rs-cli "https://fe-video-qc.xhscdn.com/fe-platform-file/104101b83221qt9bu7k0653u0hejenq0004pf88k9rpr6a.tgz"

# 2) 绕过 Windows 入口守卫：把 cli/index.mjs 的守卫改成 true，另存为 cli/_run_windows.mjs
cd /tmp/rs-cli/node_modules/@xhs/skillhub-upload

# 3) 本地校验（不需要登录）
node cli/_run_windows.mjs publish /e/vibedollar/publish/redskill-dist/vibedollar-redskill-1.0.4.zip \
  --dry-run --agent --source original --tag 效率工具 --yes

# 4) 真上传（需要先 login --agent 扫码授权；本次未做）
node cli/_run_windows.mjs whoami
node cli/_run_windows.mjs login --agent
```

---

## 8. 建议

**先别急着真上传。** 按上一轮判断，RED Skill 对我们更像**获客渠道**而非卖货架：
官方**暂不支持 Skill 直接付费**（2026-07 口径），用户还要自己配 MCP + API Key。

建议顺序：

1. 用「候选包 C」做一次**真上传**（版本 1.0.4、`source=原创`、标签「效率工具」），确认服务端是否保留
   `scripts/*.md`、安装后文件树长什么样 —— 这一步只解决"能不能装上"；
2. 同步发 1-2 篇笔记（"我在 Reddit 上扒出 N 个正在找这类工具的人"），看**笔记 → 复制口令 → 安装**这条链路的转化；
3. 收费留在 vibedollar 官网 / WorkBuddy，不在小红书内闭环。

> 前置条件（账号侧）：实名认证 + 注册满 6 个月 + **粉丝 ≥ 1000** + 无违规。
> 这个门槛与本仓库无关，属于账号状态。

---

## 9. 附：同源联动（2026-11-02）

核对时发现 skill 源在 **10-30 又改过一次**（`8f7fa4c`：注册改为「agent 代办」，`SKILL.md` +13 行），
而当时在架的 WorkBuddy 1.0.3 包是 **10-21** 打的 ⇒ 已过期。本日一并处理：

| 产物 | 版本 | 体积 | 状态 |
|:--|:--|--:|:--|
| WorkBuddy SKILL / EXPERT / CONNECTOR | **1.0.4** | 93,171 / 423,575 / 96,321 B | 逐文件与源零差异、无 CRLF |
| 小红书 RED Skill 候选（目录 + zip） | **1.0.4** | 176 KB / 68,355 B | dry-run 通过（id=vibedollar） |

两边版本号现在一致，后续每次改源文应当同时重出这两套包。
