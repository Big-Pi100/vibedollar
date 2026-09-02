#!/usr/bin/env python3
"""casebase_url_fill — 案例库官网 url 补全（敲门砖重建前置——2026-09-02）。

背景: 485 案例 221 无 url（官网不可得 → 邮箱探测无输入 → 敲门砖走不通 →
14 cold 全退订）。补全 = 域名候选生成 + HTTP 验证（宁缺勿猜——验证通过
才回填——Truebase 错配教训——不猜域名不推断格式）。

流程:
  ① 无 url 案例 → 候选域名生成:
     - 名字含域名后缀（APITemplate.io → apitemplate.io）→ 直接候选
     - 单词名（ActiveCampaign → activecampaign.com/.io/.ai...）→ 变体候选
  ② HTTP 验证: 抓候选域名 → 200 + title/内容含产品名（品牌词）→ 通过
  ③ 回填: 验证通过的写回案例库 yaml（url 字段）
  ④ 未通过 → 标记待搜索（多词名/验证失败——排期——搜索/Reddit 源）

红线: 验证不通过不填（宁缺勿猜——错配 = 邮箱探测错 = 敲门砖发错）。

用法 (VPS — 本地网络对官网受限):
  python scripts/casebase_url_fill.py --limit 20    # 小批量验证
  python scripts/casebase_url_fill.py --all         # 全量 221（分批）
"""
import argparse
import pathlib
import re
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CASES = ROOT / "knowledge" / "cases"

SUFFIXES = (".com", ".io", ".ai", ".app", ".co", ".net", ".dev", ".xyz")


def _load_cases() -> list[dict]:
    import glob
    import yaml
    out = []
    for f in glob.glob(str(CASES / "*.yaml")):
        if f.endswith("index.yaml"):
            continue
        try:
            d = yaml.safe_load(open(f, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        out.append({"file": f, "name": str(d.get("name") or "").strip(),
                    "url": str(d.get("url") or "").strip(), "doc": d})
    return out


def _candidate_domains(name: str) -> list[str]:
    """产品名 → 候选官网域名（含后缀名直接候选 + 单词名变体）。"""
    n = name.strip()
    low = n.lower()
    # 名字本身含域名后缀（APITemplate.io → apitemplate.io）
    m = re.match(r"^([a-z0-9-]+)\.(com|io|ai|app|co|net|dev|xyz)$", low)
    if m:
        return [f"{m.group(1)}.{m.group(2)}"]
    # 单词名（ActiveCampaign → activecampaign.com 等变体）
    slug = re.sub(r"[^a-z0-9]+", "", low)
    if len(slug) >= 4:
        return [f"{slug}{s}" for s in SUFFIXES]
    return []


def _verify(url: str, name: str, timeout: int = 12) -> bool:
    """HTTP 验证: 200 + title/内容含品牌词（宁缺勿猜——验证才回填）。"""
    brand = re.sub(r"[^a-z0-9]", "", name.lower())
    if len(brand) < 4:
        return False
    try:
        req = urllib.request.Request(f"https://{url}", headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return False
            html = r.read(200000).decode("utf-8", errors="ignore")
        # title 或 内容含品牌词（规范化比较）
        title = re.sub(r"[^a-z0-9]", "", (re.search(
            r"<title[^>]*>(.*?)</title>", html, re.S) or [None, ""])[1] or "").lower()
        body = re.sub(r"[^a-z0-9]", "", html[:50000].lower())
        return brand in title or brand in body
    except Exception:  # noqa: BLE001
        return False


def main():
    ap = argparse.ArgumentParser(description="案例库官网 url 补全")
    ap.add_argument("--limit", type=int, default=20, help="本次处理 N 个（默认 20）")
    ap.add_argument("--all", action="store_true", help="全量 221（分批）")
    args = ap.parse_args()

    cases = [c for c in _load_cases() if not c["url"]]
    if args.all:
        batch = cases
    else:
        # 优先名字含域名后缀的（候选确定——验证即可）
        batch = [c for c in cases if re.search(
            r"\.(com|io|ai|app|co|net|dev|xyz)$", c["name"], re.I)] + \
            [c for c in cases if not re.search(
                r"\.(com|io|ai|app|co|net|dev|xyz)$", c["name"], re.I)]
        batch = batch[: args.limit]

    import yaml
    filled = 0
    for c in batch:
        cands = _candidate_domains(c["name"])
        ok_url = ""
        for d in cands:
            if _verify(d, c["name"]):
                ok_url = f"https://{d}"
                break
        if ok_url:
            # R-20 (2026-09-02 rereview): 回填 url 打来源标记 — HTTP 品牌词
            # 验证弱 (同名他司/目录站可能命中) — 下游 launcher/merge 可识别
            # 低置信来源做两源一致性校验 (官网 og:description vs 案例描述)
            c["doc"]["url"] = ok_url
            c["doc"]["url_source"] = "http_verify"  # 回填来源标记 (人工/原始无此键)
            yaml.safe_dump(c["doc"], open(c["file"], "w", encoding="utf-8"),
                           allow_unicode=True, sort_keys=False)
            filled += 1
            print(f"  ✅ {c['name'][:25]:<25} → {ok_url} (url_source=http_verify)")
        else:
            print(f"  ⏭ {c['name'][:25]:<25} 候选 {len(cands)} 均未验证通过")
        time.sleep(0.5)  # 限速
    print(f"\n回填 {filled}/{len(batch)}（宁缺勿猜——未验证不填）")


if __name__ == "__main__":
    main()
