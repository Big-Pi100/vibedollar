# 会话交接记忆（2026-09-14 → 09-15）：sub rules 全链路 + 运维卫生

> 用途：**新会话读这一份即可接手**，不必重读这一整天的历史。
> 只写**实测过的事实**；未验证的一律标注 `(未验证)`。
> 相关文档：`docs/sub-catalog-rules-backfill-plan-20260914.md`（补数+机制+消费侧设计）、
> `docs/sub-rules-schema-v1-20260914.md`（schema v1 冻结版）、
> `docs/outreach-rules-wiring-20260915.md`（**触达接线规格：7 决策 + 文件级清单 + 5 条验收**）。

---

## 一、当前线上状态（2026-09-15 13:3x 实测）

| 项 | 数值 |
|---|---|
| `sub_catalog` 行数 | **95,217** |
| 有 `rules_json`（规则原文） | **95,217 = 100%** |
| 已合并 `rules_json.structured` | **95,217 = 100%** |
| LLM 精提取范围 | **1,142 个"产品用到的 sub"**（锚点∪线索∪评论库）；**其余为确定性口径** |
| 全库门槛（确定性口径） | `min_account_age_days 201` / `min_karma 324` / `selfpromo_ratio_pct 108` / `scope.text 498` |
| 全库 `min_comment_karma` / `negative_karma_moderated` | **0**（细则维度确定性抽不到，仅 1,142 那批有） |
| 阴性缓存（归档无规则） | 记 `missing: true`，覆盖率可解释、不重复请求 |
| 服务 | 7/7 active；清单漂移 0（`check_systemd_scripts.py --check`） |

### 全库分布表（`structured.bans`，per-code 的 **sub 数**）
```
no_selfpromo 764 | no_low_effort 697 | no_harassment 576 | no_reposts 431 | title_format 313
no_personal_attacks 295 | no_soliciting 285 | no_nsfw_content 263 | no_trolling 260
megathread_required 230 | no_misinformation 226 | no_selling 214 | no_hate_speech 200
no_links 186 | behaviour_soft 176 | no_politics 165 | flair_required 158 | no_piracy 150
no_dm 134 | comment_format_required 133 | reddit_wide 127 | moderator_discretion 121
topic_bans: no_nsfw_content 263 | no_politics 165 | no_piracy 150 | no_medical 98 | no_crime 79
process:    title_format 313 | megathread_required 230 | flair_required 158
            comment_format_required 133 | approval_required 102 | spoiler_tag_required 98
gates:      min_account_age_days 201 | min_karma 324 | selfpromo_ratio_pct 108
```

---

## 二、这条主线的完整链条（每一步都实测验证过）

1. **载体列**：`sub_catalog` 补 14 列（`submit_text`/`description`/`rules_source`/`rules_fetched_at`/
   `restrict_commenting`/`link_flair_enabled`/`min_account_age_days`/`min_karma`/`flair_required`/
   `selfpromo_ratio_pct`/`rule_flags`/`rule_evidence`/`rules_analysis_source`/`rules_analyzed_at`）
   + `rules_json JSONB`。**三态纪律**：未知 = NULL，绝不写 0 冒充"无要求"。
2. **rules 来源（关键发现）**：Arctic **有** rules 端点 —— `/api/subreddits/rules?subreddits=a,b,c`
   （参数**复数**、逗号分隔；**1000 个会 414 URI Too Long**，按 URL 长度切批；偶发 `422 Timeout` 要退避）。
   我之前用单数 `subreddit` 才误判"Arctic 没有 rules"。**Reddit 直连（www/old/api.reddit、bot/浏览器 UA、json/HTML）
   在两个 egress(43.160.214.151 / 43.160.194.26) 全部 403** → 只能走 Arctic。
3. **入库工具**：`scripts/fetch_sub_rules.py`（`--scope pilot|all`、`--limit`、`--check`；断点续跑判据
   `rules_json IS NULL`；**阴性缓存** `raw:[]+missing:true`）。
4. **LLM 精提取**（`_tools/llm_review_rules.py`，deepseek-chat，`_tools/` 不纳入 git）：
   8,490/8,505 条规则；结果表 `sub_rule_llm`（**无版本戳** —— 已知缺陷）。
5. **四条程序侧护栏**（都从实测缺陷长出来的，**不是 prompt 请求**）：
   ① `code` 不在白名单（含组名 `notes/topic_bans/process`、字面 `unknown`）→ 置空 + 转 `proposed_code`；
   ② 标题 `No/Don't/Never` 开头 且 policy=conditional/allowed → 强制 `banned`；
   ③ 正向规范（`Be/Follow/Respect/Keep…`）→ 不许 `banned`，强制 `unknown`（**镜像护栏**）；
   ④ `det=scope` 时不许 LLM 覆盖成禁令类（确定性优先）。
6. **回溯清理** `_tools/retro_clean_llm.py`（零 LLM）：对全部行重放护栏 → 修 900 行；
   `sanity_bad` 总计 **1,504 / 8,490 = 17.7%** ← **"每 5.6 条有 1 条 LLM 原生输出不可直接采信"**。
7. **合并** `_tools/merge_rules_json.py` → `rules_json.structured`：六类分组
   （`bans`/`topic_bans`/`scope`/`process`/`gates`/`notes`）+ 每条 `applies_to`/`enforcement`/`evidence`/`by`；
   **三源 gates 合并**（rules 数组 + **`submit_text`** + `description`）+ **冲突取严**（取更大值）+
   **bans 按 (code, applies_to) 去重**（policy 取最严）。
8. **黄金样例（验收锚）**：`r/fashionreps` → `min_account_age_days=30`（**只在 `submit_text` 里**，
   规则数组里没有 —— 证明三源合并必需）；`r/3dprinting` → `selfpromo_ratio_pct=10` + `megathread_required`；
   `r/saas` → `scope` 文本 + 两条 `applies_to` 不同的 `no_selfpromo`（待人工判定是否该合）。

---

## 三、owner 已定调的决策（不得再问）

- **LLM 范围**：只对"产品真正用到的 sub"（1,159 口径，实测 1,142 有规则）+ 将来新增 sub 做精提取；
  **全库只做 rules 原文 + 确定性映射**（零 LLM）。
- **存储形态**：`rules_json` 真源 + **5 个提升列**（`min_account_age_days`/`min_karma`/
  `selfpromo_policy`/`flair_required`/`has_no_selfpromo`）+ GIN 索引 + 双写。
- **schema**：19+ 字段按六类分组；`scope` **也是一个可返回的 code**（再映射到 `scope.text` 字段）；
  **`content_type_restricted` 已撤销**（实测一上线成新垃圾箱 618 条、45% 拿不出具体约束词）。
- **提案池门槛**：schema 外新形态 **≥5 个 sub 命中**才提升为正式字段。
- **交叉校验**：确定性 + LLM 双跑，不一致标 `disagreements`。
- **增量纪律**：任何"增量更新目录"的动作 **必须两个端点一起跑**（`sub_catalog.py --scan` + `fetch_sub_rules.py --scope all`），
  **别漏 rules**（owner 原话）；见规则文档 §5.3。
- **触达接线 7 条**（`docs/outreach-rules-wiring-20260915.md`）：blocker 只放 `gate_*`×L4；
  `no_selfpromo` 三态（`conditional` 不得降级）；`no_service_offers` 进 L3；
  任务书放规则摘要+原文片段+链接（标注归档快照）；卡片显示出处标签+`enforcement`+链接，
  **"无数据"必须显示"未知"，不得显示"无限制"**；**第一批只接 4 个 code**；界面不暴露 LLM/正则来源。

---

## 四、待办（按优先级）

1. **触达侧接线 A/B/C**（唯一剩下的主线；规格已冻结）：
   A `outreach_advice.py`（`rules` 段 / `gate_*`×L4 blocker / `no_selfpromo` 三态 / L3 第 8 条 / 任务书摘要）
   → 单测 → `python scripts/deploy_python.py vibedollar_v2/pipeline/outreach_advice.py` → 黄金样例验收；
   B `mcp_server.py` docstring；C `site/js/app-texts.js` + `app.js` + `app.html`（4 code zh/en + 卡片 + `?v=`）；
   D 规格 §三 的 5 条验收（含无头浏览器实拍）。
2. **机制修复（已设计未实现）**：`sub_catalog_band_state(band, cursor, last_full_pass_at, done_at)` +
   分带轮转 + 巡检"某带 `done_at` 超期 → 🟡" —— 根因是游标卡在 2017-12 无人告警；
   且 `--after-latest` **结构上补不了**"门槛放宽后早存在但不达标"的 sub（实测 24,689 行 100% 属此类）。
3. 小项：`sub_rule_llm` 加 `prompt_version`/`run_id`（现在改 prompt 会新老混杂，无法按版本审计）；
   合并脚本加"每 500 sub 一行进度"（现在中途无输出，只能靠 `structured` 计数判断）；
   `docs/sub-catalog-rules-backfill-plan-20260914.md` §5.2 回写进 capacity-pull 文档。

---

## 五、陷阱与教训（都踩过，别再踩）

1. **绝不用 pwsh 内联复杂命令**：`ssh "… 2>/dev/null …"`、`$( )`、SQL 单引号嵌套 **都会崩**
   （本会话崩了 3 次，其中一次连 `git commit` 都没执行）。**一律写脚本文件 + scp + `bash /tmp/x.sh`**；
   psql 查询写成 `.sh` 里的 heredoc。
2. **前台超时 ≠ 远端进程死了**：`ssh` 超时只切断客户端，**远端进程继续跑**（我因此误起第二个合并进程，
   两个 writer 抢锁浪费十几分钟）。**超时后先 `pgrep` 确认，再决定是否重启**。
3. **长任务必须后台**：`nohup … > log 2>&1 &`（配 launcher 脚本，避免 pwsh 引号问题）+ `python -u`。
4. **静默降级最危险**：三源 gates 补丁里我从 `rules_json` 找 `submit_text`，但它其实在**列**上 →
   补丁"看起来生效、不报错"，实际没读到（gates 全空）。**每个补丁都要用黄金样例验证它真的读到了数据**。
5. **垃圾箱迁移**：LLM 的惰性归类会转移到**最新加的那个 code** 上（`no_low_effort` 23% → 新增
   `content_type_restricted` 后它 17.7%、`no_low_effort` 降到 10.6%，总量没降）。
   **解法是"确定性证据反查高频 code"，不是继续加 code**。
6. **口径必须分开报**：全库是"确定性口径"（只覆盖 65% 的标题），1,142 是"LLM 精口径"；
   `bans 非空` 全库只有 990（因为多数 sub 没跑 LLM）—— **混报会把结论带偏**。
7. **归档 ≠ 实时**：r/SaaS 归档 7 条 vs 当前页面 11 条 → `rules_json` 必带 `fetched_at` + 规则页链接。
8. **`account_age_karma` 式的混装**：门槛类**必须拆成数值字段**（年龄=天、karma=点数），
   否则无法与 L4 交叉出 blocker。同类问题自查出 6 类（`scope`/`nsfw_18`/`megathread`/`flair_required`
   与接口字段 `link_flair_enabled` 的语义混用等），已在 schema v1 冻结版修正。
9. **建唯一索引要配套改写入路径**：加了 `uq_sub_catalog_norm` 后，`catalog_register_used` 的源集/守卫
   必须用**与索引逐字相同的归一化**（`lower(btrim(regexp_replace(…,'^/?r/','','i')))`），否则 `r/SaaS`
   这类值会绕过守卫、撞索引、**整条 INSERT 失败**。
10. **清理要用写入时的同一角色**：用 `sudo -u postgres psql` 清应用角色的表 → 静默失败
    （改成 `metrics._conn()` 的应用角色 + 显式 commit 才生效）。

---

## 六、本轮已提交（`git log --oneline -40` 可核对）

`sub rules 主线`：`2e3fcd2`（载体列+枚举映射+分析器）· `3472e14`（增量分析条件修正）·
`e6286a5`（基线精度复测）· `6880416`（`fetch_sub_rules.py` + 增量纪律）· `bbe796b`（阴性缓存）·
`d289cd8`/`9fc6c08`（schema v1 草案 + 更正）· `3718c4a`（**schema v1 冻结版重写**）·
`b6e6fbe`（`short_name→code` 确定性映射）· `2a95c8b`（**触达接线规格冻结**）。
`运维卫生`：`4ef4ac6`/`4ea011b`（清单过期纠正 + 草稿补正文）· `d6651c8`/`9ff28cf`（`deploy_python.py` 规范部署）·
`c617ccf`（业务机 15 项多余运维脚本归档 + CI 收窄 + 两处截断补总数）· `40cdcc2`（登记归一化）·
`2ce8dd1`（§5.2 机制级发现）· `df1943e`（深翻页上限实测更正）。
`（`_tools/*` 按约定不入 git，脚本都在业务机 /tmp 与本地 `E:\vibedollar\_tools\`）`。

---

## 七、2026-09-15 下午补齐：**触达侧接线 A/B/C/D 已落地**（本文 §四.1 已完成）

> 提交：`cd7bade`（A/B/C/D 全量）· `402e98f`（GitNexus 索引刷新）· `1645d81`（单测可从 /tmp 跑）·
> `a008c26`（本文 §七）· `b9a9fb7`（**GitNexus 升到 1.6.12 + 重建索引**，见下方「工具链」）。
> **实测验收（不是推断）**：`_tools/test_outreach_advice.py` 业务机 `--live` **131/131 通过**；
> `prepush_check.py --fast` **9/9 通过**（含 R1–R15 + 资产 `?v=` 一致 + systemd 清单 md5）；
> 站点资产经 CDN 复核：`app.html → app.js?v=20260915a`，且线上下发的确实是新代码。

### 落地内容（对应规格 §二）

| 项 | 位置 | 关键实现 |
|---|---|---|
| A1 `rules` 段 | `outreach_advice.rules_view()` + `read_sub_rules()` | 只留第一批 4 个 code；归一化与唯一索引 `uq_sub_catalog_norm` **逐字相同**（EXPLAIN 实测 Index Scan） |
| A2 blocker | `build_verdict(..., rules=None)` | 只认「归档门槛 × L4 已填值不达标」→ `acct_age_block`/`karma_block{need,have}`；其余 → `gate_unverifiable`（unknowns） |
| A3 L3 第 8 条 | `l3_check` + `DRAFT_RULES` | `no_service_offers`：禁「我帮你审/做/送」 |
| A4 任务书 | `draft_prompt(..., rules=None)` + `_add_rules_brief()` | 「该社区规则要点（归档快照）」= 命中项 + 原文片段(≤300) + 规则页链接 + 归档时间 |
| B docstring | `mcp_server.vibe_outreach_advice` | `rules` 段字段 + 新 code + 三条消费纪律 |
| C 前端 | `app-texts.js` / `app.js` / `app.html` | 5 个判定 code + 8 条 L3 自检项文案 + 卡片「该社区规则」一行；`?v=20260915a` |

### 本轮**新实测**的 6 条数据事实（都会影响消费侧，别再用旧假设）

1. **提升列只有 3/5**：`selfpromo_policy` / `has_no_selfpromo` **不存在**（只有 age/karma/flair/ratio）。
   且 `structured.gates` 覆盖（age **382** / karma **732**）**远高于**提升列（**13 / 6**），两者**不一致 336 / 697 行**
   → 消费侧**一律读 `rules_json`**，不要把提升列当第二个真源。
2. **`missing:true` = 63,196 / 95,217（66.4%）** → 「未知」是**主路径**，不是边缘情况：
   「无数据必须显示未知、绝不显示无限制」这条纪律每天都在用。
3. **`structured.by` 全是 `"llm"`**（no_selfpromo 649 / gate_account_age 48 / gate_karma 41 / no_service_offers 20）
   → **拿不到** rules_api/submit_text 的逐 code 出处；出处标签只能按「有 raw / 只有 submit_text / 都没有」给。
4. **`gates` 里有字面量 `"stated"`**（归档说「有门槛」但没给数值，40+ 个 sub）→ 既不能当 0 也不能丢，
   一律 `gate_unverifiable`（`gates_stated[]` 原样带出）。
5. **r/SaaS 有两条 `no_selfpromo`**（`banned` 的 "Promotion is ok here, but…" + `conditional` 的
   "You may submit your blog post…"），`applies_to` 分别是 `both` / `post` → **合并脚本按 (code, applies_to)
   去重没合上**（实测 14 个 sub 是这种混装）。消费侧取「有条件允许」，否则验收 §三.2 必失败。
   → **待办：合并脚本的 bans 去重口径要回头看**。
6. **r/fashionreps 的 `submit_text` 写着 "at least 10/10 karma"，但 `gates.min_karma` 是 null**
   （只有 age=30）→ 三源合并对 karma 这一条**漏抽**。黄金样例目前只证明了 age；
   → **待办：karma/ratio 的 submit_text 正则抽查**。

### 工具链：GitNexus 已升到 **1.6.12** 并重建（2026-09-15 下午追记 —— **覆盖本节的旧记录**）

> 前一版这里写「装坏 → `npm i -g gitnexus` 修复」，**只对了一半**。以下都是升级后的实测事实。

- **本机曾有 2 份全局安装抢 PATH**：`C:\Users\Lenovo\AppData\Roaming\npm\node_modules\gitnexus` = **1.3.11**（在**前**，
  所以真正被执行的是它）与 `D:\node-dev\npm-global\node_modules\gitnexus` = **1.6.12**（`npm prefix -g`）。
  → `gitnexus --version` 一直显示 1.3.11；`npm i -g gitnexus` 只修好了 D: 那份。
  **排查命令：`Get-Command gitnexus -All`**（看解析到哪一份）。旧 shim 与 `node_modules/gitnexus` 已改名
  `*.bak_20260915`（可回滚），现在 PATH 上只有 1.6.12。
- **两个版本互相读不了对方的索引（实测）**：1.6.12 读 1.3.11 的索引 →
  `stale KuzuDB index from a previous version … rebuilds with LadybugDB`，registry 校验 `hasCodeIndexDB:false`
  → **vibedollar 在图上「不存在」**（`Available: CoEvo`）。**升级 CLI 之后必须重跑 `analyze`**。
- 重建结果（1.6.12 / LadybugDB 存储）：**21,313 nodes / 39,382 edges / 549 clusters / 1,177 flows**
  （旧版 1.3.11：10,513 / 26,801 / 431 / 300）。再 `gitnexus embeddings sync` **离线**生成 **8,982** 条向量
  （复用已缓存的 Snowflake Arctic Embed XS，不需要外网）→ 概念检索恢复可用。
- **FTS(BM25) 与 VECTOR 扩展装不上**（网络，不是配置）：`extension.ladybugdb.com` 本机实测 **~0.5 KB/s**
  （13 MB 要数小时）→ `analyze --repair-fts` 的 15s 超时必然失败。影响：`query` 只剩语义 exact-scan
  （8,982 < 上限 10,000，**覆盖完整**）；`context`/`impact`/`detect-changes`/`cypher` 等图遍历**不受影响**。
  另注：`extensions.ladybugdb.com`（复数）DNS 根本不存在，扩展主机是 `extension.ladybugdb.com`。
- **CLI 入口**：`gitnexus <cmd>`，或按新 AGENTS.md 用 `node .gitnexus/run.cjs <cmd>`（自动选 runner）。
  **`detect-changes` 在 1.6.12 里是存在的**（旧记录说「没有」是 1.3.11 的事）：
  `node .gitnexus/run.cjs detect-changes --scope all --repo .`。
- registry 里还有 `pi-mono` / `CoEvo`，**它们的旧格式索引在 1.6.12 下同样不可用**（`pi-mono` 已被 registry 跳过）—— **未重建**。
- 本机索引了多个仓库 → **CLI 仍必须带 `-r vibedollar`**，否则报 "Multiple repositories indexed"。
- DSH 这个 harness **没有绑定 GitNexus 的 MCP 工具** → 等价命令是
  `gitnexus query|context|impact|cypher|detect-changes -r vibedollar ...`（原生 CLI，无 MCP）。

### §四 待办更新

1. ~~触达侧接线 A/B/C/D~~ **已完成**（上表）。
2. 机制修复（`sub_catalog_band_state` 分带轮转 + `done_at` 超期告警）—— **仍未做**。
3. 小项：`sub_rule_llm` 加版本戳 / 合并脚本进度输出 / §5.2 回写 —— **仍未做**。
4. **新增（数据侧）**：合并脚本 bans 去重口径（事实 5）、submit_text 的 karma/ratio 抽取缺口（事实 6）、
   全库 `gates` 的 `"stated"` 清理（事实 4）。
5. **新增（工具链）**：若哪天网络能通 `extension.ladybugdb.com`，一次性装好 `libfts` + `libvector`
   （放 `~/.lbdb/extension/<ver>/win_amd64/<ext>/`）再 `analyze --repair-fts`，`query` 的关键词检索即可恢复；
   另 `pi-mono` / `CoEvo` 的索引在 1.6.12 下已失效，需要时各自重跑 `analyze`。
6. **剩余唯一人工验收**：卡片渲染的**无头浏览器实拍**（服务端 4 条已自动化；前端只过了
   `node --check` + R1–R15 + CDN 资产复核 —— 未在真实登录态下目视过那一行规则文案）。
