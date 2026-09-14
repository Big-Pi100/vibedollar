"""验 Arctic subreddits/search 的政策字段: 原始值与类型 (防 bool("false") 这类误判)。

用法: PYTHONPATH=/opt/vibedollar /opt/vibedollar/venv/bin/python _tools/verify_policy_fields.py
"""
import sys

sys.path.insert(0, "/opt/vibedollar")
from vibedollar_v2.pipeline.providers import arctic_shift_provider as _asp  # noqa: E402

KEYS = ("restrict_posting", "restrict_commenting", "link_flair_enabled",
        "can_assign_link_flair", "wiki_enabled", "over18", "quarantine",
        "submission_type", "subreddit_type")

for sub in ("SaaS", "buildinpublic", "ClaudeAI", "AskReddit", "nosleep"):
    url = f"{_asp.ENDPOINT}/subreddits/search?subreddit={sub}&limit=1"
    d = _asp._get(url, timeout=20, retries=1)
    rows = list((d or {}).get("data") or [])
    if not rows:
        print(f"{sub}: (no data)")
        continue
    r = rows[0]
    print(f"--- {sub} -> display_name={r.get('display_name')} ---")
    for k in KEYS:
        v = r.get(k, "<missing>")
        print(f"    {k:24s} {v!r}   ({type(v).__name__})")
    st = r.get("submit_text") or ""
    print(f"    submit_text len={len(st)}  public_description len={len(r.get('public_description') or '')}")
    print(f"    submit_text[:120]={st[:120]!r}")
