"""GEO Phase 1 测试 — geo_store.db（11 表）+ 静态站点生成器。

直接运行：python tests/test_geo_site.py
也可被 pytest 收集（test_* 函数）。
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.geo_site_generator import (
    SITE_DIR,
    generate_all,
    generate_case_page,
    slugify,
)
from pipeline.geo_store import init_db, list_pages, save_site_asset, upsert_page

EXPECTED_TABLES = {
    "geo_pages",
    "geo_page_versions",
    "geo_schemas",
    "geo_site_assets",
    "geo_prompts",
    "geo_metrics_snapshots",
    "geo_mentions",
    "geo_page_signals",
    "geo_feedback_actions",
    "geo_competitor_scans",
    "geo_entity_links",
}


def _tmp_db() -> Path:
    """返回一个全新的临时 db 路径（每次测试独立）。"""
    return Path(tempfile.mkdtemp(prefix="geo_test_")) / "geo_test.db"


def test_init_db_creates_all_tables():
    db_path = _tmp_db()
    init_db(db_path)
    conn = sqlite3.connect(str(db_path))
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    ).fetchall()
    conn.close()
    names = {row[0] for row in rows}
    missing = EXPECTED_TABLES - names
    assert not missing, f"missing tables: {sorted(missing)}"
    assert len(EXPECTED_TABLES) == 11, "expected exactly 11 geo tables"
    print(f"[PASS] init_db created all {len(EXPECTED_TABLES)} geo tables")


def test_upsert_and_list_pages():
    db_path = _tmp_db()
    init_db(db_path)
    pid1 = upsert_page(
        db_path,
        "case",
        "snag",
        "Snag",
        status="published",
        confidence=90.0,
        generated_by="template",
    )
    pid2 = upsert_page(
        db_path,
        "case",
        "snag",
        "Snag v2",
        status="published",
        confidence=95.0,
    )
    assert pid1 == pid2, "upsert should return the same row id for the same slug"

    all_pages = list_pages(db_path)
    assert len(all_pages) == 1, "upsert must not create duplicate rows"
    assert all_pages[0]["title"] == "Snag v2"
    assert all_pages[0]["version"] == 2, "version should increment on update"

    pub = list_pages(db_path, page_type="case", status="published")
    assert len(pub) == 1
    draft = list_pages(db_path, status="draft")
    assert len(draft) == 0
    print("[PASS] upsert_page / list_pages work (upsert, versioning, filters)")


def test_save_site_asset():
    db_path = _tmp_db()
    init_db(db_path)
    asset_id = save_site_asset(db_path, "llms.txt", "# vibedollar\n")
    assert asset_id is not None and asset_id > 0
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT asset_type, content FROM geo_site_assets WHERE id = ?", (asset_id,)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "llms.txt"
    assert "vibedollar" in row[1]
    print("[PASS] save_site_asset persists asset content")


def test_generate_all_creates_site():
    result = generate_all()
    assert result["site_dir"] == str(SITE_DIR)
    assert SITE_DIR.exists()
    for name in ("index.html", "llms.txt", "sitemap.xml", "robots.txt"):
        assert (SITE_DIR / name).exists(), f"missing {name}"
    cases_dir = SITE_DIR / "cases"
    assert cases_dir.is_dir(), "missing site/cases/"
    case_dirs = list(cases_dir.iterdir())
    assert len(case_dirs) > 0, "no case pages generated"
    print(f"[PASS] generate_all wrote {result['generated']} files -> {result['site_dir']}")


def test_index_has_organization_jsonld():
    html_text = (SITE_DIR / "index.html").read_text(encoding="utf-8")
    assert '"@type": "Organization"' in html_text
    assert '"@type": "WebSite"' in html_text
    assert "vibedollar.net" in html_text
    assert "Starter Story" in html_text
    print("[PASS] index.html contains Organization + WebSite JSON-LD + data source")


def test_llms_txt_nonempty():
    llms = (SITE_DIR / "llms.txt").read_text(encoding="utf-8")
    assert llms.strip(), "llms.txt must not be empty"
    assert llms.startswith("# vibedollar")
    assert "vibedollar" in llms
    assert "## Cases" in llms
    print("[PASS] llms.txt non-empty, starts with '# vibedollar', contains Cases section")


def test_slugify():
    assert slugify("Snag - Zero Dollar Items") == "snag-zero-dollar-items"
    assert slugify("  Photo AI  ") == "photo-ai"
    # 按 spec：只去除 a-z0-9 空白- 之外的字符，数字 39 保留
    assert slugify("Ben&#39;s Bites") == "ben39s-bites"
    assert slugify("!!!") == "unknown"
    print("[PASS] slugify handles names, whitespace, entities, empty input")


def _fake_case(**overrides) -> dict:
    """构造一个带 Phase 2 新增字段的假案例（供 generate_case_page 单测）。"""
    case = {
        "slug": "fakeprod",
        "id": "fakeprod",
        "name": "FakeProd",
        "tagline": "A fake product tagline",
        "description": "Real description for FakeProd product.",
        "url": "https://fakeprod.com",
        "platform": "web",
        "revenue_mrr": 10000,
        "category": "tool",
        "founder_name": "Ada Lovelace",
        "founder_background": "Mathematician and programmer",
        "build_time": "3 months",
        "tools": ["React"],
        "tech_stack_str": "React + Supabase",
        "acquisition": ["SEO"],
        "methodology": {
            "core_insight": "Execution speed beats ideas.",
            "pain_points": ["Too many features confuse users"],
            "product_insight": "Focus on one niche.",
            "key_quote": "We just shipped fast.",
        },
        "source_url": "https://www.starterstory.com/fakeprod",
        "story": {
            "paragraphs": ["Para one about the origin.", "Para two about growth."],
            "ai_generated": True,
            "grounded": True,
            "ngram_pass": True,
        },
        "enrichment": {
            "fields": {
                "business.paying_users": {"status": "ai_generated", "approximate": True},
                "description": {"status": "verified"},
            }
        },
        "paying_users": "~9000",
    }
    case.update(overrides)
    return case


def test_case_page_story_and_about_rendered():
    slug, html = generate_case_page(_fake_case())
    assert slug == "fakeprod"
    assert '<h2>Story' in html and "AI-generated" in html
    assert "Para one about the origin." in html
    assert "Para two about growth." in html
    assert '<h2>About</h2>' in html
    assert "Real description for FakeProd product." in html
    print("[PASS] case page renders Story + About + AI badge")


def test_case_page_paying_users_approx_badge():
    _, html = generate_case_page(_fake_case())
    assert "Paying users" in html
    assert "~9,000" in html
    assert 'class="badge approx"' in html
    assert "AI-generated" in html  # enrichment status ai_generated → 徽标
    print("[PASS] Key facts renders Paying users (~9,000 + approx. badge)")


def test_case_page_methodology_enhanced():
    _, html = generate_case_page(_fake_case())
    assert "Product insight" in html and "Focus on one niche." in html
    assert "Pain points" in html and "Too many features confuse users" in html
    assert "Original quote" in html and "We just shipped fast." in html
    print("[PASS] Methodology renders pain_points + product_insight + Original quote label")


def test_jsonld_real_description_and_citation():
    _, html = generate_case_page(_fake_case())
    assert '"description": "Real description for FakeProd product."' in html, \
        "JSON-LD description 应优先真实 description"
    assert '"citation"' in html
    assert '"isBasedOn"' in html
    assert "https://www.starterstory.com/fakeprod" in html
    print("[PASS] JSON-LD uses real description + citation/isBasedOn -> Starter Story")


def test_jsonld_description_fallback_tagline():
    # description 缺失 → JSON-LD 回退 tagline
    _, html = generate_case_page(_fake_case(description=""))
    assert '"description": "A fake product tagline"' in html
    print("[PASS] JSON-LD description 缺失时回退 tagline")


def test_missing_fields_graceful():
    # 全字段缺失 → 不崩、无 Story/About 区块、JSON-LD 仍生成
    minimal = {
        "slug": "minimal",
        "id": "minimal",
        "name": "Minimal",
        "tagline": "",
        "description": "",
        "url": "",
        "platform": "",
        "revenue_mrr": 0,
        "category": "",
        "founder_name": "",
        "founder_background": "",
        "build_time": "",
        "tools": [],
        "tech_stack_str": "",
        "acquisition": [],
        "methodology": {},
        "source_url": "",
        "story": {},
        "enrichment": {},
        "paying_users": 0,
    }
    slug, html = generate_case_page(minimal)
    assert slug == "minimal"
    assert "<h2>Story" not in html
    assert "<h2>About</h2>" not in html
    assert "Paying users" not in html
    assert '"@type": "Article"' in html
    assert '"citation"' in html
    print("[PASS] missing fields degrade gracefully (no Story/About/Paying users, JSON-LD intact)")


def test_compliance_footer_present():
    _, html = generate_case_page(_fake_case())
    assert "secondary analysis and creative rewrite" in html
    assert "not affiliated with or endorsed by" in html
    assert "Original interview" in html
    print("[PASS] compliance footer (二次创作声明 + 原文链接) present")


def main() -> int:
    tests = [
        func
        for name, func in sorted(globals().items())
        if name.startswith("test_") and callable(func)
    ]
    failed = 0
    for func in tests:
        try:
            func()
        except AssertionError as exc:
            failed += 1
            print(f"[FAIL] {func.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 测试 runner 兜底
            failed += 1
            print(f"[ERROR] {func.__name__}: {exc!r}")
    passed = len(tests) - failed
    print(f"\n{passed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
