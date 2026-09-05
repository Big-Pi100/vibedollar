"""搜索工具：AnySearch + URL 抓取 + 用户ID提取

含 AnySearch 调用精确统计：每次调用记录 timestamp / query / type / returncode / stdout_len / stderr。
"""

import re
import subprocess
import sys
import time
from pathlib import Path

import requests

from pipeline.config import Config


# ── AnySearch 调用统计器 ──

class SearchTracker:
    """模块级单例，追踪所有 AnySearch CLI 调用。"""

    def __init__(self):
        self.calls: list[dict] = []
        self._start = time.time()

    def record(self, *, mode: str, query: str, stype: str = "",
               returncode: int = -1, stdout_len: int = 0,
               stderr: str = "", error: str = ""):
        self.calls.append({
            "ts": time.time() - self._start,
            "mode": mode,          # "search" / "extract"
            "query": query[:80],
            "stype": stype,        # "reddit_post" / "reddit_comment" / "general" / ""
            "returncode": returncode,
            "stdout_len": stdout_len,
            "stderr": stderr[:200] if stderr else "",
            "error": error[:200] if error else "",
        })

    @property
    def total(self) -> int:
        return len(self.calls)

    @property
    def ok(self) -> int:
        return sum(1 for c in self.calls if c["returncode"] == 0 and c["stdout_len"] > 0)

    @property
    def failed(self) -> int:
        return self.total - self.ok

    def summary(self) -> str:
        lines = [
            f"  📊 AnySearch calls: {self.total} total | ✅ {self.ok} ok | ❌ {self.failed} failed",
        ]
        # 按 mode 分组
        modes = {}
        for c in self.calls:
            key = f"{c['mode']}/{c['stype'] or 'general'}"
            if key not in modes:
                modes[key] = {"total": 0, "ok": 0, "fail": 0}
            modes[key]["total"] += 1
            if c["returncode"] == 0 and c["stdout_len"] > 0:
                modes[key]["ok"] += 1
            else:
                modes[key]["fail"] += 1
        for key, v in sorted(modes.items()):
            lines.append(f"    {key}: {v['total']} calls ({v['ok']} ok, {v['fail']} fail)")
        # 列出失败详情
        failures = [c for c in self.calls if c["returncode"] != 0 or c["stdout_len"] == 0]
        if failures:
            lines.append(f"  ❌ Failed calls ({len(failures)}):")
            for c in failures[:10]:
                reason = c["error"] or c["stderr"] or f"rc={c['returncode']}, stdout_len={c['stdout_len']}"
                lines.append(f"    [{c['ts']:.0f}s] {c['mode']}/{c['stype'] or 'general'} q='{c['query'][:40]}' → {reason}")
            if len(failures) > 10:
                lines.append(f"    ... and {len(failures) - 10} more")
        return "\n".join(lines)

    def reset(self):
        self.calls.clear()
        self._start = time.time()


_tracker = SearchTracker()


def get_tracker() -> SearchTracker:
    return _tracker


def print_search_summary(reset: bool = False):
    """打印 AnySearch 调用统计，可选 reset 清零（用于阶段间分段统计）。"""
    print(_tracker.summary())
    if reset:
        _tracker.reset()


# v2.9.3: 配额耗尽短路标记 (进程级; 检测到 quota_exhausted 后本次进程不再调用 AnySearch)
_QUOTA_EXHAUSTED: list[bool] = [False]


# ── AnySearch CLI 调用 ──

def _run_anysearch_cli(args: list[str], mode: str, query: str, stype: str = "") -> str:
    """执行 AnySearch CLI 子进程，记录统计，返回 stdout。

    v2.9 修复: 检测 stdout 内的错误标记 (AnySearch 配额耗尽/限流时返回码仍 0,
    但 stdout 是 "user_daily_quota_exhausted" 等错误文本) → 返回空串 (不再当结果解析)。
    v2.9.3: 配额耗尽短路 — 检测到 quota_exhausted 后本次进程不再调用 (避免每次等超时,
            拖慢查询; 复测第三轮 33s+ 中 AnySearch 兜底是主要耗时)。
    """
    # 配额耗尽短路: 本次运行已确认耗尽 → 直接返回 (不浪费连接时间)
    if _QUOTA_EXHAUSTED[0]:
        return ""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=30)
        _tracker.record(mode=mode, query=query, stype=stype,
                        returncode=r.returncode, stdout_len=len(r.stdout),
                        stderr=r.stderr)
        if r.returncode == 0:
            # v2.9: 检查 stdout 错误标记 (配额耗尽/限流/服务错误)
            _ERR_MARKERS = (
                "user_daily_quota_exhausted", "rate limit", "rate_limit",
                "quota_used", "insufficient", "try again tomorrow",
                "api error", "service unavailable", "too many requests",
            )
            out = r.stdout or ""
            for marker in _ERR_MARKERS:
                if marker.lower() in out.lower():
                    print(f"    ⚠️ AnySearch {mode} returned error marker '{marker}' (query={query[:40]})")
                    if "quota" in marker.lower() or "exhausted" in marker.lower():
                        _QUOTA_EXHAUSTED[0] = True  # 本次进程后续直接短路
                    return ""  # 明确失败: 不把错误文本当搜索结果
            return out
        else:
            # 不再静默吞错——记录 stderr 供后续排查
            stderr_preview = (r.stderr or "")[:200]
            print(f"    ⚠️ AnySearch {mode} failed (rc={r.returncode}): {stderr_preview}")
            return ""
    except Exception as e:
        _tracker.record(mode=mode, query=query, stype=stype, error=str(e))
        print(f"    ⚠️ AnySearch {mode} exception: {e}")
        return ""


def anysearch(query: str, config: Config = None, reddit_only: bool = True) -> str:
    """调用 AnySearch CLI 搜索，返回结果文本。

    reddit_only=True: 搜 Reddit 帖子+评论（social_media domain），每个关键词 2 次 CLI 调用
    reddit_only=False: 全网搜索（general domain，用于产品调研），每个关键词 1 次 CLI 调用
    """
    skill_dir = Path.home() / ".workbuddy" / "skills" / "anysearch"
    max_results = str(config.search_results if config else 10)

    if reddit_only:
        # 同时搜帖子+评论区，合并结果
        all_text = ""
        for stype in ["reddit_post", "reddit_comment"]:
            args = [
                sys.executable, str(skill_dir / "scripts" / "anysearch_cli.py"),
                "search", query,
                "--domain", "social_media",
                "--sub_domain", "social_media.social_media",
                "--sdp", f"type={stype},keyword={query}",
                "--max_results", max_results,
            ]
            all_text += _run_anysearch_cli(args, mode="search", query=query, stype=stype)
        return all_text
    else:
        # 全网搜索（产品调研、技术可行性等）
        args = [
            sys.executable, str(skill_dir / "scripts" / "anysearch_cli.py"),
            "search", query,
            "--max_results", max_results,
        ]
        return _run_anysearch_cli(args, mode="search", query=query, stype="general")


def fetch_url(url: str) -> str:
    """抓取 URL 页面内容，检测 Cloudflare 拦截"""
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        r = requests.get(url, headers=headers, timeout=15)
        # 智能编码处理
        if r.encoding and r.encoding.lower() != "utf-8":
            try:
                r.encoding = r.apparent_encoding or "utf-8"
            except Exception:
                r.encoding = "utf-8"
        text = r.text
        # 检测拦截
        block_signals = [
            "Access denied",
            "Cloudflare",
            "Error 1009",
            "Please enable cookies",
            "banned the country",
            "blocked your IP",
            "请启用 cookies",
        ]
        if any(sig in text for sig in block_signals) and "Attention Required" in text:
            return f"[被防火墙拦截: {url} 的服务器禁止了您的IP地区访问]"
        text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.DOTALL)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return (
            text
            if len(text) > 100
            else f"[页面内容过短或无内容: {text[:200]}]"
        )
    except Exception:
        return ""


def extract_page(url: str) -> str:
    """用 AnySearch extract API 抓取页面完整内容（含Reddit评论的用户名）"""
    skill_dir = Path.home() / ".workbuddy" / "skills" / "anysearch"
    args = [
        sys.executable, str(skill_dir / "scripts" / "anysearch_cli.py"),
        "extract", url,
    ]
    return _run_anysearch_cli(args, mode="extract", query=url, stype="")


def extract_user_ids(search_results: str) -> list[str]:
    """从搜索结果中提取发帖/评论用户 ID（Reddit/X 平台）"""
    ids = set()
    # Reddit: u/username (comments & mentions)
    ids.update(re.findall(r"u/(\w+)", search_results))
    # X/Twitter: @username
    ids.update(re.findall(r"@(\w+)", search_results))
    # Reddit 评论中的 author [- [username] text]
    ids.update(re.findall(r"- \[(\w+)\]", search_results))
    # "Posted by u/username" / "submitted by u/username" / "by u/username"
    ids.update(re.findall(r"[Pp]osted by u/(\w+)", search_results))
    ids.update(re.findall(r"[Ss]ubmitted by u/(\w+)", search_results))
    ids.update(re.findall(r"[Bb]y u/(\w+)", search_results))
    return sorted(ids)


# ── 搜索结果解析 ──

def _parse_comment_section(comments_text: str) -> list[dict]:
    """解析评论文本为 {author, text} 列表。

    评论格式: [u/author] comment text [u/author2] comment text2 ...
    兼容 [deleted] 等含方括号的用户名。

    Args:
        comments_text: 评论区原始文本。

    Returns:
        解析后的评论列表，每项为 {"author": str, "text": str}。
    """
    comments: list[dict] = []
    if not comments_text:
        return comments

    # 按 [u/ 标记拆分
    parts = comments_text.split("[u/")
    for part in parts[1:]:  # 跳过第一个 [u/ 之前的文本
        if not part:
            continue
        # 处理 [deleted] 等含方括号的用户名
        if part.startswith("["):
            # 用户名形如 [deleted] — 寻找闭合的 ]]
            close_idx = part.find("]]")
            if close_idx == -1:
                continue
            author = part[: close_idx + 1]  # 包含闭合 ] → [deleted]
            text = part[close_idx + 2 :].strip()
        else:
            # 普通用户名 — 寻找第一个 ]
            close_idx = part.find("]")
            if close_idx == -1:
                continue
            author = part[:close_idx]
            text = part[close_idx + 1 :].strip()

        if text:
            comments.append({"author": author, "text": text})

    return comments


def parse_search_results(text: str) -> list[dict]:
    """解析 AnySearch 返回的结果文本为结构化字典列表。

    每个字典包含: title, url, subreddit, author, score, comments_count,
    body, comments (list of {author, text})。

    - 按 URL 去重（保留首次出现，reddit_post + reddit_comment 可能重复）
    - 格式不全的条目自动跳过，不抛异常

    Args:
        text: :func:`anysearch` 返回的完整文本。

    Returns:
        解析后的结果列表。
    """
    if not text:
        return []

    # 统一换行符
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    results: list[dict] = []
    seen_urls: set[str] = set()

    # 按结果标题 (### N. title) 拆分为独立块
    blocks = re.split(r"\n(?=### \d+\.)", text)

    for block in blocks:
        block = block.strip()
        # 从标题行提取标题
        header_match = re.match(r"### \d+\.\s*(.*)", block)
        if not header_match:
            continue
        title = header_match.group(1).strip()
        if not title:
            continue

        # v2.9: 过滤评论格式块 (reddit_comment 结果的标题是 "Re: 原帖标题")
        # 评论不是帖子, 混入 posts 会污染召回 (诊断#2: subreddit 空/score 对不上)。
        # 评论由专门的评论路径处理 (挂到帖子/独立线索), 不在此解析为帖子。
        if title.startswith("Re:"):
            continue

        # 提取 URL
        url_match = re.search(r"-\s*\*\*URL\*\*:\s*(\S+)", block)
        if not url_match:
            continue
        url = url_match.group(1).strip()
        if not url:
            continue

        # 按 URL 去重
        if url in seen_urls:
            continue
        seen_urls.add(url)

        # 提取元数据: Subreddit, Author, Score, Comments
        meta_match = re.search(
            r"Subreddit:\s*(r/\S+)\s+Author:\s*(u/\S+)\s+Score:\s*(\d+)\s*\|\s*Comments:\s*(\d+)",
            block,
        )
        if meta_match:
            subreddit = meta_match.group(1)
            author_raw = meta_match.group(2)  # u/username 或 u/[deleted]
            author = author_raw[2:] if author_raw.startswith("u/") else author_raw
            score = int(meta_match.group(3))
            comments_count = int(meta_match.group(4))
            meta_end = meta_match.end()
        else:
            # v1.6 兼容 AnySearch 返回格式变化: 无 reddit 专属元数据时
            # 从 URL 提取 subreddit, 其余兜底 —— 不丢弃 reddit 结果 (否则全被跳过→0帖)。
            # 仅对 reddit.com 链接兜底; 非 reddit 结果 (gitbook/slite 等) 跳过。
            if "reddit.com" not in url:
                continue
            m_sub = re.search(r"reddit\.com/r/(\w+)", url)
            subreddit = f"r/{m_sub.group(1)}" if m_sub else ""
            author = ""
            score = 0
            comments_count = 0
            meta_end = 0

        # 提取正文和评论: 元数据之后的全部文本
        rest = block[meta_end:]

        # 按 ' --- Comments --- ' 分隔正文和评论
        parts = rest.split(" --- Comments --- ", 1)
        body = parts[0].strip()
        comments_text = parts[1].strip() if len(parts) > 1 else ""

        # 解析评论
        comments = _parse_comment_section(comments_text)

        results.append({
            "title": title,
            "url": url,
            "subreddit": subreddit,
            "author": author,
            "score": score,
            "comments_count": comments_count,
            "body": body,
            "comments": comments,
        })

    return results
