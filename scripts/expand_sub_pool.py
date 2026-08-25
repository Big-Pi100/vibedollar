"""P3 扩 sub 池 (2026-08-25): 行业矩阵 64 sub → ensure_sub 批量 + W1 清理。"""
import os, sys
sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline import sub_pull

NEW_SUBS = [
    "accounting",
    "affiliatemarketing",
    "ai_agents",
    "aiart",
    "aiautomations",
    "analytics",
    "api",
    "artificial",
    "audioengineering",
    "bigseo",
    "bookkeeping",
    "consulting",
    "copywriting",
    "crm",
    "customersuccess",
    "cybersecurity",
    "databases",
    "design",
    "devops",
    "digitalmarketing",
    "dropshipping",
    "ecommerce",
    "education",
    "elearning",
    "emailmarketing",
    "entrepreneur",
    "fitness30plus",
    "freelance",
    "humanresources",
    "influencermarketing",
    "languagelearning",
    "legaladvice",
    "localseo",
    "marketing",
    "marketresearch",
    "mealprepsunday",
    "newsletters",
    "obsidianmd",
    "personalfinance",
    "photography",
    "podcast",
    "podcasting",
    "productivity",
    "productmanagement",
    "programming",
    "projectmanagement",
    "qualityassurance",
    "recruiting",
    "saas",
    "selfhosted",
    "seo",
    "sideproject",
    "smallbusiness",
    "socialmedia",
    "software",
    "startups",
    "sysadmin",
    "technicalwriting",
    "typography",
    "videoediting",
    "videography",
    "web_design",
    "webdev",
    "webhosting",
]

# W1: 低相关遗留清理 (人工确认清单)
REMOVE = ["lawnporn", "socialism", "coinbase", "fitmeals", "mealprepsunday",
          "loseit", "music", "videos", "vfx"]

def main():
    # 1) W1 清理
    for s in REMOVE:
        sub_pull.ensure_sub(s)  # 确保存在
        # 标记 retired (三态废止)
        conn = sub_pull._conn()
        try:
            # 三态废止: sub_monitor.status + sub_pull_state 降频
            conn.execute("UPDATE sub_monitor SET status='retired' WHERE sub=?", (s,))
            conn.execute("UPDATE sub_pull_state SET current_interval=86400, empty_streak=99 WHERE sub=?", (s,))
            conn.commit()
        finally:
            conn.close()
    print(f"W1 清理: {len(REMOVE)} 个标记 retired")
    # 2) 批量入池 (新 sub)
    added = 0
    for s in NEW_SUBS:
        r = sub_pull.ensure_sub(s)
        if r.get("created"):
            added += 1
    print(f"扩池: 新增 {added} 个 (共 {len(NEW_SUBS)} 候选, 其余已存在)")

if __name__ == "__main__":
    main()
