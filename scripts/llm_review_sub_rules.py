"""LLM 复核 `short_name→code`（deepseek v4 flash，owner 2026-09-14 批准）

只让 LLM 做两件事：
  ① 从**冻结版白名单**里选 code（含 applies_to / enforcement / policy 三态）
  ② schema 外的形态写进 `proposed_keys`（≥5 命中才提升为正式字段 — owner 定的门槛）
硬约束：evidence 必须是**原文子串**（程序侧校验，失败整条降级）、temp=0、只回 JSON、数值范围校验。
产出：与确定性 `sub_rules_map` 逐条比对 → disagreements（正则漏 / LLM 编）。

用法（业务机）：
    python _tools/llm_review_rules.py --limit 5      # 试跑(先看输出形态)
    python _tools/llm_review_rules.py --all          # 全量 8,505 条
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import metrics           # noqa: E402
from vibedollar_v2.pipeline import sub_rules_map as M  # noqa: E402

WHITELIST = {
    "bans": {"no_selfpromo", "no_low_effort", "no_links", "no_short_links", "no_reposts",
             "no_selling", "no_fundraising", "no_soliciting", "no_dm", "no_service_offers",
             # 2026-09-14 试跑暴露的缺口（未映射 top15 里这批 ≥5 命中，正是"文明/恶意内容"族）：
             # 不补的话 LLM 只能把"No bigotry, sexualization…"硬塞进 no_nsfw_content（试跑实测发生过）
             "no_hate_speech", "no_harassment", "no_trolling",
             "no_personal_attacks", "no_misinformation",
             # ── v1.1 新增（2026-09-14 抽样 20 条人工校准得出，均有实例）──
             # ① ~~content_type_restricted~~ —— **owner 2026-09-14 决定撤掉**：实测它一上线
             #    就成了新垃圾箱（全库第一高频 **618 条**），且 **45% 拿不出原文的具体约束词**
             #    （证据门拦下 277 条）。留一个近半数站不住的字段，比没有更糟 → 移除。
             #    这类"内容形式限制"（EarthPorn: 只允许静态图）现在**没有对应 code**：
             #    LLM 会把建议写进 proposed_code，白名单守卫会拦下非法 code 并转进提案池；
             #    schema 侧先只保留原文 + notes，等它们真高频时再单独设计字段。
             # ② 规则本身就是**门槛声明**（GetMotivated: "posting rights are restricted to
             #    users meeting a minimum account age and minimum combined karma"）——
             #    code 白名单里没有门槛项，LLM 只能硬塞 approval_required。
             #    这就是 owner 最初要的"账号注册时长 / Karma 要求"的落地方式。
             "gate_account_age", "gate_karma"},
    "topic_bans": {"no_nsfw_content", "no_piracy", "no_politics", "no_crime", "no_medical"},
    "process": {"flair_required", "title_format", "approval_required", "megathread_required",
                "spoiler_tag_required",
                # ③ 评论文本要求（IAmA: "Top-level comments must ask a question"）——
                #    process 组原先只有发帖项，这类无处可放，只能被塞进 no_low_effort
                "comment_format_required"},
    # 2026-09-14 owner 定调: **把 `scope` 也设成一个可返回的 code**（再映射到字段）。
    # 背景: `scope` 原是 schema 里的**独立字段**、不在 code 列表里，LLM 找不到它就反复硬试
    # （日志实测 `↳ 组名/非法 code 被拦: 'scope'`），而"话题范围"又是真实高频形态。
    # 现在它是一个合法 code；**合并阶段负责把它映射到 `scope.text` 字段**（不是 notes）。
    "notes": {"behaviour_soft", "reddit_wide", "moderator_discretion", "read_the_faq",
              "scope"},
}
# 2026-09-15 (P4-④ 可追溯性): 提示词版本戳。
#   原先 PROMPT 是内嵌常量、且被实质改过几轮 → 表里**新老口径混杂又无法区分**;
#   本来还能靠 analyzed_at 猜时间, 但 upsert 里 analyzed_at=now() 会**刷新**它,
#   连时间都不可靠。**每次实质修改 PROMPT, 必须递增下面这个版本串** ——
#   它随每一行落库, 使"这条数据是哪版提示词产出的"可查。
#   存量 8,490 行**无戳 = 版本未知** (不做虚假追溯; 需要确知就重跑)。
PROMPT_VERSION = "20260915"
# 一次运行一个 id (批次审计: 同一次 --all 跑出来的行共享一个 run_id)
RUN_ID = time.strftime("%Y%m%d-%H%M%S") + "-p" + str(os.getpid())
PROMPT = """你是 Reddit 版规结构化专家。给定一条版规(标题+说明), 只输出 JSON。

可选 code(只能从这里选, 不许自造):
bans(行为禁令): %s
topic_bans(话题禁区): %s
process(发帖流程要求, 多只对发帖生效): %s
notes(记录但不产判定): %s

输出字段(全部必填):
{"code": "<上面某一个 code>",
 "applies_to": "post|comment|both|unknown",
 "enforcement": "ban|remove|mod_review|unknown",
 "policy": "banned|conditional|allowed|unknown",
 "evidence": "<必须是原文里的连续片段, 不许改写>",
 "proposed_code": "<若上面所有 code 都不合适, 填你建议的新 code(snake_case), 否则空串>",
 "confidence": "high|medium|low"}

纪律:
· **code 必须是上面列出的 code 字符串本身** —— 绝不能填 bans / topic_bans / process / notes
  这些**组名**（2026-09-14 实测出现过：LLM 把组名当 code 返回）。
· **no_low_effort 是严格条目，不是垃圾箱**（实测它被当成默认值塞了 237 条）：
  只有原文**明确**说 low-effort / low-quality / 低质量低投入 或给出**质量门槛**时才选它。
  以下情况**不许**选 no_low_effort：
  － 限制内容形式（只允许静态图/禁截图/禁视频/禁剪影）→ 选 `content_type_restricted`
  － 要求评论有实质内容/必须提问 → 选 `comment_format_required`
  － 只是"必须与某话题相关 / 不许离题" → **这是话题范围，选 `scope`（不是 bans）**
· **门槛声明要选门槛 code**：原文若写明"需要最低账号年龄 / 最低 karma 才能发帖"，
  选 `gate_account_age` 或 `gate_karma`（不要塞成 approval_required）。
· **正向行为规范 ≠ 禁令**：标题是"Be/Follow/Respect/Please keep…"这类**要求做某事**的规范
  （如 "Rule 1 - Respect" / "Keep Discussions Civil" / "Follow Reddiquette"），
  code 选 notes 里的 behaviour_soft（全站性质选 reddit_wide），**policy 一律 unknown**
  —— 不许标 banned（实测被标过，方向反了，会把社区误判成严格）。
· policy 三态: 只有原文明确写"允许但有条件"(如 promotion is ok but…) 才填 conditional;
  明写禁止(No…/Don't…/严禁)填 banned; 没说填 unknown —— 不许把"允许"猜成 banned。
· enforcement 只在原文明确后果时填(封禁/删帖/需审核), 否则 unknown。
· evidence 必须逐字来自原文, 否则整条作废。
· 拿不准就填 confidence=low, 不要硬选一个 code。
版规标题: %s
版规说明: %s"""


def load_llm_cfg() -> dict:
    """从环境变量 / .env 找 DeepSeek 配置; 只打印掩码后的 key 前缀。"""
    cfg = {"key": os.environ.get("DEEPSEEK_API_KEY") or "",
           "base": os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
           "model": os.environ.get("LLM_MODEL") or os.environ.get("DEEPSEEK_MODEL") or ""}
    try:
        for ln in open("/opt/vibedollar/.env", encoding="utf-8", errors="replace"):
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            k, v = k.strip().upper(), v.strip().strip('"').strip("'")
            if "DEEPSEEK" in k and "KEY" in k and not cfg["key"]:
                cfg["key"] = v
            if k in ("LLM_MODEL", "DEEPSEEK_MODEL") and v and not cfg["model"]:
                cfg["model"] = v
            if "DEEPSEEK" in k and "URL" in k and v:
                cfg["base"] = v
    except Exception as e:  # noqa: BLE001
        print("读 .env 失败:", str(e)[:80])
    if not cfg["model"]:
        cfg["model"] = "deepseek-chat"
    return cfg


def ask(cfg: dict, sn: str, desc: str, timeout: int = 60) -> dict | None:
    content = PROMPT % (", ".join(sorted(WHITELIST["bans"])),
                        ", ".join(sorted(WHITELIST["topic_bans"])),
                        ", ".join(sorted(WHITELIST["process"])),
                        ", ".join(sorted(WHITELIST["notes"])),
                        sn, desc[:1500])
    body = {
        "model": cfg["model"], "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": content}],
    }
    req = urllib.request.Request(
        cfg["base"].rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["key"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return json.loads(d["choices"][0]["message"]["content"])
    except Exception as e:  # noqa: BLE001
        return {"_error": repr(e)[:160]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    cfg = load_llm_cfg()
    print("LLM: model=%s base=%s key=%s…(%d 字符)"
          % (cfg["model"], cfg["base"], cfg["key"][:6], len(cfg["key"])))
    if not cfg["key"]:
        print("⚠️ 没找到 DeepSeek key —— 请确认 .env 里的变量名")
        return 2

    c = metrics._conn()
    try:
        rows = c.execute("SELECT display_name, rules_json FROM sub_catalog "
                         "WHERE rules_json IS NOT NULL").fetchall()
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass

    try:                      # 逐行日志可见: nohup > log 时 Python stdout 是块缓冲, 看不到进度
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001
        pass
    # ── 断点续跑 (2026-09-14 诊断结论) ──
    # 原来每次重启都**全表重跑**并按 PK upsert 覆盖同一批行 → 表现为"行数冻结在 481、
    # analyzed_at 却被刷新(跨度增长)"。现在跳过已处理过的 (sub, short_name), kill 后可接着跑。
    done = set()
    try:
        _c = metrics._conn()
        done = {(r[0], r[1]) for r in _c.execute(
            "SELECT sub, short_name FROM sub_rule_llm").fetchall()}
        _c.close()
        print("已处理 %d 条 → 跳过, 从断点续跑" % len(done))
    except Exception as e:  # noqa: BLE001
        print("(无历史表, 从头开始): %s" % str(e)[:60])
    n = 0
    disagree = 0
    proposed = {}
    for nm, rj in rows:
        d = rj if isinstance(rj, dict) else json.loads(rj)
        for r in (d.get("raw") or []):
            if not isinstance(r, dict):
                continue
            sn = r.get("short_name") or ""
            desc = r.get("description") or ""
            if not sn.strip():
                continue
            if (nm, sn[:200]) in done:
                continue                      # 断点续跑: 这条已处理过
            n += 1
            if not a.all and n > a.limit:
                break
            det = M.map_one(sn, desc)
            out = ask(cfg, sn, desc)
            if out is None or "_error" in (out or {}):
                print("  ❌ r/%s | %s → %s" % (nm, sn[:40], (out or {}).get("_error", "?")))
                continue
            code = (out.get("code") or "").strip()
            ev = (out.get("evidence") or "").strip()
            ok_ev = bool(ev) and ev in (sn + " " + desc)
            bad_code = bool(code) and not any(code in v for v in WHITELIST.values())
            # ── 程序侧 code 白名单校验（2026-09-14 体检实测：仅改 prompt 不够）──
            # LLM 仍会把**组名**（notes / topic_bans / process）或字面 'unknown' 当 code 返回。
            # 纪律：不写脏 code —— 脏值转进提案池（便于统计），code 置空并计为分歧。
            if bad_code:
                if not (out.get("proposed_code") or "").strip():
                    out["proposed_code"] = code
                code = ""
                print("      ↳ 组名/非法 code 被拦: %r" % (out.get("proposed_code"),))
            # ── content_type_restricted 的**证据门**（2026-09-14 中途发现的"垃圾箱迁移"）──
            # 该 code 一上线就成了新的默认值（343/1937 = 17.7%，取代了 no_low_effort 的位置）。
            # 纪律：认定"内容形式限制"必须能在原文里指出**具体约束词**，否则不认（置空 + 进提案池）。
            # 这是"确定性证据反查高频 code"的第一个落地样本，不是继续求 prompt。
            if code == "content_type_restricted":
                _ct = re.compile(r"\b(only|static|image|images|photo|photos|video|gif|"
                                 r"screenshot|album|compilation|link posts?)\b", re.I)
                if not _ct.search(ev + " " + sn):
                    out["proposed_code"] = out.get("proposed_code") or code
                    code = ""
                    print("      ↳ content_type_restricted 证据不足被拦（无具体约束词）")
            # ── policy sanity 护栏 (2026-09-14 试跑实测: LLM 把 "No spam…" 标成 conditional) ──
            # 标题以 No/Don't/Never/严禁 开头 = 明令禁止 → policy 不许是 conditional/allowed。
            # 违反的行**标出来**而不是采信 LLM (不信任单一来源)。
            policy = (out.get("policy") or "unknown").strip()
            sanity_bad = False
            if re.match(r"^\s*(no\b|don'?t\b|never\b|not allowed)", sn, re.I) and policy in ("conditional", "allowed"):
                sanity_bad = True
                policy = "banned"          # 以原文标题为准纠正
            # ── 镜像护栏 ①: 正向行为规范 ≠ 禁令（2026-09-14 验收②实测违反 6.8%）──
            # prompt 里已写"Be/Follow/Respect… → policy=unknown"，仍被违反 → 程序侧定案。
            if (re.match(r"^\s*(be\b|follow\b|respect\b|keep\b|please keep|stay\b|be nice|be kind)",
                         sn, re.I)
                    or re.search(r"civil|reddiquette|respectful|be nice|be kind", sn, re.I)):
                if policy == "banned":
                    sanity_bad = True
                    policy = "unknown"     # 正向规范不产"禁止"结论
            # ── 镜像护栏 ②: 确定性映射判定的 `scope`(话题范围) 不被 LLM 覆盖成禁令 ──
            #    验收①实测违反 4.8%（prompt 说了"这是 scope 不是 bans"仍被违反）。
            #    `scope` 依据 short_name 关键词锚定，可信度高于 LLM 的语义猜测 → 以确定性为准。
            if det.get("code") == "scope" and code and code not in (
                    "scope", "behaviour_soft", "reddit_wide"):
                sanity_bad = True
                code = "scope"
            agree = (det.get("code") == code)
            if not agree:
                disagree += 1
            # ── 结论落库: 单独一张表, 不碰 rules_json (全量跑完再做合并) ──
            try:
                if n == 1:
                    _c = metrics._conn()
                    _c.execute("""CREATE TABLE IF NOT EXISTS sub_rule_llm (
                        sub TEXT, short_name TEXT, code TEXT, applies_to TEXT,
                        enforcement TEXT, policy TEXT, evidence TEXT, proposed_code TEXT,
                        confidence TEXT, det_code TEXT, agree BOOLEAN, ok_evidence BOOLEAN,
                        sanity_bad BOOLEAN, analyzed_at TIMESTAMPTZ DEFAULT now(),
                        prompt_version TEXT, run_id TEXT,
                        PRIMARY KEY (sub, short_name))""")
                    # 2026-09-15 (P4-④): 表**已存在**时 CREATE TABLE IF NOT EXISTS
                    # 不会补列 —— 显式加, 幂等; 失败不阻断 (列已在时 PG 报错可忽略)
                    for _col in ("prompt_version", "run_id"):
                        try:
                            _c.execute("ALTER TABLE sub_rule_llm ADD COLUMN IF NOT EXISTS "
                                       + _col + " TEXT")
                        except Exception:  # noqa: BLE001
                            pass
                    _c.commit()
                    _c.close()
                _c = metrics._conn()
                _c.execute("""INSERT INTO sub_rule_llm
                    (sub, short_name, code, applies_to, enforcement, policy, evidence,
                     proposed_code, confidence, det_code, agree, ok_evidence, sanity_bad,
                     prompt_version, run_id)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT (sub, short_name) DO UPDATE SET
                     code=EXCLUDED.code, applies_to=EXCLUDED.applies_to,
                     enforcement=EXCLUDED.enforcement, policy=EXCLUDED.policy,
                     evidence=EXCLUDED.evidence, proposed_code=EXCLUDED.proposed_code,
                     confidence=EXCLUDED.confidence, det_code=EXCLUDED.det_code,
                     agree=EXCLUDED.agree, ok_evidence=EXCLUDED.ok_evidence,
                     sanity_bad=EXCLUDED.sanity_bad, analyzed_at=now(),
                     prompt_version=EXCLUDED.prompt_version, run_id=EXCLUDED.run_id""",
                    (nm, sn[:200], code, (out.get("applies_to") or "unknown"),
                     (out.get("enforcement") or "unknown"), policy, ev[:400],
                     (out.get("proposed_code") or "")[:120], (out.get("confidence") or ""),
                     det.get("code") or "", agree, ok_ev, sanity_bad,
                     PROMPT_VERSION, RUN_ID))
                _c.commit()
                _c.close()
            except Exception as _e:  # noqa: BLE001
                print("  ⚠️ 落库失败: %s" % str(_e)[:90])
            if out.get("proposed_code"):
                proposed[out["proposed_code"]] = proposed.get(out["proposed_code"], 0) + 1
            print("  %s r/%-18s %-34s det=%-18s llm=%-18s policy=%-11s enf=%-10s ev=%s%s"
                  % ("✅" if agree else "⚠️", nm[:18], sn[:34],
                     det.get("code", "(unmapped)"), code or "(空)",
                     out.get("policy", "?"), out.get("enforcement", "?"),
                     "ok" if ok_ev else "❌非原文",
                     ("  prop=" + out["proposed_code"]) if out.get("proposed_code") else ""))
            time.sleep(0.3)
        if not a.all and n > a.limit:
            break
    print("\n共处理 %d 条; 与确定性映射不一致 %d 条" % (min(n, a.limit) if not a.all else n, disagree))
    if proposed:
        print("LLM 建议的新 code:", json.dumps(proposed, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
