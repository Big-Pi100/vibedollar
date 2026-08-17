# vibedollar 安全与隐私审查报告（review-sec）

> 审查人：review-sec（安全工程师）
> 审查日期：2026-08-13
> 审查范围：鉴权 / 验证码限速 / 支付验签 / CORS / 前端安全 / 密钥管理 / 日志脱敏 / 对外暴露面（公开仓库）
> 原则：**只审查不修改**。所有结论基于代码与仓库静态分析。

---

## 一、总体结论

**结论：整体安全设计水平较高，核心鉴权、验签、限速、日志脱敏等关键链路做得扎实；但存在 2 项 P0 级凭据/隐私泄漏（公开仓库历史残留内部域名、磁盘留存真实密钥文件），以及若干 P1/P2 问题，建议在对外放量前优先修复。**

按问题严重度分布：

| 级别 | 数量 | 摘要 |
|:----|:----|:----|
| **P0** | 3 | ① 公开仓库 git 历史残留 `keyievolution.fun` 内部域名关联；② 项目磁盘留存真实密钥文件（含已标识泄漏的 pem、SSH 私钥、测试 token）；③ 主仓库若公开则 VPS IP/SSH/方法细节全量泄漏 |
| **P1** | 4 | ④ Creem checkout GET 把 api_key 放 URL query（公开文档教此用法）；⑤ Creem webhook 事件表 payload 明文存完整 api_key；⑥ 邮箱枚举；⑦ 测试 token 文件本地明文 |
| **P2** | 8 | 验证码/key 明文存储、vibe_balance 返回完整 key、限速内存态、邮件明文发 key、部署文档泄漏 key 位置、前端无 CSP、MCP 无 Host 校验、订单轮询无鉴权 |
| **P3** | 5 | 验证码空间、网关不校验 key、nginx 缺 HSTS/CSP、checkout 可被批量创建、退款依赖人工 |

**亮点（应保持）**：
- 两步注册 + 验证码限速（per-email 60s + 全局 10/60s）+ fail_count 连续失败锁定 + Gmail 别名归一化（NFKC/点号/+tag/googlemail.com/FQDN 尾点）非常完善，批量注册/爆破防护到位；
- 微信回调验签（微信支付公钥 + 原始 body）+ Creem webhook 验签（HMAC-SHA256 + 原始字节 + 常量时间比较）实现正确；
- `internal_api` 内部 token 常量时间比较 + `credit_logs` 幂等键 + `BEGIN IMMEDIATE` 单事务，防重放/防重复入账做得好；
- 支付金额防篡改闭环（回调金额核对 + 按落库金额入账，不信任前端/报文金额）；
- 三处服务 CORS 白名单精确到 `https://vibedollar.net`，无 `allow_credentials`；
- 前端 XSS 防护（`textContent`/`escHtml`）整体到位；api_key 只存 sessionStorage 不落 localStorage；`no-referrer` meta；
- 日志脱敏大部分路径已实现（api_key 前 12 位掩码）；
- 服务默认只监听 `127.0.0.1`，公网入站走 cloudflared 隧道，systemd 有基础加固。

---

## 二、问题清单

### P0-1 公开仓库 git 历史残留内部域名 `keyievolution.fun` 关联

- **位置**：`publish/vibedollar-skill`（公开仓库 `git@github.com:Big-Pi100/vibedollar-skill.git`）git 历史；具体为 commit `f6fb372`（"fix: 支付端点统一走 mcp.vibedollar.net 转发, 隐藏 keyievolution 域名关联"）**之前的** `README.md` / `SKILL.md` 版本。
- **根因**：早期文档直接写死 `pay.keyievolution.fun`（`POST https://pay.keyievolution.fun/api/pay/native`、`GET https://pay.keyievolution.fun/api/pay/orders/...`、订阅升级链接）。后来仅在**最新版文件**中替换为 `mcp.vibedollar.net`，未处理 git 历史。
- **影响**：任何人 clone 公开仓库并 `git log -p` 即可看到内部域名 `keyievolution.fun`、微信支付网关路径、备案信息（`粤ICP备2026061557号-1`）。这是隐私红线——**域名关联一旦进入公开历史即无法彻底抹除**（需 force push + 联系 GitHub 清除缓存，且 fork 无法收回）。
- **修复建议**：
  1. 立即确认该仓库公开状态，若公开：`git filter-repo` 重写历史删除所有 `keyievolution` 字符串 → force push → 通知 GitHub Support 清除陈旧引用/缓存；
  2. 若无法重写历史，考虑**弃用该公开仓库**，用全新仓库（新 remote）重新发布 skill；
  3. 评估 `keyievolution.fun` 域名与 vibedollar 的品牌隔离：微信回调 `notify_url` 若继续使用该域名，至少不要再出现在任何公开材料中。

### P0-2 项目磁盘留存真实密钥文件（含已标识泄漏的 pem / SSH 私钥 / 测试 token）

- **位置**：项目根目录 `vibedollar.pem.LEAKED-20260807`（1674B，文件名自带"LEAKED"标识）、`vibedollar_ed25519`（SSH 私钥 419B）、`vibedollar_ed25519.pub`；`payment/.test_token`（内容 `TEST_TOKEN=70fb1002432db22d93611f7273a39370`，真实测试 token）。
- **根因**：`.gitignore` 已覆盖这些文件（未提交 git），但**物理文件仍留在开发机/可能被 rsync/打包/备份带走**；`vibedollar.pem.LEAKED-20260807` 命名表明该 pem 曾真实泄漏过一次（git log 有 commit `221a821 安全: 密钥轮换后 gitignore 覆盖新旧密钥文件` 佐证）。
- **影响**：
  - `vibedollar_ed25519` 是服务器 SSH 私钥，若随代码包/备份/云盘同步外泄，攻击者可直接登录 VPS；
  - `payment/.test_token` 若与生产 `PAY_TEST_TOKEN` 复用，攻击者可携带该 token 提交任意 `amount_cents`（如 ¥0.01）购买 Starter/Pro 订阅——**低价购买漏洞**；
  - 本地 `data/mcp_store.db` 含验证码明文（如 `corscheck@example.com` / `191076`），DB 外泄即验证码/额度体系失守。
- **修复建议**：
  1. 立即从磁盘删除 `vibedollar.pem.LEAKED-20260807`、`payment/.test_token`；SSH 私钥移入密码管理器/仅服务器保留；
  2. **轮换**：`vibedollar_ed25519` 已接触多台机器，建议重新生成并更新服务器 authorized_keys；确认生产 `PAY_TEST_TOKEN` 为空（`config.py` 注释明确"生产必须留空"）；
  3. 检查 `.gitignore` 增加 `.test_token`、`*.pem`、`*ed25519*` 等兜底；日常用 `gitleaks`/`trufflehog` 扫描；
  4. 服务器端 mcp_store.db 建议加密或至少 chmod 600 + 单独目录权限。

### P0-3 主仓库若公开则 VPS IP / SSH / 方法细节全量泄漏

- **位置**：主仓库 `git@github.com:Big-Pi100/vibedollar.git`（remote 已配置，公开/私有状态需立即确认）中的：
  - `.github/workflows/deploy.yml`：硬编码 `REMOTE_HOST: 43.160.214.151`、`REMOTE_USER: ubuntu`、`TARGET: /opt/vibedollar/site`；
  - `docs/vibedollar-creem-runbook.md` / `vibedollar-creem-payment-design.md` / `vibedollar-lemon-squeezy-design.md` / `vibedollar-pay-t05-runbook.md` 等：VPS IP（43.160.214.151）、内部端口（8769/8771/8780）、cloudflared 隧道规则、systemd 服务名、`User=ubuntu`、部署路径；
  - `pipeline/signal_lexicon.py`（317 行）：**完整核心方法论**——6 类需求信号定义、权重（pain_point/solution_request 35、alternatives 30、money/optimization 25、advice_request 20）、正则词表；
  - `mcp_server.py`：定价/阈值/限速（`SIGNAL_COMMENT_MIN_SCORE=20`、`STRONG_SIGNAL_MIN_SCORE=60`、`OVERQUOTA_MAX_RESULTS=5`、`MAX_COMMENTS_PER_POST=5` 等业务细节）；
  - `README.md`：第 125-126 行明示"服务器 SSH 使用 ed25519 密钥（vibedollar_ed25519）""GitHub Secrets 仅保留 VPS_SSH_KEY"。
- **根因**：基础设施/方法论信息散落在被 git 跟踪的文档与 CI 配置中，未做公开面隔离。
- **影响**：若仓库公开：攻击者获得 VPS IP + SSH 用户名 → 可对 22 端口定向爆破/漏洞探测；获得完整方法细节（signal_lexicon 词表/权重/阈值）→ 核心 know-how 完全丧失壁垒；`VPS_SSH_KEY` 泄漏后 CI 凭据可被窃取。
- **修复建议**：
  1. 立即确认仓库 visibility；若公开先转私有，再做历史清理（同 P0-1）；
  2. deploy.yml 的 `REMOTE_HOST/REMOTE_USER/TARGET` 改为 GitHub Secrets / 变量注入，不落仓库；
  3. 基础设施拓扑（IP/端口/隧道/systemd）从 docs 抽离到私有运维笔记（不入库）；
  4. 评估 signal_lexicon/mcp_server 中的业务细节是否需要从公开 repo 剥离（建议核心 know-how 只放私有 repo，公开 repo 只保留 SKILL 对外文档）。

### P1-1 Creem checkout GET 端点把 api_key 放 URL query（公开文档教此用法）

- **位置**：`creem_payment/app.py:117-126`（`GET /creem/checkout?api_key=...&plan=...`）；`publish/vibedollar-skill/SKILL.md` 步骤 3 明示"调 `GET https://mcp.vibedollar.net/creem/checkout?api_key=<key>&plan=...`"；`checkout_service.py` 注释自认"api_key 查询参数存在泄漏面（浏览器历史/隧道访问日志）"。
- **根因**：为兼容"落地页直链"而保留 GET 形态；公开 SKILL 又教 Agent 用 GET 传 key。
- **影响**：api_key 作为 URL 参数会进入：cloudflared 访问日志、nginx/反代日志、CDN 边缘日志、浏览器历史、可能被 Referrer/分享链接二次传播。SKILL.md 是公开文档，等于**手把手教用户把凭据放进会留痕的通道**。
- **修复建议**：
  1. 公开文档改为只用 `POST /creem/checkout`（body 传 api_key，不落 URL）；
  2. GET 形态要么下线，要么改为"先 POST 换取一次性 short-lived token（如 5 分钟有效、仅可创建一次 checkout），再用 token 走 GET 302"；
  3. 在 cloudflared/nginx 访问日志配置中排除 query string 记录（`log_format` 不含 `$request` 或脱敏）。

### P1-2 Creem webhook 事件表 payload 明文存储完整 api_key

- **位置**：`creem_payment/webhook_service.py:112-121` → `events_store.record(..., payload=payload)`；`events_store.py:112` 将完整 `json.dumps(payload)` 写入 `creem_webhook_events.payload` 列。
- **根因**：事件流水需要保留原始报文便于排查，但 webhook body 的 `data.object.metadata.api_key` 是**明文**；记录时只对 `api_key` 摘要字段做了 `_mask`，**payload 原始报文未脱敏**。
- **影响**：完整 api_key 明文落库。若 `creem_events.db` 被读取/备份泄漏/进入日志系统，所有 Creem 渠道用户 key 直接泄露；且违反"日志/存储脱敏"红线。
- **修复建议**：入库前对 payload 做深拷贝并替换 `metadata.api_key` 为掩码（或直接不存 payload，改存脱敏摘要字段）；对已存 DB 执行脱敏迁移。

### P1-3 邮箱枚举（注册接口可探测已注册邮箱）

- **位置**：`mcp_server.py:647-648`（`vibe_register` 返回 `"email already registered"`）、`mcp_server.py:714-716`（`vibe_verify` 同）。
- **根因**：注册查重失败时返回明确业务错误，攻击者可通过响应差异枚举某邮箱是否已注册。
- **影响**：可批量枚举 vibedollar 用户邮箱（配合任意 email 可触发验证码发送 → 亦可用于骚扰/钓鱼铺垫）。属中危隐私问题。
- **修复建议**：对已注册邮箱返回与"验证码已发送"一致的通用响应（如 `{"ok": true, "status": "pending", ...}`），把真实结果只体现在邮件发送动作上（已注册不真正发邮件）；避免侧信道。

### P1-4 本地明文测试 token 文件（`payment/.test_token`）

- **位置**：`payment/.test_token`（`TEST_TOKEN=70fb1002432db22d93611f7273a39370`）。
- **根因**：联调期把测试 token 写成文件，留在仓库目录（未被 git 跟踪，但磁盘存在）。
- **影响**：若该值被复用为生产 `PAY_TEST_TOKEN`，攻击者可用任意金额下单（见 P0-2）；即使仅测试环境，明文文件也可能随打包/备份外泄。
- **修复建议**：删除文件；测试 token 只放环境变量/测试专用 `.env`（且明确不可用于生产）；生产 `PAY_TEST_TOKEN` 保持空。

### P2-1 验证码明文存储

- **位置**：`mcp_server.py:159-166`（`email_verifications.code TEXT`）；实测 `data/mcp_store.db` 中 `code='191076'` 明文。
- **根因**：为简单直接存明文 code。
- **影响**：DB 一旦泄漏，10 分钟窗口内验证码可直接用于注册任意邮箱（配合邮件轰炸可抢占注册）；历史 DB 备份中所有验证码可离线爆破。
- **修复建议**：存储 `sha256(code)`（加盐或至少哈希），校验时哈希比对；TTL 仍由 `created_at` 控制。

### P2-2 API key 明文存储 + vibe_balance 返回完整 key

- **位置**：`mcp_server.py:141-148`（`api_keys.api_key TEXT PRIMARY KEY` 明文）；`mcp_server.py:801-826`（`vibe_balance` 响应含 `"api_key": api_key` 完整值）。
- **根因**：BYOK 场景需要能向用户/邮件返回 key，故明文存储；`vibe_balance` 顺手返回了完整 key。
- **影响**：DB 泄漏 → 全部 key 可用；工具调用响应被日志记录 → 完整 key 落日志。
- **修复建议**：key 存储可改 `hash(key)` 作为主键（校验时哈希比对，展示值用截断/掩码）；`vibe_balance` 响应只返回掩码（前 8-12 位）即可满足"确认当前 key"的需求；明确 MCP 调用日志不记录响应体。

### P2-3 验证码/邮件发送限速为进程内存态，多实例部署失效

- **位置**：`mcp_server.py:473-548`（`_VERIFY_RATE_LIMIT` / `_SEND_COOLDOWN` / `_SEND_RATE_LIMIT` 均为内存 dict/list）。
- **根因**：单 worker 部署下够用（代码注释已承认）；若未来多 worker/多实例，限速按实例各计，攻击者可乘实例数放大（验证码爆破 10/60s/实例、邮件轰炸 10 封/60s/实例）。
- **影响**：当前单进程下**有效**；扩容后限速被稀释。
- **修复建议**：多实例部署前迁移到 Redis 共享计数；至少用 systemd `--workers 1` + 单实例锁死当前语义（部署文档已如此）。

### P2-4 API key 明文邮件发送（找回通道）

- **位置**：`mailer.py:183-211`（`send_api_key_email` 把完整 key 明文写入邮件正文）。
- **根因**：设计为"key 找回唯一通道"（无找回机制，页面只展示一次）。
- **影响**：邮件经 SMTP/邮件服务商明文留存；邮箱被盗/中间人/邮件服务商数据泄漏 → key 泄漏。属可接受但需认知的风险。
- **修复建议**：评估改为"一次性查看链接（短时效 + 已查看即失效）"替代明文 key；至少邮件正文加"如非本人操作请忽略并联系 support"提醒（已有雏形）。

### P2-5 部署文档泄漏 .env/ANYSEARCH_API_KEY 位置与 SSH 密钥名

- **位置**：`scripts/deploy.md:134-143`（".env 内含 ANYSEARCH_API_KEY，随包同步"、`scp anysearch-skill.tgz` 命令）；`README.md:125-126`（SSH 密钥文件名、GitHub Secrets 结构）。
- **根因**：运维文档写得太细，把密钥位置/打包同步方式写进被 git 跟踪的文档。
- **影响**：若主仓库公开（P0-3），等于告诉攻击者密钥在哪里、CI 里有什么。
- **修复建议**：文档中删除具体密钥文件/`VPS_SSH_KEY`/`ANYSEARCH_API_KEY` 字样，改为占位符与"密钥走密钥管理"提示；`.env` 同步改走安全通道描述。

### P2-6 前端无 CSP；sessionStorage 存 key 放大 XSS 后果

- **位置**：`site/account.html`（无 `Content-Security-Policy` meta）；`site/js/account.js`（key 存 sessionStorage）。
- **根因**：静态站 nginx 只加了 `X-Content-Type-Options`/`Referrer-Policy`（`vibedollar.nginx.conf`），未配 CSP。
- **影响**：当前 XSS 注入点防护良好（textContent/escHtml），但一旦引入第三方脚本或被 XSS（如未来有未转义渲染路径），sessionStorage 中的 key 可被直接窃取。
- **修复建议**：account.html 增加严格 CSP（`default-src 'self'`，允许内联样式按需）；key 展示/复制尽量不重复落内存变量；后续任何 innerHTML 渲染必须过 `escHtml`。

### P2-7 MCP /mcp 端点未启用 Host/Origin 校验

- **位置**：`mcp_server.py:1374-1385`（`mcp.http_app(middleware=[CORSMiddleware])`，注释明确 `host_origin_protection=False`）。
- **根因**：为兼容 agent 链路关闭了 FastMCP 的 Host/Origin 守卫；浏览器侧由 CORS 白名单兜底。
- **影响**：CORS 挡住浏览器跨站读取，但若有人直接把 `mcp.vibedollar.net` 的 Host 伪造/直连 IP 源站，可绕过部分防护（cloudflared 只接受已配置 hostname 的请求，实际风险中低）。属纵深防御缺口。
- **修复建议**：确认 FastMCP 支持后开启 `host_origin_protection`（至少校验 Host 为 `mcp.vibedollar.net`）；或将 `--cors-origins` 白名单作为唯一入口并保持精确。

### P2-8 微信订单轮询接口无鉴权

- **位置**：`payment/app.py:122-129`（`GET /api/pay/orders/{out_trade_no}`，无鉴权）。
- **根因**：out_trade_no 为 `VD`+20 位随机 hex（128 位熵），不可枚举，故未加鉴权。
- **影响**：信息面小（仅订单状态/tier/error）；但若 out_trade_no 经聊天/日志二次传播，第三方可查询状态。属低危。
- **修复建议**：可选——订单状态查询要求携带创建订单时返回的短期 token；或维持现状并确保 out_trade_no 不进日志。

### P3 级问题（记录，暂不阻塞）

1. **验证码 6 位纯数字空间**：1e6 组合 + per-email 10 次/60s 限速 + 5 次连续失败锁定 15 分钟 → 爆破成本极高，可接受；若后续用户量增大可考虑 8 位或字母数字混合。
2. **支付网关下单不校验 api_key 有效性**：`payment/order_service.py` 只校验非空、不查库（设计决策"不直连境外 DB"）。风险是用户付了钱但 key 无效（业务损失，已有 404 透出+人工退款流程），非安全漏洞。
3. **nginx 缺 HSTS**：`vibedollar.nginx.conf` 无 `Strict-Transport-Security`；TLS 由 Cloudflare 终结，建议在响应头补 HSTS 防降级。
4. **GET /creem/checkout 可被批量调用**：无鉴权、无频率限制，可被恶意脚本批量生成 checkout（消耗 Creem API 配额、产生噪音 checkout）。建议加简单频率限制或 CAPTCHA。
5. **welcome_credit 重复购买依赖人工退款**：金额极小（¥0.01/$1.00），已告警，可接受。

---

## 三、重点核查项结论

| 核查项 | 结论 |
|:----|:----|
| MCP 工具鉴权（未带 header / 未知 key 拒绝） | ✅ `_auth_from_headers` 未带 header 返回统一错误；未知 key 返回 "Unknown API key"；禁用 key 拒绝 |
| 两步注册 + 验证码限速 | ✅ per-email 60s 冷却 + 全局 10/60s + fail_count 5 次锁定 15 分钟 + Gmail 归一化（NFKC/点号/+tag/googlemail/FQDN 尾点） |
| 微信支付回调验签 | ✅ 微信支付公钥 + 原始 body 验签 + AES-256-GCM 解密 + 金额/mchid/appid 核对 + 幂等短路 |
| Creem webhook 验签 | ✅ HMAC-SHA256（raw body 字节）+ 常量时间比较 + 事件幂等键 + 可重试/不可重试分流 |
| 内部接口保护 | ✅ `X-Internal-Token` 常量时间比较；tier/provider 白名单；credit_logs 幂等键 + BEGIN IMMEDIATE 单事务 |
| CORS 白名单 | ✅ payment/creem_payment 均只允许 `https://vibedollar.net`，无 allow_credentials；MCP CORS 可配置 |
| 前端 XSS | ✅ textContent/escHtml 使用到位，无直接 innerHTML 注入用户数据；key 展示默认掩码 |
| api_key 存储 | ⚠️ sessionStorage（符合"关标签即清"），但依赖无 XSS；GET checkout 的 URL query 是主要泄漏面（P1-1） |
| 日志脱敏 | ⚠️ 大部分路径 mask_key 前 12 位；**例外**：creem_webhook_events.payload 明文存完整 key（P1-2）、vibe_balance 返回完整 key（P2-2） |
| 密钥管理 | ⚠️ 环境变量注入良好（无硬编码密钥），但磁盘留存 pem/SSH 私钥/测试 token（P0-2）；部署文档泄漏 key 位置（P2-5） |
| 公开仓库泄漏 | ❌ publish 历史含 keyievolution.fun（P0-1）；主仓库 deploy.yml/docs/pipeline 含 IP/SSH/方法细节（P0-3） |

---

## 四、修复优先级建议

**立即（放量前必做）**：
1. P0-1：处理 publish 公开仓库历史中的 keyievolution 关联（重写历史或弃库重建）；
2. P0-2：删除磁盘真实密钥文件 + 轮换 SSH 私钥 + 确认生产 PAY_TEST_TOKEN 为空；
3. P0-3：确认主仓库 visibility，转私有 + 清理 IP/SSH/方法细节；
4. P1-2：creem 事件表 payload 脱敏（含历史数据迁移）。

**短期（1-2 周）**：
5. P1-1：公开文档改 POST 传 key；GET checkout 下线或换短时效 token；
6. P1-3：注册接口统一响应防邮箱枚举；
7. P2-1/P2-2：验证码与 api_key 哈希存储，vibe_balance 掩码返回；
8. P1-4：删除 .test_token 并规范测试凭据管理。

**中期（随迭代）**：
9. P2-3：限速迁 Redis（若多实例）；
10. P2-5：部署文档脱敏；
11. P2-6：加 CSP；
12. P2-7：开启 MCP Host 校验；
13. P3-4：checkout 频率限制。

---

## 五、附录：确认的泄漏面清单（静态证据）

| 文件 | 泄漏内容 | 级别 |
|:----|:----|:----|
| `publish/vibedollar-skill` git 历史 | `pay.keyievolution.fun`、支付路径、备案号 | P0 |
| 根目录 `vibedollar.pem.LEAKED-20260807` | 曾泄漏的 pem（文件名自证） | P0 |
| 根目录 `vibedollar_ed25519` / `.pub` | SSH 私钥/公钥 | P0 |
| `payment/.test_token` | 真实测试 token | P1 |
| `.github/workflows/deploy.yml` | VPS IP `43.160.214.151`、用户 `ubuntu`、路径 `/opt/vibedollar` | P0（若主仓库公开） |
| `docs/vibedollar-creem-runbook.md` 等 | VPS IP、端口 8769/8771/8780、systemd、隧道规则 | P0（若主仓库公开） |
| `pipeline/signal_lexicon.py` | 6 类信号权重 + 正则词表（核心方法论） | P0（若主仓库公开） |
| `mcp_server.py` | 定价/阈值/限速/超量参数 | P0（若主仓库公开） |
| `README.md` | SSH 密钥文件名、GitHub Secrets 结构 | P2 |
| `scripts/deploy.md` | `.env` 含 ANYSEARCH_API_KEY、密钥打包同步方式 | P2 |
| `creem_webhook_events.payload`（运行期） | 完整明文 api_key | P1 |
| `GET /creem/checkout?api_key=`（公开 SKILL 教此用法） | api_key 进 URL 日志/历史 | P1 |

> 说明：P0-3 中"若主仓库公开"的前提无法从本地直接判定，但 deploy.yml 与 docs 已随 `git ls-files` 确认被跟踪（1504 个文件），请团队立即确认 `github.com/Big-Pi100/vibedollar` 的 visibility；即使为私有，也建议按公开泄露标准清理，防止未来误开或协作者 fork。
