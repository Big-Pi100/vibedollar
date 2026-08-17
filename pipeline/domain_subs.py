#!/usr/bin/env python3
"""领域 subreddit 库 (v2.9) — 用于 ArcticShift 关键词搜索的锚点 sub 列表

ArcticShift 的 title/body 关键词搜索必须带 subreddit 锚点:
  subreddit=X + title=关键词 → 帖子搜索
  subreddit=X + body=关键词  → 评论搜索 (评论=线索)

本库: 覆盖常见产品/需求领域, 关键词子串匹配 sub 名/主题标签。
采集/查询时: 从产品关键词匹配到候选 sub, 对每个 sub 做 title/body 关键词搜索。
"""

# 领域 sub 库: (subreddit 名, [主题标签...])
# 主题标签用于关键词匹配 (如 "dog grooming" → 匹配 "dogs"/"pets" 标签)
DOMAIN_SUBS: list[tuple[str, list[str]]] = [
    # ── SaaS / 软件 / 开发者 ──
    ("SaaS", ["saas", "software", "app", "startup"]),
    ("startups", ["startup", "founder", "launch", "business"]),
    ("Entrepreneur", ["entrepreneur", "business", "small business"]),
    ("smallbusiness", ["small business", "business", "shop", "store"]),
    ("webdev", ["web", "website", "developer", "frontend"]),
    ("programming", ["programming", "developer", "coding", "software"]),
    ("cscareerquestions", ["career", "job", "developer", "programmer"]),
    ("ExperiencedDevs", ["developer", "engineer", "tech", "software"]),
    ("selfhosted", ["self-host", "server", "hosting", "nas"]),
    ("homelab", ["server", "hosting", "nas", "network"]),
    ("devops", ["devops", "deploy", "ci", "cloud"]),
    ("DataEngineering", ["data", "pipeline", "etl", "analytics"]),
    ("MachineLearning", ["machine learning", "ai", "ml", "model"]),
    ("artificial", ["ai", "artificial intelligence", "llm", "chatbot"]),
    ("LocalLLaMA", ["llm", "ai", "model", "local ai"]),
    ("claudeai", ["claude", "ai", "assistant"]),
    ("ChatGPT", ["chatgpt", "ai", "chatbot", "gpt"]),
    ("OpenAI", ["openai", "gpt", "ai api"]),
    ("Notion", ["notion", "notes", "wiki", "knowledge"]),
    ("ObsidianMD", ["obsidian", "notes", "knowledge", "second brain"]),
    ("productivity", ["productivity", "focus", "time", "task", "todo"]),
    ("Anki", ["flashcard", "study", "memory", "learning"]),
    ("Evernote", ["notes", "evernote", "knowledge"]),

    # ── 项目管理 / 协作 / 文档 ──
    ("projectmanagement", ["project management", "project", "pm", "task"]),
    ("notionapps", ["notion", "wiki", "template"]),
    ("SoftwareEngineering", ["software", "engineering", "code", "dev"]),
    ("TechnicalWriting", ["documentation", "docs", "technical writing"]),

    # ── 电商 / 营销 / 增长 ──
    ("ecommerce", ["ecommerce", "shop", "store", "sell"]),
    ("dropshipping", ["dropshipping", "shop", "store", "sell"]),
    ("marketing", ["marketing", "campaign", "seo", "ads", "growth"]),
    ("SEO", ["seo", "search engine", "ranking", "traffic"]),
    ("Emailmarketing", ["email", "newsletter", "marketing"]),
    ("content_marketing", ["content", "blog", "article", "marketing"]),
    ("EntrepreneurRideAlong", ["business", "revenue", "growth"]),
    ("sales", ["sales", "crm", "leads", "pipeline"]),
    ("Salesforce", ["salesforce", "crm"]),
    ("analytics", ["analytics", "dashboard", "metrics", "data"]),
    ("GoogleAnalytics", ["analytics", "google analytics", "traffic"]),
    ("PPC", ["ads", "ppc", "adwords", "campaign"]),
    ("SocialMediaMarketing", ["social media", "instagram", "content"]),

    # ── 金融 / 加密货币 ──
    ("personalfinance", ["finance", "money", "budget", "invest"]),
    ("CryptoCurrency", ["crypto", "bitcoin", "coin", "token"]),
    ("CryptoMarkets", ["crypto", "market", "trading", "coin"]),
    ("Bitcoin", ["bitcoin", "btc", "crypto"]),
    ("ethtrader", ["ethereum", "eth", "crypto"]),
    ("tax", ["tax", "filing", "irs"]),
    ("Investing", ["invest", "stock", "portfolio"]),
    ("stocks", ["stock", "trading", "market"]),
    ("wallstreetbets", ["stock", "trading", "market", "option"]),
    ("Accounting", ["accounting", "bookkeeping", "invoice", "quickbooks"]),
    ("Bookkeeping", ["bookkeeping", "invoice", "accounting"]),

    # ── 健康 / 宠物 / 生活 ──
    ("dogs", ["dog", "puppy", "grooming", "pet"]),
    ("puppy101", ["dog", "puppy", "training"]),
    ("dogtraining", ["dog", "training", "grooming"]),
    ("DogCare", ["dog", "care", "grooming", "pet"]),
    ("cats", ["cat", "kitten", "pet"]),
    ("PetCare", ["pet", "care", "veterinary", "animal"]),
    ("Veterinary", ["vet", "veterinary", "animal health"]),
    ("fitness", ["fitness", "gym", "workout", "exercise"]),
    ("nutrition", ["nutrition", "diet", "meal", "food"]),
    ("healthcare", ["health", "healthcare", "medical", "patient"]),
    ("medicalschool", ["medical", "med school", "healthcare"]),
    ("mentalhealth", ["mental health", "therapy", "anxiety", "depression"]),
    ("therapy", ["therapy", "counseling", "mental"]),
    ("sleep", ["sleep", "insomnia", "rest"]),

    # ── 教育 / 学习 ──
    ("education", ["education", "learning", "school", "course"]),
    ("OnlineEducation", ["online course", "elearning", "mooc"]),
    ("languagelearning", ["language", "learn", "duolingo"]),
    ("Duolingo", ["duolingo", "language"]),

    # ── 旅行 / 生活方式 ──
    ("travel", ["travel", "trip", "flight", "hotel"]),
    ("digitalnomad", ["nomad", "remote work", "travel"]),
    ("remotework", ["remote", "work from home", "remote job"]),
    ("freelance", ["freelance", "gig", "contract"]),
    ("Entrepreneurial", ["side hustle", "side project"]),
    ("SideProject", ["side project", "hobby", "build"]),
    ("indiehackers", ["indie", "side project", "revenue", "solo"]),
    ("artbusiness", ["art", "creative", "sell art"]),
    ("photography", ["photo", "camera", "photography"]),
    ("videography", ["video", "camera", "filming"]),

    # ── 餐饮 / 服务 ──
    ("restaurateur", ["restaurant", "food service", "kitchen"]),
    ("Chefit", ["chef", "kitchen", "restaurant"]),
    ("KitchenConfidential", ["kitchen", "restaurant", "food"]),
    ("bartenders", ["bar", "cocktail", "service"]),

    # ── 汽车 / 家居 ──
    ("cars", ["car", "auto", "vehicle"]),
    ("MechanicAdvice", ["car repair", "mechanic", "auto"]),
    ("HomeImprovement", ["home improvement", "renovation", "contractor"]),
    ("realestateinvesting", ["real estate", "property", "rental", "landlord"]),
    ("PropertyManagement", ["property", "rental", "landlord"]),
    ("landscaping", ["landscape", "garden", "lawn", "yard"]),

    # ── 游戏 / 娱乐 ──
    ("gamedev", ["game", "game development", "unity", "gaming"]),
    ("gaming", ["game", "gaming", "console"]),
    ("Twitch", ["streaming", "twitch", "live"]),
    ("youtubers", ["youtube", "creator", "channel"]),

    # ── 招聘 / HR ──
    ("recruitinghell", ["recruiting", "hiring", "hr", "job"]),
    ("humanresources", ["hr", "human resources", "employee"]),
    ("jobs", ["job", "career", "hiring"]),
    ("careerguidance", ["career", "job", "advice"]),

    # ── 法律 / 专业服务 ──
    ("legaladvice", ["legal", "lawyer", "law"]),
    ("LawFirm", ["law firm", "lawyer", "legal"]),
    ("accounting", ["accounting", "bookkeeping", "tax"]),
    ("consulting", ["consulting", "consultant", "advisory"]),

    # ── 其他常见 ──
    ("AskReddit", ["question", "opinion", "advice"]),
    ("NoStupidQuestions", ["question", "how", "advice"]),
    ("LifeProTips", ["tips", "advice", "life"]),
    ("howto", ["how to", "guide", "tutorial"]),
    ("DIY", ["diy", "build", "craft"]),
    ("woodworking", ["wood", "furniture", "craft"]),
    ("gardening", ["garden", "plant", "grow"]),
    ("mealprep", ["meal prep", "cooking", "food"]),
    ("recipes", ["recipe", "cooking", "food"]),
    ("ZeroWaste", ["eco", "sustainable", "environment"]),
    ("sustainability", ["sustainable", "eco", "green"]),
]


def match_subreddits(keywords: list[str], top_n: int = 10) -> list[str]:
    """关键词 → 候选 subreddit (子串匹配 sub 名 + 主题标签)。

    v2.9.1 修复: 短 tag 误匹配 (如 "ai" 命中 "gains"、"ci" 命中 "specific")。
    现在: tag 用正则单词边界匹配; 短 tag (<4 字符) 只做整词匹配 (防子串误命中)。

    Args:
        keywords: 产品关键词/扩展词
        top_n: 返回最多几个 sub
    Returns:
        subreddit 名列表 (去重)
    """
    import re
    kw_lower = [k.lower().strip() for k in keywords if k and k.strip()]
    if not kw_lower:
        return []
    # 拼接所有关键词 (匹配用)
    joined = " ".join(kw_lower)
    # 直接命中: 关键词本身就是 sub 名 (如 "SaaS"/"Notion")
    direct = [sub for sub, _ in DOMAIN_SUBS if sub.lower() in kw_lower]
    # 标签命中: 单词边界匹配 (短 tag 只整词)
    tagged = []
    for sub, tags in DOMAIN_SUBS:
        if sub.lower() in direct:
            continue
        for tag in tags:
            tag_l = tag.lower()
            if len(tag_l) < 4:
                # 短 tag: 整词匹配 (词边界), 防 "ai" 命中 "gains"
                if re.search(rf"\b{re.escape(tag_l)}\b", joined):
                    tagged.append(sub)
                    break
            else:
                # 长 tag: 子串匹配 (如 "machine learning" 命中 "MachineLearning")
                if tag_l in joined:
                    tagged.append(sub)
                    break
    # 单词命中: 关键词的每个词匹配 sub 名 (如 "dog grooming" → "dogs")
    word_hits = []
    for w in kw_lower:
        for sub, _ in DOMAIN_SUBS:
            if w in sub.lower() and sub.lower() not in word_hits:
                word_hits.append(sub)
    # 合并去重, 优先 direct > tagged > word
    result = []
    for sub in direct + tagged + word_hits:
        if sub not in result:
            result.append(sub)
    return result[:top_n]
