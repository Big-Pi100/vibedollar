"""P3 扩池 v2 (2026-08-25): 103 → 300+ (核心行业补 sub + 扩展 40 行业)。

清单: 行业→代表 sub (LLM 知识) — 核心 60 补到 4-5/sub + 扩展 40 行业 3/sub
"""
import os, sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_pull

# 扩充清单: (行业, [补充 sub]) — 每行业补 2-3 个 (已有 2 个起步)
EXTRA = {
    # 核心 60 行业补充
    "social-media-scheduling": ["socialmediamarketing", "InstagramMarketing", "socialmedia"],
    "ai-writing-assistant": ["writing", "freelanceWriters", "content_marketing"],
    "crm-small-business": ["sales", "Entrepreneur", "smallbusiness"],
    "project-management": ["productivity", "agile", "productmanagement"],
    "email-marketing": ["marketing", "sales", "copywriting"],
    "form-builder": ["webdev", "smallbusiness", "nocode"],
    "web-analytics": ["analytics", "webdev", "growthhacking"],
    "payment-processing": ["smallbusiness", "Entrepreneur", "ecommerce"],
    "recruitment-ats": ["recruiting", "HumanResources", "jobsearch"],
    "design-tools": ["Design", "web_design", "UI_Design"],
    "code-review": ["programming", "webdev", "QualityAssurance"],
    "customer-support": ["CustomerSuccess", "smallbusiness", "startups"],
    "accounting": ["Bookkeeping", "Accounting", "smallbusiness"],
    "hr-management": ["HumanResources", "smallbusiness", "Entrepreneur"],
    "elearning": ["education", "teaching", "onlinecourses"],
    "fitness-app": ["fitness30plus", "Fitness", "nutrition"],
    "ecommerce": ["dropshipping", "shopify", "ecommerce"],
    "legal-docs": ["legaladvice", "LegalAdviceUK", "smallbusiness"],
    "consulting-tools": ["consulting", "freelance", "Entrepreneur"],
    "freelance-mgmt": ["freelance", "Upwork", "Entrepreneur"],
    "video-editing": ["videography", "editors", "filmmakers"],
    "podcast-hosting": ["podcasting", "podcast", "audioengineering"],
    "newsletter": ["newsletters", "Substack", "marketing"],
    "link-in-bio": ["InstagramMarketing", "socialmedia", "sideproject"],
    "chatbot": ["artificial", "AI_Agents", "ChatGPT"],
    "landing-page": ["webdev", "smallbusiness", "Entrepreneur"],
    "screenshot-api": ["programming", "API", "webdev"],
    "pdf-tools": ["productivity", "software", "webdev"],
    "password-manager": ["cybersecurity", "privacy", "selfhosted"],
    "backup": ["selfhosted", "DataHoarder", "sysadmin"],
    "monitoring": ["devops", "sysadmin", "selfhosted"],
    "cdn": ["webhosting", "devops", "webdev"],
    "database-service": ["databases", "PostgreSQL", "programming"],
    "hosting": ["webhosting", "selfhosted", "sysadmin"],
    "domain": ["webhosting", "webdev", "Entrepreneur"],
    "seo-tool": ["bigseo", "SEO", "smallbusiness"],
    "social-analytics": ["socialmedia", "marketing", "analytics"],
    "influencer": ["influencermarketing", "InstagramMarketing", "TikTok"],
    "affiliate": ["AffiliateMarket", "marketing", "passive_income"],
    "referral": ["startups", "marketing", "Entrepreneur"],
    "customer-feedback": ["CustomerSuccess", "startups", "ProductManagement"],
    "onboarding": ["ProductManagement", "startups", "SaaS"],
    "saas-boilerplate": ["SaaS", "startups", "SideProject"],
    "api-testing": ["QualityAssurance", "programming", "webdev"],
    "docs-tool": ["technicalwriting", "productivity", "ObsidianMD"],
    "note-taking": ["ObsidianMD", "Notion", "productivity"],
    "automation": ["Automate", "nocode", "Entrepreneur"],
    "ai-image": ["aiArt", "Midjourney", "StableDiffusion"],
    "ai-video": ["artificial", "videography", "filmmakers"],
    "ai-voice": ["artificial", "audioengineering", "voiceassistant"],
    "transcription": ["artificial", "productivity", "meetings"],
    "translation": ["languagelearning", "translation", "freelance"],
    "local-marketing": ["smallbusiness", "Entrepreneur", "marketing"],
    "scheduling": ["productivity", "smallbusiness", "Entrepreneur"],
    "invoicing-freelance": ["freelance", "Accounting", "Upwork"],
    "expense-tracking": ["personalfinance", "Entrepreneur", "smallbusiness"],
    "stock-photo": ["photography", "webdev", "videography"],
    "typography": ["typography", "web_design", "graphic_design"],
    "ab-testing": ["analytics", "marketing", "growthhacking"],
    "survey": ["marketresearch", "startups", "UserResearch"],
    # 扩展 40 行业 (垂直/开发者/内容/电商)
    "real-estate-saas": ["RealEstate", "realestateinvesting", "PropertyManagement"],
    "restaurant-saas": ["restaurateur", "Chefit", "smallbusiness"],
    "beauty-saas": ["beauty", "Entrepreneur", "smallbusiness"],
    "gym-saas": ["Fitness", "fitness30plus", "smallbusiness"],
    "education-saas": ["education", "teachers", "elearning"],
    "healthcare-saas": ["healthcare", "medicine", "physician"],
    "law-saas": ["legaladvice", "law", "paralegal"],
    "insurance-saas": ["Insurance", "insurancepros", "Entrepreneur"],
    "nonprofit-saas": ["nonprofit", "Charity", "Entrepreneur"],
    "crm-enterprise": ["sales", "Salesforce", "CustomerSuccess"],
    "cicd-tools": ["devops", "git", "programming"],
    "ide-plugins": ["programming", "vscode", "webdev"],
    "open-source-monetize": ["opensource", "programming", "SideProject"],
    "api-gateway": ["devops", "programming", "api"],
    "logging-tools": ["devops", "sysadmin", "programming"],
    "security-scanner": ["cybersecurity", "hacking", "devops"],
    "performance-tools": ["programming", "webdev", "frontend"],
    "mobile-dev-tools": ["FlutterDev", "reactnative", "iOSProgramming"],
    "blockchain-tools": ["CryptoCurrency", "ethereum", "defi"],
    "subtitles-tools": ["videoediting", "translation", "filmmakers"],
    "podcast-editing": ["podcasting", "audioengineering", "VideoEditing"],
    "livestream-tools": ["streaming", "Twitch", "youtubers"],
    "ebook-tools": ["selfpublish", "writing", "kindle"],
    "stock-assets": ["stockphoto", "videography", "design"],
    "music-production": ["musicproduction", "audioengineering", "WeAreTheMusicMakers"],
    "image-compress": ["webdev", "frontend", "web_design"],
    "bookmark-manager": ["productivity", "selfhosted", "Rainmeter"],
    "rss-tools": ["rss", "selfhosted", "productivity"],
    "inventory-saas": ["ecommerce", "logistics", "smallbusiness"],
    "shipping-tools": ["logistics", "ecommerce", "fulfillment"],
    "review-management": ["smallbusiness", "LocalBusiness", "marketing"],
    "store-themes": ["shopify", "ecommerce", "web_design"],
    "multi-channel-listing": ["ecommerce", "EtsySellers", "dropshipping"],
    "returns-management": ["ecommerce", "smallbusiness", "CustomerSuccess"],
    "membership-saas": ["startups", "SaaS", "Entrepreneur"],
    "wholesale-tools": ["wholesaling", "ecommerce", "smallbusiness"],
    "cross-border-saas": ["ecommerce", "china_trade", "Entrepreneur"],
}


def main():
    added = 0
    existing = 0
    for industry, subs in EXTRA.items():
        for s in subs:
            r = sub_pull.ensure_sub(s)
            if r.get("created"):
                added += 1
            else:
                existing += 1
    print(f"扩池 v2: 新增 {added} | 已存在 {existing}")

if __name__ == "__main__":
    main()
