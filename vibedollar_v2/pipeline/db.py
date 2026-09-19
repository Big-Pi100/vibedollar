"""V3 核心 DB 抽象 (2026-09-06 大清理: 移除 SQLite 双后端 — 仅 PG)。

历史: v1 起 SQLite 单库; 2026-08-24 P1 起双后端 (VIBEDOLLAR_DB_MODE 切换),
方言兼容桥把 SQLite 风格 SQL 转 PG — 方言差异多次事故 + 默认 sqlite 导致
cron 脚本 (如 sub_operator 退订) 静默连旧 sqlite 文件读空数据。
2026-09-06 大清理: 生产/营销/工具全部 PG — db_conn() 恒 PG (psycopg2 池),
保留最小 PG 规范化 (非"双模式"): ? → %s / 字面量 % 转义 /
INSERT OR IGNORE|REPLACE → ON CONFLICT DO NOTHING / AUTOINCREMENT→BIGSERIAL /
PRAGMA table_info|index_list → information_schema (迁移在建表路径仍需要) /
吞掉 journal_mode 与 FTS VIRTUAL TABLE (旧 SQLite 专属语句 — 不再执行)。

用法: from vibedollar_v2.pipeline.db import db_conn
环境变量: VIBEDOLLAR_PG_DSN (**必填** —— 2026-09-15 起**不再内置兜底**)
"""
import os

# ⚠️ 2026-09-15 安全修复: 原兜底常量里内嵌了**真实的「用户名:口令」对**（明文生产口令），
# 自 11de71f (P1 PG 迁移) 起就在 git 历史里, 且与线上 `.env` 那行**逐字节相同**
# (md5 b7c422794eab60185d73ece17382a0bb) → 口令轮换中作废, 这里**永不恢复真值**。
# 设计选择: 不 raise (import 期报错会让本地/工具链直接崩), 而是给**必然连不上**的占位符
# + 显式告警 —— 缺变量时错误信息直指根因, 不会静默连到别处。
# 注: 本注释**故意不写 DSN 形态样例** —— 写了会被后续加的"DSN 明文"扫描规则命中。
#
# 2026-09-15 (P1 后续修正 —— 补上一个我自己引入的回归):
#   去掉硬编码兜底后, 那些"**cron 最小 env**"或"**运维机 SSH 直调**"的进程
#   (如 ops/ops_check.py) 拿不到 VIBEDOLLAR_PG_DSN → 库段全空、巡检 JSON 变残;
#   更糟的是旧告警打在 **stdout**, 直接把 ops_check 的"单行 JSON"契约打碎。
#   正解**不是**把口令写回代码, 而是: 变量缺失时**读同一份权威真源**
#   /opt/vibedollar/.env —— 与 systemd 的 EnvironmentFile 是同一个来源,
#   既不含任何内嵌凭据, 又让调用方式无关紧要。
#   告警一律走 **stderr**(stdout 可能被当数据消费 —— ops_check 的单行 JSON 契约
#   就是被一句 stdout 告警打碎的)。
#   ⚠️ 已知局限: 这里只读**主** .env。若某服务的 DSN **只**存在于它自己的
#   EnvironmentFile(如 creem_payment/.env), 此处取不到 → 届时应改为
#   "先试该单元自己的 env 文件, 再回落主 .env"。当前两份 .env 的 DSN 同值(同 md5),
#   且各单元普遍加载主 .env, 所以暂不触发。
import sys as _sys

_PG_DSN = os.environ.get("VIBEDOLLAR_PG_DSN") or ""
if not _PG_DSN:
    try:
        with open("/opt/vibedollar/.env", encoding="utf-8") as _f:
            for _ln in _f:
                _ln = _ln.strip()
                if _ln.startswith("VIBEDOLLAR_PG_DSN="):
                    _PG_DSN = _ln.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    except Exception:  # noqa: BLE001 — 本地/工具链没有该文件是正常的
        pass
    if _PG_DSN:
        print("[db] 未由调用方提供 VIBEDOLLAR_PG_DSN —— 已读权威真源 "
              "/opt/vibedollar/.env（建议调用方显式加载 .env）",
              file=_sys.stderr, flush=True)
if not _PG_DSN:
    print("[db] ⚠️ 缺 VIBEDOLLAR_PG_DSN，且读不到 /opt/vibedollar/.env —— "
          "拒绝内置兜底(历史兜底明文含生产口令), 连接将失败",
          file=_sys.stderr, flush=True)
    # 形态故意不含 "user:pass@" —— 既是"必然连不上", 也不匹配后续的 DSN 明文扫描规则
    _PG_DSN = "postgresql://VIBEDOLLAR_PG_DSN_MISSING.invalid/vibedollar"


def url_hash(url: str) -> str:
    """C5 (2026-09-11 §2.4.2): URL 的 32 位 md5 —— **唯一键/关联键**用。

    必须与 PG 侧 `md5(url)` 完全一致 (同 UTF-8 文本 → 同 hex):
      · 迁移回填 `UPDATE ... SET url_hash = md5(url)`
      · 应用侧插入/查询统一走本函数 (此前 4 个模块各写一份, 现收敛到此处)
    `lead_pool` 唯一键 = (sub_id, url_hash), `delivered_log` 靠 url_hash 关联
    `lead_pool` (url 全文索引已废弃 —— 68 MB + 67 MB 冗余副本换成一个 ~6 MB 索引)。
    """
    import hashlib
    return hashlib.md5((url or "").encode("utf-8")).hexdigest()


def db_conn():
    """返回 PG 连接 (PgConn 兼容桥 — 恒 PG, 不再有 sqlite 分支)。"""
    return PgConn(_PG_DSN)


def is_pg() -> bool:
    return True


def placeholder(n: int = 1) -> str:
    """参数占位符 (PG: %s — 由 _pg_sql 归一, 调用方可用 ? 或 %s)。"""
    return "%s"


def commit(conn) -> None:
    conn.commit()


def dialect_sql(sql: str) -> str:
    """SQL 方言归一 (PG): INSERT OR IGNORE → ON CONFLICT DO NOTHING。"""
    sql = sql.replace("INSERT OR IGNORE INTO", "INSERT INTO")
    sql = sql.replace("INSERT OR REPLACE INTO", "INSERT INTO")
    # AUTOINCREMENT → SERIAL 已由建表模板处理 (此层兜底主键)
    return sql


# ============ PG 兼容桥 (2026-09-06: 仅 PG — sqlite 分支已移除) ============
# 目的: 既有模块 SQL 不用改 — execute(sql, args) 内部做 PG 归一:
#   ? → %s / INSERT OR IGNORE → ON CONFLICT DO NOTHING
#   / PRAGMA table_info → information_schema / 其他 PRAGMA 吞掉 / AUTOINCREMENT → BIGSERIAL

import re as _re

def _convert_sql(sql: str) -> str | None:
    """SQLite 风格 SQL → PG 归一 (仅 PG; 保留迁移需要的 PRAGMA 映射)。
    返回 None = 吞掉 (journal_mode / FTS VIRTUAL TABLE 等 SQLite 专属 — 不执行)。"""
    s = sql.strip()
    # PRAGMA 处理
    if s.upper().startswith("PRAGMA"):
        low = s.lower()
        if "table_info(" in low:
            m = _re.search(r"table_info\(\s*['\"]?(\w+)['\"]?\s*\)", s)
            if not m:
                return None
            tq = "'" + m.group(1) + "'"
            return ("SELECT 0 AS cid, column_name AS name, "
                    "CASE WHEN data_type LIKE 'bigint%' THEN 'INTEGER' "
                    "WHEN data_type LIKE 'integer%' THEN 'INTEGER' "
                    "WHEN data_type LIKE 'double%' THEN 'REAL' "
                    "WHEN data_type LIKE 'boolean%' THEN 'INTEGER' "
                    "ELSE data_type END AS type, "
                    "CASE WHEN is_nullable='NO' THEN 1 ELSE 0 END AS notnull, "
                    "COALESCE(column_default,'') AS dflt, "
                    "CASE WHEN column_name IN (SELECT kcu.column_name FROM information_schema.table_constraints tc "
                    "JOIN information_schema.key_column_usage kcu ON tc.constraint_name=kcu.constraint_name "
                    "WHERE tc.table_name=" + tq + " AND tc.constraint_type='PRIMARY KEY') THEN 1 ELSE 0 END AS pk "
                    "FROM information_schema.columns WHERE table_name=" + tq + " ORDER BY ordinal_position")
        if "index_list" in low:
            # 2026-08-25 修复: PRAGMA index_list 被吞 → 永远空 → 每次
            # 执行 DELETE+CREATE UNIQUE INDEX (并发竞争 aborted)。
            # → information_schema 兼容 (seq, name, unique, origin, partial)
            m = _re.search(r"index_list\(\s*['\"]?(\w+)['\"]?\s*\)", s)
            if m:
                tq = "'" + m.group(1) + "'"
                return ("SELECT row_number() OVER (ORDER BY i.relname) - 1 AS seq, "
                        "i.relname AS name, "
                        "CASE WHEN ix.indisunique THEN 1 ELSE 0 END AS \"unique\", "
                        "'c' AS origin, 0 AS partial "
                        "FROM pg_class i JOIN pg_index ix ON i.oid = ix.indexrelid "
                        "JOIN pg_class t ON t.oid = ix.indrelid "
                        "JOIN pg_namespace n ON n.oid = t.relnamespace "
                        "WHERE t.relname = " + tq + " AND n.nspname = 'public' "
                        "ORDER BY i.relname")
            return None
        if "journal_mode" in low or "index_info" in low:
            return None
        return None
    # CREATE VIRTUAL TABLE (SQLite FTS5) → 吞掉 (PG 用 tsvector, P4 帖驱动)
    if "VIRTUAL TABLE" in s.upper() or "USING FTS" in s.upper() or "fts5(" in s.lower():
        return None
    # INSERT OR IGNORE → ON CONFLICT DO NOTHING (2026-08-25 修复:
    # 之前只删 OR IGNORE 不加冲突处理 → PG 裸 INSERT UniqueViolation;
    # 34 处使用点 (mcp_server/optimizer/post_store/product_match 等) 全依赖)
    had_ignore = "INSERT OR IGNORE INTO" in s
    s = s.replace("INSERT OR IGNORE INTO", "INSERT INTO")
    if " OR IGNORE " in s:
        s = _re.sub(r"\s+OR\s+IGNORE\s+", " ", s)
    # INSERT OR REPLACE → ON CONFLICT DO NOTHING (近似: search_cache 缓存
    # 冲突保留旧值 — reddit_collector 1 处, 语义损失可接受)
    had_replace = "INSERT OR REPLACE INTO" in s
    s = s.replace("INSERT OR REPLACE INTO", "INSERT INTO")
    # AUTOINCREMENT → 主键自增 (任意列名: id/product_id/... INTEGER PRIMARY KEY AUTOINCREMENT)
    s = _re.sub(r"(\b\w+\b) INTEGER PRIMARY KEY AUTOINCREMENT",
                r"\1 BIGSERIAL PRIMARY KEY", s)
    # 参数占位 ? → %s; 字面量 % → %% (2026-08-25 C2 修复:
    # SQL 字符串内 % 如 NOT LIKE 'vibedollar%' 与 psycopg2 占位符冲突
    # → IndexError: tuple index out of range — 字面量 % 转义 %% (PG 还原为 %))
    out, in_str, i = [], False, 0
    while i < len(s):
        ch = s[i]
        if ch == "'" and (i == 0 or s[i-1] != "\\"):
            in_str = not in_str
            out.append(ch)
        elif ch == "?" and not in_str:
            out.append("%s")
        elif ch == "%" and in_str:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    sql = "".join(out)
    if had_ignore or had_replace:
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql


class _PgCursor:
    """psycopg2 cursor 包装 (sqlite3 Row 兼容)。"""
    def __init__(self, cur, pg_conn):
        self._cur = cur
        self._conn = pg_conn
        self.rowcount = 0
        self.lastrowid = 0
        self.description = None

    def _rows(self, rows):
        cols = [d[0] for d in (self._cur.description or [])]

        class _R:
            """R20 (2026-08-26): 保序元组实现 — 根治匿名表达式列名冲突。

            原 dict(zip(cols, row)) — PG 对匿名 COALESCE/SUM 列名重复
            (都叫 'coalesce'/'sum') → 键冲突合并丢列 → 解包 ValueError
            (optimizer 取词/备份/回滚全炸 14h). 新实现保列序 (整数
            索引/解包/迭代) + 列名映射 (row['col'] 取首个匹配 — 重名
            安全) + dict 兼容 (get/keys/values)。
            """
            def __init__(self, cols, vals):
                self._cols = list(cols)
                self._vals = list(vals)

            def __getitem__(self, k):
                if isinstance(k, str):
                    try:
                        return self._vals[self._cols.index(k)]
                    except ValueError:
                        return None
                return self._vals[k]

            def __iter__(self):
                # sqlite3.Row 兼容: 序列解包返回值 (for (a,b) in rows)
                return iter(self._vals)

            def __len__(self):
                return len(self._vals)

            def get(self, k, default=None):
                if isinstance(k, str) and k in self._cols:
                    return self[k]
                return default

            def keys(self):
                return list(self._cols)

            def values(self):
                return list(self._vals)

            def __contains__(self, k):
                return k in self._cols

            def __repr__(self):
                return str(dict(zip(self._cols, self._vals)))

        return [_R(cols, r) for r in rows]

    def fetchone(self):
        # 2026-08-25 C1 修复: UPDATE 等无结果集语句 — psycopg2 fetch 抛
        # ProgrammingError (description None) → 返回 None (sqlite3 语义)
        if self._cur.description is None:
            return None
        r = self._cur.fetchone()
        if r is None:
            return None
        return self._rows([r])[0]

    def fetchall(self):
        if self._cur.description is None:
            return []
        rows = self._cur.fetchall()
        return self._rows(rows)

    def close(self):
        self._cur.close()

    def __iter__(self):
        for r in self.fetchall():
            yield r


class _EmptyCursor:
    """PRAGMA 吞掉语句返回的空 cursor (fetchall=[], 迭代安全)。"""
    def __init__(self):
        self.rowcount = 0
        self.lastrowid = 0
        self.description = None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass

    def __iter__(self):
        return iter(())


_PG_POOL = None


def _get_pg_pool():
    """PG 连接池 (2026-08-25 M3 实施: ThreadedConnectionPool, db_conn 层复用)。

    23 文件只调 db_conn() — 池化零感知; 短事务 (execute→commit→close)
    归还安全; putconn 默认 reset 连接; 坏连接销毁 (close=True) 池自动补建。
    """
    global _PG_POOL
    if _PG_POOL is None:
        import psycopg2.pool
        # 2026-09-02 #601 P0-②: 扩容 20→40 (desc-fetch 泄漏缓冲) — 原
        # 20 池 + desc-fetch 泄漏 → PoolError (订阅并发)
        _PG_POOL = psycopg2.pool.ThreadedConnectionPool(1, 40, _PG_DSN)
    return _PG_POOL


# 2026-09-2x (P0 事故后加): 池使用率**可观测**。
# 事故: mcp_server 有 4 个工具借了池连接不还 (vibe_outreach_profile 每次 app 打开
# 工作台都被调) —— 40 池打满后**全服务**报 PoolError, 而此前这件事**完全不可见**:
# 没有任何日志/指标, 用户侧只看到"余额/订阅全是 –/–"。
_POOL_WARN_AT = 0.8
_POOL_WARN_LAST = [0.0]


def pool_usage() -> dict:
    """池快照 {used, idle, max} —— 供告警/排障 (psycopg2 内部 _used/_pool 私有字段)。"""
    try:
        pool = _get_pg_pool()
        used = sum(len(v) for v in (getattr(pool, "_used", {}) or {}).values())
        idle = len(getattr(pool, "_pool", []) or [])
        return {"used": used, "idle": idle, "max": getattr(pool, "maxconn", None)}
    except Exception:  # noqa: BLE001 — 观测失败绝不影响业务
        return {"used": None, "idle": None, "max": None}


def _warn_if_pool_hot() -> None:
    """≥80% 写一条 warning (最多每分钟一条) —— 泄漏/并发峰值要能在 journalctl 看见。"""
    try:
        import time as _t
        now = _t.time()
        if now - _POOL_WARN_LAST[0] < 60:
            return
        u = pool_usage()
        mx = u.get("max") or 0
        if mx and (u.get("used") or 0) >= mx * _POOL_WARN_AT:
            _POOL_WARN_LAST[0] = now
            print("[db] PG pool usage high: used=%s/%s idle=%s — 检查是否有未 close 的"
                  "连接 (借了不还 = 泄漏, 打满即全服务 PoolError)"
                  % (u.get("used"), mx, u.get("idle")), file=_sys.stderr, flush=True)
    except Exception:  # noqa: BLE001
        pass


class PgConn:
    """sqlite3.Connection 兼容 → psycopg2 (SQL 自动转换, 连接池复用)。"""
    def __init__(self, dsn):
        import psycopg2
        self._pg = psycopg2
        self._pool = _get_pg_pool()
        # 2026-09-02 #601 P0-②: getconn 阻塞 (psycopg2 ThreadedConnectionPool
        # 无 timeout 参数 — TypeError 实证) — 池已扩 40 + desc-fetch 泄漏已修
        # — 阻塞风险低 (原 getconn())
        self._conn = self._pool.getconn()  # 阻塞排队 (短事务释放快)
        self.row_factory = None
        self._closed = False
        self._broken = False
        _warn_if_pool_hot()   # 2026-09-2x: 池接近打满要留痕 (原来完全静默)

    def execute(self, sql, args=None):
        pg_sql = _convert_sql(sql)
        if pg_sql is None:
            return _EmptyCursor()
        cur = self._conn.cursor()
        try:
            if args:
                if isinstance(args, dict):
                    cur.execute(pg_sql, args)
                else:
                    cur.execute(pg_sql, tuple(args) if args is not None else None)
            else:
                cur.execute(pg_sql)
            self.lastrowid = cur.lastrowid if hasattr(cur, "lastrowid") else 0
            # R11 (2026-08-25): 转发 psycopg2 真实 rowcount — 原硬编码 0
            # → PG 下所有 rowcount 业务判断失效 (add_credit 幂等/扣费守卫/
            # remove_kw/报告 — 静默腐化). psycopg2 rowcount 与 SQLite 语义
            # 一致 (INSERT OR IGNORE 冲突→0 / ON CONFLICT DO NOTHING 冲突→0
            # / UPDATE 未匹配→0) — 转发即对齐
            pc = _PgCursor(cur, self._conn)
            pc.rowcount = cur.rowcount
            pc.lastrowid = self.lastrowid  # 双保险 (RETURNING 已覆盖主路径)
            return pc
        except Exception as e:
            cur.close()
            if isinstance(e, (self._pg.OperationalError, self._pg.InterfaceError)):
                self._broken = True  # 坏连接 → close 时销毁 (防污染池)
            raise

    def executemany(self, sql, seq_of_args):
        pg_sql = _convert_sql(sql)
        if pg_sql is None:
            return
        cur = self._conn.cursor()
        try:
            cur.executemany(pg_sql, [tuple(a) if a is not None else None for a in seq_of_args])
            cur.close()
        except Exception as e:
            cur.close()
            # 2026-08-25 D2 修复: 同 execute — 坏连接标 _broken 防污染池
            if isinstance(e, (self._pg.OperationalError, self._pg.InterfaceError)):
                self._broken = True
            raise

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        # 2026-08-25 M3: 归还池 (非真关闭 — 复用); 坏连接销毁 (池自动补建)
        if self._closed:
            return
        self._closed = True
        try:
            # 归还前清理事务: 中止事务 (InFailedSqlTransaction) 不 rollback
            # 会以 aborted 状态进池 → 下次使用连环报错 (实测 16 个残留)
            if self._conn is not None and not self._conn.closed:
                try:
                    self._conn.rollback()  # IDLE 无操作 / aborted 恢复 / 未提交回滚
                except Exception:
                    self._broken = True
            self._pool.putconn(self._conn, close=self._broken)
        except Exception:
            try:
                self._conn.close()
            except Exception:
                pass
        self._conn = None

    def cursor(self):
        return _PgCursor(self._conn.cursor(), self._conn)
