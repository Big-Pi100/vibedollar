"""GEO 内容与追踪层数据库 — data/geo_store.db

Phase 1: 建库（11 张表 + 4 个索引）+ 最小读写函数。
表结构与 docs/vibedollar-geo-architecture.md §6 完全一致。

所有权规则（沿用现有架构约定）：
- geo_pages / geo_page_versions      : M9 写，M10/M11 读；内容页可迭代重写（version 留痕）
- geo_schemas / geo_site_assets      : M10 写，每次发布重建
- geo_prompts / geo_metrics_snapshots: M11 写
- geo_mentions / geo_feedback_actions: M11 写，append-only
- geo_page_signals                   : M11 写，upsert
- geo_competitor_scans               : M11 写，append-only
- geo_entity_links                   : M9 写，页面重生成时重建
"""
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "geo_store.db"

DDL = """
-- ============================================================
-- data/geo_store.db — GEO 内容与追踪层
-- ============================================================

-- 内容页主表（M9 写，M10 读）
CREATE TABLE geo_pages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    page_type       TEXT NOT NULL,
    slug            TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,
    status          TEXT DEFAULT 'draft',
    direct_answer   TEXT,
    content_md      TEXT,
    faqs_json       TEXT,
    tables_json     TEXT,
    entity_refs_json TEXT,
    source_yaml     TEXT,
    schema_hint     TEXT,
    confidence      REAL,
    generated_by    TEXT,
    version         INTEGER DEFAULT 1,
    created_at      REAL,
    updated_at      REAL,
    published_at    REAL
);

-- 页面版本历史（M9 每次重写新增一行，append-only）
CREATE TABLE geo_page_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    version     INTEGER NOT NULL,
    content_md  TEXT,
    changelog   TEXT,
    created_at  REAL
);

-- Schema 产物（M10 写）
CREATE TABLE geo_schemas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    schema_type TEXT,
    jsonld      TEXT,
    valid       INTEGER,
    created_at  REAL
);

-- 站点资产（M10 写）
CREATE TABLE geo_site_assets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_type   TEXT,
    content      TEXT,
    generated_at REAL
);

-- prompt 监控列表（M11 写，来源：geo-prompt-researcher / M2 / M1 / 追踪发现）
CREATE TABLE geo_prompts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt      TEXT UNIQUE NOT NULL,
    category    TEXT,
    source      TEXT,
    priority    TEXT DEFAULT 'grow',
    status      TEXT DEFAULT 'active',
    created_at  REAL
);

-- 追踪快照（M11 写，append-only；按 prompt×engine×date 唯一）
CREATE TABLE geo_metrics_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id       INTEGER REFERENCES geo_prompts(id),
    engine          TEXT,
    mentioned       INTEGER,
    citation_count  INTEGER DEFAULT 0,
    position        INTEGER,
    snapshot_date   TEXT NOT NULL,
    UNIQUE(prompt_id, engine, snapshot_date)
);

-- 提及/引用明细（M11 写，可回溯原文）
CREATE TABLE geo_mentions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id   INTEGER REFERENCES geo_prompts(id),
    engine      TEXT,
    snippet     TEXT,
    cited_url   TEXT,
    page_id     INTEGER REFERENCES geo_pages(id),
    captured_at REAL
);

-- 页面信号聚合（由快照聚合，M11 更新）
CREATE TABLE geo_page_signals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id             INTEGER UNIQUE REFERENCES geo_pages(id),
    citation_count      INTEGER DEFAULT 0,
    som_contribution    REAL,
    aigvr_contribution  REAL,
    last_snapshot_date  TEXT,
    updated_at          REAL
);

-- 反馈闭环动作（M11 写，M9 消费）
CREATE TABLE geo_feedback_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    action_type TEXT,
    reason      TEXT,
    source      TEXT,
    status      TEXT DEFAULT 'pending',
    executed_at REAL
);

-- 竞品扫描快照（M11 写）
CREATE TABLE geo_competitor_scans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    domain         TEXT,
    scan_date      TEXT,
    has_llms_txt   INTEGER,
    schema_types   TEXT,
    citation_signals TEXT,
    raw_report     TEXT,
    created_at     REAL
);

-- 实体-页面关联（M9 写，知识库 ↔ 页面 反向索引）
CREATE TABLE geo_entity_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    entity_type TEXT,
    entity_name TEXT,
    entity_file TEXT
);

CREATE INDEX idx_pages_type ON geo_pages(page_type);
CREATE INDEX idx_pages_status ON geo_pages(status);
CREATE INDEX idx_prompts_prompt ON geo_prompts(prompt);
CREATE INDEX idx_entity_page ON geo_entity_links(page_id);
"""

# upsert_page 允许通过 **kw 更新的列（元数据列由本模块内部维护）
_PAGE_UPDATE_COLUMNS = frozenset({
    "status",
    "direct_answer",
    "content_md",
    "faqs_json",
    "tables_json",
    "entity_refs_json",
    "source_yaml",
    "schema_hint",
    "confidence",
    "generated_by",
    "published_at",
})


def init_db(db_path: Path = DB_PATH) -> Path:
    """初始化 geo_store.db：创建父目录 + 执行全部 DDL。

    Args:
        db_path: 数据库文件路径（默认 data/geo_store.db）

    Returns:
        实际使用的 db_path（Path）
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _connect(db_path: Path) -> sqlite3.Connection:
    """打开连接并启用 Row 工厂（返回 dict 风格行）。"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def upsert_page(
    db_path: Path,
    page_type: str,
    slug: str,
    title: str,
    **kw,
) -> int:
    """插入或更新 geo_pages。

    以 slug 为唯一键：已存在则更新 page_type/title 及 **kw 中声明的
    可更新列，并把 version +1、更新 updated_at；不存在则插入（version=1）。

    Args:
        db_path: 数据库文件路径
        page_type: 页面类型（case/tool/channel/combo/...）
        slug: 稳定 URL 路径（唯一键）
        title: 页面标题
        **kw: 可更新列（status/direct_answer/content_md/faqs_json/tables_json/
              entity_refs_json/source_yaml/schema_hint/confidence/generated_by/
              published_at）

    Returns:
        该 slug 对应的 geo_pages.id
    """
    db_path = Path(db_path)
    now = time.time()
    conn = _connect(db_path)
    try:
        cur = conn.cursor()
        existing = cur.execute(
            "SELECT id FROM geo_pages WHERE slug = ?", (slug,)
        ).fetchone()
        if existing is not None:
            sets = ["page_type = ?", "title = ?", "updated_at = ?", "version = version + 1"]
            vals: list = [page_type, title, now]
            for key, value in kw.items():
                if key in _PAGE_UPDATE_COLUMNS:
                    sets.append(f"{key} = ?")
                    vals.append(value)
            cur.execute(
                f"UPDATE geo_pages SET {', '.join(sets)} WHERE slug = ?",
                vals + [slug],
            )
            page_id = existing["id"]
        else:
            cols = ["page_type", "slug", "title", "created_at", "updated_at"]
            vals = [page_type, slug, title, now, now]
            for key, value in kw.items():
                if key in _PAGE_UPDATE_COLUMNS:
                    cols.append(key)
                    vals.append(value)
            placeholders = ", ".join("?" * len(cols))
            cur.execute(
                f"INSERT INTO geo_pages ({', '.join(cols)}) VALUES ({placeholders})",
                vals,
            )
            page_id = int(cur.lastrowid)
        conn.commit()
        return page_id
    finally:
        conn.close()


def list_pages(
    db_path: Path,
    page_type: str | None = None,
    status: str | None = None,
) -> list[dict]:
    """查询 geo_pages。

    Args:
        db_path: 数据库文件路径
        page_type: 按页面类型过滤（None 表示不过滤）
        status: 按状态过滤（None 表示不过滤）

    Returns:
        dict 列表，每项一行（含所有列）
    """
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        where = []
        params: list = []
        if page_type is not None:
            where.append("page_type = ?")
            params.append(page_type)
        if status is not None:
            where.append("status = ?")
            params.append(status)
        sql = "SELECT * FROM geo_pages"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id"
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def save_site_asset(db_path: Path, asset_type: str, content: str) -> int:
    """保存 llms.txt / sitemap.xml / robots.txt 到 geo_site_assets。

    Args:
        db_path: 数据库文件路径
        asset_type: 资产类型（如 "llms.txt" / "sitemap.xml" / "robots.txt"）
        content: 资产内容

    Returns:
        新插入行的 id
    """
    db_path = Path(db_path)
    now = time.time()
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO geo_site_assets (asset_type, content, generated_at) VALUES (?, ?, ?)",
            (asset_type, content, now),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()
