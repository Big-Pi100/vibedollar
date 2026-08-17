"""数据采集 — 用 AnySearch 从 Reddit/X 搜帖子，写入 posts.db"""

import hashlib
import re
import time
from datetime import datetime
from pathlib import Path

from pipeline.posts import PostStore

SKILL_DIR = Path.home() / ".workbuddy" / "skills" / "anysearch"
CLI_SCRIPT = SKILL_DIR / "scripts" / "anysearch_cli.py"
KEYWORDS_FILE = Path(__file__).parent.parent / "data" / "searched_keywords.txt"

# 噪声过滤：词典/翻译/词库类机器人
NOISE_PATTERNS = [
    "definition", "dictionary", "thesaurus", "synonym", "wiktionary",
    "meaning", "vocabulary", "translation", "translate",
    "| Dictionary.com", "| Vocabulary.com", "| Thesaurus.com",
    "| Cambridge Dictionary", "Merriam-Webster",
]


def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")


def _call_anysearch(args: list) -> str:
    """调 AnySearch CLI（与 search.py 复用相同的 CLI）"""
    import subprocess, sys, os
    env = os.environ.copy()
    env_file = SKILL_DIR / ".env"
    if env_file.exists():
        with open(env_file, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip("\"'")
    cmd = [sys.executable, str(CLI_SCRIPT)] + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
        if r.returncode != 0:
            print(f"[anysearch] returncode={r.returncode} stderr={r.stderr[:150]}")
            return ""
        return r.stdout
    except Exception as _e:
        print(f"[anysearch] EXC: {type(_e).__name__} {str(_e)[:150]}")
        return ""


def _parse_results(output: str, platform: str, keyword: str) -> list[dict]:
    """解析 AnySearch 返回结果 → 帖子 dict 列表"""
    items = []
    blocks = re.split(r"### \d+\.\s*", output)
    for block in blocks[1:]:
        lines = block.strip().split("\n")
        if not lines:
            continue
        title = lines[0].strip()

        # URL
        url = ""
        for line in lines:
            if "- **URL**:" in line:
                url = line.replace("- **URL**:", "").strip()
                break

        # 正文
        body_parts = []
        url_found = False
        for line in lines:
            if "- **URL**:" in line:
                url_found = True
                continue
            if url_found and line.strip() and not line.startswith("- **"):
                body_parts.append(line.strip())
        body = " ".join(body_parts)

        if not title or len(title) < 5:
            continue

        # Reddit 帖子必须带评论区
        if platform == "Reddit" and "--- Comments ---" not in body:
            continue

        # 噪音过滤
        title_lower = (title + " " + body).lower()
        if any(np in title_lower for np in NOISE_PATTERNS):
            continue

        # 互动数据
        def get_int(pattern):
            m = re.search(pattern, block)
            return int(m.group(1).replace(",", "")) if m else 0

        # 作者
        author = ""
        m = re.search(r"Author:\s*(\S[^|]+?)(?:\s*\||$)", block)
        if m:
            author = m.group(1).strip()

        # 生成唯一 ID（同旧版脚本兼容）
        source_id = hashlib.md5(
            (title + url + platform).encode()
        ).hexdigest()[:16]

        item = {
            "source_id": source_id,
            "title": title,
            "body": body,
            "url": url,
            "author": author,
            "platform": "reddit" if platform == "Reddit" else "x/twitter",
            "search_keyword": keyword,
            "score": get_int(r"Score:\s*(-?[\d,]+)"),
            "comments_count": get_int(r"Comments:\s*(\d+)"),
            "likes": get_int(r"Likes:\s*([\d,]+)"),
            "retweets": get_int(r"Retweets:\s*([\d,]+)"),
            "replies": get_int(r"Replies:\s*([\d,]+)"),
            "views": get_int(r"Views:\s*([\d,]+)"),
            "bookmarks": get_int(r"Bookmarks:\s*([\d,]+)"),
        }
        items.append(item)
    return items


def _extract_comments_from_body(body: str) -> list[dict]:
    """从 body 的 --- Comments --- 段提取评论列表"""
    comments = []
    m = re.search(r"--- Comments ---(.*)", body, re.DOTALL)
    if not m:
        return comments
    text = m.group(1)
    for line in text.split("\n"):
        line = line.strip()
        # 格式: - [author] text
        cm = re.match(r"- \[([^\]]+)\]\s*(.*)", line)
        if cm:
            comments.append({
                "author": cm.group(1).strip(),
                "text": cm.group(2).strip(),
            })
    return comments


def crawl_reddit(keyword: str) -> list[dict]:
    """搜 Reddit，返回帖子列表 + 评论（评论作者=潜在客户资产）"""
    items = []
    for stype in ["reddit_post", "reddit_comment"]:
        raw = _call_anysearch([
            "search", keyword,
            "--domain", "social_media",
            "--sub_domain", "social_media.social_media",
            "--sdp", f"type={stype},keyword={keyword}",
            "--max_results", "10",
        ])
        if stype == "reddit_comment":
            # v2.6: 评论搜索结果 → 评论 dict (作者+文本+所属帖 URL)
            items.extend(_parse_comment_results(raw))
        else:
            items.extend(_parse_results(raw, "Reddit", keyword))
    return items


def _parse_comment_results(output: str) -> list[dict]:
    """v2.6: 解析 reddit_comment 搜索结果 → 评论 dict 列表。

    reddit_comment 每块 = 一条评论 (潜在客户):
      title = "Re: 原帖标题" (评论所属帖)
      URL = 帖子 URL (评论所属帖子)
      Author = 评论作者
      body  = 评论文本 (URL 后直到块尾, 可能含引用/元数据)
    返回: [{url, author, text}] (供 save_results_to_db 挂到帖子)
    """
    comments = []
    blocks = re.split(r"### \d+\.\s*", output)
    for block in blocks[1:]:
        lines = block.strip().split("\n")
        if not lines:
            continue
        # URL (评论所属帖子)
        url = ""
        for line in lines:
            if "- **URL**:" in line:
                url = line.replace("- **URL**:", "").strip()
                break
        # 双前缀清洗: https://www.reddit.comhttps://www.reddit.com/... → 单前缀
        url = re.sub(r"^https?://(?:www\.)?reddit\.comhttps?://", "https://", url)
        # 只保留 Reddit 评论 (有 /comments/ post_id); 非 Reddit 链接 (外链/图片) 跳过
        if not re.search(r"/comments/[a-z0-9]+", url):
            continue
        # 作者 (Author: u/xxx 后面到 Score 或 | 为止)
        author = ""
        m = re.search(r"Author:\s*(u/[a-zA-Z0-9_-]+)", block)
        if not m:
            m = re.search(r"Author:\s*(\S[^|]+?)(?:\s*\||$)", block)
        if m:
            author = m.group(1).strip()
        # 评论文本 = URL 后所有行 (去元数据行/引用)
        body_parts = []
        url_found = False
        for line in lines:
            if "- **URL**:" in line:
                url_found = True
                continue
            if url_found and line.strip() and not line.startswith("- **"):
                body_parts.append(line.strip())
        text = " ".join(body_parts)
        # 清洗: 去掉 "Subreddit: r/x Author: u/y Score: N | Comments: N" 元数据前缀
        # (格式: "- Subreddit: ... Comments: 0" 或 "r/x Author: ... Score: N | Comments: 0")
        text = re.sub(
            r"^[-–]?\s*Subreddit:\s*r/\S+\s+Author:\s*\S+\s+Score:\s*[\d,]+(\s*\|\s*Comments:\s*[\d,]+)?\s*",
            "", text,
        )
        text = re.sub(
            r"^r/\S+\s+Author:\s*\S+\s+Score:\s*[\d,]+(\s*\|\s*Comments:\s*[\d,]+)?\s*",
            "", text,
        )
        # 去掉引用块 (> 前缀)
        text = re.sub(r"^\s*>+.*?(?=\n|$)", "", text, count=1, flags=re.MULTILINE).strip()
        text = text.strip()
        if url and author and text and len(text) > 10:
            comments.append({
                "url": url,
                "author": author,
                "text": text,
            })
    return comments


def crawl_x(keyword: str) -> list[dict]:
    """搜 X/Twitter，返回帖子列表"""
    raw = _call_anysearch([
        "search", keyword,
        "--domain", "social_media",
        "--sub_domain", "social_media.social_media",
        "--sdp", f"type=x_top,keyword={keyword}",
        "--max_results", "10",
    ])
    return _parse_results(raw, "X/Twitter", keyword)


def load_keywords() -> list[str]:
    """从 searched_keywords.txt 加载关键词"""
    if not KEYWORDS_FILE.exists():
        log(f"⚠️ 关键词文件不存在: {KEYWORDS_FILE}")
        return []
    with open(KEYWORDS_FILE, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def save_results_to_db(items: list[dict]):
    """将搜索结果写入 posts.db，去重。

    v2.6: 支持两种 item:
      - 帖子: 含 source_id/title/body/... (reddit_post) → upsert_post + 提取 body 评论
      - 评论: 含 url/author/text (reddit_comment) → insert_comment_by_post_url (挂到帖子)
    """
    store = PostStore()
    added = 0
    for item in items:
        if "source_id" in item:
            pid = store.upsert_post(
                source_id=item["source_id"],
                title=item["title"],
                body=item["body"],
                url=item["url"],
                author=item["author"],
                platform=item["platform"],
                search_keyword=item["search_keyword"],
                score=item["score"],
                comments_count=item["comments_count"],
                likes=item["likes"],
                retweets=item["retweets"],
                replies=item["replies"],
                views=item["views"],
                bookmarks=item["bookmarks"],
            )
            if pid:
                added += 1
                # 帖子 body 里的评论段 → comments 表
                if item["platform"] == "reddit":
                    comments = _extract_comments_from_body(item["body"])
                    for pos, c in enumerate(comments):
                        store._insert_comment(pid, c["author"], c["text"], pos)
        else:
            # v2.6: 评论 item → 优先挂到帖子 (评论作者 = 潜在客户资产)
            url = item.get("url", "")
            author = item.get("author", "")
            text = item.get("text", "")
            if not url or not author or not text:
                continue
            if store.insert_comment_by_post_url(url, author, text):
                added += 1
            else:
                # 帖子不在库: 评论独立入库 (title=评论, author=评论作者 → 线索)
                # URL 双前缀清洗: https://www.reddit.comhttps://www.reddit.com/... → 单前缀
                clean_url = re.sub(r"^https?://(?:www\.)?reddit\.comhttps?://", "https://", url)
                # v2.6 跨路径去重: 该 (url, author, text) 是否已独立入库过 (source_id 幂等)
                source_id = hashlib.md5((clean_url + author + text).encode()).hexdigest()[:16]
                if store.get_post_by_source(source_id):
                    continue  # 已入库过, 跳过 (防重复)
                pid = store.upsert_post(
                    source_id=source_id,
                    title=text,
                    body=text,
                    url=clean_url,
                    author=author,
                    platform="reddit",
                    search_keyword="comment",
                    score=0,
                    comments_count=0,
                )
                if pid:
                    added += 1
    return added


def run_round(keywords: list[str] = None):
    """跑一轮搜索"""
    kws = keywords or load_keywords()
    if not kws:
        log("❌ 没有关键词，无法搜索")
        return

    log("=" * 50)
    log(f"🔍 数据采集 — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    log(f"关键词: {len(kws)} 个")
    log("=" * 50)

    total_new = 0
    for kw in kws:
        log(f"  [{kw}]")

        reddit = crawl_reddit(kw)
        log(f"    Reddit: {len(reddit)} 条")

        combined = reddit
        if combined:
            n = save_results_to_db(combined)
            if n:
                total_new += n
                log(f"    ✅ 新增 {n} 条")
            else:
                log(f"    - 全部已存在")
        time.sleep(0.5)

    store = PostStore()
    s = store.stats()
    log("")
    log(f"本轮新增: {total_new} 条")
    log(f"总数: {s['total']} (Reddit {s['reddit']})")
    log(f"待分析: {s['pending']}")
    log("✅ 采集完成")


def show_status():
    store = PostStore()
    s = store.stats()
    print(f"posts.db  总数: {s['total']}")
    print(f"  Reddit: {s['reddit']}")
    print(f"  X:      {s['x']}")
    print(f"  待分析: {s['pending']}")
    print(f"  已分析: {s['analyzed']}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--status":
        show_status()
    else:
        run_round()
