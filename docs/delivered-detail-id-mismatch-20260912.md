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

## 6. 残留 / 待议（本次未动）

1. **老交付行的正文取不到是"数据不在"**，与本次 bug 是两件事：
   - `delivered_log` 有 **417/868 行 `sub_id = 0`**（历史未回填）→ 既取不到正文，
     也在**按订阅视图里根本不出现**（列表按 `sub_id` 过滤）；
   - owner 账号 sub 8 的 **212 条交付，正文一条都没有**（`lead_pool` 里 201 条无对应行、
     11 条 body 为空；`post_store` 里只找到 5 条）→ 只能重新抓取或永久标"未存档"。
2. **关联可回退**：改成"同账号任意副本优先取有正文的那份"可把全库覆盖 221 → 373 行
   （owner 账号 sub 0 的 154 条里能救回 152 条）。属读路径改动，待定。
3. **交付时快照正文**：`delivered_log` 没有 body 列，一旦 `lead_pool` 被清理/重建
   （历史上发生过：355 多次清空重建），交付物正文**永久丢失**。建议交付时把
   `body` 快照进 `delivered_log`（或至少落 `post_store` 指针），从根上防再丢。
4. **长开标签页不会自动更新**：本次排查中发现"页面在跑哪版 JS"很难自证
   （只能靠 nginx access log 的 UA/版本）。可加"检测到新版本 → 提示刷新"。
