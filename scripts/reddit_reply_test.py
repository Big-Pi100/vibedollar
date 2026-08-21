#!/usr/bin/env python3
"""Reddit 发帖路径测试 (vibedollar 线索回复 skill 前置验证)。

用途: 验证 praw 能否用你的 script app 凭据完成
  发帖 / 回复评论 / 删除 — 为 vibedollar-reddit-reply skill 铺路。

用法:
  export REDDIT_CLIENT_ID=xxx
  export REDDIT_CLIENT_SECRET=xxx
  export REDDIT_USERNAME=xxx
  export REDDIT_PASSWORD=xxx
  python scripts/reddit_reply_test.py            # 全流程测试
  python scripts/reddit_reply_test.py --reply 1vs9ji8    # 只测回复指定帖
  python scripts/reddit_reply_test.py --reply-comment p4t5cz9  # 回复指定评论

安全: 测试会发真实内容到 Reddit — 默认发到 r/test (Reddit 官方测试 sub),
      测试后自动删除。绝不写入任何凭据到文件/仓库。
"""
import argparse
import os
import sys
import time

def _get_creds() -> dict:
    need = {
        "REDDIT_CLIENT_ID": "client_id (prefs/apps 里那串)",
        "REDDIT_CLIENT_SECRET": "client_secret",
        "REDDIT_USERNAME": "测试账号用户名",
        "REDDIT_PASSWORD": "测试账号密码",
    }
    missing = {k: v for k, v in need.items() if not os.getenv(k)}
    if missing:
        print("❌ 缺少环境变量:")
        for k, v in missing.items():
            print(f"   {k} = {v}")
        sys.exit(1)
    return {k.lower(): os.getenv(k) for k in need}


def connect(creds: dict):
    import praw
    return praw.Reddit(
        client_id=creds["client_id"],
        client_secret=creds["client_secret"],
        user_agent=f"vibedollar-reply-test/1.0 by {creds['username']}",
        username=creds["username"],
        password=creds["password"],
    )


def test_identity(reddit) -> None:
    """验证凭据可用。"""
    me = reddit.user.me()
    print(f"✅ 身份验证通过: u/{me.name} (karma={me.link_karma}/{me.comment_karma})")


def test_submit_and_delete(reddit) -> None:
    """发一帖到 r/test → 取回 id → 删除。"""
    sub = reddit.subreddit("test")
    title = f"[vibedollar path test] {int(time.time())}"
    body = "This is an automated path test by vibedollar development. Will be deleted."
    submission = sub.submit(title=title, selftext=body)
    print(f"✅ 发帖成功: id={submission.id} url={submission.permalink}")
    time.sleep(3)
    submission.delete()
    print("✅ 帖子已删除")


def test_reply_post(reddit, post_id: str) -> None:
    """回复指定帖子 (vibedollar 帖子级线索场景)。"""
    submission = reddit.submission(id=post_id)
    print(f"📄 帖子: {submission.title[:60]}")
    reply = submission.reply(
        "[vibedollar path test] 测试回复 — 自动化路径验证, 稍后删除。")
    print(f"✅ 帖子回复成功: id={reply.id}")
    time.sleep(3)
    reply.delete()
    print("✅ 回复已删除")


def test_reply_comment(reddit, comment_id: str) -> None:
    """回复指定评论 (vibedollar 评论级线索场景)。"""
    comment = reddit.comment(id=comment_id)
    try:
        text = comment.body[:60]
    except Exception:  # 评论可能被删/不可见
        text = "(评论内容不可见)"
    print(f"💬 评论: {text}")
    reply = comment.reply(
        "[vibedollar path test] 测试回复 — 自动化路径验证, 稍后删除。")
    print(f"✅ 评论回复成功: id={reply.id}")
    time.sleep(3)
    reply.delete()
    print("✅ 回复已删除")


def main() -> None:
    parser = argparse.ArgumentParser(description="Reddit 发帖路径测试")
    parser.add_argument("--reply", help="回复指定帖子 post_id")
    parser.add_argument("--reply-comment", help="回复指定评论 comment_id")
    parser.add_argument("--skip-submit", action="store_true", help="跳过发帖测试")
    args = parser.parse_args()

    creds = _get_creds()
    reddit = connect(creds)
    test_identity(reddit)

    if args.reply:
        test_reply_post(reddit, args.reply)
    elif args.reply_comment:
        test_reply_comment(reddit, args.reply_comment)
    else:
        if not args.skip_submit:
            test_submit_and_delete(reddit)
        # 用 vibedollar 一条真实评论线索验证 (可跳过)
        print("\n提示: 可加 --reply <post_id> / --reply-comment <comment_id> 测试")
        print("      例: 评论线索回复 python scripts/reddit_reply_test.py "
              "--reply-comment p4t5cz9")

    print("\n✅ 测试完成 — 所有测试内容已删除")


if __name__ == "__main__":
    main()
