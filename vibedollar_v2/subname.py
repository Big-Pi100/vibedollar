"""Subreddit 名归一化 (2026-09-10: 修复 lstrip("r/") 字符集剥离 BUG)。

旧写法 s.lstrip("r/") 的参数字符集语义会剥离**所有前导** 'r' '/' 字符,
导致小写 r 开头 sub 名被剥坏: reactivedogs -> eactivedogs。
正确语义: 仅去掉一个 "r/" 前缀 (用户常写 r/foo), 其余原样保留。
"""


def norm_sub(sub) -> str:
    s = str(sub or "").strip()
    s = s.lstrip("/")            # 容忍 "/r/foo" 这类输入
    if s[:2].lower() == "r/":
        s = s[2:]
    return s
