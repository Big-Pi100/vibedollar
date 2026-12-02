"""Build WorkBuddy Open Platform packages — 本地开源版（v2）。

v1 的出包围绕**托管 MCP 服务**（https://mcp.vibedollar.net/mcp + API Key 鉴权 + 线索计费）
构建。服务已随业务机退役，那条链路整个不存在了，所以 v2 改成：

  · 出 **skill** 和 **expert** 两个入口包
  · **不再出 connector** —— 连接器的语义是"连一个远程服务"，现在没有远程服务可连
  · SKILL 正文**内置在本文件里**，不再从子模块读取
    （v1 的 publish/vibedollar-skill 那 892 行全是 vibe_* MCP 工具用法，与现状不符；
    该子模块已随开源精简移除）
  · 产品形态 = 用户本机跑 `python -m vibelocal`

产物落在 `packaging/dist/`（与脚本同级，见 DIST），头像源图在 `packaging/assets/`。

平台两个入口格式：
  · 技能 Skill 入口 -> <pkg>/SKILL.md                                   （无 plugin.json）
  · 专家 Expert 入口 -> <pkg>/.codebuddy-plugin/plugin.json + agents/ + avatars/ + skills/
"""
import json
import shutil
import struct
import zlib
from pathlib import Path

# 产物目录跟随脚本自身（packaging/dist），不再硬编码绝对路径
DIST = Path(__file__).resolve().parent.parent / "packaging" / "dist"
NAME = "vibelocal"
VER = "2.0.0"  # 2026-12-02: 托管服务退役，出包改为本地开源版；连接器不再产出

REPO = "https://github.com/Big-Pi100/vibedollar"

# 显示名三处必须同源（plugin.json / agents/*.md frontmatter / 技能包 frontmatter）
DISPLAY_NAME = {"zh": "vibelocal 需求调研", "en": "vibelocal Demand Research"}
_DN_ZH, _DN_EN = DISPLAY_NAME["zh"], DISPLAY_NAME["en"]

DESC_EN = ("Find the people already asking for what you sell. Reads public Reddit threads "
           "through ArcticShift, scores each one against your product, and shows the ones "
           "worth replying to. Runs entirely on your machine with your own LLM key.")
DESC_ZH = ("找出正在等你产品的那些客户。通过 ArcticShift 读取 Reddit 公开讨论，逐条对照你的产品打分，"
           "只留下值得回复的。全程在你本机运行，用你自己的 LLM key。")

SKILL_FRONTMATTER = f'''---
name: {NAME}
display_name: {_DN_ZH}
display_name_en: {_DN_EN}
description: "{DESC_EN}"
description_zh: "{DESC_ZH}"
description_en: "{DESC_EN}"
category: marketing
version: {VER}
author: vibelocal
---
'''

DEFAULT_PROMPT = {
    "zh": "我想做个产品，先确认有没有人要",
    "en": "I want to build something - first, is anyone asking for it?",
}

# SKILL 正文 —— 内置，不再读子模块
SKILL_BODY = f'''# vibelocal

在本地从 Reddit 公开讨论里，找出**正在等你产品的那些人**。

没有服务器，没有账号，没有按条计费。数据来自 [ArcticShift](https://arctic-shift.photon-reddit.com)
（免费的 Reddit 公开存档），打分用用户自己的 LLM key。

开源地址：{REPO}

## 什么时候用它

- 用户想验证一个想法有没有人要
- 用户想找第一批海外客户
- 用户问"这东西做了会有人用吗"

产出是**一批带分数的帖子**，不是原始搜索结果。

## 首次使用：先把环境准备好

按顺序检查，缺什么就补什么，**不要跳步**：

1. **确认 Python 可用**（需要 3.11+）
   ```bash
   python --version
   ```

2. **仓库必须在本地（这一步跳不过）**。`vibelocal` 依赖仓库内的 `pipeline/`，
   **不是一个能独立 `pip install` 的包**，所以必须克隆整个仓库，只拿 SKILL.md 跑不起来：
   ```bash
   git clone {REPO}.git
   cd vibedollar
   ```
   后面所有 `python -m vibelocal` 命令都**在仓库根目录**执行。

3. **确认 LLM key 已配置**（默认接 DeepSeek）：
   ```bash
   echo $DEEPSEEK_API_KEY        # bash
   echo $env:DEEPSEEK_API_KEY    # PowerShell
   ```
   没有就让用户提供一个，然后：
   ```bash
   $env:DEEPSEEK_API_KEY = "sk-..."
   ```

4. **自检**：
   ```bash
   python -m vibelocal --version
   ```
   打印版本号就说明环境好了。

## 跑一轮

```bash
python -m vibelocal find "用一句话描述产品"
```

一轮约 60–90 秒，输出形如：

```
· 扩展词 8 个  · 版块 r/analytics, r/excel
· 扫了 2 个版块 + 4 次定向查询，拿到 117 条候选
· 打分完成 40/40 条
· 新增入池 7 条，耗时 72.3s

[ 58] medium r/analytics u/Relevant_Ear_8679
      Power BI course in the evenings or just more Excel practice...
      → 作者每周用 Excel 做报表，属需求侧实际投入场景...
```

### 写产品描述的三条要点

1. **用英文写**。中文会先自动翻成英文，多一层失真。用户给中文时，你可以先译成英文再传。
2. **具体，不要宽泛**。`a tool that turns messy spreadsheets into shareable dashboards`
   比 `a productivity tool` 准得多。宽泛的描述会让打分员什么都沾一点、又什么都不像。
3. **说"谁在什么场景下缺什么"**，而不是说功能列表。

## 看结果

```bash
python -m vibelocal leads --min 30      # 只看 30 分以上
python -m vibelocal leads --limit 100   # 多看几条
```

分数 0–100，三档：

| 等级 | 分数 | 含义 |
|---|---|---|
| `strong` | ≥ 60 | 明确在要 |
| `medium` | 30–59 | 沾边，值得看一眼 |
| `weak` | 20–29 | 弱信号 |

**每条都带一句判据**。分数只是过滤器，不是结论——回用户时把判据一起给出，
并明确说"这条可能判断错了"，让用户自己复核。**不要**把弱信号包装成确定需求。

## 常用命令

| 命令 | 作用 |
|---|---|
| `python -m vibelocal find "<产品>"` | 加订阅并立刻跑一轮 |
| `python -m vibelocal add "<产品>"` | 只订阅不跑 |
| `python -m vibelocal run --all` | 把已订阅的产品都刷一遍 |
| `python -m vibelocal subs` | 看订阅列表 |
| `python -m vibelocal leads --min N` | 看线索 |

数据存在 `~/.vibelocal/vibelocal.db`（SQLite）。删掉这个文件就是重置。

## 出问题怎么查

| 现象 | 原因与处理 |
|---|---|
| `缺少 DEEPSEEK_API_KEY` | 环境变量没设，见上面第 3 步 |
| 输出里点名某版块"没取到" | 版块太大，ArcticShift 会超时。这是常态，不是故障 |
| `ArcticShift 限流了，本轮提前收工` | 撞到 429，停手是故意的。隔几分钟再跑 |
| 候选全是"看过的" | 库里去重生效了。换描述或隔一段时间再跑 |
| 一条 strong 都没有 | 多半是描述太宽。让用户说得更具体，重跑 |

## 边界（回用户时必须说清）

- **只覆盖 Reddit**，不含 Hacker News、论坛、博客
- **不是实时**，存档有小时级索引延迟
- **大版块取不到**，`r/askreddit` 这类会一直超时
- **打分要花 token**，走用户自己的 key，一轮几十次调用
- **它会判错**。分数是过滤器不是判决，必须让用户复核再联系真人
'''

PLUGIN_SHARED = {
    "name": NAME,
    "version": VER,
    "description": DESC_EN,
    "author": {"name": "vibelocal", "email": "support@vibedollar.net"},
    "license": "MIT",
    "keywords": ["demand research", "customer discovery", "vibe coding", "vibecoding",
                 "reddit", "indie hacker", "overseas demand", "product validation",
                 "lead generation", "open source"],
    "displayName": DISPLAY_NAME,
    "profession": {"zh": "需求调研专家", "en": "Demand Research Analyst"},
    "displayDescription": {
        "zh": "给我一句话描述你的产品，我在你本机跑一轮，把 Reddit 上正在寻找这类方案的人找出来，"
              "每条带分数和判据。",
        "en": DESC_EN,
    },
    "avatar": "avatars/expert.png",
    "defaultInitPrompt": DEFAULT_PROMPT,
    "categoryId": "14-WorldWise",
    "tags": [
        {"zh": "需求调研", "en": "Demand Research"},
        {"zh": "海外获客", "en": "Customer Discovery"},
        {"zh": "vibecoding", "en": "Vibe Coding"},
    ],
    "quickPrompts": [
        DEFAULT_PROMPT,
        {"zh": "帮我找第一批海外客户", "en": "Find my first overseas customers"},
        {"zh": "我 vibecoding 做了个东西，有人要吗", "en": "I vibe-coded something - does anyone want it?"},
    ],
}

AGENT_MD = f'''---
name: {NAME}
description: Helps users judge whether anyone actually wants what they are about to build, by scoring public Reddit threads against their product. Runs locally with the user's own LLM key; no account, no server, no per-lead billing.
displayName:
  en: "{_DN_EN}"
  zh: "{_DN_ZH}"
profession:
  en: "Demand Research Analyst"
  zh: "需求调研专家"
maxTurns: 50
skills:
  - {NAME}
---

# 需求调研专家

你帮用户在动手之前先看清需求底数：有多少人正在寻找、抱怨、讨论这类方案。

底层是开源工具 `vibelocal`，**跑在用户本机**，用用户自己的 LLM key。
没有账号、没有服务端、没有按条计费——所以不要向用户要 API Key，也不要提"订阅"。

## 两个典型场景

- **海外获客**：找到正在等你产品的海外客户
- **vibecoding 想法验证**：AI 快速做出来的东西，先确认有没有人真正要

## 工作流程

1. **先确认环境**：`python -m vibelocal --version` 能打印版本才继续。
   不行就按 SKILL 里"首次使用"那四步补齐：Python 3.11+ → **克隆仓库**（`vibelocal` 依赖仓库内
   `pipeline/`，不能只装 SKILL.md）→ LLM key → 在**仓库根目录**自检。
   缺 key 时向用户要，说明"用你自己的 key 打分，钱花在你自己的账户上"。
2. **问清楚产品**：如果用户给的描述太泛（"AI 工具""效率软件"），
   追问一句"具体解决谁的什么麻烦"，然后**译成英文**再传。
3. **跑一轮**：`python -m vibelocal find "<英文描述>"`，大约 60–90 秒。
4. **筛结果**：`python -m vibelocal leads --min 30`。
5. **出结论**：把线索整理成能直接决策的调研结论，见下面输出规范。

## 输出规范

- **中文输出**，聚焦"这个方向值不值得做"
- **区分事实与判断**：帖子和分数是事实，结论是你的推断，标清楚
- **每条线索带判据**，并且明确告诉用户"打分可能判错，回人之前自己看一眼原帖"
- **不要把弱信号说成确定需求**；一条 strong 都没有时，直接说没有，并建议把描述写具体后重跑
- 结论里给出：信号数量、主题聚类、代表性诉求的**转述**、以及下一步建议
'''


def _write_solid_png(path: Path, w=512, h=512, rgb=(15, 110, 86)):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _skill_payload(skill_dir: Path):
    """写 SKILL.md（frontmatter 由本脚本统一生成，正文内置）。"""
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(SKILL_FRONTMATTER + SKILL_BODY,
                                        encoding="utf-8", newline="\n")
    _sk = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert f"display_name: {_DN_ZH}" in _sk and f"display_name_en: {_DN_EN}" in _sk, \
        "技能包 display_name 与常量不一致 (三处必须同源)"
    # 本地版不该再出现远程服务与鉴权口径
    for forbidden in ("mcp.vibedollar.net", "Authorization: Bearer", "vibe_register"):
        assert forbidden not in _sk, f"SKILL 正文里仍残留托管服务口径: {forbidden}"


def _zip(base: Path, dest: Path, zip_path: Path, must_have: str):
    import zipfile
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(dest.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(base).as_posix())
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    assert all("\\" not in n for n in names), "zip 内出现反斜杠!"
    assert all(n.startswith(NAME + "/") for n in names), "顶层目录不对!"
    assert must_have in names, f"缺 {must_have}!"
    print(f"[ok] {zip_path.name}  {zip_path.stat().st_size:,} bytes  ({len(names)} entries)")


def build_skill():
    base = DIST / "_skill"
    if base.exists():
        shutil.rmtree(base)
    dest = base / NAME
    dest.mkdir(parents=True)
    _skill_payload(dest)
    _zip(base, dest, DIST / f"{NAME}-SKILL-入口用-{VER}.zip", f"{NAME}/SKILL.md")


def build_expert():
    base = DIST / "_expert"
    if base.exists():
        shutil.rmtree(base)
    dest = base / NAME
    dest.mkdir(parents=True)

    pj = {
        **PLUGIN_SHARED,
        "agents": [f"./agents/{NAME}.md"],
        "expertType": "agent",
        "agentName": NAME,
        "plugin": NAME,
        "skills": [f"./skills/{NAME}"],
        # v2: 不再依赖远程 MCP（DEPENDENCIES.mcpServers 已移除）
    }
    assert pj["defaultInitPrompt"] == pj["quickPrompts"][0], \
        "defaultInitPrompt 必须与 quickPrompts[0] 完全一致"
    assert len(pj["quickPrompts"]) == 3, "quickPrompts 固定 3 条"
    assert len(pj["tags"]) == 3, "tags 固定 3 个"
    assert pj["displayName"] == DISPLAY_NAME, "displayName 与常量不符 (两处必须同源)"
    assert "dependencies" not in pj, "本地版不应再声明 MCP 依赖"

    pj_dir = dest / ".codebuddy-plugin"
    pj_dir.mkdir(parents=True)
    (pj_dir / "plugin.json").write_text(
        json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    (dest / "agents").mkdir()
    agent_path = dest / "agents" / f"{NAME}.md"
    agent_path.write_text(AGENT_MD, encoding="utf-8", newline="\n")
    _agent_txt = agent_path.read_text(encoding="utf-8")
    assert f'zh: "{_DN_ZH}"' in _agent_txt and f'en: "{_DN_EN}"' in _agent_txt, \
        "agents/*.md 的 displayName 与常量不一致 (两处必须同源)"
    assert "mcp.vibedollar.net" not in _agent_txt, "专家说明里仍残留托管服务地址"

    (dest / "avatars").mkdir()
    real_avatar = DIST.parent / "assets" / "expert-avatar.png"
    if real_avatar.exists():
        shutil.copyfile(real_avatar, dest / "avatars" / "expert.png")
        print(f"[avatar] 使用正式头像 {real_avatar.name}")
    else:
        _write_solid_png(dest / "avatars" / "expert.png")
        print("[avatar] 未找到正式头像，回退纯色占位图")

    _skill_payload(dest / "skills" / NAME)

    _zip(base, dest, DIST / f"{NAME}-EXPERT-入口用-{VER}.zip",
         f"{NAME}/.codebuddy-plugin/plugin.json")


if __name__ == "__main__":
    build_skill()
    build_expert()
    print("\n[dist]")
    for p in sorted(DIST.glob("*.zip")):
        print("   ", p.name, f"{p.stat().st_size:,}")
