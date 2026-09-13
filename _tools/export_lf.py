#!/usr/bin/env python3
"""LF 导出 (部署纪律: 本机 CRLF → 机上 LF, 双边 md5 校验)。

用法: python _tools/export_lf.py <src...> <dst_dir>
以二进制读写 (绝不经 PowerShell 文本 cmdlet — UTF-8 会被 BOM/中文损坏)。
打印每个产物: 路径 | 字节数 | CRLF残留 | md5
"""
import hashlib
import os
import sys

srcs, dst_dir = sys.argv[1:-1], sys.argv[-1]
os.makedirs(dst_dir, exist_ok=True)
rc = 0
for s in srcs:
    data = open(s, "rb").read()
    out = data.replace(b"\r\n", b"\n")
    dst = os.path.join(dst_dir, os.path.basename(s))
    open(dst, "wb").write(out)
    md5 = hashlib.md5(out).hexdigest()
    crlf = out.count(b"\r\n")
    if crlf:
        rc = 1
    print("%-42s %7d B  CRLF=%d  md5=%s" % (dst, len(out), crlf, md5))
sys.exit(rc)
