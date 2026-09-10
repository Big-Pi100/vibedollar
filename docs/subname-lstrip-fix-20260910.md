# sub 名归一化 BUG 修复记录 — `lstrip("r/")` 字符集剥离

- 日期: 2026-09-10
- 范围: `vibedollar_v2/**` + `scripts/**` 生产路径
- 状态: 代码已修复; **自测未在本机执行**（原因见 §6）
- 相关文件: `vibedollar_v2/subname.py`（新增 helper）、`scripts/test_norm_sub.py`（新增自测）

---

## 1. BUG 说明

`str(s).lstrip("r/")` 的**参数是字符集合, 不是前缀字符串**。`str.lstrip(chars)` 会剥离
**所有**出现在 `chars` 中的**前导**字符, 直到遇到第一个不属于该集合的字符。
`"r/"` 的字符集 = `{'r', '/'}`，因此它等价于 `lstrip("r") + lstrip("/")` 的连续剥离效果。

原意只是剥掉用户输入里的 `r/` 前缀（Reddit 习惯写法 `r/foo`），实际却把小写 `r`
开头的 sub 名首字母吃掉，并且会连续吃多个：

| 输入 | 期望 | 旧代码实际输出 | 说明 |
|---|---|---|---|
| `r/dogs` | `dogs` | `dogs` | 唯一被“碰巧做对”的形态 |
| `r/dogs` 之外的真前缀 | — | — | — |
| `reactivedogs` | `reactivedogs` | **`eactivedogs`** | 小写 r 开头被剥坏 |
| `roastmystartup` | `roastmystartup` | **`oastmystartup`** | 同上 |
| `rover` | `rover` | **`ove`** | 同上 |
| `RoverPetSitting` | `RoverPetSitting` | `RoverPetSitting` | 大写 R 不在字符集内 → 安全 |
| `  r/Dogs  ` | `Dogs` | `  r/Dogs  ` | 前导空白使 `lstrip` 完全不生效（然后 `.strip()` 留下 `r/Dogs`） |
| `rr/foo` | `rr/foo` | `foo` | `rr/` 被整段吃掉 |

**为什么之前没被发现**：上一轮实测探针用大写 `R` 重加前缀（`Reactivedogs`）规避了该
缺陷 —— 大写开头天然不受 `{'r','/'}` 字符集影响。而生产上 sub 名大小写混杂
（Reddit 实际存在 `reactivedogs`、`rover`、`roastmystartup` 这类小写规范名），
所以这是一个**静默的数据损坏**问题，不是崩溃型 bug。

**危害路径**（不是“少几个字符”这么轻）：
- `ensure_sub` / `sub_monitor` / `sub_pull_state` / `product_sub_list` 被写成错误的 sub 名
  → 拉取锚点错、`sub_feedback` 键错位（计数永远打不中真实 sub）、自适应调频失效；
- `lead_pool.subreddit` / `comment_store.sub` 被写成残缺名 → 清单内匹配
  （`LOWER(p.sub) IN (...)`）漏召回，且与已有正确行**无法去重**（同一 sub 出现两个键）；
- `vibe_sub_list_update` / `vibe_sub_catalog` / `vibe_search_probe` 对外返回残缺 sub 名，
  agent 侧据此写入清单 → 错误被固化并扩散。

---

## 2. 影响面（全仓审计, 31 处 / 14 个文件）

审计命令（仓库根）：

```
grep -n 'lstrip("r/")' -r --include=*.py .
```

实测结果 **31 处匹配，分布于 14 个文件**（任务描述里写“15 个文件”，实测为 14 个；
以实测为准）。

| # | 文件 | 行号（修复前） | 分类 |
|---|---|---|---|
| 1 | `scripts/backfill_sub_list.py` | 70 | 生产 |
| 2 | `vibedollar_v2/v3_scheduler.py` | 184 | 生产 |
| 3 | `vibedollar_v2/v3_scheduler.py` | 644 | 注释 |
| 4 | `vibedollar_v2/pipeline/sub_system.py` | 60 | 生产 |
| 5 | `vibedollar_v2/pipeline/sub_system.py` | 185 | 注释 |
| 6 | `vibedollar_v2/pipeline/sub_pull.py` | 114 | 生产 |
| 7 | `vibedollar_v2/pipeline/sub_pull.py` | 158 | 生产 |
| 8 | `vibedollar_v2/pipeline/sub_pull.py` | 396 | 生产 |
| 9 | `vibedollar_v2/pipeline/sub_discovery.py` | 127 | 生产 |
| 10 | `pipeline/providers/prowlo_provider.py` | 108 | 遗留（非 v2 后端路径） |
| 11 | `vibedollar_v2/pipeline/comment_enrich.py` | 86 | 生产 |
| 12 | `vibedollar_v2/mcp_server.py` | 2289 | 生产 |
| 13 | `vibedollar_v2/mcp_server.py` | 2481 | 生产 |
| 14 | `vibedollar_v2/mcp_server.py` | 2649 | 生产 |
| 15 | `vibedollar_v2/pipeline/optimizer.py` | 473 | 注释 |
| 16 | `vibedollar_v2/pipeline/optimizer.py` | 475 | 注释 |
| 17 | `vibedollar_v2/pipeline/product_match.py` | 262 | 生产 |
| 18 | `vibedollar_v2/pipeline/product_match.py` | 362 | 生产 |
| 19 | `vibedollar_v2/pipeline/post_store.py` | 202 | 生产 |
| 20 | `vibedollar_v2/pipeline/post_store.py` | 737 | 生产 |
| 21 | `vibedollar_v2/pipeline/post_store.py` | 741 | 生产 |
| 22 | `vibedollar_v2/pipeline/post_store.py` | 772 | 生产 |
| 23 | `vibedollar_v2/pipeline/post_store.py` | 775 | 生产 |
| 24 | `vibedollar_v2/pipeline/post_store.py` | 834 | 生产（内联表达式） |
| 25 | `vibedollar_v2/pipeline/post_store.py` | 879 | 生产 |
| 26 | `vibedollar_v2/pipeline/post_store.py` | 882 | 生产 |
| 27 | `vibedollar_v2/pipeline/post_store.py` | 899 | 生产 |
| 28 | `_tools/p3work/pipeline_product_match.py` | 331 | 草稿副本 |
| 29 | `_tools/p3work/pipeline_sub_discovery.py` | 122 | 草稿副本 |
| 30 | `_tools/p3work/v3_scheduler.py` | 167 | 草稿副本 |
| 31 | `_tools/p3work/v3_scheduler.py` | 523 | 草稿副本 |

> 注意：`vibedollar_v2/pipeline/post_store.py` 内部还有一处 `args.append(sub)`（未带
> `lstrip`，第 902 行附近）原本就没剥前缀 —— 那属于**另一处口径不一致**，本次
> **未动**（不在批准范围内），见 §7 残留风险 R2。

---

## 3. 修复方式

### 3.1 新增统一 helper `vibedollar_v2/subname.py`

```python
def norm_sub(sub) -> str:
    s = str(sub or "").strip()
    s = s.lstrip("/")            # 容忍 "/r/foo" 这类输入
    if s[:2].lower() == "r/":
        s = s[2:]
    return s
```

设计要点：
- **零依赖**（不 import 任何本项目模块）→ 不可能引入循环导入；
- **只剥一个** `r/` 前缀，前缀判定大小写不敏感（`R/Dogs` 也剥），
  但 **sub 名本身大小写保持原样**（不做 `.lower()` / `.title()`）；
- 顺带容忍前导 `/`（`/r/foo`）与首尾空白（修掉旧代码“前导空白导致完全不剥”的坑）；
- 任何输入（`None` / 非 `str`）都返回 `str`，调用点无需自己写 `or ""`。

### 3.2 替换原则

- 逐点 `X.lstrip("r/")` → `norm_sub(X)`，**不做任何额外重构**；
- 原表达式里多余的 `.strip()` / `str(...)` / `or ""` 一并收敛掉（`norm_sub` 已内置），
  避免双重归一化；
- import 约定：
  - `vibedollar_v2/mcp_server.py`、`vibedollar_v2/v3_scheduler.py`、
    `vibedollar_v2/pipeline/*.py` → `from vibedollar_v2.subname import norm_sub`
    （与各文件既有的 `from vibedollar_v2.pipeline.db import db_conn` 同风格）；
  - `scripts/backfill_sub_list.py` → 同样用 `from vibedollar_v2.subname import norm_sub  # noqa: E402`
    （该脚本在 `sys.path.insert` 之后才 import，沿用其现存 `# noqa: E402` 风格）。

---

## 4. 已改清单（22 个生产调用点 + 9 个 import）

行号为**修复后**；括注为修复前行号。

| 文件 | import | 调用点（后 / 前） |
|---|---|---|
| `vibedollar_v2/mcp_server.py` | L40 | L2290 (2289), L2482 (2481), L2650 (2649) |
| `vibedollar_v2/v3_scheduler.py` | L22 | L185 (184) |
| `vibedollar_v2/pipeline/sub_system.py` | L12 | L61 (60) |
| `vibedollar_v2/pipeline/sub_pull.py` | L15 | L115 (114), L159 (158), L397 (396) |
| `vibedollar_v2/pipeline/sub_discovery.py` | L35 | L128 (127) |
| `vibedollar_v2/pipeline/comment_enrich.py` | L30 | L87 (86) |
| `vibedollar_v2/pipeline/product_match.py` | L16 | L263 (262), L363 (362) |
| `vibedollar_v2/pipeline/post_store.py` | L14 | L203 (202), L738 (737), L742 (741), L773 (772), L776 (775), L835 (834), L880 (879), L883 (882), L900 (899) |
| `scripts/backfill_sub_list.py` | L26 | L71 (70) |

合计 **22 处**（3+1+1+3+1+1+2+9+1）。特殊形态一处：
`post_store.py` L834 的内联表达式 `(cm.get("subreddit") or "").lstrip("r/")`
→ `norm_sub(cm.get("subreddit"))`。

---

## 5. 未改清单及理由

| 位置 | 内容 | 不改理由 |
|---|---|---|
| `_tools/p3work/pipeline_product_match.py:331` | `_psub = (p.get("sub") or "").lstrip("r/")` | 草稿/快照副本，非生产导入路径 |
| `_tools/p3work/pipeline_sub_discovery.py:122` | `str(h["sub"]).lstrip("r/")` | 同上 |
| `_tools/p3work/v3_scheduler.py:167, 523` | `record_sub(...)` / `sub = ...` | 同上 |
| `pipeline/providers/prowlo_provider.py:108` | `params["subreddit"] = subreddit.lstrip("r/")` | 顶层遗留 provider，**非 v2 后端路径**（v2 走 `vibedollar_v2/pipeline/providers/`）。修它属于另一条链路的独立变更，须单独评估 provider 参数是否也需要该口径 |
| `vibedollar_v2/v3_scheduler.py:645` | 注释（历史代码） | 注释行；保留历史原貌，不在注释里做替换 |
| `vibedollar_v2/pipeline/sub_system.py:186` | 注释（历史代码） | 同上 |
| `vibedollar_v2/pipeline/optimizer.py:473, 475` | 注释（历史代码） | 同上（整个 optimizer 换血段已被注释掉） |

> 保留的注释行在最终 grep 中仍会命中，属预期，**不是漏改**。

---

## 6. 验证

### 6.1 静态复核（已完成）

- 审计：`grep -n 'lstrip("r/")' -r --include=*.py .` 原始 **31 处 / 14 文件**，与上表一致；
- 修复后复查 `vibedollar_v2/**` + `scripts/**`：**非注释代码出现次数 = 0**。
  残留命中全部属于以下三类，逐条已确认：
  - 3 处**模块 docstring**（`vibedollar_v2/subname.py:1,3`、`scripts/test_norm_sub.py:2`
    —— 即 BUG 说明文本本身）；
  - 8 处**新增 import 行尾注释**（`mcp_server.py:40`、`v3_scheduler.py:22`、
    `sub_system.py:12`、`sub_pull.py:15`、`sub_discovery.py:35`、`comment_enrich.py:30`、
    `product_match.py:16`、`post_store.py:14` —— 共 8 处）；
  - 4 处**保留的历史注释**（`v3_scheduler.py:645`、`sub_system.py:186`、`optimizer.py:473,475` —— 共 4 处）。
  （8 + 4 = 12 条注释行，另有 3 条 docstring 行。）
- 冲突检查：全仓 `def norm_sub` 仅 1 处（`vibedollar_v2/subname.py:9`），无同名函数；
  全仓无第二个 `subname*.py`；
- 调用点逐一回读核对（参数个数 / 括号 / 逗号 / 缩进未变），22 处全部落在原语义位置；
- `norm_sub` 只被替换在原本就做“剥前缀”的位置，未新增归一化层，无双重剥离。

### 6.2 自测脚本（已写，**未能在本机执行**）

`scripts/test_norm_sub.py` —— 纯 `assert` 式断言, 零第三方依赖：

```
python scripts\test_norm_sub.py
# 期望输出: ALL OK (20 例 + 类型契约)
```

覆盖用例（20 例 + 类型契约）：
`r/dogs→dogs`、`R/Dogs→Dogs`、`/r/dogs→dogs`、`r/Reactivedogs→Reactivedogs`、
`  r/Reactivedogs  →Reactivedogs`、`reactivedogs→reactivedogs`（BUG 回归）、
`roastmystartup→roastmystartup`、`rover→rover`、`r/reactivedogs→reactivedogs`、
`RoverPetSitting→RoverPetSitting`、`rr/foo→rr/foo`（旧行为会变 `foo`）、
`/foo→foo`、`//r/foo→foo`、`dogs→dogs`、`  dogs  →dogs`、`""→""`、`None→""`、
`"   "→""`、`r/→""`、`/→""`，外加“任意输入恒返回 `str`”的类型契约。

**未能执行的原因**：本会话的沙箱环境**无法启动任何外部进程**。实测
`& 'C:\Python313\python.exe' --version`、`where.exe`、`hostname.exe`、`whoami.exe`
均返回**空输出且 `$LASTEXITCODE` 为空**；`Start-Process` 因环境变量字典键冲突
（`no_proxy` / `NO_PROXY`）直接抛 `ArgumentException`；`python -c` 写文件测试
（`open(...,'w').write(...)`）**未产生文件**，即进程根本未启动。
`cmd.exe` 亦不在 PATH。因此 `python scripts\test_norm_sub.py` 与
`python -m py_compile <每个被改文件>` **均无法在本机运行**。

> ⚠️ 结论：本次修复**只做了静态复核，未做任何运行时验证**。
> 请 owner 在具备 Python 的机器上执行 §6.3 的步骤。

### 6.3 owner 需执行的验证步骤

```bash
# 1) 单元自测 (应在仓库根执行)
python scripts/test_norm_sub.py            # 期望: ALL OK (20 例 + 类型契约)

# 2) 逐文件语法编译 (22 处改动涉及的 9 个文件 + 新 helper)
python -m py_compile \
  vibedollar_v2/subname.py \
  vibedollar_v2/mcp_server.py \
  vibedollar_v2/v3_scheduler.py \
  vibedollar_v2/pipeline/sub_system.py \
  vibedollar_v2/pipeline/sub_pull.py \
  vibedollar_v2/pipeline/sub_discovery.py \
  vibedollar_v2/pipeline/comment_enrich.py \
  vibedollar_v2/pipeline/product_match.py \
  vibedollar_v2/pipeline/post_store.py \
  scripts/backfill_sub_list.py scripts/test_norm_sub.py

# 3) 导入自检 (抓循环导入 / 路径问题)
python -c "from vibedollar_v2.subname import norm_sub; assert norm_sub('reactivedogs')=='reactivedogs'; print('import OK')"

# 4) 复查 grep — 纯 grep 会返回 15 处 (3 处 docstring + 12 处注释),
#    这些是预期保留项, 逐条见 §6.1 清单; 关键是“非注释代码”必须为 0:
grep -rn 'lstrip("r/")' vibedollar_v2 scripts --include=*.py
#   附: 近似过滤掉含 '#' 的注释行 — 期望输出为空
#   (本仓残留命中恰好全部是"整行注释"或"注释/docstring", 故该近似在本仓有效;
#    它会连"代码 + 行尾注释"一起过滤, 作为残留代码检查手段偏宽松, 仅作辅助)
grep -rn 'lstrip("r/")' vibedollar_v2 scripts --include=*.py | grep -v '#'
```

### 6.4 部署步骤

1. **备份**：`vibedollar_v2/` 与 `scripts/` 整目录（本机 git 通道不可用，**未做任何 commit/push**）；
2. 上传/覆盖新增与改动文件（1 个新增 helper + 1 个自测 + 1 个文档 + 9 个改动文件）；
3. **重启** `mcp-server`（gunicorn）与 `v3-backend`（调度 daemon）——两者都持有
   `mcp_server.py` / `v3_scheduler.py` / `pipeline/*` 的已加载模块，必须重启才生效；
4. 重启后核对：`sub_monitor` / `sub_pull_state` / `product_sub_list` 中出现
   **小写 `r` 开头且未被截断**的 sub 名；`sub_feedback` 不再出现 `eactivedogs` 类残缺键。

---

## 7. 残留风险

- **R1（数据存量）**：修复只改变**未来写入**的归一化结果。历史上已被写坏的残缺
  sub 名（`eactivedogs` / `oastmystartup` / `ove` 等）如果存在，仍是脏数据，
  且与修复后写入的正确名**并存**（同一 sub 两个键）→ 需要一次**存量巡检 +
  归并**（`UPDATE ... SET sub='reactivedogs' WHERE sub='eactivedogs'` 风格的
  迁移脚本）。**本次未做**（不在批准范围；建议先只读巡检，确认脏数据规模再决定）。
- **R2（口径不一致残留）**：`vibedollar_v2/pipeline/post_store.py` 的
  `_match_comments` SQLite 分支中，`elif sub:` 直接 `args.append(sub)`（**未归一化**），
  而同一函数其它分支（L883）已归一化。若上游传入带 `r/` 前缀的 `sub`，
  该分支会漏匹配。**本次未动**（不在批准范围）——建议单独一张小修单。
- **R3（provider 遗留）**：`pipeline/providers/prowlo_provider.py:108` 仍用旧写法。
  若该 provider 仍在被任何入口调用，其 `subreddit` 参数对
  `reactivedogs` 类小写名会请求到错误 sub。需 owner 确认该文件是否已死；未确认前不要删。
- **R4（未验证）**：本次**没有运行任何测试**（沙箱无法启动外部进程），
  22 处替换全部依赖人工回读。虽然替换模式机械、逐处已核对，
  但“未执行”本身即是风险 —— 请务必先跑 §6.3。
- **R5（大小写语义）**：`norm_sub` 保留原大小写（符合要求），但下游多处按
  `LOWER(...)` 比较 / `lower()` 去重。真正写入 DB 的 sub 大小写仍取决于上游来源，
  本修复**不解决**同一 sub 因大小写不同而双键的问题（那是既有行为，未变更）。
- **R6（草稿副本漂移）**：`_tools/p3work/**` 4 处仍带旧写法。若日后有人以草稿
  副本为准回灌生产，BUG 会回归。建议后续删除或标注废弃。

---

## 附：本次改动文件总览

**新增 (3)**
- `vibedollar_v2/subname.py` — 归一化 helper
- `scripts/test_norm_sub.py` — 自测
- `docs/subname-lstrip-fix-20260910.md` — 本记录

**修改 (9)** — 共 22 个调用点 + 9 个 import
- `vibedollar_v2/mcp_server.py`
- `vibedollar_v2/v3_scheduler.py`
- `vibedollar_v2/pipeline/sub_system.py`
- `vibedollar_v2/pipeline/sub_pull.py`
- `vibedollar_v2/pipeline/sub_discovery.py`
- `vibedollar_v2/pipeline/comment_enrich.py`
- `vibedollar_v2/pipeline/product_match.py`
- `vibedollar_v2/pipeline/post_store.py`
- `scripts/backfill_sub_list.py`

**未 commit / 未 push**（本机 git 通道不可用）。
