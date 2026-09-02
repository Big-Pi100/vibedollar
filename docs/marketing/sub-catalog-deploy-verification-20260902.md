# sub 信号/复活机制 + sub_catalog 部署验证清单（2026-09-02 — commit 5a0fe76）

> **背景**: 针对两个问题——① sub 淘汰缺复活机制（产品信号误杀共享 sub）
> ② 扩池 sub 清单靠 LLM 盲猜。
> 修复: A1 product_match 恢复 record_sub 生产写入 / A3 sub_pull 信号口径
> 修正（供给侧判死 + retire 前复活检查）/ B sub_catalog 数据驱动扩池工具。
> **本地已验证**: 5 文件 py_compile 全过 + topic 过滤/入库逻辑实测。

## 〇、改动清单（5a0fe76 — 5 文件）

| 类别 | 文件 | 改动 |
|---|---|---|
| 主程序 | `vibedollar_v2/pipeline/product_match.py` | A1: 打分+交还两路径按 sub 聚合入池 → record_sub |
| 主程序 | `vibedollar_v2/pipeline/sub_pull.py` | A3: 移除信号 1 (产品信号判停拉) + _finalize_paused retire 前供给复活检查 |
| 表结构 | `scripts/marketing_db.py` | sub_catalog 表 (display_name unique/subscribers/created/topic_kw/score/fetched/posts_90d) |
| 新工具 | `scripts/sub_catalog.py` | 数据驱动扩池 (Arctic subreddits/search 枚举 + 关键词过滤 + 试拉验证) |
| 文档 | `docs/post-store-expansion-design-20260901.md` | 五.6 信号分层 + 数据驱动方案 |

---

## 一、部署步骤（依赖序）

### 步骤 1：同步代码

```bash
cd /opt/vibedollar && git pull origin main
# 确认到 VPS:
grep -c "per_sub_pooled" /opt/vibedollar/vibedollar_v2/pipeline/product_match.py    # ≥1
grep -c "复活" /opt/vibedollar/vibedollar_v2/pipeline/sub_pull.py                  # ≥1
ls -la /opt/vibedollar/scripts/sub_catalog.py                                       # 存在
```

### 步骤 2：主程序重启（A1/A3）⚠️ 需用户确认 unit

```bash
sudo systemctl restart <v3-backend/scheduler unit>   # 用户确认
# 重启后验证 sub_pull 新信号逻辑加载 (无导入错误):
venv/bin/python - <<'PY'
from vibedollar_v2.pipeline import sub_pull
import inspect
src = inspect.getsource(sub_pull._check_pause_signals)
print("信号 1 已移除:", "low_output" not in src)
src2 = inspect.getsource(sub_pull._finalize_paused)
print("复活检查在位:", "复活" in src2 or "revived" in src2)
PY
```

### 步骤 3：sub_catalog 表建表（营销 db）

```bash
cd /opt/vibedollar
venv/bin/python -c "import sys; sys.path.insert(0,'scripts'); import marketing_db; marketing_db.init_db(); print('tables ok')"
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
cols = [r[1] for r in c.execute("PRAGMA table_info(sub_catalog)").fetchall()]
print("sub_catalog cols:", cols)
c.close()
PY
```
**预期**：sub_catalog 表存在（10 列含 topic_kw/topic_score/posts_90d）。

### 步骤 4：A1 record_sub 生产写入验证

```bash
# 手动触发一轮 product_match (任一 active 订阅):
venv/bin/python - <<'PY'
import os, sys
sys.path.insert(0, "/opt/vibedollar")
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")
from vibedollar_v2.pipeline import product_match
# 取一个 active 订阅
from vibedollar_v2.pipeline.sub_pull import _conn
c = _conn()
sid = c.execute("SELECT id FROM product_subs WHERE status='active' AND product_id>0 LIMIT 1").fetchone()
c.close()
if sid:
    r = product_match.run_product_pipeline(sid[0])
    print("pipeline:", {k: r.get(k) for k in ('matched','pooled')})
    # 验证 sub_feedback 有更新:
    c = _conn()
    rows = c.execute("SELECT sub, query_count, hit_count, avg_score FROM sub_feedback ORDER BY query_count DESC LIMIT 5").fetchall()
    c.close()
    for x in rows: print("  sub_feedback:", x)
else:
    print("无 active 订阅可测 (等 cron 30min 自然触发)")
PY
```
**预期**：sub_feedback 有行且 query_count/hit_count 增长（A1 写入生效）。

### 步骤 5：sub_catalog 数据驱动枚举（首次扫目录）

```bash
# 先小范围验证 (5k-50k 区间 — 限流保护):
venv/bin/python scripts/sub_catalog.py --scan --min 5000 --max 50000 --dry-run 2>&1 | head -20
# 真实入库 (同区间):
venv/bin/python scripts/sub_catalog.py --scan --min 5000 --max 50000 2>&1 | tail -5
# 看结果:
venv/bin/python scripts/sub_catalog.py --top 15
```
**预期**：
- dry-run 显示营销相关 sub（saas/smallbusiness/startups/marketing 等命中）
- 真实入库后 `--top 15` 显示 topic_score 排序候选
- ⚠️ 注意：首次扫 5k-500k 全区间约几十页——**限流慢**（每页 sleep 1.2s + Arctic 免费）——分区间跑（如 5k-50k / 50k-500k）

### 步骤 6：sub_catalog 试拉验证（帖量密度实证）

```bash
# 对目录内 top 候选验证 90d 帖量 (防有名无实):
venv/bin/python scripts/sub_catalog.py --verify 2>&1 | head -20
# 看验证结果:
venv/bin/python scripts/sub_catalog.py --top 20
```
**预期**：posts_90d 有实测值（>0 = 有内容；-2 = 拉取失败）。

### 步骤 7：L2 扩层接线（人工/后续）

```bash
# 从验证过的候选选入 expand_post_store L2 (先看 90d 帖量达标 sub):
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
c.row_factory = sqlite3.Row
rows = c.execute("SELECT display_name, subscribers, topic_kw, posts_90d FROM sub_catalog WHERE fetched=1 AND posts_90d > 0 ORDER BY posts_90d DESC LIMIT 30").fetchall()
for r in rows: print(f"  r/{r['display_name']:<28} subs={r['subscribers']:<9} 90d={r['posts_90d']}")
c.close()
PY
# 达标 sub → 人工确认后加入 expand_post_store L2_SUBS (或独立 L2 清单文件)
```

---

## 二、验证矩阵

| 改动 | 验证命令 | 通过标准 |
|---|---|---|
| A1 record_sub | 步骤 4 pipeline + sub_feedback 查 | query_count/hit_count 增长 |
| A3 信号 1 移除 | 步骤 2 inspect 源码 | low_output 不在 _check_pause_signals |
| A3 复活检查 | 步骤 2 inspect 源码 | revived 分支在 _finalize_paused |
| sub_catalog 表 | 步骤 3 PRAGMA | 10 列 |
| B 枚举 | 步骤 5 --scan | 营销 sub 入库 + topic_score |
| B 验证 | 步骤 6 --verify | posts_90d 实测值 |
| L2 候选 | 步骤 7 查询 | 90d>0 候选清单 |

## 三、回滚

- **主程序**：A1/A3 改动独立——git revert 5a0fe76 的 product_match/sub_pull 两文件 + 重启
- **sub_catalog 表**：DROP TABLE（不影响既有逻辑——新工具专属）
- **sub_catalog.py**：删除即停（无 cron 依赖——纯手动工具）

## 四、风险与观察点

1. **主程序重启**：需用户确认 unit 名
2. **信号 1 移除的影响**：原"产出低 sub 停拉"不再触发——sub_pull 只按供给侧判停
   ——观察 paused/retired 是否显著减少（预期：共享 sub 不再被产品信号误杀——
   这是修正意图——需 1-2 天观察确认无异常膨胀）
3. **sub_catalog 扫描限流**：Arctic 免费无 uptime 保证——分区间跑 + 慢速——
   若 429 频繁可加大 sleep 或分日跑
4. **L2 选入是半自动**：工具产出候选——人工确认后加入 L2——不自动全选
   （宁缺勿猜——扩池也遵循）
5. **sub_feedback avg_score 语义**：A1 恢复写入后 avg 反映真实匹配率——
   但已移除其对 sub_pull 的影响——仅 decide_sub 观测用（不删 sub_pull_state）
