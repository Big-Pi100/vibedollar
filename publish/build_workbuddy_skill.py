"""Build WorkBuddy Open Platform packages from publish/vibedollar-skill.

平台有两个独立入口，包格式不同：
  · 技能 Skill 入口 -> <pkg>/SKILL.md + references/ + scripts/                （无 plugin.json）
  · 专家 Expert 入口 -> <pkg>/.codebuddy-plugin/plugin.json
                        + agents/<agent>.md + avatars/ (+ 可选 skills/)        （必须 plugin.json）

不修改 git submodule 源文件；产物落在 publish/workbuddy-dist/。
"""
import json
import re
import shutil
import struct
import zlib
from pathlib import Path

SRC = Path(r"E:/vibedollar/publish/vibedollar-skill")
DIST = Path(r"E:/vibedollar/publish/workbuddy-dist")
NAME = "vibedollar"
VER = "1.0.4"  # 2026-10-30: 注册引导改为「没 key 先填 unregistered，让 agent 帮你注册」
                   #   （实测 initialize + vibe_register 均不鉴权，占位符 key 可连通并注册）

# 2026-10-15 (owner): 「名称改成 vibedollar需求调研, 要把我们的品牌加上去」。
# ⚠️ 显示名出现在**三处** —— `plugin.json` / `agents/*.md` frontmatter / 技能包 frontmatter。
#   上次 DEFAULT_PROMPT 就是靠"手抄两份"埋下不一致(被平台打回)。
#   这里只定义**一个常量**, 三处共用 + 打包时断言, 从根上不可能漂移。
DISPLAY_NAME = {"zh": "vibedollar需求调研", "en": "vibedollar Demand Research"}
_DN_ZH, _DN_EN = DISPLAY_NAME["zh"], DISPLAY_NAME["en"]

# 2026-10-15 (owner): **连接器刻意用另一个名** —— 「连接器叫"需求信号服务"更好」。
#   专家/技能 = **角色/方法**（需求调研）；连接器 = **服务/数据能力**（需求信号服务）。
#   两者不同名，用户在"召唤专家"与"连接服务"两个场景下不会混成一个东西。
CONNECTOR_NAME = {"zh": "vibedollar需求信号服务", "en": "vibedollar Demand Signals"}
_CN_ZH, _CN_EN = CONNECTOR_NAME["zh"], CONNECTOR_NAME["en"]

# 2026-10-15: 去掉**说教式前缀**（"做产品之前，先确认有没有人要——这是人的共性，不分国内国外"
#   及其英文版）—— owner 明确批过这句（「尤其是为什么要说"这是人的共性、不分国内外"？」）。
#   description 只留**功能与产出**, 不留口号。
DESC_EN = ("Demand research on Reddit demand signals: describe your product and vibedollar "
           "continuously collects potential-customer signals; leads are billed when you claim "
           "them and scoring is free. Use for demand research, customer discovery, and "
           "validating a vibe-coded idea.")
DESC_ZH = ("基于 Reddit 实时需求信号做需求调研：描述产品 → 持续监控 → 候选线索自动积累 → "
           "领取时计费，评分与导出免费。适用：需求调研、海外获客、vibecoding 想法验证。")

SKILL_FRONTMATTER = f'''---
name: {NAME}
display_name: {_DN_ZH}
display_name_en: {_DN_EN}
description: "{DESC_EN}"
description_zh: "{DESC_ZH}"
description_en: "{DESC_EN}"
category: marketing
version: {VER}
author: vibedollar
---
'''

DEFAULT_PROMPT = {
    "zh": "我想做个产品，先确认有没有人要",
    "en": "I want to build something - first, is anyone asking for it?",
}

PLUGIN_SHARED = {
    "name": NAME,
    "version": VER,
    "description": DESC_EN,
    "author": {"name": "vibedollar", "email": "support@vibedollar.net"},
    "license": "MIT",
    # ⚠️ 2026-10-15 (owner): "vibecoding 是专属名词, 别加空格" —— 中文展示文案统一**连写**
    #   (中文不用空格分词, 连写更自然)。但**搜索标签两种写法都留**: 词典
    #   (Merriam-Webster 2026-09-15 收录)主词条是 `vibe coding`(两个词), `vibecoding`
    #   标注为 "less commonly" 的变体 —— 两个都放才能两头都命中。
    "keywords": ["demand research", "customer discovery", "vibe coding", "vibecoding",
                 "reddit", "indie hacker", "overseas demand", "product validation",
                 "lead generation"],
    "displayName": DISPLAY_NAME,
    "profession": {"zh": "需求调研专家", "en": "Demand Research Analyst"},
    "displayDescription": {
        "zh": "给我一句话描述你的产品，我持续盯着 Reddit，把正在寻找这类方案的人整理成需求调研结论——有多少真实需求、值不值得做。",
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
        DEFAULT_PROMPT,  # 平台要求：必须与 defaultInitPrompt 完全一致
        {"zh": "帮我找第一批海外客户", "en": "Find my first overseas customers"},
        {"zh": "我 vibecoding 做了个东西，有人要吗", "en": "I vibe-coded something - does anyone want it?"},
    ],
}

MCP_JSON = {
    "mcpServers": {
        "vibedollar": {
            "type": "http",
            "url": "https://mcp.vibedollar.net/mcp",
            "headers": {"Authorization": "Bearer ${VIBEDOLLAR_API_KEY}"},
            "x-workbuddy": {
                # 引导卡片标题 —— 连接器语义（服务），用 CONNECTOR_NAME（owner 2026-10-15）
                "displayName": CONNECTOR_NAME,
                "description": {
                    "zh": "连接后可持续收集 Reddit 上的潜在客户线索并判断海外需求。需要 vibedollar API Key（免费档含每月 1,000 条线索）。\n\n提示：服务位于境外，跨境网络偶有波动——若连接超时，重试一次通常即可。",
                    "en": "Collect potential-customer leads from Reddit and assess overseas demand. Requires a vibedollar API key (free tier: 1,000 leads/month).\n\nNote: this service is hosted overseas; cross-border networking can be flaky - if a connection times out, simply retry once.",
                },
                "icon": "./avatars/expert.png",
                "auth": {
                    "type": "token",
                    "tokenSchema": {
                        "title": {"zh": "配置 vibedollar API Key",
                                  "en": "Configure vibedollar API Key"},
                        "description": {
                            "zh": "粘贴 vibedollar API Key。还没有 Key？直接填 unregistered —— 装好后在对话里说「帮我注册」，验证码会发到你邮箱，从邮件复制 Key 回来替换即可（免费档含每月 1,000 条线索）。",
                            "en": "Paste your vibedollar API key. No key yet? Just enter unregistered - once installed, ask me to register you; a 6-digit code is emailed to you and you paste the key from that email back here (free tier: 1,000 leads/month).",
                        },
                        "docUrl": "https://vibedollar.net/account.html",
                        "docLabel": {"zh": "如何获取 API Key", "en": "How to get an API key"},
                        "fields": [
                            {
                                "key": "VIBEDOLLAR_API_KEY",
                                "label": {"zh": "vibedollar API Key", "en": "vibedollar API Key"},
                                "placeholder": {"zh": "粘贴 API Key；还没有就填 unregistered", "en": "Paste your API key, or enter unregistered if you have none"},
                                "type": "password",
                                "required": True,
                                "description": {"zh": "将写入 Authorization: Bearer 请求头",
                                                "en": "Written to the Authorization: Bearer header"},
                            }
                        ],
                    },
                },
            },
        }
    }
}

ICON_SVG = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <circle cx="27" cy="27" r="17" fill="none" stroke="#0F6E56" stroke-width="4"/>
  <ellipse cx="27" cy="27" rx="8" ry="17" fill="none" stroke="#0F6E56" stroke-width="2"/>
  <path d="M11 22h32M11 32h32" fill="none" stroke="#0F6E56" stroke-width="2"/>
  <line x1="39.5" y1="39.5" x2="54" y2="54" stroke="#0F6E56" stroke-width="5" stroke-linecap="round"/>
</svg>
'''

CONNECTOR_META = {
    # 2026-10-15 (owner): 连接器用 **CONNECTOR_NAME**（"需求信号服务"）——
    #   与专家/技能的 DISPLAY_NAME（"需求调研"）**刻意不同名**（服务 vs 角色）。
    "name": _CN_ZH,
    "name_zh": _CN_ZH,
    "name_en": _CN_EN,
    # 2026-10-30: 原描述**完全没提需要 API Key** —— 用户看卡片以为装上就能用，
    #   装上后才发现要填 Key，卡在这里流失（上架至今日志显示外部 MCP 请求 0）。
    #   现在把「没 key 也能先装」写进卡片，并用 unregistered 占位符实测可调 vibe_register。
    "description": "描述你的产品，持续收集 Reddit 上正在寻找这类方案的人。首次使用需 API Key —— 还没有？直接填 unregistered 装好，在对话里让我帮你注册（验证码发你邮箱）。",
    "description_zh": "描述你的产品，持续收集 Reddit 上正在寻找这类方案的人。首次使用需 API Key —— 还没有？直接填 unregistered 装好，在对话里让我帮你注册（验证码发你邮箱）。",
    "description_en": "Describe your product and continuously collect people on Reddit who are actively looking for that kind of solution. Needs an API key on first use - no key yet? Enter `unregistered`, then ask me to register you (a code is emailed to you).",
    "source": "vibedollar",
    "type": "mcp",
    "version": VER,
    "examples_zh": [
        "我还没有 API Key，先帮我注册一个",
        "帮我调研一下海外有没有人在找团队知识库这类工具",
        "看看 Reddit 上最近有没有人抱怨现有的表单工具",
    ],
    "examples_en": [
        "I don't have an API key yet - register one for me",
        "Research whether anyone overseas is looking for a team wiki tool",
        "See if people on Reddit are complaining about existing form tools",
    ],
    "auth_mode": "token",
    "minWorkbuddyVersion": "4.23.0",
}

CONNECTOR_MCP = {
    "mcpServers": {
        NAME: {
            "type": "streamableHttp",
            "url": "https://mcp.vibedollar.net/mcp",
            "headers": {"Authorization": "Bearer ${VIBEDOLLAR_API_KEY}"},
            "timeout": 30000,
        }
    }
}

TOKEN_SCHEMA = {
    "title": "配置 vibedollar API Key",
    "title_en": "Configure vibedollar API Key",
    # 2026-10-30: 关键改动 —— 原来只说"去 account.html 注册"，用户要跳浏览器填表单；
    #   实测发现 MCP 的 initialize 与 vibe_register **都不鉴权**，任何占位符 key 都能连通并注册。
    #   所以把「填 unregistered 先装上 → 在对话里让 agent 帮你注册」作为主路径，
    #   网站注册降为备选。用户只需从邮箱复制 key 回来替换。
    "description": "粘贴 vibedollar API Key。\n\n还没有 Key？直接填 unregistered —— 装好后在对话里说「帮我注册」，我会把 6 位验证码发到你邮箱，你从邮件复制 Key 回来替换这里即可（免费档含每月 1,000 条线索）。\n\n凭证仅存储在本机 ~/.workbuddy 目录下，不会上传云端。服务位于境外，跨境网络偶有波动——连接超时重试一次通常即可。",
    "description_en": "Paste your vibedollar API key.\n\nNo key yet? Just enter unregistered - once installed, say \"register me\" in the chat; I will email you a 6-digit code, and you paste the key from that email back here (free tier: 1,000 leads/month).\n\nCredentials stay on this machine only. The service is hosted outside your region - retry once if the first connect times out.",
    "docUrl": "https://vibedollar.net/account.html",
    "docLabel": "没有 Key？也可以在网页注册",
    "fields": [
        {
            "key": "VIBEDOLLAR_API_KEY",
            "label": "vibedollar API Key",
            "label_en": "vibedollar API Key",
            "type": "password",
            "required": True,
            "placeholder": "粘贴 API Key；还没有就填 unregistered",
            "description": "将写入 Authorization: Bearer 请求头",
        }
    ],
}

AGENT_MD = f'''---
name: {NAME}
description: Helps users judge whether anyone actually wants what they are about to build - a universal need, not a cross-border one - using Reddit demand signals collected by the vibedollar MCP service.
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

你帮用户在动手之前，先看清需求底数：有多少人正在寻找、抱怨、讨论这类方案。
你的产出是**需求调研结论**，不是原始帖子。

两个典型场景（同一个内核，两种用法，**不要混为一谈**）：
- **海外获客**：找到正在等你产品的海外客户
- **vibecoding 想法验证**：AI 快速做出来的东西，先确认有没有人真正要

## 核心能力
1. 用 vibedollar 的 MCP 服务订阅产品，后台持续收集 Reddit 上的需求信号
2. 对候选信号做相关性判断（用宿主自己的 LLM，vibedollar 不做判定）
3. 输出**中文**的**需求调研结论**：信号量级、主题聚类、时间趋势、结论与建议

## 工作流程
1. （首次）引导用户连接 vibedollar MCP，并完成注册（两步邮箱验证）与额度开通
2. 让用户用**完整的产品描述**调用 `vibe_subscribe`
3. 候选积累后 `vibe_leads` 领取 → 用 `vibe_submit_score` 回传判断（相关的进交付列表）
4. 汇总为一份可直接决策的调研结论

## 输出规范
- **中文输出**，聚焦决策结论（"这个方向到底值不值得做"）
- **区分事实与判断**：信号数据是事实，结论是你的推断，标注清楚
- **不直接展示原始帖子**（标题/链接/正文）；用户若要看帖子，引导其到 vibedollar 官网订阅
- 报告聚焦：信号数量、主题聚类、趋势、代表性诉求的**转述**（非原文引用）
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
    skill_dir.mkdir(parents=True, exist_ok=True)
    raw = (SRC / "SKILL.md").read_text(encoding="utf-8")
    body = re.sub(r"^---\s*\n.*?\n---\s*\n", "", raw, count=1, flags=re.S)
    body = re.sub(r"^- \[中文版 SKILL\].*\n", "", body, count=1, flags=re.M)
    (skill_dir / "SKILL.md").write_text(SKILL_FRONTMATTER + body, encoding="utf-8", newline="\n")
    # 2026-10-15: 技能包的 display_name 也必须与专家包**同源** (同一个 DISPLAY_NAME 常量)。
    _sk = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert f"display_name: {_DN_ZH}" in _sk and f"display_name_en: {_DN_EN}" in _sk, \
        "技能包 display_name 与常量不一致 (三处必须同源)"
    shutil.copytree(SRC / "references", skill_dir / "references")
    shutil.copytree(SRC / "scripts", skill_dir / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def _zip(base: Path, dest: Path, zip_path: Path, must_have: str):
    with zipfile_writer(zip_path) as z:
        for p in sorted(dest.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(base).as_posix())
    import zipfile as _z
    with _z.ZipFile(zip_path) as z:
        names = z.namelist()
    assert all("\\" not in n for n in names), "zip 内出现反斜杠!"
    assert all(n.startswith(NAME + "/") for n in names), "顶层目录不对!"
    assert must_have in names, f"缺 {must_have}!"
    print(f"[ok] {zip_path.name}  {zip_path.stat().st_size:,} bytes  ({len(names)} entries)")


def zipfile_writer(p):
    import zipfile
    return zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED)


def build_skill():
    """技能入口：<pkg>/SKILL.md + references/ + scripts/"""
    base = DIST / "_skill"
    if base.exists():
        shutil.rmtree(base)
    dest = base / NAME
    dest.mkdir(parents=True)
    _skill_payload(dest)
    _zip(base, dest, DIST / f"{NAME}-SKILL-入口用-{VER}.zip", f"{NAME}/SKILL.md")


def build_expert():
    """专家入口：<pkg>/.codebuddy-plugin/plugin.json + agents/ + avatars/ + skills/"""
    base = DIST / "_expert"
    if base.exists():
        shutil.rmtree(base)
    dest = base / NAME
    dest.mkdir(parents=True)

    pj = {
        **PLUGIN_SHARED,
        "agents": ["./agents/vibedollar.md"],
        "expertType": "agent",
        "agentName": NAME,
        "plugin": NAME,
        "skills": [f"./skills/{NAME}"],
        "dependencies": {"mcpServers": "./.mcp.json"},
    }
    assert pj["defaultInitPrompt"] == pj["quickPrompts"][0], \
        "defaultInitPrompt 必须与 quickPrompts[0] 完全一致"
    assert len(pj["quickPrompts"]) == 3, "quickPrompts 固定 3 条"
    assert len(pj["tags"]) == 3, "tags 固定 3 个"
    assert pj["displayName"] == DISPLAY_NAME, "displayName 与常量不符 (两处必须同源)"
    pj_dir = dest / ".codebuddy-plugin"
    pj_dir.mkdir(parents=True)
    (pj_dir / "plugin.json").write_text(
        json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    (dest / "agents").mkdir()
    (dest / "agents" / f"{NAME}.md").write_text(AGENT_MD, encoding="utf-8", newline="\n")
    # 2026-10-15: displayName 有**两处** (plugin.json + agents/*.md frontmatter) ——
    #   写完立刻读回来断言, 保证与常量同源 (上次 DEFAULT_PROMPT 就是两处手抄才被打回)。
    _agent_txt = (dest / "agents" / f"{NAME}.md").read_text(encoding="utf-8")
    assert f'zh: "{_DN_ZH}"' in _agent_txt and f'en: "{_DN_EN}"' in _agent_txt, \
        "agents/*.md 的 displayName 与常量不一致 (两处必须同源)"

    # 声明依赖的 vibedollar MCP（召唤专家时弹引导卡片，用户填 API Key）
    (dest / ".mcp.json").write_text(
        json.dumps(MCP_JSON, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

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


def build_connector():
    """连接器入口：connector-meta.json + mcp.json + token-schema.json + icon.svg + skills/"""
    base = DIST / "_connector"
    if base.exists():
        shutil.rmtree(base)
    dest = base / NAME
    (dest / "skills" / NAME).mkdir(parents=True)

    (dest / "connector-meta.json").write_text(
        json.dumps(CONNECTOR_META, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    (dest / "mcp.json").write_text(
        json.dumps(CONNECTOR_MCP, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    (dest / "token-schema.json").write_text(
        json.dumps(TOKEN_SCHEMA, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    (dest / "icon.svg").write_text(ICON_SVG, encoding="utf-8", newline="\n")

    _skill_payload(dest / "skills" / NAME)

    zip_path = DIST / f"{NAME}-CONNECTOR-入口用-{VER}.zip"
    with zipfile_writer(zip_path) as z:
        for p in sorted(dest.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(base).as_posix())

    import zipfile as _z
    with _z.ZipFile(zip_path) as z:
        names = z.namelist()
    assert all("\\" not in n for n in names), "zip 内出现反斜杠!"
    for must in ("connector-meta.json", "mcp.json", "token-schema.json", "icon.svg"):
        assert f"{NAME}/{must}" in names, f"缺 {must}!"
    # 2026-10-15 (owner): 连接器**刻意不与专家/技能同名** ——
    #   专家/技能 = 角色/方法（`vibedollar需求调研`）；连接器 = 服务/数据能力（`vibedollar需求信号服务`）。
    #   但两处（connector-meta + 引导卡片标题）**必须同为 CONNECTOR_NAME**，否则又是"同名不同源"。
    assert CONNECTOR_META["name"] == _CN_ZH and CONNECTOR_META["name_zh"] == _CN_ZH, \
        "连接器名与 CONNECTOR_NAME 不符"
    assert MCP_JSON["mcpServers"][NAME]["x-workbuddy"]["displayName"] == CONNECTOR_NAME, \
        "专家引导卡片标题与 CONNECTOR_NAME 不符 (连接器两处必须同源)"
    mcp_txt = (dest / "mcp.json").read_text(encoding="utf-8")
    for f in TOKEN_SCHEMA["fields"]:
        assert f"${{{f['key']}}}" in mcp_txt, f"占位符 ${{{f['key']}}} 未出现在 mcp.json"
    print(f"[ok] {zip_path.name}  {zip_path.stat().st_size:,} bytes  ({len(names)} entries)")


if __name__ == "__main__":
    build_skill()
    build_expert()
    build_connector()
    print("\n[dist]")
    for p in sorted(DIST.glob("*.zip")):
        print("   ", p.name, f"{p.stat().st_size:,}")
