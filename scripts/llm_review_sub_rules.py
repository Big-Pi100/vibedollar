"""LLM 复核 `short_name→code`（deepseek v4 flash，owner 2026-09-14 批准）

只让 LLM 做两件事：
  ① 从**冻结版白名单**里选 code（含 applies_to / enforcement / policy 三态）
  ② schema 外的形态写进 `proposed_keys`（≥5 命中才提升为正式字段 — owner 定的门槛）
硬约束：evidence 必须是**原文子串**（程序侧校验，失败整条降级）、temp=0、只回 JSON、数值范围校验。
产出：与确定性 `sub_rules_map` 逐条比对 → disagreements（正则漏 / LLM 编）。

2026-09-18 任务A（owner 选**方案②**）：本脚本新增 **scope 复核**（--scope-review）。
  背景（业务机实测）：第 18 个 det scope 落进 structured.scope.text 的 **14,459 行里有
  1,597（11%）不在话题范围语域** —— 例：Personal Attacks / Rule 1 / Rules / 2. / USO
  （其中 18 条短于 5 字）。根因是 det=scope 由**描述命中**判定，而按证据纪律落库的是
  **short_name 原文** → 落下来的是"别的规则的标题"。owner 定调：**scope.text 必须经复核才落**。
  · --scope-review 对每条候选 scope.text 判定 keep/drop（"这段文本本身是不是话题范围陈述"），
    结果进 sub_scope_llm；merge 侧 fail-closed（只有 keep 才落；drop/未复核不落，已落要清）。
  · 候选枚举**与 merge 同源**（merge_sub_rules.scope_candidate）—— 不是另抄一份判据。

用法（业务机）：
    python scripts/llm_review_sub_rules.py --limit 5                    # 试跑(先看输出形态)
    python scripts/llm_review_sub_rules.py --all --workers 8            # 全量 8,490 条(任务B 复跑)
    python scripts/llm_review_sub_rules.py --redo-legacy --all --workers 8   # 存量无版本戳那批
    python scripts/llm_review_sub_rules.py --redo-run <run_id> --all --workers 8  # 同 population
    python scripts/llm_review_sub_rules.py --keys-file pop.tsv --all --workers 8   # 逐字锁 population
    python scripts/llm_review_sub_rules.py --scope-review --limit 300   # scope 复核: 有界样本
    python scripts/llm_review_sub_rules.py --scope-review --all --workers 8
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import metrics           # noqa: E402
from vibedollar_v2.pipeline import sub_rules_map as M  # noqa: E402
# 候选枚举/落点判据的**唯一真源**在 merge_sub_rules（scope_candidate / resolve_rule）。
# 为什么跨模块 import 而不是在这里再写一份: "复核的候选" 必须**逐字等于** "merge 会落的值",
# 抄一份 = 两份判据迟早分叉（本仓两份看守副本分叉的事故就是同类）。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts import merge_sub_rules as MRG           # noqa: E402

# ── canonical 闭集 (owner 2026-09-18 改码表) ─────────────────────────────────
# prompt **只允许**从这个闭集里选 code; 越界一律置空 + 计数 (转进提案池, 不写脏 code)。
# 为什么: 实测 65% 不一致 (= 5,700/8,490) 的一大部分就是"白名单比 canonical 宽" ——
#   LLM 选的旧名/自造名与确定性映射归一后的 canonical 对不上。现在两边**同源**:
#   vibedollar_v2.pipeline.sub_rules_map.CANONICAL_ENUM(冻结在文档 §2.4 机器可读块)。
# 与旧版 (2026-09-14) 的差异, 逐个交代:
#   · behaviour_soft -> be_civil / reddit_wide -> sitewide / no_nsfw_content -> no_nsfw /
#     title_format -> title_format_required / no_politics -> politics / no_selling ->
#     no_soliciting : **纯改名 + 3 合 1**, 见 sub_rules_map.CANONICAL_ALIASES /
#     merge_sub_rules.DET_CANONICAL。
#   · content_type_restricted: 2026-09-14 撤掉过 (上线就成了新垃圾箱: 618 条, 45%
#     拿不出原文约束词); **2026-09-18 任务B 复立** (加入 process 组), 并配**证据门**
#     (sub_rules_map.ctr_evidence_ok) —— 证据里没有具体内容形式词就拦下转提案池。
#     规模依据: 闭集复跑 n=8,424 里 113 条提议它 = 唯一成规模的真新语义。
#   · gate_account_age / gate_karma 从 bans 移到独立的 gates 组 (同集不同组, 语义更准)。
#   · no_service_offers **保留**: 活消费方 outreach_advice.RULE_SERVICE_OFFERS 依赖它
#     (并进 no_soliciting 会让"禁服务要约"提示对几千个 sub 误触发)。
WHITELIST = {g: set(cs) for g, cs in M.CANONICAL_ENUM.items()}
# 2026-09-15 (P4-④ 可追溯性): 提示词版本戳。
#   原先 PROMPT 是内嵌常量、且被实质改过几轮 → 表里**新老口径混杂又无法区分**;
#   本来还能靠 analyzed_at 猜时间, 但 upsert 里 analyzed_at=now() 会**刷新**它,
#   连时间都不可靠。**每次实质修改 PROMPT, 必须递增下面这个版本串** ——
#   它随每一行落库, 使"这条数据是哪版提示词产出的"可查。
#   存量 8,490 行**无戳 = 版本未知** (不做虚假追溯; 需要确知就重跑)。
PROMPT_VERSION = "20260918d"    # 2026-09-18d (任务C): 闭集 + 两族码 (AI/自动化) + ctr 独立成组:
#   · 组清单由 **一行 %s** 现拼 (_group_lines): 组表从 WHITELIST 派生, **空组不渲染**
#     (CTR_GROUP 改回 process 时 content_form 自动消失, 不会留一行空组);
#   · 新增 no_ai_generated_content / no_automated_engagement (bans) —— 原文写"禁 AI 内容 /
#     禁 bot"且**证据里真有 AI/bot 类词**才选; 拿不出证据词 ⇒ code 留空 (走提案池);
#   · content_type_restricted 的组名从 process 改成 content_form。
#   ⚠️ 改 PROMPT 必须递增版本戳 (下面保留历史)。
# 20260918c: 第二轮加固 (b 版实测仍余 5 条越界):
#   · +自检句 (code 必须逐字等于清单成员或空串) —— 直击"凭语义猜一个名字"的失败模式;
#   · +话题禁令无具体码时必须留空 (实测 4 条 topic_bans: 禁 NFT/crypto/临时话题/过时话题);
#   · +不许把 enforcement/policy 值当 code (实测 1 条 mod_review) —— 并把这族字面量
#     登记进 sub_rules_map.NON_CODE_TOKENS (prompt 清单与解析分类同一张表)。
# 2026-09-18b: 补"禁止组名/字段名/自造码"硬约束 + code 允许空串 (走 det 回退)
#   + 禁止 token 清单从 sub_rules_map.NON_CODE_TOKENS 现拼 + content_type_restricted 复立。
#   为什么必须递增: 版本戳随每行落库 —— 不递增就分不清"这条数据是哪版 prompt 产的"。
# 一次运行一个 id (批次审计: 同一次 --all 跑出来的行共享一个 run_id)
RUN_ID = time.strftime("%Y%m%d-%H%M%S") + "-p" + str(os.getpid())
PROMPT = """你是 Reddit 版规结构化专家。给定一条版规(标题+说明), 只输出 JSON。

可选 code(只能从这里选, **一个字母都不许改**; 组名 / 字段名 / 自造码一律无效):
%s

输出字段(全部必填):
{"code": "<上面某一个 code 的**精确字符串**; 若一个都不合适, 填空串 \"\">",
 "applies_to": "post|comment|both|unknown",
 "enforcement": "ban|remove|mod_review|unknown",
 "policy": "banned|conditional|allowed|unknown",
 "evidence": "<必须是原文里的连续片段, 不许改写>",
 "proposed_code": "<仅当 code 为空串时, 填你建议的新 code(snake_case); 否则空串>",
 "confidence": "high|medium|low"}

纪律:
· **只许输出上面列出的 code 的精确字符串**（一字不差）。以下 token **一律非法**
  —— 它们不是 code，实测被当成 code 返回过（组名/字段名/占位词的完整名单）:
  %s
  写了这些 = 整条作废：程序会把 code 置空并计数（转提案池），这一条白跑。
· **若没有任何 code 合适，code 必须填空串 ""** —— 绝不硬塞、绝不自造新 code。
  把建议写进 proposed_code。空 code 会走确定性回退（不会丢数据）；**不许自造** code（必被拦下）。
· **输出前自检（逐字核对）**：code 必须**恰好等于**上面列出的某个 code，或者**恰好是空串**。
  任何其它写法（组名 / 字段名 / enforcement 值 / policy 值 / 话题名 / 大小写变体）一律无效，
  程序会置空并计数 —— 这一条就白跑了。
· **话题禁令没有合适的"具体话题码"时**（禁 NFT/crypto/Web3、禁某类临时话题或过时话题等）：
  code **留空**，把具体话题名写进 proposed_code（如 no_nft_posts / no_cryptocurrency）
  —— **绝不**填组名 `topic_bans`。
· code 里**不许**填 enforcement 值（`ban` / `remove` / `mod_review`）或 policy 值
  （`banned` / `conditional` / `allowed`）：它们是**别的字段**的取值。
  "先进 mod 队列 / 需版主审核" → 选 `approval_required`（process 组）或 code 留空。
· **no_low_effort 是严格条目，不是垃圾箱**（实测它被当成默认值塞了 237 条）：
  只有原文**明确**说 low-effort / low-quality / 低质量低投入 或给出**质量门槛**时才选它。
  以下情况**不许**选 no_low_effort：
  － 限制内容形式（只允许静态图/禁截图/禁视频/禁剪影）→ 选 `content_type_restricted`
    （content_form 组；证据里必须真有形式词, 拿不出就 code 留空）
  － 禁止 AI 生成内容（AI / ChatGPT / LLM / 机器生成）→ 选 `no_ai_generated_content`
    （bans 组；证据里必须真有 AI 类词：ai / a.i. / chatgpt / llm / generated / machine…）
  － 禁止自动化参与（bot / 自动化脚本 / 机器水军）→ 选 `no_automated_engagement`
    （bans 组；证据里必须真有 bot 类词：bot / automated / script / automation…）
  － `scope` 是合法 code, 但只有真在讲话题范围/相关性时才选; 标题读不出来的
    (编号 / "Rule 1" / 别的规则名) 不许塞进 scope
  － 要求评论有实质内容/必须提问 → 选 `comment_format_required`
  － 只是"必须与某话题相关 / 不许离题" → **这是话题范围，选 `scope`（不是 bans）**
· **门槛声明要选门槛 code**：原文若写明"需要最低账号年龄 / 最低 karma 才能发帖"，
  选 `gate_account_age` 或 `gate_karma`（不要塞成 approval_required）。
· **正向行为规范 ≠ 禁令**：标题是"Be/Follow/Respect/Please keep…"这类**要求做某事**的规范
  （如 "Rule 1 - Respect" / "Keep Discussions Civil" / "Follow Reddiquette"），
  code 选 notes 里的 be_civil（全站性质选 sitewide），**policy 一律 unknown**
  —— 注意这两个是**新名**：behaviour_soft / reddit_wide 是旧名，已不在可选清单里。
  —— 不许标 banned（实测被标过，方向反了，会把社区误判成严格）。
· policy 三态: 只有原文明确写"允许但有条件"(如 promotion is ok but…) 才填 conditional;
  明写禁止(No…/Don't…/严禁)填 banned; 没说填 unknown —— 不许把"允许"猜成 banned。
· enforcement 只在原文明确后果时填(封禁/删帖/需审核), 否则 unknown。
· evidence 必须逐字来自原文, 否则整条作废。
· 拿不准就填 confidence=low, **并把 code 留空**, 不要硬选一个 code。
版规标题: %s
版规说明: %s"""

# ── scope 复核 prompt (owner 2026-09-18 方案②) ───────────────────────────────
# 判据只有一条: **标题文本本身**是不是一句"话题范围陈述"。
#   为什么只看标题: 落库的 scope 只存标题原文, 消费方 (outreach_advice 的 agent 任务书)
#   只会看到这一行 —— 标题读不出来, 这一行就是脏数据 (实测 11% 是 "Personal Attacks" /
#   "Rule 1" / "2." 这类**别的规则的标题或编号占位**)。
#   说明只作参考: 说明里写了"必须相关"但标题是编号 → 仍 drop (下游看不到说明)。
# 输出: 结构化 JSON + verdict 越界计数 (沿用 code 复核的 off_enum 风格)。
# 2026-09-18 任务A: scope 复核的**独立**版本戳 (它的 prompt 与 code 复核不是一回事,
#   共用一串就分不清"这条 keep 是哪版判的")。改 SCOPE_PROMPT 必须递增它。
SCOPE_PROMPT_VERSION = "20260918-scope1"
SCOPE_PROMPT = """你是 Reddit 版规结构化专家。下面是一条版规的**标题**与**说明**。
这条版规被确定性规则判成了「话题范围(scope)」类 —— 它**可能**是在说"本版只收什么话题 /
内容必须与什么相关"。现在只判定一件事: **标题本身**是不是一句"话题范围陈述"?

为什么只看标题: 落库的 scope 字段**只存标题原文**, 消费方(给客户写外联的任务书里)只会
看到这一行, 看不到说明。标题读不出来是话题范围, 这一行就是**脏数据**, 会把下游带偏。

- keep: 标题自身就是话题范围/相关性要求。
  例: "Stay on topic" / "Relevance" / "Keep posts on-topic" / "Sub Relevancy" /
      "Posts must be related to X" / "No off-topic posts" / "Only X content allowed"
- drop: 标题**不是**话题范围陈述。以下任一情况都 drop:
  · 编号/占位/残片: "1" / "2." / "#1" / "vi." / "Rule 1" / "Rules" / "第三章"
  · 是**别的**规则的标题(与话题范围无关): "Personal Attacks" / "No Spam" / "Gore" /
    "News" / "LFG" / "Be Civil" / "No Self Promotion"
  · 只是名词/版名/缩写, 单看读不出"范围 / 相关性": "Male" / "USO" / "Jerk" / "Scum"
  · 太短或语义不完整, 拿它无法判断话题范围

说明仅供参考: 即使说明里写了"必须相关", 只要**标题**读不出来, 也 drop。

只输出 JSON:
{"verdict": "keep|drop", "reason": "<20 字以内, 说明为什么>", "confidence": "high|medium|low"}
版规标题: %s
版规说明: %s"""

# ── 计费 (owner 明确要"花费必须报") ─────────────────────────────────────────
# 单价来源: DeepSeek 官方价页 https://api-docs.deepseek.com/quick_start/pricing
#   (2026-09-18 抓取) deepseek-flash: 输入(缓存未命中) $0.30/M(峰) / 输出 $1.20/M(峰);
#   **谷时(off-peak)是峰值的一半** → 报告里同时给上下界, 不做单一数字的假精确。
#   ⚠️ 假设: 本机 .env 没设 LLM_MODEL → 脚本默认 model="deepseek-chat"; 若该别名按别的价
#      计费, 换掉本表即可 (报告里同时打印 API 回的 model id, 不藏假设)。
PRICE_USD_PER_MTOK = {"in_miss_peak": 0.30, "in_hit_peak": 0.006, "out_peak": 1.20}


class Cost:
    """跨线程累计用量 → 调用次数 / 输入输出 token / 估算花费 (owner 要的原始数字)。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls = 0
        self.errs = 0
        self.in_miss = 0
        self.in_hit = 0
        self.out = 0

    def add(self, usage: dict | None) -> None:
        u = usage or {}
        with self.lock:
            self.calls += 1
            self.in_miss += int(u.get("prompt_cache_miss_tokens",
                                      u.get("prompt_tokens", 0)) or 0)
            self.in_hit += int(u.get("prompt_cache_hit_tokens", 0) or 0)
            self.out += int(u.get("completion_tokens", 0) or 0)

    def add_err(self) -> None:
        with self.lock:
            self.errs += 1

    def usd(self, half: bool = False) -> float:
        k = 0.5 if half else 1.0
        return k * (self.in_miss / 1e6 * PRICE_USD_PER_MTOK["in_miss_peak"]
                    + self.in_hit / 1e6 * PRICE_USD_PER_MTOK["in_hit_peak"]
                    + self.out / 1e6 * PRICE_USD_PER_MTOK["out_peak"])

    def line(self) -> str:
        n = max(self.calls, 1)
        return ("调用 %d 次 (失败 %d) | 输入 token %d (缓存命中 %d) | 输出 token %d | "
                "单条均摊 输入 %.0f / 输出 %.0f token | 估算花费 $%.4f (谷时 $%.4f)"
                " [单价: 输入 $%.2f/M, 缓存命中 $%.3f/M, 输出 $%.2f/M, 峰时]"
                % (self.calls, self.errs, self.in_miss + self.in_hit, self.in_hit, self.out,
                   (self.in_miss + self.in_hit) / n, self.out / n,
                   self.usd(False), self.usd(True),
                   PRICE_USD_PER_MTOK["in_miss_peak"], PRICE_USD_PER_MTOK["in_hit_peak"],
                   PRICE_USD_PER_MTOK["out_peak"]))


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


def _load_keys_file(path: str) -> set:
    """读 --keys-file → {(sub, short_name[:200])}; 支持两种行格式 (可混用):

      · TSV   : `sub<TAB>short_name`
      · JSONL : {"sub": "...", "short_name": "..."}

    为什么按**文件**而不是 run_id 锁 population: upsert 会把 run_id 改写成新值,
    上一轮的 run_id 复盘时已经没了; 文件是动手前导出的, 第 N 轮都指向同一批 key。
    short_name 截 200 —— 与落库时的 `sn[:200]` 对齐, 否则会有边界不匹配。
    ⚠️ 实测教训 (2026-09-18 任务A): 用 **TSV** 导出 population 时, 有 17 行 short_name
       里含换行 → 其中 7 个 key 被拆成假 key → 那一轮**静默少跑 7 条**(不报错!)。
       要逐字锁 population 就用 **JSONL** (换行被转义, 无损)。
    """
    out = set()
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if not ln.strip() or ln.startswith("#"):
                continue
            s = ln.strip()
            if s.startswith("{"):
                try:
                    d = json.loads(s)
                except Exception:  # noqa: BLE001
                    continue
                sub, sn = d.get("sub"), d.get("short_name")
            else:
                parts = ln.rstrip("\n").split("\t")
                sub, sn = (parts[0], parts[1]) if len(parts) >= 2 else (None, None)
            if sub and sn:
                out.add((str(sub).strip(), str(sn)[:200]))
    return out


# 组名 -> prompt 里的中文标签 (**顺序 = prompt 里的顺序**)。为什么单列:
#   ① 组清单从 WHITELIST (闭集派生) 现拼 —— 闭集加组/挪码, prompt 自动跟着变;
#   ② **空组不渲染**: 某组在闭集里一个 code 都没有 (例如把 sub_rules_map.CTR_GROUP 改回
#      "process" 之后, content_form 组消失) 就**整行不出现** —— 否则 prompt 里会留一行
#      "content_form(): " 这种空清单, 既误导模型又难看出来。
#   ③ 标签是给人/模型看的语义说明, 不是 enum 成员 (真正的成员是 WHITELIST[g])。
GROUP_LABELS = (
    ("bans", "bans(行为禁令)"),
    ("topic_bans", "topic_bans(话题禁区, 含话题值 politics)"),
    ("process", "process(发帖流程要求, 多只对发帖生效)"),
    ("content_form", "content_form(内容形式限制: 帖子/媒体可以是什么形态)"),
    ("notes", "notes(记录但不产判定)"),
    ("gates", 'gates(门槛声明, 只登记"有门槛")'),
)


def group_lines() -> str:
    """可选 code 的**组清单** (空组不渲染)。"""
    out = []
    for _g, _label in GROUP_LABELS:
        _cs = WHITELIST.get(_g) or set()
        if not _cs:
            continue
        out.append("%s: %s" % (_label, ", ".join(sorted(_cs))))
    return chr(10).join(out)


def code_content(sn: str, desc: str) -> str:
    """code 复核的完整提示词 (白名单/禁止 token 都从常量现拼 —— 改了常量, prompt 自动跟着变)。

    2026-09-18 任务A: **禁止 token 清单**也现拼自 sub_rules_map.NON_CODE_TOKENS ——
      prompt 里禁的与解析层分类的**同一张表**, 不会一边改了一边漏 (实测 37 条越界里
      25 条是组名/字段名, 就是 prompt 漏了这条硬约束)。
    2026-09-18 任务C: 组清单从"五行分别 %s"收成**一个 %s** (group_lines) —— 空组自动不渲染。
    """
    return PROMPT % (group_lines(),
                     ", ".join(sorted(M.NON_CODE_TOKENS)),
                     sn, desc[:1500])


def _post(cfg: dict, content: str, timeout: int = 90) -> tuple:
    """一次 chat/completions → (parsed|None, usage dict, api 回的 model, err|None)。

    为什么单独抽出来: 花费必须可报 (owner 要求), 而 usage 只有在这一层能拿到 ——
    原来的 ask() 把整个响应丢掉只留 content, token 数量就永远查不回来了。
    """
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
        return (json.loads(d["choices"][0]["message"]["content"]),
                d.get("usage") or {}, d.get("model") or cfg["model"], None)
    except Exception as e:  # noqa: BLE001
        return None, {}, cfg["model"], repr(e)[:160]


def ask(cfg: dict, sn: str, desc: str, timeout: int = 60) -> dict | None:
    out, _u, _m, err = _post(cfg, code_content(sn, desc), timeout)
    if err:
        return {"_error": err}
    return out


def ask_scope(cfg: dict, title: str, desc: str, timeout: int = 60) -> tuple:
    """scope 复核一次请求 → (out|None, usage, model, err|None)。"""
    return _post(cfg, SCOPE_PROMPT % (title[:200], (desc or "")[:800]), timeout)


def _conn():
    return metrics._conn()


def _ensure_code_table(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS sub_rule_llm (
        sub TEXT, short_name TEXT, code TEXT, applies_to TEXT,
        enforcement TEXT, policy TEXT, evidence TEXT, proposed_code TEXT,
        confidence TEXT, det_code TEXT, agree BOOLEAN, ok_evidence BOOLEAN,
        sanity_bad BOOLEAN, analyzed_at TIMESTAMPTZ DEFAULT now(),
        prompt_version TEXT, run_id TEXT,
        PRIMARY KEY (sub, short_name))""")
    # 表**已存在**时 CREATE TABLE IF NOT EXISTS 不会补列 —— 显式加, 幂等。
    #   2026-09-18 任务B 新增: off_enum (越界=程序侧拦下, 可 SQL 反查) / det_canon
    #   (canonical 口径的 det, 让"两边同源才可比") / in_tokens/out_tokens (花费可回溯)。
    for _col, _ty in (("prompt_version", "TEXT"), ("run_id", "TEXT"),
                      ("off_enum", "BOOLEAN"), ("det_canon", "TEXT"),
                      ("in_tokens", "INTEGER"), ("out_tokens", "INTEGER"),
                      ("api_model", "TEXT"),
                      # 2026-09-18 任务A: 越界的**分类** (group=组名/字段名, invented=自造码)。
                      ("off_enum_kind", "TEXT")):
        try:
            c.execute("ALTER TABLE sub_rule_llm ADD COLUMN IF NOT EXISTS " + _col + " " + _ty)
        except Exception:  # noqa: BLE001
            pass
    c.commit()


def _ensure_scope_table(c) -> None:
    """scope 复核结果表。**PK (sub, scope_text)** —— 复核的对象就是"这一行文本",
    与 merge 的落点判据 (sub, scope.text) 一一对应, 不引入第二把钥匙。"""
    c.execute("""CREATE TABLE IF NOT EXISTS sub_scope_llm (
        sub TEXT, scope_text TEXT, title TEXT, src TEXT, verdict TEXT, reason TEXT,
        confidence TEXT, prompt_version TEXT, run_id TEXT, api_model TEXT,
        in_tokens INTEGER, out_tokens INTEGER,
        analyzed_at TIMESTAMPTZ DEFAULT now(),
        PRIMARY KEY (sub, scope_text))""")
    c.commit()


def scope_rows(c) -> list:
    """候选枚举: **与 merge 同源** (MRG.scope_candidate) —— 复核的文本 == merge 会落的值。

    为什么不用 "structured.scope 非空" 当候选集合 (那样只要 1.4 万行 SQL 就行):
      fail-closed 之后 merge **不再**给未复核的候选落 scope → 用已落值枚举就成了死循环,
      新 sub 永远不会有候选被复核。所以候选从 **raw 规则** 反推 (与 merge 同一支判据)。
    """
    rows = c.execute("SELECT display_name, rules_json, COALESCE(submit_text,''), "
                     "COALESCE(description,'') FROM sub_catalog "
                     "WHERE rules_json IS NOT NULL").fetchall()
    llm_by_sub: dict = {}
    for r in c.execute("""SELECT sub, short_name, COALESCE(code,''), COALESCE(applies_to,''),
                                 COALESCE(enforcement,''), COALESCE(policy,''),
                                 COALESCE(evidence,''), COALESCE(proposed_code,''),
                                 COALESCE(confidence,'')
                          FROM sub_rule_llm""").fetchall():
        llm_by_sub.setdefault(r[0], {})[r[1]] = r[2:]
    out = []
    for nm, rj, cat_submit, cat_desc in rows:
        d = rj if isinstance(rj, dict) else json.loads(rj)
        text, desc = MRG.scope_candidate(d.get("raw") or [], llm_by_sub.get(nm) or {})
        if not text:
            continue
        src = "rule"
        if not desc:
            # 标题没在 raw 里配到说明 (例: 旧 LLM 落的是 evidence 而非 short_name) →
            # 用**列上的原文**兜底, 不编造上下文。
            desc, src = (cat_desc or cat_submit or ""), "fallback"
        out.append((nm, text, desc, src))
    return out


def run_code_review(cfg: dict, a) -> int:
    """任务B: code 复核 (canonical 闭集 prompt) —— 可复跑, 带花费。"""
    c = _conn()
    try:
        rows = c.execute("SELECT display_name, rules_json FROM sub_catalog "
                         "WHERE rules_json IS NOT NULL").fetchall()
        # ── 断点续跑 (2026-09-14 诊断结论; 2026-09-18 改为**按版本**) ──
        # 原实现: 跳过**所有**已处理过的 (sub, short_name) → 换了 PROMPT/白名单之后
        #   跑 --all 会**一条都不处理** (行数冻结的另一种表现), 必须手工清表才能复跑。
        # 现在: 只跳过**本版本**已处理过的行 → 版本一升级就自动全量复跑 (残行仍续跑)。
        done = set()
        try:
            _c = _conn()
            done = {(r[0], r[1]) for r in _c.execute(
                "SELECT sub, short_name FROM sub_rule_llm WHERE prompt_version=?",
                (PROMPT_VERSION,)).fetchall()}
            _c.close()
            print("已按 %s 版本处理 %d 条 → 跳过, 从断点续跑" % (PROMPT_VERSION, len(done)))
        except Exception as e:  # noqa: BLE001
            print("(无历史表, 从头开始): %s" % str(e)[:60])
        _ensure_code_table(_conn())
        # 2026-09-18 任务B: **可比复跑** —— 只重跑 09-14/15 那批存量 key (无版本戳)。
        #   为什么必须能这样跑: 目录已从 09-15 的规模扩到 15.8 万个 sub, 全表规则条数是
        #   **几十万**级 —— 一次全量复跑是几十万次调用 (花费/时长都不可接受), 而且与 09-15
        #   的基线**不同 population**, 比出来的百分比没有意义。锁到同一批 key 才是苹果对苹果。
        want = None
        if a.redo_legacy:
            _c = _conn()
            want = {(r[0], r[1]) for r in _c.execute(
                "SELECT sub, short_name FROM sub_rule_llm "
                "WHERE prompt_version IS NULL").fetchall()}
            _c.close()
            print("--redo-legacy: 只复跑**存量无版本戳**的 %d 条 (与 09-15 基线同一批 key)"
                  % len(want))
        elif a.keys_file:
            # 2026-09-18 任务A: **population 的逐字备份**选择器 (比 run_id 稳)。
            #   为什么要有: run_id 会被本轮的 upsert 改写, 上一轮的 run_id 就没了;
            #   keys 文件 (sub<TAB>short_name) 是动手前导出的, 复跑第 N 轮都指向同一批。
            want = _load_keys_file(a.keys_file)
            print("--keys-file %s: 只复跑该文件的 %d 条 (逐字锁定 population)"
                  % (a.keys_file, len(want)))
        elif a.redo_run:
            # 2026-09-18 任务A: **同 population 复跑**的另一把钥匙。
            #   为什么不能继续用 --redo-legacy: 上一版跑完之后那批 key 已经带上版本戳
            #   (prompt_version IS NULL 恒为 0 行) —— 而 upsert 会把 run_id 改写成新 run,
            #   所以"上一次跑过谁"只能**在动手前**按 run_id 逐字锁定 (本次选 n=8,424 那批)。
            _c = _conn()
            want = {(r[0], r[1]) for r in _c.execute(
                "SELECT sub, short_name FROM sub_rule_llm WHERE run_id=?",
                (a.redo_run,)).fetchall()}
            _c.close()
            print("--redo-run %s: 只复跑该 run 的 %d 条 (同 population, 逐字锁定 key)"
                  % (a.redo_run, len(want)))
        tasks, cnt = [], 0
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
                    continue
                if want is not None and (nm, sn[:200]) not in want:
                    continue
                tasks.append((nm, sn, desc))
                cnt += 1
                if not a.all and cnt >= a.limit:
                    break
            if not a.all and cnt >= a.limit:
                break
        cost = Cost()
        stats = {"disagree": 0, "off_enum": 0, "n": 0, "agree": 0}
        off_enum: Counter = Counter()
        off_enum_kind: Counter = Counter()
        proposed: Counter = Counter()
        lock = threading.Lock()
        wc = _conn()

        def _one(t):
            nm, sn, desc = t
            det = M.map_one(sn, desc)
            out, usage, model, err = _post(cfg, code_content(sn, desc))
            if err or not isinstance(out, dict):
                cost.add_err()
                print("  ❌ r/%s | %s → %s" % (nm, sn[:40], err or "空响应"))
                return
            cost.add(usage)
            code = (out.get("code") or "").strip()
            ev = (out.get("evidence") or "").strip()
            ok_ev = bool(ev) and ev in (sn + " " + desc)
            bad_code = bool(code) and not any(code in v for v in WHITELIST.values())
            off = False
            oek = ""                     # 越界分类: group / invented / "" (非越界)
            if bad_code:
                oek = M.out_of_enum_kind(code)
                if not (out.get("proposed_code") or "").strip():
                    out["proposed_code"] = code
                code = ""
                off = True
                with lock:
                    off_enum[out["proposed_code"]] += 1
                    off_enum_kind[oek] += 1
                print("      ↳ 闭集外 code 被拦(转提案池)[%s]: %r"
                      % (oek or "?", out.get("proposed_code")))
            if code in M.EVIDENCE_GATES:
                # 2026-09-18 任务B/C: 证据门走**单一真源** sub_rules_map.EVIDENCE_GATES
                #   (09-14 撤码的教训: 45% 拿不出原文形式词)。这里拦下 != off_enum:
                #   它是"证据不足", 不是"闭集外", 所以不并进 off_enum 计数。
                #   任务C: 从"只判 ctr"改成**遍历门表** —— 新增受门 code 只改 sub_rules_map 一处。
                if not M.evidence_ok(code, ev, sn):
                    out["proposed_code"] = out.get("proposed_code") or code
                    print("      ↳ %s 证据不足被拦（原文拿不出该类的证据词）" % code)
                    code = ""
            policy = (out.get("policy") or "unknown").strip()
            sanity_bad = False
            if re.match(r"^\s*(no\b|don'?t\b|never\b|not allowed)", sn, re.I) and policy in (
                    "conditional", "allowed"):
                sanity_bad = True
                policy = "banned"
            if (re.match(r"^\s*(be\b|follow\b|respect\b|keep\b|please keep|stay\b|be nice|be kind)",
                         sn, re.I)
                    or re.search(r"civil|reddiquette|respectful|be nice|be kind", sn, re.I)):
                if policy == "banned":
                    sanity_bad = True
                    policy = "unknown"
            if det.get("code") == "scope" and code and code not in (
                    "scope", "behaviour_soft", "reddit_wide"):
                sanity_bad = True
                code = "scope"
            # ── 与确定性映射比对: **canonical 口径** (两边同源才可比) ──
            # 旧版拿 raw det (如 behaviour_soft) 去比 canonical llm (be_civil) → 必然不一致,
            # 09-15 那个 65% 里很大一块是**口径差**, 不是真分歧。这里 det 也过 DET_CANONICAL,
            # 并把 det_canon 落库 → 口径可 SQL 反查, 不是我口头声明。
            detcode = det.get("code") or ""
            dest = MRG.DET_CANONICAL.get(detcode)
            det_canon = dest[1] if (dest and dest[0] != "skip") else ""
            agree = (det_canon == code)
            try:
                with lock:
                    wc.execute(
                        """INSERT INTO sub_rule_llm
                        (sub, short_name, code, applies_to, enforcement, policy, evidence,
                         proposed_code, confidence, det_code, agree, ok_evidence, sanity_bad,
                         prompt_version, run_id, off_enum, det_canon, in_tokens, out_tokens,
                         api_model, off_enum_kind)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT (sub, short_name) DO UPDATE SET
                         code=EXCLUDED.code, applies_to=EXCLUDED.applies_to,
                         enforcement=EXCLUDED.enforcement, policy=EXCLUDED.policy,
                         evidence=EXCLUDED.evidence, proposed_code=EXCLUDED.proposed_code,
                         confidence=EXCLUDED.confidence, det_code=EXCLUDED.det_code,
                         agree=EXCLUDED.agree, ok_evidence=EXCLUDED.ok_evidence,
                         sanity_bad=EXCLUDED.sanity_bad, analyzed_at=now(),
                         prompt_version=EXCLUDED.prompt_version, run_id=EXCLUDED.run_id,
                         off_enum=EXCLUDED.off_enum, det_canon=EXCLUDED.det_canon,
                         in_tokens=EXCLUDED.in_tokens, out_tokens=EXCLUDED.out_tokens,
                         api_model=EXCLUDED.api_model,
                         off_enum_kind=EXCLUDED.off_enum_kind""",
                        (nm, sn[:200], code, (out.get("applies_to") or "unknown"),
                         (out.get("enforcement") or "unknown"), policy, ev[:400],
                         (out.get("proposed_code") or "")[:120],
                         (out.get("confidence") or ""), detcode, agree, ok_ev, sanity_bad,
                         PROMPT_VERSION, RUN_ID, off, det_canon,
                         int((usage or {}).get("prompt_tokens", 0) or 0),
                         int((usage or {}).get("completion_tokens", 0) or 0), model, oek))
                    wc.commit()
            except Exception as _e:  # noqa: BLE001
                print("  ⚠️ 落库失败: %s" % str(_e)[:90])
            with lock:
                stats["n"] += 1
                stats["agree" if agree else "disagree"] += 1
                stats["off_enum"] += (1 if off else 0)
                if out.get("proposed_code"):
                    proposed[out["proposed_code"]] += 1
            print("  %s r/%-18s %-34s det=%-18s llm=%-18s policy=%-11s enf=%-10s ev=%s%s"
                  % ("✅" if agree else "⚠️", nm[:18], sn[:34],
                     detcode or "(unmapped)", code or "(空)",
                     out.get("policy", "?"), out.get("enforcement", "?"),
                     "ok" if ok_ev else "❌非原文",
                     ("  prop=" + out["proposed_code"]) if out.get("proposed_code") else ""))

        _t0 = time.time()
        if a.workers > 1 and tasks:
            with ThreadPoolExecutor(max_workers=a.workers) as ex:
                list(ex.map(_one, tasks))
        else:
            for t in tasks:
                _one(t)
                time.sleep(0.3)
        try:
            wc.close()
        except Exception:  # noqa: BLE001
            pass
        n = stats["n"]
        el = max(time.time() - _t0, 1e-9)
        print("")
        print("=== 任务B: LLM 复核 (canonical 闭集 prompt %s) 复跑结果 ===" % PROMPT_VERSION)
        print("共处理 %d 条; 与确定性映射(canonical 口径)不一致 %d 条 (%.1f%%)"
              % (n, stats["disagree"], 100.0 * stats["disagree"] / max(n, 1)))
        print("  一致 %d 条 (%.1f%%) | 其中 det 也认不出(det_canon 空) 的行会自然计入不一致"
              % (stats["agree"], 100.0 * stats["agree"] / max(n, 1)))
        print("闭集外(被拦, 落 proposed_code 提案池) %d 条 %s"
              % (stats["off_enum"], json.dumps(off_enum, ensure_ascii=False)))
        print("  越界分类: %s (group=组名/字段名/占位词, 改 prompt 可修;"
              " invented=自造码, 可真新语义)"
              % json.dumps(dict(off_enum_kind), ensure_ascii=False))
        if proposed:
            print("LLM 建议的新 code top30: %s"
                  % json.dumps(proposed.most_common(30), ensure_ascii=False))
        print("花费: %s" % cost.line())
        print("耗时 %.0fs (%.1f 条/s, workers=%d)" % (el, n / el, a.workers))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def run_scope_review(cfg: dict, a) -> int:
    """任务A: scope 复核 —— 每条候选 scope.text 判 keep/drop, 落 sub_scope_llm (带花费)。"""
    c = _conn()
    try:
        _ensure_scope_table(c)
        done = {(r[0], r[1]) for r in c.execute(
            "SELECT sub, scope_text FROM sub_scope_llm WHERE prompt_version=?",
            (SCOPE_PROMPT_VERSION,)).fetchall()}
        cands = scope_rows(c)
        print("候选 scope.text (与 merge 同源枚举) = %d; 本版本已复核 %d → 跳过"
              % (len(cands), len(done)))
        tasks = [t for t in cands if (t[0], t[1]) not in done]
        if not a.all:
            tasks = tasks[:a.limit]
        print("本次复核 %d 条 (limit=%s all=%s workers=%d)"
              % (len(tasks), a.limit, a.all, a.workers))
        cost = Cost()
        vc: Counter = Counter()
        bad_verdict: Counter = Counter()
        lock = threading.Lock()
        wc = _conn()

        def _one(t):
            nm, text, desc, src = t
            out, usage, model, err = ask_scope(cfg, text, desc)
            if err or not isinstance(out, dict):
                cost.add_err()
                print("  ❌ r/%-18s %-30s → %s" % (nm[:18], repr(text[:30]), err or "空响应"))
                return
            cost.add(usage)
            v = str(out.get("verdict") or "").strip().lower()
            if v not in MRG.SCOPE_VERDICTS:
                with lock:
                    bad_verdict[v or "(空)"] += 1
                v = ""      # verdict 越界 = 不可采信 → 等同"未复核" (fail-closed)
            reason = str(out.get("reason") or "")[:120]
            conf = str(out.get("confidence") or "")[:20]
            try:
                with lock:
                    wc.execute(
                        """INSERT INTO sub_scope_llm
                        (sub, scope_text, title, src, verdict, reason, confidence,
                         prompt_version, run_id, api_model, in_tokens, out_tokens)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT (sub, scope_text) DO UPDATE SET
                         title=EXCLUDED.title, src=EXCLUDED.src, verdict=EXCLUDED.verdict,
                         reason=EXCLUDED.reason, confidence=EXCLUDED.confidence,
                         prompt_version=EXCLUDED.prompt_version, run_id=EXCLUDED.run_id,
                         api_model=EXCLUDED.api_model, in_tokens=EXCLUDED.in_tokens,
                         out_tokens=EXCLUDED.out_tokens, analyzed_at=now()""",
                        (nm, text, text[:200], src, v, reason, conf,
                         SCOPE_PROMPT_VERSION, RUN_ID, model,
                         int((usage or {}).get("prompt_tokens", 0) or 0),
                         int((usage or {}).get("completion_tokens", 0) or 0)))
                    wc.commit()
                    vc[v or "越界/不可采信"] += 1
            except Exception as _e:  # noqa: BLE001
                print("  ⚠️ 落库失败: %s" % str(_e)[:90])
            print("  %s r/%-18s %-34s conf=%-7s %s"
                  % (("keep" if v == "keep" else ("drop" if v == "drop" else "越界")),
                     nm[:18], repr(text[:34]), conf, reason))

        _t0 = time.time()
        if a.workers > 1 and tasks:
            with ThreadPoolExecutor(max_workers=a.workers) as ex:
                list(ex.map(_one, tasks))
        else:
            for t in tasks:
                _one(t)
                time.sleep(0.3)
        try:
            wc.close()
        except Exception:  # noqa: BLE001
            pass
        n = sum(vc.values())
        el = max(time.time() - _t0, 1e-9)
        print("")
        print("=== 任务A: scope 复核 (%s) ===" % SCOPE_PROMPT_VERSION)
        print("本次判定 %d 条: keep %d / drop %d / verdict 越界(等同未复核) %d"
              % (n, vc.get("keep", 0), vc.get("drop", 0), sum(bad_verdict.values())))
        if bad_verdict:
            print("  verdict 越界明细: %s"
                  % json.dumps(bad_verdict.most_common(10), ensure_ascii=False))
        if n:
            print("  越界率 %.2f%% | drop 率 %.1f%% (已知实测基线 11%%)"
                  % (100.0 * sum(bad_verdict.values()) / n, 100.0 * vc.get("drop", 0) / n))
        print("花费: %s" % cost.line())
        print("耗时 %.0fs (%.1f 条/s, workers=%d)" % (el, n / el, a.workers))
        return 0
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--scope-review", action="store_true",
                    help="任务A: 复核候选 scope.text 是否真的是话题范围陈述 (keep/drop)")
    ap.add_argument("--workers", type=int, default=1,
                    help="并发线程数 (默认 1 = 原来的顺序跑; 全量用 8)")
    ap.add_argument("--redo-legacy", action="store_true",
                    help="只复跑 sub_rule_llm 里**存量无版本戳**的那批 key (与 09-15 基线同 population)")
    ap.add_argument("--redo-run", default="",
                    help="只复跑指定 run_id 那批 key (**同 population 复跑**; --redo-legacy"
                         " 的有版本戳版本 —— 上一版跑完后那批 key 已带版本戳, 只能按 run_id 锁定)")
    ap.add_argument("--keys-file", default="",
                    help="只复跑该文件里的 key (每行 sub<TAB>short_name; population 的逐字"
                         " 备份 —— run_id 会被 upsert 改写, 文件不会)")
    a = ap.parse_args()
    try:                      # 逐行日志可见: nohup > log 时 Python stdout 是块缓冲, 看不到进度
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001
        pass
    cfg = load_llm_cfg()
    print("LLM: model=%s base=%s key=%s…(%d 字符)"
          % (cfg["model"], cfg["base"], cfg["key"][:6], len(cfg["key"])))
    if not cfg["key"]:
        print("⚠️ 没找到 DeepSeek key —— 请确认 .env 里的变量名")
        return 2
    if a.scope_review:
        return run_scope_review(cfg, a)
    return run_code_review(cfg, a)


if __name__ == "__main__":
    raise SystemExit(main())
