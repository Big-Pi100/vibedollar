"""
QA Test: Search Result Parser & Storage Verification

Tests the new search result parsing and storage logic added by the engineer:
- parse_search_results() in pipeline/search.py
- _parse_comment_section() in pipeline/search.py
- _extract_reddit_id() in pipeline/posts.py
- import_parsed_posts() in pipeline/posts.py
- import_found_urls() refactored logic (code review)
- loop.py integration (code review)

Run: python tests/test_search_parser.py
"""

import sys
import os
import shutil
import tempfile
import inspect
from pathlib import Path

# Ensure project root is on sys.path so `pipeline` package is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


def make_temp_store():
    """Create a PostStore backed by a temp DB. Returns (store, tmpdir_path).

    Uses mkdtemp + manual cleanup (ignore_errors=True) to avoid Windows
    file-locking issues with TemporaryDirectory.
    """
    from pipeline.posts import PostStore
    tmpdir = tempfile.mkdtemp(prefix="qa_test_")
    store = PostStore(db_path=Path(tmpdir) / "test.db")
    return store, tmpdir


def cleanup_temp(tmpdir):
    """Best-effort cleanup of temp directory (Windows-safe)."""
    shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Test Results Tracker
# ---------------------------------------------------------------------------

results = []

def record(name, passed, detail=""):
    status = "PASS" if passed else "FAIL"
    line = f"  [{status}] {name}"
    if detail:
        line += f" -- {detail}"
    results.append((name, passed, detail))
    print(line)


# ===========================================================================
# Sample data (from real AnySearch output — provided in task spec)
# ===========================================================================

SAMPLE_TEXT = (
    "## Search Results (10 results, 5816ms)\n"
    "\n"
    "### 1. What are ways to mildly inconvenience or annoy my shitty roommate?\n"
    "- **URL**: https://www.reddit.com/r/AskReddit/comments/9dj2tf/"
    "what_are_ways_to_mildly_inconvenience_or_annoy_my/\n"
    "- Subreddit: r/AskReddit Author: u/[deleted] Score: 15 | Comments: 49 "
    "Getting into a passive aggressive arms race... --- Comments --- "
    "[u/sxz18] Getting into a passive aggressive arms race is definitely "
    "not the way to go. [u/[deleted]] I'm about to move out...\n"
    "\n"
    "### 2. Roommates of reddit, what are some mildly annoying things...\n"
    "- **URL**: https://www.reddit.com/r/AskReddit/comments/89r6m8/...\n"
    "- Subreddit: r/AskReddit Author: u/brophiish Score: 612 | Comments: 921 "
    "He'd never use the front door... --- Comments --- "
    "[u/delibertine] He'd never use the front door..."
)


# ===========================================================================
# TEST 1: parse_search_results — Real sample happy path
# ===========================================================================

def test_parse_real_sample():
    print("\n" + "=" * 60)
    print("TEST 1: parse_search_results — Real sample (happy path)")
    print("=" * 60)

    from pipeline.search import parse_search_results

    parsed = parse_search_results(SAMPLE_TEXT)

    # 1a: Correct number of results
    record("parses 2 results from sample", len(parsed) == 2,
           f"got {len(parsed)}")

    if len(parsed) < 2:
        record("skipping remaining sub-tests (need 2 results)", False)
        return

    r1 = parsed[0]
    r2 = parsed[1]

    # 1b: Result 1 — title
    expected_title = "What are ways to mildly inconvenience or annoy my shitty roommate?"
    record("R1 title correct", r1["title"] == expected_title,
           f"got '{r1['title'][:60]}'")

    # 1c: Result 1 — url
    expected_url = ("https://www.reddit.com/r/AskReddit/comments/9dj2tf/"
                    "what_are_ways_to_mildly_inconvenience_or_annoy_my/")
    record("R1 url correct", r1["url"] == expected_url,
           f"got '{r1['url'][:60]}'")

    # 1d: Result 1 — subreddit
    record("R1 subreddit correct", r1["subreddit"] == "r/AskReddit",
           f"got '{r1['subreddit']}'")

    # 1e: Result 1 — author [deleted]
    record("R1 author is [deleted]", r1["author"] == "[deleted]",
           f"got '{r1['author']}'")

    # 1f: Result 1 — score
    record("R1 score is 15", r1["score"] == 15,
           f"got {r1['score']}")

    # 1g: Result 1 — comments_count
    record("R1 comments_count is 49", r1["comments_count"] == 49,
           f"got {r1['comments_count']}")

    # 1h: Result 1 — body
    record("R1 body correct", r1["body"] == "Getting into a passive aggressive arms race...",
           f"got '{r1['body'][:60]}'")

    # 1i: Result 1 — comments (2 comments)
    record("R1 has 2 comments", len(r1["comments"]) == 2,
           f"got {len(r1['comments'])}")

    if len(r1["comments"]) >= 2:
        c1 = r1["comments"][0]
        c2 = r1["comments"][1]

        # 1j: Comment 1 — author
        record("R1 comment[0] author is sxz18", c1["author"] == "sxz18",
               f"got '{c1['author']}'")

        # 1k: Comment 1 — text
        expected_c1_text = ("Getting into a passive aggressive arms race "
                            "is definitely not the way to go.")
        record("R1 comment[0] text correct", c1["text"] == expected_c1_text,
               f"got '{c1['text'][:60]}'")

        # 1l: Comment 2 — author [deleted]
        record("R1 comment[1] author is [deleted]", c2["author"] == "[deleted]",
               f"got '{c2['author']}'")

        # 1m: Comment 2 — text
        record("R1 comment[1] text correct", c2["text"] == "I'm about to move out...",
               f"got '{c2['text'][:60]}'")

    # 1n: Result 2 — title
    expected_title2 = "Roommates of reddit, what are some mildly annoying things..."
    record("R2 title correct", r2["title"] == expected_title2,
           f"got '{r2['title'][:60]}'")

    # 1o: Result 2 — author
    record("R2 author is brophiish", r2["author"] == "brophiish",
           f"got '{r2['author']}'")

    # 1p: Result 2 — score
    record("R2 score is 612", r2["score"] == 612,
           f"got {r2['score']}")

    # 1q: Result 2 — comments_count
    record("R2 comments_count is 921", r2["comments_count"] == 921,
           f"got {r2['comments_count']}")

    # 1r: Result 2 — body
    record("R2 body correct", r2["body"] == "He'd never use the front door...",
           f"got '{r2['body'][:60]}'")

    # 1s: Result 2 — comments (1 comment)
    record("R2 has 1 comment", len(r2["comments"]) == 1,
           f"got {len(r2['comments'])}")

    if len(r2["comments"]) >= 1:
        rc = r2["comments"][0]
        record("R2 comment[0] author is delibertine", rc["author"] == "delibertine",
               f"got '{rc['author']}'")
        record("R2 comment[0] text correct", rc["text"] == "He'd never use the front door...",
               f"got '{rc['text'][:60]}'")


# ===========================================================================
# TEST 2: parse_search_results — [deleted] author edge case
# ===========================================================================

def test_deleted_author():
    print("\n" + "=" * 60)
    print("TEST 2: [deleted] author parsing")
    print("=" * 60)

    from pipeline.search import parse_search_results

    text = (
        "### 1. Deleted author post\n"
        "- **URL**: https://www.reddit.com/r/test/comments/abc123/deleted_author/\n"
        "- Subreddit: r/test Author: u/[deleted] Score: 0 | Comments: 1 "
        "Body text --- Comments --- [u/[deleted]] Comment from deleted user"
    )
    parsed = parse_search_results(text)
    record("parses 1 result", len(parsed) == 1, f"got {len(parsed)}")

    if parsed:
        record("author is [deleted] (not stripped incorrectly)",
               parsed[0]["author"] == "[deleted]",
               f"got '{parsed[0]['author']}'")
        comments = parsed[0]["comments"]
        record("1 comment parsed", len(comments) == 1, f"got {len(comments)}")
        if comments:
            record("comment author is [deleted]",
                   comments[0]["author"] == "[deleted]",
                   f"got '{comments[0]['author']}'")
            record("comment text correct",
                   comments[0]["text"] == "Comment from deleted user",
                   f"got '{comments[0]['text'][:50]}'")


# ===========================================================================
# TEST 3: parse_search_results — URL deduplication
# ===========================================================================

def test_url_dedup():
    print("\n" + "=" * 60)
    print("TEST 3: URL deduplication (duplicate URL → 1 result)")
    print("=" * 60)

    from pipeline.search import parse_search_results

    dup_url = "https://www.reddit.com/r/test/comments/duptest/duplicate_url_post/"
    text = (
        "### 1. First occurrence\n"
        f"- **URL**: {dup_url}\n"
        "- Subreddit: r/test Author: u/user1 Score: 10 | Comments: 5 "
        "Body one --- Comments --- [u/c1] Comment one\n"
        "\n"
        "### 2. Duplicate URL\n"
        f"- **URL**: {dup_url}\n"
        "- Subreddit: r/test Author: u/user2 Score: 20 | Comments: 10 "
        "Body two --- Comments --- [u/c2] Comment two"
    )
    parsed = parse_search_results(text)
    record("only 1 result (deduped)", len(parsed) == 1,
           f"got {len(parsed)}")
    if parsed:
        record("kept first occurrence (author user1)",
               parsed[0]["author"] == "user1",
               f"got '{parsed[0]['author']}'")
        record("kept first body", parsed[0]["body"] == "Body one",
               f"got '{parsed[0]['body']}'")


# ===========================================================================
# TEST 4: parse_search_results — Empty body boundary
# ===========================================================================

def test_empty_body():
    print("\n" + "=" * 60)
    print("TEST 4: Empty body (body='' when no text before Comments marker)")
    print("=" * 60)

    from pipeline.search import parse_search_results

    text = (
        "### 1. No body post\n"
        "- **URL**: https://www.reddit.com/r/test/comments/nobody123/no_body/\n"
        "- Subreddit: r/test Author: u/testuser Score: 3 | Comments: 2 "
        " --- Comments --- [u/c1] First comment [u/c2] Second comment"
    )
    parsed = parse_search_results(text)
    record("parses 1 result", len(parsed) == 1, f"got {len(parsed)}")
    if parsed:
        record("body is empty string", parsed[0]["body"] == "",
               f"got '{parsed[0]['body']}'")
        record("comments still parsed", len(parsed[0]["comments"]) == 2,
               f"got {len(parsed[0]['comments'])}")


# ===========================================================================
# TEST 5: parse_search_results — Malformed entries skipped
# ===========================================================================

def test_malformed_skipped():
    print("\n" + "=" * 60)
    print("TEST 5: Malformed entries skipped (no exception)")
    print("=" * 60)

    from pipeline.search import parse_search_results

    text = (
        "## Search Results (3 results)\n"
        "\n"
        "### 1. Valid post\n"
        "- **URL**: https://www.reddit.com/r/test/comments/valid1/valid_post/\n"
        "- Subreddit: r/test Author: u/valid Score: 5 | Comments: 1 "
        "Valid body --- Comments --- [u/c] Valid comment\n"
        "\n"
        "### 2. Missing URL\n"
        "- Subreddit: r/test Author: u/nourl Score: 5 | Comments: 1 "
        "No URL body\n"
        "\n"
        "### 3. Missing metadata\n"
        "- **URL**: https://www.reddit.com/r/test/comments/nometa/no_meta/\n"
        "Just some text without metadata format\n"
        "\n"
        "Random text block without ### header\n"
    )

    try:
        parsed = parse_search_results(text)
        record("no exception raised", True)
        # Entries 2 (no URL) and 3 (no metadata) are skipped.
        # The "Random text" block has no ### header → skipped.
        record("only 1 valid result (others skipped)", len(parsed) == 1,
               f"got {len(parsed)}")
        if parsed:
            record("valid result has correct title",
                   parsed[0]["title"] == "Valid post",
                   f"got '{parsed[0]['title']}'")
    except Exception as e:
        record("no exception raised", False,
               f"{type(e).__name__}: {e}")


# ===========================================================================
# TEST 6: parse_search_results — Empty / None input
# ===========================================================================

def test_empty_input():
    print("\n" + "=" * 60)
    print("TEST 6: Empty and None input")
    print("=" * 60)

    from pipeline.search import parse_search_results

    record("empty string returns []", parse_search_results("") == [])
    record("None returns []", parse_search_results(None) == [])
    record("whitespace-only returns []",
           parse_search_results("   \n  \t  ") == [])


# ===========================================================================
# TEST 7: _parse_comment_section — Direct unit tests
# ===========================================================================

def test_parse_comment_section():
    print("\n" + "=" * 60)
    print("TEST 7: _parse_comment_section — direct unit tests")
    print("=" * 60)

    from pipeline.search import _parse_comment_section

    # 7a: Empty string
    record("empty string returns []", _parse_comment_section("") == [])

    # 7b: None input
    record("None returns []", _parse_comment_section(None) == [])

    # 7c: Single normal comment
    result = _parse_comment_section("[u/alice] Hello world")
    record("single comment parsed", len(result) == 1, f"got {len(result)}")
    if result:
        record("author is alice", result[0]["author"] == "alice",
               f"got '{result[0]['author']}'")
        record("text is 'Hello world'", result[0]["text"] == "Hello world",
               f"got '{result[0]['text']}'")

    # 7d: Multiple comments
    result = _parse_comment_section("[u/a] First [u/b] Second [u/c] Third")
    record("3 comments parsed", len(result) == 3, f"got {len(result)}")
    if len(result) == 3:
        record("comment 0 author=a", result[0]["author"] == "a")
        record("comment 0 text=First", result[0]["text"] == "First")
        record("comment 1 author=b", result[1]["author"] == "b")
        record("comment 1 text=Second", result[1]["text"] == "Second")
        record("comment 2 author=c", result[2]["author"] == "c")
        record("comment 2 text=Third", result[2]["text"] == "Third")

    # 7e: [deleted] username
    result = _parse_comment_section("[u/[deleted]] Deleted user comment")
    record("[deleted] comment parsed", len(result) == 1, f"got {len(result)}")
    if result:
        record("[deleted] author correct", result[0]["author"] == "[deleted]",
               f"got '{result[0]['author']}'")
        record("[deleted] text correct",
               result[0]["text"] == "Deleted user comment",
               f"got '{result[0]['text']}'")

    # 7f: Comment with no text (skipped)
    result = _parse_comment_section("[u/emptyuser]")
    record("comment with no text skipped", len(result) == 0,
           f"got {len(result)}")

    # 7g: Mixed normal + [deleted]
    result = _parse_comment_section(
        "[u/normal] Normal text [u/[deleted]] Deleted text"
    )
    record("mixed comments: 2 parsed", len(result) == 2, f"got {len(result)}")
    if len(result) == 2:
        record("mixed comment 0 author=normal", result[0]["author"] == "normal")
        record("mixed comment 1 author=[deleted]",
               result[1]["author"] == "[deleted]")

    # 7h: Text containing u/ mention (without bracket) preserved
    result = _parse_comment_section("[u/user] Check out u/other's profile")
    record("u/ mention preserved in text", len(result) == 1, f"got {len(result)}")
    if result:
        record("mention text not split",
               "u/other" in result[0]["text"],
               f"got '{result[0]['text']}'")


# ===========================================================================
# TEST 8: _extract_reddit_id — URL extraction
# ===========================================================================

def test_extract_reddit_id():
    print("\n" + "=" * 60)
    print("TEST 8: _extract_reddit_id — URL extraction")
    print("=" * 60)

    store, tmpdir = make_temp_store()
    try:
        # 8a: Standard Reddit URL
        url1 = ("https://www.reddit.com/r/AskReddit/comments/9dj2tf/"
                "what_are_ways_to_mildly_inconvenience_or_annoy_my/")
        result = store._extract_reddit_id(url1)
        record("standard Reddit URL → 9dj2tf", result == "9dj2tf",
               f"got '{result}'")

        # 8b: Reddit URL with trailing query params
        url2 = ("https://www.reddit.com/r/test/comments/abc123/"
                "some_title/?utm_source=share")
        result = store._extract_reddit_id(url2)
        record("URL with query params → abc123", result == "abc123",
               f"got '{result}'")

        # 8c: old.reddit.com URL
        url3 = "https://old.reddit.com/r/programming/comments/xyz789/title/"
        result = store._extract_reddit_id(url3)
        record("old.reddit.com URL → xyz789", result == "xyz789",
               f"got '{result}'")

        # 8d: Non-Reddit URL → MD5 hash fallback
        url4 = "https://example.com/some/page"
        result = store._extract_reddit_id(url4)
        import hashlib
        expected_hash = hashlib.md5(url4.encode()).hexdigest()[:16]
        record("non-Reddit URL → MD5 hash fallback",
               result == expected_hash, f"got '{result}'")

        # 8e: Same non-Reddit URL → consistent hash
        result2 = store._extract_reddit_id(url4)
        record("non-Reddit URL hash is deterministic",
               result == result2, f"'{result}' == '{result2}'")

        # 8f: Empty string → MD5 of empty
        result = store._extract_reddit_id("")
        expected_empty = hashlib.md5(b"").hexdigest()[:16]
        record("empty string → MD5 of empty bytes",
               result == expected_empty, f"got '{result}'")

        # 8g: Reddit URL with short ID
        url5 = "https://www.reddit.com/r/todayilearned/comments/w7abc/til_something/"
        result = store._extract_reddit_id(url5)
        record("short Reddit ID → w7abc", result == "w7abc",
               f"got '{result}'")
    finally:
        cleanup_temp(tmpdir)


# ===========================================================================
# TEST 9: import_parsed_posts — Storage correctness
# ===========================================================================

def test_import_parsed_posts():
    print("\n" + "=" * 60)
    print("TEST 9: import_parsed_posts — storage correctness")
    print("=" * 60)

    from pipeline.posts import PostStore

    store, tmpdir = make_temp_store()
    try:
        # Prepare parsed posts (simulating parse_search_results output)
        parsed_posts = [
            {
                "title": "Test Post One",
                "url": "https://www.reddit.com/r/test/comments/id001/test_post_one/",
                "subreddit": "r/test",
                "author": "user1",
                "score": 42,
                "comments_count": 3,
                "body": "This is the body of post one.",
                "comments": [
                    {"author": "commenter_a", "text": "First comment"},
                    {"author": "commenter_b", "text": "Second comment"},
                    {"author": "[deleted]", "text": "Deleted user comment"},
                ],
            },
            {
                "title": "Test Post Two",
                "url": "https://www.reddit.com/r/test/comments/id002/test_post_two/",
                "subreddit": "r/test",
                "author": "user2",
                "score": 7,
                "comments_count": 0,
                "body": "Body of post two with no comments.",
                "comments": [],
            },
        ]

        # 9a: First import — 2 new posts
        count = store.import_parsed_posts(parsed_posts)
        record("first import returns 2", count == 2, f"got {count}")

        # 9b: Post 1 stored correctly
        post1 = store.get_post_by_source("id001")
        record("post1 exists in DB", bool(post1), "not found")
        if post1:
            record("post1 title correct", post1["title"] == "Test Post One",
                   f"got '{post1['title']}'")
            record("post1 body correct", post1["body"] == "This is the body of post one.",
                   f"got '{post1['body'][:50]}'")
            record("post1 author correct", post1["author"] == "user1",
                   f"got '{post1['author']}'")
            record("post1 score correct", post1["score"] == 42,
                   f"got {post1['score']}")
            record("post1 comments_count correct", post1["comments_count"] == 3,
                   f"got {post1['comments_count']}")
            record("post1 url correct",
                   post1["url"] == parsed_posts[0]["url"],
                   f"got '{post1['url'][:50]}'")

        # 9c: Post 1 comments stored correctly
        if post1:
            comments = store.get_comments(post1["id"])
            record("post1 has 3 comments", len(comments) == 3,
                   f"got {len(comments)}")
            if len(comments) == 3:
                record("comment 0 author=commenter_a",
                       comments[0]["author"] == "commenter_a",
                       f"got '{comments[0]['author']}'")
                record("comment 0 text=First comment",
                       comments[0]["text"] == "First comment",
                       f"got '{comments[0]['text']}'")
                record("comment 0 position=0",
                       comments[0]["position"] == 0,
                       f"got {comments[0]['position']}")
                record("comment 1 position=1",
                       comments[1]["position"] == 1,
                       f"got {comments[1]['position']}")
                record("comment 2 author=[deleted]",
                       comments[2]["author"] == "[deleted]",
                       f"got '{comments[2]['author']}'")

        # 9d: Post 2 stored correctly (no comments)
        post2 = store.get_post_by_source("id002")
        record("post2 exists in DB", bool(post2), "not found")
        if post2:
            record("post2 title correct", post2["title"] == "Test Post Two",
                   f"got '{post2['title']}'")
            comments2 = store.get_comments(post2["id"])
            record("post2 has 0 comments", len(comments2) == 0,
                   f"got {len(comments2)}")

        # 9e: Second import — dedup (returns 0, no duplicate comments)
        count2 = store.import_parsed_posts(parsed_posts)
        record("second import returns 0 (dedup)", count2 == 0,
               f"got {count2}")

        # 9f: No duplicate comments after re-import
        if post1:
            comments_after = store.get_comments(post1["id"])
            record("no duplicate comments after re-import",
                   len(comments_after) == 3,
                   f"got {len(comments_after)}")

        # 9g: Total post count unchanged
        stats = store.stats()
        record("total posts still 2 after re-import",
               stats["total"] == 2,
               f"got {stats['total']}")

        # 9h: Post with empty URL is skipped
        parsed_with_empty_url = [
            {"title": "No URL", "url": "", "body": "body", "comments": []},
            {
                "title": "With URL",
                "url": "https://www.reddit.com/r/test/comments/id003/with_url/",
                "subreddit": "r/test", "author": "u3", "score": 1,
                "comments_count": 0, "body": "body3", "comments": [],
            },
        ]
        count3 = store.import_parsed_posts(parsed_with_empty_url)
        record("empty-URL post skipped, only 1 imported",
               count3 == 1, f"got {count3}")
    finally:
        cleanup_temp(tmpdir)


# ===========================================================================
# TEST 10: import_found_urls — Refactored logic (code review)
# ===========================================================================

def test_import_found_urls_refactored():
    print("\n" + "=" * 60)
    print("TEST 10: import_found_urls — refactored logic (code review)")
    print("=" * 60)

    from pipeline.posts import PostStore
    import inspect

    source = inspect.getsource(PostStore.import_found_urls)

    # 10a: Uses _extract_reddit_id (not inline regex)
    record("calls self._extract_reddit_id()", "_extract_reddit_id" in source)

    # 10b: Still filters for reddit.com URLs
    record("filters 'reddit.com' in url", '"reddit.com"' in source and 'not in url' in source)

    # 10c: Still extracts title from URL slug
    record("extracts title from URL slug", "reddit\\.com/r/\\w+/comments/\\w+/([\\w-]+)" in source)

    # 10d: Still calls upsert_post
    record("calls self.upsert_post()", "self.upsert_post" in source)

    # 10e: Returns new_count
    record("returns new_count", "return new_count" in source)

    # 10f: No inline MD5/hash logic (delegated to _extract_reddit_id)
    record("no inline hashlib/md5 in import_found_urls", "hashlib" not in source and "md5" not in source)


# ===========================================================================
# TEST 11: loop.py — Integration (code review)
# ===========================================================================

def test_loop_integration():
    print("\n" + "=" * 60)
    print("TEST 11: loop.py — parse_search_results integration (code review)")
    print("=" * 60)

    from pipeline import loop
    import inspect

    source = inspect.getsource(loop)

    # 11a: parse_search_results is imported
    record("imports parse_search_results", "parse_search_results" in source)

    # 11b: parse_search_results is called in the loop
    record("calls parse_search_results(sr)", "parse_search_results(sr)" in source)

    # 11c: import_parsed_posts is called after parsing
    record("calls PostStore().import_parsed_posts(parsed)",
           "import_parsed_posts(parsed)" in source)

    # 11d: Import is conditional (only if parsed results exist)
    record("guards with 'if parsed:'", "if parsed:" in source)

    # 11e: Import result is checked (only prints if imported > 0)
    record("checks 'if imported:'", "if imported:" in source)


# ===========================================================================
# TEST 12: Round-trip — parse → import → verify in DB
# ===========================================================================

def test_round_trip():
    print("\n" + "=" * 60)
    print("TEST 12: Round-trip (parse sample → import → verify DB)")
    print("=" * 60)

    from pipeline.search import parse_search_results
    from pipeline.posts import PostStore

    store, tmpdir = make_temp_store()
    try:
        # Parse the real sample
        parsed = parse_search_results(SAMPLE_TEXT)
        record("sample parsed to 2 posts", len(parsed) == 2, f"got {len(parsed)}")

        # Import into DB
        imported = store.import_parsed_posts(parsed)
        record("2 posts imported", imported == 2, f"got {imported}")

        # Verify post 1 in DB has body and comments
        post1 = store.get_post_by_source("9dj2tf")
        record("post 9dj2tf in DB", bool(post1), "not found")
        if post1:
            record("post 9dj2tf has non-empty body",
                   post1["body"] != "", f"body='{post1['body'][:50]}'")
            record("post 9dj2tf body matches parsed",
                   post1["body"] == parsed[0]["body"],
                   f"db='{post1['body'][:40]}' vs parsed='{parsed[0]['body'][:40]}'")
            record("post 9dj2tf author is [deleted]",
                   post1["author"] == "[deleted]",
                   f"got '{post1['author']}'")
            comments = store.get_comments(post1["id"])
            record("post 9dj2tf has 2 comments in DB",
                   len(comments) == 2, f"got {len(comments)}")
            if len(comments) == 2:
                record("comment 0 author=sxz18 in DB",
                       comments[0]["author"] == "sxz18",
                       f"got '{comments[0]['author']}'")
                record("comment 1 author=[deleted] in DB",
                       comments[1]["author"] == "[deleted]",
                       f"got '{comments[1]['author']}'")

        # Verify post 2 in DB
        post2 = store.get_post_by_source("89r6m8")
        record("post 89r6m8 in DB", bool(post2), "not found")
        if post2:
            record("post 89r6m8 has non-empty body",
                   post2["body"] != "", f"body='{post2['body'][:50]}'")
            record("post 89r6m8 author=brophiish",
                   post2["author"] == "brophiish",
                   f"got '{post2['author']}'")
            comments2 = store.get_comments(post2["id"])
            record("post 89r6m8 has 1 comment in DB",
                   len(comments2) == 1, f"got {len(comments2)}")

        # Verify DB stats
        stats = store.stats()
        record("DB has 2 total posts", stats["total"] == 2, f"got {stats['total']}")
        record("DB has 3 total comments", stats["comments"] == 3,
               f"got {stats['comments']}")
    finally:
        cleanup_temp(tmpdir)


# ===========================================================================
# TEST 13: Windows line endings (CRLF) handling
# ===========================================================================

def test_crlf_handling():
    print("\n" + "=" * 60)
    print("TEST 13: CRLF line ending handling")
    print("=" * 60)

    from pipeline.search import parse_search_results

    # Same sample but with \r\n line endings
    crlf_text = SAMPLE_TEXT.replace("\n", "\r\n")
    parsed = parse_search_results(crlf_text)
    record("CRLF text parses to 2 results", len(parsed) == 2,
           f"got {len(parsed)}")
    if parsed:
        record("CRLF result 0 title correct",
               parsed[0]["title"] == "What are ways to mildly inconvenience or annoy my shitty roommate?",
               f"got '{parsed[0]['title'][:50]}'")
        record("CRLF result 0 has 2 comments",
               len(parsed[0]["comments"]) == 2,
               f"got {len(parsed[0]['comments'])}")


# ===========================================================================
# TEST 14: Multiple search result sets concatenated (reddit_post + reddit_comment)
# ===========================================================================

def test_concatenated_results():
    print("\n" + "=" * 60)
    print("TEST 14: Concatenated result sets (dedup across sets)")
    print("=" * 60)

    from pipeline.search import parse_search_results

    # Simulate reddit_post + reddit_comment concatenated output
    shared_url = "https://www.reddit.com/r/test/comments/share123/shared_post/"
    text = (
        "## Search Results (1 results)\n"
        "\n"
        "### 1. Shared post from post search\n"
        f"- **URL**: {shared_url}\n"
        "- Subreddit: r/test Author: u/author1 Score: 10 | Comments: 2 "
        "Body from post search --- Comments --- [u/c1] Comment one\n"
        "\n"
        "## Search Results (1 results)\n"
        "\n"
        "### 1. Same post from comment search\n"
        f"- **URL**: {shared_url}\n"
        "- Subreddit: r/test Author: u/author1 Score: 10 | Comments: 2 "
        "Body from comment search --- Comments --- [u/c2] Comment two"
    )
    parsed = parse_search_results(text)
    record("concatenated sets deduped to 1 result",
           len(parsed) == 1, f"got {len(parsed)}")
    if parsed:
        record("kept first occurrence body",
               parsed[0]["body"] == "Body from post search",
               f"got '{parsed[0]['body']}'")


# ===========================================================================
# Main
# ===========================================================================

def main():
    print("=" * 60)
    print("QA TEST: Search Result Parser & Storage Verification")
    print("=" * 60)

    test_parse_real_sample()
    test_deleted_author()
    test_url_dedup()
    test_empty_body()
    test_malformed_skipped()
    test_empty_input()
    test_parse_comment_section()
    test_extract_reddit_id()
    test_import_parsed_posts()
    test_import_found_urls_refactored()
    test_loop_integration()
    test_round_trip()
    test_crlf_handling()
    test_concatenated_results()

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    total = len(results)
    passed = sum(1 for _, p, _ in results if p)
    failed = total - passed
    print(f"  Total: {total} | Passed: {passed} | Failed: {failed}")

    if failed > 0:
        print("\n  Failed tests:")
        for name, p, detail in results:
            if not p:
                print(f"    - {name}: {detail}")

    is_pass = (failed == 0)
    print(f"\n  IS_PASS: {'YES' if is_pass else 'NO'}")
    return is_pass


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
