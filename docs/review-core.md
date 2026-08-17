# vibedollar 核心代码审查报告（review-core）

- 审查人：review-core（架构师 / 代码审查视角）
- 审查日期：2026-08-13
- 审查范围：
  - `mcp_server.py`（FastMCP 主服务：6 工具、v1.5 统一计量计费、配额系统、两步注册、发送/验证限速）
  - `pipeline/modules/reddit_collector.py`、`pipeline/modules/keyword_expander.py`、`pipeline/signal_lexicon.py`、`pipeline/geo_site_generator.py`
  - `internal_api.py`（set_tier / add_credit 内部接口）
  - 关联依赖：`pipeline/search.py`、`pipeline/config.py`、`pipeline/models.py`、`pipeline/modules/knowledge_service.py`、`pipeline/modules/case_discoverer.py`、`pipeline/geo_store.py`、`pipeline/llm.py`、`pipeline.py`（config 回退源）
- 方式：只读审查，不改代码。

---

## 总体结论

架构与业务设计清晰：v1.5「超量按线索 $0.05/条、aux 按次 $0.05/次」的计费口径本身合理，配额 clamp（帖子+评论、单帖 5 评论上限、超量硬上限 5 帖/30 线索）设计正确，`internal_api.add_credit` 的事务与幂等（BEGIN IMMEDIATE + UNIQUE 幂等键 + 限次回滚）质量较高。

但**计费/记账链路存在 1 个确定性账实不符（P0）和 2 个高影响问题（P1）**，另有若干并发与安全风险：

1. **P0：超量扣费时 usage_log 双写** —— 每次超量调用 `_charge` 写 1 行、`_log_usage` 又写 1 行，导致记账金额翻倍、aux 配额计数翻倍、对账失真；现有测试只断言 `SUM(leads_used)`，未覆盖行数与 `SUM(cost_usd)`，因此漏检。
2. **P1：knowledge/cases 超量「先扣费后执行」** —— 查询失败也扣费（charge without service），违反"成功才计费"。
3. **P1：余额校验与扣减非原子** —— SELECT 校验与 UPDATE 扣减不在同一事务，并发下可能负余额或抛 `database is locked` 崩溃；配额校验（check）与记账（insert）同样非原子，并发可超发配额。
4. **P1：pipeline.py 硬编码 DeepSeek API key** —— 已进 git 历史；且 `vibe_reddit(product=...)` 走关键词扩展实际调用 vibedollar 侧 LLM，打破"零 LLM 依赖/BYOK"声明并产生成本敞口。

其余为 P2/P3 质量与健壮性问题（见清单）。

**结论：功能可运行、常规路径计费金额正确，但「记账一致性」「失败不扣费」「并发原子性」「凭证安全」四项必须修复后才建议上线/对账。**

---

## 问题清单

### P0（严重 —— 每笔必现的账实不符）

#### P0-1 超量扣费 usage_log 双写，记账金额翻倍、aux 配额计数翻倍

- **位置**：`mcp_server.py`
  - `_charge()` L369-392（内部 INSERT usage_log 一行，`leads_used` 默认 0）
  - `vibe_knowledge` 超量分支 L863 → `_log_usage` L893
  - `vibe_cases` 超量分支 L1299 → `_log_usage` L1327
  - `vibe_reddit` 超量分支 L1242（`_charge`）→ L1247（`_log_usage`）
- **根因**：超量路径先 `_charge`（内部已写 usage_log），随后调用方又 `_log_usage` 再写一条。同一笔扣费落两行：
  - `_charge` 行：`(tool, cost_usd=cost, leads_used=0)`
  - `_log_usage` 行：`(tool, cost_usd=cost, leads_used=N)`
- **影响**：
  - `SUM(usage_log.cost_usd)` 恒为实际扣费的 **2 倍** → 任何基于 usage_log 的财务对账/营收统计失真（知识库/案例与 reddit 超量全部受影响）。
  - knowledge/cases 的配额口径是 `COUNT(*)`（`_month_usage` L297-301）→ 每次超量调用 quota.used **+2**，响应里 `used` 虚高翻倍增长，用户看到 50→52→54…。
  - 若第二次写库（`_log_usage`）因锁/IO 失败：扣费已提交但配额未记录 → 配额漏计（用户下次少扣）。
- **修复建议**：`_charge` 不再写 usage_log（只扣钱包），由调用方统一 `_log_usage` 写唯一一条（含 cost + leads_used）；或将 `_charge` 扩展为接受 `leads_used`，扣费与记账在同一事务内单行完成。并补测试断言：超量调用后 usage_log 行数 +1、`SUM(cost_usd)` 等于实际扣费。

---

### P1（高 —— 资金/并发/安全相关）

#### P1-1 knowledge/cases 超量「先扣费后执行」，查询失败仍扣费

- **位置**：`mcp_server.py` `vibe_knowledge` L859-886；`vibe_cases` L1295-1320
- **根因**：超量分支先 `_charge(0.05)` 成功，再执行 `query_knowledge()` / `discover_cases()`；查询抛异常时（YAML 损坏、`data/starter_story_businesses.json` JSON 解析失败等）进入 except 分支返回错误，**$0.05 已扣、无退款**。
- **影响**：charge without service——用户为失败请求付费；`vibe_knowledge` 失败响应还返回 `cost_usd=COST_KNOWLEDGE(0.0)`（与已扣 0.05 矛盾），`vibe_cases` 失败响应返回 `cost_usd=0.05`（暗示已扣）——错误消息自相矛盾，误导客户端。
- **修复建议**：与 `vibe_reddit` 一致「先执行、成功再扣费」；或失败路径自动退款（写入负值 credit_logs/usage_log 对冲）。至少保证失败响应 `cost_usd=0` 且余额不减少。

#### P1-2 余额校验与扣减非原子（TOCTOU），并发可负余额或崩溃

- **位置**：`mcp_server.py` `_charge()` L374-392；`_enforce_quota()` L333 + `_log_usage()` L349-363
- **根因**：`sqlite3.connect` 默认 `isolation_level=""`，SELECT 校验不在事务内；`SELECT credit_usd` →（间隙）→ `UPDATE credit_usd = credit_usd - cost` 之间无锁。两个并发超量请求可同时读到余额充足、各自扣减 → 余额扣成负数（overdraft）。同样，`_enforce_quota`（读 used）与 `_log_usage`（写 used）非原子 → 并发时当月线索可超发配额。
- **影响**：资金损失（用户 $0.05 买到 $0.10 服务）；或第二个写者撞锁抛 `sqlite3.OperationalError: database is locked`（mcp_server 连接未设 busy_timeout，见 P1-3）直接崩溃，客户端收到未结构化错误。
- **修复建议**：扣费用原子条件更新 `UPDATE api_keys SET credit_usd = credit_usd - ? WHERE api_key=? AND credit_usd >= ?`，以 `rowcount==0` 判定余额不足；配额记账同理用单事务 `BEGIN IMMEDIATE` 包住"校验+插入"，或维护 per-key 月度计数器行做原子自增并检查上限。

#### P1-3 mcp_server 全部 SQLite 连接无 busy_timeout / 无 WAL 初始化

- **位置**：`mcp_server.py` L140（_init_db）、L235（_auth）、L260（_get_tier）、L291（_month_usage）、L357（_log_usage）、L374（_charge）、L665/L722（vibe_register/vibe_verify）
- **根因**：`sqlite3.connect(str(DB_PATH))` 裸连接，默认 `busy_timeout=0`；WAL 仅由 `internal_api._ensure_wal()` 切换（属同库文件，若 internal_api 未先启动则主服务仍处 rollback journal 模式）。所有写路径未捕获 `sqlite3.OperationalError`。
- **影响**：多 worker / 并发写（扣费、记账、注册 DDL）时直接抛 `database is locked`，工具崩溃；`vibe_register/vibe_verify` 每次调用还执行 CREATE/ALTER/PRAGMA 检查，放大 DDL 竞争。
- **修复建议**：统一连接工厂：一次性 `PRAGMA journal_mode=WAL` + 每连接 `PRAGMA busy_timeout=5000`；`_init_db` 改为启动时一次、运行期只读幂等检查；关键写路径 try/except 降级返回安全错误。

#### P1-4 pipeline.py 硬编码 DeepSeek API key + `vibe_reddit(product=...)` 实际调用 LLM，打破"零 LLM/BYOK"

- **位置**：`pipeline.py` L11 `DEEPSEEK_KEY = "sk-b266..."`；`pipeline/modules/keyword_expander.py` L24-34（config=None 时从 pipeline.py 正则读 key）；`pipeline/modules/reddit_collector.py` L28-37（同款回退）；`mcp_server.py` vibe_reddit L1155-1167
- **根因**：`vibe_reddit(product=...)` 触发 `expand_keywords` → `call_llm` → 用 **vibedollar 侧**的 DeepSeek key 真实调 LLM。与模块声明"核心工具全部零 LLM 依赖（BYOK）"矛盾；key 已进入 git 历史。
- **影响**：
  1. 凭证泄露——任何人拿到仓库即可刷 DeepSeek 额度；
  2. 成本敞口——用户可无限次 `vibe_reddit(product="...")`，每次消耗 vibedollar 的 LLM 费用（与"边际成本趋零"商业模式冲突）；
  3. key 失效时 `call_llm` 3 次重试 × 5s sleep ≈ 15s 延迟，拖慢工具；
  4. `reddit_collector`/`keyword_expander` 每次 config=None 都读文件+正则，脆弱且重复 IO。
- **修复建议**：立即轮换该 key，移入环境变量/密钥管理；关键词扩展改为本地规则/词表（或由客户端 BYOK 传 key）；LLM 失败快速降级（不重试 3 次）；显式注入 Config，删除从 pipeline.py 正则读 key 的回退。

#### P1-5 超量 reddit 先搜索后校验余额，余额不足时白付 AnySearch 成本

- **位置**：`mcp_server.py` vibe_reddit L1193-1244
- **根因**：先 `collect_reddit`（2 次 AnySearch CLI 子进程），组装完再 `_charge`；余额不足返回错误但搜索已执行。
- **影响**：vibedollar 承担每次失败调用的搜索成本；用户拿不到数据。配合 P1-2 并发更糟。
- **修复建议**：超量路径先用 `max_results_eff × (1+MAX_COMMENTS_PER_POST) × $0.05` 预估上限做余额预校验，不足直接拒绝，不做搜索。

#### P1-6 超量后 0 线索调用免费刷搜索（成本漏洞）

- **位置**：`mcp_server.py` vibe_reddit L1239-1247
- **根因**：`leads_used=0` → `cost=round(0.05×0,6)=0.0` → `_charge(0.0)` 跳过余额校验放行，且 `SUM(leads_used)` 不增长 → 用户可无限次超量调用（每次触发 AnySearch 真实搜索）而不付费、不消耗配额。
- **影响**：搜索成本无底洞；配合任意关键词可被滥用。
- **修复建议**：超量调用设置最低计费（如 $0.05/次保底）或对超量调用叠加调用限速。

---

### P2（中 —— 健壮性 / 一致性 / 边界）

- **P2-1 `vibe_verify` 并发注册竞态 → 同邮箱多个 API key**
  `api_keys.email` 无 UNIQUE 约束（L141-148）；`_is_email_registered` 检查与 INSERT 之间无锁，两个并发 verify（同一正确 code）可各 INSERT 成功。修复：`email` 加 UNIQUE 或 `INSERT ... ON CONFLICT(email) DO NOTHING` 判 rowcount。

- **P2-2 验证码锁定可被 vibe_register 重置绕过**
  `vibe_register` 的 `ON CONFLICT DO UPDATE`（L670-671）重置 `fail_count=0, locked_until=NULL` 并换新码 → 15 分钟锁定退化为 60s 冷却。影响有限（仍需收到新码），但削弱防爆破纵深。建议：被锁定时 register 也拒绝或保留锁定。

- **P2-3 `vibe_cases` 全量视图 max_results 无上限**
  L1313 `call_limit = max(1, int(max_results))`：Pro 用户可传 10^9，`discover_cases` 全量读 JSON 返回超大响应（按次计费无成本约束），与 `vibe_knowledge` 的 `knowledge_max_limit`（20/50）不一致。建议加档位上限（如 50）。

- **P2-4 失败路径 cost_usd 语义误导**
  `vibe_reddit` L1144/L1200、`vibe_knowledge` L856/L865/L886、`vibe_cases` L1301 等在未扣费/失败时返回非 0 `cost_usd`（0.05/0.002），客户端易误判"已扣费"。建议失败路径 `cost_usd` 恒 0，或新增 `charged: bool` 字段。

- **P2-5 `_init_db` 每次工具调用执行 DDL/PRAGMA 检查**
  vibe_register/vibe_verify 每次调用跑 `CREATE TABLE IF NOT EXISTS` + `PRAGMA table_info` + 可能 ALTER，浪费且并发下加剧锁竞争。建议启动一次 + 运行期只读。

- **P2-6 错误响应结构不一致**
  vibe_reddit 缺输入时返回 `"quota": {}`（L1149），其他错误路径返回 `quota` 或缺失；客户端解析需兼容多种形状。建议统一。

- **P2-7 `collect_reddit` 对 max_results=0/负数无校验**
  `results[:max_results]`（L71）：0 → 空列表；负数 → 反向切片丢弃尾部。mcp_server 层已用 `max(1,...)` 保护，但模块 API 自身是坑。建议内部 `max(0, int(max_results))`。

- **P2-8 geo_site_generator JSON-LD 注入风险**
  `json.dumps(obj, ensure_ascii=False)`（L251）未转义 `<`；案例名/描述若含 `</script>` 可破坏 `<script type="application/ld+json">` 块（存储型 XSS）。数据源为公开访谈，概率低但建议 `json.dumps(...).replace("<", "\\u003c")` 加固。

- **P2-9 `load_cases` 对 index.yaml 无容错**
  `yaml.safe_load(index_path.read_text(...))`（L97）无 try/except（单案例详情 L149 有）；index.yaml 损坏 → 全站生成崩溃。建议与详情一致降级返回 []。

- **P2-10 `internal_api.set_tier` 幂等去重无 UNIQUE 约束**
  subscriptions 表无 `UNIQUE(api_key, provider, provider_sub_id)`（mcp_server L172-183）；SELECT-then-INSERT 去重在极端并发下可能重复插入订阅行。建议加 UNIQUE + `ON CONFLICT`。`add_credit` 的 BEGIN IMMEDIATE + UNIQUE 设计是正面范例，set_tier 应对齐。

- **P2-11 `vibe_knowledge` 聚合视图 `fetch_limit=500` 魔法数 + 每次全量读取**
  L876：聚合视图固定拉 500 条算中位数/分布；知识库增长后放大 IO，且 `_aggregate_knowledge` 的 `limit` 参数在调用处硬编码 3（L889）。建议常量命名 + 调用点传档位配置。

- **P2-12 超量扣费失败时丢弃已抓取数据**
  vibe_reddit 超量 `_charge` 失败返回空 posts（L1244）——用户没拿到数据、vibedollar 已付搜索成本。建议与 P1-5 一起用预算预校验解决。

- **P2-13 `usage_log.cost_usd` 语义混合**
  配额内 reddit 写 `COST_REDDIT=0.002`（内部成本核算，非用户扣费），超量写实际扣费——同一列混两种语义，任何 `SUM(cost_usd)` 都不可信。建议拆列（`cost_usd_internal` / `charged_usd`）。

---

### P3（低 —— 维护性 / 细节）

- **P3-1 魔法数 6**：`req_leads = max(1, int(max_results)) * 6`（L1177）应写 `(1 + MAX_COMMENTS_PER_POST)`。
- **P3-2 重复 import**：`category_lookup` 顶层（L48）与 `_comment_relevance_score` 内（L930）重复导入。
- **P3-3 死引用**：internal_api 注释提到 `mcp_server._mask`（L193），该函数不存在。
- **P3-4 `generate_all` 返回计数不准**：`case_count + 4`（L788）实际非案例文件 7 个（index + 3 列表页 + llms + sitemap + robots）。
- **P3-5 时间/时区敏感**：月配额用本地时间字符串比较（L272-303）；服务器时区/时钟调整会错位；`vibe_verify` TTL 用 `time.mktime` 本地时。建议统一 UTC/epoch。
- **P3-6 响应 `quota.limit=0` 表示"不限"**：balance 响应里 Starter/Pro 的 knowledge/cases limit=0，客户端易理解为"额度为 0"。建议返回 `null` 或 `unlimited: true`。
- **P3-7 限速配置未生效**：`TIERS.rate_limit_rpm`（10/60/120）仅配置未实现（L84 注释也说明），数据工具无 rpm 限速。当前免费档有配额兜底，风险有限。
- **P3-8 `add_credit` 小边界**：`amount_usd` 未校验等于 1.0（welcome_credit 场景）；`bool` 是 `int` 子类（`amount_usd=True` 可通过校验入账 1.0）；welcome_credit 限次按 `credit_type` 字符串计数，老数据 `credit_type=''` 时可能绕过/多计。
- **P3-9 usage_log 无索引**：月配额查询 `WHERE api_key=? AND tool=? AND ts>=?` 全表扫描，数据增长后变慢。建议 `CREATE INDEX ... ON usage_log(api_key, tool, ts)`。
- **P3-10 发送限速在 mailer 失败时仍消耗冷却/全局计数**：`_send_rate_allowed`（L489-519）放行即记账，SMTP 失败后用户需等 60s 重试；且返回消息"验证码已发送"在未发送时也成立（L681 有提示文案，但语义仍略误导）。
- **P3-11 `_aggregate_knowledge` 对 `revenue_mrr` 字符串类型无防御**：YAML 若存 `"5000"` 字符串，`sorted(...)` 混合类型比较抛 TypeError → 工具崩溃。
- **P3-12 仓库安全卫生（范围外提醒）**：仓库根目录存在 `vibedollar.pem.LEAKED-20260807`、`vibedollar_ed25519`（私钥）等文件，建议确认已轮换并从 git 历史清理；`pipeline.py` 硬编码 key 见 P1-4。

---

## 做得好的地方（保持）

- `internal_api.add_credit`：`BEGIN IMMEDIATE` 单事务 + `credit_logs UNIQUE(provider, provider_sub_id)` 幂等 + welcome_credit 限次回滚 + `UPDATE` 0 行回滚防漏发——事务与幂等设计扎实。
- 配额 clamp 设计（帖子+评论统一计量、`MAX_COMMENTS_PER_POST` 常量、超量硬上限 5 帖/30 线索）正确且有回归测试覆盖（`tests/test_vibe_reddit_clamp.py`）。
- `_normalize_email`（NFKC + Gmail 别名折叠 + FQDN 尾点）与验证码限速/锁定/归一化错误消息的纵深防御较完整。
- `geo_site_generator` 的 `_clean`（HTML 反转义再转义）、slug 冲突计数、合规标注与 AI-generated 徽标、geo_store 持久化失败不阻断发布——细节到位。

---

## 审查文件清单

| 文件 | 行数 | 审查重点 |
|---|---|---|
| mcp_server.py | 1391 | 计费/配额/注册/限速/错误处理/并发 |
| internal_api.py | 409 | set_tier/add_credit 事务与幂等 |
| pipeline/modules/reddit_collector.py | 71 | max_results 截断/config 回退 |
| pipeline/modules/keyword_expander.py | 53 | LLM 扩展/密钥回退 |
| pipeline/signal_lexicon.py | 317 | 规则词表/匹配逻辑 |
| pipeline/geo_site_generator.py | 794 | 静态站生成/XSS/容错 |
| pipeline/search.py / config.py / models.py / llm.py | - | 数据流与搜索/LLM 成本 |
| pipeline/modules/knowledge_service.py / case_discoverer.py | - | vibe_knowledge/vibe_cases 数据源 |
| pipeline/geo_store.py | 324 | 站点资产持久化 |
| pipeline.py | - | DEEPSEEK_KEY 硬编码（P1-4） |

---

## 修复优先级建议

1. **上线前必须修**：P0-1（双写）、P1-1（失败扣费）、P1-2（原子扣减/配额）、P1-4（密钥轮换 + 去除硬编码）。
2. **短期**：P1-3（busy_timeout/WAL 统一连接）、P1-5/P1-6（超量成本漏洞）、P2-1/P2-10（唯一约束）、P2-4（cost_usd 语义）。
3. **可排期**：其余 P2/P3。
