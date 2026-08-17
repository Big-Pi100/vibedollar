"""需求信号词表 — 评论相关性标注的规则引擎 (v1.1)

产品语义: vibedollar 核心价值是"把产品翻译成需求信号"。独立开发者最大的痛点
不是"花时间刷 Reddit"，而是"不知道哪条评论意味着真实需求"。本模块把
GummySearch 8 类帖子聚类 (docs/archive/gummysearch-analysis.md) 提炼成
6 类"潜在客户意图信号"，用**纯正则** (零 LLM 依赖, BYOK 铁律) 对每条评论做匹配：
命中某类 = 该评论作者正在表达与"购买 / 换用 / 解决痛点"相关的需求 → 潜在客户。

6 类信号 (按商业强度排序):
    pain_point       痛点抱怨    (对现状不满 = 换用/购买动机)
    solution_request 求方案      (明确在找解决方案 = 有购买意图)
    alternatives     对比/找替代 (对现有方案不满 = 有迁移意向)
    money            成本敏感    (价格是决策因素, 在意性价比)
    optimization     求优化      (现有流程低效 = 有付费提效意愿)
    advice_request   求建议      (研究阶段 = 潜在买家)

┌─ 如何扩展词表 ──────────────────────────────────────────────┐
│ 1. 给某一类补充/修改 patterns (正则字符串列表), 正则用        │
│    re.IGNORECASE 编译, 建议用 \\b 词边界避免误匹配子串。        │
│ 2. weight 控制命中后对 relevance_score 的贡献 (0-100 封顶):  │
│    越接近"立刻要买"权重越高 (pain_point/solution_request 35,  │
│    alternatives 30, money/optimization 25, advice_request 20)│
│ 3. 新增类别: 在 SIGNAL_CATEGORIES 中按商业强度插入一个新 dict, │
│    必填 id(英文小写)/label_cn(中文名)/reason_cn(为什么是买家)  │
│    /weight(正整数)/patterns(正则列表), 其余逻辑自动生效。      │
│ 4. 跨类重叠: 同一短语可同时命中多类 (如 "waste of money" 命中  │
│    pain_point + money), 这是有意保留的双信号双计——评分的核心  │
│    规则是"按命中类别数/权重", 双信号确实比单信号强。若新增重叠  │
│    模式请按此约定加注释说明, 不要为去重而删模式。              │
│ 5. 改完跑: python tests/test_signal_lexicon.py               │
└──────────────────────────────────────────────────────────────┘
"""

import re
from dataclasses import dataclass

# 6 类信号类别 id (外部遍历/测试用; 顺序即 relevance.tags 的展示顺序)
SIGNAL_CATEGORY_IDS = (
    "pain_point",
    "solution_request",
    "alternatives",
    "money",
    "optimization",
    "advice_request",
)

# 需求信号类别定义 (数据 + 中文说明 + 英文匹配模式)
# 每个类别:
#   id        : 类别标识 (小写英文, 进 relevance.tags)
#   label_cn  : 类别中文名
#   reason_cn : 为什么这是潜在买家信号 (生成 relevance.reason 用)
#   weight    : 命中后对 score 的贡献
#   patterns  : 英文正则/关键词模式列表 (编译时统一加 re.IGNORECASE)
SIGNAL_CATEGORIES: list[dict] = [
    {
        "id": "pain_point",
        "label_cn": "痛点抱怨",
        "weight": 35,
        "reason_cn": "正在抱怨现有方案的痛点（对现状不满是换用/购买动机）",
        "patterns": [
            r"\bi hate\b",
            r"\bhate using\b",
            r"\bhate that\b",
            r"\bannoying\b",
            r"\bfrustrat\w*",          # frustrating / frustrated / frustration
            r"\btired of\b",
            r"\bsick of\b",
            r"\bdone with\b",          # "I'm done with X" — 对现状失去耐心
            r"\bfed up\b",             # "fed up with" — 受够了
            r"\bwaste of time\b",
            r"\bwaste of money\b",     # 有意与 money 类重叠(见 money 类注释): 双信号确实强, 保留双计
            r"\bdrives me crazy\b",
            r"\bdisappointed\b",
            r"\bunusable\b",
            r"\bbuggy\b",
            r"\bclunky\b",
            r"\bbroken\b",
            r"\bnot working\b",
            r"\bstruggl\w*",           # struggle / struggling
            r"\bdeal[- ]?breaker\b",   # dealbreaker / deal breaker
            r"\bnightmare\b",
            r"\bpain point\b",
            r"\bpain in the\b",
            r"\btoo difficult\b",
            r"\bhard to use\b",
            r"\bcomplicated\b",
            r"\bterrible\b",
            r"\bawful\b",
            r"\bthe worst part\b",
            r"\bnot worth\b",
            # v2.5 扩展 (2026-08-14 数据驱动): 真实帖子高频抱怨表达
            r"\bcan't stand\b",
            r"\bcannot stand\b",
            r"\bcan't take it\b",
            r"\bcan't handle\b",
            r"\bcan't deal\b",
            r"\bshould be easier\b",
            r"\bshouldn't be this hard\b",
            r"\bwhy is this so\b",
            r"\bwhy does it\b",
            r"\bwhy can't\b",
            r"\bwhy cant\b",
            r"\bkeeps happening\b",
            r"\bkeeps failing\b",
            r"\balways forgetting\b",
            r"\balways breaking\b",
            r"\balways crashes?\b",
            r"\bno way to\b",
            r"\bno option\b",
            r"\bcan't find\b",
            r"\bcannot find\b",
            r"\bcan't figure\b",
            r"\btoo slow\b",
            r"\btoo hard\b",
            r"\btoo complicated\b",
            r"\bconfus\w*\b",
            r"\boverwhelm\w*\b",
            r"\bexhausting\b",
            r"\bpainful\b",
            r"\bannoyed\b",
            r"\bmaddening\b",
            r"\binfuriating\b",
            r"\bunbearable\b",
            r"\binsufferable\b",
            r"\bhorrible\b",
            r"\bgarbage\b",
            r"\bjunk\b",
            r"\bworst\b",
            r"\bdisappoint\w*\b",
            r"\blet down\b",
            r"\bwaste my time\b",
            r"\bwastes my time\b",
            r"\bwaste of my\b",
            r"\bnot worth it\b",
            r"\bnot working\b",
            r"\bdoesn't work\b",
            r"\bdoesnt work\b",
            r"\bnot working for me\b",
            r"\bsucks\b",
            r"\bsuck\b",
            r"\bcrappy\b",
            r"\bmeh\b",
            r"\bdownside\b",
            r"\bflawed\b",
            r"\bimperfect\b",
            r"\bhas issues\b",
            r"\bhas problems\b",
            r"\bproblem with\b",
            r"\bissue with\b",
            r"\btrouble with\b",
            r"\bstruggling with\b",
        ],
    },
    {
        "id": "solution_request",
        "label_cn": "求方案",
        "weight": 35,
        "reason_cn": "明确在找解决方案/工具（有购买意图）",
        "patterns": [
            r"\blooking for\b",
            r"\blooking to\b",
            r"\bi wish\b",
            r"\bwish there was\b",
            r"\bneed a way to\b",
            r"\bneed a tool\b",
            r"\bneed something\b",
            r"\bneed an app\b",
            r"\bneed to find\b",
            r"\bneed help\b",
            r"\bis there a\b",
            r"\bis there any\b",
            r"\banyone know\b",
            r"\bany tool\b",
            r"\bany software\b",
            r"\bsomething like\b",
            r"\bwould love\b",
            r"\bhelp me find\b",
            r"\btrying to find\b",
            r"\bsearching for\b",
            r"\bwant to find\b",
            r"\bwhere can i\b",
            r"\bhow can i\b",
            r"\bsolution for\b",
            r"\bsolution to\b",
            # v2.5 扩展 (2026-08-14 数据驱动): 真实帖子求方案表达
            r"\bneed tips\b",
            r"\bneed advice\b",
            r"\bneed suggestions?\b",
            r"\bneed recommendations?\b",
            r"\bi need a\b",
            r"\bi need to\b",
            r"\bi need someone\b",
            r"\bhelp me\b",
            r"\bhelp with\b",
            r"\bany help\b",
            r"\bany advice\b",
            r"\bany tips\b",
            r"\bany suggestions?\b",
            r"\bany recommendations?\b",
            r"\bwish existed\b",
            r"\bwished existed\b",
            r"\bwish there was an app\b",
            r"\bwish there was a tool\b",
            r"\bsomeone build\b",
            r"\bwhy hasn't anyone\b",
            r"\bwhy has no one\b",
            r"\bwhat would you use\b",
            r"\bwhat tool\b",
            r"\bwhat app\b",
            r"\bwhat software\b",
            r"\bhow do i\b",
            r"\bhow do you do\b",
            r"\bhow to\b",
            r"\bhow would you\b",
            r"\banyone have\b",
            r"\banyone tried\b",
            r"\banyone using\b",
            r"\banyone recommend\b",
            r"\banyone suggest\b",
            r"\bdoes anyone have\b",
            r"\bwhere do you\b",
            r"\bwhere can you\b",
            r"\bi'm looking for\b",
            r"\bi m looking for\b",
            r"\bsearching for a\b",
            r"\btrying to figure out how\b",
            r"\bgive me a\b",
            r"\btell me how\b",
            r"\brecommend me\b",
            r"\bsuggest me\b",
            # v2.8 (LLM 蒸馏候选合并 2026-08-16): 迭代候选通过验证的句式
            r"\bkeep(s|ing)? in touch with\b",
        ],
    },
    {
        "id": "alternatives",
        "label_cn": "对比/找替代",
        "weight": 30,
        "reason_cn": "在对比/寻找替代方案（对现有方案不满，有迁移意向）",
        "patterns": [
            r"\balternative(?:s)?\b",  # 仅单复数, 避免吞掉 alternatively
            r"\binstead of\b",
            r"\breplace\w*\b",         # replace / replacement / replacing
            r"\bswitch(?:ing|ed|es)?\s+from\b",  # switch/switches/switched/switching from
            r"\bmoving from\b",
            r"\bmove from\b",
            r"\bmigrat\w* from\b",     # migrate / migrating from
            r"\bbetter than\b",
            r"\bcompared to\b",
            r"\bcompare to\b",
            r"\bversus\b",
            r"\bvs\.?(?!\s+(?:code|studio)\b)\s+",  # "X vs Y" 比较句式; 负向断言排除 VS Code / Visual Studio
            r"\bcompetitor\b",
            r"\bsimilar tool\b",
            r"\bsimilar product\b",
            r"\bsimilar software\b",
            r"\bsimilar app\b",
            r"\bsubstitute\b",
            r"\bstop using\b",
            r"\bditch\b",
            r"\bwhich is better\b",
            r"\bother options\b",
            r"\boptions besides\b",
            # v2.5 扩展 (2026-08-14): 真实帖子对比/替代表达
            r"\bswitch(?:ing)? to\b",
            r"\bmove(?:ing)? to\b",
            r"\bquit(?:ting)? using\b",
            r"\bstop(?:ped)? using\b",
            r"\bgive up on\b",
            r"\babandon\w*\b",
            r"\bdrop(?:ped)?\b",
            r"\bvs\.?(?!\s+(?:code|studio|code editor)\b)\s?",  # "X vs Y"; 排除 VS Code/Studio
            r"\binstead\b",
            r"\brather than\b",
            r"\bwhat else\b",
            r"\banything else\b",
            r"\bsomething else\b",
            r"\bdifferent tool\b",
            r"\bdifferent app\b",
            r"\bdifferent software\b",
            r"\bbetter option\b",
            r"\bbetter alternative\b",
            r"\bsecond choice\b",
            r"\bplan b\b",
            r"\bworkaround\b",
            # v2.8 (LLM 蒸馏候选合并 2026-08-16): 迭代候选通过验证的句式
            r"\b(?:you|u) can also use\b",
        ],
    },
    {
        "id": "money",
        "label_cn": "成本敏感",
        "weight": 25,
        "reason_cn": "对价格/成本敏感（价格是决策因素，在意性价比）",
        "patterns": [
            r"\btoo expensive\b",
            r"\bexpensive\b",
            r"\bpricey\b",
            r"\boverpriced\b",
            r"\bcosts too much\b",
            r"\bcost too much\b",
            r"\bcheap(?:er|est)?\b",
            r"\bafford\w*\b",          # afford / affordable
            r"\bbudget\b",
            r"\bfree tier\b",
            r"\bfree plan\b",
            r"\bfree version\b",
            r"\bpricing\b",
            r"\bprice\b",
            r"\bsubscription\b",
            r"\bpaying for\b",
            r"\bpay for\b",
            r"\bbilling\b",
            r"\bworth the money\b",
            r"\bcost[- ]?effective\b",  # cost-effective / cost effective
            r"\bno money\b",
            r"\bwaste of money\b",      # 有意与 pain_point 重叠(见 pain_point 类注释): "浪费钱"同时是
                                        # 抱怨(35) + 成本敏感(25), 双信号确实强, 保留双计 → 60 分
            r"\bhow much\b",            # "How much does it cost?" — 主动问价
            r"\bwhat does it cost\b",   # 直接问价格
            r"\bis it (?:free|cheap|affordable)\b",  # 问是否免费/便宜/买得起
            r"\$\s?\d",                 # $10 / $ 10 美元金额
            # v2.5 扩展 (2026-08-14): 真实帖子成本表达
            r"\bcan't afford\b",
            r"\bcannot afford\b",
            r"\bcan't pay\b",
            r"\bcostly\b",
            r"\brip-?off\b",
            r"\bscam\b",
            r"\btoo much money\b",
            r"\bnot worth the price\b",
            r"\bworth the cost\b",
            r"\bpricey\b",
            r"\bbudget-?friendly\b",
            r"\bbroke\b",
            r"\bcosts an arm\b",
            r"\bfree alternatives?\b",
            r"\bfree option\b",
            r"\bfree way\b",
            r"\bfree software\b",
            r"\bopen source alternative\b",
            r"\bis there a free\b",
            r"\bany free\b",
            r"\bcheap way\b",
            r"\bcheap option\b",
            r"\bsubscription fee\b",
            r"\bmonthly fee\b",
            r"\bpaywall\b",
            r"\bhidden fees\b",
            r"\bno subscription\b",
        ],
    },
    {
        "id": "optimization",
        "label_cn": "求优化",
        "weight": 25,
        "reason_cn": "在寻求优化/提效（现有流程低效，有付费提效意愿）",
        "patterns": [
            r"\boptimiz\w*\b",         # optimize / optimization / optimizing
            r"\bimprov\w*\b",          # improve / improvement / improving
            r"\bfaster\b",
            r"\bspeed up\b",
            r"\bspeeding up\b",
            r"\bmore efficient\b",
            r"\befficien\w*\b",        # efficiency / efficient
            r"\bbetter way\b",
            r"\bstreamline\b",
            r"\bautomate\w*\b",        # automate / automation / automating
            r"\bsimplif\w*\b",         # simplify / simplified
            r"\bworkflow\b",
            r"\bproductivity\b",
            r"\bperformance\b",
            r"\btoo slow\b",
            r"\btakes too long\b",
            r"\btakes forever\b",
            r"\bmanual\s+(?:work|process|entry|task|data|review|effort|steps?)\b",  # manual work / manual data entry (避免名词 user manual)
            r"\bmanually\b",            # doing it manually — 手动操作是低效信号
            r"\btedious\b",
            r"\btime[- ]?consuming\b",  # time-consuming / time consuming
            # v2.5 扩展 (2026-08-14): 真实帖子优化表达
            r"\bmore effective\b",
            r"\bmore productive\b",
            r"\bmore efficient\b",
            r"\bless time\b",
            r"\bsave time\b",
            r"\bsaves time\b",
            r"\bsave (?:hours|minutes|days)\b",
            r"\breduce(?:s)? (?:time|effort|cost)\b",
            r"\bcut (?:time|cost|effort)\b",
            r"\bmake it easier\b",
            r"\bmade easier\b",
            r"\bdo it better\b",
            r"\bdo it faster\b",
            r"\bsimpler\b",
            r"\beasier way\b",
            r"\beasiest way\b",
            r"\bsmooth\w* out\b",
            r"\biron(?:ing)? out\b",
            r"\bfix(?:es|ing)? this\b",
            r"\bsolve this\b",
            r"\bsorted out\b",
            r"\bget things done\b",
            r"\bget it done\b",
            r"\bwork smarter\b",
            r"\bbetter workflow\b",
            r"\boptimize(?:s|d)?\b",
            r"\bless manual\b",
            r"\bhands-?free\b",
        ],
    },
    {
        "id": "advice_request",
        "label_cn": "求建议",
        # v2.8 (LLM 蒸馏候选合并 2026-08-16): 20→10 — 泛"求建议"句式 (how do you deal/advice for)
        # 大量误报 (经营策略咨询≠买软件), 降权减少误报
        "weight": 10,
        "reason_cn": "在征求建议/经验（研究阶段，潜在买家）",
        "patterns": [
            r"\brecommend\w*\b",       # recommend / recommendation / recommended
            r"\bsuggest\w*\b",         # suggest / suggestion / suggested
            r"\badvice\b",
            r"\bshould i\b",
            r"\bwhat do you (?:think|use|recommend)\b",
            r"\bhow do you\b",
            r"\bbest way\b",
            r"\bwhats the best\b",
            r"\bwhat's the best\b",
            r"\bwhich one\b",
            r"\bany tips\b",
            r"\btips on\b",
            r"\bexperience with\b",
            r"\bdoes anyone\b",
            r"\banyone using\b",
            r"\bhas anyone tried\b",
            r"\bworth it\b",
            r"\bworth trying\b",
            r"\bopinion\b",
            r"\bthoughts\b",
            r"\bdo you use\b",
            r"\bis it good\b",
            r"\bhow does it compare\b",
            # v2.5 扩展 (2026-08-14): 真实帖子求建议表达
            r"\bwould you recommend\b",
            r"\bwould you suggest\b",
            r"\bshould i get\b",
            r"\bshould i buy\b",
            r"\bshould i use\b",
            r"\bshould i try\b",
            r"\bwhat do you recommend\b",
            r"\bwhat do you suggest\b",
            r"\bwhat's your opinion\b",
            r"\bwhats your opinion\b",
            r"\bany thoughts\b",
            r"\bany input\b",
            r"\bany feedback\b",
            r"\bcurious what\b",
            r"\bwondering if\b",
            r"\bwondering what\b",
            r"\bquestion about\b",
            r"\bquestions about\b",
            r"\badvice on\b",
            r"\badvice for\b",
            r"\bguidance on\b",
            r"\binput on\b",
            r"\bfeedback on\b",
            r"\bthoughts on\b",
            r"\bviews on\b",
            r"\bexperience with\b",
            r"\bexperiences with\b",
            r"\btried it\b",
            r"\bused it\b",
            r"\btesting it\b",
            r"\bevaluating\b",
            r"\bconsidering\b",
            r"\bthinking about (?:buying|getting|trying)\b",
            r"\blooking at\b",
            r"\bcomparing\b",
        ],
    },
]

# 预编译: 与 SIGNAL_CATEGORIES 一一对应 (每类一个编译后的 pattern 列表)
_COMPILED: list[list[re.Pattern]] = [
    [re.compile(p, re.IGNORECASE) for p in cat["patterns"]]
    for cat in SIGNAL_CATEGORIES
]


@dataclass
class SignalHit:
    """一次需求信号命中。

    Attributes:
        category: 类别 id (同 SIGNAL_CATEGORY_IDS 中的值)
        label_cn: 类别中文名
        reason_cn: 为什么这是潜在买家信号 (一句话人话说明)
        phrase: 命中的原文片段 (用于生成 relevance.reason)
        weight: 该类别对 relevance_score 的贡献
    """

    category: str
    label_cn: str
    reason_cn: str
    phrase: str
    weight: int


def match_signals(text: str) -> list[SignalHit]:
    """对一段文本做需求信号匹配 (纯正则, 零 LLM)。

    按 SIGNAL_CATEGORIES 顺序逐类匹配, 每类最多返回 1 个命中 (取第一个
    命中的模式), 因此返回的 hits 顺序稳定、无重复类别。

    Args:
        text: 待评估的评论文本 (可为空)

    Returns:
        SignalHit 列表; 无命中时返回空列表。
    """
    if not text:
        return []
    hits: list[SignalHit] = []
    for cat, patterns in zip(SIGNAL_CATEGORIES, _COMPILED):
        for pat in patterns:
            m = pat.search(text)
            if m:
                hits.append(
                    SignalHit(
                        category=cat["id"],
                        label_cn=cat["label_cn"],
                        reason_cn=cat["reason_cn"],
                        phrase=m.group(0).strip(),
                        weight=int(cat["weight"]),
                    )
                )
                break  # 每类只取第一个命中, 避免重复
    return hits


def category_lookup(category_id: str) -> dict | None:
    """按类别 id 查词表定义 (测试/扩展用), 未找到返回 None。"""
    for cat in SIGNAL_CATEGORIES:
        if cat["id"] == category_id:
            return cat
    return None
