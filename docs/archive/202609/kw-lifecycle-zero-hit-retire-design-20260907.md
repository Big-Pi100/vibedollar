# 词表优化闭环修复方案：零命中快速淘汰 + 观测真实化（2026-09-07 定稿）

> 触发：用户观察"词经全库 FTS-评分后表现已很明显，零命中词应马上淘汰重新生成；
> 现状零命中词长期保留、更新频率低、效率差"。
> 定稿裁决：qc≥1 淘汰（不用 deep 豁免）、M3 本轮一起做、方案补全执行细节。

---

## 1. 问题根因（代码实证）

### 1.1 实况数据

| 订阅 | active 词 | 有数据 (q>0) | 零命中 (q=0, obs='') | 说明 |
|---|---|---|---|---|
| 355 (pid 216) | 23 | 5 (entity: q=5, hit 20-38) | 18 (tail 10 + competitor 6 + comment 2) | 僵尸词占 78% |
| 345 (pid 206) | 17 | **0** | 17 (comment 7 + competitor 4 + tail 6) | 100% 僵尸；13 个 entity 在 monitor 沉淀 |

345 word_queue 关联 30 词**全 pending 从未搜过**。355 同 23 词 pending。

### 1.2 三层断点

**断点 1｜pipeline 只取 entity 词 + comment 词是孤儿（双缺陷）**
`run_product_pipeline`（product_match.py:278）取词 `kw_type="entity"` →
tail/competitor/comment 词不进 match_posts（帖子 FTS）→ 无观测。
且 `_match_comments`（product_match.py:427/452）也用同一份 kws（entity 词）
搜评论 → **comment 词从未进任何通道**（345 的 7 comment 全 q=0 实证）。

**断点 2｜decide_kw 无法淘汰零命中词（观测要求死锁）**
`decide_kw`（feedback.py:190）retire 需 `avg<=1.0 且 hc<=1` **且 qc>=3 且近期有观测**。
A'' 后 avg_score=降权分（0=中性）→ 零命中词恒满足 avg<=1/hc<=1，但 qc=0 永不达 3 →
**永不决策、永不淘汰**。`get_product_kws ORDER BY avg_score DESC` → 零命中词 avg=0
排最前占满 30 词额度。

**断点 3｜词搜路径与 product_keywords 表现列脱钩**
`run_word_searches`（v3_scheduler.py:524）只写 word_queue.last_searched_date，
不回写 product_keywords → comment/competitor/tail 词即使被词搜供给过，表现列仍冻结。

### 1.3 裁决：qc≥1（不用时间窗 / 不用 deep 豁免）
FTS 匹配打 post_store 90 天存量（~54 万帖）——真实相关词首轮即命中；
0 命中 = 该表达在 90 天 Reddit 语料中不存在 = 确定性结论。增量新帖对存量
稀释可忽略；即使 sub 从 7 天扩到 90 天（deep 扩容），词若真相关也会由
orchestrate 后续扩词重新生成——无需豁免，直接 qc≥1 淘汰。

---

## 2. 目标行为（词生命周期）

```
词加入 (orchestrate/manual, active)
  → pipeline 匹配 (按类型分通道: 帖词→post_store FTS, comment 词→comment_store FTS)
  → 首轮 0 命中 → retire (zero_hit q=1) + kw_backup 留档     ← 新: 马上淘汰
  → 有命中 (hit>0) → raw 入池 → 用户引擎评分
      → irrelevant 反馈 → avg_score 降权 → 深负 (≤-6) → auto_retire (F2 已有)
  → 持续产出 (hc↑ + n_pooled>0) → monitor 沉淀 (decide_kw 已有)
→ 词位释放 → orchestrate 健康缺口检测 (gap) → 自动扩词补新词  ← 已有链路, 现在才有词位
```

---

## 3. 改动模块（执行细节）

### M1：全类型分通道取词（修断点 1）

**文件**：`vibedollar_v2/pipeline/product_match.py`

**改动点 1a — run_product_pipeline 取词分两组**（约 278 行，现 `kws = word_pool.get_product_kws(pid, limit=30, kw_type="entity")`）：
```python
# 帖词 (post_store FTS): entity/tail/competitor — monitor 词也参与 (R-5)
kws = word_pool.get_product_kws(pid, limit=30, kw_type="post")   # 新增 kw_type='post' 过滤
if not kws:
    kws = word_pool.get_product_kws(pid, limit=30, kw_type=None)  # 兜底全量
# 评论词 (comment_store FTS): comment 类型单独取 — _match_comments 词源
comment_kws = word_pool.get_product_kws(pid, limit=15, kw_type="comment")
```

**改动点 1b — match_posts 词类型映射放宽**（约 183 行，phrase 优先层现只认 entity/comment）：
entity/tail/competitor 均按现逻辑走（entity phrase 优先已有）；tail/competitor
保持现状 loose（无 phrase 层）即可，**不额外改**——关键是让它们进入匹配。

**改动点 1c — _match_comments 词源修正**（约 427 行 `_match_comments(pid, kws, ...)` →
`_match_comments(pid, comment_kws, ...)`）：评论通道只跑 comment 词（其 fts_match_comments
按 comment_store.tsv 搜——comment 词如 "gummysearch too expensive" 是评论抱怨表达）。

**word_pool.py get_product_kws 增加 kw_type='post' 语义**（约 180 行）：
`'post' → IN ('entity','tail','competitor')`；`'comment' → 'comment'`（已有按类型过滤逻辑扩展）。

### M2：零命中快速淘汰 retire_zero_hit()（新函数，修断点 2）

**文件**：`vibedollar_v2/pipeline/word_optimizer.py`（新增函数，仿 retire_sick_words 结构）

```python
ZERO_HIT_MIN_Q = 1  # 首轮 FTS 0 命中即淘汰 (存量语义 — 定稿)

def retire_zero_hit() -> dict:
    """F3 零命中自动退役 (2026-09-07 定稿): active auto 词 qc>=1 且 hit=0 且
    n_pooled=0 → retire + kw_backup 留档 (archived, 可复活)。纯 SQL 零 LLM。
    pipeline 轮后调用 — 首轮 0 命中即退, 不等每日。"""
    c = _conn()
    try:
        _ensure_opt_tables(c)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        rows = c.execute(
            "SELECT pk.product_id, pk.kw, pk.query_count, COALESCE(pk.hit_count,0), "
            "COALESCE(pk.n_pooled,0), COALESCE(ps.product,''), COALESCE(ps.api_key,''), "
            "COALESCE(ak.tier,''), COALESCE(pk.kw_type,'entity') "
            "FROM product_keywords pk "
            "LEFT JOIN product_subs ps ON ps.product_id = pk.product_id AND ps.status='active' "
            "LEFT JOIN api_keys ak ON ak.api_key = ps.api_key "
            "WHERE pk.status='active' AND COALESCE(pk.source,'auto') != 'manual' "
            "AND pk.query_count >= ? AND COALESCE(pk.hit_count,0) = 0 "
            "AND COALESCE(pk.n_pooled,0) = 0 "
            "ORDER BY pk.query_count DESC", (ZERO_HIT_MIN_Q,)).fetchall()
        retired, seen = [], set()
        for pid, kw, qc, hc, np_, product, api_key, tier, kt in rows:
            if not pid or (pid, kw) in seen:
                continue
            seen.add((pid, kw))
            # 留档 (archived — 不进 rollback_pending pending 队列; add_kw 同词复活)
            c.execute(
                "INSERT INTO kw_backup (kw, avg_score, n_candidates, n_pooled, "
                "hit_rate, replaced_by, product, replaced_at, status) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (kw, 0, hc, np_, 0.0, "zero-hit", product, now, "archived"))
            c.execute(
                "UPDATE product_keywords SET status='retire', removed_at=? "
                "WHERE product_id=? AND kw=? AND status='active'",
                (now, pid, kw))
            _record_opt_event(c, api_key, tier, product, pid, "auto_retire",
                              f"zero_hit q={qc} type={kt}", 0, 0, 1)
            retired.append({"kw": kw, "product_id": pid, "qc": qc})
        c.commit()
        return {"retired": len(retired), "detail": retired[:20]}
    finally:
        c.close()
```

**触发点**：`vibedollar_v2/v3_scheduler.py`
- scheduler_loop pipeline 段 run_pipelines 成功后（约 734 行 except 后、守卫前）：
  ```python
  try:
      from vibedollar_v2.pipeline import word_optimizer as _wo
      zr = _wo.retire_zero_hit()
      if zr.get("retired"):
          print(f"[v3-scheduler] zero_hit 退役 {zr['retired']} 词")
  except Exception as _ze:  # noqa: BLE001
      pass
  ```
- fresh_kw 段（run_fresh_kw_subs 后，约 689 行）同样调用一次（新词首拉后即判）。

### M3：词搜回写 last_observed（修断点 3，本轮做）

**文件**：`vibedollar_v2/v3_scheduler.py` run_word_searches 内（约 594 行
`word_pool.mark_searched(kw)` 之后）：

```python
# F3 回写: 词搜执行 = 该词外部供给通道已轮过 → 关联 product_keywords.last_observed
try:
    _wq = word_pool._conn()
    try:
        _wq.execute(
            "UPDATE product_keywords SET last_observed=? WHERE kw=? "
            "AND status IN ('active','monitor')",
            (time.strftime("%Y-%m-%d %H:%M:%S"), kw))
        _wq.commit()
    finally:
        _wq.close()
except Exception:  # noqa: BLE001 — 回写失败不影响词搜
    pass
```
（按 kw 全局更新 — 一词多产品共用词池场景全部标记；qc 语义不动，
qc 只由 pipeline record_kw 维护。）

### M4：取词排序有表现优先（防僵尸占额度）

**文件**：`vibedollar_v2/pipeline/word_pool.py` get_product_kws（约 200 行）：
```python
sql += " ORDER BY (status='monitor') DESC, (COALESCE(hit_count,0) > 0) DESC, "
       "avg_score DESC, created_at LIMIT ?"
```

---

## 4. 参数

| 参数 | 值 | 语义 |
|---|---|---|
| ZERO_HIT_MIN_Q | 1 | 首轮 FTS 0 命中即淘汰（定稿：存量语义，无 deep 豁免） |
| 豁免 | manual / monitor / hit>0 | 用户自管词 / 沉淀词 / 有产出词不淘汰 |
| kw_backup.status | archived | 留档可复活（同 F2；add_kw 同词复活） |
| 触发 | pipeline 轮后 + fresh_kw 后 | 首轮 0 命中即退，不等每日 |
| 评论通道词数上限 | 15 (comment_kws) | 防评论词过多拖慢轮次 |

---

## 5. 兼容与保护

- **不改 decide_kw/F2**（深负降权词路径保留）——新增独立 zero_hit 通道（F3），互不干扰。
- **manual 词永不自动淘汰**；**monitor 沉淀词豁免**（有产出历史）。
- **comment 词路由评论通道**（M1 分通道）——防丢帖子语料误杀。
- word_queue ref_count 随 retire 归零退队（remove_kw 已有逻辑——注意：retire_zero_hit
  直接 UPDATE status 不走 remove_kw → **需同步 ref_count 归零**，补：
  `UPDATE word_queue SET ref_count=(SELECT COUNT(*) FROM product_keywords WHERE kw=? AND status IN ('active','monitor')), status=CASE WHEN 该计数=0 THEN 'failed' ELSE status END` 或复用 word_pool.remove_kw 语义；实现时用 sync_ref_counts 兜底）。

---

## 6. 验证计划（预演 → 部署 → 观察）

1. **预演（本地只读脚本）**：
   - 跑 M2 判定 SQL（qc>=1 & hit=0 & n_pooled=0 & active & auto）对 355/345 现网词表，
     预期 345 全 17 僵尸词命中、355 的 18 个 q=0 词中 manual/monitor 剔除后命中 —
     核对无好词（monitor entity 13 / 有 hit 词）误伤。
   - 跑 M1 通道分组核对：entity/tail/competitor → 帖子、comment → 评论，无错配。
2. **部署后观察**（1-2 轮 pipeline ≈ 30-60min）：
   - 各词 qc 开始增长（M1：帖词 + 评论词都进本征通道）
   - run_log 出现 auto_retire/zero_hit q=1 事件（M2）
   - word_queue pending 词 last_searched_date 落值（M3）
   - 355/345 active 词数下降 → orchestrate gap 触发扩词补位
   - run_log 无新增错误；pipeline 轮时耗不显著增加
3. **回归**：345 monitor entity 词继续参与匹配产出；手动 add_kw 复活 archived 词成功。

---

## 7. 部署与回滚

- 改动文件：
  - `vibedollar_v2/pipeline/product_match.py`（M1：取词分组 + _match_comments 词源）
  - `vibedollar_v2/pipeline/word_pool.py`（M1 kw_type='post' + M4 排序）
  - `vibedollar_v2/pipeline/word_optimizer.py`（M2 retire_zero_hit + kw_backup 留档）
  - `vibedollar_v2/v3_scheduler.py`（M2 触发点 ×2 + M3 词搜回写）
- 部署：备份 → scp → 重启 v3-backend → journalctl 确认。
- 回滚：淘汰词全留档 kw_backup（archived），`add_kw` 同词即复活；代码回滚 = 恢复备份 + 重启。
- 提交：ASCII commit message。

---

## 8. 风险与边界

- **首轮误杀面**：qc≥1 淘汰在新词加入后立即发生——但 FTS 打存量（90 天语料已
  含该词相关帖才可能命中），新词若真相关首轮即命中，0 命中 = 语料无此表达，
  淘汰正确。极端场景（词表达极新、Reddit 刚流行）由 orchestrate 后续扩词补偿。
- **345 清洗风暴**：17 僵尸词首轮全退 + 词位腾空 → orchestrate gap 扩词一次可能
  补入多批新词 → 下一轮再筛。预期 1-2 天内 345 词表完成"清洗+再生"。
- **FTS 查询量**：帖词 ≤30 + 评论词 ≤15/订阅，GIN 索引 ms 级，可忽略。
- **word_queue 一致性**：retire 直改 status 需补 ref_count 归零（§5 已列，用
  sync_ref_counts 或显式 SQL），防僵尸词残留词池排队。
