# WorkBuddy 上架清单 v2 · 本地开源版（vibelocal 2.0.0）

> 日期：2026-12-02　｜　替代：`docs/workbuddy-上架清单-2026-10-14.md`（v1，托管 MCP 时代，已废弃）
> 变更背景：**托管 MCP 服务随业务机退役 + 取消计费**（`ebc8150` 删支付栈、`00afc9c` 出包改本地版）

---

## 0. 一句话

**只出两个包：SKILL + EXPERT。不再出连接器。**
连接器的语义是"连一个远程服务"，现在没有远程服务可连 —— 出了也只会让用户卡在填 API Key 那一步。

---

## 1. 两个包（已生成并校验）

| 包 | 入口 | 体积 | 内容 |
|:--|:--|--:|:--|
| `vibelocal-SKILL-入口用-2.0.0.zip` | **技能** | **2,992 B** | `vibelocal/SKILL.md`（单文件，5,246 B） |
| `vibelocal-EXPERT-入口用-2.0.0.zip` | **专家** | **331,720 B** | `plugin.json` + `agents/vibelocal.md` + `avatars/expert.png`(512×512) + `skills/vibelocal/SKILL.md` |

路径：`E:\vibedollar\publish\workbuddy-dist\`

> 没有 `references/` 与 `scripts/` —— SKILL 正文自包含（366 行的打包脚本里内置），
> 用法全部落在 `SKILL.md` 一张纸上。

---

## 2. 与 v1 的本质差异

| | v1（1.0.x，已废弃） | **v2（2.0.0）** |
|:--|:--|:--|
| 能力在哪 | 远程 MCP `mcp.vibedollar.net` | **用户本机** `python -m vibelocal` |
| 鉴权 | vibedollar API Key（连接器弹卡片） | 无账号；用**用户自己的** `DEEPSEEK_API_KEY` |
| 计费 | 按领取条目计费（free/Starter/Pro） | **无**，不产生任何账单 |
| 数据源 | 自建采集管线 + 托管语料库 | ArcticShift（Reddit 公开存档，免费） |
| 出包 | SKILL + EXPERT + **CONNECTOR** | SKILL + EXPERT（**无 CONNECTOR**） |
| 品牌 | `vibedollar需求调研` / `vibedollar需求信号服务` | `vibelocal 需求调研` |

---

## 3. 表单字段（manifest 已填好，可直接抄）

| 字段 | 值 |
|:--|:--|
| `name` | `vibelocal` |
| `displayName` | **`vibelocal 需求调研`** / `vibelocal Demand Research` |
| `profession` | **需求调研专家** / Demand Research Analyst |
| `displayDescription` | 给我一句话描述你的产品，我在你本机跑一轮，把 Reddit 上正在寻找这类方案的人找出来，每条带分数和判据。（42 个中文字） |
| `tags` | `需求调研` / `海外获客` / `vibecoding` |
| `quickPrompts` | ①我想做个产品，先确认有没有人要 ②帮我找第一批海外客户 ③我 vibecoding 做了个东西，有人要吗 |
| `keywords` | demand research, customer discovery, vibe coding, vibecoding, reddit, indie hacker, overseas demand, product validation, lead generation, **open source** |
| `categoryId` | `14-WorldWise`（以表单实际选项为准） |
| `version` | `2.0.0` |
| `author` | `vibelocal`（`support@vibedollar.net`） |

---

## 4. 已做的校验（构建脚本内置断言 + 人工复核）

| 项 | 结果 |
|:--|:--|
| 包内 CRLF | 0（`SKILL.md` / `plugin.json` / `agents/*.md` 全 LF） |
| zip 路径 | 全正斜杠、顶层统一 `vibelocal/` |
| `defaultInitPrompt == quickPrompts[0]` | ✅ |
| `quickPrompts` 3 条 / `tags` 3 个 | ✅ |
| 显示名三处同源（frontmatter / plugin.json / agents frontmatter） | ✅ 打包时读回断言 |
| **旧口径回流** | ✅ 断言拦截：正文出现 `mcp.vibedollar.net` / `Authorization: Bearer` / `vibe_register` 即构建失败 |
| `dependencies.mcpServers` | ✅ 已移除（断言 `"dependencies" not in pj`） |
| 头像 | 512×512、325,722 B（≤500KB） |
| SKILL 里每条命令**实跑过** | ✅ 见下 |

### 4.1 命令可用性实测（2026-12-02，Windows / Python 3.13）

```text
python -m vibelocal --version        → vibelocal 2.0.0            rc=0
python -m vibelocal --help           → find/add/run/leads/subs 全在
python -m vibelocal leads            → （空）                       rc=0
python -m vibelocal find "..."       → 缺少 DEEPSEEK_API_KEY。…      rc=1
```

无 key 的失败路径给的是**可操作提示**（PowerShell 写法），不是堆栈。

---

## 5. 上架前的确认项（2026-12-02 已定案）

### 5.1 用户门槛已写进正文（owner 2026-12-02 确认：clone 没问题，写明）

v1 用户装完专家、填个 API Key 就能用。v2 用户在**本机**要具备：

1. Python 3.11+
2. `git` —— **必须克隆整个仓库**（`vibelocal` 依赖仓库内 `pipeline/`，不能只拿 SKILL.md）
3. 一个 DeepSeek（或兼容）LLM key

已落到包里：

- `SKILL.md` 第 2 步标题就是「**仓库必须在本地（这一步跳不过）**」，并写明
  「**不是一个能独立 `pip install` 的包**，所以必须克隆整个仓库，只拿 SKILL.md 跑不起来」；
  末尾补一句「后面所有 `python -m vibelocal` 命令都**在仓库根目录**执行」。
- `agents/vibelocal.md` 第 1 步同步为「Python 3.11+ → **克隆仓库** → LLM key → 在仓库根目录自检」。

> 详情页文案仍建议把这三条复述一遍 —— 简介字段只有 42 个中文字，塞不下安装说明。

### 5.2 版本号已对齐 ✅

- WorkBuddy 包版本：**2.0.0**
- `vibelocal.__version__`：**2.0.0**（`vibelocal/__init__.py:8`，2026-12-02 由 0.1.0 改）

`python -m vibelocal --version` 现在打印 `vibelocal 2.0.0`，与包一致。

### 5.3 头像沿用 v1（owner 2026-12-02：不用换）

`publish/assets/expert-avatar.png` 保持原图（512×512 / 318KB）。后续若要换品牌视觉，
替换该文件后重跑脚本即可，无需改代码。

---

## 6. 复现

```bash
cd E:/vibedollar
python publish/build_workbuddy_skill.py
# → publish/workbuddy-dist/vibelocal-{SKILL,EXPERT}-入口用-2.0.0.zip
```

旧包（`vibedollar-*`、含连接器）已在本次清理中不再产出；`workbuddy-dist/` 目录现在只应有这 2 个 zip。
