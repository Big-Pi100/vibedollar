"""LLM 调用 + prompt 管理"""

import inspect
import json
import os
import re
import sqlite3
import time
from pathlib import Path

import requests

from pipeline.config import Config

# ── LLM 用量统计 (2026-08-20 用户: tokens 消耗有统计吗 → 无 → 补) ──
# llm_usage 表: 每次 call_llm 记录 (ts/model/caller/tokens/ok/err_ms)
# 费用估算: deepseek-v4-flash 官方价 (2026-08-20 确认):
#   输入未命中: 空闲 1.5 / 高峰 3.0 ¥每M; 输出: 空闲 4.5 / 高峰 9.0 ¥每M
#   高峰 = 9:00-12:00 + 14:00-18:00 (7h/天), 空闲 17h → 加权:
LLM_PRICE_IN = 1.94   # (1.5×17 + 3.0×7) / 24, ¥ / 1M input tokens
LLM_PRICE_OUT = 5.81  # (4.5×17 + 9.0×7) / 24, ¥ / 1M output tokens


def _usage_db():
    """LLM 用量记录 DB。

    开源精简（vibelocal）：原来的 SaaS PG 分支依赖已移除的 `vibedollar_v2/`，
    这里改成**可选**导入 —— 没有该包就一律走本地 SQLite（`VIBELOCAL_HOME/llm_usage.db`，
    默认 `~/.vibelocal/llm_usage.db`），不再每次调用都撞一次 ImportError。
    原有 `VIBEDOLLAR_DB` 环境变量仍可显式指定 SQLite 文件位置。
    """
    import os as _os
    from pathlib import Path as _Path
    try:                                    # SaaS 层存在时保留原 PG 行为
        from vibedollar_v2.pipeline.db import is_pg, db_conn
    except ImportError:                     # 开源精简后一律本地 SQLite
        is_pg = None
        db_conn = None
    _TEMPLATE = """CREATE TABLE IF NOT EXISTS llm_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        model TEXT DEFAULT '',
        caller TEXT DEFAULT '',
        prompt_tokens INTEGER DEFAULT 0,
        completion_tokens INTEGER DEFAULT 0,
        cache_hit_tokens INTEGER DEFAULT 0,
        cache_miss_tokens INTEGER DEFAULT 0,
        ok INTEGER DEFAULT 1,
        err TEXT DEFAULT '',
        err_ms INTEGER DEFAULT 0)"""
    if is_pg is not None and is_pg():
        conn = db_conn()
        conn.execute(_TEMPLATE)
        # 2026-08-28: 缓存字段 (PG 已有表 ALTER 加列 — 巡检观察降本)
        try:
            conn.execute("ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS "
                         "cache_hit_tokens INTEGER DEFAULT 0")
            conn.execute("ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS "
                         "cache_miss_tokens INTEGER DEFAULT 0")
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        conn.commit()
        return conn
    db = _Path(_os.getenv("VIBEDOLLAR_DB", ""))
    if not db.is_absolute():
        # 开源精简：不再往仓库里写 data/mcp_store.db，落到用户数据目录
        home = _Path(_os.getenv("VIBELOCAL_HOME") or (_Path.home() / ".vibelocal"))
        db = home / "llm_usage.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(_TEMPLATE)
    conn.commit()
    return conn


def _record_usage(model: str, prompt_tokens: int, completion_tokens: int,
                  ok: bool = True, err: str = "", err_ms: int = 0,
                  caller: str | None = None,
                  cache_hit: int = 0, cache_miss: int = 0) -> None:
    """记录一次 LLM 调用 (失败也记, tokens=0)。统计失败不影响调用。

    2026-08-28: 加 cache_hit/cache_miss (巡检观察缓存降本)。
    """
    try:
        # 调用方识别: 显式 caller 优先 (2026-08-21 Review H3 —
        # 线程内 inspect.stack 失真, 调用方显式传), 否则 call_llm 上层函数名
        try:
            if not caller:
                caller = inspect.stack()[2].function
        except Exception:  # noqa: BLE001
            caller = caller or "?"
        c = _usage_db()
        try:
            c.execute(
                "INSERT INTO llm_usage (ts, model, caller, prompt_tokens, "
                "completion_tokens, cache_hit_tokens, cache_miss_tokens, "
                "ok, err, err_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (time.strftime("%Y-%m-%d %H:%M:%S"), model, caller[:40],
                 int(prompt_tokens or 0), int(completion_tokens or 0),
                 int(cache_hit or 0), int(cache_miss or 0),
                 int(ok), str(err)[:100], int(err_ms)))
            c.commit()
        finally:
            c.close()
    except Exception:  # noqa: BLE001 — 统计绝不阻断 LLM
        pass


def llm_usage_summary(hours: int = 24) -> dict:
    """按 caller 汇总 tokens + 费用估算。"""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - hours * 3600))
    c = _usage_db()
    try:
        rows = c.execute(
            "SELECT caller, COUNT(*), SUM(prompt_tokens), SUM(completion_tokens), "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END), SUM(err_ms) "
            "FROM llm_usage WHERE ts >= ? GROUP BY caller ORDER BY 3 DESC",
            (since,)).fetchall()
        total = c.execute(
            "SELECT COUNT(*), SUM(prompt_tokens), SUM(completion_tokens), "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) FROM llm_usage WHERE ts >= ?",
            (since,)).fetchone()
    finally:
        c.close()
    callers = []
    for caller, n, pt, ct, fail, ms in rows:
        pt = pt or 0
        ct = ct or 0
        cost = pt / 1e6 * LLM_PRICE_IN + ct / 1e6 * LLM_PRICE_OUT
        callers.append({"caller": caller, "calls": n, "prompt_tokens": pt,
                        "completion_tokens": ct, "fail": fail or 0,
                        "cost_yuan": round(cost, 3), "err_ms": ms or 0})
    tot = {"calls": total[0] or 0, "prompt_tokens": total[1] or 0,
           "completion_tokens": total[2] or 0, "fail": total[3] or 0,
           "cost_yuan": round((total[1] or 0) / 1e6 * LLM_PRICE_IN
                              + (total[2] or 0) / 1e6 * LLM_PRICE_OUT, 3)}
    return {"hours": hours, "total": tot, "by_caller": callers,
            "price": {"input_per_m": LLM_PRICE_IN, "output_per_m": LLM_PRICE_OUT}}


def load_prompt(name: str, config: Config) -> str:
    """读取 prompts/{name} 文件"""
    return (config.prompt_dir / name).read_text(encoding="utf-8")


def load_all_prompts(config: Config) -> dict:
    """加载所有 prompt 到字典"""
    return {
        "prior": load_prompt("prior.md", config),
        "failure_analysis": load_prompt("failure_analysis.md", config),
        "grill": {
            1: load_prompt("grill_1.md", config),
            2: load_prompt("grill_2.md", config),
            3: load_prompt("grill_3.md", config),
            4: load_prompt("grill_4.md", config),
            5: load_prompt("grill_5.md", config),
        },
        "grill_resolve": load_prompt("grill_resolve.md", config),
        "revise": load_prompt("revise.md", config),
        "hypotheses": load_prompt("hypotheses.md", config),
        "verify": load_prompt("verify.md", config),
        "update": load_prompt("update.md", config),
        "why_question": load_prompt("why_question.md", config),
        "why_evaluate": load_prompt("why_evaluate.md", config),
        "solution": load_prompt("solution.md", config),
        "benchmark": load_prompt("benchmark.md", config),
        "convergence": load_prompt("convergence.md", config),
        "h3_final": load_prompt("h3_final.md", config),
        "classify_posts": load_prompt("classify_posts.md", config),
        "keyword_expander": load_prompt("keyword_expander.md", config),
    }


def _extract_json(text: str):
    """从 LLM 输出文本里取出**第一个顶层 JSON 值** (对象或数组) — 纯函数, 可单测。

    2026-09-22 (P0 事故「素材评分全批默认 irrelevant」): 旧实现逐字符找第一对
    配平 `{}` → 对 `[{"id":1},{"id":2}]` 这种**对象数组**永远只返回第一个元素,
    真正的数组分支 (regex 方括号通配) 对含对象的数组**不可达**。批量调用方
    (case_sources/material/run.py 的素材评分) 拿到的是单个 dict, 又按
    `resp["scores"]` 取值 → 取到空列表 → 整批被默认成 irrelevant/score 0/空理由,
    持续数周 (278: 4055/4055, 289: 3306/3306)。

    新口径: 看第一个 `{` 与 `[` 谁先出现, 在**那一位**用 `raw_decode` 解析
    **完整**顶层值 (raw_decode 天然支持嵌套与尾部多余文本); 该位置解析失败再
    退回另一个括号 (正文里先出现 `[` 且不是 JSON 的场合)。
    单对象场景 (绝大多数调用方) 行为与旧实现完全一致。
    """
    s = re.sub(r"^```(?:json)?\s*\n?", "", (text or "").strip(),
               flags=re.MULTILINE)
    s = re.sub(r"\n?```\s*$", "", s, flags=re.MULTILINE)
    if not s:
        return None
    dec = json.JSONDecoder()
    cands = sorted(i for i in (s.find("{"), s.find("[")) if i >= 0)
    for i in cands:
        try:
            val, _end = dec.raw_decode(s, i)
        except ValueError:
            continue
        if val is not None:
            return val
    return None


def call_llm(prompt: str, context: str, config: Config, max_tokens: int = None,
             timeout: int = None) -> dict:
    """调用 DeepSeek API，返回 JSON 响应

    v2.9.3: timeout 参数覆盖 config.llm_timeout (关键路径可传短超时, 如关键词扩展 12s,
    避免 DeepSeek 慢时拖慢 vibe_reddit 查询 300s)。
    """
    mt = max_tokens or config.max_tokens
    tmo = timeout or config.llm_timeout
    # v2.9.3: 短超时(<30s)只试 1 次 — 关键路径(关键词扩展)快速降级, 不 3×12s=36s 拖慢
    attempts = 1 if tmo < 30 else 3
    for attempt in range(attempts):
        try:
            r = requests.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {config.deepseek_key}"},
                json={
                    "model": config.llm_model,
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": context[: config.input_chars]},
                    ],
                    "temperature": config.llm_temperature,
                    "max_tokens": mt,
                    # v4.4 (2026-08-18 容量测试发现): DeepSeek v4-flash 思考模式默认开启
                    # → 简单抽取任务也先输出 reasoning_content, content 可能为空 → JSON 解析失败
                    # 我们全是 抽取/分类/格式化 任务 → 关思考 (更快更便宜, 文档建议抽取分类时关闭)
                    "thinking": {"type": "disabled"},
                },
                timeout=tmo,
            )
            # C 修复 (2026-08-28): HTTP 错误识别 — 429/5xx 显式抛错触发
            # 重试 (当前 3 次/退避), 避免 JSON 解析含糊错误; 错误文本保留
            if r.status_code >= 400:
                _body = r.text[:160].replace("\n", " ")
                raise ConnectionError(
                    f"DeepSeek HTTP {r.status_code}: {_body}")
            data = r.json()
            # 用量统计 (2026-08-20): usage 来自 API 响应, 失败不影响调用
            _u = (data.get("usage") or {})
            _record_usage(config.llm_model, _u.get("prompt_tokens", 0),
                          _u.get("completion_tokens", 0))
            msg = data["choices"][0]["message"]
            text = msg.get("content") or msg.get("reasoning_content") or ""
            # 2026-09-22 (P0): 统一走 _extract_json —— 第一个顶层 JSON 值
            # (对象**或对象数组**)。旧的内联深度扫描把 `[{...},{...}]` 截成首元素。
            val = _extract_json(text)
            if val is not None:
                return val
            return {"raw": text[:200]}
        except Exception as e:
            if attempt < 2:
                time.sleep(5)
            else:
                _record_usage(config.llm_model, 0, 0, ok=False, err=str(e)[:100])
                return {"error": str(e)}


def detect_lang(text: str) -> str:
    """检测文本语言：en / zh"""
    cn = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    en = sum(1 for c in text if c.isalpha())
    total = cn + en
    if total == 0:
        return "en"
    return "zh" if (cn / total) > 0.2 else "en"
