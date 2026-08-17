#!/usr/bin/env python3
"""Prowlo 补充实测 — 评论质量 / Dataset 状态 / 语义搜索 / 频道发现。

用法: python tools/probe_prowlo2.py --key prowlo_xxx
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_prowlo import ProwloClient  # noqa: E402

KEY = sys.argv[1] if len(sys.argv) > 1 else ""
client = ProwloClient(KEY)
client.initialize()
time.sleep(1)


def show(label, res, n=4000):
    print(f"\n===== {label} =====", flush=True)
    text = client.extract_text(res)
    print(text[:n], flush=True)
    return text


# 1) Dataset 概览
show("get_dataset_summary", client.call("get_dataset_summary", {}), 2000)
time.sleep(2)

# 2) 评论质量: 用 invoice generator 返回的第一帖 (53 评论)
show("social_get_post (invoice generator 帖, comments)", client.call(
    "social_get_post", {"platform": "reddit", "id": "t3_1uytdej", "includeComments": True, "commentLimit": 5}), 4500)
time.sleep(2)

# 3) 语义搜索 (Dataset; watchers 刚建可能数据少)
show("search_dataset mode=semantic 'looking for crm'", client.call(
    "search_dataset", {"query": "looking for a CRM for my solo consulting", "mode": "semantic", "limit": 5}), 3000)
time.sleep(2)

# 4) 频道发现
show("social_find_channels 'saas'", client.call(
    "social_find_channels", {"platform": "reddit", "query": "saas"}), 2500)
time.sleep(2)

# 5) 用户画像
show("social_get_user", client.call(
    "social_get_user", {"platform": "reddit", "username": "More_War4787"}), 2000)
