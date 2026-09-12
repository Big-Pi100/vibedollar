# 「Related 弹窗 body 都是空」根因与修复（2026-09-12）

## 1. 现象

owner 反馈：**相关线索（Related）卡片点开详情，正文（Body）全是空的** —— 不是个别条目，
是**每一条都空**。

## 2. 根因：前端把两个不相交的 id 空间混用了

| 数据 | id 是什么 | 量级（线上实测） |
|---|---|---|
| `vibe_leads` / pending 清单里的条目 | `lead_pool.id` | 1 ~ 4,201,839 |
| `vibe_delivered` 列表里的行 | `delivered_log.id` | 10 ~ 3,459 |
| `vibe_get_delivered(lead_id)` | 查 **`delivered_log.id`** | — |
| `vibe_mark_leads(lead_ids)` | 更新 **`delivered_log.id`** | — |

app 在「待评分」提交判定后，会**本地立刻插一行**到相关线索（`appendDeliveredLocal`），
原来那行的 `id` 用的是 **`o.id` = lead_pool.id**（见 `site/js/app.js` 该函数）。
于是：

1. 点开详情 → `vibe_get_delivered(lead_id = 4196855)` → `delivered_log` 里没有这个 id →
   工具返回 `{ok:false}` → 前端落到 `bd || T('lead.noBody')` → **显示「（无正文）」**；
2. 点「标记成交/无效」→ `vibe_mark_leads([4196855])` → `updated: 0` → **界面照样弹"已记录"**，
   结果悄悄丢；
3. 这些错误 id 会被 `wbPersist()` 写进 sessionStorage（只剥 `body`、**保留 id**）→
   **F5 刷新也不会自愈**（刷新只重放缓存，不重拉列表）。

因为两个 id 空间完全不相交（百万级 vs 几千级），所以是**必现**，不是偶发。
另外服务端在 2026-09-06 才给这个抽屉加上"按需取正文"（`e19b908`），
而 `delivered_log.last_revisit` 里**自 8-28 起没有任何一次记录** ——
正好印证"调用根本没命中交付行"。

## 3. 证据链（全部只读复算）

1. **部署与仓库逐字节一致**：`app.html` / `app.js` / `app-texts.js` / `i18n.js` /
   `page-app.css` / `vibe.css` 六个文件线上 md5 = 仓库 md5；服务端 `mcp_server.py` /
   `metrics.py` md5 也与仓库一致 → 排除"旧版 JS/旧服务"。
2. **后端本身是对的**：用真实函数复算（把 `commit()` 换成 `rollback()`，不落库）：
   sub367 的行返回 `body` 973 字、测试账号 766 字；sub8 的行返回 0 字 → 函数没坏。
3. **id 空间实测**：`lead_pool` max id = 4,201,839；`delivered_log` max id = 3,459；
   前端拿 lead id 去查交付表命中 **10 / 848**（碰巧撞上的无关行）。
4. **`last_revisit` 沉默**：owner 账号最近一次详情回访是 **2026-08-28**（即按需取正文上线
   之前），之后一次都没有 → 弹窗请求从未成功命中。
5. **接口契约**：`vibe_delivered` 列表**不带 body**（实测公开端点字段只有
   id/url/title/subreddit/delivered_at/outcome）→ 正文只能靠详情接口按需取。

## 4. 修复

**后端**（`vibedollar_v2/mcp_server.py`，`vibe_submit_score`）：
逐条回传交付行 id —— `items: [{id: lead_pool.id, verdict, delivered_id}]`
（`delivered_id` = 该条在 `delivered_log` 的行 id；irrelevant / 营销账号 → `None`）。
插入后按 `(api_key, url)` 回查 id（SQLite/PG 通用，不依赖 `RETURNING`）。

**前端**（`site/js/app.js`）：
1. `appendDeliveredLocal(..., dlIdByLead)` 用**交付行 id** 建本地行；
   拿不到 id 的行标 `local: true`，并在提交后拉一次权威列表（`loadDelivered`）对齐；
2. **取不到正文 ≠ 没有正文**：失败时显式显示「正文没取到（记录未命中或网络失败）」
   + 「同步后重试」（同步 → 按 url 对准交付行 → 重开详情），不再伪装成「（无正文）」；
   这正是这个 bug 一开始看不出来的原因；
3. `markDelivered` 对 `local` 行先同步再按 url 对准交付行，避免"点了成功、其实 `updated:0`"；
4. 会话缓存键 `vibedollar_wbc_` → **`vibedollar_wbc2_`**：把历史遗留的错误 id 行丢掉。

**守门**（`scripts/check_ui_conventions.py` R4）：原正则 `T\('([a-z0-9.]+)'` 只认小写，
键名含大写时**整个键逃过检查**（如 `lead.noBody`）—— 等于给"界面显示原始 key"开了后门；
改成 `[A-Za-z0-9._]+` 后重新校验通过。

## 5. 验证

- 新增 `tests/test_pending_model.py` **T5.14 / T5.15**：
  `delivered_id` 必须等于 `delivered_log.id` 且**不等于** lead id
  （实测 `delivered_id=53` vs `lead_id=900074`）；irrelevant 必须为 `None`。
- 业务机 `bash scripts/run_tests.sh` → **4 个测试文件全通过**；
  `test_pending_model.py` 单跑 **76/76 PASS**。
- 服务端：备份 `backup/mcp_server.py.bak_20260912_202243` → 落位（双端 md5
  `2d59f041…`）→ `py_compile` → 重启 `mcp-server.service`（active、NRestarts=0、
  32 个工具在位）。
- 前端：`scripts/prepush_check.py --fast` 7/7（资产版本号 / CSP / 首页 / UI 约定 R1–R7 /
  py_compile）。

## 6.5 数据模型与"正文到底在哪"（2026-09-12 复核，owner 质疑后重算）

owner 追问「所有的正文不都在 post_store 里吗？」—— 复核发现**第一版口径写错了**：
按整串 `url` 精确匹配会因尾斜杠/slug/域名前缀差异大量漏掉。改成按 **post id**
（`/comments/<id>/`）匹配后：

| 868 条交付行（全库） | 命中 |
|---|---|
| `lead_pool`（弹窗原来唯一查的） | 221 |
| `post_store` | 382 |
| `comment_store` | 14 |
| **任意一个（并集）** | **403** |
| **三个都没有** | **465** |

机制：`post_store` 是**按 sub 分档过期的语料**（`post_store.py::cleanup_expired`：
deep 档删 >90 天；其余删 >7 天且不在该 sub 最新 3000 条内）。sub 8 那批是
8-15~8-17 采的，早已出窗；那 178 条缺口的帖所属 sub 现在在 `post_store` 里
**一行都没有** → 不是"键对不上"，是**语料被清掉了**。

结论：`lead_pool.body` 是临时副本、`post_store` 是有保留期的语料、
`delivered_log` 原本没有 body 列 —— **交付物正文曾经只住在会过期的表里**，
这是结构性问题（355 被清空重建过多次只是它的一个实例）。

## 7. 修复 A→B→C（owner 定调，2026-09-12 已上线）

**A：详情取正文改多源回退**（`vibedollar_v2/pipeline/metrics.py`）
- 新增 `post_id_from_url()` 与 `delivered_body()`：快照 → `lead_pool` →
  `post_store`（按 post id）→ `comment_store`（严格 post id + url）；
- `get_delivered_detail` 返回新增 `body_src`（snapshot/lead_pool/post_store/
  comment_store/空），排障时能一眼看出正文是哪来的；
- `comment_store` 补 `idx_comment_post_id` 索引（原先按 (post_id,url) 查是
  5 万行 Seq Scan）。

**B：交付时写正文快照**（`mcp_server.py` 交付路径 + 迁移）
- `delivered_log` 加 `body` / `post_id` 两列（幂等迁移，两个入口都加：
  `mcp_server._init_db` 与 `metrics._migrate`）；
- 交付时把候选正文与 post id 一起写进去；同 url 老行快照为空则补写；
- 历史行用一次性脚本 `scripts/backfill_delivered_body.py` 回填
  （默认 dry-run，`--apply` 才写库；只补 body 为空的行，幂等）。

**C：已交付帖子豁免语料滚存清理**（`post_store.py::cleanup_expired`）
- 两条 DELETE 都加 `AND post_id NOT IN (SELECT post_id FROM delivered_log …)`
  —— 语料过期不再连带把交付物的可回溯原文删掉；
- 豁免集合由交付量决定（当前 868 行、其中 355 条仍在语料里），不是全表停摆。

**落地与验证（2026-09-12 20:48~20:55）**
- 备份 `backup/{mcp_server,metrics,post_store,test_pending_model}.py.bak_20260912_204807`；
- 落位双端 md5 一致（`fb5dc7c6…` / `eafcc781…` / `5a24cda7…` / `9c1314d8…`）→
  `py_compile` → 重启 `mcp-server.service`（active、NRestarts=0）；
- 迁移生效：`delivered_log` 出现 `body` / `post_id` 列；
- 测试：新增 **T5b.1–T5b.6**（快照 / post_id / post_store 回退 / comment_store
  回退 / 已交付豁免 / 未交付照删）→ `test_pending_model.py` **82/82 PASS**，
  `run_tests.sh` **4 个文件全过**；
- 回填（生产）：dry-run 报可补 403（lead_pool 221 + post_store 182）→
  `--apply` 后**有正文 0 → 403 行**；`post_id` 868/868 落位；
- 线上接口实测（公开端点 / 测试账号）：`vibe_get_delivered` 返回
  `ok=true`、`body` 766 字、`body_src=snapshot`。

## 8. 残留 / 待议

1. **真正缺正文的**：全库 465 条；owner 账号 188 条（sub 8 的 179 + sub 4 的 8 +
   sub 5 的 1）—— 语料已过期，只能**重新抓取 Reddit**（约 188 次请求）或永久标
   "未存档"（D 项，未做）。
2. **`delivered_log.sub_id = 0` 的 417 行**（历史未回填）→ 在"按订阅"视图里不出现
   （列表按 `sub_id` 过滤）。按 url 可从 `lead_pool` 找回 sub_id，属写库操作，未做。
3. **`vibe_export_leads` 的 `id` 是 lead id**（它三种 status 自洽），与
   `vibe_get_delivered` 期望的 `delivered_log.id` 不是同一空间 —— agent 端跨用会踩
   同一个坑；可给导出补 `delivered_id` 字段（未做）。
4. **长开标签页不会自动更新**：排查中"页面在跑哪版 JS"很难自证（只能靠 nginx
   access log 的 UA/版本）。可加"检测到新版本 → 提示刷新"。
